"""Tests for the Bash PreToolUse rails and the shared command segmenter."""
import json
import os
import subprocess
import sys

import pytest

from conftest import PACKAGE_ROOT, import_script

HOOKS = PACKAGE_ROOT / "system" / "hooks"
sys.path.insert(0, str(HOOKS / "lib"))
import bashcmd  # noqa: E402

rails = import_script("bash-safety-rails", HOOKS / "bash-safety-rails.py")
ssh = import_script("block-bare-ssh", HOOKS / "block-bare-ssh.py")
heavy = import_script("block-heavy-build", HOOKS / "block-heavy-build.py")


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "home" / "ws"
    (root / "build").mkdir(parents=True)
    (root / ".git").mkdir()
    return root


@pytest.fixture
def env(ws, tmp_path):
    return {"WORKSPACE_ROOT": str(ws), "HOME": str(tmp_path / "home")}


def ev(cmd, env, cwd):
    return rails.evaluate(cmd, env, str(cwd))


# ---- segmenter ---------------------------------------------------------

def test_segmenter_strips_wrappers_and_recurses():
    flat = [[str(w) for w in a] for a in bashcmd.commands(
        "sudo -u bob env A=1 timeout 5 nice -n 3 pkill -f foo")]
    assert flat == [["pkill", "-f", "foo"]]
    names = [str(a[0]) for a in bashcmd.commands("bash -c 'ls; rm -rf x' && echo $(pwd)")]
    assert "rm" in names and "pwd" in names


def test_segmenter_ignores_heredoc_and_quotes():
    cmd = "cat <<'EOF'\npkill -f x\nEOF\necho 'pkill -f y' \"pkill -f z\""
    names = [str(a[0]) for a in bashcmd.commands(cmd)]
    assert names == ["cat", "echo"]


# ---- rails: deny -------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "pkill -f node", "pkill -9f node", "pkill --full node",
    "sudo pkill -f node", "bash -c 'pkill -f node'", "echo $(pkill -f node)",
    "npx prisma db push --accept-data-loss", "prisma migrate reset --force-reset",
    "git push --force origin main", "git push -f origin master",
    "git push origin +main", "git push --force-with-lease origin HEAD:main",
    "git -C /tmp push --force origin refs/heads/main",
])
def test_denies(cmd, env, ws):
    assert ev(cmd, env, ws) is not None


@pytest.mark.parametrize("cmd", [
    "rm -rf /", "rm -rf ~", "rm -rf ~/", "rm -rf ./", "rm -rf .", "rm -rf ../ws",
    "rm -rf $WORKSPACE_ROOT/", "rm -rf ${WORKSPACE_ROOT}", "rm -rf .git", "rm -rf $WORKSPACE_ROOT/.git",
    'rm -rf "$X"', "rm -rf ./*", "rm -rf $(pwd)", "sudo rm -rf /", "bash -c 'rm -rf /'",
    "rm -r -f -- /",
])
def test_rm_denied(cmd, env, ws):
    assert ev(cmd, env, ws) is not None, cmd


def test_rm_through_symlink_to_root_denied(env, ws, tmp_path):
    link = tmp_path / "lnk"
    link.symlink_to(ws)
    assert ev(f"rm -rf {link}", env, ws) is not None
    assert ev(f"rm -rf {link}/.git", env, ws) is not None


def test_rm_ancestor_of_workspace_denied(env, ws):
    assert ev(f"rm -rf {ws.parent}", env, ws) is not None


def test_rm_relative_uses_hook_cwd(env, ws):
    other = ws.parent / "other"
    other.mkdir()
    assert ev("rm -rf ../ws", env, other) is not None
    assert ev("rm -rf ../ws", env, ws / "build") is None  # resolves to ws/ws, not the root
    assert ev("rm -rf ..", env, ws / "build") is not None


def test_rm_allowed(env, ws):
    assert ev("rm -rf ./build", env, ws) is None
    assert ev("rm -rf build/", env, ws) is None
    assert ev("rm file.txt", env, ws) is None
    assert ev("rm -f ./a", env, ws) is None


def test_unresolvable_message_asks_for_explicit_path(env, ws):
    label, reason = ev('rm -rf "$X"', env, ws)
    assert "explicit path" in reason
    assert str(ws) not in reason


# ---- rails: negative controls -----------------------------------------

@pytest.mark.parametrize("cmd", [
    'echo "never run pkill -f"', "echo 'rm -rf /'", "rg 'pkill -f' src",
    "grep -r '--accept-data-loss' .", "cat <<'EOF'\nrm -rf /\npkill -f x\nEOF",
    "git push origin feature", "git push --force origin feature",
    "git push origin main", "pkill node", "printf '%s' 'git push --force origin main'",
    "pgrep -f node",
])
def test_negative_controls(cmd, env, ws):
    assert ev(cmd, env, ws) is None, cmd


# ---- hook process: output + log ---------------------------------------

def run_hook(script, command, env, cwd, extra=None):
    e = {"PATH": os.environ.get("PATH", ""), **env, **(extra or {})}
    p = subprocess.run([sys.executable, str(HOOKS / script)], input=json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}),
        capture_output=True, text=True, env=e)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout.strip() else None


def test_deny_output_and_jsonl_log(env, ws):
    out = run_hook("bash-safety-rails.py", "pkill -f node", env, ws)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    lines = (ws / "logs" / "blocked-bash.jsonl").read_text().splitlines()
    rec = json.loads(lines[-1])
    assert set(rec) == {"ts", "label", "command"} and rec["command"] == "pkill -f node"


def test_allowed_emits_nothing(env, ws):
    assert run_hook("bash-safety-rails.py", "ls -la", env, ws) is None
    assert not (ws / "logs").exists()


def test_non_bash_tool_ignored(env, ws):
    p = subprocess.run([sys.executable, str(HOOKS / "bash-safety-rails.py")], input=json.dumps(
        {"tool_name": "Read", "tool_input": {"command": "pkill -f x"}}),
        capture_output=True, text=True, env={**env})
    assert p.stdout == ""


# ---- bare ssh ----------------------------------------------------------

CFG = {"bare_ssh_hosts": ["box1", "build-host-2"], "ssh_wrapper": "bin/ssh-safe"}


@pytest.mark.parametrize("cmd", [
    "ssh box1 uptime", "ssh -p 22 -i key me@box1 ls", "scp f me@box1:/tmp/",
    "rsync -e ssh -a d/ box1:/d/", "rsync -a d/ me@box1:/d/", "bash -c 'ssh box1 id'",
    "sudo ssh BOX1 id", "ssh -o StrictHostKeyChecking=no box1 id",
])
def test_ssh_denied(cmd):
    hit = ssh.evaluate(cmd, CFG)
    assert hit and "bin/ssh-safe" in hit[1]


@pytest.mark.parametrize("cmd", [
    "ssh otherhost uptime", 'echo "ssh box1"', "rg 'ssh box1' docs", "bin/ssh-safe box1 uptime",
    "rsync -e bin/ssh-safe -a d/ box1:/d/", "cat <<EOF\nssh box1\nEOF",
])
def test_ssh_allowed(cmd):
    assert ssh.evaluate(cmd, CFG) is None


def test_ssh_default_config_is_noop():
    assert ssh.evaluate("ssh box1 uptime", {}) is None
    assert ssh.evaluate("ssh box1 uptime", {"bare_ssh_hosts": []}) is None


def test_ssh_hook_reads_config_file(env, ws):
    (ws / "config").mkdir()
    (ws / "config" / "hooks.json").write_text(json.dumps(CFG))
    out = run_hook("block-bare-ssh.py", "ssh box1 id", env, ws)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert run_hook("block-bare-ssh.py", "ssh other id", env, ws) is None


# ---- heavy build -------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "tsc --noEmit", "npx tsc", "pnpm exec tsc -p .", "next build", "npx next build",
    "webpack --mode production", "vite build", "npm ci", "npm install", "npm i",
    "pnpm install", "yarn", "yarn install", "bun install", "npm install --save-dev",
    "npm run build", "npm run typecheck", "pnpm run build", "yarn build",
    "sudo npm ci", "bash -c 'npm run build'", "cd app && npm run build", "echo $(tsc)",
])
def test_heavy_denied(cmd):
    assert heavy.evaluate(cmd), cmd


@pytest.mark.parametrize("cmd", [
    "npm install left-pad", "npm i -D typescript", "yarn add left-pad", "pnpm add zod",
    "npm run test", "npm run lint", "rg 'next build' f", 'echo "run npm ci later"',
    "grep tsc package.json", "cat <<EOF\nnpm run build\nEOF", "next dev", "npm test",
])
def test_heavy_allowed(cmd):
    assert heavy.evaluate(cmd) is None, cmd


# ---- force push of HEAD ------------------------------------------------

def _repo_on(tmp_path, branch):
    repo = tmp_path / "pushrepo"
    repo.mkdir()
    def git(*args):
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       check=True, capture_output=True)
    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "x")
    if branch != "main":
        git("checkout", "-b", branch)
    return repo


@pytest.mark.parametrize("cmd", [
    "git push --force origin HEAD", "git push -f origin HEAD", "git push --force origin +HEAD",
])
def test_force_push_of_head_on_main_is_denied(cmd, env, tmp_path):
    repo = _repo_on(tmp_path, "main")
    res = ev(cmd, env, repo)
    assert res is not None and res[0] == "git-force-push-main"


def test_force_push_of_head_on_a_feature_branch_is_allowed(env, tmp_path):
    repo = _repo_on(tmp_path, "feature")
    assert ev("git push --force origin HEAD", env, repo) is None


def test_plain_push_of_head_on_main_is_not_a_force_push(env, tmp_path):
    repo = _repo_on(tmp_path, "main")
    assert ev("git push origin HEAD", env, repo) is None


# ---- rails: find /, docker prune, /dev files ----------------------------

@pytest.mark.parametrize("cmd", [
    "find / -name foo", "find /", "find -L / -name x", "sudo find / -type f",
    "timeout 60 find / -name x", "bash -c 'find / -name x'", "find /etc / -name x",
    "docker system prune -af", "docker image prune", "docker prune",
    "docker -H tcp://h:2375 volume prune -f", "sudo docker builder prune",
    "OTHER=1 docker system prune", "ssh_cmd=$(docker system prune -f)",
    "rm -f /dev/sda", "mv out.log /dev/null", "truncate -s 0 /dev/null",
    "shred /dev/sdb1", "unlink /dev/null", "rm -rf /dev",
])
def test_new_rails_deny(cmd, env, ws):
    assert ev(cmd, env, ws) is not None, cmd


@pytest.mark.parametrize("cmd", [
    "find / -maxdepth 2 -name x", "find /etc -name x", "find . -name x",
    "rg 'find / -name x' notes.md", 'echo "docker system prune"',
    "cat <<'EOF'\nfind / -name x\ndocker system prune\nrm /dev/sda\nEOF",
    "docker system df", "docker image ls", "docker ps",
    "DOCKER_PRUNE_OK=1 docker system prune -f",
    "sudo DOCKER_PRUNE_OK=1 docker image prune",
    "rm -f out.log 2>/dev/null", "cmd > /dev/null 2>&1", "mv a b",
    "rm -f ./dev/x", "grep -c x /dev/stdin",
])
def test_new_rails_allow(cmd, env, ws):
    assert ev(cmd, env, ws) is None, cmd


def test_keep_assigns_records_prefix():
    (argv,) = bashcmd.commands("A=1 B=2 docker ps", keep_assigns=True)
    assert [str(w) for w in argv] == ["docker", "ps"] and argv.assigns == ["A=1", "B=2"]
    (plain,) = bashcmd.commands("A=1 docker ps")
    assert type(plain) is list


# ---- segmenter: stages() records what feeds each command ---------------

def _w(st):
    return [str(w) for w in st] if st is not None else None


def test_stages_links_pipes_and_stdin():
    a, b = bashcmd.stages("npx tsc --noEmit 2>&1 | head -0")
    assert _w(a) == ["npx", "tsc", "--noEmit"] and _w(a.downstream) == ["head", "-0"]
    assert _w(b.upstream) == ["npx", "tsc", "--noEmit"] and b.downstream is None
    (c,) = bashcmd.stages("cat > f <<'EOF'\nbody\nEOF")
    assert c.stdin and c.upstream is None
    x, y = bashcmd.stages("a || b")
    assert y.upstream is None and x.downstream is None
    p, q = bashcmd.stages("git log |\n  head -5")
    assert q.upstream is p
    e, f = bashcmd.stages("echo x | ( cat )")
    assert _w(f.upstream) == ["echo", "x"]
    _, inner = bashcmd.stages("bash -c 'cat'")
    assert inner.nested
    (g,) = [s for s in bashcmd.stages("while read l; do cat; done < f") if s[0] == "cat"]
    assert g.keyword


def test_stages_matches_commands():
    cmd = "A=1 sudo docker ps; x=$(git log | head) && bash -c 'rm -f y'"
    assert [_w(s) for s in bashcmd.stages(cmd)] == \
        [[str(w) for w in a] for a in bashcmd.commands(cmd)]
    assert bashcmd.stages("A=1 docker ps")[0].assigns == ["A=1"]


# ---- rails: zero-output sink, systemctl show Environment, bare cat -----

@pytest.mark.parametrize("cmd", [
    "npx tsc --noEmit -p . 2>/dev/null | head -0",
    "npm test | tail -n 0", "pytest -q | head -n 0", "npx vitest run | head --lines=0",
    "cargo test 2>&1 | tail -c0",
    "systemctl show lomin-gateway", "systemctl show x -p Environment",
    "sudo systemctl --user show x --property=Environment,MainPID",
    "systemctl show x | tr ' ' '\\n'",
    "cat", "cat > out.txt", "cat -", "ls; cat >> f", "true && cat -n",
    "npx tsc --noEmit |\n  head -0", "ls\ncat",
])
def test_pipe_rails_deny(cmd, env, ws):
    assert ev(cmd, env, ws) is not None, cmd


@pytest.mark.parametrize("cmd", [
    "ls | head -0", "npx tsc --noEmit | head -20", "pytest -q | tail -5",
    "npx tsc --noEmit > out.log 2>&1",
    "systemctl show x -p ActiveState,MainPID", "systemctl show x -pMainPID",
    "systemctl show x -p Environment | grep -c FOO",
    "systemctl show x | tr ' ' '\\n' | rg '^HOME='", "systemctl status x",
    "rg 'systemctl show x' notes.md", "echo 'cat'",
    "cat f", "cat > f <<'EOF'\nx\nEOF", "cat <<< hi", "cat < f", "echo x | cat",
    "echo x | ( cat )", "v=$(cat)", "while read l; do cat; done < f",
    "git log | cat -n", "systemctl show x |\n  grep FOO", "echo x |\n  cat",
    "git log --oneline |\n  head -5",
])
def test_pipe_rails_allow(cmd, env, ws):
    assert ev(cmd, env, ws) is None, cmd


# ---- rail: commit message / PR body from a fixed shared /tmp name ------

@pytest.mark.parametrize("cmd", [
    "git commit -F /tmp/msg.txt", "git commit -qF /tmp/m", "git commit -F/tmp/m",
    "git commit --file /var/tmp/m", "git commit --file=/tmp/m",
    "git -C repo commit -aF /tmp/m", "git commit -F '/tmp/m.txt'",
    "git commit -F /tmp//m", "cd r && git commit -F /tmp/m && git push",
    "bash -c 'git commit -F /tmp/m'",
    "gh pr create --title t --body-file /tmp/b.md", "gh pr comment 3 -F /tmp/b",
    "gh issue create --body-file=/tmp/b", "gh pr review 9 -a -F /tmp/b",
    "gh issue edit 4 -F/var/tmp/b",
])
def test_shared_tmp_msg_file_denies(cmd, env, ws):
    hit = ev(cmd, env, ws)
    assert hit is not None and hit[0] == "shared-tmp-msg-file", (cmd, hit)


@pytest.mark.parametrize("cmd", [
    'f=$(mktemp); git commit -F "$f"', "git commit -F -", "git commit -F msg.txt",
    "git commit -F \"$TMPDIR/m\"", "git commit -F \"$(mktemp)\"",
    "git commit -m 'see /tmp/x'", "git commit -mF /tmp/x",
    "git commit -F /tmpdir/m", "git log -F /tmp/x",
    "gh pr create --body-file -", 'gh pr create --body-file "$f"',
    "gh pr view 3 -F /tmp/b", "gh api -F body=@/tmp/b repos/o/r/issues",
    "gh pr create -t /tmp/x -B main --body-file -", 'echo "git commit -F /tmp/m"',
    "rg 'git commit -F /tmp/m' notes.md",
    "cat <<'EOF'\ngit commit -F /tmp/m\nEOF",
])
def test_shared_tmp_msg_file_allows(cmd, env, ws):
    assert ev(cmd, env, ws) is None, cmd


@pytest.mark.parametrize("cmd", [
    'git commit -m "$(cat /tmp/msg.md)"', "git commit -m \"$(cat '/tmp/m')\"",
    'git commit -am "$(cat /var/tmp/m)"', 'git commit --message "$(< /tmp/m)"',
    'git commit --message="$(cat /tmp/m)"', 'git commit -m"$(cat /tmp/m)"',
    'git commit -m "fix: x" -m "$(cat /tmp/body)"', "git commit -m `cat /tmp/m`",
    'git -C repo commit -m "$(cat /tmp/m)" && git push',
    """bash -c 'git commit -m "$(cat /tmp/m)"'""",
])
def test_shared_tmp_cat_in_commit_message_denies(cmd, env, ws):
    hit = ev(cmd, env, ws)
    assert hit is not None and hit[0] == "shared-tmp-msg-file", (cmd, hit)


@pytest.mark.parametrize("cmd", [
    'f=$(mktemp); git commit -m "$(cat "$f")"', 'git commit -m "$(cat msg.md)"',
    'git commit -m "$(cat $TMPDIR/m)"', 'git commit -m "see $(cat /tmpdir/m)"',
    'git commit -m "$(git log -1 --format=%s)"', 'git log -m "$(cat /tmp/m)"',
    'echo "$(cat /tmp/m)"', 'x="$(cat /tmp/m)"; git commit -m "$x"',
    'git commit -m "short subject"',
])
def test_shared_tmp_cat_in_commit_message_allows(cmd, env, ws):
    assert ev(cmd, env, ws) is None, cmd


# ---- rail: prose in argv (multi-line commit message, gh --body) ---------

@pytest.mark.parametrize("cmd", [
    'git commit -m "fix: x\n\nIt\'s the body"', "git commit -m 'subject\nbody'",
    'git commit -m "subject" -m "body"', 'git commit -am "a\nb"',
    'git commit --message "a\nb"', 'git commit --message="a\nb"',
    'git commit -m"a\nb"', 'git -C repo commit -m "a\nb" && git push',
    'git -c user.name=x commit -m one -m two', """bash -c 'git commit -m "a\nb"'""",
    'gh pr create --title t --body "it\'s done"', "gh pr comment 3 -b ok",
    'gh issue create -t t --body="x"', "gh pr review 9 -a -b lgtm",
    "gh issue edit 4 -bok", "gh issue comment 4 --body x",
    "gh pr edit 2 --body x",
])
def test_prose_in_argv_denies(cmd, env, ws):
    hit = ev(cmd, env, ws)
    assert hit is not None and hit[0] == "prose-in-argv", (cmd, hit)


@pytest.mark.parametrize("cmd", [
    'git commit -m "short subject"', "git commit -F - <<'EOF'\nsubject\n\nbody\nEOF",
    'f=$(mktemp); git commit -F "$f"',
    "git commit -m \"$(cat <<'EOF'\nsubject\n\nbody\nEOF\n)\"",
    'git commit --amend --no-edit', 'git log -m "a\nb"',
    'git commit -m "x" --allow-empty', 'echo "git commit -m one -m two"',
    "rg 'gh pr create --body x' notes.md",
    "cat <<'EOF'\ngit commit -m one -m two\nEOF",
    "gh pr create --body-file -", 'gh pr create -t t -B main --body-file "$f"',
    "gh pr view 3 --json body", "gh pr list -B main",
    "gh api repos/o/r/issues -f body=x",
])
def test_prose_in_argv_allows(cmd, env, ws):
    assert ev(cmd, env, ws) is None, cmd


def test_word_subs_keep_substitution_bodies():
    cmds = bashcmd.commands('git commit -m "a $(cat /tmp/m) b `date`" -m plain')
    argv = next(c for c in cmds if c[0] == "git")
    assert argv[3].subs == ("cat /tmp/m", "date")
    assert argv[5].subs == ()
    assert bashcmd.Word("x").subs == ()


# ---- rail: while/until loop on pgrep -f -----------------------------------

@pytest.mark.parametrize("cmd", [
    'while pgrep -f "npm ci" >/dev/null; do sleep 3; done; tail -3 build.log',
    'until ! pgrep -f "npm ci"; do sleep 2; done',
    "while ! pgrep -f server.js; do sleep 1; done",
    "while pgrep -af node >/dev/null; do sleep 1; done",
    "while pgrep -fl node; do sleep 1; done",
    "while pgrep --full node; do sleep 1; done",
    'npm ci & while pgrep -f "npm ci" >/dev/null; do sleep 3; done',
    "cd /tmp && while pgrep -x -f foo; do sleep 1; done",
    'while [ -n "$(pgrep -f foo)" ]; do sleep 1; done',
    "while test -n \"`pgrep -f foo`\"; do sleep 1; done",
    "bash -c 'while pgrep -f foo; do sleep 1; done'",
    "timeout 60 bash -c 'while pgrep -f foo; do sleep 1; done'",
    "while pgrep -f foo\ndo\n  sleep 1\ndone",
    "while true; pgrep -f foo; do sleep 1; done",
])
def test_pgrep_loop_denies(cmd, env, ws):
    hit = ev(cmd, env, ws)
    assert hit is not None and hit[0] == "pgrep-f-loop", (cmd, hit)


@pytest.mark.parametrize("cmd", [
    "bin/wait-for.sh \"! pgrep -f 'npm ci'\" --timeout 60",
    "rg 'while pgrep -f' NOTES.md",
    'echo "while pgrep -f x; do"',
    "cat <<'EOF'\nwhile pgrep -f x; do sleep 1; done\nEOF",
    "pgrep -f foo",
    "while pgrep node; do sleep 1; done",
    "while pgrep -x node; do sleep 1; done",
    "while true; do echo hi; done; pgrep -f foo",
    "while sleep 1; do pgrep -f foo; done",
    "for p in $(pgrep -f foo); do echo $p; done",
    "if pgrep -f foo; then echo up; fi",
    "while pgrep -- -f; do sleep 1; done",
])
def test_pgrep_loop_allows(cmd, env, ws):
    hit = ev(cmd, env, ws)
    assert hit is None or hit[0] != "pgrep-f-loop", (cmd, hit)


def test_stages_loop_cond():
    st = {s[0]: s for s in bashcmd.stages(
        'while [ -n "$(pgrep -f x)" ]; do sleep 1; done; ls')}
    assert st["pgrep"].loop_cond and st["["].loop_cond
    assert not st["sleep"].loop_cond and not st["ls"].loop_cond


# ---- env-dump ----------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "cat config/.env",
    "head -5 .env",
    "tail .env.production",
    "grep TOKEN config/.env",
    "grep -e KEY -A2 config/.env",
    "rg KEY /srv/app/.env.local",
    "sed -n 1,5p config/.env",
    "awk -F= '{print $2}' config/.env",
    "cat config/.env | sort",
    "bash -c 'cat config/.env'",
    'echo "$(cat config/.env)"',
])
def test_env_dump_denied(cmd, env, ws):
    hit = ev(cmd, env, ws)
    assert hit and hit[0] == "env-dump"


@pytest.mark.parametrize("cmd", [
    "cat config/.env.example",
    "grep -c '^GH_TOKEN=' config/.env",
    "grep -l KEY config/.env",
    "rg -q KEY config/.env",
    "cat config/.env | wc -l",
    "sha256sum config/.env",
    'gh api -H "Authorization: $(grep ^T= config/.env | cut -d= -f2-)" /user',
    "sed -i 's/^A=.*/A=1/' config/.env",
    "cat .envrc",
    "echo .env",
    "rg -n 'config/.env' docs/",
    "grep -rn .env docs",
    "ls -la config/.env",
])
def test_env_dump_allowed(cmd, env, ws):
    assert ev(cmd, env, ws) is None


def test_stage_subst_marks_substitution_not_shell_payload():
    by_name = {s[0]: s for s in bashcmd.stages("x \"$(cat a)\"; bash -c 'head b'")}
    assert by_name["cat"].subst
    assert not by_name["head"].subst and by_name["head"].nested


# ---- session cookie ----------------------------------------------------

def _cookie(user="admin", ts=1796170000):
    import base64
    import hashlib
    import hmac
    data = f"{user}:{ts}"
    sig = hmac.new(b"test-secret", data.encode(), hashlib.sha256).hexdigest()
    return base64.b64encode(f"{data}:{sig}".encode()).decode()


@pytest.mark.parametrize("shape", [
    "echo {c} | base64 -d",
    "curl -H 'Cookie: karakos_session={c}' http://localhost:3000/api/agents",
    "curl -b karakos_session={c} http://localhost:3000/",
    "python3 -c \"import base64; print(base64.b64decode('{c}'))\"",
    "rg -n {c} logs/",
])
def test_session_cookie_denied(shape, env, ws):
    hit = ev(shape.format(c=_cookie()), env, ws)
    assert hit and hit[0] == "session-cookie"


def test_session_cookie_urlsafe_and_other_users_denied(env, ws):
    c = _cookie(user="ops.team-2").replace("+", "-").replace("/", "_").rstrip("=")
    assert ev(f"echo {c}", env, ws)[0] == "session-cookie"


@pytest.mark.parametrize("cmd", [
    "sha256sum f && echo " + "ab" * 32,
    "echo " + "QUJD" * 20,
    "git show 3ab6c47e3b8d627d6744479483916b466cd3ea44",
    "curl -b karakos_session=\"$COOKIE\" http://localhost:3000/",
    "printf %s \"$COOKIE\" | base64 -d | cut -d: -f2",
])
def test_session_cookie_negative(cmd, env, ws):
    assert ev(cmd, env, ws) is None


def test_session_cookie_redacted_in_log(env, ws):
    c = _cookie()
    out = run_hook("bash-safety-rails.py", f"echo {c} | base64 -d", env, ws)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    log = (ws / "logs" / "blocked-bash.jsonl").read_text()
    assert c not in log and "[REDACTED-COOKIE]" in log
    assert c not in out["hookSpecificOutput"]["permissionDecisionReason"]


# ---- PIN / passcode literal from config/.env -----------------------------

@pytest.fixture
def pin_env(env, ws):
    (ws / "config").mkdir(exist_ok=True)
    (ws / "config" / ".env").write_text(
        "# comment\n"
        "DOOR_PIN=4827\n"
        "export ALARM_PASSCODE='k9Qz71'\n"
        "VAULT_PASSPHRASE=\"Tr0ub4dor3x\"\n"
        "SHIPPING_ZONE=5521\n"
        "OPINION_SCORE=7788\n"
        "SHORT_PIN=123\n"
        "ODD_PIN=ab-cd-ef\n"
        "DISCORD_TOKEN=abcdefgh12345678\n")
    return env


@pytest.mark.parametrize("cmd", [
    "rg -n 4827 logs/",
    "curl -d 'code=4827' http://lock.local/unlock",
    "echo k9Qz71 | wc -c",
    "python3 -c \"print('Tr0ub4dor3x')\"",
    "cat <<'EOF' > note.txt\nthe pin is 4827\nEOF",
])
def test_short_secret_literal_denied(cmd, pin_env, ws):
    hit = ev(cmd, pin_env, ws)
    assert hit and hit[0] == "short-secret-literal"


@pytest.mark.parametrize("cmd", [
    "curl -d \"code=$DOOR_PIN\" http://lock.local/unlock",
    "echo \"${ALARM_PASSCODE}\" | wc -c",
    "grep -c DOOR_PIN config/.env",
    "rg -n 48271 logs/",
    "echo 14827",
    "echo 123 ab-cd-ef",
    "echo 5521 7788",
    "echo abcdefgh12345678",
    "lock-cli --code \"$(grep '^DOOR_PIN=' config/.env | cut -d= -f2-)\"",
    "rg -n -o '\\b[0-9]{4}\\b' logs/door.log",
])
def test_short_secret_literal_negative(cmd, pin_env, ws):
    assert ev(cmd, pin_env, ws) is None


def test_short_secret_reason_example_is_allowed(pin_env, ws):
    reason = ev("echo 4827", pin_env, ws)[1]
    example = reason.split("e.g. `", 1)[1].split("`", 1)[0]
    assert ev(example, pin_env, ws) is None


def test_short_secret_no_env_file_fails_open(env, ws):
    assert ev("echo 4827", env, ws) is None
    assert ev("echo 4827", {"HOME": env["HOME"]}, ws) is None


def test_short_secret_redacted_in_log(pin_env, ws):
    out = run_hook("bash-safety-rails.py", "rg -n 4827 logs/", pin_env, ws)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    log = (ws / "logs" / "blocked-bash.jsonl").read_text()
    assert "4827" not in log and "[REDACTED-PIN]" in log
    assert "4827" not in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_pin_redacted_when_another_rail_fires(pin_env, ws):
    c = _cookie()
    cmd = f"curl -b karakos_session={c} -d code=k9Qz71 http://localhost:3000/"
    assert ev(cmd, pin_env, ws)[0] == "session-cookie"
    out = run_hook("bash-safety-rails.py", cmd, pin_env, ws)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    log = (ws / "logs" / "blocked-bash.jsonl").read_text()
    assert "k9Qz71" not in log and "[REDACTED-PIN]" in log


# ---- ssh remote commands ------------------------------------------------

@pytest.mark.parametrize("cmd,label", [
    ("ssh host 'systemctl show x'", "systemctl-show-env"),
    ("ssh -p 22 -i key me@host systemctl show x", "systemctl-show-env"),
    ("ssh -o ConnectTimeout=8 host 'systemctl show x -p Environment'", "systemctl-show-env"),
    ("ssh host \"bash -c 'systemctl show x'\"", "systemctl-show-env"),
    ("ssh host cat config/.env", "env-dump"),
    ("timeout 5 ssh host 'tail -3 .env.prod'", "env-dump"),
    ("ssh host 'docker system prune -f'", "docker-prune"),
    ("ssh host 'find / -name x'", "find-root"),
    ("ssh jump 'ssh host \"pkill -f worker\"'", "pkill-f"),
    ("ssh -t -- host systemctl show x", "systemctl-show-env"),
])
def test_ssh_remote_command_denies(cmd, label, env, ws):
    hit = ev(cmd, env, ws)
    assert hit is not None and hit[0] == label, (cmd, hit)


@pytest.mark.parametrize("cmd", [
    "ssh host 'systemctl show x' | grep FOO",
    "ssh host systemctl show x | tr ' ' '\\n' | rg '^HOME='",
    "ssh host 'systemctl show x -p ActiveState,MainPID'",
    "ssh host 'cat config/.env | wc -l'", "ssh host cat config/.env | sha256sum",
    "ssh host 'DOCKER_PRUNE_OK=1 docker image prune -f'",
    "ssh host", "ssh -p 22 host", "ssh host uptime", "ssh -l systemctl host uptime",
    "echo 'ssh host systemctl show x'", "rg 'ssh host cat .env' notes.md",
    "ssh host 'rm -rf $DIR'", "ssh host cat",
])
def test_ssh_remote_command_allows(cmd, env, ws):
    assert ev(cmd, env, ws) is None, cmd


def test_ssh_remote_command_parse():
    st = bashcmd.stages("ssh -o A=b -p22 -A me@h 'ls -la' /tmp")[0]
    assert rails._ssh_remote_command(st) == "ls -la /tmp"
    assert rails._ssh_remote_command(bashcmd.stages("ssh -i k h")[0]) is None
    assert rails._ssh_remote_command(bashcmd.stages("scp a h:b")[0]) is None
