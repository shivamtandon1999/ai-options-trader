"""
One-time migration: adds the trade_strike column to an existing
analysis_entries table that predates that schema fix. Safe to re-run --
checks first, does nothing if the column already exists.

Needed because create_database.py deliberately never touches an existing
database file, so a schema.sql fix made after your database was first
created doesn't apply automatically -- it needs this explicit
ALTER TABLE, run once, against your real trades.db.

Run:
    python migrate_add_trade_strike.py
"""
import sqlite3

from config import CONFIG

conn = sqlite3.connect(CONFIG.database.path)
cur = conn.cursor()

cur.execute("PRAGMA table_info(analysis_entries)")
columns = [row[1] for row in cur.fetchall()]

if "trade_strike" in columns:
    print("trade_strike column already exists in analysis_entries -- nothing to do.")
else:
    cur.execute("ALTER TABLE analysis_entries ADD COLUMN trade_strike REAL")
    conn.commit()
    print("Added trade_strike column to analysis_entries. All existing data preserved.")

conn.close()
