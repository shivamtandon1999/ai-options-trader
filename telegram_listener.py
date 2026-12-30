"""
Live Telegram listener -- component 3, now with dynamic group routing.

Connects using the existing session (no new login needed) and watches
ALL incoming messages/edits across every chat the account can see --
NOT filtered to a fixed list registered at startup. For each message,
groups_config is looked up FRESH, so a role change or enable/disable
toggle made through the Settings panel takes effect on the very next
message, without restarting this process. The tradeoff: every message
across every chat this account is in (including unrelated personal
DMs) triggers one quick, indexed database lookup before being ignored
or processed -- negligible overhead, and the price of not needing a
restart after every settings change.

BOTH role: runs the SIGNAL parser first. If it classifies the message
as noise (not an actionable trade call), the ANALYSIS parser also gets
a turn, since a dual-purpose group can post either kind of message.
Known accepted tradeoff: if both parsers call it noise, it ends up
logged twice in noise_log (once per pass) -- harmless duplication, not
worth a much more invasive combined-parser redesign to avoid.

ALERT role: notify-only. No LLM at all -- every message from the group
(text, photo, video, voice, ...) is recorded in alert_messages with a
label for what kind of message it was, and the UI sounds the alarm.
Image-only messages have an empty raw_text in Telethon (it holds only the
text/caption), which is exactly why they can't go through the LLM path:
they'd always be classified as noise. Media itself is never downloaded.

Deliberately thin otherwise: almost all real logic lives in
message_processor.py (already tested with fake data) and llm_parser.py
(already tested against real Ollama).

Each message's full pipeline (LLM call + DB write) runs in a background
thread via asyncio.to_thread(), so the slow LLM call (7-12s) doesn't
freeze Telethon's event loop -- see db.py and message_processor.py for
why a single shared connection + lock (not one connection per thread)
is what actually prevents "database is locked" errors under bursts.

Run:
    python telegram_listener.py

Leave running continuously while the groups you monitor are active.
Stop with Ctrl+C.
"""
import asyncio
import threading
from datetime import datetime

from telethon import TelegramClient, events

from config import CONFIG
from db import get_connection
from message_processor import (
    classify_media,
    process_alert_message,
    process_edited_message,
    process_new_analysis_message,
    process_new_signal_message,
)

SESSION_NAME = "trade_dashboard"

# One connection, shared by every worker thread, protected by one lock.
# This guarantees only one thread ever touches the database at a time --
# see message_processor.py's module docstring and db.py for why this is
# more reliable than each thread using its own connection.
DB_LOCK = threading.Lock()


def _lookup_group(conn, group_id):
    """Fresh lookup every call -- no caching -- so a groups_config change
    made via the Settings panel takes effect on the very next message."""
    with DB_LOCK:
        return conn.execute(
            "SELECT group_name, role, enabled FROM groups_config WHERE group_id = ?",
            (group_id,),
        ).fetchone()


def _dispatch_new_message(conn, group_id, telegram_msg_id, raw_text, received_at,
                          media_type="text", grouped_id=None):
    row = _lookup_group(conn, group_id)
    if row is None or not row[1] or not row[2]:
        return None  # not a monitored/enabled chat -- ignore silently
    group_name, role, _enabled = row

    if role == "ALERT":
        result = process_alert_message(
            conn, group_id=group_id, group_name=group_name, telegram_msg_id=telegram_msg_id,
            text_content=raw_text, media_type=media_type, grouped_id=grouped_id,
            received_at=received_at, db_lock=DB_LOCK,
        )
        return "ALERT", group_name, result

    if role == "SIGNAL":
        result = process_new_signal_message(
            conn, group_id=group_id, group_name=group_name, telegram_msg_id=telegram_msg_id,
            raw_text=raw_text, received_at=received_at, db_lock=DB_LOCK,
        )
        return "SIGNAL", group_name, result

    if role == "ANALYSIS":
        result = process_new_analysis_message(
            conn, group_id=group_id, group_name=group_name, telegram_msg_id=telegram_msg_id,
            raw_text=raw_text, received_at=received_at, db_lock=DB_LOCK,
        )
        return "ANALYSIS", group_name, result

    if role == "BOTH":
        signal_result = process_new_signal_message(
            conn, group_id=group_id, group_name=group_name, telegram_msg_id=telegram_msg_id,
            raw_text=raw_text, received_at=received_at, db_lock=DB_LOCK,
        )
        if signal_result["classification"] == "NOISE":
            analysis_result = process_new_analysis_message(
                conn, group_id=group_id, group_name=group_name, telegram_msg_id=telegram_msg_id,
                raw_text=raw_text, received_at=received_at, db_lock=DB_LOCK,
            )
            return "BOTH", group_name, {"signal": signal_result, "analysis": analysis_result}
        return "BOTH", group_name, {"signal": signal_result, "analysis": None}

    return None


def _dispatch_edit(conn, group_id, telegram_msg_id, new_raw_text, edited_at):
    return process_edited_message(
        conn, group_id=group_id, telegram_msg_id=telegram_msg_id,
        new_raw_text=new_raw_text, edited_at=edited_at, db_lock=DB_LOCK,
    )


def main():
    conn = get_connection(shared_across_threads=True)

    known = conn.execute("SELECT group_id, group_name, role, enabled FROM groups_config").fetchall()
    if not known:
        # Used to exit here. But groups are now added from the app's "Add new
        # group" window, and the listener looks each group up fresh on every
        # message, so it can simply wait and pick them up as they appear.
        print("No groups configured yet -- waiting. Add groups in the app (Settings -> Add new group);")
        print("they are picked up on the next message, with no restart needed.")
    else:
        print("Configured groups (changes made in Settings take effect without restarting this):")
        for gid, name, role, enabled in known:
            print(f"  {'[on] ' if enabled else '[off]'} {role:<8} {name} ({gid})")
    print()

    client = TelegramClient(SESSION_NAME, CONFIG.telegram.api_id, CONFIG.telegram.api_hash)

    @client.on(events.NewMessage())
    async def on_new_message(event):
        group_id = event.chat_id
        raw_text = event.raw_text or ""
        received_at = event.message.date.isoformat()
        media_type = classify_media(event.message)
        grouped_id = getattr(event.message, "grouped_id", None)
        try:
            outcome = await asyncio.to_thread(
                _dispatch_new_message, conn, group_id, event.id, raw_text, received_at,
                media_type, grouped_id,
            )
            if outcome is None:
                return  # not a monitored chat, or disabled -- silently ignored
            role, group_name, result = outcome
            if role == "ALERT":
                print(f"[ALERT] {group_name}: <{media_type}> {raw_text[:80]!r}")
            elif role == "BOTH":
                sig = result["signal"]
                print(f"[BOTH/{group_name}] {raw_text[:80]!r}")
                print(f"  -> signal pass: {sig['classification']}")
                if result["analysis"]:
                    print(f"  -> analysis pass: {result['analysis']['classification']}")
            else:
                print(f"[{role}] {group_name}: {raw_text[:80]!r}")
                print(f"  -> classification={result['classification']}"
                      + (f" (matched earlier id={result.get('cancelled_trade_id') or result.get('cancelled_entry_id')})"
                         if result.get("cancelled_trade_id") or result.get("cancelled_entry_id") else ""))
        except Exception as e:
            print(f"  !! ERROR processing message: {e}")

    @client.on(events.MessageEdited())
    async def on_edit(event):
        group_id = event.chat_id
        raw_text = event.raw_text or ""
        edited_at = (
            event.message.edit_date.isoformat()
            if event.message.edit_date else datetime.now().isoformat()
        )
        try:
            result = await asyncio.to_thread(
                _dispatch_edit, conn, group_id, event.id, raw_text, edited_at,
            )
            if result:
                print(f"[EDIT] {result['target_table']} id={result['target_id']}: {result.get('diff_note') or ''}")
            # result is None either for an unmonitored chat or a message we
            # never saw the original of -- nothing to flag either way.
        except Exception as e:
            print(f"  !! ERROR processing edit: {e}")

    print("Listener running. Press Ctrl+C to stop.\n")
    with client:
        client.run_until_disconnected()


if __name__ == "__main__":
    main()
