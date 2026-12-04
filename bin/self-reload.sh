#!/usr/bin/env bash
# self-reload.sh — reload an agent's config 15 s from now, after the calling turn ends.
#
# An agent that edits its own config cannot reload itself mid-turn and still finish the
# turn. This hands the reload to a transient systemd user unit that POSTs the agent
# server's /agents/<agent>/reload endpoint once the turn is over. Native installs only.
#
# The token reaches the unit through `--setenv=AGENT_SERVER_TOKEN` (no value: systemd-run
# copies it from this process's environment), so it is on no command line.
#
# Usage:
#   bin/self-reload.sh [agent]     # default $KARAKOS_AGENT; prints the unit name
#
# Exit 2 when the agent or AGENT_SERVER_TOKEN is missing.

set -euo pipefail

AGENT="${1:-${KARAKOS_AGENT:-}}"
if [[ -z "$AGENT" ]]; then
    echo "self-reload: no agent (pass one or set KARAKOS_AGENT)" >&2
    exit 2
fi
if [[ -z "${AGENT_SERVER_TOKEN:-}" ]]; then
    echo "self-reload: AGENT_SERVER_TOKEN is not set" >&2
    exit 2
fi
if [[ ! "$AGENT" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "self-reload: bad agent name" >&2
    exit 2
fi

export AGENT_SERVER_TOKEN
unit="karakos-self-reload-$(date +%s)"
systemd-run --user --on-active=15s --unit="$unit" \
    --setenv=AGENT_SERVER_TOKEN \
    --setenv=AGENT_SERVER_PORT="${AGENT_SERVER_PORT:-18791}" \
    /bin/bash -c "curl -fsS -X POST -H \"Authorization: Bearer \$AGENT_SERVER_TOKEN\" http://127.0.0.1:\${AGENT_SERVER_PORT:-18791}/agents/$AGENT/reload" \
    >/dev/null
echo "$unit"
