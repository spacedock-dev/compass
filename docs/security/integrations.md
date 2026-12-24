# Security: integrations

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on
integrations: launcher parent declarations, Spacedock project reads and stage conditions, cockpit
dispatch, Antigravity directions, the operator-cockpit prototype and the Compass plugin for Paseo.
They moved here whole from SECURITY.md, which keeps the invariants, the accepted exposures, the
summary of what launches and what sends, and how to report a vulnerability.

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
per harness. [The design record](../design-declared-sessions.md#binding-events-to-a-session-declined)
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
[stage-condition contract](../design-tripwires.md) for baselines and delivery wording.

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
`resolve_directions`. Only records whose `type` is `USER_INPUT` and whose `source` is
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
as it sends a Claude Code, Codex or Pi session's user messages. The file is kept apart from `transcript_lookup.resolve_transcript` on purpose:
every caller of that one reads work or tool output (the observer, the gate and Spacedock boot
scans, the working-directory read, workflow discovery), and none of them is handed this path, so
"Compass can't read work from this harness" stays true. A direction the harness truncated is
refused by "Add as a line" rather than saved as the whole of what was typed. The shapes behind
this are in
[docs/captures/antigravity/transcript-shapes-1.2.11-macos.jsonl](../captures/antigravity/transcript-shapes-1.2.11-macos.jsonl).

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

The [Compass plugin for Paseo](../how-to/27-paseo-plugin.md) is a loopback client of the board.
Its server part runs inside Paseo's daemon as trusted code with no sandbox, so Paseo, not Compass,
decides what it may touch on the machine. Compass neither installs it nor starts it. This section
says what the plugin reads and what it asks the board to do. [Known and accepted](../../SECURITY.md#known-and-accepted)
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
for the workspace badges, both described in [Scope](../../SECURITY.md#scope). Neither read calls a model, starts the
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

A panel that supports [Keep goal](../design-paseo-plugin.md#keep-goal) can also send
`POST /api/annotate` to confirm a saved goal after you review every later message in
question. The board checks the displayed set and saved revision again. The request
carries a digest and the last message time. Only the settlement goes into the annotation
store. Keeping a goal starts no check and sends nothing to a model.

The plugin sends nothing off the machine itself. A Check progress press asks the board for the same
progress check as the board's own button. The board sends session content through the Claude Code
or Codex CLI it starts, to the model provider of that session's check route
([Observer model calls](model-calls.md#observer-model-calls)). The press counts as yours: it carries `press: true`
and no `typed_action`, it is charged to the same
[rolling allowance](model-calls.md#reader-requested-permission-and-rolling-budget), and Pause all AI use and
`--no-observer-model` refuse it as they refuse a press on the board. The panel shows the route's
own disclosure under What is sent, and the first press shows the same notice as the board.

The plugin never sends a message to an agent. Put in composer adds the correction to the agent's
draft on the device you pressed it on, and only you can send it
([What can reach into a session](../../SECURITY.md#what-can-reach-into-a-session)).
