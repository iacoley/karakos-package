#!/usr/bin/env python3
"""stop-time-check.py — Stop hook: a reply that states a clock time or a duration reads the clock first.

Agents state times wrong: guessed, converted from UTC to the wrong zone, or
"about 70 minutes" when the timestamps say 2h38m. This blocks ONCE per turn
when the final reply contains a zoned clock time ("14:56 PT", "06:08Z",
"9:30am ET", "09:3x UTC") or an elapsed-duration claim ("about 70 minutes ago",
"1.5 hours after"), and hands the agent the real current time in UTC and in
local time, with the instruction to source every time from a tool result.

It also catches time-cap excuses ("the cap leaves no room", "out of time") and
answers with the minutes actually measured since the turn's user message, so a
claim made one minute into a run is visibly false.

Code fences, inline code and URLs are ignored, and so is a match on a ">" quote
line. Replies under 8 words are skipped. Local time honours TZ. Markers:
state/stop-time-check/. Fails open on anything unexpected.
STOP_TIME_CHECK_OFF=1 disables it. Tests: tests/test_stop_time_check.py.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stopturn  # noqa: E402

NAME = "stop-time-check"
MIN_WORDS = 8

_ZONE = (r"(?:UTC|GMT|Z|PT|PST|PDT|MT|MST|MDT|CT|CST|CDT|ET|EST|EDT|"
         r"BST|CET|CEST|IST|JST|AEST|AEDT)")
_NOT_ISO = r"(?<![\w:.+-])"  # skip pieces of 2026-10-11T01:38:16Z and 10:36-07:00
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|h)"
_PATTERNS = [
    re.compile(_NOT_ISO + r"\b\d{1,2}:\d{2}(?::\d{2})?\s?(?:[ap]\.?m\.?)?\s?" + _ZONE + r"\b"),
    re.compile(_NOT_ISO + r"\b\d{1,2}:\d[0-9x]\b\s?" + _ZONE + r"\b"),
    re.compile(r"\b\d{1,2}\s?(?:am|pm)\s?" + _ZONE + r"\b"),
    re.compile(r"\b(?:about|roughly|around|~|almost|nearly)?\s*\d+(?:\.\d+)?\s*"
               + _UNIT + r"\s+(?:ago|after|later|earlier|before)\b"),
    re.compile(r"\bfor\s+(?:about|roughly|around)\s+\d+(?:\.\d+)?\s*"
               r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)\b"),
]
# A time-budget excuse for not doing work: answered with the measured elapsed time.
_CAP_PATTERNS = [
    re.compile(r"\b(?:cap|time\s+limit|run\s+limit|time\s+budget|budget)\b[^\n.]{0,40}"
               r"\b(?:no\s+room|leaves?\s+no|not\s+enough|too\s+(?:little|short|tight))\b", re.I),
    re.compile(r"\b(?:no|not\s+enough|insufficient|too\s+little)\s+(?:time|room|runway)\b[^\n.]{0,40}"
               r"\b(?:left|remain\w*|in\s+(?:this|the)\s+(?:run|cap|turn|session))\b", re.I),
    re.compile(r"\b(?:inside|within|before)\s+(?:this|the)\s+(?:run|cap)\b[^\n.]{0,30}"
               r"\b(?:can'?t|cannot|couldn'?t|could\s+not|won'?t)\b", re.I),
    re.compile(r"\b(?:can'?t|cannot|could\s+not|couldn'?t|won'?t)\s+(?:\w+\s+){0,3}"
               r"(?:inside|within|before)\s+(?:this|the)\s+(?:run|cap)\b", re.I),
    re.compile(r"\bout\s+of\s+(?:time|runway)\b", re.I),
]


def _first(text: str, patterns: list[re.Pattern]) -> str | None:
    best = None
    for rx in patterns:
        for m in rx.finditer(text):
            if stopturn.quoted_line(text, m.start()):
                continue
            if best is None or m.start() < best[0]:
                best = (m.start(), m.end())
            break
    if best is None:
        return None
    return re.sub(r"\s+", " ", text[best[0]:best[1]]).strip()


def _prose(reply: str) -> str | None:
    text = stopturn.prose_only(reply)
    return text if len(stopturn.WORD.findall(text)) >= MIN_WORDS else None


def find_time_claim(reply: str) -> str | None:
    """First zoned clock time or elapsed-duration snippet in the prose, or None."""
    text = _prose(reply)
    return _first(text, _PATTERNS) if text else None


def find_cap_claim(reply: str) -> str | None:
    """First time-cap excuse snippet ("the cap leaves no room"), or None."""
    text = _prose(reply)
    return _first(text, _CAP_PATTERNS) if text else None


def build_reason(snippet: str, now: datetime | None = None) -> str:
    utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local = utc.astimezone()
    return (
        f'time check: the reply states "{snippet}". The clock now reads '
        f'{utc:%H:%M:%S}Z = {local:%H:%M:%S} {local:%Z} ({local:%A %Y-%m-%d}). '
        "Every time, weekday and duration in the reply must come from a tool timestamp "
        "you read this turn (gh --json mergedAt, git log %cI, a log line, `date`): "
        "convert UTC to local time with `date -d <timestamp>`, compute elapsed time by "
        "subtracting two timestamps, never from memory, and never stamp a post with a "
        "time you planned rather than read. Fix any you cannot source, then send. "
        "When you re-check, quote each time, duration and present-tense status claim "
        "(\"is running\", \"is live\") from the drafted reply itself and verify each "
        "against a tool result from this turn. A claim you cannot source gets removed "
        "or restated as unchecked."
    )


def build_cap_reason(snippet: str, elapsed: float | None) -> str:
    if elapsed is None:
        measured = ("The turn start could not be read; take it from the first timestamp "
                    "of this turn in the transcript.")
    else:
        measured = (f"Measured: {elapsed / 60:.1f} minutes have passed since this turn's "
                    "user message.")
    return (
        f'cap check: the reply says "{snippet}". {measured} A time cap is a reason to skip '
        "work only when the measured elapsed time leaves less than the work needs. If the "
        "elapsed time above is small, the claim is false: do the work. If it really is too "
        "late, say the elapsed minutes you measured, not the cap."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        if os.environ.get("STOP_TIME_CHECK_OFF") == "1" or not isinstance(payload, dict):
            return 0
        tp = payload.get("transcript_path") or ""
        reply, _user, turn_key = stopturn.read_turn(tp)
        if not reply:
            return 0
        snippet = find_time_claim(reply)
        cap = None if snippet else find_cap_claim(reply)
        if not snippet and not cap:
            return 0
        if not stopturn.claim_block(NAME, str(payload.get("session_id") or ""), turn_key):
            return 0
        if snippet:
            reason = build_reason(snippet)
        else:
            t0 = stopturn.turn_start(tp)
            elapsed = (datetime.now(timezone.utc) - t0).total_seconds() if t0 else None
            reason = build_cap_reason(cap, elapsed)
        print(stopturn.block(reason))
    except Exception as e:  # noqa: BLE001 - never wedge a turn on a hook bug
        print(f"{NAME}: failing open ({type(e).__name__}: {e})", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
