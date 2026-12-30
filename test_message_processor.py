"""
Tests message_processor.py's core logic in two parts:

  Part 1: pure database-writing logic, with the LLM calls mocked out --
          no Ollama needed. Verifies INSERTs, the same-day previous-
          message lookup, and edit-flagging behavior are all correct.
  Part 2: real end-to-end test using actual Ollama. Needs Ollama running
          locally with your configured model already pulled.

Run: python test_message_processor.py
"""
import os
import sqlite3
from unittest.mock import patch

TEST_DB = "test_message_processor.db"


def fresh_db():
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)
    conn = sqlite3.connect(TEST_DB)
    conn.executescript(open("schema.sql").read())
    return conn


def test_signal_flow_mocked():
    print("=== Part 1a: SIGNAL flow, LLM mocked (no Ollama needed) ===\n")
    import message_processor as mp

    conn = fresh_db()

    fake_trade_result = {
        "is_trade_call": True, "instrument": "NIFTY", "strike": 24500,
        "option_type": "CE", "entry": 145, "trigger_note": None,
        "sl": 120, "target": "190", "confidence": 1.0,
    }
    with patch.object(mp, "parse_signal_message", return_value=fake_trade_result):
        result = mp.process_new_signal_message(
            conn, group_id=-1001000000001, group_name="Example Signal Group",
            telegram_msg_id=1001, raw_text="NIFTY 24500 CE buy above 145, SL 120, target 190",
            received_at="2026-09-16T10:00:00",
        )
    assert result["signal_trade_id"] is not None, "Expected a signal_trades row"
    row = conn.execute(
        "SELECT instrument, strike, sl, target FROM signal_trades WHERE id = ?",
        (result["signal_trade_id"],),
    ).fetchone()
    assert row == ("NIFTY", 24500, 120, "190"), f"Unexpected row: {row}"
    print("PASS -- trade call correctly written to signal_trades\n")

    fake_noise_result = {
        "is_trade_call": False, "instrument": None, "strike": None, "option_type": None,
        "entry": None, "trigger_note": None, "sl": None, "target": None, "confidence": 0.95,
    }
    with patch.object(mp, "parse_signal_message", return_value=fake_noise_result):
        result_noise = mp.process_new_signal_message(
            conn, group_id=-1001000000001, group_name="Example Signal Group",
            telegram_msg_id=1002, raw_text="good morning traders",
            received_at="2026-09-16T10:01:00",
        )
    assert result_noise["signal_trade_id"] is None, "Noise should not create a signal_trades row"
    assert result_noise["message_id"] is None, "Noise should not create a messages row either"
    noise_count = conn.execute("SELECT COUNT(*) FROM noise_log WHERE raw_text = ?", ("good morning traders",)).fetchone()[0]
    assert noise_count == 1, f"Expected exactly 1 noise_log row, got {noise_count}"
    messages_count = conn.execute("SELECT COUNT(*) FROM messages WHERE raw_text = ?", ("good morning traders",)).fetchone()[0]
    assert messages_count == 0, f"Noise should never appear in messages, got {messages_count} rows"
    print("PASS -- noise correctly routed to noise_log, not messages\n")

    # Edit the trade call's message -- SL should now update to reflect
    # the edit (re-parsed via the same LLM call), with the change tracked
    # in modified_fields and comments for cross-reference.
    fake_edited_result = {
        "is_trade_call": True, "instrument": "NIFTY", "strike": 24500,
        "option_type": "CE", "entry": 145, "trigger_note": None,
        "sl": 110, "target": "190", "confidence": 1.0,
    }
    with patch.object(mp, "parse_signal_message", return_value=fake_edited_result):
        edit_result = mp.process_edited_message(
            conn, group_id=-1001000000001, telegram_msg_id=1001,
            new_raw_text="NIFTY 24500 CE buy above 145, SL 110, target 190",
            edited_at="2026-09-16T10:05:00",
        )
    row = conn.execute(
        "SELECT sl, modified_after_post, modification_count, comments, modified_fields FROM signal_trades WHERE id = ?",
        (result["signal_trade_id"],),
    ).fetchone()
    assert row[0] == 110, f"SL should now reflect the edited value (110), got {row[0]}"
    assert row[1] == 1 and row[2] == 1, f"Expected modified_after_post=1, modification_count=1, got {row[1:3]}"
    assert row[3] is not None and "sl" in row[3].lower(), f"Expected comments to contain the sl diff, got: {row[3]}"
    assert row[4] == "sl", f"Expected modified_fields to record 'sl' changed, got: {row[4]}"
    assert edit_result["diff_note"] and "120" in edit_result["diff_note"] and "110" in edit_result["diff_note"], \
        f"Expected diff_note to show old -> new values, got: {edit_result['diff_note']}"
    print("PASS -- edit correctly updated SL to the new value, diff tracked in modified_fields and comments\n")

    conn.close()


def test_trigger_cancelled_flow_mocked():
    print("=== Part 1c: 'Did not trigger' follow-up, LLM mocked (no Ollama needed) ===\n")
    import message_processor as mp

    conn = fresh_db()

    fake_trade_result = {
        "is_trade_call": True, "instrument": "NIFTY", "strike": 24500,
        "option_type": "CE", "entry": 145, "trigger_note": None,
        "sl": 120, "target": "190", "confidence": 1.0,
        "trigger_cancelled": False, "referenced_instrument": None,
        "referenced_strike": None, "referenced_option_type": None,
    }
    with patch.object(mp, "parse_signal_message", return_value=fake_trade_result):
        original = mp.process_new_signal_message(
            conn, group_id=-1001000000001, group_name="Example Signal Group",
            telegram_msg_id=5001, raw_text="NIFTY 24500 CE buy above 145, SL 120, target 190",
            received_at="2026-09-16T10:00:00",
        )

    fake_cancel_result = {
        "is_trade_call": False, "instrument": None, "strike": None, "option_type": None,
        "entry": None, "trigger_note": None, "sl": None, "target": None, "confidence": 0.95,
        "trigger_cancelled": True, "referenced_instrument": "NIFTY",
        "referenced_strike": 24500, "referenced_option_type": "CE",
    }
    with patch.object(mp, "parse_signal_message", return_value=fake_cancel_result):
        cancel_result = mp.process_new_signal_message(
            conn, group_id=-1001000000001, group_name="Example Signal Group",
            telegram_msg_id=5002, raw_text="NIFTY 24500 CE did not trigger today, skip this one",
            received_at="2026-09-16T10:10:00",
        )

    assert cancel_result["signal_trade_id"] is None, "Cancellation notice should not create its own trade row"
    assert cancel_result["cancelled_trade_id"] == original["signal_trade_id"], \
        "Should have matched back to the original trade, not created/missed a link"

    row = conn.execute(
        "SELECT modified_after_post, modification_count, comments FROM signal_trades WHERE id = ?",
        (original["signal_trade_id"],),
    ).fetchone()
    assert row[0] == 1 and row[1] == 1, f"Expected flagged trade, got {row}"
    assert row[2] is not None and "did not trigger" in row[2].lower(), f"Expected a cancellation note in comments, got: {row[2]}"

    count = conn.execute("SELECT COUNT(*) FROM signal_trades").fetchone()[0]
    assert count == 1, f"Expected exactly 1 row in signal_trades (no duplicate), got {count}"
    print("PASS -- cancellation correctly matched, flagged, and did not duplicate a row\n")

    conn.close()


def test_analysis_flow_mocked():
    print("=== Part 1b: ANALYSIS flow, LLM mocked (no Ollama needed) ===\n")
    import message_processor as mp

    conn = fresh_db()

    first_result = {
        "is_noise": False, "contains_trade_call": False, "trade_instrument": None,
        "trade_strike": None, "trade_option_type": None, "trade_entry": None,
        "trade_sl": None, "trade_target": None, "change_summary": None, "changed": None,
    }
    with patch.object(mp, "parse_analysis_message", return_value=first_result) as mock_call:
        r1 = mp.process_new_analysis_message(
            conn, group_id=-1001000000002, group_name="Example Analysis Group",
            telegram_msg_id=2001, raw_text="Market looks range bound between 24400-24700 today.",
            received_at="2026-09-16T09:20:00",
        )
        mock_call.assert_called_with("Market looks range bound between 24400-24700 today.", None)
    assert r1["analysis_entry_id"] is not None
    print("PASS -- first-of-day entry created, LLM called with previous_text=None\n")

    second_result = {
        "is_noise": False, "contains_trade_call": False, "trade_instrument": None,
        "trade_strike": None, "trade_option_type": None, "trade_entry": None,
        "trade_sl": None, "trade_target": None,
        "change_summary": "Unchanged -- still range-bound.", "changed": False,
    }
    with patch.object(mp, "parse_analysis_message", return_value=second_result) as mock_call:
        mp.process_new_analysis_message(
            conn, group_id=-1001000000002, group_name="Example Analysis Group",
            telegram_msg_id=2002, raw_text="Still range bound, approaching upper end.",
            received_at="2026-09-16T11:45:00",
        )
        called_args = mock_call.call_args[0]
    assert called_args[1] == "Market looks range bound between 24400-24700 today.", \
        f"Expected same-day previous text passed through, got: {called_args[1]}"
    print("PASS -- same-day previous message correctly looked up and passed to the LLM\n")

    conn.close()


def test_concurrent_signal_processing():
    print("=== Part 1d: real concurrent processing, LLM mocked with simulated latency ===\n")
    import threading
    import time

    import message_processor as mp
    from db import get_connection

    CONCURRENT_DB = "test_concurrent.db"
    if os.path.exists(CONCURRENT_DB):
        os.remove(CONCURRENT_DB)
    conn = get_connection(CONCURRENT_DB, shared_across_threads=True)
    conn.executescript(open("schema.sql").read())

    db_lock = threading.Lock()
    errors = []
    n_messages = 20

    def fake_llm(raw_text):
        time.sleep(0.05)  # simulate real LLM latency, without needing 20 x 7-12s for real
        return {
            "is_trade_call": False, "instrument": None, "strike": None, "option_type": None,
            "entry": None, "trigger_note": None, "sl": None, "target": None, "confidence": 0.95,
        }

    def worker(i):
        try:
            with patch.object(mp, "parse_signal_message", side_effect=fake_llm):
                mp.process_new_signal_message(
                    conn, group_id=-1, group_name="StressTest",
                    telegram_msg_id=i, raw_text=f"noise message {i}",
                    received_at="2026-09-17T10:00:00", db_lock=db_lock,
                )
        except Exception as e:
            errors.append((i, str(e)))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_messages)]
    start = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - start

    count = conn.execute("SELECT COUNT(*) FROM noise_log").fetchone()[0]
    conn.close()
    os.remove(CONCURRENT_DB)

    print(f"{n_messages} messages processed concurrently in {elapsed:.2f}s (simulated 0.05s LLM latency each)")
    print(f"Rows written: {count}/{n_messages}, errors: {len(errors)}")
    for i, err in errors:
        print(f"  message {i}: {err}")

    assert count == n_messages, f"Expected all {n_messages} messages written, got {count}"
    assert not errors, f"Expected zero errors, got {len(errors)}"
    assert elapsed < (n_messages * 0.05), \
        f"Took {elapsed:.2f}s -- no faster than fully sequential, concurrency isn't actually happening"
    print(f"PASS -- all {n_messages} messages processed with zero lock errors, "
          f"faster than sequential ({n_messages * 0.05:.2f}s), confirming real concurrency\n")


def test_analysis_flow_real():
    print("=== Part 2: ANALYSIS flow, real Ollama ===\n")
    import message_processor as mp

    conn = fresh_db()

    r1 = mp.process_new_analysis_message(
        conn, group_id=-1001000000002, group_name="Example Analysis Group",
        telegram_msg_id=3001, raw_text="Market looks range bound between 24400-24700 today, slight positive bias.",
        received_at="2026-09-16T09:20:00",
    )
    print("First message:", r1["llm_result"])

    r2 = mp.process_new_analysis_message(
        conn, group_id=-1001000000002, group_name="Example Analysis Group",
        telegram_msg_id=3002, raw_text="Still range bound as expected, approaching the upper end of 24700 now.",
        received_at="2026-09-16T11:45:00",
    )
    print("Second message:", r2["llm_result"])

    conn.close()


if __name__ == "__main__":
    test_signal_flow_mocked()
    test_trigger_cancelled_flow_mocked()
    test_analysis_flow_mocked()
    test_concurrent_signal_processing()

    print("Part 2 needs Ollama running locally with your configured model already pulled.")
    proceed = input("Run Part 2 now? [y/N]: ").strip().lower()
    if proceed == "y":
        test_analysis_flow_real()
    else:
        print("Skipped.")

    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)
    print("\nAll tests completed. Test database cleaned up.")
