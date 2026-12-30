"""
Backend API + WebSocket live push -- component 4.

Serves REST endpoints for the frontend to read groups_config,
signal_trades, and analysis_entries, and to manage which groups are
watched (the settings panel writes through here). Pushes live updates
over a WebSocket whenever telegram_listener.py (a separate process)
writes new data.

Deliberately a SEPARATE process from telegram_listener.py, not merged
into it -- they're loosely coupled through the shared SQLite database
(safe under WAL mode) rather than sharing a process/event loop. This
keeps each independently testable and restartable, and avoids merging
two already-complex async systems (Telethon's client + FastAPI/uvicorn)
into one.

Since the listener does UPDATEs (not just INSERTs) when a trade gets
edited or cancelled, and simple "new row" polling can't see an UPDATE to
an already-seen row, live-update detection uses two different polling
sources:
  - New rows in signal_trades / analysis_entries -> "new" events.
  - New rows in message_modifications (already inserted once per edit or
    cancellation, by design) -> "modified" events, telling the frontend
    which row to re-fetch rather than replaying the diff itself.
  - New rows in alert_messages (notify-only ALERT groups) ->
    "new_alert_message" events.

Run:
    uvicorn backend_api:app --reload
"""
import asyncio
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import jsonl_logger
import maintenance
from db import get_connection
from telegram_picker import PickerError, picker

POLL_INTERVAL_SECONDS = 1.5

# Messages are stored in UTC (Telethon's message.date). The panel only
# ever shows today's activity -- filtering compares dates after shifting
# to IST (+5:30), not the server's raw UTC date, so the day boundary
# lands where the person actually is, not where the process happens to
# be running.
def _today_ist_filter(column: str) -> str:
    return f"date(datetime({column}, '+5 hours', '+30 minutes')) = date(datetime('now', '+5 hours', '+30 minutes'))"


TODAY_IST_FILTER = _today_ist_filter("posted_at")
TODAY_IST_FILTER_RECEIVED = _today_ist_filter("received_at")   # alert_messages uses received_at
VALID_ROLES = {"SIGNAL", "ANALYSIS", "BOTH", "ALERT"}
# Must match the sound ids in frontend/index.html (SOUND_ORDER) plus 'none';
# test_group_sounds_and_picker.py fails if the two ever drift apart.
VALID_SOUNDS = {
    "none", "classic", "chime", "double_beep", "bell", "alarm_clock",
    "fanfare", "siren", "air_horn", "klaxon", "red_alert",
}
FRONTEND_PATH = Path(__file__).parent / "frontend" / "index.html"


# ---------------------------------------------------------------
# WebSocket connection management
# ---------------------------------------------------------------
class ConnectionManager:
    def __init__(self):
        self.active: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active:
            self.active.remove(websocket)

    async def broadcast(self, message: dict):
        dead = []
        for ws in self.active:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()


# ---------------------------------------------------------------
# Polling: pure, testable core (check_for_updates) + the async loop
# that actually runs it on a timer and broadcasts what it finds.
# ---------------------------------------------------------------
def _row_to_dict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


def check_for_updates(conn: sqlite3.Connection, last_ids: dict) -> List[dict]:
    """
    Given a connection and a dict of last-seen IDs (mutated in place as
    new rows are found), returns the list of new events since last call.
    Pure enough to unit-test directly without any async/WebSocket setup.
    """
    conn.row_factory = sqlite3.Row
    events = []

    new_trades = conn.execute(
        "SELECT * FROM signal_trades WHERE id > ? ORDER BY id ASC",
        (last_ids["signal_trade"],),
    ).fetchall()
    for row in new_trades:
        events.append({"type": "new_signal_trade", "data": _row_to_dict(row)})
        last_ids["signal_trade"] = max(last_ids["signal_trade"], row["id"])

    new_analysis = conn.execute(
        "SELECT * FROM analysis_entries WHERE id > ? ORDER BY id ASC",
        (last_ids["analysis_entry"],),
    ).fetchall()
    for row in new_analysis:
        events.append({"type": "new_analysis_entry", "data": _row_to_dict(row)})
        last_ids["analysis_entry"] = max(last_ids["analysis_entry"], row["id"])

    new_mods = conn.execute(
        "SELECT * FROM message_modifications WHERE id > ? ORDER BY id ASC",
        (last_ids["modification"],),
    ).fetchall()
    for row in new_mods:
        events.append({"type": "trade_modified", "data": _row_to_dict(row)})
        last_ids["modification"] = max(last_ids["modification"], row["id"])

    # ALERT groups. Guarded so a database that hasn't had
    # migrate_add_alert_role.py run yet can't break the three event
    # sources above -- an exception here would otherwise discard events
    # already collected in this call.
    last_ids.setdefault("alert_message", 0)
    try:
        new_alerts = conn.execute(
            "SELECT * FROM alert_messages WHERE id > ? ORDER BY id ASC",
            (last_ids["alert_message"],),
        ).fetchall()
    except sqlite3.OperationalError:
        new_alerts = []
    for row in new_alerts:
        events.append({"type": "new_alert_message", "data": _row_to_dict(row)})
        last_ids["alert_message"] = max(last_ids["alert_message"], row["id"])

    return events


def _initial_last_ids(conn: sqlite3.Connection) -> dict:
    """Start from the current max IDs so a restart doesn't replay all history."""
    try:
        alert_max = conn.execute("SELECT COALESCE(MAX(id), 0) FROM alert_messages").fetchone()[0]
    except sqlite3.OperationalError:
        alert_max = 0   # table not created yet (migration not run)
    return {
        "signal_trade": conn.execute("SELECT COALESCE(MAX(id), 0) FROM signal_trades").fetchone()[0],
        "analysis_entry": conn.execute("SELECT COALESCE(MAX(id), 0) FROM analysis_entries").fetchone()[0],
        "modification": conn.execute("SELECT COALESCE(MAX(id), 0) FROM message_modifications").fetchone()[0],
        "alert_message": alert_max,
    }


# The poller's "highest row id already pushed" counters, exposed so that
# "Clear all data" can zero them. Row ids restart at 1 after a reset; if the
# poller kept its old, higher numbers it would treat every new trade/alert
# as already seen and never push it to the screen.
poll_state = {"last_ids": None}


async def poll_loop():
    conn = get_connection()
    last_ids = _initial_last_ids(conn)
    poll_state["last_ids"] = last_ids

    while True:
        try:
            events = check_for_updates(conn, last_ids)
            for event in events:
                await manager.broadcast(event)
        except Exception as e:
            print(f"Polling error: {e}")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


def schema_problems(conn: sqlite3.Connection) -> List[str]:
    """What a database made before the ALERT / sound features is missing,
    each with the exact command that fixes it. Empty list = up to date."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='groups_config'").fetchone()
    if row is None:
        return ["groups_config table is missing -- run: python create_database.py"]
    problems = []
    has_alert_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_messages'"
    ).fetchone()
    if "'ALERT'" not in row[0] or not has_alert_table:
        problems.append("ALERT groups are not supported by this database -- run: python migrate_add_alert_role.py")
    columns = [r[1] for r in conn.execute("PRAGMA table_info(groups_config)").fetchall()]
    if "sound" not in columns:
        problems.append("per-group sounds are not supported by this database -- run: python migrate_add_group_sound.py")
    return problems


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        check_conn = get_connection()
        for problem in schema_problems(check_conn):
            print(f"\n  !! DATABASE OUT OF DATE: {problem}\n")
        check_conn.close()
    except Exception as e:
        print(f"Could not check the database schema: {e}")
    task = asyncio.create_task(poll_loop())
    yield
    task.cancel()
    await picker.close()


app = FastAPI(title="Trade Dashboard API", lifespan=lifespan)

# Locked to the app's own address. The page is served by this same server,
# so its own requests are same-origin and need no CORS at all; this only
# allows the local dev case of opening the page via localhost vs 127.0.0.1.
# It used to be "*", which was harmless while the API only held trade data --
# but the Telegram endpoints below can list your chats, and "*" would let
# ANY website open in your browser read that list while the app is running.
ALLOWED_ORIGINS = ["http://localhost:8000", "http://127.0.0.1:8000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def reject_foreign_origins(request: Request, call_next):
    """CORS stops other websites READING our responses, but a browser still
    SENDS a simple cross-site POST. For state-changing requests, refuse any
    whose Origin header names some other website. Browsers always attach
    Origin to cross-site POST/PATCH/DELETE, and to the app's own page it is
    one of ALLOWED_ORIGINS; tools like curl send none and are let through
    (they are already on this machine)."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            return JSONResponse({"detail": "Blocked: this request did not come from the app."}, status_code=403)
    return await call_next(request)


@app.get("/")
def serve_frontend():
    return FileResponse(FRONTEND_PATH)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # Not expecting meaningful client messages -- just need to
            # await something so a disconnect is actually detected.
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


# ---------------------------------------------------------------
# REST: groups_config -- the settings panel reads/writes through here
# ---------------------------------------------------------------
class GroupIn(BaseModel):
    group_id: int
    group_name: str
    role: str  # "SIGNAL", "ANALYSIS", "BOTH" or "ALERT"
    sound: str = "classic"


class GroupUpdate(BaseModel):
    role: Optional[str] = None
    enabled: Optional[bool] = None
    sound: Optional[str] = None


class GroupBulkIn(BaseModel):
    groups: List[GroupIn]


@app.get("/api/groups")
def list_groups():
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT group_id, group_name, role, enabled, sound FROM groups_config ORDER BY group_name"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _check_role(role: Optional[str]):
    if role is not None and role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"role must be one of {sorted(VALID_ROLES)}")


def _check_sound(sound: Optional[str]):
    if sound is not None and sound not in VALID_SOUNDS:
        raise HTTPException(status_code=400, detail=f"sound must be one of {sorted(VALID_SOUNDS)}")


@app.post("/api/groups")
def add_group(group: GroupIn):
    _check_role(group.role)
    _check_sound(group.sound)
    conn = get_connection()
    conn.execute(
        """INSERT INTO groups_config (group_id, group_name, role, enabled, sound)
           VALUES (?, ?, ?, 1, ?)
           ON CONFLICT(group_id) DO UPDATE SET
               group_name = excluded.group_name, role = excluded.role, sound = excluded.sound""",
        (group.group_id, group.group_name, group.role, group.sound),
    )
    conn.commit()
    conn.close()
    return {"status": "ok"}


@app.patch("/api/groups/{group_id}")
def update_group(group_id: int, update: GroupUpdate):
    _check_role(update.role)
    _check_sound(update.sound)
    conn = get_connection()
    if update.sound is not None:
        conn.execute("UPDATE groups_config SET sound = ? WHERE group_id = ?", (update.sound, group_id))
    if update.role is not None:
        conn.execute("UPDATE groups_config SET role = ? WHERE group_id = ?", (update.role, group_id))
    if update.enabled is not None:
        conn.execute("UPDATE groups_config SET enabled = ? WHERE group_id = ?", (1 if update.enabled else 0, group_id))
    conn.commit()
    conn.close()
    return {"status": "ok"}


@app.delete("/api/groups/{group_id}")
def delete_group(group_id: int):
    conn = get_connection()
    conn.execute("DELETE FROM groups_config WHERE group_id = ?", (group_id,))
    conn.commit()
    conn.close()
    return {"status": "ok"}


# ---------------------------------------------------------------
# REST: signal_trades / analysis_entries -- populates the panel on load
# ---------------------------------------------------------------
@app.get("/api/signal_trades")
def get_signal_trades(group_name: Optional[str] = None, limit: int = 50):
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    if group_name:
        rows = conn.execute(
            f"SELECT * FROM signal_trades WHERE group_name = ? AND {TODAY_IST_FILTER} ORDER BY id DESC LIMIT ?",
            (group_name, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT * FROM signal_trades WHERE {TODAY_IST_FILTER} ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.get("/api/analysis_entries")
def get_analysis_entries(group_name: Optional[str] = None, limit: int = 50):
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    if group_name:
        rows = conn.execute(
            f"SELECT * FROM analysis_entries WHERE group_name = ? AND {TODAY_IST_FILTER} ORDER BY id DESC LIMIT ?",
            (group_name, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT * FROM analysis_entries WHERE {TODAY_IST_FILTER} ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.get("/api/alert_messages")
def get_alert_messages(group_name: Optional[str] = None, limit: int = 100):
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    if group_name:
        rows = conn.execute(
            f"SELECT * FROM alert_messages WHERE group_name = ? AND {TODAY_IST_FILTER_RECEIVED} ORDER BY id DESC LIMIT ?",
            (group_name, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT * FROM alert_messages WHERE {TODAY_IST_FILTER_RECEIVED} ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------
# REST: add several groups at once (the "Add new group" window)
# ---------------------------------------------------------------
@app.post("/api/groups/bulk")
def add_groups_bulk(payload: GroupBulkIn):
    if not payload.groups:
        raise HTTPException(status_code=400, detail="Select at least one group to add.")
    for g in payload.groups:
        _check_role(g.role)
        _check_sound(g.sound)
    conn = get_connection()
    try:
        # One transaction: either every selected group is added or none is.
        for g in payload.groups:
            conn.execute(
                """INSERT INTO groups_config (group_id, group_name, role, enabled, sound)
                   VALUES (?, ?, ?, 1, ?)
                   ON CONFLICT(group_id) DO UPDATE SET
                       group_name = excluded.group_name, role = excluded.role, sound = excluded.sound""",
                (g.group_id, g.group_name, g.role, g.sound),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"status": "ok", "added": len(payload.groups)}


# ---------------------------------------------------------------
# REST: Telegram login + chat list for the "Add new group" window.
# Uses its own session -- see telegram_picker.py for why.
# ---------------------------------------------------------------
class PhoneIn(BaseModel):
    phone: str


class CodeIn(BaseModel):
    code: str


class PasswordIn(BaseModel):
    password: str


async def _picker_call(coro):
    try:
        return await coro
    except PickerError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


@app.get("/api/telegram/status")
async def telegram_status():
    return await _picker_call(picker.status())


@app.post("/api/telegram/send_code")
async def telegram_send_code(body: PhoneIn):
    return await _picker_call(picker.send_code(body.phone))


@app.post("/api/telegram/verify_code")
async def telegram_verify_code(body: CodeIn):
    return await _picker_call(picker.verify_code(body.code))


@app.post("/api/telegram/verify_password")
async def telegram_verify_password(body: PasswordIn):
    return await _picker_call(picker.verify_password(body.password))


@app.post("/api/telegram/cancel")
async def telegram_cancel():
    return await _picker_call(picker.cancel_login())


@app.post("/api/telegram/logout")
async def telegram_logout():
    return await _picker_call(picker.logout())


@app.get("/api/telegram/dialogs")
async def telegram_dialogs():
    rows = await _picker_call(picker.list_dialogs())
    conn = get_connection()
    added = {r[0]: r[1] for r in conn.execute("SELECT group_id, role FROM groups_config").fetchall()}
    conn.close()
    for r in rows:
        r["added_role"] = added.get(r["id"])   # None = not monitored yet
    return rows


# ---------------------------------------------------------------
# REST: clear all data (keeps only the groups) -- see maintenance.py
# ---------------------------------------------------------------
RESET_PHRASE = "RESET"


class ResetIn(BaseModel):
    confirm: str = ""
    backup: bool = True


@app.post("/api/maintenance/reset")
async def reset_all_data(body: ResetIn):
    # The window makes the person type this word; requiring it here too means
    # nothing else (a script, a stray request) can wipe the database by accident.
    if body.confirm != RESET_PHRASE:
        raise HTTPException(status_code=400, detail=f'To clear all data, confirm with the word "{RESET_PHRASE}".')

    # Deliberately synchronous from here to the end of the counter reset (no
    # await): the poll loop shares this event loop, so it cannot run in the
    # middle and push a half-cleared state.
    conn = get_connection()
    try:
        result = maintenance.reset_all_data(conn, jsonl_logger._log_dir(), backup=body.backup)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Nothing was deleted. Could not clear the data: {e}. "
                   "If it says the database is locked, try again in a few seconds.",
        )
    finally:
        conn.close()

    last_ids = poll_state["last_ids"]
    if last_ids is not None:
        for key in last_ids:
            last_ids[key] = 0

    await manager.broadcast({"type": "data_reset"})   # any other open window reloads
    return result
