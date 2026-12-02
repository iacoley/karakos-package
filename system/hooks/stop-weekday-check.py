#!/usr/bin/env python3
"""stop-weekday-check.py — Stop hook: a weekday written next to a date must be that date's weekday.

A reply that says the limit "resets Friday, November 14" when November 14 is a
Saturday has paired a weekday and a date without checking one against the
other. No tool is needed to catch it: the calendar settles it.

This blocks ONCE per turn when the final reply pairs a weekday with a date that
falls on a different weekday, and the reason names the real weekday of each
mismatched date. A reply whose weekdays and dates agree is never blocked, so a
correct reply costs nothing.

Forms matched: "Friday, November 14", "Fri Nov 14", "Friday 11/14",
"Saturday 2026-11-14", "Friday, November 14, 2026", "Friday the 14th of
November", "Friday 14 November". A sentence that also names the date's real
weekday is a correction or a report quoting the mistake, and is skipped. A date
with no year resolves to the occurrence nearest today (local time, honouring
TZ; within six months either way); a date with a year is checked as written.

Code fences, inline code and URLs are ignored, and so is a match on a ">" quote
line. Markers: state/stop-weekday-check/. Fails open on anything unexpected.
STOP_WEEKDAY_CHECK_OFF=1 disables it. Tests: tests/test_stop_weekday_check.py.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stopturn  # noqa: E402

NAME = "stop-weekday-check"

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY_ABBR = {d[:3]: i for i, d in enumerate(_DAYS)}
_DAY_ABBR.update({"tues": 1, "weds": 2, "thur": 3, "thurs": 3})
_MONTHS = ["january", "february", "march", "april", "may", "june", "july",
           "august", "september", "october", "november", "december"]
_MON_ABBR = {m[:3]: i + 1 for i, m in enumerate(_MONTHS)}
_MON_ABBR["sept"] = 9

# The weekday must be capitalised ("Fri", "Friday"), so "it sat 3/4 full" never matches.
_DAY_RX = (r"(?P<wd>Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
           r"Mon|Tues|Tue|Weds|Wed|Thurs|Thur|Thu|Fri|Sat|Sun)\.?")
_MON_RX = (r"(?P<mon>(?i:january|february|march|april|may|june|july|august|september|"
           r"october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec))\.?")
_DOM = r"(?P<dom>[0-3]?\d)(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s+(?P<year>20\d\d))?"
_SEP = r"(?:,\s*|\s+)"

_FORMS = [
    # Friday, November 14[, 2026]
    re.compile(r"\b" + _DAY_RX + _SEP + _MON_RX + r"\s+" + _DOM + r"\b" + _YEAR),
    # Friday 14 November[ 2026] / Friday the 14th of November
    re.compile(r"\b" + _DAY_RX + _SEP + r"(?:the\s+)?" + _DOM + r"\s+(?:of\s+)?" + _MON_RX
               + r"\b" + _YEAR),
    # Saturday 2026-11-14
    re.compile(r"\b" + _DAY_RX + _SEP + r"(?:\()?(?P<iy>20\d\d)-(?P<im>[01]\d)-(?P<id>[0-3]\d)\b"),
    # Friday 11/14[/2026]
    re.compile(r"\b" + _DAY_RX + _SEP + r"(?P<sm>[01]?\d)/(?P<sd>[0-3]?\d)(?:/(?P<sy>(?:20)?\d\d))?\b"),
]
MIN_WORDS = 4


def _weekday_index(word: str) -> int | None:
    w = word.lower().rstrip(".")
    if w in _DAYS:
        return _DAYS.index(w)
    return _DAY_ABBR.get(w)


def _month_index(word: str) -> int | None:
    w = word.lower().rstrip(".")
    if w in _MONTHS:
        return _MONTHS.index(w) + 1
    return _MON_ABBR.get(w)


def _nearest(month: int, day: int, today: date) -> date | None:
    """The month/day occurrence nearest today, across last, this and next year."""
    best = None
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - today).days) < abs((best - today).days):
            best = d
    if best is None or abs((best - today).days) > 184:
        return None
    return best


def _resolve(m: re.Match, today: date) -> date | None:
    g = m.groupdict()
    try:
        if g.get("iy"):
            return date(int(g["iy"]), int(g["im"]), int(g["id"]))
        if g.get("sm"):
            month, day = int(g["sm"]), int(g["sd"])
            if g.get("sy"):
                y = int(g["sy"])
                return date(y + 2000 if y < 100 else y, month, day)
            return _nearest(month, day, today)
        month = _month_index(g["mon"])
        day = int(g["dom"])
        if month is None:
            return None
        if g.get("year"):
            return date(int(g["year"]), month, day)
        return _nearest(month, day, today)
    except (ValueError, TypeError):
        return None


def _names_real_day(text: str, span: tuple[int, int], d: date) -> bool:
    """True when the same sentence also names the date's real weekday.

    A correction, or a report quoting the mistake, names the wrong pairing next to the right one
    ("I wrote Saturday, Dec 20, but Dec 20 is a Sunday"); that is not the mistake.
    """
    left = max(text.rfind(c, 0, span[0]) for c in ".!?\n") + 1
    rights = [i for i in (text.find(c, span[1]) for c in ".!?\n") if i != -1]
    right = min(rights) if rights else len(text)
    sentence = text[left:span[0]] + " " + text[span[1]:right]
    real = _DAYS[d.weekday()]
    return re.search(r"\b(?:" + real + r"|" + real[:3] + r")\b", sentence, re.I) is not None


def find_mismatches(text: str, today: date | None = None) -> list[tuple[str, date]]:
    """[(snippet, real date)] for each weekday+date pair in the text that disagrees."""
    today = today or datetime.now().astimezone().date()
    out: list[tuple[str, date]] = []
    seen: set[tuple[int, int]] = set()
    for rx in _FORMS:
        for m in rx.finditer(text):
            span = m.span()
            if any(not (span[1] <= a or span[0] >= b) for a, b in seen):
                continue
            if stopturn.quoted_line(text, m.start()):
                continue
            wd = _weekday_index(m.group("wd"))
            d = _resolve(m, today)
            if wd is None or d is None:
                continue
            seen.add(span)
            if d.weekday() != wd and not _names_real_day(text, span, d):
                out.append((re.sub(r"\s+", " ", m.group(0)).strip(), d))
    out.sort(key=lambda t: text.find(t[0]))
    return out


def find_in_reply(reply: str, today: date | None = None) -> list[tuple[str, date]]:
    text = stopturn.prose_only(reply)
    if len(stopturn.WORD.findall(text)) < MIN_WORDS:
        return []
    return find_mismatches(text, today)


def build_reason(found: list[tuple[str, date]]) -> str:
    parts = [f'"{s}" ({d:%B} {d.day}, {d.year} is a {d:%A})' for s, d in found[:5]]
    return (
        "weekday check: the reply pairs a weekday with a date it does not fall on: "
        + "; ".join(parts) + ". "
        "Work out which half is wrong from the tool output you read (a timestamp, a "
        "calendar event, a log line), using `date -d <YYYY-MM-DD> +%A` for the weekday, "
        "and correct it. If you cannot tell which half is right, give the date alone. "
        "Then send."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        if os.environ.get("STOP_WEEKDAY_CHECK_OFF") == "1" or not isinstance(payload, dict):
            return 0
        reply, _user, turn_key = stopturn.read_turn(payload.get("transcript_path") or "")
        if not reply:
            return 0
        found = find_in_reply(reply)
        if not found:
            return 0
        if not stopturn.claim_block(NAME, str(payload.get("session_id") or ""), turn_key):
            return 0
        print(stopturn.block(build_reason(found)))
    except Exception as e:  # noqa: BLE001 - never wedge a turn on a hook bug
        print(f"{NAME}: failing open ({type(e).__name__}: {e})", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
