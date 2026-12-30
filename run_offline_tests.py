"""
Runs every OFFLINE test in one go and prints a summary. No Telegram account,
no Ollama and no internet are needed -- Telegram is replaced by a stand-in
that behaves like Telethon's client, and LLM calls are patched out.

    python run_offline_tests.py

Exit code is 0 only if everything passed, so it works as a CI step.

Why this wrapper exists instead of just running each file: several of the
older test scripts report problems by printing "FAIL ..." lines without
raising, so their exit code alone can't be trusted. A suite is therefore
counted as failed if it exits non-zero, OR prints a line starting with FAIL,
OR shows a Python traceback.

Not included here because they need live services (run them by hand, see
docs/TESTING.md):
    test_ollama_parallel.py   needs Ollama running
    test_websocket_live.py    needs the backend running
    test_llm_parser.py Part 2 needs Ollama (this runner answers "n")
"""
import re
import subprocess
import sys
import time

# (script, text sent to stdin). Two older scripts ask "run the Ollama part? y/n".
SUITES = [
    ("test_schema.py", ""),
    ("test_alert_role.py", ""),
    ("test_group_sounds_and_picker.py", ""),
    ("test_reset_data.py", ""),
    ("test_backend_api.py", ""),
    ("test_db_concurrency.py", ""),
    ("test_message_processor.py", "n\n"),
    ("test_llm_parser.py", "n\n"),
]

FAIL_LINE = re.compile(r"^\s*FAIL", re.MULTILINE)
TIMEOUT_SECONDS = 300


def run_suite(script: str, stdin: str):
    started = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, script], input=stdin, capture_output=True, text=True, timeout=TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired:
        return False, 0, time.time() - started, f"timed out after {TIMEOUT_SECONDS}s"
    out = proc.stdout + proc.stderr
    problems = []
    if proc.returncode != 0:
        problems.append(f"exit code {proc.returncode}")
    if FAIL_LINE.search(out):
        problems.append("a FAIL line was printed")
    if "Traceback (most recent call last)" in out:
        problems.append("a traceback was printed")
    checks = len(re.findall(r"^\s*PASS", out, re.MULTILINE))
    return not problems, checks, time.time() - started, "; ".join(problems) + ("\n" + out if problems else "")


def main() -> int:
    print(f"Running {len(SUITES)} offline test suites with {sys.executable}\n")
    failures = []
    total_checks = 0
    for script, stdin in SUITES:
        ok, checks, seconds, detail = run_suite(script, stdin)
        total_checks += checks
        label = "ok  " if ok else "FAIL"
        counted = f"{checks:>3} checks" if checks else "          "
        print(f"  [{label}] {script:<34} {counted}  {seconds:5.1f}s")
        if not ok:
            failures.append((script, detail))

    print()
    if failures:
        for script, detail in failures:
            print(f"----- {script}: {detail.splitlines()[0]}")
            print("\n".join(detail.splitlines()[1:]))
        print(f"\n{len(failures)} of {len(SUITES)} suites FAILED.")
        return 1
    print(f"All {len(SUITES)} suites passed ({total_checks} counted checks).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
