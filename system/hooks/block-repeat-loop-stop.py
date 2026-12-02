#!/usr/bin/env python3
"""PreToolUse hook — stop a runaway loop of ScheduleWakeup {"stop": true} calls.

Seen in production: an agent made ~300 identical ScheduleWakeup stop calls in a
row. Each returned "Loop stopped ... end the turn", the harness then injected
"[Your previous response had no visible output. Please continue ...]" and the
agent called the tool again.

Rule: a ScheduleWakeup call with input.stop true is denied when a
ScheduleWakeup stop call already sits in the transcript since the last GENUINE
user prompt. Genuine prompts skip isMeta entries, tool_result-only user
messages, the harness no-output nudge and "Stop hook feedback:" messages, so
the nudge never starts a new turn. If the transcript tail window cut off the
turn start (no genuine prompt inside the window and the file is larger than the
window), the call is denied too: fail toward stopping.

Fails open on anything malformed (bad stdin, non-dict payload, unreadable or
missing transcript). Denies are logged to
$WORKSPACE_ROOT/logs/blocked-repeat-loop-stop.jsonl when WORKSPACE_ROOT is set.
Tests: tests/test_block_repeat_loop_stop.py.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

LOG_NAME = "blocked-repeat-loop-stop.jsonl"

TOOL = "ScheduleWakeup"
_TAIL_BYTES = 2 * 1024 * 1024
_SKIP_PREFIXES = ("[Your previous response had no visible output", "Stop hook feedback:")

REASON = (
    "loop already stopped: ScheduleWakeup stop was already called this turn and succeeded. "
    "Do not call it again. End the turn now with no tool call (an empty or one-line reply); "
    "the 'no visible output' nudge is expected and means stop, not retry."
)


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text") or "") for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def _is_genuine_prompt(entry: dict) -> bool:
    """A real user prompt: not meta, not tool_result-only, not a harness nudge."""
    if entry.get("type") != "user" or entry.get("isMeta"):
        return False
    msg = entry.get("message")
    text = _text_of(msg.get("content") if isinstance(msg, dict) else None).strip()
    return bool(text) and not text.startswith(_SKIP_PREFIXES)


def _read_tail(tp: Path) -> tuple[list[str], bool]:
    """Return (lines of the last ~2MB, whether the window cut the file short)."""
    with open(tp, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        truncated = size > _TAIL_BYTES
        f.seek(max(0, size - _TAIL_BYTES))
        data = f.read()
    return data.decode("utf-8", "replace").splitlines(), truncated


REASON_CUT = (
    "loop guard: the transcript window no longer shows where this turn started, so a "
    "ScheduleWakeup stop is refused to be safe. If you already stopped the loop, do not call "
    "it again; end the turn now with no tool call (an empty or one-line reply)."
)


def _stop_calls_this_turn(lines: list[str], exclude_id: str | None) -> tuple[set, bool]:
    """Return (ids of ScheduleWakeup stop calls since the last genuine prompt, whether
    a genuine prompt was seen in the window)."""
    stop_ids: set = set()
    seen_prompt = False
    for idx, raw in enumerate(lines):
        try:
            e = json.loads(raw)
        except Exception:
            continue  # partial first line or junk
        if not isinstance(e, dict):
            continue
        if _is_genuine_prompt(e):
            stop_ids = set()
            seen_prompt = True
            continue
        msg = e.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if e.get("type") != "assistant" or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if block.get("name") != TOOL:
                continue
            tin = block.get("input")
            if not isinstance(tin, dict) or tin.get("stop") is not True:
                continue
            tid = block.get("id") or f"anon-{idx}"
            if exclude_id and tid == exclude_id:
                continue  # the call being judged, if the transcript already has it
            stop_ids.add(tid)
    return stop_ids, seen_prompt


def check(payload) -> str | None:
    """Return the deny reason, or None to allow."""
    if not isinstance(payload, dict) or payload.get("tool_name") != TOOL:
        return None
    tin = payload.get("tool_input")
    if not isinstance(tin, dict) or tin.get("stop") is not True:
        return None
    tp = payload.get("transcript_path")
    if not isinstance(tp, str) or not tp:
        return None
    path = Path(tp)
    if not path.is_file():
        return None
    exclude_id = payload.get("tool_use_id")
    if not isinstance(exclude_id, str):
        exclude_id = None
    lines, truncated = _read_tail(path)
    stop_ids, seen_prompt = _stop_calls_this_turn(lines, exclude_id)
    if stop_ids:
        return REASON
    if truncated and not seen_prompt:
        return REASON_CUT  # the window cut off the turn start: fail toward stopping
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        reason = check(payload)
    except Exception as e:  # noqa: BLE001 - never wedge a tool call on a hook bug
        print(f"block_repeat_loop_stop: failing open ({type(e).__name__}: {e})", file=sys.stderr)
        return 0
    if reason:
        try:
            root = os.environ.get("WORKSPACE_ROOT")
            if root:
                log = Path(root) / "logs" / LOG_NAME
                log.parent.mkdir(parents=True, exist_ok=True)
                with open(log, "a") as f:
                    f.write(json.dumps({
                        "ts": time.time(), "tool": TOOL,
                        "snippet": json.dumps(payload.get("tool_input"))[:300],
                        "agent_id": payload.get("agent_id"),
                        "session_id": payload.get("session_id"),
                    }) + "\n")
        except Exception:
            pass
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
