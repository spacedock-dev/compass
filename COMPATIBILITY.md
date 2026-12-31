# Compass compatibility across harnesses

The repository keeps one shared skill implementation for all clients.

## Harness matrix

What each harness can report, which hooks it has, and which reader runs a progress check on its
sessions.

| Harness | Waits reported | Turn stop observed | Hooks | Progress-check reader | Desktop notification | Set it up |
|---|---|---|---|---|---|---|
| Claude Code | Yes. The bundled `PermissionRequest` hook, a `Notification` hook you add, a pending input tool in the transcript, and a dispatched subagent that never started | Yes. The bundled `Stop` hook, or the transcript's own record of a finished turn | Bundled: ten events (`hooks/hooks.json`), `SessionEnd` among them. By hand, to `/api/notify`: `Notification` and `SessionEnd` | Claude Code; Codex when Claude Code is missing or not qualified. An idle session is read too | On a wait. macOS: a native alert, no tab needed. Linux and Windows: a browser notification from an open tab | [Make the board live](docs/how-to/05-live-board.md) |
| Codex | Yes, where approvals are enabled. The bundled `PermissionRequest` hook says a gate is open, not which | Yes. The bundled `Stop` hook, or the rollout's own record of a finished turn | Bundled: eight events (`hooks/codex-hooks.json`), which you trust once | Codex; Claude Code when Codex is missing or not qualified. An idle session is read too | As Claude Code | [Approve Codex lifecycle hooks](docs/how-to/06-codex-hooks.md) |
| Pi | Yes, for extension prompts in persisted sessions, with the adapter installed (Pi 0.85.1). Not startup trust; a restart loses a standing wait | No. `stopReason` tells the row a tool is running or the turn is over, but no stop is published: Idle, no finished turn seen | None bundled. By hand: start Pi with `pi_extension.js` | Codex, then Claude Code; unasked checks, the reverse. Read only while Pi runs or after it ends | As Claude Code, for a wait the adapter reports | [Report Pi extension prompts](docs/how-to/08-pi-prompts.md) |
| OMP | Yes, with the extension in saved main sessions: tool approvals and `ask` questions. A restart loses the wait | No. A recorded stop clears Working but does not publish a turn stop | Optional: `omp_extension.js` | Codex, then Claude Code; unasked checks, the reverse. Reads the main transcript while OMP runs | As Claude Code for reported waits | [OMP setup](compass/skills/compass/reference/notifications.md#omp) |
| Gemini CLI | No | Yes. The extension's `AfterAgent` hook | Bundled: five events in the `compass-gemini` extension (`hooks/hooks.json`) | None: no observed-record reader | None: it reports no wait | [The install table](README.md#install) |
| Antigravity / AGY | No. A status-line push carries a confirmation flag, but nothing turns it into a wait yet | Yes, with the status line set up: its `idle` state. The bundled hooks claim no turn boundary | Bundled: two events (`hooks.json`) that only say the store moved. By hand: the status line | Reads your typed directions only, never its work. Codex, then Claude Code; unasked checks, the reverse. Only while it runs or after it ends | None: it reports no wait | [The Antigravity section](compass/skills/compass/reference/notifications.md#antigravity) |
| Copilot | Yes. Its own store records the request, so nothing is installed. The row says a command or a URL is being asked about, never which | No. `session.task_complete` ends the turn's timer only: Idle, no finished turn seen | None needed | None: no observed-record reader | As Claude Code | [See why a harness is missing](docs/how-to/10-missing-harness.md), if its rows do not appear |
| OpenCode | Yes, for parent sessions, with the project plugin copied in and events enabled. A restart loses a standing wait; child permissions are not read | No. An `idle` message ends the turn's timer only: Idle, no finished turn seen | None bundled. By hand: copy `opencode_plugin.js` into each project | None: no observed-record reader | As Claude Code, for a wait the plugin reports | [Report OpenCode permission waits](docs/how-to/09-opencode-waits.md) |
| Cursor | Yes. A standing tool-call gate shows in the chat's SQLite store, so nothing is installed. Published only while the row is inside the activity window; a subagent's gate is not read | No | None, on purpose: a hook would report a prompt it had just caused | None: no observed-record reader | As Claude Code, but only for a wait inside the activity window | Nothing to install |
| Goose | No | No | None | None: no observed-record reader | None: it reports no wait | Nothing to install |
| Droid | No | No. Its hooks mark session start and end only | `compass-droid/` ships two events. On Droid 1.33.0, from the default clone, run `droid plugin marketplace add "$PWD" && droid plugin install compass@compass` | None: no observed-record reader | None: it reports no wait | [Install or migrate Droid hooks](docs/how-to/07-droid-hooks.md) |
| Kilo Code | Yes, for [the tools listed](compass/skills/compass/reference/notifications.md#kilo-code), read from its store; nothing installed. Not shown: the plan question, the repeated-call prompt, a skill's commands, `websearch`, `background_process`, custom and MCP tools, a file tool's second request. A helper's request shows on its parent. Desktop app and VS Code: one shell prompt each | No | None | None: no observed-record reader | As Claude Code | Nothing to install |
| Kimi Code | Yes: approvals and questions in its session files, a helper's included ([limits](compass/skills/compass/reference/notifications.md#kimi-code)) | Yes. Its session file's record of a finished turn | None | None: no observed-record reader | As Claude Code | Nothing to install |
| Qwen Code | Yes, questions only, with the hooks added. Not permission prompts: an approved long command would look like an open one. A restart loses the wait | Yes. The same hooks' `Stop` | None bundled. By hand: six hooks | None: no observed-record reader | As Claude Code | [Report Qwen Code questions](docs/how-to/29-qwen-code.md) |

**Which reader runs a check.** Pressed, a Claude Code session goes to Claude Code and every other
readable session to Codex first. The other CLI serves only when the first is missing or not
qualified on this machine, and the page says which before the press. Unasked checks
(`--unasked-readings`) reverse the second half: a Codex session goes to Codex and any other readable
session to Claude Code first. The reader is fixed before anything is spent, so a launch that fails
does not try the other CLI. On a harness marked "no observed-record reader", Compass reads only
prompts and titles: a press says so and spends nothing, and Needs you leaves the session out of the
unasked queue.

**What a notification needs.** A harness that reports no wait raises none. Quiet hours hold an alert back. A question from the ask lane notifies on arrival whatever the
harness. [The notification reference](compass/skills/compass/reference/notifications.md#notifications)
says how each alert is raised.

## What each harness's package ships

| Surface | Codex | Claude Code | Antigravity / AGY | Gemini CLI | Repository contract |
|---|---|---|---|---|---|
| Package marker | `.codex-plugin/plugin.json` | `.claude-plugin/plugin.json` | `plugin.json` | `../compass-gemini/gemini-extension.json` | Each runtime receives its native root/manifest shape. Gemini's and Droid's (`../compass-droid/.factory-plugin/plugin.json`) are separate roots: see Hooks below |
| Skills | `/skills` or `$compass` | `/compass:compass` | Bundled plugin skills | **Not bundled** | Shared `skills/compass/SKILL.md`. The Gemini extension root carries hooks only, so Gemini users launch the dashboard directly rather than through a skill. The skill also runs terminal actions ([current actions](docs/how-to/03-ask-from-a-session.md)); [what was measured](#skill-terminal-actions) says where. The output enters the session's context ([what that sends](SECURITY.md#what-can-reach-into-a-session)) |
| Skill UI metadata | `agents/openai.yaml` | Ignored | Ignored | Ignored | Optional Codex presentation data beside the shared skill |
| MCP | Not registered by the plugin; the user registers it themselves, and [the ask-lane guide](docs/how-to/04-ask-lane.md#register-the-mcp-server-in-codex) owns that procedure. Gate and hold measured attended on codex-cli 0.146.1 (`mcp-ask-gate-0.146.1`), and a round trip ran end to end there too, answered at index 1 (`ask-roundtrip-0.146.1`). A Codex ask arrives with no session id, so its card is answerable but does not attach to a session row | Registered: `mcpServers` in `.claude-plugin/plugin.json`. Gate and hold measured attended on 2.1.239 (`mcp-ask-gate-2.1.239`), and the plugin-declared path is measured too: loaded with `--plugin-dir`, it produces the tool `mcp__plugin_compass_compass__ask_operator`, and one round trip ran end to end through it, answered at index 0 (`ask-roundtrip-2.1.239`) | Not registered. Antigravity's MCP path takes a `serverUrl` only and cannot express a stdio server without a validator change | Not registered. The Gemini extension root carries hooks only, so there is no manifest surface for it | One stdio server, `compass/skills/compass/mcp_server.py`, serving one tool, `ask_operator`. Session data still comes from reading local stores. Captures: the gate and the hold in `docs/captures/{claude,codex}/mcp-ask-gate-*.jsonl`, the round trip and the decline paths in `docs/captures/{claude,codex}/ask-roundtrip-*.jsonl`. [`SECURITY.md`](SECURITY.md) owns the contract and the standing permission it needs, [`docs/design-ask-lane.md`](docs/design-ask-lane.md) the rejected alternatives |
| Hooks | `hooks/codex-hooks.json` | `hooks/hooks.json` | `hooks.json` | `../compass-gemini/hooks/hooks.json` | Bundled per harness, in the path it reads and its own event vocabulary. A foreign event name is skipped with a warning each session. `scripts/validate_plugins.py` fails the build on a foreign name or a foreign harness argument. Droid 1.33.0 installs `../compass-droid/` as `compass@compass` from the default clone. Every hook command, the Claude `mcpServers` entry and the documented start go through `launch.py`, which parses on Python 3.6 and gives a `python3` older than the floor one sentence (or a 3.12 or newer that `uv` already holds) instead of a traceback; the hooks-only roots carry byte-identical copies. The opt-in plan summary hook needs `python3` 3.12 or newer on the harness's PATH and exits silently on older interpreters. [Plan summary setup](docs/how-to/17-work-map.md#optional-give-each-new-session-its-lane-summary) |
| Long-analysis source | Native Codex source unsupported | Native Claude parent and admitted subagent records | Unsupported | Unsupported | Explicit page action, separate from ordinary Check progress. Source support is distinct from the disclosed model route, which may use Claude Code or Codex. SQLite permissions, a current source and a sufficient route allowance are required. [Limits and data handling](SECURITY.md#long-analysis). |

Command-shape reports cover Claude Code and Codex `PostToolUse`, tool `Bash`, with installed
hooks. Their input field was measured on macOS; the same bounded Python matcher and subprocess
containment tests run on macOS and Linux in CI. Platform-specific shell forms are not admitted.
Claude's nonzero call emitted `PostToolUseFailure`; Codex's still emitted `PostToolUse`.
A report therefore does not establish success. Other harnesses say reporting is unsupported.
`--no-irreversible` and `--no-events` disable the feature, including daemon respawn.
[SECURITY.md](SECURITY.md#irreversible-actions-hook-side-destructive-shape-matching) owns the exact
forms, exclusions, current-run retention and qualified timing contract.

Downgrading can discard checklist lines or saved annotations, so keep a copy of your goal first. Background:
[the downgrade limits](docs/design-reading-a-session.md#amended-2026-09-24-an-intent-revision-and-a-reading-hold-more).

## Skill terminal actions

Measured on Claude Code 2.1.318 on macOS: `sessions` and `sessions waiting` (`/compass:compass sessions`,
`$compass sessions`) print the client's `--sessions` list in the session instead of starting the dashboard,
with no permission prompt. `drift` and `drift again` print the client's `--drift` reading of the Claude Code
or Codex session they are typed in; both refused before any press, because the fresh session was not yet
on the board. A later Codex CLI 0.167.0 `codex exec` run of `sessions waiting`, with the shipped skill
linked under `.agents/skills/compass`, reached a sandbox-blocked loopback refusal. The Codex interactive TUI
capture records the typed-message shape, but that run was interrupted before the action executed.
Antigravity's actions were not measured. Codex 0.166.0 and Antigravity 1.5.1 load the skill with its
`allowed-tools` key and ignore it. Codex readings have no level, and when a correction is ready the output
points to the session page.

The `auto-steer` actions, [goal checks](docs/security/goal-checks.md), work in Claude Code only, and every other
agent is refused. The plugin's `Stop` hook delivers a check, so a session with only the skill installed, or
a dashboard started with `--no-events`, gets none.

For `drift`, `CODEX_THREAD_ID` alone names the Codex session. With both it and `CLAUDE_CODE_SESSION_ID`
set, the command refuses unless `--session` names the target: Codex started inside Claude Code can inherit
the outer session's id. Another harness, or a shell started under Claude Code, has no such marker and reads
the outer Claude Code session.

A blocked loopback connection is reported as blocked, without claiming whether Compass runs. The earlier
false "not running" result was simulated with a macOS sandbox profile denying network; the later Codex exec
run measured the blocked refusal itself. A recorded dashboard that does not answer gets the ports checked
and state folder, with a warning that the command may not share the dashboard's network or machine, and the
skill must report this refusal without starting another dashboard. Reads still work across copies and
releases ([process lifecycle](SECURITY.md#process-lifecycle-written-paths-and-apishutdown)).

## OpenCode session stores

Compass reads the OpenCode 1.x SQLite schema and the OpenCode 2.x schema introduced by 2.3.2.
The populated 2.x store was measured on OpenCode 2.4.6 on macOS.
[Store capture](docs/captures/README.md#files).

Compass reads Kimi Code's protocol 1.5 session files, measured on 2.11.1 on macOS, not those of the older `kimi-cli`.

Compass reads Kilo Code 7.11.3's store, measured on macOS: the default `kilo.db`, and `KILO_DB` when it is set for Compass. It does not read the store of an older VS Code extension, or `kilo-<channel>.db` files.

## The Compass plugin for Paseo

| Requirement | Supported |
|---|---|
| Paseo | 0.20.2 or newer, the plugin's declared floor. The daemon and each Paseo app check it separately. Measured on 0.20.2 and 0.21.1. |
| Compass | 3.9.0 or newer. 3.8.0 was the first release with the board routes the plugin reads, but on a long Claude Code history it answered every new session as ambiguous. 3.9.0 is the first that tells a repeated Copy apart from a refused one. The panel asks you to update an older board. A board whose replies carry a newer version asks you to update the plugin instead. |
| Sessions | Claude Code and Codex. A Codex session gets its departures and no level. Other providers show that Compass can't check that kind of session yet. |
| Where it runs | Compass, the Paseo daemon and the sessions on one computer. A daemon in Docker is unsupported: the container's loopback is not the host's, and reaching the host by name is refused by the board's Host check. A daemon on a second computer is unsupported and was not tested. |
| Platforms | Measured with the daemon on macOS, from the desktop app, a desktop browser and an iPhone in both the native app and Safari. A daemon on Linux or Windows, and Android, have not been tried. |

[Use Compass in Paseo](docs/how-to/27-paseo-plugin.md) is the setup guide. Why each row reads as
it does is in [the plugin's design record](docs/design-paseo-plugin.md#what-the-spikes-measured).

## Platform-specific behavior

CI exercises the dashboard unit suite and the frontend development checks on Linux for every
change that can affect them. For platform-sensitive code, every push to main and the nightly run it
also starts macOS jobs, which do not hold a merge. Production-bundle parity proofs run on Linux. Windows is no longer exercised by CI for the dashboard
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
other platform-sensitive code, and on every push to main and nightly run. Every Python change runs
the newest CPython on Linux.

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

Unasked checks raise through the SERVER side of this same lane and record the same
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
writes (Git 2.45 or newer), SHA-1 or SHA-256. It reads the files itself and runs no Git. A reftable checkout's limits are under
[Branch matching limits](docs/how-to/18-work-map-settings.md#branch-matching-limits).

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
success, so a busy port fails loudly on every platform.

The per-port state file and log live under `~/.compass`, one layout on every platform;
`COMPASS_HOME` is authoritative when nonblank, the same rule the harness store relocation variables
follow. Each log resets at 1 MiB. `--forget` removes stopped ports' logs. See [`SECURITY.md`](SECURITY.md) for the written-paths contract.

Other notes:

- Waiting-on-you detection reaches ten of the fourteen harnesses, and [the harness matrix](#harness-matrix) says which, from what source, and what each row cannot say. How each source works and its measured limits are in [the Waiting on you row](compass/skills/compass/reference/dashboard.md#session-states) and in [the notification reference](compass/skills/compass/reference/notifications.md#notifications). The ask lane is separate: any harness that can register the MCP server (the MCP row above) can put a question on the board.
- Re-entry commands reach two harnesses, and only where the verb was read off the installed CLI's own help rather than off its documentation: `claude --resume <session-id>` on Claude Code 2.1.261, and `codex resume <SESSION_ID>` on Codex 0.153.4. A gate-queue row for either one carries a control that copies that command; Compass has no re-entry command for the others, so their rows carry no control. The id is not always the one the row displays. Claude's is the whole transcript stem, since the CLI refuses the eight-character prefix a Claude row shows, and Codex's is the rollout id it already publishes. Neither CLI lets a second process onto a live conversation; [`docs/design-next-ui.md`](docs/design-next-ui.md) records what each refusal looks like and [`SECURITY.md`](SECURITY.md) owns the grammar the copied token has to satisfy.
- Turn-end events reach only five harnesses: Claude Code and Codex through the hooks bundled for them, Gemini CLI through the extension's, Antigravity through its status line, which you set up and its bundled hooks do not replace, and Qwen Code through hooks you add. Only their rows can tell a session that finished and went unread from one still waiting on a reply that never came. The others (Pi, OMP, Copilot, OpenCode, Cursor, Goose, Droid and Kilo Code) are read by scanning their stores, and their rows say the answer cannot be known there rather than guessing at it. Kimi Code is scanned too, but its row shows a finished turn its session file records.
- A reader-requested reading has two reaches and neither is the whole board. A final reading rests on an observed session end, and `ended_at` is patched only by the event overlay reducer, so only the first four harnesses above can ever carry one. A scan-only row still reads mid-flight while it is running and claims no finality; idle, it says no end can be observed there rather than that nothing finished. An idle session is read only when it is a Claude Code or Codex session ([which reader reads which harness](#harness-matrix)): through the last turn when a turn stop is held, whether the hook's or the one the session's own record shows (Claude Code's transcript, Codex's rollout), and otherwise up to the last recorded entry; Pi, OMP and Antigravity are read only while they run or after they end, and the others have no observed-record reader. An unasked check never reads a turn stop, on either harness. The expected-output constraint is narrower again: Pi and OMP publish demonstrated work results from validation runs read under DEC-23's rules. A reading of a Claude Code or Codex session includes its checks by default wherever it can name their destination (on Codex, a session recorded by codex-cli 0.149 or later, from its own rollout and each subagent rollout the store holds for it, labelled as the subagent's; an older rollout records no exit status, and its commands are not read), names them in the notice its first press shows, and stops sending them under Pause all AI use or `--no-observer-model`. A reading you press for also puts the constraint to the model whenever the agent's own messages, or a Codex session's checks, are among what it reads; an unasked check never sends them. On other harnesses that constraint is never put to the model at all rather than answered weakly. A Codex reading is the second caller of the one bounded `codex exec` subprocess the observer model uses, and a Claude Code reading runs one bounded `claude --print`, so on every platform a press needs an absolute `codex` or `claude` on the server's PATH and reports the model unavailable without one, having spent nothing. The accepted Codex case review enables the control. The first press runs without a prior question and shows a one-time notice naming what is sent and where; Pause all AI use is remembered across tabs and restarts until Resume AI use. Reader-requested readings need no `--observer-model` startup flag; `--no-harness-usage` and its alias `--no-observer-model` refuse every model call. Every Claude Code qualification run failed, and the owner accepted its producer anyway on 2026-10-02, so a Claude Code session is read by Claude Code when an absolute `claude` is on the server's PATH and by Codex otherwise. Every model call runs in a process group of its own, and a timeout, a shutdown or a reader's Cancel kills that group: a POSIX session on macOS and Linux, where a helper that leaves the group (by `setsid` or `setpgid`) is not reached, and on Windows a kill-on-close Job Object the child is placed in while suspended, which requires a local native Windows test run and is no longer exercised by CI. The exit is watched without reaping, by `waitid` where Python's `os` has it (Linux, and macOS from Python 3.13) and a kqueue exit filter otherwise (macOS on Python 3.12), so the group can be swept while its leader still holds the id; the reap and the end of signalling are one step under the group's lock, and an exit neither can watch is polled rather than guessed. The poll reaps the leader, so on that path helpers still in its group after a normal exit are not swept; a timeout, a shutdown or a Cancel still kills the group, because each kills before the reap. It has been seen only under forced errors, and a test pins it; on that path a helper still writing after the leader's exit is not reached, so its writes are not bounded either ([SECURITY.md](SECURITY.md) states the cost). On Windows the prompt is written from a thread of its own and the call waits with `process.wait`, so a CLI that never reads its stdin still meets the call's timeout. A call whose output file passes 1 MiB is killed the way a Cancel kills it, on every platform: the size is checked every 0.01 s while the CLI runs and once more after its group or Job Object has no live writer. Watched POSIX cleanup holds the leader unreaped while observing the killed group's process states; Windows waits for the Job Object's active-process count to reach zero. An uncertain or timed-out observation refuses the reply. The documented POSIX poll fallback cannot make that final-writer guarantee. [SECURITY.md](SECURITY.md) owns what the call may send, and [docs/design-reading-a-session.md](docs/design-reading-a-session.md) the shape contract the answer has to satisfy.
- What's happened so far reaches two harnesses for its outline and one for its summary. The outline is Compass's own grouping of the record, made with no model call, and it reads only Claude Code and Codex, the two harnesses whose records Compass can page through; every other harness's card says it keeps no record Compass can page through. It continues across focused updates within bounded read and retention allowances, including admitted Claude Code subagents. Codex outlines only the person's messages. The card distinguishes work still being read, check classifications still being updated and limits that leave gaps; a complete outline does not make the separate summary estimate complete. The model-written summary is Claude Code only: it reads the agent's words, which only a Claude Code record admits today, and runs each of its calls as the same bounded `claude --print` a reading uses, so it needs an absolute `claude` on the server's PATH and spends nothing without one. A summary on open needs Compass to have observed the session end; a Claude Code session that ended while Compass was not running, or without the hooks, gets none on open and its card offers Summarize instead. It runs in the same process-group and Job Object containment a reading does, on every platform, and [SECURITY.md](SECURITY.md#session-summary-calls) owns what it sends and its ceilings. Background: the [focused grouping contract](docs/design-session-summary.md#bounds-and-focused-grouping).
- A typed Codex Compass action is left out of directions and goal candidates only when the whole message, with whitespace folded and letter case ignored, is `$compass` followed by a name from the skill's closed terminal action table. Prose mentioning it remains a direction. This rests on Codex CLI 0.167.0 macOS captures from [exec](docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl) and the [interactive TUI](docs/captures/codex/skill-action-tui-shapes-0.167.0-macos.jsonl). The [image companion](docs/captures/codex/skill-action-image-shapes-0.167.0-macos.jsonl) records the image blocks and exact wrapper forms recognition ignores. A drift press from inside a Codex session rests on the same shape: it spends only when the newest message you sent is that whole typed `$compass drift` or `$compass drift again`, and a rollout whose shape differs refuses rather than spends. Codex agent output remains evidence: no whole-turn boundary was captured. Background: the [recognition rule](docs/design-reading-a-session.md#what-is-detected-and-what-is-not).
- Spacedock workflow detection covers Claude Code, Pi and Codex. Claude rests on an `agentSetting` in the first transcript records plus the first officer's boot output. Pi writes no `agentSetting`, so a session is taken to be a first officer when its transcript carries the boot envelope itself; that costs a transcript scan per Pi session, where Claude pays one cached lookup and skips the scan entirely. Pi gets no ensign role and no bolded entity, because it reports no workers. Codex also attaches a workflow from a supported command-output boot result, including its captured fulfilled wrapper with integer exit code zero and one complete boot object. Its badge follows that evidence; no Codex ensign role is inferred. Pi forks and clones remain independent rows, not subagents.
- Pi and OMP record *how* a turn ended, and Compass reads it ([the matrix](#harness-matrix) has the cell): either row can say a tool is in flight or that the turn is over, so a finished session and one waiting on a reply that never came still read alike. `compass/skills/compass/SKILL.md` owns what each spelling means and the ceiling the in-flight reading carries.
- Loop detection, the failed tool calls behind a long turn's explanation, is also Claude Code only. That covers all three of its readings: the consecutive run, the request total, and a request in which nothing succeeded. Claude is the only harness that records whether a tool call failed, so every other row reads as not measured rather than as nothing failed, and none of them ever carries the signal. `compass/skills/compass/SKILL.md` owns what the signal means and which record each of the other harnesses is missing.
- Configured state and harness roots may be links to user-owned directories. Harness reads also accept owned transcript and intermediate-directory links, including relocated parent transcripts used by session pages and frozen readings. POSIX reads validate the opened regular file and linked directory targets, bound link traversal and refuse FIFOs without waiting. Relative links retain filesystem semantics after a directory relocation. Native-child layout admission remains stricter. Converted state writers, Python hook capability/memo reads and MCP discovery retain strict final-link refusal; this does not cover every state reader. The shared strict-read, atomic-write and log-append helpers also refuse descendant reparse points on Windows. State roots and every parent Compass creates are private on POSIX. See [SECURITY](SECURITY.md#process-lifecycle-written-paths-and-apishutdown) for ownership checks, trusted platform aliases, SQLite's pathname-reopen limit and the remaining Windows pathname limits.
- Pi scans the nested default store under `~/.pi/agent/sessions` and a flat custom store. `PI_CODING_AGENT_SESSION_DIR` is the authoritative direct-store override and wins over `PI_CODING_AGENT_DIR`, the global `sessionDir` setting, and the default. `PI_CODING_AGENT_DIR` relocates the configuration root, including its global `settings.json`; a relative global `sessionDir` resolves there. A separate process cannot infer a one-off Pi `--session-dir` or a project-local `.pi/settings.json`, so expose the effective store with `PI_CODING_AGENT_SESSION_DIR` when either is in use.
- Store locations resolve per platform, and `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GEMINI_CLI_HOME`, `COPILOT_HOME`, `PI_CODING_AGENT_DIR`, `PI_CODING_AGENT_SESSION_DIR`, `KILO_DB`, `KIMI_CODE_HOME`, `QWEN_HOME`, and `QWEN_RUNTIME_DIR` are honored. Run `server.py --diagnose` to see every path searched and what was found there.
- WSL2's `localhostForwarding` defaults on but can be switched off, and mirrored/NAT networking modes or corporate policy can also break host-browser access to `127.0.0.1:4553`. Probe before assuming; the fallback is `ssh -L` or a browser inside WSL.
- Supported WSL topology is server and agents on the same side of the boundary. Reading a Windows-side store from inside WSL works over `/mnt/c`, but 9p latency and mtime granularity make state detection unreliable, so it is not supported.
- `sqlite3` is an optional stdlib module. On a build without it (some musl/Alpine images) OpenCode, Cursor, Goose and Kilo Code report undiscovered. Antigravity still appears, since its discovery and state come from store mtime and CLI logs, but without a token rate or turn ETA. Copilot also still appears, because it is discovered and read from JSONL events, but its `used` figure in the usage section is absent, since that figure comes from a SQLite store. Every reader-started model call (Check progress, goal summaries and session summaries) needs the permission store, so without `sqlite3`, or with an unwritable state directory, each is refused as `store-unavailable`. A Codex goal also publishes no "goal met" claim without it, since Codex records completion only in its own SQLite goal file.
- `git` is an optional program. A Claude Code session that ran `pnpm typecheck` or `make lint` reads as having run a check only when Compass can read the project's `package.json`, Makefile or justfile as a commit held it, which takes four read-only `git` commands. `--no-git` stops them, and so does a machine with no `git` on the path; either way nothing is read from those files, and the scripts read as ordinary commands. Two more fixed read-only commands (`rev-parse HEAD` and `config --get remote.origin.url`) name a folder's commit and `origin`. A press asks one more, `merge-base --is-ancestor`, when the pull request it reads was merged, so a merged pull request's checks count once the folder's history holds its merge. The pull request CI read when you press Check progress needs them to find the repository, and so does counting a recorded `gh pr checks` or `gh run view --exit-status` poll, which counts only when its repository is the session folder's `origin`. Without `git`, or with `--no-git`, the CI read has no commit to settle against and such a poll counts for nothing. Everything else in the dashboard runs without it.
- `gh` and `glab` are optional. Pressing Check progress reads one pull request's or merge request's CI checks only when the matching command is on a `PATH` of absolute entries and signed in. Without one, the reading goes ahead without CI checks and says beside it that the command was not found or is not signed in; nothing else changes. A folder whose commit cannot be read (no `git`, `--no-git`, or not a repository) launches neither command, and the card says so. The read also needs a recorded session folder, which only Claude Code, Codex, Pi and OMP keep, so on any other harness a pull request the goal names is said to be unread for that reason and no command runs. A `github.com` remote read through an ssh alias (`github.com-<suffix>`) binds a Claude Code record only when a pull request link names the same repository on `github.com`; `ssh.github.com` is read as `github.com`.
- Quota follows discovery, for every harness. A harness that is not discovered publishes no usage entry and, if it is one of the fetched ones, is never fetched for either. Two consequences: on a build with no `sqlite3` Cursor's quota is absent even though the fetch needs no SQLite, and a freshly installed Cursor CLI with no conversation yet is undiscovered, so its quota waits on the first chat.
- Gemini CLI stopped serving consumer accounts (Google AI Pro, Google AI Ultra and the free individual tier) on 2026-06-18, and Antigravity CLI is the successor for those users. Enterprise Gemini Code Assist licences and API-key authentication were explicitly unaffected, so on a machine using either of those the CLI still runs and still writes `~/.gemini/tmp`. Gemini and Antigravity are two harness rows. Antigravity is the current consumer one, and the Gemini row reads `~/.gemini/tmp`: historical on a consumer machine, where its sessions read as idle and need `?all=1` to appear, and live on an enterprise or API-key one, where they appear like any other harness. `GEMINI_CLI_HOME` relocates both, since Antigravity's store sits inside the Gemini home.
- Cursor's quota tile is macOS-only. The Cursor CLI keeps its session token in the macOS Keychain, and where it persists that token on Linux and Windows has not been verified, so those platforms read no credential rather than a guessed path: Cursor's sessions still appear, only its usage entry is absent. Every other harness's usage figure is platform-independent.
- `--footer` is a Claude Code status line command: it reads the JSON Claude Code passes on standard input, which carries `rate_limits` only for Pro and Max subscriptions and only after a session's first reply, and it counts waits for every harness that can report one, though it writes a file only for Claude Code sessions. It is measured on macOS: the wrapper procedure in [the guide](docs/how-to/20-status-line.md#a-status-line-you-already-have-such-as-barista) was also run inside a live Claude Code 2.1.317 session with Barista, and `resets_at` is epoch seconds, as the [payload record](docs/captures/claude/status-line-2.1.317-macos.jsonl) shows. On native Windows a pipe cannot be polled, so its standard input is read in a thread that is given a quarter of a second and then abandoned; no Windows run has covered it.
- `--forward-usage` reads the same standard input with the same bounds and posts Claude's two `rate_limits` windows to the loopback dashboard. On macOS, the [wrapper procedure](docs/how-to/20-status-line.md#show-claudes-allowance-on-the-board-from-your-status-line) was checked with hand-built payloads on a spare port and with Cortado in a live Claude Code session on 2026-11-24. Claude Code sends `rate_limits` only for Pro and Max subscriptions and only after a session's first reply, so before then Claude's figures come from the credential fetch or not at all.

Pi extension gate reporting was measured on `@earendil-works/pi-coding-agent@0.85.1`
on macOS. This is an exact tested version, not a minimum-version claim. The deprecated
0.73.1 package has no prompt-event surface. Coverage requires the adapter, enabled events,
and a persisted session; stock startup trust is excluded. See
[setup](docs/how-to/08-pi-prompts.md) and [measured evidence](docs/captures/pi/README.md).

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
[Set up Work map](docs/how-to/17-work-map.md).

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
hand; see [the guides](docs/how-to/README.md).

## Validation

The canonical pre-PR suite is in [AGENTS.md](AGENTS.md#pre-pr-checks). This file owns only the
native per-runtime validators. They run locally, because the CLIs are not available on stock CI
runners:

```bash
claude plugin validate ./compass --strict
agy plugin validate ./compass
```

<!-- Reconciled 63a674df0..969cf33fc across goal checks, the Sonnet 5.6 default, what each Claude Code
     helper is doing, the project brief on a busy board, the first read after a start, uncommitted
     work after a restart, more header and nested login masks, the release's two suite parts and
     releases 3.12.0 to 3.14.0. -->
<!-- docs-synced-through: 969cf33fc (2026-12-30) -->
