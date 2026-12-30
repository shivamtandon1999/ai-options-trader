# Contributing

Thanks for taking an interest. This project is small and opinionated, and
contributions of every size are welcome: a typo fix, a test, a better prompt,
a new sound, a whole feature from the [roadmap](ROADMAP.md).

## One rule above all: protect other people's content

The tool reads messages from private Telegram groups. **Never put real group
content or identifiers in an issue, pull request, test, or screenshot.**

- No real group names, chat IDs, usernames, phone numbers, invite links or
  session files.
- No real messages copied from a group. Write synthetic ones in the same
  style, for example `NIFTY 24500 CE buy above 145, SL 120, target 190`.
- Scrub logs before pasting them. Daily logs in `logs/` contain raw messages.
- Blur names and numbers in screenshots.

If a sample is useful for parser accuracy, anonymize it first (change the
numbers and any wording that could identify the author).

## Getting set up

```bash
git clone https://github.com/YOUR-USERNAME/trade-dashboard.git
cd trade-dashboard
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp config.example.yaml config.yaml
python run_offline_tests.py
```

`run_offline_tests.py` needs no Telegram account, no Ollama and no internet.
It should end with `All 8 suites passed`. If it doesn't on a fresh checkout,
that is a bug, so please open an issue.

For running the whole app (Telegram login, Ollama, the desktop window), see
[docs/SETUP.md](docs/SETUP.md).

## Before you open a pull request

1. Run `python run_offline_tests.py`. CI runs the same thing on Python 3.11
   and 3.12.
2. **Add or update a test** for any behaviour you change. Tests live next to
   the code as `test_*.py`. Telegram is replaced by a stand-in client in
   `test_group_sounds_and_picker.py`, and LLM calls are patched out with
   `unittest.mock`, so new tests don't need any live service.
3. **Record design decisions** in [docs/DESIGN_LOG.md](docs/DESIGN_LOG.md).
   The convention here is that the log explains *why*, including what was
   tried and rejected, not just what the code does.
4. Keep comments for the reasons behind a choice, not for restating the code.
5. Keep a pull request to one change, and say in its description how you
   tested it.

## Recipes for common changes

**Change the LLM prompts** (`llm_parser.py`). Prompts here grew out of real
accuracy bugs, so each rule usually has a worked example behind it. Add the
failing message as a case in `test_llm_parser.py`, and run its Part 2 against
a real Ollama model before and after. Generation runs at `temperature=0` on
purpose (see the Model choice section of the design log). If you're
proposing a different default model, include before/after numbers.

**Add a notification sound.** Sounds are synthesised in the `SOUNDS` block of
`frontend/index.html` (marked `SOUNDS-BEGIN` / `SOUNDS-END`). Add the entry
and its id to `SOUND_ORDER`, then add the id to `VALID_SOUNDS` in
`backend_api.py`. `test_group_sounds_and_picker.py` fails if the two lists
disagree. Keep every gain ramp above zero (browsers throw on an exponential
ramp to 0) and avoid clipping.

**Add a group type (role).** Roles are enforced by a `CHECK` constraint, and
SQLite can't alter one in place, so a new role needs: the role in
`schema.sql`, a table-rebuild migration (copy `migrate_add_alert_role.py`,
which also shows how to preserve other columns), the dispatch branch in
`telegram_listener.py`, `VALID_ROLES` in `backend_api.py`, and the frontend
dropdowns. The startup check `schema_problems()` in `backend_api.py` should
tell people which migration to run.

**Change the database schema.** Update `schema.sql` for fresh installs *and*
write an idempotent `migrate_*.py` for existing databases (safe to re-run,
and safe in either order with the others). "Clear all data"
(`maintenance.py`) finds tables dynamically, so new tables are handled
without edits.

## Reporting bugs

Open an issue with: what you did, what you expected, what happened, your OS
and Python version, and the relevant (scrubbed) terminal output.

**Security:** the Telegram session files (`*.session`) and `config.yaml` are
equivalent to a login. If you find a way they or any chat content could leak,
please use GitHub's private vulnerability reporting (the repository's
Security tab) rather than a public issue.

## Be kind

Assume good intent, review the code and not the person, and remember that
this is something people build and maintain in their spare time.
