#!/usr/bin/env python3
"""stop-tool-unavailable.py — Stop hook: a deferred tool that errored is not an unavailable tool.

Deferred MCP tools have a name but no schema until ToolSearch fetches them, so
calling one by its bare name returns
"<tool_use_error>Error: No such tool available: <name></tool_use_error>". An
agent that never runs ToolSearch then tells a person the tool "wasn't
available in this session", which is false.

Trigger 1 (no such tool): in the current turn (last real user message to the
end) a tool_result with is_error says "No such tool available: <name>", the
final reply claims a tool is unavailable or missing, and no ToolSearch call
after that error has the name in its query (case-insensitive substring). The
hook blocks once per turn and tells the agent to run ToolSearch and call the
full mcp__ name before saying anything about availability.

Trigger 2 (MCP down): the final reply blames a failed MCP connection ("the
tools MCP failed to connect, someone needs to requeue it") while the turn ran
no command-line fallback: a Bash command whose first word is a bin/ script
(bin/buildq, $WORKSPACE_ROOT/bin/..., python3 bin/...) or sqlite3. A
ToolSearch does not count; it finds nothing when the server is down. It checks
that a fallback was tried, not that it worked. Trigger 1 is checked first and
wins.

Code fences, inline code and URLs in the reply are ignored. Markers:
state/stop-tool-unavailable/ (trigger 2 keys its marker on the turn plus
":mcp", so each trigger blocks at most once per turn). Fails open on anything
unexpected. STOP_TOOL_UNAVAILABLE_OFF=1 disables it.
Tests: tests/test_stop_tool_unavailable.py.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stopturn  # noqa: E402

NAME = "stop-tool-unavailable"

_NO_TOOL = re.compile(r"No such tool available:\s*([^\s<]+)")
_CLAIM = re.compile(
    r"(?:\b(?:wasn't|wasn’t|was\s+not|isn't|isn’t|is\s+not|not|un)\s*available\b"
    r"|\bno\s+such\s+tool\b"
    r"|\btool\b.{0,30}\b(?:missing|unavailable)\b)", re.I | re.S)

_G = r"[^.\n]{0,60}"
_MCP_CLAIM = re.compile(
    r"(?:\bMCP\b" + _G + r"failed\s+to\s+connect"
    r"|failed\s+to\s+connect" + _G + r"\bMCP\b"
    r"|\bMCP\b" + _G + r"(?:\bdown\b|\bunavailable\b|not\s+connected|timed\s+out)"
    r"|\b\w+\b" + _G + r"(?:isn't|isn’t|is\s+not|wasn't|wasn’t|was\s+not|not)\s+available"
    + _G + r"\bMCP\b"
    r"|because\s+the\s+[^\n]{0,30}\bMCP\b)", re.I | re.S)

# A fallback run as a command (command position), not a grep or echo that names one.
_FALLBACK = re.compile(
    r"(?:^|[;&|(\n])\s*(?:sudo\s+)?(?:(?:python3?|bash|sh)\s+)?"
    r"(?:(?:\S*/)?bin/[\w.-]+|sqlite3)\b")


def claims_unavailable(reply: str) -> bool:
    return bool(_CLAIM.search(stopturn.prose_only(reply)))


def claims_mcp_down(reply: str) -> bool:
    return bool(_MCP_CLAIM.search(stopturn.prose_only(reply)))


def _result_text(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(str(b.get("text", "")) for b in c if isinstance(b, dict))
    return ""


def turn_events(transcript_path) -> list[dict]:
    """Events from the last real user message to the end ([] when unreadable)."""
    try:
        path = Path(transcript_path)
        if not str(transcript_path) or not path.is_file():
            return []
        events = stopturn.read_events(path)
    except OSError:
        return []
    start = 0
    for i, ev in enumerate(events):
        if stopturn.is_real_user(ev):
            start = i
    return events[start:]


def _blocks(events: list[dict]):
    """(position, event type, block) for every content block, in order."""
    pos = 0
    for ev in events:
        content = (ev.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if isinstance(b, dict):
                pos += 1
                yield pos, ev.get("type"), b


def unresolved_names(events: list[dict]) -> list[str]:
    """Tool names that hit "No such tool available" with no later ToolSearch naming them."""
    errors: list[tuple[int, str]] = []
    searches: list[tuple[int, str]] = []
    for pos, etype, b in _blocks(events):
        if etype == "assistant" and b.get("type") == "tool_use" and b.get("name") == "ToolSearch":
            inp = b.get("input")
            searches.append((pos, str((inp.get("query") if isinstance(inp, dict) else "") or "")))
        elif etype == "user" and b.get("type") == "tool_result" and b.get("is_error"):
            m = _NO_TOOL.search(_result_text(b))
            if m:
                errors.append((pos, m.group(1)))
    out: list[str] = []
    for epos, name in errors:
        if any(spos > epos and name.lower() in q.lower() for spos, q in searches):
            continue
        if name not in out:
            out.append(name)
    return out


def fallback_tried(events: list[dict]) -> bool:
    for _pos, etype, b in _blocks(events):
        if etype != "assistant" or b.get("type") != "tool_use" or b.get("name") != "Bash":
            continue
        inp = b.get("input")
        if isinstance(inp, dict) and _FALLBACK.search(str(inp.get("command") or "")):
            return True
    return False


def reason_no_tool(name: str) -> str:
    return (f'tool-unavailable claim: {name} returned "No such tool available" because deferred '
            "MCP tools have no schema until ToolSearch fetches them, not because the tool is missing. "
            f'Run ToolSearch with query "{name}" (or "select:<full mcp__ name>") now, call the full '
            "mcp__ name, and only then say whether it was unavailable. If ToolSearch really returns "
            "nothing, say so and cite the search. Do not guess at causes you did not check.")


def reason_mcp_down() -> str:
    return ("MCP-down claim: a failed MCP connection is not a blocker until a command-line fallback "
            "was tried this turn. The build queue has bin/buildq (list, show, enqueue); the other "
            "stores are SQLite files under data/ that sqlite3 can read. Run the fallback now, report "
            "what it showed, and claim a blocker only with the command you ran named. If a person "
            "must act, say which command failed.")


def check(payload: dict) -> str | None:
    """The block reason for this Stop payload, or None."""
    tp = payload.get("transcript_path") or ""
    reply, _user, key = stopturn.read_turn(tp)
    if not reply:
        return None
    sid = str(payload.get("session_id") or "")
    if claims_unavailable(reply):
        names = unresolved_names(turn_events(tp))
        if names:
            return reason_no_tool(names[0]) if stopturn.claim_block(NAME, sid, key) else None
    if claims_mcp_down(reply) and not fallback_tried(turn_events(tp)):
        return reason_mcp_down() if stopturn.claim_block(NAME, sid, key + ":mcp") else None
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        if os.environ.get("STOP_TOOL_UNAVAILABLE_OFF") == "1" or not isinstance(payload, dict):
            return 0
        reason = check(payload)
        if reason:
            print(stopturn.block(reason))
    except Exception as e:  # noqa: BLE001 - never wedge a turn on a hook bug
        print(f"{NAME}: failing open ({type(e).__name__}: {e})", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
