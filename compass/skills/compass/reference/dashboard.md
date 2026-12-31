# Dashboard reference

Return to [start, status and stop](../SKILL.md#start).

`<skill-dir>` is the directory holding `SKILL.md`, one level above this file's `reference/` directory; see [Start in SKILL.md](../SKILL.md#start).

## About Compass

Open a session, set a goal and press `Check progress` to compare the recorded work with your goal.
The Goal card's `How goals work` disclosure explains the steps, the reading's limits and what
a goal with no expected outcome line is read against.
New to it? `See an example`, above the Sessions list or on Help, opens an anonymized session
that went off course, with a stored summary of what it did, its stored reading, the correction Compass
composed and numbered (i) marks that explain each part. It is static page data: nothing in it is saved, sent or run.

Compass is a local web dashboard for live coding-agent activity across **fourteen harnesses** on this machine — Claude Code, Codex, Pi, OMP, Gemini CLI, Antigravity CLI, GitHub Copilot CLI, OpenCode, Cursor CLI, Goose, Factory Droid, Kilo Code, Kimi Code, Qwen Code — with each row naming its agent. Sessions appear when Compass discovers their data. Transcript-backed sessions appear even if they never called TaskCreate; Claude task files may also surface a task-only session when its transcript is unavailable. Per session: observed state, what it's doing right now, running subagents (named pills), a current-turn elapsed/ETA estimate with progress bar, a ⚠️ warning (with tooltip) when a request runs or is estimated ≥15 min, one row per tracked task, and the recent token output rate. Fires desktop notifications when a session is blocked waiting on the human — Claude, Codex, Copilot, Cursor, OpenCode, Pi, OMP, Kilo Code, Kimi Code and Qwen Code can report waits, within their stated coverage — and when any session registers a question through the ask lane. Sessions, Projects and Needs you render the same data three ways — see Dashboard views below.

Store locations are resolved per platform, and the documented relocation variables are honored: `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GEMINI_CLI_HOME` (the CLI creates `.gemini` inside it; relocates the Antigravity store with it), `COPILOT_HOME`, `PI_CODING_AGENT_DIR`, `PI_CODING_AGENT_SESSION_DIR`, `KIMI_CODE_HOME`, and `QWEN_HOME`. When one is set it is authoritative — no fallback to the default location. `KILO_DB` and `QWEN_RUNTIME_DIR` differ: the default Kilo Code database, and Qwen Code's own folder, are read as well. Run `--diagnose` to see every path searched.

The sources below are read-only. When you press Check progress, Compass can send session content through an installed Claude Code or Codex CLI. For a Codex goal summary, use `Summarize this session` in the project's technical details. A Claude Code session summary can run when you open an ended session, press `Summarize` or `Update summary`, or invoke a spending `summary` action. Each tells you what is sent and where, and repeats the notice if the destination or content tier changes. Pause all AI use or `--no-observer-model` stops these calls. `Turn off summaries` stops session summaries alone. With its switch on, the Live monitor calls Haiku through Claude Code about once a minute while you view the session or a terminal holder keeps it on. It tells you once what it sends and stops under the same two controls. Unasked checks require a separate opt-in. Compass skips broken stores.
- `~/.claude/projects/*/<session>.jsonl` — Claude transcript tails: session discovery (a file holding only generated-title, agent-name or PR-link records is not a session), titles, token usage, pending AskUserQuestion detection and the text of the question it is asking
- Claude subagents, two generations: modern harnesses write each subagent as a top-level `~/.claude/projects/*/<uuid>.jsonl` whose records carry `agentName` + `teamName: "session-<parent prefix>"` — these fold into the parent session (named pill, its own start and elapsed, freshness, output rate) and never appear as standalone sessions. A teammate dispatched into its own pane stays on that row once it goes quiet, marked as no longer running rather than dropped, and its own subagents are walked and listed beside it, each attributed to the teammate that spawned it; legacy `<session-uuid>/subagents/agent-*.jsonl` + `.meta.json` files are still recognized (fresh mtime = running, and one the lead ran itself stays listed as no longer running once quiet, on the same display window as a teammate), including the `subagents/workflows/<run-id>/` directory a workflow fan-out nests its agents in. A named background helper writes the same two files, and the `name` and `teamName` in its `.meta.json` match it to its place on the team's list, so it is listed once. A log that began before that place was taken belongs to an older helper of the same name. A bare `agentName` from a top-level `--agent` launch has no parent relation and remains a standalone session; `agentSetting`, not `agentName`, supplies any Spacedock role. Agent writes count as parent activity in their own right, so a session parked on a long background workflow reads Working
- Spacedock workflows: a Claude session launched by Spacedock carries an `agentSetting` of `spacedock:first-officer` or `spacedock:ensign` in its first transcript records, which is how its role badge appears. Pi and Codex write no such setting, so a supported boot result earns a first-officer badge instead, and never an ensign one. Codex also accepts the captured fulfilled-result wrapper only when its integer exit code is zero and its output is one complete boot JSON object. A first officer also records its `spacedock status --boot` output — counted only when it arrives as command output, never as ordinary conversation text — which names each workflow directory and each entity-state directory absolutely. The ordered stage list comes from the workflow `README.md` frontmatter, and each entity's current stage from the `status` in its own state-file frontmatter; boot's `dispatchable` list is only a snapshot of what was ready to move at boot, so it fills in behind the state directory rather than standing in for it. Those two kinds of frontmatter are the only project files the stage-strip reader reads; the cockpit's separate project-context prototype also reads bounded dispatch and workflow evidence — see the repository's SECURITY.md for the contract, and `--no-spacedock` to disable it
- `~/.claude/teams/session-<id>/config.json` — the Claude teams registry: the roster of members a lead session has dispatched. A member is listed here the moment it is spawned, which is before it has written a transcript byte, so a member on the roster with no transcript anywhere is one that has not started — the shape an agent parked on a startup permission prompt takes on disk — and the session reads Waiting on you and names the member. The roster is a roster and not a heartbeat: one file stamp covers every member and moves only on a join or a leave, so a member is read this way only once it has been registered longer than a healthy agent takes to start and only while the session is still inside the display window; running subagents keep their own transcript freshness. Older harnesses pruned a member as it finished; Claude Code 2.1.259 keeps it and marks it `isActive: false` instead, so what stops finished work from reading as running is transcript freshness, and that flag is only ever allowed to confirm a member has stopped, never to claim one is still going. A session directory with no `config.json` (an older layout) is skipped rather than treated as broken. A gate that opens mid-run is not detected: nothing in the store distinguishes a blocked member from a busy one once it has started
- `~/.claude/tasks/<session-id>/N.json` — tracked task state (subject, status, activeForm); current bare-UUID and older `session-<id>` directories are supported
- `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` — Codex. The newest instruction, the title and the agent's turn-start statement of intent come from a walk backward from the end of the file rather than from its tail, because Codex pads a rollout with large encrypted reasoning blobs and the prompt is usually well outside any bounded tail read. Line 1 (`session_meta`) gives identity + cwd; `thread_source: "subagent"` files are subagent threads (named by `agent_nickname`), grouped through `source.subagent.thread_spawn.parent_thread_id`; resumes dedupe to newest file per session. Codex's own plan is read from the newest `update_plan` record and becomes that session's task rows — the same backward walk and for the same reason, since a session that has done any work since writing its plan has pushed it out of tail range. Two wire shapes are read, because a given Codex build writes one or the other: an older tool call whose arguments are JSON, and the current one that carries the plan as JavaScript source. The walk does not stop at a compaction boundary the way the prompt walk does, since the CLI keeps showing the plan across one. A step carries no timestamps of its own, so a Codex session gets task rows and a progress count but no age per row and no "est. remaining"
- `~/.pi/agent/sessions/--<encoded-cwd>--/<timestamp>_<uuid>.jsonl` — Pi v3. The default store is nested; a custom session store is flat and contains JSONL files directly. The last persisted leaf's ancestor path is active, so sibling branches are excluded from prompts, tools, output usage, and turns. The latest global `session_info` name is the title, including a later clear; `parentSession` means fork or clone, never a subagent. Assistant, tool-result, compaction, and branch-summary output usage feed the rate. Pi has no allowance of its own, so each row also names the authority it is spending, read from the newest entry on the active branch that carries one (an assistant message, or a `model_change` the user has switched to but not spent yet): it renders as `via Codex · gpt-5.6-sol`, and a provider with no harness of its own keeps its own name. A session that names no provider makes no claim rather than guessing from Pi's current default. Pi has no passive needs-input or core-subagent signal. The active-branch leaf record's `stopReason` tells Compass whether the turn is still open. An assistant leaf stamped `toolUse` is a tool call whose result has not been written, so it reads Working — `running <tool>` — past the 90s window and up to 15 minutes, because recency cannot tell a long `bash` from a parked session; past that it publishes idle activity, because a transcript can record that a tool started and can never record that the process died, so a Pi hard-killed mid-tool would otherwise hold the top of the board for the whole display window. A finished turn (`stop`, `aborted` or `error`) publishes idle activity the second it lands however fresh it is. A `user` or `toolResult` leaf has handed the turn back to the model and reads `thinking` while fresh. An unrecognised `stopReason` claims nothing and stays on recency. None of this distinguishes a finished turn from an unanswered wait, which still needs a turn-end event reaching the board: Pi documents `turn_end` and `agent_settled`, the second one for status integrations by name, but both are handed to an in-process extension handler and Compass ships no Pi adapter to receive one. It does get a Spacedock first-officer badge and stage strips: with no `agentSetting` to read, a Pi session is taken to be a first officer when its transcript carries a `spacedock status --boot` envelope, written as a `toolResult` message. There is no Pi ensign role, and a Pi strip never bolds an entity, because Pi reports no workers to attribute one to.
- `~/.omp/agent/sessions/<encoded-cwd>/<timestamp>_<id>.jsonl` — OMP (Oh My Pi). Compass reads the saved title, main conversation, model and output rate. It excludes background model usage. The same tool and stop rules as Pi apply. A helper must have its own transcript under its parent's filename stem and name that parent. A fork or continuation in the project folder stays a separate session. Compass does not read later `job_result` records. A background helper or command can appear to have started without a recorded result. Compass misses unsaved sessions and sessions outside the default store, including those redirected by `omp --profile NAME`, `PI_CODING_AGENT_DIR` or a custom session directory. [Report OMP waits](notifications.md#omp).
- `~/.gemini/tmp/<project>/chats/session-*.jsonl` — Gemini CLI main sessions. Gemini CLI stopped serving consumer accounts in June 2026 and Antigravity CLI succeeds it there, but enterprise Code Assist and API-key use still write this store, so it is historical on a consumer machine — sessions read as idle and need `?all=1` to show — and live on an enterprise or API-key one (line 1: `sessionId`/`kind`/`directories`); `chats/<parentSessionId>/*.jsonl` are subagent recordings (linked by directory name). Flat messages and resumed-session `$set.messages` snapshots support `type: user|gemini` and per-message `tokens.output`. Legacy single-`.json` chat files are not parsed
- `~/.gemini/antigravity-cli/conversations/<session-id>.db` + `cache/last_conversations.json` + `log/cli-*.log` — Antigravity CLI (`agy`) sessions. Per-conversation DB/WAL activity provides discovery and working/idle state; trajectory-metadata protobuf fields fold fresh subagents at every nesting depth into the root card with role/type labels, and descendant activity and output usage feed the root state and token rate; stable step-metadata fields provide prompt boundaries and tool action/summary; the cache supplies the primary workspace, with CLI logs as its fallback and as the latest-prompt source; when a log carries no prompt, the newest typed direction in the conversation's `brain/<session-id>/.system_generated/logs/transcript.jsonl` is the title, and those directions alone, never the agent's work, are what a reading of an Antigravity session reads against. Conversation content is not decoded
- `~/.copilot/session-state/<uuid>/events.jsonl` (+ legacy `history-session-state/`) — Copilot CLI typed events: `user.message`, `session.start` (`data.context.cwd`), `tool.execution_start`, `subagent.started/completed/failed`, `session.task_complete`, `permission.requested/completed`. The permission pair joins on `data.requestId` and is what makes a Copilot row report Waiting on you. Compass reads the kind of prompt and leaves the command or URL unread. A subagent's model comes off the same `subagent.started` object its name does, so the two are paired without a join, and all three subagent events are keyed on the `agentId` they share. Event `data` field names are de-facto, parsed defensively
- `~/.local/share/opencode/opencode*.db` (SQLite, read-only). Both OpenCode layouts link helpers with `parent_id`, read the working folder from `directory`, and skip archived sessions.
  - OpenCode 1.x, measured on 1.18.20, reads `session`, `message`, and `part`. The message role is in `message.data`, and prompt text comes from text parts. Working uses the freshness of `time_updated` and linked helpers. The model comes from `session.model.id` or the newest assistant `modelID` in the message scan.
  - OpenCode 2.x uses `session_v2`, `session_message`, and `session_part`. The table names and empty layout were checked on 2.3.2, and populated sessions were measured on 2.4.6. Compass reads the first and latest user text from `session_message.data.text` in sequence order. Working requires a plausible busy transition with recent activity in the open interval, which can come from the transition itself or an assistant message or part. A later idle closes the turn. Ambiguous or stale open intervals show State not known. The model comes from the session row or the newest assistant model in the message scan. Each helper's own lifecycle and model come from its own records.
  - If a title is missing, stored as binary data or unreadable, Compass keeps the session. It leaves a parent session's title blank and calls a helper `subagent`. A helper with only whitespace for a name also appears as `subagent`.
  - Compass ignores a model stored as binary data or nested too deeply to decode. A parent session can still show the model from an assistant message.
  - If Compass has to skip a parent session, it keeps the other sessions and asks you to check OpenCode, even with Work map off.
  - When both tables exist, Compass shows sessions from one only if the other is empty. If both hold sessions or Compass can't confirm the other table is empty, it skips that database. It also skips a database if it can't finish listing the sessions or confirm an empty result. In each case, the board warns you even with Work map off. When enabled, Work map flags OpenCode as unread. If a lock prevents the read, try refreshing the board. Otherwise, check your sessions in OpenCode. Compass still shows sessions from other readable databases.
- `~/.cursor/chats/*/<agent-id>/store.db` (SQLite, read-only) + the sibling `meta.json` — Cursor CLI: the `meta` table holds hex-encoded JSON (session name, `latestRootBlobId`, and `subagentInfo` on a child), and the sibling file holds `cwd`. Minimal support: discovery + working/idle via db/WAL mtime + title + project + the model of the newest message + subagents + a standing permission gate; no turn ETA (content is hex blobs). The gate is `pendingToolExecutionContracts` on the newest blob by `rowid` — non-empty means somebody is being asked, and `pendingToolCallStartedAtMs` beside it is when they started waiting. Newest by `rowid` and not simply anywhere, because the store is append-only and content-addressed: the blob that stood at the gate is still there long after the answer, and `rowid` is the only order the schema keeps. The key is matched on bytes, since the carrier is a length-prefixed binary frame rather than JSON, and the wait is published only while the row is fresh — an abandoned session stays pending in the file forever, so without that the board would carry a Waiting on you row and a notification for a session nobody is in. A reading is also dropped when its stamp is too old to have been written by the store's own last write, since a real gate is what froze that file: that is what keeps a stamp belonging to some neighbouring record, or a message that merely quotes the field, from incorrectly marking a session Waiting on you. The model is `providerOptions.cursor.modelName`, found by following the chat's root blob to the message blobs it lists and reading a bounded slice of the newest few. Cursor writes its own codename there and it is published verbatim, since mapping it to a marketing name is a guess that would silently mislabel the next codename. Blobs are plaintext on every store measured, but the store carries an encryption key it is never asked for: where the bytes do not read, the session reports no model. The workspace is `cwd` in the `meta.json` beside the store — no spelling of it appears in the `meta` payload at all — so the key spellings that payload was read for stay on as a fallback beneath it. Either source is accepted, bare path or `file://`, only when it resolves to a directory that exists, since a wrong key would label the row confidently and wrongly; when neither does, the row reads `cursor`, and a store with no `meta.json` (a subagent's has none) is a session without a workspace rather than a broken store. A subagent keeps its own store under the same workspace hash and names its agent in `subagentInfo.rootParentAgentId` — another store's directory name, which is exactly the session id another row carries — so children fold onto that row as pills labelled by `typeName` (their own name is the generic `New Agent`), each with the model read from its own store; a child whose named agent is not among the rows stays a row of its own rather than disappearing
- `~/.local/share/goose/sessions/sessions.db` (SQLite, read-only) — Goose v1.10.0+: `sessions` (`working_dir`, `updated_at` UTC, `session_type='subagent'` + `parent_session_id`; archived + infrastructure types `hidden/terminal/gateway/acp` filtered), `messages` (role, `created_timestamp`) for turns/prompts, `usage_ledger` for the token rate (`messages.tokens` is never written by goose). Per-session activity = `updated_at` column, not file mtime (shared DB) — a long single-message generation can briefly read Quiet since `updated_at` only bumps on message insert. Legacy per-session `.jsonl` and the `GOOSE_PATH_ROOT` override are not supported
- `~/.factory/sessions/<slugified-cwd>/<session-id>.jsonl` — Factory Droid 0.202.0 (the older `~/.factory/projects/<project>/<session-id>.jsonl` root is still searched): line 1 `session_start` (`id`, `sessionTitle`, `cwd`); messages are Anthropic-style blocks (`role`, `content[]`, `timestamp`). The sibling `<session-id>.settings.json` is not read
- `~/.local/share/kilo/kilo.db` (SQLite, read-only): Kilo Code. Measured on 7.11.3, which keeps the OpenCode 1.x layout. Kilo's desktop app 1.0.3 and VS Code extension 7.11.3 were seen holding the same file open. `XDG_DATA_HOME` moves it. `KILO_DB` names one more database when Compass is started with it; a relative path starts in Kilo's data folder, and `:memory:` is ignored. Rows give the folder, title, last prompt, state, model, helpers and turn estimate. An open permission request or question shows as Waiting on you ([what is reported](notifications.md#kilo-code)). Not read: the output rate, the first prompt, a finished turn, the own store of an older VS Code extension, and `kilo-<channel>.db` files. Compass does not change the permissions of the database's folder.
- `~/.kimi-code/sessions/<workspace>/<session>/state.json` and `agents/<id>/wire.jsonl`: Kimi Code, measured on 2.11.1, protocol 1.5. `KIMI_CODE_HOME` moves the folder above `sessions`. Compass opens nothing else there. Rows give the folder, title, last prompt, state, model, helpers, turn estimate and output rate; the rate covers the session's own model calls, not its helpers'. An open approval request or question shows as Waiting on you, and a finished turn reads Quiet ([what is reported](notifications.md#kimi-code)). A session written in another protocol version is marked as not fully read. Not read: sessions of the older `kimi-cli`, archived sessions and linked session folders. Compass does not change the permissions of these folders.
- `~/.qwen/projects/<folder>/chats/<session>.jsonl`: Qwen Code, measured on 0.35.1. `QWEN_HOME` moves the folder above `projects`, and `QWEN_RUNTIME_DIR` adds one that is read first; Compass ignores a relative value in either. Beside each session it reads the title file, the process file and the helpers' records, and nothing outside `projects`. Rows give the folder, title, last prompt, state, model, helpers, turn estimate and output rate. With [hooks you add](notifications.md#qwen-code), an open question shows as Waiting on you and a finished turn reads Quiet. Limits: a session you renamed shows its first prompt as its title; without the hooks, a command that runs longer than 90 seconds leaves the row idle, because the file records no turn end and no tool start; a helper that writes nothing for 90 seconds is not shown as working. Not read: sessions of Qwen Code's daemon or of its `packages/harness`, and a folder set only by its `runtimeOutputDir` setting. Compass does not change the permissions of these folders.

Pi relocation: `PI_CODING_AGENT_SESSION_DIR` is an authoritative direct session-store override and takes precedence over `PI_CODING_AGENT_DIR`, Pi's global `sessionDir` setting, and the default. `PI_CODING_AGENT_DIR` relocates the configuration root; a relative global `sessionDir` resolves below it. A one-off Pi `--session-dir` and a project-local `.pi/settings.json` are not discoverable from this separate process. Set `PI_CODING_AGENT_SESSION_DIR` to the effective directory in either case.

## Session states

Every Sessions row shows a named icon tile beside the title, in a column that lines up from row
to row. Under the title,
one line names the agent, the project and how long ago the session started, and when it ended
once it has. A session that published no start says so. A title taken from a prompt
drops a leading heading mark and paired code marks, so `# Fix the parser` reads `Fix the parser`;
`Fix #12` and `#general` keep theirs. The next line says what the session is
doing now, and a session waiting on you shows what it is waiting for under it. A stopped or
ended session states how it ended and its git state once, leaving out a git state nobody
measured. The Goal cell beside it can show a goal, a prompt or a saved expected outcome. An empty
cell says No goal yet when annotations are available. A goal Compass cannot read says Saved goal
unavailable. At the far right, a saved check can show a Slightly off course or Off course pill
while its evidence still matches. Out of date and Goal too vague to check appear as plain text.
An Out of date row shows no level, even where the session page keeps an earlier one.
Not checked yet is plain text for a session with a reading route and words to check, including a
draft the first check would save. A recorded check, attempt, refusal or departure rules out
Not checked yet. The progress cell stays empty when Compass has no answer it can show, including
on Codex. Open the session page for the reading and any live estimate it supports.

The Sessions legend pairs Working with a pulse, Waiting on you with a clock, Quiet with a moon,
Ended with a checkmark and State not known with a dashed circle. The warning triangle means Worth a look. Open What the icons mean in Help for the full legend.
A wait on a child, an
unpublished state or a scan without a turn stop is explained in a secondary text line. Such a
row still has a tile. A row waiting on a child shows the tile of its own state when Compass knows
it, Working or Quiet. Otherwise, and for an unpublished state or an idle scan with no turn stop, it shows State not known.
The Words on the board table defines State not known and State not published.

| State | Meaning | Derived from |
|---|---|---|
| **Waiting on you** | The session needs your input or approval to continue. | Best effort, never guaranteed, and ten of the fourteen harnesses can report it at all. [The harness matrix](https://github.com/spacedock-dev/compass/blob/main/COMPATIBILITY.md#harness-matrix) says which, from what source, and what each row cannot say. **Claude** has four sources that cover different things rather than ranking cleanly: the bundled `PermissionRequest` hook is the main one for tool gates, seen directly for `ExitPlanMode` and in the wild for `AskUserQuestion`; an actionable Notification-hook POST is the *only* source for an MCP elicitation or a worker's permission or network request; and a pending input tool seen in the transcript is an opportunistic extra, because Claude Code flushes that record on its own schedule and sometimes not until the gate has been answered; the fourth is about a subagent rather than the session, and is a member on the teams roster that was dispatched and never wrote a transcript, described on the teams-registry bullet above. **Codex** has one, its own bundled `PermissionRequest` hook, measured firing interactively with the prompt still on screen. It reaches only an operator who runs Codex with approvals enabled: with approvals off no prompt opens, the hook never fires, and a quiet Codex row says only that nothing asked. Compass cannot read that off a config file, because `approval_policy` can be overridden per invocation and per project, so Needs you prints the condition beside the capability. A Codex row says a gate is open and cannot say which, because the event envelope drops the tool name at the hook; it raises a popup on the same terms a Claude one does. **Copilot** and **Cursor** need nothing installed: each reads a standing gate off its own store, and says only that a command, a URL or a permission request is open, never what was asked ([how each store records it, and the limits](notifications.md#copilot)). **OpenCode** reports parent permission waits through its per-project passive plugin. **Kilo Code** needs nothing installed: an open permission request or question is read from its store ([what is and is not reported](notifications.md#kilo-code)). **Kimi Code** needs nothing installed: an open approval request or question is read from the session's files ([what is and is not reported](notifications.md#kimi-code)). **Qwen Code** reports questions, and never permission prompts, through [hooks you add](notifications.md#qwen-code). **Pi** reports extension UI prompts in persisted sessions through its adapter on 0.85.1; startup trust is excluded. **OMP** reports tool approvals and `ask` calls through its [extension](notifications.md#omp). OpenCode, Pi, OMP and Qwen Code require events enabled and lose standing observations on restart. The other harnesses (Gemini CLI, Antigravity, Goose and Droid) have no gate detection; Needs you reports that coverage gap so a quiet row cannot be read as an all-clear |
| **Working** | The agent is working. | transcript/subagent/DB activity within the last 90s; detail = in-progress task's activeForm, else running subagents, else `thinking` where the harness can see the model holding the turn with no tool call open, else last tool, else `generating…`. Claude does not count the records Claude Code appends to a parked session without a timestamp (`mode`, `permission-mode`, `atis-latch`, `ai-title`, `last-prompt`) as activity, for Working or for Last active. Claude also keeps an unanswered non-input call in the current step Working as `running <tool>` for at most 900 seconds from that call. A foreground builder still running after 15 minutes falls back to the usual activity window. Only the newest assistant message id qualifies; parallel calls sharing it may remain pending independently. A later assistant message, a human prompt, compaction, a validated Stop or an interruption ends this foreground wait. Injected task notifications, system reminders and hook feedback do not end it. Codex also keeps a shell-capable call (`exec`, `exec_command`, `shell_command` or `write_stdin`) Working as `running <tool>` for up to 900 seconds from the call while its turn is open. The bounded rollout tail must contain the call and no matching output; parallel calls retire independently. The tool name is shown without inferring shell commands from JavaScript. Once its output arrives or the call expires, Codex uses the plan step, running subagents or `generating…` instead of the last tool name. A killed process with no recorded end can read Working until the cap; a still-running process past the cap falls back to the usual activity rules. A new turn, a genuine user message, a recorded finish or an interruption clears pending calls. Injected context and subagent notifications preserve them. Custom `exec` needs nonblank JavaScript input; direct function calls need JSON-object arguments with a nonblank `cmd` or `command`, or an integer `session_id` for `write_stdin`. An observed session end or a remembered Stop that still stands makes the row idle and inactive, even with a pending call. In headless sessions only, outstanding background Agent/Task subagents and explicit Bash calls with `run_in_background: true` acknowledged by a parent-owned tool result in the current turn read `waiting on 1 background task` or `waiting on N background tasks`, for at most 900 seconds from the newest qualifying outstanding launch. These background tasks can make the parent's Stop yield; a later interruption or new user prompt retires their wait. A recorded task completion ends its wait. Ordinary shell `&` jobs and calls automatically moved to the background do not qualify. Interactive sessions and sessions whose entrypoint is unknown keep the usual background activity and Stop rules. In every Claude session, a helper with a call still open keeps the session Working after its own turn stops, as `running 1 subagent`, for at most 900 seconds from that call; once the last such helper finishes or reports its stop, the usual Stop rules apply. A helper waiting on `AskUserQuestion` or `ExitPlanMode` does not count. Each cap is independent, an input request still wins, and an observed session end ends every wait. A session killed mid-tool without an observed end (SIGKILL) can read Working until the 900-second cap instead of the usual 90-second activity window; this is an accepted limit. Every other measured ending sent SessionEnd; the SIGKILL case is the repository's `docs/captures/claude/session-end-2.1.261-macos.jsonl`. The first two caps were measured with Claude Code 2.1.322 on macOS. Pi also has exceptions to recency in both directions; see its store bullet above |
| **Quiet** | The agent finished its turn and is waiting for your next message. | An idle session with a turn stop published by the harness can show Quiet. Without a stop, the row reads Idle, no finished turn seen. A scan-only row without turn-end evidence says `Read by scanning: no turn end can be observed here`; a Kimi Code row says it only when its log was not read, and a Qwen Code row only until one of its hooks reaches the board. |
| **Ended** | The session reported that it ended. | The session published an end timestamp. A turn stop can leave a resumable session open. |

## Words on the board

Help explains the icons and progress levels. On a session page, the progress card shows a level
when the evidence supports one. Codex readings show evidence without a level. When the board has
limited state or progress evidence, look for the matching text below.

| Board name | Earlier wording | What it means |
|---|---|---|
| Working | (WORKING) | The agent is working. |
| Waiting on you | (Needs input, Needs you now) | The session needs your input or approval to continue. |
| Quiet | (Idle) | The agent finished its turn and is waiting for your next message. |
| Ended | (Finished, Finished cleanly) | The session reported that it ended. |
| Worth a look | (At risk) | A flag for a session that may need a closer look, such as one that ended with uncommitted work. |
| State not known | (Blank tile slot) | The dashed-circle tile. It shows on every row whose state Compass cannot name as Working, Waiting on you, Quiet or Ended: the agent reports idle but Compass saw no finished turn, the agent publishes no state, or the row waits on a child whose own state is not known. |
| Idle, no finished turn seen | (State not published) | The agent reports idle without a recorded turn stop. A scan-only row shows its scanning line instead. |
| State not published | Same wording | The text line beside that tile when the agent publishes no state. |
| Waiting on child | Same wording | Compass has evidence that a linked child is still working. |
| Read by scanning: no turn end can be observed here | Same wording | A scan reports activity without evidence of whether the turn ended. |
| On track | (None or low) | No departure found in what Compass read |
| Slightly off course | (Medium) | Some work wandered from the goal. |
| Off course | (High) | The work no longer serves the goal. |
| Way off course | (Extreme) | The work has gone far from the goal. |
| No goal yet | (Not checked) | Open the session and add a goal there to give Compass something to read against. |
| Not checked yet | (Not checked) | Check progress to ask Compass to read the record against the goal. |
| Too early to tell | (Not enough recorded yet) | The session has recorded too little for a reading. Its next step is to let the session do more work, then check progress again. |
| Can't tell | (Goal-only reading with no level) | Compass couldn't establish progress. The card gives the reason, such as an unreadable saved check, a failed check or too little evidence, and one next step with the control that does it: answer a later direction, edit the goal, add a line, change the Prompt size limit, run a check, name a recorded result in the goal, ask the agent to continue or check progress again. Where nothing you can do would help, it says so. Where the model leans one way on a line it could not settle, the line also says "Leaning: in line with your goal · low confidence" or "Leaning: away from your goal · low confidence", and the card repeats it only when every line is Can't tell and leans the same way. A lean sets no level and offers no Steer back. |
| Goal too vague to check | (Goal too vague to analyze against) | Say what should be true when the work is done. Edit goal is beside it. |
| Out of date | (Stale or withdrawn reading) | The earlier reading no longer describes the evidence Compass can use. When only newer work made it so, the session page keeps its level as Earlier level, with the time it was read. |

## Launcher declarations

A launcher can set `COMPASS_PARENT_SESSION=HARNESS:SESSION_ID` on a child before its SessionStart
hook runs. The hook accepts `claude`, `codex`, `gemini` or `droid`, with a full UUID or, for
Claude, the published eight-character key. No parent is inferred. `/api/data` publishes
`declared_parent: {harness, sid}` with the matched parent's published identity and
`declared_parent_state: "linked"`. Without a declaration both are null. An unmatched parent,
self-link or cycle member has a null parent and state `"not_linked"`.

A linked working child can keep an otherwise idle, non-ended parent Working, without overriding
an input wait. `waiting_on_child: {harness, sid}` names the most recently active eligible child;
ascending harness and sid break ties. It is null when no hold applies. Idle, finished or ended
children cannot hold a parent. Each hold lasts at most the child's activity plus the existing
900-second tool-in-flight ceiling; chained links do not renew it. A resume without the variable
preserves the claim. Received declarations persist across restarts in a private, locked store,
up to 512 claims and 256 KiB. Once row visibility is known, absent claims expire after the activity
window without an event; loading preserves their original timestamps and renews no working hold.
A failed write is diagnosed and may leave only an in-memory claim for this run. Unreadable,
corrupt or unsafe storage is refused. `--forget` removes claims but keeps user-authored groups;
`--no-events` neither loads nor saves claims. Events never received cannot be recovered, including
claims lost before upgrading from memory-only storage. Codex noninteractive runs can silently
skip untrusted hooks, so their SessionStart must be trusted before launch.

UUID hex matching ignores case, keeps the matched row's published identity, and refuses ambiguous
matches. A full Claude UUID must match the full resume identity when the row has one. A held
parent also publishes `declared_native_state: {state, active, state_detail}`, its actual pre-hold
values, or null without a hold. Reading, context, Live and drift consumers restore that snapshot
before deriving their inputs; it grants no source access.

`--set-group LABEL --session HARNESS:SESSION_ID` saves a local display label, at most 40
characters, using `/api/annotate` and the goal-save admission guards. Empty LABEL clears it. The row's
`group` is the effective string or null; `group_source` is `"set"`, `"parent"` for inheritance
from a linked labelled ancestor, or null. Own labels win. `--no-annotations` reads no labels and
refuses saves, so there are no labels to inherit. Labels and parent metadata never enter history
or model input. Goals and drift readings remain each session's own.

## Dashboard views

The board uses a light palette and opens on **Sessions** with a greeting and a summary of the board. The
**At a glance** cards count Waiting on you, Working now and Worth a look. Waiting on you and
Worth a look open **Needs you**. Working now selects Working and takes you to the list.
Press it again to clear that selection. The summary says when it covers only sources Compass
could read. Below the cards, one list card holds Right now and then the earlier group. The status tabs count the whole loaded board in this order: All, Waiting on you, Worth a look,
Working, Quiet and Ended.
Search reads titles, goals and prompts. Press `/` to jump to it or paste a session id to find it.
Filters opens a panel for Project, Agent, Started and Progress check. The Progress check choices
are Slightly off course, Off course, Way off course and No goal yet. The level chips select rows
with the matching progress pill. Both No goal yet filters use published goal evidence and skip
sessions whose Goal cell shows a saved goal, a prompt or a saved expected outcome. All four chips
are enabled when annotations are available. The Progress check chips carry no counts.
Filters explains when some sessions have unpublished goal data. More filters for power users holds
the full project list, date ranges,
Group, Headless, State, Progress records and Goal source.
Headless offers Headless and Interactive or unknown. The latter includes
interactive Claude Code and Codex runs, unknown entrypoints and other harnesses. Codex classifies
only rollout source `exec` as headless and `cli` as interactive. A quiet headless Codex row with a
standing recorded turn stop says "run finished" with its age on the list and session page. New work
withdraws that reading; it does not declare a session end. Neither
option is selected by default, so all sessions show. At a glance keeps counting the whole board.
When the filters hide a waiting session, the list can link to it or to Needs you.
Show everything resets a search with no matches. If every discovered source fails, search results
and session counts are unavailable. Show older sessions widens the collection with
a reload, which clears the filters. Choices and the open panel last across refreshes and trips
into a session and back for the life of the tab. **Projects**, one
click away, groups sessions by the folder label their agent publishes. It groups projects under Active today and No recent
activity. Sessions without a folder label appear together under Unnamed folder.

**Goal history** groups sessions under On the board now and Older sessions. Search goals matches
goal text and session titles. It lists each current session and retained goal record once, including
sessions without a project or a goal. A row shows its goal and source or says why no goal is shown.
Expected outcome opens the saved outcome lines. Saved evidence from the session record is bounded
and scrubbed. It gives its observation time when known and says its currentness has not been
checked. Goal history shows no progress levels and does not derive a new goal. Open a session to
see its progress check.

When saved goals are off, loading or unreadable, board sessions and other goal sources stay
visible. Retained goals, revisions and readings remain reachable after the session leaves the
board. Discard removes your saved words, typed or adopted, their readings and the session's
summary. Independently labeled sources remain. An open history withdraws discarded words,
including a discard made in another tab. The store keeps up to 256 records with sixteen revisions
each. Discard records leave first, then the oldest saves. These limits apply to stored records.
A present session without a project links to its own page. Forget everything keeps typed goals
and readings and removes the records of goals you discarded.

**Overview** shows what the project is working on, what is running, and whether anything needs
you. Rows with a session link open their own page. The end results show uncommitted work under
**Worth a look** and clean ends under **Ready to wrap up**, including ends with a pending request.
**Timeline** shows observed changes and completed tasks. Open **Show technical details** to see
the source and confidence alongside Timeline entries. **Decisions** shows recorded decisions. **Usage and alerts**
shows project usage and alerts. **Show technical details** holds the workflow evidence, steering,
stage alerts and read-only terminal. **Copy a status update** copies the existing briefing.
**Your notes** saves as you type in this browser and never writes to a session.

Stage alerts are available through **Show technical details** on a project or on Projects. Save
one declared stage per exact workflow. The first observed entry to that stage trips the
condition once.
First sight, restart and evidence gaps establish a baseline rather than an entry. The card reports
the current coverage and unavailable sources. Rearm permits another alert; saving the unchanged
stage preserves its latch. Projects retains Remove when no source session remains. Up to 64 rules
are saved without eviction, and `--diagnose` reports their store path and any read failure. No rule
writes into an agent. Notification outcomes report service acceptance or failure, never that a
person saw a banner.

The state-change timeline and delegation figure use the server's local session history, survive a
restart or fresh tab, and caption the window actually observed. The timeline carries its own filter
again: active, all, or decisions. The choice is remembered per session in this browser, so picking
one on a session does not pick it for the next. The cockpit's semantic history is
a separate prototype store; `--forget` does not delete it. The terminal is also a prototype: it
requires both interaction flags and registration from inside the selected session's tmux pane,
and accepts no input. Its xterm assets are vendored and served from loopback.

Open a session from Sessions, a project session link or Goal history. The session header shows
the title, state and Check progress. A request that needs an answer appears below the header.
Compass shows where to answer a native prompt and how long it has waited. The browser tab's title
starts "● Needs you" while a request waits.

At 1100 px and wider the header spans two columns. Goal, Is it on track? and What's happened so
far sit on the left. Right now, At a glance and Project sit on the right. In a narrower window
the cards stack, with Right now following Is it on track? before the story. Right now shows the
published activity, helpers, next step and reported block. Each helper has a small tile beside its
name and says what it is doing. For Claude Code, Compass reads this from the helper's own log:

| Words | Tile | What the log shows |
|---|---|---|
| Finished 4 minutes ago | Ended | The helper's final message, or the result it handed back, with no call or background work of its own still open. It does not say the work succeeded. |
| Finished its turn 5 minutes ago | Quiet | A teammate's final message. It may be waiting for another one. A teammate its lead then asked to stop keeps these words. |
| Busy on one step for 2 minutes, no result yet | Working | The last thing logged is a tool call with no result. This does not prove the helper is still running: one killed during a call reads the same for up to 15 minutes. |
| No activity for 8 minutes, no finish recorded | State not known | None of these, and nothing written in the last 90 seconds. The helper may be thinking, stopped, waiting on its own background command, or in a call longer than 15 minutes. |
| Working for 30 minutes | Working | None of these, and something written in the last 90 seconds. The time is since the message that started this stretch of work, not since the helper first started. |
| Not started, added 22 minutes ago | State not known | The helper is on the team's list and has no log. |

A finished helper that is sent more work goes back to Working. A log too long to read in one
refresh has none of these words until a later refresh reaches its end. Until then, and always for
other agents, a helper shows Working and the time since it started, as in 30m, while it runs, then
State not known with the words Not running, or Activity not published. Work can still show Helper finished and the
return time when Compass pairs a launch with a successful return in the Claude Code or Codex
record. The next-step and block rows disappear when the session reports its own end. At a glance
shows published figures
and says "At least" when Compass holds an incomplete entry count. Project links to the project's
page and, when other sessions in the project were active today, counts them, as in "2 other
sessions today · 1 working". Active today means working, waiting on you or ended today; the line is
left out when no other session was.

Goal shows what you want the session to do, including the outcome lines you set. Is it on track?
shows what a progress check reads and repeats the header's button inside the card: Check progress
before any reading, Check progress again after one, with the same Uses AI note. The two buttons
are one control: pressing either starts one check, both wait while it runs, and both refuse for the
same reason, such as paused AI use, the daily limit or a goal that is not saved. Open What is sent
before pressing Check progress to see what the check sends. If you gave a later direction and have yet to settle it, the page asks about that direction. See [recording what a session should achieve](intent-and-drift.md#recording-what-a-session-should-achieve).
Codex sessions keep the evidence without a progress level.

What's happened so far starts with an outline grouped by your messages, made without a model call.
Codex outlines only your messages. When a Claude Code outline is incomplete and the helper
inventory is available, the card gives the count of helper records it read in full and says
whether it finished the main record. While a long record grows, the outline keeps what it has
read and checks earlier parts again before it calls itself complete, and says so in the meantime.
The page explains when a record is unavailable. A stored
Claude Code summary opens without a call, with an opening paragraph and short phases. Open one
phase at a time. A phase time appears when the cited timestamps establish it. Off course here
opens matching evidence from a progress check. Tool-reported failures use a separate legend.
You can summarize a Claude Code session while it is running, and a reported end allows automatic
summarizing when summaries are enabled. Cancel stays available during planning and collection.
An incomplete update keeps the saved summary. Delete summary explains what it removes before the
second press. The summary withholds a claim of completion when its cited record cannot support it.

Show technical details at the foot of the page opens Activity log with numbered entries and
filters for speaker, commands, files and cited entries. Evidence holds the progress findings,
sources and reading limits. For a native prompt, use the terminal raise control when offered.
Answer options have equal weight.
With no outcome line, Compass reads your goal's end state. A goal too vague to read is refused. The refusal reads "This goal is too vague to analyze against. Rewrite it with what should be true when the work is done, then try again." under the Goal field, shows no level, departures or Steer back for that run, clears when you edit the goal, and counts against the daily cap like any press. A link to a session
the board no longer holds names that session and says it is not in the current payload.

On Work map, open a goal to see its items from configured files, GitHub and Linear.
Linear reads use the `linear` CLI for projects and project milestones. Tracker sources and items
link to the GitHub or Linear pages Compass can identify and publish. A session joins an item
through a declared lane folder, through its checkout's branch when the session has not ended
and that branch names exactly one item's issue, or through a prompt that links exactly one item's
issue by its address or as `owner/repo#number`. A running Claude Code session also joins the item
whose issue the branch names in a checkout where it or its subagents edited files. An open item with no session says whether none
was found, Compass can't tell, or sessions are not checked yet. When Compass can't tell, an open
item or its linked open ask still shows any known session matches.

Choose By status to see items under Planned, Waiting on you, Blocked, In progress and Done. A long
column shows its first 25 cards and a Show all button. Use the state filters, Has a session or
Find in either view. Select an item title to open its details.
The panel shows its place on the map, state, change date, summary, Done when checklist and links
when Compass has them. It shows a reason from Compass when one was published, and explains how
each session was linked when that explanation is available. Waits on opens other items on the
map and shows outside references as text. Unblocks shows items on the map that wait on this one.

Waiting on you puts decisions first, then reviews and replies. Show on the map opens a linked
item's details. The panel stays open across refreshes and a visit to a linked session. When you
return, focus goes back to that session link. Press Escape to close the panel and return to its
opener. A reload starts closed. If the item leaves the map, the panel closes and says so.

The route lives in the URL fragment: `#n=sessions`, `#n=projects`, `#n=attention` (Needs you),
`#n=intent` (Goal history), `#n=plan` (Work map; with no settings file it opens setup, and it opens
Sessions under `--no-plan` or in a browser off the Compass computer), `#n=settings`, `#n=help`,
`#n=project:<encoded-project>` with an optional tab suffix, or a session route containing the
project, harness and session ID. The project part is empty for a session that published no project
label. A bookmarked project link that named a session opens that session's own page, including
links with the retired `held-to` suffix. The breadcrumb and Escape both lead back to its project.
Old focus links with only a session ID use the ID-only route. Reload and browser Back preserve the
selected view. Other unrecognized fragments open Sessions. Open the dashboard at its bare URL;
the retired `next` query is no longer a dashboard route.

The header shows how many sessions are Working across the board, including on project pages.
The **Needs you** badge counts sessions that are Waiting on you or Worth a look. A reported gate appears as a Waiting on you row in Needs you, with its details also on the session
page. A gate and an exact request for the same session count once. Keyboard shortcuts `n`, `p`, and `s` open
Needs you, Projects, and Sessions unless focus is in a form control or Meta, Control, or Alt is held.
A session opens under the tab it came from, including Help for the example. A pasted session link
without an origin opens under Sessions. Its breadcrumb starts there. `Escape` returns from a session to that breadcrumb's last link and otherwise to
Sessions, under the same focus and modifier rules. Inside a tripwire draft it cancels the draft.

MCP tools appear under the service being called rather than their wire name, for example
`GitHub · list issues`. The full recorded string remains available in the row tooltip.

### Goal check

A live Claude Code session's page has a **Goal check** card, under Is it on track?. Compass asks the
agent to go through your saved goal, finish what it can and tell you what is still open. It is off until
you turn it on, which approves the exact words shown. If they change, nothing is sent until you press
**Approve these words**. [A guide](https://github.com/spacedock-dev/compass/blob/main/docs/how-to/28-goal-check.md)
has a worked example.

The session needs the Compass plugin, because its hook is what hands the agent a check. A session started
before the plugin was installed or brought up to date can't receive one, and the card says so once the agent has paused. The
same goes for a Compass started with `--no-events`. You can still copy the message and send it yourself.

While you have paused all AI use, the card says so and Compass sends nothing until you resume it. A Compass
started with `--no-observer-model` sends nothing either, and resuming does not help there: the card names the
option, and you start Compass again without it.

- **Check the goal now** waits for the agent's next pause, for up to 12 hours. **Cancel** drops it.
- If the agent has already stopped, the card gives you a message to send it, and says so if a check you
  asked for did not go in. That check has ended, so it will not arrive later as well. The answer is then in the session, not on the card.
- **When Compass checks** has three choices: Only when I ask, At the finish and Keep checking. One line
  under them can say why the last pause got no check: something or a helper was still running, the agent
  asked you something, Compass didn't answer in time, it saw no file change it recognised, or there was
  too little new work. Work done only through shell commands or connected
  services does not count as new work, unless it commits, pushes, merges or opens a pull request.
- **Checks sent** shows each check, its exact words and what the agent said for each line. That is the
  agent's own claim. Compass did not check it. The answer appears once the agent gives its list, or once you
  write to it again. Two checks in a row marked **Not useful** turn the choice
  down one step.

If a press isn't saved, a line under it says so, and the switch or choice goes back to what is saved.
After the session ends, the card keeps the goal and the checks sent. With no checks sent, there is no
card.

A check is not a yes from you. It tells the agent that if a step would delete, publish, send or spend
something, and you have not already said yes to that step, it must leave it undone, report the line as
Still open and ask. That is an instruction to the agent, and it can be missed: Claude Code's own
permissions decide what the agent can do. If Claude Code is force-quit while a check waits, resuming that
session within 12 hours can still deliver it, so press Cancel first.

### Settings

In Settings, AI use has Pause all AI use and Resume AI use. The session's AI use and privacy tab
shows the same switch for all sessions. While AI use is paused, the Summaries switch shows that
pause and keeps its saved selection. Open Customize for How much a progress check reads. Its
sliders show limits in KB and save on release. Settings also has Desktop notifications. The Live
monitor is per session and lives in the session's technical details.

Under Connections, switch off Read pull request status to stop CI reads or Look for new
versions once a day to stop release lookups. Show my AI allowance has Turn off and Allow.
That choice is kept in this browser.

Under Your data, open Forget everything to see what the command clears and what it keeps.
Use Copy to copy the commands. Run them in order in your terminal to stop Compass before
running `--forget`.

### Reading declared families on the board

Sessions places a linked child after its visible parent within the same active/history section and
group bucket, with a "Child of" link. A parent outside the filtered set is still named on its child.
An unmatched declaration says "Declared parent is not on the board; not linked." On Sessions
and the session page, the parent's relationship line links to the selected working child as
`Waiting on child "title"`, even when a filter hides that child. Project shows the same wait in text.
An open question keeps its input-wait state on both row and session page. Open a
parent's page to see its linked children and states; open a child to see its parent. An ended child
remains listed while it stays on the board, but no longer holds its parent working.

Group labels appear as text, with "(from parent)" when inherited. In More filters for power users,
Group narrows by label and Group by group arranges rows in label buckets. "No group" marks
unlabeled rows. Named choices, selected chips and bucket headings quote the label, so a label
called `No group` reads `"No group"` and remains distinct from absence. Nesting never unhides a
filtered headless child or changes the board's counts.
Group choices and grouping survive polls and navigation for the life of the tab; reload resets them.
The terminal session and project lists use the same group, parent and waiting words.


## Needs you

**Waiting on you** puts native waits and exact requests first. A session that reports both
counts once. Its row also shows any observed end with uncommitted work. Open session shows the
request and the harness's reason. Answer a native prompt in its terminal. A question registered
through `ask_operator` offers its response buttons
on the session page. Unanswered questions expire, and `--no-ask` disables that lane.

**Worth a look** lists sessions with repeated tool failures, long turns, background work with no
recent activity, conflicting source evidence, a measured shared label, or uncommitted work at an
observed end. Background work with no recent activity is work that Compass could have seen end and
did not, for thirty minutes. Shell `&` jobs are not listed, and neither is a session that has ended.

A listed session's own page says why in a **Worth a look** card: at the top of the right column, or
above the goal on a narrow window. It uses the row's words and facts, gives one next step for each
reason, and leaves when the session leaves the list. Where a session has more than one reason, all
are there and the one that lists it comes first. A stopped session's uncommitted work stays on its
row and is one of those reasons. The card offers "Open Activity log" only when the log holds
entries for that step; for repeated failures it needs a failed entry, and the log lists checks and
commands rather than every tool call. A waiting question has no card, because the page
already leads with it, and neither does a session under **Ready to wrap up**.

A session that ended with uncommitted work is checked again when Compass refreshes the board or a
session sends it an event, at most once a minute, and once after Compass restarts if its folder is still the same checkout. Its row names up to three of the changed files
and counts the rest, on this computer only. Each counted change is one line of `git status`, so a new
folder counts as one. The row says "3 changes" rather than "3 changed files" for that reason. The row leaves the list while the checkout is clean or
its folder is gone, which says nothing about whether the changes were kept, and returns if
uncommitted work shows up there again. If the checkout cannot be read, for example because its disk
is not connected or its worktree was moved, the row stays or returns and says how long ago the work
was last seen.
Tool calls sent together count as one try, which failed only if none of them worked. When later
calls worked the row says so, and once that session has ended it is not listed.
Open the session to investigate, or Dismiss the row. Show technical details holds the evidence
behind each warning. The Needs you badge counts these sessions and those waiting on you.

**Ready to wrap up** lists observed ends with clean git state after exact requests have cleared.
Mark as read records that you have seen a row. Show more expands beyond the first three rows.
Saved marks and dismissals stay until the session records new activity and survive `--forget`.
Undo puts a marked or dismissed row back. You can leave Needs you and return to Undo in
the same tab. If the board declines a save, you can try again while the button is available.
If the board turns dismissals off, Undo disappears. The receipt stays so you can use Undo
when dismissals return. If the board is out of date, press Refresh to update it.
If Compass cannot confirm a change, press Refresh before trying again.
If the reply to Dismiss or Mark as read was lost, that row waits for the board to update.
If the row is still there, the warning clears and you can try again.
A stop alone leaves a session available for another
turn, and a later lifecycle event can clear an end. Upcoming work appears in Right now on the
session page.

An end establishes neither who read the work, whether it was committed remotely, nor why it
ended. A SessionEnd after a stop still reads ended. A late SessionEnd after resumed activity
also reads ended because hooks cannot identify which process sent it.

Open **What Compass can't see** for coverage by agent and the evidence missing from the board.
**Other warnings** includes quota pressure, concurrent checkout warnings, location gaps and
requests whose owner is unknown. A matching display label alone cannot prove a shared checkout.
Command reports show observed command shapes. **Not on this board yet** lists what the available
sources cannot support.

## Usage and rate limits

Your AI allowance sits at the top of Sessions, above the greeting. It names the selected plan window and reset
beside the percentage used and a bar. The tick marks how much of the window has elapsed when
the vendor published a clock. Choose another window when several are available. How the AI
allowance works shows the pace, reset time, source, and the projected budget end. It also
shows what the remaining budget buys at the measured paces and observed working time for the
project with the most measured work. Compare the budget's projected end with the reset.

Quota evidence also appears in Needs you, raised either by a level at or above 70 percent or by a
pace whose projected end falls before the reset. Codex reads rate-limit snapshots from its own
session files. Claude and Cursor use the harness credential to poll their vendor endpoint at most once
per five minutes while a page is open, and never refresh, write, log, or serve the token. This is on
until you turn it off: one line beside the windows says the quota is read with the logins on this
machine and that no session content is sent, beside Turn off quota reading. Turning it off stops
credential-backed fetches in this browser and hides their percentages and bars. Fresh Codex disk
readings and Antigravity receipts can still appear in Your AI allowance.
Claude's figures can also come from Claude Code's status line, with no credential: a status line
wrapper pipes its JSON to `--forward-usage`, which sends the board only the five-hour and seven-day
percentages and resets, to a route that answers this machine alone. They appear after a session's
first reply when Claude Code supplies them. The two sources make one Claude row. Per-model
limits come from the credential fetch and appear only for the week it measured. Turning off quota reading hides these too, in Your AI
allowance, a project's Usage and alerts view and Needs you's quota warnings; the dashboard still
receives and keeps them until it runs with `--no-usage`.
Cursor fetching is macOS-only, and because Cursor publishes a cycle end with no start, its row shows
a level and no clock.
Copilot contributes per-session AI Units from disk but no percentage because its entitlement is not
stored locally. Antigravity can forward quota from its status-line payload:

```json
"statusLine": {"command": "python3 <skill-dir>/launch.py <skill-dir>/notify_hook.py http://127.0.0.1:4553/api/usage", "enabled": true}
```

`--no-usage` disables credential-backed vendor fetching and drops forwarded quota for the run.
Quota read from harness-owned files still appears.
Expired, rejected, missing, or stale quota is withheld rather than rendered as zero. Claude, Codex,
and Antigravity may publish five-hour and weekly windows, while Cursor publishes its monthly billing
cycle. The allowance bars use accent below the window's sustainable pace, amber from 1× pace, clay from 1.5×, and neutral ink when no clock supports a pace.
Model-specific Claude weekly limits remain separate because the tightest model allowance can stop
work before the account-wide window does.

