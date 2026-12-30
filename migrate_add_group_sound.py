"""
Migration: adds groups_config.sound -- the per-group notification sound.

Plain ALTER TABLE ADD COLUMN (no table rebuild needed, unlike the role
CHECK changes). Existing groups keep today's behaviour exactly:
  - SIGNAL / BOTH / ALERT groups get 'classic' (the three-note alert they
    already had, which was the only sound before this feature);
  - ANALYSIS groups get 'none', because new analysis entries were silent
    before and shouldn't suddenly start beeping. Switch them on in
    Settings if you want.

Only needed for a database created BEFORE this feature. A fresh
`python create_database.py` already has the column. Safe to re-run, and
safe in either order with migrate_add_alert_role.py.

Run:
    python migrate_add_group_sound.py              (uses config.yaml's database.path)
    python migrate_add_group_sound.py some.db      (explicit path -- used by the tests)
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

cur.execute("PRAGMA table_info(groups_config)")
columns = [r[1] for r in cur.fetchall()]
if not columns:
    raise SystemExit(f"{DB_PATH} has no groups_config table -- run create_database.py first.")

if "sound" in columns:
    print("groups_config.sound already exists -- nothing to do.")
else:
    cur.execute("ALTER TABLE groups_config ADD COLUMN sound TEXT NOT NULL DEFAULT 'classic'")
    cur.execute("UPDATE groups_config SET sound = 'none' WHERE role = 'ANALYSIS'")
    print("Added groups_config.sound ('classic' for most groups, 'none' for ANALYSIS groups).")

conn.commit()
conn.close()
print("\nMigration complete.")
