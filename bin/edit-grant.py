#!/usr/bin/env python3
"""Ask an owner for time-boxed permission to edit protected paths in the live install.

    edit-grant.py request --paths GLOB [GLOB...] --reason TEXT [--ttl-min N] [--channel ID]
    edit-grant.py list      active grants for $KARAKOS_AGENT, one per line

`request` posts a non-blocking ask (bin/ask.py) with Approve / Deny. Only the relay,
on an owner's Approve press, appends the grant to .karakos/edit-grants.jsonl; the gate
(system/check-protected-paths.py `active_grant`) reads it. An agent cannot write a
grant: that file is itself protected and no grant can ever cover it.

Globs are fnmatch patterns against paths relative to the install root, where `*` also
matches `/`: use `config/*`, not `config/`.

Stdlib only. Exit 2 on a refusal or bad usage.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from fnmatch import fnmatch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import paths  # noqa: E402

ROOT = paths.workspace_path()
ASK_PY = Path(__file__).resolve().parent / "ask.py"
GRANT_REL = ".karakos/edit-grants.jsonl"
DEFAULT_TTL_MIN, MAX_TTL_MIN = 60, 1440
GLOB_RE = re.compile(r"[A-Za-z0-9_.*?/\[\]-]+")


class GrantError(Exception):
    pass


def build_spec(agent, globs, reason, ttl_min, channel):
    listed = ", ".join(globs)
    return {
        "channel": channel,
        "title": f"Edit approval: {agent}",
        "problem": (f"{agent} asks to edit protected paths: {listed}. "
                    f"Reason: {reason}. Valid for {ttl_min} min after approval."),
        "options": [{"label": "Approve"}, {"label": "Deny"}],
        "recommendation": 0,
        "mention_owner": True,
        "kind": "edit-grant",
        "grant": {"agent": agent, "paths": list(globs), "ttl_min": ttl_min},
    }


def cmd_request(args):
    agent = os.environ.get("KARAKOS_AGENT", "")
    if not agent:
        raise GrantError("KARAKOS_AGENT is not set")
    globs = [g.strip() for g in args.paths if g.strip()]
    if not globs:
        raise GrantError("--paths needs at least one glob")
    for g in globs:
        if not GLOB_RE.fullmatch(g):
            raise GrantError(f"{g!r}: a glob may hold only letters, digits and _ . * ? / [ ] -")
        if fnmatch(GRANT_REL, g):
            raise GrantError(f"{g!r} covers {GRANT_REL}, which is never grantable")
    if not args.reason.strip():
        raise GrantError("--reason is required")
    if not (1 <= args.ttl_min <= MAX_TTL_MIN):
        raise GrantError(f"--ttl-min must be 1-{MAX_TTL_MIN}")
    spec = build_spec(agent, globs, args.reason.strip(), args.ttl_min, args.channel)
    with tempfile.TemporaryDirectory(prefix="edit-grant-") as d:
        spec_file = Path(d) / "spec.json"
        spec_file.write_text(json.dumps(spec))
        r = subprocess.run([sys.executable, str(ASK_PY), "post", "--spec", str(spec_file)],
                           capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise GrantError((r.stderr or r.stdout).strip() or "ask.py post failed")
    print(r.stdout.strip())


def active_grants(agent, now=None):
    now = time.time() if now is None else now
    out = []
    try:
        lines = (ROOT / GRANT_REL).read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            g = json.loads(line)
            if g["agent"] == agent and now < float(g["expires_at"]):
                out.append(g)
        except (ValueError, KeyError, TypeError):
            continue
    return out


def cmd_list(_args):
    agent = os.environ.get("KARAKOS_AGENT", "")
    if not agent:
        raise GrantError("KARAKOS_AGENT is not set")
    for g in active_grants(agent):
        print(f"{g.get('ask_id', '?')}  expires {int(float(g['expires_at']))}  "
              f"{' '.join(g.get('paths') or [])}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("request")
    p.add_argument("--paths", nargs="+", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--ttl-min", type=int, default=DEFAULT_TTL_MIN)
    p.add_argument("--channel", default="general")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    try:
        {"request": cmd_request, "list": cmd_list}[a.cmd](a)
    except GrantError as e:
        print(f"edit-grant: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
