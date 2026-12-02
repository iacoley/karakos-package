"""Tests for system/hooks/block-repeat-loop-stop.py.

check() is called directly; the subprocess tests run the real script with the
JSON Claude Code sends a PreToolUse hook, against a temp transcript.
"""
import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).parent.parent
HOOK = PACKAGE_ROOT / "system" / "hooks" / "block-repeat-loop-stop.py"
_spec = importlib.util.spec_from_file_location("block_repeat_loop_stop", HOOK)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)
check = hook.check

NUDGE = "[Your previous response had no visible output. Please continue and produce a user-visible response.]"


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_result(tid="t0"):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": "Loop stopped"}]}}


def assistant_text(text="ok"):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def stop_call(tid, stop=True):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tid, "name": "ScheduleWakeup", "input": {"stop": stop}}]}}


def write_transcript(tmp_path, entries, name="t.jsonl"):
    p = tmp_path / name
    p.write_text("".join(json.dumps(e) + "\n" for e in entries))
    return str(p)


def payload(tp, stop=True, tool_use_id=None, tool="ScheduleWakeup"):
    d = {"tool_name": tool, "tool_input": {"stop": stop} if stop is not None else {"delaySeconds": 60},
         "transcript_path": tp, "session_id": "s1"}
    if tool_use_id:
        d["tool_use_id"] = tool_use_id
    return d


def test_first_stop_allowed(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), assistant_text()])
    assert check(payload(tp)) is None


def test_second_stop_same_turn_denied(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a"), tool_result("a"), user(NUDGE)])
    assert check(payload(tp)) == hook.REASON


def test_second_stop_denied_when_current_call_not_in_transcript(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a"), tool_result("a")])
    assert check(payload(tp, tool_use_id="b")) == hook.REASON


def test_current_call_already_in_transcript_is_not_counted(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a")])
    assert check(payload(tp, tool_use_id="a")) is None


def test_stop_after_new_genuine_prompt_allowed(tmp_path):
    tp = write_transcript(tmp_path, [
        user("go"), stop_call("a"), tool_result("a"), user(NUDGE),
        assistant_text(), user("new question"), assistant_text(),
    ])
    assert check(payload(tp)) is None


def test_nudge_does_not_reset_turn(tmp_path):
    tp = write_transcript(tmp_path, [
        user("go"), stop_call("a"), tool_result("a"),
        user(NUDGE), user("Stop hook feedback: keep going"), assistant_text(),
    ])
    assert check(payload(tp)) == hook.REASON


def test_meta_and_tool_result_user_messages_do_not_reset_turn(tmp_path):
    meta = {"type": "user", "isMeta": True, "message": {"role": "user", "content": "system note"}}
    tp = write_transcript(tmp_path, [user("go"), stop_call("a"), meta, tool_result("a")])
    assert check(payload(tp)) == hook.REASON


def test_non_stop_schedule_wakeup_allowed(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a")])
    assert check(payload(tp, stop=None)) is None


def test_stop_false_allowed(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a")])
    assert check(payload(tp, stop=False)) is None


def test_other_tool_allowed(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a")])
    assert check(payload(tp, tool="Bash")) is None


def test_truncated_window_without_prompt_denied(tmp_path):
    filler = assistant_text("x" * 4000)
    entries = [user("go")] + [filler] * 800  # ~3.2MB, no prompt inside the last 2MB
    tp = write_transcript(tmp_path, entries)
    assert Path(tp).stat().st_size > hook._TAIL_BYTES
    assert check(payload(tp)) == hook.REASON_CUT


def test_truncated_window_with_prompt_inside_allowed(tmp_path):
    filler = assistant_text("x" * 4000)
    entries = [user("old")] + [filler] * 800 + [user("new"), assistant_text()]
    tp = write_transcript(tmp_path, entries)
    assert check(payload(tp)) is None


@pytest.mark.parametrize("bad", [None, [], "x", 3])
def test_non_dict_payload_fails_open(bad):
    assert check(bad) is None


def test_missing_transcript_fails_open(tmp_path):
    assert check(payload(str(tmp_path / "nope.jsonl"))) is None
    assert check({"tool_name": "ScheduleWakeup", "tool_input": {"stop": True}}) is None


def test_garbage_transcript_lines_fail_open(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text("not json\n{\"type\": 5}\n[1,2]\n")
    assert check(payload(str(p))) is None


def test_malformed_stdin_exits_zero_with_no_output():
    r = subprocess.run([sys.executable, str(HOOK)], input="{not json", capture_output=True, text=True)
    assert r.returncode == 0
    assert r.stdout == ""


def test_main_denies_and_logs(tmp_path, monkeypatch, capsys):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a")])
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload(tp, tool_use_id="b"))))
    assert hook.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == hook.REASON
    log = tmp_path / "logs" / "blocked-repeat-loop-stop.jsonl"
    rec = json.loads(log.read_text().splitlines()[0])
    assert rec["tool"] == "ScheduleWakeup" and rec["session_id"] == "s1"


def test_main_denies_without_workspace_root_and_writes_no_log(tmp_path, monkeypatch, capsys):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a")])
    monkeypatch.delenv("WORKSPACE_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload(tp, tool_use_id="b"))))
    assert hook.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not (tmp_path / "logs").exists()


def test_main_allow_prints_nothing(tmp_path, monkeypatch, capsys):
    tp = write_transcript(tmp_path, [user("go"), assistant_text()])
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload(tp))))
    assert hook.main() == 0
    assert capsys.readouterr().out == ""
    assert not (tmp_path / "logs").exists()


def test_real_script_denies_a_second_stop(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a"), tool_result("a"), user(NUDGE)])
    env = {**os.environ, "WORKSPACE_ROOT": str(tmp_path)}
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload(tp, tool_use_id="b")),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0
    out = json.loads(r.stdout)
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_first_stop_allowed_when_flushed_with_tool_use_id(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a")])
    assert check(payload(tp, tool_use_id="a")) is None


def test_truncated_window_uses_distinct_reason(tmp_path):
    tp = tmp_path / "t.jsonl"
    tp.write_text("x" * (3 * 1024 * 1024))
    p = {"tool_name": "ScheduleWakeup", "tool_input": {"stop": True}, "transcript_path": str(tp)}
    assert check(p) == hook.REASON_CUT


def test_parallel_stop_calls_with_tool_use_id_second_denied(tmp_path):
    tp = write_transcript(tmp_path, [user("go"), stop_call("a"), stop_call("b")])
    assert check(payload(tp, tool_use_id="b")) == hook.REASON
