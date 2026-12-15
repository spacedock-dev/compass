# Codex, Claude Code, Antigravity, and Gemini CLI compatibility

The repository keeps one shared skill implementation for all clients. Platform-native wrappers are retained only when the platform owns the behavior.

| Surface | Codex | Claude Code | Antigravity / AGY | Gemini CLI | Repository contract |
|---|---|---|---|---|---|
| Package marker | `.codex-plugin/plugin.json` | `.claude-plugin/plugin.json` | `plugin.json` | `../compass-gemini/gemini-extension.json` | Each runtime receives its native root/manifest shape. Gemini's and Droid's (`../compass-droid/.factory-plugin/plugin.json`) are separate roots: see Hooks below |
| Skills | `/skills` or `$compass` | `/compass:compass` | Bundled plugin skills | **Not bundled** | Shared `skills/compass/SKILL.md`. The Gemini extension root carries hooks only, so Gemini users launch the dashboard directly rather than through a skill. The skill also runs terminal actions ([the current action table](compass/skills/compass/SKILL.md#terminal-actions)). `sessions` and `sessions waiting` (`/compass:compass sessions`, `$compass sessions`) print the client's `--sessions` list in the session instead of starting the dashboard. They were run on Claude Code 2.1.318 on macOS; a later Codex CLI 0.167.0 `codex exec` run of `sessions waiting`, with the shipped skill linked under `.agents/skills/compass`, reached a sandbox-blocked loopback refusal. The Codex interactive TUI capture records the typed-message shape, but that run was interrupted before the action executed. Antigravity and other systems' actions were not measured. Two more, `drift` and `drift again`, print the client's `--drift` reading of the Claude Code or Codex session they are typed in. Codex readings have no level. When a correction is ready, skill output points to the session page. On Claude Code 2.1.318 on macOS, headless with the plugin loaded by `--plugin-dir`, both ran with no permission prompt and refused before any press, because the fresh session was not yet on the board. For drift, `CODEX_THREAD_ID` alone names the Codex session. With both it and `CLAUDE_CODE_SESSION_ID` set, the command refuses unless `--session` names the target: Codex started inside Claude Code can inherit the outer session's id. Another harness or a shell started under Claude Code has no such marker and reads the outer Claude Code session. In Claude Code the skill's `allowed-tools` pre-approves exactly the commands in its current action table at the skill's own install path, so none asks for approval, except on Windows, where the skill's `python` spelling never matches the rule and every use asks; a deny rule in your settings overrides it until a plugin update moves the path ([HOW_TO_USE.md](HOW_TO_USE.md#ask-compass-from-inside-a-session)). Codex 0.166.0 and Antigravity 1.5.1 were measured to load the skill with that key and ignore it; the actions themselves were not run in Antigravity. A blocked loopback connection is reported as blocked, without claiming whether Compass runs. A recorded dashboard that does not answer gets the ports checked and state folder, with a warning that the command may not share the dashboard's network or machine; the skill must report this refusal without starting another dashboard. Reads still work across copies and releases. Origin-aware cleanup requires matching environment and an absent writer, or a same-machine record from an earlier boot whose start predates the local boot start; unknown provenance is preserved. Legacy records keep the older per-operation cleanup rules, and reboot recovery treats cloned machine IDs sharing one state folder as one machine ([process lifecycle](SECURITY.md#process-lifecycle-written-paths-and-apishutdown)). The earlier false "not running" result was simulated with a macOS sandbox profile denying network. The later Codex exec run measured the blocked refusal itself. The output enters the session's context ([what that sends](SECURITY.md#what-can-reach-into-a-session)) |
| Skill UI metadata | `agents/openai.yaml` | Ignored | Ignored | Ignored | Optional Codex presentation data beside the shared skill |
| MCP | Not registered by the plugin; the user registers it themselves, and [`HOW_TO_USE.md`](HOW_TO_USE.md#register-the-mcp-server-in-codex) owns that procedure. Gate and hold measured attended on codex-cli 0.146.1 (`mcp-ask-gate-0.146.1`), and a round trip ran end to end there too, answered at index 1 (`ask-roundtrip-0.146.1`). A Codex ask arrives with no session id, so its card is answerable but does not attach to a session row | Registered: `mcpServers` in `.claude-plugin/plugin.json`. Gate and hold measured attended on 2.1.239 (`mcp-ask-gate-2.1.239`), and the plugin-declared path is measured too: loaded with `--plugin-dir`, it produces the tool `mcp__plugin_compass_compass__ask_operator`, and one round trip ran end to end through it, answered at index 0 (`ask-roundtrip-2.1.239`) | Not registered. Antigravity's MCP path takes a `serverUrl` only and cannot express a stdio server without a validator change | Not registered. The Gemini extension root carries hooks only, so there is no manifest surface for it | One stdio server, `compass/skills/compass/mcp_server.py`, serving one tool, `ask_operator`. Session data still comes from reading local stores; the server exists so a session can ask the reader a question and wait. Two kinds of capture, and they answer different questions: the gate and the hold in `docs/captures/{claude,codex}/mcp-ask-gate-*.jsonl`, the round trip and the decline paths in `docs/captures/{claude,codex}/ask-roundtrip-*.jsonl`. [`SECURITY.md`](SECURITY.md) owns the contract and the standing permission it needs, [`docs/design-ask-lane.md`](docs/design-ask-lane.md) the rejected alternatives |
| Hooks | `hooks/codex-hooks.json` | `hooks/hooks.json` | `hooks.json` | `../compass-gemini/hooks/hooks.json` | Bundled per harness, each in the path that harness reads, each in that harness's own event vocabulary. The vocabularies do not overlap enough to share a file: a foreign event name is skipped with a warning on every session. `scripts/validate_plugins.py` fails the build on a foreign name or a foreign harness argument. Droid also ships in its own dedicated root `../compass-droid/` (`hooks/hooks.json`). Every hook command, the Claude `mcpServers` entry and the documented start go through `launch.py`, which parses on Python 3.6 and gives a `python3` older than the floor one sentence (or a 3.12 or newer that `uv` already holds) instead of a traceback; the hooks-only roots carry byte-identical copies. The opt-in plan summary hook needs `python3` 3.12 or newer on the harness's PATH and exits silently on older interpreters. [Plan summary setup](docs/how-to/05-plan-board.md#optional-give-each-new-session-its-lane-summary) |
| Recurring runs | Invoke the skill one pass at a time | Invoke the skill one pass at a time; a scheduler plugin can repeat it | Invoke the skill one pass at a time | Invoke the skill one pass at a time | The skill remains useful as a one-shot workflow |
| Long-analysis source | Native Codex source unsupported | Native Claude parent and admitted subagent records | Unsupported | Unsupported | Explicit page action, separate from ordinary Check progress. Source support is distinct from the disclosed model route, which may use Claude Code or Codex. SQLite permissions, a current source and a sufficient route allowance are required. [Limits and data handling](SECURITY.md#long-analysis). |

Command-shape reports cover Claude Code and Codex `PostToolUse`, tool `Bash`, with installed
hooks. Their input field was measured on macOS; the same bounded Python matcher and subprocess
containment tests run on macOS and Linux in CI. Platform-specific shell forms are not admitted.
Claude's nonzero call emitted `PostToolUseFailure`; Codex's still emitted `PostToolUse`.
A report therefore does not establish success. Other harnesses say reporting is unsupported.
`--no-irreversible` and `--no-events` disable the feature, including daemon respawn.
[SECURITY.md](SECURITY.md#irreversible-actions-hook-side-destructive-shape-matching) owns the exact
forms, exclusions, current-run retention and qualified timing contract.

Downgrading can discard checklist lines or saved annotations. Read the
[annotation-store downgrade limits](docs/design-reading-a-session.md#amended-2026-09-24-an-intent-revision-and-a-reading-hold-more)
before using an older build.

## OpenCode session stores

Compass reads the OpenCode 1.x SQLite schema and the OpenCode 2.x schema introduced by 2.3.2.
The populated 2.x store was measured on OpenCode 2.4.6 on macOS.
[Store capture](docs/captures/README.md#files).

## The Compass plugin for Paseo

| Requirement | Supported |
|---|---|
| Paseo | 0.20.2 or newer, the plugin's declared floor. The daemon and each Paseo app check it separately. Measured on 0.20.2 and 0.21.1. |
| Compass | 3.9.0 or newer. 3.8.0 was the first release with the board routes the plugin reads, but on a long Claude Code history it answered every new session as ambiguous. 3.9.0 is the first that tells a repeated Copy apart from a refused one. The panel asks you to update an older board. A board whose replies carry a newer version asks you to update the plugin instead. |
| Sessions | Claude Code and Codex. A Codex session gets its departures and no level. Other providers show that Compass can't check that kind of session yet. |
| Where it runs | Compass, the Paseo daemon and the sessions on one computer. A daemon in Docker is unsupported: the container's loopback is not the host's, and reaching the host by name is refused by the board's Host check. A daemon on a second computer is unsupported and was not tested. |
| Platforms | Measured with the daemon on macOS, from the desktop app, a desktop browser and an iPhone in both the native app and Safari. A daemon on Linux or Windows, and Android, have not been tried. |

[Use Compass in Paseo](docs/how-to/08-paseo-plugin.md) is the setup guide. Why each row reads as
it does is in [the plugin's design record](docs/design-paseo-plugin.md#what-the-spikes-measured).

## Platform-specific behavior

CI exercises the dashboard unit suite and the frontend development checks on Linux for every
change that can affect them, and on macOS for a change to platform-sensitive code and on every push
to main and nightly run. Production-bundle parity proofs run on Linux. Windows is no longer exercised by CI for the dashboard
unit suite or frontend. Local checks remain available; the capability matrix below describes the
implementation, not continuous verification on every platform.

This file owns the Python floor. The dashboard server is stdlib-only Python 3.12+, with the PEP 695
`type` aliases and generic functions setting the floor, and it runs identically regardless of which
harness launched it. `datetime.UTC` and `sqlite3.Connection.blobopen` need 3.11 as well, and the
Antigravity collector uses the second to read the last 64 bytes of a generation blob without
materialising a row that can run past 700 KB.

Plugin and source installs can offer the hybrid post-quantum key exchange `X25519MLKEM768`
only when the Python running Compass links OpenSSL 3.5 or newer. The python.org Python 3.12
installers link OpenSSL 3.0. Run `server.py --diagnose` to see the linked version and whether
the group is available.

The floor is raised when the code would use a feature of the newer version, and not when CPython
ends support for the old one. An end-of-life date is not a reason: distributions keep patching the
interpreter they ship long after it (Debian patches its own Python 3.11 through 2028), and each raise
leaves some users' `python3` too old. A new floor lands in the same change that uses what it allows.

The floor is restated in these places, which must all move together: `README.md`, `MANUAL.md`,
`CONTRIBUTING.md` (in the prerequisites, in the `runtime-floor` bullet of the quality-gate list, in the
frontend test note and in the dashboard implementation constraints), `compass/skills/compass/SKILL.md`,
`docs/promise-map.md`, `.github/PULL_REQUEST_TEMPLATE.md`, `AGENTS.md`'s quality-gate paragraph and
its `runtime-floor` row, `pyproject.toml` (`[tool.ruff] target-version` and `[tool.mypy]
python_version`), `scripts/package-cli.sh` (which refuses an older build interpreter),
`frontend/dev/supervisor.mjs` (which refuses an older interpreter for `pnpm dev`), and in
`.github/workflows/quality-gate.yml` the `runtime-floor` job and the frontend jobs that export
`COMPASS_TEST_PYTHON`, plus `release.yml`'s `verify-frontend`. The documentation-matches-code test
guards three of them, the `SKILL.md` copy and both `pyproject.toml` fields; the workflow and release
tests pin the CI interpreters, and the CLI script test pins the packaging refusal. The rest are on you.
CI runs the dashboard suite on macOS twice, on 3.12 and on the newest stable CPython, because the exit
watch in `supervise.py` takes a different branch on each. It does so for a change to the exit watch or
other platform-sensitive code, and on every push to main and nightly run; any other Python change
runs the newest-CPython leg on Linux.

| Capability | macOS | Linux | Windows | WSL2 |
|---|---|---|---|---|
| Harness discovery, dashboard, `/api/data` | yes | yes | yes | yes (Linux-side stores) |
| Pi nested and flat session stores | yes | yes | yes | yes (Linux-side stores) |
| Turn ETA, token rate | yes | yes | yes | yes |
| Task age from file birthtime | yes | falls back to mtime | yes | falls back to mtime |
| Needs-input popup, browser (tab open) | no (the server delivers it) | yes | yes | yes (host browser) |
| Needs-input popup, native (no tab) | yes (`osascript`) | not yet | not yet | not yet |
| Ask-lane popup, browser (tab open) | not needed | yes | yes | yes (host browser) |
| Ask-lane popup, native (no tab) | yes (`osascript`) | not yet | not yet | not yet |
| Gone-quiet popup, browser (tab open) | no (the server delivers it) | yes | yes | yes (host browser) |
| Gone-quiet popup, native (no tab) | yes (`osascript`, Claude only) | not yet | not yet | not yet |
| Terminal raise from the gate queue | yes (tmux, one attached client) | not yet | not yet | not yet |
| Claude quota token read (the usage fetch) | Keychain via `security`; the first read can prompt | credential file | credential file | credential file (Linux-side home) |
| Cursor quota token read (the usage fetch) | Keychain via `security`, service `cursor-access-token` | no (see below) | no (see below) | no (see below) |
| Work map (declared files and trackers) | yes | yes | no (guarded plan reads are unavailable) | yes (Linux-side files and CLIs) |

Exactly one layer delivers a given popup: the server where it has a native backend, the page otherwise. `/api/data` reports which as `native_notify`. The split covers an arriving `ask_operator` question as well as a needs-input transition, which is why the ask rows above read the same way. It covers a session going quiet too, with one asymmetry the rows record and the sentence cannot: the native layer fires off Claude's own idle hook and so reaches only Claude, while the page has no hook and fires on any harness's row when it stops looking busy. Those are near the same moment and not the same event, so the wording differs by layer. Both layers are harness-independent: the server decides once per collected row, whatever harness produced it, so a Codex gate is delivered on macOS exactly as a Claude one is. That is new. The server used to fire only from Claude's collector, which left a gate on any other harness with no popup on macOS at all while the page stood down for it.

The terminal raise is recorded only on the platform the case was measured on, so a target is never stored off macOS and every row elsewhere reports no reachable terminal. Linux needs more than a measurement: the device grammar the contract fixes admits `/dev/ttys004` and refuses `/dev/pts/3`, so widening it is a contract change and not a platform port. tmux is the only arrangement named, one attached client is required (`switch-client` moves the window every client of that session displays, so two clients means somebody else's view moves too), and a session that predates the running dashboard has no recorded target. `--no-focus` turns the whole thing off, and so does `--no-events`.

Notification delivery is best-effort by design, on every platform. The exit criterion is graceful degradation plus a reported delivery status, not a guarantee: browser notifications need the user's permission and an open tab, `notify-send` needs a graphical user D-Bus session, and a Windows toast needs an interactive session (and, from WSL, enabled interop). A backend that cannot deliver must no-op quietly, never raise.

What that status now says, and what it does not. A server-side raise about a session records one of
five outcomes: handed to this machine's notification service, the service returned an error, the
command could not be started at all, the call did not return inside its time limit, or this platform
has no backend in this build. A raise whose subject carries no session id records nothing, because
the record is keyed by session and inventing a key would be worse than the gap. A zero return from
`osascript` is the first of those and is not a delivery: it exits zero under Do Not Disturb and with
the hosting application's notifications switched off, so the call returning says the service accepted
it and nothing about whether a banner was drawn or anyone was at the desk. On a platform with no
server-side backend the page may report that it has a notification lane of its own, which is a
statement about a tab rather than about a raise: see
[DEC-19](docs/design-reading-a-session.md#dec-19-the-page-may-report-a-lane-never-a-delivery).

The unasked reading lane raises through the SERVER side of this same lane and records the same
outcome, so everything above about a server-side raise applies to a departure. The browser half does
not: the page raises on edges it computes from the payload, and a departure is not one of them, so on
Linux and Windows a departure reaches the delivery record and no banner. It also needs a working
Claude Code or Codex CLI for the session's selected reader, as a reader-requested reading does, and it is
off by default on every platform.

The operator-cockpit prototype's terminal registration is unsupported on native Windows. Its
tmux bridge consumes registration capabilities only after POSIX ownership, mode and no-follow
checks; Windows cannot pass those checks. The registration client reports this platform
restriction. Shutdown can still remove its own registration file on every platform: a separate
bounded regular-file read compares the server generation without trusting any capabilities.

Work map is unsupported on native Windows too. Its reads walk held POSIX directory
descriptors and refuse symlinks and hard links, and Windows has no equivalent in this build. A
`compass-plan.json` there is refused with the reason "guarded plan reads are unavailable on this
platform", which `--diagnose` reports. Without a settings file Work map is still listed
there and says it cannot read Work map settings on this platform.
Settings admission comes before any file or tracker CLI
read.
[Plan settings and source admission](SECURITY.md#plan-settings-and-source-admission) owns the
read rules.

To link a session to an item by its branch, Work map reads a checkout in either of Git's ref
storages: the default `files` format, or the reftable format that `git init --ref-format=reftable`
writes (Git 2.45 or newer), SHA-1 or SHA-256. It reads the files itself and runs no Git, so the Git
installed does not change the result. A reftable checkout's limits are under
[Branch matching limits](docs/how-to/05-work-map-reference.md#branch-matching-limits).

Verified by hand: on macOS, a `--daemon` server delivers the native notification with no browser tab
open at all, since the double-fork keeps the daemon in the user's own login session rather than
moving it to a new one, which is the main reason daemon mode is worth having. That confirms `osascript`
reported success, not that a banner was visibly displayed; Focus and Do Not Disturb can still
suppress on-screen display independently of whether the process is detached. See
[`docs/design-daemon.md`](docs/design-daemon.md) for how this was verified.

### `--daemon`, `--status`, `--stop`

`--daemon` detaches so the dashboard outlives the session that started it: a double-fork on POSIX,
a detached re-spawn on Windows (there is no `fork` there). Both bind the listening socket (or, on
Windows, wait for the re-spawned child to prove it bound, over `/api/health`, matching the answering
pid against the child's own so a dashboard already on that port cannot be mistaken for it) before reporting
success, so a busy port still fails loudly on every platform instead of silently in a log nobody was
told about.

The per-port state file and log live under `~/.compass`, one layout on every platform;
`COMPASS_HOME` is authoritative when nonblank, the same rule the harness store relocation variables
follow. Nothing ever removes or rotates the log, so `~/.compass` accumulates one log file per port
indefinitely. See [`SECURITY.md`](SECURITY.md) for the written-paths contract.

Other notes:

- Waiting-on-you detection reaches six harnesses of the ten. Claude Code has four sources of its own, and the fourth is about a subagent rather than the session: a member listed in the teams registry that has written no transcript was dispatched and never started, which is the shape an agent parked on a startup permission prompt takes on disk. That one is bounded at both ends, since the registry stamps a join and never ages it: a member is read this way only once it has been registered longer than a healthy agent takes to start, and only while its session is still inside the activity window. Nothing detects a gate that opens after a member has started. The registry does now carry one per-member flag, `isActive`, which Claude Code 2.1.259 sets false on a member it has finished with rather than pruning it, and that separates finished from live; it says nothing about whether a live member is blocked or busy, and an inbox never carries a reply. The flag is read only to demote a member transcript freshness already reads as running, never to promote one, because whether a hard-killed pane clears it is unmeasured. Codex has one, its bundled `PermissionRequest` hook, which was measured firing in an interactive session with the approval prompt still on screen. That hook is the whole of its gate reporting, so the capability reaches only an operator who runs Codex with approvals enabled: with approvals off no prompt opens, the hook never fires, and a quiet Codex row says only that nothing asked. The payload declares that condition beside the capability and the coverage line prints it, because nothing can read it off a config file: `approval_policy` is overridable per invocation and per project, so a global reading cannot say whether a given session will ask. Copilot needs no hook at all: its CLI writes `permission.requested` to `events.jsonl` when the dialog opens and `permission.completed` only when the human answers, joined on `data.requestId`, so the collector reads an unanswered request as a standing gate. That was measured on 1.0.78 across six interactive sessions, with the request on disk in the first frame the dialog was visible and gates standing 23 to 48 seconds. Cursor takes Copilot's route on a different store, and also needs no hook: a standing tool-call gate leaves `pendingToolExecutionContracts` non-empty on the newest blob of the chat's SQLite store, and answering it appends a blob with the map emptied. That was measured on 2026.08.11-e8db854 across four interactive `allowlist`-mode sessions, with gates standing 15 to 244 seconds and the record readable through the collector's existing read-only connection. OpenCode adds a per-project passive permission plugin; Pi adds extension UI prompt callbacks on 0.85.1 for persisted sessions, excluding startup trust. Both require events enabled, disclose their installation condition and lose standing observations on restart. The other four have no shipped gate path, so the payload declares the capability per harness and the page marks those rows rather than letting their silence read as an all-clear. Three per-harness limits ride with that: a Codex row can say a gate is open without saying which, because the event envelope drops the tool name at the hook; a Copilot row reports only whether a command or a URL is being asked about, because the command text and the model's stated reason are the class of value Compass does not read; and a Cursor row says only that a permission request is open, since the three fields that would name the tool sit in the same contract entry the reader deliberately stops short of. A Copilot session directory that holds no `events.jsonl` is not a row in any state, so it cannot report a gate either; 3 of 7 directories on the probe machine were in that position. And a Copilot gate has no liveness signal behind it: the store records the question and never records the process going away, so a session killed at its dialog reads the same as a person who walked away from one. A prompt typed into the session retires the request, which covers a session that was resumed and is working again; a session that never comes back keeps its red row until it ages out of the activity window. Cursor has the same hole and a sharper version of it: its store is append-only, so a session abandoned at a gate stays pending in the file forever, and 2 of 10 untouched stores on the probe machine still read as waiting 29.4 hours after their process exited. Its wait is therefore published only while the row is inside the activity window, which is the same freshness its title is already gated on. A Cursor subagent's gate is not read at all: a child folds onto its parent's card as a pill and its own store is never published. Delivery is not a limit: a Codex, Copilot or Cursor gate raises a popup on every platform Claude's does, on the same terms. The ask lane is a different mechanism and is not detection at all, so it does not follow that line: an `ask_operator` question is raised by the session itself over MCP, which means any harness that can register the stdio server can put a question on the board no matter what its store records. Which harnesses those are is the MCP row above.
- Re-entry commands reach two harnesses of the ten, and only where the verb was read off the installed CLI's own help rather than off its documentation: `claude --resume <session-id>` on Claude Code 2.1.261, and `codex resume <SESSION_ID>` on Codex 0.153.4. A gate-queue row for either one carries a control that copies that command; the other eight publish no session id their CLI would accept, so their rows carry no control, because a guessed verb costs the reader a failed command on top of the hunt it was meant to replace. The id is not always the one the row displays. Claude's is the whole transcript stem, since the CLI refuses the eight-character prefix a Claude row shows, and Codex's is the rollout id it already publishes. Neither CLI lets a second process onto a live conversation, and both refuse in a way that names what to do next, so the control ships with no warning attached; [`docs/design-next-ui.md`](docs/design-next-ui.md) records what each refusal looks like and [`SECURITY.md`](SECURITY.md) owns the grammar the copied token has to satisfy.
- Turn-end events reach only the four harnesses with turn-end hooks, Claude Code, Codex, Antigravity and Gemini CLI, each through the hooks bundled for it, so only their rows can tell a session that finished and went unread from one still waiting on a reply that never came. The other six (Pi, Copilot, OpenCode, Cursor, Goose and Droid) are read by scanning their stores, and their rows say the answer cannot be known there rather than guessing at it. No collector may infer a completion.
- A reader-requested reading has two reaches and neither is the whole board. A final reading rests on an observed session end, and `ended_at` is patched only by the event overlay reducer, so only the four turn-end-hook harnesses above can ever carry one. A scan-only row still reads mid-flight while it is running and claims no finality; idle, it says no end can be observed there rather than that nothing finished. A press on an idle session reaches Claude Code and Codex alone: through the last turn when a turn stop is held, whether the hook's or the one the session's own record shows (Claude Code's transcript, Codex's rollout), and otherwise up to the last recorded entry; every other harness is read only while it runs or after its end. An unasked reading never reads a turn stop, on either harness. The expected-output constraint is narrower again: only Pi publishes a demonstrated work result on its own, a validation run read under DEC-23's rules. A reading of a Claude Code or Codex session includes its checks by default wherever it can name their destination (on Codex, a session recorded by codex-cli 0.149 or later, from its own rollout and each subagent rollout the store holds for it, labelled as the subagent's; an older rollout records no exit status, and its commands are not read), names them in the notice its first press shows, and stops sending them under Pause all AI use or `--no-observer-model`. A reading you press for also puts the constraint to the model whenever the agent's own messages, or a Codex session's checks, are among what it reads; an unasked reading never sends them. On the other seven harnesses that constraint is never put to the model at all rather than answered weakly. What a reading reads against is narrower still on some harnesses: Antigravity's record is the person's typed directions alone, and Copilot, Cursor, OpenCode, Goose, Droid and Gemini CLI have no observed-record reader (Compass reads only their prompts and titles), so a press there withholds in its own sentence and spends nothing. A Codex reading is the second caller of the one bounded `codex exec` subprocess the observer model uses, and a Claude Code reading runs one bounded `claude --print`, so on every platform a press needs an absolute `codex` or `claude` on the server's PATH and reports the model unavailable without one, having spent nothing. The accepted Codex case review enables the control. The first press runs without a prior question and shows a one-time notice naming what is sent and where; Pause all AI use is remembered across tabs and restarts until Resume AI use. Reader-requested readings need no `--observer-model` startup flag; `--no-harness-usage` and its alias `--no-observer-model` refuse every model call. Every Claude Code qualification run failed, and the owner accepted its producer anyway on 2026-10-02, so a Claude Code session is read by Claude Code when an absolute `claude` is on the server's PATH and by Codex otherwise. Every model call runs in a process group of its own, and a timeout, a shutdown or a reader's Cancel kills that group: a POSIX session on macOS and Linux, where a helper that leaves the group (by `setsid` or `setpgid`) is not reached, and on Windows a kill-on-close Job Object the child is placed in while suspended, which requires a local native Windows test run and is no longer exercised by CI. The exit is watched without reaping, by `waitid` where Python's `os` has it (Linux, and macOS from Python 3.13) and a kqueue exit filter otherwise (macOS on Python 3.12), so the group can be swept while its leader still holds the id; the reap and the end of signalling are one step under the group's lock, and an exit neither can watch is polled rather than guessed. The poll reaps the leader, so on that path helpers still in its group after a normal exit are not swept; a timeout, a shutdown or a Cancel still kills the group, because each kills before the reap. It has been seen only under forced errors, and a test pins it; on that path a helper still writing after the leader's exit is not reached, so its writes are not bounded either ([SECURITY.md](SECURITY.md) states the cost). On Windows the prompt is written from a thread of its own and the call waits with `process.wait`, so a CLI that never reads its stdin still meets the call's timeout. A call whose output file passes 1 MiB is killed the way a Cancel kills it, on every platform: the size is checked every 0.01 s while the CLI runs and once more after its group or Job Object has no live writer. Watched POSIX cleanup holds the leader unreaped while observing the killed group's process states; Windows waits for the Job Object's active-process count to reach zero. An uncertain or timed-out observation refuses the reply. The documented POSIX poll fallback cannot make that final-writer guarantee. [SECURITY.md](SECURITY.md) owns what the call may send, and [docs/design-reading-a-session.md](docs/design-reading-a-session.md) the shape contract the answer has to satisfy.
- What's happened so far reaches two harnesses for its outline and one for its summary. The outline is Compass's own grouping of the record, made with no model call, and it reads only Claude Code and Codex, the two harnesses whose records Compass can page through; every other harness's card says it keeps no record Compass can page through. It continues across focused updates within bounded read and retention allowances, including admitted Claude Code subagents. Codex outlines only the person's messages. The card distinguishes work still being read, check classifications still being updated and limits that leave gaps; a complete outline does not make the separate summary estimate complete. The [focused grouping contract](docs/design-session-summary.md#bounds-and-focused-grouping) owns those limits. The model-written summary is Claude Code only: it reads the agent's words, which only a Claude Code record admits today, and runs each of its calls as the same bounded `claude --print` a reading uses, so it needs an absolute `claude` on the server's PATH and spends nothing without one. A summary on open needs Compass to have observed the session end; a Claude Code session that ended while Compass was not running, or without the hooks, gets none on open and its card offers Summarize instead. It runs in the same process-group and Job Object containment a reading does, on every platform, and [SECURITY.md](SECURITY.md#session-summary-calls) owns what it sends and its ceilings.
- A typed Codex Compass action is left out of directions and goal candidates only when the whole message, with whitespace folded and letter case ignored, is `$compass` followed by a name from the skill's closed terminal action table. Prose mentioning it remains a direction. This rests on Codex CLI 0.167.0 macOS captures from [exec](docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl) and the [interactive TUI](docs/captures/codex/skill-action-tui-shapes-0.167.0-macos.jsonl). The [image companion](docs/captures/codex/skill-action-image-shapes-0.167.0-macos.jsonl) records the image blocks and exact wrapper forms recognition ignores; the [recognition rule](docs/design-reading-a-session.md#what-is-detected-and-what-is-not) owns those bounds. A drift press from inside a Codex session rests on the same shape: it spends only when the newest message you sent is that whole typed `$compass drift` or `$compass drift again`, and a rollout whose shape differs refuses rather than spends. Codex agent output remains evidence: no whole-turn boundary was captured.
- Spacedock workflow detection covers Claude Code, Pi and Codex. Claude rests on an `agentSetting` in the first transcript records plus the first officer's boot output. Pi writes no `agentSetting`, so a session is taken to be a first officer when its transcript carries the boot envelope itself; that costs a transcript scan per Pi session, where Claude pays one cached lookup and skips the scan entirely. Pi gets no ensign role and no bolded entity, because it reports no workers. Codex also attaches a workflow from a supported command-output boot result, including its captured fulfilled wrapper with integer exit code zero and one complete boot object. Its badge follows that evidence; no Codex ensign role is inferred. Pi forks and clones remain independent rows, not subagents.
- Pi is the only store-scanned harness that records *how* a turn ended, and Compass reads it: an assistant record carries a `stopReason`, so a Pi row can say a tool is in flight or that the turn is over without waiting on an event adapter it does not have. That is narrower than the turn-end line above rather than an exception to it. Knowing a turn ended is not knowing whether its result was read, so a finished Pi session and one waiting on a reply that never came still read alike. `compass/skills/compass/SKILL.md` owns what each spelling means and the ceiling the in-flight reading carries.
- Loop detection, the failed tool calls behind a long turn's explanation, is also Claude Code only. That covers all three of its readings: the consecutive run, the request total, and a request in which nothing succeeded. Claude is the only harness that records whether a tool call failed, so every other row reads as not measured rather than as nothing failed, and none of them ever carries the signal. `compass/skills/compass/SKILL.md` owns what the signal means and which record each of the other harnesses is missing.
- Configured state and harness roots may be links to user-owned directories. Harness reads also accept owned transcript and intermediate-directory links, including relocated parent transcripts used by session pages and frozen readings. POSIX reads validate the opened regular file and linked directory targets, bound link traversal and refuse FIFOs without waiting. Relative links retain filesystem semantics after a directory relocation. Native-child layout admission remains stricter. Converted state writers, Python hook capability/memo reads and MCP discovery retain strict final-link refusal; this does not cover every state reader. The shared strict-read, atomic-write and log-append helpers also refuse descendant reparse points on Windows. State roots and every parent Compass creates are private on POSIX. See [SECURITY](SECURITY.md#process-lifecycle-written-paths-and-apishutdown) for ownership checks, trusted platform aliases, SQLite's pathname-reopen limit and the remaining Windows pathname limits.
- Pi scans the nested default store under `~/.pi/agent/sessions` and a flat custom store. `PI_CODING_AGENT_SESSION_DIR` is the authoritative direct-store override and wins over `PI_CODING_AGENT_DIR`, the global `sessionDir` setting, and the default. `PI_CODING_AGENT_DIR` relocates the configuration root, including its global `settings.json`; a relative global `sessionDir` resolves there. A separate process cannot infer a one-off Pi `--session-dir` or a project-local `.pi/settings.json`, so expose the effective store with `PI_CODING_AGENT_SESSION_DIR` when either is in use.
- Store locations resolve per platform, and `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GEMINI_CLI_HOME`, `COPILOT_HOME`, `PI_CODING_AGENT_DIR`, and `PI_CODING_AGENT_SESSION_DIR` are honored. Run `server.py --diagnose` to see every path searched and what was found there.
- WSL2's `localhostForwarding` defaults on but can be switched off, and mirrored/NAT networking modes or corporate policy can also break host-browser access to `127.0.0.1:4553`. Probe before assuming; the fallback is `ssh -L` or a browser inside WSL.
- Supported WSL topology is server and agents on the same side of the boundary. Reading a Windows-side store from inside WSL works over `/mnt/c`, but 9p latency and mtime granularity make state detection unreliable, so it is not supported.
- `sqlite3` is an optional stdlib module. On a build without it (some musl/Alpine images) OpenCode, Cursor and Goose report undiscovered. Antigravity still appears, since its discovery and state come from store mtime and CLI logs, but without a token rate or turn ETA. Copilot also still appears, because it is discovered and read from JSONL events, but its `used` figure in the usage section is absent, since that figure comes from a SQLite store. Every reader-started model call (Check progress, goal summaries and session summaries) needs the permission store, so without `sqlite3`, or with an unwritable state directory, each is refused as `store-unavailable`. A Codex goal also publishes no "goal met" claim without it, since Codex records completion only in its own SQLite goal file.
- `git` is an optional program. A Claude Code session that ran `pnpm typecheck` or `make lint` reads as having run a check only when Compass can read the project's `package.json`, Makefile or justfile as a commit held it, which takes four read-only `git` commands. `--no-git` stops them, and so does a machine with no `git` on the path; either way nothing is read from those files, and the scripts read as ordinary commands. Two more fixed read-only commands (`rev-parse HEAD` and `config --get remote.origin.url`) name a folder's commit and `origin`. A press asks one more, `merge-base --is-ancestor`, when the pull request it reads was merged, so a merged pull request's checks count once the folder's history holds its merge. The pull request CI read when you press Check progress needs them to find the repository, and so does counting a recorded `gh pr checks` or `gh run view --exit-status` poll, which counts only when its repository is the session folder's `origin`. Without `git`, or with `--no-git`, the CI read has no commit to settle against and such a poll counts for nothing. Everything else in the dashboard runs without it.
- `gh` and `glab` are optional. Pressing Check progress reads one pull request's or merge request's CI checks only when the matching command is on a `PATH` of absolute entries and signed in. Without one, the reading goes ahead without CI checks and says beside it that the command was not found or is not signed in; nothing else changes. A folder whose commit cannot be read (no `git`, `--no-git`, or not a repository) launches neither command, and the card says so. The read also needs a recorded session folder, which only Claude Code, Codex and Pi keep, so on any other harness a pull request the goal names is said to be unread for that reason and no command runs. A `github.com` remote read through an ssh alias (`github.com-<suffix>`) binds a Claude Code record only when a pull request link names the same repository on `github.com`; `ssh.github.com` is read as `github.com`.
- Quota follows discovery, for every harness. A harness that is not discovered publishes no usage entry and, if it is one of the fetched ones, is never fetched for either. Two consequences are worth knowing because neither is obvious from the quota path itself: on a build with no `sqlite3` Cursor's quota is absent even though the fetch needs no SQLite, and a freshly installed Cursor CLI with no conversation yet is undiscovered, so its quota waits on the first chat. This is deliberate. The alternative is a quota tile for a harness the machine shows no other sign of using.
- Gemini CLI stopped serving consumer accounts (Google AI Pro, Google AI Ultra and the free individual tier) on 2026-06-18, and Antigravity CLI is the successor for those users. Enterprise Gemini Code Assist licences and API-key authentication were explicitly unaffected, so on a machine using either of those the CLI still runs and still writes `~/.gemini/tmp`. This file owns that distinction; it is restated in `README.md`, `compass/skills/compass/SKILL.md` and `docs/design-harness-registry.md` (H-2), which must move together. Gemini and Antigravity are two harness rows. Antigravity is the current consumer one, and the Gemini row reads `~/.gemini/tmp`: historical on a consumer machine, where its sessions read as idle and need `?all=1` to appear, and live on an enterprise or API-key one, where they appear like any other harness. `GEMINI_CLI_HOME` relocates both, since Antigravity's store sits inside the Gemini home.
- Cursor's quota tile is macOS-only. The Cursor CLI keeps its session token in the macOS Keychain, and where it persists that token on Linux and Windows has not been verified, so those platforms read no credential rather than a guessed path: Cursor's sessions still appear, only its usage entry is absent. Verifying the location on either platform is what lifts this, and it needs the CLI installed there. Every other harness's usage figure is platform-independent.
- `--footer` is a Claude Code status line command: it reads the JSON Claude Code passes on standard input, which carries `rate_limits` only for Pro and Max subscriptions and only after a session's first reply, and it counts waits for every harness that can report one, though it writes a file only for Claude Code sessions. It is measured on macOS: the wrapper procedure in [HOW_TO_USE](HOW_TO_USE.md#a-status-line-you-already-have-such-as-barista) was also run inside a live Claude Code 2.1.317 session with Barista, and `resets_at` is epoch seconds, as the [payload record](docs/captures/claude/status-line-2.1.317-macos.jsonl) shows. On native Windows a pipe cannot be polled, so its standard input is read in a thread that is given a quarter of a second and then abandoned; no Windows run has covered it.
- `--forward-usage` reads the same standard input with the same bounds and posts Claude's two `rate_limits` windows to the loopback dashboard. On macOS, the [wrapper procedure](HOW_TO_USE.md#show-claudes-allowance-on-the-board-from-your-status-line) was checked with hand-built payloads on a spare port and with Cortado in a live Claude Code session on 2026-11-24. Claude Code sends `rate_limits` only for Pro and Max subscriptions and only after a session's first reply, so before then Claude's figures come from the credential fetch or not at all.

Pi extension gate reporting was measured on `@earendil-works/pi-coding-agent@0.85.1`
on macOS. This is an exact tested version, not a minimum-version claim. The deprecated
0.73.1 package has no prompt-event surface. Coverage requires the adapter, enabled events,
and a persisted session; stock startup trust is excluded. See
[setup](HOW_TO_USE.md#report-pi-extension-prompts) and [measured evidence](docs/captures/pi/README.md).

Long analysis keeps the existing CI switch and binding rules, but unresolved required CI context
refuses before evidence calls instead of silently proceeding without it. Verified inputs with no
applicable pull-request binding permit a reading without claiming CI was read. This differs from
the fallback for Check progress described above.

A GitHub source for Work map requires `gh` in an absolute PATH entry and an existing login for
GitHub.com. Projects v2 also requires access to the project and the CLI's `project` scope.
A Linear source for Work map requires `linear` in an absolute PATH entry and a stored login for the
declared workspace.
In WSL, the CLI and its login must be available to the Linux-side dashboard process. File-based
sources can still be read without either tracker CLI.
[Set up Work map](docs/how-to/05-plan-board.md).

### Standalone binary

Each release attaches `compass_<version>_<os>_<arch>.tar.gz` for `darwin` and `linux` on `arm64`
and `amd64`, with a `checksums.txt` of their SHA-256 sums. One archive unpacks to a `compass/`
directory whose `compass` program carries its own Python interpreter and the dashboard, built with
[PyInstaller](https://pyinstaller.org/en/stable/), so nothing needs installing beside it. It takes
the same options as `server.py`, daemon mode included. `compass --version` prints the release the archive was built for.

The release workflow builds under Python 3.12, so that is the interpreter in every binary. The 3.12
floor above governs running `server.py` from source or a plugin; it does not constrain the binary,
which never runs on an interpreter the user picked.

The standalone CLI embeds OpenSSL 3.5.0 or newer on all four targets. Its default TLS client
can offer the hybrid X25519MLKEM768 key exchange when connecting to a server.

PyInstaller embeds the interpreter it runs under and cannot cross-compile, so each archive is built
on a host of its own OS and architecture. The Linux hosts are Ubuntu 22.04, the oldest image the
workflow can use, because a PyInstaller binary needs at least the glibc of the machine that built
it. A distribution with an older glibc may not run it, and musl-based distributions are not built
for.

On macOS the Apple silicon program is signed ad hoc, as that platform requires, but neither build
is signed with a developer identity or notarized. Fetching it with `curl` runs. A copy downloaded
through a browser carries the quarantine flag, and Gatekeeper may refuse it until you run
`xattr -dr com.apple.quarantine compass`.

There is no Windows binary yet. It waits on Spacedock's install contract covering Windows, which
is what the release archives are shaped for. Until then, run `server.py` with Python 3.12 or newer
there. The binary is the
dashboard server only. Hooks, skills and the MCP server still come from the plugin or are set up by
hand; see [HOW_TO_USE.md](HOW_TO_USE.md).

## Validation

The canonical pre-PR suite is in [AGENTS.md](AGENTS.md#pre-pr-checks). This file owns only the
native per-runtime validators. They run locally, because the CLIs are not available on stock CI
runners:

```bash
claude plugin validate ./compass --strict
agy plugin validate ./compass
```

<!-- Reconciled 8b8eff39..0d6a42c5: CI and test tooling, with no runtime change.
     `scripts/pre_pr.py` runs the pre-PR checks for the lanes a change touches, behind a bounded
     lock that stops a check's whole process group on macOS too; `ci_scope.py` runs a doc change
     against only the Vitest files that read it, and macOS only for platform code; the required
     workflows run on `merge_group`, and a pull request the queue ejects for a failed check goes
     back in once; Storybook and the release check install Chromium with no host packages and
     cache neither the browser nor the pnpm store, no job holding a write token restores a cache
     or another run's artifact, and the release job installs its Python packages by hash; the test
     runner retries a failed test once and runs `REAL_TIME_TESTS` modules alone, beside the
     flaky-test ledger and `scripts/flaky_tally.py`; and the wall-clock tests that failed on busy
     runners were fixed. Nineteen pull requests landed on 2026-11-06, each with its own docs; this
     pass added the ledger's local-load table to the AGENTS.md doc map and `test_ci_read_gitlab`
     to that table's supervise reap row. -->

<!-- Reconciled 0373944b..793a6610: the dashboard's request-handling hardening and the model lane's
     settings checks, with no harness or platform matrix change. Twelve pull requests, each with
     its own docs: a dependency patch for the test tooling, Codex dispatch files read through the
     checked reader, glab config split on yaml.v3's line breaks, quota requests sent only to the
     vendor's HTTPS endpoint with no redirects or proxies, single matching Host and Origin
     headers with bounded slow or idle connections and a 30 second request deadline, every model
     call checked against Claude Code and Codex settings, and the Live monitor waiting out a
     full dashboard in the terminal and on the page. This pass found no cross-PR drift in
     SECURITY.md, the manuals or the design records, and changed nothing but this stamp. -->

<!-- Reconciled 793a6610..ea03886a: the second security hardening wave, with no harness or platform
     matrix change. Five pull requests landed on 2026-11-14, each with its own docs: terminal
     escape sequences stripped from diagnose, drift, summary and lifecycle output; credential
     masking that also reads a second view with invisible characters, `<wbr>` and HTML comments
     removed; uv, spacedock, tmux and claude started only from rooted PATH directories, with tmux
     sockets and panes checked; hook scripts that abstain with exit 0 when missing, a payload cap,
     and prompt nonce fences with escaped reading headers; and the Windows PATH walk. This pass
     found no cross-PR drift in SECURITY.md, HOW_TO_USE.md or the design records, and changed
     nothing but this stamp. -->

<!-- Reconciled e64c30b2..f7365090: launcher-declared families and local groups; session endings,
     open questions and shared-checkout labels; serialized cleanup and mandatory state publication;
     redaction, prompt fences and terminal-safe diagnostics; CI timing and structural security gates;
     HTTPS Reach deadlines, strict state I/O and earlier HTTP admission; private model working
     folders and the measured Linux managed-MCP refusal; release publication checks; and
     Spacedock's runtime dispatch paths and exact assignment binding. This pass corrected event
     persistence and state-file lists, cleanup's parent-claim and group-label effects, group
     selectors and piped writes, the waiting-child sentence and the runtime dispatch grammar.
     It also corrected older Codex-only unasked-reader and settings-default claims. -->

<!-- Reconciled f7365090..8c478559: the board redesign, with no harness or platform matrix change.
     A light palette set in Inter; plain first-layer labels from one glossary, with technical
     details one press away; the session page led by its goal and Is it on track?; Sessions
     search, status tabs and cards; Needs you, Goal history, Help and Settings pages; settings
     that save as you change them; the skill, command help and terminal output in the board's
     words; plus long-reading stop reasons, Storybook shards and test isolation. Each pull request
     ran its own docs pass. This pass checked the docs each later pull request left untouched
     against the code it changed, and corrected the sample session's directions and labels, the
     README's skill row, and CONTRIBUTING's description of the Storybook run. It did not walk the
     rendered board, and left the on-demand browser proof descriptions, which keep the retired
     view names their scripts use. -->

<!-- Reconciled e7cf3426..bb3f0ac1: the installed browser proof's disclosure checks, Activity log
     alignment, release and distribution checks, Claude history and team discovery, and saved
     progress across the board and footer. The harness and platform matrices still apply. This
     pass clarified where the release browser proofs run, how release resolution reads checksums,
     and which runtime modules keep the board and footer in agreement. -->

<!-- Reconciled bb3f0ac1..c3b8aa5e: the previous docs pass and macOS test flakes, CI checks split
     by event, test workers exiting with their runner, a patch release, and masking for escaped
     authorization headers and curl passwords while keeping documented placeholders readable.
     This pass clarified when the merge queue runs the Python floor and recorded worker cleanup.
     The harness and platform matrices still apply. -->

<!-- Reconciled c3b8aa5e..1e3bf696: the previous docs pass, the recorded pause and amendment of
     the Codex qualification, the terminal project brief for an explicitly named Codex session,
     authored qualification cases with production-prompt parity, and masking in the qualification
     tooling. This pass clarified the Codex project selector and its refusals, linked the README to
     it, and described how study screening keeps unmasked layout. The harness and platform
     matrices still apply. -->

<!-- Reconciled 1e3bf696..42773b2f: the previous docs pass, two releases, board actions for readers
     signed in through a login proxy, the recorded SessionStart hook payloads, and the plan board
     build (settings, source readers, dates, the loopback-only /api/plan route, lane state, privacy
     edges, tracker headers, link forms, the plan view and its Sources list). This pass added the
     plan board's Windows refusal to the platform matrix, the Plan route and API row to the bundled
     references, and the plan view to the README, the terminal guide, the walkthrough and the
     promise map, and recorded which parts of the plan board plan remain. The harness matrix still
     applies. -->

<!-- Reconciled 42773b2f..0f8a96fb: the previous docs pass, the opt-in SessionStart plan summary,
     the plan setup guide, two releases, and the tracker source rulings and implementation.
     The range covers GitHub and Linear declarations, read bounds and account scope,
     lane and ask publication, per-source expiry, and failure display and retry scheduling. -->

<!-- Reconciled 0f8a96fb..22b9747d8: the previous docs pass and release, Plan tracker naming and
     refresh, Codex corrections and hold windows, fork inventory and Activity paging, qualification
     accounting, marking and redaction, and the flaky-test ledger. -->

<!-- Reconciled dccbbdfd8..41b22a8b1: the previous docs pass, burndown watcher and required-check
     stops, and the Work map build (steps from milestones, parent issues and plan files, item
     states and reasons, details and the By status view, the rename to Work map, reads capped at
     the first 200 items, issue summaries and Done when checklists, unmapped tracker statuses in
     --diagnose, and the unreadable sources, items and session stores). This pass renamed the
     remaining old page and lane wording in the walkthrough, the configuration guide and the
     module map, listed the saved tracker status records under --forget, added the 200-item limit
     to the promise map, and gave the bundled options reference the --diagnose status check and
     the --forget records. The harness and platform matrices still apply. -->

<!-- Reconciled a6127bd00..6fe80c334: the previous docs pass, five releases, burndown landing a
     group's code in another repository, and the Compass plugin for Paseo (its plan, contract and
     owner rulings, the board's session panel and badge routes, quote places and entry counts, next
     steps shared with the terminal, the kept connection for verified writes, running time and files
     changed, the setup guide and security notes, new sessions on a long Claude Code history, whole
     first-message drafts, failed checks, and the plan's retirement once listed). It also covers idle
     Claude Code sessions no longer reading as working, large session outlines that finish, Check
     progress naming file changes no check followed and the helper records it read, an out-of-date
     check keeping its earlier level, and an answer to the agent's own question no longer counting as
     a later direction. This pass said in the Paseo setup guide that the plugin is now in the Paseo
     registry, and added Claude Code's untimestamped idle records to the bundled dashboard
     reference's Working row. The range added the Paseo requirements table; the harness and platform
     matrices still apply. -->

<!-- Reconciled 6fe80c334..01125031d: the previous docs pass, burndown issue status and parallel
     stack layers, POST framing, OpenCode and Goose stores Compass could not open or confirm,
     credential-shaped tracker statuses in --diagnose, short Basic logins and Unicode cue
     spellings in records, session outlines (repeated calls, late results, rewrites, finishing
     after the session ends), --drift steps, goal menu excerpts, Codex 64-character ids, replaced
     Claude Code transcripts, agent-team teammates as unread helpers, idle-write captures, the AGY
     review models, the stored progress check history and the Paseo panel. This pass said in the
     configuration guide and the shipped skill's store list that --forget clears progress check
     history and that the annotation store keeps it, and recorded the owner's ruling on the Paseo
     plugin's capture tests. The harness and platform matrices still apply. -->

<!-- docs-synced-through: 01125031d (2026-12-15) -->
