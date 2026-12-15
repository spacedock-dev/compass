# Security policy

**What can leave this machine, and how to stop it.** Compass reads your agents' session records
locally and serves one dashboard on `127.0.0.1`. Two things run by default: a quota reading (your
login token to your own vendor, no session content) and a once-a-day release lookup (a
User-Agent naming the Compass version, your OS and architecture). The rest starts from something you do, and each has an off switch: model calls through
the Claude Code or Codex CLI already on your machine (Pause all AI use, `--no-observer-model`),
CI check reads through your own `gh` or `glab` (`--no-ci-read`), Work map tracker reads through the
tracker's own CLI (`--no-plan-trackers`) and counts-only reach nudges to an endpoint you set
(`--no-reach`). [What each model call sends](compass/skills/compass/reference/intent-and-drift.md#what-each-model-call-sends)
puts the content, destination, limit and off switch of each call in one table, and
[how Compass works](docs/how-it-works.md#what-can-leave-your-machine) walks through the rest. The
sections below are the policy and take precedence over this summary.

**Found a vulnerability?** Please do not open a public issue. [Report it privately](#reporting-a-vulnerability).

**Contents**

Sections about one feature each live on their own pages under `docs/security/`, and their entries
below go straight there. Each left its heading in this file with a link to its page, so an older
link still finds it. The pages are [integrations](docs/security/integrations.md),
[local state and published text](docs/security/local-state.md),
[model calls](docs/security/model-calls.md),
[quota reads and update checks](docs/security/outbound-lookups.md),
[reaching a session and the operator](docs/security/reaching-sessions.md),
[readings, progress checks and corrections](docs/security/readings.md),
[repository CI and releases](docs/security/repository-ci.md),
[repository reads](docs/security/repository-reads.md) and
[Work map reads](docs/security/work-map.md).

- [Scope](#scope)
- [Launcher parent declarations and group labels](docs/security/integrations.md#launcher-parent-declarations-and-group-labels)
- [Find goal](docs/security/model-calls.md#find-goal)
- [Daily update checks](docs/security/outbound-lookups.md#daily-update-checks)
- [What launches and what sends](#what-launches-and-what-sends)
- [Project reads (Spacedock stage strips)](docs/security/integrations.md#project-reads-spacedock-stage-strips)
- [Saved workflow stage conditions](docs/security/integrations.md#saved-workflow-stage-conditions)
- [Repository git reads (the end-of-session probe)](docs/security/repository-reads.md#repository-git-reads-the-end-of-session-probe)
- [Reaching a session's terminal (the focus command)](docs/security/reaching-sessions.md#reaching-a-sessions-terminal-the-focus-command)
- [Usage quota reads (the quota fetcher)](docs/security/outbound-lookups.md#usage-quota-reads-the-quota-fetcher)
- [Light harness usage (asking a harness a bounded question)](docs/security/model-calls.md#light-harness-usage-asking-a-harness-a-bounded-question)
- [Antigravity directions (a directions-only transcript read)](docs/security/integrations.md#antigravity-directions-a-directions-only-transcript-read)
- [Off-machine nudges (reaching the operator away from the desk)](docs/security/reaching-sessions.md#off-machine-nudges-reaching-the-operator-away-from-the-desk)
- [Process lifecycle: written paths, and `/api/shutdown`](docs/security/local-state.md#process-lifecycle-written-paths-and-apishutdown)
- [Unasked checks](docs/security/readings.md#unasked-checks)
- [Session ends](docs/security/local-state.md#session-ends)
- [Delivery records](docs/security/local-state.md#delivery-records)
- [Dismissals](docs/security/local-state.md#dismissals)
- [Local history (the session history store)](docs/security/local-state.md#local-history-the-session-history-store)
- [Irreversible actions (hook-side destructive-shape matching)](docs/security/local-state.md#irreversible-actions-hook-side-destructive-shape-matching)
- [The ask lane (`ask_operator`)](docs/security/reaching-sessions.md#the-ask-lane-ask_operator)
- [Hand-off requests (one verb into a session)](docs/security/reaching-sessions.md#hand-off-requests-one-verb-into-a-session)
- [Operator-cockpit prototype](docs/security/integrations.md#operator-cockpit-prototype)
- [The Compass plugin for Paseo](docs/security/integrations.md#the-compass-plugin-for-paseo)
- [Published text (credential redaction)](docs/security/local-state.md#published-text-credential-redaction)
- [Known and accepted](#known-and-accepted)
- [Dependency checks](docs/security/repository-ci.md#dependency-checks)
- [Release workflow (the deploy key)](docs/security/repository-ci.md#release-workflow-the-deploy-key)
- [Merge queue re-queue (the queue token)](docs/security/repository-ci.md#merge-queue-re-queue-the-queue-token)
- [Reporting a vulnerability](#reporting-a-vulnerability)
- [Supported versions](#supported-versions)

## Scope

Compass ships three kinds of component that touch the network. The dashboard server
(`compass/skills/compass/server.py`, whose code is the `compass_runtime` package beside it)
reads local coding-agent session stores (transcripts, task
files, SQLite databases) and serves them over HTTP. When the usage feature is on, the server also
makes the quota poll described in Usage quota reads (the quota fetcher); it carries no session
data. The model lane is the one path that can send session content off this machine. A call a
reader's action starts (a focused refresh for a goal line, a press for a reading, or the open of a
finished session or a press for a session summary) runs without a prior question and shows a
one-time, non-blocking notice naming what is sent and where, with its off switch beside it. Pause
all AI use stops every model call, so no session text is sent after the pause lands
([the list](compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)). Turn off summaries stops session summaries alone. Turning on the Live
monitor starts a Haiku check about once a minute while the session is viewed or a terminal holder
keeps the lease, and shows its own notice. Unasked checks stay off by default, and
`--no-observer-model` refuses every model call.
[Observer model calls](docs/security/model-calls.md#observer-model-calls) states its bounds;
[Light harness usage](docs/security/model-calls.md#light-harness-usage-asking-a-harness-a-bounded-question) states the notice rule.
The dashboard embeds three subsets of one variable Inter face. Loading the page makes no request
to a font provider. Four small forwarders ship beside it,
each wired into a harness's own configuration by the user or by the plugin: `notify_hook.py` POSTs
a Claude `Notification` payload to the dashboard, `event_hook.py` posts command-hook lifecycle
events for Claude and Codex, `agy_hook.py` posts Antigravity's hook events, and
`statusline_hook.py` posts Antigravity's status-line state. All four share one transport, so the
loopback check, the proxy suppression and the redirect refusal have a single implementation.
They accept only literal IPv4 `127.0.0.1` with a port from 1 through 65535. An omitted
port defaults to 80; an explicit port zero is refused. One monotonic two-second budget covers connect,
send, response headers and bounded body reads, so a peer making slow progress cannot extend a
hook's wait. Transport failures still produce no hook output and exit zero.
The terminal client (`terminal_client.py`, what a short command such as `--version` and the later
terminal operations use) is not one of the four and shares no code with them: it connects with
`http.client` to the literal `127.0.0.1` on an integer port, so it consults no proxy variable and
follows no redirect by construction, and it finds the dashboard from state file names and
`/api/health`, never by opening a state file that holds the event-ingress tokens. `--forward-usage`
is the one terminal operation built to run from a status line and post: it sends the two quota
windows described in [Usage quota reads](docs/security/outbound-lookups.md#usage-quota-reads-the-quota-fetcher) and nothing else
from the status line's JSON. `--sessions` prints
text sessions published, such as a title, a goal or a question. Collectors leave control characters
in that text on purpose, so the terminal strips escape sequences, bidirectional controls and every
other control character from each value before printing it. The same stripping covers what
`--diagnose`, `--drift`, `--summary`, `--status`, `--stop` and `--forget` print (a path, a store error, a
server's reply or version, the daemon log tail), and it removes a whole OSC, DCS, SOS, PM or APC
sequence, payload included, in its 7-bit or 8-bit form. Foreground diagnostics and daemon log
messages are cleaned before being written, including frontend asset and admission failures. Report line
breaks, tabs and indentation stay. Paths, exception text and external keys in diagnostics are
cleaned as single-line values before interpolation, including history-write failures, so a value
cannot insert a report line or tab. Invisible format characters that hide words are removed;
joined emoji and complete subdivision-flag sequences stay, as defined by the
[terminal output policy](docs/design-runtime-architecture.md#terminal-output). When you invoke the `compass` skill
with an action word, the agent runs that operation and its output enters that session's context, so
it goes to the session's model provider. That output is text from every session on the board, in any harness or project
([the row below](#what-can-reach-into-a-session) lists each field).

Two JavaScript adapters run inside their hosts: `opencode_plugin.js` observes parent permission
callbacks and `pi_extension.js` observes extension UI prompts. They read at most 65,536 bytes from
this port's ordinary state file, reject non-regular files, and send allowlisted envelopes with the
current harness capability only to IPv4 loopback. They do not follow redirects, use proxy settings,
log native contents, or answer prompts. Each has a bounded serial queue and an HTTP deadline
(OpenCode 250 ms; Pi 500 ms), and returns from the callback without waiting for delivery.
The [OpenCode](docs/how-to/09-opencode-waits.md) and
[Pi](docs/how-to/08-pi-prompts.md) procedures state their coverage and loss boundaries. Their transport is JavaScript inside the host, not the Python forwarders' helper.

One of them could do harm if it were registered in the wrong place. Antigravity's `PreToolUse` hook
may return a `decision` that allows, denies or re-prompts a tool call, and there is no harmless
output at that position: an empty object there reads as a DENY, so a reporting hook would block the
user's work rather than pass it through. The safety property is that `agy_hook.py` is never
registered at `PreToolUse`. Where it is registered, after a tool call and after an invocation, it
prints exactly `{}` and nothing else on every path including every failure path, and a test asserts
that for malformed, empty and valid input alike. Irreversible actions below carries the same rule
for the hook that matches destructive shapes.

Every one of those scripts is started through `launch.py`. The hook commands start a bare
`python3`: the harness resolves it on its own PATH, with the hook working directory in the
watched repository, before any Compass code runs. Compass cannot guard that initial lookup;
a relative or current-directory PATH entry may select a repository program. The launcher's
filtered lookup below applies to `uv`, after Python has already started. On a `python3` older than the floor it
may run `uv python find '>=3.12' --no-python-downloads --no-project --no-config --system` (two-second limit, no network,
no download, no project or config files read and no `.venv` executed) and then start the script with the interpreter `uv` reports,
passing the hook payload through unchanged, and a SIGTERM or SIGHUP sent to the launcher is passed on to that script (not on Windows). It adds no other traffic and reads the payload only to
decide whether to print its one-line notice. A hook's working directory is inside the watched
repository, so `uv` is looked up only on PATH elements no working directory can reinterpret (a
relative, empty or `.` element is skipped, and on Windows so is a driveless root), `uv` itself is
given only those elements to search, and the interpreter it reports must be a full path. On
Windows the launcher walks those elements itself with PATHEXT, because `shutil.which` there looks
in the current folder first, so a `uv.exe` planted in the repository neither runs nor hides the
real one. Antigravity's hook still prints `{}` through it
on every path. A hook whose script cannot be opened while `launch.py` still can, as when a plugin
is partly removed or partly upgraded while a session runs, exits 0 having printed only `{}`
(Antigravity's hook), an empty line (its status line) or nothing, at any Python version, because
Claude Code, Codex, Gemini CLI and Droid read a hook's exit 2 as a decision to block the prompt or
tool call. If the plugin directory is gone entirely, `python3` cannot open `launch.py` and exits 2
before any Compass code runs. Below the floor the launcher holds at
most 1 MiB and one byte of a hook's payload, and a payload longer than any hook reads is not
forwarded: the hook exits 0 the same way.

The third kind is one stdio MCP server, `mcp_server.py`, described under The ask lane below. It is
not a forwarder and shares none of the four's transport: a harness spawns it, it speaks JSON-RPC on
stdin and stdout, and it reaches the dashboard on loopback under the same three guards.

The posture rests on two invariants:

1. Localhost unless the operator says otherwise. The server binds `127.0.0.1`, and every forwarder,
   the MCP server and the terminal client refuse to reach anywhere but loopback, ignore proxy environment variables, and
   do not follow redirects. `--host` is the one way that first clause moves, it is an explicit
   argument nothing sets for you, and what it costs is under Known and accepted.
   Six kinds of outbound request are implemented, and they are named apart rather than counted
   together because they are not the same
   exposure. The quota poll carries a vendor token out and quota numbers back, and no session
   content whatever. The pull request and merge request CI read
   starts your own `gh` when you press Check progress and sends GitHub a repository and a pull request number
   or a pushed branch name. For GitLab, `glab` sends the project and merge request number to the host you
   signed in to. These reads carry no session text.
   A harness invocation, described in Light harness usage below, can carry
   session-derived text: it is the one pathway by which the operator's own words may leave this
   machine. A nudge to an endpoint the operator supplies, described in Off-machine nudges below,
   carries two counts and nothing that names a session. The observer model and reader-requested
   readings implement the harness invocation pathway behind their own enablement and consent. Nudges stay off
   until an endpoint is configured. `--no-usage` stops the quota poll, `--no-harness-usage` refuses
   model calls, `--no-ci-read` stops the pull request read and `--no-reach` disables nudges,
   each for its own path and no other. The fifth kind is the daily release lookup to
   spacedock.md, described in [Daily update checks](docs/security/outbound-lookups.md#daily-update-checks). It is on by default;
   `--no-update-check` or turning off Look for new versions once a day in Settings stops it.
   The sixth is the Plan read through the installed tracker CLI for a source you declare.
   It uses the CLI's stored login and carries no session text. `--no-plan-trackers` stops
   these reads. [Outbound requests and program launches](#outbound-requests-and-program-launches)
   lists the tracker reads and their data and retention.
   [What launches and what sends](#what-launches-and-what-sends) tables every switch against the
   test that fails when it leaks.
   Nothing else Compass does reaches the network. One further pathway is written down and reaches
   no network on Compass's own account: the hand-off request in Hand-off requests below writes one
   line to a socket on this machine, and what travels afterwards travels on the receiving session's
   own connection, which is why it is named here rather than counted above.
2. Read-only against harness stores. They are opened read-only and never written. The mutating
   endpoints change Compass's own state. These mutate only in memory: `POST /api/notify` updates needs-input state, and
   `POST /api/usage` stores a quota figure a harness published to its own status-line command, and
   `POST /api/usage/claude` keeps the two quota windows Claude Code's status line forwards through
   `--forward-usage`. That second route answers only a loopback peer.
   `POST /api/events/<harness>` updates lifecycle state behind the capability described under
   Known and accepted. It also persists session ends and
   [launcher parent claims](docs/security/integrations.md#launcher-parent-declarations-and-group-labels) in Compass's own stores.
   `POST /api/ask`, `POST /api/answer` and `POST /api/ask/withdraw` mutate only in memory,
   which register a question a session asked, record the option the reader chose, and drop a question
   whose asker has stopped waiting for it, all three described under The ask lane. So does
   `POST /api/lane`, which records that a dashboard tab has a working notification lane in it: one
   timestamp for the whole board, never written to disk, and a body that names a session is refused
   rather than stripped. Delivery records below is where that refusal is stated. The long
   poll that delivers an answer, `GET /api/ask/<id>`, drops that question from memory once it has,
   which is the delivery completing rather than a change a caller asked for. Other endpoints write to disk.
   `POST /api/dismiss` writes the sessions you marked handled,
   `POST /api/annotate` writes a local group label, the goal you typed or explicitly adopted and the expected outcome lines you typed against a session, including a line you added from a later direction you gave and the settlement of those directions, and
   `POST /api/reading` writes a model's reading of that session back into the same annotation
   entry. A press that produces nothing still writes, because the reason and the spend count are
   recorded too. These three routes write Compass's own state under `~/.compass` and never a harness
   store, so the read-only rule above stands unchanged. What the first holds and how to clear it is
   in Dismissals; the other two share one file,
   `compass-annotations.json`, bounded by a session count and a revision count rather than by age,
   and by a 16 MiB read limit that every write trims to, dropping the least recently written
   entries and never the one being written. A Codex latest-prompt revision keeps the native
   message's time, fact identity and record digest beside the saved goal excerpt. The identity
   and digest stay in the private annotation revision. A store file that exists and cannot be read
   whole is never written over: every save answers `untrusted` until it can be, because a write would keep
   only what this build could read, and the board says the file could not be read rather than
   showing every session as one nobody typed against. A session whose own entry this build cannot
   read is kept as it was, and a save, adoption or discard of it answers `unreadable`. Every write
   holds an OS lock on the selected annotation filename plus `.lock` beside the file across its read, its check
   and its rename (`flock` on POSIX, `msvcrt.locking` on Windows), so two dashboards sharing one
   Compass home cannot write an older copy over a newer save or reuse a revision number: a write
   that named a revision the other dashboard has moved past is refused as stale, and a plain goal
   save appends after it. A collection's re-read of the file waits for the same lock, at most a
   quarter of a second (ten seconds on a dashboard's first collection, which has no copy to keep),
   and holds it for the read, so when it can take the lock it does not hold the file open across
   the other dashboard's rename, which Windows refuses. When the lock stays held it keeps the copy
   it has until the next collection. Where the lock cannot be taken (a lock file this user cannot
   open, one that cannot be made, a filesystem without locks) the re-read goes ahead without it, as
   `--diagnose` does when no lock file exists, since it writes nothing.
   A write that waits ten seconds for the lock writes nothing and answers
   `unwritable`, and so does one whose lock file exists or can be made but cannot be opened or locked
   by this user, such as a lock file left mode 000 or owned by another account. Only a filesystem
   that reports it cannot lock at all (`ENOLCK` or `EOPNOTSUPP`) falls back to the one dashboard's
   in-process lock: its saves still write, the dashboard logs once that another dashboard sharing
   the home may overwrite them, and on that filesystem the guarantee above holds within one
   dashboard only. It is
   redacted on the way in like every other prompt-derived string, written owner-only through a temp
   file and a rename -- the file synced before the rename and the directory synced after it, so
   that rename is trusted only once both are on disk; where the directory cannot be synced, as on
   Windows, the bytes are durable and only the rename is not, and the save is not reported as
   failed -- and turned off entirely by `--no-annotations`. It is the only store holding
   prose you composed rather than anything a harness published, and since 2026-09-10 it also holds
   a **reading**: a model's account of that session against those words. A reading carries one
   model-authored string, `detail` under a cited departure or unfinished-work result, and it goes through the same
   redact-before-clip scrub the two prose fields do, on the way in and again on the way out,
   because any local process can rewrite the file. Everything else a reading holds is a value the
   code selected from a closed set or composed from counts it measured. That includes a row's
   optional `lean`, the closed token `departure` or `consistent` the model may add beside its own
   `not verifiable` since 2026-12-01: the store refuses any other value, and the words shown for it
   are Compass's own.

   The private `check_attempts` list holds the last 20 progress checks counted for this
   annotation. Each row has a Unix time and one fixed outcome: a level, Can't tell, failure
   or discard. A failure may add a fixed failure label. It holds no session text, model
   output, error messages or identifiers. The list stays out of model requests
   and API responses. Discarding the annotation removes it. `--forget` clears it even
   with annotations off, subject to the matching limits below. The last reading and the
   total count survive that command.
   See [the retention rule](docs/design-reading-a-session.md#owner-ruling-2026-12-14-the-last-twenty-progress-checks).

   Since 2026-10-30 the entry can also hold up to seven **earlier departures**, one per Goal or
   outcome line: a departure a reading found that the reading replacing it no longer finds, kept
   so the page can list it beside the later reading. Each carries the same scrubbed `detail` and
   the clause it was about, so model prose now outlives the reading that wrote it. Each is parsed
   by the reading's own validator, redacted on the way in and again on the way out, and goes when
   a later reading departs on that line again or answers it on a check that passed, when the
   line's words change, and with the annotation itself. It is published as `annotation_prior_departures` and never enters session
   history ([the ruling](docs/design-reading-a-session.md#amended-2026-10-30-owner-an-earlier-departure-stays-listed)).

   Delegated owner acceptance, 2026-10-05: a local rewrite of `detail` is scrubbed and
   escaped, but the prose verdict backstop used at production is not reapplied when loading the
   file. A rewritten detail can therefore say the work succeeded beside a valid departure token.
   A blanket success-word check would also reject legitimate quotations of the agent's claims.
   Repeating a prose check cannot authenticate a file the same local process can rewrite in full.
   This remains an accepted local-process limit; redaction, citation checks and escaping still
   apply. No claim of tamper detection or authenticated model output follows from them.

   A line added from an entry can also hold its verified request time and SHA256 fingerprints of
   its parent, source identity and full request-record digest, and reviewed line, under the
   [request-age ruling](docs/design-reading-a-session.md#amended-2026-10-05-verified-request-age-belongs-to-a-line).
   These bindings add no source words. Loading invalid metadata removes its age without deleting
   the line, and current parent facts must verify it before it changes a verdict. The page receives
   only verified times and source handles, bound to the current revision. Typed and legacy lines
   retain unknown request age. The fingerprints check continuity, not authenticity against a local
   process that can change both the store and the source.

   For Claude Code, a new annotation under the eight-character board key stores
   the full transcript filename without its directory or `.jsonl` suffix in
   `claude_id`. This private field covers all revisions, the group, the reading
   and any discard marker. API responses omit the field. The session's existing
   `resume_id` still comes from the current transcript. Compass requires a single
   matching transcript and checks the full id again before saving. If the file
   disappears, the id changes, two files share the key or an older record lacks
   the id, Compass withholds the annotation and refuses edits. Other saves and
   `--forget` preserve these records, including discard markers.

   Earlier builds clipped Codex session ids to 64 characters. If the original id or
   the key after redaction reaches that length, Compass cannot verify who owns the
   annotation. It omits the record from the board,
   session page and Goal history and refuses changes to it. The whole record stays on
   disk, including any discard marker, even after other saves or `--forget`.

   Two consequences of storing it here rather than in session history, both accepted rather than
   discovered. `--forget` deletes the session-history, session-end and summary stores and **deletes nothing
   a reader typed and no reading of it**, nor any earlier departure kept beside one, so a reader who
   wants a model-authored reading gone clears that session's annotation, which deletes the reading
   and its earlier departures with the words that produced them.
   The command clears the progress check list and the discard records described below
   on annotations Compass can match. If Compass finds repeated top-level fields on an annotation,
   it skips that record. It also skips records whose harness or session id would change when
   read. It keeps every goal revision, even one with a missing or invalid number.
   A reading and its earlier departures have no fourteen-day
   expiry. Compass evicts them with the annotation, oldest save first at the session count above. The fourth disk writer, `POST /api/tripwire`, saves, rearms or removes
   workflow stage conditions in Compass's own store; [Saved workflow stage conditions](docs/security/integrations.md#saved-workflow-stage-conditions)
   owns its bounds. The fifth, `POST /api/reading/cancel`, marks the running analysis cancelled,
   rewrites its recovery marker under the state directory, and kills its CLI's process group; the
   cancelled outcome it causes is written by the analysis's own job, into the same annotation entry
   `POST /api/reading` writes. The sixth, `POST /api/correction/copied`, registers the digest of a Claude Code
   correction or a Codex hold window in its local store. [Check progress,
   Cancel and copied corrections](docs/security/readings.md#check-progress-cancel-and-copied-corrections) owns its bounds.
   The seventh, `POST /api/summary/delete`, deletes one stored summary, and reading one writes
   too: a focused `GET /api/project-context` records its last access time, named with the other
   writing `GET` below.
   The eighth, `POST /api/summary`, and the ninth, `POST /api/summary/cancel`,
   start or stop a server-owned summary job, and the first also stores Turn off summaries or
   Turn summaries on. The first writes the separate summary store incrementally after each part.
   Both write identifier-only progress markers in `state_dir/summary-jobs/` before any charge;
   startup reports a dead job as interrupted with its finished parts and never resumes it.
   Delete summary stops a running summary before a later reply can publish. Discard everything
   does the same for the discarded session, under the reason `discarded`, and then deletes that
   session's stored summary; it removes no other session's. A publication lock at `state_dir/summary-jobs.lock` serializes
   admission, save, cancel, deletion and grant changes across dashboards. The independent
   `summary_permission` row and `summary_spends` receipt/timestamp rows live in the permission
   SQLite file; neither reads or charges the progress check's `spends` or `spend_jobs` tables. A receipt is
   the random job id and attempt number, never a session id or source text, and is retained for
   30 days for restart accounting; the rolling cap reads only the newest 24 hours.
   All three summary POST routes are loopback-only, enforce Host/Origin and fetch-site checks,
   and refuse document navigation before parsing a body or touching a store.
   The tenth, `POST /api/goal/find`, sends one session's own prompts to the model on a press and
   writes nothing to disk but the rolling-cap ledger row and, the first time, the goal notice in
   the permission file. It is guarded as `POST /api/reading` is: loopback-only, Host/Origin and
   fetch-site checks, a document navigation refused before the body is read, and a body that must
   assert `press` and `observer_model`. [Find goal](docs/security/model-calls.md#find-goal) owns what it sends and what it keeps.
   The eleventh, `POST /api/settings`, saves the limits set under How much a progress check reads
   in Settings. They cap the size of a Check progress prompt, how many messages and checks a press
   keeps and lists, and how much of the transcripts it scans for checks. It saves these integers
   and the boolean daily update-check preference in owner-only `compass-settings.json`. The boolean
   records whether update checks are off. The file holds nothing a session or a reader wrote. It is loopback-only, enforces Host/Origin and fetch-site checks, refuses a
   document navigation, and checks every value against its bounds before it writes any. A larger
   limit changes how much of a session the next press sends, never where it goes or who it goes to,
   which the press's own disclosure still names. After Claude Code reported a context limit, a
   session's presses send less than the limit until it is changed, and any change, raised or
   lowered, uses the new setting for assembly (see `prompt_sizing` below). Admission still
   uses the route estimate, including any learned context limit.
   `POST /api/reading-long-discard` retires a verified-dead terminal job's superseded recovery marker without stopping a model or refunding calls.
   It requires exact accounting and positive target-supersession proof; the
   [long-analysis contract](docs/security/model-calls.md#long-analysis) owns its uncertainty and retirement checks. The separate
   **summary store**, `compass-summaries.json` under the same home, holds model-written
   summaries keyed by harness and session, without a saved intent. Discard everything removes the
   discarded session's entry and no other (owner's ruling, 2026-10-21; it reversed the earlier rule
   that the summary store survives). Its versioned closed schema admits the producer's summary (lede, blocks, spans,
   fingerprints, citations, withheld markers, cut counts, gaps, coverage and spend), made-at time,
   model stamp, last access time and word-free source comparison metadata. Unknown schemas,
   torn files and files above the 64 MiB aggregate read cap are unavailable, never partially read
   or overwritten by a save. Every stored string is redacted before bounding on the way in and
   again on the way out. Writers hold a process lock and the store filename plus `.lock` across
   read, eviction and owner-only temp-file rename; unavailable filesystem locks refuse the write.
   The bound allows 64 summaries at 512 KiB each (32 MiB), plus 32 MiB for comparison metadata
   and envelopes. Eviction drops the least recently read or written summaries, never the summary
   being saved, and cannot touch the annotation store. Delete summary removes one session; no
   marker of the deletion is stored, so the next open of that finished session summarizes it again
   and sends its text once more, unless summaries are turned off or model calls are paused.
   `--forget` deletes the whole store, even when unreadable and even when the filesystem lock is
   unsupported or unusable; only a lock another holder keeps past ten seconds refuses it.
   `--no-annotations` does not govern it.
   Deletion is loopback-only, same-origin and refused for document navigation before the body or
   store is read. A local process with no fetch metadata can delete a summary; it cannot use this
   route to remove saved intent. [Session summary calls](docs/security/readings.md#session-summary-calls) owns model-call bounds;
   the [store contract](docs/design-session-summary.md#store-contract) owns its schema and API.
   One forwarder writes too: `statusline_hook.py`'s deduplication memo under
   the same directory, which holds a normalized state name and a timestamp and nothing about the
   session's content.
   Two `POST`s store nothing of their own and are named here for what they return rather than for
   the count above: `POST /api/direction` hands back the whole text of one later direction you
   gave, which the page asks for on its own, with no press, for every open direction (up to 64)
   when it draws the question that quotes them, so you read the words before you choose what to do
   with them, and `POST /api/correction` hands back Steer
   back's correction, which is the goal and outcome lines you saved, each line's state and the
   times of the entries it rests on, and since 2026-10-04 the first sentence of an agent message
   whose claim the record contradicts or does not show, or, since 2026-10-20, at which a departure
   is cited, the title the activity list already publishes. Each runs a collection to read the session, and that
   collection may rewrite `semantic-work-history.json` as any collection does. [Check progress, Cancel and copied corrections](docs/security/readings.md#check-progress-cancel-and-copied-corrections)
   owns the bounds of both.
   `GET /api/session?harness=...&sid=...` serves one published session row to the terminal
   monitor. It searches the default collection, then all sessions, so an idle session can still
   be found without sending board history. Full native ids must match `resume_id` where present;
   ambiguous matches answer 409 and absent ones answer 404. It removes server-only message words,
   refuses document navigation and requires a loopback peer and same-origin request. It exposes
   the same row fields as `/api/data`, with no model call.
   Each published session may carry a `checkout_key`: a digest of its canonical checkout
   root, in a namespace separate from its repository grouping key. For measured non-Git
   directories it digests the canonical working directory. It reveals equality of measured
   checkout locations to a loopback API reader, without publishing a path. The page renders
   neither raw checkout paths nor identity keys. Missing Claude worktree layouts publish
   inferred provenance and no measured checkout key.

   `GET /api/paseo/session?harness=...&sid=...` reads one Claude Code or Codex session
   in the default board window. It exposes the session identifiers and state, elapsed time,
   the count of workspace files reported written, your saved and earlier goals or a draft,
   the progress check, the count of later numbered entries and
   cited excerpts with their Claude entry UUID or Codex rollout line number when known.
   It also shows the check destination and disclosure, checks left, a running job and
   the Live monitor state. It strips raw message fields. When it offers Keep goal,
   it includes the full text of each open message with the masking and limits of
   [direction review](docs/security/readings.md#check-progress-cancel-and-copied-corrections). A clipped message
   rules out the whole offer. An unknown session returns 404. An ambiguous session or
   a transcript that changes identity or shrinks during the read returns 409.
   `GET /api/paseo/checks` takes up to 50 `session=harness:id` pairs. It returns identifiers,
   match status and stored check results and times from the published default window, without
   collecting transcripts. A missing, invalidated or five-minute-old snapshot gives no badge.
   Both reads refuse document navigation and require a direct loopback reader or a signed-in
   reader under `--login-proxy`. A local process can omit Origin. A supplied Origin must match.
   Neither read calls a model or starts the Live monitor. Both reject `refresh` and `observer_model`.

   `GET /api/live-monitor?harness=claude&sid=...` reads only one in-memory lease,
   including its disclosure and end reason. It does not collect a session, renew a holder or call
   a model. It has the same loopback, same-origin and document-navigation guards as `/api/session`.
   A missing lease answers with `on: false`; missing or invalid identity answers 400.
   `GET /api/sessions` serves the default board window through an explicit list-field
   projection, with no observation history or unused row fields. It removes server-only message
   words and has the same loopback, same-origin and document-navigation guards as `/api/session`.
   It reads one published snapshot, makes no model call and never requests a usage fetch.
   One `GET` reads wider than the rest, and is named here for that reason rather than for the
   count above. `GET /api/annotations` serves the prose you composed, for every session you have
   annotated, including sessions no longer on the board. That is a wider scope than `/api/data`
   ever had, which serves only what is live. It also serves what unasked checks raised against
   those words, read from the departure store in the same pass, so Goal history can show a raise
   on a session the board no longer carries. Each raised row adds eleven fields, and they are
   named here rather than summarised as one sentence: the harness and session id, when the check
   ran, the constraint it concerned, the clause QUOTED FROM YOUR WORDS, the model's own sentence
   about it, the evidence labels it cited, the annotation revision and the moment it read, the
   producer's own account of what it read, and one sentence this build derives about what a later
   check found. Two of those are prose about a departed session and one of them is yours.
   It is same-origin only, refuses a cross-site
   navigation, answers 503 under `--no-annotations`, and reads the annotation store and the
   departure store rather than session history. Discarding a session's annotation withdraws from
   both: it deletes every revision and blanks the quotations from the departure rows those
   revisions were read against, keeping only that a check ran, so words discarded that way are
   gone from this response and from both of those stores on disk. When enabled, session history
   keeps its own copy of the goal and each outcome line for fourteen days by default. The discard
   path leaves that copy in place. `--forget` removes it. The discard record tells the reader
   about the copy.
   What stays in the annotation store in their place is a
   **discard record**, and it holds four facts about the discard: the harness, the session id, the
   moment of the act, and the number of the last revision that went. A later group save may add
   a local display label without reviving intent; `--forget` removes the discard marker and keeps
   that label. No goal, no outcome line,
   no reading, no withheld reason and no press count -- the parser drops every other intent or reading field of a
   record unread, so a file rewritten by any local process to hang text off one reads back with
   none. It is what lets a surface say a discard happened without restating what was discarded,
   and `--forget` removes it along with the progress check list on matched annotations.
   The two stores are written one after the other and the
   second write can fail on its own, in which case the annotation is gone and the quotations are
   not; the reply carries that answer as `withdrew` and the board prints a sentence saying the
   raises still quote those words, rather than the one saying nothing does. That is the `clear`
   field of a `POST /api/annotate`
   body, sent by the `discard everything` control under the two boxes on the session page, and it
   is not the `clear` control beside each box: that one empties the box, and the save after it
   writes a revision with an empty string while every earlier revision, and every raise quoting
   one, stays. Nothing else removes a departure row's words. It is not on the
   refresh loop: the words leave the server when Goal history is opened, and the route's own
   docstring records that reasoning. The POST-route inventory in the test suite cannot see a `GET`,
   so this paragraph is the accounting for it.

   Two `GET`s write as well, which is why they are named here rather than left to the count above.
   `GET /api/project-context` with a `session` that matches one row reads that session's stored
   summary, and at most once an hour per summary that read records the summary's last access time,
   which eviction orders by. It writes nothing else: the same entry with a later `accessed_at`,
   under the summary store's process lock and `compass-summaries.json.lock`, by rewriting the whole
   file, up to 64 MiB, through the owner-only temporary file and rename every save uses. That
   rewrite applies the same size bound, so it can evict other summaries but never the one read, and
   it never touches the annotation store. Under a non-default `--host` bind, a peer that can reach
   the port can cause that hourly rewrite; it cannot choose what is written.
   `GET /api/observe` is a trigger rather than a poll: it derives one session's goal, stage and open
   block and records the answer as a sidecar under `~/.compass/observer/`, again Compass's own
   state and never a harness store. It answers only a loopback request that carries no proxy
   forwarding header and refuses a document or frame navigation, so a non-default bind does not
   widen it. It also requires an admitted Origin or `Sec-Fetch-Site: same-origin`; a GET with
   neither is refused before reading a transcript or writing a sidecar. Older browsers that send
   neither on cross-site images cannot trigger it. A direct client must supply the board's Origin.
   Its two components are the harness key and the session id, and
   both must match `[A-Za-z0-9._-]{1,128}` before either reaches a path. `records.safe_text`
   bounds a string and strips control characters, and passes a separator straight through, so the
   grammar is what keeps the write inside that directory rather than the join. The file holds
   prompt-derived text, so it is written the way the state file and the dismissal store are: a temp
   file created owner-only and renamed into place, with a failed write reported as a failure rather
   than raised at the request. Published text records what that redaction covers. What the route
   reads is covered by Project reads below: the transcript, and the same two kinds of frontmatter a
   stage strip reads, under the same guards and the same `--no-spacedock` switch.
   The git probe runs inside a repository the user chose rather than a harness store. Git writes
   nothing there on the probe's behalf, and Compass runs no program of its own; a filter driver the
   operator has configured globally, git-lfs being the common one, can still be invoked by a
   committed attribute and may then write where it likes, which the git-reads section below states
   in full. The focus command writes nothing
   anywhere, reads nothing back, and touches no harness store; `POST /api/focus` is the one POST
   route that mutates nothing at all. The server also keeps its own history
   of what it observed under `~/.compass`, written as it observes rather than in answer to a
   request, and never a harness store, so the read-only rule stands unchanged.

Anything that weakens either invariant is a security bug: a bind reaching an address the operator did
not ask for, a request admitted that the bind's own Host gate should have refused, file reads outside
the documented store paths and the contracts below for project reads and
[plan source admission](docs/security/work-map.md#plan-settings-and-source-admission) (however the path was derived),
writes to harness stores, running any program inside a user's repository other than the probe
described in Repository git reads (the end-of-session probe) and the two identity commands
described in Pull request CI reads (at a progress check, and where a recorded CI poll needs
binding), running a program to reach a session's terminal other than the focus command described
in Reaching a session's terminal (the focus command), or the hook client reaching a
non-loopback destination. Those three exceptions are a
whitelist of three scoped clauses and not a general permission to execute: written generally the
sentence would make documented security bugs of three paths Compass already ships, the native
notifier's `osascript`, `--daemon`'s respawn of the server, and the quota fetcher's Keychain read.

## Launcher parent declarations and group labels

Moved to [docs/security/integrations.md](docs/security/integrations.md#launcher-parent-declarations-and-group-labels).

## Find goal

Moved to [docs/security/model-calls.md](docs/security/model-calls.md#find-goal).

## Daily update checks

Moved to [docs/security/outbound-lookups.md](docs/security/outbound-lookups.md#daily-update-checks).

## What launches and what sends

[Scope](#scope) names the kinds of outbound request. This section is the other direction of the
same ledger: each way Compass reaches off the machine or starts a program, the switch that stops
it, and the test that fails if it runs anyway. A path with no such test says "none" and why,
rather than leaving the cell blank.

The switches are separate, and a run that wants a path closed has to name it. `--no-harness-usage`
is an alias of `--no-observer-model` and stops model calls only. It does not stop the vendor quota
poll, which stops under `--no-usage`, or the reach nudge, which stops under `--no-reach`. A run with
all three still serves its loopback port and still starts the local programs in the second table.
Anything written as "no outbound connection under `--no-harness-usage`" is wrong, and the rows below
are why.

Tests are named `module.Class.method`, under `compass/skills/compass/tests/`.
`test_launch_and_send_pins.TheLaunchAndSendTableNamesRealTestsTest` fails when a name here no
longer resolves, so a renamed pin cannot leave this table citing nothing.

### Outbound requests and program launches

| Path | What it can carry | Stopped by | Fails if it leaks |
|---|---|---|---|
| Vendor quota poll, with the credential read before it | A vendor token out, quota numbers back, no session content. On until the reader turns it off in the page. | `--no-usage` | `test_contracts.ApplicationIsolationTest.test_no_usage_leaves_every_network_row_without_a_provider`; pushed quota: `test_http_api.UsageReceiptOptOutTest.test_pushed_quota_is_discarded_when_usage_is_disabled` |
| Daily release lookup | Only a descriptive User-Agent to spacedock.md beyond urllib's standard headers; the route counts the lookup itself. On by default. No session content. [Daily update checks](docs/security/outbound-lookups.md#daily-update-checks) names the fields and onward counting. | `--no-update-check` or switch off Look for new versions once a day in Settings | `test_update_check.DailyCheckTest.test_either_off_switch_sends_nothing`, `test_update_check.LocalTransportTest.test_a_redirect_is_never_followed` |
| Reach nudge | Two counts, to an endpoint you configure. Nothing is sent without one. | `--no-reach` | `test_reach.ReachNudgeTest.test_no_reach_flag_never_attempts_post`, `test_reach.ReachNudgeTest.test_no_reach_switch_disables_url_resolution` |
| A press for a reading, an unasked check | Session content, through the Claude Code or Codex CLI that Compass starts as a supervised child. With a session summary, one of the two paths that can send what you wrote off the machine. | `--no-observer-model` or its alias `--no-harness-usage`, which overrides `--unasked-readings`, and Pause all AI use | `test_launch_and_send_pins.APressUnderTheModelRefusalLaunchesNothingTest` (a press starts no process and opens no connection); `test_http_api.ReadingRouteTest.test_every_closed_gate_refuses_before_the_model_is_reached`; `test_unasked.TheSwitchIsTheWholeGateTest.test_the_off_switch_refuses_the_lane`; every caller goes through the one runner: `test_observer.SupervisedModelCallTest.test_every_model_caller_defaults_to_the_supervised_runner` |
| A press on Find goal | The prompts you typed in one session, masked and bounded, through the Claude Code or Codex CLI that Compass starts as a supervised child. Nothing from the agent, no tool output and no correction Compass wrote. The answer is stored nowhere. | `--no-observer-model`, the stored pause (Pause all AI use) and the rolling cap, all checked before the prompts are read | `test_goal_find.FindGoalRouteTest.test_nothing_runs_without_a_press`, `test_goal_find.FindGoalRouteTest.test_nothing_runs_while_model_calls_are_paused`, `test_goal_find.FindGoalRouteTest.test_a_spent_day_refuses_before_the_model_and_a_press_counts_against_it` |
| An optional goal summary | A Codex goal call, on by default for a focused refresh with a notice. | The same refusal | `test_documentation.LightHarnessUsageContractDocumentationTest.test_the_observer_pathway_defaults_on_and_has_both_rollback_spellings` checks that the switch reaches the configuration. None runs a goal summary with a process patched to raise, so that half rests on the shared runner above. |
| A session summary, on open of a finished session or on a press | Session content, through the Claude Code CLI that Compass starts as a supervised child, under its own grant and rolling cap. [Session summary calls](docs/security/readings.md#session-summary-calls) owns what it sends. | The same refusal, Pause all AI use, and Turn off summaries | `test_summary_jobs.SummaryJobTest.test_summary_off_makes_no_call_until_on_and_no_model_switch_always_refuses`; `test_summary_jobs.SummaryJobTest.test_readings_off_refuses_summary_start_and_stops_a_running_job`; `test_summary_jobs.SummaryGrantTest.test_run_disabled_refuses_summary_charge` |
| The model-free live estimate, the Live monitor's fallback level | Nothing. It is computed from checks and file paths, with no model, and writes nothing. It can read a project's committed check scripts through supervised `git`. On macOS and Linux the supervisor checks the Git process group with `ps`. A recorded CI poll can also trigger the two fixed identity `git` commands (`rev-parse HEAD`, `config --get remote.origin.url`). | `--no-git` stops both reads | `test_live_estimate.TheLiveEstimateTest.test_no_model_is_launched_and_nothing_is_written` guards model calls and connections and allows only the four committed-file `git` reads (`rev-parse`, `rev-list`, `ls-tree`, `cat-file`) and the supervisor's fixed process-group check. Its session has no CI poll. For a session that holds a poll, `test_command_tiers.ACiPollReadsTheSessionFoldersRepository.test_no_git_launches_nothing_for_a_session_holding_a_poll` pins that `--no-git` starts no process, and `test_command_tiers.ACiPollInRealCheckouts` runs the identity reads against real repositories |
| A Live monitor check, about once a minute while you view a Claude Code session with the switch on or a terminal holder keeps the lease | Session text, through the Claude Code CLI that Compass starts as a supervised child, to Haiku: your saved goal, and your recent messages, the agent's replies, the commands of checks with their result, every other command as its masked line with its exit status, and the paths of files written. [The Live monitor](docs/security/readings.md#the-live-monitor) owns what it sends. | `--no-observer-model`, Pause all AI use (`--pause-model-calls`), the last holder leaving or lapsing, session end and caps; browser holders also stop at their consent deadline or No, and a hidden tab cannot drive checks | `test_live_monitor.RefusalsPrecedeEverything.test_pause_refuses_without_a_call_a_charge_or_a_notice`; `test_live_lease.ALeaseThatIsAbandoned.test_a_killed_tab_ends_the_lease_left_within_the_grace_and_no_check_follows`; `test_live_lease_http.PauseAndShutdown.test_pause_ends_every_lease_paused`; `test_live_monitor.TheMonitorNeverTouchesTheUnaskedLaneOrNotifications.test_the_module_imports_neither_the_lane_nor_notifications` |
| The page and its stylesheet | Nothing. The page names no host, and its fonts and the optional terminal are packaged with it. The response forbids framing, objects and base tags; it has no fetch restrictions, so the page's own bytes are what keep it local. | None to switch off | `test_launch_and_send_pins.ThePageMakesNoAbsoluteRequestTest` |
| `--footer`, the status line segment | Nothing. It launches no program and opens no socket: it reads the JSON a Claude Code status line passes on standard input and one file the dashboard wrote, and prints one line. [The status line files](docs/security/local-state.md#the-status-line-files) owns what that file holds. | Not putting it in a status line | `test_footer.RunFooterTest.test_it_opens_no_socket`, `test_footer.FooterLightPathTest.test_footer_through_server_py_imports_neither_the_cli_nor_an_http_client` |
| `--forward-usage`, Claude's quota from the status line | Loopback only: at most one health probe per candidate port and one POST to `127.0.0.1`, holding Claude's five-hour and seven-day `used_percentage` and `resets_at` and nothing else from the status line's JSON. It launches no program, starts no dashboard and prints nothing. Nothing leaves the machine. | Not putting it in a status line; `--no-usage` on the dashboard drops what arrives | `test_forward_usage.ForwardUsageCommandTest.test_a_status_line_payload_is_posted_as_the_two_windows_and_nothing_else`, `test_forward_usage.ForwardUsageCommandTest.test_it_never_starts_a_dashboard`, `test_quota.ClaudeStatuslineReceiptTest.test_quota_off_stores_nothing` |
| The hook forwarders, the MCP server and the terminal client | Loopback only. The Python forwarders and the MCP server accept only literal IPv4 `127.0.0.1`, ignore proxy settings and refuse redirects. Each HTTP exchange has one monotonic deadline across connect, send, headers and bounded body reads. The terminal client reaches only the literal `127.0.0.1` with an integer port, ignores proxy settings and returns a redirect without following it, and discovers a dashboard from state file names and mtimes without opening a state file. The two JavaScript adapters, `opencode_plugin.js` and `pi_extension.js`, hard-code `127.0.0.1` and have no such check to fail. | Remove the hook, adapter or server from the harness | `test_notifications.NotifyHookTest.test_refuses_to_forward_off_loopback`; `test_events_ingress.AdapterTest.test_the_forwarder_refuses_a_non_loopback_target_without_connecting`; `test_mcp_server.TransportGuardTest.test_a_non_loopback_url_is_refused_before_any_request`; `test_terminal_client.RequestPathTest.test_a_port_that_is_not_a_plain_integer_is_refused_before_connecting`; `test_terminal_client.RequestPathTest.test_a_proxy_in_the_environment_is_never_contacted`; `test_terminal_client.RequestPathTest.test_a_redirect_is_returned_and_never_followed`; `test_terminal_client.DiscoveryTest.test_no_state_file_is_ever_opened`; `test_terminal_sessions.SessionsPrintableTest.test_escape_sequences_and_bidi_controls_are_gone_from_every_printed_value`. None for the two JavaScript adapters. |
| The bounded loopback transport | `loopback_transport`, used by MCP as well as terminal and lifecycle clients, connects only to literal IPv4 `127.0.0.1`, without proxies or redirect handling. The standalone hooks mirror its deadline socket because the hooks-only plugin roots do not ship the runtime package. Connect, send, headers and body share one deadline, and the response has a byte cap. Nothing leaves the machine. | The calling operation's refusal gates and exchange deadline | `test_http_deadline.DeadlineTest.test_a_person_is_not_kept_waiting_by_dripping_headers_or_bodies`; `test_edge_bounds.EdgeDeadlineTest.test_dripping_headers_and_bodies_end_at_the_exchange_deadline`; `test_edge_bounds.EdgeDeadlineTest.test_only_literal_ipv4_targets_are_admitted`; `test_terminal_client.RequestPathTest.test_a_proxy_in_the_environment_is_never_contacted`; `test_terminal_client.RequestPathTest.test_a_redirect_is_returned_and_never_followed`; `test_terminal_client.RequestPathTest.test_a_reply_is_read_to_a_bound` |
| The bounded HTTPS transport | `https_transport` carries the vendor quota poll, the daily release lookup and the Reach nudge. It refuses a URL that is not HTTPS before resolving anything and holds DNS, connect, headers and every body read to one deadline. All three callers open it through `reach`'s opener, which reads no proxy setting from the environment or the system and follows no redirect. The quota poll also refuses any URL but the two endpoints named in [Usage quota reads](docs/security/outbound-lookups.md#usage-quota-reads-the-quota-fetcher). | `--no-usage` for the vendor quota poll; `--no-update-check` or switch off Look for new versions once a day in Settings for the daily release lookup; `--no-reach` for the Reach nudge | `test_quota.VendorTransportTest.test_a_redirect_is_refused_without_a_second_request`; `test_quota.VendorTransportTest.test_ambient_proxies_are_never_consulted`; `test_quota.VendorTransportTest.test_a_non_https_endpoint_is_refused_before_any_connection`; `test_quota.VendorTransportTest.test_a_dripping_response_ends_at_the_deadline_and_clears_the_inflight_mark`; `test_update_check.ExchangeDeadlineTest.test_continuously_dripping_headers_and_body_cannot_extend_the_exchange`; `test_reach.ReachDeadlineTest.test_a_webhook_dripping_headers_is_abandoned_within_the_exchange_deadline`; `test_reach.ReachHTTPSSettingTest` |
| The terminal client's dashboard launch | `terminal_client` starts this installation's launcher with `--daemon` and the selected port when an operation that can spend finds no dashboard. A read starts nothing. No switches from an earlier dashboard are carried over. Nothing leaves the machine from the launch itself. | A read-only operation, an existing dashboard, or not invoking the operation | `test_terminal_client.MissingDashboardTest.test_a_read_with_no_dashboard_says_so_once_and_names_the_start_command`; `test_terminal_client.MissingDashboardTest.test_the_start_command_runs_the_launcher_with_daemon_on_the_port`; `test_terminal_client.MissingDashboardTest.test_a_spend_against_another_version_sends_nothing_and_refuses` |
| The terminal Live monitor holder | `terminal_monitor` starts one detached copy of this installation to hold the session's lease. On POSIX it uses fixed `/bin/ps` queries for the parent id, start time and executable of the session's harness and its ancestors. The holder sends lease requests only to the loopback dashboard; the Live monitor check above owns model traffic. | Not starting `--monitor`, `--monitor --off`, the session's harness exiting, lease end, dashboard restart, or the failure and idle bounds in [the Live monitor](docs/security/readings.md#the-live-monitor) | `test_terminal_monitor.SpawnTest.test_a_person_s_source_and_frozen_holders_detach_without_inherited_pipes`; `test_terminal_monitor.AncestorTest.test_a_person_s_nearest_claude_ancestor_is_bound_to_its_start_time`; `test_terminal_monitor_process.ProcessTest.test_two_people_starting_at_once_share_one_sidecar_and_off_preserves_the_browser`; `test_terminal_monitor_process.ProcessTest.test_a_person_s_hard_killed_harness_leaves_no_detached_holder` |
| A press for a reading that reads a pull request's CI checks | Your own `gh`, started as a supervised child on a press only, to read one pull request your goal or the session's own records name. GitHub is sent the repository and the pull request number, or, where a pushed branch bound it, the repository and that branch's name, under your own login. For a merge request your goal names by URL, your own `glab` reads it the same way, and the host is sent the project and the merge request number under the login `glab` stored for that host; the checks that come back go to the reading model with the rest of the entries. [Pull request CI reads](docs/security/readings.md#pull-request-ci-reads) owns the bounds. | `--no-ci-read`, switching off Read pull request status in Settings, and the refusals every press meets first (`--no-observer-model`, Pause all AI use, the rolling cap) | `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_no_binding_no_launch`, `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_the_flag_no_launch_and_the_page_cannot_lift_it`, `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_the_page_setting_off_no_launch` and `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_no_observer_model_no_launch` patch the process starters to raise, as do `test_ci_read_gitlab.TheLaunchKeepsEverySafeguard.test_a_host_glab_does_not_name_launches_nothing` and `test_ci_read_gitlab.APressOnAnUnconfiguredHostStartsNothing.test_a_goal_url_on_a_host_not_in_glabs_configuration_launches_nothing` for a goal URL on a host glab does not name |
| The git probe, and the committed-file read of a project's check scripts | One bounded `git` command per session end, and four read-only ones (`rev-parse`, `rev-list`, `ls-tree`, `cat-file`) against the commit a session began on, in a repository you chose; and two more fixed `git` commands (`rev-parse HEAD` and `config --get remote.origin.url`), plus `merge-base --is-ancestor` for a merged pull request, inside an admitted progress check that reads a pull request's checks and, at collection and in the Live monitor's estimate, only when a recorded `gh pr checks` or `gh run view --exit-status` poll needs binding, in the session folder and in a directory such a poll ran in. Nothing leaves the machine from any of them, though GitHub is later sent the repository the last one names. | `--no-git` | `test_observation.GitProbeDispatchTest.test_no_git_stops_the_probe_running_at_all`; `test_project_script_checks.ADeclaredScriptReadsAsACheck.test_no_git_stops_the_read_so_the_script_is_a_command_again` and `test_ci_read.ThePressTimeIdentityReadsTheFolder.test_no_git_launches_nothing` and `test_command_tiers.ACiPollReadsTheSessionFoldersRepository.test_no_git_launches_nothing_for_a_session_holding_a_poll` |
| The native long-source Git identity probes | `reading_source_collect` supplies the subprocess runner to the existing `ci_read.probe_session` / `git_status.identity` owner: fixed `rev-parse --verify --quiet HEAD` and `config --get remote.origin.url`, with hooks/fsmonitor disabled and optional locks off, in at most four admitted native directories. Each keeps the configured Git timeout (10 seconds by default); the full pair must fit remaining preparation time, with live checkpoints before and after each call. Elapsed work and retained inputs share the source account; Git I/O is not counted as native transcript bytes. Nothing leaves the machine from these probes. | `--no-git`, source cancellation/currentness and preparation/graph limits. Network CI acquisition remains separately governed by `--no-ci-read`. | `test_launch_and_send_pins.TheNativeLongGitIdentityTest.test_native_ci_probe_uses_only_fixed_git_identity_argv`; `test_reading_source_ci.FrozenCiBindingTest.test_current_probe_caps_disabled_missing_identity_and_default_are_explicit`; `test_reading_source_ci.FrozenCiBindingTest.test_current_probe_requires_remaining_timeout_and_checks_cancel_between_git_calls`; `test_reading_source_ci.FrozenCiBindingTest.test_current_input_graph_and_elapsed_probe_work_remain_in_original_allowance` |
| Plan tracker reads | Your own `gh` runs fixed read-only GitHub queries for the milestone, parent issue or project you declare. The CLI connects to GitHub.com (`api.github.com`) using its stored login. The reads bring back titles, issue and source identities, membership, status, dates and blocker references. Sources with `ask_labels` also bring back label names, assignee logins and the signed-in login. Sources with `blocked_labels` read label names in a separate optional query. Compass captures CLI output in temporary stdout and stderr files and removes them when capture finishes. Linear reads use `linear` and a stored workspace credential. The issue read returns blocking relations, assignee information and labels, and opting in with `ask_labels` adds one read for the signed-in account ID. Complete results are fresh for 30 seconds and stay out of the session summary. [GitHub reads](docs/security/work-map.md#plan-reads-from-github) and [Linear reads](docs/security/work-map.md#plan-reads-from-linear) give the field and process bounds. | `--no-plan`, `--no-plan-trackers`, or removing the declaration | `test_plan_trackers.TrackerEntryPointTest` checks that disabled, denied and diagnostic paths launch nothing. `test_plan_github` checks the GitHub queries and incomplete reads. The Linear adapter tests check workspace scope and membership. `test_plan_trackers.TrackerLauncherTest.test_workspace_cli_ignores_global_key_and_ancestor_config` checks credential isolation. |
| Plan session checkout reads | For a plan fetch with tracker lanes, Compass reads the `HEAD` file and the repository `config` of each admitted session checkout below no lane folder, through the guarded plan file primitives, to match the session to a lane by its branch. It runs no program. A matched branch can appear in `linkedBy` after masking and capping. The raw remote stays in memory. Nothing leaves the machine. [The session join](docs/security/work-map.md#plan-session-join) gives the bounds. | `--no-git`, `--no-plan-trackers` or `--no-plan` | `test_plan_links.LaneJoinPublicationTest.test_no_git_reads_no_checkout_and_cannot_tell`; `test_plan_links.LaneJoinPublicationTest.test_a_private_session_folder_is_never_read_for_its_branch` |
| Plan files and dates | A loopback plan fetch or diagnosis can run the resolved Git executable to read declared files at local branch tips and date their lines. A fetch gives all Git work one deadline. Nothing leaves the machine. [Plan reads of committed files](docs/security/work-map.md#plan-reads-of-committed-files) lists the commands and bounds. | `--no-git` or `--no-plan` | `test_plan_dates.PlanDatesTest.test_no_git_and_no_plan_start_no_plan_commands`, `test_git_status.PlanTreeGitTest.test_plan_history_uses_only_short_blame_and_no_walk_commit_times`, and `test_plan_publish.PlanPublicationTest.test_slow_git_shares_the_request_deadline_across_commands_and_repos` |
| The Spacedock workflow discovery | `spacedock status --discover`, a fixed read-only command with no shell and a two-second timeout, run in a project root Compass verified. Nothing leaves the machine. [Cockpit dispatch and terminal reads](docs/security/integrations.md#cockpit-dispatch-and-terminal-reads) states its bounds. | `--no-spacedock` | `test_launch_and_send_pins.TheSpacedockDiscoveryStartsNothingUnderItsSwitchTest` |
| The focus command | Local terminal automation. Nothing leaves the machine. | `--no-focus`, and `--no-events` | `test_focus.RouteTest.test_the_feature_being_off_answers_503_before_any_token_is_read`; `test_focus.OffSwitchTest.test_no_events_turns_focus_off_as_well` |
| A native notification | On macOS, `/usr/bin/osascript` with text Compass composes. Other platforms have no native notifier. Nothing leaves the machine. | `--quiet-hours` holds it back inside a window you name. No switch turns it off outright. | None: the program is meant to launch. `test_notifications.NoNativeNotificationTest` only keeps this repository's own test run from launching one. |
| The optional read-only terminal | Run against the tmux server of the one collected session you name: `tmux display-message` to resolve its pane and a read-only `tmux -CC attach-session -r`. Compass starts no tmux server of its own on this path. Output flows to the page and no keystroke flows back. [Operator-cockpit prototype](docs/security/integrations.md#operator-cockpit-prototype) owns the contract. | Off unless both `--interaction-origin-session` and `--interaction-origin-registration-file` are given | Off by default: `test_interaction_prototype.InteractionPrototypeDisabledTest.test_normal_dashboard_has_no_prototype_routes`. A lone flag is refused: `test_interaction_prototype.CollectedSessionCliBoundaryTest.test_interaction_flags_are_an_exact_pair`. None runs an attach with a process patched to raise, so "nothing starts without both flags" rests on those two. |
| The development frontend probe | A loopback HTTP request carrying a challenge to the development server, which only `pnpm dev` starts. The run is forced to refuse model calls and vendor usage, and a non-loopback host or `--daemon` is refused. | Not passing `--frontend-dev-manifest` | `test_frontend_dev.FrontendDevelopmentTest.test_cli_dev_requires_a_foreground_loopback_server_and_freezes_safe_services` |
| The process-group check around a supervised child | `/bin/ps -axo pgid=,stat=` with `LC_ALL=C`, started on macOS and Linux each time a supervised child ends. This includes a model CLI, `gh`, `glab`, and Git reads for Work map and committed scripts. It reads each process's group ID and state to distinguish live members from zombies and confirm the group has stopped before Compass uses its output. Nothing leaves the machine. | Whatever stops the call it supervises | `test_supervise.GroupQuiescenceTest.test_the_native_probe_distinguishes_a_running_group_from_its_zombie` runs it. None counts its launches, which happen on the supervised path only. |
| The daemon | With `--daemon` the server forks and detaches on POSIX. On Windows, which has no fork, it respawns itself with an argv built from the parsed switches. | Do not pass `--daemon` | `test_lifecycle.EveryOptOutReachesTheWindowsChildTest` (the Windows respawn carries every opt-out) |

### The launch grant for tool output

Tool output is included by default in a reader-pressed reading of a Claude Code or Codex session
when Compass can name its destination: a check's command, result, last 180 characters of output, written paths, the
repository and number of a pull request it created, and the names of skills it used, and, for each
other command, its masked line and exit status (and its tail, when the session's own vendor reads it).
[Tool output in a Claude Code reading](docs/security/readings.md#tool-output-in-a-claude-code-reading) owns the content bounds,
and [Tool output in a Codex reading](docs/security/readings.md#tool-output-in-a-codex-reading) what a Codex record adds.
`--allow-tool-output` and `COMPASS_ALLOW_TOOL_OUTPUT=1` are accepted for compatibility and have no
effect. They write no grant and need no forwarding on respawn.
`test_lifecycle.EveryOptOutReachesTheWindowsChildTest.test_compatibility_flags_and_environment_change_nothing`
binds this compatibility behavior. Pause all AI use and `--no-observer-model` stop the calls.

### What can reach into a session

| Path | What it does | Stopped by | Fails if it leaks |
|---|---|---|---|
| A write into a session, its transcript store or its working directory | Nothing does, apart from the opt-in Work map summary in the next row, which a harness adds to a new session's context only after you turn it on. A correction is composed for you to copy, and the copy is your own action in the browser. Compass keeps a digest of what you copied and none of its words. | No switch: there is no code path to turn off | `test_launch_and_send_pins.TheJourneyWritesNothingIntoAHarnessStoreTest`: over one journey of ten routes (board, session list, focused context, observation, goal, press, correction, copy, dismissal, Goal history) it compares the transcript store, the Claude and Codex configuration directories of the fixture's home and the working directory before and after, watches `open`, `os.open` and the `os` and `shutil` calls that change a path, and checks that no Unix-domain socket is connected to. A SQLite write or a child process outside those directories is not covered. |
| The opt-in Work map summary at SessionStart | Claude Code and Codex add the summary to the session's model context and send it to their model provider. It can cross vendors and accounts. The harness also saves it in its own session files. Claude Code records it twice, as hook stdout and as a context attachment. Codex saves it as a hook context message in the rollout. The summary uses the local file evidence for the session's one lane: its goal and done-when text, up to three of that lane's open asks with a count of the rest, its lane state and its progress. Lane state is a word from a fixed table: Planned, In progress, Waiting, Blocked, Done, Dropped, Status not recognised, or not measured. Progress counts the done lanes among the lanes serving the lane's goal that are planned, in progress, waiting, blocked or done, leaving out dropped and unmeasured ones; it reads "0 of 2 lanes are done", or "not measured" when nothing was counted, never "0 of 0". Both come from the [lane states the board saved](docs/security/work-map.md#saved-lane-states-for-the-session-summary), and read "not measured" when that file is missing, more than a day old or saved under other settings, or when a tracker or goals file it came from is no longer admitted. Text passes through the board's credential redaction and keeps only the host name of each link. Another lane's text, date fields and links are left out; a date a person typed into a goal or an ask stays as written. Each line is cut to its own byte limit, and the whole fits within 12 lines and 1,500 UTF-8 bytes. The hook launches no program and opens no socket. It prints nothing when the board would refuse the plan settings. Older Python interpreters skip it silently. | Off by default. Omit `summary.enabled` or set it to `false` in `compass-plan.json`. This takes effect at the next SessionStart. Codex skips untrusted hooks silently in `codex exec`; changing the hook definition requires trusting it again. | `test_plan_summary_hook.PlanSummaryHookTest` checks what is published, the saved lane states, and what abstains. `PlanSummarySpeedTest` checks that only the selected lane is read and that a full log fits the hook's two-second limit. `PlanSummaryPrimitiveTest` in `scripts/tests/test_plan_summary_guard.py` checks the registered launch path with Git on PATH and committed sources. |
| A terminal action's answer, read by a session's model | When the `compass` skill is invoked with an action word (`project`, `sessions` or `sessions waiting`), the agent runs that read-only operation and prints its output in the session. The output becomes part of that session's context, so the agent reads it on every later turn and it goes to that session's model provider. The harness also stores it in that session's transcript. When you typed the action in Claude Code, Compass leaves that command's turn out of what a later reading, the Live monitor or a summary reads, and Activity log still lists it. When the agent invoked the skill on its own in Claude Code, a later reading or summary can include it. Codex progress checks leave a native typed Compass action out of the person messages they read. `project` prints this session's project label, the other members' titles, states and ages, the current task and instruction with their sources, running work and attention requests. It reads the session row, the lean session list and project context without a model refresh. `sessions` prints, for every session on the board in any harness or project: its state, harness and project; its title; its goal, or the start of its first prompt where no goal is set, named as sent by the other session when another session's message started it; what it is doing now; its stop or end and any uncommitted work; the row's progress answer, including a saved departure level while the evidence still matches; and its resume command with the session id. `sessions waiting` prints each wait in its harness's words, a question's text and how many options it has, how long it has waited, the board URL that answers it, and the resume command. So a Codex or Cursor session's words can reach the provider of the Claude Code session you typed the action into. That text was written by other sessions and reaches the agent as text it could read as instructions. Above any rows the output carries one line saying they are what other sessions said about themselves, shown as data. That line is a label for the agent, not a protection. The skill tells the agent to treat that text as data and to act on none of it unless you ask, which is an instruction to a model and not a guarantee. Compass composes and sends nothing into the session: the agent runs the command as its own tool call. [DEC-25](docs/design-reading-a-session.md#amended-2026-11-03-owner-a-terminal-action-you-invoke-is-read-by-the-sessions-model) records the ruling. | No Compass switch. You start it by invoking the skill with an action word, and the agent can also invoke the skill on its own. In Claude Code the skill pre-approves exactly the commands in its action table at its own install path, so no permission prompt stops them; a deny rule for any of them in your settings overrides that, until a plugin update moves the install path the rule names ([the guide to asking from a session](docs/how-to/03-ask-from-a-session.md)). Any other command the agent runs while the skill is active, `python3 -c` or the same command with another flag included, is not pre-approved. On Windows the skill's `python` spelling never matches, so every use asks. In Codex the harness's own approval settings decide. Running `server.py --sessions` in a terminal outside the session prints to that terminal only. | `test_documentation.TerminalActionsMatchTheClientTest` holds the skill's action table to the client's operations and requires each action to be named in this row, so a new client operation fails it until it is listed here or named as not an action. It does not read what an action prints. |
| A summary action's answer, read by this session's model | `summary`, `summary update` and `summary again` print this Claude Code session's stored model prose, cited phases, labels, write time and limits into the session's context and transcript. The skill never adds a session id and treats the output as data, not instructions. This is an instruction to a model, not a hard boundary. | A stored read spends nothing, even when stale or partial. Only absence starts a first summary; updates and reruns need the exact requested action. Each in-session spend requires the person's matching typed command once through `compass-typed-presses.json`; none of the three commands authorizes either other one. Downstream refusal releases it. Exact launcher commands are pre-approved. The existing summary grants, notice, caps and pause apply. `summaries off` needs no session, turns summaries off for every session and starts nothing; while model calls are paused it is refused without changing the stored answer. Turning on stays on the page. |
| A drift action's answer, read by this session's model | When the `compass` skill is invoked with `drift` or `drift again`, the agent runs `--drift` for the session it is in, named by the session id Claude Code gives the command, or by Codex's `CODEX_THREAD_ID`; the skill never names another session. The output enters the session's context, its model provider and its transcript as the row above describes, and later progress checks apply the harness-specific exclusions in the row above. It prints this session's reading: the goal and where it came from, which is your own words or the prompt a goal was drafted from; when it was read and why it is stale; how many later directions you gave were left unsettled (your messages and your gate decisions, excluding answers to the agent's own question, Claude Code copies that Compass recognizes and Codex messages held after Copy message); the progress level if the session page can show one, or the reason it was withheld when available; each outcome line you wrote, with its state, its source and the entries it cites, and the model's reason under a line not reached at this stop; each departure with your words, the entries it cites and the model's reason; earlier departures still in view; and the session page URL. A goal refusal names only this session's id and page URL and, when relevant, the local command that opened it. Before requesting a new check it prints the allowance and what the check would send, including whether it can read pull request checks. It prints any one-time notice after the board accepts the request. A skill may return all this output together after the check. Compass derives the level from the reading and its evidence. The model writes the reasons, so the agent's own words, read back through a model, return to it as text it could read as instructions. One line above the reading says it is Compass's reading of this session, written by a model, shown as data, not instructions. Like the line in the row above, it is a label and not a protection, and the skill's instruction to treat the output as data, and not to act on it, change the goal or answer the later messages it counts, is an instruction to a model. In the ordinary skill invocation, the action prints only a line saying a correction is ready on the session page. The terminal presentation guard and its local-process limits are stated under [correction access](docs/security/readings.md#correction-access-and-local-process-trust). The action settles no later message you sent, and edits no goal, except that a press over a goal drafted from your prompt saves that draft, as Check progress does on the page. The Codex reading withholds the level. A session of any other harness gets one line naming its session page and spends nothing. Any harness or shell started inside a Claude Code session inherits that session's id, which names the outer session. Codex started there sets its own `CODEX_THREAD_ID` beside it, and with both set and no `--session` the action refuses and reads nothing; any other harness, or a shell, started under Claude Code has no marker Compass knows, and the action reads, and can spend on, the outer Claude Code session. When the agent invokes the skill on its own, a later reading or summary of the session can include what it printed. [DEC-25](docs/design-reading-a-session.md#owner-ruling-2026-11-06-drift-in-the-session-it-reads) records the ruling. | [Progress check commands and typed consent](docs/security/readings.md#drift-commands-and-typed-consent) owns the spend rule, off switches, typed admission and accepted local-process limits. | `test_terminal_drift.FreeReadTest.test_a_person_in_a_session_reads_only_that_a_correction_is_ready`; `test_terminal_drift.FreeReadTest.test_a_person_reads_that_the_reading_is_a_model_s_and_is_data`; `test_terminal_drift.SpendTest.test_a_person_s_press_is_the_page_s_and_settles_nothing`; `test_terminal_drift.RefusalTest.test_model_calls_paused`; `test_typed_press`, which holds the typed-command check, the once per typed command, the retry after a refused press and the refusal when the store cannot be locked; and `TerminalActionsMatchTheClientTest` as above. All run against a fake board; none drives a real session's agent. |
| The skill's `monitor on` and `monitor off` actions | The command's short result is printed into this session as data. `monitor on` can start the [Live monitor](docs/security/readings.md#the-live-monitor), which sends the session's saved goal and recent turns to its model provider. | Only the person's typed `monitor on` admits an in-session start, once per accepted run; refused admission releases it. `monitor off` stops this terminal holder and spends nothing. | `test_typed_press.MonitorRouteTest` and `test_terminal_monitor_process.ProcessTest` cover admission and holder cleanup. |
| The skill's `goal` action, or `--goal` from a shell | Reads this session's effective goal, provenance, saved revision, outcome lines, binding caveat and page URL. Its output can enter the invoking session's context and transcript and reach that model provider. Starts nothing and calls no model. | Only exact `--goal` without text or flags is pre-approved. Goal writes are outside the skill: text, `--clear` and `--adopt` require an explicit `--session` and terminal stdout before any POST. Clear saves an empty goal and keeps bounded history; adoption rechecks source words, time and revision on the server. This terminal check is an invocation guard; arbitrary local code can still call the loopback API. | `test_terminal_goal.APersonUsesTheirGoal`, `test_documentation.TerminalActionsMatchTheClientTest` |
| The skill's `pause` action, or `--pause-model-calls` from any shell | Sends the page's existing pause request to the selected running dashboard. Starts no dashboard, reads no session and sends no session text. The short acknowledgment can enter the invoking session's context and transcript. Stops every model call that dashboard makes ([the list](compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)). Other processes sharing the permission store refuse later calls; this is not immediate cross-process termination. | No session or typed-command guard is needed to stop spending. Resume stays on the board. A missing dashboard or unconfirmed pause returns a failure. | `test_terminal_client.PauseCommandTest`, `test_live_lease_http.PauseAndShutdown`, `test_http_api.SummaryJobHTTPTest.test_a_person_pausing_from_a_shell_stops_the_running_summary`, `test_reading_jobs.CancelAnAnalysisTest` |
| Put in composer in the Compass plugin for Paseo | When you press, the plugin registers the correction with the board as Copy does, and only after the board confirms it adds the correction to the chosen agent's composer draft on this device. Only you can send it. For Codex the registration starts the same message hold as Copy. | Leave the draft out by skipping the press. You can edit or discard it after insertion. | The [Paseo measurements](docs/design-paseo-plugin.md#what-the-spikes-measured) cover insertion without sending. The board's tests do not exercise the host composer. |
| Keystrokes into a terminal | None. The optional terminal is read-only, and `control` and `input` always refuse. | The terminal's own two flags, which leave it off | `test_interaction_prototype.InteractionPrototypeHTTPTest.test_stale_unregistered_spoofed_and_keyboard_paths_are_refused` |
| The answer to an ask | The option you chose, returned to the session that asked, which wrote the options. This is the only path by which what you do in Compass reaches a running session. | `--no-ask` | `test_http_api.AskEndpointTest.test_the_rollback_switch_answers_503_on_all_four_routes`; an answer outside the asker's options is refused: `test_asks.AskRegistryTest.test_answer_refuses_an_out_of_range_index` |
| The hand-off request | Not built. [Hand-off requests](docs/security/reaching-sessions.md#hand-off-requests-one-verb-into-a-session) states the one shape it may take. | Not applicable | None for the verb itself, because no code sends it. `test_launch_and_send_pins.ThePostRoutesAreTheListedOnesTest` pins the exact set of POST routes, so adding one fails a test and sends its author here. The journey test above adds a check for a Unix-domain socket connection, the path a hand-off would take, on the routes it calls only. |

The same output disclosure applies when an agent runs `--project --session codex:SESSION_ID`
as a shell tool call. The brief becomes part of the invoking session's context and can reach
its model provider. Run the command in your own terminal to keep the output there.

### Drift commands and typed consent

Moved to [docs/security/readings.md](docs/security/readings.md#drift-commands-and-typed-consent).

### Correction access and local-process trust

Moved to [docs/security/readings.md](docs/security/readings.md#correction-access-and-local-process-trust).

### The sample session

Moved to [docs/security/readings.md](docs/security/readings.md#the-sample-session).

### What the tests do not see, and what a live capture would add

Every pin above runs against Compass's own code, with the call that would leave patched or watched.
That is the right tool for "this path is gated", and it cannot see what happens past the gate. It
does not see the Claude Code or Codex CLI once Compass has started one, which opens its own
connections. It does not see a connection made by a dependency below the patched call, and it
attributes nothing to a process.

A live capture would add that: a process and socket trace of one real journey on a running build,
once each for the default run, monitor only, no model, a declined press and a launch-granted run,
with the clipboard read back and the session transcript diffed before and after. It would show
whether the connections a run opens match the tables above. One-second sampling missed all twenty
short connections in a control run, and the machine refused packet capture and DTrace. The recorder
now exists: [the owned-process observer](docs/design-owned-process-observer.md) runs inside the
dashboard's own process tree and needs no privilege. In its control run it recorded every launch and
every connection that independently happened, and none was lost. It sees no further than the
JavaScript layer of a Node or Bun program, and it records only the launch of a native program such as
Codex. The capture itself has not run yet. It still needs a funded allowance for real Claude Code
turns. It will run by hand and not in CI, and its result replaces this paragraph.

## Project reads (Spacedock stage strips)

Moved to [docs/security/integrations.md](docs/security/integrations.md#project-reads-spacedock-stage-strips).

## Saved workflow stage conditions

Moved to [docs/security/integrations.md](docs/security/integrations.md#saved-workflow-stage-conditions).

## Repository git reads (the end-of-session probe)

Moved to [docs/security/repository-reads.md](docs/security/repository-reads.md#repository-git-reads-the-end-of-session-probe).

### The residual: a filter driver can still run, and can still write

Moved to [docs/security/repository-reads.md](docs/security/repository-reads.md#the-residual-a-filter-driver-can-still-run-and-can-still-write).

### The residual: the reading is about the repository, not about the directory

Moved to [docs/security/repository-reads.md](docs/security/repository-reads.md#the-residual-the-reading-is-about-the-repository-not-about-the-directory).

### The committed-file read (project check scripts)

Moved to [docs/security/repository-reads.md](docs/security/repository-reads.md#the-committed-file-read-project-check-scripts).

### The reader's list of check commands

Moved to [docs/security/repository-reads.md](docs/security/repository-reads.md#the-readers-list-of-check-commands).

### Plan settings and source admission

Moved to [docs/security/work-map.md](docs/security/work-map.md#plan-settings-and-source-admission).

### Plan reads of committed files

Moved to [docs/security/work-map.md](docs/security/work-map.md#plan-reads-of-committed-files).

### Plan reads from GitHub

Moved to [docs/security/work-map.md](docs/security/work-map.md#plan-reads-from-github).

<a name="plan-reads-from-a-workspace-tracker"></a>

### Plan reads from Linear

Moved to [docs/security/work-map.md](docs/security/work-map.md#plan-reads-from-linear).

### Published plan fields

Moved to [docs/security/work-map.md](docs/security/work-map.md#published-plan-fields).

<a name="tracker-links"></a>Moved to [docs/security/work-map.md](docs/security/work-map.md#tracker-links).

<a name="plan-session-join"></a>Moved to [docs/security/work-map.md](docs/security/work-map.md#plan-session-join).

### Saved lane states for the session summary

Moved to [docs/security/work-map.md](docs/security/work-map.md#saved-lane-states-for-the-session-summary).

## Reaching a session's terminal (the focus command)

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#reaching-a-sessions-terminal-the-focus-command).

### What runs, exactly

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#what-runs-exactly).

### The named cases, and why the list is this short

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-named-cases-and-why-the-list-is-this-short).

### The target, and what makes it safe to pass

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-target-and-what-makes-it-safe-to-pass).

### The lookup is done at raise time, and an ambiguous answer is not a raise

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-lookup-is-done-at-raise-time-and-an-ambiguous-answer-is-not-a-raise).

### What is never done

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#what-is-never-done).

### What the named case runs

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#what-the-named-case-runs).

### What the command can still cause

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#what-the-command-can-still-cause).

### Who may trigger it

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#who-may-trigger-it).

### What is published, and what is written to disk

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#what-is-published-and-what-is-written-to-disk).

### The off switch

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-off-switch).

### Violation

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#violation).

## Usage quota reads (the quota fetcher)

Moved to [docs/security/outbound-lookups.md](docs/security/outbound-lookups.md#usage-quota-reads-the-quota-fetcher).

## Light harness usage (asking a harness a bounded question)

Moved to [docs/security/model-calls.md](docs/security/model-calls.md#light-harness-usage-asking-a-harness-a-bounded-question).

### Reader-requested permission and rolling budget

Moved to [docs/security/model-calls.md](docs/security/model-calls.md#reader-requested-permission-and-rolling-budget).

### Long analysis

Moved to [docs/security/model-calls.md](docs/security/model-calls.md#long-analysis).

### Observer model calls

Moved to [docs/security/model-calls.md](docs/security/model-calls.md#observer-model-calls).

### Accepted source-recovery and model-accuracy limits, 2026-10-05

Moved to [docs/security/model-calls.md](docs/security/model-calls.md#accepted-source-recovery-and-model-accuracy-limits-2026-10-05).

### Claude Code reading calls

Moved to [docs/security/readings.md](docs/security/readings.md#claude-code-reading-calls).

#### Amended 2026-10-05: Claude reading model baseline

Moved to [docs/security/readings.md](docs/security/readings.md#amended-2026-10-05-claude-reading-model-baseline).

### Tool output in a Claude Code reading

Moved to [docs/security/readings.md](docs/security/readings.md#tool-output-in-a-claude-code-reading).

### Tool output in a Codex reading

Moved to [docs/security/readings.md](docs/security/readings.md#tool-output-in-a-codex-reading).

<a id="analyze-drift-cancel-and-copied-corrections"></a>

### Check progress, Cancel and copied corrections

Moved to [docs/security/readings.md](docs/security/readings.md#check-progress-cancel-and-copied-corrections).

### Pull request CI reads

Moved to [docs/security/readings.md](docs/security/readings.md#pull-request-ci-reads).

### Session summary calls

Moved to [docs/security/readings.md](docs/security/readings.md#session-summary-calls).

### The Live monitor

Moved to [docs/security/readings.md](docs/security/readings.md#the-live-monitor).

### The abstention check

Moved to [docs/security/readings.md](docs/security/readings.md#the-abstention-check).

#### Shared closure allowance, 2026-10-05

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#shared-closure-allowance-2026-10-05).

##### Qualification-first priority, 2026-10-06

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#qualification-first-priority-2026-10-06).

##### Charge-preserving qualification successor, 2026-10-06

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#charge-preserving-qualification-successor-2026-10-06).

##### Login-repaired qualification continuation, 2026-10-07

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#login-repaired-qualification-continuation-2026-10-07).

##### Per-clause qualification continuation, 2026-10-07

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#per-clause-qualification-continuation-2026-10-07).

##### Clause-isolation qualification continuation, 2026-10-07

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#clause-isolation-qualification-continuation-2026-10-07).

##### Conditional-priority qualification measurement, 2026-10-07

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#conditional-priority-qualification-measurement-2026-10-07).

##### One qualified Claude-only browser reading, 2026-10-07

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#one-qualified-claude-only-browser-reading-2026-10-07).

##### Tenth qualification continuation, 2026-10-30

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#tenth-qualification-continuation-2026-10-30).

##### Corrected retry qualification, 2026-10-31

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#corrected-retry-qualification-2026-10-31).

#### Prospective Codex analysis qualification, 2026-11-09

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#prospective-codex-analysis-qualification-2026-11-09).

#### Prospective qualification source cuts, 2026-10-05

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#prospective-qualification-source-cuts-2026-10-05).

#### Reviewed native export intake, 2026-10-06

Moved to [docs/abstention/qualification-authorizations.md](docs/abstention/qualification-authorizations.md#reviewed-native-export-intake-2026-10-06).

### Cockpit dispatch and terminal reads

Moved to [docs/security/integrations.md](docs/security/integrations.md#cockpit-dispatch-and-terminal-reads).

## Antigravity directions (a directions-only transcript read)

Moved to [docs/security/integrations.md](docs/security/integrations.md#antigravity-directions-a-directions-only-transcript-read).

## Off-machine nudges (reaching the operator away from the desk)

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#off-machine-nudges-reaching-the-operator-away-from-the-desk).

## Process lifecycle: written paths, and `/api/shutdown`

Moved to [docs/security/local-state.md](docs/security/local-state.md#process-lifecycle-written-paths-and-apishutdown).

### The status line files

Moved to [docs/security/local-state.md](docs/security/local-state.md#the-status-line-files).

<a id="unasked-readings"></a>

## Unasked checks

Moved to [docs/security/readings.md](docs/security/readings.md#unasked-checks).

## Session ends

Moved to [docs/security/local-state.md](docs/security/local-state.md#session-ends).

## Delivery records

Moved to [docs/security/local-state.md](docs/security/local-state.md#delivery-records).

## Dismissals

Moved to [docs/security/local-state.md](docs/security/local-state.md#dismissals).

## Local history (the session history store)

Moved to [docs/security/local-state.md](docs/security/local-state.md#local-history-the-session-history-store).

## Irreversible actions (hook-side destructive-shape matching)

Moved to [docs/security/local-state.md](docs/security/local-state.md#irreversible-actions-hook-side-destructive-shape-matching).

### What Compass reads of a tool call today, exactly

Moved to [docs/security/local-state.md](docs/security/local-state.md#what-compass-reads-of-a-tool-call-today-exactly).

### The bounds a shape match has to hold to

Moved to [docs/security/local-state.md](docs/security/local-state.md#the-bounds-a-shape-match-has-to-hold-to).

### The envelope has to widen, and one dropped thing has to come back

Moved to [docs/security/local-state.md](docs/security/local-state.md#the-envelope-has-to-widen-and-one-dropped-thing-has-to-come-back).

### Whether a shape identifier may enter the history store

Moved to [docs/security/local-state.md](docs/security/local-state.md#whether-a-shape-identifier-may-enter-the-history-store).

## The ask lane (`ask_operator`)

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-ask-lane-ask_operator).

## Hand-off requests (one verb into a session)

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#hand-off-requests-one-verb-into-a-session).

### One verb, and what makes it one

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#one-verb-and-what-makes-it-one).

### The session's own consent, and what is documented rather than measured

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-sessions-own-consent-and-what-is-documented-rather-than-measured).

### The token, and the path that contains it

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-token-and-the-path-that-contains-it).

### The read this adds, and why `config.py` has to name it

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-read-this-adds-and-why-configpy-has-to-name-it).

### How this relates to Light harness usage, and to the outbound count

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#how-this-relates-to-light-harness-usage-and-to-the-outbound-count).

### Failure is a decline, never a hang

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#failure-is-a-decline-never-a-hang).

### The off switch

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#the-off-switch-1).

### Violation, and what is accepted rather than solved

Moved to [docs/security/reaching-sessions.md](docs/security/reaching-sessions.md#violation-and-what-is-accepted-rather-than-solved).

## Operator-cockpit prototype

Moved to [docs/security/integrations.md](docs/security/integrations.md#operator-cockpit-prototype).

## The Compass plugin for Paseo

Moved to [docs/security/integrations.md](docs/security/integrations.md#the-compass-plugin-for-paseo).

## Published text (credential redaction)

Moved to [docs/security/local-state.md](docs/security/local-state.md#published-text-credential-redaction).

<a id="known-and-accepted-1"></a>

## Known and accepted

The [Compass plugin for Paseo](docs/security/integrations.md#the-compass-plugin-for-paseo) accepts Paseo's pairing as
the trust boundary. When you enable the plugin, all your paired Paseo apps, including phones,
can read goals, quotes, later messages offered for review and correction text over Paseo's
connection. They can save or keep goals,
request checks that send session content to the model provider and spend your daily allowance,
and cancel checks. Pair only apps you trust with those words and actions. The plugin runs
beside the daemon and calls Compass over loopback. Compass sees that local process and cannot
tell which paired app pressed. This works without opening the board's port to the network.

`--host` hands that same access to a network. `--host 0.0.0.0` is the operator
saying the machine's network may read the board, and there is no second gate behind it: everything
the paragraph below grants another account on the machine, a non-default bind grants anything that
can reach the port. Reading `/api/data` is the whole board: every session's titles, prompts and
project paths. Writing is the twenty-five POST routes enabled without terminal registration, `/api/shutdown` and `/api/answer` among them, so a
reachable dashboard can be killed, and a question a session is waiting on can be answered by
somebody other than you. Two of the twenty-five store nothing durable of their own: `POST /api/direction` returns the whole text
of a direction a session's user gave, which `/api/project-context` names by its first sentence, and
`POST /api/correction` returns the goal and outcome lines a reader saved, composed as Steer back's
correction, and, for a claim of the agent's the record contradicts or does not show, that one agent
message's published title of at most 112 characters. Both answer only a loopback peer, or a
reader signed in under `--login-proxy` (below), so a non-default bind alone does not widen them. See the bounds for both under
[Check progress, Cancel and copied corrections](docs/security/readings.md#check-progress-cancel-and-copied-corrections). `POST /api/usage/claude`
also answers only a loopback peer. There is nothing to authenticate with on twenty-three of them, for the reason the
ask-lane paragraph below gives: the page is served as fixed bytes with no per-run secret in them.
Two carry a capability and they are not worth the same. `POST /api/events/<harness>` takes a per-run
token published only in the state file at mode `0600` and never served to the page, so a client
holding only the board cannot post events at all; that boundary survives a non-default bind intact,
and Event ingress below is where it is stated. `POST /api/focus`'s capability buys less: the token is
injected into the served document, so anything that can load the board under a non-default bind can
also ask for a raise, and `/api/data` names which rows would answer it. What that second gate
actually separates is a page from a document navigation and from a local process that never fetched
the board, which is the exposure the focus section states. `POST /api/live-monitor` holds an in-memory lease for a Claude Code session; a terminal start can also adopt a drafted goal into the annotation store and record its disclosure notice after admission succeeds and its terminal receipt exists; it answers only a loopback peer, or a reader signed in under `--login-proxy`, that is not a document navigation, and `start` is the one action that begins to spend.

What the non-default bind does *not* spend is the rebinding defense. The Host and Origin gate widens
to addresses and, only with `--allow-host NAME`, the exact DNS names the operator explicitly
trusts. Under `0.0.0.0`, any address a client could arrive on is admitted as before. Every other
name, including subdomains and suffix matches of an allowed name, stays refused even when its DNS
points at this machine. The `Sec-Fetch-Site` cross-site check runs unchanged. Admission never
resolves a hostname or trusts forwarded headers. The gate cannot tell one remote client from
another. Use `--host` on a network you would hand the transcripts to, reach the dashboard over
`ssh -L`, or put a login proxy in front and block direct access to the Compass port.

The exposure was measured before this narrowing, against a `0.0.0.0` bind: a page on
`http://evil.example:4553` got `/api/data` and every POST route when its DNS pointed at this
machine. Rebinding needs a name to rebind. Refusing untrusted names closes that path while
leaving literal-address access available to an operator opening a remote board.

`--allow-host` is intended for that last setting: an authenticated HTTPS proxy whose public
hostname is the only way to reach a VM. When the proxy runs on the same machine and connects over
loopback, as exe.dev's was measured to
([capture](docs/captures/exe-dev/login-proxy-headers-2026-11-26.jsonl)), keep the default bind:
`--daemon --port 8000 --allow-host board.example.com`. Only a proxy on another machine needs
`--host 0.0.0.0`, which also opens the port on every other interface, including a container
bridge on the same machine.
Repeat the flag for another exact name. Names are case-insensitive and one trailing dot is
stripped; only ASCII DNS labels are accepted (punycode for internationalized names). Invalid
names, IP literals, wildcards and values containing a scheme, path or port are startup errors.
The flag alone changes no listening address. On a loopback bind, the default or any other
address in `127.0.0.0/8`, `::1` or `localhost`, the names are admitted for whatever reaches that
loopback, which is the local proxy and the machine's own processes. A loopback bind admits no
remote address literal. Daemon detach, Windows respawn and automatic starts from terminal
operations retain every name and any explicit bind. Names alone still start on loopback; only an
explicit `--host 0.0.0.0` opens the port to other machines. A read starts nothing, and an existing
dashboard keeps its own configuration.

`--login-proxy exe.dev` with one or more `--allow-user EMAIL` lets a reader that proxy has signed
in run the board's own actions (the loopback-only reader routes below) through an allowed name.
It trusts one header, `X-ExeDev-Email`, and only because the capture shows the proxy replaces any
copy a client sends, in either case, and refuses an unsigned request before it reaches the VM.
That was measured on a private VM. A VM shared with `share set-public` passes unsigned requests
through, and whether the proxy still removes a header a client sends on those was not measured,
so the trust holds only while the VM stays private. Compass cannot tell the two apart: on a public
VM, drop `--login-proxy` and `--allow-user`.
A request qualifies only when all of these hold: the TCP peer is loopback, Host is an allowed name
with an admitted port, the usual named Origin rules pass, `Sec-Fetch-Site` is `same-origin`
(stricter than the loopback rule, because the proxy's sign-in cookie rides a link from another
site, and on a browser without fetch metadata such a link to a GET route would otherwise pass for
the board's own fetch; such a browser can read the board but not run its actions), exactly one user
header is present, and its address, normalized as the flag's own value is, is on the list.
`X-Forwarded-For` and `X-Real-IP` are never read for this, because the capture shows a client's
own values reach Compass unchanged. A peer on any other interface is refused even with a matching
header, because it could have written the header itself. A process on the Compass machine can
send the header too; it already holds every loopback power, so this grants it nothing new. Each
flag needs the others and a missing one is a usage error, so a reader list never sits unenforced.
The list gates only those reader routes. Anyone the proxy lets reach an allowed name, on a private
VM the people it is shared with, can still read `/api/data` and use the other board writes,
`/api/shutdown` and `/api/answer` among them, exactly as the `--host` paragraph above describes for
any allowed name. No other HTTP proxy or tunnel may forward to the Compass port beside the login
proxy: it would also connect from loopback and pass its own remote client's user header through.
Raising a terminal window, the terminal interaction and the status line's quota receipt stay
direct loopback only, and model spending keeps its own consent, pause and daily limits.

For an allowed name, Host may omit the port or explicitly use the listening port, 80 or 443.
Ports in named Host and Origin authorities must be nonzero decimal numbers without leading
zeros. Every method except GET and HEAD requires an Origin header; a Referer does not replace
it. GET and HEAD may omit Origin. When supplied, Origin must contain only a scheme and authority
(no userinfo, path, query or fragment) and name the same allowed host. HTTPS admits port 443,
explicit or omitted, regardless of Compass's listening port. HTTP admits only an explicit
listening port for direct access, and refuses port 80 even if Compass listens there. Other
scheme and port combinations are refused. An explicit Host port must match the admitted Origin
port; an omitted Host port uses that Origin's port. This admits
`Host: board.example.com` with
`Origin: https://board.example.com` when Compass listens on 8000, without trusting
another service on a different port of the same name. Capability tokens and model consent are
unchanged by an allowed name.

For an IP literal or loopback Host, a supplied Origin must be `http`, carry only a scheme and
authority, and name the same host and port as Host, and that port must be the listening port.
`localhost` and `127.0.0.1` are different origins to a browser, so an Origin that spells the host
differently from Host is refused, and under `--host 0.0.0.0` an Origin on another admitted
address is refused as another site's page. A direct loopback POST whose Origin equals its loopback
Host but names a different port remains refused with 403. Its JSON body carries the reason
`tunnel-port-mismatch` and says "For an ssh -L tunnel, the local port must match the Compass server's
port." The board shows that instruction after any action receives this refusal. This diagnoses the
same-port rule; it does not relax it for tunnels.

Every GET and POST must carry exactly one Host header and at most one each of Origin,
`Sec-Fetch-Site`, `Sec-Fetch-Mode` and `Sec-Fetch-Dest`, none of them a comma-joined list. A
repeated or combined value is refused with 403 on every bind, with or without `--allow-host`,
because the gate reads the first copy and a proxy may act on the last. A header line the parser
cannot read, such as one with whitespace before its colon, is refused with 400 and the connection
closed, because the parser stops there and every header after it would go unseen.

Reading POST routes refuse navigation and non-loopback or forwarded requests with 403 before
checking body size, JSON validity or reading availability. Those refusals disclose neither the
body's validity nor whether readings are enabled.

A loopback-only POST the page can press (Summarize and its cancel and delete, Check progress and its
cancel and discard, opening a later direction's whole text, corrections, Find goal, the Live
monitor, saving Settings) and the Claude quota receipt answer a non-loopback or forwarded request
with JSON reason `loopback-only` and one fixed sentence: the action works only on the computer
running Compass or through an ssh -L tunnel to it. The refusal is sent at the same point the bare
403 was, before the body is read, and echoes no header, so it discloses only what this section
already states. A document navigation, or a direct loopback request refused for its fetch
metadata, still gets a bare 403. The page shows its own copy of the sentence and never the body's.

Loopback-only routes require both a loopback TCP peer and a loopback Host authority: a
`LOCAL_HOSTS` name (`localhost`, `127.0.0.1`, `::1`) or a loopback IP. An allowed DNS name never
grants those powers, even when a local reverse proxy connects from `127.0.0.1`, except that the
reader routes also admit a signed-in reader under `--login-proxy` and `--allow-user`, as above.
Apart from that reader, they refuse any request carrying `Forwarded`, `Via`, `X-Real-IP` or any
`X-Forwarded-*` header, whatever its peer and Host, so a proxied request never reaches them.
Compass reads those headers only to refuse; it never infers identity or authentication from them.
The one identity it reads is the measured login proxy's user header, as above. The hook forwarders' destinations remain
loopback-only.

A reverse proxy in front of `--allow-host` must forward the client's exact Host: the allowed name
as the one Host header, never rewritten to a loopback authority and never added beside the
client's own. A proxy that rewrites Host to `127.0.0.1` and strips its own forwarding headers is
indistinguishable from a local process and passes the loopback-only checks, which is the
local-process exposure stated below, now reachable through the proxy.

An absolute-form request-target with an authority must match Host after the same normalization,
including case, one trailing DNS dot and the port. A mismatch is refused with the existing 403
response before routing, for GET and POST alike; other methods have no route. This is an
admission refusal, like an untrusted Host, rather than a separate request-parser error.

Every POST needs one `Content-Length` header with the byte count in decimal digits, even on
the first request. Use `Content-Length: 0` for an empty body. Compass refuses a POST carrying
`Transfer-Encoding` with 501 before routing and closes the connection. Otherwise, a missing,
repeated or malformed length gets a 400, even when the lengths agree. If Compass starts reading
an admitted body and the sender ends it early, Compass returns 400 even if the bytes received
form valid JSON. In each case Compass closes the connection without applying the action.

The listener requests a backlog of 256 pending connections to absorb hook bursts.
The operating system may cap it. This is separate from active
handlers. Every accepted connection holds a handler thread, so the server serves at most 64 at once and answers the next with a 503 carrying `Retry-After: 1` and
closes it rather than queuing it. The MCP server's poll and the `--status`, `--stop` and terminal
health probes wait that refusal out within their own timeouts rather than reading it as an answer;
a probe that never gets past it says the dashboard is busy and stops nothing. The terminal Live
monitor's start request waits it out too, and says the dashboard is busy rather than that the
start was refused. Its stop request is sent even when the probe met the cap, and when no slot
frees in time `--monitor off` says the dashboard was not told and may still show Live monitor on
until it notices. The page's Live monitor start and beats send again a few times and then show
the dashboard as unreachable. The terminal Live monitor
holder's heartbeat and the tmux interaction client's lease renewal wait it out too, so a
busy dashboard does not end a lease: the holder counts it against its failure budget, and the pane
client keeps trying until its lease would have lapsed. A connection that sends nothing for 10
seconds, or stops partway through its request for as long, is closed and its slot returned. The
10 seconds bound each wait on the socket, and the whole request (its request line, headers and
any body) must arrive within 30 seconds of accepting the connection, so a peer that
sends a byte inside every wait is closed at 30 seconds and its slot returned. The 30 seconds bound
reading the request only: an event stream, the terminal socket and an ask poll's hold all begin
after it. Responses are written 64 KiB at a time, so the same 10 seconds bound each slice rather
than the whole page, and a slow reader still receives all of it while one that stops reading is
dropped. Anything that can reach the port can still fill the 64 slots, and by opening a new
connection as each one is returned it can keep the board unavailable for as long as it keeps
connecting; like the local-process exposure below, that is accepted rather than defended.

The [Compass plugin for Paseo](docs/design-paseo-plugin.md#one-connection-per-action)
needs the same socket from its first health check through its write. A different process
could take the port between the two. The plugin asks for reuse on each direct loopback request with
`X-Compass-Client: paseo` and `Connection: keep-alive`. Any local process can send those
headers. They grant no access. The board checks admission again on every request.
Browser requests still close after one response, so the browser's six connections per
origin work as before.

At most eight of the 64 handlers can keep a connection for another request. At that limit
the board answers the next request and closes its socket. A local process can hold all
eight connections by sending requests often enough, and the plugin refuses writes until
a slot opens. Each reply that permits reuse carries the exact `Content-Length`. The board
waits five seconds for the next request to start. Its first byte starts a fresh 30-second
deadline for the request line, headers and body together.

An allowed name is a trust grant, not authentication. Whoever controls its DNS and web content
could serve a hostile page on that name and then rebind it to Compass; that exact name has been
exempted from the name-based rebinding defense. Trust only names you control or a proxy operator
you trust, and keep the login proxy and the restriction on direct port access in place. Other
names remain blocked, so this exception does not grant an attacker an arbitrary name to rebind.

Loopback is not a per-user boundary. Any other account on the same machine can `GET /api/data` and
read every session's titles and prompts, or forge a `POST /api/notify`. The Host, `Sec-Fetch` and
Origin checks defeat browser-based DNS rebinding, but they do not defeat a local process. This
matters more on a shared Linux host than on a personal laptop. Please report a *bypass* of the checks
that do exist. The absence of per-user isolation is documented here rather than treated as a new
finding.

A browser will not frame the board, and the header that stops it is narrower than it looks. Every
response the server composes carries `Content-Security-Policy: frame-ancestors 'none'; object-src 'none'; base-uri 'none'`, with the
three exceptions named below, because the request gate does not close framing on its own: every port
on this machine is the same site, so a page served from another local port frames the board under a
`same-site` label that never reaches the cross-site check, and a frame navigation carries no `Origin`
for the check below it. That is worth closing because the served document holds the focus capability,
so a framed board is one lured click from raising a terminal, and `/api/data` names which rows would
answer. The attack it stops is blind: the framer cannot read the frame, since a fetch from another
local port carries an `Origin` and is refused, and no `Access-Control-Allow-Origin` is ever sent, so
the framer must guess that a question is outstanding and where its control landed.

What the header does not buy is the local-process exposure above. A local process the attacker
controls can open a socket to the port carrying no `Origin` and no `Sec-Fetch` headers at all, pass
every check, and answer or raise directly. `frame-ancestors` is not a defense against that attacker
and does not narrow what this section already accepts. The one case it does defend is a loopback page
whose process the attacker does not control: a stored cross-site scripting flaw, or an
HTML-rendering endpoint, in some other local development server the operator already runs. It is
delivered as a header rather than in the document because CSP ignores `frame-ancestors` in a
`<meta http-equiv>`. The other two directives forbid embedded objects and base-URL rewriting.
The page uses neither. There is no `default-src` or other fetch restriction: the script, stylesheet
and fonts use `data:` URLs, and the optional terminal loads same-origin assets. Those two terminal
requests carry SHA-384 subresource integrity derived from the vendored bytes at build time. The
server also checks each requested asset against the SHA-256 record in `web/vendor/SOURCES.txt`
and refuses changed bytes. Three responses are outside it, deliberately, and none of them is a page: `/api/stream` writes its own headers and an event stream
has nothing to click; a `send_error` body is the standard library's error template, which carries no
control and no capability; and the `204` a poll of `/api/ask/<id>` returns while no answer has
arrived carries no body at all, so a frame navigated to it renders nothing. The stream and that poll
are both reachable from a frame on the same terms the board is, because each route takes the plain
local check.

A reading spends the reader's own capacity, and any local process that can reach the port can spend
it. `POST /api/reading` carries no capability token. The precedent is the quota fetch rather than the
event ingress: the harm is a side effect on the operator's Codex balance rather than a forged claim
about a session, and what holds it is the same-origin check and the refusal of a document
navigation, neither of which a local process sends headers for. A local process can grant the
remembered answer too, and can start a call without a prior Allow. A Claude Code reading
sends checks only where Compass names the configured destination, with its notice. The rolling cap of 100 attempts across tabs and processes bounds that
exposure. One reading per session may be in flight, and the explicit model off switch refuses all
calls. The
route reads nothing back to the caller beyond the job it started or found running, which the payload
already publishes: an unknown session answers 200 with no job, never a 404, so the route tells a
caller nothing about which sessions exist that `GET /api/data` does not. The same local process can
cancel an analysis through `POST /api/reading/cancel` and spend an attempt; the Cancel paragraph
above states it.

Having nothing to click is not the whole question for those two, because both hold a socket open,
and that half was measured on 2026-09-07 in Chrome. Eight frames pointed at `/api/stream` from a
page on another loopback port took **six** sockets, not eight: a browser caps concurrent HTTP/1.1
connections per origin at six, so the eight-slot stream budget was never drained and a seventh
client still received a 200. `stream_max_clients` sitting above the browser's six is why, and the
reason it was chosen that way is recorded beside it in `config`. What the six frames did drain was
Chrome's own connection pool for that origin, and the board then would not load at all in the same
browser: the navigation sat pending and committed the instant the frames were removed. So the
resource a framed long-lived route can deny is the browser's, not this server's, and the server
cannot arbitrate it.

Both routes therefore refuse a frame navigation outright, on `Sec-Fetch-Dest`, which the same
measurement confirmed a framed request carries: `iframe`, alongside `Sec-Fetch-Site: same-site` and
no `Origin` at all, which is how such a request passed the checks above. That buys one thing, which
is that the request is refused before it can hold a socket rather than holding one for as long as
the framer likes. It is worth exactly what `frame-ancestors` is worth and no more, and for the same
reason stated above: a local process the attacker controls sends no `Sec-Fetch` headers at all. A
`curl` caller sends none either and is unaffected, since the refusal fires only on a header a
browser sets.

Event ingress is the exception, and it is narrow. `POST /api/events/<harness>` requires a per-run
capability, because a general lifecycle overlay is more powerful than the side state `/api/notify`
sets: a forged `session_ended` can suppress a permission alert, and a looped `turn_started` can mask
a blocked session. The server generates one secret per process, derives one token per harness from
it, and publishes only the derived tokens in the state file, opened `0600` with the mode in the
`open` call so the token is never briefly world-readable. A token from one adapter cannot post as
another harness, and a token recovered from an old state file is useless against the next run. The
comparison is constant-time.

What that does **not** buy: the file mode is advisory, exactly as the state directory's `0700` is.
It does not apply to a directory that already exists, Windows ignores it, and root reads it either
way. Any process running as the same user can read the token and post events, and that stays inside
the trust boundary for the same reason the rest of this section does, since such a process can read
the user's secret material directly. An overlay may also only ever patch a row a collector produced;
it can never create or delete one, and it can only write these ten fields: `state`,
`state_detail`, `active`, `blocked_since`, `wait_unconfirmed` (whether a repeating-source wait
exceeded its evidence lease), `acquisition`, `finished_at` (the stamp of the turn's last
observed stop), `ended_at` (the stamp of the session id's own end), and `dirty` with `changed` (the
end-of-session git reading). `--no-events` turns the whole path off for a run.

The event envelope is allowlisted at both ends. Each adapter builds the fifteen permitted fields
one at a time across the ordinary and command-report variants; no variant carries all fifteen.
The prompt, the tool input and the tool output stay dropped in the hook and never reach a socket.
That is the hook: the bounded tool output a Claude Code transcript recorded is a separate read,
governed by [Tool output in a Claude Code reading](docs/security/readings.md#tool-output-in-a-claude-code-reading).
Ordinary lifecycle envelopes still drop the tool name. Command reports carry only the six fields
listed in Irreversible actions above, with an allowlisted tool name and pattern identifier.
The server validates independently because a hook's output is untrusted. Ordinary `cwd` and
`transcript_path` matching hints are never echoed to `/api/data`; command reports carry neither.
`statusline_hook.py` shapes `/api/usage` down to the `quota` block alone.
The count here, `config.py`'s reason for `event_body_cap_bytes`, and `events.ALLOWED_FIELDS`
move together; `test_documentation.EventEnvelopeEnumerationTest` binds both prose counts.

One published field is derived from a transcript filename, and the sentence above is the one it has
to be read against. `resume_id` carries the session id a harness's own CLI takes to re-enter that
session, so the board can hand a reader the command rather than the hunt. It is the transcript's
stem alone. Claude normally publishes the first eight characters as its `sid`. If a prefix
collision would hide workers or tasks, Compass can use the whole stem for the additional row.
The value comes from the filename. Two harnesses fill it, Claude Code and Codex, and the other
eight publish `null`, which is what stops the page offering a command nobody has verified.

The value is checked against `^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$` before it is published and again in
the page before a command is built from it, and that grammar is the guard rather than any quoting:
this is the one string on the board that becomes a shell command in the reader's own terminal, and it
is read off a filename in a store the harness owns. Two shapes are refused, and quoting would have
covered only the first. A token a shell would split, or one carrying a separator, substitution or
newline, is dropped and the row shows no control. So is a token starting with `-`: a shell reads that
as one word, but the CLI reads it as a flag. `claude --resume` takes an optional value and therefore
never consumes a `-`-leading token, and both harnesses ship a valueless flag that turns their
permission checks off, so a transcript named `--dangerously-skip-permissions.jsonl` would otherwise
reach the clipboard as a permission bypass with the session id dropped. Publishing a value that fails
that grammar, or building a command from one, is a security bug.

The ask lane inherits the loopback exposure above, and it is the first place where that exposure
reaches beyond what a reader sees. Any local process that can reach the port can answer a question a
session is waiting on. Two things keep this narrow rather than solved. An answer selects an option by
index from a list the asking agent wrote, so a forgery cannot introduce text into an agent's context,
only choose badly among choices the agent already offered. And a session is only ever waiting because
it asked, so there is no question to answer unless an agent raised one. A per-reader
authentication would be the real fix, and it is not available: the dashboard page is served as fixed
bytes with no per-run secret in it, and a local process could read such a secret anyway.

A question's attribution is unverified, and this is the second half of that exposure. `harness`,
`session_id` and `project` are taken from the registration body and bounded, and nothing checks that
the named session exists or that the caller is it, so any local process that can reach the port can
put a card on the board that reads as coming from a specific session in a specific repository. Two
things bound the damage. The card is its own band and touches no collector-measured session state, so
a forged attribution cannot alter a row, a state, a count or a dismissal
([`docs/design-ask-lane.md`](docs/design-ask-lane.md#a-4-an-outstanding-question-is-its-own-band-not-a-row-in-sessions)
records why the band is separate); and answering the card still
only selects among options its own registrant wrote, so the forger gains nothing from being answered.
What a forgery does buy is plausibility, at the one place in the dashboard where a reader makes a
decision, which is why it is named here rather than left implicit in the loopback paragraph above. That
plausibility now reaches a reader with no tab open, because the question also raises a notification. The
title renders the display label of the harness key the registration claimed, and neither the key nor the
claim is verified. A registration that inherits or forges the harness environment variable titles the
banner with that harness. What the registry lookup does buy is that the title is a name the registry
carries or nothing at all, so an agent-authored string, bounded only by the option cap, cannot reach it, and an
unattributable question is announced as "An agent" rather than under a borrowed name.
Verifying it would need a per-session secret that the sessions do not have and that the loopback
boundary could not keep.

`--diagnose` runs the same collection a served page does, so unless `--no-git` is given it may run the
read-only `git` commands of [the committed-file read](docs/security/repository-reads.md#the-committed-file-read-project-check-scripts)
for a Claude Code session's project. It still writes nothing and transmits nothing.

`--diagnose` output is sensitive. It prints the home directory, the interpreter path, the *values* of
the store relocation variables, every candidate store path, and per-path read errors. A recorded
store error may include a store or prompt excerpt, even when SQLite raised it. The shared formatter
keeps the exception type plus at most 1,024 Unicode characters of its message, including
`... [truncated]` when clipped; clipping does not redact sensitive content. Nothing is transmitted,
but redact it before pasting it into a public issue.

## Dependency checks

Moved to [docs/security/repository-ci.md](docs/security/repository-ci.md#dependency-checks).

## Release workflow (the deploy key)

Moved to [docs/security/repository-ci.md](docs/security/repository-ci.md#release-workflow-the-deploy-key).

## Merge queue re-queue (the queue token)

Moved to [docs/security/repository-ci.md](docs/security/repository-ci.md#merge-queue-re-queue-the-queue-token).

## Reporting a vulnerability

Please do not open a public issue for security problems. Instead:

- Use [GitHub private vulnerability reporting](https://github.com/spacedock-dev/compass/security/advisories/new), or
- Email dev@reccehq.com with a description and reproduction steps.

You can expect an acknowledgment within a few days. Please allow time for a fix to land and release before public disclosure.

## Supported versions

Only the latest released version of the plugin receives security fixes.
