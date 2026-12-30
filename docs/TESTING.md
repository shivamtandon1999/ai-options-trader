# Testing Log

One section per component, added **only after** that component is confirmed
working and locked. Each section documents the exact, final steps to verify
it -- not the debugging trail it took to get there. If a bug is found and
fixed later, this file is updated to reflect the corrected final steps, not
appended with the history of what went wrong.

Sections are added in build order (see DESIGN_LOG.md's "Build order").

---

## 1. Database Schema -- LOCKED

**What it does**: defines all 5 tables (`groups_config`, `messages`,
`signal_trades`, `analysis_entries`, `message_modifications`) that
everything else in this system reads and writes through.

**Correction applied after initial lock**: `analysis_entries` was
missing `trade_strike` -- the ANALYSIS prompt already outputs this
field, but the column didn't exist. Found and fixed while building
the message-processing component; `test_schema.py` now checks for it
too so this class of gap gets caught automatically going forward.

**How to verify it yourself**:
1. Set up a venv in the project folder and activate it (see project
   README / chat history for the exact commands).
2. Place `schema.sql` and `test_schema.py` in the same folder.
3. Run: `python test_schema.py`

**Expected result**:
```
Tables created: ['analysis_entries', 'groups_config', 'message_modifications', 'messages', 'signal_trades', 'sqlite_sequence']
PASS - all expected tables present

signal_trades columns: ['id', 'source_msg_id', 'group_name', 'instrument', 'strike', 'option_type', 'entry', 'trigger_note', 'sl', 'target', 'posted_at', 'modified_after_post', 'modification_count', 'last_modification_note', 'lot', 'exit_price', 'net', 'pnl', 'comments']
PASS - trigger_note column present

analysis_entries columns: ['id', 'source_msg_id', 'group_name', 'posted_at', 'raw_analysis_text', 'previous_entry_id', 'is_first_of_day', 'change_summary', 'changed', 'contains_trade_call', 'trade_instrument', 'trade_strike', 'trade_option_type', 'trade_entry', 'trade_sl', 'trade_target', 'modified_after_post', 'modification_count', 'last_modification_note']
PASS - trade_strike column present

Done. Test database cleaned up.
```

## 2. LLM Parsing (Signal + Analysis prompts) -- LOCKED

**What it does**: classifies and extracts structured fields from SIGNAL-
group messages (trade call vs. noise; instrument/strike/option type/
entry/trigger/SL/target), and from ANALYSIS-group messages (noise vs.
genuine analysis; embedded trade-call detection; same-day change-vs-
unchanged comparison against the group's previous message).

**How to verify it yourself**:
1. Ensure Ollama is running (tray app, or `ollama serve` in its own
   terminal) with `qwen3:8b` pulled.
2. Place `config.py`, `llm_parser.py`, `test_llm_parser.py` in the
   project folder, with a `config.yaml` containing:
   ```yaml
   llm:
     model: "qwen3:8b"
     host: "http://localhost:11434"
     request_timeout_sec: 60
   ```
3. Run: `python test_llm_parser.py`
4. Answer `n` first -- confirm all 4 Part 1 (JSON extraction) cases
   print `PASS`.
5. Run again, answer `y` this time to hit the real model.

**Expected result** -- check these specifically, they're the cases that
were previously wrong and got fixed:
- `"BANKNIFTY 51000 PE, wait for trigger and sustain below 340, SL 380, target 260"` → `entry: 340`, `trigger_note` populated with the trigger phrase, `target: 260` exactly (not a nearby wrong number).
- `"50 running, hold with trail SL"` → `is_trade_call: False`, every field null. No invented instrument.
- `"Still range bound as expected, approaching the upper end of 24700 now."` (with the range-bound message as previous) → `changed: False` with a `change_summary` explaining the view is unchanged -- not `null`.
- `"Breaking out of the range now..."` (with the "still range bound" message as previous) → `changed: True` with a summary describing the actual shift.
- Every result dict includes `trigger_note` as a key (string or `null`), never omitted entirely.

**Known, accepted, non-blocking**: per-message latency is roughly 7-12
seconds on the 8GB RTX 3070 Ti, driven by system prompt length (~750-800
tokens reprocessed fresh on every stateless call). This is a deliberate
tradeoff for correctness and is deferred as a separate optimization pass
later (prompt trimming, concurrent request handling), not something to
fix now.

---

## 3. Telegram Listener (live wiring + concurrency) -- LOCKED

**What it does**: connects to Telegram using the saved session, watches
groups configured in `groups_config` for new and edited messages, routes
them through the LLM parser and into the database, and handles bursts of
several messages arriving within the same second without queueing them
behind each other or corrupting data.

**How to verify it yourself**:
1. Ensure `config.yaml` has `telegram.api_id`/`api_hash` and
   `database.path` set, and the database exists (`python create_database.py`
   for a fresh setup -- includes `noise_log` and `trade_strike` already;
   only needed as separate migrations if upgrading an older database).
2. Run `python seed_groups.py` so `groups_config` has your real groups
   plus a temporary self-chat (Saved Messages) test entry.
3. Start Ollama with a parallelism setting your VRAM supports (see
   `test_ollama_parallel.py` to find your actual ceiling).
4. Automated check (no Telegram needed): `python test_message_processor.py`,
   `n` at Part 2 -- confirms 4 Part 1 sections pass, including a real
   20-thread concurrency stress test with zero lock errors.
5. Live check: `python telegram_listener.py`, then message yourself
   rapid-fire (5-6 messages within a couple seconds) mixing trade calls,
   noise, edits, and "did not trigger" follow-ups.

**Expected result**:
- No "database is locked" errors, even under rapid-fire bursts.
- Noise messages appear in `noise_log`, never in `messages`.
- Trade calls appear in `signal_trades` with all fields correct.
- Edits re-parse the message: changed entry/SL/target values update, the
  changed fields are listed in `modified_fields`, and `comments` gains a
  running diff note (e.g. "entry: 145 -> 150"). A value the edit doesn't
  mention is never wiped.
- "Did not trigger" style follow-ups correctly match and flag the
  earlier trade rather than fabricating a new one.
- The terminal shows messages being picked up in quick succession
  during a burst, not strictly one full processing cycle at a time.

---

## 4. Backend API + WebSocket -- LOCKED

**What it does**: serves REST endpoints for groups_config (settings
panel reads/writes) and signal_trades/analysis_entries (populating the
panel), and pushes live updates over a WebSocket by polling the shared
database every 1.5s for anything new -- runs as its own process,
separate from `telegram_listener.py`, coupled only through the database.

**How to verify it yourself**:
1. `pip install fastapi uvicorn websockets`
2. Isolated check (no live server needed): `python test_backend_api.py`
   -- expect all `PASS` across 3 sections (polling logic, REST
   endpoints, WebSocket connectivity).
3. Live end-to-end check, three terminals:
   - `uvicorn backend_api:app`
   - `python telegram_listener.py`
   - `python test_websocket_live.py`
4. Message yourself a test trade call and watch the third terminal.

**Expected result**: a `new_signal_trade` (or `new_analysis_entry`)
event prints in the WebSocket listener terminal within ~1.5s of the
listener finishing processing the message. REST endpoints
(`/api/groups`, `/api/signal_trades`) return correct data via `curl` or
a browser.

## 4a. ALERT role (notify-only groups) -- automated checks pass, live Telegram check pending

**What it does**: a group with role `ALERT` skips the LLM entirely; every
message (text, image-only, video, ...) is recorded in `alert_messages`,
pushed to the UI as `new_alert_message`, and sounds the alarm. Albums
fold into one card. Text/caption only -- media is never downloaded.

**How to verify it yourself** (venv activated, project folder):
1. `python test_schema.py` -- expect `PASS - groups_config accepts role ALERT`
   and `PASS - alert_messages columns present`.
2. `python test_alert_role.py` -- expect all `PASS` across 5 parts
   (media classification, writes with no LLM call, listener routing,
   backend poller/REST/validation, migration of an old database).
3. Re-run the older suites to confirm nothing regressed:
   `python test_backend_api.py`, `python test_message_processor.py` (`n`
   at Part 2), `python test_db_concurrency.py`.
4. Live check: seed your own Saved Messages chat as an `ALERT` group
   (Chat ID = the "Saved Messages" id printed by
   `python list_telegram_groups.py`), run `python telegram_listener.py`
   and `python desktop_app.py`, then in Saved Messages send: a text, a
   photo with no caption, a photo with a caption, and 3 photos at once.

**Expected result**: four alerts' worth of activity in the Alerts panel --
text shows its text; the bare photo shows "Photo" + "No caption"; the
captioned photo shows its caption; the 3-photo album is ONE card labelled
"Photo x3". The alarm plays once per standalone message and once for the
whole album. `python inspect_db.py` shows the rows under `alert_messages`
and nothing for them in `messages` or `noise_log`.

---

## 4b. Per-group sounds and the Add new group window -- automated checks pass, live Telegram check pending

**What it does**: every group has its own notification sound (10 built-in,
4 of them loud, or None), set in Settings or when adding. "Add new group"
logs in to Telegram inside the app, lists all chats in a table, and adds
the ticked ones with a chosen alert type and sound.

**How to verify it yourself** (venv activated, project folder):
1. `python test_group_sounds_and_picker.py` -- expect all `PASS` across 7
   parts (sound ids in sync with the page, sound API and atomic bulk add,
   migrations in both orders, startup schema check, the full login and
   chat-list flow with a fake Telegram client, separate session, CORS).
2. `python test_schema.py`, `python test_alert_role.py`,
   `python test_backend_api.py` -- still `PASS`.
3. Live check: `python telegram_listener.py` and `python desktop_app.py`,
   click once in the window. Settings -> **Add new group** -> enter your
   phone, the code from Telegram (and 2-step password if asked) -> the table
   lists your chats. Tick **Saved Messages**, set Alert type = Alert and a
   loud sound, click **Add 1 group**. Then send yourself a message in Saved
   Messages.
4. In Settings, change that group's sound and press **Play** on each row.

**Expected result**: the table shows names, chat IDs, types, members and
last activity; groups you already monitor are greyed. After adding, the
group appears in Settings with the chosen sound, the Alerts panel shows,
and a message to Saved Messages plays that sound once. Closing the window
mid-login and reopening resumes at the code step; after logging in once,
reopening skips straight to the table. In Telegram, Settings -> Devices
shows one extra session, which "Log out of Telegram here" removes.

**Not covered by the automated tests**: real Telegram delivery of the
login code, and how the sounds actually sound on your speakers. The
loudness figures come from an offline render, not your hardware.

---

## 4c. Clear all data -- automated checks pass, live check pending

**What it does**: Settings -> Clear all data deletes everything except the
groups (trades, analysis, alerts, edit history, noise, raw messages, row
numbering, daily logs), optionally saving a backup first.

**How to verify it yourself** (venv activated, project folder):
1. `python test_reset_data.py` -- expect all `PASS` across 6 parts (clears
   everything but groups and restarts numbering, backup on/off, tables found
   dynamically, all-or-nothing, REST + live feed + other windows told, same-
   site check on other endpoints).
2. Live check with the app and listener running: send yourself a few
   messages (Saved Messages as an Alert group is fine). In Settings press
   **Clear all data…**, leave the backup box ticked, type `RESET`, confirm.
3. Send one more message to Saved Messages.

**Expected result**: the panels empty immediately; the note says how many
rows were cleared, that your groups were kept, and where the backup went;
`backups\reset_<date>_<time>\` contains `trades.db` and the old log
files; Settings still lists your groups with their sounds. The message sent
afterwards appears and plays its sound as normal (proving the live feed
survived), and `python inspect_db.py` shows ids starting again at 1.

---

<!--
Template for each new section:

## [N]. Component Name -- LOCKED

**What it does**: one or two lines.

**How to verify it yourself**:
1. ...
2. ...

**Expected result**: ...

-->
