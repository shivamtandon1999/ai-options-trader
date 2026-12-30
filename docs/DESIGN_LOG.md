# Design Log

Living record of what this system is, why it's built this way, and decisions
made along the way. Updated as we progress -- not a chat transcript, just the
current, correct state of the design and the reasoning behind it.

---

## What this is

A dashboard that monitors private Telegram groups for options trade signals
and market analysis, filters noise with a local LLM, and displays everything
live -- so trades can be evaluated and executed manually, and logged
properly for a multi-month track record.

**You execute all trades manually.** This system does not place any orders,
does not track live market prices, and does not auto-detect SL/target hits.
It surfaces and organizes signals; you decide and act.

## How we got here (brief)

Originally scoped as a full auto-paper-trading system with broker-side
execution and live PnL tracking. After investigating the broker APIs and
sandboxes available at the time, none offered live-data paper trading for
the segments this project targets (index options), so that route was
dropped. Rather than build a custom paper-trading ledger against paid live
data, the design was simplified: manual execution, no live price tracking,
system's job is purely signal capture and organization. This removed the
entire broker/market-data dependency -- nothing in this build talks to any
broker or market data feed. (Broker offerings change; this describes the
situation when the decision was made, not a current claim about any
provider.)

## Architecture

- **Telegram listener**: Telethon, logged in as your own account (not a
  bot). Works on private, forward-restricted groups -- forwarding
  restrictions are a UI-level control on official clients; they don't
  block your own authenticated client from receiving message content,
  since receiving the content is how the app displays it to you at all.
- **LLM parsing**: local model via Ollama. Two distinct jobs depending on
  group type (see "Group types" below).
- **Database**: SQLite. Source of truth for everything, including trade
  outcomes filled in later via Excel upload.
- **Backend**: Python, FastAPI (REST + WebSocket for live push to the UI).
- **Frontend**: HTML/CSS/JS, Material-style design, wrapped as a desktop
  app via **pywebview** rather than opened as a browser tab -- same web UI
  code, shown in a native OS window with no browser chrome, its own
  taskbar/dock presence. Chosen over Electron for being far lighter
  (no bundled Chromium/Node runtime) while needing almost no extra code
  beyond what a local web UI needs anyway.
- **Reporting**: openpyxl-generated Excel with live formulas (not
  pre-computed values), plus an upload path to read a filled-in copy back
  and update the database.
- **EOD raw logging**: every message processed (both group types) gets
  appended to a daily JSONL log file, independent of the SQLite writes --
  see "EOD raw logging" section below for the full rationale and format.

## Model choice

Target model: **`qwen3:8b`** (revised from an initial placeholder of
`qwen2.5:7b-instruct`, which is now a superseded generation). Chosen for
the actual target hardware: an 8GB RTX 3070 Ti laptop for real execution,
with a second, GPU-less laptop used only for development. `qwen3:8b` fits
comfortably in 8GB VRAM with room for context, and Qwen models are
specifically well-regarded for instruction-following and structured JSON
output, which both prompts depend on. Backup option if this underperforms
in testing: `llama3.1:8b`, also sized for 8GB.

Larger models (`qwen3:30b`, `qwen3.6:27b`, `gpt-oss:20b`) were considered
first but don't fit the 8GB target hardware and were ruled out.

Dev-laptop testing (no GPU) intentionally uses the same model as
production, just slower via CPU inference -- prompt behavior can differ
between models, so tuning against a different, more convenient model on
the dev machine risked misleading results.

**Generation settings**: `temperature=0` (deterministic, not creative) --
added after real testing showed a plainly-stated number ("target 260")
occasionally coming back wrong ("target 200") under Ollama's default
sampling temperature. This is an extraction task, not a creative one, so
determinism is the right tradeoff.

**Observed latency**: ~7-12 seconds per message on the 8GB RTX 3070 Ti.
Measured and explained, not a mystery: both system prompts are ~700-800
tokens (grown from the worked examples added to fix real accuracy bugs),
and Ollama reprocesses the full system prompt fresh on every stateless
call at this GPU's measured ~74 tokens/sec prefill speed -- accounting
for nearly all of the observed latency by itself. Deliberately deferred
as a separate optimization pass (prompt trimming once rules are proven
solid, concurrent request handling) rather than fixed now, since every
addition that grew the prompt fixed a genuine correctness bug.

## Group types

Configured per-group in `groups_config.role`:

- **SIGNAL**: posts trade calls. Shown as its own column in the panel.
  Pure noise is filtered out entirely by the LLM and never displayed.
  Missing fields (instrument/strike/option type/entry/SL/target) are
  left NULL -- both the panel and Excel show these as plain empty
  cells, no placeholder text. Trigger-style qualifiers ("wait for
  trigger and sustain above X") are captured as free text in their own
  field and shown in the UI as "Trigger" -- phrasing varies too much
  message to message to force this into a strict numeric field. When
  the only price in the message is trigger-qualified (no separate
  plain entry stated), Entry is still populated with that same price
  (not left blank) -- but rendered in **red** in the panel, signaling
  "this number came with a condition attached, check the Trigger field
  too" rather than a plain flat entry.
- **ANALYSIS**: posts market bias/commentary, sometimes with a price
  range view, occasionally an actual trade call mixed in. Shown as a
  feed at the bottom of the panel (not columnar), tagged with which
  group it came from. Multiple analysis groups are supported
  simultaneously, each as its own tagged sub-feed.
  - The LLM compares each new message only to that same group's
    previous message from **today** (never across days) and writes a
    "what changed and why" summary -- or explicitly notes "no change"
    when the bias/target is unchanged (analysis messages often say
    things like "approaching target" or "target may take longer"
    without changing the actual view).
  - If an analysis-group message also contains an actionable trade call
    (entry/SL/target), that call is highlighted inline within the
    analysis feed itself -- it is never promoted to a SIGNAL column.

- **BOTH**: posts trade calls and general analysis -- see "Real usage feedback" below.
- **ALERT**: notify-only. See "Notify-only (ALERT) groups" below.

## Message edits

Telethon watches both new messages and edits. If a message backing an
already-displayed trade card gets edited, it is re-parsed and the card's
values are updated, the changed fields are highlighted, and the change is
recorded -- never silently. (The first design only flagged edits and kept
the stale values; live use showed that was wrong. See "Real usage
feedback" below for the current behaviour.) Edits to analysis entries are
flagged and logged but not re-parsed field by field.

## EOD raw logging

Separate from the SQLite writes: every message processed, of either
group type, gets appended to a daily log file in **JSONL** format
(one JSON object per line, e.g. `logs/2026-09-16.jsonl`) -- chosen over
a single JSON array specifically because it's append-only-friendly
(each new line is just written and flushed, no need to re-read and
rewrite the whole file on every message the way a growing JSON array
would require).

Purpose: at end of day, this file (or files) gets handed back for a
retrospective review of LLM parsing quality -- catching accuracy issues,
patterns of misclassification, or edge cases the current prompts don't
handle well, the same kind of review done interactively during prompt
development, but for a full day's real messages instead of a handful of
hardcoded samples.

Each line includes enough to judge both extraction correctness and (for
ANALYSIS groups) comparison-logic correctness independently, without
needing to cross-reference the database:
- `timestamp`, `group_name`, `group_role`
- `raw_text`, and if this was an edit: `is_edit=true` plus the prior text
- `previous_text` actually used for comparison (ANALYSIS groups only) --
  logged explicitly so a reviewer can judge the comparison without a
  separate DB lookup
- `llm_output`: the complete raw dict returned by the parser, unmodified
  -- including `parse_error` if JSON extraction failed entirely, not just
  the fields that happened to parse successfully

## Concurrency

Initial listener implementation ran each message's processing directly
in its async event handler -- but the LLM call blocks for 7-12 seconds,
which froze Telethon's entire event loop for that whole duration,
causing exactly the queueing behavior seen when several messages arrived
within a couple seconds of each other (a real, expected pattern in these
groups). First fix: `asyncio.to_thread` per message, each opening its
own database connection. This freed the event loop but introduced a new
problem -- multiple connections genuinely writing to the same SQLite
file at once produced real "database is locked" errors in live testing
(not reproducible in this sandbox, initially suspected to be OneDrive-
sync interference on the project folder, but ruled out -- OneDrive was
confirmed logged out).

**Final architecture**: one shared connection for the whole listener
process (`check_same_thread=False`), protected by one `threading.Lock`.
Every function in `message_processor.py` calls the LLM FIRST, entirely
outside the lock (the slow part, safe to run concurrently across
threads), and only acquires the lock for the brief database-writing
portion once the result is known. This guarantees by construction that
only one thread ever touches the database at a time, regardless of how
many threads are doing LLM calls simultaneously -- verified with a real
threaded stress test (20 threads, actual `process_new_signal_message`
calls, simulated LLM latency): zero lock errors, ~16x speedup over
sequential.

This restructuring also enabled the noise/messages table split (see
below), since classification is now known before any database write
happens, instead of insert-then-update.

**Ollama server-side parallelism** (`OLLAMA_NUM_PARALLEL`) is a separate
concern from the above -- our own threading only helps if Ollama itself
is configured to actually run requests concurrently, not queue them
server-side. VRAM math for the 8GB RTX 3070 Ti with qwen3:8b: ~5.2GB for
model + one request's context, ~0.7GB per additional concurrent request
(KV cache + compute buffer; weights are shared, not duplicated) --
roughly 4 additional slots, ~5 total realistic ceiling. Values like 60
or 100 were considered but are infeasible on this hardware (would
OOM crash) -- correcting an initial assumption that more VRAM/compute
headroom existed than actually does. Recreated `test_ollama_parallel.py`
to empirically find the actual safe value rather than guess.

At the realistic ~5-slot ceiling, a burst of ~25 messages takes roughly
50-60 seconds to fully clear (vs. 4+ minutes sequential) -- a real
improvement, but not nearly instant. If closing that gap further matters
later, the actual levers are a smaller/faster model (deferred earlier
specifically because our test suite makes evaluating a swap cheap once
warranted) or trimming prompt verbosity now that the rules are proven.

## Noise gets its own table

`noise_log` (separate from `messages`) holds pure noise -- lightweight,
no edit-tracking fields, since noise never leads to a card/entry that
could later need an edit flagged against it. Classification is now
determined before any database write (LLM call happens first, entirely
outside the lock), so the insert goes straight to the correct table in
one step, instead of the earlier insert-into-messages-then-update
pattern. Keeps the main `messages` table free of what's typically the
majority of raw message volume in an active group.

Originally built only for SIGNAL groups. Real testing surfaced that
ANALYSIS groups need the same handling: a bare follow-up like "did not
trigger" or "failed" was inconsistently misclassified (sometimes as
containing a fabricated new trade call, sometimes as pure noise) because
the ANALYSIS prompt never got the "must explicitly name an instrument"
guard added to the SIGNAL prompt earlier. Fixed with the same guard, plus
a symmetric `trigger_cancelled` detection that looks up the matching
earlier `analysis_entries` row (by group + trade_instrument/strike/type
where `contains_trade_call=1`) and flags it via `last_modification_note`
(no `comments` column on this table -- it isn't part of the Excel
export, only `signal_trades` is).

## Real usage feedback -- edits, dates, dynamic routing, BOTH role

Several design changes came from actually running the system live,
not from planning ahead:

**Edits now genuinely update trade values, not just flag them.** The
original design ("never overwrite, only flag") turned out to be wrong
in practice -- watching an edited trade still show its stale original
entry/SL/target wasn't useful. `process_edited_message` now re-parses
the edited text through the same LLM call used for new messages, merges
new values over old (a field only changes if the re-parse actually
provides a value for it -- never wipes a known value to null), and
tracks exactly which fields changed in a new `modified_fields` column
(comma-separated, e.g. "entry,sl"). `comments` accumulates a running
diff log ("entry: 145 -> 150") rather than a generic "edited at TIME"
note, so the full edit history is visible on click, not just the fact
that *something* changed. Analysis-entry edits stay simpler (no
field-level re-parse) since they aren't part of the Excel export the
way signal_trades is.

**The panel only ever shows today's activity.** Old test data from
previous sessions was showing up alongside real signals. Both
`/api/signal_trades` and `/api/analysis_entries` now filter to today,
compared in IST specifically (shifting stored UTC timestamps by +5:30
before comparing dates) rather than the server's raw UTC date or
whatever timezone the machine happens to be set to.

**Group role/enabled changes take effect without restarting the
listener.** The original listener read `groups_config` once at startup
and registered Telethon's `chats=` filter against a fixed list --
exactly why a Settings panel change needed a manual restart to take
effect. Rewritten to use unfiltered `NewMessage()`/`MessageEdited()`
handlers that look up each message's group fresh from `groups_config`
on every single message. Tradeoff: every message across every chat the
account is in (personal DMs included) costs one quick indexed lookup
before being ignored or processed -- negligible given the query is a
primary-key lookup, and worth it to avoid restarts.

**Added a `BOTH` role** for groups that post both trade calls and
general analysis. Runs the SIGNAL parser first; only if it says NOISE
does the ANALYSIS parser also get a turn. SQLite can't ALTER a CHECK
constraint directly, so allowing this needed a real migration (rebuild
`groups_config`), not just a schema.sql edit -- see
`migrate_both_role_and_modified_fields.py`. Known accepted tradeoff: a
message that both parsers call noise ends up logged twice in
`noise_log` (once per pass) -- harmless duplication, not worth a much
more invasive combined-parser redesign to avoid.

## Frontend design

Dark, trading-terminal aesthetic rather than a bright SaaS dashboard
look, deliberately -- this is a live signal monitor, not a generic
admin panel. Deep graphite background; teal for calls (CE), muted rose
for puts (PE); monospace font for numeric fields specifically (entry/
SL/target/strike) so columns of numbers actually align for fast
scanning, the way a real trading terminal reads. Color encodes
distinct, real information rather than decoration: orange highlights a
field whose value differs from what the group originally posted
(pulled from `modified_fields`, checked per-field); red is reserved for
the "Updated" indicator itself and for an entry that came with trigger-
condition language attached (`trigger_note` present) -- orange takes
priority over red if a field is both trigger-conditioned and later
edited, since the edit is the more recent, more actionable signal.
Missing fields render as a quiet "–" rather than true empty space (a
blank card row can look like a rendering bug) or the literal word
"MISS" (an earlier, explicitly rejected idea). The notification sound
is a three-note rising square-wave alarm, not a single soft sine beep,
specifically because the first version was reported as too easy to
miss.

Backend (`backend_api.py`) and listener (`telegram_listener.py`) stay
separate processes, coupled only through the shared database -- see the
"Concurrency" section above for why. The frontend is served BY the
backend at `/` (same origin) rather than opened from a `file://` path,
avoiding CORS/mixed-content quirks some webview engines have with
`file://` origins talking to `http://localhost`. `desktop_app.py`
wraps this in a native window via pywebview, starting the backend
itself in a background thread -- `telegram_listener.py` still runs as
its own separate process either way.

## Group management -- no hardcoding, ever

`groups_config` (already in the locked schema) is the single source of
truth for which Telegram groups get watched and how each is categorized.
Both the eventual settings panel (component 5) and the Telegram listener
(component 3) read/write this same table -- neither has its own separate
list. Until the settings UI exists, `seed_groups.py` is a stopgap that
writes to this exact table (upsert by `group_id`, edit the list at the
top and re-run to add/change groups) -- explicitly not a permanent
mechanism, just today's convenience. The listener queries this table at
startup rather than reading from config.yaml or any hardcoded list.

There is no hard-coded group list anywhere. Groups are added in the app
(Settings -> Add new group), or with `seed_groups.py` as a fallback.

**Columns (final)**: S.No, Group Name, Instrument, Option, Option Type,
Lot, Entry, Trigger, SL, Target, Exit, Net, PnL, Edited, Comments, plus a
trailing internal "Trade ID" column (visible, labeled "do not edit") used
only to match rows back to the database on re-upload.

- **Auto-filled by the system**: S.No, Group Name, Instrument, Option
  (= strike price, e.g. 23450 for NIFTY), Option Type, Entry, Trigger
  (free text -- e.g. "wait for trigger and sustain above 150"; NULL if
  the message doesn't mention one), SL, Target, Edited (Y/N, always
  populated -- not a "missing data" field, so it never renders blank).
- **Filled in manually by you, in Excel**: Lot (actual quantity traded --
  e.g. 65 for one NIFTY lot, not "1"), Exit, Comments (system may
  pre-fill Comments with the modification note, but you can edit/append).
- **Computed as live Excel formulas, not static values**:
  - `Net = (Exit - Entry) * Lot`, blank if Exit or Lot isn't filled in yet.
  - `PnL` = cumulative running total of `Net`, **including the current
    row's own Net** (corrected from an earlier draft that wrongly
    excluded it) -- i.e. row 3's PnL = Net(1) + Net(2) + Net(3).
- **Upload-back**: a file picker in the app lets you re-upload the filled
  sheet. The system reads the literal computed values Excel shows (not
  re-deriving them independently, so what you see is what gets stored),
  matches rows via the Trade ID column, and writes Lot/Exit/Net/PnL/
  Comments into the corresponding `signal_trades` row. Database becomes
  the full PnL history source of truth.

## Build order (locking each piece before moving to the next)

1. **Database schema -- LOCKED.** See TESTING.md #1.
2. **LLM classification/parsing prompts -- LOCKED.** See TESTING.md #2.
3. **Telegram listener wiring -- LOCKED.** See TESTING.md #3.
4. **Backend API + WebSocket -- LOCKED.** See TESTING.md #4.
5. Frontend panel UI (columns, bottom analysis feed, settings, sound
   alerts), wrapped via pywebview.
6. Excel report generator + upload-back handler.

7. **Historical backtest -- deliberately last.** Pull a full day (or any
   past date range) of already-posted messages from the configured
   groups via Telethon's message history (`iter_messages`), replay them
   through the exact same `message_processor.py` functions used live,
   and review the raw-text-vs-LLM-JSON output the same way as the EOD
   JSONL review -- validating both the pipeline and LLM accuracy against
   real historical messages before trusting it fully live. Key details
   to get right when this gets built:
   - Must process messages in chronological order (oldest first --
     Telethon's `iter_messages` defaults newest-first, needs
     `reverse=True`), since the ANALYSIS same-day comparison logic
     depends on processing order.
   - Known limitation: Telegram does not expose edit history through the
     API, only the current (possibly-edited) text plus an `edit_date`
     flag. A backtest can see that a message WAS edited, but cannot
     replay the original-then-edited sequence the way live listening
     would have captured it.
   - Should write to a separate backtest database (or a `source=backtest`
     marker), not silently mixed into live production data, so backtests
     can be freely re-run without corrupting or duplicating real history.

## Notes for the next component (Telegram listener + DB writes)

- Real-model testing showed the LLM sometimes omits a JSON key entirely
  when its value would be null, rather than writing `"key": null`
  explicitly -- inconsistent between otherwise-identical calls. The
  prompts now say "always include every field, never omit a key," which
  should reduce this, but the code that reads these dicts and writes to
  SQLite must NOT assume every key is present. Always use
  `result.get("field_name")` (defaults to None), never
  `result["field_name"]` (raises KeyError if the model omitted it).

## Multiple targets (partial-booking levels)

Real messages often give several profit-booking levels (e.g. "target
155,160,175"), not one number. `target` (on `signal_trades`) and
`trade_target` (on `analysis_entries`) are both TEXT, not REAL --
holding a comma-separated string when multiple levels are given (e.g.
"155,160,175"), or just the single value as a string when there's only
one (e.g. "190"). Chose capturing everything over dropping data down to
one number, since partial booking across multiple levels is a standard
options pattern these groups will keep using. No migration needed for
an existing database -- SQLite's flexible typing accepts a text value
in a column declared REAL without any corruption to data already there
(verified directly before deciding this was safe). Target was already
informational-only in the Excel export (never used in the Net/PnL
formulas), so this has no knock-on effect there.

## Notify-only (ALERT) groups

Some groups are worth knowing about the instant they post, regardless of
content -- typically a group that mostly sends chart images. Through the
SIGNAL/ANALYSIS path those messages are worthless: Telethon's `raw_text`
holds only the text or caption, so an image-only message reaches the LLM
as an empty string and is (correctly) called noise, which goes to
`noise_log` and never reaches the UI. So a fourth role, `ALERT`, bypasses
the LLM entirely.

- **No LLM, no classification.** Every message from an ALERT group is
  recorded and alerts. The listener's dispatch checks the role first and
  returns straight after the write.
- **Own table, `alert_messages`.** Not `messages`: that table's
  `group_role` CHECK only allows SIGNAL/ANALYSIS and it carries LLM-output
  columns that don't apply. Columns: text/caption, `media_type`
  (text/photo/video/gif/voice/video_note/audio/sticker/document/poll/
  contact/location/other, from `classify_media`), `grouped_id`. A unique
  index on (group_id, telegram_msg_id) makes a duplicate delivery harmless.
- **Text-only alerts -- decided.** The panel shows the caption plus a
  label for what kind of message arrived ("Photo", "Video", ...), so an
  image with no caption is a visible "Photo / No caption" card rather than
  a blank row. Media is never downloaded: no disk usage, no download
  latency, nothing extra to secure. Look at the image in Telegram itself.
  Thumbnails (Telethon `download_media` + a served folder) are a possible
  later addition, deliberately not built.
- **Albums collapse in the UI, not in the database.** Telegram delivers
  several images sent together as separate messages sharing one
  `grouped_id`. Every one is stored (no data loss), but the frontend folds
  them into one card with a count ("Photo x3"), keeps the first non-empty
  caption (it can sit on any message of the album), and sounds the alarm
  once, not once per image.
- **Alarm = the existing three-note alert.** It plays for each new
  standalone alert, not on page load and not for the rest of an album.
- **Edits are ignored** for ALERT groups: the alert already fired, and
  `process_edited_message` finds nothing in `messages` to flag.
- **Display:** alerts appear in their own panel to the right of the
  analysis feed, visible only while at least one enabled ALERT group
  exists. Like the other panels it shows today's messages only (IST).
- **Backend:** a fourth polling source (`new_alert_message` events) and
  `GET /api/alert_messages`. The poll is guarded so a database that has
  not had `migrate_add_alert_role.py` run cannot break the other three
  event sources. Role values are now validated (400, not a database
  error).
- **Existing databases** need `migrate_add_alert_role.py` (rebuilds
  `groups_config` for the CHECK constraint, creates `alert_messages`). A
  fresh `create_database.py` already includes everything.

## Per-group notification sounds

Each group has its own sound (`groups_config.sound`), so you can tell
groups apart by ear and make the important ones impossible to miss.

- **Ten synthesised sounds, no audio files.** Built with the Web Audio
  API inside `frontend/index.html` (the block between `SOUNDS-BEGIN` and
  `SOUNDS-END`): Classic alert (the original three-note alarm), Soft
  chime, Double beep, Bell, Alarm clock, Fanfare, and four **loud** ones --
  Siren, Air horn, Klaxon, Red alert -- plus **None (silent)**. Nothing to
  ship, lose, or license. `sound_samples/` holds WAV renders of the same
  code purely so they can be auditioned outside the app.
- **Loudness is measured, not guessed.** The sounds are rendered offline
  through the same output chain the app uses and checked: no clipping
  (a soft tanh limiter follows the compressor), every sound audible, and
  the loud four at least 2x the RMS level (about +6 dB) of the others --
  currently about -2 to -5 dBFS RMS versus about -14 to -16. A web page
  cannot exceed the system volume; "loud" means near full scale at
  whatever volume the computer is set to. Turn the volume down before
  previewing the siren.
- **Stored as a plain id, no CHECK constraint**, so a new sound never needs
  a table rebuild. `backend_api.VALID_SOUNDS` validates it; a test fails if
  that list and the page's `SOUND_ORDER` ever disagree (they live in two
  places because the sounds are synthesised client-side).
- **Plays on every new item from the group**: trade signal, analysis
  entry, alert message. An album of images sounds once. Previewable in
  Settings and in the Add new group window (Play button, and on change).
- **Existing behaviour is preserved by the migration**: ANALYSIS groups
  get 'none' (new analysis entries were always silent), all others
  'classic'. In the Add new group window an Analysis row starts at None
  until you choose a sound yourself. A BOTH group set to a sound will
  also sound on its analysis entries.
- **Browsers block sound until the first click.** A banner in the header
  says so. An alert that fires while blocked is skipped, never queued: a
  queued one would blare late, all at once, on the next click.

## Add new group window (Telegram login inside the app)

Settings no longer asks for a group ID and name. "Add new group" opens a
window that logs in to Telegram (phone, then code, then the two-step
password if the account has one), lists every chat in a table (name, chat
ID, type, members, last activity), and lets you tick one or many, choosing
an alert type and a sound per row (or for all ticked rows at once) before
adding them in one step. It opens as a full layer over Settings rather than
an operating-system window, which behaves the same in the desktop app and
in a browser.

- **Its own Telegram session, `group_picker.session` -- never the
  listener's.** The listener holds `trade_dashboard.session` and is
  connected whenever the dashboard is in use. Telegram will not allow one
  login (auth key) to be used from two live connections at once: it
  replies AuthKeyDuplicatedError and invalidates the session, and the
  shared SQLite session file would also lock. A second login shows up as
  one more device in Telegram under Settings, Devices; "Log out of
  Telegram here" removes it and deletes the file. The cost: two
  one-time logins (the listener's, then this window's).
- **Connect on demand.** Connected during login and while the chat list
  is read, then disconnected; the session file is kept, so the next time
  the window opens it goes straight to the table with no code.
- **Errors are written for the person**: bad number format, wrong code,
  expired code, wrong password, flood-wait (with seconds), bad api_id.
- **Already-monitored groups** appear greyed with how they were added and
  cannot be ticked again.
- **Default view** shows groups, channels and Saved Messages (handy for
  testing); private chats and bots are behind a filter.
- **Adding is atomic**: `POST /api/groups/bulk` validates every row first
  and writes in one transaction, so one bad row adds nothing.
- **CORS tightened.** The API used to allow any origin. Now that endpoints
  can list your chats, any website open in your browser could have read
  them while the app ran, so it is limited to the app's own address
  (localhost / 127.0.0.1, port 8000). The page is served by the backend
  itself, so its own requests are unaffected.
- **Startup check.** If the database predates the ALERT or sound features
  the backend prints the exact migration to run instead of failing later.
- **Fallback.** `seed_groups.py` still works if the in-app login is ever
  unavailable.

## Clear all data (reset, keeping only the groups)

Settings has a **Clear all data** section that returns the dashboard to a
from-scratch state while keeping only `groups_config`.

- **Cleared:** every other table, the row-id counters (`sqlite_sequence`,
  so numbering restarts at 1), and the daily JSONL logs. The tables are
  found by asking SQLite what exists rather than from a fixed list, so a
  table added by a later feature (e.g. the backtest database work) is
  cleared too. `maintenance.py` holds the logic.
- **Kept / untouched:** groups (type, sound, on/off, date added); the
  Telegram session files and `config.yaml`. Sessions are credentials, not
  data, and deleting the listener's while it runs would break it.
- **Backup on by default.** SQLite's online-backup API copies the database
  (consistent even while the listener writes) into
  `backups/reset_<timestamp>/`, and the logs are moved there instead of
  deleted. Chosen because the Excel export (component 6) does not exist
  yet, so a backup is the only way back from a mistaken reset. Unticking it
  deletes for good. Backups are never pruned automatically.
- **Two-step confirmation**, in the window (type RESET) and again in the
  API (`confirm` must equal `RESET`), so a stray request cannot wipe the
  database.
- **All-or-nothing.** One transaction, taken with `BEGIN IMMEDIATE`; log
  files are only touched after it commits.
- **The live feed must survive it.** The backend's poller remembers the
  highest row id it has pushed. After a reset ids restart at 1, so without
  zeroing those counters every new trade/alert would look "already seen" and
  never reach the screen. The endpoint zeroes them with no `await` between
  commit and zeroing, so the poll loop cannot run in between, and
  broadcasts `data_reset` so every open window reloads. Covered by a test
  that proves the lost-row bug is real and that the zeroing fixes it.
- **Known edge:** a message whose LLM call is still in flight during the
  reset is written just after it, and an in-flight analysis entry could
  carry a `previous_entry_id` pointing at a row that no longer exists. The
  window says to do it when no messages are arriving; no attempt is made to
  pause the listener (separate process, no channel to it).
- **Same-site check on every state-changing request.** CORS stops other
  websites *reading* responses, but browsers still *send* simple
  cross-site POSTs, and a destructive endpoint should not rely on a
  well-known confirmation word. A middleware refuses POST/PUT/PATCH/DELETE
  whose `Origin` names any site other than the app's own address.
  Requests with no Origin (curl, scripts on this machine) pass.

## Open questions / pending decisions

None currently.
