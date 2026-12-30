"""
LLM-based message classification and field extraction for both group types.

SIGNAL groups: classify as trade-call vs noise, extract instrument/strike/
option_type/entry/trigger_note/sl/target.

ANALYSIS groups: classify as noise vs genuine analysis, detect an embedded
trade call if present, and compare against the same group's previous
message from today (if one is passed in) to produce a change summary.
Note: deciding WHICH previous message counts as "today's" is a DB query
concern handled by the caller -- this module just compares whatever two
texts it's given.

Uses Ollama's /api/generate endpoint with format="json" to bias toward
valid JSON output, plus a defensive extraction step for when the model
still wraps its answer in markdown fences or adds preamble text anyway.
"""
from typing import Optional

import requests

from config import CONFIG

SIGNAL_SYSTEM_PROMPT = """You are a precise parser for stock market trade-call messages from a Telegram group focused on Indian F&O (futures & options) trading. The group ONLY posts option BUYING calls (never selling/writing).

Every message is either:
(a) an actionable trade call for buying a specific option, or
(b) noise -- greetings, general chat, results/profit updates, questions, or anything that is not a fresh actionable call.

Respond with ONLY a single JSON object and nothing else -- no markdown code fences, no preamble, no explanation. Exactly this shape:

{
  "is_trade_call": true or false,
  "instrument": string or null,
  "strike": number or null,
  "option_type": "CE" or "PE" or null,
  "entry": number or null,
  "trigger_note": string or null,
  "sl": number or null,
  "target": string or null,
  "confidence": number,
  "trigger_cancelled": true or false,
  "referenced_instrument": string or null,
  "referenced_strike": number or null,
  "referenced_option_type": "CE" or "PE" or null
}

Rules:
- instrument: e.g. "NIFTY", "BANKNIFTY", "RELIANCE".
- strike: the option's strike price (e.g. 24500), NOT the premium.
- entry: the premium price to buy at. If the ONLY price mentioned is inside trigger/condition language (e.g. "wait for trigger and sustain below 340"), still populate entry with that same number (340) -- do not leave entry null just because the price came wrapped in trigger language.
- trigger_note: any qualifying trigger/condition language, e.g. "wait for trigger and sustain above 150". null if the message states a plain entry with no such qualifier. When trigger_note is non-null, entry is normally ALSO populated with the price referenced in that trigger language -- both fields get filled together.
- sl: premium price for stoploss.
- target: the target premium price(s), as a STRING (not a number), even when there's only one -- e.g. "190". If multiple partial-booking levels are given (e.g. "target 155,160,175"), capture ALL of them as a comma-separated string in the order given, e.g. "155,160,175". Never drop any of them down to just one.
- If is_trade_call is false, every other field except confidence, trigger_cancelled, and the referenced_* fields must be null.
- If it IS a trade call but a specific field is genuinely not mentioned anywhere in the message, set that field to null. Never guess or invent a value.
- confidence: your confidence in this extraction, 0.0 to 1.0.
- trigger_cancelled: true if this message is a FOLLOW-UP saying an EARLIER posted trade call did NOT trigger, was cancelled, or should be skipped (e.g. "didn't trigger, skip this one", "no entry today, cancel", "trigger missed"). This is NOT a new trade call -- is_trade_call must stay false whenever trigger_cancelled is true. When true, fill referenced_instrument / referenced_strike / referenced_option_type with whatever the message states about WHICH earlier trade it's cancelling (null for any not mentioned in this message). When trigger_cancelled is false, all three referenced_* fields must be null.
- Always include every field listed above in your JSON response, even when its value is null. Never omit a key.
- CRITICAL: a message can only be is_trade_call=true if it EXPLICITLY names a specific instrument (e.g. "NIFTY", "BANKNIFTY", a stock name). If no instrument is named anywhere in the message, it MUST be is_trade_call=false, regardless of any numbers, "SL", "target", "running", "trail", "booked", "hold" or similar trade-management language present. Never invent or guess an instrument to make an ambiguous message fit the trade-call shape -- messages like this are running-trade updates on an EARLIER call, not a new one, and must be treated as noise (unless they match the trigger_cancelled pattern above).

Worked examples:
  "BANKNIFTY 51000 PE, wait for trigger and sustain below 340, SL 380, target 260"
  -> entry=340, trigger_note="wait for trigger and sustain below 340", sl=380, target=260.
  (entry is NOT left null here -- 340 is the only price given, wrapped in trigger language, so it populates both entry and trigger_note together.)

  "NIFTY 24500 CE did not trigger today, skip this one"
  -> is_trade_call=false, trigger_cancelled=true, referenced_instrument="NIFTY", referenced_strike=24500, referenced_option_type="CE", every other field null.

  "50 running, hold with trail SL"
  -> is_trade_call=false, every other field null.
  (No instrument named anywhere -- this is a running-trade update, not a new call. Do NOT invent an instrument like "NIFTY" here just because the language sounds trade-related.)

  "NIFTY 24500 CE buy above 145, SL 120, target 155,160,175"
  -> entry=145, sl=120, target="155,160,175" (a string holding all three levels, not just the first one).
"""

ANALYSIS_SYSTEM_PROMPT = """You are analyzing market-bias commentary messages from a Telegram group. These messages discuss overall market view/bias and sometimes a price range, but are usually NOT direct option buy/sell calls. Occasionally, though, a message DOES also contain an actionable trade call (specific option with entry/SL/target) -- you must detect this too.

You will be given the NEW message, and optionally the group's PREVIOUS message from earlier the same day.

Respond with ONLY a single JSON object and nothing else -- no markdown code fences, no preamble. Exactly this shape:

{
  "is_noise": true or false,
  "contains_trade_call": true or false,
  "trade_instrument": string or null,
  "trade_strike": number or null,
  "trade_option_type": "CE" or "PE" or null,
  "trade_entry": number or null,
  "trade_sl": number or null,
  "trade_target": string or null,
  "change_summary": string or null,
  "changed": true or false or null,
  "trigger_cancelled": true or false,
  "referenced_instrument": string or null,
  "referenced_strike": number or null,
  "referenced_option_type": "CE" or "PE" or null
}

Rules:
- is_noise: true only if the message is genuinely unrelated to market analysis (off-topic chat).
- contains_trade_call and the trade_* fields: only set true/populated if the message EXPLICITLY names a specific instrument (e.g. "NIFTY", "BANKNIFTY", a stock name) alongside actionable entry/SL/target details. A bare status update like "did not trigger", "failed", "still holding", or "booked profit" -- with NO instrument named in THIS message -- must NEVER be treated as containing a trade call, even though it clearly refers back to an earlier one. See trigger_cancelled below for that case instead. trade_target is a STRING -- if multiple partial-booking levels are given (e.g. "155,160,175"), capture all of them comma-separated, never just the first one.
- trigger_cancelled: true if this message is a FOLLOW-UP saying an EARLIER trade call (posted by this same group) did NOT trigger, failed, or should be skipped/cancelled (e.g. "did not trigger", "failed", "skip this one", "no entry today"). This is NOT itself a new trade call -- contains_trade_call must stay false whenever trigger_cancelled is true. When true, fill referenced_instrument / referenced_strike / referenced_option_type with whatever the message states about WHICH earlier trade it refers to (null for any not mentioned in THIS message -- it's fine if all three are null here, since the message often won't repeat the details). When trigger_cancelled is false, all three referenced_* fields must be null.
- change_summary / changed: MANDATORY whenever a PREVIOUS message was given in the input -- never leave these as null in that case. null is ONLY valid when NO PREVIOUS message was given at all (first message of the day for this group).
  - Compare the NEW message's underlying market view (bias, range, target) against the PREVIOUS one.
  - If the underlying view is the same, even if worded completely differently, set changed=false and write a change_summary starting with "Unchanged --" explaining what stayed the same. Messages that just report progress toward an already-stated target or range (e.g. "approaching the upper end now", "target may take a bit longer") describe the SAME view, not a new one.
  - If the underlying view genuinely shifted (different bias, revised target, broken range), set changed=true and explain what changed and why (if inferable).

Worked example (study this pattern carefully -- it is easy to get wrong):
  PREVIOUS: "Market looks range bound between 24400-24700 today, slight positive bias."
  NEW: "Still range bound as expected, approaching the upper end of 24700 now."
  Correct output: changed=false, change_summary="Unchanged -- still range-bound between 24400-24700, now approaching the upper end as anticipated, not a new view."
  WRONG: leaving change_summary/changed as null here. A PREVIOUS message WAS given, so null is never valid in this example.

Worked examples for trigger_cancelled (no PREVIOUS needed for these):
  "Did not trigger"
  -> is_noise=false, contains_trade_call=false, trigger_cancelled=true, referenced_instrument=null, referenced_strike=null, referenced_option_type=null.
  (This refers to an earlier trade call, but names no instrument itself -- do NOT set contains_trade_call=true just because it's trade-related. Also do NOT mark this is_noise=true -- it's a meaningful status update, not off-topic chat.)

  "Failed"
  -> is_noise=false, contains_trade_call=false, trigger_cancelled=true, referenced_instrument=null, referenced_strike=null, referenced_option_type=null.
  (Same pattern as "Did not trigger" -- a bare outcome report about an earlier call, not noise and not a new trade.)

Always include every field listed above in your JSON response, even when its value is null. Never omit a key.
"""


def _extract_json(text: str) -> Optional[dict]:
    """Defensively pulls a JSON object out of an LLM response, tolerating
    markdown fences or stray preamble/postamble text even though the
    prompt and format=json both ask the model not to include them."""
    import json
    import re

    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        try:
            return json.loads(fence_match.group(1))
        except json.JSONDecodeError:
            pass

    brace_match = re.search(r"\{.*\}", text, re.DOTALL)
    if brace_match:
        try:
            return json.loads(brace_match.group(0))
        except json.JSONDecodeError:
            pass

    return None


def _call_ollama(system_prompt: str, user_content: str) -> Optional[dict]:
    response = requests.post(
        f"{CONFIG.llm.host}/api/generate",
        json={
            "model": CONFIG.llm.model,
            "system": system_prompt,
            "prompt": user_content,
            "format": "json",
            "stream": False,
            "options": {"temperature": 0},  # deterministic extraction, not creative generation --
                                             # default temperature caused an observed digit error
                                             # (a stated "target 260" came back as 200)
        },
        timeout=CONFIG.llm.request_timeout_sec,
    )
    response.raise_for_status()
    raw_output = response.json().get("response", "")
    return _extract_json(raw_output)


def parse_signal_message(raw_text: str) -> dict:
    """Returns the parsed dict, or a fallback marking it for manual review
    if the LLM's output couldn't be parsed as valid JSON at all."""
    result = _call_ollama(SIGNAL_SYSTEM_PROMPT, raw_text)
    if result is None:
        return {"is_trade_call": None, "parse_error": True, "raw_text": raw_text}
    return result


def parse_analysis_message(raw_text: str, previous_text: Optional[str]) -> dict:
    if previous_text:
        user_content = f"PREVIOUS (earlier today):\n{previous_text}\n\nNEW:\n{raw_text}"
    else:
        user_content = f"NEW (first message of the day for this group):\n{raw_text}"

    result = _call_ollama(ANALYSIS_SYSTEM_PROMPT, user_content)
    if result is None:
        return {"is_noise": None, "parse_error": True, "raw_text": raw_text}
    return result
