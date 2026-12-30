"""
Seeds (or updates) groups_config with the groups listed in GROUPS below.
This is a fallback, not the normal way to manage groups -- the app's
Settings panel reads/writes this exact same table. Nothing is hardcoded
into the listener itself; it queries this table at runtime, same as the
UI does.

NOTE: the app's "Add new group" window (Settings) is now the normal way to
add groups, with an alert type and sound chosen per group. This script
remains as a fallback; new groups from here get the default sound
('classic'), which you can change in Settings.

Safe to re-run after editing GROUPS below: it upserts (updates existing
rows by group_id rather than duplicating them).

Run:
    python seed_groups.py
"""
import sqlite3

from config import CONFIG

GROUPS = [
    # (group_id, group_name, role)
    # role is one of: SIGNAL, ANALYSIS, BOTH, ALERT
    #   ALERT = notify-only: no LLM, every message (text or image) raises the alarm.
    #
    # Real IDs come from `python list_telegram_groups.py` (they start with -100).
    # Uncomment and edit, for example:
    # (-1001234567890, "My Signal Group", "SIGNAL"),
    # (-1001234567891, "My Analysis Group", "ANALYSIS"),
    # (-1001234567892, "My Image Group", "ALERT"),
]

if not GROUPS:
    raise SystemExit(
        "GROUPS is empty. Edit seed_groups.py and add your groups, or (easier) skip this "
        "script and use Settings -> Add new group inside the app."
    )

conn = sqlite3.connect(CONFIG.database.path)
cur = conn.cursor()

for group_id, group_name, role in GROUPS:
    cur.execute(
        """
        INSERT INTO groups_config (group_id, group_name, role, enabled)
        VALUES (?, ?, ?, 1)
        ON CONFLICT(group_id) DO UPDATE SET
            group_name = excluded.group_name,
            role = excluded.role
        """,
        (group_id, group_name, role),
    )

conn.commit()

print("Current groups_config contents:")
for row in cur.execute("SELECT group_id, group_name, role, enabled FROM groups_config"):
    print(" ", row)

conn.close()
