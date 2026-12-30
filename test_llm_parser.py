"""
Tests the LLM parser in two parts:

  Part 1: JSON-extraction robustness. Pure logic, no Ollama needed --
          this runs anywhere, anytime.
  Part 2: real end-to-end parsing against sample messages. Needs Ollama
          running locally with your configured model already pulled.

Run: python test_llm_parser.py
"""
import time

from llm_parser import _extract_json, parse_signal_message, parse_analysis_message


def test_json_extraction():
    print("=== Part 1: JSON extraction robustness ===\n")

    cases = [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('Here is the result:\n{"a": 1}\nHope that helps!', {"a": 1}),
        ('not json at all', None),
    ]

    all_passed = True
    for i, (raw, expected) in enumerate(cases):
        result = _extract_json(raw)
        passed = result == expected
        all_passed &= passed
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] case {i + 1}: got {result}, expected {expected}")

    print(f"\n{'All extraction cases passed.' if all_passed else 'SOME EXTRACTION CASES FAILED.'}\n")
    return all_passed


SIGNAL_SAMPLES = [
    "NIFTY 24500 CE buy above 145, SL 120, target 190",
    "BANKNIFTY 51000 PE, wait for trigger and sustain below 340, SL 380, target 260",
    "NIFTY 24700 CE entry 80, target 130",  # no SL mentioned -- should come back null
    "good morning traders, all the best for today",  # noise
    "who booked profit in yesterday's call? drop a like",  # noise
    "30",  # bare running-trade update number -- should be noise, no instrument/strike to extract
    "40, booked partial profit",  # same idea with a bit of context -- still noise, not a new call
    "50 running, hold with trail SL",  # trade jargon but no actionable new entry -- still noise
    "NIFTY 24500 CE did not trigger today, skip this one",  # cancellation notice, not a new call
    "NIFTY 24500 CE buy above 145, SL 120, target 155,160,175",  # multiple partial-booking targets
]

ANALYSIS_SAMPLES = [
    # (new_text, previous_text)
    ("Market looks range bound between 24400-24700 today, slight positive bias.", None),
    ("Still range bound as expected, approaching the upper end of 24700 now.",
     "Market looks range bound between 24400-24700 today, slight positive bias."),
    ("Breaking out of the range now, revising view to bullish above 24700, next target 24900.",
     "Still range bound as expected, approaching the upper end of 24700 now."),
    ("Bullish bias continues. Also, NIFTY 24800 CE can be bought around 60, SL 40, target 100 for the aggressive traders.", None),
]


def test_signal_parsing():
    print("=== Part 2a: Signal message parsing (needs Ollama running) ===\n")
    for text in SIGNAL_SAMPLES:
        start = time.perf_counter()
        result = parse_signal_message(text)
        elapsed = time.perf_counter() - start
        print(f"  Message: {text}")
        print(f"  Parsed:  {result}")
        print(f"  Took:    {elapsed:.2f}s\n")


def test_analysis_parsing():
    print("=== Part 2b: Analysis message parsing (needs Ollama running) ===\n")
    for new_text, prev_text in ANALYSIS_SAMPLES:
        start = time.perf_counter()
        result = parse_analysis_message(new_text, prev_text)
        elapsed = time.perf_counter() - start
        print(f"  New:      {new_text}")
        print(f"  Previous: {prev_text}")
        print(f"  Parsed:   {result}")
        print(f"  Took:     {elapsed:.2f}s\n")


if __name__ == "__main__":
    test_json_extraction()

    print("Part 2 needs Ollama running locally with your configured model already pulled.")
    proceed = input("Run Part 2 now? [y/N]: ").strip().lower()
    if proceed == "y":
        test_signal_parsing()
        test_analysis_parsing()
    else:
        print("Skipped. Run again and answer 'y' once Ollama is up.")
