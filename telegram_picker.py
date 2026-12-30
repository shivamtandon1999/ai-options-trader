"""
Telegram login + chat listing for the "Add new group" window in the app.

Why this uses its OWN Telegram session, not the listener's
------------------------------------------------------------
telegram_listener.py is logged in through `trade_dashboard.session` and is
connected to Telegram whenever the dashboard is in use. Telegram does not
allow one login (one auth key) to be used from two live connections at
once -- it answers with AuthKeyDuplicatedError and invalidates the
session, and the shared SQLite session file would also lock. So this
module logs in separately, into `group_picker.session`. On Telegram's side
that simply shows up as one more device under Settings -> Devices, and
"Log out" in the app window removes it again.

Connect-on-demand: the client is connected while a login is in progress
and while the chat list is being read, then disconnected again (the session
file is kept, so next time no code is needed).

All Telegram access goes through a small client interface (connect,
disconnect, is_user_authorized, send_code_request, sign_in, get_dialogs,
get_me, log_out, is_connected). Tests inject a fake with the same
interface, so the whole flow is tested without a Telegram connection.
"""
import asyncio
import os
import re
from pathlib import Path
from typing import Callable, Optional

from telethon import TelegramClient, errors

from config import CONFIG

SESSION_PATH = str(Path(__file__).parent / "group_picker")

PHONE_PATTERN = re.compile(r"^\+\d{6,15}$")

# Without these, an unreachable Telegram (offline, VPN, firewall) leaves the
# window stuck for minutes while Telethon keeps retrying. Module-level so the
# tests can shorten them.
CONNECT_TIMEOUT = 20      # seconds to establish the connection
OP_TIMEOUT = 30           # seconds for one request (send code, sign in, ...)
DIALOGS_TIMEOUT = 90      # reading a very large chat list can take a while

UNREACHABLE = ("Could not reach Telegram. Check your internet connection (and any VPN or "
               "firewall), then try again.")

# What Telegram tells us about how the code was delivered -> plain wording.
_DELIVERY_WORDS = {
    "SentCodeTypeApp": "your Telegram app (the chat named \"Telegram\")",
    "SentCodeTypeSms": "SMS",
    "SentCodeTypeCall": "a phone call",
    "SentCodeTypeFlashCall": "a flash call",
}


class PickerError(Exception):
    """An error whose message is written for the person using the app."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def classify_dialog(dialog) -> str:
    """Saved Messages / Group / Channel / Bot / Private chat / Other."""
    entity = getattr(dialog, "entity", None)
    if getattr(entity, "is_self", False):
        return "Saved Messages"
    if getattr(dialog, "is_group", False):
        return "Group"
    if getattr(dialog, "is_channel", False):
        return "Channel"
    if getattr(dialog, "is_user", False):
        return "Bot" if getattr(entity, "bot", False) else "Private chat"
    return "Other"


def serialize_dialog(dialog) -> dict:
    kind = classify_dialog(dialog)
    entity = getattr(dialog, "entity", None)
    date = getattr(dialog, "date", None)
    name = "Saved Messages" if kind == "Saved Messages" else (getattr(dialog, "name", None) or "(no name)")
    return {
        "id": dialog.id,
        "name": name,
        "type": kind,
        "members": getattr(entity, "participants_count", None),
        "last_activity": date.isoformat() if date else None,
        "archived": bool(getattr(dialog, "archived", False)),
    }


def _friendly(exc: Exception) -> PickerError:
    """Translate a Telethon error into something the person can act on."""
    if isinstance(exc, PickerError):
        return exc
    # Timeouts, refused/reset connections (OSError covers ConnectionError) and a
    # connection that drops mid-handshake (asyncio.IncompleteReadError is an EOFError).
    if isinstance(exc, (asyncio.TimeoutError, OSError, EOFError)):
        return PickerError(UNREACHABLE, status=504)
    if isinstance(exc, errors.ApiIdInvalidError):
        return PickerError("Telegram rejected the api_id / api_hash in config.yaml. "
                           "Copy them again from my.telegram.org and restart the app.")
    if isinstance(exc, errors.PhoneNumberInvalidError):
        return PickerError("Telegram says that phone number is not valid. Include the country code, e.g. +919876543210.")
    if isinstance(exc, errors.PhoneNumberBannedError):
        return PickerError("Telegram says this phone number is banned.")
    if isinstance(exc, (errors.PhoneCodeInvalidError, errors.PhoneCodeEmptyError)):
        return PickerError("That code is wrong. Check it and try again.")
    if isinstance(exc, errors.PhoneCodeExpiredError):
        return PickerError("That code has expired. Go back and request a new one.")
    if isinstance(exc, errors.PasswordHashInvalidError):
        return PickerError("That two-step verification password is wrong.")
    if isinstance(exc, errors.FloodWaitError):
        secs = getattr(exc, "seconds", None)
        wait = f"{secs} seconds" if secs else "a while"
        return PickerError(f"Telegram is asking you to wait {wait} before trying again.", status=429)
    if isinstance(exc, (errors.PhoneNumberFloodError, errors.PhonePasswordFloodError)):
        return PickerError("Too many attempts. Telegram is asking you to wait before trying again.", status=429)
    if isinstance(exc, errors.AuthKeyDuplicatedError):
        return PickerError("Telegram invalidated this login because it was used twice at once. "
                           "Log out here and log in again.", status=409)
    return PickerError(f"Telegram error: {type(exc).__name__}: {exc}", status=502)


class TelegramPicker:
    def __init__(self, client_factory: Optional[Callable] = None, session_path: str = SESSION_PATH):
        self._session_path = session_path
        self._factory = client_factory or (
            lambda: TelegramClient(self._session_path, CONFIG.telegram.api_id, CONFIG.telegram.api_hash,
                                   connection_retries=2, retry_delay=1)
        )
        self._client = None
        self._lock: Optional[asyncio.Lock] = None   # created lazily, inside the running event loop
        self._phone: Optional[str] = None
        self._phone_code_hash: Optional[str] = None
        self._awaiting_password = False

    # ---------------- internals ----------------
    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    async def _connected_client(self):
        if self._client is None:
            self._client = self._factory()
        if not self._client.is_connected():
            try:
                await asyncio.wait_for(self._client.connect(), CONNECT_TIMEOUT)
            except Exception as exc:
                # A half-open client is worse than none: throw it away so the
                # next attempt starts clean.
                try:
                    await asyncio.wait_for(self._client.disconnect(), 5)
                except Exception:
                    pass
                self._client = None
                raise _friendly(exc)
        return self._client

    async def _disconnect(self):
        if self._client is not None and self._client.is_connected():
            await self._client.disconnect()

    def _reset_login(self):
        self._phone = None
        self._phone_code_hash = None
        self._awaiting_password = False

    async def _authorized_status(self, client) -> dict:
        me = await asyncio.wait_for(client.get_me(), OP_TIMEOUT)
        name = " ".join(x for x in (getattr(me, "first_name", None), getattr(me, "last_name", None)) if x) or "your account"
        phone = getattr(me, "phone", None)
        return {"state": "authorized", "name": name, "phone": f"+{phone}" if phone else None}

    # ---------------- public API ----------------
    async def status(self) -> dict:
        async with self._get_lock():
            try:
                client = await self._connected_client()
                if await asyncio.wait_for(client.is_user_authorized(), OP_TIMEOUT):
                    result = await self._authorized_status(client)
                    await self._disconnect()
                    return result
            except PickerError:
                raise
            except Exception as exc:
                raise _friendly(exc)
            if self._awaiting_password:
                return {"state": "awaiting_password"}
            if self._phone_code_hash:
                return {"state": "awaiting_code", "phone": self._phone}
            await self._disconnect()
            return {"state": "logged_out"}

    async def send_code(self, phone: str) -> dict:
        phone = re.sub(r"[\s\-()]", "", phone or "")
        if not PHONE_PATTERN.match(phone):
            raise PickerError("Enter the phone number with the country code, e.g. +919876543210.")
        async with self._get_lock():
            try:
                client = await self._connected_client()
                sent = await asyncio.wait_for(client.send_code_request(phone), OP_TIMEOUT)
            except Exception as exc:
                raise _friendly(exc)
            self._phone = phone
            self._phone_code_hash = sent.phone_code_hash
            self._awaiting_password = False
            kind = type(getattr(sent, "type", None)).__name__
            return {"state": "awaiting_code", "phone": phone, "delivery": _DELIVERY_WORDS.get(kind, "Telegram")}

    async def verify_code(self, code: str) -> dict:
        code = re.sub(r"\s", "", code or "")
        if not code:
            raise PickerError("Enter the code Telegram sent you.")
        async with self._get_lock():
            if not self._phone_code_hash:
                raise PickerError("Request a code first.")
            try:
                client = await self._connected_client()
                await asyncio.wait_for(client.sign_in(phone=self._phone, code=code, phone_code_hash=self._phone_code_hash), OP_TIMEOUT)
            except errors.SessionPasswordNeededError:
                self._awaiting_password = True
                return {"state": "awaiting_password"}
            except errors.PhoneCodeExpiredError as exc:
                self._reset_login()
                raise _friendly(exc)
            except Exception as exc:
                raise _friendly(exc)
            self._reset_login()
            return await self._authorized_status(client)

    async def verify_password(self, password: str) -> dict:
        if not password:
            raise PickerError("Enter your two-step verification password.")
        async with self._get_lock():
            if not self._awaiting_password:
                raise PickerError("Two-step verification was not requested.")
            try:
                client = await self._connected_client()
                await asyncio.wait_for(client.sign_in(password=password), OP_TIMEOUT)
            except Exception as exc:
                raise _friendly(exc)
            self._reset_login()
            return await self._authorized_status(client)

    async def list_dialogs(self) -> list:
        async with self._get_lock():
            try:
                client = await self._connected_client()
                if not await asyncio.wait_for(client.is_user_authorized(), OP_TIMEOUT):
                    raise PickerError("Log in to Telegram first.", status=401)
                dialogs = await asyncio.wait_for(client.get_dialogs(), DIALOGS_TIMEOUT)
                rows = [serialize_dialog(d) for d in dialogs]
            except PickerError:
                raise
            except Exception as exc:
                raise _friendly(exc)
            await self._disconnect()
            return rows

    async def cancel_login(self) -> dict:
        async with self._get_lock():
            self._reset_login()
            await self._disconnect()
            return {"state": "logged_out"}

    async def logout(self) -> dict:
        """Ends this app's Telegram login (it disappears from Settings -> Devices)
        and deletes its session file. Never touches the listener's session."""
        async with self._get_lock():
            async def server_side_logout():
                client = await self._connected_client()
                if await client.is_user_authorized():
                    await client.log_out()
                await self._disconnect()
            try:
                if self._client is not None:
                    # Capped: offline, this must not make the person wait on the network.
                    await asyncio.wait_for(server_side_logout(), 8)
            except Exception:
                pass   # offline, or already logged out server-side; still clean up locally
            self._client = None
            self._reset_login()
            for suffix in (".session", ".session-journal"):
                try:
                    os.remove(self._session_path + suffix)
                except OSError:
                    pass
            return {"state": "logged_out"}

    async def close(self):
        async with self._get_lock():
            try:
                await self._disconnect()
            except Exception:
                pass


picker = TelegramPicker()
