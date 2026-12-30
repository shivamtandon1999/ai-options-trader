"""
Migration: adds the notify-only 'ALERT' group role.

  1. Rebuilds groups_config so its CHECK constraint allows 'ALERT'
     (SQLite can't ALTER a CHECK constraint -- same standard procedure
     as migrate_both_role_and_modified_fields.py: create new-shape table,
     copy rows, drop old, rename).
  2. Creates the alert_messages table (and indexes) if missing.

Only needed for a database created BEFORE this feature existed. A fresh
`python create_database.py` already includes both. Safe to re-run.

Run:
    python migrate_add_alert_role.py              (uses config.yaml's database.path)
    python migrate_add_alert_role.py some.db      (explicit path -- used by the tests)
"""
import sqlite3
import sys

if len(sys.argv) > 1:
    DB_PATH = sys.argv[1]
else:
    from config import CONFIG
    DB_PATH = CONFIG.database.path

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

# --- groups_config: rebuild to allow 'ALERT' ---
cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='groups_config'")
row = cur.fetchone()
if row is None:
    raise SystemExit(f"{DB_PATH} has no groups_config table -- run create_database.py first.")

if "'ALERT'" in row[0]:
    print("groups_config already allows 'ALERT' -- skipping that part.")
else:
    # If migrate_add_group_sound.py ran first, the old table already has a
    # `sound` column -- carry it across instead of silently dropping it.
    cur.execute("PRAGMA table_info(groups_config)")
    has_sound = "sound" in [r[1] for r in cur.fetchall()]
    sound_col_def = ",\n            sound       TEXT NOT NULL DEFAULT 'classic'" if has_sound else ""
    sound_col_copy = ", sound" if has_sound else ""
    cur.execute(f"""
        CREATE TABLE groups_config_new (
            group_id    INTEGER PRIMARY KEY,
            group_name  TEXT NOT NULL,
            role        TEXT NOT NULL CHECK (role IN ('SIGNAL', 'ANALYSIS', 'BOTH', 'ALERT')),
            enabled     INTEGER NOT NULL DEFAULT 1,
            added_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP{sound_col_def}
        )
    """)
    cur.execute(f"""
        INSERT INTO groups_config_new (group_id, group_name, role, enabled, added_at{sound_col_copy})
        SELECT group_id, group_name, role, enabled, added_at{sound_col_copy} FROM groups_config
    """)
    cur.execute("DROP TABLE groups_config")
    cur.execute("ALTER TABLE groups_config_new RENAME TO groups_config")
    print("Rebuilt groups_config -- 'ALERT' role now allowed. All existing groups preserved.")

# --- alert_messages: create if missing ---
cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_messages'")
if cur.fetchone():
    print("alert_messages already exists -- skipping.")
else:
    cur.executescript("""
        CREATE TABLE alert_messages (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_msg_id  INTEGER NOT NULL,
            group_id         INTEGER NOT NULL,
            group_name       TEXT NOT NULL,
            received_at      TIMESTAMP NOT NULL,
            text_content     TEXT,
            media_type       TEXT NOT NULL DEFAULT 'text',
            grouped_id       INTEGER
        );
        CREATE UNIQUE INDEX idx_alert_messages_unique ON alert_messages(group_id, telegram_msg_id);
        CREATE INDEX idx_alert_messages_group ON alert_messages(group_id, received_at);
    """)
    print("Created alert_messages table.")

conn.commit()
conn.close()
print("\nMigration complete.")
