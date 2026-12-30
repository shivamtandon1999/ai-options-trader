"""
Tests the per-group notification sounds and the "Add new group" window's
backend, with no Telegram connection and no Ollama needed. Telegram is
replaced by a fake client that behaves like Telethon's (same method names,
same error classes), so the real login/listing logic in telegram_picker.py
is what runs.

  Part 1: the sound ids the backend accepts match the sound bank in
          frontend/index.html exactly (they live in two places, so this
          guards against drift).
  Part 2: sound on groups -- add, change, validation, and the bulk-add
          endpoint (atomic: one bad row adds nothing).
  Part 3: migrate_add_group_sound.py on an OLD database, and that it plays
          well with migrate_add_alert_role.py in either order.
  Part 4: the startup schema check names the exact command to run.
  Part 5: Telegram login + chat list, end to end through the REST API:
          phone -> code -> optional 2-step password -> table of chats ->
          logout. Includes wrong code / wrong password / flood-wait cases.
  Part 6: the picker has its own session, never the listener's.
  Part 7: other websites cannot read the API from a browser (CORS).
  Part 8: Telegram unreachable (offline / VPN / blocked) fails fast with a
          clear message instead of hanging the window.

Run: python test_group_sounds_and_picker.py
"""
import asyncio
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

TEST_DB = "test_group_sounds.db"


def fresh_db(path=TEST_DB):
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path)
    conn.executescript(open("schema.sql").read())
    conn.commit()
    return conn


def patch_backend_db():
    import db
    original = db.get_connection

    def patched(path=None, shared_across_threads=False):
        return original(TEST_DB, shared_across_threads)

    db.get_connection = patched
    import backend_api
    backend_api.get_connection = patched
    return backend_api


# ---------------------------------------------------------------------
def test_sound_ids_match_frontend():
    print("=== Part 1: sound ids match frontend/index.html ===\n")
    import backend_api
    html = open("frontend/index.html", encoding="utf-8").read()
    m = re.search(r"const SOUND_ORDER = \[(.*?)\];", html, re.S)
    assert m, "SOUND_ORDER not found in frontend/index.html"
    frontend_ids = set(re.findall(r"'([a-z_]+)'", m.group(1)))
    # every id listed in SOUND_ORDER must also be defined in SOUNDS
    for sid in frontend_ids:
        assert re.search(rf"\b{sid}: \{{label:", html), f"{sid} is in SOUND_ORDER but has no SOUNDS entry"
    assert frontend_ids | {"none"} == backend_api.VALID_SOUNDS, (
        f"backend-only: {backend_api.VALID_SOUNDS - frontend_ids - {'none'}}, frontend-only: {frontend_ids - backend_api.VALID_SOUNDS}")
    assert 5 <= len(frontend_ids) <= 10, f"expected 5-10 sounds, found {len(frontend_ids)}"
    loud = re.findall(r"loud: true", html)
    assert len(loud) >= 2, "expected at least two loud sounds"
    print(f"PASS -- {len(frontend_ids)} sounds ({len(loud)} loud) defined in the page; backend accepts exactly those plus 'none'\n")


def test_sound_api():
    print("=== Part 2: sound on groups + bulk add ===\n")
    from fastapi.testclient import TestClient
    fresh_db().close()
    backend_api = patch_backend_db()
    client = TestClient(backend_api.app)

    r = client.post("/api/groups", json={"group_id": -1, "group_name": "G1", "role": "SIGNAL"})
    assert r.status_code == 200
    assert client.get("/api/groups").json()[0]["sound"] == "classic"
    print("PASS -- a group added without a sound defaults to 'classic'")

    r = client.post("/api/groups", json={"group_id": -2, "group_name": "G2", "role": "ALERT", "sound": "siren"})
    assert r.status_code == 200
    got = {g["group_id"]: g for g in client.get("/api/groups").json()}
    assert got[-2]["sound"] == "siren"
    print("PASS -- a group can be added with a chosen sound")

    assert client.patch("/api/groups/-1", json={"sound": "air_horn"}).status_code == 200
    got = {g["group_id"]: g for g in client.get("/api/groups").json()}
    assert got[-1]["sound"] == "air_horn" and got[-1]["role"] == "SIGNAL"
    print("PASS -- PATCH changes just the sound, leaving the role alone")

    assert client.patch("/api/groups/-1", json={"sound": "none"}).status_code == 200
    assert client.patch("/api/groups/-1", json={"sound": "dubstep"}).status_code == 400
    assert client.post("/api/groups", json={"group_id": -9, "group_name": "X", "role": "SIGNAL", "sound": "dubstep"}).status_code == 400
    print("PASS -- 'none' is accepted; an unknown sound is rejected with 400")

    # bulk add
    payload = {"groups": [
        {"group_id": -101, "group_name": "Bulk A", "role": "SIGNAL", "sound": "klaxon"},
        {"group_id": -102, "group_name": "Bulk B", "role": "ANALYSIS", "sound": "none"},
        {"group_id": -103, "group_name": "Bulk C", "role": "ALERT", "sound": "red_alert"},
    ]}
    r = client.post("/api/groups/bulk", json=payload)
    assert r.status_code == 200 and r.json()["added"] == 3, r.text
    got = {g["group_id"]: g for g in client.get("/api/groups").json()}
    assert (got[-101]["role"], got[-101]["sound"]) == ("SIGNAL", "klaxon")
    assert (got[-102]["role"], got[-102]["sound"]) == ("ANALYSIS", "none")
    assert (got[-103]["role"], got[-103]["sound"]) == ("ALERT", "red_alert")
    assert all(got[i]["enabled"] == 1 for i in (-101, -102, -103))
    print("PASS -- bulk add stores every group with its own role and sound, all enabled")

    before = len(client.get("/api/groups").json())
    bad = {"groups": [
        {"group_id": -201, "group_name": "Fine", "role": "SIGNAL", "sound": "classic"},
        {"group_id": -202, "group_name": "Bad sound", "role": "SIGNAL", "sound": "dubstep"},
    ]}
    assert client.post("/api/groups/bulk", json=bad).status_code == 400
    bad_role = {"groups": [{"group_id": -203, "group_name": "Bad role", "role": "NOPE", "sound": "classic"}]}
    assert client.post("/api/groups/bulk", json=bad_role).status_code == 400
    assert len(client.get("/api/groups").json()) == before
    print("PASS -- one invalid row rejects the whole bulk request; nothing is half-added")

    assert client.post("/api/groups/bulk", json={"groups": []}).status_code == 400
    print("PASS -- an empty selection is rejected\n")
    os.remove(TEST_DB)


def test_migrations():
    print("=== Part 3: migrate_add_group_sound.py ===\n")
    old = "test_sound_migration.db"

    def old_db(with_alert_check=False):
        if os.path.exists(old):
            os.remove(old)
        c = sqlite3.connect(old)
        roles = "'SIGNAL', 'ANALYSIS', 'BOTH', 'ALERT'" if with_alert_check else "'SIGNAL', 'ANALYSIS', 'BOTH'"
        c.executescript(f"""
            CREATE TABLE groups_config (
                group_id INTEGER PRIMARY KEY, group_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ({roles})),
                enabled INTEGER NOT NULL DEFAULT 1, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            INSERT INTO groups_config (group_id, group_name, role, enabled) VALUES
                (-11, 'Old Signal', 'SIGNAL', 1), (-12, 'Old Analysis', 'ANALYSIS', 0), (-13, 'Old Both', 'BOTH', 1);
        """)
        c.commit()
        c.close()

    def run(script):
        res = subprocess.run([sys.executable, script, old], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
        return res.stdout

    old_db()
    run("migrate_add_group_sound.py")
    run("migrate_add_group_sound.py")   # re-run is safe
    c = sqlite3.connect(old)
    rows = {r[0]: r[1:] for r in c.execute("SELECT group_id, role, sound, enabled FROM groups_config")}
    assert rows == {-11: ("SIGNAL", "classic", 1), -12: ("ANALYSIS", "none", 0), -13: ("BOTH", "classic", 1)}, rows
    c.close()
    print("PASS -- existing groups keep today's behaviour: Analysis silent, the rest 'classic'; re-run is a no-op")

    # Order A: alert migration first, then sound.
    old_db()
    run("migrate_add_alert_role.py"); run("migrate_add_group_sound.py")
    c = sqlite3.connect(old)
    assert c.execute("SELECT sound FROM groups_config WHERE group_id = -12").fetchone()[0] == "none"
    c.execute("INSERT INTO groups_config (group_id, group_name, role, sound) VALUES (-14, 'New', 'ALERT', 'siren')")
    c.close()
    print("PASS -- alert migration then sound migration: both features work")

    # Order B: sound first, then alert -- the alert rebuild must NOT drop the sound column.
    old_db()
    run("migrate_add_group_sound.py")
    c = sqlite3.connect(old)
    c.execute("UPDATE groups_config SET sound = 'bell' WHERE group_id = -11")
    c.commit(); c.close()
    run("migrate_add_alert_role.py")
    c = sqlite3.connect(old)
    rows = {r[0]: r[1] for r in c.execute("SELECT group_id, sound FROM groups_config")}
    assert rows == {-11: "bell", -12: "none", -13: "classic"}, rows
    c.execute("INSERT INTO groups_config (group_id, group_name, role, sound) VALUES (-14, 'New', 'ALERT', 'siren')")
    c.close()
    print("PASS -- sound migration then alert migration: chosen sounds survive the table rebuild\n")
    os.remove(old)


def test_schema_check():
    print("=== Part 4: startup schema check ===\n")
    import backend_api
    fresh = sqlite3.connect(":memory:")
    fresh.executescript(open("schema.sql").read())
    assert backend_api.schema_problems(fresh) == []
    print("PASS -- a fresh database reports no problems")

    legacy = sqlite3.connect(":memory:")
    legacy.executescript("""
        CREATE TABLE groups_config (group_id INTEGER PRIMARY KEY, group_name TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('SIGNAL','ANALYSIS','BOTH')),
            enabled INTEGER NOT NULL DEFAULT 1, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);""")
    problems = " | ".join(backend_api.schema_problems(legacy))
    assert "migrate_add_alert_role.py" in problems and "migrate_add_group_sound.py" in problems, problems
    print("PASS -- an old database is told to run migrate_add_alert_role.py and migrate_add_group_sound.py\n")


# ---------------------------------------------------------------------
class FakeTelegramClient:
    """Same method names and error classes as Telethon's TelegramClient."""
    CODE = "12345"
    PASSWORD = "hunter2"

    def __init__(self, two_step=False, flood_seconds=None):
        from telethon import errors
        self.errors = errors
        self.two_step = two_step
        self.flood_seconds = flood_seconds
        self.connected = False
        self.authorized = False
        self.logged_out = False
        self.connect_calls = 0
        self._pending_password = False

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True
        self.connect_calls += 1

    async def disconnect(self):
        self.connected = False

    async def is_user_authorized(self):
        return self.authorized

    async def send_code_request(self, phone):
        if self.flood_seconds:
            raise self.errors.FloodWaitError(request=None, capture=self.flood_seconds)
        if phone == "+10000000000":
            raise self.errors.PhoneNumberInvalidError(request=None)
        return SimpleNamespace(phone_code_hash="hash123", type=type("SentCodeTypeApp", (), {})())

    async def sign_in(self, phone=None, code=None, *, password=None, phone_code_hash=None):
        if password is not None:
            if password != self.PASSWORD:
                raise self.errors.PasswordHashInvalidError(request=None)
            self.authorized = True
            return SimpleNamespace()
        assert phone_code_hash == "hash123", "the code hash from send_code must be passed to sign_in"
        if code != self.CODE:
            raise self.errors.PhoneCodeInvalidError(request=None)
        if self.two_step:
            raise self.errors.SessionPasswordNeededError(request=None)
        self.authorized = True
        return SimpleNamespace()

    async def get_me(self):
        return SimpleNamespace(first_name="Asha", last_name="Rao", phone="919876543210", is_self=True)

    async def get_dialogs(self):
        now = datetime(2026, 12, 6, 14, 32, tzinfo=timezone.utc)
        user_entity = lambda **kw: SimpleNamespace(is_self=kw.get("is_self", False), bot=kw.get("bot", False))
        return [
            SimpleNamespace(id=-1001000000002, name="Example Analysis Group", is_user=False, is_group=True, is_channel=True,
                            entity=SimpleNamespace(participants_count=812), date=now, archived=False),
            SimpleNamespace(id=-1001111111111, name="Chart Images", is_user=False, is_group=True, is_channel=True,
                            entity=SimpleNamespace(participants_count=95), date=now, archived=False),
            SimpleNamespace(id=-1002222222222, name="Market News", is_user=False, is_group=False, is_channel=True,
                            entity=SimpleNamespace(participants_count=None), date=now, archived=True),
            SimpleNamespace(id=555, name="Asha Rao", is_user=True, is_group=False, is_channel=False,
                            entity=user_entity(is_self=True), date=now, archived=False),
            SimpleNamespace(id=777, name="Ravi", is_user=True, is_group=False, is_channel=False,
                            entity=user_entity(), date=now, archived=False),
            SimpleNamespace(id=888, name="BotFather", is_user=True, is_group=False, is_channel=False,
                            entity=user_entity(bot=True), date=None, archived=False),
        ]

    async def log_out(self):
        self.logged_out = True
        self.authorized = False


def test_picker_flow():
    print("=== Part 5: Telegram login + chat list (fake Telethon client) ===\n")
    from fastapi.testclient import TestClient
    import telegram_picker as tp

    conn = fresh_db()
    conn.execute("INSERT INTO groups_config (group_id, group_name, role, sound) VALUES (-1001000000002, 'Example Analysis Group', 'ANALYSIS', 'none')")
    conn.commit(); conn.close()
    backend_api = patch_backend_db()

    session_base = os.path.abspath("test_picker_session")
    for suf in (".session", ".session-journal"):
        open(session_base + suf, "w").write("x")

    def use(fake):
        backend_api.picker = tp.TelegramPicker(client_factory=lambda: fake, session_path=session_base)
        return TestClient(backend_api.app)

    # ---- happy path, no 2-step ----
    fake = FakeTelegramClient()
    c = use(fake)
    assert c.get("/api/telegram/status").json()["state"] == "logged_out"
    print("PASS -- status starts as logged_out")

    r = c.post("/api/telegram/send_code", json={"phone": "98765 43210"})
    assert r.status_code == 400 and "country code" in r.json()["detail"], r.text
    r = c.post("/api/telegram/send_code", json={"phone": "+10000000000"})
    assert r.status_code == 400 and "not valid" in r.json()["detail"], r.text
    print("PASS -- a number without a country code, and one Telegram rejects, give clear messages")

    r = c.post("/api/telegram/verify_code", json={"code": "12345"})
    assert r.status_code == 400 and "code first" in r.json()["detail"].lower()
    print("PASS -- verifying before requesting a code is refused")

    r = c.post("/api/telegram/send_code", json={"phone": "+91 98765-43210"})
    d = r.json()
    assert r.status_code == 200 and d["state"] == "awaiting_code" and d["phone"] == "+919876543210", d
    assert "Telegram app" in d["delivery"], d
    print("PASS -- send_code normalises the number and says where the code went")

    assert c.get("/api/telegram/status").json()["state"] == "awaiting_code"
    r = c.post("/api/telegram/verify_code", json={"code": "00000"})
    assert r.status_code == 400 and "wrong" in r.json()["detail"], r.text
    print("PASS -- a wrong code gives a clear error and stays on the code step")

    r = c.post("/api/telegram/verify_code", json={"code": " 12 345 "})
    d = r.json()
    assert r.status_code == 200 and d["state"] == "authorized", d
    assert d["name"] == "Asha Rao" and d["phone"] == "+919876543210", d
    print("PASS -- the right code logs in (spaces in the code are ignored)")

    r = c.get("/api/telegram/dialogs")
    assert r.status_code == 200
    rows = {x["id"]: x for x in r.json()}
    assert rows[-1001000000002]["type"] == "Group" and rows[-1001000000002]["members"] == 812
    assert rows[-1001000000002]["added_role"] == "ANALYSIS", "already-monitored groups are flagged"
    assert rows[-1001111111111]["added_role"] is None
    assert rows[-1002222222222]["type"] == "Channel" and rows[-1002222222222]["members"] is None
    assert rows[-1002222222222]["archived"] is True
    assert rows[555]["type"] == "Saved Messages" and rows[555]["name"] == "Saved Messages"
    assert rows[777]["type"] == "Private chat" and rows[888]["type"] == "Bot"
    assert rows[888]["last_activity"] is None and rows[-1001111111111]["last_activity"].startswith("2026-12-06T14:32")
    print("PASS -- chat list: groups, channels, Saved Messages, private chats and bots are told apart")
    print("PASS -- members, last activity and archived are reported; already-monitored groups are flagged")
    assert fake.connected is False
    print("PASS -- the connection to Telegram is closed again after the list is read")

    # ---- logout ----
    r = c.post("/api/telegram/logout", json={})
    assert r.status_code == 200 and r.json()["state"] == "logged_out"
    assert fake.logged_out is True
    assert not os.path.exists(session_base + ".session") and not os.path.exists(session_base + ".session-journal")
    r = c.get("/api/telegram/dialogs")
    assert r.status_code == 401, f"after logout the chat list must require a new login, got {r.status_code}"
    print("PASS -- logout ends the Telegram login and deletes the picker's session file")

    # ---- dialogs while logged out ----
    c = use(FakeTelegramClient())
    r = c.get("/api/telegram/dialogs")
    assert r.status_code == 401 and "log in" in r.json()["detail"].lower(), r.text
    print("PASS -- asking for chats while logged out returns 401, not a crash")

    # ---- 2-step verification path ----
    fake2 = FakeTelegramClient(two_step=True)
    c = use(fake2)
    c.post("/api/telegram/send_code", json={"phone": "+919876543210"})
    r = c.post("/api/telegram/verify_code", json={"code": "12345"})
    assert r.json()["state"] == "awaiting_password", r.text
    assert c.get("/api/telegram/status").json()["state"] == "awaiting_password"
    r = c.post("/api/telegram/verify_password", json={"password": "nope"})
    assert r.status_code == 400 and "password is wrong" in r.json()["detail"], r.text
    r = c.post("/api/telegram/verify_password", json={"password": "hunter2"})
    assert r.status_code == 200 and r.json()["state"] == "authorized", r.text
    print("PASS -- two-step verification: asked for, wrong password rejected, right one logs in")

    # ---- start over ----
    c = use(FakeTelegramClient())
    c.post("/api/telegram/send_code", json={"phone": "+919876543210"})
    assert c.post("/api/telegram/cancel", json={}).json()["state"] == "logged_out"
    assert c.get("/api/telegram/status").json()["state"] == "logged_out"
    print("PASS -- 'use a different number' resets the login")

    # ---- flood wait ----
    c = use(FakeTelegramClient(flood_seconds=45))
    r = c.post("/api/telegram/send_code", json={"phone": "+919876543210"})
    assert r.status_code == 429 and "45 seconds" in r.json()["detail"], r.text
    print("PASS -- Telegram's flood-wait is reported with the number of seconds\n")

    for suf in (".session", ".session-journal"):
        try: os.remove(session_base + suf)
        except OSError: pass
    os.remove(TEST_DB)


def test_session_is_separate():
    print("=== Part 6: the picker never touches the listener's session ===\n")
    import telegram_picker as tp
    import telegram_listener as tl
    assert os.path.basename(tp.SESSION_PATH) == "group_picker"
    assert os.path.basename(tp.SESSION_PATH) != tl.SESSION_NAME
    print(f"PASS -- picker session is 'group_picker', listener session is '{tl.SESSION_NAME}'\n")


def test_cors_locked_down():
    print("=== Part 7: CORS ===\n")
    from fastapi.testclient import TestClient
    fresh_db().close()
    backend_api = patch_backend_db()
    c = TestClient(backend_api.app)

    evil = c.get("/api/groups", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in {k.lower() for k in evil.headers}, dict(evil.headers)
    print("PASS -- a response to another website's origin carries no CORS permission (browser blocks reading it)")

    pre = c.options("/api/telegram/send_code", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type"})
    assert pre.status_code == 400 or "access-control-allow-origin" not in {k.lower() for k in pre.headers}, dict(pre.headers)
    print("PASS -- another website's preflight for a login POST is refused")

    for origin in ("http://localhost:8000", "http://127.0.0.1:8000"):
        ok = c.get("/api/groups", headers={"Origin": origin})
        assert ok.headers.get("access-control-allow-origin") == origin, (origin, dict(ok.headers))
    print("PASS -- the app's own addresses (localhost / 127.0.0.1 :8000) are allowed\n")
    os.remove(TEST_DB)


def test_unreachable_telegram():
    print("=== Part 8: Telegram unreachable ===\n")
    import time
    from fastapi.testclient import TestClient
    import telegram_picker as tp

    fresh_db().close()
    backend_api = patch_backend_db()
    session_base = os.path.abspath("test_picker_session2")

    class HangingClient(FakeTelegramClient):
        async def connect(self):
            await asyncio.sleep(999)      # a connection attempt that never completes

    class RefusedClient(FakeTelegramClient):
        async def connect(self):
            raise ConnectionError("Connection to Telegram failed 2 time(s)")

    class DroppedClient(FakeTelegramClient):
        async def connect(self):
            # what a connection cut mid-handshake looks like to asyncio
            raise asyncio.IncompleteReadError(b"x" * 133, 1347703872)

    made = []

    def factory_for(cls):
        def make():
            made.append(cls())
            return made[-1]
        return make

    old_timeout = tp.CONNECT_TIMEOUT
    tp.CONNECT_TIMEOUT = 0.4
    try:
        for cls, label in ((HangingClient, "a connection that hangs"), (RefusedClient, "a refused connection"),
                           (DroppedClient, "a connection cut mid-handshake")):
            made.clear()
            backend_api.picker = tp.TelegramPicker(client_factory=factory_for(cls), session_path=session_base)
            c = TestClient(backend_api.app)
            for call, path, body in (("status", "/api/telegram/status", None),
                                     ("send_code", "/api/telegram/send_code", {"phone": "+919876543210"}),
                                     ("dialogs", "/api/telegram/dialogs", None)):
                t0 = time.time()
                r = c.get(path) if body is None else c.post(path, json=body)
                took = time.time() - t0
                assert r.status_code == 504, (label, call, r.status_code, r.text)
                assert "Could not reach Telegram" in r.json()["detail"], r.text
                assert took < 3, f"{label}/{call} took {took:.1f}s -- should fail fast"
            assert len(made) == 3, "each failed attempt must discard the broken client and start clean"
            print(f"PASS -- {label}: status, send code and chat list all fail in under 3s with a clear 504 message")
    finally:
        tp.CONNECT_TIMEOUT = old_timeout

    # logout while offline still cleans up locally, quickly
    for suf in (".session", ".session-journal"):
        open(session_base + suf, "w").write("x")
    backend_api.picker = tp.TelegramPicker(client_factory=factory_for(RefusedClient), session_path=session_base)
    c = TestClient(backend_api.app)
    c.get("/api/telegram/status")          # creates a (broken) client
    t0 = time.time()
    r = c.post("/api/telegram/logout", json={})
    assert r.status_code == 200 and time.time() - t0 < 10
    assert not os.path.exists(session_base + ".session")
    print("PASS -- logging out while offline still deletes the local session file, without hanging\n")
    os.remove(TEST_DB)


if __name__ == "__main__":
    test_sound_ids_match_frontend()
    test_sound_api()
    test_migrations()
    test_schema_check()
    test_picker_flow()
    test_session_is_separate()
    test_cors_locked_down()
    test_unreachable_telegram()
    print("All group sound and picker tests passed.")
