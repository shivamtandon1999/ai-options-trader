"""
Verifies schema.sql creates cleanly and has the expected structure.
Run: python test_schema.py
"""
import sqlite3
import os

DB_PATH = "trades_test.db"

# Start fresh each run
if os.path.exists(DB_PATH):
    os.remove(DB_PATH)

conn = sqlite3.connect(DB_PATH)
with open("schema.sql") as f:
    conn.executescript(f.read())

cur = conn.cursor()

cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = sorted(r[0] for r in cur.fetchall())
print("Tables created:", tables)

expected_tables = {
    "groups_config", "messages", "signal_trades",
    "analysis_entries", "message_modifications", "noise_log", "alert_messages",
}
missing = expected_tables - set(tables)
if missing:
    print(f"FAIL - missing tables: {missing}")
else:
    print("PASS - all expected tables present")

cur.execute("PRAGMA table_info(signal_trades)")
columns = [r[1] for r in cur.fetchall()]
print("\nsignal_trades columns:", columns)

if "trigger_note" in columns:
    print("PASS - trigger_note column present")
else:
    print("FAIL - trigger_note column missing")

cur.execute("PRAGMA table_info(analysis_entries)")
analysis_columns = [r[1] for r in cur.fetchall()]
print("\nanalysis_entries columns:", analysis_columns)

if "trade_strike" in analysis_columns:
    print("PASS - trade_strike column present")
else:
    print("FAIL - trade_strike column missing")

# ALERT role: groups_config must accept it, alert_messages must have its columns.
try:
    conn.execute("INSERT INTO groups_config (group_id, group_name, role) VALUES (-1, 'x', 'ALERT')")
    print("PASS - groups_config accepts role ALERT")
except sqlite3.IntegrityError:
    print("FAIL - groups_config rejects role ALERT")

cur.execute("PRAGMA table_info(alert_messages)")
alert_columns = [r[1] for r in cur.fetchall()]
print("\nalert_messages columns:", alert_columns)
needed = {"telegram_msg_id", "group_id", "group_name", "received_at", "text_content", "media_type", "grouped_id"}
if needed <= set(alert_columns):
    print("PASS - alert_messages columns present")
else:
    print(f"FAIL - alert_messages missing: {needed - set(alert_columns)}")

conn.close()
os.remove(DB_PATH)
print("\nDone. Test database cleaned up.")
