"""
One-time migration: adds the noise_log table (and its index) to an
existing database that predates this schema change. Safe to re-run --
checks first, does nothing if the table already exists.

Run:
    python migrate_add_noise_log.py
"""
import sqlite3

from config import CONFIG

conn = sqlite3.connect(CONFIG.database.path)
cur = conn.cursor()

cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='noise_log'")
if cur.fetchone():
    print("noise_log table already exists -- nothing to do.")
else:
    cur.execute("""
        CREATE TABLE noise_log (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_msg_id   INTEGER NOT NULL,
            group_id          INTEGER NOT NULL,
            group_name        TEXT NOT NULL,
            group_role        TEXT NOT NULL,
            received_at       TIMESTAMP NOT NULL,
            raw_text          TEXT NOT NULL,
            llm_output_json   TEXT
        )
    """)
    cur.execute("CREATE INDEX idx_noise_log_group ON noise_log(group_id, received_at)")
    conn.commit()
    print("Added noise_log table. All existing data preserved.")

conn.close()
