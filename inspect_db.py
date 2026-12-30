"""
Quick inspector for the local database -- prints recent rows from each
table in a readable format, plus row counts. Handy any time you want to
check what's actually in there without writing a fresh query each time.

Run:
    python inspect_db.py          (last 10 rows per table)
    python inspect_db.py 25       (last 25 rows per table)
"""
import sqlite3
import sys

from config import CONFIG

n = int(sys.argv[1]) if len(sys.argv) > 1 else 10

conn = sqlite3.connect(CONFIG.database.path)
conn.row_factory = sqlite3.Row


def show_table(title, query, params=()):
    print(f"\n=== {title} ===")
    rows = conn.execute(query, params).fetchall()
    if not rows:
        print("  (no rows)")
        return
    columns = rows[0].keys()
    for row in rows:
        print("  " + " | ".join(f"{col}={row[col]}" for col in columns))


show_table(
    f"signal_trades (last {n})",
    """SELECT id, group_name, instrument, strike, option_type, entry, trigger_note,
              sl, target, modified_after_post, comments
       FROM signal_trades ORDER BY id DESC LIMIT ?""",
    (n,),
)

show_table(
    f"analysis_entries (last {n})",
    """SELECT id, group_name, raw_analysis_text, contains_trade_call, trade_instrument,
              trade_target, changed, change_summary
       FROM analysis_entries ORDER BY id DESC LIMIT ?""",
    (n,),
)

show_table(
    f"noise_log (last {n})",
    "SELECT id, group_name, raw_text FROM noise_log ORDER BY id DESC LIMIT ?",
    (n,),
)

show_table(
    f"alert_messages (last {n})",
    "SELECT id, group_name, media_type, grouped_id, text_content FROM alert_messages ORDER BY id DESC LIMIT ?",
    (n,),
)

show_table(
    f"messages (last {n})",
    "SELECT id, group_name, classification, raw_text FROM messages ORDER BY id DESC LIMIT ?",
    (n,),
)

print("\n=== Row counts ===")
for table in ["messages", "signal_trades", "analysis_entries", "noise_log", "message_modifications", "alert_messages"]:
    count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    print(f"  {table}: {count}")

conn.close()
