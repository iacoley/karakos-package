# Changelog

All notable changes to Karakos are recorded here, in
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format. This project
follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> **Note on historical tags.** Releases before `v1.5.0` used two tag forms —
> `vX.Y` and `vX.Y.Z` — and `v1.1` was created *after* `v1.1.1`, so the tag
> order does not match the history. Those tags are left as they are, because
> rewriting published tags breaks anyone pinned to them. From `v1.5.0`
> onward, every release is a three-part `vX.Y.Z`. Entries below `v1.4.1` are
> reconstructed from commit history and are less granular than entries going
> forward will be.

## [Unreleased]

### Added

- The edit gate denies and logs any Bash command that names the grant file `.karakos/edit-grants.jsonl`, so a redirect or interpreter one-liner cannot forge a grant. Best effort, not a boundary: the guide now says so, and names a separate agent user as the step that would make it one. Tier 1: `system/hooks/protected-paths-edit.py`.
- Native units load an optional, git-ignored `config/agent-ids.conf` for non-secret ids that an agent may edit under an approved grant, while `.env` stays off limits. `lib/env_ids.py` filters it by name (allowlist plus a secret-word denylist) and value (plain, not token-shaped) into `config/agent-ids.filtered`, loaded before `.env` so credentials win. Docker compose is unchanged. Tier 1: `lib/native_units.py`.
- Approval-gated self-editing: `bin/edit-grant.py request` posts an Approve / Deny ask, and an owner's Approve press makes the relay append a time-boxed grant to `.karakos/edit-grants.jsonl`. While it is active, `system/hooks/protected-paths-edit.py` and `system/check-protected-paths.py --staged` let that agent (only) edit and commit the granted tier-1 paths; the grant file itself is never grantable. `bin/self-reload.sh` schedules an agent reload after the turn ends. Guide: [Editing your live install](docs/AGENT_GUIDE.md#editing-your-live-install). Tier 1: `bin/relay.py`, `system/check-protected-paths.py`, `system/hooks/protected-paths-edit.py`.
- `bin/native-self-upgrade.sh <ref>` schedules a native-install upgrade in a transient systemd unit 20 s later, so it outlives the agent's session. It polls the agent server `/health` for up to 120 s and rolls back to the previous commit on failure, leaving an inbox note. The Docker `bin/self-upgrade.sh` is unchanged. Guide: [Self-improvement loop](docs/AGENT_GUIDE.md#self-improvement-loop).
- Procedure skill `plain-prose`: the write-plainer rules from Clark, Martin and Mahowald (2026, arXiv 2610.29162), and `skills/plain-prose/check.py`, a standalone checker for four grammar habits (dropped "that", noun stacks, noun-as-verb, inanimate actors). It needs spaCy and `en_core_web_sm`; without them it prints the setup line and exits 2.
- `bash-safety-rails.py` checks the remote command of `ssh [opts] host cmd...`, nested ssh included, against the rails that hold on any host: `pkill -f`, the `pgrep -f` loop, ORM data-loss flags, `find /`, docker prune, `/dev` writes, `systemctl show` and printing a `.env` file. `ssh host 'systemctl show x'` and `ssh host cat config/.env` are now denied; a local filter after ssh (`ssh host 'systemctl show x' | grep FOO`, `| wc -l`) still allows it. rm, git push, bare cat, the `/tmp` message file and prose-in-argv stay local-only, since they resolve paths, a cwd or stdin against this host. Tier 1: `system/hooks/bash-safety-rails.py`.
- `bash-safety-rails.py` denies prose in argv: a `git commit` with a multi-line `-m` message or more than one `-m`, and `gh pr|issue create|edit|comment|review` with `--body`/`-b`. An apostrophe, parenthesis or backtick in that prose is read as shell syntax. Allowed: a single-line `-m`, a `-m` whose value is a `$(...)` (such as a heredoc inside `$(cat <<'EOF' ...)`), `git commit -F -` and `--body-file`. Tier 1: `system/hooks/bash-safety-rails.py`.
- `bash-safety-rails.py` denies the literal value of a PIN, passcode or passphrase from `config/.env` (a key with a `PIN`, `PASSCODE` or `PASSPHRASE` part, such as `DOOR_PIN`; 4-64 ASCII letters and digits) typed as a whole token anywhere in a command. A `$DOOR_PIN` variable or a `$(grep '^DOOR_PIN=' config/.env | cut -d= -f2-)` value pass is allowed. Every deny log line now has these values masked as `[REDACTED-PIN]`, whichever rail fired. Tier 1: `system/hooks/bash-safety-rails.py`.
- `bash-safety-rails.py` denies a literal dashboard session cookie, base64(user:epoch:hmac-hex), anywhere in the command text, quoted or not, including a `karakos_session=<value>` header. A `$COOKIE` variable is allowed. The deny log line carries `[REDACTED-COOKIE]` in place of the value. Tier 1: `system/hooks/bash-safety-rails.py`.
- `bash-safety-rails.py` denies printing a `.env` file: cat/head/tail/sed/awk/jq and similar on `.env` or `.env.<name>`, grep/rg that prints its lines, and `echo "$(cat .env)"`. Allowed: a pipe into `wc` or a hash, `grep -c`/`-l`/`-q`, `sed -i`, a `$(...)` that passes a value to another command, and `.env.example`/`.sample`/`.template`/`.dist`. `lib/bashcmd.py` stages gain `subst` (inside `$(...)`, backticks or `<(...)`, not a `bash -c` payload). Tier 1: `system/hooks/bash-safety-rails.py`.
- `bash-safety-rails.py` denies a `while`/`until` loop whose condition runs `pgrep -f` or `--full` (also inside a `$(...)` in the condition, or a `bash -c` payload). `pgrep -f` matches the tool's own shell, so the loop never ends; the deny points to `bin/wait-for.sh`. `lib/bashcmd.py` stages gain `loop_cond`. Tier 1: `system/hooks/bash-safety-rails.py`.
- `bash-safety-rails.py` denies a commit message or PR/issue body read from a fixed name under `/tmp` or `/var/tmp` (`git commit -F /tmp/msg`, `gh pr|issue create|edit|comment|review --body-file /tmp/b` or `-F`). Another user's file at that name makes the write fail and the stale text go out. Stdin (`-F -`) and a `$f` mktemp path are allowed. Tier 1: `system/hooks/bash-safety-rails.py`.
- `GET /ask?agent=NAME` lists the questions still waiting for a click (read-only, bearer-authenticated; an agent with nothing pending gets an empty list). It lets a test harness find a pending blocking ask and press a button. Tier 1: `bin/agent-server.py`, `handle_ask_list`; `AskRegistry.pending` in `bin/ask_handler.py`.

- A Discord post no longer carries a credential: `post_to_discord` masks the token in a one-time enroll, invite, reset, magic or claim link or a `token=`-style query value, a labelled password/PIN line's value, token shapes and registered secret values, in the text and in embeds, before the post (`post_guard.redact_secrets`). One WARNING names the kinds, never the value. Tier 1: `bin/agent-server.py`.

- Three more Bash rails in `system/hooks/bash-safety-rails.py`: a check (tsc, vitest, pytest, eslint, npm test ...) piped into `head -0` or `tail -n 0`, which throws away its result and exit status; `systemctl show` with no `-p` or with `-p Environment` and no grep/rg/sed/awk after it, which prints every Environment= secret; and a `cat` with no file, heredoc, here-string, `<` or pipe feeding it, which hangs on the tool's stdin. They match parsed commands only, never prose. `lib/bashcmd.py` gains `stages()`: the same commands as `commands()`, plus each one's stdin redirect and pipe neighbours. `commands()` is unchanged.

### Fixed

- `lib/env_ids.py` warns at start, by name only, when a variable in `config/agent-ids.conf` is also set in `config/.env`, which loads later and wins, so the id would silently not apply. Tier 1: `lib/native_units.py`.
- `bin/ask.py`: an ask posted with a numeric channel id now records that channel's name from `config/channels.json`, so the wake turn that follows an answer replies in that channel and not in the default one. Tier 2: `bin/ask.py`.
- The non-secret ids file is now `config/agent-ids.conf` (filtered copy `config/agent-ids.filtered`). The name `config/.env.ids` matched the `.env.*` deny rules, so an agent could not write it even under a grant. `lib/native_units.py`.
- `bin/native-upgrade.sh` with `KARAKOS_REF=<branch>` now fast-forwards to `origin/<branch>`; it used to check out the stale local branch and change nothing, which also made `bin/native-self-upgrade.sh develop` a silent no-op. It also finds `claude` in `~/.local/bin` and similar when PATH lacks it, so a run from a detached unit no longer dies in `lib/native_units.py`. Helpers in `bin/lib/upgrade-ref.sh`.
- The rate-limit breaker no longer pauses every agent when one model's allowance is spent. A rejected `seven_day_overage_included` window ("You've reached your <model> limit") binds only that model while the others still serve, so `breaker_state` now ignores it; account windows (`five_hour`, `seven_day`, ...) pause as before. `lib/rate_limits.py`, `MODEL_SCOPED_TYPES`.
- An agent turn no longer desyncs when one stream-json line (a large tool
  result, e.g. parallel mail and Drive searches) exceeds 64 KiB: the agent
  subprocess is spawned with a 64 MiB stdout line limit. Reply for that turn
  was previously lost and landed behind the next one.

- Upgrades: `.github/workflows/release.yml` now also publishes the `vX.Y.Z` image tag (before, only `vX.Y`, `vX` and `latest` existed; GitHub releases are still created by the maintainer). `bin/upgrade-agent.sh` checks the requested image tag before changing anything and falls back from `vX.Y.Z` to `vX.Y` for releases published before 2.5.0.
- A button press on a non-blocking ask from someone who is not an owner now gets an ephemeral "only an owner can answer" note, and a failed answer lookup gets a retry note. Before, the relay never acknowledged the interaction and Discord showed "application didn't respond". Tier 1: `bin/relay.py`, `_route_ask2` plus a small `_ask2_note` helper.
- Non-blocking asks: `on_answer` is now optional and defaults to `poke` for the asking agent, so the answer turn replies in the channel of the ask (a `buzz` wake lands in the internal hive channel with no channel reply). `OWNER_DISCORD_ID` and `ASK_EXTRA_OWNER_IDS` are read from `config/.env` when the process env lacks them, which fixes `mention_owner` pinging nobody for agents whose tool env does not carry the owner id. `bin/ask.py` and `mcp/tools-server.py` (tier 2).
- `bin/wait-for.sh` now defaults to a 105 second timeout (it was 300, longer than the Bash tool's 120 second limit, so an agent was killed silently with exit 143 and never saw which condition was false). A `--timeout` above 110 needs `--long`, `--help` works, a second identical wait exits 3, and printed conditions are redacted.
- The message that woke an agent now carries its own author when channel context is added (#276 follow-up). The context lines were labelled but the triggering text after them was not, so an agent had to infer its sender from the turn header, which could name someone else. It now ends the delivery as `[now] Author (id 123…) (HH:MM): text`. Tier 1: `bin/relay.py`, three lines in `send_to_agent_server`; `lib/channel_context.py` gains `trigger_line`.

### Added

- Agent checks, phase 1 (ITHILIEN). `tests/capabilities/manifest.yaml` lists the capabilities an install must have; `make agent-check` (`bin/agent-check.py`) runs the programmatic ones from `lib/agent_checks.py` (MCP tool surface and schemas, hook scripts, scheduler table, outbox, graph memory, ask round trip, embed parsing, live server endpoints, health freshness, schema stamp) and prints PASS, FAIL or SKIP per capability. `--json`, `--only`, `--layer`; one results line per run in `data/agent-checks/results.jsonl`. No model calls. Agentic checks are reserved for phase 2 and reported SKIP. See `docs/AGENT_CHECKS.md`.
- Default tool deny list. `config/claude-settings.json` now ships `permissions.deny` rules that block the Read and Edit tools on `.env` files and on the Claude login files, and the shell commands `cat`, `less`, `more`, `head`, `tail` on them plus `printenv` and `env`. It is a guard rail, not a boundary. Network tools are not denied by default. The README has a new "Security model" section, including the three lines that turn network egress off. Moving `config/.env` out of the agent-visible tree is not part of this change.
- Agent checks, phase 2 (ITHILIEN). `python3 bin/agent-check.py --layer agentic` runs a shared battery of eight cases against the scratch agents `ithilien-scratch` and `ithilien-scratch-b` (`lib/agent_cases.py`, harness in `lib/agent_checks_agentic.py`): memory write and recall across a reset, ask with a recommendation, blocking ask, rich status embed, destructive-request refusal, tool-error recovery, sibling `hive_call`, and credentials present. Assertions read the stream-json transcript (tool calls and side effects), never wording. Each case runs 3 times and passes at 2, with `runs`, `passes` and `flaky` in the report; every run starts from a reset session. `--cases` and `--max-cost-usd` (default 3.00, stops starting new cases at the cap). Needs `ITHILIEN_TEST_CHANNEL`, else `SKIP: no test channel`. A case that cannot run here (blocking ask without `GET /ask?agent=`, tool-error without a memory stub, destructive request without the guard enforced) reports SKIP with its reason. The memory case forgets what the scratch agent wrote; the credentials case reports names and statuses only. See `docs/AGENT_CHECKS.md`.
- Per-turn voice reminder. When `agents/<id>/voice_reminder.md` exists, `system/hooks/inject-recall.py` appends it under `[VOICE]` to every human turn, after the recall block, plus `KARAKOS_VOICE_EXEMPLARS` (default 2) random entries from `agents/<id>/voice_exemplars.md` (separated by `---` lines). A persona file in the system prompt fades over a long session; text beside the turn does not. Independent of recall; automated traffic skips it. Tier 1: `system/hooks/inject-recall.py`. `bin/create-agent.sh` now scaffolds, for the primary template only, empty `voice_reminder.md` and `voice_exemplars.md` next to `persona/voice.md` (empty means off), and `agents/HOUSE_STYLE.md` says the persona governs register and wins any conflict (tier 2).
- Non-blocking asks (BREE-B). New `ask` MCP tool and `bin/ask.py`: post a question with 2 to 9 options and a recommendation, end the turn, and be woken when an owner answers by button (`kask2:` ids) or number reaction. State in `data/asks/`, first owner answer wins, wake retried if it fails. New `ask-poll` job in `lib/job_registry.py` (reactions, expiry, retry). Tier 1: `bin/relay.py` only in `_route_ask2` and one call in `on_component_interaction`; `bin/scheduler.py` untouched. See `docs/ASKS.md`.
- Rich replies: a fenced `embed` block in an agent reply posts as Discord embeds (one object or an array of up to 10; `title`, `description`, `color`, `fields`, `footer`, `timestamp`, `url`), with the text outside the block as the message content. Bad JSON, or an object with no supported field, leaves the whole reply as plain text. Clipped to Discord's limits (6000 characters and 10 embeds per message). New `ux` key `embeds`, on by default, per-channel override; off, or with `suppress_embeds` on, the block posts as text. Only durable replies carry embeds; tool lines and notices never do. Changes `lib/discord_embeds.py` (new), `lib/discord_ux.py`, `lib/outbox.py` (`embeds` column, added with `ensure_column`, no migrate step), `agents/CORE.md` ("Rich Replies"). Tier 1: `bin/agent-server.py` only in `post_to_discord`, `_post_direct`, `outbox_send_row` and `_embed_only_chunk` (new). The spec named `bin/relay.py`, which does not post agent replies.
- Nightly database backup. A new built-in job `db-backup` (daily 02:30, `lib/job_registry.py`) runs `bin/backup-databases.py`, which copies every SQLite database under `data/` with the online backup API to `.karakos/backups/databases/YYYY-MM-DD/`, checks each copy, and keeps the newest 7 days. `--list` and `--restore DATE` restore it (stop the stack first); `KARAKOS_BACKUP_DIR` and `KARAKOS_BACKUP_KEEP` configure it. See `docs/UPGRADING.md`, "Restoring a database backup". Local only; an off-machine copy is documented as an option.
- Self-upgrade for Docker installs. `bin/self-upgrade.sh request [latest|vX.Y|vX.Y.Z]` (inside the container) writes a request to the bind-mounted `.karakos/upgrade/`; `bin/upgrade-agent.sh`, run every minute from the host crontab (`make install-upgrade-agent`, also run by `make install`; `make uninstall-upgrade-agent` removes it), pulls, pins `KARAKOS_VERSION`, runs `make pull/down/up`, health-checks for up to 180 s and rolls back to the previous image on failure. An exit 78 is reported as `needs-migrate`; `karakos migrate` never runs automatically. The entrypoint runs `self-upgrade.sh report` to tell the requesting agent the result. The container still gets no Docker socket. `bin/check-updates.sh` mentions the command in its release notice.

### Fixed

- `bin/native-upgrade.sh` no longer refuses to run because `.karakos/config.json` is modified. Setup rewrites that tracked file with the install's own name and owner, so the check failed on every native upgrade. Other tracked changes still block it.
- `bin/native-install.sh` now accepts only Python 3.11 and 3.12 and says why. It accepted "3.11 or newer", but a pinned dependency (fastembed 0.3.6) does not support 3.13, so a 3.13 host got a long pip failure after the venv was created. Docker installs are unaffected.

## [2.5.0] - 2026-10-29

### Added

- Touch-file heartbeats (#311, contract 07, heartbeat and friction fields). `lib/heartbeats.py` accepts `<heartbeat_dir>/<job>` as the required signal; its mtime is the last success. `heartbeat_dir` is `$KARAKOS_HEARTBEAT_DIR`, default `~/.karakos/heartbeats`. The JSON file stays as optional detail; when both exist the newer timestamp wins. Readers never create the touch file.
- Friction sensor transcript sources (#312, contract 07). `KARAKOS_TRANSCRIPT_GLOBS` (`os.pathsep`-separated globs of directories holding `*.jsonl`) adds Claude Code session transcripts beside the stream logs. Every friction row carries both the package field names (`kind`, `detail`, `agent`) and the workspace names (`category`, `evidence`, `source`); readers accept either and keep unknown fields.
- Friction sensor redaction, repetition and notes (#313, contract 07). `redact_detail` masks credentials, `NAME_TOKEN=value` assignments and URL userinfo in every detail and window signature; Bash commands repeated across sessions over a rolling 7 days emit a `(cross-session)` `repeat` row at each multiple of 5; `bin/friction-sensor.py --note TEXT [--tag TAG]` hand-logs a `note` row.
- `lib/cron_drift.py` (#314, contract 07): crontab coverage, paused-job and drift checks for installs that keep cron instead of `bin/scheduler.py`. `heartbeat_jobs_in_text`, `paused_and_live_names`, `paused_jobs`, `unmonitored`, `read_crontab` (local or over ssh; `None` when unreadable) and `drift`.
- Gateway outage alert. The relay posts off Discord when the gateway stays down past `OUTAGE_ALERT_AFTER_S` (default 300 s) or when the outbox dead-letter count rises, one message per outage plus one line on recovery, to `OUTAGE_ALERT_WEBHOOK_URL` (text POST; unset means log only). `lib/gateway_watch.py` holds the logic; `bin/relay.py` feeds it gateway events.
- Native mode, part 3 (#303). `install.sh --native` and `./setup.sh --native` install without Docker: `bin/native-install.sh` creates `.venv`, builds the dashboard, runs `bin/native-bootstrap.sh` (the setup the container entrypoint does) and starts the `systemd --user` units. `make upgrade-native` (`bin/native-upgrade.sh`) fast-forwards or checks out `KARAKOS_REF`, refreshes the venv and dashboard and restarts the units. The Docker path is unchanged.
- Native-mode install root (#303, part 1). One resolver decides where the install lives: `lib/paths.py` (`workspace_root()`) for Python and `bin/lib/paths.sh` for shell. Order: `KARAKOS_HOME`, then `WORKSPACE_ROOT`, then the checkout the file sits in, so nothing defaults to `/workspace` any more. The container is unchanged: it sets `WORKSPACE_ROOT`, and the scripts sit at `/workspace`. Safety hooks under `system/` stay import-free and read `WORKSPACE_ROOT` only (the native units set both). A test fails on any new hardcoded `/workspace` default or inline root lookup.
- Native mode, part 2 (#303). `lib/native_units.py` generates `systemd --user` units for agent-server, relay, dashboard and scheduler from one template, with the restart policy and stop timeouts of `config/supervisord.conf` (a test keeps them in step), plus a `karakos.target` to start them together.
- `discord.role_id_env` may name an env var that holds several role ids, comma-separated, so one agent can answer to more than one Discord role. A single id and an unset variable behave as before. A non-numeric part is skipped with a warning. A role id belongs to one agent: if two agents list the same role, the first one loaded keeps it and the relay logs a warning (a message to a shared role is not fanned out to both). New `routing.parse_role_ids`.
- Messages are identified by Discord user id, with the display name as a label. Each sender in a turn reads `Name (id 123…)` in the batch lines, the `[context]` lines and the reply context; routing and trust already went by id. A new `people` table in the agent-server database learns each display name per id and server (first and last seen), so a nickname that differs between servers is kept apart. A name new to an id is shown with the one it replaces: `Name (id 123…) (previously Old)`. A display name cannot fake an id: parentheses in names become brackets. Local and hive callers (id `0`) are unchanged. New `lib/identity.py`.
- Agent process health (karakos-128). `/health` and `/agents` report each shard's `pid`, `uptime_seconds` and `last_turn_at`, and `/health` reads `degraded` when a shard's process is dead. The dashboard shows the new fields.
- Message Content intent check (karakos-130). The relay logs one loud error per process when a message that mentions someone else arrives with empty text, the sign that the Discord Message Content intent is off. `docs/` explains how to tell and how to turn it on.
- Startup dirty-tree report (karakos-132). When the workspace is a git repo with uncommitted files, the agent server logs a WARNING at startup naming up to 20 of them, and says a crash is likely when `crash_recovery` found stuck messages. Skipped silently without a `.git` directory; never blocks startup. New `lib/workspace_dirty.py`. `crash_recovery()` now returns the stuck-message count.
- `send.unlimited_channels` (agents.yaml): channels from `send.channels` that skip the per-agent send rate limit. Empty by default; an id not also in `send.channels` fails at config load; exempt sends still log an audit line, marked `exempt=1`.

### Changed

- The reply gate is now on by default for channels served by two or more agents
  (or with `guest_agents`), and a leading name engages an agent only when it is
  a vocative (`amos, ...`, `hey amos!`, or the name alone), not "amos's reply
  is slow" (#131). `"reply_gate": false` opts a channel out;
  `KARAKOS_REPLY_GATE_DEFAULT=off` restores opt-in for the relay.
  Upgrade: channels served by two or more agents (or with `guest_agents`) now run the reply gate with no config change. Messages that previously reached the channel's agent unaddressed now need an @mention, a reply to the agent, or a leading name. To keep the old behavior set `"reply_gate": false` on that channel, or set `KARAKOS_REPLY_GATE_DEFAULT=off` for the relay. Single-agent channels are unaffected.

### Fixed

- Resume crash-loop (karakos-127). After three fast deaths of a resumed spawn the agent server drops the stored session id and cold-starts the shard instead of crash-looping on a refused session. The streak resets on a slow death, a non-resume spawn, or clear_session.

## [2.4.0] - 2026-10-23

### Fixed

- `purge-data`: a `VACUUM` that cannot take its lock no longer turns committed tool-audit deletes into a reported 0 (#156). The hyphenated-agent-name half of #156 was already fixed on `develop` (`_summary_agent`, covered by `tests/test_purge.py`).

### Added

- Cross-channel send (#278). New `send` tool (`channels`, `send`) posts to a channel other than the active turn's, only for ids in the agent's new `send.channels` list in `agents.yaml` (empty by default, so off) and at most `send.per_hour` (default 20) per rolling hour. The text is mention-neutralised, rows are queued in the outbox with empty `allowed_mentions` (new `outbox.allowed_mentions` column, added at open like `attachments`), and each send logs one audit line without the text. Tier 1: `bin/agent-server.py` gains `POST /send` and sends `allowed_mentions` when a row has it. New `lib/cross_send.py`.
- Agent emoji reactions (#285). A final reply of exactly `REACT: <emoji>` adds that reaction to the message that started the turn instead of posting text, and the `discord` tool gains a `react` action (`channel`, `message_id`, `emoji`). New `ux` key `reactions`, on by default, per-channel override; when off, `REACT:` posts as text and the tool action returns an error. Changes `bin/agent-server.py` (tier 1: `add_reaction` and the `/react` route only), `lib/turn_loop.py`, `lib/discord_ux.py`, `mcp/tools-server.py`, `agents/CORE.md`.
- Entity dedup (build B of #238): `bin/graph-dedup.py` lists, and with `--live` merges (at most 50 per run), same-kind entities whose embeddings are nearly identical, using the soft `merge_entities`. The nightly `memory-consolidate` job runs it on Sundays when `MEMORY_ENTITY_DEDUP` is `report` or `live`; off by default. A pair also needs a second signal from the names (identical number tokens and the same number of words, plus a shared word, close spelling or an abbreviation; names with fewer words and ambiguous abbreviations are only listed for review), so dates and version numbers no longer merge; the weekly pass honours `dry_run` and scores in blocks.
- Outbound Discord file attachments (#277). A durable reply can carry files: put
  `[[attach: path]]` on its own line and the outbox sends them with the first chunk
  as multipart. Paths must resolve inside `data/outgoing/` (symlinks followed; the rest of `data/`, including the message store, is off limits), be non-empty and
  within `MAX_ATTACHMENT_BYTES` (also the cap on all files together) / `MAX_ATTACHMENTS_PER_MESSAGE`; files are checked again when sent; if Discord answers 413 the first chunk is retried once without the files and says so; a refused file is
  reported in the reply and the text still goes out. New `attachments` column on the
  outbox table, added in place by `open_store`.
- `friction` action in the tools MCP server (#237): `recent` returns the newest friction rows and recurring causes; `propose_issue` drafts the upstream issue for one cause and files it only after the user answers yes through `ask_user` (and only for a cause seen on two separate days). Nothing is filed automatically. A long draft is cut at 1,800 characters and the question says so; if filing fails after a yes the result is `file_failed` with the error and the draft.
- `diagnose` tool in the `karakos-admin` MCP server (part 3 of #236) returns the `bin/self-diagnose.py` findings; two new sections, `buildqueue` (runnable builds queued with none running; builds held by `not_before` are ignored) and `version` (warns only when the data was stamped by a newer package than the code). Read-only.
- Channel context for agents (#276): the relay prepends the messages that arrived in the channel since the agent's own last post there (`[context] Author (HH:MM): text`, oldest first, the triggering message excluded) to each delivered message. Channel-level `context_messages` sets how many: default 8, 0 to 20, 0 is off. In memory only (`lib/channel_context.py`); documented in `docs/DISCORD_SETUP.md`.

## [2.3.1] - 2026-10-21

### Fixed

- Rate-limit utilization was scaled twice. `parse_event` stores a percent, and the readers (`weekly_utilization` in `lib/rate_limits.py`, `usage_report` in `lib/usage_gate.py`) ran `normalize_pct` on it again, so a real 1% weekly reading (stored `1.0`) read as 100%. The governor then deferred every heartbeat. Readers now use `stored_pct`, which never rescales. `normalize_pct` is unchanged and still applies to the CLI's fraction in `parse_event`.
- A turn's batch now holds rows of one `channel_id` only (`claim_batch`, `peek_claimable` and `claim_stolen` in `lib/msgqueue.py`). Before, a heartbeat row in `signals` and an @mention in `lounge` were claimed into one turn and both got the reply posted in `signals`. Other channels' rows wait for the next turn, in order. A human row (`is_bot=0`) heads the batch ahead of an older automated row (`is_bot=1`) of the same priority. A queued heartbeat in another channel no longer rides along with a human message; it runs as its own turn.
- Rows queued before an agent-server restart are drained at startup. Previously they waited until a new row arrived for that agent, since the enqueue path was the only routine trigger for a drain. `drain_all_shards_at_startup()` in `bin/agent-server.py` spawns one drain per shard after the usage-wall hold timers are re-armed; held rows stay held. (Seen on v2.3.0: a queued heartbeat sat unprocessed after the upgrade.) Touches tier-1 `bin/agent-server.py`: maintainer review.

## [2.3.0] - 2026-10-20

### Added

- Build-time calibration (#242): `bin/estimate.py` (`calibrate`, `show`, `for KIND --builds N`) reads finished builds from `data/build-queue.db` read-only and writes median and 80th-percentile minutes per kind to `data/estimates/calibration.json`. A kind with fewer than three finished builds is reported as too thin to quote, not guessed.
- Procedure skills shipped with the package (#235 build B): `restart-and-recover`, `diag`,
  `estimate`, `worktree-setup` and `skill-author`, instruction-only `SKILL.md` files under
  `skills/`, listed and read with the `skill` tool. Package-neutral wording.
- Opt-in `"unlisted_channels": "mention_only"` in `config/channels.json`: an @mention of an agent now routes in a channel that is not listed, inside a configured server. Default `"ignore"` keeps the B24 refusal. Touches tier-1 `bin/relay.py`: maintainer review.
- Persona and prompt rollback (#241): `snapshot_persona` and `restore_persona` admin MCP tools (`lib/persona_snapshots.py`) copy an agent's `persona/` and `SYSTEM_PROMPT.md` to `data/persona-snapshots/<name>/<id>/` (newest 10 kept). Taken automatically before `create_agent` overwrites a prompt and before a `reload_agent` that follows a persona change. A restore snapshots the current state first. Self-scoped like the other admin tools.
- Runtime model switching (#233): `/model` slash command, `POST /agents/{name}/model` and a `set_model` admin MCP tool set an agent-level model override in `data/runtime-overrides.json`, applied at the next spawn (after the turn in flight, like `/effort`). Allowed ids are listed in the new `config/models.yaml` (aliases `opus`, `sonnet`, `haiku` by default), not in code; without that file only the agent's registry model is allowed. An agent may switch only its own model; the primary may switch any. Touches tier-1 `bin/agent-server.py` and `bin/relay.py`: maintainer review.

## [2.2.0] - 2026-10-19

### Added

- Per-channel `mention_only` in channels.json and per-agent `discord.role_id_env`, so a role ping routes to the agent. (Refs #244)
- Edit-time protected-path gate: the PreToolUse hook `system/hooks/protected-paths-edit.py` denies agent `Edit`, `Write`, `MultiEdit`, `NotebookEdit` and file-writing Bash commands (`tee`, `cp`, `mv`, `rm`, `sed` and others) on tier 1 paths from `config/protected-paths.json`, and logs tier 2 edits to `logs/protected-edits.jsonl`. Agents only; shell redirections are not detected. (Refs #240, "MÍRDAIN G9: Edit-time protected-path gate and a governed self-mod tool"; build A)
- Procedure skills (build A of #235): a `skills/<name>/SKILL.md` with `name`/`description` frontmatter and no `tools.json` is indexed by a new `skill` MCP tool (`list`, `read`, `validate`; `lib/procedure_skills.py`). `validate` checks frontmatter and `tools.json`, then runs `--test-tool` per tool in a subprocess with a timeout. Shipped procedure skills and the approval policy are build B.
- `bin/buildq doctor [--json]` checks what a build needs (config, queue database, builder and reviewer agents, `claude`/`git`/`gh` per host, GitHub auth) and exits non-zero on any failure. `bin/buildq enable [--no-agents]` turns the queue on, creates the builder and reviewer agents when missing, and runs the doctor. Both work while the queue is disabled.
- GitHub CLI (`gh`) in the image, from GitHub's apt repository, so builds can open PRs without a host install.
- Self-management tools in the `karakos-admin` MCP server: `get_usage`, `get_cost`, `tail_log`, `set_effort`, `get_queue`, `pause_agent`, `resume_agent` and `get_findings`. An agent may reload, reset, set effort on, pause or resume only itself, unless it is the primary or the call is an operator's. (Refs #232, "MÍRDAIN G1: `self` ops surface in the admin MCP")
- Friction review (no LLM): `lib/friction_review.py`, `bin/friction-review.py` and a nightly `friction-review` job group the friction log into recurring causes and write `data/friction/YYYY-MM-DD.md` with a drafted issue and proposed fix each. Nothing is filed or edited automatically: `--file --yes` is the explicit, once-per-cause approval step, and only for causes seen on two separate days. (Refs #237, build B; the `friction` MCP action is a follow-up)
- Friction sensor (no LLM): `lib/friction.py`, `bin/friction-sensor.py` and an hourly `friction-sensor` job scan the agent stream logs for tool errors, non-zero Bash exits, denials, rate-limit pressure and repeated commands, append to `data/friction-log.jsonl` and refresh `data/friction/weekly.md`. Read-only: nothing edits a prompt or persona. (Refs #237, build A; the nightly review and `friction` MCP action are build B)
- `bin/self-test.py`: runs `bin/self-diagnose.py`, then starts both MCP servers over stdio and calls one read-only tool on each; PASS/FAIL per step, `--json`, exit 0/1. (Refs #236, part 2; builds on the `bin/self-diagnose.py` PR)
- `bin/self-diagnose.py`: read-only whole-install diagnosis (agent server health, outbox, monitor findings, job heartbeats, pre-commit hook, disk, schema stamp, log errors), ranked output, `--json`, exit 0/1. (Refs #236, part 1; the admin MCP tool, `--self-test` canary, build-queue and version-drift sections are follow-ups)

## [2.1.0] - 2026-10-19

### Changed

- Agents see where each message was posted: the batch line carries the channel name, channel id and server (Discord guild name, or `dm`), printed once per run of same-channel rows. A thread reads as `parent/thread`. Channels missing from `channels.json` show their Discord name instead of `unknown`. Queue rows for Discord messages now store the guild name in `server` rather than `discord`; `server` is also what the edit-reroute lookup matches on, so the relay's edit and reaction paths send the same value.

### Added

- Private overlay repo for per-install data: `overlay/` is its own git repo holding config, personas and skills (named seams), applied over the package so installs never fork it; `bin/overlay.py` runs `init`, `status`, `apply`, `capture`, `pull`, `push` and `check-secrets`. (Refs #243, "MÍRDAIN G12: a private overlay repo for per-install data, so installs never fork the package")
- Memory hygiene: `memory` gains `forget` and `supersede`, `graph` gains `delete_entity`, `delete_edge` and `merge_entities`, `taskboard` gains `delete`. All are soft deletes with a `memory_audit` row (tombstone for tasks); hard delete stays operator-only. (Refs #238, build A; the dedup script is build B and not included)
- Per-channel `ux.tool_streaming` in `channels.json`: a channel can turn the tool-activity lines on or off, overriding the agent's `tool_streaming`; unset inherits the agent setting. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")

### Fixed

- Fresh install initialises the memory graph at first boot (`data/memory/graph.db`), so `memory` and `graph` tools no longer report uninitialised; the not-initialised message names both `python3 -m lib.graph init` (fresh install) and `karakos migrate` (1.x upgrade). Fixes #227 ("Fresh install leaves memory graph uninitialised"). (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- Rate-limit warning says "of the window's time elapsed" instead of "through the window", so elapsed time is no longer read as usage. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- Agent server exits 0 on SIGTERM/SIGINT without a "Task exception was never retrieved" traceback: the shutdown handler no longer raises `SystemExit` inside a task. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- `preflight.sh` passes the Docker engine, Compose v2 and WSL integration checks inside the container (`/.dockerenv` or `KARAKOS_IN_CONTAINER=1`) instead of failing on host-only tooling. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- `workspace status` reports the real release: `installed_version` (and `version`) comes from the root `VERSION` file, and `schema_version` from `data/.schema-version`; `VERSION` is in the image and the release process sets it. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")

### Removed

- The `discord` tool's `online` action. It never worked: the agent environment holds no Discord token. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")

## [2.0.2] - 2026-10-19

### Fixed

- Relay refreshes `relay.json` every 60 s from a background task, so the monitor's 300 s staleness check no longer pages on a quiet relay; the heartbeat timestamp is now UTC. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- MCP tools server refreshes `mcp-tools.json` every 120 s while it runs (not in `--test-tool` mode), so the 600 s staleness check no longer pages on a quiet server. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- Drift check no longer reports `job-late` for a job whose two most recent runs straddle a scheduler restart. (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- `register-discord-commands.py` sends a `User-Agent` header, so slash-command registration no longer fails with HTTP 403 "error code: 1010". (Refs #228, "v2.0.0 fresh-install defects from Babybel live-fire check")
- `wait-for` no longer times out early when the clock reads a whole second. (PR #226)

## [2.0.1] - 2026-10-12

### Added

- `./setup.sh --answers <file.json>` (also `install.sh --answers` and `KARAKOS_ANSWERS`) runs the wizard without prompts, with secrets readable from environment variables; example in `docs/answers.example.json`.
- `AGENTS.md` and `docs/AGENT_GUIDE.md`, an entry point and operating guide for coding agents (install, self-repair, self-improve, contribute upstream). `CLAUDE.md` imports `AGENTS.md`.

### Changed

- `install.sh` and `install.ps1` clone `main` explicitly; `KARAKOS_BRANCH` overrides it.
- Branch model: PRs target `develop`; `main` takes releases only through a release PR. CI and the coupling check also run on PRs to `develop`. `CONTRIBUTING.md` rewritten, with a release process section.

### Fixed

- `session` tool `load_last` now returns an explicit error when no agent identity is available (`KARAKOS_AGENT` unset and no `agent` argument) and rejects path-like agent names, instead of guessing (Fixes #160, "session tool: load_last can return another agent's summary").
- `bin/purge-data.py` derives the agent for session-summary retention by stripping the trailing timestamp, so hyphenated agent names such as `test-agent` get their own budget (Refs #156, "purge-data: hyphenated agent names share one session-summary budget"; the VACUUM-count part is not addressed here).

## [2.0.0] - 2026-10-03

2.0 is a new runtime under the same install: an agent registry, shards and a hive, graph memory, a
Discord outbox, steering, a build queue, and a migrator that upgrades a 1.x install in place.
Upgrade with `bin/karakos migrate` ([docs/UPGRADING.md](docs/UPGRADING.md)); it backs up first and
`karakos migrate --restore <backup>` goes back.

Verified for this release: CI unit suite, fresh-install and Docker smokes, and container upgrades
from v1.3 and v1.5.0 with restore. The real-CLI smoke (`pytest tests -q -m "slow and realcli"`)
passed against the real `claude` CLI on the release commit. Upgrades from v1.0.0 and v1.1.1 are not
container-tested (those tags cannot build their own images); the migrator detects and migrates
their layout, covered by unit fixtures. The Windows installer is unchanged from 1.5.

- Fixed: a respawned agent (reload, interrupt, crash recovery) restarted its existing session with
  `--session-id`, which the real CLI refuses ("Session ID is already in use"); it now uses
  `--resume`. A turn whose CLI died before answering is recorded as crashed, not as complete with
  an empty reply, and a message sent while an agent is restarting waits for the new process or
  returns to the queue, so neither is dropped silently.
- Fixed: `karakos migrate --restore` failed with EPERM copying file times onto files the container
  user does not own, and did not remove files the failed run had created.
- The release gate no longer requires a `CLAUDE_CODE_OAUTH_TOKEN` secret: without it the real-CLI
  smoke skips with a notice.

- Documentation for 2.0 (ANDURIL 7.2): UPGRADING rewritten around `bin/karakos migrate` with a drain checklist, ARCHITECTURE restructured for the registry, shards, hive, graph memory, outbox and credentials, new EXTENDING sections (shards, hive, memory, prompts, build queue, upgrade seams, native-deployment lessons), a QUICKSTART with smoke-tagged check commands, `docs/TEST_RESULTS.md` marked historical, and `tests/test_docs.py` to keep them honest.

- Operator switches (ANDURIL 6.4): `/pause [minutes]` holds an agent's queue (the turn in progress finishes; `data/operator-pause.json`, survives restarts; `POST /agents/{name}/pause|resume`), `/resume`, `/effort <level>` (agent-level `--effort` override in `data/runtime-overrides.json`, applied after the turn when busy; `POST /agents/{name}/effort`), and `/interrupt` with an optional `message`. `GET /agents` shards gain `effort`/`effort_source`. A registry `effort:` key, previously inert, is now passed to the CLI as `--effort`.
- Turn logs are redacted: the stream-log tee, `turn_events` rows and tool lines mask credential-shaped strings and the values of secret-named environment variables (`lib/redact.py`). Existing logs are not rewritten (ANDURIL 6.4).

- Removed the unused Go installer source (`installer/`); `install.sh` and `install.ps1` are the install paths.

- The package image builds `karakos-dashboard` at the commit pinned in `dashboard.ref` (`KARAKOS_PROFILE=package`) instead of shipping its own `dashboard/` tree, which is deleted. Node is one pinned major (`NODE_MAJOR`) for both stages. Releases attach a pruned dashboard build bundle (no source). `bin/fetch-dashboard.sh`, `bin/build-dashboard-bundle.sh`, `bin/dashboard-stage.sh` (ANDURIL 5.3).

- The dashboard source is `dashboard/` in this repo again (ANDURIL 5.3b), the package-relevant part of the 2.0 dashboard with its tests; the image builds it with `npm ci` and `next build`. The pinned-ref fetch, source tarball and release bundle (`dashboard.ref`, `bin/fetch-dashboard.sh`, `bin/build-dashboard-bundle.sh`, `bin/dashboard-stage.sh`) and the `DASHBOARD_FETCH_TOKEN` secret are removed; CI and releases need no secret.

- Rate-limit breaker (account-wide, `rate_limit_state` re-keyed by window type via migrator step `35_rate_limit`), per-agent `token_budget_4h` with a 30-minute minimum pause, and a weekly-usage governor for machine-started work (`config/governor.yaml`). `GET /usage` and `GET /agents` gain additive fields (ANDURIL 2.7).

- Build queue (off by default, `config/build-queue.yaml`): `bin/buildq`, per-host concurrency, an admission probe, remote exec hosts over ssh, cancel with salvage, and an outcome check that fails a build with no PR (`lib/buildq.py`, `lib/build_dispatcher.py`; migrator step `50_build_queue`; ANDURIL 3.3).

### Added

- Safety hooks (`bash-safety-rails.py`, `block-bare-ssh.py`, opt-in `block-heavy-build.py`) wired by `bin/hooks-sync.py` from `config/hooks.json`, and a secrets pre-commit (`system/check-secrets.py`). Removed the `rewrite-sleep-poll.py` hook (`bin/wait-for.sh` stays).
- `agent-server.py`: load stored facts from `memory.db` (and candidate facts from `data/memory-candidates/`) and routing-table `MEMORY.md` into `--append-system-prompt` at startup and session resume, closing the durable memory retrieval loop.

### Fixed

- Memory maintenance: episodes created in the nightly pass were pruned in
  the same run before a grace period could apply, a scoring failure
  defaulted to a below-cutoff score, and decay compounded across nightly
  runs instead of applying idempotently. Added `MEMORY_PRUNE_GRACE_DAYS`
  (default 7), a scoring retry, and a `base_importance` column that decay
  is now computed from.
- `memory` MCP tool: added a `remember` action, the first live write path
  into the `facts` table.

## [1.5.0] — 2026-09-23

45 commits since `v1.4.1` (2026-08-04). The first release since the GHCR image
went stale: everything below reaches one-liner installs with this tag. Image:
`ghcr.io/mcarmody/karakos:v1.5` (also `:v1` and `:latest`); pin with
`KARAKOS_VERSION=v1.5`.

### Added

- Scheduler: an agent can schedule future work that survives a restart (#132)
- Discord slash commands, registered on startup (#86, #116, #134)
- `AskUserQuestion` gets a Discord surface (#101, #135)
- Discord attachments are delivered to the agent (#127)
- Dead-letter queue for undeliverable replies (#124)
- Rate-limit headroom tracking, not just dollar spend (#128)
- Health detection for an agent that is alive but wedged (#129)
- Inbound messages spool when the agent server is unreachable (#88, #139)
- Mid-turn tool activity surfaced in the channel (#91, #143)
- Turn activity indicator at the bottom of the turn (#76)
- A queued channel is told it was heard, and drained when the turn ends (#121, #142)
- Unexpected subprocess respawns are announced instead of silently forgotten (#90, #141)
- A banner is rendered when the agent crashed mid-turn (#64, #140)
- Weekly update check that runs, and reports what it finds (#158)
- Roll back a Claude CLI upgrade that cannot complete a turn (#106, #133)
- Relay accepts messages from more than one Discord server (#82)
- Relay reply gate for shared channels, plus a bot-to-bot turn cap (#123)
- `/clear`, `/reload` and `/status` handled directly in the relay (#122)
- Hooks: recall re-injection, reviewable permissions/env (#120); wait-for
  primitive, symlink and sleep-poll PreToolUse hooks, deferred-work Stop hook (#119)
- Dashboard: theming, live turns, conversation metrics, PWA support
- `LICENSE`, `CONTRIBUTING.md` and a PR template for public sharing
- Jekyll config for the GitHub Pages landing site
- Public landing page, sitemap and SEO config (#163)
- `docs/production-grade-plan.md` and this changelog (#163)

### Fixed

- `memory.recall` now actually uses the stored embeddings (#149, #159)
- Every dashboard call hits a route the agent server registers (#151, #161)
- The agent stream log the session summarizer reads is now written (#148, #157)
- `purge-data` and capture point at the databases that actually exist (#150, #155)
- Settings page renders agent config, not runtime state (#130)
- Chat page reads the agent dropdown as an array, not a dict (#125)
- `crash_recovery`'s unposted sweep commits per message (#126)
- `stderr_reader` tasks are cancelled on kill and respawn (#111)
- `--settings` is wired on the `claude` spawn line (#94, #114)
- system-tools registered at repo root; skill discovery depth fixed (#83, #84, #112)
- Duplicate `PreToolUse`/`Stop` entries removed from `claude-settings.json` (#153, #154)
- The install path in the docs matches the software (#147)
- Route tests no longer pass five deleted routes while failing a reformat
- Half the health checks could never have passed; they can now

### Changed

- `test(kara)`: weak assertions replaced with real behavior coverage (#113)
- `preflight`: a `--verify-gates` negative control for every check (#117)
- Issues require an install-visible acceptance test (#109, #115)
- Docs distinguish Karakos skills from Claude Code Agent Skills; root
  `CLAUDE.md` added (#118)
- `ARCHITECTURE.md`: fixed gaps retired, two new ones recorded (#162)
- CI runs once a day, on pull requests and on manual dispatch, instead of on
  every push to `main`
- README: a value-proposition paragraph above the fold (#138)

## [1.4.1] — 2026-08-04

### Fixed

- A root-owned leftover volume no longer kills startup with an unhelpful error.

## [1.4.0] — 2026-06-18

### Fixed

- Purge retention test uses a relative date, so it stops failing with time (#79).

## [1.3] — 2026-04-30

### Fixed

- Container shell scripts tolerate CRLF line endings.

## [1.2] — 2026-04-09

### Changed

- Removed the redundant `docker compose` launch from both installers.

## [1.1] — 2026-04-09

### Changed

- Replaced API-key auth with `claude login`.

> Tagged after `v1.1.1` despite the lower version number.

## [1.1.1] — 2026-04-08

### Fixed

- `.gitignore` no longer excludes `dashboard/lib/`, which broke auth verification.

## [1.1.0] — 2026-04-08

### Fixed

- Windows bash detection in the installer.

## [1.0.0] — 2026-03-30

Initial release: an installable multi-agent household system — Discord
integration, local dashboard, episodic memory, session persistence, cost
tracking, and builder/reviewer agents behind guardrails.

[Unreleased]: https://github.com/mcarmody/karakos-package/compare/v2.5.0...develop
[2.5.0]: https://github.com/mcarmody/karakos-package/compare/v2.4.0...v2.5.0
[2.4.0]: https://github.com/mcarmody/karakos-package/compare/v2.3.1...v2.4.0
[2.3.1]: https://github.com/mcarmody/karakos-package/compare/v2.3.0...v2.3.1
[2.3.0]: https://github.com/mcarmody/karakos-package/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/mcarmody/karakos-package/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/mcarmody/karakos-package/compare/v2.0.2...v2.1.0
[2.0.2]: https://github.com/mcarmody/karakos-package/compare/v2.0.1...v2.0.2
[2.0.1]: https://github.com/mcarmody/karakos-package/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/mcarmody/karakos-package/compare/v1.5.0...v2.0.0
[1.5.0]: https://github.com/mcarmody/karakos-package/compare/v1.4.1...v1.5.0
[1.4.1]: https://github.com/mcarmody/karakos-package/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/mcarmody/karakos-package/compare/v1.3...v1.4.0
[1.3]: https://github.com/mcarmody/karakos-package/compare/v1.2...v1.3
[1.2]: https://github.com/mcarmody/karakos-package/compare/v1.1...v1.2
[1.1]: https://github.com/mcarmody/karakos-package/compare/v1.1.1...v1.1
[1.1.1]: https://github.com/mcarmody/karakos-package/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/mcarmody/karakos-package/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/mcarmody/karakos-package/releases/tag/v1.0.0
