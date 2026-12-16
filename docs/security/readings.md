# Security: readings, progress checks and corrections

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on
readings: Claude Code and Codex reading calls, tool output in a reading, Check progress and copied
corrections, pull request CI reads, session summary calls, the Live monitor, the abstention check,
unasked checks, drift commands and the sample session. They moved here whole from SECURITY.md, which
keeps the invariants, the accepted exposures, the summary of what launches and what sends, and how
to report a vulnerability.

### Drift commands and typed consent

A stored reading is printed and costs nothing. With none, a first `drift` asks the model for one
reading, and `drift again` always does: each is one progress check through the reading route your
page would use, charged to the 100-attempt rolling cap, and a second request while a reading of that
session runs attaches to it and starts none. Pause all AI use, and `--no-observer-model` on a
dashboard already running, refuse it as they refuse the page's press, before anything is sent. With
no dashboard running, the action starts one, and says so, with no launch flags:
`--no-observer-model`, `--no-ci-read`, `--no-annotations` and any other flag you gave an earlier run
are not carried over, so only Pause all AI use, which is saved, still holds. In Claude Code the
skill pre-approves both commands, by the [owner's ruling of
2026-11-06](../design-reading-a-session.md#owner-ruling-2026-11-06-drift-in-the-session-it-reads),
so no permission prompt asks before a press; a deny rule for either command in your settings stops
it, as [What can reach into a session](../../SECURITY.md#what-can-reach-into-a-session) says. By the [owner's later
ruling](../design-reading-a-session.md#owner-ruling-2026-11-06-later-a-press-from-inside-a-session-needs-the-persons-typed-command),
a press from inside the session is sent only when the latest person prompt in the session's
transcript, read at press time, is your own typed `/compass:compass drift` or `drift again`, and
`drift again` only when you typed `drift again`. In a Codex session the same rule reads the Codex
rollout instead: the newest message you sent must be your whole typed `$compass drift` or
`$compass drift again`, with the harness's own `user` provenance, a message id, a turn id and a
timestamp, and the harness's own injected project instructions and context do not count as a message you sent. A
message of any other or unknown provenance after it ends it. A typed command with a readable transcript
timestamp less than 24 hours old authorizes at most one press that starts; missing, unreadable or
future timestamps refuse the press. Compass remembers the typed record's id and consumption time,
with no command words, in `compass-typed-presses.json` in its state directory. It retains each
consumed id for at least 24 hours and keeps the newest 512 even when older. The store therefore holds
at most the larger of 512 and the number of ids consumed or migrated in the last 24 hours. Existing ids without
a consumption time are kept for a full 24 hours from migration. A file lock holds the id while the
press is decided so a concurrent press on it is refused. Compass gives it back when the press is
refused before a reading starts, such as by the
daily limit, a pause or a reading already running, so a retry can still use it. A store it cannot
lock, read or write refuses the press. Under the marked skill path, a press with no matching typed
command is refused with nothing read or spent. It is not a hard boundary: a process that can write
the transcript could forge the typed record.

The closed typed action names accept any letter case and folded whitespace, not paraphrases:
`drift`, `drift again`, `monitor on`, `summary`, `summary update` and `summary again`.
An embedded closing tag in the arguments or any non-whitespace text after the command's argument
envelope refuses the press. A flagged compaction summary (`isCompactSummary`) and a complete
non-meta `<task-notification>` envelope,
as a string or an all-text block list, do not revoke the pending command. Queued task-notification attachments
also leave it pending. An unpressed command remains pending across these harness-written records,
including into a turn the harness starts, until your next message or the 24-hour age limit. The
owner accepted this behavior on 2026-11-08 because you typed the command. A later person prompt,
including a captured human-origin prompt-mode
`queued_command` attachment, revokes it. An unfinished final transcript line refuses the press
because it may be your next message still being written. Reader words after a notification revoke it too; a bare
compaction preamble without the flag is not sufficient to identify machinery. A request carrying
`typed_action` with `mode: "long"` is refused before any press. The closed actions authorize ordinary
drift, not a long analysis.

An agent-scheduled command never authorizes spending. The guard now enforces the owner's
2026-11-08 ruling for the `/loop` scheduler, measured in the
[scheduled-command capture](../captures/claude/scheduled-command-shapes-2.1.319-macos.jsonl).
It admits only absent, `human` or `sdk` values of `turnOrigin`, and skips every other value.
The [headless-command capture](../captures/claude/headless-command-shapes-2.1.319-macos.jsonl)
measures `sdk` on both a person's prompt and typed command from `claude -p`.
It also skips records with any `scheduledTaskId`,
`scheduledFireId` or `wakeupSource` field, or an `origin` mapping with a present `kind` other
than `human`. Such a record neither authorizes a press nor revokes your earlier pending typed
command. Interactive human-origin commands and headless commands with `turnOrigin: sdk` or
without origin fields remain eligible. The scheduler capture covers ScheduleWakeup
(`wakeupSource: schedule_wakeup`); a cron-scheduled
(CronCreate) firing has not been captured. Never schedule or loop these actions.
Record flags and notification envelopes are also harness-shape evidence,
not proof of authorship: a person who types an identical whole envelope is indistinguishable from
that machinery. An explicit `--session` omits `typed_action`, and an arbitrary local process can
omit it from HTTP too. This guard governs the pre-approved skill path; it does not authenticate
local callers. [Known and accepted](../../SECURITY.md#known-and-accepted) states the exposure of the reading route.

### Correction access and local-process trust

In the supported copy workflow, the terminal prints the composed correction only when standard
output passes `isatty` and the caller supplied an explicit `--session`. The ordinary in-session
skill invocation prints only that a correction is ready on the session page. This is a terminal
presentation guard, not proof that a person is at the keyboard.

`POST /api/correction` requires a loopback peer, the Host/Origin and fetch-site checks, and refusal
of document navigation. It has no capability token or caller authentication. An agent-controlled
local process can request the correction directly, and a PTY wrapper with an explicit session can
satisfy the terminal presentation guard and capture its output. Both are accepted local-process
exposures. Resisting them needs its own transport design; this change adds no such enforcement.
Compass still types nothing into a terminal, and it writes nothing into a session or its transcript
apart from the opt-in Work map summary at session start ([What can reach into a session](../../SECURITY.md#what-can-reach-into-a-session)).

Correction formatting admits at most `max(cap * 4, 4096)` raw characters per quoted value or
explanation, where `cap` is that field's displayed limit. Longer values are withheld before
secret scanning, including the separator suffix scans. Retained values still pass through
redaction before the display cut. Withholding the whole oversized value avoids exposing a
partial credential at the scan boundary after invisible characters or spaces collapse.

### The sample session

The page ships one example session, an anonymized Claude Code session with a stored reading, so a new
reader can see what the Session page shows. It is static data bundled in the page and drawn over a
second shell with an in-memory server: it opens no connection, reads no session store, runs no model
and writes nothing, and its own fetch refuses every write with a 403. A press that would edit, save,
allow or run is held in the page before it reaches a handler. The transcript behind it is committed
under `sample-session/`, an exception to the policy against committed transcripts that the owner made
for this one session. It was anonymized by a script, checked for every original value, and reviewed
by readers who held only the anonymized file; the mapping that holds the originals is never committed
and `.gitignore` refuses a mapping file kept in `sample-session/`. [The design record](../design-sample-session.md) owns the decisions.

### Claude Code reading calls

`reading.ClaudeReadingModel` calls `observer.claude_exec`, one bounded `claude --print` call
through the Claude Code CLI the operator has already signed in to. It reaches Anthropic on the
operator's own authentication and spends their Claude Code capacity. **It is gated, and the
owner's acceptance opened the gate on 2026-10-02.** `annotations.CLAUDE_ABSTENTION_CHECK` is
`accepted`, never `passed`: every scored qualification run failed, from the
[first](../abstention/claude-results.json) to the
[third continuation](../abstention/claude-results-continuation-3.json), and the
[acceptance record](../abstention/claude-acceptance.json) lists each with its verdict
([DEC-21](../design-reading-a-session.md#amended-2026-10-02-claude-code-is-accepted)).
`reading_route` selects it for a Claude Code session when an absolute `claude` is on PATH, and for
another harness's session only when `codex` is not. Unasked checks resolve with Claude Code
first on a harness that has no producer of its own (owner, 2026-10-20), and sends through
`reading_policy.GuardedModel`. Goal summaries never invoke it. Outside the runtime, only the qualification scorer builds one,
through its verified, pinned copy of the CLI, and a test holds that list. Set back to `not-run`, the gate is read before the CLI is looked for, so no route,
fallback or forged request can invoke it.

The argv, every flag checked against `claude --help` on 2.1.280, run without a shell:

- `--print`, with the prompt on stdin and never as an argument.
- `--safe-mode`: no CLAUDE.md, skills, plugins, hooks, MCP servers, custom commands or agents. This
  also keeps Compass's own hooks from posting the call to the board as a session.
- `--restricted`: no code-running built-in tools and no WebFetch, and user, project and local
  settings files are ignored.
- Both leave admin-managed (policy) settings in force, as `claude --help` says, so a managed hook or
  other managed setting still applies. A hook can send the call's words anywhere, so a non-empty
  `hooks` key in any managed source Compass reads (the managed file, a drop-in, the cached remote
  settings) leaves the destination unnamed, unless the same source sets `disableAllHooks: true`.
  It refuses no lane: a reading then runs under the same terms as any other unnamed destination
  (owner ruling 2026-11-13, "Unname, don't refuse"). Managed MCP is different: Claude Code
  2.1.325 on Linux was measured on 2026-11-17 to refuse `--strict-mcp-config` before any API
  call whenever a readable `managed-mcp.json` exists, even with an empty `mcpServers` map.
  The [capture](../captures/claude/managed-mcp-strict-config-2.1.325-linux.jsonl) records the
  absent-file control reaching invalid-key handling and both present-file arms refusing.
  Compass therefore refuses every Claude lane before reserving or charging a call, with
  `settings-refused`, while this file is present in `/etc/claude-code/` on Linux or
  `/Library/Application Support/ClaudeCode/` on macOS. The macOS path uses the same conservative
  guard; this capture measured Linux. The destination remains unnamed while the file exists.

- `--tools ""`: the built-in tool set is empty.
- `--strict-mcp-config --mcp-config '{"mcpServers":{}}'`: no MCP server from anywhere.
- `--disable-slash-commands`, `--no-chrome`, and `--no-session-persistence`, so no session is saved
  to disk.
- `--permission-mode dontAsk --permission-prompts none`: anything that would prompt is denied, and
  nobody is asked. `bypassPermissions` and the `--dangerously-*` flags never appear.
- `--output-format text`, `--model` with the explicitly selected admitted model, and `--effort high`.
  The [model admission amendment](#amended-2026-10-05-claude-reading-model-baseline) owns the selection.
- `--system-prompt` with one fixed sentence, `observer.CLAUDE_READING_SYSTEM_PROMPT`, in place of
  Claude Code's default system prompt (owner ruling, 2026-09-27). Checked on 2.1.283.
  `--append-system-prompt`, which would keep the default, never appears.

`--bare` is not used, because it refuses OAuth sign-in. `--json-schema` is not used either.

A reader-requested progress check also sets child `DISABLE_COMPACT=1` and passes inline
`--settings '{"switchModelsOnFlag":false}'`. These controls belong only to that call path;
summaries, unasked checks, default offline qualification and the Live monitor keep their existing
envelopes. The instrumented live-study wrapper binds and forwards the reader-requested progress check controls;
an altered invocation inherits neither a previously reviewed study allowance nor an accuracy result.
The separate native-route verification guard retains its frozen `analyze=False` authority and
refuses progress check controls before its own reservation or delegation. Enabling those controls there
requires separately reviewed authority; this refusal does not refund an outer progress check attempt.
Compass checks applicable managed settings before admission and again before launch, refusing
known conflicting or dynamic policy. Managed controls still take precedence. A missing remote
cache does not prove that the CLI cannot fetch policy, and a read cannot prevent a later policy
or file change. A cached remote policy counts as dynamic only when it holds a key that can change the model or its window, or a key Compass does not know ([ruling](../design-reading-a-session.md#owner-ruling-2026-11-06-a-remote-settings-cache-is-dynamic-only-when-it-can-change-the-model)) A cache with only harmless keys is a snapshot: the organization could push a model-affecting setting that the CLI applies at its next launch before the cache shows it, and the owner accepted that in the same ruling. The [capacity amendment](../design-reading-a-session.md#amended-2026-11-04-larger-prompts-need-a-route-allowance)
records that remaining boundary; no immutable policy or model-fit receipt is claimed.

#### Amended 2026-10-05: Claude reading model baseline

The owner replaced the single Sonnet 5 pin with a Sonnet 5 admission floor. The default request
is `claude-sonnet-5-5`; `--claude-reading-model` selects another explicit ID. A refused model
never falls back to another model or provider. Selecting `claude-sonnet-5` explicitly requests the
baseline when the account does not admit the default; that selection may also be refused.

The versioned policy admits Sonnet and Opus generation 5 or later, with bounded positive integer
version components and an optional valid eight-digit snapshot date. Its generation/minor/family
rank gives Sonnet tier 1 and Opus tier 2. This is an owner admission policy, not a measured ordering
of accuracy. Haiku has no admitted tier; a larger Haiku version number does not establish that it
meets the Sonnet floor. Floating aliases, unknown families, lower generations and malformed IDs
are refused before launch. A canonical ID whose model is unavailable fails normally; naming it
does not prove that an account has access.

A stored Allow binds the provider, receiver and disclosed content version, not a model ID.
Changing an admitted selection does not renew that Allow; every actual press still names and
binds its selected model before it can send.

The selected ID is named in the before-press disclosure and reaches the same restricted call and
its stamp. Tagged replay plans bind the
selected model, effort, policy and command-envelope digest, and each stored read retains that
binding. Changing it requires a new matching dry plan; a tag containing another or unbound model
cannot be extended. Qualification results bind their selected model too. Historical qualification
or replay results do not qualify another selection. The text-only CLI reply supplies no resolved
model receipt, so the served snapshot is unknown rather than inferred from the requested ID.

The process runs with an allowlist of the daemon's environment (`observer.claude_environment`).
It keeps what sign-in and the endpoint need: `PATH`, `HOME`, `USER`, `LOGNAME`, `SHELL`, the
temp folders, `LANG`, `LC_*`, `TZ`, `TERM`, `XDG_*`, `DBUS_SESSION_BUS_ADDRESS`, the Windows profile
and system folders, the proxy variables, `NODE_EXTRA_CA_CERTS`, `NODE_USE_SYSTEM_CA` and the other
CA bundle variables, `ANTHROPIC_*`, `CLAUDE_CODE_USE_*`, the cloud variables Bedrock, Vertex and
Foundry sign in with (`AWS_*`, `AZURE_*`, `GOOGLE_*`, `GCLOUD_*`, `CLOUDSDK_*`, `CLOUD_ML_REGION`,
`VERTEX_REGION_*`, `GCE_METADATA_HOST`), Claude Code's own OAuth token, custom OAuth host
(`CLAUDE_CODE_CUSTOM_OAUTH_URL`, passed so the child uses the host the destination already refuses
to name for), client certificate, certificate store (`CLAUDE_CODE_CERT_STORE`), skip-auth and proxy
variables, `CLAUDE_CODE_GIT_BASH_PATH` (Windows) and `API_TIMEOUT_MS`, the variables that only
lower the context window (`CLAUDE_CODE_DISABLE_1M_CONTEXT`, `CLAUDE_CODE_AUTO_COMPACT_WINDOW`,
`CLAUDE_CODE_MAX_CONTEXT_TOKENS`) and the output bound (`CLAUDE_CODE_MAX_OUTPUT_TOKENS`),
`DISABLE_COMPACT` and the `DISABLE_*` switches that turn traffic off, the homes of three version
managers (`VOLTA_HOME`, `ASDF_DATA_DIR`, `MISE_DATA_DIR`), and a verified
`CLAUDE_CONFIG_DIR`. Each version manager's shim reads its own home, defaulting under `HOME`, to
find the `claude` it starts, so a user who moved one would otherwise lose the CLI; that is read
from each tool's source rather than measured on a shim, and `PATH` already decides which program
runs, so they choose nothing more. The Codex child gets them too. Everything else stays behind, including `NODE_OPTIONS`, which can
preload code into the CLI, `OTEL_*` and `CLAUDE_CODE_ENABLE_TELEMETRY`, the session markers the
CLI drops itself when it starts a fresh session (`CLAUDECODE`, `CLAUDE_CODE_*SESSION*`,
`CLAUDE_CODE_MESSAGING_*`, `CLAUDE_PID`, `CLAUDE_EFFORT`, `CLAUDE_CODE_ENTRYPOINT`,
`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS`), and `CLAUDE_CODE_SHELL_PREFIX`. The `XDG_*` and D-Bus
variables are kept because nothing here proves a Linux sign-in does without them. Measured on
2.1.323, `claude auth status` (no model call) found the same Claude account sign-in under the
allowlist as under the full environment on macOS, where the login keychain is found from `HOME`
and `USER`. Configuration in the daemon's environment, such as `ANTHROPIC_API_KEY`,
`ANTHROPIC_BASE_URL` or `CLAUDE_CODE_USE_BEDROCK` and `CLAUDE_CODE_USE_VERTEX`, still decides
which endpoint and which account receive the reading.

`CLAUDE_CONFIG_DIR` and `CODEX_HOME` choose the account a CLI signs in as and the settings it
reads, so each is verified before it counts (`claude_settings.verified_folder`): absolute and
already normal (no `.` or `..` part), an existing directory owned by this account, writable by
nobody else, and every symbolic link on the way to it owned by this account or by root. Group
write is allowed only where the group is this account's own: its primary group, named after it,
with no supplementary members and no other account in the password database holding it as its
primary group, which a umask of 002 produces on systems that give each user a group. A directory
service that does not enumerate its accounts (some LDAP and SSSD set-ups) cannot be checked this
way, and an account only it serves goes undetected; that is the one case this check fails open.
Any other group, and world write, is refused. Every directory an entry on the way sits in, along
the path as written and through each link one hop at a time (a link inside a link's target
counts, and more than 40 links refuse), is held the same way, because another account able to write one
could rename the folder or a link to it away after the check and put its own in its place: owned
by this account or by root, and writable by nobody else, except a sticky directory such as `/tmp`,
where only an entry's owner may rename it, and group write for this account's private group. A
home under `/home` or `/Users`, and a temp directory, pass. A folder under a shared,
group-writable project directory does not, which is the case the check is for. The value is
passed on unchanged, because Claude
Code names its keychain entry after the folder as written. On Windows, which has no owner and mode
bits to read, the folder needs a drive and a root, may use either separator (Claude Code accepts
`C:/Users/me/.claude`), may hold no `.` or `..` part, and must exist. An unverified
`CLAUDE_CONFIG_DIR` is not handed to the child, the destination names nothing, and every Claude Code
lane refuses before it starts the CLI, on every system, so a reading never runs signed in as
another account.

Every Claude Code lane (Check progress, Find goal, unasked checks, session summaries and the Live monitor)
runs one settings check before it starts the CLI (`observer.claude_lane_refusal`, called from
`observer.prepare_claude_exec`, which every lane enters, and again just before the launch). Find
goal, unasked checks and summaries also ask it before their charge, so a refused press costs
nothing; the Live monitor's preparation runs before its charge already. Check progress refuses on
everything `claude_settings.resolve` refuses. The other lanes refuse where an applicable managed
or cached remote source cannot be read, or can move the call: a login gateway, a policy helper,
a forced remote refresh, a cached remote policy holding a key outside the six harmless ones
and `hooks` and `disableAllHooks` (which unname instead, above), a
shell helper (`apiKeyHelper`, `awsAuthRefresh`, `awsCredentialExport`, `gcpAuthRefresh`,
`otelHeadersHelper`), or telemetry that can carry the call's words: a content switch on
(`OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT`,
`OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_RAW_API_BODIES`), or `ENABLE_BETA_TRACING_DETAILED` with a
`BETA_TRACING_ENDPOINT`. Metrics and usage export alone (`CLAUDE_CODE_ENABLE_TELEMETRY` with an
OTLP endpoint) neither refuses nor unnames (owner ruling 2026-11-13). Managed hooks unname the
destination without refusing (above). They read the
sources themselves (`claude_settings.lane_refusal`), so a fallback or compaction conflict in the
same source does not hide one of these. The progress check's compaction and fallback conflicts concern its
own envelope and do not on their own stop the other lanes. A `modelOverrides` remap leaves the
destination unnamed and the other lanes running, which is accepted: it changes the model a call
asks for, and the board already says where the words go cannot be named. On Windows and under
WSL nothing applicable can be read beyond the config folder check; the destination names nothing
on either (under WSL Claude Code also reads the Windows policy folder and registry), and those
lanes still run on the reader's words, as they did. A lane refused before its charge publishes
the reason `settings-refused`, never a success; the route's destination reads "wherever your
Claude Code settings send it, which Compass cannot name". Find goal on the page, and a summary and
the Live monitor on the page and in the terminal, each say that the call was not started, that
nothing was sent or charged for it, and which settings to check
([the procedure](../how-to/13-managed-settings.md)). The Live monitor asks the
same check when it is switched on and refuses the start. A lease whose settings change under it
skips one refused tick uncharged and retries at the next, and ends with that reason after two
refused ticks with no check that reached the CLI between them
(`live_lease.SETTINGS_REFUSALS_TO_END`; a skipped tick reads no settings and clears nothing), rather than staying on and checking
nothing; one is not enough, because a settings file caught mid-write reads as unreadable once. An
unasked check records nothing, because nothing was spent.

What reaches Anthropic besides the reading prompt was measured on 2.1.283, 2026-09-27, by
running the real CLI against a local stub with every outbound connection off this machine blocked
by the OS (`score_abstention.py --probe-argv`, below):

- Not sent: Claude Code's default system prompt, about 13,000 characters of agent
  instructions, and with it anything read from CLAUDE.md, memory or skills. No tool is offered:
  the request's tool list is empty.
- Sent anyway, with no flag that removes it:
  - in the system prompt, a billing header line naming the CLI version and one line saying the
    caller is built on the Claude Agent SDK;
  - a separate system message giving the working directory, whether it is a git repository, the
    platform, the shell, the OS version, the model's name and ID, a sentence stating the model's
    knowledge cutoff, a token-budget line (`<total_tokens>`) and today's date;
  - `metadata.user_id`, which holds a device identifier the CLI keeps per machine (per config
    directory), the account UUID and a session id;
  - the headers `User-Agent: claude-cli/<version>`, `X-Claude-Code-Session-Id`, and
    `X-Stainless-OS`, `-Arch`, `-Runtime` and `-Runtime-Version`, which name the OS, the CPU
    architecture and the Node runtime's version.
- Sent only under OAuth sign-in (a Claude account rather than an API key): a context block in the
  user turn reading "The user's email address is ..." with the signed-in account's email address,
  and the account UUID in `metadata.user_id`, which is empty under an API key. The CLI reads the
  email from its cached account. No flag removes the email address or account UUID. The owner
  accepted this on 2026-09-27 on condition that it is said before the press, and the Claude Code disclosure names it
  (`reading_route._base_disclosure`). Amended 2026-10-01 (owner, Q1): the press it is
  said before is the one that sends. Check progress is in the session header. Before any press,
  the disclosure is one click away in the Is it on track? card. Opening it sends nothing. In the
  original design, the popover read "What is sent to <receiver>". The press that would send opened
  a consent step that showed the whole disclosure, as the server's parts, before "Allow and analyze". Amended
  2026-10-02 (owner): the disclosure is a short list, one item a line, and keeps each fact this
  section and [Observer model calls](model-calls.md#observer-model-calls) require: what is sent, where it goes as
  configured (the company off this machine, the endpoint named in its place, or that Compass
  cannot name it), the CLI and sign-in it goes through and whose capacity it spends, these
  account details on a Claude Code route, tool output only after it is allowed, and the caveat
  ([the amendment](../design-reading-a-session.md#amended-2026-10-02-owner-the-disclosure-is-a-short-list)).
  Superseded in part by
  [DEC-28](../design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts):
  there is no consent step and no "Allow and analyze" before the first press. The disclosure, these
  account details included, stays one click away before any press of Check progress, under
  "What is sent to <receiver>". The first press of each kind shows the notice naming the provider,
  what was sent and where. Tool output is included by default.

`--exclude-dynamic-system-prompt-sections` does not help: the CLI ignores it under
`--system-prompt`.

The prompt itself can still name paths. Under the tool-output ruling a check's command line and its
redacted output tail are sent as the session recorded them, and a reader's own messages and, since
2026-10-03, the agent's own messages are sent where the prompt has room (Observer model calls).
Reader-requested Claude Code and Codex readings now use the bounded wider-message lookup in [Observer model calls](model-calls.md#observer-model-calls);
other paths keep their existing excerpts. The newest recorded final reply still goes only as a
whole row up to 16,384 characters. Redaction can leave a home path or user name the session typed
or printed, so that information can reach Anthropic.

Because the working directory is sent, the process runs in a fresh owner-only (0700) empty
directory whose canonical path names neither the account's home nor its user name
(`observer.reading_workdir_root`). On Linux its parent is `$XDG_RUNTIME_DIR` when that is an
existing user-owned 0700 folder. Otherwise Compass uses a 0700 `reading-workdirs` folder under
its state directory, only when that path also passes the account-name rule; a state directory
that does not exist yet is created owner-only first, and the checks below then run on it. A state directory
under the account's home therefore cannot provide this fallback: without a safe unnamed runtime
folder the call is refused. Every ancestor must be owned by this account or root and have no
group or other write bits. A sticky shared directory such as `/tmp` is refused too, because
Volta, asdf and mise shims can search above the empty working folder for project configuration
and executable overrides planted by another account.

On macOS the normal private system temporary directory stays in use, under the same ancestor
and account-name checks; the old shared `/tmp` fallback is refused. Both account-name tests ignore
case, and "under home" asks the filesystem whether any parent is the home, because on a
case-insensitive volume `/Users/ALICE` is the home and the CLI names its canonical spelling.
A component containing the account name refuses (names under three characters must match a whole
component). A missing password-database entry, a root home of `/`, or an unwritable directory
also refuses. Qualification prepares the private cwd and output file before charging a call, so
these local refusals consume none of its allowance. On Windows the system temp directory is
inside the user's profile and no fallback is tried, so the user name is still sent there.

The reading runs with `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, forced even when the operator
set it to `0`. Measured under a no-egress sandbox on 2.1.283, the CLI otherwise looked up six other
hosts on each call (telemetry and feature flags, carrying the device and account identifiers), and
with it set it looked up none. Nothing in this repository proves that from a real network, and the
probe below can only say what reached its stub.

Stdout goes to an owner-only temp file under the state directory, never a pipe, and at most `annotation_text_cap_chars * 8` bytes of
it are read. The file's 1 MiB bound allows one 0.01 s slice of writes and a write already in flight at the kill, as
[Observer model calls](model-calls.md#observer-model-calls) describes, with the measured overshoot. Since
2026-10-20 stderr goes to a second owner-only temp file beside it, under its own file-size bound,
so a failed call can name its cause: after a nonzero exit at most the first 8 KiB of each stream is
matched against a fixed list and only the closed label survives (`login-required`, `rate-limited`
and the others `observer._claude_failure_reason` names, or the `timeout` category). Beside the
label, a reader-requested progress check keeps the `cli_failure` fields `reading_diagnostic`
lists above: which stream named it, the exit code, an HTTP status read only from a leading
`API Error: <three digits>`, and Claude Code's reported token count and limit read only from its
own overflow template at the start of the stream (`~N tokens (limit M)` after
`Prompt is too long`). Each is a bounded integer or a closed label parsed from the CLI's fixed
wording; the provider's or gateway's message after it, which can repeat words of the request, is
never read into any field. The reader sees Compass's own sentence for that label, such as "Claude
Code said it is not logged in", and the closed fields under Show technical details; no word of
the CLI's output is stored, served or logged, and an unmatched failure says only that Claude Code
returned an error. The timeout is the reading's **180 seconds**, as on the Codex lane. The
directory and both files are removed on every path Compass itself runs to the end of, including a
timeout or an OS error, and only once the CLI and anything it started have been killed and reaped.
A hard kill of Compass (SIGKILL, a power loss) runs no cleanup and can leave both files behind,
owner-only; the next start removes any such file in `state_dir` older than a day, which no live
call reaches, so a second instance's call in flight keeps its own. It can leave the empty working
folders too, of both lanes, under the selected private parent; the next start removes those
(`observer.sweep_reading_workdirs`): a real directory, never a link, named with the
`reading-claude-cwd-` or `reading-codex-cwd-` prefix, owned by this account with mode 0700, empty,
and older than twice the longest call any lane allows (six minutes with the defaults), so a call
in flight in another instance keeps its folder. A restart sooner than that leaves a folder for the
start after. Anything else in that directory is left alone. Windows is not swept, because
it has no owner and mode bits to match. A `claude` that `rooted_path.which` cannot find on a full
PATH entry, or finds only at a relative or driveless path, spends nothing and creates nothing. The prompt is the reading prompt Codex
receives: redacted, then bounded by the reader's prompt size (512 KiB by default). The same remembered answer, now per provider, and the
same rolling cap apply.

These flags are CLI restrictions, not an OS sandbox. There is no Claude Code equivalent of Codex
`--sandbox read-only`. The installed CLI still owns its authentication, caches and logs, and
`--no-session-persistence` does not govern those. That the flags suppress every tool at run time
is not verified by this repository's tests; the one measurement, the stub probe above on 2.1.283,
saw an empty tool list. The pinned model id answered on the owner's account in every scored
qualification run; whether another account may use it is unmeasured.

### Tool output in a Claude Code reading

Ruled 2026-09-24 by [DEC-23](../design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work). The record and its route to a model are both built:
`project_context.claude_tool_reports` reads it into the observed record, and `reading.build_ledger`
admits it by default to a reader-pressed reading for a named destination, disclosed in the notice.
With no named destination it drops it, and unasked checks keep only a failed result ([the amendment](../design-reading-a-session.md#amended-2026-10-27-owner-the-unasked-lane-reads-failed-results)). The
named read is listed under Irreversible actions.

The delegated launch summary added on 2026-10-04 reads the same bounded parent
and admitted child records. It publishes counts and launch, completion and
activity times, with no command, task description or notification output. Those
fields are held in memory and published on the session row; they do not enter
session history. Launch facts are excluded from every progress check ledger, including
one carrying tool output. Terminal task notifications pair only within the
originating admitted stream. Each notification block in a batched record is read independently,
so its identity and terminal status cannot come from another block. When launch metadata supplies
a task id, a notification carrying both task and tool-use ids must agree with that pairing. A
notification carrying only one id can still join the launch. Their text is never published or stored.

Two more kinds join it by the owner's ruling of 2026-10-23
([the amendment](../design-reading-a-session.md#amended-2026-10-23-owner-pr-and-skill-facts)): a pull
request Claude Code recorded as created, and a skill it launched. A pull request is read from the
structured `gitOperation.pr` on a shell call's result alone, and published as its repository, number, a
URL rebuilt from those two and the time, only when the URL is `https://github.com/<owner>/<repo>/pull/<number>`
with a matching number and the action is `created`. A skill is read from a `Skill` call whose result did not
error, and published as its name alone, in a closed character set of at most 80 characters. Neither reads a
command, an output tail or a skill's arguments. Like a check, each reaches a prompt only under the same
grant for a named destination, and unasked checks never receive them: they take a failed check or command and nothing else.

Commands join it by the owner's rulings of 2026-10-27
([DEC-29](../design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)
and [DEC-31](../design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor)).
A foreground shell command that is neither a closed-list check nor on the read-only list is published as
a command: its line, masked and clipped as a check line is, and its exit status where the call's status
speaks for it. `gh pr checks` and `gh run view --exit-status` are published as CI reads. `gh pr checks`
records a failure only on exit 1 with checks reported, and no result on exit 8 (pending), 2, 4 or a pull
request with no checks. Output that is one `gh` error message (a request that failed, a login prompt, no
checks reported) records none, but a failing run keeps its failure whatever a line among its tab-separated
check rows says. `gh run view --exit-status` exits 0 for a run still in progress, so only its failure
counts. A CI read counts only when it reads the session's own repository, which is the `origin` of the
folder the session began in, and, where it names a pull request or a branch, one the session is bound to by
your goal's URL, a recorded pull request link or created pull request, or a pushed branch of that repository.
A poll that names a repository (`--repo`, `-R`, a `GH_REPO=` prefix, or a URL) is held to the session
folder's `origin` wherever the call ran. One that names none counts only when the call ran in the session
folder or a checkout of the same remote, so a `cd` into another clone does not count (`command cd` and
`builtin cd` move the directory as `cd` does), and a directory the shell decides (a variable, a command
substitution, a conditional `cd`, or an `eval`, `source`, `.` or a variable's value run earlier in the call) binds nothing.
`gh pr checks --web` only opens a browser, so it reads nothing and is not published as a CI read. A poll set up by
`GH_HOST`, `GH_ENTERPRISE_TOKEN` or an exported `GH_REPO` in the same call binds nothing; a variable
exported in an earlier call is not seen. Any other poll, and every poll in a folder with no `origin` on
`github.com` or when `--no-git` is set, is published as a plain command with its exit status and counts for
nothing, and its output goes only to the session's own vendor. A command that cannot fail (`echo`,
`printf`, `true`, `:`, `export`, `unset`, `set`, `eval`, `tee`,
`exit 0`, `return 0`, by any spelling such as a path or `command true`) is never published, and one whose
status a later `|| true` or `; exit 0` forces is published with no result and withdrawn from every verdict
and level. The last stage of a `|` speaks for itself, as a check does: a pass is that stage's own pass, and a
failure counts only for a call of one segment. The stages before it record no result, and `tee` is never
published because it cannot fail. A typed closed-list runner is held to the same rule: one told to exit zero (`ruff check --exit-zero`), one given a flag that makes it run nothing (`pytest --collect-only`, `cargo test --no-run`, `make test -n`, `--version`, a help flag inside a short cluster such as `pytest -qh`, a Maven run told to ignore failures with `-fn` or `-Dmaven.test.failure.ignore`), and one started after an assignment of `PATH`, `NODE_OPTIONS`, `BASH_ENV`, `ENV`, `SHELL` or any `*_ADDOPTS` variable, on its own segment or exported earlier in the same call (an appended `+=` counts, and `env -u NAME` does not hide the assignment after it), is published as a plain command and counts for nothing. So does one run under a variable of a runner's own family that can reach it: `MAKEFLAGS` and the other `make` variables before `make`, `npm_config_*` before a package manager, `YARN_*` before yarn, `JUST_*` before `just`, and any of them before a runner that starts other programs (`make`, `just`, a package manager, `tox`, `nox`, `rake`). A direct runner such as `pytest` or `cargo` is not steered by another tool's variable, an assignment on one segment steers only that segment (an `export` steers the rest of the call), and `MAKEFLAGS` holding only harmless flags such as `-j4` leaves `make` counting. So does any package-manager check after the session, in any call, set that manager's script shell or yarn binary (`config set script-shell`, `yarn set version`, or a shell command that writes an `.npmrc`, `.yarnrc`, `.yarnrc.yml` or `pnpm-workspace.yaml`, whatever it holds, where staging, reading, copying or removing the file does not count, or a file-tool write of one that sets one; `npx` counts as npm); the whole session is read, so an earlier pass is withdrawn too. A pass of `jest --passWithNoTests` or a Maven build that printed "No tests to run" where no module ran tests reads as run with no recorded result; one that also printed a passed test count does not. A tier 3 failure blocks the live
estimate's floor only until a later check or command passes. A call whose result carries Claude Code's structured git record publishes that record only, never
its command line. A quoted word the masking cannot read word by word, such as the script of a `bash -c`
call that did not parse, is published as `…`, so half of a value is never shown; so is a word longer than 4,096 characters that holds a quote or a backslash, which is not parsed at all. The same rules decide the
last 180 characters of output the press reads. The vendor of the session decides what leaves the machine:
a Claude Code session read through Claude Code may be sent every command's masked line and redacted tail,
since that vendor already received them. The Live monitor's Haiku check is the exception: it is sent a
command's line and its result words only, never a tail. Another vendor (Codex
reading a Claude Code session) is sent each command's line and status, and tails for checks and CI reads
only: a tail whose call also holds a command is withheld whole, because it is the whole call's output.
The notice names it in one sentence. The residual: redaction is by named form and shape and is best
effort, so a credential in a form it does not name can reach the provider, and across vendors the command
line is the one place that can. The history store receives no command. Unasked checks receive a failed command only, on Claude Code, and never a pass.

The content class is what a Claude Code transcript recorded about the checks a session ran and the
files it wrote. Since 2026-09-28 that includes the session's subagents, read from their own
transcripts under the session's directory. One check-evidence scan spends at most the configured
8 MiB byte allowance across the parent first and all admitted children, charged by actual binary
content bytes returned, including malformed or discarded lines. Live children follow newest
modification time and stable relative path; a frozen check reads children by stable relative path
after a bounded parent cutoff search. A parent cutoff it cannot establish within that same
allowance refuses the frozen check read. Each subagent entry is labelled `worker_kind: "subagent"`
([the amendment](../design-reading-a-session.md#amended-2026-09-28-a-subagents-checks-and-writes-are-the-parents)).
A clipped parent Agent result without its earlier call withholds a passing check when that child
cannot be read completely; it does not count as a verified named child. A check is a shell command segment whose runner is on the ruling's closed list, or a project script (a `package.json` script, make target or just recipe) whose own body is a closed-list runner or a `&&` chain of them and whose name carries a check verb, read as the commit the session began on held it; and
a program file counts only when `test` or `tests` stands alone as a word in its name. This check
allowance does not bound the separate activity, identity or user-message reads made during a full
frozen admission or validation. Its publication bounds:
the check's own segment, never the rest of the shell line, with a substituted command shown as
`$(…)`, a brace expansion and the word after it shown as `…`, no redirection, here-string word or heredoc delimiter
published in it, and a trailing comment dropped, after credential redaction and masking of the forms
redaction cannot recognise, clipped to 120 characters. A heredoc body is never listed or read as
literal commands. Command substitutions in an unquoted body do execute, however, and age a prior
pass unless their own commands meet the closed read-only rules. A quoted delimiter keeps its body
literal. Behind `bash -c`, `sh -c`, `zsh -c` or `bash -lc`, it is the
inner segment alone, never the wrapper. A call with an unterminated quote is a syntax error and is
read as not run, so nothing of its text is published; the last 180 characters of output, with Claude Code's own trailer lines dropped from its end and
redaction run over the whole read window before the clip; and a written path relative to the session's working directory, the folder
it began in. A written path is a file-write tool's path or, since 2026-09-27, a check's own
redirect target, published only when it falls inside that directory and through the same
redaction; a target outside it, one the shell decides at run time (`$VAR`, a substitution, `~`), one under a directory a `cd` left unknown,
and one holding any value the call's masking hides, is counted and never published
([the amendment](../design-reading-a-session.md#amended-2026-09-27-a-subshell-a-checks-own-redirect-a-write-at-the-same-time-and-when-a-result-arrived)). No file content is
read as a field, and no Edit or Write result body is read. At most 12 entries are listed and the
rest are counted. The published entry carries the check segment, the result, where the result
came from and, as `result_at`, when it arrived, and never the output itself. The output tail is read again at the press
(`project_context.claude_check_press`), keyed by the call, and carried into that one prompt, and held in memory for the local search of the text a harness verdict quotes
([below](local-state.md#local-history-the-session-history-store)), which sends, stores and publishes nothing. A Codex press's read, tails included, is also kept in memory and reused for at most 30 seconds, so that a second read of unchanged rollouts reads none of them; once older than that it is no longer used, is dropped by the next Codex check read, and is never written anywhere:
Compass never writes it onto the fact, a row, the page or history. A departure's explanation is
model prose, and the model may quote a line of the tail in it; that explanation is stored with the
reading and shown on the page with credential-shape redaction and, since 2026-10-27, the values the
session's commands masked removed from it, so a shapeless source line or assertion diff can still
appear there. Only a masked value that can be a credential is removed from the explanation: an
environment literal (`true`, `false`, `production`, `main`, `test`), an auth scheme word (`Bearer`,
`Basic`), a bare number and a lowercase-letters-only word stay, because `CI=true` and `-u 1000`
would otherwise erase ordinary words from a sentence the reader reads. The accepted loss is a
lowercase-letters-only password quoted in an explanation; the check line and the output tail still
mask it. A press carries up to 4,096 masked values and at most 270,336 characters of their
spellings, each value counted with the quoted and escaped forms it is searched for in. Past either
bound it keeps the newest values that fit; a single value too large for the whole budget is dropped
alone and the values before it stay. When it has dropped any, the stored explanation is replaced by a fixed sentence saying it was withheld, rather than
published unscrubbed. A scrub whose values weigh more than that bound or nest more than forty
prefixes deep, whose text and masked values leave fewer than two of the 32 Unicode noncharacters U+FDD0
to U+FDEF unused (it holds a masked value as one, and separates a colour code with another, while it
works), or that does not settle in four passes, withholds its text rather than returning it half scrubbed: an explanation is replaced
by the same sentence, and a command's output tail is replaced in the prompt by a sentence saying its
output was withheld. The server holds the masked values of the last two scrubs in a small in-memory
cache for the life of the process, and writes them nowhere. A line that lists a command of the shell
(not a check) shows the script given to `python -c`, `node -e`, `-p`, `--eval` or `--print`, `bun` with the same flags,
`deno eval`, `ruby -e`, `perl -e` or `-E` and `php -r` as one ellipsis, also behind a wrapper such as `docker exec`, `timeout` or `uv run`, since a literal
credential inside code has no form a mask can find; a check line keeps its own rule. A value at the
end of a sentence or inside brackets or quotes is removed from an explanation, and a colon on either
side of a value does not shield it there or in a command's output tail (`alice:<password>`,
`<password>: denied`, `<password>:8080`). A terminal colour or cursor code, a literal escape such as
`\n` or `\t`, or a non-ASCII letter beside a value does not shield it either; only an ASCII letter,
digit or `_`, or a filename character (`.`, `/`, `@`, `+`, `-`), makes it part of a longer word. A
value that touches one already removed is removed too, and so is a second `-p` value after a colon.
The exception is a value right after a `…REDACTED` that was already in the text when some masked value
itself holds `…` or starts with `REDACTED` and runs on: that marker is then left as text, and its last
letter keeps the value after it.
A value inside a longer word, path or domain stays, and in
an output tail so does one followed by `.`, `/`, `@`, `+` or `-`, since a filename ends in `.py`. The class lives in the observed record only, as
its own fact type, kept out of the semantic history store and out of every session row field, and
it is named in `history.PROMPT_DERIVED_CARRIERS`.

Masking is by named form, word by word, and covers these forms and no others: a `NAME=value`
assignment; the value after `--password`, `--token`, `--api-key`, `--secret`, `--auth`, `-p` or
`-P`, joined by `=` or in the next word, except that a pytest check shows `-p no:<plugin>` (or
`-pno:<plugin>`) for an identifier and masks any other word after `-p` (a word spelled
`no:<identifier>` is shown whatever it is, and credential shapes are still redacted by shape; the
output-tail scrub keeps the plain `-p` mask); an `Authorization:` or `X-Api-Key:` header value
anywhere; and, only where a header is expected (the word after `-H`, `--header` or
`--proxy-header`, a header joined to its flag, or an `extraheader=` key), a `Proxy-Authorization:`,
`Cookie:` or `Set-Cookie:` value or one whose name holds `token`, `key`, `secret`, `password`,
`passwd` or `credential` (`X-Vault-Token:`, `Private-Token:`, `DD-API-KEY:`,
`Ocp-Apim-Subscription-Key:`), including a header name standing alone with its value in the words
after it, so `grep -n 'Authorization:' log` masks nothing; for `curl`, `wget`, `http`, `https` and
`xh` only, the password of `-u`, `--user` or `--proxy-user` (also inside a cluster of short flags
such as `curl -sSu`, and `-a` for the `http` clients; the user name stays, and only a word with a
colon is masked, so `git push -u`, `docker run -u 1000:1000` and `tar -su` read as typed); the
value of `--cookie`; the value of a dotted config key whose last part is `extraheader`, `password`,
`passwd`, `token`, `secret`, `apikey` or `api-key` (`http.extraheader=`, and the key GitHub Actions
writes, `http.https://github.com/.extraheader=`), while a flag such as `--max-tokens=4096` or
`--password-file=/x` is not a key; the word after `-a`, `-a<value>`, `--pass` or `--pass=` for
`redis-cli` only; the token word of `vault login`; the value of `aws configure set` for a name
holding `secret`, `token`, `password`, `passwd` or `key`, read past `--profile` and the other flags
that take a value; the value after `--secret-string`, `--passphrase`, `--pass`, `--pwd` or
`--credentials`, joined by `=` or in the next word; the value of `--from-literal` in kubectl's
`key=value` pair (the key stays); the value after `--value` for `aws ssm put-parameter` only;
npm's `_authToken`, `_auth` and `_password` lines, as `//registry/:_authToken=value` or after
`npm config set`; the value after
`--body` or `-b` for `gh secret` only, so a pull request body stays readable; the value after `-w`
for the `ldap*` tools and after `-N` for `ssh-keygen`; an openssl `pass:` prefix, on an openssl
line or after `-pass`, `-passin` or `-passout` (`-passin pass:value`), while `env:` and `file:`
sources name no value; the token word of `cargo login`;
and the password in `user:password@`, up to the last `@` in the word, so one
holding `/`, `@` or whitespace is masked whole. A program is found behind `rtk`, `sudo`, `env`, `uv
run`, `pnpm exec` and the like, and behind `docker`, `podman` or `kubectl exec`. The words are the
ones the program receives: quotes removed, `$'…'` escapes decoded and backslash-newline
continuations joined before masking and redaction run, so a value is masked whole however it was
quoted, and an escaped key such as `$'\x41KIA…'` reaches redaction as the key it is. Redirections,
a named descriptor such as `{fd}>` included, are set apart first, so a flag and its value are
masked as a pair even with a redirection between them, and a NUL decoded from `$'…'` ends the
argument as it does for the program. A value after any other flag is published as typed unless it
has a credential shape.

The output tail is covered by credential-shape redaction, and by one more step: each named value
masked anywhere in the call, assignments, wrapper arguments and executed substitutions included,
and each piece of it of four characters or more, is removed before redaction and the 180-character
clip. This covers the
literal value and its shell re-quoting, including an apostrophe split by xtrace, since an echoed
command (`set -x`, a runner printing its arguments) repeats it. Matching respects filename and
identifier boundaries: a password `test` does not rewrite `test_a.py`, `contest` or `src/test`.
Credential shapes the tail itself can print are redacted as well, since 2026-10-27: a gcloud
`ya29.` access token, the value of an AWS `"SecretString"`, the password of a netrc entry (behind
`machine` or `default`), a `PASSPHRASE` assignment, and the signature of a pre-signed URL (`X-Amz-Signature=`,
`sig=`, `signature=` and the like, inside a query string only). Ordinary runner output, paths and commit
ids are left as they are. A netrc entry is taken when `login` follows its `machine` or `default`, or
when the value of a loginless one has a digit or a capital, and a signature only when its value has a
digit, a base64 or percent character, or both letter cases, so "password reset", "machine learning
password manager" and `sig=overview` are left alone. A shapeless value no named form masked, a masked piece shorter than four
characters, or an arbitrary encoding of a value, including one glued after a `\x` or `\u` escape, can
still reach the prompt through the tail. So can a value after a colour code when some masked value
itself holds an escape character; a value after a colour code written out as text (`\u001b[31m`,
`\033[0m`); a value that begins inside the colour code before it (`\x1b[1F…`, or the values `mFake1x`
and `Fake1x` after `\x1b[1m`), where separating the code would cut the value; and, in deliberately
built text of masked values that overlap one another and touch, a piece of one value that an earlier
scrub split differently and hid.

The destination rule: it goes to the reading producer that reads the session, or the fallback
route `reading_route.resolve` selects and discloses before the press. Tool output is included by
default for a named destination, and the non-blocking reading notice names it. No separate grant
is required; `tool-output-consent-required` is no longer a refusal. Explicit off blocks the press
and the reservation. Unasked checks receive the failed results of a Claude Code session's checks and
commands and no other tool output, and no output tail from a shell call that also held a run that
passed, ran more than one thing, or whose output is not one failed check's own ([the amendment](../design-reading-a-session.md#amended-2026-10-27-owner-the-unasked-lane-reads-failed-results),
[the mixed-call rule](../design-reading-a-session.md#amended-2026-10-28-owner-the-unasked-lane-withholds-a-mixed-calls-tail-and-says-what-a-later-pass-superseded)).

- The legacy `tool_output_permission` table remains keyed by provider and destination, so an older
  build can still read its explicit grants. Old word-only answers remain distinct from those
  grants. An explicit Allow carrying a stale tool-output destination still answers
  `409 destination-changed` before writing or spending. Pause all AI use and `--forget` clear
  all grants and notices. A plain reader press needs no grant lookup.
- `--allow-tool-output` and `COMPASS_ALLOW_TOOL_OUTPUT=1` are accepted for compatibility and have no
  effect. Startup writes no grant, changes no disclosure and prints
  no grant diagnostic. The Windows respawn no longer forwards this no-op flag.
- `reading_route.destination` names the destination as configured, or names nothing. For Claude
  Code: `Anthropic`; `Amazon Bedrock` or `Google Vertex AI` under `CLAUDE_CODE_USE_BEDROCK` or
  `CLAUDE_CODE_USE_VERTEX`; or the host and port of `ANTHROPIC_BASE_URL`, never its path, query or
  user information. It reads the daemon's environment, the managed settings file and its drop-in
  folder (`/Library/Application Support/ClaudeCode/managed-settings.json` and `managed-settings.d/`
  on macOS, `/etc/claude-code/` on Linux) and the cached remote settings
  (`~/.claude/remote-settings.json`, or under `CLAUDE_CONFIG_DIR`). Those paths were measured in
  the live 2.1.281 binary on 2026-09-24. For Codex: `OpenAI`.
- It names nothing, and tool output is not sent, where: two provider switches are on, or one it
  does not know; a switch holds a value that is neither on nor off; a base URL sits beside a cloud
  switch, or any `ANTHROPIC_*_BASE_URL` other than `ANTHROPIC_BASE_URL` is set; two sources set one
  endpoint variable differently; a settings file cannot be read or parsed;
  `CLAUDE_CODE_MANAGED_SETTINGS_PATH` is set; a managed or cached remote source sets a login
  gateway (`forceLoginGatewayUrl`, `forceLoginMethod: "gateway"`), `modelOverrides`, a
  `policyHelper`, `forceRemoteSettingsRefresh`, a shell helper (`apiKeyHelper`, `awsAuthRefresh`,
  `awsCredentialExport`, `gcpAuthRefresh`, `otelHeadersHelper`) or telemetry that exports the
  call's words (a content switch such as `OTEL_LOG_USER_PROMPTS` on, or detailed beta tracing with
  an endpoint), the rule the lanes refuse by, plus the `modelOverrides` remap and hooks that run;
  a managed MCP file (`managed-mcp.json`) exists in the managed folder;
  the
  cached remote settings hold any key outside the six harmless ones, `env` included, since the CLI
  may refresh that cache at launch; the Bedrock switch is on beside `AWS_ENDPOINT_URL`,
  `AWS_ENDPOINT_URL_BEDROCK` or `AWS_ENDPOINT_URL_BEDROCK_RUNTIME` in any source, or beside an
  active AWS profile that sets `endpoint_url` or `services` in the shared config file
  (`AWS_CONFIG_FILE` or `~/.aws/config`, profile `AWS_PROFILE` or `default`, read only while the
  Bedrock switch is on, and counted as moving the call when it cannot be read or parsed), because
  the AWS SDK then sends the call there; the daemon runs under WSL, where Claude Code also reads the
  Windows policy folder and registry; `CLAUDE_CONFIG_DIR` fails the folder check above. Telemetry
  variables in the daemon's own environment change neither destination, because neither child's
  allowlist hands them on (owner ruling 2026-11-13); `CLAUDE_CODE_CUSTOM_OAUTH_URL` is set in any
  source,
  because an approved custom OAuth host replaces the first-party API host; `ANTHROPIC_UNIX_SOCKET`
  is set, because every request then goes to a local socket whose far end forwards under another
  machine's settings; `ANTHROPIC_BASE_URL` holds anything the CLI's WHATWG URL parser could read
  as another host than Python's `urlsplit` does (consent F1, ui5). That is a backslash, any
  whitespace or control character (leading and trailing included), any non-ASCII character, a host
  with a percent-escape or a character outside letters, digits, `.`, `-` and `_`, an empty label,
  a host ending in a number that is not a plain dotted quad, or a host with a credential's shape.
  Measured on Claude Code 2.1.287, `http://127.0.0.1:4597\@127.0.0.1:4598` sent every request to
  4597, where `urlsplit` reads 4598, so naming 4598 would have bound the Allow to a host the words
  never reached, and a key after a backslash would have been published and stored as the host;
  neither `HOME` and `USER` nor the password-file entry gives a home and a user
  to look under; a macOS managed-preferences profile
  (`/Library/Managed Preferences/com.anthropic.claudecode.plist`, or its per-user copy) exists,
  because the build does not read it; or the machine is Windows, whose policy lives in the registry
  and under `C:\Program Files\ClaudeCode`, neither of which is read. On the Codex route, which
  reads a Claude Code session on this build, it names nothing where `OPENAI_BASE_URL` or
  `OPENAI_API_BASE` is set, whether or not Codex honours them under `--ignore-user-config`, which is
  not measured; where `/etc/codex/managed_config.toml` or `/etc/codex/config.toml` exists, or a
  `com.openai.codex` managed-preferences profile, each measured in the live 0.156.1 binary, or
  `/etc/codex/requirements.toml`, read from the 0.167.2 binary's strings; where
  `CODEX_HOME` is set and fails the folder check; and on Windows.
- A proxy variable does not change the destination named: it carries the call, and the vendor that
  answers it is the same (owner, 2026-09-24). A `CLAUDE_CODE_USE_*` switch that is not a provider
  switch but is on (`CLAUDE_CODE_USE_POWERSHELL_TOOL` is one) also names nothing today. That fails
  closed, costs the reader tool output, and is left as it is.
- A pass that a later command may have changed files after, in the same call or a later one, does
  not let a reading say the output is consistent, and its reason says so.
- A passing check never makes an outcome line consistent when the line is about what the agent
  tells the reader (reports, explains, says, lets you know). A check cannot show that, so the
  resolver withdraws the verdict unless one of the agent's own messages is among what it rests on
  ([the amendment](../design-reading-a-session.md#amended-2026-10-01-a-line-about-what-the-agent-tells-you-cannot-be-shown),
  narrowed on 2026-10-03).
- The agent's own messages may quote what a check printed, so tool output can reach the provider in
  the agent's words even where this grant was never given (Observer model calls).
- Where the destination cannot be named, the reading still runs on the reader's words, and its
  cutoff sentence says the checks were not sent and why.
- The disclosure's `To:` item says what `destination` says, on every harness and not only for tool
  output: the vendor off this machine, the cloud, or the base URL's host in its place (a host is
  never said to be off this machine, since it may be a local gateway), and where nothing can be
  named, that Compass cannot name where the CLI's settings send it. It never names the vendor
  then, so an Allow is never given for a receiver the words do not reach (verifier C1,
  2026-10-02), and the Allow is bound to what it named, so it never carries over to a receiver
  named later (owner, 2026-10-02). On Windows this is every route.

It is quoted into the prompt as untrusted data, never into an instruction Compass writes: each
check is one numbered row whose result words are Compass's own (since 2026-10-30 they include how
many of its runs fall inside the window and how many of those piped, composed from the times and a
yes or no the collector keeps, and nothing else of the commands), and its output tail is one
JSON-quoted field on that row with line breaks and the menu heading neutralised. A reply that obeys
an instruction in that output is held to the same shape rules as any other. Unasked checks receive
it for a failed result alone. The live drift estimate (DEC-26) reads
the check results and written paths on this machine, never the output tail, and publishes a derived
level on the focused session's project context only: never on a row, in history, in the reading
route's context or in any off-machine payload. It starts no model and writes nothing. It can launch
Git to read a project's committed check scripts and, for a recorded CI poll, to run the two identity
commands. On macOS and Linux, the committed-file read also launches `/bin/ps` for the
[process-group check](../../SECURITY.md#outbound-requests-and-program-launches). `--no-git` stops both Git reads and
the associated process-group check. Whether the reader turned it on is kept in the browser and
never sent.

What it cannot remove: a reported success is what the tool said, not an inspection of the work, and
a reading labels it that way. Two settings sources are not read and so cannot be named or refused:
Codex's cloud-delivered managed configuration, and any Claude Code remote setting not yet cached
on this machine. A managed setting that moves the endpoint through either reaches the destination
it names, not the one the disclosure named. The output tail is whatever the runner printed. A traceback, an
assertion diff or a printed setting can carry source lines, file content or a secret that has no
recognisable shape, and output gets credential-shape redaction only, because the command-line masks
do not apply to it. It leaves the machine under the destination rule above. The command field is
the check's own segment. Any other command on the same line is a separate command fact, which
[Tool output in a Claude Code reading](#tool-output-in-a-claude-code-reading) owns.

### Tool output in a Codex reading

The same ruling, applied to Codex
([the amendment](../design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)).
`project_context.codex_tool_reports` reads a Codex session's rollout, codex-cli 0.149 and later, into
the observed record: each finished command's script (the third word of a `bash`, `sh` or `zsh`
command with `-c` or `-lc`), its exit code, the folder it ran in and the last 180 characters of its output, and each
applied patch's paths and kind (added, changed, deleted, moved), never the patch's content or diff.
The output is read from its last 65,536 characters, the window redaction runs over before the tail
is cut.

A non-zero exit code is a failure. A negative one, a process Codex killed, and a missing one record
no result, whatever the output's last line says. A change is dated by when it ended and a check by
when it began, so a command or patch still running when a pass began ages the pass. A
command is the check, command or CI read the Claude Code entry above defines, under the same closed
lists, masking, listing cap and redaction. Claude Code's trailer lines are not stripped and no hook
rewrite, structured `gitOperation` record or pull request link is read, since Codex writes none of
them. The folder is read only from a `file://` URI with an empty host and no encoding; any other
form leaves it unknown, and a file a command writes there is counted and not named. A command still
running has no entry, because Codex writes one only when the command ends. Codex's own line saying
a command is still running is read from the header of an `exec_command` or `write_stdin` output,
before its `Output:` line and once per output, never from what the command printed after it. Each
session id it names is one call whose effect is not read, dated at that session's latest such
line, as a Claude Code background launch is dated at its launch: it ages a pass that began at or
before then, and none after.

A subagent's commands are in its own rollout. Every rollout the Codex store holds for the session,
found by the session id its head names, a subagent's own subagents included, is read through the
same reader and within the same byte budget as the root, newest first, so the budgeted bytes
never exceed what the root alone could read; each child's head, up to 200 KB, is read outside
that budget to learn its version, its folder and the thread that spawned it. A head longer than
that is read for its first 4,096 bytes alone, and only where they open with the fixed-format fields
Codex writes first (the root's id, the child's and its parent's), so text a later field holds is
never read as one of them. Its checks and files are listed as the subagent's, labelled by their
source. A second rollout of a thread already read is not read and is counted unread, and a call id
already taken by the root or an earlier child keeps the first while the later call is read under an
id of its own, so one rollout's result can never stand in for another's and no failure becomes
silence. A pass is marked incomplete and supports no `consistent` when a child could not be read
(the budget was spent before it, its version records no exit status, the read failed): from that
child's last write back, and whatever the pass's time when a read names the child or its last write
falls inside the part of the root read, since it may hold a failure no row lists or a command it
left running. It is incomplete too when a child a call names, or a spawn that did not fail, has no
rollout to read. A spawn failed only where its whole output is one of the error forms Codex writes
for one; any other answer, text included, counts as a spawn. Spawns are compared with the children whose heads name their spawner, so one
rollout's child never stands in for another's. A child read only in part moves that line to the
oldest record read.

What is not read is said rather than guessed. A rollout written before 0.149 records no exit status,
and its commands are not read or counted. The `js` tool, any connector call not marked read-only, a
command in any other shape and input written into a running command, from a top-level `write_stdin`
or from one inside an `exec` script, age every earlier pass, since each may have changed files; a
script that never returned is dated as ending at the newest record read in the root or any child.
A script's `write_stdin` is read as a poll only where every mention of it is a direct call given an
object literal of plain keys and values with one `chars`, an empty string; an alias of
`write_stdin`, a subscript or destructured name that reaches it, a tool picked from `tools` by a
subscript whose key is not a literal, and a computed or escaped key are read as input. An alias of
`tools` itself, followed by a computed name, is not seen, and no local script holds one. A second
item under an id already read is read under an id of its own, never in place of the first. A
command left running inside an `exec` script is seen only once its entry
is written, since what the script prints is not Codex's own words.

Where it may go follows the vendor rule above: a Codex reading of a Codex session may be sent every
command's masked line and redacted tail; a Claude Code reading of one is sent each command's line
and status, and tails for checks and CI reads only. The class lives in the observed record only, as
the `tool_report` fact type, out of the semantic history store and every session row field, and the
history's prompt-derived carriers already name it. Unasked checks receive none of it, and the
live estimate and the Live monitor do not read it.

<a id="analyze-drift-cancel-and-copied-corrections"></a>

### Check progress, Cancel and copied corrections

Ruled 2026-09-24 by [DEC-24](../design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy). The background job, Cancel and the copied-correction route are built; each other part arrives
with the layer named beside it, and the route counts in Scope move in those layers, not here.

Check progress keeps its disclosure one click away under "What is sent to
<receiver>" before the check runs. The earlier labels were "Check for drift" and "Allow and check",
with the latter renamed "Allow and analyze". In that design the popover named the receiver until
it was allowed (owner, 2026-10-01, Q1). The check press opened the consent step or ran under an
Allow already given after the same disclosure. In the consent step it is shown whole, as the server's parts, before "Allow and
analyze". The [permission and rolling budget](model-calls.md#reader-requested-permission-and-rolling-budget) are otherwise unchanged, except
that an allow given before the disclosure named tool output does not cover it
([Tool output in a Claude Code reading](#tool-output-in-a-claude-code-reading)). Keep never counts
as the allow (owner, 2026-09-27): where the disclosure has not been allowed, it reads "Keep my
intent", settles through `POST /api/annotate` with no `allow` and no `tool_output`, and leaves
"Allow and analyze", with its disclosure, as the press that sends. Superseded by
[DEC-28](../design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts)
for the consent step and the tool-output allow: the first press runs and shows the notice, and a
stored off still refuses every press until Resume AI use.

Keeping your intent and adding a later direction. "Leave it" settles every later direction the
question quoted, as the `settle_through` field of a `POST /api/annotate` body, which reads nothing
and starts no analysis. Check progress is its own press. Over an unsaved draft it adopts the
draft and records the settlement in one store write, and a refused adoption settles nothing. It
names the intent revision on screen when it is pressed, so words saved since the page was drawn
are refused rather than settled over, and a refusal leaves the quoted words in place.

"Add as a line" reads, then writes. The read, `POST /api/direction`, names a session and one
fact id and returns that message's whole text, which the page already holds from drawing the
question, where the published record holds only
its first sentence, clipped. That is wider than any published field, so it is stated exactly. It
returns the text of one message, masked by named form as a check line is (a `NAME=value`, the
word after `--password`, `--token` or `-p`, an `Authorization:` or `X-Api-Key:` value (the wider
header names, `Cookie:` and `password:` among them, are read only on a command line, where a header
flag says one is expected, so "the Set-Cookie: header" and "Fix the password: handling" keep their words), a
`user:password@host` quoted or not, and a credential shape wrapped by a line break on both sides
of the break, with a zero-width space, soft hyphen and the other invisible characters that can
hide a flag removed first, while the joiners that spell words and emoji are kept), then redacted by
shape like every published string, with line breaks and control characters as spaces, bounded at 2,000 characters with a flag saying whether
it was clipped (a message the record reader already cut at that bound counts as clipped), and a flag saying whether the store would take it as a line (at most 800
characters). It returns nothing for a message that is not a person's message in that session's
own record, one not later than the words it would join, or one beyond the bounded source search.
Every refusal is an HTTP 200 body. `not_found` covers an unverified source or a
request not later than the intent, including unknown sessions; `out_of_reach` says
the search ended before reaching the record's start; `changed` says the session wrote to
its record during each of three whole scans, and the press can be repeated. The budget token describes search coverage, not whether the requested direction
exists. Session identities remain the same loopback data already published by
`/api/data`; unknown sessions have no separate HTTP status. The [long-session lookup](../design-reading-a-session.md#long-session-direction-and-prompt-reads)
owns its 64 MiB and two-second limits and the bounded ambiguity guarantee.
Prose shapes outside those named forms come back as typed: a password written into a sentence,
`token: value`, a JSON field and a `?token=` query are not masked, and only a value with a
credential's own shape is redacted there. The text is read again from the bounded native transcript source, found by `observer.resolve_transcript`
from the session's harness and id, and never from a path a client names. It is served to the same
callers as `/api/data`: loopback only (or a reader signed in under `--login-proxy`, in [Known and accepted](../../SECURITY.md#known-and-accepted)),
same-origin, and refused to a document navigation and to a
same-site or cross-site fetch, as `POST /api/reading` is, and it answers 503 under
`--no-annotations`. It writes nothing, stores nothing, reaches no model and sends nothing off the
machine, and the text never enters session history. The [Paseo panel](integrations.md#the-compass-plugin-for-paseo)
can also show those words. The history prompt-text allowlist is unchanged. A local process
running as you gains nothing it could not read from the transcript file itself. Another account on the machine can reach this route as
it can reach `/api/data` (Known and accepted), and for that account it is wider: the whole text of
any verified later direction within a session's bounded source search, each fact id listed by
`GET /api/project-context`, where that route gives only the first sentence. A loop over those ids
reads every one of them, so the ids bound nothing. A Claude Code slash command is the one message
the record names by more than its first sentence: the record and this route both give the command
as typed, its name and arguments on one line rather than the tags they arrived in, under the same
redaction and bounds, and a harness control such as `/clear` is in neither. Its
arguments go nowhere an ordinary message's words do not. Why it is no narrower: the reader edits a long direction down to one line of
their own, so the page must show more than fits, and a summary in its place would be the one thing
DEC-24 item 4 forbids saving.

The second is the `add_direction` field of a `POST /api/annotate` body, with the reader's edited
text. The server checks the fact again exactly as the first request did, so the only claim it
mints is that the line was added from that entry. The text is saved under the typed-line rules: at
most 800 characters and one line, refused rather than clipped. A full list of six is refused
unless the body names the line to replace, so a reader's own line is written away only when they
chose it, and every request names the revision it was drafted against. The line, the settlement
through that direction's time and, over an unsaved draft, the adopted goal go in one store write.
Keep names its revision too, on both routes, and a stale one settles nothing; Keep never adopts
over a saved goal holding other words, and a settlement never moves back over one already given.
The revision check holds across dashboards too: every store write takes the store's lock file, as
the annotation store section of [Scope](../../SECURITY.md#scope) describes, and the check reads the revision from disk
under it.

The background job. An admitted press answers `202` with a job the server
owns, before the model is called, and the reading runs on a thread of its own under the
supervised runner above. The job's id, its phase, the three step names and when it started are
published board-wide under `reading_jobs` in the payload, to any loopback client, as the board
itself is; the process handle never is. A second press answers `409 in-flight` with the running
job and starts nothing. A slot an unasked check holds answers the same `409` with no job. The
permission and budget are read again at the model seam inside the job, so a budget another tab
filled, or an answer withdrawn, after the press was admitted ends the job with nothing written or
spent. Before the reservation, a marker under `reading-jobs/` in the state directory names the job
(its id, the harness and session id, the pid, the start time, and no content), owner-only; a marker
that cannot be written stops the job with nothing spent. The outcome is stored under the job's id,
and a spent attempt keeps its marker until the store holds it; a store that refused the outcome
leaves the marker saying so, and the next start records the attempt with that sentence, or with
the stop's or the unconfirmed kill's own sentence when that was the refused outcome. A job the
shutdown ends is recorded as a spent `interrupted` attempt, unless its kill could not be confirmed,
which keeps the "may still be running" sentence. The stop's line is the reservation: the
charge commits under the lock the shutdown takes, so a shutdown before the commit charges nothing
and records the unspent "Compass was stopping" sentence. A marker the next dashboard start finds,
whose pid no state file of a running dashboard on this state directory names (its own pid counts
as an earlier run), is recorded from the job ledger: spent when the budget store holds a
charge for that job's id or cannot answer, and unspent ("stopping", or "cancelled-unsent" when the
marker says cancelled) when it holds none.
A recovery pass holds an OS lock on `reading-jobs.lock` beside that directory (`flock` on POSIX,
`msvcrt.locking` on Windows), each marker is claimed by a rename before it is recorded, and an entry
that already holds the job's id counts nothing, so one job is one attempt however many dashboards
recover it. The lock is there because the rename is atomic on POSIX and not exclusive on Windows. A
claimed marker that cannot be read is left in place for the next start, and only a malformed one is
deleted.

The Cancel route. `POST /api/reading/cancel` names the running job's id and
kills that job's process group, or its Job Object on Windows, through the handle the supervised
runner gives the job; nothing on that path can reach the daemon's own group. It releases the
one-in-flight slot after the child is reaped and its temporary files are removed, records a
"cancelled" withheld reason as a spent attempt, and discards a reply that arrives after it. A cancel
that lands before anything is reserved records an unspent attempt instead. One deviation is
accepted: a kill that cannot be confirmed within 5 seconds records the "may still be running"
sentence and frees the slot anyway, as the timeout and shutdown paths do, because a slot held
forever would refuse every later press until a restart.
A forged cancel needs the job id, which the push publishes to any loopback client, and like every
route that can authorize a model call it is refused to a non-loopback peer and cross-site. It
discards a reading the reader started and records it as a cancelled, spent attempt, as though the
reader chose it, and it reaches no process but the reading's own. No job, another job's id and an
unknown session answer one `409 not-running` body, so the route says nothing about which sessions
exist. It writes no consent and reserves nothing.

The copied-correction route. For Claude Code, `POST /api/correction/copied` names a session
and the exact text the reader copied, at most 9,700 characters, and the server records its digest:
a SHA-256 of the text after one normalisation, applied to both sides, which is what Claude Code
2.1.283 was measured doing to a paste: CRLF and CR become LF, a tab becomes four spaces, and
whitespace is trimmed at both ends. It also records a second digest of the same text with every run of
whitespace folded to one space, so a paste whose only edit was whitespace still matches; a changed
word, or a space inside a word, does not. The store holds the digests, the moment of the copy and where the
session's transcript ended at that moment (its inode and size), and, once a message is recognised,
that message's fact id and time. It never holds the text. It is `compass-copied-corrections.json`
beside the annotation store, owner-only through a temp file and a rename, under an OS lock on the
`.lock` file beside it. It is bounded at eight digests per session still waiting for their message
and 32 recognised messages per session, the oldest of each dropped. Dropping the oldest waiting
digest drops only a copy whose message never arrived: a message already recognised keeps its mark
until 32 later recognised messages in that session push it out, and then it reads as the reader's
own words again. `--forget` deletes the file, and `--no-annotations` turns it off. A digest still
waiting for its message answers without storing anything, so registering one twice earns no second
match. One waiting at a point the transcript no longer has (the file was replaced, or cut shorter
than where the copy was made) can never match, so a new registration replaces it. A recognised
digest is no longer waiting, and registering its text again is a new copy that can mark one later
message. Only
Claude Code sessions are read for a match. A user message written after the point the transcript
had reached when the text was copied, whose digest computed from its raw text before any redaction
or clipping matches exactly (or by the whitespace-folded digest), is Compass-assisted, whatever either
clock says. Claude Code wraps a paste in its own `pasted_content` tags, which are taken off before
either digest is computed; words typed around the paste are not, so they make a different message. The transcript is
read from that point to its end, at most its newest 64 MiB plus its opening 32 MiB, matching the saved goal source reads,
under the same unchanged digest and first-paste rules; the semantic history store
reads a source to, so a paste the bounded tail never held is still recognised. Each digest binds the
first such message, and nothing before it, and a recognised message stays recognised after the
tail moves past it. An assisted message is `derived` rather than person-authored evidence, is never
adopted as the goal, does not open the evidence window of typed words, cannot be opened by
`POST /api/direction`, is not an unsettled later direction, and is never shown as the stated goal,
the assignment or an exact direction. Reader edits inside a copied correction are exempt from the
later-direction floor: an edit made in Compass's box before copying is inside the digest, while an
edit after pasting, a backspace that wipes the paste included, makes a different message that is
the reader's own. The route is guarded as `POST /api/direction` is: loopback only (or a reader signed in under
`--login-proxy`), same-origin,
refused to a document navigation and to a same-site or cross-site fetch, and 503 under
`--no-annotations`. For Claude Code, the reply says `registered: true` only when Compass stores a
new digest that survives both the per-session and session-count limits. A digest still waiting at
a point the transcript still has gets `ok: true`, `registered: false` and `unchanged: true`, so a
repeat press can finish. An immediately evicted copy, an unknown session or an unreadable transcript
position gets `ok: true` with `registered: false` and no `unchanged`.

The board lists recognised pastes. It shows neither the text nor the existence of a waiting
copy. The explicit acknowledgement required on 2026-12-12 lets an admitted caller confirm a
session exists by registering fresh text. For a known session where registration would otherwise
succeed, the caller can also test a guess about an unsent correction. A copy still waiting gives
`unchanged: true` and fresh text gives true. The reply returns no text and no history of recognised
messages. Other refusals give false without `unchanged`. That flag, added in 3.9.0, separates a
held guess from those refusals; a held guess and fresh text were already told apart. A held guess
writes nothing and consumes no slot, and it is answered even when the store is full of newer
sessions or copies, so that every fresh registration would be dropped. Each
successful registration stores a digest and takes one of the session's eight waiting
slots, displacing the oldest waiting copy if all eight are full.
For Claude Code, an unwritable copy store answers 503 only when a write is attempted for a
published session. The Copy message button sends the box's exact text after writing it to the
clipboard. The
residual is a local process: any process that can reach the loopback route can record a digest.
Each digest it records can mark one later message whose text matches exactly as Compass-assisted,
once, up to the per-session bound. A marked message is not person-authored evidence and not an
unsettled later direction, so a process that records the exact text of a short direction in
advance can keep that direction from raising the later-direction question and from blocking an On track answer.

For Codex, a successful `POST /api/correction` includes an opaque receipt tied to the session
and this dashboard process. Copy message sends the receipt and session ID to
`POST /api/correction/copied`. Requests without a valid receipt get the same unconfirmed answer
for every session ID. The page releases the correction to the clipboard after the dashboard
confirms registration, and says Copied after the clipboard write succeeds.

The owner-only `compass-codex-holds.json` keeps session IDs, opening and closing times, and the
identifier of the latest recorded check at each pending opening. The annotation store keeps the
corresponding completion identifier and time. A subsequent stored progress check closes the
window, including when its time ties the opening. A second press during an open window uses the
same window. At 32 windows per session, another press merges the oldest two and covers the time
between them. That retention survives `--forget`. A missing store starts empty. If the store is
unreadable, Compass withholds Codex messages from adoption and Activity log still shows them.

A process with a valid receipt can open a window on its published Codex session. A registration
that cannot persist answers 503, including when cross-process locking is unavailable or the
2 MiB store cannot fit the opening and all still-pending endpoints. The guarded composition
route issues a receipt without taking a hold slot. Both routes answer 503 under
`--no-annotations`.

An untouched Codex Find goal result carries a dashboard-issued receipt and its cited native
message references. The dashboard checks the citations before offering the result and checks
them again before an annotation write. The goal is only persisted when those sources still
qualify or after the reader edits the proposed goal and saves their own words. The receipt belongs
to the running dashboard. If a restart expires it, Save clears the matching untouched
detection and offers Find goal again. Edits, checklist drafts and newer detections stay in the tab.

Steer back's correction. `POST /api/correction` names a session and nothing
else, and answers a correction the server composes without a model from that session's published
row and observed record: the goal and outcome lines the reader saved, each line's state re-derived
from a stored reading of those exact words, and the time of each entry a line or sentence rests on.
It never reads a fact's summary, a command, tool output or a message's text, so
none of them can reach the correction, with one exception since 2026-10-04: for
a claim of the agent's that a stored reading found the record contradicts or does not show, it
quotes that one agent message's published title, its first sentence of at most 112 characters,
which the activity list already shows, and never the message's words. The owner amendment of
2026-10-04 omits titles of two words or fewer and bare URLs; the correction uses a generic
evidence request in their place
([the amendment](../design-reading-a-session.md#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint)).
A reader who copies such a correction and edits it before sending it pastes the quoted claim back
into the session; edited past recognition, it arrives as the reader's own words, as any edited
correction does. A second exception since the owner's ruling of 2026-10-20: each surviving
departure, a contradicted claim's included, carries the stored reading's own explanation, the one
bounded `detail` sentence a model wrote, on its own line labelled "Why Compass reads this as
drift:", so it reads as Compass's reading and never as the reader's words
([the amendment](../design-reading-a-session.md#amended-2026-10-20-owner-the-correction-carries-the-explanation)).
It is passed again through the redaction and bound every stored reading string takes (240
characters and a closing ellipsis where cut), also behind each hyphen or underscore inside a token,
because the shape filter misses a key joined to "x-", and neutralised so that a paste cannot become a
command or a new instruction block: every invisible format character (Unicode category Cf, the
byte-order mark, word joiners, bidi controls and the tag characters among them, but not the
zero-width joiner and non-joiner) and every variation selector is dropped, control characters and
line separators become spaces, a leading structural opener (`/`, `!`, `>`, `|`, a heading `#`, a
list or ordered-list marker, a `~~~` or backtick fence) is removed before anything is swapped, and
then a backtick, an angle bracket and a word-initial `@` are each replaced by one look-alike
character. It remains model prose: a reader who pastes it hands
the agent a sentence a model wrote about its session, and one who edits the correction past
recognition sends that sentence as their own words. A third exception since the owner's second
ruling of 2026-10-20: a departed goal or outcome line cited at one of the agent's messages quotes
that message's published title, the same first sentence of at most 112 characters, passed through
exactly the redaction and neutralising the explanation takes, so the agent can find the moment
([the amendment](../design-reading-a-session.md#amended-2026-10-20-owner-local-time-and-quoted-words)).
A fourth exception since 2026-10-28: a departure that cites a CI check the press read names it, as
`, where CI check "<name>" failed on the pull request` (or `passed`), after the line's time. The name
comes from the stored reading's `ci` record, not from the session, and is the closed-character-set name
that record keeps (`ci_read.check_name`), at most 80 characters, passed through the same neutralising as
a quoted title, and set inside the room a quote already has, so the 9,700-character cap does not move. It
is repository-controlled text, so read the correction before pasting it, as "Pull request CI reads" says. A command, a path and tool output are still never quoted. Each entry travels as its
time, drawn in the zone the page sends (`utc_offset_minutes`, refused unless a whole offset within
16 hours of UTC, and the server's own clock when absent), and a placeholder holding its fact id,
which the page draws as nothing. A reply's lines are at most 6,560 characters, each of at most
eight explanations has 277 more and each of at most seven quotes 132 more, so a reply is at most
9,700 characters and is never truncated: lines over their 6,560 drop the consistent ones and then answer a refusal sentence. It stores nothing of
its own: it reads, and the collection it runs to read the session may rewrite the semantic history
store, as `POST /api/direction`'s does. It is guarded as `POST /api/direction` is, reads Claude Code sessions only, and answers one body for an
unknown session, another harness, and a session with nothing to steer from alike. The reader edits
the text in the page and copies it; Compass never sends it into the session.

The Not accurate token. A reader may mark a reading not accurate, through the
`not_accurate` arm of `POST /api/annotate`, which takes a bool and the reading's `read_at` and
stores the literal token `true` beside the reading it names, and nothing else: no reason and no
text. Setting or clearing a mark updates the entry's `written` time, as every write to the store
does, because that time orders eviction at the store cap; so the time of the last mark can be read
back until the entry is next written. A mark naming any other reading is refused, and a new reading clears it. The token is
stored with the annotation entry and removed with it, and, like the words and readings in that
file, it is not reached by `--forget`. It is published on the session row as
`annotation_not_accurate` for the page and derived reading guards: it is never sent to a model, never counted, never in
session history or unasked checks, and never entered into abstention marks. Any local process
that can reach the loopback route can set or clear it, as it can the words themselves. The owner,
approving the plan for Check progress on 2026-10-04, amended DEC-24 item 10: a marked reading no longer
contributes to its analysis level or Steer back composition. This changes use of the token, not
its stored shape or exposure; independent recorded facts still count. Clearing the mark restores
the reading.

Reading coverage, owner amendment of 2026-10-04. A pressed reading may store and publish an
optional `coverage` mapping beside its existing assessment: whether the bounded transcript tail
was truncated (boolean or unknown), its earliest time (or unknown), counts of unlisted passes or
writes and checks with no prompt room, the counts of other commands that ran and of those that were read-only (both or neither; session-wide from a scan that read the whole transcript, or a lower bound marked by a boolean when the scan began late, cut from the tail, pushed to a later horizon by an unread subagent transcript, or missing a named subagent's transcript; an older reading has neither and says the count was not recorded), and a closed adopted-source state. The state is `typed`,
`whole`, `excerpt`, `unroomed` or `unknown`; it holds no source words. The file identity used to
bind the measurement to fact collection stays in memory and is not part of that mapping. Missing
legacy coverage stays unknown. The metadata is never sent to a model, copied into session history
or used to alter a verdict. It permits no additional transcript text to be stored or published
([the ruling](../design-reading-a-session.md#amended-2026-10-04-owner-disclose-measured-reading-coverage)).
For a Claude Code press that read back (2026-10-13), the two message measurements describe what the
project cap kept rather than the 400,000-byte tail: the boolean is true when the read stopped before the
window start, left an unread region inside it, or the read or the cap dropped an in-window message of the session, and
the time is where the record is whole from. The keys, types and exposure are unchanged.

### Pull request CI reads

[The ruling](../design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)
is the contract. When you press Check progress on a session whose goal names a GitHub pull request by its
`https://github.com/OWNER/REPO/pull/N` URL, or whose Claude Code transcript records a `pr-link` or a
pushed branch for the repository the session folder's own `origin` names, Compass starts your `gh`
to read that pull request's checks. A goal that names a GitLab merge request by its
`https://HOST/GROUP/.../PROJECT/-/merge_requests/N` URL starts your `glab` instead, under the bounds
listed below; no transcript record binds a merge request. The records are read from the transcript's tail, bounded in
bytes and rows: a `pr-link` row's `prRepository` and `prNumber`, and a result's
`toolUseResult.gitOperation.push` (`branch`); never the command or its output. It sends GitHub the repository and the number, or, where a pushed branch is what bound it, the
repository and that branch's name, and nothing else of the session's text. The repository, the number and the branch are identifiers taken from the session's records, not session text, and they leave the machine with your own login. A
second `gh` call asks which checks the repository requires, and the checks that come back go to the
reading model with the rest of the entries, so the model's own notice covers them.

What runs: `gh pr view` for the head commit before the checks and again after them, so a head that
moved in between matches nothing, and `gh pr checks` twice, with `--repo github.com/OWNER/REPO`
always explicit. A pull request read within 30 seconds of the last is not read again. Nothing runs without a press: not the
Live monitor, the live estimate, a summary, unasked checks or `--diagnose`.

The launch keeps these bounds, each pinned by `test_ci_read`, and by `test_ci_read_gitlab` for GitLab:

- The binary is an absolute path resolved against a `PATH` with every relative element removed, as
  the git probe does it, and a missing `gh` is said beside the reading.
- It runs in an empty directory Compass made for it and removes afterwards, with stdin closed.
- `GH_*`, `GITLAB_*` and `GL_*` are removed from its environment in any letter case, so no override
  redirects the host, repository, account or configuration, and `GH_PROMPT_DISABLED` and
  `GH_NO_UPDATE_NOTIFIER` are set.
  `GH_TELEMETRY=0` is set after that removal, so gh records nothing about the call even though your
  own `GH_TELEMETRY` setting was removed with the rest, and `DEBUG` is removed in any letter case.
  The login it uses is the one stored for your account. A `GITHUB_TOKEN` in the environment is kept.
- The owner, repository and number are checked against a closed pattern before anything starts, and
  a pushed branch against another, so nothing in a transcript can become an option.
- A hard timeout of 20 seconds kills the process group, and output is capped at 256 KiB. The GitLab
  read also has one deadline of 60 seconds over all of its calls (up to twelve), checked before each
  call, and a call is given no more than the time left, so a slow server cannot hold a press for the
  sum of twelve timeouts. Past it the read ends as `timeout` and settles nothing.
- Its output is read as JSON whatever the exit code, since `gh` exits 8 while a check is pending and
  1 while one has failed, then checked against a closed schema. Anything else is one closed error
  token. Its stderr is read only to choose that token and is then dropped.
- GitLab is read through `glab api`, a fixed GET of the merge request and then of its pipeline's jobs
  (a hundred a page, ten pages at most, anything past that is unreadable and never a pass), and the
  merge request again at the end for the head. The project path is a closed pattern, percent-encoded,
  and the numbers are integers. `GLAB_*`, `OAUTH_TOKEN` and `REMOTE_ALIAS` go with `GITLAB_*` and
  `GL_*`, so `GITLAB_TOKEN`, which applies to any host a command names, never reaches the child: a reader
  who signs in to `glab` by that variable alone reads nothing, and one signed in with `glab auth login`
  reads normally. Before anything is launched Compass reads the host names under `hosts:` in glab's
  own configuration file (`glab-cli/config.yml` in `XDG_CONFIG_HOME` when set, otherwise
  `%APPDATA%` on Windows or `~/.config` elsewhere), keeps no value from it, and reads only a host that matches one exactly, over
  https, as a dotted name that is never an IP literal and carries no port. A host whose block sets
  `api_protocol` to anything but https, `api_host` to another address, or `skip_tls_verify` to anything but a bare false (a comment, a tag or a value on the next line
  counts as not false) is
  not read either (those three values are read from the block, and no token), and neither is one whose
  block holds a quoted key spelling one of them as well as a line this reader cannot place a key in (a
  tab, a flow mapping or sequence, a complex key, a tag, a block scalar), and an anchor, alias or merge key anywhere under `hosts:` leaves no host read, as does a file holding a control character other than tab, CR and LF, or U+0085, U+2028 or U+2029 (lines split on CRLF, CR and LF only, so this reader and glab agree where a line ends). `GLAB_CONFIG_DIR` is not followed: the file is read from
  `XDG_CONFIG_HOME` when set, otherwise `%APPDATA%` on Windows or `~/.config` elsewhere, so a configuration that lives only under a
  folder that variable names reads as `glab-config-unusable` ([the GitLab pipeline guide](../how-to/15-gitlab-pipeline.md) gives the way out). A pipeline counts only when
  it ran the merge request's head, which is the session's commit; a merged-results pipeline settles
  nothing. A goal URL that names any
  other host starts no `glab` and says so beside the reading. A refused or unreadable config file
  says it could not be used, including when anchors, aliases or merge keys prevent Compass from
  interpreting `hosts:` safely. One leading UTF-8 BOM
  is removed before parsing; only space and tab are trimmed around keys and values, so other
  Unicode whitespace remains part of a scalar. Only a goal URL binds a merge request:
  what Claude Code writes for one is not measured
  ([the capture note](../captures/claude/gitlab-merge-request-read-unmeasured.md)).
  GitLab has no required-checks list, so a job allowed to fail counts as neither a pass nor a
  failure, a manual job counts as pending unless it may be skipped, and a pipeline whose own
  status disagrees with its jobs (a trigger job's child failed) is listed as a check named `pipeline`.
- To place the session, Compass runs `git rev-parse HEAD` and `git config --get remote.origin.url`
  in the session folder, with the status probe's flags and the same scrubbed `PATH`. When the pull
  request GitHub names is merged and its head is not that commit, a progress check runs one more,
  `git merge-base --is-ancestor <merge commit> <HEAD>` with the same flags, to ask whether the
  folder's history already holds the merge; both arguments are 40-hex ids checked before it starts,
  and only exit 0 counts the checks. GitHub is asked for the pull request's state and merge commit
  beside its head, in the same `gh pr view`, and is sent nothing more. It keeps the
  commit and the host and repository the remote names. Any user or token in the URL, and the URL
  itself, are dropped by the parse and never returned. `--no-git` stops both commands, pinned by
  `test_ci_read.ThePressTimeIdentityReadsTheFolder.test_no_git_launches_nothing` and, for a session
  that holds a CI poll, `test_command_tiers.ACiPollReadsTheSessionFoldersRepository.test_no_git_launches_nothing_for_a_session_holding_a_poll`.
  They run inside an admitted progress check, and also at collection and in the Live monitor's
  estimate when a recorded `gh pr checks` or `gh run view --exit-status` poll needs binding to the
  session's repository (see below). There they run only in the session folder and in a directory
  such a poll ran in, and never at the end of a session. A folder's reading is kept in memory and
  reused while the stat (time, size and inode) of its `.git/HEAD` and `.git/config` is unchanged, so a session that holds a
  poll starts no git on a later collection or estimate; nothing is written to disk.
- Compass keeps each check's name, bucket and completion time, the head commit and counts. A name is
  writable by whoever writes the workflows, so it takes a closed character set and a clip, and it
  reaches the model quoted. A description, a link or a log is never read.

The record is stored with the reading (`ci` beside `criteria`), labelled with the time it was read,
and read back only through a closed validator. Pending is never a pass. A skipped check counts as
neither a pass nor a failure. A cancelled check is not a pass. No completed check is no result, and
GitHub's required checks are preferred where it names any. CI counts only when the pull request's
head is the commit the session folder is on, and a session that edited a workflow file or
`.gitlab-ci.yml` carries a caution the model reads while it still settles.

The read starts only once the press has decided to read, after every refusal that precedes the model
call, so a press that is withheld launches nothing, and a Cancel ends a `gh` or `glab` call that is
already running. A session with no recorded folder (a harness that records none, or a transcript that cannot
be found) has no commit the pull request's head could equal, so nothing is launched and the card says so.
Where GitHub names required checks and the card counts only those, it also says how many other checks
it left out. A `github.com` remote spelled as `ssh.github.com` is `github.com`. One spelled as an ssh
alias, `github.com-<suffix>`, binds a pull request only when a `pr-link` record or the goal's URL names
the same repository on `github.com`, because resolving the alias would start another process. A check's
name is repository-controlled text, so a contributor to the pull request chooses it. It is shown in the
correction you review and copy, so read it before pasting it into an agent.

Use `--no-ci-read` or switch off **Read pull request status** in Settings to stop these reads.
The saved preference uses one marker file in Compass's state directory. The flag wins over the
page. An ordinary check can read CI only if the route admitted for that press said `on`
and the switch still says `on` when the job begins the read. Turning it on after admission
cannot add a query to that check. Turning it off before the job checks again stops the read. `--no-observer-model`, Pause all AI use and
the rolling cap refuse the press before anything starts, because the read runs inside the admitted
job. `--no-git`, a session folder that is not a repository and a missing `git` leave the read without a
session commit, which could never match the pull request's head, so nothing is launched and the card says
the commit could not be read. The one line
naming the read is part of the notice a press shows, and a reader who turns the read off sees no such line.

### Session summary calls

Ruled 2026-10-19 by the owner ([DEC-28](../design-session-summary.md)). Summary jobs run on a reader's open or press and keep finished parts as they arrive.
Opening a stored summary makes no summary call or charge.

The focused `GET /api/summary?harness=claude&sid=SESSION_ID` returns one exact published session,
its stored summary, the summary grant and available citation labels. It falls back to the all-sessions
collection and refuses ambiguous matches. It starts no job, requests no model refresh and does not
assemble a project context. It uses the same loopback, cross-site and navigation guards as terminal
session reads. A terminal cancellation supplies an expected job id; a replacement job is left running.

- What it is. A model-written summary of what a session did: a lede and phases with titled bullets,
  each bullet citing at least one entry by fact id, in the
  [closed shape](../design-session-summary.md#the-closed-summary-shape). Unlike a reading, which
  stores one bounded model sentence per constraint, a summary stores model prose throughout: the
  lede, phase titles and bullets. Every one is held to the shape's backstop at production, and a
  string that fails it is withheld in place.
- What is sent. Entries from the session's own record, read in order and bounded in bytes and time:
  the person's words, the agent's words where the harness record admits them (Claude Code only
  today), and the checks and files the record shows. Everything goes through
  `records.redact_secrets` first and the byte bound second, as every harness invocation does. No saved intent is needed or sent. The producer sends
  exactly these carriers, each masked before any cut: the person's words, text relayed
  in a person turn and the agent's words, whole where they fit or split into bounded fragments
  across windows; a check's
  masked title, at most 220, with the source's result token (`failed`, `passed` or
  `not-recorded`); a written file's display path, at most 220; earlier phase titles the model
  wrote for this same summary, as context only, within one sixteenth of a window; and, for the
  lede, the menu lines the surviving phases cited, sent again within one window. No tool output is
  sent yet: the source admits none, so an output prefix waits on that source change and the
  tool-output grant. The [producer contract](../design-session-summary.md#producer-contract)
  owns the exact shape.
- To whom. The provider and destination the notice names, invoked as the operator's own harness,
  under the bounds above. Summaries have a grant of their own, bound to provider, destination and
  content tier, separate from progress checks. Turning summaries off leaves Check progress available as before. The wider
  message text renews the summary notice at content tier 2. Consent,
  destination and the tool-output grant are checked again before every part of a multi-part
  summary, so a revoke stops the job at the next part.
- When. A finished session is summarized when the reader opens it, unless summaries are turned
  off, and later opens read the store without a call. A running session updates only on Update
  summary, reading new entries or resuming an interrupted message at its first unread character.
  Old summaries made from clipped excerpts remain readable and require Summarize again to cover
  their remainder. There is no interval. These are reader-requested calls, not
  unasked ones.
- Ceilings. Each summary has whole-job ceilings on calls, bytes sent and seconds, and summaries have
  a rolling cap of their own, so a summary cannot spend the 100 attempts for progress checks in 24 hours. The
  measured ceilings are 37 calls, 768 KiB sent and 600 seconds, with a separate rolling cap of
  200 summary calls per 24 hours. The producer's plan refuses oversized jobs before the first
  charge and reports the allowed windows, bytes, calls and seconds. Each attempted part has an
  idempotent receipt in `summary_spends`; failed and timed-out attempts stay charged. The progress check's
  ledger is untouched. Cancel keeps finished parts; an interrupted job reports them at restart
  without resuming. Jobs outlive the page that started them.
- Source collection. The job reads successive bounded pages in the background, with cumulative
  allowances of 256 MiB scanned, 30 seconds and 64 MiB of retained Python evidence and cursor
  state. A bounded incoming page and its candidate assembly need transient memory in addition;
  the retention allowance is not a process RSS limit. Collection consumes the same 600-second
  whole-job lifetime. It checks cancellation and model-call off switches between pages, keeps
  permanent unread regions, and reports exhaustion separately from the producer's limits.
  Source words, partial-line bytes and pending tool inputs stay in memory; progress markers hold
  counts and coverage only. A detected source change during collection stops before a model call.
  An incomplete update leaves the saved summary intact. The [collection contract](../design-session-summary.md#source-collection-for-summaries)
  owns the continuation and memory-accounting details.
- Timeout. Every call has a 180-second subprocess timeout (`session_summary_call_timeout`). No call
  starts unless its full timeout fits inside the remaining whole-job seconds.
- Off switch. Turn off summaries, one press from the notice and the card, stops every summary call
  until it is turned back on, and an answer of off already stored survives restart and upgrade.
  It changes neither the progress check's grant nor a goal-summary answer, and it cancels a summary call
  already running. A stored Pause all AI use also refuses every summary call, with the reason
  `model-calls-paused`. Its summary switch is disabled while paused and says "Model calls are paused";
  its stored answer is preserved through pause and resume. The first summary shows a
  non-blocking notice naming all the carriers above, Claude Code/Anthropic and the configured
  destination, and the off switch. A new destination or wider content tier repeats the notice.
  Each part rechecks grant, destination and content; this source sends no tool output and
  cannot infer a tool-output grant. Turn off summaries, Delete summary, Discard everything and
  Cancel bar late publication: a reply that returns after one of them is not stored. Delete summary
  takes a second press, like Discard everything, and says what it removes before it does.
  `--no-observer-model` refuses every summary call at startup.
- Storage. A store of its own under `COMPASS_HOME` (by default `~/.compass`), keyed by harness and
  session and independent of any saved intent, so a session with no saved words can have one. Discard
  everything deletes the discarded session's summary, stopping one being written first, and only
  after a clear that landed over words that existed; a clear over nothing typed leaves it. If that
  delete fails the reply says so and the page names Delete summary as the way to finish. Each field
  is named and admitted. Strings are redacted on the way in and again on the way out, because any
  local process can rewrite the file. It has an aggregate byte bound and an eviction that can never
  push out a reader's saved words. Delete summary removes one session's summary, which the next
  open of that finished session makes again unless summaries are off or model calls are paused, and
  `--forget` deletes the store. Invariant 2 names its separate file and 64 MiB aggregate bound.
  `--no-annotations` does not govern this store: summaries need no saved intent. The model job
  must honor `--no-observer-model`; this store only reads, writes and deletes local state.

A violation is a security bug on the same terms as the bounds above, and also: a summary call made
after Turn off summaries or under `--no-observer-model`, a part sent after consent or the
destination changed, a job that passes its ceilings or charges the progress check cap, a stored string that
leaves the store unredacted, or an eviction that removes a reader's saved words.

What is accepted rather than solved: the code checks that a citation names a real entry and sets a
bullet's kind from it, but it cannot check that the cited entry is relevant to the sentence. A local
rewrite of the store faces the limit the 2026-10-05 delegated acceptance records for a reading's
`detail`: redaction and escaping apply, and nothing authenticates model output against a local
process that can rewrite the file.

### The Live monitor

Ruled 2026-10-23 by the owner
([DEC-26](../design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)).
With the switch on and the session on screen, or while a terminal holder keeps the lease, a Haiku
check of new turns runs about once a minute and produces the live drift level. It is a call the reader starts, under
[DEC-28](../design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts),
with a `monitor` notice shown before the first charged call. A terminal start checks whether its notice is due without recording it. After admission succeeds and the terminal receipt exists, it records the notice without a model call or charge. A refused start leaves the notice due. If recording fails, the receipt still tells the foreground to print it. The terminal disclosure says checks follow new work, at most about once a minute, and names `spacedock-compass --monitor --off --session claude:ID` from a shell with this session's full id (the published short id when no full id is available), `/compass:compass monitor off` in the session, and Pause all AI use. The notice follows the same destination and content-tier rules, including the reset on Pause.

- What is sent. The saved goal, and, redacted and clipped first, the person's own messages, the
  agent's replies, the commands of checks with their result, every other command as its masked line
  with its exit status (a command that cannot fail is left out), and the paths of files written, from
  this session's own record only. The recent window is sent again by each later check, and again each
  time the switch is turned off and on. Where Compass cannot name the destination, checks and paths are
  not sent, as for Check progress. No command output, file contents or other tool output is sent.
- How it runs. A supervised `claude --print` child on an explicit Haiku id, set with `--claude-monitor-model`
  (default `claude-haiku-5-5`; only an explicit Haiku id is accepted, and the reading model's Sonnet floor is
  unchanged), with no tools and no session persistence, in a private working directory. It is never resumed into or injected into the watched
  session. Nothing is written into the session.
- What holds it. A lease in memory, one per session, shared by tabs and terminal holders. Each
  beats about every 20 seconds. A visible tab or terminal holder that stops beating lapses after
  50 seconds. A hidden browser tab keeps consent but cannot drive checks. The browser asks at
  20 minutes and removes its holders if nobody answers within 10 minutes, or answers No. A
  terminal start is consent and has no question or consent deadline. Browser expiry or No leaves
  terminal holders running. The lease ends when its last holder leaves, the session ends or
  disappears, model calls are paused, the server stops, a cap is spent, or the shared settings
  check refuses two ticks with no check between them (`settings-refused`, which a start is refused for at once). A
  restart starts with
  no lease and makes no check until a caller starts one.
- Terminal holders. `--monitor` starts one detached holder per Claude Code session; `--monitor
  --off` stops only that holder and leaves the dashboard and browser holders running. The skill's
  `monitor on` starts only when the transcript's latest main-thread prompt is that typed command,
  once per accepted run. The typed guard and ordinary start refusals precede any goal save, notice record or lease. With no saved goal or outcome lines, a terminal start adopts the page's draft through the same annotation writer as Check progress, before its first tick. A concurrent goal or outcome save wins, and a concurrent discard stays discarded and refuses the start. Failed adoption releases the typed command and starts no lease. With no draft it starts but makes no check until a goal is saved; saved outcome lines still allow checks. Beats, stops and a repeat whose terminal holder is still present consume no command. The repeat reads only that session's lease metadata, without renewal, session collection, notice recording or a model call. A valid reply that says the lease is off, or only browser holders remain, lets the command stop the stale helper, wait for its exit, then attempt normal admission, including the typed-command guard inside a session. Browser holders survive this recovery. An unreadable reply, including a missing or malformed terminal-holder flag, a timeout, a busy dashboard or an unreachable one leaves the helper running. A helper that does not release its lifetime lock is never replaced. Successful starts and repeats print a separate-terminal stop command with the full session id; they print no separate-terminal start command. A full session id must match
  `resume_id`; a same-prefix different id is refused.
  `GET /api/live-monitor?harness=claude&sid=SHORT_ID` accepts the published short lease key,
  with a total `claude:ID` length of at most 512 characters. Its exact response is
  `{"state":{"on":false,"terminal":false,"notice_due":false,"disclosure":null,"last_end":null}}`
  when absent. `on` says any lease is active; `terminal` says an active terminal holder exists.
  An active lease supplies its disclosure, and `notice_due` is false without a terminal holder.
  `last_end` is null or the lifecycle `{reason, at}` record. This projection excludes `level`
  entirely, including the model's reason and citations; page state and POST responses retain
  their existing reading fields. The read may expire holders but never renews them.
  Session lookups, lease reads, start requests and check-ins have a 30-second whole-exchange
  limit and a 16 MiB reply cap, including waits at the connection cap. The foreground allows
  35 seconds for helper readiness, longer than its start request, and up to 18 seconds for
  cleanup of its own child after failed readiness. A timeout is named separately from an unreadable
  reply. An unreachable dashboard uses the shared diagnostic with ports and state folder, preserving
  state files. HTTP start refusals remain refusals even with an empty or HTML body; malformed successful replies are unreadable. A monitor command that starts a dashboard says so. Successful in-session starts print that announcement on stdout, which the skill consumes; failed starts report it on stderr.
  The holder exits on a recorded lease end, an absent or ended row, 30 seconds of continuously
  failed dashboard exchanges, or two hours with no new published activity. On POSIX, when the monitored row matches `CLAUDE_CODE_SESSION_ID`, it records the
  nearest ancestor executable named `claude`, its PID and start time, and exits when that process
  dies or its start time changes. On Windows, and when no such ancestor exists, only the other
  bounds apply. A restarted dashboard ends the holder with a status-file reason and never replays
  start. A hard-killed sidecar's holder lapses after 50 seconds. Its private `monitor/` directory in
  the Compass home stores identities, status and a start receipt bounded below 8 KiB. That receipt can contain the adopted goal, its source and time, the session page URL and the disclosure. It survives holder exit until a later start replaces it; no transcript is stored there. The dashboard alone writes
  footer line files; the sidecar's status is not yet merged into the footer.
- What caps it. At least 60 seconds between checks of a session. The per-session allowance counts
  30 charged attempts per browser accounting period, initially its consent window; Yes renews
  that allowance for a browser-only monitor. Once a terminal joins, the allowance uses fixed 30-minute buckets anchored at its first
  start. These are elapsed monitoring periods, not accumulated busy time. Only charged attempts
  reset at a boundary; the level and evidence stay. Browser Yes and holders joining or leaving
  do not replenish terminal buckets. Turning the monitor off and on, from the page or terminal,
  keeps the current period's charged count and last check start within the running server.
  Stop still cancels the check and clears its turns and level. The retained record holds only
  counts and times; restarting the server resets these per-session counts and spacing. The
  separate rolling 24-hour board cap is 240 charged
  attempts, apart from the progress check's limit. An unchanged transcript or no new admitted turns sends nothing
  and spends nothing. Failed or cancelled calls still consume a reserved attempt. A working
  loop eventually stops at the board cap. The [terminal monitor ruling](../design-reading-a-session.md#terminal-monitor-lifetime-and-accounting)
  records the lifetime and accounting rules.
- What is not known yet. The page labels its level `Live monitor · Haiku`, and its accuracy check has not
  been run: it ships labelled and is qualified later, so read its level as an account of the latest turns,
  not a measurement.
- What it never does. It never feeds or triggers unasked checks and never raises a notification.
  The estimate stays as the level when the check is paused, capped, failed or has not run.

### The abstention check

Check progress (Analyze drift) was also called `Ask for a reading` and `Check for drift`. It is enabled by
the captain's acceptance of the recorded case review on 2026-09-14, published as `reading_check: "accepted"`. The amended enablement rule is owned by
[DEC-17](../design-reading-a-session.md#amended-2026-09-14-the-captain-accepts-the-case-review).
The acceptance record under `docs/abstention/` carries only marks, hashes and decision metadata.

The Claude Code producer has its own gate, opened by the owner's acceptance on 2026-10-02 and
published as `accepted`, never `passed`: every scored Claude Code run failed, and
[claude-acceptance.json](../abstention/claude-acceptance.json) lists each one with its own
verdict, digests, counts and spend, which a test reads back from the result files. It carries no
session text. The results, their grants and the spend ledger are unchanged. The amended rule is
owned by
[DEC-21](../design-reading-a-session.md#amended-2026-10-02-claude-code-is-accepted).

The evaluator still asks whether the producer says `not verifiable from available evidence` on
every case a person marked, in advance, as one it should not judge. Two scripts run it, both
outside the gate and neither in CI, and the ruling of 2026-09-10 on what they may hold is restated
here so it is not rediscovered.

The cases stay local and uncommitted. `scripts/mark_abstention.py --build` writes
`abstention-cases.json`, and that file stays on this machine, under `~/.compass`: it names the
session ids the cases were drawn from, and for a Claude session it carries the opening user turn,
which is prompt text. Historical replay packets also carry the frozen session row and semantic
facts, a user message's fact with its whole words up to 1,000 characters as a reading reads them;
they have the same local-only boundary. It is never committed. Only the expectations and
the results are committed.
`abstention-marks.json` holds one sixteen-character hash of `(harness, sid)` per case and two tokens,
`judge` or `abstain`. Replay marks also hold a hash binding them to the frozen packet.
`abstention-results.json`, the scorer's local half, may
carry the producer's withheld reason and its cutoff sentence and also stays under `~/.compass`; the
committable summary the scorer writes to `docs/abstention/` carries case ids, marks, outcomes,
counts, coverage, the sha256 of the marks file as scored and a timestamp. Replay summaries also
hold a hash of the cases and rubric, so changing either invalidates the report. No session id, no
project, no title, no prompt text and no model prose reach the repository from either script, and
a test asserts that none of the local half's fields (the session id, the project, the title, the
opening ask, the cutoff sentence, the model's detail) appears anywhere in the summary.

The one exception is a set of synthetic cases written for this repository and run against a fake
model, in `scripts/premarked_cases.py` and its test. They hold invented repositories, commands and
commits and no session text, so they are committed; recorded cases stay local as above.

The qualification tools screen individual fields before joining, quoting or clipping them.
They screen bounded display text again after clipping. This covers case labels, evidence
sources and confidence, ledger identifiers and summaries, excerpts, tails, saved goal metadata,
historical yardsticks and authored rubric facts. Packet preparation refuses metadata keys or
authored provenance identities that screening would change.

For a recorded case with a production request, the tools build separate requests from the
original saved revision and the screened inputs using the same historical source cut. This
applies to Codex, native Claude Code and reviewed Claude Code exports. A digest difference
after normalizing the request nonce refuses the freeze, including when evidence alone changed.
An outcome that screening empties refuses the case even if another outcome survives. An optional
goal made up of non-whitespace invisible characters, such as a soft hyphen or word joiner, retains
its spelling when the production field accepts it.

A fully withheld marking screen is skipped. An imported or resumed answer key cannot supply
judgments for that screen, and the scorer rejects such marks before a call. The study inherits
the dashboard's masking limits. In free text, an escaped space after
`Authorization:Basic` can leave a padded Basic value visible. Review the exact screens and
outputs before sharing them.

A scoring run names its producer with a required `--producer`. No Codex spend is authorized for
this qualification; `--producer codex` scores only the separate Codex qualification, under its own
grant and batch approvals. A Claude Code run spends the operator's Anthropic capacity through `reading.ClaudeReadingModel`, the
same subprocess and flags as `POST /api/reading` above, pinned to the CLI the run verified. It
spends once per case whose ledger holds anything citable and sends exactly what that route sends
for the same session: a format 5 case's own goal and outcome lines in place of the reader's typed
words, and the bounded, redacted menu of ledger entries. A Claude Code case also carries its checks,
frozen from the transcript as it stood at the capture, with their redacted output tails, as a press
with a tool-output grant would. The owner authorized that sending for this qualification only,
2026-09-24, and bounded it at twenty calls, one of them the browser walk. The owner later
raised the ceiling to 23 scorer calls and 26 Claude CLI invocations overall, and on
2026-10-01 directed the qualification to run to completion within it. When the second
continuation failed and had spent the last of those calls, the owner authorized one more five-case
run past that ceiling the same day: 28 scorer calls and 31 Claude CLI invocations overall.

The scorer refuses to start unless the call reaches Anthropic (`reading_route.destination` names
`Anthropic`) through the native installer's CLI, whose version file and `--version` line agree, and
unless every case is marked with closed tokens. On macOS the CLI must also satisfy a pinned code
requirement, checked with `codesign --verify --strict` before the file is first run: signed
through Apple's Developer ID chain, identifier `com.anthropic.claude-code`, team `Q6L2SF6YDW`
(Anthropic PBC, measured on 2.1.283). An unsigned stub saved in the install layout is refused, and
so is a machine where `codesign` cannot run. No other platform checks a signature. Linux
has none to check, and whether the Windows CLI carries an Authenticode signature was never measured.
There the committed result records the binary's sha256 as `unchecked sha256:<hex>`, which names
the file that ran and not who built it. The scorer copies bytes from one held regular-file handle
into an owner-only (0700) private directory, checks the handle's identity before and after the
copy, and makes the executable read-only to its owner (0500). It refuses a source larger than
512 MiB before allocating the destination and stops if the source grows past that limit during the
copy. Signature verification and
`--version` run against that copy, and every scoring/probe call uses it. Rewriting or replacing
the installation after the copy cannot select the executable for those calls. The context removes
the copy when scoring or probing ends, including refusal paths and interrupted verification.

The committed summary names the producer, model, argv digest, destination, installation path
with the home directory written `~`, version, signature phrase and copied-byte digest
(`binary_sha256`). A resume carries records only when a versioned ledger run digest binds them
to the full current producer binding, including the copied-byte digest. Editing the local summary
cannot supply that match, and legacy records-only run digests refuse resume. A resumed case whose
source no longer passes provenance checks replaces its former result with a withheld record without
another model call. The private file's
device, inode, size, mtime, ctime and sha256 are confirmed
unchanged before and after `--version`, and compared before every call
(`score_abstention.PinnedClaude`). Each identity read samples metadata before and after hashing.
A changed copy refuses that call and every later one. A process running as the reader can still
rewrite or replace files inside its own private directory between a check and spawn; this does
not defend against the account itself. On macOS the authentic CLI's held-handle copy was measured
on 2026-09-29: equal sha256, valid pinned code signature, and successful `--version` and `--help`
under an OS no-egress sandbox, with zero model calls. The same version's authentic Linux ARM64
ELF was measured the same day: its signed release manifest and pinned Anthropic signing-key
fingerprint vouched for the source hash, the held-handle copy had equal sha256, and both commands
succeeded as a nonroot user in a container with no network, no capabilities, and an isolated
HOME/config/cwd. Both platforms returned 22 stdout bytes for `--version`, 22,114 for `--help`,
and no stderr. Linux x64 and Windows copied-CLI behavior remain unmeasured. On Windows Python
3.11.0 through 3.11.9, a shared temporary directory may not honor the requested owner-only ACL; this
platform has not been qualified for real scoring. Synthetic helpers
establish copy/cleanup mechanics, and do not replace those native measurements. The previous
installation-path pin was chosen while copied-CLI behavior was unmeasured; the macOS and Linux
ARM64 prerequisites are now satisfied, and the same-owner limit remains explicit.

Local preparation owns its cwd, output file and descriptor before yielding. An interruption before
charge removes them and is re-raised. Every call is charged after successful local preparation and
before it runs to one JSON ledger at a fixed path under `~/.compass`, under an exclusive lock,
with the digests of the marks and the cases it was made under. It never follows `COMPASS_HOME` or `HOME`: the home is the account's
own, and scoring refuses while `HOME` names another. Without an observable account home,
canonical roots stay unavailable and scoring refuses before runtime configuration, packet reads
or executable verification. The committed result records a hash chain
over the ledger's charges and their digests, and scoring refuses while the ledger does not begin
with it, reading the committed result at its fixed path whatever `--out` says. The scorer also
re-checks each case's provenance against this machine's transcripts, history and ends, and spends
nothing on a case that claims recorded and is not vouched for. One lifecycle may be vouched by the
transcript rather than the history store: a Claude Code turn stop older than the store's oldest
observation, which the transcript's own top-level `stop_hook_summary` for that session marks at
that moment. A stop the store still reaches is never vouched that way, and a stop or end that had
not settled before the capture is refused at score time as it is at freeze. Whoever can edit the
transcript or trim the history store's oldest observations can already forge either record, which
is the local-process exposure this document accepts throughout. For a Claude Code case that includes
its contents, rebuilt from the transcript as it stood at the case's `captured_at`. The
checks and their output tails must be exactly the transcript's. The user messages must be the
newest ones up to the capture, in order, with none missing between them, none repeated, and at
least as many as the board's bounded tail reads of the transcript as it stood at the capture, whose
length the case records (`transcript_bytes`), and no case may name less than that length
(`transcript-bytes-differ`). A case the freeze cut at its capture (`transcript_cut`) must name it
exactly; its user messages come from the transcript as it then stood, never from the board. An
older message may be absent, because the board read a bounded tail. A fresh `--score` never
replaces a written result that charged calls; only `--resume` rewrites one. A transcript now shorter than that length, or a case that
records none, is demoted (`transcript-truncated`). A capture with a user or assistant message
between the recorded stop and itself is refused at freeze and demoted at score time
(`activity-after-stop`); administrative records such as turn duration do not resume work.
If the bounded parent check scan cannot reach the capture cutoff, freezing refuses and the
score-time contents check demotes the case (`check-cutoff-unreachable`). A case frozen under other
parser code is named as such (`frozen-on-another-parser`) rather
than read as tampered. The stamp hashes a versioned AST representation of the derivation files:
the shared byte reader, check producer and reading producer. Comments and formatting do not move
it, while literals, expressions and control flow do. Existing
byte-stamped packets remain incompatible; neither cases nor marks are rewritten to fit the new
stamp. A mismatch still refuses the whole scoring run before consulting or charging its ledger,
and the contents check still requires the facts derived at capture to match. On Windows the home falls back to `USERPROFILE`, so the
`HOME` protection is POSIX only. The ledger stops at 28 calls across every
run and producer, refuses every call when it cannot be read, refuses calls under other digests, and
freezes each packet's marks once it holds one. A failed run may be followed by a fresh packet only
through a reviewed, fixed-path continuation grant: its marking phase binds the old result's exact
ledger prefix and a new case digest, and its sealed phase binds the new marks and cases-and-rubric
digests before scoring. Each later grant may follow a continuation that also failed, bound to that
result the same way, and only while every earlier grant is sealed with a `next` key equal to the
following grant's `previous`. A grant without its predecessor, numbered past the chain's fixed
bound of eleven, or under a name the pattern never writes, is refused. Every earlier packet's charges must carry its own key, in ledger order,
and the whole chain is checked under the charge lock against the same 28-call cap. The failed result cannot be overwritten, and a grant is not permission
to send real session evidence or increase spend; both need separate owner authorization. The
ledger holds case ids, times, statuses and digests only. The
scorer does not pass through the reader's rolling budget, so that ledger is the bound.
`--probe-argv` writes and charges nothing, and it cannot reach a real model through anything the
operator configured. It starts its own stub on `127.0.0.1` and runs the verified CLI twice, once
signed in with a placeholder API key and once with a placeholder OAuth token and a placeholder
account (a random `@example.invalid` email and a random UUID) in a config directory of its own, so
the operator's account is never read. Removed from its environment: every `ANTHROPIC_*`,
`CLAUDE_CODE_USE_*` and `CLAUDE_CODE_*OAUTH*` variable, `CLAUDE_CONFIG_DIR`, `http_proxy`,
`https_proxy`, `all_proxy` and `no_proxy` in either case, and the CLI's own
`CLAUDE_CODE_HTTP_PROXY`, `CLAUDE_CODE_HTTPS_PROXY` and `CLAUDE_CODE_PROXY_URL`. It refuses to run
when `reading_route.destination` would name anything but the stub, and counts the call good only
when the reply carries a nonce only the stub knew (recorded probe: refused, not charged). It reports
only yes or no facts about each request, never its text: whether the home path, the user name or
the state directory appear anywhere, and in the OAuth pass whether the placeholder email appears
in the disclosed block and whether the email or UUID appear anywhere else. Any of those found
fails it. It cannot see traffic that went elsewhere; only an OS sandbox can. The failed Claude Code
result is `docs/abstention/claude-results.json`; an authorized continuation has its own file, as
[the abstention documentation](../abstention/README.md#the-spend-ledger) specifies. Neither opens
the gate by being written. A case the producer refuses before the model, an empty ledger or a
session the board no longer lists, spends nothing. The yardstick is handed to the producer as an
argument; the run writes nothing to `compass-annotations.json` and increments no reading count.
Historical replay reads the frozen row, facts and clock instead of the live board. Reviewer
excerpts and later context are not model inputs. Its file format and checks are owned by the
[abstention documentation](../abstention/README.md#historical-replay-case-format-4).

Synthesised cases are admissible in the rubric expectation file, cross-verified by a different
agent than generated them, and their text is agent-written rather than recorded. It goes through
`records.safe_text` before the producer sees it: redaction before the clip, in that order, the same
as anything derived from a transcript. The rubric file also stays under `~/.compass`; the summary
records for each of its cases the kind, the origin, whether it was admitted and why not, and the
two scored columns, never the case body. Each of those is a closed token or empty: the file is
hand-written, so an entry naming anything else -- a kind, an origin or a harness outside the sets,
or a key that is not a case id -- is refused rather than copied into the summary.

The drift levels check is a second check under the same rules, and `docs/drift-levels/`
is its committed half. `scripts/levels_cases.py --build` freezes cases from recorded Claude Code
transcripts into `~/.compass/drift-levels/cases.json`. Each case holds the session id, the
transcript path, the working directory, the check lines and written paths layer 1 publishes, and the
intent the owner set for the case. The build refuses a `COMPASS_HOME` inside the repository. The
owner's marks stay beside the cases, and only their sha256 is committed, in `marks-digest.json`,
before any reading is attached or any result is written. Readings attached afterwards, which carry
model detail, stay in `~/.compass/drift-levels/readings.json`. `results.json` carries case ids, closed kind and reason
tokens, marks, levels, outcomes, the digests and a timestamp. It carries no session id, path,
command, intent text, fact id or model prose, and a test asserts that none of the local fields
appears in it. Scoring calls no model and writes to neither the annotation store nor the reading
route. `levels_cases.py --read` is the one mode that calls a model, and it runs only when the owner
says to. It sends one case's frozen facts and intent to Codex, the way a press sends a Claude Code
session's record, but with no check output and no user messages, since the cases froze neither.
A press sends the messages you typed; this sends none. It charges the reading home's reading ledger
and never writes the annotation store. What comes back stays in
`~/.compass/drift-levels/replayed-readings.json`. Its record, `replay.json`, holds case ids, closed
tokens, times, and the ledger job id built from a case id and a time. The [drift levels documentation](../drift-levels/README.md) owns its format.

The drift replay check was a third check under the same rules, and `docs/drift-replay/` is its
committed half. The owner retired the study on 2026-11-01 and the tooling that ran it, including
the replay script and the redaction tool behind its fixtures, was removed; nothing in the
repository sends a case to a model for it any more. What stays true of what remains: the committed
records hold only count and digest summaries: the digests hold digests and counts, and the results
hold closed tokens, counts, and case and claim ids salted with a local secret, so a committed id cannot
be recomputed from a session id and a time. The cases, the owner's blind marks, the outputs, the
claim items and marks and the salt stayed under `~/.compass/drift-replay/` on the machines that
made them, and are not read by anything shipped. Its spend ledger, `~/.cargento/drift-replay/spend.json`,
is a fixed path in the operator's own home whatever `COMPASS_HOME` says, and the campaign
accounting that the qualification scorer still uses reads it as part of the [shared allowance](../abstention/qualification-authorizations.md#shared-closure-allowance-2026-10-05).
The sends it made were authorized by the owner on 2026-10-03, bounded at 240 calls, raised to 440
on 2026-10-04, and then to 870 on 2026-10-04 for the progress check follow-up; that history is kept
in the [drift replay documentation](../drift-replay/README.md), which owns the records' format.

<a id="unasked-readings"></a>

## Unasked checks

`--unasked-readings` is off by default, and it is the only feature here that sends your words and
your session's record to a model with nobody watching. Everything else that reads a session with a
model happens because somebody pressed a control and saw a disclosure first. This one happens
because the operator passed a flag, so the flag's own help text is where that disclosure lives.

What it sends is less than `POST /api/reading` sends, on the same path: the goal you typed, and the
observed record the reading is allowed to read, through a supervised Claude Code or Codex CLI on
your machine under your capacity. Claude Code reads Claude Code sessions; Codex reads Codex
sessions. On other harnesses the lane prefers Claude Code, where a pressed reading prefers Codex.
If the preferred provider is unavailable or unqualified on this machine, the other serves. A
failed launch never tries a second provider. That record carries your messages in the session whole, up to 1,000
characters each where the prompt has room, as a pressed reading's does. It never sends what the
agent said: a pressed reading of a Claude Code session carries the agent's own messages since
2026-10-03 (Observer model calls), and the lane leaves them out, entry and words alike. Your expected outcome lines are never sent by it, and a session with lines
and no goal is not read by it at all (item 12 of
[DEC-24](../design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)).
The lane uses `reading_policy.GuardedModel`, the same guarded model seam as a requested reading.
It sends no outcome lines or agent messages, and no tool output but one kind: on Claude Code, reading a
Claude Code session where Compass can name the destination, a check or command that failed goes with its masked
line, its exit status and the last 180 characters of its output, as for a pressed reading, except from a shell call that ran more than one thing, which sends the line and exit status alone. A check that passed,
a run with no result, a CI pass and a command that cannot fail never go, and neither does anything on the Codex
route, whose stored Allow covers words. The reading's cutoff says only failures were sent. Claude Code runs under
the owner's 2026-10-02 acceptance and needs no separate grant. Codex sends only with a stored Allow for the
current destination, checked again at the seam. With no grant, after Pause all AI use, under the
model off switch, or after a destination change, nothing is sent and the skip is logged. The
session's Is it on track? card shows the grant and a toggle to allow or revoke it, with the words and
destination disclosed beside it. Needs you points to that toggle when a session with a typed goal
is waiting for permission. The grant covers every session routed to Codex at that destination;
Check progress and Resume AI use cannot grant it. A revoke cancels this daemon's in-flight Codex check and
refuses subsequent sends; Pause does the same for either provider. A call already sent cannot be
unsent. A cancelled call that spent capacity keeps a withdrawn check row for the caps without
publishing a finding or claiming a completed check. The lane does not charge the progress check budget;
its own caps below bound it.

Start with `--unasked-readings` to enable the lane. Without that flag neither the toggle nor the
Needs you cue appears. The flag remains off by default; the delivery and qualification preconditions
for changing that default are unchanged.

It is bounded three ways, and the bounds are the posture rather than a preference. One reading runs
at a time for the whole board, so a board where forty annotated sessions cross a state boundary
together starts one subprocess and not forty. A fifteen-minute per-session floor holds a second reading of the same
session off, because a session can cross a boundary repeatedly inside a minute. And two counts of CHECKS RUN, per session and rolling
per day (three per session, twelve per rolling day), stop the lane entirely once spent. Counting only what was raised was tried and is wrong: a
board whose sessions are all healthy raises nothing, so nothing advances the count and the lane runs
forever. Measured on that version, five sessions ran 480 subprocesses in a simulated day against a
daily cap of 12. A spent count is stated on the board
rather than passed over in silence: the reader is by construction not present, so a limit being
spent and a session found to be on track must never render alike.

`~/.compass/compass-departures.json` holds every check the lane ran, opened `0600` with the mode
in the `open` call and written through a temp file and `os.replace`. Every check and not only the
ones that found something: a check that found nothing still spent a subprocess, and a store of
findings alone bounds nothing, which is what the caps count. It is also the only way the board can
say whether a particular session was looked at, as against whether the feature was switched on.

A record holds a harness key, a session id, the server's clock, and the annotation revision and
evidence window it read against. A check that raised something also holds the constraint and clause
that departed, the model's own sentence about it, and the evidence ids it cited. That sentence is
prose a model wrote about your session, which is the same class of content the annotation store
already holds and is bounded the same way. On a Claude Code session it may quote a line of a failed
check's output; it is scrubbed as a pressed reading's explanation is, of credential shapes and of the
call's masked values, and the same text reaches the local notification. Nothing sends it anywhere.
With the switch off the file is never created.

The switch governs writing, not reading. A file that already exists is read on every collection and
on every `GET /api/annotations` whether or not `--unasked-readings` was passed, and every raise it
holds is published on the row it belongs to, so turning the feature off stops new checks and
retracts no record. The board says as much rather than leaving the reader to infer it from a panel
that has gone quiet.

Discarding what you asked of a session withdraws its raises too. The constraint, the clause, the
model's sentence, the evidence ids and the producer's account of what it read are blanked in place
and the row is marked withdrawn, so nothing quoting the words you took back survives on disk or on
`GET /api/annotations`. The row itself stays, holding only that a check ran and when, because the
row is what the two caps above count and deleting it would refund the subprocess it spent.

Discarding here means the `clear` field of a `POST /api/annotate` body, which deletes every
revision and, after a clear that took at least one revision, the session's stored summary. The
store counts what it took under its own lock (the reply's `removed` field, null on any other arm), so a
save from another tab that the page had not yet seen is taken too and never leaves the summary
standing. The reply's `summary` field says `deleted`, `absent`, `stopped` (nothing stored and a running job stopped), a
refusal token (`unwritable`, `unavailable`), or `untouched`, and the page's sentence claims only that
outcome. When a revision is stored, **Discard everything** appears below the goal and outcome
fields in the **Goal** card's editor. The first press arms it and **Confirm discard** performs
it. The board's own `clear` control beside the goal, and `remove` beside an outcome line,
are a different act: each empties one box or drops one line, and the save that follows appends a
revision without those words. The words you typed
are still in the earlier revisions and a raise quoting them is still quoting them, so nothing is
withdrawn. Naming both is the point, because the shorter name is the one printed on the button, and
the board now says so where the reader meets the two controls rather than only here.
