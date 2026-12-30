"""
Tests the notify-only ALERT role end to end, with no Telegram connection
and no Ollama needed:

  Part 1: classify_media -- what kind of message is it (photo, video, ...),
          using plain fake message objects.
  Part 2: process_alert_message -- writes to alert_messages, handles empty
          text (image with no caption), and tolerates duplicate delivery.
  Part 3: listener routing -- an ALERT group's message goes straight to
          alert_messages and the LLM parsers are NEVER called (they are
          patched to raise if touched). Other roles still route as before.
  Part 4: backend -- the poller emits 'new_alert_message', the REST
          endpoint returns today's alerts, role validation accepts ALERT
          and rejects garbage.
  Part 5: migrate_add_alert_role.py upgrades an OLD database (3-role CHECK
          constraint, existing rows) without losing data, and is safe to
          re-run.

Run: python test_alert_role.py
"""
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

TEST_DB = "test_alert_role.db"
GROUP_ID = -1009999999999
GROUP_NAME = "Chart Images Group"


def fresh_db(path=TEST_DB):
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.executescript(open("schema.sql").read())
    conn.commit()
    return conn


def test_classify_media():
    print("=== Part 1: classify_media ===\n")
    from message_processor import classify_media

    cases = [
        ("photo only, no caption", SimpleNamespace(photo=object(), raw_text=""), "photo"),
        ("photo with caption", SimpleNamespace(photo=object(), raw_text="NIFTY chart"), "photo"),
        ("plain text", SimpleNamespace(raw_text="hello"), "text"),
        ("video (a document with video attr)", SimpleNamespace(video=object(), document=object(), raw_text=""), "video"),
        ("gif beats video", SimpleNamespace(gif=object(), video=object(), document=object(), raw_text=""), "gif"),
        ("sticker beats document", SimpleNamespace(sticker=object(), document=object(), raw_text=""), "sticker"),
        ("voice note", SimpleNamespace(voice=object(), document=object(), raw_text=""), "voice"),
        ("round video message", SimpleNamespace(video_note=object(), video=object(), document=object(), raw_text=""), "video_note"),
        ("pdf / file", SimpleNamespace(document=object(), raw_text=""), "document"),
        ("poll", SimpleNamespace(poll=object(), raw_text=""), "poll"),
        ("location", SimpleNamespace(geo=object(), raw_text=""), "location"),
        ("nothing recognisable, no text", SimpleNamespace(raw_text=""), "other"),
    ]
    for name, msg, expected in cases:
        got = classify_media(msg)
        assert got == expected, f"{name}: expected {expected!r}, got {got!r}"
        print(f"PASS -- {name} -> {got}")
    print()


def test_process_alert_message():
    print("=== Part 2: process_alert_message ===\n")
    import message_processor as mp

    conn = fresh_db()

    # The LLM must never be involved. Patch both parsers to blow up if touched.
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM was called for an ALERT message"))
    with patch.object(mp, "parse_signal_message", boom), patch.object(mp, "parse_analysis_message", boom):
        r1 = mp.process_alert_message(
            conn, GROUP_ID, GROUP_NAME, 501, "", media_type="photo",
            grouped_id=None, received_at="2026-09-22T10:00:00",
        )
        r2 = mp.process_alert_message(
            conn, GROUP_ID, GROUP_NAME, 502, "Support at 24400", media_type="text",
            received_at="2026-09-22T10:01:00",
        )
    assert r1["alert_id"] and r1["classification"] == "ALERT"
    rows = conn.execute("SELECT telegram_msg_id, text_content, media_type FROM alert_messages ORDER BY id").fetchall()
    assert rows == [(501, "", "photo"), (502, "Support at 24400", "text")], rows
    print("PASS -- image-only message (empty text) is recorded as a 'photo' alert, no LLM call")
    print("PASS -- text message recorded with its text, no LLM call")

    # Album: three images sharing a grouped_id are all stored individually.
    for i, mid in enumerate((503, 504, 505)):
        mp.process_alert_message(conn, GROUP_ID, GROUP_NAME, mid, "album caption" if i == 2 else "",
                                 media_type="photo", grouped_id=777, received_at="2026-09-22T10:02:00")
    n = conn.execute("SELECT COUNT(*) FROM alert_messages WHERE grouped_id = 777").fetchone()[0]
    assert n == 3, n
    print("PASS -- album members stored individually with a shared grouped_id (UI folds them)")

    # Duplicate delivery of the same Telegram message must not error or double-insert.
    dup = mp.process_alert_message(conn, GROUP_ID, GROUP_NAME, 501, "", media_type="photo",
                                   received_at="2026-09-22T10:00:00")
    assert dup["alert_id"] is None
    total = conn.execute("SELECT COUNT(*) FROM alert_messages WHERE telegram_msg_id = 501").fetchone()[0]
    assert total == 1, total
    print("PASS -- duplicate delivery of the same message is ignored, not an error")

    # ALERT messages must never leak into the LLM-path tables.
    for table in ("messages", "noise_log", "signal_trades", "analysis_entries"):
        c = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        assert c == 0, f"{table} unexpectedly has {c} rows"
    print("PASS -- nothing written to messages / noise_log / signal_trades / analysis_entries\n")
    conn.close()
    os.remove(TEST_DB)


def test_listener_routing():
    print("=== Part 3: listener routing ===\n")
    import message_processor as mp
    import telegram_listener as tl

    conn = fresh_db()
    conn.execute("INSERT INTO groups_config (group_id, group_name, role, enabled) VALUES (?, ?, 'ALERT', 1)",
                 (GROUP_ID, GROUP_NAME))
    conn.execute("INSERT INTO groups_config (group_id, group_name, role, enabled) VALUES (-1, 'Off Alerts', 'ALERT', 0)")
    conn.execute("INSERT INTO groups_config (group_id, group_name, role, enabled) VALUES (-2, 'A Signal Group', 'SIGNAL', 1)")
    conn.commit()

    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM was called for an ALERT message"))
    with patch.object(mp, "parse_signal_message", boom), patch.object(mp, "parse_analysis_message", boom):
        out = tl._dispatch_new_message(conn, GROUP_ID, 601, "", "2026-09-22T11:00:00",
                                       media_type="photo", grouped_id=None)
    assert out is not None and out[0] == "ALERT" and out[1] == GROUP_NAME, out
    row = conn.execute("SELECT text_content, media_type FROM alert_messages WHERE telegram_msg_id = 601").fetchone()
    assert row == ("", "photo"), row
    print("PASS -- ALERT group message routed to alert_messages with no LLM call")

    out_off = tl._dispatch_new_message(conn, -1, 602, "ignored", "2026-09-22T11:01:00", media_type="text")
    assert out_off is None
    assert conn.execute("SELECT COUNT(*) FROM alert_messages WHERE telegram_msg_id = 602").fetchone()[0] == 0
    print("PASS -- a disabled ALERT group is ignored")

    fake_signal = {"is_trade_call": False, "confidence": 1.0}
    with patch.object(mp, "parse_signal_message", return_value=fake_signal):
        out_sig = tl._dispatch_new_message(conn, -2, 603, "good morning", "2026-09-22T11:02:00")
    assert out_sig[0] == "SIGNAL"
    assert conn.execute("SELECT COUNT(*) FROM alert_messages WHERE telegram_msg_id = 603").fetchone()[0] == 0
    print("PASS -- SIGNAL groups still route through the LLM path, untouched\n")
    conn.close()
    os.remove(TEST_DB)


def test_backend():
    print("=== Part 4: backend (poller, REST, role validation) ===\n")
    from fastapi.testclient import TestClient

    conn = fresh_db()
    conn.close()

    import db
    original = db.get_connection

    def patched(path=None, shared_across_threads=False):
        return original(TEST_DB, shared_across_threads)

    db.get_connection = patched
    import backend_api
    backend_api.get_connection = patched

    # Poller
    c = sqlite3.connect(TEST_DB)
    last_ids = backend_api._initial_last_ids(c)
    assert last_ids["alert_message"] == 0
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    c.execute("""INSERT INTO alert_messages (telegram_msg_id, group_id, group_name, received_at, text_content, media_type)
                 VALUES (1, ?, ?, ?, '', 'photo')""", (GROUP_ID, GROUP_NAME, now_utc))
    c.commit()
    events = backend_api.check_for_updates(c, last_ids)
    assert [e["type"] for e in events] == ["new_alert_message"], events
    assert events[0]["data"]["media_type"] == "photo"
    assert backend_api.check_for_updates(c, last_ids) == []
    print("PASS -- poller emits one 'new_alert_message' event, then nothing on repeat")

    # An old DB with no alert_messages table must not break the other event sources.
    old = sqlite3.connect(":memory:")
    old.executescript(open("schema.sql").read())
    old.execute("DROP TABLE alert_messages")
    ids_old = backend_api._initial_last_ids(old)
    assert backend_api.check_for_updates(old, ids_old) == []
    print("PASS -- a database without alert_messages (migration not run) does not crash the poller")

    # REST
    client = TestClient(backend_api.app)
    r = client.post("/api/groups", json={"group_id": GROUP_ID, "group_name": GROUP_NAME, "role": "ALERT"})
    assert r.status_code == 200, r.text
    assert client.get("/api/groups").json()[0]["role"] == "ALERT"
    print("PASS -- POST /api/groups accepts role ALERT")

    r = client.post("/api/groups", json={"group_id": -5, "group_name": "Bad", "role": "NONSENSE"})
    assert r.status_code == 400, r.status_code
    r = client.patch(f"/api/groups/{GROUP_ID}", json={"role": "NONSENSE"})
    assert r.status_code == 400, r.status_code
    print("PASS -- unknown roles are rejected with 400 (not a database error)")

    r = client.get("/api/alert_messages", params={"group_name": GROUP_NAME})
    data = r.json()
    assert r.status_code == 200 and len(data) == 1 and data[0]["media_type"] == "photo", data
    print("PASS -- GET /api/alert_messages returns today's alert")

    # Yesterday's alerts (IST) are excluded, same rule as the other panels.
    c.execute("""INSERT INTO alert_messages (telegram_msg_id, group_id, group_name, received_at, text_content, media_type)
                 VALUES (2, ?, ?, '2020-01-01T10:00:00', 'old', 'text')""", (GROUP_ID, GROUP_NAME))
    c.commit()
    assert len(client.get("/api/alert_messages", params={"group_name": GROUP_NAME}).json()) == 1
    print("PASS -- alerts from earlier days are excluded\n")
    c.close()
    os.remove(TEST_DB)


def test_migration():
    print("=== Part 5: migrate_add_alert_role.py on an OLD database ===\n")
    old_db = "test_alert_migration.db"
    if os.path.exists(old_db):
        os.remove(old_db)
    conn = sqlite3.connect(old_db)
    # The pre-ALERT shape: 3-role CHECK constraint and no alert_messages table.
    conn.executescript("""
        CREATE TABLE groups_config (
            group_id INTEGER PRIMARY KEY, group_name TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('SIGNAL', 'ANALYSIS', 'BOTH')),
            enabled INTEGER NOT NULL DEFAULT 1, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        INSERT INTO groups_config (group_id, group_name, role, enabled) VALUES
            (-11, 'Old Signal Group', 'SIGNAL', 1), (-12, 'Old Analysis Group', 'ANALYSIS', 0);
    """)
    try:
        conn.execute("INSERT INTO groups_config (group_id, group_name, role) VALUES (-13, 'x', 'ALERT')")
        raise AssertionError("old schema should have rejected ALERT")
    except sqlite3.IntegrityError:
        pass
    conn.commit()
    conn.close()
    print("PASS -- precondition: old schema rejects role ALERT")

    for run in (1, 2):   # second run proves it is safe to re-run
        res = subprocess.run([sys.executable, "migrate_add_alert_role.py", old_db],
                             capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
    print("PASS -- migration ran twice without error")

    conn = sqlite3.connect(old_db)
    rows = conn.execute("SELECT group_id, group_name, role, enabled FROM groups_config ORDER BY group_id").fetchall()
    assert rows == [(-12, "Old Analysis Group", "ANALYSIS", 0), (-11, "Old Signal Group", "SIGNAL", 1)], rows
    print("PASS -- existing groups preserved (names, roles, enabled flags)")
    conn.execute("INSERT INTO groups_config (group_id, group_name, role) VALUES (-13, 'New Alert Group', 'ALERT')")
    conn.execute("""INSERT INTO alert_messages (telegram_msg_id, group_id, group_name, received_at, media_type)
                    VALUES (1, -13, 'New Alert Group', '2026-09-22T10:00:00', 'photo')""")
    conn.commit()
    conn.close()
    os.remove(old_db)
    print("PASS -- ALERT role and alert_messages table both work after migration\n")


if __name__ == "__main__":
    test_classify_media()
    test_process_alert_message()
    test_listener_routing()
    test_backend()
    test_migration()
    print("All ALERT role tests passed.")
