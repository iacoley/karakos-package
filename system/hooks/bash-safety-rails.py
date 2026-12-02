#!/usr/bin/env python3
"""
bash-safety-rails.py — PreToolUse (Bash) safety rails.

Denies commands that have destroyed data or killed unrelated processes:

  * pkill -f / --full            (matches full command lines, kills bystanders)
  * a while/until loop whose condition runs pgrep -f / --full (it matches
    the tool's own shell, so the loop never ends)
  * ORM data-loss flags          (prisma --accept-data-loss / --force-reset)
  * rm -r on /, $HOME, $WORKSPACE_ROOT, $WORKSPACE_ROOT/.git, or any ancestor
    of the workspace; a target that cannot be resolved (unset variable, glob,
    command substitution) is denied too
  * git push --force (or a +refspec) to main/master
  * find with / as a start path and no -maxdepth  (walks every mount, times out)
  * docker [object] prune, unless prefixed DOCKER_PRUNE_OK=1
  * rm / unlink / shred / mv / truncate on a path under /dev
  * a check (tsc, vitest, pytest, eslint, npm test ...) piped into head -0 /
    tail -n 0, which throws away its result and its exit status
  * systemctl show with no -p, or -p Environment, unless piped into
    grep/rg/sed/awk (prints every Environment= secret)
  * a cat with no file, heredoc, here-string, < redirect or pipe feeding it
    (reads the tool's stdin until the time limit)
  * printing a .env file (cat/head/tail/sed/awk/jq ... on .env or
    .env.<name>, or grep/rg that prints its lines), unless piped into
    wc or a hash; .env.example/.sample/.template/.dist are allowed
  * a commit message or PR/issue body read from a fixed name under /tmp or
    /var/tmp (git commit -F, git commit -m "$(cat /tmp/...)", gh pr|issue
    create|edit|comment|review --body-file/-F); a `$f` (mktemp) path or `-`
    (stdin) is allowed
  * a literal dashboard session cookie, base64(user:epoch:hmac-hex), anywhere
    in the command text, quoted or not (pasting it back puts the credential
    in the transcript again); the logged command has the cookie redacted
  * the literal value of a PIN, passcode or passphrase from config/.env (a
    key with a PIN, PASSCODE or PASSPHRASE part, e.g. DOOR_PIN; 4-64 ASCII
    letters and digits) typed as a whole token anywhere in the command; a
    `$DOOR_PIN` variable is allowed, and every deny log line has the value
    redacted, whichever rail fired
  * prose in argv: a git commit with a multi-line -m message or more than
    one -m, or gh pr|issue create|edit|comment|review with --body/-b; an
    apostrophe, parenthesis or backtick in the prose is read as shell syntax.
    A single-line -m, a -m whose value is a $(...), and --body-file are allowed

The remote command of `ssh [opts] host cmd...` (nested ssh included) is
checked against the rails that hold on any host: pkill, the pgrep loop, ORM
flags, find /, docker prune, /dev writes, systemctl show and .env printing.
A local filter after ssh (`ssh h 'systemctl show x' | grep FOO`) counts.

Matches in command position only (see lib/bashcmd.py), except the session
cookie and PIN rails, which scan the raw text: text inside quotes,
echo arguments, rg patterns and heredoc data never triggers a rail. Every deny
appends a JSONL line to $WORKSPACE_ROOT/logs/blocked-bash.jsonl.

Fail-safe: any parse error emits nothing and the command proceeds.
Wired by bin/hooks-sync.py into config/claude-settings.json.
"""
from __future__ import annotations

import base64
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import bashcmd  # noqa: E402
import hookio  # noqa: E402

_PROTECTED_BRANCHES = {"main", "master"}


def _check_pkill(argv):
    if os.path.basename(argv[0]) != "pkill":
        return None
    for a in argv[1:]:
        a = str(a)
        if a == "--full" or re.fullmatch(r"-[A-Za-z0-9]*f[A-Za-z0-9]*", a):
            return ("pkill-f",
                    "pkill -f matches against full command lines and can kill unrelated "
                    "processes, including this agent's own. Use `pkill <exact-process-name>` "
                    "or find the PID with `pgrep` and `kill <pid>`.")
    return None


def _check_pgrep_loop(argv):
    if os.path.basename(argv[0]) != "pgrep" or not getattr(argv, "loop_cond", False):
        return None
    for a in argv[1:]:
        a = str(a)
        if a == "--":
            break
        if a == "--full" or re.fullmatch(r"-[A-Za-z0-9]*f[A-Za-z0-9]*", a):
            return ("pgrep-f-loop",
                    "A while/until loop on `pgrep -f` never ends from a tool call: "
                    "`pgrep -f` matches full command lines, including the tool's own "
                    "`bash -c` shell, which contains the pattern. Use "
                    "`bin/wait-for.sh \"! pgrep -f '<pattern>'\" --timeout <secs>` "
                    "(it filters its own processes out of pgrep), or, if you started "
                    "the process, wait on its PID (`wait $pid`). A bracket pattern "
                    "such as `pgrep -f '[n]pm ci'` also avoids the self-match.")
    return None


def _check_orm(argv):
    names = {os.path.basename(str(a)) for a in argv}
    if "prisma" not in names:
        return None
    for a in argv:
        if str(a) in ("--accept-data-loss", "--force-reset"):
            return ("orm-data-loss",
                    f"prisma {a} can drop data. Run `prisma migrate dev` (or `prisma db push` "
                    "without the flag) so the schema change is reviewed, and back up first.")
    return None


def _expand_targets(argv, env, home):
    targets = []
    recursive = False
    opts_done = False
    for a in argv[1:]:
        s = str(a)
        if not opts_done and s == "--":
            opts_done = True
            continue
        if not opts_done and s.startswith("--"):
            recursive |= s == "--recursive"
            continue
        if not opts_done and s.startswith("-") and len(s) > 1:
            recursive |= bool(re.search(r"[rR]", s))
            continue
        targets.append(a)
    return recursive, targets


def _check_rm(argv, env, home, cwd):
    if os.path.basename(argv[0]) != "rm":
        return None
    recursive, targets = _expand_targets(argv, env, home)
    if not recursive:
        return None
    ws = env.get("WORKSPACE_ROOT")
    ws_real = os.path.realpath(ws) if ws else None
    roots = {os.path.realpath("/")}
    if home:
        roots.add(os.path.realpath(home))
    if ws_real:
        roots.add(ws_real)
        roots.add(os.path.join(ws_real, ".git"))
    for t in targets:
        path = bashcmd.expand_word(t, env, home)
        if path is None:
            return ("rm-unresolvable",
                    "rm -r target cannot be resolved (unset variable, glob or command "
                    "substitution). Pass an explicit path, for example `rm -rf ./build`.")
        if not os.path.isabs(path):
            path = os.path.join(cwd, path)
        real = os.path.realpath(path)
        if real in roots or (ws_real and (ws_real == real or ws_real.startswith(real.rstrip(os.sep) + os.sep))):
            return ("rm-rf-protected",
                    "rm -r on the filesystem root, the home directory, the workspace root, "
                    ".git, or a parent of the workspace is blocked. Remove a specific "
                    "subdirectory instead, for example `rm -rf ./build`.")
    return None


def _current_branch(cwd):
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def _check_git_push(argv, cwd):
    if os.path.basename(argv[0]) != "git":
        return None
    i = 1
    while i < len(argv):                       # skip git global options
        a = str(argv[i])
        if a in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            if a == "-C" and i + 1 < len(argv):
                cwd = os.path.join(cwd, str(argv[i + 1]))
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            break
    if i >= len(argv) or str(argv[i]) != "push":
        return None
    args = [str(a) for a in argv[i + 1:]]
    force = False
    positional = []
    for a in args:
        if a.startswith("--"):
            force |= a.startswith("--force")
        elif a.startswith("-") and len(a) > 1:
            force |= "f" in a[1:]
        else:
            positional.append(a)
    refspecs = positional[1:]                  # first positional is the remote
    plus = any(r.startswith("+") for r in refspecs)
    if not (force or plus):
        return None

    def to_branch(ref):
        dst = ref.lstrip("+").split(":")[-1]
        dst = re.sub(r"^refs/heads/", "", dst)
        if dst == "HEAD":
            # `git push --force origin HEAD` pushes the current branch under its own name.
            # A detached HEAD resolves to the literal "HEAD", which is not protected.
            return _current_branch(cwd) or dst
        return dst

    if refspecs:
        hit = any(to_branch(r) in _PROTECTED_BRANCHES for r in refspecs)
    else:
        hit = _current_branch(cwd) in _PROTECTED_BRANCHES
    if hit:
        return ("git-force-push-main",
                "Force-pushing to main/master is blocked. Push a feature branch and open a "
                "PR, or use `git revert` to undo a bad commit on main.")
    return None


_FIND_NO_PATH_OPTS = {"-H", "-L", "-P"}


def _check_find_root(argv):
    if os.path.basename(argv[0]) != "find":
        return None
    args = [str(a) for a in argv[1:]]
    i = 0
    while i < len(args) and (args[i] in _FIND_NO_PATH_OPTS or args[i].startswith("-D")
                             or args[i].startswith("-O")):
        i += 2 if args[i] == "-D" else 1
    starts = []
    while i < len(args) and not args[i].startswith(("-", "(", "!")):
        starts.append(args[i])
        i += 1
    if "/" not in starts or "-maxdepth" in args:
        return None
    return ("find-root",
            "`find /` walks the whole filesystem (network and Windows mounts included) "
            "and is usually killed at the tool time limit with no output. Search a named "
            "directory (`find <dir> ...`, or `rg --files <dir>`), or add `-maxdepth N` if "
            "you really must start at /.")


_DOCKER_PRUNE_OBJECTS = {"image", "system", "volume", "container", "builder",
                         "network", "buildx"}
_DOCKER_OPT_WITH_VALUE = {"-H", "--host", "-c", "--context", "--config",
                          "-l", "--log-level"}


def _check_docker_prune(argv):
    if os.path.basename(argv[0]) != "docker":
        return None
    args = [str(a) for a in argv[1:]]
    j = 0
    while j < len(args) and args[j].startswith("-"):
        j += 2 if args[j] in _DOCKER_OPT_WITH_VALUE else 1
    rest = args[j:j + 2]
    if not (rest[:1] == ["prune"]
            or (len(rest) == 2 and rest[0] in _DOCKER_PRUNE_OBJECTS and rest[1] == "prune")):
        return None
    if "DOCKER_PRUNE_OK=1" in getattr(argv, "assigns", []):
        return None
    return ("docker-prune",
            "`docker ... prune` deletes images, volumes, containers or build cache, which "
            "can be a running service's only rollback, so it needs the owner's OK first. "
            "See what it would free with `docker system df`. For an approved prune, prefix "
            "the call with DOCKER_PRUNE_OK=1 and say whose OK it is.")


_DEV_WRITERS = {"rm", "unlink", "shred", "mv", "truncate"}


def _check_dev_file(argv):
    if os.path.basename(argv[0]) not in _DEV_WRITERS:
        return None
    for a in argv[1:]:
        a = str(a)
        if a == "/dev" or a.startswith("/dev/"):
            return ("dev-file",
                    "Removing, moving, truncating or shredding a device file under /dev is "
                    "blocked: it can take a disk, a terminal or /dev/null itself away from "
                    "every process on the host. Point the command at a regular file.")
    return None


_ZERO_COUNT = re.compile(r"^(?:-[nc]?0+|--(?:lines|bytes)=0+)$")
_CHECK_TOOLS = {"tsc", "vitest", "jest", "pytest", "eslint", "mypy", "ruff",
                "pyright", "mocha", "tox", "playwright"}
_CHECK_PAIRS = {"npm": {"test", "t", "run", "exec"}, "pnpm": {"test", "run", "exec"},
                "yarn": {"test", "run"}, "bun": {"test", "run"},
                "cargo": {"test", "check", "build", "clippy"},
                "go": {"test", "vet", "build"}}


def _zero_count(argv):
    if os.path.basename(argv[0]) not in ("head", "tail"):
        return False
    args = [str(a) for a in argv[1:]]
    for i, a in enumerate(args):
        if _ZERO_COUNT.match(a):
            return True
        if a in ("-n", "-c", "--lines", "--bytes") and i + 1 < len(args) \
                and re.fullmatch(r"0+", args[i + 1]):
            return True
    return False


def _runs_check(argv):
    names = [os.path.basename(str(a)) for a in argv]
    for i, a in enumerate(names):
        if a in _CHECK_TOOLS:
            return True
        if a in _CHECK_PAIRS and i + 1 < len(names) and names[i + 1] in _CHECK_PAIRS[a]:
            return True
    return False


def _check_zero_sink(argv):
    up = getattr(argv, "upstream", None)
    if up is None or not _zero_count(argv) or not _runs_check(up):
        return None
    return ("zero-output-sink",
            "Piping a check (tsc, vitest, pytest, eslint, npm test) into `head -0` or "
            "`tail -n 0` discards every line, and the pipeline's exit status becomes "
            "head's, so the check leaves no result at all. To keep a long check's output "
            "out of the transcript, capture it: `f=$(mktemp); npx tsc --noEmit > \"$f\" "
            "2>&1; echo exit=$?; tail -20 \"$f\"`. If you did not mean to run the check, "
            "drop it.")


_SYSTEMCTL_FILTERS = {"grep", "egrep", "rg", "sed", "awk"}


def _check_systemctl_show(argv):
    if os.path.basename(argv[0]) != "systemctl":
        return None
    args = [str(a) for a in argv[1:]]
    verb = next((a for a in args if not a.startswith("-")), None)
    if verb != "show":
        return None
    props = set()
    for i, a in enumerate(args):
        if a in ("-p", "-P", "--property") and i + 1 < len(args):
            props.update(args[i + 1].split(","))
        elif a.startswith("--property="):
            props.update(a.split("=", 1)[1].split(","))
        elif re.fullmatch(r"-[pP].+", a):
            props.update(a[2:].split(","))
    if props and "Environment" not in props:
        return None
    down = getattr(argv, "downstream", None)
    while down is not None:
        if os.path.basename(str(down[0])) in _SYSTEMCTL_FILTERS:
            return None
        down = getattr(down, "downstream", None)
    return ("systemctl-show-env",
            "`systemctl show` without `-p`, or with `-p Environment`, prints every "
            "Environment= value of the unit, secrets included. Name the properties you "
            "need (`-p ActiveState,MainPID`), pipe Environment into a filter that selects "
            "variables by name (`| tr ' ' '\\n' | grep '^NAME='`), or use "
            "`-p EnvironmentFiles` for the file paths.")


def _check_bare_cat(argv):
    if os.path.basename(argv[0]) != "cat" or getattr(argv, "nested", True) \
            or getattr(argv, "keyword", True):
        return None
    if getattr(argv, "stdin", True) or getattr(argv, "upstream", None) is not None:
        return None
    if any(str(a) != "-" and not str(a).startswith("-") for a in argv[1:]):
        return None
    return ("bare-cat",
            "This `cat` has no input (no file, heredoc, here-string, `<` or pipe), so it "
            "reads the tool's stdin forever and the call hangs until the tool time limit. "
            "To write a file use one `cat > file <<'EOF'` heredoc; to empty a file use "
            "`: > file`.")


# A dotenv file holds every credential the install has (config/.env).
_ENV_FILE = re.compile(r"^\.env(?:\.[\w.-]+)?$")
_ENV_FILE_OK = {".env.example", ".env.sample", ".env.template", ".env.dist"}
_ENV_DUMP_CMDS = {"cat", "head", "tail", "less", "more", "bat", "strings", "xxd",
                  "od", "nl", "tac", "sed", "awk", "cut", "base64", "jq", "sort",
                  "uniq", "tee", "column", "fold", "rev", "paste", "tr", "diff"}
_ENV_GREP_CMDS = {"grep", "egrep", "fgrep", "rg", "ag"}
_ENV_PIPE_OK = {"wc", "sha256sum", "sha1sum", "md5sum"}
# grep/rg short options that take a value: the rest of the cluster is that value.
_GREP_VALUE_OPTS = set("efmABCgtTdDjM")


def _env_file_arg(args):
    for a in args:
        a = str(a)
        if a.startswith("-"):
            continue
        base = os.path.basename(a)
        if _ENV_FILE.match(base) and base not in _ENV_FILE_OK:
            return True
    return False


def _grep_operands(args):
    """grep/rg file operands: positional words minus the pattern, which is the
    first positional unless -e/-f/--regexp/--file gave it."""
    pos, given, skip, ended = [], False, False, False
    for a in args:
        if skip:
            skip = False
            continue
        if ended or not a.startswith("-") or a == "-":
            pos.append(a)
        elif a == "--":
            ended = True
        elif a.startswith("--"):
            if a.split("=", 1)[0] in ("--regexp", "--file"):
                given = True
                skip = "=" not in a
        else:
            for k, ch in enumerate(a[1:], 1):
                if ch in "ef":
                    given = True
                    skip = k == len(a) - 1
                    break
                if ch in _GREP_VALUE_OPTS:
                    skip = k == len(a) - 1
                    break
    return pos if given else pos[1:]


def _grep_prints_lines(args):
    for a in args:
        a = str(a)
        if a == "--":
            break
        if a in ("--files-with-matches", "--files-without-match", "--count", "--quiet"):
            return False
        if a.startswith("-") and not a.startswith("--"):
            for ch in a[1:]:
                if ch in "lLcq":
                    return False
                if ch in _GREP_VALUE_OPTS:
                    break
    return True


def _check_env_dump(argv):
    name = os.path.basename(argv[0])
    hit = ("env-dump",
           "This command would print a .env file into the transcript, and a .env holds "
           "the install's credentials. Check a key is set with `grep -c '^NAME=' "
           "config/.env` (or `grep -l`), compare with `sha256sum`, and pass a value to "
           "the command that needs it without printing it: "
           "`cmd --token \"$(grep '^NAME=' config/.env | cut -d= -f2-)\"`.")
    if name in ("echo", "printf"):
        # echo "$(cat .env)" prints what the substitution read.
        for w in argv[1:]:
            for body in getattr(w, "subs", ()):
                if any(_env_file_arg(st[1:]) for st in bashcmd.stages(body)):
                    return hit
        return None
    if name not in _ENV_DUMP_CMDS and name not in _ENV_GREP_CMDS:
        return None
    if getattr(argv, "subst", False):
        return None  # its output feeds the enclosing command, not the transcript
    args = [str(a) for a in argv[1:]]
    if not _env_file_arg(_grep_operands(args) if name in _ENV_GREP_CMDS else args):
        return None
    if name == "sed" and any(re.fullmatch(r"-[A-Za-z]*i.*|--in-place(=.*)?", a) for a in args):
        return None
    if name in _ENV_GREP_CMDS and not _grep_prints_lines(args):
        return None
    down = getattr(argv, "downstream", None)
    if down is not None and os.path.basename(str(down[0])) in _ENV_PIPE_OK:
        return None
    return hit

_GH_BODY_CMDS = {("pr", "create"), ("pr", "edit"), ("pr", "comment"), ("pr", "review"),
                 ("issue", "create"), ("issue", "edit"), ("issue", "comment")}
_GIT_OPT_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}


def _short_cluster_f(t, valued):
    """Value attached to a short-flag cluster ending in F (-F, -qF, -F/tmp/x).

    "" when the value is the next word, None when t is no such cluster. A
    letter in `valued` takes a value, so an F after it is that value (-mF)."""
    m = re.fullmatch(r"-([A-Za-z]*?)F(.*)", t, re.S)
    if not m or any(c in valued for c in m.group(1)):
        return None
    return m.group(2)


def _fixed_shared_tmp(word):
    """True for a literal path under /tmp or /var/tmp (no $var, no $(...))."""
    raw = getattr(word, "raw", str(word))
    if "$" in raw or bashcmd._CMDSUB in raw:
        return False
    path = os.path.normpath(str(word)) if str(word).startswith("/") else ""
    return path.startswith(("/tmp/", "/var/tmp/"))


# A $(...) or `...` body that reads a fixed /tmp name: `cat /tmp/m`, `< /tmp/m`.
_SHARED_TMP_READ = re.compile(r"""\s*(?:cat\s+|<\s*)["']?/(?:var/)?tmp/[^$)"'\s]+""")


def _reads_shared_tmp(word):
    """True when a substitution in `word` reads a literal /tmp or /var/tmp file."""
    return any(_SHARED_TMP_READ.match(body) for body in getattr(word, "subs", ()))


def _check_shared_tmp_msg_file(argv):
    name = os.path.basename(argv[0])
    words = list(argv[1:])
    vals = []
    msgs = []  # -m / --message values, checked for $(cat /tmp/...)

    def nxt(k):
        return words[k + 1] if k + 1 < len(words) else ""

    if name == "git":
        j = 0
        while j < len(words) and str(words[j]).startswith("-"):
            j += 2 if str(words[j]) in _GIT_OPT_WITH_VALUE else 1
        if j >= len(words) or str(words[j]) != "commit":
            return None
        for k in range(j + 1, len(words)):
            t = str(words[k])
            f = _short_cluster_f(t, "mcCtuS")
            if t == "--file" or f == "":
                vals.append(nxt(k))
            elif t.startswith("--file="):
                vals.append(bashcmd.Word(words[k].raw[len("--file="):]))
            elif f:
                vals.append(bashcmd.Word(words[k].raw[len(t) - len(f):]))
            elif t == "--message" or re.fullmatch(r"-[A-Za-z]*m", t):
                msgs.append(nxt(k))
            elif t.startswith("--message=") or re.fullmatch(r"-m.+", t, re.S):
                msgs.append(words[k])
    elif name == "gh":
        if len(words) < 2 or (str(words[0]), str(words[1])) not in _GH_BODY_CMDS:
            return None
        # -a/-r are booleans on `pr review` (approve, request-changes).
        valued = "BbHlmpTtR" if str(words[1]) == "review" else "aBbHlmprTtR"
        for k in range(2, len(words)):
            t = str(words[k])
            f = _short_cluster_f(t, valued)
            if t == "--body-file" or f == "":
                vals.append(nxt(k))
            elif t.startswith("--body-file="):
                vals.append(bashcmd.Word(words[k].raw[len("--body-file="):]))
            elif f:
                vals.append(bashcmd.Word(words[k].raw[len(t) - len(f):]))
    else:
        return None
    if not (any(v and _fixed_shared_tmp(v) for v in vals)
            or any(m and _reads_shared_tmp(m) for m in msgs)):
        return None
    return ("shared-tmp-msg-file",
            "A commit message or PR/issue body read from a fixed name under /tmp or "
            "/var/tmp is blocked: every user and agent on the host shares that path, so "
            "if another job owns the name your write fails and its stale text is used "
            "instead. Pass the text on stdin (`git commit -F - <<'EOF'`, "
            "`gh ... --body-file -`), or use `f=$(mktemp)` and pass \"$f\".")


def _is_dynamic(word):
    """True when the word holds a $(...) or `...` (its value is computed)."""
    return bashcmd._CMDSUB in getattr(word, "raw", "")


_GIT_COMMIT_PROSE_REASON = (
    "A `git commit` with a multi-line -m message, or more than one -m, puts prose "
    "on the shell command line, where an apostrophe, parenthesis or backtick in it "
    "is read as shell syntax. Pass the message on stdin with "
    "`git commit -F - <<'EOF'` (a quoted heredoc), or write it to `f=$(mktemp)` "
    "and use `git commit -F \"$f\"`; never a fixed /tmp name. A single-line "
    "`git commit -m \"short subject\"` is still allowed.")

_GH_BODY_PROSE_REASON = (
    "`gh pr|issue create|edit|comment|review` with --body/-b puts prose on the "
    "shell command line, where an apostrophe, parenthesis or backtick in it is "
    "read as shell syntax. Pass the text on stdin with `--body-file - <<'EOF'` "
    "(a quoted heredoc), or write it to `f=$(mktemp)` and use "
    "`--body-file \"$f\"`; never a fixed /tmp name.")


def _check_prose_in_argv(argv):
    name = os.path.basename(argv[0])
    words = list(argv[1:])
    if name == "git":
        j = 0
        while j < len(words) and str(words[j]).startswith("-"):
            j += 2 if str(words[j]) in _GIT_OPT_WITH_VALUE else 1
        if j >= len(words) or str(words[j]) != "commit":
            return None
        msgs = []
        k = j + 1
        while k < len(words):
            t = str(words[k])
            if t == "--message" or (re.fullmatch(r"-[A-Za-z]*m", t) and not t.startswith("--")):
                k += 1
                if k < len(words):
                    msgs.append(words[k])
            elif t.startswith("--message=") or re.fullmatch(r"-m.+", t, re.S):
                msgs.append(words[k])
            k += 1
        if len(msgs) > 1 or any("\n" in str(m) and not _is_dynamic(m) for m in msgs):
            return ("prose-in-argv", _GIT_COMMIT_PROSE_REASON)
        return None
    if name == "gh":
        if len(words) < 2 or (str(words[0]), str(words[1])) not in _GH_BODY_CMDS:
            return None
        for w in words[2:]:
            t = str(w)
            if t in ("--body", "-b") or t.startswith("--body=") or (
                    t.startswith("-b") and not t.startswith("--")):
                return ("prose-in-argv", _GH_BODY_PROSE_REASON)
    return None


_COOKIE_REASON = (
    "This command contains a literal dashboard session cookie, base64(user:epoch:hmac). "
    "Typing it into a command puts the credential in the transcript again. Read what "
    "you need from where it is stored (a file or variable) without printing the value, "
    "for example decode it from a variable and print only the timestamp field."
)
_B64_RUN_RE = re.compile(r"[A-Za-z0-9+/=_-]{60,}")
_COOKIE_PLAIN_RE = re.compile(r"^[A-Za-z0-9_.@-]+:\d{9,13}:[0-9a-f]{64}$")


def _decodes_to_cookie(run):
    s = run.strip("=")
    if len(s) < 60:
        return False
    s = s.replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    try:
        text = base64.b64decode(s, validate=True).decode("ascii")
    except Exception:
        return False
    return bool(_COOKIE_PLAIN_RE.match(text))


def _cookie_runs(command):
    """Substrings of the command that decode to a session cookie."""
    out = []
    for m in _B64_RUN_RE.finditer(command):
        run = m.group(0)
        # A `name=value` cookie header glues the name onto the value.
        for cand in [run] + [p for p in run.split("=") if len(p) >= 60]:
            if _decodes_to_cookie(cand):
                out.append(cand)
                break
    return out


def _check_session_cookie(command):
    if _cookie_runs(command):
        return ("session-cookie", _COOKIE_REASON)
    return None


def redact_cookies(command):
    try:
        for run in _cookie_runs(command):
            command = command.replace(run, "[REDACTED-COOKIE]")
    except Exception:
        return "[REDACTED: redaction failed]"
    return command


_SHORT_SECRET_KEY_PARTS = {"PIN", "PASSCODE", "PASSPHRASE"}
_SHORT_SECRET_REASON = (
    "This command contains the literal value of a PIN, passcode or passphrase from "
    "config/.env. Typing it puts the value in argv and the transcript again. Pass it "
    "from the file without typing it, e.g. `cmd \"$(grep '^DOOR_PIN=' config/.env | "
    "cut -d= -f2-)\"`, or search by shape (`rg -n -o '\\b[0-9]{4}\\b' <file>`)."
)


def _short_secret_values(env):
    """PIN/passcode/passphrase values from $WORKSPACE_ROOT/config/.env. Never raises."""
    try:
        root = (env or {}).get("WORKSPACE_ROOT")
        if not root:
            return []
        lines = open(os.path.join(root, "config", ".env"), encoding="utf-8",
                     errors="replace").read().splitlines()
    except Exception:
        return []
    out = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        key, _, val = s.partition("=")
        key = key.strip().removeprefix("export ").strip().upper()
        if not _SHORT_SECRET_KEY_PARTS.intersection(key.split("_")):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if 4 <= len(val) <= 64 and val.isascii() and val.isalnum():
            out.append(val)
    return out


def _short_secret_re(value):
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(value) + r"(?![A-Za-z0-9])")


def _check_short_secret(command, env):
    if any(_short_secret_re(v).search(command) for v in _short_secret_values(env)):
        return ("short-secret-literal", _SHORT_SECRET_REASON)
    return None


def redact(command, env):
    """The command with session cookies and config/.env PIN values masked."""
    command = redact_cookies(command)
    try:
        for v in _short_secret_values(env):
            command = _short_secret_re(v).sub("[REDACTED-PIN]", command)
    except Exception:
        return "[REDACTED: redaction failed]"
    return command


# ssh options that take the next word as their value (-p 22, -o Opt=v, -i key).
_SSH_VALUED = set("bBcDEeFIiJLlmOopQRSWw")
_MAX_SSH_DEPTH = 4


def _ssh_remote_command(argv):
    """The command an `ssh [opts] host cmd...` stage runs on the remote host,
    joined with spaces the way ssh sends it, else None (login shell, no ssh)."""
    if os.path.basename(str(argv[0])) != "ssh":
        return None
    args = [str(a) for a in argv[1:]]
    pos = []
    i = 0
    while i < len(args):
        a = args[i]
        if not pos and a == "--":
            pos.extend(args[i + 1:])
            break
        if not pos and a.startswith("-") and len(a) > 1:
            if len(a) == 2 and a[1] in _SSH_VALUED:
                i += 1
        else:
            pos.append(a)
        i += 1
    if len(pos) < 2:
        return None
    return " ".join(pos[1:])


def _remote_stages(argv, depth=0):
    """Stages of an ssh stage's remote command, recursing into nested ssh. A
    remote stage with no pipe of its own inherits the ssh stage's downstream:
    its stdout comes back through ssh into that local pipe."""
    if depth >= _MAX_SSH_DEPTH:
        return []
    remote = _ssh_remote_command(argv)
    if remote is None:
        return []
    out = []
    for st in bashcmd.stages(remote):
        if getattr(st, "downstream", None) is None:
            st.downstream = getattr(argv, "downstream", None)
        out.append(st)
        out.extend(_remote_stages(st, depth + 1))
    return out


def _remote_hit(argv):
    """Rails that hold on the remote host too. rm, git push, bare cat, the /tmp
    message file and prose-in-argv are left out: they resolve paths, a cwd or
    stdin against this host, which an ssh payload does not share."""
    for st in _remote_stages(argv):
        for hit in (_check_pkill(st), _check_pgrep_loop(st), _check_orm(st),
                    _check_find_root(st), _check_docker_prune(st), _check_dev_file(st),
                    _check_systemctl_show(st), _check_env_dump(st)):
            if hit:
                return hit
    return None


def evaluate(command, env, cwd):
    """Return (label, reason) for the first rail the command trips, else None."""
    home = env.get("HOME") or None
    hit = _check_session_cookie(command) or _check_short_secret(command, env)
    if hit:
        return hit
    for argv in bashcmd.stages(command):
        hit = _remote_hit(argv)
        if hit:
            return hit
        for hit in (_check_pkill(argv), _check_pgrep_loop(argv), _check_orm(argv),
                    _check_rm(argv, env, home, cwd), _check_git_push(argv, cwd),
                    _check_find_root(argv), _check_docker_prune(argv),
                    _check_dev_file(argv), _check_zero_sink(argv),
                    _check_systemctl_show(argv), _check_bare_cat(argv), _check_env_dump(argv),
                    _check_shared_tmp_msg_file(argv), _check_prose_in_argv(argv)):
            if hit:
                return hit
    return None


def main() -> None:
    payload = hookio.read_bash_payload()
    if payload is None:
        return
    command = payload["tool_input"]["command"]
    cwd = payload.get("cwd") or os.getcwd()
    env = dict(os.environ)
    try:
        hit = evaluate(command, env, cwd)
    except Exception:
        return
    if hit:
        hookio.deny(hit[0], hit[1], redact(command, env))


if __name__ == "__main__":
    main()
