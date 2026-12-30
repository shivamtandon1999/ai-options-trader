"""
Tests "Clear all data" (maintenance.py + POST /api/maintenance/reset), with
no Telegram connection and no Ollama needed. The database is filled using
the real processing code (LLM calls patched out), so the reset is checked
against realistic data.

  Part 1: everything but the groups is cleared; groups are untouched
          (role, sound, enabled, added_at); row ids restart at 1.
  Part 2: backup on  -> database copy holds the old data, logs are moved in.
          backup off -> nothing is kept anywhere.
  Part 3: tables found from the database itself (a table added by a future
          feature is cleared too); only *.jsonl files in the log folder are
          touched.
  Part 4: all-or-nothing -- a failure part-way deletes nothing.
  Part 5: REST: needs the word RESET; foreign-website requests are refused;
          the live feed keeps working afterwards (poller counters zeroed);
          other open windows are told.
  Part 6: the origin check protects the other state-changing endpoints too.

Run: python test_reset_data.py
"""
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

WORK = Path("test_reset_work")
TEST_DB = str(WORK / "trades.db")
LOGS = WORK / "logs"


def fresh_env():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir()
    LOGS.mkdir()
    conn = sqlite3.connect(TEST_DB, check_same_thread=False)
    conn.executescript(open("schema.sql").read())
    conn.commit()
    return conn


def populate(conn):
    """Realistic data in every table, via the real processors."""
    import message_processor as mp
    conn.executemany(
        "INSERT INTO groups_config (group_id, group_name, role, enabled, sound) VALUES (?, ?, ?, ?, ?)",
        [(-1, "Signals Room", "SIGNAL", 1, "siren"),
         (-2, "Analysis Hub", "ANALYSIS", 0, "none"),
         (-3, "Chart Images", "ALERT", 1, "air_horn")],
    )
    conn.commit()
    trade = {"is_trade_call": True, "instrument": "NIFTY", "strike": 24500, "option_type": "CE",
             "entry": 145, "trigger_note": None, "sl": 120, "target": "190", "confidence": 1.0}
    noise = {"is_trade_call": False, "confidence": 0.9}
    analysis = {"is_analysis": True, "contains_trade_call": False, "changed": None, "change_summary": None}
    with patch.object(mp, "parse_signal_message", return_value=trade):
        mp.process_new_signal_message(conn, -1, "Signals Room", 1001, "NIFTY 24500 CE above 145 SL 120 T 190", "2026-12-07T10:00:00")
    with patch.object(mp, "parse_signal_message", return_value=noise):
        mp.process_new_signal_message(conn, -1, "Signals Room", 1002, "good morning", "2026-12-07T10:01:00")
    with patch.object(mp, "parse_signal_message", return_value={"is_trade_call": True, "instrument": "NIFTY", "strike": 24500,
                      "option_type": "CE", "entry": 145, "trigger_note": None, "sl": 110, "target": "190", "confidence": 1.0}):
        mp.process_edited_message(conn, -1, 1001, "NIFTY 24500 CE above 145 SL 110 T 190", "2026-12-07T10:02:00")
    with patch.object(mp, "parse_analysis_message", return_value=analysis):
        mp.process_new_analysis_message(conn, -2, "Analysis Hub", 2001, "Range bound till 24700", "2026-12-07T10:03:00")
    mp.process_alert_message(conn, -3, "Chart Images", 3001, "", media_type="photo", received_at="2026-12-07T10:04:00")
    mp.process_alert_message(conn, -3, "Chart Images", 3002, "swing setup", media_type="photo", grouped_id=9, received_at="2026-12-07T10:05:00")
    (LOGS / "2026-12-06.jsonl").write_text('{"a": 1}\n')
    (LOGS / "2026-12-07.jsonl").write_text('{"b": 2}\n')


DATA = ["messages", "signal_trades", "analysis_entries", "message_modifications", "noise_log", "alert_messages"]


def counts(conn, tables=DATA):
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}


def group_rows(conn):
    return conn.execute("SELECT group_id, group_name, role, enabled, added_at, sound FROM groups_config ORDER BY group_id").fetchall()


def test_clears_everything_but_groups():
    print("=== Part 1: everything but the groups is cleared ===\n")
    import maintenance
    conn = fresh_env()
    populate(conn)
    before = counts(conn)
    assert all(n > 0 for n in before.values()), f"test setup should fill every table: {before}"
    groups_before = group_rows(conn)
    assert conn.execute("SELECT COUNT(*) FROM sqlite_sequence").fetchone()[0] > 0
    print(f"setup: rows per table before = {before}")

    result = maintenance.reset_all_data(conn, str(LOGS), backup=False)

    assert counts(conn) == {t: 0 for t in DATA}, counts(conn)
    print("PASS -- every data table is empty")
    assert group_rows(conn) == groups_before, "groups must be exactly as they were"
    assert result["groups_kept"] == 3
    print("PASS -- all 3 groups kept exactly as they were (name, alert type, on/off, date added, sound)")
    assert result["rows_deleted"] == before and result["total_rows"] == sum(before.values()), result
    print("PASS -- the summary reports exactly how many rows were removed from each table")

    seq = conn.execute("SELECT COUNT(*) FROM sqlite_sequence WHERE name != 'groups_config'").fetchone()[0]
    assert seq == 0, "row-id counters must be cleared"
    cur = conn.execute("""INSERT INTO alert_messages (telegram_msg_id, group_id, group_name, received_at, media_type)
                          VALUES (1, -3, 'Chart Images', '2026-12-08T09:00:00', 'text')""")
    assert cur.lastrowid == 1, f"numbering should restart at 1, got {cur.lastrowid}"
    conn.commit()
    print("PASS -- numbering restarts at 1, as if from scratch")

    for t in ["groups_config"] + DATA:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone(), t
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'").fetchone()[0] >= 5
    print("PASS -- the table structure and indexes are intact (it is a reset, not a rebuild)")

    assert not list(LOGS.glob("*.jsonl")), "daily logs should be gone"
    assert result["log_files_removed"] == 2 and result["backup"] is None
    assert not (WORK / "backups").exists()
    print("PASS -- without a backup the daily log files are deleted and no backup folder is created")

    # running it on an almost-empty database is harmless
    again = maintenance.reset_all_data(conn, str(LOGS), backup=False)
    assert again["total_rows"] == 1 and again["groups_kept"] == 3   # just the one row inserted above
    print("PASS -- running it again is harmless\n")
    conn.close()


def test_backup():
    print("=== Part 2: backup ===\n")
    import maintenance
    conn = fresh_env()
    populate(conn)
    before = counts(conn)
    logs_before = {p.name: p.read_text() for p in LOGS.glob("*.jsonl")}

    result = maintenance.reset_all_data(conn, str(LOGS), backup=True, now=datetime(2026, 12, 7, 10, 15, 0))
    b = result["backup"]
    assert Path(b["folder"]).name == "reset_20261207_101500", b
    assert Path(b["folder"]).parent.name == "backups" and Path(b["folder"]).parent.parent.resolve() == WORK.resolve()
    print("PASS -- backup goes to backups/reset_<timestamp>/ next to the database")

    assert counts(conn) == {t: 0 for t in DATA}
    old = sqlite3.connect(b["database"])
    assert counts(old) == before, (counts(old), before)
    assert old.execute("SELECT COUNT(*) FROM groups_config").fetchone()[0] == 3
    assert old.execute("SELECT text_content FROM alert_messages WHERE telegram_msg_id = 3002").fetchone()[0] == "swing setup"
    assert old.execute("SELECT sound FROM groups_config WHERE group_id = -3").fetchone()[0] == "air_horn"
    assert old.execute("SELECT raw_text FROM messages WHERE telegram_msg_id = 1001").fetchone()[0].startswith("NIFTY")
    old.close()
    print("PASS -- the live database is empty, and the backup copy still holds every old row")

    moved = {p.name: p.read_text() for p in (Path(b["folder"]) / "logs").glob("*.jsonl")}
    assert moved == logs_before, moved
    assert not list(LOGS.glob("*.jsonl"))
    assert b["log_files"] == 2
    print("PASS -- the daily logs were moved into the backup, intact, not just deleted")

    # two resets in the same second must not collide
    r2 = maintenance.reset_all_data(conn, str(LOGS), backup=True, now=datetime(2026, 12, 7, 10, 15, 0))
    assert r2["backup"]["folder"] != b["folder"] and Path(r2["backup"]["folder"]).exists()
    print("PASS -- two resets in the same second get separate backup folders\n")
    conn.close()


def test_generic_and_logs():
    print("=== Part 3: tables found dynamically; only .jsonl logs touched ===\n")
    import maintenance
    conn = fresh_env()
    populate(conn)
    conn.execute("CREATE TABLE backtest_results (id INTEGER PRIMARY KEY AUTOINCREMENT, note TEXT)")
    conn.execute("INSERT INTO backtest_results (note) VALUES ('from a future feature')")
    conn.commit()
    (LOGS / "notes.txt").write_text("keep me")
    (LOGS / "subdir").mkdir()
    (LOGS / "subdir" / "x.jsonl").write_text("{}")

    assert "backtest_results" in maintenance.data_tables(conn) and "groups_config" not in maintenance.data_tables(conn)
    result = maintenance.reset_all_data(conn, str(LOGS), backup=False)
    assert conn.execute("SELECT COUNT(*) FROM backtest_results").fetchone()[0] == 0
    assert result["rows_deleted"]["backtest_results"] == 1
    print("PASS -- a table nobody told the code about is cleared too; groups_config never is")
    assert (LOGS / "notes.txt").exists() and (LOGS / "subdir" / "x.jsonl").exists()
    print("PASS -- only *.jsonl files directly in the log folder are removed; other files and folders are left alone")

    shutil.rmtree(LOGS)
    result = maintenance.reset_all_data(conn, str(LOGS), backup=False)
    assert result["log_files_removed"] == 0
    print("PASS -- a missing log folder is fine\n")
    conn.close()


def test_all_or_nothing():
    print("=== Part 4: all-or-nothing ===\n")
    import maintenance
    conn = fresh_env()
    populate(conn)
    before = counts(conn)
    # a trigger that makes clearing noise_log fail, after other tables were already cleared
    conn.execute("CREATE TRIGGER block_noise_delete BEFORE DELETE ON noise_log BEGIN SELECT RAISE(ABORT, 'boom'); END")
    conn.commit()
    try:
        maintenance.reset_all_data(conn, str(LOGS), backup=False)
        raise AssertionError("reset should have failed")
    except sqlite3.DatabaseError as e:
        assert "boom" in str(e)
    assert counts(conn) == before, f"a failed reset must delete nothing: {counts(conn)}"
    assert len(list(LOGS.glob("*.jsonl"))) == 2, "log files must be untouched when the database step fails"
    assert conn.execute("SELECT COUNT(*) FROM sqlite_sequence").fetchone()[0] > 0
    print("PASS -- when it fails part-way, no row, counter or log file has been removed\n")
    conn.close()


def test_rest():
    print("=== Part 5: REST endpoint ===\n")
    from fastapi.testclient import TestClient
    import db
    import jsonl_logger
    import backend_api

    conn = fresh_env()
    populate(conn)
    conn.close()

    original = db.get_connection
    patched = lambda path=None, shared_across_threads=False: original(TEST_DB, shared_across_threads)
    db.get_connection = patched
    backend_api.get_connection = patched
    jsonl_logger._log_dir = lambda: str(LOGS)

    client = TestClient(backend_api.app)
    check = sqlite3.connect(TEST_DB)
    before = counts(check)

    for body in ({}, {"confirm": ""}, {"confirm": "reset"}, {"confirm": "yes"}, {"backup": False}):
        r = client.post("/api/maintenance/reset", json=body)
        assert r.status_code == 400 and "RESET" in r.json()["detail"], (body, r.status_code, r.text)
    assert counts(check) == before
    print("PASS -- without the exact word RESET (missing, empty, wrong case, 'yes') nothing is deleted")

    evil = client.post("/api/maintenance/reset", json={"confirm": "RESET", "backup": False}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403, evil.status_code
    assert counts(check) == before
    print("PASS -- a request carrying another website's Origin is refused, even with the right word")

    # live feed: poller counters at their pre-reset values, a window open on /ws
    last_ids = {"signal_trade": 1, "analysis_entry": 1, "modification": 1, "alert_message": 2}
    backend_api.poll_state["last_ids"] = last_ids
    with client.websocket_connect("/ws") as ws:
        ok = client.post("/api/maintenance/reset", json={"confirm": "RESET", "backup": True},
                         headers={"Origin": "http://localhost:8000"})
        assert ok.status_code == 200, ok.text
        msg = ws.receive_json()
        assert msg == {"type": "data_reset"}, msg
    result = ok.json()
    assert result["groups_kept"] == 3 and result["total_rows"] == sum(before.values())
    assert result["backup"] and Path(result["backup"]["database"]).exists()
    print("PASS -- with the word and the app's own origin it clears everything and returns a summary")
    print("PASS -- every open window is told (a 'data_reset' event), so none keeps showing deleted data")

    assert counts(check) == {t: 0 for t in DATA}
    assert last_ids == {"signal_trade": 0, "analysis_entry": 0, "modification": 0, "alert_message": 0}, last_ids
    print("PASS -- the live-feed counters are zeroed")

    # the feature this protects: new rows after the reset still reach the screen
    check.execute("""INSERT INTO alert_messages (telegram_msg_id, group_id, group_name, received_at, media_type)
                     VALUES (7, -3, 'Chart Images', '2026-12-08T09:00:00', 'photo')""")
    check.commit()
    events = backend_api.check_for_updates(check, last_ids)
    assert [e["type"] for e in events] == ["new_alert_message"] and events[0]["data"]["id"] == 1, events
    print("PASS -- the first alert after a reset (id 1) is still pushed live (it would be silently lost if the counters were not zeroed)")

    stale = {"signal_trade": 1, "analysis_entry": 1, "modification": 1, "alert_message": 2}
    check.execute("""INSERT INTO alert_messages (telegram_msg_id, group_id, group_name, received_at, media_type)
                     VALUES (8, -3, 'Chart Images', '2026-12-08T09:01:00', 'photo')""")
    check.commit()
    assert backend_api.check_for_updates(check, stale) == [], "documents the bug the zeroing prevents"
    print("PASS -- confirmed: with stale counters a new row WOULD have been lost (so the zeroing matters)")

    groups = {g["group_id"]: g for g in client.get("/api/groups").json()}
    assert groups[-1]["sound"] == "siren" and groups[-2]["enabled"] == 0 and groups[-3]["role"] == "ALERT"
    print("PASS -- GET /api/groups still returns the groups with their settings\n")
    check.close()


def test_origin_check_elsewhere():
    print("=== Part 6: origin check protects the other state-changing endpoints ===\n")
    from fastapi.testclient import TestClient
    import backend_api
    client = TestClient(backend_api.app)
    evil = {"Origin": "https://evil.example"}
    good = {"Origin": "http://127.0.0.1:8000"}

    r = client.post("/api/groups", json={"group_id": -77, "group_name": "Injected", "role": "SIGNAL"}, headers=evil)
    assert r.status_code == 403
    assert client.patch("/api/groups/-3", json={"enabled": False}, headers=evil).status_code == 403
    assert client.delete("/api/groups/-3", headers=evil).status_code == 403
    assert client.post("/api/telegram/logout", json={}, headers=evil).status_code == 403
    assert client.post("/api/groups/bulk", json={"groups": []}, headers=evil).status_code == 403
    ids = [g["group_id"] for g in client.get("/api/groups").json()]
    assert -77 not in ids and -3 in ids
    print("PASS -- another website cannot add, change or delete groups, bulk-add, or log the picker out")

    assert client.post("/api/groups/bulk", json={"groups": []}, headers=good).status_code == 400   # reaches the endpoint (empty list rejected)
    assert client.post("/api/groups/bulk", json={"groups": []}).status_code == 400                 # no Origin (curl) also reaches it
    assert client.get("/api/groups", headers=evil).status_code == 200                              # reads aren't blocked here (CORS stops them being read)
    print("PASS -- the app's own origin, and tools with no Origin header, still work\n")


if __name__ == "__main__":
    try:
        test_clears_everything_but_groups()
        test_backup()
        test_generic_and_logs()
        test_all_or_nothing()
        test_rest()
        test_origin_check_elsewhere()
        print("All clear-all-data tests passed.")
    finally:
        if WORK.exists():
            shutil.rmtree(WORK, ignore_errors=True)
