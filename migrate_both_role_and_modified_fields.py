"""
Migration: allows role='BOTH' on groups_config (SQLite can't just ALTER a
CHECK constraint, so this rebuilds the table -- standard, safe SQLite
procedure: create the new-shape table, copy data, drop old, rename) and
adds signal_trades.modified_fields if missing. Safe to re-run.

Run:
    python migrate_both_role_and_modified_fields.py
"""
import sqlite3

from config import CONFIG

conn = sqlite3.connect(CONFIG.database.path)
cur = conn.cursor()

# --- groups_config: rebuild to allow 'BOTH' ---
cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='groups_config'")
current_sql = cur.fetchone()[0]

if "'BOTH'" in current_sql:
    print("groups_config already allows 'BOTH' -- skipping that part.")
else:
    cur.execute("""
        CREATE TABLE groups_config_new (
            group_id    INTEGER PRIMARY KEY,
            group_name  TEXT NOT NULL,
            role        TEXT NOT NULL CHECK (role IN ('SIGNAL', 'ANALYSIS', 'BOTH')),
            enabled     INTEGER NOT NULL DEFAULT 1,
            added_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("INSERT INTO groups_config_new SELECT * FROM groups_config")
    cur.execute("DROP TABLE groups_config")
    cur.execute("ALTER TABLE groups_config_new RENAME TO groups_config")
    print("Rebuilt groups_config -- 'BOTH' role now allowed. All existing groups preserved.")

# --- signal_trades: add modified_fields if missing ---
cur.execute("PRAGMA table_info(signal_trades)")
columns = [row[1] for row in cur.fetchall()]
if "modified_fields" in columns:
    print("modified_fields already exists on signal_trades -- skipping.")
else:
    cur.execute("ALTER TABLE signal_trades ADD COLUMN modified_fields TEXT")
    print("Added modified_fields column to signal_trades.")

conn.commit()
conn.close()
print("\nMigration complete.")
