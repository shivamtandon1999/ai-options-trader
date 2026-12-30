"""
Creates the real, persistent trades.db from schema.sql. Run once.

Safe to re-run: if trades.db already exists, this leaves it alone
entirely rather than risking overwriting real data.

Run:
    python create_database.py
"""
import os
import sqlite3

from config import CONFIG

if os.path.exists(CONFIG.database.path):
    print(f"{CONFIG.database.path} already exists -- not touching it.")
    print("(If you genuinely want to start fresh, delete the file yourself first.)")
else:
    conn = sqlite3.connect(CONFIG.database.path)
    conn.executescript(open("schema.sql").read())
    conn.close()
    print(f"Created {CONFIG.database.path} from schema.sql")
