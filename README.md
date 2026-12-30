# Trade Dashboard

**A local-first desktop dashboard that listens to the Telegram trading groups you already belong to, uses a local LLM to turn messy chat into structured trade signals, and keeps an honest record of what was said and when. You place every trade yourself.**

![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Python 3.11 | 3.12](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
![Runs locally](https://img.shields.io/badge/LLM-local%20via%20Ollama-informational)
![Status: beta](https://img.shields.io/badge/status-beta-orange)
<!-- After you push to GitHub, add the test badge (replace shivamtandon1999):
[![tests](https://github.com/shivamtandon1999/trade-dashboard/actions/workflows/tests.yml/badge.svg)](https://github.com/shivamtandon1999/trade-dashboard/actions/workflows/tests.yml)
-->

<!-- Screenshots: add a picture of the dashboard here once you have one, e.g.
![Dashboard](docs/images/dashboard.png)
-->

## Why this exists

Trading groups on Telegram are noisy. A single group can post dozens of messages an hour: real calls buried in chatter, targets quietly edited after the fact, screenshots with no text. Following several of them means constant scrolling, and there is rarely a trustworthy record to look back on when you ask the obvious question: *was this group actually any good?*

This project is an attempt to fix that, built on three principles:

1. **Local and private.** Everything runs on your own machine. Messages are parsed by a model running locally through [Ollama](https://ollama.com). No group content is sent to a cloud service.
2. **You decide.** It never connects to a broker, never places an order, and never sends a message to any chat. It surfaces and organises; you act.
3. **A transparent record.** Every processed message is kept, including what changed after it was posted, so a group's track record can be checked rather than remembered.

## What it does

**Capture and understand**
- Watches the groups you are a member of, live, using your own Telegram account ([Telethon](https://github.com/LonamiWebs/Telethon)). It is read-only.
- Four group types: **Signal** (trade calls), **Analysis** (market commentary), **Both**, and **Alert** (notify only).
- A local LLM (default `qwen3:8b`, temperature 0) extracts instrument, strike, CE/PE, entry, trigger conditions, stop-loss and one or several targets. Anything not stated stays **empty** instead of being guessed.
- Analysis groups: each message is compared with that group's previous message *from the same day*, producing a short "what changed and why" note, or an explicit "no change".
- **Edits are tracked, not hidden.** An edited call is re-parsed, changed fields are highlighted, a running diff is kept (`entry: 145 -> 150`), and the raw before/after text is stored.
- Pure noise is filtered out into a separate log and never shown.

**Notice what matters**
- **Alert groups** notify on *every* message, including image-only ones that no text parser could classify. The card shows the caption plus what kind of message arrived (Photo, Video, Voice note, ...); several images sent together fold into one card.
- **Per-group sounds.** Ten built-in sounds, synthesised in the browser with the Web Audio API (so no audio files to manage): six everyday ones and four deliberately loud ones (siren, air horn, klaxon, red alert), or silent. Previews are in [`sound_samples/`](sound_samples/).

**Manage it from the app**
- **Add new group** window: log in to Telegram inside the app (phone, code, optional two-step password), see all your chats in a table, tick one or many, choose an alert type and a sound for each, and add them in one step.
- **Clear all data**: resets everything to a from-scratch state while keeping your groups, with an optional backup first.

**Built for review**
- A daily JSONL log of every message and the raw LLM output, for checking parsing quality at the end of the day.
- A dark, terminal-style interface; numbers are in a monospace font so columns line up.

## How it works

```mermaid
flowchart LR
    TG["Telegram groups<br/>you belong to"] -->|"Telethon (read-only)"| L["Listener<br/>telegram_listener.py"]
    L --> R{"Group type"}
    R -->|"Signal / Analysis / Both"| LLM["Local LLM<br/>Ollama, qwen3:8b"]
    R -->|"Alert"| DB
    LLM --> DB[("SQLite")]
    L -.->|"raw log"| J["Daily JSONL logs"]
    DB --> API["Backend<br/>FastAPI: REST + WebSocket"]
    API --> UI["Dashboard window<br/>pywebview + HTML/JS"]
```

The listener and the backend are **separate processes** that share one SQLite database (WAL mode). Inside the listener, one shared connection is guarded by a lock, and the slow LLM call (7 to 12 seconds on the author's 8 GB GPU) always runs *outside* the lock, so a burst of messages is processed in parallel without ever producing a "database is locked" error. The reasoning behind this and other decisions is in [docs/DESIGN_LOG.md](docs/DESIGN_LOG.md).

## Quick start

You need Python 3.11 or 3.12, [Ollama](https://ollama.com) with the model pulled (`ollama pull qwen3:8b`), and Telegram API credentials from [my.telegram.org](https://my.telegram.org). The full step-by-step guide, with Windows PowerShell commands and troubleshooting, is in **[docs/SETUP.md](docs/SETUP.md)**.

```bash
git clone https://github.com/shivamtandon1999/trade-dashboard.git
cd trade-dashboard

python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

cp config.example.yaml config.yaml   # then add your Telegram api_id and api_hash
python create_database.py

python list_telegram_groups.py       # one-time Telegram login for the listener
python desktop_app.py                # opens the app: Settings -> Add new group
python telegram_listener.py          # in a second terminal
```

> **Platform note:** built and used on Windows. macOS and Linux should work but have not been tested by the author; `pywebview` needs extra system libraries there.

## Project layout

```
trade-dashboard/
├── telegram_listener.py     live capture; routes each message by group type
├── message_processor.py     per-message logic: LLM call, DB writes, edits, alerts
├── llm_parser.py            prompts and Ollama client for Signal and Analysis parsing
├── backend_api.py           FastAPI: REST + WebSocket live push; serves the UI
├── telegram_picker.py       in-app Telegram login and chat list (its own session)
├── maintenance.py           "Clear all data": keeps groups, optional backup
├── desktop_app.py           starts the backend and opens the native window
├── frontend/index.html      the whole UI (HTML/CSS/JS, including the sound synthesis)
├── schema.sql               database schema
├── create_database.py       creates the database
├── migrate_*.py             idempotent migrations for databases from older versions
├── db.py, config.py, jsonl_logger.py
├── list_telegram_groups.py, seed_groups.py, inspect_db.py     helper scripts
├── sound_samples/           WAV renders of the built-in sounds
├── test_*.py                tests
├── run_offline_tests.py     runs every offline test; used by CI
└── docs/                    SETUP.md, DESIGN_LOG.md, TESTING.md
```

## Testing

```bash
python run_offline_tests.py
```

Runs the whole offline suite in a few seconds, with **no Telegram account, no Ollama and no internet**: Telegram is replaced by a stand-in client that behaves like Telethon's, and LLM calls are patched out. It covers the database schema and migrations, message processing (including a threaded stress test for lock errors), edit tracking, the ALERT role, per-group sounds, the login and chat-picker flow (wrong codes, two-step passwords, flood-waits, unreachable network), "Clear all data" (including that the live feed keeps working afterwards), and the API's origin protections. CI runs it on Python 3.11 and 3.12.

Tests that need live services (an Ollama accuracy run, a parallelism benchmark, a WebSocket check) are run by hand; see [docs/TESTING.md](docs/TESTING.md).

## Known limitations

- **Tuned for one niche.** The parsing prompts target Indian index-options message styles (NIFTY, BANKNIFTY, CE/PE option *buying* calls), and "today" is computed in IST. Other markets would need prompt and timezone work; see the roadmap.
- **A small local model makes mistakes.** The original message text is always kept next to the extracted fields. Check numbers against it before acting.
- **No outcome tracking yet.** It does not follow prices or detect stop-loss or target hits; you record results yourself. An Excel report with an upload-back path is designed but not built.
- **Alerts are a sound and an in-window card.** There are no operating-system pop-ups yet.
- **Speed.** Roughly 7 to 12 seconds per message on the author's 8 GB RTX 3070 Ti. With Ollama parallelism set to about 5, a burst of around 25 messages clears in roughly 50 to 60 seconds (over 4 minutes one at a time). Smaller models or trimmed prompts are the next levers.

## Roadmap

Where this could go, including the AI features I would like to build next (reading chart screenshots with a local vision model, transcribing voice notes, edit-integrity reports, and "ask your own data" in plain English) is in **[ROADMAP.md](ROADMAP.md)**. Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## Responsible use

- **Not financial advice.** This is a personal record-keeping and reading aid. It does not recommend trades or judge whether a call is good. Trading derivatives can lose you more than you expected; the author accepts no liability for trading decisions or losses.
- **Respect the groups you read.** Use it only in groups you are a legitimate member of, follow their rules, and do not redistribute their content. Messages may be private or copyrighted; keep what the tool stores for your own use.
- **Telegram's terms apply.** It logs in as your own account and only reads. It never sends messages, and it does not scrape groups you aren't in. You are responsible for using Telegram's API within its terms. This project is not affiliated with or endorsed by Telegram.
- **Sharing results.** If you ever publish signals or performance claims built from this data, check the rules for that where you live; some places regulate trade recommendations.
- **Protect your session.** The `.session` files and `config.yaml` are equivalent to a login. They are git-ignored; never share or commit them.

## Acknowledgements

Built on [Telethon](https://github.com/LonamiWebs/Telethon), [Ollama](https://ollama.com), the [Qwen](https://github.com/QwenLM/Qwen3) models, [FastAPI](https://fastapi.tiangolo.com), [uvicorn](https://www.uvicorn.org), [pywebview](https://pywebview.flowrl.com) and SQLite.

## License

[MIT](LICENSE)
