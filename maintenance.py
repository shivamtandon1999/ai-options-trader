"""
"Clear all data": puts the dashboard back to a from-scratch state while
keeping only the groups.

KEPT:     groups_config (every group with its alert type, sound, on/off).
CLEARED:  every other table in the database (trades, analysis entries,
          alerts, edit history, noise log, raw messages, ...), the row-ID
          counters (so numbering starts at 1 again), and the daily JSONL
          log files.
UNTOUCHED: the Telegram login files (*.session) and config.yaml. Those are
          credentials/settings, not data, and deleting the listener's
          session while it is running would break it.

The tables to clear are found by asking SQLite what exists, not from a
hard-coded list, so a table added by a future feature is cleared too
without anyone having to remember to update this file.

With backup=True (the default) the database is first copied, using
SQLite's own online-backup API so the copy is consistent even while the
listener is writing, into  <database folder>/backups/reset_<timestamp>/ ,
and the JSONL logs are MOVED there instead of deleted. With backup=False
nothing is kept. Either way the live dashboard is empty afterwards.

All deletes run in ONE transaction: if anything fails part-way, nothing
has been deleted.
"""
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

KEEP_TABLES = {"groups_config"}


def data_tables(conn: sqlite3.Connection) -> list:
    """Every table that will be cleared: all except groups_config and SQLite's own."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows if r[0] not in KEEP_TABLES]


def _database_file(conn: sqlite3.Connection) -> Optional[str]:
    for _seq, name, path in conn.execute("PRAGMA database_list").fetchall():
        if name == "main":
            return path or None
    return None


def _unique_backup_dir(base: Path, now: datetime) -> Path:
    stamp = now.strftime("%Y%m%d_%H%M%S")
    candidate = base / f"reset_{stamp}"
    n = 2
    while candidate.exists():          # two resets within one second
        candidate = base / f"reset_{stamp}_{n}"
        n += 1
    return candidate


def reset_all_data(conn: sqlite3.Connection, log_dir: str, backup: bool = True,
                   now: Optional[datetime] = None) -> dict:
    now = now or datetime.now()
    tables = data_tables(conn)

    # ---- 1. optional backup of the database, taken before anything is deleted ----
    backup_dir = None
    if backup:
        db_file = _database_file(conn)
        if not db_file:
            raise ValueError("Cannot make a backup of an in-memory database.")
        backup_dir = _unique_backup_dir(Path(db_file).resolve().parent / "backups", now)
        backup_dir.mkdir(parents=True)
        dest = sqlite3.connect(str(backup_dir / Path(db_file).name))
        try:
            conn.backup(dest)
        finally:
            dest.close()

    # ---- 2. one transaction: take the write lock, clear everything, commit ----
    rows_deleted = {}
    try:
        conn.execute("BEGIN IMMEDIATE")
        for t in tables:
            rows_deleted[t] = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            conn.execute(f'DELETE FROM "{t}"')
        has_sequences = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'sqlite_sequence'"
        ).fetchone()
        if has_sequences and tables:
            marks = ",".join("?" for _ in tables)
            conn.execute(f"DELETE FROM sqlite_sequence WHERE name IN ({marks})", tables)
        groups_kept = conn.execute("SELECT COUNT(*) FROM groups_config").fetchone()[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    # ---- 3. best effort: hand the freed space back to the disk ----
    vacuumed = True
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("VACUUM")
    except sqlite3.OperationalError:
        vacuumed = False       # another connection was busy; harmless, space is reused later

    # ---- 4. the daily JSONL logs: moved into the backup, or deleted ----
    log_files = sorted(Path(log_dir).glob("*.jsonl")) if Path(log_dir).is_dir() else []
    removed, failed = 0, []
    logs_dest = None
    if backup_dir is not None and log_files:
        logs_dest = backup_dir / "logs"
        logs_dest.mkdir()
    for f in log_files:
        try:
            if logs_dest is not None:
                shutil.move(str(f), str(logs_dest / f.name))
            else:
                f.unlink()
            removed += 1
        except OSError:
            failed.append(f.name)     # e.g. Windows still has it open for an instant

    return {
        "status": "ok",
        "rows_deleted": rows_deleted,
        "total_rows": sum(rows_deleted.values()),
        "groups_kept": groups_kept,
        "log_files_removed": removed,
        "log_files_failed": failed,
        "vacuumed": vacuumed,
        "backup": None if backup_dir is None else {
            "folder": str(backup_dir),
            "database": str(backup_dir / Path(_database_file(conn)).name),
            "log_files": removed if logs_dest is not None else 0,
        },
    }
