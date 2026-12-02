"""Tests for system/hooks/stop-weekday-check.py and its helper system/hooks/lib/stopturn.py.

The detection tests call the hook's functions; the hook tests run the real
script with the JSON Claude Code sends a Stop hook, against a temp transcript.
"""
import importlib.util
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
HOOK = PACKAGE_ROOT / "system" / "hooks" / "stop-weekday-check.py"
sys.path.insert(0, str(PACKAGE_ROOT / "system" / "hooks" / "lib"))
import stopturn  # noqa: E402

_spec = importlib.util.spec_from_file_location("stop_weekday_check", HOOK)
wd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wd)

TODAY = date(2026, 11, 10)  # a Tuesday; Nov 14 2026 is a Saturday

MISMATCH = [
    ("It resets Friday, November 14 at 3 PM Pacific.", "Friday, November 14"),
    ("The call is Fri Nov 14 in the evening.", "Fri Nov 14"),
    ("The call is Friday 11/14 in the evening.", "Friday 11/14"),
    ("The call is Friday 2026-11-14 in the evening.", "Friday 2026-11-14"),
    ("The call is Friday the 14th of November.", "Friday the 14th of November"),
    ("The call is Friday 14 November this year.", "Friday 14 November"),
    ("The call is Friday, November 14, 2026 at noon.", "Friday, November 14, 2026"),
    ("The class is Mon, Jan. 5 next year, and that is set.", "Mon, Jan. 5"),  # Jan 5 2027 is Tue
    # the real day named in a different sentence does not excuse the mismatch
    ("It expires Sat Dec 6 at 11:38 AM. The game is Sunday night.", "Sat Dec 6"),
]

AGREE = [
    "It resets Saturday, November 14 at 3 PM Pacific.",
    "The call is Sat Nov 14 in the evening.",
    "The call is Saturday 11/14 in the evening.",
    "The call is Saturday 2026-11-14 in the evening.",
    "That was Friday, November 14, 2025, a year ago now.",  # explicit year, correct
    "The class is Tue, Jan. 5 next year, and that is set.",
    "for this Wednesday, November 11, from 6 to 7 PM",
    "The tank sat 3/4 full all week long.",  # lowercase verb, not a weekday
    "Here is the log:\n```\nFriday, November 14\n```\nThe rest is fine.",
    "Quoting the old reply:\n> It resets Friday, November 14.\nThat was wrong.",
    # corrections that quote the wrong pairing beside the real day
    "I wrote Saturday, Nov 14 earlier, but Nov 14 is a Saturday, so that one was right.",
    "The card says the key expires on Saturday Dec 6, but Dec 6 2026 is a Sunday.",
    "The reply gave the fair date as Saturday, Dec 20, but Dec 20, 2026 is a Sunday.",
]


@pytest.mark.parametrize("text,snippet", MISMATCH)
def test_detects_mismatch(text, snippet):
    assert [s for s, _ in wd.find_mismatches(text, TODAY)] == [snippet]


@pytest.mark.parametrize("text", AGREE)
def test_no_false_positive(text):
    assert wd.find_in_reply(text, TODAY) == []


def test_yearless_date_resolves_nearest_today():
    # From 2026-01-03, "Wednesday, December 31" means 2025-12-31 (a Wednesday), not 2026.
    assert wd.find_mismatches("It was Wednesday, December 31 last week.", date(2026, 1, 3)) == []
    # Far from today (over six months either way) a yearless date is not judged.
    assert wd.find_mismatches("Friday, May 14 maybe.", date(2026, 11, 14)) == []


def test_reason_names_the_real_weekday():
    r = wd.build_reason(wd.find_mismatches("It resets Friday, November 14 at 3 PM.", TODAY))
    assert '"Friday, November 14"' in r
    assert "November 14, 2026 is a Saturday" in r


# ------------------------------------------------------------------ transcripts

def user(text, uuid=None):
    ev = {"type": "user", "message": {"role": "user", "content": text}}
    if uuid:
        ev["uuid"] = uuid
    return ev


def say(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def tool_use():
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "date"}}]}}


def tool_result():
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}}


def write(tmp_path, events):
    tp = tmp_path / "transcript.jsonl"
    tp.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return tp


def run(tmp_path, tp, sid="s1", **extra_env):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state"), **extra_env}
    if "STOP_WEEKDAY_CHECK_OFF" not in extra_env:
        env.pop("STOP_WEEKDAY_CHECK_OFF", None)
    r = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"session_id": sid, "transcript_path": str(tp)}),
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0
    return r.stdout.strip()


# Always wrong whatever today is: an explicit year and the wrong weekday.
WRONG = "The weekly limit resets Friday, November 14, 2026 at 3 PM Pacific."


def test_blocks_then_once_per_turn(tmp_path):
    tp = write(tmp_path, [user("when does it reset?", uuid="u1"), say(WRONG)])
    out = json.loads(run(tmp_path, tp))
    assert out["decision"] == "block"
    assert "Saturday" in out["reason"]
    assert run(tmp_path, tp) == ""
    tp = write(tmp_path, [user("when does it reset?", uuid="u1"), say(WRONG),
                          user("and again?", uuid="u2"), say(WRONG)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_stop_hook_feedback_is_not_a_new_turn(tmp_path):
    tp = write(tmp_path, [user("when?", uuid="u1"), say(WRONG)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"
    tp = write(tmp_path, [user("when?", uuid="u1"), say(WRONG),
                          user("Stop hook feedback:\nweekday check: ...", uuid="f1"), say(WRONG)])
    assert run(tmp_path, tp) == ""


def test_only_the_final_reply_is_checked(tmp_path):
    tp = write(tmp_path, [user("when?", uuid="u1"), say(WRONG), tool_use(), tool_result(),
                          say("Checked: it resets Saturday, November 14, 2026 at 3 PM.")])
    assert run(tmp_path, tp) == ""


def test_correct_reply_passes(tmp_path):
    tp = write(tmp_path, [user("when?"), say("The weekly limit resets Saturday, November 14, 2026 at 3 PM.")])
    assert run(tmp_path, tp) == ""


def test_off_switch(tmp_path):
    tp = write(tmp_path, [user("go"), say(WRONG)])
    assert run(tmp_path, tp, STOP_WEEKDAY_CHECK_OFF="1") == ""


def test_fails_open(tmp_path):
    assert run(tmp_path, tmp_path / "missing.jsonl") == ""
    (tmp_path / "state").write_text("a file, not a dir")
    tp = write(tmp_path, [user("go"), say(WRONG)])
    assert run(tmp_path, tp) == ""


def test_markers_default_under_workspace_state(tmp_path):
    tp = write(tmp_path, [user("go", uuid="u1"), say(WRONG)])
    env = {**os.environ, "WORKSPACE_ROOT": str(tmp_path)}
    env.pop("STOP_HOOK_STATE_DIR", None)
    env.pop("STOP_WEEKDAY_CHECK_OFF", None)
    r = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"session_id": "abc", "transcript_path": str(tp)}),
                       capture_output=True, text=True, env=env, timeout=60)
    assert json.loads(r.stdout)["decision"] == "block"
    assert (tmp_path / "state" / "stop-weekday-check" / "abc.json").is_file()


# ------------------------------------------------------------------ stopturn

def test_read_turn_returns_reply_user_and_key(tmp_path):
    tp = write(tmp_path, [user("first", uuid="u1"), say("old"),
                          user("second", uuid="u2"), say("one"), say("two")])
    assert stopturn.read_turn(tp) == ("one\n\ntwo", "second", "u2")


def test_read_turn_unreadable_is_empty(tmp_path):
    assert stopturn.read_turn(tmp_path / "nope.jsonl") == ("", "", "")
    assert stopturn.read_turn("") == ("", "", "")


def test_prose_only_blanks_code_and_urls_keeping_offsets():
    text = "See `Friday, Nov 14` at https://x.test/a and **bold**."
    out = stopturn.prose_only(text)
    assert len(out) == len(text)
    assert "Friday" not in out and "https" not in out and "*" not in out


def test_claim_block_once_per_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("STOP_HOOK_STATE_DIR", str(tmp_path))
    assert stopturn.claim_block("h", "s/1", "k1") is True
    assert stopturn.claim_block("h", "s/1", "k1") is False
    assert stopturn.claim_block("h", "s/1", "k2") is True
    assert stopturn.claim_block("other", "s/1", "k2") is True
