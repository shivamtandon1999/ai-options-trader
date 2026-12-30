"""
Shared helper for opening SQLite connections safely under concurrent
access.

Two complementary approaches are supported:
  - Per-thread connections (shared_across_threads=False, the default):
    each caller gets its own connection. Safe on its own, but under real
    concurrency SQLite's single-writer-at-a-time rule means multiple
    connections can still contend for the write lock.
  - One shared connection (shared_across_threads=True) protected by an
    explicit threading.Lock() that callers hold around their database
    work. This is what telegram_listener.py actually uses: it guarantees
    only one thread ever touches the database at a time by construction,
    which is what actually prevents "database is locked" errors --
    rather than hoping SQLite's own busy-timeout behaves consistently
    across platforms and filesystems.

Either way, every connection also gets:
  - timeout=30.0: if the write lock is briefly held elsewhere, wait up
    to 30s for it instead of raising "database is locked" almost
    immediately (the sqlite3 default is effectively no wait).
  - WAL mode: reduces reader/writer blocking compared to the default
    journal mode. Still only one writer at a time either way -- the
    shared-lock pattern above is what actually eliminates contention.
"""
import sqlite3

from config import CONFIG


def get_connection(path: str = None, shared_across_threads: bool = False) -> sqlite3.Connection:
    path = path or CONFIG.database.path
    conn = sqlite3.connect(path, timeout=30.0, check_same_thread=not shared_across_threads)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn
