"""
Core message-processing logic: given a raw incoming Telegram message,
parses it with the appropriate LLM prompt based on group role, writes
results to SQLite, and appends to the EOD JSONL log.

Deliberately separate from telegram_listener.py (the live Telethon
wiring) so this logic can be tested with fake message data, without a
live Telegram connection -- same split used for llm_parser.py (pure
JSON-extraction tests vs. real Ollama calls).

Concurrency design: each function calls the LLM FIRST, entirely outside
any lock -- this is the slow part (7-12s) and many threads can safely do
this at the same time, since it touches no shared state. Only once the
result is known does the function acquire `db_lock` (if given) and do
ALL database writes in one guarded block. This guarantees only one
thread ever touches the database at a time, regardless of how many
threads are doing LLM calls concurrently -- which is what actually
prevents "database is locked" errors, rather than relying on SQLite's
own busy-timeout behaving consistently across platforms. `db_lock` is
optional (defaults to a no-op) so single-threaded callers, like the test
suite, don't need to pass one.

Noise never enters `messages` at all -- it goes to the lightweight
`noise_log` table instead, keeping the main table free of what's
typically the majority of message volume in an active group.

Defensive throughout: uses .get() on every LLM result field, never dict
indexing, since the LLM is known to sometimes omit a key entirely.

ALERT groups (notify-only) bypass the LLM entirely -- see
process_alert_message() at the bottom of this file.

Edits (see process_edited_message): a signal that is edited is re-parsed
with the same LLM call as a new message, new values are merged over old
ones, and exactly which fields changed is recorded (modified_fields, a
running diff in comments, and the raw before/after text in
message_modifications). A field is never wiped to null by an edit that
doesn't mention it. Known limitation: if the ORIGINAL message was
classified as noise (logged to noise_log, no signal_trades/
analysis_entries row exists), an edit that turns it into a real trade
call is not retroactively promoted in this version -- process_edited_message
will simply find nothing in `messages` to flag against.
"""
import json
from contextlib import nullcontext
from datetime import datetime

from jsonl_logger import append_jsonl_log
from llm_parser import parse_analysis_message, parse_signal_message


def process_new_signal_message(conn, group_id, group_name, telegram_msg_id, raw_text, received_at=None, db_lock=None):
    received_at = received_at or datetime.now().isoformat()
    lock_ctx = db_lock if db_lock is not None else nullcontext()

    # LLM call OUTSIDE the lock -- safe to run concurrently across threads.
    llm_result = parse_signal_message(raw_text)

    if llm_result.get("parse_error"):
        classification = "PARSE_ERROR"
    elif llm_result.get("is_trade_call"):
        classification = "TRADE"
    elif llm_result.get("trigger_cancelled"):
        classification = "TRIGGER_CANCELLED"
    else:
        classification = "NOISE"

    message_id = None
    signal_trade_id = None
    cancelled_trade_id = None

    try:
        with lock_ctx:
            if classification == "NOISE":
                conn.execute(
                    """INSERT INTO noise_log (telegram_msg_id, group_id, group_name, group_role, received_at, raw_text, llm_output_json)
                       VALUES (?, ?, ?, 'SIGNAL', ?, ?, ?)""",
                    (telegram_msg_id, group_id, group_name, received_at, raw_text, json.dumps(llm_result)),
                )
            else:
                cur = conn.execute(
                    """INSERT INTO messages
                       (telegram_msg_id, group_id, group_name, group_role, received_at, raw_text, llm_output_json, classification, processed_at)
                       VALUES (?, ?, ?, 'SIGNAL', ?, ?, ?, ?, ?)""",
                    (
                        telegram_msg_id, group_id, group_name, received_at, raw_text,
                        json.dumps(llm_result), classification, datetime.now().isoformat(),
                    ),
                )
                message_id = cur.lastrowid

                if classification == "TRADE":
                    cur = conn.execute(
                        """INSERT INTO signal_trades
                           (source_msg_id, group_name, instrument, strike, option_type, entry, trigger_note, sl, target, posted_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            message_id, group_name,
                            llm_result.get("instrument"), llm_result.get("strike"), llm_result.get("option_type"),
                            llm_result.get("entry"), llm_result.get("trigger_note"), llm_result.get("sl"),
                            llm_result.get("target"), received_at,
                        ),
                    )
                    signal_trade_id = cur.lastrowid

                elif classification == "TRIGGER_CANCELLED":
                    # A follow-up saying an EARLIER call didn't trigger --
                    # find that trade and flag it. Note goes into `comments`
                    # (accumulating, not overwriting) since that's the field
                    # that flows into the Excel export.
                    match = conn.execute(
                        """SELECT id, modification_count, comments FROM signal_trades
                           WHERE group_name = ? AND instrument = ? AND strike = ? AND option_type = ?
                           ORDER BY posted_at DESC LIMIT 1""",
                        (
                            group_name,
                            llm_result.get("referenced_instrument"),
                            llm_result.get("referenced_strike"),
                            llm_result.get("referenced_option_type"),
                        ),
                    ).fetchone()

                    if match:
                        cancelled_trade_id, modification_count, existing_comments = match
                        note = "Did not trigger / cancelled (per follow-up message)"
                        updated_comments = f"{existing_comments}\n{note}" if existing_comments else note
                        conn.execute(
                            """UPDATE signal_trades
                               SET modified_after_post = 1, modification_count = ?, last_modification_note = ?, comments = ?
                               WHERE id = ?""",
                            (modification_count + 1, note, updated_comments, cancelled_trade_id),
                        )
                        conn.execute(
                            """INSERT INTO message_modifications
                               (message_id, target_table, target_id, edited_at, raw_edited_text, old_value_summary, new_value_summary)
                               VALUES (?, 'signal_trades', ?, ?, ?, ?, ?)""",
                            (message_id, cancelled_trade_id, received_at, raw_text, "Trade posted, awaiting trigger", note),
                        )
                    # No match -- notice still logged in `messages` and the
                    # JSONL log below, just without a specific trade to flag.

            conn.commit()
    except Exception:
        conn.rollback()
        raise

    append_jsonl_log({
        "message_id": message_id,
        "telegram_msg_id": telegram_msg_id,
        "timestamp": received_at,
        "group_name": group_name,
        "group_role": "SIGNAL",
        "raw_text": raw_text,
        "is_edit": False,
        "llm_output": llm_result,
        "cancelled_trade_id": cancelled_trade_id,
    })

    return {
        "message_id": message_id,
        "signal_trade_id": signal_trade_id,
        "cancelled_trade_id": cancelled_trade_id,
        "classification": classification,
        "llm_result": llm_result,
    }


def process_new_analysis_message(conn, group_id, group_name, telegram_msg_id, raw_text, received_at=None, db_lock=None):
    received_at = received_at or datetime.now().isoformat()
    lock_ctx = db_lock if db_lock is not None else nullcontext()

    # The previous-message lookup is a read the LLM call needs as input,
    # so it has to happen first regardless -- brief enough that guarding
    # it with the lock too costs nothing meaningful.
    with lock_ctx:
        prev_row = conn.execute(
            """SELECT id, raw_analysis_text FROM analysis_entries
               WHERE group_name = ? AND date(posted_at) = date(?)
               ORDER BY posted_at DESC LIMIT 1""",
            (group_name, received_at),
        ).fetchone()
    previous_entry_id, previous_text = (prev_row[0], prev_row[1]) if prev_row else (None, None)

    # LLM call OUTSIDE the lock -- safe to run concurrently across threads.
    llm_result = parse_analysis_message(raw_text, previous_text)

    if llm_result.get("parse_error"):
        classification = "PARSE_ERROR"
    elif llm_result.get("is_noise"):
        classification = "NOISE"
    elif llm_result.get("contains_trade_call"):
        classification = "ANALYSIS_WITH_TRADE"
    elif llm_result.get("trigger_cancelled"):
        classification = "TRIGGER_CANCELLED"
    else:
        classification = "ANALYSIS"

    message_id = None
    analysis_entry_id = None
    cancelled_entry_id = None

    try:
        with lock_ctx:
            if classification == "NOISE":
                conn.execute(
                    """INSERT INTO noise_log (telegram_msg_id, group_id, group_name, group_role, received_at, raw_text, llm_output_json)
                       VALUES (?, ?, ?, 'ANALYSIS', ?, ?, ?)""",
                    (telegram_msg_id, group_id, group_name, received_at, raw_text, json.dumps(llm_result)),
                )
            else:
                cur = conn.execute(
                    """INSERT INTO messages
                       (telegram_msg_id, group_id, group_name, group_role, received_at, raw_text, llm_output_json, classification, processed_at)
                       VALUES (?, ?, ?, 'ANALYSIS', ?, ?, ?, ?, ?)""",
                    (
                        telegram_msg_id, group_id, group_name, received_at, raw_text,
                        json.dumps(llm_result), classification, datetime.now().isoformat(),
                    ),
                )
                message_id = cur.lastrowid

                if classification in ("ANALYSIS", "ANALYSIS_WITH_TRADE"):
                    cur = conn.execute(
                        """INSERT INTO analysis_entries
                           (source_msg_id, group_name, posted_at, raw_analysis_text, previous_entry_id, is_first_of_day,
                            change_summary, changed, contains_trade_call, trade_instrument, trade_strike,
                            trade_option_type, trade_entry, trade_sl, trade_target)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            message_id, group_name, received_at, raw_text, previous_entry_id,
                            0 if previous_entry_id else 1,
                            llm_result.get("change_summary"), llm_result.get("changed"),
                            1 if llm_result.get("contains_trade_call") else 0,
                            llm_result.get("trade_instrument"), llm_result.get("trade_strike"),
                            llm_result.get("trade_option_type"), llm_result.get("trade_entry"),
                            llm_result.get("trade_sl"), llm_result.get("trade_target"),
                        ),
                    )
                    analysis_entry_id = cur.lastrowid

                elif classification == "TRIGGER_CANCELLED":
                    match = conn.execute(
                        """SELECT id, modification_count FROM analysis_entries
                           WHERE group_name = ? AND contains_trade_call = 1
                             AND (? IS NULL OR trade_instrument = ?)
                             AND (? IS NULL OR trade_strike = ?)
                             AND (? IS NULL OR trade_option_type = ?)
                           ORDER BY posted_at DESC LIMIT 1""",
                        (
                            group_name,
                            llm_result.get("referenced_instrument"), llm_result.get("referenced_instrument"),
                            llm_result.get("referenced_strike"), llm_result.get("referenced_strike"),
                            llm_result.get("referenced_option_type"), llm_result.get("referenced_option_type"),
                        ),
                    ).fetchone()

                    if match:
                        cancelled_entry_id, modification_count = match
                        note = "Did not trigger / cancelled (per follow-up message)"
                        conn.execute(
                            """UPDATE analysis_entries
                               SET modified_after_post = 1, modification_count = ?, last_modification_note = ?
                               WHERE id = ?""",
                            (modification_count + 1, note, cancelled_entry_id),
                        )
                        conn.execute(
                            """INSERT INTO message_modifications
                               (message_id, target_table, target_id, edited_at, raw_edited_text, old_value_summary, new_value_summary)
                               VALUES (?, 'analysis_entries', ?, ?, ?, ?, ?)""",
                            (message_id, cancelled_entry_id, received_at, raw_text, "Trade call posted, awaiting trigger", note),
                        )

            conn.commit()
    except Exception:
        conn.rollback()
        raise

    append_jsonl_log({
        "message_id": message_id,
        "telegram_msg_id": telegram_msg_id,
        "timestamp": received_at,
        "group_name": group_name,
        "group_role": "ANALYSIS",
        "raw_text": raw_text,
        "is_edit": False,
        "previous_text": previous_text,
        "llm_output": llm_result,
        "cancelled_entry_id": cancelled_entry_id,
    })

    return {
        "message_id": message_id,
        "analysis_entry_id": analysis_entry_id,
        "cancelled_entry_id": cancelled_entry_id,
        "classification": classification,
        "llm_result": llm_result,
    }


def process_edited_message(conn, group_id, telegram_msg_id, new_raw_text, edited_at=None, db_lock=None):
    """
    Handles an edit to a message already seen. Re-parses the EDITED text
    (same LLM call used for new messages) so the trade's fields reflect
    what's actually current -- entry/SL/target genuinely update now,
    rather than staying frozen at the original values. What changed is
    still never silently lost: modified_fields tracks exactly which
    fields differ from the original, comments accumulates a running diff
    log ("entry: 145 -> 150"), and message_modifications keeps the full
    raw before/after text for audit. Analysis-entry edits are simpler for
    now (no field-level re-parsing) since they aren't part of the Excel
    export the way signal_trades is.
    """
    edited_at = edited_at or datetime.now().isoformat()
    lock_ctx = db_lock if db_lock is not None else nullcontext()

    with lock_ctx:
        original = conn.execute(
            "SELECT id, raw_text, group_name, group_role FROM messages WHERE telegram_msg_id = ? AND group_id = ?",
            (telegram_msg_id, group_id),
        ).fetchone()

    if original is None:
        # Never saw the original (e.g. listener wasn't running yet, or it
        # was noise and never entered `messages` at all) -- nothing to
        # flag against.
        return None

    message_id, old_raw_text, group_name, group_role = original
    target_table = "signal_trades" if group_role == "SIGNAL" else "analysis_entries"

    # Re-parse OUTSIDE the lock -- same concurrency rule as new messages:
    # the LLM call is the slow part, safe to run concurrently.
    llm_result = parse_signal_message(new_raw_text) if target_table == "signal_trades" else None

    target_id = None
    diff_note = None

    with lock_ctx:
        conn.execute("UPDATE messages SET is_edit = 1 WHERE id = ?", (message_id,))

        try:
            if target_table == "signal_trades":
                target_row = conn.execute(
                    """SELECT id, modification_count, comments, modified_fields,
                              instrument, strike, option_type, entry, trigger_note, sl, target
                       FROM signal_trades WHERE source_msg_id = ?""",
                    (message_id,),
                ).fetchone()

                if target_row:
                    (target_id, modification_count, existing_comments, existing_modified_fields,
                     old_instrument, old_strike, old_option_type, old_entry, old_trigger_note,
                     old_sl, old_target) = target_row

                    # A new value overrides the old one only when the
                    # re-parse actually provides one -- never wipe a known
                    # value to null just because this edit didn't restate it.
                    field_map = {
                        "instrument": (old_instrument, llm_result.get("instrument")),
                        "strike": (old_strike, llm_result.get("strike")),
                        "option_type": (old_option_type, llm_result.get("option_type")),
                        "entry": (old_entry, llm_result.get("entry")),
                        "trigger_note": (old_trigger_note, llm_result.get("trigger_note")),
                        "sl": (old_sl, llm_result.get("sl")),
                        "target": (old_target, llm_result.get("target")),
                    }

                    new_values = {}
                    changed_fields = []
                    diff_lines = []
                    for field, (old_val, new_val) in field_map.items():
                        final_val = new_val if new_val is not None else old_val
                        new_values[field] = final_val
                        if new_val is not None and new_val != old_val:
                            changed_fields.append(field)
                            diff_lines.append(f"{field}: {old_val} -> {new_val}")

                    existing_set = set((existing_modified_fields or "").split(",")) - {""}
                    existing_set.update(changed_fields)
                    modified_fields_str = ",".join(sorted(existing_set)) if existing_set else None

                    diff_note = "; ".join(diff_lines) if diff_lines else "Edited (no field-level changes detected)"
                    updated_comments = f"{existing_comments}\n{diff_note}" if existing_comments else diff_note

                    conn.execute(
                        """UPDATE signal_trades
                           SET instrument = ?, strike = ?, option_type = ?, entry = ?, trigger_note = ?,
                               sl = ?, target = ?, modified_after_post = 1, modification_count = ?,
                               last_modification_note = ?, comments = ?, modified_fields = ?
                           WHERE id = ?""",
                        (
                            new_values["instrument"], new_values["strike"], new_values["option_type"],
                            new_values["entry"], new_values["trigger_note"], new_values["sl"], new_values["target"],
                            modification_count + 1, diff_note, updated_comments, modified_fields_str,
                            target_id,
                        ),
                    )
            else:
                target_row = conn.execute(
                    "SELECT id, modification_count FROM analysis_entries WHERE source_msg_id = ?",
                    (message_id,),
                ).fetchone()
                if target_row:
                    target_id, modification_count = target_row
                    diff_note = f"Edited at {edited_at}"
                    conn.execute(
                        """UPDATE analysis_entries
                           SET modified_after_post = 1, modification_count = ?, last_modification_note = ?
                           WHERE id = ?""",
                        (modification_count + 1, diff_note, target_id),
                    )

            if target_id:
                conn.execute(
                    """INSERT INTO message_modifications
                       (message_id, target_table, target_id, edited_at, raw_edited_text, old_value_summary, new_value_summary)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (message_id, target_table, target_id, edited_at, new_raw_text, old_raw_text, diff_note or new_raw_text),
                )

            conn.commit()
        except Exception:
            conn.rollback()
            raise

    append_jsonl_log({
        "message_id": message_id,
        "telegram_msg_id": telegram_msg_id,
        "timestamp": edited_at,
        "group_name": group_name,
        "group_role": group_role,
        "raw_text": new_raw_text,
        "is_edit": True,
        "old_raw_text": old_raw_text,
        "target_table": target_table,
        "target_id": target_id,
        "diff_note": diff_note,
    })

    return {"message_id": message_id, "target_table": target_table, "target_id": target_id, "diff_note": diff_note}


# ---------------------------------------------------------------------
# ALERT groups (notify-only) -- no LLM involved at all.
# ---------------------------------------------------------------------
def classify_media(message) -> str:
    """
    Returns a short label for WHAT KIND of message this is, so an image
    with no caption still shows up as 'photo' instead of a blank alert.
    Works on any object exposing Telethon's Message properties (missing
    attributes are treated as absent), so it can be tested with plain
    fake objects -- no Telegram connection needed.

    Order matters: Telethon reports GIFs and stickers as documents that
    also carry video/document attributes, so the more specific checks
    come first.
    """
    def has(name):
        return bool(getattr(message, name, None))

    for attr, label in (
        ("photo", "photo"),
        ("sticker", "sticker"),
        ("gif", "gif"),
        ("video_note", "video_note"),
        ("video", "video"),
        ("voice", "voice"),
        ("audio", "audio"),
        ("document", "document"),
        ("poll", "poll"),
        ("contact", "contact"),
        ("geo", "location"),
        ("venue", "location"),
    ):
        if has(attr):
            return label

    text = getattr(message, "raw_text", None) or getattr(message, "text", None)
    return "text" if text else "other"


def process_alert_message(conn, group_id, group_name, telegram_msg_id, text_content,
                          media_type="text", grouped_id=None, received_at=None, db_lock=None):
    """
    Records one message from an ALERT group. Deliberately trivial: no LLM
    call, no classification, no noise filtering -- the whole point of the
    ALERT role is that EVERY message notifies, including image-only ones
    an LLM would call noise.

    Inserts into alert_messages (the backend's poller picks it up and
    pushes a 'new_alert_message' event to the UI) and appends to the same
    daily JSONL log as everything else. INSERT OR IGNORE against the
    (group_id, telegram_msg_id) unique index makes a duplicate delivery
    harmless instead of an error.
    """
    received_at = received_at or datetime.now().isoformat()
    text_content = text_content or ""
    lock_ctx = db_lock if db_lock is not None else nullcontext()

    try:
        with lock_ctx:
            cur = conn.execute(
                """INSERT OR IGNORE INTO alert_messages
                   (telegram_msg_id, group_id, group_name, received_at, text_content, media_type, grouped_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (telegram_msg_id, group_id, group_name, received_at, text_content, media_type, grouped_id),
            )
            alert_id = cur.lastrowid if cur.rowcount else None
            conn.commit()
    except Exception:
        conn.rollback()
        raise

    append_jsonl_log({
        "alert_id": alert_id,
        "telegram_msg_id": telegram_msg_id,
        "timestamp": received_at,
        "group_name": group_name,
        "group_role": "ALERT",
        "raw_text": text_content,
        "media_type": media_type,
        "grouped_id": grouped_id,
        "is_edit": False,
        "llm_output": None,
    })

    return {
        "alert_id": alert_id,
        "classification": "ALERT",
        "media_type": media_type,
        "grouped_id": grouped_id,
    }
