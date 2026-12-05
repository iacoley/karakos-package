"""bin/native-upgrade.sh: a branch ref is fast-forwarded to origin; claude is found on PATH."""
import os
import subprocess
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "bin" / "lib" / "upgrade-ref.sh"


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def commit(cwd, name):
    (Path(cwd) / name).write_text(name)
    git(cwd, "add", "-A")
    git(cwd, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", name)


def sh(cwd, script, env=None):
    return subprocess.run(["bash", "-c", f"source {LIB}; {script}"], cwd=cwd,
                          capture_output=True, text=True, env=env)


def _clone_pair(tmp_path):
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-q", "-b", "develop")
    commit(up, "a")
    local = tmp_path / "local"
    git(tmp_path, "clone", "-q", str(up), str(local))
    return up, local


def test_branch_ref_fast_forwards_to_origin(tmp_path):
    up, local = _clone_pair(tmp_path)
    commit(up, "b")
    git(local, "fetch", "-q", "origin")
    assert git(local, "rev-parse", "HEAD") != git(up, "rev-parse", "HEAD")
    r = sh(local, "checkout_ref develop")
    assert r.returncode == 0, r.stderr
    assert git(local, "rev-parse", "HEAD") == git(up, "rev-parse", "HEAD")


def test_branch_only_on_origin_is_checked_out(tmp_path):
    up, local = _clone_pair(tmp_path)
    git(up, "checkout", "-q", "-b", "feature")
    commit(up, "f")
    git(local, "fetch", "-q", "origin")
    assert sh(local, "checkout_ref feature").returncode == 0
    assert git(local, "rev-parse", "HEAD") == git(up, "rev-parse", "HEAD")


def test_tag_and_sha_are_checked_out_as_given(tmp_path):
    up, local = _clone_pair(tmp_path)
    first = git(local, "rev-parse", "HEAD")
    git(up, "tag", "v9.9.9")
    commit(up, "b")
    git(local, "fetch", "-q", "--tags", "origin")
    assert sh(local, "checkout_ref v9.9.9").returncode == 0
    assert git(local, "rev-parse", "HEAD") == first
    commit(up, "c")
    git(local, "fetch", "-q", "origin")
    assert sh(local, f"checkout_ref {git(up, 'rev-parse', 'HEAD')}").returncode == 0
    assert git(local, "rev-parse", "HEAD") == git(up, "rev-parse", "HEAD")


def test_diverged_local_branch_is_not_clobbered(tmp_path):
    up, local = _clone_pair(tmp_path)
    commit(local, "mine")
    commit(up, "theirs")
    git(local, "fetch", "-q", "origin")
    mine = git(local, "rev-parse", "HEAD")
    assert sh(local, "checkout_ref develop").returncode != 0
    assert git(local, "rev-parse", "HEAD") == mine


def test_claude_dir_is_added_to_path_when_missing(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    exe = home / ".local" / "bin" / "claude"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    r = sh(tmp_path, 'ensure_claude_on_path; command -v claude', env=env)
    assert r.returncode == 0 and r.stdout.strip() == str(exe)


def test_claude_already_on_path_is_left_alone(tmp_path):
    d = tmp_path / "bin"
    d.mkdir()
    exe = d / "claude"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    env = {"HOME": str(tmp_path / "nohome"), "PATH": f"{d}:/usr/bin:/bin"}
    r = sh(tmp_path, 'ensure_claude_on_path; echo "$PATH"', env=env)
    assert r.stdout.strip() == env["PATH"]
