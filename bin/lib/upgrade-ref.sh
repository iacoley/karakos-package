# Helpers for bin/native-upgrade.sh, kept here so tests can source them.

# Put the directory holding `claude` on PATH. A detached unit or a bare shell may not
# carry it, and lib/native_units.py refuses to write units without it.
ensure_claude_on_path() {
    command -v claude >/dev/null 2>&1 && return 0
    local d
    for d in "$HOME/.local/bin" "$HOME/.npm-global/bin" /usr/local/bin /opt/homebrew/bin; do
        if [ -x "$d/claude" ]; then
            PATH="$d:$PATH"
            export PATH
            return 0
        fi
    done
    return 0
}

# Check out REF. A branch that exists on origin is fast-forwarded to origin/REF, so
# KARAKOS_REF=develop upgrades instead of landing on a stale local branch. A tag or a
# sha is checked out as given. Needs a prior `git fetch`.
checkout_ref() {
    local ref="$1"
    git checkout -q "$ref"
    if git show-ref -q --verify "refs/remotes/origin/$ref"; then
        git merge -q --ff-only "origin/$ref"
    fi
}
