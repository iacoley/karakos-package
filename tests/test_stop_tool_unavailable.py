"""Tests for system/hooks/stop-tool-unavailable.py.

The phrasing tests call the hook's functions; the hook tests run the real
script with the JSON Claude Code sends a Stop hook, against a temp transcript.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).parent.parent
HOOK = PACKAGE_ROOT / "system" / "hooks" / "stop-tool-unavailable.py"
_spec = importlib.util.spec_from_file_location("stop_tool_unavailable", HOOK)
tu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tu)
claims_mcp_down, claims_unavailable = tu.claims_mcp_down, tu.claims_unavailable

ERR = "<tool_use_error>Error: No such tool available: tasks</tool_use_error>"
CLAIM = "The tasks tool wasn't available in this session, so I could not look it up."


def user(text, uuid=None):
    ev = {"uuid": uuid} if uuid else {}
    return {**ev, "type": "user", "message": {"role": "user", "content": text}}


def use(name, tid, **inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def result(tid, text="ok", error=False):
    b = {"type": "tool_result", "tool_use_id": tid, "content": text}
    if error:
        b["is_error"] = True
    return {"type": "user", "message": {"role": "user", "content": [b]}}


def say(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def write(tmp_path, events):
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return p


def run(tmp_path, tp, sid="s1", stdin=None, **env_extra):
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(tmp_path / "state"), **env_extra}
    payload = stdin if stdin is not None else json.dumps({"session_id": sid, "transcript_path": str(tp)})
    r = subprocess.run([sys.executable, str(HOOK)], input=payload,
                       capture_output=True, text=True, env=env, timeout=60)
    return r.stdout.strip()


def failing_turn(reply=CLAIM, extra=(), uuid="u1"):
    return [user("what does tasks say?", uuid), use("tasks", "t1", q="x"),
            result("t1", ERR, error=True), *extra, say(reply)]


def test_real_shaped_failure_blocks(tmp_path):
    tp = write(tmp_path, failing_turn())
    out = json.loads(run(tmp_path, tp))
    assert out["decision"] == "block"
    assert out["reason"].startswith('tool-unavailable claim: tasks returned "No such tool available"')
    assert "ToolSearch" in out["reason"] and "tasks" in out["reason"]


def test_toolsearch_after_error_passes(tmp_path):
    extra = [use("ToolSearch", "t2", query="select:mcp__tools__Tasks"), result("t2")]
    assert run(tmp_path, write(tmp_path, failing_turn(extra=extra))) == ""


def test_toolsearch_only_before_error_still_blocks(tmp_path):
    ev = [user("go", "u1"), use("ToolSearch", "t0", query="select:mcp__tools__tasks"),
          result("t0"), use("tasks", "t1"), result("t1", ERR, error=True), say(CLAIM)]
    assert json.loads(run(tmp_path, write(tmp_path, ev)))["decision"] == "block"


def test_toolsearch_for_other_name_still_blocks(tmp_path):
    extra = [use("ToolSearch", "t2", query="select:mcp__tools__taskboard"), result("t2")]
    assert json.loads(run(tmp_path, write(tmp_path, failing_turn(extra=extra))))["decision"] == "block"


def test_no_claim_passes(tmp_path):
    tp = write(tmp_path, failing_turn(reply="Done. The lookup returned three entries."))
    assert run(tmp_path, tp) == ""


def test_no_error_passes(tmp_path):
    ev = [user("go", "u1"), use("tasks", "t1"), result("t1", "fine"), say(CLAIM)]
    assert run(tmp_path, write(tmp_path, ev)) == ""


def test_error_from_previous_turn_ignored(tmp_path):
    ev = [user("first", "u1"), use("tasks", "t1"), result("t1", ERR, error=True),
          say("ok"), user("second", "u2"), say(CLAIM)]
    assert run(tmp_path, write(tmp_path, ev)) == ""


def test_once_per_turn_then_new_turn_blocks_again(tmp_path):
    tp = write(tmp_path, failing_turn(uuid="u1"))
    assert json.loads(run(tmp_path, tp))["decision"] == "block"
    assert run(tmp_path, tp) == ""
    tp = write(tmp_path, failing_turn(uuid="u2"))
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_kill_switch(tmp_path):
    assert run(tmp_path, write(tmp_path, failing_turn()), STOP_TOOL_UNAVAILABLE_OFF="1") == ""


def test_fails_open_on_bad_payload(tmp_path):
    assert run(tmp_path, None, stdin="not json") == ""
    assert run(tmp_path, None, stdin=json.dumps({"transcript_path": str(tmp_path / "missing")})) == ""
    assert run(tmp_path, None, stdin="[]") == ""


def test_fails_open_when_marker_unwritable(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    tp = write(tmp_path, failing_turn())
    env = {**os.environ, "STOP_HOOK_STATE_DIR": str(blocker / "sub")}
    r = subprocess.run([sys.executable, str(HOOK)], capture_output=True, text=True, env=env,
                       input=json.dumps({"session_id": "s", "transcript_path": str(tp)}), timeout=60)
    assert r.stdout.strip() == ""


def test_claim_phrasings():
    for t in ("The tool is unavailable.", "That isn't available here.", "There is no such tool.",
              "The tasks tool is missing."):
        assert claims_unavailable(t), t
    assert not claims_unavailable("All good, results attached.")
    assert not claims_unavailable("Run `not available` later.")


MCP_REPLY = ("build_queue isn't available because the tools MCP failed to connect. "
             "Someone needs to requeue it.")


def mcp_turn(extra=(), reply=MCP_REPLY, uuid="m1"):
    return [user("requeue the build", uuid), use("Bash", "b1", command="ls inbox"),
            result("b1", "a b"), *extra, say(reply)]


def test_mcp_claim_blocks(tmp_path):
    out = json.loads(run(tmp_path, write(tmp_path, mcp_turn())))
    assert out["decision"] == "block"
    assert out["reason"].startswith("MCP-down claim")


def test_mcp_fallback_bash_passes(tmp_path):
    extra = [use("Bash", "b2", command="cd /srv/karakos; bin/buildq list"), result("b2")]
    assert run(tmp_path, write(tmp_path, mcp_turn(extra))) == ""


def test_mcp_toolsearch_alone_still_blocks(tmp_path):
    extra = [use("ToolSearch", "b2", query="select:mcp__tools__build_queue"), result("b2")]
    assert json.loads(run(tmp_path, write(tmp_path, mcp_turn(extra))))["decision"] == "block"


def test_mcp_unrelated_toolsearch_still_blocks(tmp_path):
    extra = [use("ToolSearch", "b2", query="select:mcp__github__get_me"), result("b2")]
    assert json.loads(run(tmp_path, write(tmp_path, mcp_turn(extra))))["decision"] == "block"


def test_mcp_non_fallback_bash_still_blocks(tmp_path):
    for i, cmd in enumerate(("echo bin/buildq", "rg queue_db lib", "cat bin/buildq", "ls data")):
        extra = [use("Bash", "b2", command=cmd), result("b2")]
        out = run(tmp_path / "x", write(tmp_path, mcp_turn(extra, uuid=f"n{i}")))
        assert json.loads(out)["decision"] == "block", cmd


def test_mcp_because_phrasings_block():
    for r in ("It stayed parked because the tools MCP server was not loaded.",
              "Parked, because the MCP crashed.",
              "build_queue is stuck because the tools MCP is flaky."):
        assert claims_mcp_down(r), r


def test_mcp_no_claim_passes(tmp_path):
    assert run(tmp_path, write(tmp_path, mcp_turn(reply="Done, the build is requeued."))) == ""


def test_mcp_once_per_turn_then_new_turn_blocks_again(tmp_path):
    tp = write(tmp_path, mcp_turn(uuid="m1"))
    assert json.loads(run(tmp_path, tp))["decision"] == "block"
    assert run(tmp_path, tp) == ""
    tp = write(tmp_path, mcp_turn(uuid="m2"))
    assert json.loads(run(tmp_path, tp))["decision"] == "block"


def test_mcp_kill_switch(tmp_path):
    assert run(tmp_path, write(tmp_path, mcp_turn()), STOP_TOOL_UNAVAILABLE_OFF="1") == ""


def test_no_such_tool_path_wins_and_only_one_block(tmp_path):
    reply = CLAIM + " Also the tools MCP failed to connect."
    tp = write(tmp_path, failing_turn(reply=reply))
    assert json.loads(run(tmp_path, tp))["reason"].startswith("tool-unavailable claim")


def test_claims_mcp_down_phrasings():
    for t in ("The tools MCP failed to connect.",
              "It failed to connect to the MCP server.",
              "The MCP server is down right now.",
              "tasks isn't available because of the MCP setup."):
        assert claims_mcp_down(t), t
    for t in ("The MCP server config is documented in the README.", "All good.",
              "Fixed the failed connect retry loop"):
        assert not claims_mcp_down(t), t


def test_mcp_fallback_forms_pass(tmp_path):
    for i, cmd in enumerate(("$WORKSPACE_ROOT/bin/buildq list --status pending",
                             "cd /srv/karakos && python3 bin/buildq show 4",
                             "sqlite3 -readonly data/build-queue.db 'select 1'")):
        extra = [use("Bash", "b2", command=cmd), result("b2")]
        assert run(tmp_path, write(tmp_path, mcp_turn(extra, uuid=f"f{i}"))) == "", cmd


def test_stop_hook_feedback_is_not_a_new_turn(tmp_path):
    ev = failing_turn(reply="Done.") + [user("Stop hook feedback:\nother hook"), say(CLAIM)]
    assert json.loads(run(tmp_path, write(tmp_path, ev)))["decision"] == "block"
