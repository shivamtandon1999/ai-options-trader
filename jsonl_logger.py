"""
Appends structured entries to a daily JSONL log file, independent of the
SQLite writes. See docs/DESIGN_LOG.md's "EOD raw logging" section for why
JSONL (append-only friendly) and what each line contains.
"""
import json
import os
from datetime import date, datetime

from config import CONFIG


def _log_dir() -> str:
    logging_cfg = getattr(CONFIG, "logging", None)
    return getattr(logging_cfg, "log_dir", "./logs") if logging_cfg else "./logs"


def _log_path_for(day: date) -> str:
    log_dir = _log_dir()
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, f"{day.isoformat()}.jsonl")


def append_jsonl_log(entry: dict, day: date = None) -> str:
    day = day or date.today()
    path = _log_path_for(day)
    full_entry = {**entry, "logged_at": datetime.now().isoformat()}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(full_entry, default=str) + "\n")
    return path
