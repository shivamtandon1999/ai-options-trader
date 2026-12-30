# Setup, run and test guide (from scratch)

Written for Windows + PowerShell, since that is what this project was built and
used on. Mac/Linux equivalents are noted where they differ (they should work, but
have not been tested by the author).

Everything Python-related is installed inside a virtual environment
(`.venv`) in the project folder. Nothing is installed globally.

---

## 0. What you need installed first

| Needed | Check with | Notes |
|---|---|---|
| Python 3.11 or 3.12 | `py --version` | 3.13+ can fail to install `pywebview` (its `pythonnet` dependency lags behind new Python versions). |
| Ollama with `qwen3:8b` | `ollama list` | If `qwen3:8b` is missing: `ollama pull qwen3:8b`. |
| Microsoft Edge WebView2 Runtime | usually preinstalled on Windows 10/11 | `pywebview` draws its window with it. If the app window opens blank, install it from Microsoft. |
| A Telegram account that is a member of every group you want to watch | | The listener logs in as **you**, not as a bot. |

---

## 1. Get the code, in a folder that is NOT synced

Clone the repository (or download it as a zip from GitHub and unzip it) to
something like `C:\trade-dashboard`, **not** inside OneDrive/Dropbox. The
SQLite database and the Telegram session files are sensitive to cloud-sync
tools touching them while they are in use.

```powershell
git clone https://github.com/YOUR-USERNAME/trade-dashboard.git C:\trade-dashboard
cd C:\trade-dashboard
```

Every command below is run from this folder.

---

## 2. Create the virtual environment and install packages

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Your prompt should now start with `(.venv)`. **Activate it again in every
new terminal** you open for this project.

If PowerShell refuses to run `Activate.ps1`:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Mac/Linux: `python3 -m venv .venv && source .venv/bin/activate`

---

## 3. Get Telegram API credentials

1. Go to https://my.telegram.org and log in with your phone number.
2. Open **API development tools** and create an application (any name).
3. Copy the **api_id** (a number) and **api_hash** (a long hex string).

---

## 4. Create `config.yaml`

```powershell
copy config.example.yaml config.yaml
notepad config.yaml
```

Fill in `telegram.api_id` and `telegram.api_hash`. The rest can stay as
is. Both the listener and the app's "Add new group" window read these.

`config.yaml` and the `.session` files (steps 7 and 8) are as sensitive
as your login. Never share or commit them.

---

## 5. Check Ollama

```powershell
ollama list
curl.exe http://localhost:11434/api/tags
```

Both should work and show `qwen3:8b`. If the second fails, Ollama is not
running: start the tray app, or run `ollama serve` in its own terminal.

**Parallel requests (recommended).** Quit the tray app (right-click the
icon, Quit), then in a separate PowerShell window:

```powershell
$env:OLLAMA_NUM_PARALLEL="3"
& "$env:LOCALAPPDATA/Programs/Ollama/ollama.exe" serve
```

Leave that window open. (Permanent alternative: `setx OLLAMA_NUM_PARALLEL 3`,
then restart Ollama.) On 8 GB of VRAM, 3 to 5 is the realistic ceiling.

Ollama is only needed for SIGNAL, ANALYSIS and BOTH groups. **ALERT
groups never touch it.**

---

## 6. Create the database

```powershell
python create_database.py
```

Expected: `Created ./trades.db from schema.sql`. This already includes the
ALERT role, the `alert_messages` table and per-group sounds.

> Only if you ever reuse an OLD `trades.db`: run
> `python migrate_add_alert_role.py` and `python migrate_add_group_sound.py`
> (either order, both safe to re-run). The app also prints
> `DATABASE OUT OF DATE` with the exact command if you forget. Not needed
> for a fresh start.

---

## 7. Log the LISTENER in to Telegram (one time)

The listener needs its own login. If a `trade_dashboard.session*` file
exists from before, delete it for a clean start:

```powershell
Remove-Item .\trade_dashboard.session* -ErrorAction SilentlyContinue
python list_telegram_groups.py
```

It asks for:
1. **Phone number**, with country code, e.g. `+919876543210`
2. **Login code**, which arrives inside the Telegram app (the chat named
   "Telegram"), not usually by SMS
3. **2FA password**, only if you set one on Telegram

This creates `trade_dashboard.session` and prints every chat you can see
with its ID. You don't need to note anything down: you'll pick groups in
the app next. (Don't run this while the listener is running.)

> **Why two Telegram logins?** The listener keeps its login connected all
> day. Telegram does not allow one login to be used from two places at
> once (it cancels it), so the app's "Add new group" window (step 8) logs
> in separately, with its own session. In Telegram it shows up as one
> extra device under Settings, Devices, and you can remove it from the
> window with "Log out of Telegram here". You do each login once.

---

## 8. Start the app and add your groups

```powershell
python desktop_app.py
```

The app window opens. **Click once anywhere inside it.** Browsers refuse
to play sound until you do, and the banner "Sound is off until you click
anywhere in this window" disappears once you have.

Open Settings (gear icon, top right), then press **Add new group**. A
window opens on top:

1. **Enter your phone number** with the country code, press Send code.
2. **Enter the code** Telegram sends you (and your two-step password if
   asked). Wrong codes show a clear message; you can go back and use a
   different number.
3. A **table of all your chats** appears: name, chat ID, type, members,
   last activity. By default it shows groups, channels and Saved
   Messages; use the filter for private chats and bots, and the search box
   for a name or ID. Groups you already monitor are greyed out.
4. **Tick the groups** you want (one or many; the box in the header ticks
   everything shown).
5. For each tick, choose an **Alert type** and a **Sound** in that row,
   or tick several and use **For selected** at the top to set them all
   at once. Press **Play** next to a sound to hear it.
6. Press **Add N groups**.

The next time you open this window you go straight to the table, with no
code needed.

| Alert type | What happens to each message |
|---|---|
| Signal | LLM extracts trade calls; noise is dropped |
| Analysis | LLM summarises the view and what changed |
| Both | Signal parser first, analysis parser if that says noise |
| **Alert (notify only)** | **No LLM. Every message (text or image) shows in the Alerts panel and sounds the alarm.** |

For Alert groups the panel shows the caption/text plus what kind of
message it was ("Photo", "Video", ...). Images are not downloaded; open
Telegram to look at them. Several images sent together show as one card
("Photo ×3") with one alarm.

You can change any group's type, sound, on/off state or remove it later in
Settings. The listener picks changes up on the next message, with no
restart. (Fallback if the in-app login ever fails: edit `seed_groups.py`
and run `python seed_groups.py`.)

### The sounds

Each group plays its own sound for every new item (trade signal, analysis
entry, alert message). All ten are generated by the app itself, so there
are no audio files to manage. Short WAV copies are in `sound_samples\` if
you want to listen without opening the app.

| Sound | Character |
|---|---|
| Classic alert | the original three-note rising alarm |
| Soft chime | gentle two-note chime |
| Double beep | two sharp beeps |
| Bell | struck bell, three rings |
| Alarm clock | rapid piercing beeps |
| Fanfare | short rising fanfare |
| **Siren (loud)** | sweeping emergency siren, about 4 seconds |
| **Air horn (loud)** | two long horn blasts |
| **Klaxon (loud)** | three submarine-style horn blasts |
| **Red alert (loud)** | fast two-tone alarm, about 3 seconds |
| None (silent) | no sound |

The four loud ones are deliberately near full scale (about 6 dB or more
above the others). **Lower your computer's volume before you press Play
on them.** A page can never go louder than the volume the computer is set
to.

An Analysis group starts silent (new analysis entries never beeped before
this feature); pick a sound for it if you want one.

---

## 9. Start the listener

In a **second** terminal:

```powershell
cd C:\trade-dashboard
.\.venv\Scripts\Activate.ps1
python telegram_listener.py
```

It lists your groups, for example `[on]  ALERT    Chart Images (-100...)`,
then prints `Listener running.` If you start it before adding any groups it
simply waits, and picks groups up as you add them in the app.

---

## 10. Test everything

### Level 1: offline (no Telegram, no Ollama)

```powershell
python test_schema.py
python test_alert_role.py
python test_group_sounds_and_picker.py
python test_reset_data.py
python test_backend_api.py
python test_message_processor.py     # type n when asked about Part 2
python test_db_concurrency.py
python test_llm_parser.py            # type n when asked about Part 2
```

Expected: every line says `PASS`, and each script ends with a "passed" /
"completed" line (`All ALERT role tests passed.`,
`All group sound and picker tests passed.`,
`All clear-all-data tests passed.`). These use their own
temporary databases and never touch `trades.db`. They do not talk to
Telegram: the login flow is tested against a stand-in that behaves like
Telegram's library.

### Level 2: needs Ollama running

```powershell
python test_llm_parser.py            # type y this time
python test_ollama_parallel.py       # only if you set OLLAMA_NUM_PARALLEL=3
```

### Level 3: live, end to end, using your own Saved Messages

1. App running (step 8), listener running (step 9).
2. In the app: Settings, **Add new group**, log in, tick **Saved
   Messages**, set Alert type to **Alert (notify only)** and Sound to
   **Air horn (loud)** (volume down first), press **Add 1 group**.
3. In Telegram open **Saved Messages** and send, one at a time:
   1. a text: `levels for tomorrow`
   2. a photo with no caption
   3. a photo with the caption `swing setup`
   4. three photos selected and sent together (an album)

**Expected in the app (Alerts panel, right of the Analysis feed):**
- the text card shows your text, labelled "Text"
- the bare photo shows "Photo" and "No caption"
- the captioned photo shows "swing setup"
- the album is ONE card labelled "Photo ×3"
- the air horn plays once for each of the first three, and once for the
  whole album

**Expected in the listener terminal:** lines like
`[ALERT] Saved Messages: <photo> ''`

4. In Settings, change that group's sound to **Siren** and then to
   **None**, and send another message each time: you should hear the
   siren, then nothing. Press **Play** on a few sounds to audition them.
5. Open **Add new group** again: Saved Messages is now greyed out as
   "Already added", and you went straight to the table with no code.
6. `python inspect_db.py` should show the messages under `alert_messages`
   and nothing for them in `messages` or `noise_log`.

**Optional regression check of the old roles** (needs Ollama): change
Saved Messages to **Signal** in Settings, then send
`NIFTY 24500 CE buy above 145 SL 120 target 190`. A trade card should
appear in a column for that group.

If the window will not open, run the backend yourself and use a browser
(stop `desktop_app.py` first, they share port 8000):
```powershell
uvicorn backend_api:app
```
then open http://localhost:8000

### Clean up after testing (do this before real use)

The test phase puts fake rows in the database and fake lines in the daily
log, which you review at end of day. Start the real run clean, from the app:

1. In Settings, remove the `Saved Messages` test group with its bin icon
   (or keep it if you like). Groups are the one thing the next step keeps.
2. In Settings, scroll to **Clear all data**, press **Clear all data…**,
   untick **Save a backup copy first** (you don't want to keep test data),
   type `RESET` and press **Clear all data**.

See "Clearing data" below for exactly what that does. It also works while
the app and the listener are running; there is no need to stop anything.

(Offline tests also write into `logs\`; the same button clears those.)

---

## 11. Clearing data (start from scratch, keep your groups)

Settings, **Clear all data**. Use it after testing, or to start a new
tracking period.

**Cleared:** every trade, analysis entry, alert, edit history, noise log
entry and raw message; the row numbering (it starts again at 1); and the
daily log files in `logs\`.

**Kept:** all your groups, with their alert types, sounds and on/off
settings.

**Not touched:** the Telegram logins (`trade_dashboard.session` and
`group_picker.session`) and `config.yaml`. They are credentials and
settings, not data, and removing the listener's login while it is running
would break it. You stay logged in.

How it works:
- Two steps on purpose: press **Clear all data…**, then type `RESET`. It
  cannot be undone, so the button stays locked until you do.
- **Save a backup copy first** is ticked by default. The database is
  copied, and the daily logs are moved, into
  `backups\reset_<date>_<time>\` next to the database. The dashboard is
  empty either way, but nothing is lost for good. Untick it to delete for
  good. The `backups` folder is never cleaned up automatically, so delete
  old ones yourself when you no longer need them.
- It is all-or-nothing: if anything goes wrong, nothing is deleted and you
  get a message saying so.
- It works while everything is running. Every open window empties itself,
  and the live feed carries on as normal: the first alert afterwards
  appears straight away.
- Best done when no messages are arriving. A message still being processed
  by the language model at that moment can land just after the clear.
- If the summary says a log file could not be removed, something still had
  it open. Close it and clear again.

To restore from a backup: close the app and listener, then copy the
`trades.db` from the backup folder over the one in the project folder (and
the `logs` files back into `logs\` if you want them).

---

## 12. Normal daily run

1. Make sure Ollama is running (only needed for non-ALERT groups).
2. **Terminal 1:**
   ```powershell
   cd C:\trade-dashboard
   .\.venv\Scripts\Activate.ps1
   python telegram_listener.py
   ```
3. **Terminal 2:**
   ```powershell
   cd C:\trade-dashboard
   .\.venv\Scripts\Activate.ps1
   python desktop_app.py
   ```
4. Click once in the app window so alerts can make sound (watch for the
   banner). Keep both running while the market is open. Stop the listener
   with Ctrl+C.

The alert is a sound plus a card in the window. There is no Windows
pop-up notification, so keep the sound on and the window open.

At end of day, `logs\<date>.jsonl` holds every message processed (ALERT
messages included, with `llm_output` null) for the parsing-quality review.

---

## 13. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `ModuleNotFoundError: yaml` (or telethon, fastapi, ...) | The venv is not active in this terminal. Run `.\.venv\Scripts\Activate.ps1`. |
| `FileNotFoundError: ... config.yaml` | Run from the project folder, and do step 4. |
| `pywebview` / `pythonnet` fails to install | Use Python 3.11 or 3.12 (step 0), recreate the venv. |
| Banner "Sound is off until you click anywhere in this window" | Normal after launch. Click once in the window. If it keeps coming back, check Windows volume and that the app is not muted. |
| App says `DATABASE OUT OF DATE: ... run: python migrate_...` | The database predates a feature. Run the command it names (step 6 note). |
| Add new group: "Telegram rejected the api_id / api_hash" | `config.yaml` has wrong values. Recopy them from my.telegram.org and restart the app. |
| Add new group: no code arrives | Look in the Telegram app chat named "Telegram" (not SMS). Use the country code. Too many attempts triggers "wait N seconds"; wait it out. |
| Add new group: "Telegram invalidated this login..." | The same login was used twice at once. Press "Log out of Telegram here", then log in again. |
| `sqlite3.OperationalError: database is locked` during a Telegram login in a terminal | Another program is using that `.session` file. Close it (usually a running listener). |
| `CHECK constraint failed` when adding an ALERT group | The database predates the ALERT role. Run `python migrate_add_alert_role.py`. |
| LLM errors, `Connection refused ... 11434` | Ollama is not running (step 5). ALERT groups are unaffected. |
| Blank app window | WebView2 Runtime missing. Install it, or use the browser route in step 10. |
| `address already in use` on port 8000 | `desktop_app.py` and `uvicorn` are both running. Use only one. |
| Nothing appears for a group | In Settings check it is **On**; that your account is a member; that the listener is running. Messages from unmonitored chats are ignored silently, by design. |
| Images from a Signal/Analysis group never show | Expected. They carry no text, so the LLM calls them noise. Use Alert type for a group where every message matters. |
| Clear all data says "Nothing was deleted ... database is locked" | A message was being written at that instant. Wait a few seconds and try again. |
| Clear all data says a log file could not be removed | Something still has that file open. Close it, then clear again. |
| A group plays no sound | Check its sound in Settings is not None, and that the banner is not showing. |
