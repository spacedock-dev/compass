# Security: local state and published text

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on local
state and published text: written paths and `/api/shutdown`, the status line files, session ends,
delivery records, dismissals, local history, irreversible actions and credential redaction. They
moved here whole from SECURITY.md, which keeps the invariants, the accepted exposures, the summary
of what launches and what sends, and how to report a vulnerability.

## Process lifecycle: written paths, and `/api/shutdown`

Server state under `~/.compass` (relocatable with `COMPASS_HOME`, authoritative when nonblank)
includes: `compass-<port>.json`, recording the running instance (`pid`, `port`,
`started`, `log`, `python`, `state_format`); `compass-<port>.json.origin`, a nonsecret record tied to that
instance's pid, port and start time; `compass-<port>.json.lock`, the persistent OS lock used to
serialize state publication and removal; `compass-lifecycle.lock`, the persistent OS lock shared
by store deletion and state publication; `compass-<port>.log`, where a detached (`--daemon`) instance's
output goes; `compass-dismissals.json`, the sessions the reader marked handled, described in
Dismissals below; `observer/<harness>_<sid>.json`, the sidecar `GET /api/observe` records when a
reader opens that panel for a session, named in invariant 2 of [Scope](../../SECURITY.md#scope); `compass-history.json`, the
history of what this server observed, described in Local history above;
`compass-annotations.json`, local group labels, the typed or explicitly adopted goal, typed expected outcome lines and readings taken against
them, named in invariant 2 of [Scope](../../SECURITY.md#scope) and turned off by `--no-annotations`;
`declared-parents/claims.json` and its stable `claims.lock`, the
[launcher parent claims](integrations.md#launcher-parent-declarations-and-group-labels), removed by `--forget`
while the lock remains;
`compass-deliveries.json`, what became of each notification this board raised, described in
Delivery records below; `compass-departures.json`, what an unasked check raised, described in
[Unasked checks](readings.md#unasked-checks) and written only with that feature switched on; `compass-ends.json`, the
session ends this board observed, described in Session ends below; `ci-read-off`, the marker the
Read pull request status switch in Settings leaves when it is off, described in [Pull request CI reads](readings.md#pull-request-ci-reads), which holds one line and is removed when the switch goes back on; and
`semantic-work-history.json`, the operator-cockpit prototype's own store, described under the
[prototype](integrations.md#operator-cockpit-prototype) and not reached by `--forget`; and `compass-typed-presses.json`, the ids of the
typed `/compass:compass drift` commands a press from inside a session started a reading on, owner-only
and described in the drift action's row of [What can reach into a session](../../SECURITY.md#what-can-reach-into-a-session), which `--forget`
keeps because it guards the spend as the spend timestamps do. One forwarder also writes a file
per conversation, in the same directory and named in invariant 2 of [Scope](../../SECURITY.md#scope):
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
[`docs/design-needs-input.md`](../design-needs-input.md#n-5-two-different-faults-produce-the-same-row-so-the-ledger-is-now-readable).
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

`--footer` ([MANUAL](../../MANUAL.md#starting-and-inspecting-an-instance)) cannot reach the dashboard on every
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
turn going, is refused by the collector and by the scorer's transcript vouching in [The abstention check](readings.md#the-abstention-check) alike.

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
[`docs/design-dismissals.md`](../design-dismissals.md) records why that race is stated rather than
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
- File contents, of any file. This includes all text and source records from the [Work map](work-map.md#published-plan-fields).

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

[DEC-22](../design-reading-a-session.md#dec-22-your-own-prompt-may-become-your-goal) also admits
an explicitly adopted latest or first prompt as `annotation_goal`, and, since the owner's ruling of
2026-10-01 ([amended](../design-reading-a-session.md#amended-2026-10-01-up-to-five-of-your-prompts-may-be-chosen)),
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
canonical readers run, under the [long-analysis source and graph limits](model-calls.md#long-analysis); it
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
  its folder, at most four per session, held in memory for the Work map's [session join](work-map.md#plan-session-join) and never published,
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
  [Cockpit dispatch and terminal reads](integrations.md#cockpit-dispatch-and-terminal-reads), for the entity,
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
- `project_context.claude_tool_reports` reads Claude Code and subagent `Bash` calls,
  plus paths (`file_path` or `notebook_path`) and result error flags for `Write`, `Edit`,
  `MultiEdit` and `NotebookEdit`. For helpers, `project_context._HelperStream` reads the
  TaskOutput task id, launch and return ids and statuses, never the assignment or report.
  The scan also reads the `skill` name of a `Skill` call (never its arguments), and for a pull request
  `toolUseResult.gitOperation.pr` (`number`, `url`, `action`), never the command or its output. Both
  require a recognized shape. [Tool output in a Claude
  Code reading](readings.md#tool-output-in-a-claude-code-reading) states its bounds and where the result may go.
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
  output is kept. Helper pairing reads launch and child turn metadata. [Tool output in a Codex reading](readings.md#tool-output-in-a-codex-reading) states the
  bounds of the rest.

These reads execute no command. In total, seventeen expressions in `compass_runtime`
reach an input payload. `test_documentation` checks the counts and modules.
DEC-23's named read for the checks a Claude Code session ran is the eighth, and
[its entry](readings.md#tool-output-in-a-claude-code-reading) states its bounds. The ninth is the same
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
rule in [Tool output in a Claude Code reading](readings.md#tool-output-in-a-claude-code-reading).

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
code references and short values. This includes names spelled with a long s, dotted or dotless I
or the Kelvin sign. For example, the page can show `ſecret=staging` while a summary prompt
shows `ſecret=…REDACTED`.
Authorization schemes include Basic, Digest, Token, AWS4-HMAC-SHA256, Negotiate and Bearer;
an unknown scheme word followed by a credential-shaped value is covered too. Header names are
case-insensitive. Header lines, quoted JSON and YAML values, curl `-H` and `--header` values,
and assignments use the same rule. Header values can follow shell-escaped spaces after the colon
and scheme, including repeated escapes. The word-level mask in model-bound prose can also cover
an escape after the colon or closing punctuation attached to a value. Joined curl header flags
and escaped spaces between Digest or AWS parameters are covered. Header-setting call arguments
and tuples cover every scheme, including complete parameter lists.
A credential-shaped token directly after the header name is masked without a scheme too.
Compass recognizes encoded separators as in `Authorization%3A%20Basic%20...` and
`Authorization%3A+Basic+...`. Base64 padding, `+` and `/` in a Basic value can be
percent-encoded, and so can quotes around a short Basic value. A scheme name, in an
encoded or a plain header, can carry its long s, dotted or dotless I or Kelvin sign as
UTF-8 percent escapes.
An explicit Basic header also masks short values, including four-character base64 credentials,
when the value ends the line, quote or header. Ordinary words followed by more prose stay readable.
Basic, Token, Negotiate and NTLM also cue a standalone
credential, including in f-strings, escaped JSON and header-setting calls.
These standalone values need at least 12 characters from the base64 or token alphabet and
a digit, `+`, `/` or `=`, or at least eight base64 characters with both uppercase and lowercase
letters. The mixed-case rule applies at the end of a value. Token, Negotiate and NTLM
require a capital after the first character. Basic also counts an initial capital on its
own when the value decodes to bytes containing the colon between a username and password.
"Basic Authentication" and "Basic JavaScript tutorial" stay readable. Compass reads a long s
as `s`, dotted and dotless I as `i` and the Kelvin sign as `k` in a scheme name. This holds for
standalone credentials, quoted values, shell-escaped spaces, the encoded separators above,
a command that gives the header name, scheme and value as separate arguments, and model-bound
prose where a line break falls inside a header. A scheme spelled with other look-alike letters,
such as a Greek capital Beta in `Basic`, is not read as a scheme, and its value can stay visible.
The standalone example `Token PowerShell` stays readable when written literally at the end of a line.
In a single-line header the scheme stays visible and the value becomes the marker, including a complete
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
characters (`secret=staging`, "the token: next"). The same rule applies to the long-s spelling
of `secret`. Cued masking errs on the side of withholding and was not measured against the
corpus the shapes were, so a harmless value that looks like a credential is masked too.
A title a cue newly masks hashes to a new fact id once (`project_context` records the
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
