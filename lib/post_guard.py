"""What never reaches a Discord channel (stdlib).

Two kinds of text are never posted: text with nothing visible in it, and the
convention reply PASS ("I have nothing to say here"). Every post path asks
this module, so interstitial turn events, final replies and incidental posts
agree on what counts.

`redact_secrets` masks credentials before a post: the token in a
credential-bearing URL (a single-use enrollment or reset link that anyone in
the channel could redeem), a labelled password/PIN line's value, known token
shapes (lib/redact.py's shape patterns), and the secret values registered with
redact.register_literals. The matched value is never returned or logged, only
the kinds of hit. It fails open: an internal error returns the text unchanged.
"""
from __future__ import annotations

import re

try:
    import redact as _redact
except Exception:  # noqa: BLE001 - the guard must never cost a post
    _redact = None

# Zero width space/joiners/marks U+200B..U+200F, word joiner, BOM, soft hyphen.
_INVISIBLE = {chr(c) for c in range(0x200B, 0x2010)} | {"⁠", "﻿", "­"}
_WRAP = set("*_`\"'.!“”‘’")


def _visible(text) -> str:
    if not isinstance(text, str):
        return ""
    return "".join(ch for ch in text if ch not in _INVISIBLE).strip()


def has_visible(text) -> bool:
    """True when anything is left after removing invisible chars and whitespace."""
    return bool(_visible(text))


def is_pass(text) -> bool:
    """The whole message is PASS (case-insensitive), ignoring whitespace and
    surrounding markdown/quote/punctuation. `PASS/WARN/FAIL: ok` is not a PASS."""
    s = _visible(text)
    while s and (s[0] in _WRAP or s[0].isspace()):
        s = s[1:]
    while s and (s[-1] in _WRAP or s[-1].isspace()):
        s = s[:-1]
    return s.lower() == "pass"


def post_decision(text):
    """(should_post, reason); reason is "" when posting, else `empty` or `pass`."""
    if not has_visible(text):
        return False, "empty"
    if is_pass(text):
        return False, "pass"
    return True, ""


# --- credential masking -------------------------------------------------------

MASK = "[redacted]"

_URL = re.compile(r"https?://[^\s<>\"'`)\]]+", re.IGNORECASE)
_TOKEN_CHARS = re.compile(r"[A-Za-z0-9_\-.~%]{16,}")
# Query parameters whose 16+ character value is a credential.
_PARAMS = frozenset({
    "t", "token", "key", "secret", "code", "sig", "auth",
    "access_token", "api_key", "apikey", "password",
})
# A path segment that announces the next segment is a one-time token.
_PATH_KEYWORDS = frozenset({"enroll", "invite", "reset", "magic", "claim"})

# A labelled credential on its own line ("- **Password:** <value>"). The value
# must mix letters and digits and must not look like a path, version or
# placeholder; free prose ("the password for the router") is not matched.
_LABEL = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?[*_]*(?:password|passcode|passphrase|pin|pw)[*_]*[ \t]*:[*_]*[ \t]*"
    r"[`*_\"']*(?P<val>[^\s`*_\"']{6,})",
    re.IGNORECASE | re.MULTILINE,
)

# lib/redact.py's keyword rule ("token: x", "password x") is for logs; on a
# post it would mask ordinary prose, so the shape rules only.
_PROSE_UNSAFE = {"legacy-keyword-value"}
# Fine-grained GitHub tokens have no other shape rule.
_EXTRA_SHAPES = [("github-fine-grained", re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"))]


def _mask_url(url: str):
    """(url with its credential tokens masked, changed)."""
    base, hash_, frag = url.partition("#")
    head, q, query = base.partition("?")
    scheme, sep, path = head.partition("://")
    changed = False
    segs = path.split("/")
    for i, seg in enumerate(segs[:-1]):
        if seg.lower() in _PATH_KEYWORDS and _TOKEN_CHARS.fullmatch(segs[i + 1]):
            segs[i + 1] = MASK
            changed = True
    parts = query.split("&") if q else []
    for i, part in enumerate(parts):
        name, eq, value = part.partition("=")
        if eq and name.lower() in _PARAMS and _TOKEN_CHARS.fullmatch(value):
            parts[i] = f"{name}={MASK}"
            changed = True
    if not changed:
        return url, False
    out = scheme + sep + "/".join(segs) + (q + "&".join(parts) if q else "") + hash_ + frag
    return out, True


def has_secret_url(text) -> bool:
    """True when the text carries a credential-bearing URL."""
    if not isinstance(text, str):
        return False
    return any(_mask_url(m.group(0))[1] for m in _URL.finditer(text))


def _labelled_ok(val: str) -> bool:
    if any(c in val for c in "./~<>[]{}$"):
        return False
    return bool(re.search(r"[A-Za-z]", val) and re.search(r"\d", val))


def _shape_rules():
    rules = []
    if _redact is not None:
        compiled = getattr(_redact, "_COMPILED", None)
        if compiled is None:
            compiled = [(n, re.compile(t)) for n, t in getattr(_redact, "PATTERNS", [])]
        rules = [(n, rx) for n, rx in compiled if n not in _PROSE_UNSAFE]
    return rules + _EXTRA_SHAPES


def redact_secrets(text):
    """(text with credentials masked, sorted list of hit kinds). The kinds are
    `credential-url`, `labelled-credential`, `token-shape` and `stored-secret`;
    never the value. Non-str input and internal errors return (text, [])."""
    if not isinstance(text, str) or not text:
        return text, []
    try:
        hits = set()
        out = text
        literals = list(getattr(_redact, "_literals", []) or []) if _redact is not None else []
        for lit in literals:
            if lit and lit in out:
                out = out.replace(lit, MASK)
                hits.add("stored-secret")

        def url_sub(m):
            masked, changed = _mask_url(m.group(0))
            if changed:
                hits.add("credential-url")
            return masked
        out = _URL.sub(url_sub, out)

        def label_sub(m):
            val = m.group("val")
            if val == MASK or not _labelled_ok(val):
                return m.group(0)
            hits.add("labelled-credential")
            start = m.start("val") - m.start(0)
            return m.group(0)[:start] + MASK
        out = _LABEL.sub(label_sub, out)

        for _name, rx in _shape_rules():
            out, n = rx.subn(MASK, out)
            if n:
                hits.add("token-shape")
        return out, sorted(hits)
    except Exception:  # noqa: BLE001 - fail open, never cost the post
        return text, []


def redact_secrets_value(obj):
    """redact_secrets over every str leaf of dicts and lists (embeds); keys are
    untouched. Returns (obj, sorted hit kinds)."""
    hits = set()

    def walk(v):
        if isinstance(v, str):
            out, h = redact_secrets(v)
            hits.update(h)
            return out
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v
    try:
        return walk(obj), sorted(hits)
    except Exception:  # noqa: BLE001
        return obj, []
