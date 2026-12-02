"""Tests for system/hooks/stop-time-check.py and stopturn's feedback reset and turn_start.

The detection tests call the hook's functions; the hook tests run the real
script with the JSON Claude Code sends a Stop hook, against a temp transcript.
"""
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
HOOK = PACKAGE_ROOT / "system" / "hooks" / "stop-time-check.py"
sys.path.insert(0, str(PACKAGE_ROOT / "system" / "hooks" / "lib"))
import stopturn  # noqa: E402

_spec = importlib.util.spec_from_file_location("stop_time_check", HOOK)
tc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tc)

PAD = " That is what the reply says."

DETECT = [
    ("The PR was posted at 14:56 PT today." + PAD, "14:56 PT"),
    ("The build finished at 06:08Z according to me." + PAD, "06:08Z"),
    ("The call is at 9:30am ET on the calendar." + PAD, "9:30am ET"),
    ("Merged around 09:3x UTC if memory serves." + PAD, "09:3x UTC"),
    ("The standup is at 10 am CET every weekday." + PAD, "10 am CET"),
    ("The deploy went out about 70 minutes ago." + PAD, "about 70 minutes ago"),
    ("It restarted 1.5 hours after the build." + PAD, "1.5 hours after"),
    ("It landed about 90 secs after the merge." + PAD, "about 90 secs after"),
    ("The job ran for about 30 seconds." + PAD, "for about 30 seconds"),
]

NO_DETECT = [
    "I merged the PR and the tests passed on the desktop this morning.",
    "The win ratio is 3:1 across the whole sample of recent builds today.",
    "The package is now at v1.2.3 and the release notes are written up.",
    "Here is the log:\n```\nposted at 14:56 PT\n```\nThe rest of the reply is fine.",
    "Quoting the old reply:\n> posted at 14:56 PT\nThat was wrong, so I read the log.",
    "posted at 14:56 PT",  # under 8 words
    "The PR was merged at 2026-10-11T01:38:16Z per the gh output today.",
    "The PR was merged at 2026-10-21T10:36:00-07:00 per the gh output today.",
]

CAP = [
    "I didn't start any of them, because the cap leaves no room for a fresh unit.",
    "There is not enough time left in this run to finish a build unit properly.",
    "I can't finish that inside this run so I left the row alone for now.",
    "I am out of time for this session and stopped there, sorry.",
]

NO_CAP = [
    "The build queue has one pending row and I merged the PR after the tests passed.",
    "Here is the log:\n```\ncap leaves no room\n```\nThe rest of the reply is fine and short.",
    "I raised the cap on the retry budget and the tests pass on the desktop now.",
]


@pytest.mark.parametrize("reply,snippet", DETECT)
def test_detects(reply, snippet):
    assert tc.find_time_claim(reply) == snippet


@pytest.mark.parametrize("reply", NO_DETECT)
def test_not_detected(reply):
    assert tc.find_time_claim(reply) is None


@pytest.mark.parametrize("reply", CAP)
def test_cap_detects(reply):
    assert tc.find_cap_claim(reply)


@pytest.mark.parametrize("reply", NO_CAP)
def test_cap_not_detected(reply):
    assert tc.find_cap_claim(reply) is None


def test_reason_has_utc_local_and_snippet(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    import time
    time.tzset()
    try:
        r = tc.build_reason("14:56 PT", datetime(2026, 11, 14, 19, 5, 0, tzinfo=timezone.utc))
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    assert '"14:56 PT"' in r
    assert "19:05:00Z = 14:05:00 EST (Saturday 2026-11-14)" in r


def test_cap_reason_states_elapsed():
    assert "Measured: 1.5 minutes" in tc.build_cap_reason("out of time", 90)
    assert "could not be read" in tc.build_cap_reason("out of time", None)


# ------------------------------------------------------------------ transcripts

def user(text, uuid=None, ts=None):
    ev = {"type": "user", "message": {"role": "user", "content": text}}
    if uuid:
        ev["uuid"] = uuid
    if ts:
        ev["timestamp"] = ts
    return ev


def say(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def write(tmp_path, events):
    tp = tmp_path / "transcript.jsonl"
    tp.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return tp


def run(tmp_path, tp, sid="s1", **extra_env):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state"), **extra_env}
    if "STOP_TIME_CHECK_OFF" not in extra_env:
        env.pop("STOP_TIME_CHECK_OFF", None)
    r = subprocess.run([sys.executable, str(HOOK)],
                       input=json.dumps({"session_id": sid, "transcript_path": str(tp)}),
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0
    return r.stdout.strip()


WRONG = "The deploy went out about 70 minutes ago and it is healthy now."


def test_blocks_then_once_per_turn(tmp_path):
    tp = write(tmp_path, [user("status?", uuid="u1"), say(WRONG)])
    out = json.loads(run(tmp_path, tp))
    assert out["decision"] == "block"
    assert "about 70 minutes ago" in out["reason"]
    assert run(tmp_path, tp) == ""
    tp = write(tmp_path, [user("status?", uuid="u1"), say(WRONG),
                          user("and now?", uuid="u2"), say(WRONG)])
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_cap_claim_blocks_with_measured_minutes(tmp_path):
    started = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
    tp = write(tmp_path, [user("go", uuid="u1", ts=started), say(CAP[0])])
    out = json.loads(run(tmp_path, tp))
    assert out["reason"].startswith("cap check:")
    assert "Measured: 3.0 minutes" in out["reason"] or "Measured: 3.1 minutes" in out["reason"]


def test_correct_reply_passes(tmp_path):
    tp = write(tmp_path, [user("status?"), say("The deploy is healthy and the tests pass on main.")])
    assert run(tmp_path, tp) == ""


def test_off_switch(tmp_path):
    tp = write(tmp_path, [user("go"), say(WRONG)])
    assert run(tmp_path, tp, STOP_TIME_CHECK_OFF="1") == ""


def test_fails_open(tmp_path):
    assert run(tmp_path, tmp_path / "missing.jsonl") == ""
    (tmp_path / "state").write_text("a file, not a dir")
    tp = write(tmp_path, [user("go"), say(WRONG)])
    assert run(tmp_path, tp) == ""


# ------------------------------------------------------------------ stopturn

def test_read_turn_resets_after_stop_hook_feedback(tmp_path):
    tp = write(tmp_path, [user("status?", uuid="u1"), say(WRONG),
                          user("Stop hook feedback:\ntime check: ...", uuid="f1"),
                          say("Rewritten without the guess.")])
    reply, user_text, key = stopturn.read_turn(tp)
    assert reply == "Rewritten without the guess."
    assert (user_text, key) == ("status?", "u1")


def test_turn_start(tmp_path):
    tp = write(tmp_path, [user("old", ts="2026-11-14T10:00:00Z"), say("x"),
                          user("new", ts="2026-11-14T19:05:00Z"),
                          user("Stop hook feedback:\n...", ts="2026-11-14T19:30:00Z")])
    assert stopturn.turn_start(tp) == datetime(2026, 11, 14, 19, 5, tzinfo=timezone.utc)


def test_turn_start_naive_bad_and_missing(tmp_path):
    tp = write(tmp_path, [user("go", ts="2026-11-14T19:05:00")])
    assert stopturn.turn_start(tp) == datetime(2026, 11, 14, 19, 5, tzinfo=timezone.utc)
    tp = write(tmp_path, [user("go", ts="not a time")])
    assert stopturn.turn_start(tp) is None
    assert stopturn.turn_start(tmp_path / "nope.jsonl") is None
    assert stopturn.turn_start("") is None
