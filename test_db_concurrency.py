"""
Stress-tests concurrent writes against a real SQLite file to confirm the
timeout+WAL settings in db.py actually prevent "database is locked"
errors under load similar to several rapid-fire Telegram messages
landing within the same second. No Ollama or Telegram needed -- pure
database concurrency test.

Run: python test_db_concurrency.py
"""
import os
import threading

from db import get_connection

TEST_DB = "test_concurrency.db"


def setup():
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)
    conn = get_connection(TEST_DB)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT)")
    conn.commit()
    conn.close()


def writer(thread_id, errors):
    try:
        conn = get_connection(TEST_DB)
        for i in range(5):
            conn.execute("INSERT INTO t (val) VALUES (?)", (f"thread-{thread_id}-{i}",))
            conn.commit()
        conn.close()
    except Exception as e:
        errors.append((thread_id, str(e)))


def main():
    setup()
    errors = []
    n_threads = 10
    writes_per_thread = 5

    threads = [threading.Thread(target=writer, args=(i, errors)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    conn = get_connection(TEST_DB)
    count = conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    conn.close()

    expected = n_threads * writes_per_thread
    print(f"{n_threads} threads x {writes_per_thread} writes each = {expected} expected rows. Got: {count}")
    print(f"Errors encountered: {len(errors)}")
    for thread_id, err in errors:
        print(f"  thread {thread_id}: {err}")

    if count == expected and not errors:
        print("\nPASS -- concurrent writes succeeded with zero 'database is locked' errors.")
    else:
        print("\nFAIL -- see above.")

    os.remove(TEST_DB)


if __name__ == "__main__":
    main()
