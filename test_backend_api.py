"""
Tests backend_api.py in three parts, none needing a live running server
or Ollama:

  Part 1: the pure polling logic (check_for_updates) -- directly, with
          a real test database, no async/WebSocket machinery involved.
  Part 2: REST endpoints, via FastAPI's TestClient (runs the app
          in-process).
  Part 3: WebSocket connectivity, via TestClient's WebSocket support.

Run: python test_backend_api.py
"""
import os
import sqlite3

TEST_DB = "test_backend_api.db"


def fresh_db():
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)
    conn = sqlite3.connect(TEST_DB)
    conn.executescript(open("schema.sql").read())
    conn.commit()
    return conn


def test_check_for_updates():
    print("=== Part 1: polling logic (check_for_updates) ===\n")
    from backend_api import check_for_updates

    conn = fresh_db()
    last_ids = {"signal_trade": 0, "analysis_entry": 0, "modification": 0}

    # Nothing yet -- should return no events.
    events = check_for_updates(conn, last_ids)
    assert events == [], f"Expected no events on empty DB, got {events}"
    print("PASS -- no events when nothing has changed")

    # Insert a trade directly (bypassing message_processor -- this test
    # is about the polling logic, not the write path, which is already
    # tested elsewhere).
    conn.execute(
        """INSERT INTO messages (telegram_msg_id, group_id, group_name, group_role, received_at, raw_text, classification)
           VALUES (1, -1, 'Test Group', 'SIGNAL', '2026-09-17T10:00:00', 'test', 'TRADE')"""
    )
    conn.execute(
        """INSERT INTO signal_trades (source_msg_id, group_name, instrument, strike, option_type, entry, sl, target, posted_at)
           VALUES (1, 'Test Group', 'NIFTY', 24500, 'CE', 145, 120, '190', '2026-09-17T10:00:00')"""
    )
    conn.commit()

    events = check_for_updates(conn, last_ids)
    assert len(events) == 1, f"Expected 1 event, got {len(events)}"
    assert events[0]["type"] == "new_signal_trade"
    assert events[0]["data"]["instrument"] == "NIFTY"
    assert last_ids["signal_trade"] == 1, "last_ids should have advanced"
    print("PASS -- new trade correctly detected as an event")

    # Calling again immediately (nothing new since) should return nothing.
    events_again = check_for_updates(conn, last_ids)
    assert events_again == [], f"Expected no new events on second call, got {events_again}"
    print("PASS -- no duplicate events on repeated calls\n")

    conn.close()
    os.remove(TEST_DB)


def test_rest_endpoints():
    print("=== Part 2: REST endpoints (FastAPI TestClient) ===\n")
    from fastapi.testclient import TestClient

    fresh_db().close()

    import db
    original_get_connection = db.get_connection

    def patched_get_connection(path=None, shared_across_threads=False):
        return original_get_connection(TEST_DB, shared_across_threads)

    db.get_connection = patched_get_connection

    import backend_api
    backend_api.get_connection = patched_get_connection

    client = TestClient(backend_api.app)

    # No groups yet.
    resp = client.get("/api/groups")
    assert resp.status_code == 200
    assert resp.json() == []
    print("PASS -- GET /api/groups returns empty list on a fresh DB")

    # Add a group.
    resp = client.post("/api/groups", json={"group_id": -100, "group_name": "Test Group", "role": "SIGNAL"})
    assert resp.status_code == 200
    print("PASS -- POST /api/groups accepted")

    resp = client.get("/api/groups")
    groups = resp.json()
    assert len(groups) == 1 and groups[0]["group_name"] == "Test Group"
    print("PASS -- GET /api/groups reflects the newly added group")

    # Update it.
    resp = client.patch("/api/groups/-100", json={"enabled": False})
    assert resp.status_code == 200
    resp = client.get("/api/groups")
    assert resp.json()[0]["enabled"] == 0
    print("PASS -- PATCH /api/groups/{id} correctly disabled the group")

    # signal_trades endpoint on an empty table.
    resp = client.get("/api/signal_trades")
    assert resp.status_code == 200 and resp.json() == []
    print("PASS -- GET /api/signal_trades returns empty list correctly\n")

    os.remove(TEST_DB)


def test_websocket():
    print("=== Part 3: WebSocket connectivity ===\n")
    from fastapi.testclient import TestClient

    fresh_db().close()
    import db
    original_get_connection = db.get_connection

    def patched_get_connection(path=None, shared_across_threads=False):
        return original_get_connection(TEST_DB, shared_across_threads)

    db.get_connection = patched_get_connection

    import backend_api
    backend_api.get_connection = patched_get_connection

    client = TestClient(backend_api.app)

    with client.websocket_connect("/ws") as websocket:
        print("PASS -- WebSocket connection accepted")
        # Not testing the live poll loop's timing here (that's inherently
        # async/real-time and covered by Part 1's direct logic test
        # instead) -- just that the endpoint itself accepts connections
        # without erroring.

    os.remove(TEST_DB)
    print("PASS -- WebSocket connection closed cleanly\n")


if __name__ == "__main__":
    test_check_for_updates()
    test_rest_endpoints()
    test_websocket()
    print("All backend API tests passed.")
