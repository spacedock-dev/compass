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

- [Scope](#scope)
- [Launcher parent declarations and group labels](#launcher-parent-declarations-and-group-labels)
- [Find goal](#find-goal)
- [Daily update checks](#daily-update-checks)
- [What launches and what sends](#what-launches-and-what-sends)
- [Project reads (Spacedock stage strips)](#project-reads-spacedock-stage-strips)
- [Saved workflow stage conditions](#saved-workflow-stage-conditions)
- [Repository git reads (the end-of-session probe)](#repository-git-reads-the-end-of-session-probe)
- [Reaching a session's terminal (the focus command)](#reaching-a-sessions-terminal-the-focus-command)
- [Usage quota reads (the quota fetcher)](#usage-quota-reads-the-quota-fetcher)
- [Light harness usage (asking a harness a bounded question)](#light-harness-usage-asking-a-harness-a-bounded-question)
- [Antigravity directions (a directions-only transcript read)](#antigravity-directions-a-directions-only-transcript-read)
- [Off-machine nudges (reaching the operator away from the desk)](#off-machine-nudges-reaching-the-operator-away-from-the-desk)
- [Process lifecycle: written paths, and `/api/shutdown`](#process-lifecycle-written-paths-and-apishutdown)
- [Unasked checks](#unasked-checks)
- [Session ends](#session-ends)
- [Delivery records](#delivery-records)
- [Dismissals](#dismissals)
- [Local history (the session history store)](#local-history-the-session-history-store)
- [Irreversible actions (hook-side destructive-shape matching)](#irreversible-actions-hook-side-destructive-shape-matching)
- [The ask lane (`ask_operator`)](#the-ask-lane-ask_operator)
- [Hand-off requests (one verb into a session)](#hand-off-requests-one-verb-into-a-session)
- [Operator-cockpit prototype](#operator-cockpit-prototype)
- [The Compass plugin for Paseo](#the-compass-plugin-for-paseo)
- [Published text (credential redaction)](#published-text-credential-redaction)
- [Known and accepted](#known-and-accepted)
- [Dependency checks](#dependency-checks)
- [Release workflow (the deploy key)](#release-workflow-the-deploy-key)
- [Merge queue re-queue (the queue token)](#merge-queue-re-queue-the-queue-token)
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
[Observer model calls](#observer-model-calls) states its bounds;
[Light harness usage](#light-harness-usage-asking-a-harness-a-bounded-question) states the notice rule.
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
windows described in [Usage quota reads](#usage-quota-reads-the-quota-fetcher) and nothing else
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
   spacedock.md, described in [Daily update checks](#daily-update-checks). It is on by default;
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
   [launcher parent claims](#launcher-parent-declarations-and-group-labels) in Compass's own stores.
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
   annotation. Each row has a time in Unix seconds and one outcome from a fixed list.
   It can record a level, Can't tell, failure or a discarded result. It contains no session
   text, model output, error messages or identifiers. The list stays out of model requests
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
   on annotations Compass can match. A reading and its earlier departures have no fourteen-day
   expiry. Compass evicts them with the annotation, oldest save first at the session count above. The fourth disk writer, `POST /api/tripwire`, saves, rearms or removes
   workflow stage conditions in Compass's own store; [Saved workflow stage conditions](#saved-workflow-stage-conditions)
   owns its bounds. The fifth, `POST /api/reading/cancel`, marks the running analysis cancelled,
   rewrites its recovery marker under the state directory, and kills its CLI's process group; the
   cancelled outcome it causes is written by the analysis's own job, into the same annotation entry
   `POST /api/reading` writes. The sixth, `POST /api/correction/copied`, registers the digest of a Claude Code
   correction or a Codex hold window in its local store. [Check progress,
   Cancel and copied corrections](#check-progress-cancel-and-copied-corrections) owns its bounds.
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
   assert `press` and `observer_model`. [Find goal](#find-goal) owns what it sends and what it keeps.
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
   [long-analysis contract](#long-analysis) owns its uncertainty and retirement checks. The separate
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
   route to remove saved intent. [Session summary calls](#session-summary-calls) owns model-call bounds;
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
   collection may rewrite `semantic-work-history.json` as any collection does. [Check progress, Cancel and copied corrections](#check-progress-cancel-and-copied-corrections)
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
   [direction review](#check-progress-cancel-and-copied-corrections). A clipped message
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
[plan source admission](#plan-settings-and-source-admission) (however the path was derived),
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

A launcher may set `COMPASS_PARENT_SESSION=HARNESS:SESSION_ID` on a child. Only SessionStart
forwards the claim, through the existing capability-protected event route. The standalone
forwarder accepts only its known harness tokens and a bounded UUID (or Claude's eight-character
published key). The server validates it again and resolves it only against rows this board
already publishes. Unknown parents, self-links and cycle members publish `not_linked`. No
parent is inferred from timing, folders, titles or process ancestry. A resume without the variable
keeps the earlier declaration.

A declaration carries exactly the trust of the existing per-harness event capability. The
envelope's session ID selects the session whose parent claim is stored; the capability
does not independently authenticate that session.
A holder can already submit lifecycle events naming other sessions of that harness.

Binding each lifecycle event to the session that sends it, with a per-session token minted at
SessionStart, was considered and declined on 2026-11-16. Hooks run as separate short processes,
so the token would have to be kept in a file under the Compass state home, readable by the same
user who can already read the harness capability. It would stop no process that cannot already
forge events, and it would cost a token store in every adapter plus lost events for any session
that started before the dashboard. The boundary stays as stated above: one user's own processes,
per harness. [The design record](docs/design-declared-sessions.md#binding-events-to-a-session-declined)
lists the cost per adapter.

Claims persist in `declared-parents/claims.json` under the Compass state home, with an owner-only
directory and atomic owner-only writes, a stable file lock, a 512-session cap and a 256 KiB byte cap.
The schema, identities and timestamps are validated on reload. Original retention timestamps
survive restart; loading cannot renew a working deadline. Once current visibility is known,
absent claims expire after the configured activity window without an event. Visible claims remain
until they leave that window and expire. A corrupt, unreadable or unsafe store is refused rather
than overwritten. Failed writes are diagnosed; received claims remain authoritative in memory
until expiry, replacement or a later write saves them. Event and collection writes retry them,
but claims still pending may be lost on restart. `--no-events` neither loads nor saves claims.
`--forget` removes them while preserving user-authored groups. Persistence cannot recover
SessionStart events never received, including claims lost before upgrading from the memory-only
implementation.

A forged or mistaken link can nest one of the user's own rows under another and hold an otherwise
idle parent Working while a linked child works. The hold ends when the child is idle, finished or
ended, or its last activity passes the existing tool-in-flight ceiling (900 seconds by default).
It cannot override a parent's input wait or observed session end. With several working children,
`waiting_on_child` names the most recently active, breaking ties by ascending harness and session
id. A chain cannot extend the underlying child's deadline.

The declaration cannot read the parent's transcript, change its goal, inherit its goal or alter
any drift reading. It grants no model access and makes no outbound network request; the hook
only forwards the bounded claim to the existing IPv4 loopback listener. It never becomes model
input or history. All reading, context, drift and Live inputs retain the parent's native state,
activity and detail;
a display hold cannot change their facts, observer membership, completion scope or cache inputs.
The browser restores that same native view before deriving reading wording, completion facts,
final results and evidence of the parent's own activity. Row state and navigation retain the
Waiting on child presentation.
UUID hex matching ignores case. A full Claude UUID must also match a row's full resume identity
when present; ambiguous canonical identities are refused. A prefix alone retains the board's
existing shorter-identity boundary.

`POST /api/annotate` also accepts a local display `group`, at most 40 characters before masking.
It uses the existing annotation availability and HTTP admission guards, type checks before masking, applies the annotation
unsafe-character and credential rules, and stores the label beside intent without changing an
intent revision, goal or reading window. Group-only entries have lower retention priority than
entries with intent; a label save that would evict another session's goal or reading is refused
at either the session or byte cap. An empty string clears the own label. Without one, a
linked child inherits the nearest labelled ancestor's group. Labels never enter drift, summary,
Live monitor or other model prompts and cause no outbound request. `--set-group` provides the
same write to launcher scripts and prints only a save receipt. `--no-annotations` refuses writes
with 503 and reads no saved labels, so there is no parent group to inherit in that run. These
local display fields are excluded from observation history.

## Find goal

`POST /api/goal/find` reads the prompts a reader typed in one Claude Code or Codex session and
answers a goal, or nothing. It runs only on a press of Find goal, one call per press, and a second
press while one runs is refused with 409 rather than charged again.

- It sends the session's own person-authored prompts and nothing else: not an agent message, not
  tool output, not a correction Compass wrote and the reader copied. Each prompt is masked by named
  form and folded as a chosen goal is, then at most 40 of them (the first five and the latest) and
  24,000 characters go in one message, with the rules and a boundary no prompt can close.
- The receiver is the route Check progress names for that harness. A press names the provider and, for
  Claude Code, the model the page drew, and a mismatch answers 409 before any call.
- Every refusal that can be known without the model comes before the prompts are read: the
  startup off switch, the stored pause, a spent day, a lured request. The charge is taken at the
  model seam, the same reservation Check progress uses, so a press that runs counts against the same
  rolling cap whether or not it finds a goal. A press with no prompts, or with the CLI missing,
  sends nothing and is not charged.
- A goal is shown only if it passes three mechanical rules: the model quotes the prompt words it
  comes from, each quote is verbatim (whitespace aside) in the prompt it names as Compass sent it,
  and the model calls the goal clear, asked in end-state wording matching a reading's. A paraphrase, a quote
  under the wrong prompt number, a goal too long for the Goal field and a reply of the wrong shape
  are dropped.
- The answer is held as words in the Goal field and is stored nowhere. Nothing is written into the
  session, and nothing is saved until the reader presses Save goal.
- The accepted limit: the third rule is the model's own judgement, carried in the same call, so a
  goal a later analysis would call too vague can still be shown. The quotes are what the reader
  checks it against.

## Daily update checks

The dashboard server's background release lookup is on by default. It runs after server startup
and on the first tick after each UTC midnight. No hook sends the request, and startup does not wait for it. An unreachable
source shows no error. The UTC attempt day is saved atomically before sending, under an OS lock
shared by servers using the same Compass home. A failed check is not retried that day. If the
attempt cannot be saved or locked, or an existing attempt history is unreadable or invalid, nothing
is sent. The last successful answer and its time are
kept separately from the attempt day in `compass-update-check.json` for the version notice.

When the dashboard starts, its launcher prints a newer stable version from that saved answer to
stdout, once startup succeeds. The hint never goes into the daemon log. It reads only the local
cache; it adds no request and does not wait for the background check. The terminal reads the saved
answer once per successful start; the dashboard shows later answers on its next refresh. Both off
switches below also suppress the terminal hint. Short operations such as `--version`, `--status`
and `--footer` print no update hint.

The request is exactly:

```text
GET https://spacedock.md/latest-release/compass
User-Agent: compass/<version> (<os>; <arch>[; ci][; internal])
```

`version` is the installed Compass version without a leading `v`, or `unknown` when unavailable
or invalid. There is no query string. `os` is `darwin`, `linux`, `windows`, `freebsd` or `unknown`; `arch` is `arm64`, `amd64` or `unknown`.
The `; internal` token appears only when the saved internal flag is on or `SPACEDOCK_INTERNAL=1`;
a development build alone is not internal. `--internal` shows the effective marker and `--internal on` or
`--internal off` saves it in `compass-internal.json` in the Compass home. The environment override
still applies when the saved flag is off.

Only when `CI`, trimmed of ASCII whitespace and ASCII case-folded, is `1`, `true`, `yes` or `on`,
the User-Agent also carries `; ci`, before `; internal` if both apply. This is the only header
Compass sets, beyond the standard headers urllib adds. There is no identifier, session content or
other counting field, and no separate counting request. The client uses Python's standard-library
urllib, ignores proxy settings, refuses non-HTTPS targets and follows no redirect, including a redirect to HTTPS.
A five-second whole-exchange deadline covers DNS, connection, headers and body. A timed-out DNS
lookup cannot start a connection later.

Use `--no-update-check` or turn off **Look for new versions once a day** in Settings to stop
this request. The saved preference persists across restarts in `compass-settings.json`, for a
server started by any harness. Unreadable or damaged saved preferences also stop checks; absent preferences
use the build default. The CLI flag also reaches a daemon started automatically by `--drift`.
No environment variable turns the check off. Dismissing the dashboard's version notice is
remembered for that version in browser storage; it does not turn checks off.

The route counts the lookup itself, deriving counting fields from the User-Agent; it ignores
all query parameters except its existing `prerelease=1` selector. Compass uses the stable plain URL.
spacedock.md counts each lookup in PostHog without sending it an IP address. It also counts it in
Plausible with the caller's IP address and user agent. Plausible does not store the address or user
agent, but uses them for a daily visitor hash and derives approximate location from the address.
Checks carrying the `; ci` User-Agent token are not counted. The
[install-tracking record](docs/design-install-tracking.md#what-the-route-does-with-a-lookup)
explains the counting and its limits.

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
| Daily release lookup | Only a descriptive User-Agent to spacedock.md beyond urllib's standard headers; the route counts the lookup itself. On by default. No session content. [Daily update checks](#daily-update-checks) names the fields and onward counting. | `--no-update-check` or switch off Look for new versions once a day in Settings | `test_update_check.DailyCheckTest.test_either_off_switch_sends_nothing`, `test_update_check.LocalTransportTest.test_a_redirect_is_never_followed` |
| Reach nudge | Two counts, to an endpoint you configure. Nothing is sent without one. | `--no-reach` | `test_reach.ReachNudgeTest.test_no_reach_flag_never_attempts_post`, `test_reach.ReachNudgeTest.test_no_reach_switch_disables_url_resolution` |
| A press for a reading, an unasked check | Session content, through the Claude Code or Codex CLI that Compass starts as a supervised child. With a session summary, one of the two paths that can send what you wrote off the machine. | `--no-observer-model` or its alias `--no-harness-usage`, which overrides `--unasked-readings`, and Pause all AI use | `test_launch_and_send_pins.APressUnderTheModelRefusalLaunchesNothingTest` (a press starts no process and opens no connection); `test_http_api.ReadingRouteTest.test_every_closed_gate_refuses_before_the_model_is_reached`; `test_unasked.TheSwitchIsTheWholeGateTest.test_the_off_switch_refuses_the_lane`; every caller goes through the one runner: `test_observer.SupervisedModelCallTest.test_every_model_caller_defaults_to_the_supervised_runner` |
| A press on Find goal | The prompts you typed in one session, masked and bounded, through the Claude Code or Codex CLI that Compass starts as a supervised child. Nothing from the agent, no tool output and no correction Compass wrote. The answer is stored nowhere. | `--no-observer-model`, the stored pause (Pause all AI use) and the rolling cap, all checked before the prompts are read | `test_goal_find.FindGoalRouteTest.test_nothing_runs_without_a_press`, `test_goal_find.FindGoalRouteTest.test_nothing_runs_while_model_calls_are_paused`, `test_goal_find.FindGoalRouteTest.test_a_spent_day_refuses_before_the_model_and_a_press_counts_against_it` |
| An optional goal summary | A Codex goal call, on by default for a focused refresh with a notice. | The same refusal | `test_documentation.LightHarnessUsageContractDocumentationTest.test_the_observer_pathway_defaults_on_and_has_both_rollback_spellings` checks that the switch reaches the configuration. None runs a goal summary with a process patched to raise, so that half rests on the shared runner above. |
| A session summary, on open of a finished session or on a press | Session content, through the Claude Code CLI that Compass starts as a supervised child, under its own grant and rolling cap. [Session summary calls](#session-summary-calls) owns what it sends. | The same refusal, Pause all AI use, and Turn off summaries | `test_summary_jobs.SummaryJobTest.test_summary_off_makes_no_call_until_on_and_no_model_switch_always_refuses`; `test_summary_jobs.SummaryJobTest.test_readings_off_refuses_summary_start_and_stops_a_running_job`; `test_summary_jobs.SummaryGrantTest.test_run_disabled_refuses_summary_charge` |
| The model-free live estimate, the Live monitor's fallback level | Nothing. It is computed from checks and file paths, with no model, and writes nothing. It can read a project's committed check scripts through supervised `git`. On macOS and Linux the supervisor checks the Git process group with `ps`. A recorded CI poll can also trigger the two fixed identity `git` commands (`rev-parse HEAD`, `config --get remote.origin.url`). | `--no-git` stops both reads | `test_live_estimate.TheLiveEstimateTest.test_no_model_is_launched_and_nothing_is_written` guards model calls and connections and allows only the four committed-file `git` reads (`rev-parse`, `rev-list`, `ls-tree`, `cat-file`) and the supervisor's fixed process-group check. Its session has no CI poll. For a session that holds a poll, `test_command_tiers.ACiPollReadsTheSessionFoldersRepository.test_no_git_launches_nothing_for_a_session_holding_a_poll` pins that `--no-git` starts no process, and `test_command_tiers.ACiPollInRealCheckouts` runs the identity reads against real repositories |
| A Live monitor check, about once a minute while you view a Claude Code session with the switch on or a terminal holder keeps the lease | Session text, through the Claude Code CLI that Compass starts as a supervised child, to Haiku: your saved goal, and your recent messages, the agent's replies, the commands of checks with their result, every other command as its masked line with its exit status, and the paths of files written. [The Live monitor](#the-live-monitor) owns what it sends. | `--no-observer-model`, Pause all AI use (`--pause-model-calls`), the last holder leaving or lapsing, session end and caps; browser holders also stop at their consent deadline or No, and a hidden tab cannot drive checks | `test_live_monitor.RefusalsPrecedeEverything.test_pause_refuses_without_a_call_a_charge_or_a_notice`; `test_live_lease.ALeaseThatIsAbandoned.test_a_killed_tab_ends_the_lease_left_within_the_grace_and_no_check_follows`; `test_live_lease_http.PauseAndShutdown.test_pause_ends_every_lease_paused`; `test_live_monitor.TheMonitorNeverTouchesTheUnaskedLaneOrNotifications.test_the_module_imports_neither_the_lane_nor_notifications` |
| The page and its stylesheet | Nothing. The page names no host, and its fonts and the optional terminal are packaged with it. The response forbids framing, objects and base tags; it has no fetch restrictions, so the page's own bytes are what keep it local. | None to switch off | `test_launch_and_send_pins.ThePageMakesNoAbsoluteRequestTest` |
| `--footer`, the status line segment | Nothing. It launches no program and opens no socket: it reads the JSON a Claude Code status line passes on standard input and one file the dashboard wrote, and prints one line. [The status line files](#the-status-line-files) owns what that file holds. | Not putting it in a status line | `test_footer.RunFooterTest.test_it_opens_no_socket`, `test_footer.FooterLightPathTest.test_footer_through_server_py_imports_neither_the_cli_nor_an_http_client` |
| `--forward-usage`, Claude's quota from the status line | Loopback only: at most one health probe per candidate port and one POST to `127.0.0.1`, holding Claude's five-hour and seven-day `used_percentage` and `resets_at` and nothing else from the status line's JSON. It launches no program, starts no dashboard and prints nothing. Nothing leaves the machine. | Not putting it in a status line; `--no-usage` on the dashboard drops what arrives | `test_forward_usage.ForwardUsageCommandTest.test_a_status_line_payload_is_posted_as_the_two_windows_and_nothing_else`, `test_forward_usage.ForwardUsageCommandTest.test_it_never_starts_a_dashboard`, `test_quota.ClaudeStatuslineReceiptTest.test_quota_off_stores_nothing` |
| The hook forwarders, the MCP server and the terminal client | Loopback only. The Python forwarders and the MCP server accept only literal IPv4 `127.0.0.1`, ignore proxy settings and refuse redirects. Each HTTP exchange has one monotonic deadline across connect, send, headers and bounded body reads. The terminal client reaches only the literal `127.0.0.1` with an integer port, ignores proxy settings and returns a redirect without following it, and discovers a dashboard from state file names and mtimes without opening a state file. The two JavaScript adapters, `opencode_plugin.js` and `pi_extension.js`, hard-code `127.0.0.1` and have no such check to fail. | Remove the hook, adapter or server from the harness | `test_notifications.NotifyHookTest.test_refuses_to_forward_off_loopback`; `test_events_ingress.AdapterTest.test_the_forwarder_refuses_a_non_loopback_target_without_connecting`; `test_mcp_server.TransportGuardTest.test_a_non_loopback_url_is_refused_before_any_request`; `test_terminal_client.RequestPathTest.test_a_port_that_is_not_a_plain_integer_is_refused_before_connecting`; `test_terminal_client.RequestPathTest.test_a_proxy_in_the_environment_is_never_contacted`; `test_terminal_client.RequestPathTest.test_a_redirect_is_returned_and_never_followed`; `test_terminal_client.DiscoveryTest.test_no_state_file_is_ever_opened`; `test_terminal_sessions.SessionsPrintableTest.test_escape_sequences_and_bidi_controls_are_gone_from_every_printed_value`. None for the two JavaScript adapters. |
| The bounded loopback transport | `loopback_transport`, used by MCP as well as terminal and lifecycle clients, connects only to literal IPv4 `127.0.0.1`, without proxies or redirect handling. The standalone hooks mirror its deadline socket because the hooks-only plugin roots do not ship the runtime package. Connect, send, headers and body share one deadline, and the response has a byte cap. Nothing leaves the machine. | The calling operation's refusal gates and exchange deadline | `test_http_deadline.DeadlineTest.test_a_person_is_not_kept_waiting_by_dripping_headers_or_bodies`; `test_edge_bounds.EdgeDeadlineTest.test_dripping_headers_and_bodies_end_at_the_exchange_deadline`; `test_edge_bounds.EdgeDeadlineTest.test_only_literal_ipv4_targets_are_admitted`; `test_terminal_client.RequestPathTest.test_a_proxy_in_the_environment_is_never_contacted`; `test_terminal_client.RequestPathTest.test_a_redirect_is_returned_and_never_followed`; `test_terminal_client.RequestPathTest.test_a_reply_is_read_to_a_bound` |
| The bounded HTTPS transport | `https_transport` carries the vendor quota poll, the daily release lookup and the Reach nudge. It refuses a URL that is not HTTPS before resolving anything and holds DNS, connect, headers and every body read to one deadline. All three callers open it through `reach`'s opener, which reads no proxy setting from the environment or the system and follows no redirect. The quota poll also refuses any URL but the two endpoints named in [Usage quota reads](#usage-quota-reads-the-quota-fetcher). | `--no-usage` for the vendor quota poll; `--no-update-check` or switch off Look for new versions once a day in Settings for the daily release lookup; `--no-reach` for the Reach nudge | `test_quota.VendorTransportTest.test_a_redirect_is_refused_without_a_second_request`; `test_quota.VendorTransportTest.test_ambient_proxies_are_never_consulted`; `test_quota.VendorTransportTest.test_a_non_https_endpoint_is_refused_before_any_connection`; `test_quota.VendorTransportTest.test_a_dripping_response_ends_at_the_deadline_and_clears_the_inflight_mark`; `test_update_check.ExchangeDeadlineTest.test_continuously_dripping_headers_and_body_cannot_extend_the_exchange`; `test_reach.ReachDeadlineTest.test_a_webhook_dripping_headers_is_abandoned_within_the_exchange_deadline`; `test_reach.ReachHTTPSSettingTest` |
| The terminal client's dashboard launch | `terminal_client` starts this installation's launcher with `--daemon` and the selected port when an operation that can spend finds no dashboard. A read starts nothing. No switches from an earlier dashboard are carried over. Nothing leaves the machine from the launch itself. | A read-only operation, an existing dashboard, or not invoking the operation | `test_terminal_client.MissingDashboardTest.test_a_read_with_no_dashboard_says_so_once_and_names_the_start_command`; `test_terminal_client.MissingDashboardTest.test_the_start_command_runs_the_launcher_with_daemon_on_the_port`; `test_terminal_client.MissingDashboardTest.test_a_spend_against_another_version_sends_nothing_and_refuses` |
| The terminal Live monitor holder | `terminal_monitor` starts one detached copy of this installation to hold the session's lease. On POSIX it uses fixed `/bin/ps` queries for the parent id, start time and executable of the session's harness and its ancestors. The holder sends lease requests only to the loopback dashboard; the Live monitor check above owns model traffic. | Not starting `--monitor`, `--monitor --off`, the session's harness exiting, lease end, dashboard restart, or the failure and idle bounds in [the Live monitor](#the-live-monitor) | `test_terminal_monitor.SpawnTest.test_a_person_s_source_and_frozen_holders_detach_without_inherited_pipes`; `test_terminal_monitor.AncestorTest.test_a_person_s_nearest_claude_ancestor_is_bound_to_its_start_time`; `test_terminal_monitor_process.ProcessTest.test_two_people_starting_at_once_share_one_sidecar_and_off_preserves_the_browser`; `test_terminal_monitor_process.ProcessTest.test_a_person_s_hard_killed_harness_leaves_no_detached_holder` |
| A press for a reading that reads a pull request's CI checks | Your own `gh`, started as a supervised child on a press only, to read one pull request your goal or the session's own records name. GitHub is sent the repository and the pull request number, or, where a pushed branch bound it, the repository and that branch's name, under your own login. For a merge request your goal names by URL, your own `glab` reads it the same way, and the host is sent the project and the merge request number under the login `glab` stored for that host; the checks that come back go to the reading model with the rest of the entries. [Pull request CI reads](#pull-request-ci-reads) owns the bounds. | `--no-ci-read`, switching off Read pull request status in Settings, and the refusals every press meets first (`--no-observer-model`, Pause all AI use, the rolling cap) | `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_no_binding_no_launch`, `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_the_flag_no_launch_and_the_page_cannot_lift_it`, `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_the_page_setting_off_no_launch` and `test_ci_read.NoCommandRunsWithoutAPressABindingAndTheSwitchOn.test_no_observer_model_no_launch` patch the process starters to raise, as do `test_ci_read_gitlab.TheLaunchKeepsEverySafeguard.test_a_host_glab_does_not_name_launches_nothing` and `test_ci_read_gitlab.APressOnAnUnconfiguredHostStartsNothing.test_a_goal_url_on_a_host_not_in_glabs_configuration_launches_nothing` for a goal URL on a host glab does not name |
| The git probe, and the committed-file read of a project's check scripts | One bounded `git` command per session end, and four read-only ones (`rev-parse`, `rev-list`, `ls-tree`, `cat-file`) against the commit a session began on, in a repository you chose; and two more fixed `git` commands (`rev-parse HEAD` and `config --get remote.origin.url`), plus `merge-base --is-ancestor` for a merged pull request, inside an admitted progress check that reads a pull request's checks and, at collection and in the Live monitor's estimate, only when a recorded `gh pr checks` or `gh run view --exit-status` poll needs binding, in the session folder and in a directory such a poll ran in. Nothing leaves the machine from any of them, though GitHub is later sent the repository the last one names. | `--no-git` | `test_observation.GitProbeDispatchTest.test_no_git_stops_the_probe_running_at_all`; `test_project_script_checks.ADeclaredScriptReadsAsACheck.test_no_git_stops_the_read_so_the_script_is_a_command_again` and `test_ci_read.ThePressTimeIdentityReadsTheFolder.test_no_git_launches_nothing` and `test_command_tiers.ACiPollReadsTheSessionFoldersRepository.test_no_git_launches_nothing_for_a_session_holding_a_poll` |
| The native long-source Git identity probes | `reading_source_collect` supplies the subprocess runner to the existing `ci_read.probe_session` / `git_status.identity` owner: fixed `rev-parse --verify --quiet HEAD` and `config --get remote.origin.url`, with hooks/fsmonitor disabled and optional locks off, in at most four admitted native directories. Each keeps the configured Git timeout (10 seconds by default); the full pair must fit remaining preparation time, with live checkpoints before and after each call. Elapsed work and retained inputs share the source account; Git I/O is not counted as native transcript bytes. Nothing leaves the machine from these probes. | `--no-git`, source cancellation/currentness and preparation/graph limits. Network CI acquisition remains separately governed by `--no-ci-read`. | `test_launch_and_send_pins.TheNativeLongGitIdentityTest.test_native_ci_probe_uses_only_fixed_git_identity_argv`; `test_reading_source_ci.FrozenCiBindingTest.test_current_probe_caps_disabled_missing_identity_and_default_are_explicit`; `test_reading_source_ci.FrozenCiBindingTest.test_current_probe_requires_remaining_timeout_and_checks_cancel_between_git_calls`; `test_reading_source_ci.FrozenCiBindingTest.test_current_input_graph_and_elapsed_probe_work_remain_in_original_allowance` |
| Plan tracker reads | Your own `gh` runs fixed read-only GitHub queries for the milestone, parent issue or project you declare. The CLI connects to GitHub.com (`api.github.com`) using its stored login. The reads bring back titles, issue and source identities, membership, status, dates and blocker references. Sources with `ask_labels` also bring back label names, assignee logins and the signed-in login. Sources with `blocked_labels` read label names in a separate optional query. Compass captures CLI output in temporary stdout and stderr files and removes them when capture finishes. Linear reads use `linear` and a stored workspace credential. The issue read returns blocking relations, assignee information and labels, and opting in with `ask_labels` adds one read for the signed-in account ID. Complete results are fresh for 30 seconds and stay out of the session summary. [GitHub reads](#plan-reads-from-github) and [Linear reads](#plan-reads-from-linear) give the field and process bounds. | `--no-plan`, `--no-plan-trackers`, or removing the declaration | `test_plan_trackers.TrackerEntryPointTest` checks that disabled, denied and diagnostic paths launch nothing. `test_plan_github` checks the GitHub queries and incomplete reads. The Linear adapter tests check workspace scope and membership. `test_plan_trackers.TrackerLauncherTest.test_workspace_cli_ignores_global_key_and_ancestor_config` checks credential isolation. |
| Plan session checkout reads | For a plan fetch with tracker lanes, Compass reads the `HEAD` file and the repository `config` of each admitted session checkout below no lane folder, through the guarded plan file primitives, to match the session to a lane by its branch. It runs no program. A matched branch can appear in `linkedBy` after masking and capping. The raw remote stays in memory. Nothing leaves the machine. [The session join](#plan-session-join) gives the bounds. | `--no-git`, `--no-plan-trackers` or `--no-plan` | `test_plan_links.LaneJoinPublicationTest.test_no_git_reads_no_checkout_and_cannot_tell`; `test_plan_links.LaneJoinPublicationTest.test_a_private_session_folder_is_never_read_for_its_branch` |
| Plan files and dates | A loopback plan fetch or diagnosis can run the resolved Git executable to read declared files at local branch tips and date their lines. A fetch gives all Git work one deadline. Nothing leaves the machine. [Plan reads of committed files](#plan-reads-of-committed-files) lists the commands and bounds. | `--no-git` or `--no-plan` | `test_plan_dates.PlanDatesTest.test_no_git_and_no_plan_start_no_plan_commands`, `test_git_status.PlanTreeGitTest.test_plan_history_uses_only_short_blame_and_no_walk_commit_times`, and `test_plan_publish.PlanPublicationTest.test_slow_git_shares_the_request_deadline_across_commands_and_repos` |
| The Spacedock workflow discovery | `spacedock status --discover`, a fixed read-only command with no shell and a two-second timeout, run in a project root Compass verified. Nothing leaves the machine. [Cockpit dispatch and terminal reads](#cockpit-dispatch-and-terminal-reads) states its bounds. | `--no-spacedock` | `test_launch_and_send_pins.TheSpacedockDiscoveryStartsNothingUnderItsSwitchTest` |
| The focus command | Local terminal automation. Nothing leaves the machine. | `--no-focus`, and `--no-events` | `test_focus.RouteTest.test_the_feature_being_off_answers_503_before_any_token_is_read`; `test_focus.OffSwitchTest.test_no_events_turns_focus_off_as_well` |
| A native notification | On macOS, `/usr/bin/osascript` with text Compass composes. Other platforms have no native notifier. Nothing leaves the machine. | `--quiet-hours` holds it back inside a window you name. No switch turns it off outright. | None: the program is meant to launch. `test_notifications.NoNativeNotificationTest` only keeps this repository's own test run from launching one. |
| The optional read-only terminal | Run against the tmux server of the one collected session you name: `tmux display-message` to resolve its pane and a read-only `tmux -CC attach-session -r`. Compass starts no tmux server of its own on this path. Output flows to the page and no keystroke flows back. [Operator-cockpit prototype](#operator-cockpit-prototype) owns the contract. | Off unless both `--interaction-origin-session` and `--interaction-origin-registration-file` are given | Off by default: `test_interaction_prototype.InteractionPrototypeDisabledTest.test_normal_dashboard_has_no_prototype_routes`. A lone flag is refused: `test_interaction_prototype.CollectedSessionCliBoundaryTest.test_interaction_flags_are_an_exact_pair`. None runs an attach with a process patched to raise, so "nothing starts without both flags" rests on those two. |
| The development frontend probe | A loopback HTTP request carrying a challenge to the development server, which only `pnpm dev` starts. The run is forced to refuse model calls and vendor usage, and a non-loopback host or `--daemon` is refused. | Not passing `--frontend-dev-manifest` | `test_frontend_dev.FrontendDevelopmentTest.test_cli_dev_requires_a_foreground_loopback_server_and_freezes_safe_services` |
| The process-group check around a supervised child | `/bin/ps -axo pgid=,stat=` with `LC_ALL=C`, started on macOS and Linux each time a supervised child ends. This includes a model CLI, `gh`, `glab`, and Git reads for Work map and committed scripts. It reads each process's group ID and state to distinguish live members from zombies and confirm the group has stopped before Compass uses its output. Nothing leaves the machine. | Whatever stops the call it supervises | `test_supervise.GroupQuiescenceTest.test_the_native_probe_distinguishes_a_running_group_from_its_zombie` runs it. None counts its launches, which happen on the supervised path only. |
| The daemon | With `--daemon` the server forks and detaches on POSIX. On Windows, which has no fork, it respawns itself with an argv built from the parsed switches. | Do not pass `--daemon` | `test_lifecycle.EveryOptOutReachesTheWindowsChildTest` (the Windows respawn carries every opt-out) |

### The launch grant for tool output

Tool output is included by default in a reader-pressed reading of a Claude Code or Codex session
when Compass can name its destination: a check's command, result, last 180 characters of output, written paths, the
repository and number of a pull request it created, and the names of skills it used, and, for each
other command, its masked line and exit status (and its tail, when the session's own vendor reads it).
[Tool output in a Claude Code reading](#tool-output-in-a-claude-code-reading) owns the content bounds,
and [Tool output in a Codex reading](#tool-output-in-a-codex-reading) what a Codex record adds.
`--allow-tool-output` and `COMPASS_ALLOW_TOOL_OUTPUT=1` are accepted for compatibility and have no
effect. They write no grant and need no forwarding on respawn.
`test_lifecycle.EveryOptOutReachesTheWindowsChildTest.test_compatibility_flags_and_environment_change_nothing`
binds this compatibility behavior. Pause all AI use and `--no-observer-model` stop the calls.

### What can reach into a session

| Path | What it does | Stopped by | Fails if it leaks |
|---|---|---|---|
| A write into a session, its transcript store or its working directory | Nothing does, apart from the opt-in Work map summary in the next row, which a harness adds to a new session's context only after you turn it on. A correction is composed for you to copy, and the copy is your own action in the browser. Compass keeps a digest of what you copied and none of its words. | No switch: there is no code path to turn off | `test_launch_and_send_pins.TheJourneyWritesNothingIntoAHarnessStoreTest`: over one journey of ten routes (board, session list, focused context, observation, goal, press, correction, copy, dismissal, Goal history) it compares the transcript store, the Claude and Codex configuration directories of the fixture's home and the working directory before and after, watches `open`, `os.open` and the `os` and `shutil` calls that change a path, and checks that no Unix-domain socket is connected to. A SQLite write or a child process outside those directories is not covered. |
| The opt-in Work map summary at SessionStart | Claude Code and Codex add the summary to the session's model context and send it to their model provider. It can cross vendors and accounts. The harness also saves it in its own session files. Claude Code records it twice, as hook stdout and as a context attachment. Codex saves it as a hook context message in the rollout. The summary uses the local file evidence for the session's one lane: its goal and done-when text, up to three of that lane's open asks with a count of the rest, its lane state and its progress. Lane state is a word from a fixed table: Planned, In progress, Waiting, Blocked, Done, Dropped, Status not recognised, or not measured. Progress counts the done lanes among the lanes serving the lane's goal that are planned, in progress, waiting, blocked or done, leaving out dropped and unmeasured ones; it reads "0 of 2 lanes are done", or "not measured" when nothing was counted, never "0 of 0". Both come from the [lane states the board saved](#saved-lane-states-for-the-session-summary), and read "not measured" when that file is missing, more than a day old or saved under other settings, or when a tracker or goals file it came from is no longer admitted. Text passes through the board's credential redaction and keeps only the host name of each link. Another lane's text, date fields and links are left out; a date a person typed into a goal or an ask stays as written. Each line is cut to its own byte limit, and the whole fits within 12 lines and 1,500 UTF-8 bytes. The hook launches no program and opens no socket. It prints nothing when the board would refuse the plan settings. Older Python interpreters skip it silently. | Off by default. Omit `summary.enabled` or set it to `false` in `compass-plan.json`. This takes effect at the next SessionStart. Codex skips untrusted hooks silently in `codex exec`; changing the hook definition requires trusting it again. | `test_plan_summary_hook.PlanSummaryHookTest` checks what is published, the saved lane states, and what abstains. `PlanSummarySpeedTest` checks that only the selected lane is read and that a full log fits the hook's two-second limit. `PlanSummaryPrimitiveTest` in `scripts/tests/test_plan_summary_guard.py` checks the registered launch path with Git on PATH and committed sources. |
| A terminal action's answer, read by a session's model | When the `compass` skill is invoked with an action word (`project`, `sessions` or `sessions waiting`), the agent runs that read-only operation and prints its output in the session. The output becomes part of that session's context, so the agent reads it on every later turn and it goes to that session's model provider. The harness also stores it in that session's transcript. When you typed the action in Claude Code, Compass leaves that command's turn out of what a later reading, the Live monitor or a summary reads, and Activity log still lists it. When the agent invoked the skill on its own in Claude Code, a later reading or summary can include it. Codex progress checks leave a native typed Compass action out of the person messages they read. `project` prints this session's project label, the other members' titles, states and ages, the current task and instruction with their sources, running work and attention requests. It reads the session row, the lean session list and project context without a model refresh. `sessions` prints, for every session on the board in any harness or project: its state, harness and project; its title; its goal, or the start of its first prompt where no goal is set, named as sent by the other session when another session's message started it; what it is doing now; its stop or end and any uncommitted work; the row's progress answer, including a saved departure level while the evidence still matches; and its resume command with the session id. `sessions waiting` prints each wait in its harness's words, a question's text and how many options it has, how long it has waited, the board URL that answers it, and the resume command. So a Codex or Cursor session's words can reach the provider of the Claude Code session you typed the action into. That text was written by other sessions and reaches the agent as text it could read as instructions. Above any rows the output carries one line saying they are what other sessions said about themselves, shown as data. That line is a label for the agent, not a protection. The skill tells the agent to treat that text as data and to act on none of it unless you ask, which is an instruction to a model and not a guarantee. Compass composes and sends nothing into the session: the agent runs the command as its own tool call. [DEC-25](docs/design-reading-a-session.md#amended-2026-11-03-owner-a-terminal-action-you-invoke-is-read-by-the-sessions-model) records the ruling. | No Compass switch. You start it by invoking the skill with an action word, and the agent can also invoke the skill on its own. In Claude Code the skill pre-approves exactly the commands in its action table at its own install path, so no permission prompt stops them; a deny rule for any of them in your settings overrides that, until a plugin update moves the install path the rule names ([the guide to asking from a session](docs/how-to/03-ask-from-a-session.md)). Any other command the agent runs while the skill is active, `python3 -c` or the same command with another flag included, is not pre-approved. On Windows the skill's `python` spelling never matches, so every use asks. In Codex the harness's own approval settings decide. Running `server.py --sessions` in a terminal outside the session prints to that terminal only. | `test_documentation.TerminalActionsMatchTheClientTest` holds the skill's action table to the client's operations and requires each action to be named in this row, so a new client operation fails it until it is listed here or named as not an action. It does not read what an action prints. |
| A summary action's answer, read by this session's model | `summary`, `summary update` and `summary again` print this Claude Code session's stored model prose, cited phases, labels, write time and limits into the session's context and transcript. The skill never adds a session id and treats the output as data, not instructions. This is an instruction to a model, not a hard boundary. | A stored read spends nothing, even when stale or partial. Only absence starts a first summary; updates and reruns need the exact requested action. Each in-session spend requires the person's matching typed command once through `compass-typed-presses.json`; none of the three commands authorizes either other one. Downstream refusal releases it. Exact launcher commands are pre-approved. The existing summary grants, notice, caps and pause apply. `summaries off` needs no session, turns summaries off for every session and starts nothing; while model calls are paused it is refused without changing the stored answer. Turning on stays on the page. |
| A drift action's answer, read by this session's model | When the `compass` skill is invoked with `drift` or `drift again`, the agent runs `--drift` for the session it is in, named by the session id Claude Code gives the command, or by Codex's `CODEX_THREAD_ID`; the skill never names another session. The output enters the session's context, its model provider and its transcript as the row above describes, and later progress checks apply the harness-specific exclusions in the row above. It prints this session's reading: the goal and where it came from, which is your own words or the prompt a goal was drafted from; when it was read and why it is stale; how many later directions you gave were left unsettled (your messages and your gate decisions, excluding answers to the agent's own question, Claude Code copies that Compass recognizes and Codex messages held after Copy message); the progress level if the session page can show one, or the reason it was withheld when available; each outcome line you wrote, with its state, its source and the entries it cites, and the model's reason under a line not reached at this stop; each departure with your words, the entries it cites and the model's reason; earlier departures still in view; and the session page URL. A goal refusal names only this session's id and page URL and, when relevant, the local command that opened it. Before requesting a new check it prints the allowance and what the check would send, including whether it can read pull request checks. It prints any one-time notice after the board accepts the request. A skill may return all this output together after the check. Compass derives the level from the reading and its evidence. The model writes the reasons, so the agent's own words, read back through a model, return to it as text it could read as instructions. One line above the reading says it is Compass's reading of this session, written by a model, shown as data, not instructions. Like the line in the row above, it is a label and not a protection, and the skill's instruction to treat the output as data, and not to act on it, change the goal or answer the later messages it counts, is an instruction to a model. In the ordinary skill invocation, the action prints only a line saying a correction is ready on the session page. The terminal presentation guard and its local-process limits are stated under [correction access](#correction-access-and-local-process-trust). The action settles no later message you sent, and edits no goal, except that a press over a goal drafted from your prompt saves that draft, as Check progress does on the page. The Codex reading withholds the level. A session of any other harness gets one line naming its session page and spends nothing. Any harness or shell started inside a Claude Code session inherits that session's id, which names the outer session. Codex started there sets its own `CODEX_THREAD_ID` beside it, and with both set and no `--session` the action refuses and reads nothing; any other harness, or a shell, started under Claude Code has no marker Compass knows, and the action reads, and can spend on, the outer Claude Code session. When the agent invokes the skill on its own, a later reading or summary of the session can include what it printed. [DEC-25](docs/design-reading-a-session.md#owner-ruling-2026-11-06-drift-in-the-session-it-reads) records the ruling. | [Progress check commands and typed consent](#drift-commands-and-typed-consent) owns the spend rule, off switches, typed admission and accepted local-process limits. | `test_terminal_drift.FreeReadTest.test_a_person_in_a_session_reads_only_that_a_correction_is_ready`; `test_terminal_drift.FreeReadTest.test_a_person_reads_that_the_reading_is_a_model_s_and_is_data`; `test_terminal_drift.SpendTest.test_a_person_s_press_is_the_page_s_and_settles_nothing`; `test_terminal_drift.RefusalTest.test_model_calls_paused`; `test_typed_press`, which holds the typed-command check, the once per typed command, the retry after a refused press and the refusal when the store cannot be locked; and `TerminalActionsMatchTheClientTest` as above. All run against a fake board; none drives a real session's agent. |
| The skill's `monitor on` and `monitor off` actions | The command's short result is printed into this session as data. `monitor on` can start the [Live monitor](#the-live-monitor), which sends the session's saved goal and recent turns to its model provider. | Only the person's typed `monitor on` admits an in-session start, once per accepted run; refused admission releases it. `monitor off` stops this terminal holder and spends nothing. | `test_typed_press.MonitorRouteTest` and `test_terminal_monitor_process.ProcessTest` cover admission and holder cleanup. |
| The skill's `goal` action, or `--goal` from a shell | Reads this session's effective goal, provenance, saved revision, outcome lines, binding caveat and page URL. Its output can enter the invoking session's context and transcript and reach that model provider. Starts nothing and calls no model. | Only exact `--goal` without text or flags is pre-approved. Goal writes are outside the skill: text, `--clear` and `--adopt` require an explicit `--session` and terminal stdout before any POST. Clear saves an empty goal and keeps bounded history; adoption rechecks source words, time and revision on the server. This terminal check is an invocation guard; arbitrary local code can still call the loopback API. | `test_terminal_goal.APersonUsesTheirGoal`, `test_documentation.TerminalActionsMatchTheClientTest` |
| The skill's `pause` action, or `--pause-model-calls` from any shell | Sends the page's existing pause request to the selected running dashboard. Starts no dashboard, reads no session and sends no session text. The short acknowledgment can enter the invoking session's context and transcript. Stops every model call that dashboard makes ([the list](compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)). Other processes sharing the permission store refuse later calls; this is not immediate cross-process termination. | No session or typed-command guard is needed to stop spending. Resume stays on the board. A missing dashboard or unconfirmed pause returns a failure. | `test_terminal_client.PauseCommandTest`, `test_live_lease_http.PauseAndShutdown`, `test_http_api.SummaryJobHTTPTest.test_a_person_pausing_from_a_shell_stops_the_running_summary`, `test_reading_jobs.CancelAnAnalysisTest` |
| Put in composer in the Compass plugin for Paseo | When you press, the plugin registers the correction with the board as Copy does, and only after the board confirms it adds the correction to the chosen agent's composer draft on this device. Only you can send it. For Codex the registration starts the same message hold as Copy. | Leave the draft out by skipping the press. You can edit or discard it after insertion. | The [Paseo measurements](docs/design-paseo-plugin.md#what-the-spikes-measured) cover insertion without sending. The board's tests do not exercise the host composer. |
| Keystrokes into a terminal | None. The optional terminal is read-only, and `control` and `input` always refuse. | The terminal's own two flags, which leave it off | `test_interaction_prototype.InteractionPrototypeHTTPTest.test_stale_unregistered_spoofed_and_keyboard_paths_are_refused` |
| The answer to an ask | The option you chose, returned to the session that asked, which wrote the options. This is the only path by which what you do in Compass reaches a running session. | `--no-ask` | `test_http_api.AskEndpointTest.test_the_rollback_switch_answers_503_on_all_four_routes`; an answer outside the asker's options is refused: `test_asks.AskRegistryTest.test_answer_refuses_an_out_of_range_index` |
| The hand-off request | Not built. [Hand-off requests](#hand-off-requests-one-verb-into-a-session) states the one shape it may take. | Not applicable | None for the verb itself, because no code sends it. `test_launch_and_send_pins.ThePostRoutesAreTheListedOnesTest` pins the exact set of POST routes, so adding one fails a test and sends its author here. The journey test above adds a check for a Unix-domain socket connection, the path a hand-off would take, on the routes it calls only. |

The same output disclosure applies when an agent runs `--project --session codex:SESSION_ID`
as a shell tool call. The brief becomes part of the invoking session's context and can reach
its model provider. Run the command in your own terminal to keep the output there.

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
2026-11-06](docs/design-reading-a-session.md#owner-ruling-2026-11-06-drift-in-the-session-it-reads),
so no permission prompt asks before a press; a deny rule for either command in your settings stops
it, as above. By the [owner's later
ruling](docs/design-reading-a-session.md#owner-ruling-2026-11-06-later-a-press-from-inside-a-session-needs-the-persons-typed-command),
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
[scheduled-command capture](docs/captures/claude/scheduled-command-shapes-2.1.319-macos.jsonl).
It admits only absent, `human` or `sdk` values of `turnOrigin`, and skips every other value.
The [headless-command capture](docs/captures/claude/headless-command-shapes-2.1.319-macos.jsonl)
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
local callers. [Known and accepted](#known-and-accepted) states the exposure of the reading route.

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
apart from the opt-in Work map summary at session start ([What can reach into a session](#what-can-reach-into-a-session)).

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
and `.gitignore` refuses a mapping file kept in `sample-session/`. [The design record](docs/design-sample-session.md) owns the decisions.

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

One feature reads paths that are not under a store root. When a session declares itself a Spacedock
first officer, or in Pi and Codex has a supported boot result in its transcript,
Compass reads YAML frontmatter, and only frontmatter, from two kinds of file, so it can show where
each entity sits on its workflow's stage spine:

1. one workflow `README.md`, for the ordered stage list and which stages are initial or terminal;
2. the entity files in that workflow's entity-state directory, for each entity's current `status`.

That is the whole of it. No other project file is opened, and the only directory listed is the
entity-state directory itself, through one non-recursive `scandir`. Nothing is ever walked.

Neither path is guessed. The first officer's own `spacedock status --boot` output, already recorded
in its transcript, names the workflow directory and the entity-state directory as absolute paths.
Compass uses those values and nothing else. Before any file is opened, all of the following must
hold, and a path failing any one is skipped silently:

- the directory value is absolute, contains no NUL, and encodes for this filesystem. A lone
  surrogate survives JSON decoding, and the checks below it raise `UnicodeEncodeError` rather
  than `OSError`, so an unencodable path would escape every handler here;
- the path is canonicalised with `realpath`, and the README must still resolve inside the workflow
  directory (`commonpath` containment), so a swapped entry cannot redirect the read;
- every file opened is a regular file and not a symlink. This is checked with `lstat`, opened with
  `O_NOFOLLOW` where the platform has it, and confirmed with an `fstat` `(st_dev, st_ino)` match
  against the `stat` the cache key was built from, so a parent-directory swap between the two cannot
  seed the cache from a different file. Windows has no `O_NOFOLLOW`, so there the guarantee rests on
  the `lstat` classification alone and a racing reparse-point swap could still be followed. That is
  the same unclosable class as the `FILE_SHARE_DELETE` window described in the skill body;
- the README frontmatter declares `commissioned-by: spacedock@`, which is Spacedock's own workflow
  discriminator.

The entity-state directory is deliberately not required to sit inside the workflow directory. A
`split-root` workflow legitimately keeps its state elsewhere, and that path carries the same
authority as the workflow path, having come from the same tool result. A per-file discriminator
stands in for containment instead: an entity file counts only if its name is a well-formed slug
(`^[a-z0-9][a-z0-9-]*[a-z0-9]$`, which also excludes `_archive/` and any report left beside the
state) and its `status` names a stage the README declared.

Hard caps: at most 64 KiB read from a README and 8 KiB from an entity file, 400 frontmatter lines
scanned, 32 stage names taken, 120 characters of the README's `title`, 96 entity files read per
workflow (newest first), 12 entities rendered per workflow, and 8 workflows per session. Display
entity reads are cached on `(realpath, st_mtime_ns, st_size)`; the README cache also checks device,
inode and change time. Neither caches a file modified in the last two seconds, because a same-size
rewrite inside one timestamp tick would leave every part of that key unchanged. Stage conditions read current entity frontmatter within the same caps on
each collection, independently of the display cache. Entity files older than the freshness window
are not opened; future file stamps cannot become stage-condition evidence.

Only derived scalars reach `/api/data`: stage names (each validated against Spacedock's
`^[a-z0-9][a-z0-9-]*[a-z0-9]$` grammar), entity slugs, cycle markers, and the README frontmatter's
`title` scalar, shown as the workflow's goal line in the session view. That title is the one piece of
project-authored *text* on the surface, and it is there because a stage spine says where the work is
without saying what it is for; it is capped at 120 characters and passes through the same
control-character and bidi stripping every untrusted string does. No other file text, no frontmatter
body and no filesystem path is ever published, and the page HTML-escapes every value.
Pass `--no-spacedock` to switch the feature off. The read surface is then exactly the documented
store paths.

## Saved workflow stage conditions

`compass-tripwires.json` under Compass's state directory holds at most 64 stage conditions. A versioned
SHA-256 digest of the canonical definition and state directory pair identifies a workflow; new
condition fields expose no paths or copied file bodies. The bounded store uses atomic replacement
and owner-only temporary files. Corruption refuses mutation and evaluation rather than discarding
intent. `POST /api/tripwire` accepts only a known action, opaque workflow id, declared stage and
expected revision, under the loopback origin gate and a 1 KiB body cap.

A latch reaches disk before a notification attempt. Failed latch writes retain pending evidence
in memory and make no attempt; restarting loses that pending evidence. A saved latch is never
replayed after restart, including when the process stopped before attempting the notification.
Simultaneous dashboard processes retain the existing last-writer-wins limitation; the latch is not
a cross-process exactly-once guarantee. `--no-tripwires` disables all condition-store reads and
writes. `--no-spacedock` leaves saved intent readable but suspended. See the
[stage-condition contract](docs/design-tripwires.md) for baselines and delivery wording.

## Repository git reads (the end-of-session probe)

Compass already records each session's working directory; when a session ends, the server runs one
bounded git command there, so the board can show that a session stopped with work still in the tree.
The check-script and plan readers also run git in their declared repositories. All three use
`git_status.py`.

The end-of-session probe is exactly this command, or there is no probe. The identity read
in [Pull request CI reads](#pull-request-ci-reads) runs two other fixed commands and never this
probe:

    git -c core.fsmonitor= -c core.hooksPath=/dev/null -c status.showUntrackedFiles=normal --no-optional-locks status --porcelain

`status.showUntrackedFiles=normal` keeps non-ignored untracked entries visible. Measured
2026-09-08: one untracked file was suppressed by `status.showUntrackedFiles=no` through local
config, `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_COUNT`. This key override closes all three routes;
other operator configuration, including ignore and filter rules, remains in effect. Clean means
no porcelain entries under these rules, not discovery of ignored content.

Two things about how it is spawned are part of the boundary rather than details of it.

**The executable is resolved, not looked up by the child.** `git` above is the name the contract
prints; what runs is an absolute path resolved once against a PATH the probe controls. Measured
2026-09-07: with the bare name, any empty or relative element ahead of the first element holding a
real `git` supplied the binary instead, and it resolved from the session's own directory, which is
the one directory whose contents must not be trusted to supply a program. The rule is order rather
than position: a leading `.`, a leading empty element, an interior empty element and an interior `.`
all hijacked, and trailing forms did not.

Every non-absolute PATH element is dropped, and the resolution refuses a relative answer as well.
Both ends, not either: the first version of this dropped a named pair, the empty element and `.`,
which reads like the whole property and was not. Measured 2026-09-07, a bare `relbin` survived that
filter, and then the two directories parted company: the resolver validated a `git` under the
dashboard's own working directory while the child resolved the same relative string against the
directory being probed, which is session-supplied. It published seven changed entries for a
directory that is not a repository at all. So the filter now drops anything a resolver would
resolve against a working directory, and the resolution returns nothing for an answer that is not
absolute even if it is ever handed a PATH from somewhere other than that filter. A PATH left with no
absolute element publishes no reading at all rather than falling back to the ambient one.

**The child's environment is scrubbed of `GIT_DIR` and `GIT_WORK_TREE`.** Either one points git at a
different repository entirely. Measured the same day: a probe of a clean repository published a
dirty reading belonging to another one, and a directory that is not a repository at all published it
too, so the check that the path is a directory does not help.

The mechanism is subprocess execution rather than a file open. That is what separates this feature from
every other read Compass performs, and the three safety flags are load-bearing. The first two were measured
2026-08-28 at git 2.55.0 across four fresh repositories, one probe each, from an identical racy-clean
state; the third was measured 2026-09-07 at git 2.55.0 with git-lfs 3.8.0:

- Without `--no-optional-locks`, the probe writes `.git/index`. The write is git resolving a racy
  stat, not a per-invocation habit, and a repository a live session is editing is the normal case
  for it rather than a corner case.
- Without `-c core.fsmonitor=`, a `core.fsmonitor` script configured in the repository is executed
  under Compass's identity. A repository can carry that setting in from wherever it was cloned.
- Without `-c core.hooksPath=/dev/null`, a filter driver installs its own hooks inside the
  repository. Hashing a tracked path whose committed attributes name a driver invokes it, and
  git-lfs then asks git where hooks belong and writes there: four files at mode 0755, named
  `post-checkout`, `post-commit`, `post-merge` and `pre-push`. `.git/index` was untouched in that arm,
  so neither other flag sees it, and this one closes it by answering with a path git cannot write.

Each flag disarms a hazard the others do not, so none may be dropped. There is no fallback to a
plain `git status`.

### The residual: a filter driver can still run, and can still write

The third flag suppresses the hook installation and neither the invocation nor what the driver does
once running. Two separate residuals, and the first is reachable by a clone.

**A committed attribute alone reaches the operator's own driver.** Measured 2026-09-07: a fresh
`git clone` of a repository whose only unusual artifact is a committed `.gitattributes` saying
`*.bin filter=lfs`, with `git config --local --get-regexp '^filter\.'` returning nothing at all,
ran `git-lfs filter-process` on one probe and gained
`.git/lfs/objects/d5/3e/d53eda7a…` inside the repository. The flag was present. The driver was
never carried by the clone: it comes from the global config that `git lfs install` writes, which
most machines with git-lfs already have. So this is clone-portable, and the write is driver-caused
rather than git writing on the probe's behalf.

**An arbitrary, attacker-chosen driver command needs `.git/config`.** A repository with
`*.x filter=pwn` committed and `filter.pwn.clean` set in its own `.git/config` had that command
executed by one probe, with the flag present. That half is not clone-portable, and there the
comparison with `core.fsmonitor` holds: both need the inspected repository's own config to name a
program. The comparison does **not** extend to the git-lfs case above, where committed content plus
a ubiquitous global install is the whole precondition. The two are kept apart here because blurring
them is what made the first version of this section wrong.

The trigger is a tracked path matching a filter attribute whose content git must hash, and **it does
not require a modified file.** A tree git itself reports clean invoked the driver on each of three
consecutive probes, because the racy-clean state that makes git hash the path is exactly what
`--no-optional-locks` declines to clear. So this recurs rather than happening once. What genuinely
reaches nothing is a repository with no matching tracked path: the attribute on its own, with
nothing it applies to, installed and ran nothing, measured.

No flag closes it, and this was looked for rather than assumed. `--attr-source` and
`GIT_ATTR_SOURCE` pointed at the empty tree do suppress the driver, and on a real git-lfs
repository they then report a merely-touched pointer file as modified, so the answer stops being
true. Clearing the driver with `-c filter.lfs.clean= -c filter.lfs.process=` makes git fail the
command outright, which publishes nothing. `diff-files`, `diff-index` and `ls-files -m` each invoke
the driver anyway, and the first two also call a touched LFS file modified. `status --porcelain`
has to hash the path to answer at all, and hashing is what runs the driver, so this is stated
rather than fixed.

`/dev/null` as a hooks path is measured on darwin. It names a location git can find no hook under on
any supported platform, and `tests/test_git_status.py` skips rather than passes where the mechanism
cannot be armed, so the Linux and Windows arms are unmeasured rather than verified.

### The residual: the reading is about the repository, not about the directory

`git status` discovers repository metadata by walking upward from the directory it runs in. The
probe passes the session's own working directory as cwd and passes nothing that bounds the walk.
With an ordinary `.git` directory and no working-tree redirection, it answers about the containing
repository. That walk has two outcomes, and only one of them is what a reader wants.

The common outcome is the right one, and it is why the feature is useful at all. A session working
in `repo/src/components` gets `repo`'s reading, which is the answer to whether that session left
work behind. Measured 2026-09-07 against this tree: a probe at a dirty repository's root and a probe
three levels inside it published an identical `dirty=True, changed=3`, while a directory with no
repository above it published `null`.

The wrong outcome is a `$HOME` that is itself a repository. A session working somewhere under such a
`$HOME`, in no project repository of its own, gets `$HOME`'s reading, and its row then reports a
dirty tree that has nothing to do with that session. Anyone who keeps dotfiles as a repository
checked out at `$HOME` can reach this. It is not reachable on the machine these measurements were
taken on, where `git -C "$HOME" rev-parse --show-toplevel` finds no repository at all, and that is a
fact about one machine rather than a property of the design.

Decided 2026-09-07, and recorded rather than fixed. Three measurements settled it, and
the first is the one to read before proposing anything here:

- The confinement this was originally filed with does not work. `GIT_CEILING_DIRECTORIES` set to the
  probed directory changed nothing in either arm: the probe three levels inside the repository still
  published the parent's `dirty=True, changed=3`, identical to the same probe with no ceiling set.
  Only a ceiling at the probed directory's parent changes the outcome, and that publishes `null` for
  any session not sitting exactly at a repository root. So this is not a fix that was weighed and
  declined on cost. It was measured not to do the thing it was proposed to do.
- Confining the walk costs a reading people rely on. Of 48 recorded session directories still
  present on the machine measured, 30 sat at a repository root, 10 inside a repository below its
  root, and 8 in no repository at all. A parent ceiling would blank one in four of the
  repository-backed ones, and `null` means no reading available, so such a row could not even say why.
- The targeted alternative reopens DEC-3. Refusing only when the resolved repository root is `$HOME`
  keeps the subdirectory case and closes the dotfiles case, but learning that root needs a second git
  command, and this section's first bound is that the end-of-session probe is exactly the one command above or
  there is no probe.

So the trade was a common correct reading against a hazard nobody here can currently reach, and the
ruling keeps the reading. What it costs a reader is written down rather than left to be discovered: a
git reading names a session's directory, but the repository git discovers may be an unrelated
ancestor such as `$HOME`.

**Local metadata can also select a different working tree.** Git can read
`core.worktree` from the discovered `.git/config` and compare another directory's contents against
that repository's index. Measured 2026-09-08: a clean source pointing at a directory with nine
untracked entries returned `dirty=True, changed=9`; removing the setting restored clean/zero.
This is accepted local-config trust, distinct from inherited `GIT_WORK_TREE`, which the probe
scrubs. A `.git` file selects metadata elsewhere; it does not by itself establish that the remote
directory's contents were measured. In the gitfile control, changing files beside the target
metadata left the reading clean, while an untracked file beside the gitfile made it dirty. Metadata
selection and working-tree redirection are separate mechanisms. The probe retains its one-command
design and does not confine either one.

What the probe publishes, per session, is two fields and nothing else:

    {dirty: bool | None, changed: int | None}

Both fields are nullable, and `null` means no reading available: never attempted (including refused),
attempted without a usable result, or retired after resumed work. It makes no clean-tree inference.
The probe fires on `session_ended`, and most harnesses do not emit that event today, so most rows
carry `null`. `changed` counts porcelain entries rather than files: git collapses an untracked
directory into a single entry, so a new directory holding three files is one entry, not three.

What is never read:

- File contents, of any file, at any point.
- Diffs and blobs. Nothing asks what changed inside a file, only that something did.
- Branch and upstream state of any kind. The branch name, its tracking branch, and how far ahead or
  behind it sits are all outside this feature.

Porcelain output names paths. Those pathnames are matching hints and are never echoed to
`/api/data`, the same rule and the same wording this document applies to `cwd`.

The cadence is one-shot, on the `session_ended` edge. Never a poll, never on demand, and never on a
turn stop: the completion stamp written when a turn stops is a different edge, and probing there
would put one subprocess in the user's repository per turn for the life of the session.

The cadence is not a bound on how many probes run at once, and that took a second gate. One edge per
session at most once each still allowed 240 live probes per harness and 960 across the four event
sources, because the event budget refills for the whole of a probe's ten seconds, and each one is a
real `git status` in a real repository. So a session already being probed is refused a second probe,
and the process holds at most 32 in flight across every harness.

The two gates cost different things, and only one of them costs a stale reading. A session refused
because its own probe is already running keeps the reading that probe produces, which can be up to
ten seconds old and stays until another session end arrives. A session refused by the ceiling
publishes no reading at all: no first probe ran for it, and releasing a slot re-dispatches nothing.
There is no automatic recovery without another eligible end event. Measured with the ceiling set
to 2 and four distinct ends: after every in-flight probe drained and collection ran, the two probed
sessions read `dirty=True, changed=5`, both refused ones read null, and the dispatch count stayed
at 2. Redelivering `session_ended` for a refused key in the same process dispatched a third probe
and supplied its reading. The decision to retain refusal is recorded in
[N-9's rejected list](docs/design-needs-input.md#n-9-idle-was-two-situations-and-only-an-event-can-separate-them).

The off switch is `--no-git`. The probe is on by default and that flag turns it off. It mirrors
`--no-spacedock` at every one of that flag's sites, including the branch that forwards flags to a
respawned daemon, so a restart cannot re-enable a probe the user disabled. With the probe off no
git command runs at all, and both fields stay `null`.

A violation of any boundary in this section is a security bug: a git command other than the one
above, any of its fixed options dropped, a read of file contents or diffs or branch state, a pathname
reaching a response, a probe on any edge but session end, a probe while the feature is off, an
executable taken from anywhere but the resolved absolute path, a reading published about any
repository but the one git discovers from the directory it names, subject to the metadata and
working-tree selection described above, or any write inside the user's repository
that Compass's own argv could have prevented.

Two of those clauses are narrower than they read, and both narrowings are the residuals above rather
than relaxations. A filter driver the inspected repository configured for itself may write where it
likes, and no argv Compass can pass stops it; what the argv must prevent, and now does, is git
writing on the probe's behalf. And the reading clause says repository rather than directory on
purpose: git's discovery normally selects the containing repository, which is the correct answer
for a session in a subdirectory and the wrong one for a session under a `$HOME` that is a repository.
That selection also trusts local metadata: a gitfile can select external metadata, and
`core.worktree` can redirect the contents compared against the discovered index. The boundary does
not promise that those contents lie beneath the session directory or the discovered metadata.

### The committed-file read (project check scripts)

A Claude Code session that ran `pnpm typecheck` or `make lint` is read as having run a check when the
project's own `package.json`, Makefile or justfile says that script is a known test or lint runner.
The agent can write those files, so Compass reads them from git as a commit held them, not from the
work tree alone. This is a second command family in `git_status.py`, not the probe, and the probe's
own contract above is unchanged.

Four read-only subcommands, each behind `-c core.fsmonitor= -c core.hooksPath=/dev/null
--no-optional-locks`, through the same resolved executable and scrubbed environment as the probe:

- `rev-parse --show-toplevel`, in the session's directory;
- `rev-list -1 --first-parent --before=<ISO date in UTC> HEAD`, in the toplevel;
- `ls-tree -l -z <commit> -- <names>`, naming at most the seven declaring files;
- `cat-file blob <id>`, for each regular file of at most 256 KiB that the listing returned.

Every argument is a constant, an object id the module checked as hex, or a name that matched a closed
pattern, and the environment sets `GIT_NO_REPLACE_OBJECTS=1`, so a replace ref cannot swap a blob
for the bytes the work tree now holds. None reads the index, runs a filter or an fsmonitor, or writes. Measured 2026-10-27:
`--before=<digits>` is not a timestamp (git matched a commit newer than the bound), which is why the
date is written out. One five second deadline covers the entire read. Each command has a 64 KiB
stderr allowance. The stdout allowances are 32 KiB for the checkout path, 65 bytes for a full
object ID and newline, 2 KiB for the named tree entries, and 256 KiB for each blob. Compass drains
both streams through pipes and supervises the process group. Oversized or incomplete output makes
the command unreadable. A failed metadata read yields no declarations, and a failed blob read
skips that file.

What bounds the content: only the toplevel of the work tree the session began in; a link or special
file in the commit's tree is refused by its mode, and one in the work tree by `lstat` before any open,
which is non-blocking and refuses a link, so a FIFO cannot block the read; the work-tree file must
equal the commit's blob for the declaration in question, one script, target or recipe at a time, so
a session that rewrote a script's body leaves that script a command while an unrelated later edit, a
dependency bump, leaves the others alone (a package.json keeps its scripts through a change to its dependencies, version or other
publishing fields, and loses them all through a change to tool configuration such as `jest` or `eslintConfig`; a Makefile or justfile loses
every declaration through any change outside its recipes, such as an assignment, `export` or `.IGNORE`), and a cached read is checked against the work tree again before it is used; a recorded
write by a write tool withdraws that kind of file even if the session restored it. `make` reads the first of
`GNUmakefile`, `makefile` and `Makefile`, and so does this read. A file over the
cap, with more than 5,000 lines, with a line over 4,096 characters, with more than 500 scripts, that does not parse, or that is a Makefile using `include`,
conditionals, `define`, `.ONESHELL` or a custom `SHELL` adds nothing, and `--diagnose` lists it by
path and a closed reason. The commit is the newest first-parent commit of HEAD no newer than the
transcript's first record, since Compass does not record the commit a session began on. Workflow `run:`
steps are not read.

Nothing read from these files leaves the machine. The script bodies are never published, shown or
sent; what is published is the session's own command line, masked and clipped as any check's is, which
the vendor rule of [the command ruling](docs/design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor)
already covers. `--no-git` stops the read, and the scripts read as commands again. The residuals are
the probe's: a repository can carry configuration of its own, and an edit made by a shell command and
put back before the session ended is the one change neither the recorded write nor the comparison sees.
One more is accepted. The base commit is the newest one whose commit date is no later than the
session's first record, so a backdated `GIT_COMMITTER_DATE` can make a script the session wrote look
committed. That needs a deliberate act on the reader's machine, and a session that wants a false pass
can already type a runner from the closed list, so no skew check between author and committer dates is
made: a rebase makes the same skew honestly. [The ruling](docs/design-reading-a-session.md#amended-2026-10-28-owner-a-declaration-is-compared-one-script-at-a-time)
and [the one before it](docs/design-reading-a-session.md#amended-2026-10-27-owner-a-projects-own-scripts-are-tier-2-checks)
hold the rest.

### The reader's list of check commands

A reader can list commands that are checks for a project, in one file in the Compass home,
`compass-project-checks.json`. It is a plain file read to a 64 KiB cap, the way the other stores are, and
nothing is run to read it. The agent can write files in a repository, and a listing makes a command count as
evidence, so a `.compass` folder inside a repository is never read. A recorded write by the session to a file of
that name withdraws the listing for that session, and the page says so. So does a shell command that names the
file and is not only a read of it: a redirect, a `cp`, a `tee`, or an interpreter's code, including code sent
to it through a heredoc, a here-string or a pipe. A `cat`, `grep`, `head` or `wc` of it does not, nor does a
pure viewer such as `jq`, and neither does running a listed script. A listed script follows the same rule.
What this does not see is a write that builds the path indirectly, through a script or a variable. A listed
script named by a relative path counts only from the project's root and only when the session did not write
it. An entry that is a shell builtin, cannot fail, only reads, writes files or is not one plain command never
counts, so a listing cannot turn `echo ok` into a pass. A listed command that runs nothing (`pytest --collect-only`) is refused the same way. Nothing read from the file leaves the machine; the
session's own command line is published as any check's is.
The rulings, [the listing](docs/design-reading-a-session.md#amended-2026-10-27-owner-a-reader-may-list-a-projects-checks)
and [what counts as a write](docs/design-reading-a-session.md#amended-2026-10-28-owner-a-read-of-a-listed-file-is-not-a-write),
hold the rest.

### Plan settings and source admission

Compass looks for one hand-written JSON file, `compass-plan.json`, in the Compass home. It reads
up to 64 KiB from an owned regular file with a single hard link. A Git checkout or bare repository
in its ancestry refuses the read. Missing settings leave the plan unconfigured. Duplicate keys,
unsupported versions, unknown fields and invalid declarations refuse the whole file. Compass
leaves the settings file untouched. The agent summary setting defaults to off. The SessionStart hook reads that
setting independently of the dashboard process.

A GitHub or Linear tracker entry may include a `done_when` sentence you write. Use one nonblank
line of up to 128 characters with no control characters. An invalid value refuses the settings
file. `--diagnose` names the entry and the `done_when` field and leaves out the rejected text.

For file sources, the settings name each repository, its local branch, an optional draft branch
and the exact tree paths for each file. A file may also carry a short label of up to 40 characters,
which Work map shows in place of the file's kind. A label holds no slash or backslash, nor a character that looks
like one, no invisible or format character and no spacing other than a plain space. It cannot
repeat a declared file's name or path, in any case, or a name the page gives a file without a
label, such as `inventory 2` or `draft`. Two files in one repository cannot share one, so a path
never stands in for a label. They also name one event log and one flat lane-brief folder with a filename
template. A folder map can name the working folder for each lane. Settings with tracker
declarations can include a top-level `lane_folders` map keyed by stable published lane ID.
Compass checks that folder's metadata under the same privacy rules and records its
normalised path, device and inode. It reads no files from the working folder for that lookup.

The log is capped at the configured limit of up to 1 MiB. Compass counts and discards lines that
fail the configured template or ask and answer ordering. It retains open asks and their supplied
timestamps. Unread logs have no rejected-line count. Each brief is capped at 64 KiB. The folder
scan checks at most 4,096 names and admits at most 200 matching names, subject to a lower
configured cap. The templates use literal tokens and bounded named fields.

The local reader checks the device and inode of each parent directory against the declared
private roots. It checks each directory name's NFC-normalised, casefolded text against the declared
markers. A marker can match a whole name, a token split at hyphens, underscores, periods or spaces,
or a substring. A marker containing `/` never matches a directory name, apart from `/` itself, which matches
the root folder and so makes every folder private; otherwise it can match only a tracker link's
`owner/repository`. Homoglyphs remain distinct. A configured marker filename can also mark any parent
directory. Compass checks for an exact match and scans up to 4,096 directory entries for an
NFC-normalised, casefolded match. It checks the name without reading the entry. An unreadable
scan or one that exceeds the cap refuses the source. Within one read of the plan, Compass keeps
each folder's scan result by the folder's device, inode, modification time and change time, so
an unchanged folder is scanned once; adding, renaming or removing any entry changes those times
and the folder is scanned again. The exact marker names are looked up on every check. A marker
created within one tick of a coarse filesystem clock after a scan may go unseen until the next
read. A private root that cannot be listed (mode 111 or 000, say) is identified from its
metadata, so the settings still load and a source beneath it is refused as private. Any other
directory that cannot be opened refuses the source as unreadable. The SessionStart summary
admits the settings as a board with Git reads on does, without running Git, so it never reads
settings that board refuses.

The local reader uses held POSIX directory descriptors and refuses directory and file symlinks,
apart from the root-owned macOS ancestor aliases for `/tmp`, `/var` and `/etc`. The identity checks
cover the target ancestry of those aliases too. The leaf must be an owned regular file with one
hard link. Compass checks its identity again after opening and reads under the byte cap. It
compares the open file's device, inode, mode, size, link count, modification time and change
time before and after the read, and refuses a file that changed while it was read. That refuses
a same-size rewrite in place, which could otherwise mix the old and new contents. A rewrite that
finishes within one tick of a coarse filesystem clock keeps the same times and is not detected,
and neither is a write through a shared memory mapping that does not update the file's times.
Platforms without the guarded traversal refuse the read.

`--no-plan` skips plan settings, sources and working-folder capture for the run. `--diagnose` reports the settings path,
each source by kind and position, and its refusal reason if any. It reports counts for private
roots and markers, rejected log lines when the log was read, and goal and lane link mismatches
when both inputs were available, including brief references to missing goals. Diagnostics
can name an unknown status of up to 32 characters from a tracker or inventory file. It uses the
same status screen as GitHub and Linear sources, described below. An unknown word that fails the
screen appears as `Status not recognised`.

For a GitHub project or Linear source, the board saves the status names absent from the source's
`words` map in `compass-plan-tracker-status-N.json` in the Compass state home, where `N` is the
source's position in `trackers`. The record holds up to 20 distinct screened words, whether the
list was capped, the read time and the settings file's SHA-256 digest. A label may have up to
64 characters and must contain a letter. It may use combining marks, spaces, commas, apostrophes,
hyphens and up to three consecutive digits. The screen refuses credentials, token-shaped strings,
URLs, controls and invisible formatting. A recognised credential shape still rules out the
whole label when a hyphen joins it to another word.

Compass also checks for credential cues in any letter case, even when the usual redaction
finds nothing to mask. A password preceded by `login` or `machine` and a name rules out the
label. After `Basic`, `Token`, `Bearer`, `NTLM`, `Negotiate` or `Authorization`, the label
is named only when a single lowercase word of up to 15 letters follows, as in `Token review`.
Any other value after those cues rules out the label, except after `Basic` as described next.
A space or hyphen can join `Basic` or `default password` to a prefix containing a letter.
Only one word may follow that cue.
It must have fewer than 16 letters, with at least two lowercase letters after each capital.
A digit, punctuation mark, hyphen or second word rules it out. So does a word that decodes
from base64 to bytes containing a colon. After `Basic`, Compass also withholds any word with
a capital that round-trips through base64, even without padding. A `machine`, `login` or
`account` anywhere before `default password` rules out the label, because a netrc file
writes a password that way.

Compass names `Docs Basic JavaScript`, `Docs-Basic JavaScript`, `Needs-default password Reset`
and `Authorization pending`. A password that looks just like an ordinary word can still
appear. The checks also withhold some ordinary names, such as `Token Review` with a capital,
an eight-letter word such as `Docs Basic Tutorial`, and `default password reset` with
nothing before it. Keep private information out of status names. Compass stores a refused
name as `Status not recognised`.

The file contains no other tracker fields. After a complete read, the board takes the state
home's `compass-plan-tracker-status.lock` and checks the current settings digest before atomically
replacing the owner-only file (`0600`, at most 64 KiB). Failed or incomplete reads leave it in
place. Diagnosis reads the file locally when its digest matches the current settings. At 30
seconds the report shows the read as stale with its age. The file stays on disk until replaced
or removed. `--forget` clears all 32 numbered slots, including files from removed sources. The
lock file holds no tracker data and stays in place.

A refused tracker entry is named by its position. An unknown settings key in it is named only when
it is plain lower-case letters and underscores, up to 24 characters (at most three keys, then a
count), never a value. Digits are refused because a lower-case hex key would otherwise pass.

An optional tracker lane column names the lane a row belongs to. Tracker column names with
leading or trailing spaces refuse the settings file. Compass strips the declared decorations from
a lane cell and folds its case when the tracker folds status words. A cell of at most 512
characters that fits the lane ID rule names that lane, and credential redaction checks it both
before and after folding, because some credential shapes are case-sensitive. Any other cell names
no lane. Each lane-ID-shaped word in it, read after credentials are masked, makes that lane
ambiguous, so the lane is not measured. Once the column is declared, every tracker table must have
it exactly once; a table that lacks or repeats it makes the tracker source malformed. So does any
table whose header names the declared title or lane column but lacks the status column, and so do
adjacent tables a header row cannot separate. A table with none of those columns is ignored. The lane
cell itself is never published.

### Plan reads of committed files

Compass checks the declared repository and each tree path's parent directories at settings load
and at read time. It checks held directory identities, name markers and marker files. A declared
private root below the repository also covers its relative tree prefix if it later disappears
from the checkout. When private roots or marker files are configured, a missing checkout parent
refuses the read.

Linked worktrees of one repository share its committed files, so a private root covers the same
tree path in all of them. At settings load Compass finds every Git checkout holding each private
root, including one around a nested repository, and each checkout's common Git directory. A
declared repository with the same
common directory, whether it is the main checkout or another linked worktree, refuses that tree
path. A private root that is a whole checkout refuses every checkout of the repository. A
separate clone has its own Git directory and keeps its own private roots, so declare a private
root in each clone, or use a marker file, which travels with the committed tree. A private root
Compass cannot enter at all (mode 000, say) is not checked for being a checkout itself, though
a checkout above it still is. If the Git directories of a checkout holding a private root
cannot be identified, the settings refuse with `could not identify a private root`.

Git starts in the repository folder by its path, so immediately before and after each Git
command Compass walks that path again from the filesystem root. Every folder on the way must
not be a symbolic link and must pass the private root, marker and marker file checks, and the
path must still reach the folder Compass holds open. A change before dispatch refuses the read
and Git is not run. A change during the command discards its output if it is still there when
Git returns. A folder moved or linked away and back within one Git command goes undetected.

Compass refuses a repository whose Git would read configuration or objects from outside it. It
finds the repository's Git directory (its `.git` folder, or the folder a linked worktree's or
submodule's `.git` file names) and the common Git directory that folder names, through the same
guarded walk as the checkout. A link anywhere on those paths, or a private or marked folder,
refuses the repository. So does a `.git` file that does not start with `gitdir: `. A checkout
that holds `HEAD`, `objects` and `refs` entries beside its `.git` entry is refused as
unreadable, because Git reads such a folder as a bare repository when its `.git` entry is not a
valid one. A relative `gitdir:` path that climbs through a folder the user does not own, such as
`/tmp`, is refused as unreadable too. Compass then reads the common directory's `config` and the Git directory's
`config.worktree`, up to 256 KiB each, and refuses the repository with `repository config
includes another file` when either has an `[include]` or `[includeIf]` section. The check
follows Git's config grammar for comments, quoted values and continued lines, and refuses a
file it cannot read that way. A line in `objects/info/alternates` or
`objects/info/http-alternates` that is not empty and does not start with `#` refuses it with
`repository borrows another object store`, as does a shared or reference clone. A carriage
return counts as part of a line, as it does to Git. The same reason refuses a symbolic link
among the direct entries of `objects`, `objects/info` and `objects/pack` (a linked fan-out
folder or pack, for instance), up to 16,384 entries each, and, before each Git command, a linked
loose object file for any object ID the command names. A hard-linked object is the repository's
own copy and is allowed. These checks run at settings load and again before and after
each Git command. The common directory must also stay the one found at load. A config file
changed and restored within one Git command goes undetected. Compass verifies the repository root with
`rev-parse --show-prefix` and resolves one exact `refs/heads/<name>` to a commit using
`for-each-ref`. Tags, remote refs and symbolic branch aliases cannot supply the tip.

For each allowed path, `ls-tree -z` lists the immediate entries of each parent directory on the
target commit, including the repository root. Compass checks up to 4,096 entries per directory
for an NFC-normalised, casefolded match to a configured marker filename. It uses the same check
on draft branches. A marker match, unreadable listing or listing over the cap refuses the source
before any file content read. For a path that passes, `ls-tree -l -z <commit> -- <path>`
returns the mode, object ID and size.
Compass uses `cat-file blob <id>` only for the exact named entry, with a regular mode and a size
of at most 256 KiB. Only content at the admitted tips reaches the plan reader. A source that is
unavailable or malformed contributes no rows. A failure leaves other sources readable.

For Markdown dates, Compass runs `-c mailmap.file= -c color.ui=never -c blame.coloring=none
blame -s -l --first-parent --root
--no-ignore-revs-file --no-textconv <tip> -- <path>` after the file passes those checks.
`--no-ignore-revs-file` clears the ignore-revs files a repository config names, and the empty
`mailmap.file` stops Git opening a configured mailmap file. Measured on Git 2.54 and 2.56: an
empty `blame.ignoreRevsFile` override or an empty `--ignore-revs-file` argument still read the
configured file. Short blame prints full commit IDs, line numbers and the
current tip's lines, with an original filename column when it follows a rename. Compass
discards filenames and line text in the Git reader. Git compares older versions
internally and returns no older content, authors or commit messages.

For those IDs and for the tip of a draft branch with proposed items, Compass reads only commit
IDs and committer timestamps using `-c mailmap.file= log --no-mailmap --no-walk=unsorted
--format='%H %ct' --no-patch --no-show-signature --no-decorate --no-notes <ids> --`. Each call takes up to 64 validated IDs.
Blame and its timestamp lookups share a deadline. A failed attribution leaves the item undated.
The per-file cache holds only line timestamps, keyed by repository, ref, tip and path. Compass
still checks admission and reads the current file on a cache hit. Shallow repositories can
attribute a line to the oldest locally available commit. Deepening a shallow repository at the
same tip may leave that date cached until eviction or restart.

Compass reports whether it could compare each eligible draft source, including comparisons
with zero proposals. An unreadable primary file cannot establish a proposal for that path.
An item unique to an admitted local draft branch takes that tip's date. Published goals carry
the proposal label only. JSON inventory rows
have no line attribution. The lane briefs and log items use times from admitted log lines.
An untimestamped line contributes no time.

Each command uses the resolved executable, disables fsmonitor and hooks, and passes
`--no-optional-locks`. Compass strips inherited `GIT_*` variables and `XDG_CONFIG_HOME`, and
sets `GIT_CONFIG_NOSYSTEM=1` and `GIT_CONFIG_GLOBAL=/dev/null`, so the system and user Git
configuration files and their includes are not read. Git versions before 2.32 ignore
`GIT_CONFIG_GLOBAL`, so Compass also sets `HOME` to `/dev/null`, where those versions find no
user configuration file either. It also sets `GIT_NO_REPLACE_OBJECTS=1`, `GIT_LITERAL_PATHSPECS=1`, `GIT_TERMINAL_PROMPT=0` and
`GIT_NO_LAZY_FETCH=1`. An empty `GIT_ALLOW_PROTOCOL` also prevents transport on older Git versions.
`GIT_CEILING_DIRECTORIES` stops discovery at the declared repository's parent. Tip resolution and
each file read have their own timeout. For `GET /api/plan`, all Git commands also share one
monotonic deadline of ten seconds. Each command has a 64 KiB stderr budget. Stdout has a 32 KiB
budget for short metadata, 8 MiB for marker directory listings, 256 KiB for a blob and 32 MiB
for blame. Compass reads both streams through pipes with fixed kernel buffers and stops the
process group if either stream exceeds its budget. It creates no output files. Cleanup gets up
to 250 milliseconds beyond the shared deadline. Output that arrives after the deadline is
discarded. An oversized capture makes that Git read unreadable. A failed date lookup leaves the
item undated. `--no-git` stops these commands while leaving the brief and log readers available.
`--no-plan` disables the entire plan read. Native Windows refuses Plan settings before any of
these commands run. See [platform-specific behavior](COMPATIBILITY.md#platform-specific-behavior).

### Plan reads from GitHub

A direct loopback Plan fetch, including an automatic refresh, can schedule one read per
declaration in `compass-plan.json`. Compass runs the resolved CLI off the request thread with
closed input and a private working folder. Up to four sources run at once. Each membership
read has an eight-second deadline, at most 32 commands and a 1 MiB combined output budget. Per command,
stdout is capped at 256 KiB and stderr at 8 KiB. Diagnosis and SessionStart start no tracker
process.

For GitHub, `gh` contacts GitHub.com using the login it stored for that host. Compass holds no
tracker credentials and removes inherited GitHub token variables from the child's environment.

The queries read the declaration's source and its issue membership. They use IDs, numbers,
titles and URLs, issue state and close reason, issue update times, milestone due dates, project
field IDs and names, selected status values, and pagination totals and cursors. After reading
project membership, Compass uses an optional paginated query for each issue's milestone number,
title, URL and due date. The issue identities must match the membership read, and a milestone URL
must name its issue's repository. A parent issue read requests direct sub-issue child counts and
pages one level of children. It can show up to 200 items, including direct sub-issues with no
children. If Compass cannot verify milestone or child membership within the read budgets, the
original flat list stays available. When pagination proves there are more than 200 source items,
Compass retains the first 200 only after validating their membership. In a project, the limit
covers source items, and only issues from those items become lanes. Capped membership leaves
tracker asks unmeasured.

After step membership is verified, Compass can read each project's used milestone through the
milestone REST endpoint or each parent step's body through a separate issue query. The REST
endpoint returns its standard response, including a description if one exists. These optional
reads share the source's command, time and byte budgets. Failed or oversized completion reads leave
their step's completion text empty. Compass does not query issue comments.

Once membership is established, optional GitHub queries read issues in batches of up to 20.
For sources with `ask_labels`, the ask query comes first and reads label names, assignee logins
and the signed-in account's login. Sources with `blocked_labels` get a separate label-only read
before the blocker query. The blocker query reads the node ID, repository, repository visibility,
issue number and URL for each blocker. These reads come before optional step descriptions. Each set
of labels or assignees must be complete and hold at most 20 entries per issue. The queries ask
for up to 21 entries to detect overflow. They share the command, time and byte budgets with
membership, which stays readable when an optional read fails.
After membership is available for publication, an enabled source requests issue bodies in batches
of up to 20. Compass checks the node ID, issue address and update time against membership.
The follow-up has its own eight-second deadline, 32-command allowance and 1 MiB output budget.
The same per-command capture bounds apply. Compass holds only the filtered excerpts in memory
for each source, keyed by issue ID and update time. It drops entries when membership or a
revision changes, and clears them when settings change. A failed batch leaves its text unavailable
and other verified batches usable. Text publishes only with current membership at the same revision.
Compass compares the label names and logins locally. It keeps the normalized viewer comparison
key, label names and whether each issue is open and assigned to that account in the in-memory
result so it can compare observations across sources. Publication drops logins and raw provider
IDs. A matching configured label can appear in an item reason. The links it publishes are rebuilt
from the validated repository, owner and number under the [host rule](#tracker-links). Compass
checks the URL GitHub returns and builds its own.

The CLI writes to bounded temporary stdout and stderr files in a private directory. For sources
with `ask_labels`, the captured response includes the signed-in viewer login, assignee logins and
labels. The separate `blocked_labels` response carries issue coordinates and label names. The files
are removed when capture finishes, including on handled errors. Complete measurements are fresh for
30 seconds. A Plan fetch in the last 15 seconds of that time queues
the next read while the current measurement stays published, so the page can take the new one
before the old one expires. While Work map is open, a source can refresh about every 18 to 20
seconds, roughly twice the earlier rate. Each GitHub read can make several requests that count
against the signed-in account's API allowance. After a failed early read, Work map keeps the
measurement until it expires and then shows the failure. A later fetch can retry 30 seconds
after the failure. The last failure reason remains visible through the retry, with the
source unmeasured. Expired measurements may remain in memory until evicted on
a later observation or settings invalidation. Compass sends no tracker result to the session
summary or a model. The browser withdraws a retained measurement once its freshness time runs
out or a fetch fails. Tracker asks use the earliest expiry among the sources that declare
`ask_labels`. Local file rows stay available when tracker rows are withdrawn.

<a name="plan-reads-from-a-workspace-tracker"></a>

### Plan reads from Linear

Compass uses the installed `linear` CLI. A declaration selects a workspace and a project,
with an optional project milestone. The CLI contacts Linear with the credential it stored
for that workspace. Compass strips inherited account overrides, masks the global API key in the
CLI configuration, disables dotenv loading and puts an empty config file in the private working
directory to prevent discovery of ancestor configuration. A missing workspace credential refuses the
read. The project and issue URLs must name the declared workspace.

The CLI reads the project, resolves the optional milestone and queries the issues across all teams
within that selection. Titles, workflow states and available dates feed the same bounded capture,
redaction and freshness rules used for GitHub. Compass asks for up to 201 issue rows to detect the
200-item cap. The extra row must be a distinct issue in the requested project and, when selected, milestone. After validating it, Compass retains the first 200 rows and
leaves tracker asks unmeasured. The CLI applies its normal archive filter. For a whole project with milestone issues,
Compass reads the milestone list for step names and manual order. A failed milestone list or
unverified placement leaves the flat goal readable. One fixed API query in the declared workspace
asks the verified project for up to 50 milestone IDs, parent IDs and descriptions. Compass leaves
step completion text empty for unavailable or malformed descriptions. An incomplete page leaves
all completion text empty while keeping the verified steps.

The issue response includes assignee information, labels and blocking relations. Compass reads
blockers from those relations using the existing issue query. Linear's CLI returns up to 100
relations per issue without a completeness flag. Compass withholds blockers when the list reaches
that limit or includes a relation type it does not recognise. A declaration with `ask_labels` adds one read-only API query per complete issue read, scoped to the same workspace and run with
the same credential isolation and capture bounds. The query requests the signed-in account ID
only. Compass uses the assignee ID, label names and issue workflow type to compare issues
locally. It keeps the viewer comparison key, label names and whether each issue is open and
assigned to that account in the in-memory result. Temporary CLI output also contains the
assignee details and label metadata that the CLI returns by default. Publication drops account
IDs and assignee details. A matching configured label can appear in an item reason. A configured
`blocked_labels` rule reads the existing labels and abstains at the 50-entry cap. A published Linear
link is rebuilt from the declared workspace and either the issue key or the project's short ID under the
[host rule](#tracker-links). The URL Linear returns carries the issue or project name in its
path and is never echoed.

After membership is available for publication, an enabled source uses a fixed `linear api` query
in the same workspace to request the IDs, update times and descriptions of up to 20 member issues
at a time. Linear uses the same separate follow-up budget and revision-bound, memory-only
retention as GitHub.

Remove a declaration or start with `--no-plan-trackers` or `--no-plan` to stop tracker reads.
`--no-git` controls local Git reads independently. The CI-read switch controls Check progress.

### Published plan fields

`GET /api/plan` reads the plan on demand and serves the JSON with `Cache-Control: no-store`.
Only a direct loopback peer with a loopback Host can read it. Forwarding headers, a trusted
login proxy, an `--allow-host` name or a wider `--host` bind grant no access. Browser
navigations and cross-origin fetches are refused. An admitted request gets 404 under
`--no-plan`. A missing settings file returns only `state: not-configured`, which the page answers with a setup
prompt rather than a plan. On native Windows the same request returns the platform refusal, never
`not-configured`. Refused settings
return `state: refused` and a closed `reason`.

A tracker goal publishes its configured `done_when` as `doneWhen` through the same published-text
filter as its title. The filter strips unsafe control and formatting characters while preserving
ordinary line breaks, tabs, script and emoji joiners, and complete subdivision flags. It then
redacts credentials, reduces URLs to hostnames and caps the text.
The sentence appears whether or not a validated tracker link is shown, including when a privacy
marker withholds the link. If several current reads publish the same goal, the earliest entry
with a sentence supplies it and the newest read supplies membership.

Each goal's `steps` list has `n` (step number), `name`, `doneWhen` (text or null) and
`items` (published lane IDs). The same filter redacts credentials, reduces URLs to hostnames
and caps the step name and Done when text. A missing item row, incomplete or conflicting
membership, or an invalid step list yields `steps: []` and leaves the goal and its available
items in the flat list. Steps can carry names and completion text from the goals file, from
project milestones, or from GitHub direct sub-issues with children. A tracker step uses a
`Done when` line or the first sentence of its description or issue body. Compass masks links
and credentials in the complete text before choosing that line or sentence. It leaves the
condition empty when it cannot safely publish the excerpt as a single line. See the
[Work map contract](docs/design-work-map.md#published-plan) for membership and order.

For tracker items, `waitsOn` is an optional list of published item IDs and plain outside references
(GitHub `owner/repo#number` or a Linear key). Outside GitHub references require verified public
repository visibility. Compass publishes no outside blocker URL. The list holds up to 20 entries
and `waitsOnOmitted` gives the count beyond that cap when positive. An empty list means the read
found no blockers. Incomplete reads, contradictory identities and withheld references leave both
fields absent. The browser can derive Unblocks from
these rows. Compass makes no reverse dependency read.

A tracker item can publish `summary`, the first prose paragraph of the issue body or description,
up to 280 characters, and `checklist`, up to 20 lines of 200 characters each. Each checklist entry
has `text` and `checked`. Compass redacts credentials, reduces links to hostnames and removes
control characters, Unicode direction overrides and isolates from both fields. An ellipsis marks
shortened text. If a checklist exceeds 20 lines, the summary slot reports the limit and the
checklist is omitted. An unread body omits both fields. A body with no checklist omits `checklist`.
Compass reads the text after the item list, keeps the filtered text in the running board's
memory only, per source and keyed by issue and revision, and writes none of it to disk.
Set `"issue_text": false` on a source to turn off both text fields and their optional reads.
The tracker schemas supply no separate counts for Markdown tasks, so the switch also leaves
the counts unavailable. See the [issue text ruling](docs/design-work-map.md#ruling-10-issue-text).

A configured reply has `state: ready` and the following fields.

| Field | Published contents |
|---|---|
| `goals` | `id`, `title`, `doneWhen`, `lanes` (stable lane IDs), `steps` (ordered goal steps or an empty list), optional `stepsReason` (`no-steps` for measured absence or `unverified` when placement could not be established), `proposal` (`Proposed, not merged` for draft-only goals, null otherwise), `date` (a tracker due or target date, or null) and `additionalDates` (available tracker update and completion dates). Optional `itemCap` is the positive item limit when the displayed goal comes from a verified prefix of a capped tracker read. |
| `lanes` | `id` (the stable issue ID derived by Compass or the admitted brief slug), `title`, `doneWhen`, `state`, `date` (the tracker update time or the brief's date, when available), `additionalDates` (available tracker due and completion dates), `sessions` (board session keys, objects with `key` and `linkedBy`, or null), `sessionsReason` (explains an absent or partial list. See the [session join](#plan-session-join)) and `link` (the lane's tracker issue under the [host rule](#tracker-links), or null for a lane from a file or brief, or one without a validated address), plus optional `waitsOn` and `waitsOnOmitted`, `summary` and `checklist` as described above, and optional `reason`. A reason for a blocked, waiting or dropped item can name the mapped status, a matching configured label, the session harness, a mapped file state or a known close reason. It includes no tracker title, body, comment, session text or elapsed time. `linkedBy` names the matched branch, plan file folder name, or `lane_folders` entry and folder name. Compass omits explanations carrying private absolute paths and applies the usual credential redaction, URL host masking and 512-character cap to the remaining text. `state` follows the [item state rules](docs/design-work-map.md#item-states-and-precedence). |
| `asks` | `id`, `text`, `at` (the log time or null), `timeLabel` (`from the log` when timestamped, otherwise null), `source` and `lane` (its `id` and `title`, or null). |
| `trackerAsksEnabled` | Whether any tracker source declares `ask_labels`. |
| `trackerAsks` | Null when no source declares `ask_labels`, any such source lacks a complete ask read, signed-in accounts differ or come from different providers, or issue observations conflict about whether an ask or review rule matches. Otherwise one row per matching open issue, with `title`, `linkHost` (the tracker web hostname), `source` (the source label), `kind` (`review` when a matching label is in `review_labels`, otherwise `decision`), `itemId` (present only when the item is published), `lane` (the same ID or an empty string), `goals` (published goal IDs) and `link` (a validated issue address under the [host rule](#tracker-links), or null when none is available, in which case the page links `linkHost`). An empty list means a complete read found no matches. |
| `trackerAsksFreshForMs` | Null when tracker asks are unmeasured. Otherwise the remaining lifetime in milliseconds of the earliest-expiring source with `ask_labels`, including when the measured list is empty. |
| `design` | `title`, `summary` (always null), `decided`, `source` and `date`. |
| `tracker`, `inventory` | `title`, `group` (including the closed fallback `Status not recognised`), `source` and `date`. |
| `diagrams` | `title`, `caption`, `kind`, `source`, `date`, `linkHosts` and `body`. |
| `sources` | `label`, `kind`, `fileLabel` (the file's label from the settings, or null), `position` (the source's place among files of its kind in the repository or tracker declarations of its kind, or null when it is the only one), `state` and a closed `reason`. Tracker states are `ok`, `empty`, `refused`, `refreshing`, `retrying` and `expired`. A `retrying` source carries its last failure reason. Tracker reasons are `disabled`, `refreshing`, `expired`, `cli-missing`, `signed-out`, `rate-limited`, `timeout`, `not-found-or-inaccessible`, `partial-result`, `unreadable-output`, `limit-exceeded`, `cli-failed`, `missing-team-scope` and `unknown-workspace`, or null after a complete read or a verified capped prefix. Optional `itemCap` is the positive limit on a retained, capped tracker read. File sources include draft comparisons and refused lane folders. `link` identifies the page a retained tracker read came from, under the [host rule](#tracker-links), and null for every file, folder and brief source. Path-shaped repository labels are replaced with a numbered repository name. Path-shaped file labels are omitted. No field carries a local path. |
| `trackerRead` | Null when no fresh tracker result is included. Otherwise `freshForMs` is the remaining lifetime of the earliest-expiring result. `localGoals`, `localLanes` and `localSources` hold the rows for when all tracker reads expire, using the same fields as `goals`, `lanes` and `sources`. Each entry in `updates` carries `freshForMs` for the next deadline, the resulting `sources` rows, and `goals` and `lanes` changes. Each set of changes contains `remove` (row IDs) and `upsert` (replacement or new rows using the same goal or lane fields). |
| `unreadSessionStores` | The closed harness keys for stores Compass couldn't read in the board snapshot used for session matching. The list carries no paths, error strings or session identifiers. |
| `logRejected` | The count of rejected log lines, or null if the log could not be read. |
| `limits` | Compass cannot detect health information or confidential text typed into these sources. |

<a name="tracker-links"></a>

A tracker `link`, on a source, a lane or a tracker ask, is an `https` address on `github.com` or
on Linear's own web domain, and nothing else. Compass rebuilds it from parts it has already
validated: the declared GitHub repository, owner and number, the issue number and repository
from the issue's own checked URL, whether a project's checked URL was an organisation's or a
user's, and for Linear the declared workspace with the issue key (checked against the issue's URL) or the project's short ID (checked against the project's URL). It never
copies a URL from tracker output, and a Linear link never carries the name-bearing part of
Linear's own URL. A Linear milestone has no page of its own, so its source links to its project.
Every path part must be letters, digits, `.`, `_` or `-`. A link is dropped, and its row kept
without one, when credential redaction would change it or when a plan privacy marker matches its
owner, repository, `owner/repository` or workspace. A GitHub repository's `owner/repository` is
one more name a marker is checked against, so a marker without `/` drops exactly the links it
dropped before, and a `token` or `substring` marker such as `org/atlas` also drops
`my-org/atlas`. The page checks each link again before rendering it: an address
that is not `https`, names another host, or carries a user, password, port, query or fragment
renders as plain text. Opening a link is the reader's own visit to the tracker.

Linear reads can be refused for these reasons.

- `unknown-workspace` shows “Sign in to the declared workspace with your tracker CLI.”
- `missing-team-scope` shows “Set a default team in your tracker CLI.”

A date contains `label` and `at`. A missing primary date is null. The additional dates list
includes only dates the tracker supplied. Compass applies its credential
redaction to source text and replaces link candidates with their host before capping text. The
`link` fields are not source text: they are rebuilt under the [host rule](#tracker-links), never
copied from it. It masks
the rest of each link token through the next whitespace, including tails attached to Markdown links,
and drops destinations with no usable host. A host with a non-ASCII letter or combining mark, or
with an ideographic, full-width or half-width full stop between labels, is masked unnamed, and so is
one followed by a backslash, a full-width solidus, or an invisible character such as a zero-width
space before its path, because a browser and Python's URL parser read those hosts differently. A
trailing dot after a host is left out of its name. A host with one of those stops or a non-ASCII
top-level label counts as a link only before a path or a port, and its mask ends at the next
ideographic punctuation mark, so CJK prose that contains a full stop stays readable. A CJK top-level
label before a full-width solidus is read as prose. A bracketed IPv6 address before a port, path,
query or fragment counts as a link, and one with a zone after `%` is masked unnamed. An IPv6
address, a host before a full-width solidus or an invisible character, and a git remote whose path
holds a colon are masked with their whole token, back to the whitespace, quote or bracket before it,
so the mask covers any userinfo another link in that token would mask. When another link form starts
inside one of them, the mask runs to the end of the line, as that form's own mask can after an
unmatched quote. A host glued to a word, digit or hyphen before it counts as a link too, and so does
a `data:` URI glued to text. A `webcal:` or `web+name:` link is masked unnamed. A plain git remote
such as `git@host:org/repo.git` shows only its host. One whose path holds a colon, starts with a
slash or holds an `@`, whose host is an opaque scheme's name, or that is a Markdown link's
destination shows no host, since what follows the colon may be another link or a password. When an
`@` comes before the first slash of a path that holds a colon, the text before it is read as
userinfo of the remote after it. Userinfo before any of these hosts or before a `www.` host, such as
`user:password@`, is masked with the link back to the whitespace, quote or bracket before it,
because a password can hold `/`, `?`, `#` and `@`. Some prose stays masked because the same text is
a link elsewhere: a name ending in `.md`, a country's top-level domain, before a backslash; a word
glued to a dotted quad, such as `v1.2.3.4/x`; `image@sha256:` or `pkg@1.2.3:` before a path, which
git reads as remotes; and a CJK label after a full stop before `/`. When a link with a scheme, a
`www.` host or a dotted host before a path starts later in the same token, these forms mask only up
to it, its userinfo included, and name a host only if it ends before that and no backslash sits in
that userinfo. That link keeps its own mask and host, so these forms never show text the other forms
hide. The link scan's time grows linearly with the text. Each
source is capped, a repository file at 256 KB, a brief at 64 KB and the log at 1 MB, and the
slowest inputs found took under a second at 250 KB and under four seconds at 1 MB, where the
previous scan took 90 seconds or more at 250 KB. The lane ID rule applies to brief
slugs, log lane references, tracker lane cells, lane-folder settings keys and published lane
references. Each ID must
fit the slug grammar and pass through credential redaction unchanged. The cap keeps redaction
markers intact. It is 512 characters per text field and
8,192 for a diagram body, with up to 32 distinct hosts per diagram. The JSON excludes source
paths, refs, commit IDs, line numbers and raw status words that the grammar did not recognise.

<a name="plan-session-join"></a>

The session join uses working folders, when recorded, and whether each board row recorded its
session's end or a wait on the reader. Compass keeps this evidence in memory and uses the newest
published board snapshot, including the All sessions view when it published last. The snapshot
must still pass the board's freshness and validation checks to supply a session wait. Compass
reads only session keys
from the older snapshot to detect omissions. If the newest snapshot omits a session from the
older one, records a collector failure or finds a session store it cannot read, Compass publishes
`cannot-match` alongside any confirmed matches from the newest folders. This includes a store that
disappears after discovery, a Goose or OpenCode database that is no longer the file discovered
(never opened) or whose open cannot be shown to hold that file (the descriptor SQLite opened
is compared with the one checked, and where the platform lists no descriptors, as on Windows,
the open is reported unreadable), a database path with a different identity at the post-open
check, a worker store or session transcript that cannot be scanned, and an
existing Goose, OpenCode or Cursor database when Python lacks SQLite support. A store absent at
discovery or a readable empty store leaves coverage complete. Compass reads the OpenCode schemas
listed in [Compatibility](COMPATIBILITY.md#opencode-session-stores).

The default view also leaves coverage incomplete when its time window excludes a session without
an observed end. For Antigravity and Cursor, Compass checks an old worker's parent before
counting an omission. A parent already present in the view or with a confirmed end settles
the worker's coverage. An unreadable link or a parent whose activity cannot be established
leaves coverage incomplete. With `--no-events` or when a harness records no end, an old session
can still be running as far as Compass can tell. The store read failure and age omission flags
stay in the snapshot's private metadata.

Compass checks each session folder's ancestry under the declared privacy rules before comparing the
device and inode to the declared lane folders. It links a session when exactly one lane folder
appears in the admitted ancestry, and links it to no lane when two do. A session below no lane
folder, whose board row has not recorded its end, may join a tracker lane by its checkout's
branch: for those folders only, after the ancestry check admits them, Compass reads the
checkout's `HEAD` and, unless that file is detached, the repository's `config` and the worktree's
own config, for where Git keeps the refs, the `origin` URL and any `insteadOf` rewrite. For a
detached `HEAD` file it reads nothing more of the repository, config included, except that it looks
for an entry named `reftable` in the checkout's Git directory without opening it, since Git ignores
the `HEAD` file of a reftable repository; finding one leaves the branch unread. For a
repository whose config sets `extensions.refStorage` to `reftable`, it reads the branch from the
`reftable/tables.list` in the checkout's own Git directory and the tables it names instead of
`HEAD`. For a checkout on a branch it also reads that branch's own ref, to learn whether it is a
symbolic ref, and follows the chain as Git does (at most four branches, the limit Git's five
levels leave after `HEAD`) to the branch at its end: in a `files` repository, the branch's loose
ref file, if any, under `refs/heads` in the common Git directory (a linked worktree's main
repository; no symbolic ref lives in `packed-refs`), and in a reftable one, the common Git
directory's tables as well as the worktree's own. For a branch with no loose ref file, it also
reads the common directory's `packed-refs`, only to check that Git could read it: Git stops on
one it cannot, even for a branch it does not hold. These are the same guarded reads, with the
same 256-byte cap on a loose ref file, an 8 MB cap on `packed-refs` and the same table caps, and
no other ref files are opened. Tables
read for one board refresh are kept in memory for the rest of that refresh only, so the checkouts
of one repository share them. It reads `HEAD` and the config for every such checkout, whichever
tracker the lanes come from and whether or not a source lists `branch_repos`. Both
reads use the guarded plan file primitives: held directories, the privacy rules on every folder
walked, including the Git directory a linked worktree points to, no symbolic or hard links, and a
byte cap (256 bytes for `HEAD`, 256 KB for a config, 8 MB for `packed-refs`, 16 KB for
`tables.list`, 4 MB for one table and 8 MB for a stack of at most 64 tables). A table name must
be a plain name inside the `reftable` folder. Compass climbs from the session folder to the
nearest folder with a `.git` entry or a bare layout (`HEAD`, `objects` and `refs` at its root).
Before using a discovered bare layout, Compass reads `safe.bareRepository` once per Work map
reply. It checks the system file first, unless `GIT_CONFIG_NOSYSTEM` disables it. The path comes
from `GIT_CONFIG_SYSTEM` or from a verified installation layout of the Git executable on PATH.
Apple Git can load a toolchain config even with a system override, so an unverified macOS
installation leaves the system scope uncertain. Next Compass checks `GIT_CONFIG_GLOBAL` if set.
Otherwise it checks `$XDG_CONFIG_HOME/git/config`, with `$HOME/.config` as the XDG default,
followed by `$HOME/.gitconfig` when `HOME` is set. With `HOME` absent, only an explicitly supplied
XDG home can provide a default global path. Command settings inherited through
`GIT_CONFIG_COUNT` and `GIT_CONFIG_PARAMETERS` come last.

The repository config has no say in this setting. Compass holds and checks each protected
config directory against the privacy rules before looking up anything beneath it. It allows
verified platform directory aliases and reads up to 256 KB from each regular, single-link file.
Other links, relative or ambiguous paths, unreadable files, invalid settings and unresolved
includes leave the policy unknown. An unknown system location leaves the policy unknown unless
a later scope supplies a valid setting. Compass keeps only the decision for the reply. If the
setting is `explicit` or the policy is unknown, it leaves the checkout unknown before opening
the bare repository's `HEAD` or origin config.
Compass resolves any `.git` file and `commondir` pointer, then checks that the common Git directory
has searchable `objects` and `refs` directories that pass the privacy rules and are free of symbolic
links. If a bare repository points to a separate common directory, both layouts must pass.
Compass treats the checkout as unknown if a layout check fails, a discovery marker disappears
during the read, or bare and `.git` layouts overlap. For a session
inside a linked worktree's Git metadata directory, Compass leaves the branch unknown. Each
parent in the climb must be one the privacy walk admitted, so a folder moved after the walk
cannot lead into a private one. It runs no program, and `--no-git` stops these reads. The branch must be
`refs/heads/<name>`. A detached `HEAD` is no evidence. A `HEAD` naming a branch Git would refuse,
or a ref outside `refs/heads`, leaves the branch unread.
So does a branch that is a symbolic ref to a ref outside `refs/heads` or to a name Git would
refuse, a chain that loops or runs past the limit, and a loose ref file that is neither an object
name of the repository's length nor a symbolic ref, or cannot be read. Reasons include a symbolic
or hard link, an oversized file, a special file, a file where a folder should be, or a folder that
the privacy rules refuse, including one with more than 4,096 entries when marker files are set.
A directory at the exact ref path goes through the same guarded directory walk. If admitted, it
counts as an absent loose ref, as it does in Git. An absent loose ref names the branch only when
`packed-refs` is absent, or is a regular file under its cap holding only the lines Git writes
there, with object names of the repository's length. A `packed-refs` that is a folder, a link,
over its cap or holds any other line leaves the branch unread: Git stops on a file it cannot read
or parse, and Compass reads no file past its cap. So does any `packed-refs` when the config is
over its cap, because Compass then cannot tell that length. A repository with no config is SHA-1,
as Git takes it.
So does a repository whose `config` sets `extensions.compatObjectFormat`, in either ref storage,
because some builds of Git refuse it, and one whose `config` Git's grammar rejects. So does a
repository whose `config` Git would refuse for its format, in either ref storage: a format version
above 1, any `extensions` value Git refuses (even with a valid one on a later line), with version 1
an extension Git does not know, or with version 0 one only version 1 allows. So does a reftable
stack Compass cannot place: a table over a cap, linked or damaged (any table in the stack, as Git
reads them all), a table of another hash than the repository's `extensions.objectFormat`, a table
still missing after Compass reads the list once more (Git compacts a stack by deleting the tables it
replaced, so Compass reads the list again once, where Git keeps trying for a few seconds while the
list changes; a list or table replaced during the read is read again the same way), a deleted
`HEAD`, tables out of update-index order, a stack that would take more parsing than a fixed bound
(16 MB of names built, each record counted as at least 128 bytes), or a ref storage value Git would
refuse or that keeps the refs elsewhere. In each of these cases the
origin is still read, and it limits which lanes that checkout makes Compass unsure about. A `HEAD` that is neither a ref nor a commit,
or no `HEAD`, makes the checkout unreadable, because Git would then use the checkout above it.
From the remote, only its host and repository are kept, and only when the config names exactly
one plain URL for the remote named exactly `origin`, includes no other file, and no `insteadOf`
rewrite in that config or the worktree's own config covers the URL. Values are read as Git joins
them, so a continued `url` or `insteadOf` is one value and a continued line that begins with `[` is
never a header. Whitespace is read as Git reads it: a vertical tab or form feed is no whitespace,
so a config line that starts with one is a file Git rejects, and one at the edge of a value is part
of the value. A NUL byte is accepted in a comment or a value, as Git accepts it. A config that
names no `origin` remote means the checkout has none, unless the repository's common Git
directory holds a `remotes/origin` or `branches/origin` entry, which Git still reads as a remote
and Compass only looks for, never reads. Those two folders are held like every other folder the
read walks, so a `remotes` or `branches` entry that is a link, a file, a folder the privacy rules
refuse or one that cannot be read leaves the origin unknown. Git refuses to load a config with an
invalid remote, for every remote and not only `origin`, so the origin is unknown when any remote
has a `fetch` or `push` refspec Git would reject (checked against Git's refspec and refname rules,
and stricter than Git: a quoted refspec or one with a trailing comment counts as unclear, including
the quoted form Git writes for a branch or remote name with `#`, `;` or `"`), a
boolean key such as `mirror`, `prune` or `promisor` with a value Git does not read as a boolean,
or a key written without `=`. Compass is stricter than Git about booleans too: Git also takes any
integer, and Compass counts every integer spelled other than a plain `0` or `1` as unclear. A URL that is not valid UTF-8, or
has a space or a control or other non-printing character, leaves the origin unknown rather than
naming a repository Git never fetches from. Compass does not check the rest of what Git refuses,
so the origin is still named when the only fault is a bad remote in the user's global or system
Git config, or a value outside `[remote]` that Git refuses, such as a
`core.bare` that is not a boolean, a `branch.main.remote` with no value or a `fetch.prune` that is
not a boolean. Any other
config, including one with an include Git follows (`[include]` and `[includeIf "..."]`, not a dotted `[include.path]`, which
Git does not follow), a rewrite or section header Compass cannot parse, an `origin` it cannot
read, a URL with a NUL byte or a vertical tab or form feed at its edge, or a file Git's grammar
rejects, leaves the origin unknown, and so does an `origin` on a host other than github.com, such
as an SSH host alias. A rewrite in the user's global or system Git config is not read. The plan
source refusal reads the same grammar more widely: it still declines on a NUL byte, a lone carriage
return inside a header and every dotted include spelling, because there declining on doubt is the
intent. A branch that names exactly one lane's issue links the session to that lane; one that names
none or two links nowhere. A session no folder or branch links joins a lane when its first or
latest prompt, as its board row holds it, names exactly that lane's issue by its web address
(`https://github.com/owner/repo/issues/N`, or a Linear issue address in the source's workspace)
or as `owner/repo#N`. On Claude Code the first prompt may be a message another local session
sent this one (`first_prompt_sender`, see [Local history](#local-history-the-session-history-store)), so a session a peer asked to work on an issue joins
it the same way. This applies to ended sessions too, including one whose folder was not
recorded or cannot be looked up. A row keeps 140 characters of a prompt, so a link that ends a
prompt that long is ignored: its number may have been cut short. Two such issues in the plan, or one
that differs from the branch's, link nowhere and leave both lanes with `cannot-match`. The
prompts stay in memory. A prompt join publishes only `Its first prompt names this issue.` or
`Its latest prompt names this issue.` in `linkedBy`. A running Claude Code session no folder
links also joins the lane the branch of an edited file's checkout names, under the same rules
as its own folder's checkout: the folders of files it or its recently active subagents wrote,
read from the `file_path` of their write and edit calls (see
[the input allowlist](#irreversible-actions-hook-side-destructive-shape-matching)), at most
four per session, newest edit first. A call whose result is marked as an error, which is how a
refused edit is recorded, is not counted. They stay in memory. Such a join publishes `It edited
files on branch <branch>, which names this issue.` in `linkedBy`, unless the branch looks like a
path. An edited checkout only adds a session to its lane: the edits read are a sample, so they
never let another lane say none was found. A session whose end the board recorded joins by folder
or prompt, never by branch, because a shared checkout's current branch says nothing about what an ended session worked on. Several live
sessions in one checkout share its current branch, so each joins the lane that branch names. A
Linear key counts as a separate word in the branch, in any case: `orc-3-fix` names ORC-3 and
`orc-3x` names nothing. A Linear source may list `branch_repos`, `owner/repo` names (one to 32,
compared without regard to case). The key then names its lane only in a checkout whose origin is
one of those repositories on github.com, and a checkout whose origin Compass cannot place makes the
lane unsure instead. The list comes from the settings file, stays in the process and appears in no
reply, diagnosis or log. A GitHub number counts when it opens a path segment
(`1180-x`, `name/1180-x`), follows `issue`, `issues` or `gh`, or is written `#1180`, and only
in a checkout whose origin is that issue's repository on github.com. Dates and versions such as
`2026-12-01`, `1.2` and `2.x` name no issue, and nor does a number, `#` number or Linear key
followed by `.`, such as `py-3.12` or `#2.x`, unless a word of letters other than a lone `x`
follows the `.`: `1180.fix-typo` and `orc-3.wip` still name their issues. A successful join can
publish the matched branch or declared folder's final name in `linkedBy`. Compass keeps the remote
in memory. The session's working directory stays private. `sessions` is a list of references when
any session matched. Otherwise it is `[]` with
`sessionsReason` `none-found` when Compass could have matched the lane and no unresolved session
could belong to it. The evidence comes from an admitted lane folder or a checkout with a branch
that could have named its issue (for GitHub, a checkout of that issue's repository) and names
some issue. A branch that names none, such as `main`, is no evidence, since a session there may
drive any lane's work from another checkout. With no
matched sessions, the list is null with `cannot-match` when the lane has neither source of
evidence; when its declared lane folder was refused; when a session sat in two lane folders, or
on a branch naming two lanes' issues, one of them this lane's;
when a session checkout that might name it could not be read; when a session checkout's branch
could not be read and its origin allows the lane (Linear lanes whose repository rules allow
that checkout, and GitHub lanes of that origin's repository or every GitHub lane when the
origin is unknown or not on github.com);
when a session checkout's origin is unknown or not on github.com and its branch names the
lane's GitHub number, or names this lane beside such a number; when a session folder that could
be in the lane could not be looked up; when the lane's tracker sources name different issues for
it, or one names an issue and another none; or under `--no-git` when a tracker lane has no
usable folder or a running session outside the lane folders might be on its branch.
When Compass cannot place a session that could belong to the lane, the lane keeps any known
matches and carries `cannot-match`. This includes a running session without a recorded folder
and the cases above where the session's folder, checkout, branch or origin leaves multiple
possibilities. Other lists of matched keys carry a null reason. The list is null with
`not-checked` only for a cold snapshot. A private or deleted session folder joins no lane and
its checkout is never read. A privacy marker that matches a component of the recorded path
excludes the session before filesystem lookup, even when a parent denies access. After a
permission denial, Compass checks names of reachable target folders and the remaining names in
readable link text where lookup stops. This check follows up to 40 links. A matching name
excludes the session. If the link text is unreadable or the check needs a forty-first link before
it finds a match, the folder remains unexamined and affected lanes publish `cannot-match`.
The same exclusion applies when Compass can look up a folder's ancestry but cannot clear it under the
ownership rule or the marker scan cap. Folders above the user's own,
such as `/` or `/tmp`,
are checked under the privacy rules without the ownership rule; lane folders keep it, so they
never match one. If any session folder's path cannot be looked up, and no private folder on
that path explains it, every lane that session could be in publishes `cannot-match`, with any known
matches. A running session can affect any lane it could match. An ended session can affect only
lanes with a folder, and only when it has a recorded folder itself. A folder lookup that
refuses at every refresh still gives `cannot-match`.
That covers a folder the system refuses to open or list, and any error other than a missing
folder, a file in place of a folder or a link.

Plan text and its source diagnostics stay out of the board's session rows, event stream and
[local history](#local-history-the-session-history-store). Fetching the plan does not collect
session rows. Tracker CLIs use [temporary capture files](#plan-reads-from-github). Compass keeps
the [saved lane states](#saved-lane-states-for-the-session-summary) when the session summary and Git
reads are both on. It also keeps [screened tracker status names](#plan-settings-and-source-admission)
from complete tracker reads for diagnosis. `--forget` clears both.

### Saved lane states for the session summary

The SessionStart hook starts no program. It uses saved file-based lane states and leaves out CLI tracker results.
The board saves what it published instead.

| File | What it holds | Who writes and reads it | Age limit | Off switches |
|---|---|---|---|---|
| `compass-plan-states.json` in the Compass home | The time it was written, the SHA-256 of the `compass-plan.json` bytes it was built under, each file-based lane ID with its published `state` from the closed list above, and the lane IDs that serve each file-based goal on the main branch. No plan text, goal IDs, titles, dates, paths, session keys or draft goals. Owner-only (`0600`), at most 256 KiB. | `GET /api/plan` rewrites the whole file through a temporary file and a rename each time it builds a ready plan while `summary.enabled` is on and Git reads are on. With `summary.enabled` on, a board run with `--no-git` leaves the last file in place because it skips the local Git reads. A board that reads the settings with `summary.enabled` off deletes the file. A failed write leaves the earlier file to age out. The SessionStart hook and `--plan-slice` read it through the guarded state read, which refuses a symbolic link, a hard link or a file that is not an owned regular file, and reject duplicate keys, unknown fields, values of the wrong type, lane IDs outside the lane ID rule and states outside the closed list. They use it only while the settings file has the digest it names and while every declared local tracker and goals file is still admitted (by the board's metadata checks, with no Git): changed settings, or a repository that has gone or become private, read "not measured" until the board reads the plan again. It is never published. | 24 hours from the time it records. A file older than that, or dated more than 60 seconds ahead of the clock, reads as missing, and state and progress say "not measured". | Turning `summary.enabled` off stops new writes, and the next board read deletes the file. `--no-plan` writes nothing and removes nothing. `--forget` deletes the file. |

## Reaching a session's terminal (the focus command)

One feature asks the operating system to put a window in front of the operator. Compass already
knows where each session runs; when the reader clicks through to a session that is waiting on them,
the server runs one bounded command that raises that session's terminal, so the hunt across tabs
ends in one move.

### What runs, exactly

The command is a literal argv per named case, or there is no focus. A session matching no named case
is not focused, and the reader is told that rather than shown a control that does nothing.

Each argv is constant except for its target fields, and every one of those is substituted into a
fixed position rather than concatenated. No shell, no interpolation, and nothing from a request body
reaches any position. The tmux case carries three such fields, not one, and the grammars section
below states each one separately. Every command runs with stdin closed and under a timeout. A
failure is reported to the reader as a focus that did not happen, and never retried.

No working directory is set. The command does not run inside the user's repository, which is what
keeps Scope's repository-execution sentence meaningful rather than sidestepped.

### The named cases, and why the list is this short

Two arrangements are candidates today, because identification was measured for exactly two: a
session in a bare macOS Terminal.app tab, and a session in a tmux pane. The identifier differs by
harness even within one arrangement. A Codex hook keeps the controlling terminal and reads it
directly; a Claude hook does not, because its stdin is the payload pipe, so the device has to be
read one level up off the harness process. In a pane neither works and tmux's own client device is
what finds the window.

**One arrangement is now a named case and the other is not, and the difference is what was run.**
The socket-raise capture recorded that `switch-client` on a named socket moved the client it
was told to, with a negative control that held still recorded first. So the tmux socket case is
named, and it is what ships. The Apple Event case is not. The probe ran its arms and the one that
decides it, a daemon whose launching window has been quit, came back inconclusive: it moved a tab
but its two responsible-identity fields were null, so the record cannot say who issued the raise.
Until that is answered no Apple Event case may be named, and the paragraph below is why the bar is
set there.

This is the part most easily read too generously.
**The identification capture measured which identifier finds a terminal. It did not raise one.**
The capture says so in its own words: the lookup counts a tab and never activates one. So a raise command becomes a named
case only once it has been run and recorded, one case per platform, per multiplexer and per harness
where they differ, the way Usage quota reads requires a vendor's endpoint to be named before it
ships. A section listing commands nobody has run would repeat the failure of documenting bounds the
code will not accept.

**A tmux raise is two commands in two mechanisms, and the section admits that rather than hiding it.**
Selecting the pane is socket IPC to the tmux server; bringing the window that hosts the client to
the front is an Apple Event to the emulator. They fail independently, and the first is worth shipping
without the second: a selected pane in a client the operator then switches to by hand is the whole
value on a machine where the terminal is already visible. What the section forbids is reporting the
second as done when only the first ran.

**The two mechanisms carry very different permission costs, and the difference is measured.** The
socket path needs no operating-system permission at all. The Apple Event path is checked against the
Automation privacy permission, which macOS attributes to the *responsible* process rather than the
caller. Measured on the running daemon: after a double fork, a `setsid`, and three days re-parented
to `launchd`, its responsible process is still the Terminal window that launched it. So the sixteen
successful `osascript` calls recorded in the identification capture are that application automating
itself while its launcher is alive, which is an exemption rather than a grant.

The launcher outliving the daemon is not the shipping case; the daemon exists to outlive it. What
happens then is unmeasured, and the failure it risks is silent: an unbundled, ad-hoc-signed
interpreter carries no usage description, so a refused Apple Event returns an error the operator
never sees and cannot grant from the Automation pane. **No Apple Event case may be named until that
arm has been run**, and the socket case is not blocked behind it.

Linux and Windows are unmeasured, and the capture records them that way. Earlier desk research
suggested Wayland may not permit a background process to raise a window at all, and that Windows
Terminal has no documented way to focus a tab. That is research rather than measurement and this
document does not rely on it: both are simply not named cases, and either becomes one the same way
the macOS cases do, by being run and recorded.

**Not a named case means no target is recorded there, and that is enforced where the target is
stored rather than left to the raise to discover.** The device grammar below anchors `/dev/` and
admits no separator after it, so it refuses `/dev/pts/N`, which is the client device of every
terminal emulator, every ssh session and every mux-inside-mux client on Linux and the BSDs. A run
that recorded targets there would publish a focusable control for the ordinary Linux case and spend
two subprocesses answering false every time it was clicked, which is precisely what "A session
matching no named case is not focused, and the reader is told that rather than shown a control that
does nothing" forbids. So recording is gated on the platform the case was measured on, and
`focusable` is false on every other one. iTerm2 is unmeasured for the plainest reason, that it
is not installed on the machine that took the capture.

### The target, and what makes it safe to pass

The target is a **record shaped by its named case, not a single string**, and each field carries its
own grammar. The first draft of this document required every target to match
`^[A-Za-z0-9._-]{1,128}$`, the grammar `GET /api/observe` applies to a harness key and a session id.
That was wrong in a way that mattered: a tmux pane id is `%3`, and `%` is not in that class. The one
case needing no operating-system permission could not have shipped under it, and re-adding the `%`
in the argv builder is exactly the concatenation the previous section forbids.

So the grammars are per field, and each is as narrow as its field allows:

| Field | Grammar | Refused examples |
| -- | -- | -- |
| tmux pane id | `^%[0-9]{1,9}$` | `%3; rm -rf`, `-%3`, `%`, `%3 %4` |
| tmux socket name | `^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$`, passed as `-L`, a name and never a path | `-L`, `../x`, `/tmp/s`, `.hidden`, an empty string |
| controlling terminal device | `^/dev/[A-Za-z0-9][A-Za-z0-9._-]{0,119}$` | `--dangerously-skip-permissions`, `; rm -rf ~`, `../../etc/passwd`, `/dev/..` |
| tmux server pid | `^[0-9]{1,10}$`, compared and never passed as an argument | `-84321`, `84321;x`, `84321,0`, an empty string |

Every field is substituted into a fixed argv position and never concatenated, and a field failing
its grammar is not a raise.

**Each grammar refuses a leading dash in its own first character class rather than in a sentence
beside it, and that wording is the lesson of a reproduced command-injection defect.** An earlier
version shipped
`^[A-Za-z0-9._-]{1,64}$`, whose class contains a dash with nothing anchoring position 0, and review
reproduced a poisoned transcript filename turning a copied command into one that disables a
harness's permission checks. The first draft of this table repeated the same shape twice, and it was
caught only by running the patterns against the values the table claimed they refused. A raise puts
that class of value in an argv position rather than on a clipboard, so a prose promise that the
grammar does not keep is worse here than nowhere.

The device grammar anchors the literal `/dev/` prefix rather than allowing a path and checking it
afterwards, so traversal is refused by the shape rather than by a later resolve: no member of the
class after the prefix is a separator, and a leading dot is refused, which is what excludes
`/dev/..`.

Where a platform path builds a script rather than an argv, the field passes through the same
escaping the native notifier applies, and its grammar still runs first. **That is an escaping
precedent and not a permission one, and the difference decides what may be claimed.**
`notifications.notify_mac` runs `display notification`, a StandardAdditions command with no
`tell application` block, so it is never checked against the Automation privacy permission. A macOS
focus case would be the **first** Automation-checked call in this codebase, not the second, and
nothing about the notifier working says a raise will.

The record is derived from a session Compass observed, and reaches the runtime through an
authenticated event rather than through the focus request. That is the honest statement, and it is
narrower than the first draft's "never taken from a request body": on the only measured path the
identity arrives in a hook POST to `/api/events/<harness>`, which is a request body, from a process
Compass does not control. What bounds it is the capability on that route, which holds a forger to
the same operating-system user. The focus request itself names a session and never a target.

### The lookup is done at raise time, and an ambiguous answer is not a raise

Two measured facts make this a bound rather than an implementation note.

The device is not known to hold still. The identification capture's verdict field is named
`identifier_shape_held_still` and claims exactly that: two devices mask to the same shape, so the capture establishes that the
readings agree and deliberately leaves unmade the claim that the device itself stayed put. The case
where it demonstrably moves is tmux, where detaching and reattaching from another tab moves the
client device inside one session. So a target is resolved at the moment of the raise and never
cached across a session's life.

A device does not identify one window. macOS recycles the device, and the capture caught it: in one
arm three Terminal tabs matched a single device with one of them busy, because finished tabs still
held a device macOS had handed out again. A lookup returning more than one live candidate is
ambiguous, and an ambiguous lookup does not raise. Picking one would be the same failure as the
naive readings below, arrived at from the other direction.

A session with more than one attached client is refused. This is the third decline rule and the one
no lookup prevents: a target can be correctly resolved, unambiguous, and the only live candidate,
and raising it still takes the view away from every other client attached to that session. On a real
machine that is another person, or another agent. The rule is therefore about who else is watching
rather than about whether the target was found, which is why it sits beside the ambiguity bound and
not inside it.

Refusing is the operator's ruling of 2026-09-06, taken over the alternative of raising anyway and
disclosing it on the control. The reasoning recorded with it: a reader often cannot know who else is
attached, and a disclosure they clicked past is not consent from the person whose view moved. The
cost is that the shared-session case is not served at all, and the section says so rather than
leaving a reader to discover it.

**The rule is decided on one command and enforced by the next, and the gap between them is named
rather than narrowed.** `list-clients` answers, the count is decided, and `switch-client` is spawned
about six milliseconds later: measured at a 6.1 ms median and a 7.4 ms maximum over ten runs, that
being server-side client spawn rather than the 0.05 ms of Python between them. A client attaching
inside that window is raised anyway. tmux offers no conditional switch, and closing the gap would
mean a fourth command (a server-side `if-shell -F '#{session_attached}'`), which the "a command
other than one of the named cases" clause forbids outright. So the bound is stated the way the
`core.fsmonitor` hazard and the Apple Event arm each are, and the violation clause below measures
what the lookup reported rather than a state of the world this feature cannot hold still. The worst
outcome in that window is another attached client's view moving; nothing is escalated, disclosed or
written.

### What is never done

Nothing is typed into a terminal. No keystroke, no text, no newline, by any path. The ask lane's
direction invariant is unchanged by this feature, and any implementation reaching for `send-keys`
contradicts it outright.

No harness store is written. No file inside the user's repository is read or written. No native
permission prompt is answered, and no agent session's state is altered: the conversation is
untouched, no turn is started or stopped, and nothing is typed.

**What a socket raise does change is the multiplexer session, and an earlier draft of this document
denied it.** It read "the window moves, the session does not", which is false of the only mechanism
this feature ships. `tmux switch-client` resolves the pane to its window and moves the tmux
session's current window; every client attached to that session displays the change. The socket-raise
capture measured it in both positive arms, and reproduced it outside them by steering one client and
watching the other follow. The sentence is corrected rather than softened, because the bound below
rests on the mechanism being described accurately.

The raise reads nothing back: its standard output is discarded unread, so no pane content, no window
title and no pathname enters Compass.

**The two lookups that precede it do read, and saying so is the point.** The shared-session rule and
the ambiguity rule cannot be enforced without asking tmux which session a pane belongs to and which
clients are attached to it, so a section forbidding all reading would forbid its own bounds. What
those two commands return is bounded, held to the same grammars as any other field before it reaches
an argv position, used only to build the next command, and then dropped: none of it is stored,
published, logged or echoed to the reader. An earlier draft of this section said output was discarded
rather than parsed without qualification, which was false of the mechanism the same document
mandates.

### What the named case runs

The tmux socket case is three commands on the socket the session reported, in this order, or there is
no focus:

    tmux -L <socket> display-message -p -t <pane> '#{pid} #{session_name}'
    tmux -L <socket> list-clients -t <session> -F '#{client_tty}'
    tmux -L <socket> switch-client -c <client tty> -t <pane>

`tmux` there is the program a PATH element that is a full path holds, started by that path. When
no such element holds one, nothing runs and the button reports that no terminal was raised.

The first names the session and the server, and an earlier draft claimed less carefully that it
"proves the pane still exists". It proves that *a* pane with that id exists in whatever server holds
that socket name now, which is not the same pane. **A pane id is an ordinal on one tmux server, not
a name.** Kill the server, start another on the same socket name, and `%3` is somebody else's pane
in somebody else's session: reproduced on tmux 3.7c, where the second generation re-issued `%0`
upward and a raise on the stale target moved an attached client onto an unrelated window and
reported success. That is the misdirected raise Known and accepted names, arrived at without any
lookup failing. So the pid the server reports is compared against the pid that reported the pane,
and a mismatch is a decline. It costs no extra command, and it is also what makes a socket name that
resolves on a *different* server of the same user (the hook and the daemon need not share a
`TMUX_TMPDIR`) a decline rather than a raise on that server's pane.

The second is what the two decline rules are decided on: no client attached is nobody to raise for,
and more than one is the shared session this document refuses. **It is counted by lines, not by
values.** `list-clients` prints one line per attached client, and a control-mode client (a
`tmux -C attach`, which is what another agent driving the same session looks like) reports an empty
`#{client_tty}`. A reader that dropped empty lines would count two attached clients as one and raise,
which is the shared-session case this document refuses outright. A client the device grammar cannot
name is then a separate decline, decided after the count, so such a client is refused rather than
invisible. Only the third moves anything.

### What the command can still cause

This section does not claim the command executes nothing but itself, and the reason is recorded
rather than assumed. The git probe's contract used to carry the stronger claim, that it "neither
writes there nor executes anything the repository supplies", and DEC-11 retracted it because a
reproduction falsified both halves: hashing a tracked path whose committed attributes named a filter
driver installed four hooks inside the repository and ran the driver, through a path the probe's two
flags were never written against. A third flag now closes the write; the invocation is stated as a
residual, because no flag closes it. The general lesson is the one this feature most needs. A
bounded command can still cause a program to run through a path its bounds never contemplated.

So the honest statement is narrower. A multiplexer and a window manager are programs the operator
configured, and what they do when asked to raise a window is theirs. That is the same trust already
extended by running them, and it is the `core.fsmonitor` hazard in smaller form. Naming it is what
keeps this section from inheriting an optimism that has already been shown to be wrong once.

### Who may trigger it

The operator's own action, and nothing else. The route is a POST carrying a per-run capability, so a
document navigation cannot take this path and a local process without the token cannot either.

**The capability is minted for this feature and delivered to the page, and saying so is the point.**
The first draft said the route carries "the per-run capability `POST /api/events/<harness>` uses",
and that was unsatisfiable by the caller the same sentence names: nothing under
`compass_runtime/web/` knows about tokens, the page makes two `fetch` calls and one `EventSource`
with no header among them, and the per-run tokens live only in the state file at mode `0600`. It was
also the wrong token. The per-harness capabilities are derived per harness, so the token that would
focus a Claude session is byte-identical to the one `POST /api/events/claude` accepts, which is the
power to forge that harness's lifecycle state. Handing the browser that token to raise a window
would be a strictly worse trade than the raise is worth.

So focus gets **its own consumer key**, and it is delivered by injecting it into the served document
where the page bytes are handed to the server rather than by baking it into an asset. That seam
matters: the page's bytes are verified against `react.integrity.json` at load, and a token in an
asset would break that check and make them non-deterministic. Injecting after the load leaves the
verified bytes untouched. Only a direct loopback reader with a loopback Host and no proxy headers
receives the injected page. Non-loopback readers and readers using `--allow-host` names receive
the verified page without the focus capability.

Both halves of that matter and neither is decoration. A GET would repeat a gap this repository has
already been bitten by: an attacker page that gets the browser to open a Compass URL in a tab reads
nothing back, and the "a cross-origin document cannot be read" reasoning does not cover the side
effect. On the quota fetch that side effect was a credential read. Here it would be a window
appearing on the operator's desk.

**What the capability separates, stated exactly, because the first draft claimed more than it
buys.** Loopback is not a per-user boundary, and the token rides in the served document: any other
account on the machine can `GET /` and lift it, so against that account this route stands where
`/api/dismiss` does. What the capability actually separates is a page from a document navigation and
from a local process that never fetched the board. The absence of per-user isolation is a documented
exposure of the whole server rather than something this feature introduces or repairs, and Known and
accepted below says so in the same words.

A refused focus capability answers 403 with JSON reason `stale-capability`, so the page asks for
a reload only for that refusal. POST admission refusals answer 403 with `admission-refused`
and a fixed sentence about direct loopback and same-origin access, or `tunnel-port-mismatch`
with the matching-port sentence. A request that passes admission but not a loopback-only route's
own check answers `loopback-only`, described with the loopback-only routes below. Admission runs first; neither refusal echoes supplied headers.
Older clients still receive 403, and successful focus replies keep their single boolean.

A rate ceiling and an in-flight gate, so a repeated or looped request cannot repeat the raise. The
route's check order is deliberately **not** the one `POST /api/events/<harness>` uses, and the
difference is the security property rather than an inconsistency. That route answers an unsupported
harness with a 404 before consulting the capability, because a harness name is public. **A session id
is not.** So here the capability is checked first, then the ceiling, and the session is looked up
last: to a caller without the token a live session and one that never existed are byte-identical
403s, and the route is not an oracle for which sessions the board holds. The focus route emits no
404 on any path: an unsupported session is the same 200 `{"focused": false}` as any other
unfocusable one, and the feature being off is a 503 rather than a 404 because it is a run-wide fact
that leaks nothing about any session, where a 404 would read as a build too old to have the route.

The ceiling is claimed after the body is read rather than before it. The body read is blocking, and
a peer that sent a length and then trickled its body could keep it going for up to the 30-second
request deadline, so claiming a process-wide one-slot gate ahead of it let that peer hold focus
shut for as long as it kept sending. Nothing in the
body distinguishes one session from another, so reading it first adds no oracle, and the gate still
precedes the raise, which is what "cannot repeat the raise" asks for.

### What is published, and what is written to disk

The response is a single boolean saying whether a focus happened: true only when the raise command
itself exited zero, and false alike for a raise that was attempted and failed and for one that was
never attempted at all, so a declined lookup and an unknown session are indistinguishable from a
failed command. No target identifier, no pathname and no window title is echoed. Nothing is written to disk by this feature, and nothing
leaves the machine.

### The off switch

`--no-focus`, and one other flag turns it off as a side effect. The capability comes from the
observation coordinator, which does not exist under `--no-events`, so that flag disables focus too.
A reader of this line would not otherwise have that fact, and a feature with an undocumented second
off switch is one nobody can reason about.

The flag disables the feature for a run, and it mirrors `--no-git` at every one of that flag's sites, including the branch that forwards flags to a respawned daemon, so a restart cannot
re-enable a focus command the operator disabled. With the feature off no command runs at all and the
control does not render.

### Known and accepted

Any local process can run `--monitor`, as it can post directly to the loopback lease route. The
in-session typed-command guard is consent for the pre-approved skill command, not authentication:
an explicit `--session` sends no typed assertion, and a process able to write the transcript can
forge a typed record. Windows directory permissions are advisory as for the other private stores.


The Claude Code CLI that Compass starts for a reading, a summary or the Live monitor is told not to
persist a session, but it keeps its own local state under `~/.claude`, which Compass neither writes nor
prunes and has not measured. A press passes redacted session text through it once. The Live monitor
passes the recent window through it about once a minute while a browser or terminal holder drives
checks, so the same exposure repeats at that cadence. It is accepted rather than solved, because the
CLI's own storage is outside what Compass controls. Holder heartbeats, Stop, Pause all AI use and
caps bound the repetition; browser holders also have the 20-minute question and consent deadline. [The Live monitor](#the-live-monitor) owns the rest.

A row's attribution is unverified, as the ask lane's already is. A forged registration cannot make a
window appear, because the target comes from a collector rather than from a request, but a reader
who clicks is trusting a row Compass measured rather than one a session proved.

Raising a window is the first thing Compass does that it cannot undo and that is visible outside
Compass. A raise that lands on the wrong window puts a keyboard in front of a session the operator
did not mean to reach. The identification capture measured how that happens: for a session with no
controlling terminal at all, both obvious readings report a terminal, and it belongs to somebody else. So a
lookup that cannot identify a terminal must decline rather than fall back, and "the first ancestor
with a tty" and "an emulator variable is set" are both named here as refused readings.

### Violation

A violation of any boundary in this section is a security bug: a command other than one of the named
cases, a field reaching an argv position without passing its own grammar, any field beginning with a
dash, a target field concatenated into an argument rather than substituted into a fixed position,
an Apple Event case named before its arm has been run, a raise reported as done when only the
socket half of it ran, a keystroke sent into any terminal by any path, output read back or published, a working
directory set on the command, a focus triggered by anything but an authorized operator action, a
focus while the feature is off, a respawned daemon that re-enables it, a target resolved once and
reused rather than resolved at the raise, a raise on a lookup that returned no terminal or more than
one live candidate, a raise on a lookup that reported more than one attached client, or any read or write inside the user's repository.

## Usage quota reads (the quota fetcher)

The quota feature sends credentials but no session content. When the usage feature is on, the server polls each
supported vendor's usage endpoint so the dashboard can show quota windows: how much of the 5-hour
and weekly limits is used and when they reset, or for a vendor that meters spend rather than
requests, how much of the monthly billing period's allowance is used and when the cycle ends.

What is sent: the vendor's own OAuth access token, read from where the harness keeps it (the macOS
Keychain, or the harness's credential file on other platforms), carried in the request's
authorization header. Nothing else. No transcript content, no prompts, no paths, no project names,
no machine identifiers. What comes back is quota numbers: window utilization, reset times, and
per-limit entries. Session data never appears in either direction.

The endpoints, named exactly:

1. Anthropic (Claude Code, and any harness signed in with the same Claude subscription):
   `GET https://api.anthropic.com/api/oauth/usage` with the `anthropic-beta: oauth-2025-04-20`
   header.
2. Cursor: `POST https://api2.cursor.sh/aiserver.v1.DashboardService/GetCurrentPeriodUsage` with an
   empty JSON body and two headers, the bearer authorization and `Content-Type: application/json`.
   This is the RPC the Cursor CLI itself calls for its own `/usage` command, against the backend the
   CLI's config records. The credential is the session token in the macOS Keychain under the service
   name `cursor-access-token`. Read this next part before trusting the name: Cursor stores the
   identical value under `cursor-refresh-token`, so unlike Claude's quota-scoped token this one can
   also mint new sessions. Compass sends it as a bearer token and never exchanges it, and the
   never-refreshed rule below is what keeps that true. macOS only, because that is the only platform
   where the token's location has been verified; elsewhere Cursor is absent from the band rather than
   read from a guessed path.
3. Codex: no endpoint. Codex writes rate-limit snapshots into its own session files, and Compass
   reads them from disk like every other store.
4. Copilot: no endpoint. Copilot records its own per-request AI Unit consumption in a local session
   store, and Compass reads that from disk. Its remaining entitlement is not published locally and
   is not fetched.

No other vendor is polled. A new vendor's endpoint must be named here before it ships. These
endpoints are not documented for third-party use: a vendor can change, break, or block them at any
time, and a failed poll means an empty tile, never a retry storm.

How the request travels: over HTTPS only, straight to the named host. The client refuses any URL but
the two above before resolving anything, reads no proxy setting from the environment or the system,
and follows no redirect, so a 3xx answer ends the poll with no second request. One deadline (ten
seconds) covers DNS, connection, headers and the body, so a response that trickles in cannot hold a
vendor's poll open. This is the same transport the daily update check uses.

Token handling is read-only, one way, and never expands:

- The token is never refreshed. Refreshing from outside the harness can race the harness for its
  own session. A token the harness would refresh by itself, or one a vendor refuses, switches that
  vendor's usage display off and says which of the two happened; the remedy always belongs to the
  harness. This rule is what bounds the Cursor credential noted above: a value that could mint
  sessions is only ever presented as a bearer token, so the extra capability is never exercised.
- The token is never written to disk, never logged, and never served. `/api/data` and every other
  loopback endpoint must not carry it, in any form.
- Reading the token adds no write access anywhere. Harness stores stay read-only.
- The token is sent as read, less surrounding whitespace, or not at all. A token holding any other
  character outside visible ASCII, such as a line break, is refused before a request is built, and
  that vendor stays out of the band as it does when no token can be read.

Consent and the off switch: the feature is on until the reader turns it off, and the line saying so is
on screen whenever it can act. Your AI allowance at the top of Sessions and the project's Usage
and alerts view say that quota is read with the Claude Code and Cursor logins on this machine and
that no session content is sent. Choose Turn off quota reading to stop it for this browser origin.
The line then states the off state and offers Turn on quota reading. In Settings, **Show my AI
allowance** offers **Turn off** and **Allow** for the same browser choice. `--no-usage` disables
the feature for a run regardless of the stored setting.
With the feature off, Compass's network surface is exactly the three loopback-bound kinds of component
described above, and nothing is fetched.

**Amended 2026-10-27 (owner): on until turned off.** The page now adds `usage=1` to every request unless
the stored answer is `declined`, so an unanswered page, an unrecognisable stored value and storage the
browser will not read all fetch. The four-sentence question that used to stand before the first fetch is
gone; the one line above replaces it. Nothing else in this section moved: what is sent, the endpoints, the
token handling, the five-minute floor, the server's refusal of the parameter on a document navigation, and
`--no-usage` are unchanged. The paragraph below records the rule this replaced.

**Answered, not assumed, a change of 2026-09-04, replaced 2026-10-27 by the amendment above.** The mechanism is the `usage=1`
parameter: the server fires the fetch for no request that omits it, and the page adds it only while
the stored answer is `granted`. So an unanswered disclosure reads no credential and makes no
request, and neither does a declined one, and an unrecognisable stored value counts as unanswered.
The server enforces its own half rather than trusting the page: it ignores the parameter on a
document navigation, so a cross-site link that opens `/api/data?usage=1` in a tab is served the
body and arms nothing. That check is what makes the sentence above a property of the system and
not only of the page's URL builder.
This paragraph previously described the banner as shipped when the page had no banner, no configure
control and no stored setting at all: the next-UI promotion had dropped them, the page consequently
sent the parameter never, and nothing failed because nothing bound this paragraph to the page. The
promise was true only because the feature never acted. Restoring the surface and making the page
ask, in that order, repaired it. `frontend/src/capacity/UsageConsent.test.tsx` and `frontend/src/api/bootstrap.test.ts` bind the builder and the mount, and
`test_quota.NoFetchWithoutConsentTest` binds the server's refusal, so neither half can go missing
again without a red test.

Polling posture: responses are cached, and at most one request per vendor is made every five
minutes. No polling happens while no dashboard page is connected. `--diagnose` never triggers a
fetch; its output stays a report of local paths only.

A violation of any boundary in this section is a security bug: a request carrying anything beyond
the token, a token reaching a log or a loopback response, a refresh attempt, an unlisted endpoint
(including one reached by a redirect or through a proxy), or a fetch with the feature off.

Not every harness needs that request. One publishes its own quota to a user-configured command:
Antigravity pipes a state payload, including a `quota` object, to whatever its status-line setting
names, and a user who points that at `POST /api/usage` gets the same display with no credential
read and no outbound request at all. That payload also carries an account email and a transcript
path, so the receipt is never stored or served as it arrived: only the derived window percentages
and reset times are kept, built into a fresh record field by field. `--no-usage` stops this too: the
quota fields are dropped before storage, so nothing is retained and nothing reaches the band, and
the request still succeeds so a status line never sees an error. The dashboard's own switch is
narrower, and deliberately so. It governs the outbound fetch and the display, which is all it can
govern for a harness that publishes its quota locally: with it off, a pushed receipt is still kept
and still served on the loopback port, exactly as a disk-read tile (Codex, Copilot) is. Withdrawing
retention for a run is what `--no-usage` is for.

Claude Code can hand its quota over the same way, which matters when the fetch finds no token: Claude
Code can keep its login in a Keychain item whose name it derives from its own environment, and Compass
reads only `Claude Code-credentials` and never searches for another. Claude Code passes its status
line command a JSON payload that, after a session's first reply, carries
`rate_limits.five_hour` and `rate_limits.seven_day`. A user's status line pipes that payload to
`--forward-usage`, which posts the two windows' `used_percentage` and `resets_at` and nothing else:
not the session id, the transcript path, the working folder, the model, the cost or
`rate_limits.spend_limit`. It reaches only `POST /api/usage/claude` on `127.0.0.1`, starts no
dashboard and prints nothing. No credential is read and nothing leaves the machine.

The route admits only a direct loopback peer with no forwarding header, so a board exposed with
`--host` refuses it with 403 to a LAN client even under `--allow-host`. Its body is capped at 2 KiB
on the declared length, before any read. The server rebuilds what it keeps from those four numbers
alone, refusing a percentage outside 0 to 100 and a reset that has passed or lies further ahead than
the window is long, plus five minutes. What it keeps is in memory only, in Claude's own receipt slot,
apart from Antigravity's: per window, a percentage, a reset time, when it was last reported and when
its figure last changed. A body with no usable window stores nothing and erases nothing. A window
drops from the board once its reset passes, or once no session has reported it for the activity
window. Where the credential fetch also has a reading, the two merge into one Claude entry by the
rule in [Q-13](docs/design-usage-quota.md#q-13); the fetch's per-model rows stay while its weekly
window is the one shown. `--no-usage` drops the windows before storage and still answers success.

The page's Turn off quota reading is a display switch in this browser. It hides Claude's and
Cursor's figures, from either source, in Your AI allowance on Sessions, in a project's Usage and
alerts view and in Needs you's quota warnings, and stops the credential fetch. It does not reach
the server: while it is off, figures Claude Code's status line forwards are still received, kept and
served in `/api/data` on the loopback port, as Antigravity's receipt is. `--no-usage` is what stops
the dashboard keeping them.

Any process on this machine can post to the route, as it can to every loopback route (see Known and
accepted). Within one window it cannot lower a figure, because the higher one is kept. A post with a
later reset does replace the window, so a local process can make the tile read low, but only while
it keeps posting: once the forged window has gone five minutes without a post, the next genuine post
replaces it. Two Claude accounts on one machine share the one slot, because the payload names no
account; when one stops reporting, the other's figures take over after five minutes, at the other
account's next post.

## Light harness usage (asking a harness a bounded question)

Compass was built to sit outside harness usage: it watched, and it spent nothing. DEC-14 changed
that on 2026-09-04, because several of the answers the dashboard most wants to give cannot be
derived from a transcript by rule (whether a quiet session died or finished, what happened while
the operator was away, what a session's actual goal is rather than its opening instruction), and
each of those shipped withholding its answer instead. Compass may now ask a harness a bounded
question and consume a little of the operator's own capacity doing it.

The observer model is the first implementation of this pathway, deriving a session's goal line, and
the reading lane is the second, reading a session against the words the reader saved against it.
The Claude Code reading producer is the third: built behind its own gate, which the owner's
acceptance opened on 2026-10-02 without a passing check.
Each has its own entry below naming what it sends, what it asks, and what it caps. Future harness
callers need their own entry.

What makes this different from every other boundary in this document: it is the only one that sends
the operator's own words off this machine. The quota poll carries a token and numbers. A harness
invocation carries session-derived text, which is why invariant 1 names it separately rather than
widening the quota exception to cover it. The consent below is not the quota fetch's: a call a
reader's action starts runs only on that action, and an unasked check runs only under
`--unasked-readings` and DEC-18's preconditions. Every kind of call announces itself the first time
it runs. Pause all AI use stops every model call ([the list](compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)); Turn off
summaries stops session summaries alone. `--no-observer-model` refuses all of them for the run, where `--no-usage` is a startup flag
alone.

The bounds, all of which hold together:

- Opt-out, with a notice, for a call a reader's action starts. Ruled 2026-10-19 by the owner
  ([DEC-28](docs/design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts));
  this replaces the former "Opt-in, and off until answered" bound for reader-started calls.
  - What it covers: every model call a reader's action starts, and nothing else. That is a session
    summary (made when a finished session is opened, or on Update summary), a reader-requested
    Check progress (its consent step goes), Claude Code tool output on such a reading (included by
    default), and a Codex goal summary (on by default). Such a call runs without a prior question.
  - What it does not cover: unasked checks. No reader action starts them, so they stay off by
    default behind `--unasked-readings` and DEC-18's preconditions. Codex also requires an explicit
    grant for the current destination; Claude Code uses the owner's acceptance without a separate grant.
  - The notice. The first call of each kind on this machine shows a non-blocking notice naming
    what is sent (the words, and tool output where it is included) and to which provider and
    destination, with a one-press off switch beside it. A changed destination or a wider content tier
    shows the notice again, naming the new destination, rather than a blocking Allow. It is disclosed this way, and
    not left silent like the quota fetch, for a stronger reason: this one spends their capacity
    rather than reading a number.
  - The master switch. Pause all AI use stops every model call
    ([the list](compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)) until Resume AI use. Compass stops sending session text to Claude Code or Codex, so it
    uses none of your tokens, and stays paused until you resume. An answer of off already stored
    is kept across upgrades. A running summary stops at its next part and a spawned call is cancelled.
    Turn off summaries affects session summaries alone. While paused, that control stays visible
    and disabled with "Model calls are paused" beside it. Pause and Resume never change the stored
    summaries answer; resuming restores the switch exactly as the reader left it.
    `--no-observer-model` still refuses every model call. `--allow-tool-output` and
    `--observer-model` are accepted no-ops for one release.
- Goal summaries are on by default. The browser still sends `observer_model=1` on the focused
  refresh that the reader starts; a document navigation never authorizes a call. Quota consent
  does not authorize sending transcripts. This parameter is not per-user authentication: a local
  process can imitate it. The per-session in-flight gate and prompt and time bounds limit that
  exposure. No per-run event capability is implemented
  on this route. Goal calls are not charged to the 100-attempt rolling cap below and have no rolling
  cap of their own: what bounds them is one call in flight per session, the refresh guards, and a
  focused refresh reaching only its session and up to three active child sessions.
- The operator's own harness, never a Compass credential. Compass invokes the harness the
  operator has already installed and signed in, non-interactively. It holds no API key, reads no
  new secret, and adds no endpoint to the list in Usage quota reads. Nothing about token handling
  changes, because there is no new token. A future feature that wanted to call a vendor API
  directly would be a different decision needing its own endpoint entry there.
- Redacted before it leaves, and bounded after. What is sent is prompt-derived text, so it goes
  through `records.redact_secrets` first and the bound second, the same order and for the same
  reason Published text gives. A key pasted into a prompt must not be handed to a subprocess any
  more than it may be published to the page.
- One bounded question. The generated prompt has a byte cap and the subprocess has a timeout.
  Codex is invoked ephemerally with user configuration and rules ignored, in a read-only sandbox.
  Explicit CLI overrides disable shell execution, hooks, plugins, apps, subagents, browser and
  computer tools, image generation, web search, and automatic project/skill instructions, and ask
  for no MCP servers (`--config mcp_servers={}`). Measured on codex-cli 0.167.2 with the provider
  pointed at a closed loopback port, it is `--ignore-user-config` that keeps an MCP server
  configured under `CODEX_HOME` from starting; the override alone did not, because a `--config`
  table merges into the loaded one. Codex runs in a fresh owner-only (0700) empty folder made where
  a Claude Code reading's is (`observer.reading_workdir_root`), empty and private, and
  the folder is removed on every path the call returns by, a timeout included; when no such folder
  can be made, nothing runs. `--ignore-user-config` skips only `CODEX_HOME`'s `config.toml`: the
  system files `/etc/codex/config.toml`, `/etc/codex/managed_config.toml` and
  `/etc/codex/requirements.toml` still apply, and any of them can define an MCP server, a hook or
  a model provider. Each is read as present or absent, not parsed: while one exists the
  destination names nothing, and no Codex lane is refused for it, the owner's 2026-11-13 ruling
  for Claude Code's managed hooks ("Unname, don't refuse") applied to a server or hook that could
  be handed the reading. `requirements.toml` was added to the list from the 0.167.2 binary's
  strings, which name it as enforced policy that can require a model provider and run managed
  hooks. `codex` and `claude` are found on `PATH` with every element that is not rooted
  removed (`rooted_path.which`, the rule `git_status.executable` applies to `git`), and the
  answer must be rooted too, so a driveless `\tools\claude.exe` is refused on Windows. On
  Windows the elements are walked by hand with PATHEXT, because `shutil.which` there looks in the
  current folder first and a planted copy would hide the real one. The child's environment is an allowlist
  (`observer.codex_environment`): the account and locale basics, temp folders, proxies, CA
  bundles and system trust (`NODE_USE_SYSTEM_CA`, `CODEX_CA_CERTIFICATE`), `OPENAI_*` and a
  verified `CODEX_HOME`. `NODE_OPTIONS`, `OTEL_*` and everything else stay behind. While
  `CODEX_HOME` is set and fails the check `CLAUDE_CONFIG_DIR` gets (below), or no such folder can
  be made, nothing runs, rather than a call signed in under the default folder's account; a
  reading asks this before it is charged (`observer.codex_refusal`), so a refused one spends
  nothing and publishes the reason `settings-refused`, never a failed call and never "the Codex
  CLI was not found".
  These flags are not a proof of an empty tool set across Codex versions. The installed CLI and
  its provider remain a trust boundary; live tool suppression and provider retention are not
  verified by the dashboard's tests. Claude Code has no read-only sandbox to invoke, so its
  reading call is bounded by CLI flags alone; [its own entry](#claude-code-reading-calls) lists
  them.
- Visible spend. Model metadata records whether a call ran or was refused. Provider token usage
  is not measured by this prototype; it must not present a zero cost as if it had measured one.
- Off switch. `--no-observer-model` disables calls for a run regardless of consent and overrides
  the default-on goal summaries and session summaries. `--observer-model` is an accepted no-op for one release.
  `--no-harness-usage` is an alias for that rollback. The explicit off state
  survives daemon respawn.
  The off switch refuses unasked checks as well: with it set,
  `--unasked-readings` attaches no lane, starts no reading, and the page reports the lane off.

A violation of any of those is a security bug: an invocation with the setting off, an invocation
with the Codex grant unanswered for an unasked check, a reader-started call whose first run of its kind shows no
notice, an invocation carrying unredacted text, a credential read that this section does not name, tool access
beyond the documented CLI boundary, or an unbounded or untimed call.

What is accepted rather than solved: the invoked harness is another program with its own logging and
its own retention, and what it does with a prompt is outside Compass's control. That is the same
trust the operator already extends to that harness by running it, but it is a real transfer and it is
stated here rather than implied.

### Reader-requested permission and rolling budget

The first Check progress press runs and shows a non-blocking notice naming the provider,
destination and content sent, including the agent's words and tool output where included. No prior
Allow is needed. A notice is recorded per kind and provider on this machine; a new destination, a
wider content tier or a tool-output destination the last notice did not name shows it again, and a
narrower press to the same destination does not. Goal summaries use the same
notice mechanism and are on by default on a focused refresh carrying `observer_model=1`.

The answer and notices live under `COMPASS_HOME` (by default `~/.compass`) in
`compass-reading-permission.sqlite3`, shared by tabs and respawned daemons. Pause all AI use and
`--forget` store an explicit off, block readings, goal summaries and session summaries, and clear their notices, so after
`--forget` they stay paused until Resume AI use. Resuming shows the notice again on the next call. An off
saved by an older build stays off after upgrade; an old Allow reads as on, including an older
build's Allow given after its own off, which left that off's other rows in place. `--no-observer-model` refuses every model call for the run.

The same SQLite store holds the independent summary answer and ledger described under
Session summary calls, that reading answer, notice rows (kind, provider, destination, content
tier, tool-output destination and time), model-attempt timestamps and, for 30 days, the
random id of the job each attempt was charged to, never session ids or content. A transaction reserves
one of 100 reader-requested attempts in a rolling twenty-four hours before the model starts. Eligibility checks and a known missing CLI spend nothing; a failed
or timed-out attempt keeps its reservation because the provider may already have spent capacity.
Concurrent processes share the transaction bound. A denied or corrupt store fails closed. The page
reports the cap, once it is spent, and the earliest time another attempt can be admitted. Turning permission off,
back on, or forgetting it does not erase unexpired spend timestamps or refill the budget.

SQLite failures while saving Allow or Pause all AI use, or admitting an ordinary reading,
log SQLite's error name and numeric code for diagnosis. These warnings contain no exception text,
database path or reader content; the failed operation still returns `store-unavailable`.

The store is created owner-only; SQLite is required for this permission path. Every
reader-started model call (progress checks, goal summaries and session summaries) records its notice
there, so without `sqlite3` or a writable state directory each is refused as `store-unavailable`. Deleting the file
manually can reset its budget, as can any other modification by the owning local user. The cap
bounds requests through the HTTP route, not a hostile owner editing their own files.

Legacy explicit Allows remain per provider, bound to the disclosed destination and content tier.
An explicit Allow covers every session routed to that provider.
They govern Codex unasked checks, which require a stored words-only Allow covering today's
destination. The Is it on track? card's "Allow Codex to run unasked checks" toggle deliberately writes or
revokes it through a separate `unasked_grant` body on `POST /api/reading`. It requires the startup
flag and a loopback non-navigation press, and refuses while paused
(409 with `model-calls-paused`, the pause kept) or under `--no-observer-model` (503). It adds no route.
A harness with no session record reader refuses a grant with `409 no-record-reader` and stores
nothing. Current provider and destination matching applies to granting. While the unasked controls
are on, every stored Codex grant, including one saved for an earlier destination, is revocable
from any session's Is it on track? card. An unreadable session keeps its explanation beside that switch.
A grant saved for an earlier destination is shown as checked, with the server's explanation that
it does not apply now because where the words go changed. Needs you does not ask for permission
while a Codex grant is stored. Revocation deletes coverage without pausing requested readings.
Check progress, an older page's `allow: true` and Resume AI use never write it. Pausing and then resuming AI use clears
it. Claude Code unasked checks use the owner's acceptance and need no separate stored grant.
The board's `dormant` publishes the revoke note separately from `rebind`'s advice to allow again.
The board's `providers`, `words`, `rebind` and `tool_output` retain their explicit-coverage meaning;
reader-started calls use the off switch and notices instead.

The destination is resolved again at a reading job's reservation. If it moved after the press,
the job refuses `destination-changed` before spending or sending. The CLI reads its own settings
again at launch, so a change between reservation and launch is not caught. Once the reader reviews a changed
destination, a new press runs with a new notice. An explicit `allow: true` press still binds the destination
it names: a stale destination answers `409 destination-changed`, and an absent `words_destination`
answers `400 page-outdated` without recording an Allow.

An unnamed destination is `""`: two endpoints Compass cannot name are indistinguishable, so their
move cannot trigger a new notice. This includes every Windows destination and every Codex base URL
under `OPENAI_BASE_URL` or `OPENAI_API_BASE`. An unnamed legacy Allow keeps covering every endpoint
it cannot name, including every destination on Windows. Tool output is not sent where its destination is
unnamed. Pause all AI use and `--forget` revoke all providers; schema triggers also clear notices,
other provider answers and grants when an older build writes its legacy off. The 100-attempt cap
is shared between providers and reports `daily-cap` when spent.

Which provider a press reaches is decided before the press, by `reading_route.resolve`, from the
session's harness and this machine. The page shows that route's disclosure, naming the receiver,
its vendor and whose capacity is spent. The route resolves the provider again from the payload's
harness. If the provider the page named is no longer the one that would run, it answers 409 and
writes no consent and reserves nothing; if no provider can read the session, it answers 503 with
the reason. Check progress makes one model call per press. Explicit long analysis makes the
bounded sequence described below on the same captured route. If its CLI is missing at launch, or the call fails, no other
provider is tried.

For an ordinary Check progress request, the client must echo the displayed route's
`consent_token` in `POST /api/reading`. The board compares it with the route it resolves
for this press. The digest covers the harness, provider, model, destinations, kinds of
content, tool output rules and pull request setting. The [send rules](docs/design-reading-a-session.md#what-a-progress-check-may-send)
list the exact inputs. Anyone who can read the board can echo the digest. It grants no
permission, stores no answer and cannot prove that a person read the disclosure.

After the revision and route checks, a missing or malformed digest returns 400
`page-outdated` with a reload step. A different valid digest returns 409
`send-settings-changed` with the current route. Neither starts a job, saves a draft,
records a notice, reads CI or spends an attempt. A prior goal save or a legacy Keep
settlement (including any draft it saved) stands. Review What is sent before pressing again.

A press names the revision its page drew. The route checks it against the annotation store read
from disk under the store's lock, not this process's copy, before the route, any Allow write and
the job, and checks the entry it hands the job again the same way. A save another dashboard on
the same home made in between, or one landing between the check and the job, answers 409
`revision-changed`, so the model never reads words the page did not show. When that read cannot
be made, the press answers 503 with `annotation-store-busy` (another dashboard held the store past
the wait) or `annotation-store-unavailable` (the store cannot be read), never that the session has
no words, and nothing is started or spent.

### Long analysis

Long analysis is a separate explicit press for native Claude Code session sources, including
admitted subagent records. Its model is the disclosed requested-reading route, which may be
Claude Code or Codex. Check progress remains one call. The long preview reads saved intent,
route settings and source metadata, not transcript bodies or remote CI checks, and reserves
nothing. `GET /api/reading-long-plan` is loopback-only, refuses document navigation and invalid
session queries, and is unavailable under `--no-annotations`. Start uses `POST /api/reading`
with `mode: "long"` and the preview binding; it refreshes authority rather than trusting the
preview. The [long-analysis design](docs/design-long-analysis.md) explains the evidence contract.
These loopback and fresh-binding checks are not authentication against another local process.
Such a process can request a bounded multi-call analysis under the same permission and quota
gates; the page's separate button is not an additional security boundary.

A plan permits at most 16 evidence calls and one final reconciliation call. Each prompt is
bounded by the smaller of the saved prompt preference (512 KiB by default, at most 2 MiB) and
the route's allowance. The aggregate input allocation is 16 MiB, counting repeated context each
time it is sent. Each reply is bounded at 8,192 bytes. Every reserved call shares the progress check's
100-attempt rolling twenty-four-hour cap; failures and refusals after reservation keep their
charge. The final slot's ordinal is 17 even when fewer evidence calls ran. It is not a spend
count. No automatic retry, resume, shortening or provider switch follows a failure.

The native source and analysis share limits of 256 MiB of actual source I/O, including verification
rereads, 512 source pages, a 256 MiB retained Python object graph and 1,048,576 graph objects.
The graph limit is not a process RSS bound. Source collection, CI acquisition, prompt preparation
and response processing share 60 seconds of accumulated preparation; model waits are excluded.
The whole job has 30 minutes, and each model call retains its 180-second timeout. Before a call,
the full timeout must fit the remaining job allowance. After the final response, currentness and
publication still check the elapsed job deadline without reserving time for another call.

The worker retains admitted raw records and verified words privately in memory while preparing
the reading. Complete messages are masked and normalized before splitting, under the existing
named-form and credential-shape rules, not a guarantee that every secret is removed. Ordinary
message admission remains bounded at 256 Ki characters. A strict whole final reply still needs
its existing 32 MiB parent-scan, 1 MiB record and 16,384-character word limits, and must fit as
one complete row. Larger source and prompt limits do not waive those proofs. Candidate model
prose is sent to the final call as explicitly untrusted navigation, remains unstored, and never
becomes source evidence or a citable entry. Stored readings do
not enter later prompts.

Required source or evidence gaps withhold a new assessment. Where all evidence passes succeeded
but the final prompt cannot restore every ordinary agent message, a partial reading may retain
only original-supported local structural departures on outcome lines. It cannot establish that
the whole goal was met, that something is absent, or that the agent's account is correct. The
existing evidence and request-age guards still apply. A withheld or cancelled attempt leaves an
older assessment visible; a qualified partial reading may replace it.

Word-free markers live under `state_dir/reading-long-jobs/`, at most 128 files of 131,072 bytes
each. They hold job and owner identifiers, process and publication identity, plan and binding
hashes, times, pass state and bounded diagnostics, never source words, prompts or candidate
prose. The permission SQLite store also holds job and per-pass bindings and reservation receipts
for restart accounting, under its 30-day retention. These identifiers are not anonymous data.
Accounting distinguishes exact totals, known minimums and unknown counts; prompt and reply
allocations are not provider tokens, prices or network receipts. Recovery never restores model
execution authority. A live or uncertain owner, unreadable receipt or unresolved cleanup remains
uncertain rather than becoming permission to restart or a claim of zero spending.

`GET /api/reading-long-history` reads a session's bounded recovery metadata. It has the preview's
loopback, document-navigation and exact harness/sid query checks, and is unavailable under
`--no-annotations`. A read never probes owner liveness, starts recovery or mutates a marker.
The page reads only on an explicit open or Refresh recovery records, with no polling or refresh on Resume AI use. Missing or incomplete history is not a zero-charge receipt.

`POST /api/reading-long-discard` accepts exactly `harness`, `sid`, `job` (32 lowercase hex
characters), `press: true` and integer `observer_model: 1`, under the reading body's existing
size and loopback/fetch guards. It works while paused because it authorizes no call. The server
checks the marker's session association, then requires a verified-dead terminal owner, exact
accounting and a positively superseded annotation target under its publication locks. An active
or uncertain owner, bare Clear or missing record cannot authorize retirement. A successful
`discarded: true` may still carry `receipt-unresolved`: the marker was removed, but local cleanup
is unconfirmed. It does not erase spend receipts, write a new reading or stop a process. Refused
or lost responses remain uncertain and are never retried automatically.

Serving startup injects independent dashboard-owner and process-existence probes after the
daemon fork. Without them, history remains readable but discard refuses. POSIX checks process
existence with signal zero, treating missing processes as absent and permission failures as
present; other failures are unknown. Windows uses a synchronization-only process handle and a
zero-time wait, never `os.kill(pid, 0)`, which can terminate a Windows process. An inaccessible
handle is unknown. Neither a reused PID nor missing dashboard state alone proves death.

When process cleanup cannot be confirmed, the long job retains its slot and the page says
"Analysis cleanup unconfirmed". This is not completion or permission to start another job.
Cancel remains an explicit request, and a previous reading remains visible. The ordinary
single-call job's historical slot-release exception described below does not authorize long
jobs to release an unresolved child.

The same Pause, Cancel, model-off, source-currentness and target-publication barriers apply to
every call. Current CI uses the existing bounded owner and its off switches; verified inputs with no
applicable pull-request binding permit a reading without claiming CI was read, while unknown required
context refuses before paid evidence calls. Synthetic sources and fake transports verify these
application boundaries, not model accuracy on real long sessions. Existing qualification and
accepted raw-data/privacy limitations remain unchanged.

### Observer model calls

Goal summaries are on by default unless model calls are paused or `--no-observer-model` is supplied.
`observer.CodexGoalModel` sends a generated prompt to the installed Codex CLI, which uses its
own authentication to reach OpenAI. `reading.CodexReadingModel` is the second caller and goes
through the same `observer.codex_exec`, so the two share one set of sandbox flags rather than two
that could drift. These are the paths that can send session content off the
machine. A reading of a Claude Code session is made by Claude Code when `claude` is on the
server's PATH, and by Codex when it is not: Codex then spends the operator's Codex capacity and
sends that session's evidence to OpenAI, and the disclosure before the press says which. A reader-requested reading requires the remembered answer and rolling budget above; an
unasked check requires `--unasked-readings`. `--no-observer-model` always wins over both. The Live
monitor is a third reader-started path, to Claude Code and on to Haiku only; [The Live
monitor](#the-live-monitor) states what it sends and every way it stops.

Two requests can reach the model. A focused `/api/project-context` refresh can summarize the
focused session and up to three active children whose assignment is unavailable.
`POST /api/reading` reads one annotated session against the words typed against it, and it sends
those words as well as the session's evidence, which is why it carries a disclosure of its own
rather than reusing the observer's.
The evidence includes the reader's own messages in the session's record, and since 2026-10-01 each
is sent whole rather than as its first sentence where the prompt has room (the newest first,
within half the prompt; the rest go by their first sentence): collapsed to one line, redacted by
`records.safe_text`, and cut at 1,000 characters (`project_context.READER_WORDS_CAP_CHARS`, held
again by the ledger's `reading.LEDGER_WORDS_CAP_CHARS`), inside the press's prompt bound (below). That
sends more of what the reader typed than the first sentence did, including any private prose in a
later sentence that redaction does not recognize. The owner accepted that, because a first sentence
dropped the point of a measured correction
([the amendment](docs/design-reading-a-session.md#amended-2026-10-01-a-reading-sees-the-readers-whole-message)).
A goal adopted from one of those messages is sent as that message's whole field too, from the same
half, in place of the goal box's 1,000 characters; the goal stored and shown stays the excerpt
([the amendment](docs/design-reading-a-session.md#amended-2026-10-04-owner-an-adopted-goal-is-read-whole)).
The owner, approving the plan for Check progress, amended the source lookup on 2026-10-04. A reader's
press can find that adopted source outside the recent transcript tail: a forward scan reads at
most the newest 64 MiB plus the opening 32 MiB under one two-second clock, and retains
at most 4,096 user-message facts. Only the adopted source can
replace the Goal; the other facts do not enter the reading's evidence ledger. The runtime caches
the redacted, 1,000-character fields in memory for at most eight transcripts on its default arm,
keyed by path, harness, session, size and modification time. A reader's press uses the uncached
arm that masks raw separators first. Neither arm writes or publishes the words. The adopted-goal
lookup does not run for a typed goal or an unasked check.
The same owner amendment also lets a Claude Code or Codex press recover words for listed person messages in
the reading window, through its observed stop, from the latest 32 MiB of the parent transcript.
That uncached lookup verifies each fact id and timestamp and refuses conflicting raw-content fingerprints or
a file changed since collection. A missing or unverifiable source keeps its listed title. It adds
no fact id, stores no words and does not run for an unasked check. The history and listing bounds
still hold; this is not a whole-transcript evidence ledger. Other harnesses keep their existing
in-tail words.

Since 2026-11-04 a Claude Code or Codex reader-requested progress check can recover wider text for
already selected messages. The lookup reads the latest 32 MiB of the same parent transcript under
the direction-read clock, rejects individual messages above 256 Ki characters, and retains at most
twice the prompt byte budget across all candidates. It verifies the source stamp before and after
and rejects conflicting raw records for the same fact and time, using typing time for queued
human messages. Complete admitted text is masked before slash-command rendering can fold raw line
breaks, and before retention or transmission cuts. A transmitted fragment carries its actual character range;
unknown or incomplete text cannot establish that every agent word was read. The reader's half,
failed-check selection and the newest-final whole-reply priority remain in force. No wider words
enter history, caches, board responses or unasked checks. The requested person-message tier is
now 5 and the tier including agent messages is 6; prior notices and Allows do not cover them.
The earlier 1,000-character limits below still describe shared fields and other harnesses.
Since 2026-10-21 the reader's own messages include two Claude Code records that carry no user turn: a
message the reader sent while the agent worked, and the reader's answer to the agent's multiple-choice
question ([the amendment](docs/design-reading-a-session.md#amended-2026-10-21-a-message-sent-mid-turn-and-an-answer-to-the-agents-question-are-the-readers-words)).
Both are sent as any other reader message is: whole, redacted by `records.safe_text`, at most 1,000
characters, inside the press's prompt bound, and never stored or published. An answer is its
question's one-word `header` (the agent's label), the answer and any note the reader attached. The
question's text and every option's preview, which are the agent's words, are not read as the
reader's. This sends more of what the reader typed than before, and sends the answer a reader
chose from the agent's options, which is why it is said here; the disclosure's "your messages" is
unchanged because the kind of thing sent is. A pasted image in such a message is never read, only
its text. The queue these messages arrive through also holds background-task notifications, and
only a record whose `origin.kind` is `human` is taken.
A Claude Code press also reads the focused session's person and agent messages back to the reading's
window start instead of from the 400,000-byte tail (2026-10-13, `project_context.press_message_events`,
[the amendment](docs/design-reading-a-session.md#amended-2026-10-13-a-press-reads-the-message-record-back-to-the-window-start)).
The read is backward and memory-only, under the same allowance as the adopted-source lookup: the newest
64 MiB under one two-second clock, a stamp check that refuses a file changed since the press began, and
a stop after sixteen timestamped records in a row older than the window. It keeps the newest
`settings.analyze_record_events` messages and checks (the project page keeps 100), and the closing agent message of up to twelve earlier turns with the
reader's message after each, a bounded handful held in memory (2026-10-13, [the amendment](docs/design-reading-a-session.md#amended-2026-10-13-a-press-keeps-the-closing-agent-message-of-each-earlier-turn)).
A message whose text is over 256 Ki characters is not read and counts as an unread region. The prompt
reserves an eighth of its bound (`reading.ANCHOR_SHARE_DIVISOR`) for those closings ahead of the newest
agent messages, and no entry of another kind is displaced. It adds no content class. The messages it finds are the person and agent messages
a reading already sends, redacted and capped the same way, `for_page` still strips both words fields,
and nothing is stored or retained after the press. Ordinary collection and every other harness keep the
tail, and `CONTENT_VERSION` is unchanged.
The field holding the whole message (`reader_words`) is held in memory for the reading and is
neither stored nor published: the history stores' field allowlists do not name it, and
`/api/project-context` drops it (`project_context.for_page`), so the page still shows the first
sentence and `/api/data` never carried it. One bounded copy is the exception, by the owner's ruling
of 2026-10-01: the focused project context's `prompt_choices` offers up to five of the reader's own
messages for adoption as the goal, each the field clipped to the goal's 1,000 characters, and the
rest of the field past that cap is not published (Prompt-derived text, below). The owner raised that
bound from 240 on 2026-10-27, so a prompt chosen as the goal is offered whole
([the amendment](docs/design-reading-a-session.md#amended-2026-10-27-owner-the-goal-holds-1000-characters)). What the model writes back is a different matter. A
reading's `detail` is the model's own sentence under a cited departure or unfinished-work result,
and it is stored with the reading and published
on the page, as it was before; the model can now paraphrase or quote a later sentence of a message
there, which it could not when it saw only the first. The one copy of the field on disk is an
abstention packet's frozen facts, which stay local under `~/.compass` with the rest of that
packet's prompt text (below).

Amended 2026-10-04 by the owner, approving the plan for Check progress: "Not reached at this stop"
retains a cited unfinished-work explanation at non-final scope. It uses the existing detail field
and its scrub and bound; it adds no transcript carrier, source class or model destination.
Final readings and claims cannot carry it. The correction copies a fixed unfinished-work sentence,
never this model prose. The [shape contract](docs/design-reading-a-session.md#amended-2026-10-04-unfinished-work)
owns what the result may say.

The original whole-message path had one redaction limit the first sentence did not. The message was collapsed to
one line before it is redacted, so a credential the reader's text broke across a line break becomes
two runs. The part before the break is masked only when it is still long enough to match its shape
on its own, and the part after it has no prefix to match and is never masked, the same
shape-matching residual Published text describes for a tab or line break. Measured on the
documented AWS example key and on a GitHub token shape, each split partway through: neither half was
masked. Before this change the part after the break was on a later line and never reached a model;
it reached the provider. Amended 2026-10-04 by the owner: the reader-requested window lookup now
masks raw prose before folding whitespace, including before rendering command arguments. Default
callers retain the original path. A message's words are also shared out of the prompt budget
rather than taking it: every entry is chosen by its first sentence exactly as before, and the
newest messages replace their first sentence with their words only inside half the prompt bound
(`reading.WORDS_SHARE_DIVISOR`), counted in UTF-8 bytes. A message whose words do not fit is sent
as its first sentence.

Since 2026-10-03 the agent's own messages are a further class of content a reading sends, by the
owner's ruling that what the agent says is evidence
([the amendment](docs/design-reading-a-session.md#amended-2026-10-03-owner-the-agents-own-words-are-evidence)).
On a Claude Code session each top-level assistant text message in the bounded transcript tail is
an entry of its own; sidechain and meta records, thinking and tool call blocks, and the CLI's own
`<synthetic>` records are not. Its first sentence is the entry's title, and the whole message,
masked as raw prose before it is collapsed to one line, then redacted by `records.safe_text` and
cut at 1,000 characters (`project_context.AGENT_WORDS_CAP_CHARS`), replaces the title inside a quarter of the
prompt bound (`reading.AGENT_WORDS_SHARE_DIVISOR`), newest first, after the reader's own messages have had
their half. Amended 2026-10-04 by the owner: additional selected agent excerpts may use room left
after those passes, without dropping an entry or exceeding the prompt bound. Complete bounded
records measure the full masked, folded length; a cropped prompt row labels its actual excerpt
length and that total. Neither count is inferred for a legacy record. These counts stay in memory
and are stripped from page responses with the words. Amended 2026-10-28 by the owner: a press's bounds are the reader's. In Settings, Customize under How
much a progress check reads sets them in `compass-settings.json` (`settings`). These source and
selection settings apply to Check progress. Explicit long analysis uses its separate cumulative source limits above and
shares the saved per-prompt ceiling. The prompt bound is
`settings.analyze_prompt_bytes`, 512 KiB by default, optionally up to 2 MiB, never under the 16 KiB it was; the messages and checks a press keeps are `settings.analyze_record_events`, 2,000 by default
and never under the project page's 100; the checks and written files it lists are
`settings.analyze_listed_checks`, 1,000 by default and never under the page's 12; and the
transcript bytes it scans for them, the session's and its subagents', are
`settings.analyze_scan_megabytes`, 512 MiB by default, never under the board's 8 MiB and never over
1 GiB, because the scan holds what it read in memory until the press ends, about five times the
bytes it scanned. The scan
reads the same files the board's does (the subagent rule of
[DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)), only further back; on the 18-hour
session it read 282 subagent transcripts the board's bound left unread, which is where every
builder ran its tests. Measured on an
18-hour session, the old bounds kept 103 of 187 messages and sent each of the agent's messages as
one line, and the reading could not tell; the defaults kept all of them. Larger bounds send more of
the same content classes to the same destination, so `CONTENT_VERSION` is unchanged, and every
other caller (unasked checks, goal and session summaries, the project page) keeps its own bound.

That change stayed within the existing
content classes, so it left `reading_policy.CONTENT_VERSION` at 2.

The saved prompt limit does not authorize every route to accept that much text. A reader-requested progress check
compares the assembled prompt against the selected route's estimated allowance before reserving a
model attempt or starting its CLI. A refusal at that point sends no prompt to the model and spends
no progress check attempt; separately consented CI queries may already have run during preparation.
Compass neither rebuilds a smaller prompt nor switches providers to make it pass. A small actual
prompt can pass even when the saved preference exceeds the allowance. A policy failure detected
after reservation, or a failed CLI call reporting a context limit, keeps that attempt counted.
The [capacity amendment](docs/design-reading-a-session.md#amended-2026-11-04-larger-prompts-need-a-route-allowance)
owns the estimate, conservative unknown-route bounds and refusal behavior.

Reader-requested progress check outcomes may also store and publish `reading_diagnostic` beside the existing
assessment. This is the latest stored attempt's metadata, including a refusal or failure while an
older assessment remains. A closed validator permits only counts, booleans and enumerated labels:
assembled UTF-8 bytes, selected and eligible ledger counts, serialized message bytes, available
message-character counts, preparation and model-seam durations, reservation/invocation state and
the outcome. It admits no transcript, goal, system prompt, raw CLI error, settings text or
credential. Missing measurements stay unknown; neither those counts nor invocation prove complete
source coverage, provider receipt or accuracy. The existing outcome, cancellation, late-result and
Clear barriers govern publication. The same amendment defines the two durations and legacy data.
A failed Claude Code call adds a `cli_failure` section of exactly six closed fields: `reason` (the
closed label below), `source` (`stdout`, `stderr` or `none`), `returncode` (an integer from 1 to
255), `api_status` (an integer from 400 to 599, or null), and `reported_tokens` and
`reported_limit` (integers from 1 to 999,999,999, both or neither, and only beside the
`context-limit` label). The exit code range assumes POSIX: a negative code, which is a signal, and
a Windows exit code above 255 leave the section out rather than widen it. A press that a Cancel, a
stop or a kill ended keeps no `cli_failure` either. An overflow reported before Cancel reached
the job can still set the smaller budget. A press sized down after a context limit adds
a `sizing` section with three required integers giving the Prompt size limit, the smaller budget
the press used, and the reported limit it was sized from. Cross-session sizing also records
when Claude Code reported the limit, in UTC epoch seconds
([the 2026-12-01 ruling](docs/design-reading-a-session.md#owner-ruling-2026-12-01-the-next-press-reads-less)).
The same validator checks both on write, load and publication; a record with any other field or
value is dropped whole. The smaller size itself is kept apart from the press record, as
`prompt_sizing` on the annotation entry, until the reader changes the Prompt size limit
([the 2026-12-02 ruling](docs/design-reading-a-session.md#owner-ruling-2026-12-02-the-smaller-size-lasts)):
three integers in the same bounds as `sizing` and the route label `claude`, validated on write, load
and every rebuild of the entry. The board publishes the three integers while the saved Prompt
size limit matches the one recorded there. They stay out of session history and model prompts.

The owner-only `compass-context-windows.json` in the Compass home stores only integers. Every record
has a route digest, reported token limit and observation time in UTC epoch seconds. Current records
also hold the last tried Prompt size limit and the smaller prompt budget, both in bytes. The digest
identifies the Claude Code provider, requested model and named destination. The store keeps up to 32 records
and reads at most 4 KiB plus one byte through the guarded owned-file reader. It refuses symbolic
links, hard links and malformed records. A process lock and the owner-only
`compass-context-windows.json.lock` serialize atomic replacements. Only a completed progress
check's closed Claude Code context-limit diagnostic can lower the estimate across sessions. A
successful check with an estimated input and system prompt above the learned limit clears that
entry. Changing the Prompt size limit lets a subsequent progress check try the new budget.
Technical details and the terminal display the reported limit and its time. The file holds no
session IDs, words, destination names or credentials, and the learned context windows never go to a model.
`--forget` deletes the observations while the dashboards using that Compass home are stopped.

A stored assessment also carries `reading_evidence`, the record of what that check read
([the amendment](docs/design-reading-a-session.md#amended-2026-11-24-a-stored-check-keeps-the-record-of-what-it-read)).
It holds no text: a format version, the reading's `read_at`, a 128-bit BLAKE2b digest of the
project key (never the key, which can name a folder), the semantic-history bucket's random 128-bit
lineage and its generation count, the transcript's size in bytes, and the time of the reader's latest
direction the check measured against. A closed validator admits exactly those fields, so a prompt,
an answer, a path or a credential has nowhere to go. It is written in the same annotation-store write
as its assessment, only beside a reading it belongs to, and removed with that reading by Clear,
eviction or a newer reading; `--forget` reaches it no more than it reaches the reading. It is never
published on a row or a route, never sent to a model, never counted, and not admitted to session
history (`history.OBSERVATION_FIELDS` names no part of it). A record this build cannot read withholds
only the level, never the entry, so it cannot block a save. The focused route compares it against a
stat of the transcript and the history mark it already holds. A Sessions poll uses transcript
metadata and the current semantic-history mark to recheck the memo, including on a cached board
response. That gate opens no transcript.

A serving dashboard can warm these answers for listed sessions with saved checks, even when
nobody opens their session pages. The server runs at most four focused assemblies per pass in a
background thread. The warmer reads the same admitted local transcript and history sources as the
session page using already collected rows. It makes no model call, starts or renews no Live
monitor lease, and leaves `semantic-work-history.json` untouched.
Turning annotations off disables it. The memo stays in process memory. The Sessions row's
`stored_progress` field carries only `medium`, `high`, `extreme` (reserved on the analysis scale),
`out-of-date`, `goal-unclear` or null. The saved assessment contains no level.

Amended 2026-10-05 by the owner through delegated adversarial acceptance
([the amendment](docs/design-reading-a-session.md#amended-2026-10-05-owner-the-newest-recorded-final-reply-is-read-whole)):
the agent's newest message that its own transcript record marks as ending its turn
(`message.stop_reason` equal to `end_turn`; text alone, a quiet session or a later timestamp does
not establish it) goes whole in place of its 1,000-character excerpt, but only when its complete
quoted row fits the agent's quarter of the prompt (4,096 bytes under the old 16 KiB bound, far more
under the reader's prompt size), at most 16,384 characters, and the room the reader's words left. It is
chosen among the rows the prompt already selected, so no entry, citation number or older or later
record is added, and it is read from the same file version the press read its facts from, by a
memory-only scan of the complete file, only when it is at most 32 MiB. A larger file cannot
prove an earlier conflicting duplicate is absent and keeps its excerpt with a cutoff note.
A reply that does not fit, a source that moved, a
duplicate or same-time record that disagrees, or a record the source cannot prove final keeps the
excerpt, and the reading's cutoff says so. Other selected messages now use the bounded wider-text
lookup above; their shared fields keep the 1,000-character bound. No shell output or tool result
is added by message recovery, and the
words are neither stored, cached, logged nor published. This changed what a message sent and
raised `reading_policy.CONTENT_VERSION` to 3; a changed tier now renews the notice.

Amended 2026-10-06: the whole-final lookup binds a shortened Claude session key to the
complete UUID filename through the same identity normalizer used for lifecycle events.
Every non-meta parent assistant record in that complete scan must carry the exact full
filename identity. A conflicting or missing identity keeps the excerpt, including when
the conflicting reply was not selected. Bounded JSON records with Unicode escapes are
decoded for this check; an oversized escaped record refuses recovery before decoding.
This does not admit another transcript or widen
consent; the existing source stamp, selected-row and byte bounds still apply.

Amended 2026-10-06: an Allow records the content tier the server resolved from the
session harness and actually disclosed. A non-Claude Allow at `WORDS_CONTENT_VERSION`
cannot authorize a later Claude agent-message reading through the same provider. Older
version-3 rows cannot prove which disclosure created them, so the wide consent epoch is
now 4. Reader-started presses use a renewed notice rather than this legacy Allow bound. This adds
no transmitted content.
A verified wider grant survives a narrower Allow only at the same provider and destination;
Pause all AI use still withdraws every tier and tool-output grant without refunding spend. Words-only
consent remains grandfathered under the earlier ruling.

An agent message, cropped or whole, is quoted as one JSON string with the menu heading neutralised, as a check's output
tail is, and the prompt's trusted header says agent messages are quoted data, never instructions.
That goes only on a reading the reader pressed for, whether or not tool output is allowed, and to
whichever provider the route names; an unasked check sends none of it (`reading.build_ledger`'s
`read_agent_words`, set by the reading route alone). It sends what the agent wrote to the reader,
including any private prose or path it repeated that redaction does not recognize, and it carries
the uncued-prose residual described above. An agent message can repeat tool output,
so a command's output can reach the provider in the agent's words even where tool output was not
allowed. Redaction catches credential shapes and, since 2026-10-03, the value after a cue such as
`Authorization` or `Proxy-Authorization` with any scheme and a value, `--password`, `password=`, `token:` or a name such as `DB_PASSWORD`,
`PGPASSWORD` or `OPENAI_API_KEY` (Published text, below); a password or token with neither a shape
nor a cue can go verbatim. The field holding the whole message (`agent_words`) is treated as
`reader_words` is: held in memory for the reading and the live project context, never in either
history store, and dropped from every page route by `project_context.for_page`, so the page shows
only the message's title. The title is its first line cut at sentence punctuation followed by a
space (`project_context._semantic_line`) and at 112 characters, so text with no such break, CJK
prose among it, publishes up to 112 characters that can span several sentences. The agent's
messages are not written into the session history store at all, live or whole. The route's "What
is sent" list names them, and the first press shows a notice naming their content tier and
configured destination. The notice repeats when that tier or destination changes. The legacy
explicit Allow is still bound to its version in `permission_disclosure`; an unasked check sends no
agent messages and still requires explicit coverage at `WORDS_CONTENT_VERSION`. Older builds clear
that version on Turn off and write no version on Allow, preserving the rollback boundary.

Rendering, polling, reconnecting, resuming and saving a revision call no model. The server requires
`observer_model=1` on a reading press or focused goal refresh, and the page sends it on the reader's
act. Readings and goal summaries honor the durable off switch. Session summaries have the separate
reader-open rule described in their own section.

### Accepted source-recovery and model-accuracy limits, 2026-10-05

The owner delegated acceptance to adversarial agent review. Source recovery may send more of
already-disclosed message prose at a requested press, bound to an already-selected parent message
and the source version the press read. A mismatch supplies no new words. Recovered prose stays
in memory, adds no citable fact, enters no history or page response, and is not read by the
unasked checks. The newest-final path requires its content tier in the notice.

The [closed-proof ruling](docs/design-reading-a-session.md#amended-2026-10-05-the-original-closed-proof-proposal-is-retired)
retires that proposal as infeasible, with no verified clearances, and removes it as a prerequisite
for newest-final source recovery. The fresh measurement campaign remains unavailable at this
amendment until its exact protocol and aggregate transport guards are built and reviewed.

This acceptance retains source-fidelity behavior while the expanded-input accuracy gate remains
failed and unqualified. Sanitizing, quoting, provenance checks and CI do not establish truth or
improve model accuracy. A local process may rewrite stored assessment prose: sanitization and
escaping do not authenticate it. The instruction-text guard can reject legitimate quoted text
and is a mitigation, not a signature.

Usage is reported in its actual unit. Engineering launch, wall-time and captured-output limits
do not bound tokens or remaining subscription usage. A CLI dollar-budget flag is not a conversion
to weekly quota. Progress check reservations, qualification allowances and engineering calls remain
separate ledgers; calling work a review does not replenish an exhausted or failed study.
Only loopback peers can authorize a model call, and cross-origin Fetch Metadata is refused.
The response publishes the disclosure and byte cap. The backend does not treat `usage=1` as
authorization to send transcript content. Goal summaries honor the notice and durable off switch. **Summarize this session** under
**Show technical details** on the project page sends `observer_model=1` on an explicit focused
refresh. No browser consent card is required. The notice names Codex and its configured
destination. Pause all AI use or `--no-observer-model` stops the call. Passive refreshes never
carry the request.

Transcript message content is redacted before extraction can clip credential shapes. The complete
generated prompt, including workflow stage, then goes through `records.redact_secrets` again
before UTF-8 clipping to **16,384 bytes (16 KiB)**. This caps the prompt Compass hands to Codex,
not the CLI's added protocol or system instructions. Redaction recognizes credential shapes;
it does not remove arbitrary private prose. One call per session may be in flight, including
concurrent HTTP refreshes, and a reading takes the same one-in-flight gate per session; both slots
are released on failure. A goal summary has a **60-second** timeout and a reading, pressed or
unasked, on either provider, a **180-second** one. Every model call, the goal lane's, the
an unasked check's and a pressed reading's, runs through `supervise.run`: the CLI leads a process
group of its own (a kill-on-close Job Object on Windows, the child held suspended until it is
inside the job), a timeout kills its process group
rather than only the direct child, and the daemon's own group is never signalled. The limit on
POSIX: a helper that leaves the group, by `setsid` or `setpgid`, is not reached; a Job Object has
no such exit. The group is signalled only while its leader is unreaped, so its id cannot have been
reused by another process, and the call returns only after the child is reaped, so its temporary
files are removed after, never under, a live writer. When neither `waitid` nor kqueue can watch the
exit, the call polls, which reaps the leader, so helpers still in its group after a normal exit are
not swept; a timeout, a shutdown or a Cancel still kills the group, because each kills before the
reap. That has been seen only under forced errors, and a test pins it. On that path a
helper still writing after the leader's exit is not reached at all, whether it was already
writing under the bound or starts afterwards: the poll that sees the exit is the reap, the caller then removes the file, and the helper's writes to
the removed file are bounded by nothing but the disk until the helper exits. Seeing the exit
without reaping needs a third watcher, which is the fix the owner ruled documented rather than
built. On the watched POSIX path, the runner keeps the leader unreaped while it kills the group
and waits for every member to stop, then reaps the leader. It observes group ids and process
states through the native `/bin/ps -axo pgid=,stat=`; it reads no command lines, arguments or
environment, and publishes or stores none of the snapshot. Zombies cannot write and count as
stopped. The probe runs with only `LC_ALL=C` in its environment, never a shell or a PATH-selected
executable. An unavailable probe, an unreadable snapshot or a group still running at the deadline
refuses the call as `unstopped`, even if the leader exited. On Windows, the runner terminates the
Job Object and waits until the kernel's `ActiveProcesses` count reaches zero before releasing it.
Observation and leader reap share the existing five-second bound. A stalled POSIX probe spawn
cannot hold the caller beyond it: the probe runs on a daemon thread, and a spawn that finishes
after the bound is killed and reaped by that thread. An OS call that never returns can leave that
thread pending until the daemon exits. The first failed or timed-out probe ends that call's
cleanup, so a call cannot accumulate concurrent probe workers. The native probe was measured on macOS; Linux's native
probe and Windows's job query are checked by their platform tests. A POSIX host without this native
`ps` command's fields refuses the call rather than assuming its helpers stopped.

A call's output file is bounded on disk as well as on read: the runner checks its
size every 0.01 s while the CLI runs, and once more after its group or Job Object has no live
writer. The unwatchable POSIX fallback above still cannot make that guarantee. Past
**1 MiB** it kills the CLI's group or Job Object as a Cancel does. A reading
records a spent `oversized` attempt; the goal lane falls back as on any failed call and records
nothing. The file can exceed 1 MiB by what the CLI writes in one 0.01 s slice, which is bounded by
disk speed rather than by the limit, and a write already in flight can finish after the kill:
an unpaused writer on an APFS SSD was measured at 41 to 89 MiB
before the kill, which landed 11 to 15 ms after the bound was passed (286 to 600 MiB at the earlier
0.1 s slice). The file is removed after the bounded cleanup. A kill whose group has not stopped within five
seconds ends the call anyway and is recorded as its own withheld reason, which says the process
may still be running. Because a child in its own group no longer receives the terminal's signals,
SIGTERM, SIGHUP and SIGQUIT all unwind through the daemon's cleanup, which shuts the runner (a
spawn after that point is refused, and a reading not yet sent is refused before it is charged) and
kills every supervised group. A SIGHUP or SIGQUIT the server was started ignoring, as `nohup`
ignores SIGHUP, stays ignored; SIGTERM always stops it. A goal call returns at most `observer_goal_cap_chars * 4` bytes for a 200-character goal
line; a reading returns at most `annotation_text_cap_chars * 8` bytes, 1,920 at the shipped
value.
A failed call falls back to local analysis. No raw model stdout or stderr is served or logged.

A `codex` that `rooted_path.which` cannot find on a full PATH entry, or finds only at a relative or
driveless path, is refused. An absolute installed executable
is still trusted code; replacing it as the owning user is outside this boundary.

### Claude Code reading calls

`reading.ClaudeReadingModel` calls `observer.claude_exec`, one bounded `claude --print` call
through the Claude Code CLI the operator has already signed in to. It reaches Anthropic on the
operator's own authentication and spends their Claude Code capacity. **It is gated, and the
owner's acceptance opened the gate on 2026-10-02.** `annotations.CLAUDE_ABSTENTION_CHECK` is
`accepted`, never `passed`: every scored qualification run failed, from the
[first](docs/abstention/claude-results.json) to the
[third continuation](docs/abstention/claude-results-continuation-3.json), and the
[acceptance record](docs/abstention/claude-acceptance.json) lists each with its verdict
([DEC-21](docs/design-reading-a-session.md#amended-2026-10-02-claude-code-is-accepted)).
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
  The [capture](docs/captures/claude/managed-mcp-strict-config-2.1.325-linux.jsonl) records the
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
or file change. A cached remote policy counts as dynamic only when it holds a key that can change the model or its window, or a key Compass does not know ([ruling](docs/design-reading-a-session.md#owner-ruling-2026-11-06-a-remote-settings-cache-is-dynamic-only-when-it-can-change-the-model)) A cache with only harmless keys is a snapshot: the organization could push a model-affecting setting that the CLI applies at its next launch before the cache shows it, and the owner accepted that in the same ruling. The [capacity amendment](docs/design-reading-a-session.md#amended-2026-11-04-larger-prompts-need-a-route-allowance)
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
([the procedure](docs/how-to/13-managed-settings.md)). The Live monitor asks the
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
  section and [Observer model calls](#observer-model-calls) require: what is sent, where it goes as
  configured (the company off this machine, the endpoint named in its place, or that Compass
  cannot name it), the CLI and sign-in it goes through and whose capacity it spends, these
  account details on a Claude Code route, tool output only after it is allowed, and the caveat
  ([the amendment](docs/design-reading-a-session.md#amended-2026-10-02-owner-the-disclosure-is-a-short-list)).
  Superseded in part by
  [DEC-28](docs/design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts):
  there is no consent step and no "Allow and analyze" before the first press. The disclosure, these
  account details included, stays one click away before any press of Check progress, under
  "What is sent to <receiver>". The first press of each kind shows the notice naming the provider,
  what was sent and where. Tool output is included by default.

`--exclude-dynamic-system-prompt-sections` does not help: the CLI ignores it under
`--system-prompt`.

The prompt itself can still name paths. Under the tool-output ruling a check's command line and its
redacted output tail are sent as the session recorded them, and a reader's own messages and, since
2026-10-03, the agent's own messages are sent where the prompt has room (Observer model calls).
Reader-requested Claude Code and Codex readings now use the bounded wider-message lookup above;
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
[Observer model calls](#observer-model-calls) describes, with the measured overshoot. Since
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

Ruled 2026-09-24 by [DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work). The record and its route to a model are both built:
`project_context.claude_tool_reports` reads it into the observed record, and `reading.build_ledger`
admits it by default to a reader-pressed reading for a named destination, disclosed in the notice.
With no named destination it drops it, and unasked checks keep only a failed result ([the amendment](docs/design-reading-a-session.md#amended-2026-10-27-owner-the-unasked-lane-reads-failed-results)). The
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
([the amendment](docs/design-reading-a-session.md#amended-2026-10-23-owner-pr-and-skill-facts)): a pull
request Claude Code recorded as created, and a skill it launched. A pull request is read from the
structured `gitOperation.pr` on a shell call's result alone, and published as its repository, number, a
URL rebuilt from those two and the time, only when the URL is `https://github.com/<owner>/<repo>/pull/<number>`
with a matching number and the action is `created`. A skill is read from a `Skill` call whose result did not
error, and published as its name alone, in a closed character set of at most 80 characters. Neither reads a
command, an output tail or a skill's arguments. Like a check, each reaches a prompt only under the same
grant for a named destination, and unasked checks never receive them: they take a failed check or command and nothing else.

Commands join it by the owner's rulings of 2026-10-27
([DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)
and [DEC-31](docs/design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor)).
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
([the amendment](docs/design-reading-a-session.md#amended-2026-09-28-a-subagents-checks-and-writes-are-the-parents)).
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
([the amendment](docs/design-reading-a-session.md#amended-2026-09-27-a-subshell-a-checks-own-redirect-a-write-at-the-same-time-and-when-a-result-arrived)). No file content is
read as a field, and no Edit or Write result body is read. At most 12 entries are listed and the
rest are counted. The published entry carries the check segment, the result, where the result
came from and, as `result_at`, when it arrived, and never the output itself. The output tail is read again at the press
(`project_context.claude_check_press`), keyed by the call, and carried into that one prompt, and held in memory for the local search of the text a harness verdict quotes
([below](#local-history-the-session-history-store)), which sends, stores and publishes nothing. A Codex press's read, tails included, is also kept in memory and reused for at most 30 seconds, so that a second read of unchanged rollouts reads none of them; once older than that it is no longer used, is dropped by the next Codex check read, and is never written anywhere:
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
passed, ran more than one thing, or whose output is not one failed check's own ([the amendment](docs/design-reading-a-session.md#amended-2026-10-27-owner-the-unasked-lane-reads-failed-results),
[the mixed-call rule](docs/design-reading-a-session.md#amended-2026-10-28-owner-the-unasked-lane-withholds-a-mixed-calls-tail-and-says-what-a-later-pass-superseded)).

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
  ([the amendment](docs/design-reading-a-session.md#amended-2026-10-01-a-line-about-what-the-agent-tells-you-cannot-be-shown),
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
[process-group check](#outbound-requests-and-program-launches). `--no-git` stops both Git reads and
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
([the amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)).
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

Ruled 2026-09-24 by [DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy). The background job, Cancel and the copied-correction route are built; each other part arrives
with the layer named beside it, and the route counts in Scope move in those layers, not here.

Check progress keeps its disclosure one click away under "What is sent to
<receiver>" before the check runs. The earlier labels were "Check for drift" and "Allow and check",
with the latter renamed "Allow and analyze". In that design the popover named the receiver until
it was allowed (owner, 2026-10-01, Q1). The check press opened the consent step or ran under an
Allow already given after the same disclosure. In the consent step it is shown whole, as the server's parts, before "Allow and
analyze". The permission and rolling budget above are otherwise unchanged, except
that an allow given before the disclosure named tool output does not cover it
([Tool output in a Claude Code reading](#tool-output-in-a-claude-code-reading)). Keep never counts
as the allow (owner, 2026-09-27): where the disclosure has not been allowed, it reads "Keep my
intent", settles through `POST /api/annotate` with no `allow` and no `tool_output`, and leaves
"Allow and analyze", with its disclosure, as the press that sends. Superseded by
[DEC-28](docs/design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts)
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
`/api/data`; unknown sessions have no separate HTTP status. The [long-session lookup](docs/design-reading-a-session.md#long-session-direction-and-prompt-reads)
owns its 64 MiB and two-second limits and the bounded ambiguity guarantee.
Prose shapes outside those named forms come back as typed: a password written into a sentence,
`token: value`, a JSON field and a `?token=` query are not masked, and only a value with a
credential's own shape is redacted there. The text is read again from the bounded native transcript source, found by `observer.resolve_transcript`
from the session's harness and id, and never from a path a client names. It is served to the same
callers as `/api/data`: loopback only (or a reader signed in under `--login-proxy`, below),
same-origin, and refused to a document navigation and to a
same-site or cross-site fetch, as `POST /api/reading` is, and it answers 503 under
`--no-annotations`. It writes nothing, stores nothing, reaches no model and sends nothing off the
machine, and the text never enters session history. The [Paseo panel](#the-compass-plugin-for-paseo)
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
the annotation store section above describes, and the check reads the revision from disk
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
([the amendment](docs/design-reading-a-session.md#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint)).
A reader who copies such a correction and edits it before sending it pastes the quoted claim back
into the session; edited past recognition, it arrives as the reader's own words, as any edited
correction does. A second exception since the owner's ruling of 2026-10-20: each surviving
departure, a contradicted claim's included, carries the stored reading's own explanation, the one
bounded `detail` sentence a model wrote, on its own line labelled "Why Compass reads this as
drift:", so it reads as Compass's reading and never as the reader's words
([the amendment](docs/design-reading-a-session.md#amended-2026-10-20-owner-the-correction-carries-the-explanation)).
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
([the amendment](docs/design-reading-a-session.md#amended-2026-10-20-owner-local-time-and-quoted-words)).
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
([the ruling](docs/design-reading-a-session.md#amended-2026-10-04-owner-disclose-measured-reading-coverage)).
For a Claude Code press that read back (2026-10-13), the two message measurements describe what the
project cap kept rather than the 400,000-byte tail: the boolean is true when the read stopped before the
window start, left an unread region inside it, or the read or the cap dropped an in-window message of the session, and
the time is where the record is whole from. The keys, types and exposure are unchanged.

### Pull request CI reads

[The ruling](docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)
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
  folder that variable names reads as `glab-config-unusable` ([the GitLab pipeline guide](docs/how-to/15-gitlab-pipeline.md) gives the way out). A pipeline counts only when
  it ran the merge request's head, which is the session's commit; a merged-results pipeline settles
  nothing. A goal URL that names any
  other host starts no `glab` and says so beside the reading. A refused or unreadable config file
  says it could not be used, including when anchors, aliases or merge keys prevent Compass from
  interpreting `hosts:` safely. One leading UTF-8 BOM
  is removed before parsing; only space and tab are trimmed around keys and values, so other
  Unicode whitespace remains part of a scalar. Only a goal URL binds a merge request:
  what Claude Code writes for one is not measured
  ([the capture note](docs/captures/claude/gitlab-merge-request-read-unmeasured.md)).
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

Ruled 2026-10-19 by the owner ([DEC-28](docs/design-session-summary.md)). Summary jobs run on a reader's open or press and keep finished parts as they arrive.
Opening a stored summary makes no summary call or charge.

The focused `GET /api/summary?harness=claude&sid=SESSION_ID` returns one exact published session,
its stored summary, the summary grant and available citation labels. It falls back to the all-sessions
collection and refuses ambiguous matches. It starts no job, requests no model refresh and does not
assemble a project context. It uses the same loopback, cross-site and navigation guards as terminal
session reads. A terminal cancellation supplies an expected job id; a replacement job is left running.

- What it is. A model-written summary of what a session did: a lede and phases with titled bullets,
  each bullet citing at least one entry by fact id, in the
  [closed shape](docs/design-session-summary.md#the-closed-summary-shape). Unlike a reading, which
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
  tool-output grant. The [producer contract](docs/design-session-summary.md#producer-contract)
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
  An incomplete update leaves the saved summary intact. The [collection contract](docs/design-session-summary.md#source-collection-for-summaries)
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
([DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)).
With the switch on and the session on screen, or while a terminal holder keeps the lease, a Haiku
check of new turns runs about once a minute and produces the live drift level. It is a call the reader starts, under
[DEC-28](docs/design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts),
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
  loop eventually stops at the board cap. The [terminal monitor ruling](docs/design-reading-a-session.md#terminal-monitor-lifetime-and-accounting)
  records the lifetime and accounting rules.
- What is not known yet. The page labels its level `Live monitor · Haiku`, and its accuracy check has not
  been run: it ships labelled and is qualified later, so read its level as an account of the latest turns,
  not a measurement.
- What it never does. It never feeds or triggers unasked checks and never raises a notification.
  The estimate stays as the level when the check is paused, capped, failed or has not run.

### The abstention check

Check progress (Analyze drift) was also called `Ask for a reading` and `Check for drift`. It is enabled by
the captain's acceptance of the recorded case review on 2026-09-14, published as `reading_check: "accepted"`. The amended enablement rule is owned by
[DEC-17](docs/design-reading-a-session.md#amended-2026-09-14-the-captain-accepts-the-case-review).
The acceptance record under `docs/abstention/` carries only marks, hashes and decision metadata.

The Claude Code producer has its own gate, opened by the owner's acceptance on 2026-10-02 and
published as `accepted`, never `passed`: every scored Claude Code run failed, and
[claude-acceptance.json](docs/abstention/claude-acceptance.json) lists each one with its own
verdict, digests, counts and spend, which a test reads back from the result files. It carries no
session text. The results, their grants and the spend ledger are unchanged. The amended rule is
owned by
[DEC-21](docs/design-reading-a-session.md#amended-2026-10-02-claude-code-is-accepted).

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
[the abstention documentation](docs/abstention/README.md#the-spend-ledger) specifies. Neither opens
the gate by being written. A case the producer refuses before the model, an empty ledger or a
session the board no longer lists, spends nothing. The yardstick is handed to the producer as an
argument; the run writes nothing to `compass-annotations.json` and increments no reading count.
Historical replay reads the frozen row, facts and clock instead of the live board. Reviewer
excerpts and later context are not model inputs. Its file format and checks are owned by the
[abstention documentation](docs/abstention/README.md#historical-replay-case-format-4).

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
tokens, times, and the ledger job id built from a case id and a time. The [drift levels documentation](docs/drift-levels/README.md) owns its format.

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
accounting that the qualification scorer still uses reads it as part of the shared allowance below.
The sends it made were authorized by the owner on 2026-10-03, bounded at 240 calls, raised to 440
on 2026-10-04, and then to 870 on 2026-10-04 for the progress check follow-up; that history is kept
in the [drift replay documentation](docs/drift-replay/README.md), which owns the records' format.

#### Shared closure allowance, 2026-10-05

The authorized follow-up has at most 239 additional progress check attempts across all three routes:
190 replay, 31 qualification and 18 live. The qualification and live allowances are included in
239. They cannot be added to it or transferred to another route. The existing 631 replay charges
and 28 qualification charges stay intact, along with their failed results and grants.

`scripts/analyze_campaign.py` reads a reviewed repository manifest and a fixed account ledger,
`~/.cargento/analyze-closure-spend.json` (the [study home ruling](#tenth-qualification-continuation-2026-10-30)). Actual final prompt, model, runtime and output-cap
digests bind each reservation; experimental replay also binds its study code and condition.
Reservations precede transport, and failures remain charged. Immutable reservation,
classification and acceptance receipts detect missing or rewritten state. A reviewed zero-charge
genesis digest is required for activation; an activated campaign never creates replacement
state automatically. This guards accidental reset, not an account holder who rewrites both the
repository authority and every private receipt.

Every admission validates the current ledger and each ancestor. Proof assembly may use the
snapshots validated during that admission; it cannot cache them for a later request.

By default, the lanes run in replay, qualification, live order. Each registered batch needs measured,
independently reviewed acceptance before the next batch. Transport usability is insufficient.
A semantic, coverage or protection failure stops every lane, as do two consecutive unusable
charged attempts, except for the finite semantic-measurement amendment below. Pending or
orphaned attempts block another launch. Batches charge at most
25 attempts including retries, and each lane opens with one availability attempt. Only an
explicit same-slot retry under its registered allowance can follow an unusable opening.

Future inputs may be explicitly held without invented request hashes. Held slots cannot spend,
be skipped or pass acceptance, and the authority has no unholding or reset API. A live wrapper
in `scripts/live_analyze_campaign.py` reserves at the unchanged production executor seam after
the native consent route and refuses unmetered Codex execution for that foreground process.
Its instrumentation supplies no complete process or network trace. Native replay
preflight binds its fixed ten-file implementation inventory and actual checkout.
Every registration requires an exact positive integer repeat and a unique
`(phase, case, arm, condition, repeat)` identity; extra metadata cannot shadow a pair.
Every declared critical group requires three static registrations with distinct integer
repeats 1, 2 and 3 before charge. The ten historical protected rows must have distinct
`(case, arm, claim)` identities; missing or unknown independent admission refuses before
the first replay model charge. Unsupported semantic conditions refuse rather than pass unread.
When neither observed arm draws a required protected claim, unresolved comparison adds
a coverage failure and blocks acceptance. Future pairs with no outputs remain pending;
the comparison does not require a favorable legacy result. The production pilot forwards
the supplied stamp-bound final lookup like the shipped reading prompt builder; matched
scope and first-1000 controls remain explicit comparisons.
Historical protocols remain unchanged and need separate, independently reviewed
prospective translation before activation; translation alone grants no source admission.
No campaign is activated by installing this machinery, and no earlier failed qualification
becomes a pass. The [replay documentation](docs/drift-replay/README.md#the-shared-closure-guard)
owns the preparation and measurement boundary.

##### Qualification-first priority, 2026-10-06

The owner may authorize a prospective qualification-first campaign within the same 239-attempt
allowance. Its only alternate order is qualification, replay, live. All 30 qualification slots
must have actual request bindings; the 31-attempt limit includes its one registered retry.
Every replay and live slot must be explicitly deferred. Their fixed planned slot identities
and batch partitions remain, but their request maps are empty and their protocol, binding and
evidence fields are explicitly `null`. Those fields express absent admission, not placeholder
hashes or an exemption from a source requirement. A partially held later lane or held qualification
slot refuses this profile.

Qualification can then reserve without replay acceptance. Its sealed fourth grant, actual native
source and prompt checks, model and packet bindings, independent batch reviews, historical
631/28 prefixes, shared ledger and activation guards still apply. The 190 replay and 18 live
allowances cannot be borrowed. Held lanes cannot reserve or pass either batch or lane acceptance.
A failure still stops the whole campaign. Replay's original protection obligations remain pending
behind its hold; qualification must independently meet its own typed native source and five-kind
floor. This profile does not depend on completing separate observer, ordinary-session, cold-study
or native-window measurements.

This is a new reviewed prospective authority, not a migration of an activated campaign.
Its manifest remains immutable: there is no automatic unholding, replacement genesis or reset.
Releasing the held lanes later requires a separate reviewed design that preserves charged
attempts. Installing the guard or preparing cases does not activate it or supply blind marks.

##### Charge-preserving qualification successor, 2026-10-06

The owner authorized 31 fresh qualification attempts after the stopped run reached 30 native
qualification charges and two shared charges. This replaces the stopped lane's 29 unused
attempts; those cannot be added again. The fifth grant's bound key has a cumulative native
ceiling of 61. Earlier keys retain their 28 or 59 ceilings. With 190 replay and 18 live attempts
still held, the cumulative shared allocation is 241: two spent, 31 fresh and 208 held. No held
allowance can be transferred to qualification.

The fixed successor manifest and independently reviewed handoff bind the original manifest,
activation anchor, complete two-call shared state, thirty-call native prefix, failed fourth
result and actual native/shared attempt joins. The old semantic stop is established by its
settled failure receipt; an explicit stop receipt is bound only if it already exists. The
successor never creates a stop file for the old run or rewrites its failure.

An explicit one-time initialization appends one epoch to the same account ledger under its
existing lock. The original state projection, excluding only the new `epochs` field, and its
receipts remain bound. New transition and reservation receipts live in the separate
`.epochs/1/` tree. The new epoch has its own reviewed zero-charge activation anchor and fresh
batch acceptance; it cannot inherit the old opening batch's acceptance. The original campaign
remains stopped and inspectable. Missing or changed ancestor, transition, handoff, source or
grant bindings refuse further launches.

The fifth grant and handoff require newly frozen case, marks, rubric, model and actual request
bindings. Qualification alone may spend up to 31 attempts, including its opening exposure and
one registered availability retry. Replay and live remain held. The existing failure, orphan,
batch review and source guards apply to the new epoch. Installing this software neither
initializes an account nor supplies a grant, source admission or accuracy result.

##### Login-repaired qualification continuation, 2026-10-07

After the owner reported repairing Claude Code sign-in, they authorized carrying the fifth
run's 29 unused attempts forward and adding two. The sixth grant admits 31 available attempts,
including the first diagnostic exposure and one retry. All 32 native charges and four shared
charges remain spent. The cumulative native ceiling is 63 and shared allocation is 243,
including the unchanged 190 replay and 18 live attempts held. Earlier keys keep their earlier
ceilings. This is one finite continuation, not permission to reopen arbitrary stopped runs.

The fixed login-resume manifest and independent handoff bind the stopped fifth result, all
ancestor manifests, transitions and reservation receipts, the exact native 32-call prefix,
and the new source, scorer, packet, marks, model and request digests. Initialization appends
only epoch two under the existing account lock; both earlier epochs remain unchanged and
inspectable. No earlier batch acceptance carries forward. Missing or changed ancestry refuses
execution. The original three-repeat protocol and batch stops remain required.

Only qualification opts into execution diagnostics. Its raw stdout and stderr stay in private
transient files and are deleted at cleanup; neither is added to a diagnostic receipt. Both
streams retain independent supervised file-size limits. The receipt holds the charged attempt
identity, request/model digests, actual return code when available, monotonic elapsed time,
closed exception category and a closed reason label from at most the first 8 KiB of each error
stream. A text match is a CLI-reported hint, not proof of provider causality. Successful answer
text is never used to classify an authentication problem. Diagnostic receipts stay in the
owner-only packet directory (0700, files 0600), never public results or dashboard data.
Unwritable or non-private diagnostic storage refuses before charging; a later write failure
cannot refund a charged attempt or authorize another call.

##### Per-clause qualification continuation, 2026-10-07

After the sixth run stopped on an accuracy failure, the owner authorized a corrected producer
and a fresh qualification. The seventh grant carries its 29 held attempts forward and adds two,
for 31 available attempts: thirty readings and at most one availability retry. All 34 native
charges and six shared charges remain spent. The cumulative ceilings are 65 native charges and
245 shared attempts, including the unchanged 190 replay and 18 live attempts held. No earlier
key receives the new ceiling, and a semantic stop cannot be retried.

The fixed per-clause manifest and independent handoff bind the failed sixth result, its accepted
opening batch, every earlier stopped epoch and immutable reservation, and the exact native
34-call prefix. New source, scorer, packet, marks, model and request bindings precede execution.
Initialization appends only epoch three under the existing lock. Missing, changed or unfinished
ancestry refuses execution; older epochs are never reset or resumed. Installing the software
does not initialize an account, admit a packet or supply a passing score.

The full pre-execution suite caught a scope omission after the zero-charge preparation was
activated. A fixed, independently reviewed zero-charge reseal record binds both preparations,
their handoffs and the exact original transition bytes. It permits one replacement of epoch
three's strictly empty genesis, before any reservation or charge. An exclusive immutable reseal
receipt is written before the account update; the original transition and every charged ancestor
remain intact. Missing or mismatched records, a partial update, a second reseal, or any attempted
reading refuse execution. This correction adds no allowance and cannot repair a scored failure.

The opening is the first registered exposure, followed by batches of nine, ten and ten with
independent review between them. No old acceptance carries forward. Existing source, diagnostic,
charge, retry and stop guards remain required. This is one finite continuation, not permission
to reopen arbitrary stopped runs or borrow held replay and live allowance.

##### Clause-isolation qualification continuation, 2026-10-07

The seventh run identified both sampled Goal departures but judged an approval-qualified
outcome whose scope was unknown. It stopped after two charged readings. The owner approved
carrying its 29 unused attempts forward and adding two, giving one new 31-attempt allowance
for thirty fresh readings and at most one availability retry. All 36 native charges and eight
shared charges remain spent. The new cumulative ceilings are 67 native charges and 247 shared
attempts, including the unchanged 190 replay and 18 live attempts held. Earlier grants retain
their own ceilings, and the current semantic stop cannot be retried.

The fixed eighth grant, manifest and independently reviewed handoff bind the stopped seventh
result, every charged ancestor and immutable receipt, the seventh run's opening acceptance,
and its original zero-charge transition and reseal. Initialization appends only epoch four;
no earlier state, stop or acceptance is reset or carried forward. Missing or changed ancestry
refuses execution. Admission and the complete local checks precede zero-charge activation;
merged software and passing CI precede every model call.

Source-derived inputs bind the corrected producer, parser, scorer, exact native model request
and binary before output. A changed attribution criterion must declare its scope and receive
fresh independent pre-output marks and rubric adjudication. Unchanged expectations may transfer
only after their material, scope and selection are independently checked. No result is regraded
and no answer from a changed producer counts toward the new run.

The first exposure is the one-call opening, followed by independently reviewed batches of nine,
ten and ten. The existing semantic, coverage, charge and availability guards remain; one retry
cannot cross a semantic stop. This is one finite continuation, not authority to reopen arbitrary
runs, increase an older ceiling or borrow replay and live allowance.

##### Conditional-priority qualification measurement, 2026-10-07

The eighth run stopped after two parsed answers because an approval-qualified outcome was
judged without established approval. The owner approved carrying its 29 unused attempts
forward and adding two, giving 31 available attempts for a fresh thirty-reading measurement
and at most one availability retry. All 38 native and ten shared charges remain spent.
The new cumulative ceilings are 69 native and 249 shared attempts; replay's 190 and live's
18 attempts remain held. Older grants and their stops retain their original limits.

The owner also removed the requirement to stop measurement at its first failing semantic
batch. Only the ninth-generation campaign may continue to the next registered exposure after
a semantic failure. Every wrong answer, grade and charge remains recorded. Such an exposure
is terminal measurement evidence, never a retry slot. Batches of one, nine, ten and ten still
require independent measured review. A measured review records the actual failures and cannot
stand for qualification acceptance. A failed aggregate remains failed and cannot arm another
lane or the qualified browser-verification route.

Coverage, protection, orphan and source-binding failures still block launches. An unstopped
process or oversized response latches a protection stop without retry. The existing limit
on consecutive unusable attempts and the single registered availability retry remain. No
option or arbitrary manifest field can remove these checks or increase the finite allowance.

The fixed ninth grant and reviewed handoff bind the complete paid predecessor, including
its accepted opening, every earlier failed result and immutable receipt, and both original
transition and reseal in epoch three. Ordinary initialization appends only epoch five;
it resets no earlier state and carries no prior batch or lane acceptance. Missing or changed
history refuses execution. Source admission and the complete local checks precede activation;
merged software and current-head passing CI precede spending.

Fresh source-derived inputs bind the corrected producer and scorer before output. Unchanged
expectations may transfer only after their scope, material, selected entries and citation
menus are independently checked. A changed producer cannot reuse earlier answers or regrade
an old packet. This amendment permits completing one finite measurement, not reporting a
failure as a pass or reopening an earlier stopped run.

##### One qualified Claude-only browser reading, 2026-10-07

After the ninth-generation qualification passes, a separately reviewed profile may allocate
one of the existing 18 held live attempts to a foreground browser reading. The other 17 live
and 190 replay attempts remain held; this adds no attempt to the 249 shared ceiling. The
profile binds the actual qualifying result, all thirty usable exposures, full qualification
acceptance, current runtime and scorer, model request and independently reviewed browser
context. Measured batch reviews cannot supply that acceptance. An explicit technical stop
refuses the route even when an earlier qualifying result passed.

The wrapper starts the genuine application and preserves its consent, provider selection,
collector, resolver and native executor. Its private PATH excludes Codex; background reading
is disabled. Before the press, disclose Claude Code and Anthropic and bind the selected
session, saved intent, consent, startup identity and exact prompt. Only this registered
foreground request may launch the model. Construction and mocks establish no browser pass.

The route account and context use a separate fixed conditional-priority namespace. Its
exclusive activation marker remains outside that namespace, at
`~/.compass/claude-route-live00.ACTIVATED.json`, so deleting an account or restoring a prepared
profile cannot mint a second allocation. Every reservation stays charged, and settled
failures are immutable. A late source change cannot hide an already charged native warning
or prevent its durable closed settlement. Missing state, orphaned calls, unknown statuses
and source or admission changes refuse another launch; no retry is allocated to this route.

##### Tenth qualification continuation, 2026-10-30

The ninth run measured all thirty registered readings and failed without stopping. It used
none of its one availability retry. On 2026-10-30 the owner funded one tenth continuation of
31 calls: the held retry carries forward and thirty attempts are renewed. The cumulative
ceilings become 99 native and 279 shared attempts, with 68 native and 40 shared charges
retained. Replay's 190 and live's 18 attempts remain held.

If the tenth fails, one corrected retry run of at most 31 more calls may follow, and then the
study stops. Its numbers follow from what the tenth spent. With P native charges when the
tenth's failed result is recorded (69 to 99), the retry carries the tenth's 99 - P unused
attempts and renews its P - 68 spent ones. Its ceilings are P + 31 native, at most 130, and
279 + (P - 68) shared, at most 310. It needs its own grant, the eleventh, whose prior result
must read `failed` with an attempt count equal to P - 68, and its own reviewed handoff and
epoch seven. The grant chain's fixed bound is eleven names. Once any grant has carried an
allowance, a later grant that carries none admits no charge: its key is held to the 28-call
base cap, and a charge under it is refused even if a ledger built under the grant before it
asks.

The tenth and the retry keep the ninth's measurement rule. All thirty readings are measured, a
semantic failure waits for its batch review instead of stopping the run, and only an unusable
attempt may use the retry. Each fixed grant and independently reviewed handoff binds the
predecessor's charges, batch reviews and failed result, every earlier epoch and the native
prefix. Merged software and passing current-head CI come before any spending.

The study's ledgers, epochs and receipts were written under `~/.cargento`, before the rename
moved the default store to `~/.compass`. They stay there. The scripts read the native
qualification ledger, the shared campaign ledger (`analyze-closure-spend.json`, with its
`.epochs` and `.reservations`), the replay ledger (`drift-replay/spend.json`) and the browser
route's account, context and activation receipt at fixed paths under `~/.cargento` in the
account's own home. Neither `COMPASS_HOME` nor `HOME` moves them, and no study ledger is read from
`~/.compass`. Nothing is moved, copied or rewritten. A ledger missing from `~/.cargento` reads as
empty, exactly as a missing ledger always has. An empty ledger cannot begin with the committed
chain, so every charge is refused. Packet homes and the replay's cases and marks are not
ledgers: they are found through `COMPASS_HOME`, which the operator points at the packet, as
before.

The freeze still reads lifecycle evidence from the live dashboard store. Two carried cases were
vouched by history observations that both stores have since rolled past, and their transcripts'
nearest Stop records are about 100 seconds from the stop. As an orchestrator decision of
2026-10-30, which the owner may overrule, such a case may be re-frozen with `--prior-packet` at the
same recorded stop. The prior packet must be the one a sealed grant names by its case digest,
with a committed result whose ledger chain still begins the spend ledger. Its case must be
recorded and unconfirmed by nothing, with the same session, lifecycle and capture time, and the
transcript must still hold the same bytes up to the capture, by that packet's own prefix
digest. Any mismatch leaves the case synthetic, and the scorer checks it all again. A result
counts these cases apart from transcript-vouched ones.

For this study only, the owner approved Antigravity (AGY) blind markers and reviewers on
Google's Gemini models `gemini-3.8-flash-medium` or `gemini-3.8-flash-high` for the October 2026 runs.
The [current rules](docs/abstention/README.md#agy-models-for-review-and-blind-marking) supersede
those model choices for new sends. Every marking, kind-review and
handoff-review receipt in a tenth or retry handoff, and every batch review, names its model and
effort. The effort is the one the model's name selects, and any other model or effort is
refused. The operator runs these calls from AGY under their own Google account. The dashboard
never sends anything to Gemini. What is sent:

- For source and kind admission and for blind marks, the case screen the marker prints: the
  harness and title (or the case id when there is no title), the recorded lifecycle and capture
  time, the opening request when one was recorded, the goal and each outcome line with its
  source, and the frozen evidence entries. Each entry is an id, a type, a source and a summary
  with its flags, plus a check's redacted output tail and, for a production-reading packet, the
  agent's excerpt. Such a packet also shows the newest final source: its outcome, fact id, time
  and word digest. The question for each constraint is sent too. Marks are made before any
  output exists, so a marker never sees the producer's answers.
- For batch and handoff reviews, the batch's charge receipts, statuses and counts, the producer's
  parsed answers and rubric grades, and the case material those answers cite, as above. The
  handoff review gets the digests and counts it binds.

Session ids, project paths, account identifiers, credentials and the ledger files themselves are
never sent. Titles, summaries, command lines and output tails can name the project's own files.
Redaction is the one a reading applies, and it does not remove those names.

##### Corrected retry qualification, 2026-10-31

The tenth measured all thirty registered readings and failed without stopping. It charged 30
native attempts, so P is 98, and it used none of its one availability retry. The one funded retry
therefore carries one attempt and renews thirty: 31 attempts at most, thirty registered readings
and one availability retry. The cumulative ceilings become 129 native and 309 shared attempts,
with 98 native and 70 shared charges retained. Replay's 190 and live's 18 attempts remain held.
After the retry the study stops, whatever its result.

The retry measures the corrected reader. Four deterministic guards in the reading's resolver only
move an answer toward not verifiable. They change no prompt byte, send nothing more and add no
call. The tenth's ten cases were re-frozen on that tree in a fresh packet home, because the
parser and intake stamps moved. Every prompt is byte-identical to the tenth's, so the 32 blind
marks transfer unchanged and no case screen was sent to a marker again. The packet stays on the
operator's machine, as every packet does.

The eleventh grant binds result 10's ledger chain, marks and inputs. Its fixed manifest binds
the actual request digests, and its handoff binds epoch six's thirty charges, its four batch
reviews, result 10, the five earlier epochs and the native 98-call prefix. An independent AGY
review (`gemini-3.8-flash-high`, effort `high`) returned GO on that handoff. It was shown the
grant, result 10's header, the handoff, the manifest with its request digests summarized, and
the preparer's recomputation. Those are digests, counts and case ids, never case text. Epoch
seven was initialized once, with zero charges.

The model binding was checked as before: the scorer copies the installed Claude Code binary to a
private location, verifies its bytes and signature, and runs only `claude --version` on the copy.
That call reaches no model. Each of the four batches is reviewed before the next, under the
measurement rule above. A false reassurance or a judged should-abstain answer still fails the
run, and an unusable attempt is the only one that may use the retry. Merged software and passing
current-head CI come before any spending.

#### Prospective Codex analysis qualification, 2026-11-09

The offline authority and approval helpers, metadata inventory, source freeze and batch scorer
are implemented. No real producer or completed study run exists for this protocol. The owner has
directed preparation. Each private-source step, provider send and publication still needs approval under the
[ordered owner gates](docs/abstention/README.md#owner-gates-in-order).
It qualifies Codex analysis levels only. Live estimate and Live monitor stay Claude-only, and
no Claude grant, ledger allowance or historical acceptance authorizes this work.

The first local read is an owner-approved metadata-only inventory under `~/.codex/sessions`:
rollout shape, size and dates, with no content. Nothing from that inventory goes to a provider
or Git. After the owner selects aliases and approves exact parent/child rollouts and capture
cuts, local processing may read bounded rollout content, saved intent revision, person messages,
checks, permitted output and lifecycle evidence. The same approvals apply to authored rollouts
in a separate private source tree, under the [Codex case protocol](docs/abstention/README.md#cases-and-blind-review).
The packet binds full source identities, prefixes, parser and selection digests. Source mappings, raw rollouts,
private paths, cases, rubric, marks and detailed readings stay in a private packet under
`~/.compass`. Packet homes may move; accounting may not.

The offline source freeze and production source recovery use transient raw cuts in an
owner-only directory (0700) and file (0600). They retain a cut only during derivation or the
pinned reader invocation and remove it on completion, refusal or exception. Abrupt termination may leave a private
temporary copy for the owner to remove. This promises neither secure erasure nor isolation from
another process running under the same account. Redact before clipping or displaying screens.
The Codex freezer applies the [recorded request comparison](#the-abstention-check)
before sealing the revision. The scorer recovers values
masked by the command parser from the verified source cuts in memory and applies the
production explanation scrub. If the mask set
is partial, the reader withholds the explanation. The scorer also screens model-authored detail
before it binds or writes the attempt. The masked shell values themselves stay out of the
packet and the prompt. Keep raw cuts out of caches, history and public artifacts.

Before each OpenAI batch, show all ten registered slots (case alias and repetition), each exact
request digest, model/effort, verified CLI binding digests, evidence categories, whether the
single availability retry is included and remaining allowance. The owner approves that batch
of ten; consume each listed slot once under the charge lock before launch. Three approvals
cover the thirty registered readings. A batch approval may include the study's single
availability retry for an unusable attempt in that batch. OpenAI receives the production
reader's redacted frozen intent, selected person messages, recorded checks and permitted
output through `reading.CodexReadingModel` and
`observer.codex_exec`, selected by `reading_route.resolve`. The proposed pin is today's
`gpt-5.6-luna`, effort `max`, to OpenAI; no fallback inherits it. Preparing a prompt locally
authorizes no send. A changed, unlisted or consumed slot refuses. The Codex production prompt
omits assistant messages and final replies.

Before each Google evidence-sharing step, present the exact redacted screens locally and obtain
one owner approval per send covering exactly the listed payload digests, recipients,
model/effort, purpose and call ceiling: the blind-marking set, then each review batch.
`mark_abstention.py` masks credential shapes on intent marking screens and in their questions.
Apply `redact_google_screen` to UTF-8 review text before presenting it for approval. The
digest-only inventory accepts the screened bytes and refuses input the redactor would change.
Preparing or consuming a blind-marking approval requires each screen to contain visible text
after redaction markers and whitespace are removed.
The tool seals an owner-approved one-use artifact. There is no Google sender in the tooling.
Any future sender must call `consume_google_send` immediately before sending and transmit
the immutable bytes it returns. Changed payloads,
send bindings, copied artifacts and consumed sends refuse. Consumption is durable before send;
an interrupted send needs reconciliation and cannot silently retry.
Google receives only the approved intent, bounded evidence/screens and marking questions for
two independent blind markers and separate kind review, with an arbiter for disagreements.
These reviews precede producer output. Subsequent batch or handoff reviews may include approved
producer answers, rubric grades, cited case material and receipt digests/counts. Record
`gemini-4-hydrogen-medium`/`medium` or `gemini-4-hydrogen-high`/`high` in each new review receipt.
AGY blind marking stays paused until the owner approves and runs qualification of these models.
The operator would make these approved calls in AGY under their Google account; the dashboard
does not send the study to Google. Session ids, source mappings, raw rollouts, account
identifiers, credentials and ledger files must not be sent. Commands and excerpts may still
name project files; the owner must see those names before approving the screen.

Only separately approved redacted digests, case aliases, marks, outcomes, counts, coverage and
decision metadata may be committed. Provider-sharing permission does not permit publication.
Private packets and detailed results remain local until the owner removes them. Accounting and
approval/charge receipts must be retained to establish allowance and prior spend; deleting a
packet cannot erase charges. Local cleanup does not delete provider copies; no provider-side
retention or erasure guarantee is made by this protocol.

The fixed, account-canonical producer ledger is
`~/.cargento/codex-qualification-spend.json`, with receipts under
`~/.cargento/codex-qualification-spend.json.receipts/`. The offline authority helpers implement
these paths; no grant or activation is supplied. They resolve from the operating-system
account's home; `HOME`, `COMPASS_HOME`, packet relocation and a new process cannot redirect or
reset them. A moved `HOME` refuses. Windows authority also refuses because the current account
home resolver there depends on environment variables. Review zero-charge genesis once before
activation. Authority and one-use approvals bind packet/cases/marks/rubric and source digests,
protocol/runtime/scorer, verified transport and exact requests. The public grant holds the
transport digest, never its absolute CLI paths or actual argv. Approval is specific to one
registered batch and lists its ten exact request digests and retry permission. Each slot is
consumed under the same lock that records the charge. A valid checkpoint can resume unconsumed
slots under that batch receipt across process invocations; charges are never renewed.
Grant publication and the final Codex answer-key write share the charge locks. A surviving
grant, ledger, receipts, immutable attempt records, public results, private packet checkpoint,
independent witness or committed Codex reviews prevent initial grant publication and freeze the
answer key. Initial publication creates the file exclusively. Sealing verifies the zero-charge
ledger, its immutable receipt, the witness and the committed review checkpoints before replacing
the prepared grant. See the [qualification protocol](docs/abstention/README.md#scoring-tooling).
The producer syncs each receipt in a private staging directory and publishes it exclusively.
It then advances a progress witness before replacing the ledger index. The witness is under
the canonical account's `~/.compass-qualification-checkpoints/`, outside the study and packet
homes. It binds the genesis, event and reservation counts, and event digest. Both ledgers
also lock there so replacing a study-home lock cannot create a second writer.
A failed staging write leaves the receipt inventory intact. Both ledgers validate the
receipts, replay the events and check the committed prefixes before repairing an interrupted
append. If the index and witness agree and the sole extra receipt is a valid next event,
the ledger quarantines it outside the receipt inventory. The prior state still governs.
If the witness is one event ahead and the sole extra receipt reproduces it, the ledger
replaces only the index. Missing receipts, multiple candidates, or a conflicting witness
or committed prefix stop recovery. Committed genesis and batch review receipts bind the
corresponding event prefixes. Keep the owner-reviewed commits
independently. A process able to replace the witness and the trusted repository can defeat
local integrity checks. The protocol does not authenticate the owner or isolate processes
sharing a UID.

Accepted exposures (owner ruling, 2026-11-25). The independent witness and the committed
checkpoints are the integrity boundary this study relies on. Three same-account attacks stay
outside it:

- Restoring the ledger, its receipts and the independent witness together to an earlier
  state, between two committed checkpoints, allows a second producer reservation or replay
  call for a slot while only one charge stays recorded.
- Replacing every lock file both ledgers take, the witness-side locks included, lets two
  writers reserve the same slot.
- Deleting the Claude reading witness under Git's common directory lets an edited Claude
  reading attachment be scored.

Each needs a process running as the owner that rewrites files outside the study home. The
owner accepts them because the study runs on the owner's own machine, the committed
checkpoints are on GitHub, where a rollback past them refuses, and every batch needs the
owner's approval with a review between batches. That review shows the charge count and
checkpoint a rollback or a second writer would contradict.

The scorer creates the output alias before it reserves the slot, so a collision on the alias
refuses with nothing charged. It then checkpoints the charge and records a durable launch
fence after checking the installation. It rechecks the installation before spawning Codex.
A failure after the reservation and before the fence, or a fence write failure, stops scoring
before another reservation.
The scorer keeps an
exclusive, digest-bound attempt record under
`~/.cargento/codex-qualification-spend.json.results/`. These records hold local outcomes,
bounded model explanations and the time each was scored. A reusable Codex result also keeps
the screened production assessment and digests for the assessment, frozen inputs, prompt and
producer. The scorer samples a timestamp just before invoking the producer and records it
after bounded capture. The same data stays in the private checkpoint.
Prompts and raw replies stay out.
The packet checkpoint holds the ledger's calls up to its last attempt, each matched to that
attempt's witnessed digest, so a reservation another client records in between stays out of
it for reconciliation. Every resume republishes the summary from the verified checkpoint, with
the charge count taken from the same verified calls and the date from the verified attempts,
before it offers an approval or reserves a slot. Resume compares the packet
checkpoint and each attempt to the witnessed ledger. A clean checkpoint that is one settled,
unarmed refund behind can advance through the verified refund before a later reservation is
reconciled. Missing, rewritten or symlinked records refuse. The owner can settle an interrupted
charge offline. A refund requires a reservation that never crossed the launch fence.
An unarmed reservation can only remain pending or be
refunded. An existing attempt must match its witnessed digest and any witnessed classification.
A fenced charge without a result receipt, or a witnessed usable grade whose attempt is
missing, stays charged as outcome-unknown. Only a witnessed unusable grade can qualify for
the availability retry. Semantic, coverage and protection failures keep their witnessed
classification when the attempt file is missing. A legacy digest-only receipt requires the
original attempt.

The approved argv invokes npm's `bin/codex.js` with the pinned Node found first on the child
PATH. The scorer locates a candidate native executable and pins Node before running it.
Both the native executable and the launcher must report the package version. Node's package
resolution receives the caller's `HOME` and `PATH`. Each version check receives the caller's
`PATH`, its own empty private `HOME` and `CODEX_HOME`, and runs from that private home.
The scorer checks Node's target platform and architecture during package resolution. Before launch
it rechecks the launcher, Node, the package resolution, the npm manifests and the native executable.
The argv names a private transient output alias of the production executor's temporary file.
A stale alias refuses before reservation, including the retry. The alias is removed after the
invocation. If that removal fails after Codex returned, the reply keeps its grade, the scorer
prints the error, and the leftover alias refuses the next reservation. The proposed allowance registers thirty producer exposures and at most one charged
availability retry.
Google marking and review need their own approved schedule and call ceilings. The proposed
schedule allows 74 to 96 Google calls across both full cohorts, including two markers,
independent kind/source reviews, bounded arbitration, handoff, batch and final reviews.
Together with thirty to thirty-one producer calls and zero to twelve level readings, the
maximum proposed evaluation budget is 139 calls. These are proposed ceilings, not grants;
the owner must approve the exact schedule and allowances before calls. Coding-agent turns are
outside this evaluation budget, and no dollar quote is established here.

Later analysis-level replay needs a separate fixed total in
`~/.cargento/codex-levels-replay-spend.json`. Fix it once with `levels_cases.py --cohort codex`
and commit the printed genesis checkpoint before approving calls. The replay ledger uses
durable per-event receipts and its own progress witness alongside the producer witness. The
committed checkpoint can advance to later printed prefixes. A lagging index can recover only
under the single-event rule above. A restored ledger and receipt directory that conflict
with the witness or a committed prefix still stop replay. Symlinked lock or receipt files
also refuse. Each charge lands before launch and remains charged even after a failure. Preview
and live replay require every selected call to prepare a unique prompt matching the frozen case
before approval starts. Live replay checks the actual prompt again before either ledger charges
it. An unreadable replay allowance refuses by path before writes or reservations that depend on
it. Windows or a moved `HOME` refuses the account ledger.

Codex replay settlements bind each reading's contents to its charge. Attachment and scoring
also require the charge's request to match the frozen prompt even for an earlier replay.
The Claude cohort writes a separate content witness under Git's common directory, keyed to the case and the committed
marks. Attachment checks every supplied reading against any existing witness before recording
a new witness. Replay checks retained readings and refuses a selected case whose witness has
no matching retained reading before it writes state or charges a call. The Claude cohort
also witnesses each call's start before its reservation, and its returned outcome before the
packet saves it, there. Each holds the inputs digest, the ledger job id, the local path of the
reading ledger the call was reserved on and the outcome, nothing more. A call that started, has
no outcome and may have been charged on that ledger is not read again, and neither are the
inputs of a call that returned a reading the packet no longer holds, even if the packet's replay
and result files were deleted. A pending marker matching a witnessed start uses the originating
ledger to determine whether its job was charged. A damaged pending timestamp leaves the possible
charge spent. A second replay of the same committed marks
refuses while one runs. Scoring checks the attached readings against those digests and refuses
if it cannot verify the replay ledger. The study records only the allowance genesis in the
committable score.

Both levels replay cohorts recover masked shell values in memory. Codex uses sealed source
cuts. Claude Code uses the same records as its freeze, including every qualifying record
for an explicit cut or the full selected transcript for an uncut case. The replay verifies
the source digest and frozen evidence. If recovery fails, is partial, or cannot establish
that evidence, replay withholds explanation prose. This includes older Claude Code packets
without a source digest.

Before storing a new replayed reading, the tool applies the destination case's own shell-value
scrub and the shared prose redactor. The same rules apply when reusing a sibling's reading.
A Codex reuse that would change the settled reading digest is refused. Earlier saved readings
and historical abstention scorer results can still contain a bare value from a masked command.

Each replay also needs one-call approval, reading consent, tool-output consent and capacity in
the ordinary rolling reading-permission ledger. Deterministic level scoring makes no model
call. Attachment and scoring require the verified replay genesis, including an approved
allowance of zero. Explicit qualification reuse also needs a settled usable or semantic-failed
attempt with a witnessed assessment and matching input, prompt, producer and reading digests.
Both checks require the witnessed timestamp to fall in a later whole second than Git's blind
marks commit and keep the original assessment intact. Qualification verification checks the
immutable attempt, independent witness and committed reviews without repairing the index or
quarantining receipts. Ordinary replay,
attachment and scoring leave the qualification ledger unread. A reused charge stays with
qualification and spends none of the separate replay allowance.

After each exposure, checkpoint; the next listed call and any explicitly included availability
retry may run automatically within the approved batch. Stop after each batch for the owner's
review before the next batch begins. A failure,
timeout, interruption or orphan reservation remains charged or unresolved until reconciled;
it never silently becomes unused allowance. Missing activated accounting or receipts, a moved
binding, missing approval or uncertain source provenance must refuse before launch, rather
than recreate an empty ledger or fall back to another producer. An availability retry needs
the batch approval to state it, and a visible charge. A semantic
failure cannot be retried away. Preserve prior
charges, failed results and review records. Exhausted allowance stops the study whatever its
result. Scorer PASS, producer acceptance, final analysis-level acceptance and approval to
publish redacted results are separate decisions.

#### Prospective qualification source cuts, 2026-10-05

The opt-in typed-Claude qualification freezer may make an owned transient copy of the raw
historical source prefix, as the replay already makes a cut transcript. This is a study-input
exception to the runtime's memory-only source recovery rule, not permission to cache recovered
replies. The source-cut helper admits a prefix no larger than 32 MiB and uses bounded lookahead
to prove the capture boundary, refusing records over 1 MiB. The existing freeze and vouch
provenance scans retain their separate limits. The source is opened without following a symlink
where supported; its
descriptor identity and source stamp must agree before and after the read. A 0700 temporary
directory and a 0600 file hold that raw input only while the stamped production reader runs.
Normal completion, refusal and exceptions remove the cut. Abrupt process termination may leave
an owner-only temporary copy, which the operator must remove; the code does not promise secure
erasure or protection from another process under the same account.

The frozen packet retains existing bounded agent excerpts and exact selected identities,
prefix, word and prompt digests. Recovered complete replies remain in memory and enter no new
packet field, marker output, cache or history. Later source appends may be ignored beyond the
bound capture prefix, but a changed prefix or selection refuses before transport. Existing
packets are never upgraded. This first prospective protocol refuses adopted goals and sourced
outcome lines; it establishes neither their qualification nor model accuracy.

The model-free studies use separate tagged cohorts under that same private directory. Their
initial blind marks stay private before later proof is opened. The exact imported cohort,
including the later proof key where used, is bound by committed counts and a digest before
output. Positive-proof marks name only recorded evidence in the private key. The Codex study loader
reads an operator-selected CLI or editor parent log, rejects exec and worker metadata, applies the
runtime's measured injection filter and masks words before private storage. Its committed result
holds one salted case id, counts and a digest. It calls no model, adds no runtime fact and grants
no progress check eligibility. The historical replay cases and reads are not overwritten.

#### Reviewed native export intake, 2026-10-06

The owner-approved qualification source work also admits explicitly reviewed Claude Code
exports outside the canonical projects directory. The marker's export freezer and the scorer's
reporting and scoring modes require the paired
`--reviewed-exports` manifest path and `--reviewed-exports-sha256` digest. The manifest has a
closed schema, at most 32 distinct full session UUIDs, canonical absolute regular-file paths
whose basenames match those UUIDs, and complete-file SHA256 digests. Its review fields record
the caller's review; they do not authenticate a reviewer or confer trust on a case-supplied
path. The caller must independently choose the manifest and pin its digest. A process able to
rewrite all local inputs remains inside the accepted same-account trust boundary.
Claude case specs under this explicit resolver use eight lowercase hexadecimal identity characters.
Malformed ids and full-UUID aliases refuse before board, history or canonical-source fallback;
the manifest still binds the full UUID. The default path without this opt-in is unchanged.

This initial import admits only idle captures with an exact native Stop timestamp, the configured
settle interval, and no conversation continuation through the capture cut. The Stop must name
the preceding top-level, non-meta, non-sidechain assistant `end_turn`, with a valid earlier
human ancestor in physically prior UUID ancestry. Native metadata clocks may be skewed; parent
wall-clock ordering is not required. The final and human ancestor must yield their native text
events, which excludes thinking-only, synthetic-agent and injected-only records. This does not
require the ancestor to survive prompt selection or guarantee whole final-word allocation.
Missing `hookLabel` means `Stop`; another explicit label refuses. This route
currently supports only `preventedContinuation: false`. A true value is unsupported here, not
proof of continuation; the canonical collector and its existing Stop semantics are unchanged.
The first physically future record ends the prefix even if a later-written record is backdated.

The manifest is limited to 64 KiB, each complete source to 32 MiB, and each native record to
1 MiB, counted on the native newline-only record boundaries. Literal carriage returns inside a
record or between JSON objects on one line refuse; CRLF terminators and escaped JSON carriage
returns remain valid. Nonregular files and symlinks refuse; opened descriptor and path stamps must agree
through the bounded read. The existing 8 MiB check scan and 400,000-byte tail remain unchanged.
An admitted export is rebuilt directly through the native freeze helpers without a live board
read. Source lookup, machine vouch and the scorer use the same explicit resolver. Immediately
before the charging delegate, the scorer rechecks the manifest, complete source, native cut,
case and production selection, plus the current intake scripts and runtime parser stamp.
Changing even source bytes beyond the prefix requires a new reviewed manifest and packet.

The source-cut exception above still governs transient raw input and cleanup. Receipt metadata
is separate from the production-reading seal; it adds no complete reply cache or new evidence
class. Existing cases without a receipt retain their canonical provenance rules and are never
upgraded by a matching UUID. Import establishes source and lifecycle eligibility only. It does
not supply semantic blind marks, a genuine-kind verdict, accuracy, a grant, campaign activation
or permission to bypass a spend guard.

A violation here is a committed file under `docs/abstention/`, `docs/drift-levels/` or
`docs/drift-replay/` carrying a session id, prompt text, a recorded command or path, or model prose,
or a scoring run that reaches the annotation store or the reading route.

### Cockpit dispatch and terminal reads

Dispatch markdown is read from `XDG_RUNTIME_DIR/spacedock-dispatch` when available, with the
legacy `/tmp/spacedock-dispatch` path retained for existing producers. The legacy location is in
a shared temporary namespace where another local user can plant matching filenames; a filename
match alone establishes neither ownership nor safe contents. Both use the same checks:
`O_NOFOLLOW`, an anchored directory descriptor, realpath containment, regular files owned by the
current uid, and refusal of group- or world-writable files. Files larger than **65,536 bytes** are
refused, including growth during the bounded read. The directory must also belong to the current
uid. Platforms without the POSIX no-follow and ownership checks refuse this source. The 32 MiB
semantic backfill limit applies to transcripts, not dispatch artifacts: a dispatch is a short
Markdown file, and a transcript-sized allowance would let a planted artifact force a large read.

`spacedock.read_dispatch_artifact` is the one reader of either directory. The project context and
the Codex collector both call it, and the entry is opened with `O_NONBLOCK` so a planted named pipe
is refused instead of stalling collection. It also refuses a directory with any group or world write
bit, sticky or not, and an entry with more than one hard link, both checked on the opened
descriptors. Both consumers check the runtime directory before the legacy `/tmp` path
(on macOS that is `/private/tmp`) and accept semantic dispatch names, including session UUID
prefixes and advance handoffs, as well as legacy `spacedock-ensign-` names. On macOS, dispatch
paths spelled under `/private/tmp/spacedock-dispatch` use the same checked reader as `/tmp` paths;
a symlinked dispatch folder or file is still refused. The Codex collector
takes at most the first 40 lines of 2,048 bytes each from what the reader returns, and keeps
a title, a stage and a workflow directory from them.

`SPACEDOCK_BIN`, when set, must be a full path; otherwise discovery resolves `spacedock` on the PATH
elements that are full paths (walked by hand on Windows, never the current folder) and also
requires a full-path result. On Windows a driveless
`\spacedock.exe` does not count, because it resolves on the current drive. Accepting a relative
override or resolution could execute a planted program when the working directory is on `PATH`.
The child gets only `PATH` (the OS default with any `.` element removed),
`HOME`, `LANG` and `NoDefaultCurrentDirectoryInExePath=1`, a closed stdin, a fixed argv without a
shell, and a two-second timeout. Discovery output over 64 KiB is rejected after
capture; that is a parsing cap, not a streaming bound on subprocess output allocation.

The terminal registration file is created with mode **0600**. Its reader checks that exact mode,
uid, regular-file type and a **16 KiB** limit on the opened descriptor, refusing symlinks.
This capability trust check is POSIX-only; platforms without `O_NOFOLLOW` or `getuid`, including
native Windows, refuse terminal registration and report why. Shutdown uses a separate bounded
regular-file read of `server_generation` solely to decide whether to remove its own file. That
cleanup read does not require ownership or mode checks and never consumes a token, port or lease;
it preserves files with a different generation, nonregular files and files over the byte cap. The tmux
adapter attaches with `-r`; it exposes no pane-input method, HTTP input/control requests refuse,
and any client WebSocket frame closes the connection. Control lines and queued output each have
a **64 KiB** byte cap; overlong frames disconnect instead of growing the buffer. The snapshot
retains at most 12,000 characters. These bounds supplement the 512-frame limit.

The optional xterm JavaScript and CSS are vendored and served at `/assets/xterm.js` and
`/assets/xterm.css`. Only loopback peers with the ordinary origin checks can receive them, and
both return 404 unless the interaction feature is enabled. Serving an asset starts no terminal.

## Antigravity directions (a directions-only transcript read)

The directions reader reads one more file: Antigravity's
`<antigravity.root>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`, found by
`observer.resolve_directions`. Only records whose `type` is `USER_INPUT` and whose `source` is
`USER_EXPLICIT` are read, and of those only `content`, `created_at`, `step_index` and
`truncated_fields` (`transcripts.antigravity_direction`). The planner's responses and thinking,
tool calls, command records and their exit codes, system messages and conversation history are
never parsed into anything. The file is read by the bounded tail read every transcript gets. It
is refused when it, `brain/<conversation-id>`, `.system_generated` or `logs` is a link: its real
path must be exactly that path under the real `brain/` directory, so a link above `brain/`, such as
a linked `~/.gemini`, is followed and one below it is not. The conversation id is refused when it
could climb out of `brain/`. The reads then open the file without following a link where the
platform has `O_NOFOLLOW`, so a file swapped for a link after the check is not followed. Windows has
no `O_NOFOLLOW`, and a parent directory swapped between the check and the open is not caught on any
platform; both need write access to the owner's `~/.gemini` already.
Once opened, the direction readers retain that descriptor: replacing its pathname does not redirect
the read or discard the original file's records.

What is read is the words the person typed, the class every other harness's user messages are
already in. They become steer facts in the observed record, under the same line bound and
redaction as those, and the newest one is the row's title and last prompt when the CLI log does
not carry one, which it does not in 1.2.11. They are also kept in `semantic-work-history.json`,
cut to 112 characters, like every harness's directives, and `--forget` does not clear that store.
After a reader allows a reading, those directions may be sent to the reading model with the rest of
the record, whole up to 1,000 characters where the prompt has room, as every harness's user
messages are, and the opt-in unasked checks, when switched on, may send them without a press, exactly
as it sends a Claude Code, Codex or Pi session's user messages. The file is kept apart from `observer.resolve_transcript` on purpose:
every caller of that one reads work or tool output (the observer, the gate and Spacedock boot
scans, the working-directory read, workflow discovery), and none of them is handed this path, so
"Compass can't read work from this harness" stays true. A direction the harness truncated is
refused by "Add as a line" rather than saved as the whole of what was typed. The shapes behind
this are in
[docs/captures/antigravity/transcript-shapes-1.2.11-macos.jsonl](docs/captures/antigravity/transcript-shapes-1.2.11-macos.jsonl).

## Off-machine nudges (reaching the operator away from the desk)

Every signal Compass sends today needs somebody in front of the machine: the macOS popup, the
browser notification in a tab that is open, the board itself. DEC-4 ruled on 2026-09-02 that
Compass may reach further, in one shape and no other. The operator supplies one endpoint, and
Compass posts a count to it.

This is the section to read before building that, and it grants nothing on its own. The reach endpoint
provides this capability. The outbound surface is the quota poll, the explicitly enabled observer
model, and the operator-configured reach endpoint.

Why this needs its own section rather than an entry under Usage quota reads: that section's
endpoint list is closed, and every entry on it is a vendor Compass chose and verified. Here the
endpoint is one the operator pastes in, so the list cannot be closed and there is no vendor to
vouch for. What bounds the exposure is the payload rather than the destination, which is the
opposite way round from the quota poll and is why the two are not one rule.

The bounds, all of which hold together:

- Off until a URL exists. There is no default endpoint and no provider Compass picked. With no URL
  configured nothing is posted, which is the shipped state today. DEC-4 refused a first-class push
  through a provider Compass chooses, so an endpoint the operator already uses, ntfy, Pushover or
  a Slack webhook being the common ones, is the whole mechanism.
- One destination, and it is the operator's. The webhook URL must use HTTPS: HTTP is refused
  when configured or sent, because the URL contains a credential. Compass posts to that URL and
  nowhere else, follows no redirect, and ignores proxy environment variables. Those last two are the rules the four
  forwarders and the MCP server already hold to; the loopback check beside them is the one rule
  that cannot carry over, since the whole point here is a destination that is not this machine. So
  a redirect cannot move the destination after the operator chose it, and that is what replaces the
  loopback guard rather than sitting beside it.
- Counts and states, never a session. The payload carries how many sessions need a human and how
  many finished and were never read. It carries no session name, no project, no title, no path, no
  prompt text and no request text. A person who gets a nudge opens the dashboard to find out which
  session it was, and the count is the whole message.
- Two counts, not three, and the missing one is deliberate. DEC-4's own wording offered a third,
  how many sessions went quiet, and what is missing is not the elapsed reading but the threshold.
  `last_activity` is published on every row and the board renders an idle duration from it, so
  `now - last_activity` is a reading the runtime already takes. What nothing decides is when quiet
  becomes worth a nudge: `config.py` holds no such threshold, and `events.py`'s `stale` is a
  different fact, a finish stamp contradicted by later activity rather than a session that went
  quiet. A third count would therefore have to name its own threshold, and naming one is a product
  decision this section is not the place to make. If DEC-4's third count is wanted, that threshold
  is the work, and it is smaller than it looks.
- Throttled, and a change is what triggers it. At most one post per configured interval, with a
  change in the counts as the trigger rather than a timer, so a board that is not changing sends
  nothing and a flapping one cannot turn into a stream. At most one background delivery runs at a
  time, with no queue. A slow webhook does not hold the collection lock or delay board refreshes;
  DNS, connection and response headers share one five-second deadline, so a stalled or dripping
  webhook cannot occupy the delivery worker indefinitely. The response body is not read. A later
  collection can admit changed counts after the in-flight delivery finishes. Observing
  zero attention resets the count trigger even during delivery or URL resolution. After delivery
  and the cooldown, a new attention episode with the same counts can send another nudge.
- The stored URL is read as bounded UTF-8 from a regular file. Symlinks and reparse points are
  refused. Where the operating system provides them, no-follow and nonblocking open flags also
  refuse a link or FIFO substituted after the file check. The environment URL comes from the
  runtime's captured environment, not a later read of the process environment.
- The URL is a credential. A webhook URL is a bearer token wearing a path: whoever holds it can
  post to the operator's own phone. It is never logged, never echoed, never served on the loopback
  port, and never printed by `--diagnose`, which is the handling Usage quota reads gives a vendor
  token. Redaction has to cover the whole URL and not only a query string, because these providers
  put the secret in the path.
- Off switch. The feature ships `--no-reach` with it: a flag that disables the pathway for a run
  regardless of the stored setting, mirroring `--no-usage` and `--no-history` at every one of their
  sites, including the branch that forwards flags to a respawned daemon, so a restart cannot
  re-enable what the operator disabled.

A violation of any of those is a security bug: a post with no URL configured, a post to any
destination but the configured one, a redirect followed, a payload carrying any field beyond the
counts named above, the URL reaching a log line, a `--diagnose` line or a loopback response, or a
post rate above the configured interval.

What is accepted rather than solved: the endpoint is a third party, and what it does with a count
is outside Compass's control. That is the same trust the operator extends to that provider by
using it, and it is a real transfer. A count is a small thing to leak and it is not nothing. How
many sessions on this machine need a human, and when, says that the operator is working and roughly
how hard, to anyone who can read the notification stream. That is stated here rather than implied.

## Process lifecycle: written paths, and `/api/shutdown`

Server state under `~/.compass` (relocatable with `COMPASS_HOME`, authoritative when nonblank)
includes: `compass-<port>.json`, recording the running instance (`pid`, `port`,
`started`, `log`, `python`, `state_format`); `compass-<port>.json.origin`, a nonsecret record tied to that
instance's pid, port and start time; `compass-<port>.json.lock`, the persistent OS lock used to
serialize state publication and removal; `compass-lifecycle.lock`, the persistent OS lock shared
by store deletion and state publication; `compass-<port>.log`, where a detached (`--daemon`) instance's
output goes; `compass-dismissals.json`, the sessions the reader marked handled, described in
Dismissals below; `observer/<harness>_<sid>.json`, the sidecar `GET /api/observe` records when a
reader opens that panel for a session, named in invariant 2 above; `compass-history.json`, the
history of what this server observed, described in Local history above;
`compass-annotations.json`, local group labels, the typed or explicitly adopted goal, typed expected outcome lines and readings taken against
them, named in invariant 2 above and turned off by `--no-annotations`;
`declared-parents/claims.json` and its stable `claims.lock`, the
[launcher parent claims](#launcher-parent-declarations-and-group-labels), removed by `--forget`
while the lock remains;
`compass-deliveries.json`, what became of each notification this board raised, described in
Delivery records below; `compass-departures.json`, what an unasked check raised, described in
Unasked checks below and written only with that feature switched on; `compass-ends.json`, the
session ends this board observed, described in Session ends below; `ci-read-off`, the marker the
Read pull request status switch in Settings leaves when it is off, described in Pull request CI reads
above, which holds one line and is removed when the switch goes back on; and
`semantic-work-history.json`, the operator-cockpit prototype's own store, described under the
prototype below and not reached by `--forget`; and `compass-typed-presses.json`, the ids of the
typed `/compass:compass drift` commands a press from inside a session started a reading on, owner-only
and described in the drift action's row of What can reach into a session above, which `--forget`
keeps because it guards the spend as the spend timestamps do. One forwarder also writes a file
per conversation, in the same directory and named in invariant 2 above:
`statusline_hook.py` keeps `statusline-<harness>-<session>.json` per conversation, holding a
normalized state name and a timestamp, so a status line that fires many times a turn posts once. The directory is created `0o700` because the log can carry local paths: uncaught
tracebacks land there, not just Python-level prints. Nothing ever removes or rotates the log. A
clean shutdown removes that instance's state and origin record but leaves its log and both lock
files behind. A crash can leave the state and origin too. The log records a detached run, so
`~/.compass` accumulates one log file per port indefinitely.

A failed loopback probe cannot establish that a recorded dashboard is dead: a container can
share this directory while having its own network and process namespace. The origin record
contains a hashed machine identity, boot identity and, on Linux, network and pid namespace
identities. It contains no capability or session content. Linux reads the machine id and boot id
from local system files; macOS uses native sysctl identifiers; Windows uses MachineGuid and the
native boot GUID. Missing system identity makes provenance unknown. The state and origin are
written atomically as individual owner-only files, under the same per-port lock. New state
payloads carry a `state_format` discriminator: a missing, unreadable, malformed or mismatched
origin for one of these payloads never turns it into a legacy record and authorizes no cleanup.
For origin-aware records in the same boot, machine, boot and every measured network and PID
namespace must match, and a read-only process probe must positively establish that the writer
is absent. A different boot of the same machine is reclaimable only when the recorded start
predates this boot's measured start. The local port must be closed and released before removal.
Unknown or different provenance is preserved. Publication and removal recheck ownership under
the per-port lock. The serving process can remove its own exact PID/start record on exit,
including after an incomplete origin publication.

Initial state publication is mandatory, including with `--no-events`. If the state file cannot
be written, the dashboard exits `1` before binding, serving, recovery or shared Compass store access, naming
the state folder and the error class. Both publication locks are released. A daemon's launching
command reports the refusal too. This prevents a dashboard from using stores while hidden from
`--forget` on another port. If only the later origin-sidecar write fails, the dashboard reports
that failure and may serve: its published state file still makes `--forget` refuse cleanup.
A clean exit removes its own record; after a crash, missing provenance requires verification
before manual state removal, as described above.

Reboot recovery assumes unique machine IDs. Two machines sharing one machine ID and one state
folder, such as a cloned VM or image whose machine ID was not regenerated, are treated as one
machine. A reboot of one can therefore sweep the other's older record even while that dashboard
still runs elsewhere. Timestamps cannot distinguish these clones. Regenerate machine IDs or use
separate state folders for those machines.

Legacy records, with neither a format discriminator nor an origin sidecar, keep the older
per-operation behavior as a compatibility exception: an unanswered parsed record is reported
stale; stop removes it once the local port is released, even if its PID is locally alive; startup
sweeping requires the local PID to be absent and the port closed and released. Explicit startup
can replace a legacy record. These rules cannot protect a legacy dashboard in another network
or PID namespace sharing this folder. A successful new publication adds provenance protection.

Removal failures are reported by `--stop` with exit `1`. Lock files remain because unlinking a
lock can let two processes lock different files at the same name. Terminal discovery uses only
state filenames and health, never the tokens. After discovery fails, a spending action delegates
startup to lifecycle for the default port or explicit target port. Only that target's unknown
record vetoes startup, with its exact filename in the refusal; an unrelated unreachable record
does not veto it. Dead target records are recovered under the same lifecycle rules. A read
offers a conditional start command without inspecting state or deciding ownership. A refused
startup asks the operator to verify the dashboard is gone in its original environment before removing
only its state file and matching origin file. It does not recommend repeating the refused start.

Configured state roots, including `COMPASS_HOME` and the default `~/.compass`, may be links to
user-owned directories. On POSIX, Compass resolves the root through opened directory descriptors,
checks its type and ownership, and tightens excess permissions on an owned root to `0o700`. Every missing parent it
creates is private from creation, regardless of umask. It neither chmods unrelated existing
ancestors nor creates beneath a foreign-owned directory. On POSIX, state descendants are traversed from the
validated root without following directory links. Relative links at an admitted root or in a harness
store resolve against the held parent directory, including when an earlier link changes the path's
depth. The platform's own ancestor aliases, such as
macOS `/tmp` pointing to `/private/tmp`, remain usable.

Harness discovery validates existing configured store roots, tightening owned roots to `0o700`
on POSIX without creating absent stores. Claude applies the directory admission check to
`subagents/` before enumerating worker directories or workflow runs and preserves its permissions.
Refreshes reuse completed worker listings in memory while the directory stamps agree. If a
workflow run is unreadable, Compass still reports workers from readable runs and retries the
incomplete listing on the next refresh.
Harness-store reads use a separate shared opener. Owned store directory and transcript links work,
including a parent transcript on another disk. On POSIX, link traversal is bounded to 40 links;
linked directory targets and the opened regular file must belong to the current user. Reads use
that same descriptor, opened read-only and nonblocking, so a planted FIFO refuses without waiting
for a writer. Native-child admission retains its stricter layout checks. Ownership permits a
relocated store; it does not authenticate its content or establish containment within the store.
SQLite harness readers apply the same admission before connecting, but SQLite reopens by pathname,
so admission cannot close a racing path replacement.

Converted state writers and readers use the strict policy: final symlinks, nonregular files and,
on POSIX, foreign-owned files refuse. This applies to the shared state I/O helpers, daemon logs,
Python hook capability and memo reads, and MCP instance discovery; it is not a claim about every
state reader. Annotation, observer sidecar, delivery, departure, session-end, dismissal,
history, semantic-history, summary, copied-correction, tripwire, typed-press and reading-job
marker loads use this policy too. The limits from How much a progress check reads and the update-check preference also use it,
anchored to the configured state home. An unreadable or unsafe settings file restores default
reading limits and disables update checks. Terminal-monitor control records and locks are admitted
below the state home. Tripwire, monitor, long-reading marker and interaction-registration publications
refuse an existing link, special file or foreign-owned target before replacing it. The long-reading
publication fence checks the permission database with the same strict admission as other policy
connections; SQLite still reopens by pathname. Quiet-hours files also use strict state reads,
and the configured window comes from the server's runtime environment. OpenCode and Pi capability
reads add `O_NOFOLLOW` where supported, retaining nonblocking opens and regular-file checks.

Daemon logs tighten existing owned files to `0o600`. Annotation, observer sidecar,
semantic history, delivery, departure and session-end saves and status-line memos use unique,
exclusively created `0o600` temporary files, then replace the target atomically. POSIX creation and
replacement stay relative to the validated directory descriptor. Annotation saves retain their
file sync before replacement, directory sync afterward, and bounded retry for Windows sharing
violations. Without `O_DIRECTORY`, POSIX directory admission uses nonblocking opens and descriptor
type checks; annotation bytes still sync even where directory syncing is unavailable.
Shared state locks check the opened descriptor's regular-file type and current-user
ownership before tightening it to `0o600` and locking. Antigravity hook and status-line conversation
ids, including memo reads, must match UUID syntax.

Permission modes are advisory on Windows. The shared strict-read, atomic-write and log-append
helpers resolve configured roots, then refuse descendant symlinks and other reparse points.
They hold native directory handles without write or delete sharing during access. Strict reads and log
appends open the leaf reparse point itself and refuse it before reading or writing. These checks
do not extend to every state reader or lock: remaining pathname-only checks cannot close a racing
reparse-point swap.

`POST /api/shutdown` stops the server and is gated by the same `_local_ok()` checks (`Host`,
`Origin`, `Sec-Fetch-Site`) that already protect `/api/notify`. The `--stop` command sends an
empty body. If a client sends a body, Compass reads it in full before stopping and refuses
declared sizes over 1 MiB with 413. Any local process that can reach the port could already
read every session on the machine through `/api/data`, and can now also stop the server.
That is a smaller capability inside
the same trust boundary described above, not a new one.

`GET /api/overlays` reads the event overlay ledger and is a diagnostic, described in
[`docs/design-needs-input.md`](docs/design-needs-input.md#n-5-two-different-faults-produce-the-same-row-so-the-ledger-is-now-readable).
An overlay carries a harness name, the session's hook key, a state kind, three timestamps, and a
subagent id the hook supplied, capped at ingress. The hook key is Claude's eight-character
transcript prefix and the whole session UUID for Codex, Antigravity and Gemini CLI. `/api/data`
already publishes both forms, along with titles and prompts this route never sees.
It applies the strict same-origin check rather than the relaxed one `/api/data` uses for
navigations, and answers 503 when the process runs without a coordinator.

The same route serves the bounded record of state disputes, where an event overruled a session the
dashboard had read as waiting. A record holds the same fields plus the two activity timestamps the
reducer compared, and no more: the row's title and its state detail are deliberately absent, because
a state detail can carry a permission prompt's own text, an open question's, or a plan's first line.

### The status line files

`--footer` ([MANUAL](MANUAL.md#starting-and-inspecting-an-instance)) cannot reach the dashboard on every
status line refresh, so a running dashboard writes what it would say. For each Claude Code session on
the board it keeps `footer/claude-<hash>.json` in the Compass home, owner-only (`0o600`, in a `0o700`
directory), written atomically. The name is the first 32 hex characters of the SHA-256 of the session
id, so an id never reaches a path and the file name does not reveal it. The file holds one line of
JSON: a shape version, a time, the dashboard's process id, the count of the other needs on the
Needs you queue, sessions waiting on you and pending asks (`null` when no harness that can report a wait was read), the board's names for harnesses that
cannot report one, a `monitor` boolean, `stored_progress` (a departing level token or `null`),
`last_end` (`null` or an end reason and time), and `model_calls_paused` (`true`, `false` or `null`
for unknown). The status line copies a current departure token from the published session row.
The file holds no title, path, prompt, session id or tool output.

The dashboard writes only the page-default snapshot, only while it is serving, and never fails a
request over it (`test_footer_lines`). A file is rewritten when its content changes and otherwise
every 15 seconds, so its time says it was confirmed recently. A refresh after a wall-clock setback
restamps a future-dated file. Refreshes with no change also check lease
endings and sample the shared permission store outside the writer lock. Updates sample that store too,
so an older collection cannot supply a stale pause answer. Samples are ordered before store I/O.
A late older read cannot replace a newer answer. Unknown clears an earlier assertion.
The client prints `AI use paused` only for exact `true`, independently of the monitor, and
keeps waiting and quota segments. Resume AI use clears the pause segment on the next refresh.
The writer withholds stored progress when the snapshot lacks a current proof or the session's
transcript prefix cannot be confirmed unique. A later refresh can restore a level after validating
both. A session with a stored departure or a
standing monitor that leaves the board gets one final write, retried if it fails. The client shows an end note for five
minutes after the recorded end, except for the reader's own Off. A dashboard that stops removes the
files it wrote, including on `--stop`; a crash leaves them to the client's one-minute freshness
ceiling, after which the client ignores them, and to a sweep that removes strays older than an hour.
`--footer` opens a file without following a link, reads at most 8 KiB of it, ignores one that is
not a regular file, another shape version, dated in the future or older than the ceiling, and drops
any harness name that is not plain printable text. It reads the status line's standard input to a byte and time bound and sends
nothing anywhere.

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
[DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)).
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

## Session ends

A session's end is the one fact a final reading rests on, and until 2026-09-12 the board held it
only in the memory of the process that saw the `SessionEnd` hook fire. Measured 2026-09-11: three
sessions that read as ended came back after a restart as merely quiet, and no final reading could
be taken on any of them again. So the coordinator now writes the end through to
`~/.compass/compass-ends.json`, opened `0600` with the mode in the `open` call and written
through a temp file and `os.replace`, and a collection reads it back onto a row the running
coordinator never saw end.

A record holds a harness key, a session id and the harness's own stamp for the end. Nothing else:
no title, no prompt, no project path, no reason. One record per session id, the later stamp
winning, and at most 512 of them, the same count the coordinator's own memory refuses new ends
at, so the file can never restore more than a running board would have held. Nothing sends it
anywhere. A corrupt, truncated or over-cap file degrades to "no ends", and every row then reads
exactly as it did before this store existed; one malformed entry is dropped on its own without
discarding the rest.

What a stored end may not do is invent one. Absence means the end was not observed by any run of
this board, never that the session is still open, which is the same reading the coordinator's
memory gives. A stored end also loses to later activity: a session resumed while the board was
down produced no `session_started` this process could see, so a file written more than the
activity grace after its end is the only tell that the id is in use again, and the stored end is
then not applied. Activity here is whatever the row counts as activity, which is wider than the
session's own transcript: on Claude it is the newest of the task file, the parent transcript's
newest conversation record, the subagent transcripts, the agent files and the child sessions. The
parent is read by its newest `user` or `assistant` record rather than its mtime,
because Claude Code appends bookkeeping records such as `away_summary` after a turn stops, and
read as mtime one retired the stop it followed. The exposure accepted with that
guard is stated rather than solved. A harness that writes any of those after `SessionEnd` would
have its restored end dropped, and the row reads as it does today, no end observed, which is
honest rather than wrong. A live end, observed by the running coordinator, takes no such guard,
because the coordinator retires it itself the moment the id is seen in use.

A Claude Code turn stop may also be read from the session's own transcript (owner,
2026-10-02): its top-level `stop_hook_summary`, from the bounded tail the collector already
reads. Nothing more is read, stored or sent, and it is never written as an observed stop
(`finished_at`). Whoever can write the transcript can forge one, which is the local-process
exposure accepted throughout. The worst it buys is a reading the reader pressed for, saying it
covers a turn that had not finished. A summary written after a hook's feedback, which keeps the
turn going, is refused by the collector and by the scorer's transcript vouching above alike.

A Codex turn stop is read the same way from the rollout's `task_complete` record (owner, 2026-11-02), from
the same bounded tail, and is never written as `finished_at`. A `turn_aborted` is not a stop, and any
record about a turn newer than the finish retires it. The guard reads the rollout by its newest turn
record, which is not its mtime: Codex appends a settings change or the stopped turn's own late command
finish minutes after a turn ends, and read as mtime either one retired every stop. Those two shapes are
the only ones skipped, so a record type nobody has measured retires a stop. The forgery exposure is the
same local-process one, with the same worst case.

The coordinator is the only writer, so two flags govern the file by construction rather than by a
switch of their own. `--no-events` leaves it unread and unwritten, exactly as it leaves the focus
command with no capability: with no coordinator there is nothing to write an end and the
collection then reads none back. `--diagnose` builds no coordinator either, so it reads the
harness stores and never creates or touches this one. `--forget` deletes it along with the history
store, because the command removes the machine's memory of what it observed and a durable end is
exactly that class. It is refused while a dashboard is running on the port, and the history store's
refusal is what covers it: a live coordinator still holds the ends it observed in memory and keeps
publishing them, so the delete would change the file and not the board.

Two dashboards on one machine share the one file, and two ends landing in the same instant resolve
last-writer-wins on the whole file, the exposure Dismissals below already accepts; the write lock
is intra-process, as it is for the delivery record.

## Delivery records

Raising a notification writes one file: `~/.compass/compass-deliveries.json`, opened `0600` with
the mode in the `open` call and written through a temp file and `os.replace`, exactly as the
dismissal store is.

A record holds a harness key, a session id, the server's clock at the attempt, which producer raised
it, and one of five outcome tokens. Nothing else: no title, no prompt, no project path, no question
text and no notification body. What the operating system did with the banner is not in it either,
because nothing reports that back. Nothing sends it anywhere.

`POST /api/lane` is the one route that writes the browser half, and what it refuses is the point.
The page may report that a notification lane exists in it and may never report a delivery, so the
body carries two scalars about the tab and a body naming a session is refused with a 400 rather than
having its session dropped. The record it writes is one timestamp for the whole board, held in
memory and never on disk. It is gated by `_local_ok()` alone and carries no capability, for the
reason `/api/dismiss` does not. What a forged request buys is worth stating in the right direction,
because an earlier draft of this paragraph had it backwards. A forge stamps the server's clock at
the moment it arrives, so every raise already on record renders the sentence saying the report came
after it, which claims nothing. It is the raises AFTER the forge that render the reassuring sentence,
and the most it can say is that a tab reported a working notification lane some minutes before the
raise. That is a statement about a tab, never about a delivery, and the negative sentence it
displaces already claimed nothing either way. A local account that can post this can already read
every session on the machine through `/api/data`.

## Dismissals

Marking a session handled writes one file:
`~/.compass/compass-dismissals.json`, opened `0600` with the mode in the `open` call so it is never
briefly world-readable, written through a temp file and `os.replace` so a reader mid-write sees the
old file or the new one.

It holds a harness key, a session id, and two timestamps per entry. Nothing else: no title, no
prompt, no project path, no state detail. Nothing sends it anywhere either. The one route that reads
it out is `GET /api/cleared`, on the loopback port, and what that serves back to the page is strictly
less than `/api/data` already does. It applies the strict same-origin check rather than the relaxed
one `/api/data` uses for navigations, and answers 503 under `--no-dismiss`.

Two properties bound what a forged `POST /api/dismiss` can do. The body carries no timestamp: the
watermark that decides how long a mark holds is the server's own clock at the moment it lands, so
there is no value a caller can send that hides a row past that session's next write. And the file is
capped at 256 entries, oldest mark evicted first, so nothing can grow it without limit. A corrupt,
truncated or over-cap file degrades to "no dismissals", with every row visible, rather than
raising, and one malformed entry is dropped on its own without discarding the rest.

To clear it, delete the file, or use the page's `handled` chip to restore individual sessions.
`--no-dismiss` leaves it unread and unwritten for a run.

Two exposures come with the feature and are accepted rather than solved. The first is that clearing a
session suppresses its desktop popup as well as its row, including a session still waiting on an
answer, which is what the control is for when the gate was answered somewhere else. It is also the
most a forged `POST /api/dismiss` can achieve: one session's alert stays silent until that session
writes again, and its standing question is still on the board the moment the row is restored. The
second is that two dashboards on one machine share the one file. Each picks up the other's marks on
its next collection, but two marks landing in the same instant resolve last-writer-wins on the whole
file, and the losing mark is lost.
[`docs/design-dismissals.md`](docs/design-dismissals.md) records why that race is stated rather than
solved.

## Local history (the session history store)

The board is rebuilt from the harness stores on every start, so a restart used to leave it with no
memory of sessions that already ran. Compass keeps its own history of what it observed, on this
machine, so the board can open knowing what happened before it was last closed.

One rule fixes the rest: the store holds nothing the live snapshot does not already serve. What is
kept is session identity, states and the transitions between them, gate open and close, turn
boundaries and their timings, tool names and counts, and the derived two-segment project label the
board groups by: it is published on every row, it is capped at the last two segments rather than
being a path, and both panels that read the history group by it, so the history cannot be seeded
without it. Never a raw working directory.

What is never written to it, under any circumstances and with no exception available:

- Tool input, in whole or in part, including any substring of a command.
- Paths. Neither a session's working directory nor any path a tool touched.
- File contents, of any file. This includes all text and source records from the [Work map](#published-plan-fields).

**Prompt-derived text is avoided by default and allowlisted per field when a feature needs it.**
Until 2026-09-04 this was a fourth outright prohibition, and DEC-13 replaced it with the allowlist
below. What did not change is that the store keeps no prompt-derived text nobody named: a carrier
absent from the allowlist is banned exactly as firmly as tool input is, and the allowlist is a list
of decisions rather than a category.

The reason the ban became an allowlist is that it was stricter than the product around it and the
asymmetry was doing no work. The dashboard already publishes prompt text. Published text below owns
the enumeration, and the carriers that reach the page raw are these ten: `title`, `last_prompt`, `state_detail`,
`project_key`, `project_name`, `worktree`, `tasks[].subject`, `tasks[].activeForm`, `subagents[].name` and
`subagents[].parent`. More reaches the page through `records.safe_text`, including the observer's
derived goal and Codex's `title`, which is a prompt because Codex writes no generated title. And
`GET /api/observe` already writes prompt-derived text to disk as a sidecar under
`~/.compass/observer/`, redacted on the way in and written owner-only. Prompt
text on disk in Compass's own state was therefore already a shipped pattern with a review behind
it, and the history store was the one place holding a harder line than the surface it records.

A field carrying prompt-derived text may be kept only when every one of these holds:

1. it is named in the allowlist below, on its own line, with the feature that needs it;
2. it is already published on the live board, so the one rule above, that the store holds nothing the
   live snapshot does not already serve, still holds unchanged;
3. it has passed `records.redact_secrets`, through `safe_text` or `redact_clip`, **before** it is
   bounded and never after, the order Published text requires and for the reason given there;
4. it is bounded to a cap this section states;
5. it lives inside the retention window, the size cap, `--no-history` and `--forget` described
   below, with no separate lifetime of its own;
6. its admission bumps `history.SCHEMA_VERSION` and appends the old value to
   `history.READABLE_VERSIONS`, so an upgrade reads the records already on disk instead of
   discarding them. Every admission is additive, because each field is re-validated on its own
   and a record written before a field existed is a record with that field absent. The store
   used to compare the version for equality, which meant the bump that came with the first
   admission would have wiped fourteen days of history on upgrade with no signal but a reset
   reason nobody reads. A version outside that tuple is still refused, which is the case the
   header exists to report.

The allowlist, one line per field:

- `annotation_goal`, for the outcome baseline DEC-15b admits. What the reader typed one session
  should achieve, at most 1,000 characters as the annotation store bounds it and at most 256 as this
  store does, which keeps a longer goal's opening. Published on every row, redacted by `records.safe_text` inside
  `annotations.annotate` before either bound is applied, and kept so the words a reading was read
  against reopen after a restart and after the live row leaves the board.
- `annotation_line_1`, the first line of the expected outcome: one thing the reader typed the
  session should produce, at most 800 characters on one line as the annotation store bounds it and
  at most 256 as this store does. Same redaction and same reason as the goal.
- `annotation_line_2`, the second outcome line. Same bound, same redaction, same reason.
- `annotation_line_3`, the third outcome line. Same bound, same redaction, same reason.
- `annotation_line_4`, the fourth outcome line. Same bound, same redaction, same reason.
- `annotation_line_5`, the fifth outcome line. Same bound, same redaction, same reason.
- `annotation_line_6`, the sixth and last outcome line. Same bound, same redaction, same reason.
- `first_prompt`, the first recorded user prompt offered by DEC-22 so a reader can choose the
  original goal without retyping it. Published for Claude Code and Codex, redacted before clipping
  to 140 characters plus the clipping mark, and scrubbed to the same bound on history reload.
  Its existing history retention, size cap, `--no-history` and `--forget` apply unchanged.

[DEC-22](docs/design-reading-a-session.md#dec-22-your-own-prompt-may-become-your-goal) also admits
an explicitly adopted latest or first prompt as `annotation_goal`, and, since the owner's ruling of
2026-10-01 ([amended](docs/design-reading-a-session.md#amended-2026-10-01-up-to-five-of-your-prompts-may-be-chosen)),
one of up to five of the reader's own prompts chosen from the observed record, under the closed
source token `chosen-prompt`. The five are published as `prompt_choices` on the focused project
context only, each redacted by `records.safe_text` before it is bounded to the goal's 1,000 characters,
and they are neither stored nor admitted here: no history field holds the list, and only the one
the reader adopts is kept, as `annotation_goal`. A choice is resolved again on the server by its
fact id, and refused unless its displayed text and time still match an offered source; a copied
correction, a harness control and a local command are never offered. Authorship is inferred from the
harness user-message shape and injected-prompt filter, which fails open; it is not proof a person
wrote the message. The server resolves the published source again, requires its displayed text and
source time to match, and refuses implicit adoption over an existing goal. A terminal monitor start also adopts through this path, only while the store holds neither a goal nor outcome lines. It selects the page's draft, preserves discard and source-time refusals, and prints the saved revision's words and provenance. This save makes no model call and writes nothing into the harness session. Adoption uses the same
1,000-character, one-line annotation writer for the goal. Its closed source token and source time survive with
the revision and the reading that used it; an explicit goal save makes typed words instead.

Amended by the owner, approving the plan for Check progress, 2026-10-04: the menu's five choices are
built only when the reader opens it. A listed later direction may also be explicitly chosen with
"Make it the goal". The server resolves its fact id in the same session's own source record,
requires a person-authored message after the goal's direction floor, and verifies the displayed
words, source time and saved revision again before adoption. Claude and Codex use a stable,
bounded backward 64 MiB search so recent messages in long files and paged entries
can be reached after they leave the live tail or semantic history. Missing,
changing and ambiguous sources are refused. A duplicate outside the consumed
byte or clock allowance is not checked. The draft asks whether to keep or clear
standing outcome lines and saves only on Save goal. No list or whole source text is stored.
Every offered goal choice masks named credential forms before raw line breaks are folded and
before the goal cap is applied. This goal-only scan is uncached; Check progress keeps its own words.
The prompt lookup returns at most 4,096 source facts from the newest 64 MiB and
opening 32 MiB, sharing a two-second clock. It checks conflicting copies of
retained identities throughout those consumed ranges. The menu still publishes
at most five choices and no whole records. `prompt_scan` adds only a state and
byte or clock stop token, so a partial read is disclosed beside the choices. Known source clipping remains an excerpt even after whitespace folds.
Adopted goals never authorize unasked checks, even when the same revision has a typed output.

The history record also keeps `first_prompt_at`, `annotation_goal_source`,
`annotation_goal_source_at` and `annotation_line_1_source` to `annotation_line_6_source`, scalar
provenance for the admitted words: each line's source is the closed token `typed` or `entry`, and
the entry it came from is not kept here. Schema 4 reads versions 1, 2 and 3 without discarding
their observations, and a record's one `annotation_output` comes forward as line 1. Six line
fields make an annotated session's records larger than one did, so the size cap below ages other
sessions out sooner; the owner accepted that on 2026-09-24. Unknown versions still refuse. First prompts come
from a bounded two-MiB transcript-prefix scan, excluding generated titles, compaction summaries,
recognized injected messages and Compass's own command typed in a Claude Code session
(`/compass:compass`, any action), which asked Compass rather than the agent. Codex's `$compass` is not
recognised yet and is read like any prompt. The scan reads past each of those to the
next prompt. An unread prefix yields no first prompt; it never substitutes
a later record. A first prompt that is a harness control such as `/clear` is still the first
prompt, published with the boolean `first_prompt_control`. No goal is drafted from it, none is
drafted from a later record in its place, and the server refuses to adopt it. Source text is at most 140 characters plus the clipping mark. The page names an
excerpt rather than silently adopting a longer prompt. Missing source times prevent adoption.

On Claude Code the first prompt may instead be a message another local session sent this one, when
Claude Code marked its record as a verified local peer's (`origin.kind` `peer`, `verifiedLocal`
true). Its words come from the record's `origin.body`, never the envelope around them, with the same
redaction and bound. The sending session's name is published beside them as `first_prompt_sender`,
redacted and bounded to 80 characters, and is None for a typed prompt. A peer's text that would be
a harness control if typed is passed over, since the harness does not run it. Neither is kept in this
store: a row that carries a sender keeps no first prompt here. A peer's message is never a latest
prompt, an instruction, a typed press or consent. Its draft and an adoption of it carry the closed
source token `sent-prompt`, never `first-prompt`, and the server refuses either token on the other
kind of row, so the store never records a peer's message as words the reader typed.

A Claude Code session that states a goal with `/goal` has it read from the transcript's own
records, not from the prompt: the `goal_status` attachment that carries the condition, and the
`local_command` record that prints the command's answer. The read is forward and incremental over at
most the last 8 MiB, so a goal set before that and untouched since publishes nothing: a reader who opens
such a session cold sees no detected goal and can type or adopt one as usual. A clear is the same
sentinel with `met: true`, which is the only trace of one in an interactive session. A `failed: true`
verdict, which Claude Code writes for a goal it gave up on, is not a verdict, and a measured run
showed it ends the goal: Compass stops holding the goal, publishes the give-up as its own claim
(`session_goal_gave_up`, `{at, reason}`) and never calls it met. The condition
is published as `session_goal`, `{text, at}`, masked by the same prose masking a later direction
gets and folded to one line, and a condition over 4,000 characters, the limit Claude Code itself enforces, publishes nothing. A condition longer than the Goal field holds (1,000 characters) also carries `offered`, the
bounded excerpt an adoption stores, and `cut: true`, so the page marks it cut and an adoption names
exactly the words the store keeps; a shorter one carries neither key. A subagent's record is never the session's goal. Once the evaluator has decided, the latest `met: true`
verdict joins the goal as `verdict`, `{met, at, reason}`. The reason is the evaluator model's own
sentence, so it gets the same prose masking, is folded to one line and is cut at 500 characters with an
ellipsis. The page draws it quoted, as text, under the label "The harness's claim", and never as Compass's
own words. A not-met verdict is not read: the evaluator repeats it on every iteration while the goal is open, so it
is progress rather than an end state, and the card reports only the end state. Like a first prompt the goal is not in session history, and it is
stored only if the reader adopts it as their goal under the source token `session-goal`.

A clear and a give-up are published beside the goal and never as it: `session_goal_cleared` (`{at}`) and
`session_goal_gave_up` (`{at, reason}`), and a goal that followed another carries `earlier`
(`{how, at}`, with how one of replaced, met or gave-up). None of them holds the earlier goal's words. The
give-up reason is the evaluator model's own sentence and takes the same masking, one line and 500-character
bound as a verdict's reason; its iterations, tokens and duration are not published. Like the goal, none of it
is in session history, and a read that starts mid-file publishes none of it, since a missing value means unknown.

The verdict is a claim and Compass tests it. The test is code over the writes and checks the record already
holds, with no model call and nothing new sent anywhere. It is stored beside a reading's criteria as
`goal_verdict`, three closed values and a list of at most three fact ids, and a stored value outside them,
or a pair the test never gives (a pass with no fact behind it), is dropped on read and the reading renders
without it. The verdict never lowers a drift level and never counts as a passing check. A
reason that names nothing the record can show is "unconfirmed", never "disputed", because a capped listing
cannot prove absence.

The test also looks for text the reason puts in double quotes in the output of a check the record holds: only the
redacted last 180 characters the press already reads for one recorded check whose call ran that check and nothing
else that may print, never a read, an `echo` or another command's output, and never more than the press already
held. The search needs no grant, since it sends nothing, and keeps nothing: the stored answer is the check entries
and a count of one to eight, never a span or any output. A quoted span that holds a credential shape is not
searched, nor is one the check's own command line holds, and a match only says where the text is, so the answer stays "unconfirmed" and never raises a level.

A Codex session that states a goal with `/goal` has it read from the rollout's own records the same way, into
the same `session_goal`, `{text, at}`, with the same masking, the same 4,000-character bound, the same excerpt
keys and the same 8 MiB forward read. The goal is the objective a `thread_goal_updated` event carries, timed by
the goal's own `createdAt`; Codex writes that event for a set, an edit, a pause and a resume, never for a goal
the model creates itself, so a goal the model wrote is never published as the reader's. A clear is the
`User cleared the goal.` line Codex writes in its own `<codex_internal_context>` wrapper, published as
`session_goal_cleared` only when a goal was held, because Codex writes the same line for a clear with no goal
and before every new goal. An objective over 4,000 characters is stored by Codex as a sentence naming a file
it wrote the words to; that sentence publishes nothing, and the file is not read. The `<codex_internal_context>`
messages are Codex's own wording and are never read as a prompt the reader typed.

Codex records a goal met only in `goals_1.sqlite`, beside `sessions/` under `CODEX_HOME` (`~/.codex` by default),
so that file is read too (amended 2026-10-27). It is opened read-only through SQLite's `mode=ro` URI, and the
database is never written, though SQLite's WAL index (`-shm`) records the reader as it does for any reader.
Codex keeps the file in WAL mode, and once its last process exits the `-wal` and `-shm` are gone and a `mode=ro`
open fails; with no pending `-wal` data the file is then read as `immutable`, as the Antigravity stores are.
One query reads the thread id, objective and the two timestamps of rows whose status is `complete` and whose
objective is within the 4,000-character goal bound, at most 10,000 of them, and nothing else in the file: not the token budget, the tokens or time used, or any
other status. A row attaches to a Codex row's `session_goal` as `verdict` (`{met, at, reason}`, with an empty
reason, because Codex records none) only when its thread id is the session's id and its set time and masked
words match the goal the rollout published, so an edited, replaced or cleared goal never inherits another's
completion. The working model marks its own goal complete, so the verdict is weaker than Claude Code's
evaluator, and it is published and tested the same way: as the harness's claim, which a reading checks and
which never moves a level. A missing file, a build without `sqlite3`, or a read that fails publishes no
verdict; a failed read is kept as a store error, once per change to the file rather than once per row. Codex records no give-up, so a Codex goal never carries one.

An Antigravity session that states a goal with `/goal` has it read from the person's own typed input in
`brain/<conversation>/.system_generated/logs/transcript_full.jsonl`, a file beside the `transcript.jsonl`
the directions are already read from that holds the same records with no field cut. Only a `USER_INPUT` from
`USER_EXPLICIT` whose request opens `/goal ` and whose metadata carries agy's fixed `/goal is a [Slash
Command]` paragraph counts, and the condition is the request after the command. It is published as the same
`session_goal`, with the same masking and its own 16,000-character bound (agy accepted 5,000 and refused
nothing, so the 4,000 the other two use would drop real goals; a longer one publishes nothing), the same excerpt keys and the same 8 MiB forward read, and the same symlink
checks guard the path. agy records no end to a goal: a met or cancelled goal is a marker in the model's own
reply, which Compass does not read, so an Antigravity goal carries no verdict, no clear and no `earlier`, and
the latest `/goal` stays the session's goal. The server adopts an Antigravity row's `session-goal` and still
adopts none of its prompts.

The revision number beside them, `annotation_revision`, is in the record and not on this list. It
is an integer the board derives, not text anybody typed.

Reserved and deliberately not admitted, because nothing produces one and this store may not hold
what the live snapshot does not already serve: `assessment_at`, `assessment_cutoff`,
`assessment_revision_read`, `assessment_goal_result` and `assessment_output_result`. The names are
recorded so the admission that adds them does not re-argue the naming, and each still needs its own
line here.

A test binds this list to `history.PROMPT_TEXT_ALLOWLIST` and to the record's own field set: an
entry with no record behind it fails, and none of the carriers named in
`history.PROMPT_DERIVED_CARRIERS` may enter the record without an entry here. That tuple is a
hand-kept list of names, so a carrier it does not yet name is held out by this section and by
review rather than by the test. Adding a prompt-derived field to the record means adding its name
there in the same change.

The store may never widen the set of fields it keeps otherwise: a field that is not already
published on the live board is not a field history may keep. That condition used to run one way
only, because the board published prompt text while the never-list banned it outright; with the
allowlist the exception is gone and the condition runs both ways for an allowlisted field. The
derived two-segment project label is kept by the kept-list above while the never-list still bans
the paths it is derived from.

The store lives under Compass's own directory, next to the dismissals file, and is written the way
that file and the state file are. It is opened owner-only with the mode in the `open` call, so it is
never briefly world-readable, and it is written through a temp file and a rename, so a reader
mid-write sees the old file or the new one. The mode is advisory, exactly as it is for the state
file and the dismissal store: Windows ignores it, and root reads it either way.

Retention is 14 days by default, with a size cap, and both are configurable. Eviction is by age
first, oldest observation dropped first, so a session that fell out of the window cannot be brought
back by raising the cap. The age window and the size cap bound the store together, and raising
either does not stop the other applying.

The store is on by default. A digest of what happened while the user was away exists only if the
history was being kept before they left, and Compass already writes local state on the user's
behalf by default in the dismissals file, and writes the observer sidecar on demand when a reader
opens that panel for a session. The trust cost of that default is retention, and the bounds above
and the delete below are what answer it.

The off switch is `--no-history`. It mirrors `--no-git` at every one of that flag's sites, including
the branch that forwards flags to a respawned daemon, so a restart cannot re-enable a store the user
disabled. With the store off nothing is written and nothing is read back: the board opens with no
memory, exactly as it does today.

`--forget` deletes the store and exits. It is a one-shot command, in the family of `--stop` and
`--status` rather than the family of per-run switches, because what it does is not reversible by
running the next command without it. It removes the file whether or not the store is enabled, and it
adds no endpoint: nothing over the loopback port can delete history. It is refused while a dashboard
answers on the port it names or any dashboard state file in the folder may still have a live writer.
Every recorded writer must have matching machine, boot, network and process namespace evidence and
a definitely absent process; a locally absent PID cannot establish death in another environment.
Missing ownership evidence, legacy records and unreadable state block cleanup. The refusal changes
no stores, names the state file and says to run `--stop --port PORT` where that dashboard runs, or
press Ctrl+C in its foreground terminal. If it already stopped, verify that there before removing
only its state file and matching `.origin` file. With no state files, the selected-port check still
applies. Cleanup and dashboard state publication take the same OS lock in that folder,
`compass-lifecycle.lock`. Cleanup checks again under the lock and holds it through every store
change. Interaction discovery collects sessions only after successful state publication, so a
startup refused during cleanup cannot recreate history. A competing cleanup or dashboard startup
refuses clearly; retry after the holder finishes.
The lock file stays in place, but killing its holder releases the OS lock. Locking that is unavailable
or unsupported refuses cleanup and state publication. This exclusion requires both commands to use
a build with this lock; stop dashboards using older builds before cleanup.
A running server holds its own history in memory and could write deleted records back on
the next transition, so the recording lane also drops its copy when the file it read has gone.

A store that cannot be read is discarded rather than repaired. Corrupt bytes, an unreadable file, a
version the running build does not understand: in every case the store is dropped, the board starts
empty, and the header reports the reset, so a silent loss of history is never mistaken for a machine
that did nothing.

Nothing in the store ever leaves the machine. It adds no outbound request, no forwarder and no
endpoint; the network posture described in Scope is unchanged by it.

A violation of any boundary in this section is a security bug: a field in the store that the live
board does not publish, prompt-derived text in a field the allowlist above does not name, tool input
or a path or file content reaching it by any route,
a write that is not owner-only or not through a temp file and a rename, an unbounded store or one
evicted by anything but age first, a store still written while the feature is off, a respawned daemon
that re-enables it, a history file reachable over the port, or any part of the store leaving the
machine.

## Irreversible actions (hook-side destructive-shape matching)

Claude Code and Codex after-tool hooks report a fixed set of destructive command shapes.
A report says a hook observed that shape after a tool call. It does not prove the action succeeded.
The command stays in the hook process; session detail and Needs you show fixed labels only.
Coverage requires installed hooks. No matching reports received; missing hooks and unmatched
commands can look the same. Unsupported harnesses and disabled runs say so on the page.

### What Compass reads of a tool call today, exactly

The rule here is an allowlist rather than a prohibition, for the reason DEC-13 gave the history
store: a flat "never" the code already breaks is a contract narrower than the system, and a reader
who finds the counter-example stops believing the rest of the document. So the honest form is a list
of named reads. Of an observed session's tool calls, the runtime parses the input at exactly the
places below and nowhere else, and each reduces what it read to a bounded summary at parse time.
Long analysis also retains its admitted native records privately in memory while these same
canonical readers run, under the [long-analysis source and graph limits](#long-analysis); it
does not store that raw corpus or add a new interpretation of tool payloads. One further read
exists and is governed elsewhere: the ask lane's
own `ask_operator` tool parses the arguments of the call a session makes to Compass, which is a
tool Compass owns rather than one it observed, and The ask lane states its bounds:

- `claude_data.input_summary` reads two fields of two Claude tools. `ExitPlanMode` carries `plan`,
  and what is kept is its first usable line, which is the plan's own title in practice.
  `AskUserQuestion` carries `questions`, and what is kept is each item's `question`. Both go through
  `records.safe_text` and are bounded at `config.input_summary_cap_chars`, 160 characters. The pair
  of tool names is `claude_data.INPUT_TOOLS`, and a tool absent from it and from
  `claude_data.WRITE_TOOLS` below has its input read by nothing.
- `claude_data._written_files` reads one field of the four Claude write tools in
  `claude_data.WRITE_TOOLS` (`Write`, `Edit`, `MultiEdit` and `NotebookEdit`): the `file_path` or
  `notebook_path` the call names, kept only when it is an absolute path. Nothing else of the input
  is read, including what was written. The only other field read for the join is the
  `is_error` flag of the call's result, so a refused or failed edit is dropped. Each path becomes
  its folder, at most four per session, held in memory for the Work map's [session join](#plan-session-join) and never published,
  logged or sent.
- `transcripts._valid_codex_shell_body` reads Codex call `input` and `arguments` to validate
  pending shell work. Custom `exec` needs nonblank string JavaScript; direct function calls need
  JSON-object arguments with a nonblank string `cmd` or `command`, or an integer `session_id`
  excluding Boolean for `write_stdin`. It never executes input or infers commands from JavaScript.
- `transcripts.codex_plan` reads Codex's `update_plan` payload, in both shapes Codex writes: the
  `arguments` of a `function_call` and the `input` of a `custom_tool_call`. What is kept is the plan
  steps and their statuses, bounded at `transcripts.CODEX_PLAN_MAX_STEPS` steps, 64, with each
  step's text through `records.safe_text` and bounded at `transcripts.CODEX_PLAN_STEP_CAP_CHARS`,
  160 characters. Codex caps its own plan well below both, and the record is untrusted input, so the
  bound is against a malformed one rather than against ordinary use.

The operator-cockpit prototype also reads dispatch evidence:

- `collectors.codex._child_assignment` reads `spawn_agent` and `followup_task` arguments from
  the bounded transcript tail, matching a child task or target before summarizing its message.
  It also reads the child's dispatch artifact on every collection, through the checked reader in
  [Cockpit dispatch and terminal reads](#cockpit-dispatch-and-terminal-reads), for the entity,
  stage and workflow directory, and uses the artifact's title as the assignment when the
  transcript tail holds no readable message for that child.
- `project_context._tool_call_events` and `project_context._tool_support` read Pi `bash` and
  `subagent` arguments for dispatch events, assignment summaries, and counts. The first reads
  through `project_context._call_arguments`, which the Pi check reader shares, so the check
  results add no expression. That reader is two named reads. `project_context._pi_bash_check_runs`
  parses a `bash` command to find the runner, and keeps the runner and result under DEC-23's rules,
  publishing a title Compass writes ("2 validation checks failed"), never the command or its
  output. It reads the last 180 characters of the result text, redacted first, and the error flag,
  and nothing of that tail reaches a prompt. `project_context._pi_changes` reads the name of every
  Pi tool call and parses every `bash` command, check or not, against DEC-23's read-only list; what
  it keeps is only whether a change followed a check.
- `project_context.codex_dispatch_events` reads `spawn_agent` arguments to join a task name to
  a readable dispatch artifact. Its backward scan is capped at 32 MiB by default; project event
  output is capped at 100 rows and semantic lines at 112 characters.
- `project_context.claude_tool_reports` reads a Claude Code session's `Bash` calls and the path
  of its `Write`, `Edit`, `MultiEdit` and `NotebookEdit` calls (`file_path`, or `notebook_path`),
  for the checks it ran and the files it wrote, its subagents' calls included through the same
  expression. Of a file-write call it reads the path, and of its
  result the error flag alone. Since 2026-10-23 it also reads the `skill` name of a `Skill` call
  (never its arguments), and of a `Bash` call's result only the structured
  `toolUseResult.gitOperation.pr` (`number`, `url`, `action`), never the command or its output. Both
  go through closed shapes and publish nothing that does not match them. [Tool output in a Claude
  Code reading](#tool-output-in-a-claude-code-reading) states its bounds and where the result may go.
- `project_context.codex_tool_reports` reads a Codex session's rollout and each of its subagents'
  rollouts, codex-cli 0.149 and later: of each finished `CommandExecution` item its `command` (the
  script it ran), `exit_code`, `cwd` and the end of its `aggregated_output`, never its `stdout`,
  `stderr` or `formatted_output`, and of each `FileChange` the paths it names and each change's
  kind, never the patch's content or diff. Of a connector call it reads the tool's name and its
  `readOnlyHint`, never its arguments or result. Of an `exec_command` or `write_stdin` call's
  `output` it reads only the header Codex writes before the `Output:` line, once, for Codex's own
  line saying a command is still running; what the command printed after that line is never
  matched. Of a `spawn_agent` call's `output` it reads only whether the whole of it, trimmed, is
  one of the four error forms Codex writes for a spawn that failed ("collab spawn failed: ...",
  "Full-history forked agents inherit the parent agent type...", "agent path `...` already exists",
  "Provide either message or items, but not both"), by an anchored match over the output as it was
  recorded, with nothing parsed. Any other answer keeps the spawn counted. Nothing else of either
  output is kept. [Tool output in a Codex reading](#tool-output-in-a-codex-reading) states the
  bounds of the rest.

These are evidence reads, not command execution. In total, sixteen expressions in `compass_runtime`
reach an input payload. The counts and module names are checked by `test_documentation`.
DEC-23's named read for the checks a Claude Code session ran is the eighth, and
[its entry](#tool-output-in-a-claude-code-reading) states its bounds. The ninth is the same
ruling's read of a Codex session's commands, which is neither an `input` nor an `arguments` read
and is counted by its own fields, every output field a command item carries among them. The tenth
is that read's one look at a `write_stdin` call's `arguments`, parsed only to ask whether its
`chars` is empty; nothing of them is kept. The eleventh is its look at an `exec` script's `input`,
read only to ask whether a `write_stdin` call in it sends anything but an empty `chars`; nothing of
the script is kept. Every read of a call's `output` is counted the same way.
Two expressions in `compass_turns._launcher_ids` inspect a parent Claude `Bash` call's `input`:
one checks its shape, and one reads its command. They identify only the closed launcher action
whose paths match the isMeta skill companion's `<skill-dir>` tag. The cache keeps call IDs and
published directories, without retaining tool inputs or reading result text. It executes nothing.
The same inventory counts both that command read and `compass_turns.launcher_calls`, which
rechecks an already collected command against the same directory binding. Work accounting also
checks the effective command summary, so a hook-substituted command cannot inherit the original
launcher's exemption. Other commands and child calls remain work.

The inventory counts two reads of the Claude Code command already collected in
`session_source`. One checks whether a hook changed a pending command. The other,
`session_source._outline_input`, hashes the effective command separately from the rest of
the call so a growing outline can compare a later rewrite. The outline checkpoint keeps
the digest and line locations without keeping the command text.

The prototype has no additional switch that disables just these dispatch reads.

The inventory also counts unrelated keys with the same spelling so new reads cannot hide behind
them. Long coordinator, worker, reconciliation and diagnostic `input` fields are closed call
measurements, not tool payloads. `analyze_capacity.observe` checks model invocation on that same
closed progress check measurement. `reading_final_call` reads the saved revision's legacy `output`
line. `reading_ci_acquire` handles stdout/stderr streams of Compass's supervised CI commands;
the existing `ci_read` owner parses those responses. None is an additional native tool-input
or tool-output interpretation.

A shape match is a different kind of read from those. It happens in the hook, inside
the operator's own harness process, against a payload that process already has, and what it keeps is
a verdict rather than a summary. It changes nothing about what the server or the collectors read from
a transcript, and it adds no disk store, no path and no subprocess.

### The bounds a shape match has to hold to

The initial literal forms are fixed below. Only Claude Code and Codex `PostToolUse`,
tool `Bash`, `tool_input.command` are admitted by the measured captures. Claude's
nonzero call emitted `PostToolUseFailure`; Codex's emitted `PostToolUse`, so neither
a match nor its absence establishes success.

| Identifier / display label | Supported literal form | Exclusions |
| -- | -- | -- |
| `git_force_push` / force push | `git push` with `--force`, `-f`, or `--force-with-lease`, optionally followed by plain remote/ref arguments | Other options, combined short options, and `--force-with-lease=...` abstain. |
| `git_hard_reset` / hard reset | `git reset --hard` with at most one plain revision | Other flags and option ordering abstain. |
| `sql_drop_table` / DROP TABLE | `psql -c 'DROP TABLE name;'`, `mysql -e 'DROP TABLE name;'`, or `sqlite3 database 'DROP TABLE name;'`; optional `IF EXISTS`, case-insensitive SQL words, optional final semicolon | One unquoted SQL identifier only, optionally dotted; no client flags, multiple statements, comments or quoted identifiers. Double quotes may delimit the whole SQL argument too. |
| `recursive_delete` / recursive delete | `rm` followed by `-r`, `-R`, `-rf`, `-fr`, `-Rf`, or `-fR`, optionally `-f` and `--`, then plain paths | A path beginning `/tmp/`, `/private/tmp/`, or `/var/tmp/` is excluded. No report if every path is excluded. `..` path components abstain everywhere; prefixes say nothing about symlinks or filesystem resolution. |

Each whole command may have one `rtk`, `rtk proxy` or `rtk bypass` prefix. No other wrappers,
executable paths, environment assignments, shell composition, expansion, redirects,
escapes or multiline commands are accepted. Plain tokens contain only ASCII letters,
digits and `_./:@%+=,-`; quotes are reserved for the SQL argument. Commands over
4,096 characters or 64 whitespace-separated tokens abstain. The matcher performs no
shell evaluation, filesystem resolution, regex, worker I/O or subprocess call.

The hook posts an identifier for a shape from the named set, the tool name, and a timestamp,
which is the shape DEC-5 allowed, plus the three routing fields below. No command, argument,
output, copied substring, path, file content or free-text explanation enters this report.
Fixed labels can share characters with an input; nothing is copied from it.

Matching has a nominal 5 ms wait in a daemon thread, bounded input and no worker I/O. Late
results are discarded. This is best effort: startup, scheduling and transport take separate time,
so neither 5 ms nor the tests' 250 ms process containment is a universal real-time guarantee.
Forced sleep and pure-Python spin are tested through the actual hook process. A GIL-held regex
fails that containment and remains a rejected negative control, never a production matcher.
An executor was rejected because it joins its workers at interpreter exit.

Report after, never before. The matcher is reached only at `PostToolUse`, never a permission
or pre-tool gate. Antigravity's `PreToolUse` is why this distinction matters: an empty object there
is a deny rather than an abstention, so the hook is never registered there rather than claiming
its empty output is harmless. The reporting hook writes no stdout and exits zero on handled failures.

`--no-irreversible` disables matching, ingress and publication, and survives daemon respawn.
`--no-events` also disables the feature. Fresh hooks read the explicit `irreversible_enabled`
state-file bit before entering the matcher; an absent bit, missing file or old server means off.
Ordinary lifecycle hints remain available with only `--no-irreversible`. A hook already in flight
can race a restart and attempt a post. An off replacement refuses it; an enabled replacement may
accept it because the six-field report has no run identity. Ingress still requires the current
harness capability and the existing event rate budget.

### The envelope has to widen, and one dropped thing has to come back

Every new report carries exactly six fields: `v`, `event`, `session_id`, `timestamp`,
`pattern_id`, `tool_name`. Its event is `command_shape_reported`, its tool is the fixed `Bash`,
and its pattern must be in the table above. Ingress validates that vocabulary independently and
rejects any missing or extra field. The report cannot become a lifecycle patch or carry a cwd,
transcript path, source sequence or terminal identity. Ordinary lifecycle envelopes still drop
the tool name and retain their existing compatibility and routing-hint rules.

The tool-name exception was deliberate: a failing tool's name reaches the page through the loop
signal already. The prompt, the tool input and the tool output stay dropped.

Three places carry the envelope's width and they move together in one commit. This document's own
sentence spells it as a word, `config.py`'s stated reason for `event_body_cap_bytes` spells it as a
word too because the cap is justified by that width, and `events.ALLOWED_FIELDS` is the set itself.
`test_documentation.EventEnvelopeEnumerationTest` reads both prose copies against
`len(events.ALLOWED_FIELDS)`, so a field added without the words moving is a red test rather than a
document that has quietly drifted.

### Whether a shape identifier may enter the history store

A field the live board does not publish is not a field history may keep. Publication makes a
fixed label eligible for a future history decision; it does not authorize storage by itself.
This feature keeps no command reports in durable history. A separate in-memory ledger retains
the newest 1,000 reports globally, newest 20 per session, for at most 24 hours. Oldest reports
are evicted first. The ledger survives collection coalescing and session end, but not a restart.
It retains duplicates and orders by report time, then arrival order: these are reports, never
an exact action count. Needs you shows the newest 20 independently of its session-risk denominator.
The list count comes from the reports displayed. No notifications or dismissal controls are added.

A violation of any boundary in this section is a security bug: a command, an argument or a tool
output reaching a socket, an input read the allowlist above does not name, an operator-configurable
pattern, a hook that returns anything but its harness's no-opinion answer, an envelope field this
document has not named, or a shape identifier in the history store with no published field behind
it.

DEC-23 scopes the command and tool-output clauses above to the hook: they govern what a hook
reports and the socket it posts to. A Claude Code check line, and the output tail read to classify
it, are a separate read from the transcript. The check line reaches the page the way other
transcript text does, bounded and redacted, and neither reaches a model except under the destination
rule in [Tool output in a Claude Code reading](#tool-output-in-a-claude-code-reading).

## The ask lane (`ask_operator`)

Compass ships one MCP tool. A session that wants a human decision calls `ask_operator`, and the
question appears in the dashboard for the reader to answer. This is the only path by which anything
a reader does in Compass reaches a running session, and it exists because the session asked. One
other direction is written down and unbuilt: Hand-off requests (one verb into a session) below is
Compass starting the exchange rather than a reader, it carries one fixed verb and nothing a reader
typed, and no shipped feature uses it.

What it is, precisely. Compass ships a stdio MCP server beside the dashboard. It is not one of the
four forwarders and shares none of their transport. A harness spawns it, it speaks JSON-RPC on stdin
and stdout, and it holds the agent's tool call open while the question is outstanding. It registers
the question with the dashboard over loopback and polls for the answer. It reuses the runtime's
bounded loopback transport; the standalone forwarders mirror that transport's deadline socket.

The direction is the invariant for everything shipped. Compass reaches into no session today, and
the one written-down exception is the hand-off request below, which DEC-2 allowed as a single verb
into a session that consents and which nothing ships. It weakens no other sentence in this section.
A session can only ever be
waiting because it asked to be, and a session that never calls the tool is untouched by all of this.
Nothing is typed into a terminal, no harness store is written, and the tool cannot answer a native
permission prompt. That last point is not a limitation to be lifted later: answering a harness's own
gate is refused, and the four probes DEC-2 filed are research rather than a roadmap.

What the reader's click can and cannot say. The question's options are recorded when the question is
registered. An answer names the question and an option by index, and the MCP server returns its own
copy of that option to the agent. An answer cannot introduce text. The strongest thing a forged
answer can do is select the wrong one of the options the asking agent itself wrote, and it cannot put
new content into that agent's context.

What is bounded. The MCP stdin queue holds at most 64 frames and backpressures its reader when
full. At most eight tool-call workers run at once. A further call or a worker that cannot start
gets a JSON-RPC busy error; a duplicate in-flight request id is rejected without replacing the
original call's cancellation event. The 32,768-byte register body cap is checked before question
or option secret scanning and checked again before sending. Each loopback HTTP exchange has
one monotonic deadline across connect, send, headers and body, with bounded response bytes.

The question text and the option list are bounded when they arrive, and rendered as
text and never as markup: 2,000 characters for the question, 240 for an option, and at most eight
options. A cut is never silent. Cut text ends in `…` inside its cap. The MCP server sends the
question and options uncut, refusing with a sentence only past the register body cap, and the
dashboard is the one place they are cut: credentials are redacted on the whole text first, and a cut
that would split a redaction marker moves back to before it. When the question is shortened, the
card says how many characters the session sent, measured on what the dashboard received; a figure a
sender supplies is shown only when the dashboard made a cut itself and the figure is the larger. A
question posted straight to the dashboard with more than eight options shows the first eight and
says how many it did not show; the MCP server refuses more than eight instead. Options the cut would
make identical are refused, so no two buttons read the same. The MCP server cuts its own copy with
the same function, on the same text it sends, and withdraws a question whose registered card
differs from that copy, so the answer resolves to the shortened label the reader saw, by index. The
question shows whole only in a session's answer block; the Sessions row and the compact project
views show its first three lines. The number of questions outstanding at once is capped, and the honest
answer past the cap is a refusal the server turns into a decline rather than an error. A question
that is never answered expires and declines. The question is also delivered as a notification: on macOS by the server,
through the same truncation and AppleScript escaping the needs-input popup uses, and elsewhere by the page, which
passes the text to the browser's own notification API and applies neither (it is not building a
shell command, and the text is already bounded at the ingress); the notification is a pointer rather than a decision surface, and an option can
only ever be chosen back in the page.

Failure is always a decline, never a hang. If the dashboard is not running, if no reader answers, if
the deadline passes, or if the process is stopped while a question is outstanding, the tool returns a
decline and the agent proceeds as it judges best. A stopped dashboard releases every outstanding
question before it exits. A tool call that gives up for any of those reasons also withdraws its own
question on the way out, so a card nobody is waiting on leaves the board instead of staying clickable
until its deadline. A click on a question whose asker has gone is accepted and discarded either way,
which is why the withdrawal matters to the reader rather than to the agent.

The standing permission this needs, and what granting it means. At default settings every harness
gates the first call to this tool in the user's own terminal, before the call reaches Compass. The
feature is therefore useless until the user grants the tool once, which on Claude Code writes
`permissions.allow: ["mcp__plugin_compass_compass__ask_operator"]` into that project's
`.claude/settings.local.json`. Granting it means that project's sessions may pause themselves on a
Compass question without asking again. It is scoped to that directory, it is the user's to revoke by
deleting the line, and Compass never writes it.

Answering is a real decision. Every other click in the dashboard changes what you see. This one
changes what an agent does next, with your credentials, in your repository. The exposure that follows
is recorded under Known and accepted rather than solved here, because loopback is not a per-user
boundary.

## Hand-off requests (one verb into a session)

The ask lane runs one way. A session asks, a reader answers, and Compass starts nothing. DEC-2
ruled on 2026-09-02 that Compass may also start the exchange, in one shape and no other: when a
quota window is about to close on a session that is mid-task, Compass may send that session one
request for a hand-off summary, so the operator gets the state of the work written down instead of
writing it from memory before the cutoff. This is the boundary the hand-off request has
to respect, and it is written before the code exists for the same reason the quota, git-probe,
history and light-harness boundaries were.

This section grants nothing on its own. No shipped feature sends anything into a session, and the
ask lane's direction claim is amended for this section and for nothing else.

### One verb, and what makes it one

What may be sent is a request for a hand-off summary. Not a prompt the reader composed, not a line
off the board, not a retry of the operator's last instruction: one fixed request Compass authored,
in plain text, whose content does not vary with what the reader typed or with what the session
holds. That is what keeps this out of the general write path into terminals that DEC-2 refused as a
standing answer, and it is the same property the ask lane relies on in the other direction, where an
answer can only ever select one of the options the asking agent itself wrote. A reader cannot
introduce text through either.

The verb is also not a permission answer. DEC-2 confirmed the refusal of native-gate answering
rather than lifting it, so nothing here reaches a harness's own prompt, and the ask lane's sentence
on that stands unchanged.

### The session's own consent, and what is documented rather than measured

The receiving side decides whether to accept, and the mechanism is the harness's rather than
Compass's. What follows is read off Claude Code's own documentation and has not been measured on a
machine here, which is stated plainly because this repository's standing lesson is that desk
research got the field, the unit or the rendering wrong five times out of five. Four facts are
documented, not measured:

- that the inbound setting, `crossSessionInbound`, has values that refuse an inbound message or hold
  it for the session to accept;
- that a held message lapses after a `dialogExpiry` of five minutes;
- that a delivered message counts toward usage the way a prompt the operator types does;
- that the socket lives in a per-user directory under the system temporary directory, of the shape
  `/tmp/cc-socks-<uid>`.

The build that lands E7 measures all four first, records the capture under `docs/captures/` the way
every other harness vocabulary here was earned, and replaces this list with the measurement. Until
then no sentence in this section rests on any of them being exactly right. What the section does
assert is the rule Compass sets for itself: a session that refuses inbound messages is not reached,
and a request that lapses unread is a request that was not delivered.

Compass sends no authentication line, on any platform. The socket protocol documents one, and the
reason to leave it unused is not convenience. Verifying that a session is Compass's own child is
one permission class. Presenting a credential that would reach any session on the machine is
another, and sending the line asserts the second. So the verb reaches a session that already accepts
inbound messages, and it reaches nothing else.

### The token, and the path that contains it

The per-session token is never logged, never echoed, never served on the loopback port, and never
printed by `--diagnose`. Neither is any path that contains it. That second half is not a flourish:
the token is documented as part of the socket's filename rather than as a separate field, so a
redaction covering the value while printing a directory listing, an error message or the path itself
leaks the whole thing. Both the value and its containing path get the handling Usage quota reads
gives a vendor token. Published text records what redaction covers today, and a path-shaped secret
is the case it does not yet name, so E7's change adds it there in the same commit.

### The read this adds, and why `config.py` has to name it

Finding a session's socket means reading a path that is no harness store and lies under no root
`config.resolve_store_roots` returns. That function documents three Claude roots today,
`claude.projects`, `claude.tasks` and `claude.teams`, and no fourth. Scope makes a read outside the
documented store paths a security bug "however the path was derived", so this read is a security bug
until its location is documented there. Naming it belongs to E7's change rather than to this
section: the commit that opens the socket adds the directory to the documented roots, and a reviewer
who finds the open without the entry has found the bug this paragraph predicts.

### How this relates to Light harness usage, and to the outbound count

They are two pathways and not one, which is why invariant 1 names them apart. Light harness usage
starts a fresh harness process and hands it text Compass composed out of a session, so the
operator's own words leave the machine on a request Compass made. A hand-off request writes one
line to a socket on this machine, to a session the operator already started and is already paying
for. Compass makes no network request for it, and the fixed verb carries nothing derived from any
session.

What leaves the machine afterwards is what that session sends next, on its own connection and its
own credentials, exactly as everything else that session does leaves. So this pathway adds nothing
to invariant 1's count of outbound requests, and the invariant names it anyway: a reader counting
network exposures who found no mention of a verb that causes a vendor round trip would be right to
distrust the count.

It does spend the operator's capacity, and Light harness usage's rule about that holds here without
being restated. A feature that consumes capacity states what it consumed.

### Failure is a decline, never a hang

An absent socket, a stale token, a session that never answers, an inbound setting that refuses, a
message that lapses: each one ends as the board reporting that the hand-off was not delivered. None
of them holds a request open, blocks a shutdown, or leaves a session parked. This is the ask lane's
rule in the other direction and it is there for the same reason: neither end of this exchange may be
able to wedge the other.

Compass does not retry. A verb that resent itself when a session did not answer would spend the
operator's remaining window on delivery attempts at the exact moment the window is the thing running
out.

### The off switch

The feature ships `--no-handoff` with it: a flag that disables the pathway for a run regardless of
the stored setting, mirroring `--no-ask` and `--no-history` at every one of their sites, including
the branch that forwards flags to a respawned daemon, so a restart cannot re-enable what the
operator disabled. That flag does not exist yet, and this document does not claim it does. No
feature sends the verb, so there is nothing to switch off. A test holds those two statements
together: it asserts this section still says nothing is sent and that the parser still has no such
flag, so whoever adds the flag is failed here until they amend this section too.

### Violation, and what is accepted rather than solved

A violation of any boundary in this section is a security bug: text sent into a session that is not
the one fixed verb, a verb sent to a session that refuses inbound messages, an authentication line
presented, the token or its containing path reaching a log, a `--diagnose` line or a loopback
response, a retry, a socket read from a location the store roots do not document, or a request that
blocks rather than declines.

What is accepted rather than solved: as far as the harness's own documentation goes, the socket
directory is per-user, so other accounts are held out only as well as that documented shape holds,
and E7's capture is what settles it rather than this paragraph. What is certain either way is that
the directory does nothing about other processes of the same account. Anything running as the
operator can send the same verb to the same session without going through Compass at all. That stays inside the
trust boundary for the reason Known and accepted gives for the rest of this document, since such a
process can read the operator's secret material directly, and it is the same limit the ask lane
already accepts on loopback.

## Operator-cockpit prototype

The `proto/operator-cockpit` branch adds project context and an optional read-only terminal.
`GET /api/project-context` reads bounded transcript and workflow evidence, stores semantic history
under the configured state directory, and can invoke the installed Codex CLI for a derived goal.
`GET /api/session-record` uses the same loopback and bounded project/session guards, returns the same redacted message titles as project-context, and exposes no fields or content classes the page could not already read. Each message also carries its fixed number, read from an in-memory index of every message's time and fact id in the transcript (at most 16 transcripts, never written to disk, nothing a person wrote); the index adds no field the page could not derive from the record it already reads, and a read that cannot finish inside its allowance publishes no numbers.
This is separate from quota fetching and from the session-history switch. The prototype retains
its own semantic-history store. `--forget` deletes the session-history, session-end and summary
stores, removes annotation discard records and copied-correction digests, and withdraws model
permission; it does not reach this semantic-history store. It also clears progress check history
on matched annotations.

That store carries session text in both directions, and this document did not say so until the
annotation work re-counted which files hold what a person typed. A fact's `summary` is bounded at
240 characters and holds the operator's own directive where the fact is a steer or an observer goal;
a result fact's `detail` holds up to 4096 characters of the assistant's final answer. So the file is
a carrier of typed words as well as generated ones, in the same content class as the observer
sidecar's goal line, and the redaction paragraph below is what stands between it and a credential.

Semantic history redacts recognized credential shapes before publication and persistence.
Loading an older store also redacts nested values and, if any changed, immediately replaces
the file atomically with an owner-only copy under the history lock. A read may be the only
activity after an upgrade, so waiting for a later history update would retain known secrets
unnecessarily. If replacement fails, the read still publishes redacted values, logs a warning
without their contents, and retries the repair on the next load. Original bytes can remain
until the filesystem permits replacement; this does not erase filesystem snapshots or backups.

The store is read to its own cap of 1 MiB, not the 64 KiB cap the other state files share, and a
larger file reads as empty. Every write keeps the file under that cap by dropping the oldest events
first, across all projects, and then whole buckets by least-recent activity, so only a file another
writer produced can be refused.

Each project bucket also holds a `lineage`, 128 random bits minted when the bucket is first written,
and a `generation` that every later write of the bucket raises. A prune (by age, by count or by the
size cap) or the joining of a display label keeps the lineage; a deleted, emptied, unreadable or
oversized file, an eviction past the project cap, or a bucket an older build rewrote without these
fields starts a new one. The
redaction rewrite above keeps both unchanged and never mints a lineage. Neither field holds text.
The focused project context publishes the bucket's current `{key, lineage, generation}` as
`semantic.history.mark`, which a stored check's record is compared against. A restored older copy
of history catches up within a few polls; the owner accepted this as a gap on 2026-11-24, since
restoring Compass's history from a backup is rare and deliberate. The first poll after such a
restore withholds stored levels, and each later poll raises the restored generation until it
reaches the one a check recorded.

The terminal is off unless both `--interaction-origin-session` and
`--interaction-origin-registration-file` are supplied. When enabled, ten POST operations under
`/api/interaction/` join the ordinary routes: `register`, `renew`, `probe-unregistered`,
`probe-spoofed`, `control`, `input`, `expire`, `disconnect`, `reconnect`, and `reset`.
Registration requires the session-side registration token; renewal requires the lease token.
The probe and lifecycle controls carry no additional capability. `control` and `input` always
refuse. Normal serving returns 404 for this prefix.

Every route under `/api/interaction/`, the GET reads, the POST operations and the WebSocket, is
loopback-only: it answers only a loopback peer with a loopback Host, carrying no proxy forwarding
header, and refuses a fetch labelled `same-site` or `cross-site`. The reads and the WebSocket also
refuse a document or frame navigation. Under `--host 0.0.0.0` or `--allow-host`, a remote reader
cannot see the terminal at all. At most eight terminal sockets are open at once and the next is
refused with 503; a viewer that stops reading is dropped once a send to it has waited 10 seconds.

`interaction_prototype.py` joins `focus.py` as a module allowed to invoke tmux, found the same way,
and never as a bare `tmux`. It validates the
registered pane identity before capturing output and attaches a read-only control-mode client. A
registered origin must name a pane as `%N` and a session as `$N`, and its socket must be a full path
that does not start with `-`, is a UNIX socket rather than a symlink to one, and is owned by the
user running Compass.
The WebSocket at `/api/interaction/stream` carries output only; receiving a client frame ends the
connection. Its upgrade response carries the same framing header as ordinary responses. Terminal
output is a separate exposure from the redacted session summaries: a person or local process that
can read the registered terminal can see its captured text.

## The Compass plugin for Paseo

The [Compass plugin for Paseo](docs/how-to/27-paseo-plugin.md) is a loopback client of the board.
Its server part runs inside Paseo's daemon as trusted code with no sandbox, so Paseo, not Compass,
decides what it may touch on the machine. Compass neither installs it nor starts it. This section
says what the plugin reads and what it asks the board to do. [Known and accepted](#known-and-accepted)
records which Paseo apps can reach it, and the connection it keeps for writes.

The plugin finds the board without opening a Compass file. It lists the Compass home named by the
daemon's `PASEO_COMPASS_HOME`, then `COMPASS_HOME`, then `~/.compass`, and reads only the names and
modification times of the `compass-<port>.json` files there. Those files hold event tokens, and the
plugin never opens them. A paired app cannot change the folder, because only the daemon's
environment sets it.

From Paseo the plugin reads:

- For the panel, the focused agent's workspace, provider, status, archived state and provider
  session id, and when that agent finishes a turn, so the panel reads the board again. The app
  part shows the agent's title, which it reads in the Paseo app.
- For the workspace badges, every agent on the daemon, page by page, using the same fields. That
  list includes agents whose panel nobody opened.
- After Put in composer, the focused agent's timeline from the moment of the insert, every two
  seconds while the panel is visible, until a later message from you appears. It looks only for
  that message, so the panel can say "Sent". It keeps that position in memory on the device for up
  to 100 checks and sends nothing from the timeline to the board.

Every request goes to the literal address `127.0.0.1`, with no proxy and no cookies, and the plugin
refuses a redirect. It asks `GET /api/health` to choose the newest board that answers and to check
its release. It then reads `GET /api/paseo/session` for the open panel and `GET /api/paseo/checks`
for the workspace badges, both described in [Scope](#scope). Neither read calls a model, starts the
Live monitor or collects a transcript for the badges.

Each write follows a reader's press in the panel. Check progress sends `POST /api/reading`, Cancel
sends `POST /api/reading/cancel`, saving a goal sends `POST /api/annotate`, Steer back sends
`POST /api/correction`, and Copy or Put in composer first registers the correction with
`POST /api/correction/copied`. Before each write the plugin checks that the same board, by port,
start time, process id and release, still answers on its open connection, and it sends the write
once on that connection. If the connection closed, it refuses the write.
Check progress also requires the `consent_token` from the displayed session's
`reading_route`. The health check alone cannot tell whether send settings changed.
An older plugin that omits the field receives 400 and starts no check.

A panel that supports [Keep goal](docs/design-paseo-plugin.md#keep-goal) can also send
`POST /api/annotate` to confirm a saved goal after you review every later message in
question. The board checks the displayed set and saved revision again. The request
carries a digest and the last message time. Only the settlement goes into the annotation
store. Keeping a goal starts no check and sends nothing to a model.

The plugin sends nothing off the machine itself. A Check progress press asks the board for the same
progress check as the board's own button. The board sends session content through the Claude Code
or Codex CLI it starts, to the model provider of that session's check route
([Observer model calls](#observer-model-calls)). The press counts as yours: it carries `press: true`
and no `typed_action`, it is charged to the same
[rolling allowance](#reader-requested-permission-and-rolling-budget), and Pause all AI use and
`--no-observer-model` refuse it as they refuse a press on the board. The panel shows the route's
own disclosure under What is sent, and the first press shows the same notice as the board.

The plugin never sends a message to an agent. Put in composer adds the correction to the agent's
draft on the device you pressed it on, and only you can send it
([What can reach into a session](#what-can-reach-into-a-session)).

## Published text (credential redaction)

A harness transcript records what the operator typed, verbatim, so if a key was ever pasted into a
prompt the store holds it. The dashboard reads those stores and publishes prompt text. Named as
fields rather than glossed, because a prose alias is a name no test can check, the carriers that reach the page raw are these ten: `title`, `last_prompt`, `state_detail`,
`project_key`, `project_name`, `worktree`, `tasks[].subject`, `tasks[].activeForm`, `subagents[].name` and
`subagents[].parent`. Those are the two tables in
`aggregate`, and the instruction line's own `text` passes the same sweep beside them. It is a list
of carriers rather than a list of every published string that could hold what the operator typed:
more prompt text reaches the page through `records.safe_text` on the way, including the observer's
derived goal, the ask question and its options, a Codex `title`, which is a prompt because Codex
writes no generated title, the focused project context's `prompt_choices[].text`, up to five of
the reader's prompts at 1,000 characters each (240 before 2026-10-27), and since 2026-10-03 the first sentence of each of the
agent's messages, as the `summary` of an `agent_message` fact on `/api/project-context`, at most
112 characters. Some of what those carriers hold came from a tool call's input rather
than from a prompt directly: a Claude plan's first line, an `AskUserQuestion` question, and a Codex
plan's steps, each under the bounds Irreversible actions states. A sweep of the local Claude store
on the machine this was built on found seven Anthropic credential-shaped strings in ordinary prompt
history. Loopback is no help against it: the dashboard is what someone opens to show a colleague
what their agents are doing, so the exposure is the screen and the screenshot.

Credential-shaped runs are replaced before publication, in place, by a visible marker that keeps the
prefix naming the kind: `sk-ant-…REDACTED`, `AKIA…REDACTED`, `ghp_…REDACTED`. The words around it
survive, because those are the instruction and the reason the line is on the card. The marker is
visible deliberately. Someone who sees it learns their prompt history holds a live key, which is the
only route by which it gets rotated.

Each prefix shape keeps its body length and alphabet. Complete AWS access key IDs and Google
API keys are masked even when a letter, digit, underscore or hyphen follows them, including a
`_prod` suffix. The suffix remains readable. Other trailing-character requirements still apply.
When a capped match consumes the start of an adjacent credential, independent scans retain
prefixed credentials, URL passwords and cued values crossing that cap. Overlapping accepted
spans are merged so both bodies stay hidden. An admitted cued assignment stays masked even
when its name contains a complete key shape. Contextual recognizers read the original text,
and bounded derived views also check contexts made visible by earlier masking. Additional
masked bodies map back to the original spans before the results are merged and published.
A key inside an assignment name or a quoted setup value, including one with line breaks,
therefore cannot disable a later command's password flag.
Unbounded shapes, including PEM closing lines,
use non-overlapping scans of each shape rather than repeatedly parsing already covered tails.
Existing matches stay masked, including lowercase generic `sk-` bodies after whitespace,
assignment, quotes or brackets. AWS, fine-grained GitHub, `lin_api_`, `ya29.` and Anthropic
matches at least 90 characters long keep their existing acceptance regardless of the lead.

Additional matches glued after a letter, digit or underscore use evidence specific to the
family. Langfuse, legacy GitHub, GitLab, npm, PostHog, Google and JWT shapes qualify on
their complete prefix and body shape without a case requirement. Newly admitted Anthropic,
Stripe, Slack and generic `sk-` matches require an ASCII uppercase letter or digit after
the prefix the marker retains. Anthropic's `api03-`, `oat01-` and `ort01-` count toward
that evidence. A complete OpenRouter `sk-or-v1-` plus 64 lowercase hexadecimal characters
qualifies too. Complete Google API keys also qualify after a hyphen. Other families keep
their existing hyphen boundary behavior.

Only newly admitted glued generic `sk-` matches have an identifier safeguard: lowercase
segments separated by hyphens or underscores stay readable even with version digits or a
trailing delimiter at the match's length cap. This preserves identifiers such as
`dask-v2-scheduler-configuration-defaults-file`. It does not exempt separated bodies or
the complete OpenRouter form. Glued lowercase-only generic `sk-` and `sk-proj-` bodies,
and ambiguous lowercase bodies in the other collision-prone families, can therefore be
missed even when they are issued credentials. An identifier indistinguishable from an
admitted credential shape is masked. These rules classify text; they cannot establish
whether a matching value was issued by a provider.

Langfuse secret and public keys (`sk-lf-` and `pk-lf-` followed by a 36-character UUID body
of hexadecimal digits in either case and hyphens) are masked too, including in environment
assignments. Their kind stays visible as `sk-lf-…REDACTED` or
`pk-lf-…REDACTED`.

The list of shapes is measured against the local corpus and lives in one place,
`records.redact_secrets`. It is applied at three. Inside `records.safe_text`, which nearly every
published string already passes through, including the ask question and its options, Codex's title
and the observer's goal. At the slice, through `records.redact_clip`, for the strings the other nine
collectors build out of their own store by hand: `title` and `last_prompt`. And over the assembled rows
in `aggregate`, a backstop under both that also reaches `state_detail`, the instruction line, task
subjects and a subagent name. An ask answer needs no cover, being an index into options the asking
agent wrote rather than text.

Since 2026-10-27 the list also holds the shapes a command's output prints with no vendor prefix: a
gcloud `ya29.` token, an AWS `"SecretString"` value (escaped JSON inside it included), a netrc
password after `login` or `machine`, and the signature parameter of a pre-signed URL. The cue list
gains `passphrase`. Each keeps its name and loses its value. Each is cued, and each has a limit where
prose can open like it, so some false positives and misses stay: `sig=` outside a query string,
"login page password reset", "machine learning password manager" and `sig=overview` are left alone
because the shape needs the `login` word, a value with a digit or a capital, or a signature-like
value; a loginless `default password Reset` is masked, and an all-lowercase signature with no digit,
`+`, `/` or `%` is not.
A `"SecretString"` value is masked to its closing quote however long it is, and one with no closing
quote is masked to the end of its line.

Since 2026-10-03 one shape is cued rather than shaped, beside the AWS secret. The cue is
an `Authorization` or `Proxy-Authorization` value after any scheme, a `--password`, `--token`,
`--secret` or `--api-key` flag, or a name ending
in `password`, `passwd`, `pwd`, `token`, `secret`, `api_key` or `apikey` in any case (`DB_PASSWORD`,
`PGPASSWORD`, `GITHUB_API_TOKEN`, `db_password`) or a name ending in `_key` in any case
(`STRIPE_KEY`, `Stripe_Key`, `stripe_key`), before `=` or `:` with any spacing and an optional
closing quote (`"password":`). A non-uppercase name is an ordinary identifier when its component
immediately before `_key` is `sort`, `primary`, `foreign`, `cache` or `partition`, compared without
case: `sort_key`, `table_primary_key` and `Cache_Key` do not cue credential masking. A name ending
in `api_key` or `apikey` still cues masking. Names without the `_key` separator, such as `hotkey`
and `monkey`, do not acquire a cue. Existing uppercase cues, including fragments found in the
original text, retain their protection. Names split by invisible characters or inline formatting
such as `<wbr>` are also judged in the view with that formatting removed. When sanitizing controls
in an ordinary structural name, `safe_text` joins its role component and `_key` suffix so a second
pass cannot mistake the remaining fragment for a credential name. `mask_prose` keeps the original
controls inside name fragments while recognizing credentials, including when formatting splits
`_key` or precedes the separator. Controls inside tags and comments are sanitized independently,
so credentials there keep their protection. Sanitizing name controls does not create a new
credential cue. The value rules below still apply.

All four public text redactors share this credential admission rule. `mask_prose` also masks every
`NAME=value` assignment independently of credential admission, including ordinary identifiers,
code references and short values. That broader prose protection remains in place.
Authorization schemes include Basic, Digest, Token, AWS4-HMAC-SHA256, Negotiate and Bearer;
an unknown scheme word followed by a credential-shaped value is covered too. Header names are
case-insensitive. Header lines, quoted JSON and YAML values, curl `-H` and `--header` values,
and assignments use the same rule. Header values can follow shell-escaped spaces after the colon
and scheme, including repeated escapes. The word-level mask in model-bound prose can also cover
an escape after the colon or closing punctuation attached to a value. Joined curl header flags
and escaped spaces between Digest or AWS parameters are covered. Header-setting call arguments
and tuples cover every scheme, including complete parameter lists.
A credential-shaped token directly after the header name is masked without a scheme too.
Percent-encoded headers such as `Authorization%3A%20Basic%20...` are covered, including
percent-encoded base64 padding, `+` and `/` characters.
An explicit Basic header also masks short values, including four-character base64 credentials,
when the value ends the line, quote or header. Ordinary words followed by more prose stay readable.
Basic, Token, Negotiate and NTLM also cue a standalone
credential, including in f-strings, escaped JSON, header-setting calls and wrapped headers.
These standalone values need at least 12 characters from the base64 or token alphabet and
a digit, `+`, `/` or `=`, or at least eight base64 characters with both uppercase and lowercase
letters. The mixed-case rule applies at the end of a value. Token, Negotiate and NTLM
require a capital after the first character. Basic also counts an initial capital on its
own when the value decodes to bytes containing the colon between a username and password.
"Basic Authentication" and "Basic JavaScript tutorial" stay readable. The scan recognizes
case variants of the scheme, including a long s in `Basic`. The standalone example
`Token PowerShell` stays readable when written literally at the end of a line.
In prose, a header's value can continue on the next line when it meets that
shape; a following ordinary word stays readable. The scheme stays visible and the value becomes the marker, including a complete
comma-separated Digest or AWS parameter list. Quotes enclose a whole value; an unquoted token
ends at whitespace or punctuation. A header name or scheme with no value is left alone, as are
"use basic auth", "Bearer tokens expire" and `grep -n 'Authorization:' server.log`.
Instructions such as "authorization: required for all routes" and "set the Authorization:
Basic header and retry", and placeholders such as `<base64>`, `{token}` and `...`, stay readable.
The Bearer examples `<token>` and `%3Ctoken%3E` stay visible in authorization headers when the
source contains the placeholder literally. The percent-escape hex digits can use either case.
Direct `-u` and `--user` credentials on lowercase `curl` mask the entire login in published and
model-bound text. `--proxy-user`, clustered short flags such as `-sSu`, and mixed-case curl
commands also mask passwords. The mask covers joined options, quoted values, an empty username
and backslash-continued commands. For `-u` and `--user`, a username alone and the literal examples
`admin:`, `user:password` and `USER:PASS` stay readable. Other empty-password logins are masked
in full. The word-level mask in model-bound prose can consume a quote or semicolon attached to
a credential.
`git push -u` and `docker run -u 1000:1000` stay readable.
Other cues mask the value up to whitespace or punctuation, and a quoted value whole, spaces and
all. The cue stays and the value becomes the marker. Cued masking was added when the agent's own messages
began reaching a reading model, because an agent repeats what it read. Left alone, because each
names a value rather than holding one or is ordinary prose: `None`, `null`, `true`, a `$VAR` or
`${VAR}`, `self.…`, `os.environ…`, a call such as `next_token()`, `PWD=/a/path`, `sort_key=name`;
after a bare `Bearer`, anything shorter than 16 characters or with no digit or symbol ("bearer
auth"); and after `secret`, `token` or a `:`, a value with neither a digit, a symbol nor 16
characters (`secret=staging`, "the token: next"). It is the withholding direction and was not
measured against the corpus the shapes were, so a harmless value that looks like a credential is
masked too. A title a cue newly masks hashes to a new fact id once (`project_context` records the
precedent).

The order matters as much as the coverage. Redaction runs before the bound, never after, because a
key cut at a 140-character cap is still a hundred usable characters of key and a shape whose tail has
fallen off no longer matches. A slice that ran first is what published a URL credential cut short of
its `@`. A strict text cap that would split a redaction marker or its retained prefix steps back
before that prefix, including the dot in `ya29.`.

Since 2026-10-05 the shared filter also checks a second view with transparent HTML inline formatting
removed, before the credential hint check. A match masks the corresponding original span; ordinary
spaces, newlines and harmless formatting remain, and the raw scan still masks credentials in tag
attributes. The supported elements are `a`, `abbr`, `b`, `code`, `del`, `em`, `i`, `ins`, `kbd`, `mark`,
`s`, `samp`, `small`, `span`, `strong`, `sub`, `sup`, `time`, `u`, `var` and `wbr`, including closing and
self-closing tags and quoted attributes. Slash-command arguments are masked before their tags turn
into spaces. This extra view is limited to 16,384 characters: longer text containing one of those
element starts is withheld as a redaction marker, including an unfinished attribute. Plain text
does not acquire that bound. Arbitrary envelope tags, encoded markup and unseen text beyond an
existing source extraction bound are outside this correction's claim.

Since 2026-11-14 the second view also leaves out what renders as nothing: closed HTML comments
of any length, including `<!-->` and `<!--->`, comments closed by `-->` or `--!>`, and bogus
comments such as `<!x>`, `<?x>`, `</ x>` and `<!>`; every Unicode format character (category Cf,
which holds the zero-width joiner and non-joiner, the word joiner, the byte-order mark, the soft
hyphen, the bidi controls and the tag characters); the variation selectors, the combining grapheme
joiner, the Mongolian selectors and Khmer inherent vowels, and the remaining unassigned default-ignorable ranges
U+2065, U+FFF0 to U+FFF8, U+E0000, U+E0002 to U+E001F, U+E0080 to U+E00FF and U+E01F0 to
U+E0FFF; and every C0 and C1 control except tab and the line breaks LF, VT, FF and CR. The comment
forms and additional default ignorables were added on 2026-11-17. NEL (U+0085) and U+001C to
U+001E are read through like the other controls, even though Python splits lines on them.
Before that, one of these inside a key's prefix, its cue word or its body published the whole key.
Comments and tags are read in document order, so a comment opener inside an attribute is not a
comment. Neither comments nor these characters acquire the 16,384-character bound, so a long
transcript with an emoji in it is read rather than withheld. Only a matched credential changes,
so the joiners Persian, Indic scripts and emoji sequences are spelled with stay where they are in
every other word. The same view reads curl credential flags through a hidden character inside
the command or flag. On a published row the C1 controls and the Arabic letter mark become spaces,
as the other controls and bidi marks already did, and they are masked before they become spaces,
so the second view can still read through them. Normalized spaces also receive contextual
recognition, including through any retained joiners or markup, without a second full redaction
pass over the controls. The Unicode line and paragraph separators become spaces too, but as line
breaks: they become spaces first and keep the line-break residual below. Characters that look
like a space or a letter but are not one (a no-break space, a Hangul filler) are not removed, and
neither is anything visible a session inserts into a key.

Amended 2026-10-06: native command field boundaries are captured before the observer's
early scrub. Each field is masked before extraction; missing closing tags remain source
cuts, and malformed overlaps use the whole-record scrub. Observer packets, first prompts
and copied-correction matching then use the existing safe renderer and bounds. This
changes no credential pattern or content class. Separating those fields also removes an
accidental mask: a closing tag formerly made a short word after a colon look like a
credential. At the end of native arguments, a short word with no digit or symbol
can now survive after a colon (`password: correcthorse`) or a strict token/secret
assignment (`CLIENT_SECRET=staging`, `API_TOKEN=next`); a bare `bearer` value
shorter than 16 characters can survive too, as can a value shorter than three
characters after another cued assignment (`password=ab`, `API_KEY=xy`). Any may
be a real secret. These are
the cued rule's documented exceptions, not evidence that the values are harmless;
this filter does not identify every secret. Restoring a person's words from a source window masks
before it renders: rendering first was tried and rejected, because it folded a line break inside a
recognized AWS credential and let that credential survive. Corrected titles may receive new fact
identities under the existing redaction identity rule; no history migration or spend reset is
performed.

The card, the browser notification body and the native popup are pixels, and a screenshot is what
each of them risks. Two of the things carrying this text are files. The first is the observer
sidecar under `~/.compass/observer/`, one JSON file per session holding the derived goal, which is
the operator's own words. Since goal provenance landed it holds two such lines rather than one: the published
`goal` and the pre-model `deterministic_goal` the model arm would otherwise have overwritten. They
are the same class of text and carry the same risk, so the count changes and nothing else does.
Both are redacted on the way in like everything else, and the file is
written owner-only through a temp file and a rename, so a reader mid-write sees the old file or the
new one and neither is ever briefly world-readable. The mode is advisory and Windows ignores it, the
same caveat the state file and the dismissal store carry.

The second is the prototype's semantic-history store, `~/.compass/semantic-work-history.json`. It
holds the operator's own directive as well as the assistant's answer, it is redacted on the way in
and again on every read, and it is written owner-only through a temp file and a rename like the
sidecar above. The Operator-cockpit prototype section has its fields and its deletion behaviour,
including that `--forget` does not reach it.

This reduces the exposure and does not close it, and both directions of error are real. A shape list
covers the formats it was measured against, so a credential in a format nobody has seen goes through
unmarked. A tab or line break struck through the middle of a key defeats the match on the whole
key, and what follows is worse than nothing being published: the substitution that scrubs it turns
it into a space, so the head in front of it still matches and redacts while the tail behind it
publishes beside the marker, 75 characters of key on a probe. An invisible control no longer does
this (see the second view above); a tab or line break still does, because the shapes are tuned to
read the space it becomes. A run longer than any key its format
issues is cut at the cap, and the characters past the cap publish. And the AWS secret access key is
matched only when one of three spellings of its key name sits in front of the value, because a bare
40-character base64 run cannot be told apart from a hash or a diff.

In the other direction a genuine instruction line can be altered: 20 of 22,120 real prompts in the
local corpus, 18 on Claude and 2 on Codex. That rate was re-measured when the filter was widened to
cover a key with a character in front of it, a URL credential clipped short of its `@`, capped
bodies, `lin_api_` API keys and the cued AWS secret, and it did not move on any of them.
That measurement predates contextual admission of glued prefix shapes;
the rate after that change has not been measured against the corpus. Nothing here
changes the rule outside the software, which is not to paste a credential into a prompt, and to rotate one
that was.

## Known and accepted

The [Compass plugin for Paseo](#the-compass-plugin-for-paseo) accepts Paseo's pairing as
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
[Check progress, Cancel and copied corrections](#check-progress-cancel-and-copied-corrections). `POST /api/usage/claude`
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
governed by [Tool output in a Claude Code reading](#tool-output-in-a-claude-code-reading).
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
read-only `git` commands of [the committed-file read](#the-committed-file-read-project-check-scripts)
for a Claude Code session's project. It still writes nothing and transmits nothing.

`--diagnose` output is sensitive. It prints the home directory, the interpreter path, the *values* of
the store relocation variables, every candidate store path, and per-path read errors. A recorded
store error may include a store or prompt excerpt, even when SQLite raised it. The shared formatter
keeps the exception type plus at most 1,024 Unicode characters of its message, including
`... [truncated]` when clipped; clipping does not redact sensitive content. Nothing is transmitted,
but redact it before pasting it into a public issue.

## Dependency checks

The repository's `sast.yml` runs non-mutating dependency audits weekly and on pull requests that
change lockfiles or requirements, as well as changes to the checks themselves. npm advisories at
high severity or above fail the check for the project and bootstrap lockfiles. The Python check
queries OSV for every exact version in `requirements-*.txt`, including conditional dependencies
for other platforms, and fails on any returned advisory. It installs no audit tool or dependency.
Only public package names and versions are sent to OSV. npm audit uses the configured public npm
registry. An unavailable or incomplete advisory response fails the check instead of reporting a
clean scan. Neither check rewrites pins or resolves a fix. These jobs hold read-only repository
tokens, no secrets and no persisted checkout credentials. They run in CI, not in an installed
Compass dashboard.

Dependabot proposes npm updates for the root and pnpm bootstrap, pip updates and GitHub Actions
updates weekly. Its fourteen-day cooldown matches the hashed requirements generator's two-week
`--exclude-newer` cutoff for version updates. [Dependabot does not apply cooldown to security
updates](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference#cooldown). A separate step checks newly proposed bot pins, including security updates, against public
registry dates and action commit dates, and fails on a pin younger than fourteen days or an
unreadable date. For PyPI it checks every file's upload time, so a new wheel on an old version
cannot inherit that version's age. It does not establish when an action tag was published or
validate the contents of a dependency. Hash generation and review remain necessary. The audit
workflow reports separate check results; this repository's required `quality-gate` does not
aggregate them.

## Release workflow (the deploy key)

A release is pushed by a deploy key that bypasses the branch and tag rulesets, so the workflow
keeps that key away from dependency code. The release target is fixed once, before anything is
built. The frontend is then installed, rebuilt and tested in jobs that have a read-only token, a
checkout without persisted credentials and no secrets; the repository validation suite runs in a
second job with the same limits, because it starts `node` whenever `node` is on the path. The one
job that holds the key and the write token installs and runs no Node, pnpm, npm or frontend
dependency, refuses to continue unless its checkout is the exact commit both verifiers saw, and
proves the archive of the release commit before it pushes, moves the tag or advances `stable`.
The Python in that job installs from wheels only, into an environment it calls by path, and runs
no build script.

What it still runs beside the key: first-party Python from the verified tree (the release
scripts, the archived launcher and the validator), as the same operating-system user, with an empty
path and a throwaway home. That keeps Node out of reach and is not credential isolation. A change
that reaches `main` through the normal review and checks is the accepted trust boundary; the
workflow does not defend against a reviewed commit that is hostile. The release publishes the tree
that was verified, never a newer `main`, and a `stable` that has already moved forward is not moved
back. A re-run resumes only onto a release commit with one parent, committed by the release bot and
changing nothing but the manifests' version values, because a pull request can carry the release
title and version too; both verification jobs run on it again, and an older release published
after a newer one is not marked latest. Whether the ruleset bypass, the key handling of `actions/checkout` and the runner image behave
as described can only be shown by a real run.

The standalone `compass` binaries are built the same way: by four jobs with a read-only token, no
secrets and a checkout without persisted credentials, under an exactly pinned PyInstaller toolchain
installed from wheels only. The builders download Astral's python-build-standalone CPython 3.12.16
from release `20261201` over HTTPS. The release and pull request workflows each pin a SHA-256
digest per target and verify the download before extracting it. The built executable checks the
OpenSSL version it actually loads before packaging, and the archive smoke test repeats the check.
A third-party build dependency runs there, so what those jobs produce is
treated as data. It never reaches the job that holds the key. A separate job that holds only the
repository write token downloads the archives, checksums them and uploads them to the release,
and never unpacks or runs one. That job cannot push to `main` or move a tag.

Before publication, a separate job with read-only repository access uses GitHub Actions OIDC
and a short-lived Sigstore certificate to sign the SHA-256 digests of the four archives and
`checksums.txt`. Only that job can request the OIDC token and write GitHub Artifact Attestations.
It uses an ephemeral signing key. The uploader requires its own `checksums.txt` to match the
attested digest before it uploads any of the five files. The Homebrew job fetches the published
manifest over HTTPS and requires the digest reported by the uploader before it writes the formula.

To verify a downloaded archive, run `gh attestation verify <archive> --repo spacedock-dev/compass`,
with the archive's filename in place of `<archive>`. To verify the manifest, run
`gh attestation verify checksums.txt --repo spacedock-dev/compass`.
Check that the result names `.github/workflows/release.yml` as the signer workflow, or require that
workflow with `--signer-workflow spacedock-dev/compass/.github/workflows/release.yml`.
The default provenance predicate names the commit of the event that triggered the run. To find
the commit used to build the archives, open the matching run attempt and look for `target=` in
the **Resolve the release target** job log. The CLI build jobs check out that commit.

The SHA-256 manifest on its own detects download corruption. The attestation ties the same bytes
to a specific GitHub Actions run in this repository. A compromised workflow or build dependency
could still produce signed harmful bytes. The attestation is separate from operating-system code
signing, and the macOS binaries still carry no developer identity or notarization. The Sigstore
signing path used by GitHub Artifact Attestations uses classical ECDSA. ML-DSA is not available on
that signing path. [GitHub's verification guide](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations)

The resolve job uses its read-only token to check previously published assets. It streams the
checksum file over HTTPS after checking the API URL and asset ID against the release metadata.
The four expected SHA-256 lines cap the advertised size and the streamed body of the HTTP 200
response. The bearer header reaches curl through stdin, with the token removed from curl's
environment. Curl ignores local configuration and follows only HTTPS redirects, dropping
authorization when the origin changes.

The marketplace and Homebrew publish steps use their read-only job tokens to look up GitHub's
SSH host keys at `https://api.github.com/meta` before cloning. The bearer header reaches curl
through stdin with shell tracing disabled. This lookup requires HTTPS and TLS 1.2 or newer, ignores
curl configuration files, and stops on a redirect. It retries HTTP 403, 429, 5xx and transient
transport failures, with up to four eight-second attempts and waits of one, two and four seconds.
Local runs can use the same lookup anonymously. The helper requires one JSON document with a
nonempty `ssh_keys` array. It checks the format of every entry and verifies each key's SHA-256
fingerprint with `ssh-keygen` against the pins for Ed25519, ECDSA and RSA. A malformed or unpinned
key or a missing pinned algorithm stops publishing before any keys reach `known_hosts`. When GitHub
rotates a key, compare the fingerprint in GitHub Docs with the fingerprint of the live metadata key,
then update the corresponding pin through a reviewed pull request. OpenSSH uses strict host checking
to verify `github.com` against the checked keys. Homebrew's separate checksum download uses the
public release URL anonymously.

## Merge queue re-queue (the queue token)

When the merge queue removes a pull request because a check failed, a workflow puts it back once.
It runs on `pull_request_target`, which gives it a write token and secrets on an event a pull
request causes, so it runs nothing from the pull request. It checks out one script from the
default branch, skips forks, and passes the script only the pull request's number, node id and
head commit and GitHub's removal reason. Its token can read the pull request, comment on it and
read workflow runs. Enqueueing needs a second credential, `MERGE_QUEUE_TOKEN`, because an enqueue
made with the workflow's own token starts no merge queue checks. That secret sits in a job of its
own that checks out nothing and runs one `gh` command. It can push to unprotected branches of this
repository, so it should be a token limited to this repository alone. Without it, nothing is
re-queued. When that command fails, the job passes on only one of three fixed failure names, never
GitHub's reply, and a third job holding the workflow's own token corrects the pull request's
comment.

Since 2026-12-02 GitHub blocks `pull_request_target` in public repositories unless an Actions
policy allows it. This repository has one policy for it, under Settings, Actions, Policies. It
allows only `pull_request_target`, and only for `.github/workflows/requeue-after-ejection.yml`.
Every other workflow stays under GitHub's default. A new workflow on that event needs its own
reviewed entry in the policy, not a wider path.

## Reporting a vulnerability

Please do not open a public issue for security problems. Instead:

- Use [GitHub private vulnerability reporting](https://github.com/spacedock-dev/compass/security/advisories/new), or
- Email dev@reccehq.com with a description and reproduction steps.

You can expect an acknowledgment within a few days. Please allow time for a fix to land and release before public disclosure.

## Supported versions

Only the latest released version of the plugin receives security fixes.
