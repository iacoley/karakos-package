"""Filter config/agent-ids.conf down to the non-secret names an agent may set.

systemd cannot filter an EnvironmentFile, so the native units run this before
start and load its output (config/agent-ids.filtered) instead of the raw file.
A name must match ALLOW and must not contain a DENY word; the value must be
plain (letters, digits and a few separators) and must not look like a token.
Anything else is dropped and reported on stderr; nothing is ever echoed.

    python3 lib/env_ids.py --src config/agent-ids.conf --out config/agent-ids.filtered [--env config/.env]

With --env, a name that is also set in that file is reported on stderr (the name only,
never a value): the env file loads later and wins, so the id would silently not apply.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import sys
from pathlib import Path

ALLOW = [re.compile(p) for p in (
    r"DISCORD_ROLE_ID_[A-Z0-9_]+", r"[A-Z0-9_]+_GUILD_ID", r"LOG_LEVEL", r"HEARTBEAT_[A-Z0-9_]+")]
DENY = ("TOKEN", "KEY", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL")
VALUE = re.compile(r"[A-Za-z0-9_.:,-]{0,200}")
_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def _token_patterns():
    p = Path(__file__).resolve().parent.parent / "system" / "check-secrets.py"
    try:
        spec = importlib.util.spec_from_file_location("check_secrets", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return [rx for _, rx in mod.COMPILED]
    except Exception:
        return []


def check(name: str, value: str, patterns=()) -> str | None:
    """Return why a pair is refused, or None when it may load."""
    up = name.upper()
    if any(w in up for w in DENY):
        return "name looks secret"
    if not any(rx.fullmatch(name) for rx in ALLOW):
        return "name not allowed"
    if not VALUE.fullmatch(value):
        return "value not plain"
    if any(rx.search(value) for rx in patterns):
        return "value looks like a token"
    return None


def filter_text(text: str, patterns=()) -> tuple[list[str], list[tuple[int, str, str]]]:
    kept, dropped = [], []
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        m = _LINE.fullmatch(raw)
        if not m:
            dropped.append((n, "?", "not NAME=value"))
            continue
        name, value = m.group(1), m.group(2)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        why = check(name, value, patterns)
        if why:
            dropped.append((n, name if why != "not NAME=value" else "?", why))
        else:
            kept.append(f"{name}={value}")
    return kept, dropped


def env_names(text: str) -> set[str]:
    """The variable names an env file sets. Values are never kept."""
    return {m.group(1) for raw in text.splitlines()
            if raw.strip() and not raw.lstrip().startswith("#") and (m := _LINE.fullmatch(raw))}


def clashes(kept: list[str], names: set[str]) -> list[str]:
    return [k.split("=", 1)[0] for k in kept if k.split("=", 1)[0] in names]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--env", help="env file loaded after the ids; warn about names it also sets")
    a = ap.parse_args(argv)
    src, out = Path(a.src), Path(a.out)
    if not src.exists():
        out.unlink(missing_ok=True)
        return 0
    kept, dropped = filter_text(src.read_text(), _token_patterns())
    for n, name, why in dropped:
        print(f"env_ids: line {n} ({name}) ignored: {why}", file=sys.stderr)
    if a.env and Path(a.env).exists():
        for name in clashes(kept, env_names(Path(a.env).read_text())):
            print(f"env_ids: {name} is also set in {Path(a.env).name}, which loads later and wins; "
                  f"the value in agent-ids.conf is ignored", file=sys.stderr)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text("".join(k + "\n" for k in kept))
    os.chmod(tmp, 0o600)
    os.replace(tmp, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
