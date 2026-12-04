"""bin/native-self-upgrade.sh: the scheduled native upgrade and its rollback.

Run mode is exercised directly with stub upgrade and health commands. The
systemd-run path is never called: only the empty-ref refusal is tested there.
"""
import os
import subprocess

import pytest

from conftest import PACKAGE_ROOT

SCRIPT = PACKAGE_ROOT / "bin" / "native-self-upgrade.sh"
AGENT = "helper"


def _git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True, env=env).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """A git repo with two commits, used as KARAKOS_HOME."""
    _git(tmp_path, "init", "-q")
    (tmp_path / "f.txt").write_text("one\n")
    _git(tmp_path, "add", "f.txt")
    _git(tmp_path, "commit", "-q", "-m", "first")
    prev = _git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "f.txt").write_text("two\n")
    _git(tmp_path, "commit", "-q", "-am", "second")
    return tmp_path, prev


def run_mode(home, ref, prev, upgrade_cmd, health_cmd, timeout="2", interval="1"):
    calls = home / "calls.txt"
    env = {k: v for k, v in os.environ.items() if not k.startswith("SELF_UPGRADE_")}
    env.update(KARAKOS_HOME=str(home), KARAKOS_AGENT=AGENT,
               SELF_UPGRADE_UPGRADE_CMD=upgrade_cmd.format(calls=calls),
               SELF_UPGRADE_HEALTH_CMD=health_cmd,
               SELF_UPGRADE_HEALTH_TIMEOUT=timeout,
               SELF_UPGRADE_HEALTH_INTERVAL=interval)
    res = subprocess.run(["bash", str(SCRIPT), "--run", ref, prev], capture_output=True,
                         text=True, timeout=60, env=env, cwd=home)
    recorded = calls.read_text().split() if calls.exists() else []
    return res, recorded


def log_text(home):
    return (home / "logs" / "self-upgrade.log").read_text()


def notes(home):
    inbox = home / "agents" / AGENT / "inbox"
    return sorted(inbox.glob("self-upgrade-failed-*.md")) if inbox.exists() else []


def test_upgrade_and_health_ok_is_healthy_with_no_note(repo):
    home, prev = repo
    res, calls = run_mode(home, "develop", prev,
                          upgrade_cmd='echo "$KARAKOS_REF" >> {calls}', health_cmd="true")
    assert res.returncode == 0, res.stderr
    assert calls == ["develop"]
    assert "upgrade to develop healthy" in log_text(home)
    assert notes(home) == []


def test_health_never_ok_rolls_back_and_leaves_note(repo):
    home, prev = repo
    res, calls = run_mode(home, "develop", prev,
                          upgrade_cmd='echo "$KARAKOS_REF" >> {calls}', health_cmd="false")
    assert res.returncode == 1
    assert calls == ["develop", prev]
    assert "not healthy" in log_text(home)
    (note,) = notes(home)
    body = note.read_text()
    assert "develop" in body and prev in body
    assert "run: upgrade to develop" in body  # the log tail is in the note


def test_upgrade_failure_rolls_back_and_leaves_note(repo):
    home, prev = repo
    res, calls = run_mode(home, "develop", prev,
                          upgrade_cmd='echo "$KARAKOS_REF" >> {calls}; exit 1', health_cmd="true")
    assert res.returncode == 1
    assert calls == ["develop", prev]
    assert "upgrade command exited 1" in log_text(home)
    assert len(notes(home)) == 1


def test_empty_ref_refused_in_schedule_mode(repo):
    home, _ = repo
    env = dict(os.environ, KARAKOS_HOME=str(home))
    res = subprocess.run(["bash", str(SCRIPT), ""], capture_output=True, text=True,
                         timeout=60, env=env, cwd=home)
    assert res.returncode == 2
    assert "empty ref" in res.stderr
