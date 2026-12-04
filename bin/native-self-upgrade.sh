#!/usr/bin/env bash
# native-self-upgrade.sh — schedule a native-install upgrade that outlives the agent's session.
#
# Native installs only (no Docker). An agent cannot restart the agent server it runs
# under and still see the result, so this script hands the upgrade to a transient
# systemd user unit that starts 20 s later, outside the agent's session. The unit
# runs bin/native-upgrade.sh, polls the agent server health endpoint, and rolls back
# to the previous commit on failure. A failure leaves a note in the agent's inbox.
#
# This is NOT bin/self-upgrade.sh, which is the container-side Docker upgrade
# request. Do not merge the two.
#
# Usage:
#   bin/native-self-upgrade.sh <ref>                      # schedule; returns at once
#   bin/native-self-upgrade.sh --run <ref> <prev_sha>     # internal, run by the timer
#
# Log: $WORKSPACE_ROOT/logs/self-upgrade.log (appended).
#
# Test hooks (default to the real behaviour):
#   SELF_UPGRADE_UPGRADE_CMD   default "bash bin/native-upgrade.sh"; run with KARAKOS_REF set
#   SELF_UPGRADE_HEALTH_CMD    default curl of the agent server /health endpoint
#   SELF_UPGRADE_HEALTH_TIMEOUT   seconds, default 120
#   SELF_UPGRADE_HEALTH_INTERVAL  seconds between polls, default 5

set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/lib/paths.sh"
cd "$WORKSPACE_ROOT"

LOG="$WORKSPACE_ROOT/logs/self-upgrade.log"
AGENT_ID="${KARAKOS_AGENT:-main}"
UPGRADE_CMD="${SELF_UPGRADE_UPGRADE_CMD:-bash bin/native-upgrade.sh}"
HEALTH_CMD="${SELF_UPGRADE_HEALTH_CMD:-curl -fsS http://127.0.0.1:${AGENT_SERVER_PORT:-18791}/health}"
HEALTH_TIMEOUT="${SELF_UPGRADE_HEALTH_TIMEOUT:-120}"
HEALTH_INTERVAL="${SELF_UPGRADE_HEALTH_INTERVAL:-5}"

log() {
    mkdir -p "$(dirname "$LOG")"
    printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" | tee -a "$LOG"
}

# Run the upgrade (or rollback) command for one ref. Its output goes to the log.
run_upgrade() {
    local ref="$1"
    mkdir -p "$(dirname "$LOG")"
    KARAKOS_REF="$ref" bash -c "$UPGRADE_CMD" >>"$LOG" 2>&1
}

# Poll the health command every HEALTH_INTERVAL s until it succeeds or HEALTH_TIMEOUT s pass.
health_ok() {
    local start now
    start=$(date +%s)
    while :; do
        if bash -c "$HEALTH_CMD" >/dev/null 2>&1; then
            return 0
        fi
        now=$(date +%s)
        if (( now - start >= HEALTH_TIMEOUT )); then
            return 1
        fi
        log "health: not ready, retrying in ${HEALTH_INTERVAL}s"
        sleep "$HEALTH_INTERVAL"
    done
}

# Roll back to prev, leave a note in the agent's inbox, exit 1. Never returns.
rollback() {
    local ref="$1" prev="$2" rc=0 result note_dir note
    log "rollback: upgrading back to $prev"
    run_upgrade "$prev" || rc=$?
    if (( rc == 0 )); then
        result="ok"
    else
        result="failed (exit $rc)"
    fi
    log "rollback to $prev: $result"

    note_dir="$WORKSPACE_ROOT/agents/$AGENT_ID/inbox"
    mkdir -p "$note_dir"
    note="$note_dir/self-upgrade-failed-$(date +%Y%m%d-%H%M%S).md"
    {
        echo "# Self-upgrade to $ref failed"
        echo
        echo "- Target ref: $ref"
        echo "- Previous sha: $prev"
        echo "- Rollback: $result"
        echo
        echo "Last 40 lines of logs/self-upgrade.log:"
        echo
        echo '```'
        tail -n 40 "$LOG"
        echo '```'
    } > "$note"
    log "wrote inbox note $note"
    exit 1
}

run_mode() {
    local ref="${1:-}" prev="${2:-}" rc=0
    if [[ -z "$ref" || -z "$prev" ]]; then
        echo "native-self-upgrade: --run needs <ref> <prev_sha>" >&2
        exit 2
    fi
    log "run: upgrade to $ref (rollback target $prev)"

    run_upgrade "$ref" || rc=$?
    if (( rc != 0 )); then
        log "upgrade command exited $rc"
        rollback "$ref" "$prev"
    fi
    log "upgrade command ok; health: polling for up to ${HEALTH_TIMEOUT}s"

    if health_ok; then
        log "upgrade to $ref healthy"
        exit 0
    fi
    log "health: not healthy after ${HEALTH_TIMEOUT}s"
    rollback "$ref" "$prev"
}

schedule_mode() {
    local ref="${1:-}" prev unit
    if [[ -z "$ref" ]]; then
        echo "native-self-upgrade: refusing an empty ref (usage: native-self-upgrade.sh <ref>)" >&2
        exit 2
    fi
    prev=$(git rev-parse HEAD)
    unit="karakos-self-upgrade-$(date +%s)"
    systemd-run --user --on-active=20s --unit="$unit" \
        --setenv=KARAKOS_HOME="$WORKSPACE_ROOT" \
        --setenv=PATH="$PATH" \
        --setenv=KARAKOS_AGENT="${KARAKOS_AGENT:-}" \
        --setenv=AGENT_SERVER_PORT="${AGENT_SERVER_PORT:-}" \
        /bin/bash "$WORKSPACE_ROOT/bin/native-self-upgrade.sh" --run "$ref" "$prev"
    echo "scheduled $unit: upgrade to $ref, rollback target $prev"
}

if [[ "${1:-}" == "--run" ]]; then
    shift
    run_mode "$@"
else
    schedule_mode "$@"
fi
