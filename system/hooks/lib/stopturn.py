"""stopturn.py — shared plumbing for the reply-checking Stop hooks.

A reply-checking Stop hook reads the final reply of the turn that just ended,
looks for one class of mistake in its prose, and blocks the stop at most once
per turn with a reason naming the fix. Everything except the detection is the
same for every such hook, and lives here:

- prose_only(text): blank code fences, inline code, URLs, Discord mentions and
  HTML entities (same length, so offsets survive) and drop markdown asterisks.
- read_turn(path): (final reply, last user text, turn key) from a Claude Code
  JSONL transcript. The final reply is the assistant text after the last tool
  result or Stop hook feedback of the turn; the turn key identifies the last
  real user message.
- turn_start(path): the timestamp of the last real user message, or None.
- claim_block(name, session_id, turn_key): True the first time a hook asks to
  block a given turn, False after, so a hook never blocks the same turn twice.
  Markers live in $WORKSPACE_ROOT/state/<name>/ (or $STOP_HOOK_STATE_DIR/<name>).

Every function fails toward "do not block": an unreadable transcript gives an
empty reply, and a marker that cannot be written makes claim_block False.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

_FENCE = re.compile(r"(```|~~~).*?(?:\1|\Z)", re.S)
_INLINE = re.compile(r"`[^`\n]*`")
_URL = re.compile(r"<?https?://[^\s>)\]]+>?|\bwww\.\S+")
_DISCORD = re.compile(r"<(?:[@#&!:]|a:)[^>\n]*>")
_ENTITY = re.compile(r"&#?\w+;")
WORD = re.compile(r"[\w'’]+")


def prose_only(text: str) -> str:
    t = text or ""
    for rx in (_FENCE, _INLINE, _URL, _DISCORD, _ENTITY):
        t = rx.sub(lambda m: " " * len(m.group(0)), t)
    return t.replace("*", " ")


def quoted_line(text: str, start: int) -> bool:
    """True when the offset sits on a markdown '>' quote line."""
    line_start = text.rfind("\n", 0, start) + 1
    return text[line_start:start].lstrip().startswith(">")


def _content(ev: dict):
    msg = ev.get("message")
    return msg.get("content") if isinstance(msg, dict) else ev.get("content")


def _texts(content) -> list[str]:
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [b.get("text", "") for b in content
                if isinstance(b, dict) and b.get("type") == "text"]
    return []


def _has_tool_result(content) -> bool:
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


def is_real_user(ev: dict) -> bool:
    """A user message a person (or a poke) typed, not a tool result or harness record."""
    if ev.get("type") != "user":
        return False
    if ev.get("isMeta") is True or ev.get("isCompactSummary") is True:
        return False
    texts = _texts(_content(ev))
    if not texts:
        return False
    # The record a blocking Stop hook writes is the harness, not a new turn.
    return not _is_stop_feedback(texts)


def _is_stop_feedback(texts: list[str]) -> bool:
    return "\n".join(texts).lstrip().startswith("Stop hook feedback")


def read_events(path: Path, tail_bytes: int = 2_000_000) -> list[dict]:
    """Parsed JSONL events from the tail of the transcript, widened until the
    tail holds a real user message or the whole file."""
    size = path.stat().st_size
    n = tail_bytes
    while True:
        with path.open("rb") as f:
            if n < size:
                f.seek(size - n)
            raw = f.read()
        text = raw.decode("utf-8", errors="replace")
        if n < size:
            text = text.split("\n", 1)[1] if "\n" in text else ""
        events = []
        for line in text.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict):
                events.append(ev)
        if n >= size or any(is_real_user(e) for e in events):
            return events
        n *= 4


def read_turn(transcript_path) -> tuple[str, str, str]:
    """(final reply, last user text, turn key). Empty strings when unreadable."""
    try:
        path = Path(transcript_path)
        if not str(transcript_path) or not path.is_file():
            return "", "", ""
        events = read_events(path)
    except OSError:
        return "", "", ""
    start = -1
    for i, ev in enumerate(events):
        if is_real_user(ev):
            start = i
    user_ev = events[start] if start >= 0 else {}
    user_text = "\n".join(_texts(_content(user_ev))) if user_ev else ""
    reply: list[str] = []
    for ev in events[start + 1:]:
        role = ev.get("type") or (ev.get("message") or {}).get("role")
        content = _content(ev)
        if role == "user" and (_has_tool_result(content) or _is_stop_feedback(_texts(content))):
            # After a tool result, or a Stop hook's feedback, the reply starts again.
            reply = []
        elif role == "assistant":
            reply.extend(t for t in _texts(content) if t.strip())
    key = str(user_ev.get("uuid") or user_ev.get("timestamp") or "")
    if not key:
        blob = json.dumps(_content(user_ev), sort_keys=True)
        key = "h:" + hashlib.sha1(blob.encode("utf-8", "replace")).hexdigest()
    return "\n\n".join(reply), user_text, key


def turn_start(transcript_path) -> datetime | None:
    """When the last real user message was sent (aware datetime), or None."""
    try:
        path = Path(transcript_path)
        if not str(transcript_path) or not path.is_file():
            return None
        events = read_events(path)
    except OSError:
        return None
    ts = None
    for ev in events:
        if is_real_user(ev):
            ts = ev.get("timestamp")
    if not ts:
        return None
    try:
        t0 = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t0 if t0.tzinfo else t0.replace(tzinfo=timezone.utc)


def _state_root() -> Path:
    override = os.environ.get("STOP_HOOK_STATE_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("WORKSPACE_ROOT") or ".") / "state"


def claim_block(name: str, session_id: str, turn_key: str) -> bool:
    """Record that hook `name` blocks this turn. False if it already did, or on error."""
    try:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id or "nosession")[:80]
        marker = _state_root() / name / f"{safe}.json"
        try:
            if json.loads(marker.read_text()).get("turn_key") == turn_key:
                return False
        except (OSError, ValueError, AttributeError):
            pass
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"turn_key": turn_key}))
        return True
    except Exception:
        return False


def block(reason: str) -> str:
    """The Stop-hook stdout that keeps the turn going with `reason` as feedback."""
    return json.dumps({"decision": "block", "reason": reason})
