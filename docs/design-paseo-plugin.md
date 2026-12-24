# The Compass plugin for Paseo

The plugin lives in `compass/` in [spacedock-dev/paseo-plugins](https://github.com/spacedock-dev/paseo-plugins).
Paseo enables plugins per daemon and runs them without a sandbox.
The plugin server runs with the Paseo daemon and speaks HTTP to a Compass board on the same machine.
Paired apps reach the plugin through Paseo. See the [accepted exposure](../SECURITY.md#known-and-accepted).
The CLI prints text for people. Today a panel would need three requests, including a whole
board of about 1 MB or more, and a miss can collect the full history. The two reads below
replace that work. This is a design for the first release.

## Finding the board

The owner settled discovery and board selection in [#1420](https://github.com/spacedock-dev/compass/issues/1420) on 2026-12-12.

Use the plugin's Compass home setting. It defaults to the daemon's `COMPASS_HOME`, then
`~/.compass`. A desktop or launchd daemon may lack the reader's shell setting. Look at
`compass-<port>.json` names and file ages only. Never open the files. They contain event tokens.
Try the newest first at `http://127.0.0.1:<port>/api/health`. Check `ok`, matching `port`
and the release `version` (all exist in `http_api._health`). The newest board that answers
its health check wins, even when another is running. Show its port under Show technical details.
Check compatibility on that board.

### One connection per action

The owner reserved connection reuse for the plugin on 2026-12-13. Send one
`X-Compass-Client: paseo` and one `Connection: keep-alive` on each HTTP/1.1 request
in the action, including the first health check. Send `Host: 127.0.0.1:<port>` and omit
`Origin`, `User-Agent`, `Sec-Fetch-*` and forwarding headers. Send no body on GET.

Use one private Node HTTP agent for the action. Once health selects the board, prevent
the agent from opening another connection. Read the panel or checks, then repeat discovery
just before writing. The selected board must answer health on that socket with the same
port, start time, process ID and release version. Send the write once on the reused socket.
If the socket closes, refuse the write. Another process may already own the port.

The board replies in HTTP/1.0. A reply that permits reuse carries `Connection: keep-alive`
and the exact `Content-Length` in bytes. The board keeps at most eight connections and
waits five seconds for the next request to start. When all eight are taken, the next client
gets its usual answer and the connection closes. The marker grants no access. The board
checks admission and request framing again on every request.

## HTTP admission

Follow [the board's admission rules](../SECURITY.md#known-and-accepted). Send one
`Host: 127.0.0.1:<port>` and no `Forwarded`, `Via`, `X-Real-IP` or `X-Forwarded-*`.
Send no browser navigation or fetch metadata. POST JSON with `Content-Length` in bytes,
without transfer coding. Where supplied, the only Origin is `http://127.0.0.1:<port>`.

| Route | Origin on direct numeric loopback |
|---|---|
| GET /api/health | May omit |
| GET /api/data, GET /api/sessions, GET /api/annotations, GET /api/live-monitor and GET /api/project-context (current sources) | May omit for ordinary reads |
| GET /api/session | May omit on direct loopback. Document navigation is refused. |
| GET /api/observe (excluded) | Requires the board's Origin for this client. It writes a sidecar. Never poll it. |
| GET /api/paseo/session and GET /api/paseo/checks | May omit. Both require reader admission and refuse document navigation. |
| POST /api/reading and POST /api/reading/cancel | May omit. Both require reader admission. |
| POST /api/annotate | May omit under the general Host check. |
| POST /api/correction and POST /api/correction/copied | May omit. Both require reader admission. |

`http_api._local_ok` accepts absent Origin for this literal address. The mandatory Origin for
named-host POSTs does not apply here. A supplied Origin must match even on loopback.
No GET passes `refresh=1` or `observer_model=1`. A poll never asks for model work.
Both Paseo reads return HTTP 403 before parsing if reader admission fails. A named
login proxy requires a signed-in reader with the board's same-origin metadata.

Use ordinary URL query encoding. The two harness names are `claude` and `codex`.
An id takes 1 to 128 ASCII letters, digits, dots, underscores or hyphens.
Extra or malformed fields, including `refresh`, `observer_model` and `all`, return
HTTP 400 with `reason: invalid-request`. Match ids case-insensitively within one harness.
A Claude id must match the whole `resume_id` or the board key. Duplicate matches,
a shared board key and a reused transcript prefix are ambiguous. So is a Codex id of
64 characters or more. A saved annotation key ends at 64 characters and cannot prove
which session owns it.

A reused Claude prefix stays ambiguous across board refreshes. The board keeps that history
without a bound for every prefix it holds a saved goal, a stored check or a Live monitor
lease under. It refuses a new file under such a prefix when it has no record of the earlier
one. Only the first collection after the board starts accepts every file it finds.

## One session for the open panel

The existing `GET /api/session` returns one row and collects the full history if the default collection has no match.
Pass `harness` and the provider's full session id as `sid`.
Use `GET /api/paseo/session?harness=claude&sid=FULL_ID` with each field exactly once.
This panel read (#1424) uses only the default board window. It returns HTTP 200 for a
match, 404 with `reason: not-found` for a miss and 409 with `reason: ambiguous` when
the board cannot bind a unique session. Appends during a focused read keep the panel
available on both harnesses. Retry a 409 with `reason: changed` if the file disappears,
changes device or inode, shrinks during the read or the Codex header no longer confirms
the session. Resolve the id once on the board.
Use the returned harness and board `sid` for every action. Never shorten an id in the plugin.

"Exists" means the board already produces the value somewhere. "New" names the work to
publish a missing answer. The names below identify today's producers in the
[runtime](design-runtime-architecture.md), with the exact reply shapes in the [shared fixture](#versioning-and-open-questions).

| Panel value | Availability and producer |
|---|---|
| Identity and session state | Exists. `sessions.base_session` declares `harness`, `sid`, `resume_id`, `state`, `state_detail` and `ended_at`. Collectors and overlays fill them. Claude's full resume id can map to an eight-character board key. Show `annotation_binding_why` from `board_rows._attach_annotations` with the goal whenever supplied. Two session ids can share that prefix. No saved goal or known collision is required. |
| Goal, source, time and revision | Exists. `annotation_view.published` through `board_rows._attach_annotations` gives `annotation_goal`, `annotation_goal_source`, `annotation_goal_source_at`, `annotation_goal_saved_at`, `annotation_at` and `annotation_revision`. Distinguish an unreadable goal from an empty one. `drift_evidence.intent_draft` derives a possible draft. New in #1424 is the combined answer that distinguishes a draft from saved words. |
| Goal history | New in #1424. The annotation store keeps bounded `revisions` with goal, time and source. `annotation_view.published` exposes the latest and `revision_count`. A count alone cannot fill the earlier-goals list. |
| Check result and why | Exists. `focused_context._with_drift_view` publishes `sources.work.drift_views` from `drift_view.derive`. Use the page's `analysis` and reasons, `pill`, `estimate`, `so_far`, `stale`, `latest_check_withheld` and `failed_check`. Keep a live estimate separate from a stored check. Preserve unavailable and withheld answers. |
| Departures and evidence | Exists. The view gives `departures`, `priors` and lines with `why`, `detail`, `cites` and `numbers`. `drift_evidence.work_entries` reads semantic facts by `fact_id` with time, subject and result. The panel joins each available quote to its number, time and transcript identity. A citation alone cannot recover missing text. |
| One next step | `next_step` gives the card's action or null. `line_steps` maps each visible Can't tell line's key to its own action. Both keep `{sentence, control}`. The optional `next_step.kind` identifies the action. A first-check invitation alone does not mean the press is available. |
| Goal supported only by messages | When `drift_view.goal_messages_only` is true, the session answer also carries `goal_messages_only: true` and `explanation`, the board's sentence about what the reader could verify. Otherwise both are absent. |
| Checked at and revision checked | Exists. `reading_records.Assessment` supplies `read_at` and `revision_read` in `annotation_assessment`. Older readings can lack a usable time. |
| Entries since the check | The panel counts later numbered work entries in `entries_since`. The optional diagnostic `selection.selected_entries` measures prompt selection. The selected numbers can have gaps. |
| Prompt size in technical details | Exists when `analyze_diagnostics.validate` accepts the reading diagnostic. Its optional `capacity` has `prompt_bytes` and `maximum_prompt_bytes`. These measure the prompt, not the transcript. |
| Check route and disclosure | Exists. `board_rows._reading_permissions` publishes `reading_routes` by harness from `reading_route.resolve_all`, including provider, model, destinations, reason, `disclosure`, `disclosure_parts` and, for usable requested routes, `consent_token`. Use the selected route even when the provider differs from the harness. |
| First press | Exists. `reading_policy.notice_due` sets the route flag. `lane_permission.note` supplies the actual `notice` on the press and running job. |
| Job and progress | Exists. `reading_slot.published_jobs` supplies `reading_jobs` by harness and board sid, with `id`, `phase`, `phase_at`, `started_at`, `steps` and `cancelling`. Show phases for an ordinary check. Numeric long-analysis progress belongs to long jobs. |
| Checks left and availability | Exists as inputs. `reading_policy.status` supplies `reading.limit`, `used` and `reason`. Withhold the count for `store-unavailable`, `run-disabled` or missing inputs. Show `max(0, limit - used)` only when both values are safe integers, `used >= 0` and `limit > 0`. The session's `reading_eligibility` starts with `reading_ledger.press_eligibility`. Every card also accounts for the refusals below. |
| Live monitor | Exists. `focused_context._with_lease` attaches `sources.work.live_monitor`. `drift_view.derive` gives `live_on`. |
| Running for | `running_for_seconds` uses the collector's `turns.started_at`, the session's observed `ended_at` and the board's `generated` time. |
| Files changed | `files_changed` uses `written_paths` from the selected harness and session in `sources.work.tool_reports`. |

The server chooses each step from the same closed reasons as the board. No model
writes the sentence. The optional control names a board action (`direction`,
`goal-editor`, `add-line`, `prompt-size`, `check-progress` or `resume-ai`) or is null.
The panel shows the supplied sentence. For `goal-editor` it can open the goal editor.
The server sends a `check-progress` control only when the board allows the check.
It can focus the Check progress button. Only a separate
press runs a check. For `direction`, `add-line`, `prompt-size` and `resume-ai` the
sentence directs the reader to the Compass board. Draw no local control for these
four or for null. In particular, show "Resume AI use on the Compass board." Polling
only reads the steps.

The panel's own goal editor takes two of those steps, so the server sends `goal-editor`
instead of `direction` or `add-line`. The fallback for a later direction reads
"You sent a later message.
If it changes your goal, edit the goal to include it. If it doesn't, keep the goal on the
Compass board. Then check progress again." Whether the message changed the goal is the
reader's call, so the panel never says it did. New typed goal words move the floor a later
direction is measured from, which settles it, as the board's Keep does. Saving the
same words leaves it open. A panel that can [offer Keep goal](#keep-goal) uses the local
sentence below. The panel saves no outcome lines, so where none is saved the
goal is the one line, as it is for the level. The panel names the goal where the
board would ask for a done line. A vague goal calls for words that say what should
be true when the work is done.

Use these optional kinds for the card. Older panels can keep showing the sentence
and control. If a kind is absent, use those fields without parsing the sentence.

- `edit-goal` takes precedence for an excerpt or a prompt that did not fit.
- `name-result` opens the goal editor. For a goal without outcome lines, a
  reading that agrees with the goal on the agent's word alone gets this step even
  if it also cites the request or loses a citation. A passing test the reading
  never cited makes no difference. Show `explanation` once, only when every
  original citation resolves to an agent message.
- For advice to run a check, the card and lines use the drift view's check selector.
  A complete scan with no checks also gets `name-result`. An uncertain count gets
  "Check progress again." Only a recorded check warrants test, lint or build advice.
  The level note for `name-result` says "Compass needs recorded evidence of the
  outcome before it gives a level." The run-a-check step keeps the passing test
  example. Codex gets no level note.

Where the check failed, the card and
each line say "Fix the failing check and run it again, then check progress again.", with
or without a done line, and the card goes back to its usual step once the check passes.
The drift view's `failed_check` carries that answer. A line whose step would repeat the
card's sentence is left out of `line_steps`, so one step is asked once; the control never
decides it, because a line step carries none. With no saved line the goal row is also left
out when it names the card's step, though the card's sentence can end with the level note a
row's never does. A saved line keeps its row, which says which line the card's "this line"
means.

The whole answer comes first. A failed check after the reader's words still counts
in a short window unless the same check later passed. Only a Can't tell answer can
be too early on the strength of the window alone. An unavailable view has no actions.
A current vague goal offers `goal-editor` once. Out of date takes precedence after a
goal change. Neither case shows lines from the refused reading. Evidence omits an
unverifiable claim and never repeats the card's Check progress button on a line.
If a later direction disappears, it may have aged out without an answer.

The panel keeps `draft` separate from saved words. Use its `source`, `text`, `at` and
optional `fact_id` for adoption. Every draft carries `cut`, and `cut: false` only where the
words are shown whole. A session goal carries its own flag. A first-message draft holds that
message's words up to the goal store's 1,000-character bound, not the board's 140-character
preview, from whichever record holds them: a Codex mirror line, a message another session sent,
or an ordinary prompt. Nothing bounds the text before it is masked and folded except that record's
own line, so padding cannot hide a clip. `cut` is set past the bound. Words that cannot be read
whole, or that belong to another record than the row's preview (a first prompt rewritten between
the two reads, or on Codex another native message), leave the preview with `cut: true`, as does a
latest-prompt draft. Adopting the whole words stores them; the preview still adopts. A first-prompt
adoption that names a `prompt_fact` must name the row's own, and one that names none is the
older client's preview request. A Codex prompt needs a native source and uses its time. The words
are kept per transcript stamp, never the record, so polling unchanged bytes reads the opening once.
The board's `/api/data` row carries `first_prompt_cut`, true where its preview leaves words out, and
the board then marks its first-prompt draft as an excerpt. The `goal_history` list runs newest first.
Consecutive saves of the same goal count once. Skip the current run and empty goals.
Returning to earlier words after a change or clear starts a new run. An empty list means
there are no earlier goals. Null means history is disabled, unreadable or inconsistent
with the selected revision.

Each available citation gives the fact id, type, board number, time, subject, result
and up to 180 characters of the published summary or recorded CI check name.
A missing fact has no quote. A missing number stays null. The message type identifies
the speaker. A Claude Code citation includes `uuid` and omits `line`. A Codex citation
includes `line` and omits `uuid`. The rollout header is line 1. Appending a record with
an earlier timestamp can move the board number without moving that line.

The panel matches messages by fact id and tool reports by the session's call id and start
time. A tool quote points to the Claude call or the Codex completed item. A stored CI check,
an ambiguous match or a missing source has a null identity. Only a UUID in the standard
hyphenated form can cross from a Claude record.

`entries_since` counts the work entries the board numbers in `drift_evidence.entry_numbering`
whose records start at or beyond the byte size the check saved in
`reading_evidence.transcript_bytes`. An entry written while the check ran counts even
if its timestamp precedes `checked_at`. A Claude prompt, reported check and reply add
three. A Codex prompt and reported check add two. The board gives no number to the
Codex reply or the second copy of the prompt.

Zero means a complete read found no new numbered entries. The count is null for a
check without a byte stamp, a shorter file, a partial or undated read, or an entry
the panel cannot locate uniquely. The panel limits its scan to the file size at the
start of the focused read and the session source byte, line and time limits. If the
scan runs out of time or bytes, it also withholds citation identities. The saved
stamp records only the size. It cannot detect an equal-size replacement between
the press and a poll.

An entries-since count alone never changes a level. `drift_view.result_stale` can
also return `kind: work` for later evidence, alongside the distinct `intent` and
`withdrawn` cases. `derive` suppresses the pill for all three. For `kind: work` alone it
publishes `earlier_level`, the stored check's level and `read_at`, behind every other
pill gate, so the board keeps the level the new-entry rule keeps
([the board's 2026-12-14 ruling](design-reading-a-session.md#amended-2026-12-14-owner-new-work-keeps-the-earlier-level)).
The panel must respect withheld levels. It may read `earlier_level` for the level it keeps
beside "· N new entries since"; the plugin does not read it yet.

### Panel reason tokens

`draft-unsaved`, `failed-check`, `pass-then-write`, `pass-then-command`, `writes-outside-folders`,
`most-writes-outside-folders`, `intent-names-no-folder`, `no-passing-check`,
`check-not-recorded`, `background-run`, `command-after-pass`, `pass-older-than-read`,
`later-direction`, `entries-not-listed`, `floor-met`, `no-reading`, `no-outcome-line`,
`goal-unclear`, `departure`, `line-not-shown-by-a-check`, `outcome-not-reached`,
`reading-malformed`, `scan-incomplete`, `claim-contradicted`, `claim-not-shown`,
`record-changed`.

The panel accounts for every token in `levels.REASONS`. Use the board's wording in
`frontend/src/drift/sentences.ts` and its rules for silent reasons. Read
`drift_view.analysis.reasons` for a checked level. For a live estimate,
`drift_view.estimate` can now include `reasons` and `source_line`. Show that line
with the estimate. A monitor reading has its own explanation in `live_monitor.level.reason`.
Only when the estimate sets the monitor's level does the panel use its fallback reasons.

Above On track, `next_step` follows the displayed level's reasons in `drift_steps.LEVEL`.
An independent monitor reading follows the same first-check rules as a card without a level.

Every card uses the board's `terminal_drift.press_refusal` decision and one clock
sample for `next_step` and `session.reading_eligibility`. This includes a saved
reading, a monitor using fallback reasons and an On track monitor with no next
step. A hold with no end stays in force. At or after `until`, the panel clears the
settling message. If another check blocks the request, `ok` stays false and the
sentence explains why. A missing reading policy takes precedence over a missing
accuracy check. Paseo reads the flag again before it sends the request.

When annotations are off, the panel says so before checking for a reader.
A missing route explains the block in eligibility and leaves the first check
without a step. An empty goal points to Edit goal. While checks are blocked,
the card and its lines omit steps that only ask the reader to retry.
A pause points to Resume AI use even while the record settles.
At the daily limit the panel gives the reason and, when known, the reset time.
Other advice, such as editing the goal, stays available while checks are blocked.

- Show "Not checked yet" when only `no-passing-check` blocks a live estimate.
  `intent-names-no-folder` can accompany it. Another blocker or a monitor's
  fallback reasons cannot establish this case.
- `check-progress` marks an available first check, including one beside an
  independent monitor reading. The card already has the button, so the step's
  control is null. A missing reader or a refusal rules out this kind.
  `resume-ai` points to Resume AI use on the board. A withheld check during a
  pause keeps its `resume-ai` control. `restart-model-calls` explains
  how to restart when model calls are off for this run. `wait` can carry the
  refusal, including the daily limit with the separate `retry_at` below. It also
  covers the board's advice to wait for more work.
- For a last-turn reading, both the published and displayed analysis must say
  `not_enough`, with `outcome-not-reached` the sole published reason and no failed
  check as the answer. An ended session gets `review-result` first. Otherwise the
  native state selects `answer-session` for pending input or `continue-session`
  for idle. The latter points to the Paseo composer. None sends a message.

Two optional fields sit beside `reading_reason` and `annotate` in the session answer.
For `daily-cap`, `retry_at` gives Unix seconds when the oldest check leaves the rolling
24-hour window. Show "You can check progress again at HH:MM" in local time when present.
When that time falls on a later local day, the panel adds " tomorrow" after it, as the
board does.
For `goals_off: true`, show "Goals are off for this Compass run. Restart Compass without
`--no-annotations` to turn them back on." When the store cannot be read, show
`annotate_unreadable` as supplied.

### At a glance

Running for and Files changed are top-level integers from zero through `2**53 - 1` or null.
Neither tile needs a progress check or a model call.

Running for measures whole seconds from the first timestamp in a transcript read
from the start. Stop at the observed session end. For a session still working or
waiting for input with a confirmed wait, use the board's snapshot time. This includes
pauses. For a quiet session without an observed end, `running_for_seconds` stays
null, even if a linked child is working. Missing, reversed or future times also give null.

The owner ruled on 2026-12-14 that a quiet session can still show "Start to last
recorded activity". Use the optional top-level `start_to_last_activity_seconds`
under that label. Compass sends it only for a session whose own state is `idle`
with no recorded end. It counts whole seconds from `started_at` to `own_activity`.
A child's later work can move `last_activity`, so that time cannot stand in.
Both times must be positive, in order and no later than the snapshot. Zero seconds
is valid. If neither span is available, including on an older board, show
"Unavailable". Never count forward from the last activity.

Files changed counts distinct workspace paths this session's tools reported writing,
including subagent writes. A deletion alone adds no path. Shell edits count only
when Compass records a write through output redirection.
`tool_tally._ToolReportTally.listing` counts the paths before it limits the
visible list. A second write to the same path counts once.

Zero means the scan found no such writes. A missing scan, a failed parent read
(`parent_failed`), a cut read, an unread subagent transcript or an unread call
gives null. The count cannot establish authorship or a net diff. Git's
end-of-session count can treat a directory as one entry. Leave out line totals.

Leave out What happened (#1428). The [outline](design-session-summary.md#what-a-reader-can-find-outline-against-summary)
groups work by prompt. Tool reports give paths and check results, but a write to
a form cannot tell us which fields the agent added. The agent's own words are
claims. The [summary phases](design-session-summary.md#the-closed-summary-shape)
need a model and may be missing or out of date. Polling never requests them.

## Stored checks for workspace badges

Use one shared batch query for the daemon's agents. Group them by Paseo `workspaceId`.
#1427 adds a stored-only read for their harness and provider id pairs. No transcript
collection, focused read per agent, model call or live estimate belongs in this poll.

| Badge input | Availability and producer |
|---|---|
| Match to the requested pair | New batch mapping in #1427. Session keys exist in `sessions.base_session`. |
| Whether a stored check exists | New batch answer in #1427 from the annotation store's optional `assessment`. A missing level cannot answer this question. |
| Stored level or absence, stale or withdrawn state | New batch projection in #1427. `row_progress.token` already handles stale and departing results but omits On track. Its empty value cannot stand for success. |

Send `GET /api/paseo/checks?session=claude:FULL_ID&session=codex:THREAD_ID`.
Repeat `session` 1 to 50 times. HTTP 200 returns `checks` in request order, including
duplicates. Each item echoes `session` and a `status` of `ok`, `not-found`, `ambiguous`
or `unavailable`. A missing, invalid or 300-second-old default snapshot gives
`unavailable`, as do disabled annotations or an unreadable goal. Polling never rebuilds it.

An `ok` item gives `sid`, `checked`, `checked_at`, `level`, `absence` and `out_of_date`.
Only a stored analysis with current evidence can supply a level. A missing level can mean
`not-checked`, `departure-only` for Codex, `withheld` or `cant-tell`. The reasons `intent`,
`work` and `withdrawn` set `out_of_date` even when there is no level.

Apply the owner's badge order below across eligible sessions. A workspace with only
ineligible answers has no badge.

## Keep goal

The owner ruled on 2026-12-14 that the reader can choose "Keep goal" in the panel
only for a saved goal and only after seeing every open message in full. A timestamp
alone can cover two messages, including one the reader never saw.

`GET /api/paseo/session` can include a top-level `keep_goal` object. The board
requires a readable saved goal, a matching revision, a complete record page and a
stable transcript within the session source limits. It checks the drift view's open
directions against the native records. Each must be a distinct user message with
a known time no later than now. A missing, ambiguous, clipped or unverifiable
message leaves out the entire offer. A draft, even with saved outcome lines, never
qualifies. The badge reply carries none of these fields.

A slash command keeps literal argument text such as `<header>` after masking.
A `NAME=value` word in a command whose arguments hold such a tag is masked in the title and
direction too, a trade-off chosen to keep the tag.
If a second delimiter makes the end of the arguments unclear, the panel leaves
out Keep goal. The same applies when extraction stops in a run of spaces, even
if only spaces remain.

- `messages` lists every open message in time order, each with `fact_id`, `at` and
  `text`. Render all the text, with the same masking and whitespace rules as the
  board's direction review. Check the count against `drift_view.unsettled_count`.
- `sentence` replaces the later-message advice once the panel shows those words
  and offers "Keep goal" beside Edit. It drops "on the Compass board". The usual
  step keeps that phrase for older panels. Leave other advice and the guards on
  Check progress in place. If the offer is absent (including on
  older boards), incomplete or cannot be shown in full, keep the board fallback.
  Never infer an action from a sentence, a count or the time of a quote.
- `request` contains exactly `harness`, the board `sid`, `expected_revision` of the
  saved goal, `settle_through` (the last message's `at`) and `paseo_keep` (an opaque
  digest of the session, revision, previous answer, transcript stamp, messages and
  Codex hold version, written as 64 lowercase hexadecimal digits). Keep this request with the displayed set. Discard it on a
  session change, an edit or a different answer. In the shared fixture the digest
  is 64 zeros because the transcript stamp belongs to one test run.

On a press, recheck the same agent and board on [one connection](#one-connection-per-action).
Read the panel again and compare the saved goal, revision, all displayed message
ids, times and words, and the entire request. If they still match, send the original
`request` once as the body of `POST /api/annotate`. Never substitute a newer target.
The board rebuilds the offer and checks its sources again under the annotation
write lock. A malformed request gets 400. A stale offer gets `outcome: refused`
even on HTTP 200. Require `outcome: stored` and `persisted: true`, then reread the
panel. Keep records the answer without a new goal revision. A refusal or lost
reply calls for another look, never an automatic retry. Check progress remains
a separate press.

## Actions and polling

A panel press is the reader's own. Omit `typed_action`. Use the displayed revision for
`expected_revision`, zero when no revision exists. Never retry a spend on reconnect.

1. For a saved goal, send one short `POST /api/reading` with `{harness, sid, press: true, observer_model: 1, provider, model, expected_revision, consent_token}`.
   Keep the displayed `reading_route.consent_token` in the panel binding. Compare it on
   the panel reread and echo the same value. A final health check cannot detect a settings
   change on the same board.
   The plugin RPC times out at 30 seconds, so return the job without waiting for completion.
   Take provider and model from the check route. Include `model` for the Claude provider
   and omit it for an ordinary Codex provider check. A 202 returns the job and any notice.
   For an unchanged prompt draft, the same press requests adoption with the displayed `expected_revision`.
   Set `adopt` to the draft source, `expected_prompt` to its exact text and `expected_prompt_at` to its time.
   Include `prompt_fact` when the draft supplies a fact id. A refused adoption returns 422 without starting a check.
2. Watch that job on the board. Only a press on Cancel sends `POST /api/reading/cancel`
   with `{harness, sid, job, press: true, observer_model: 1}`, where `job` is the id.
   Closing the panel stops observation and leaves the job alone.
3. Save edited words through `POST /api/annotate` with `{harness, sid, goal, expected_revision}`.
   Check `outcome`, `persisted` and `saved_revision` even on HTTP 200.
4. Fetch Steer back through `POST /api/correction` with `{harness, sid, time_zone, utc_offset_minutes}`.
   `correction.request_clock` uses the reader's zone with the offset as fallback.
5. Register both Copy and Put in composer through `POST /api/correction/copied`.
   Claude Code takes `{harness, sid, text}` with the actual correction. For Codex register
   first with `{harness, sid, receipt}` using the returned `copy_receipt`. HTTP 200 alone can hide a refusal.
   Under the 2026-12-12 ruling, Claude Code returns `registered: true` only if the new
   digest survives the limits on waiting copies and sessions and the write succeeds.
   An immediate eviction or an unreadable transcript position returns `ok: true` and
   `registered: false`. A failed write returns 503 with both flags false. From 3.9.0, the same
   words pressed again for a copy still waiting for its message return `ok: true`,
   `registered: false` and `unchanged: true`; no refusal carries `unchanged`. A waiting copy
   that can no longer match, because the transcript was replaced or cut short below where the
   copy was made, is replaced by the new press and answers as a fresh registration. A copy
   whose message was already recognised is no longer waiting, so copying it again is new.
   Wait for a successful response with `ok: true` and either `registered: true` or, for Claude Code,
   `unchanged: true` before copying or inserting. Before 3.9.0 a repeat press read as a refusal,
   because the board answered a held copy and a refused one alike.
   Without registration confirmation, leave the clipboard and composer draft untouched. Never send the draft.

The [owner's polling decision](https://github.com/spacedock-dev/compass/issues/1420)
on 2026-12-12 sets the badge interval to 30 seconds. A mounted, visible, active panel
reads every 10 seconds and again about 2 seconds after the agent's turn ends. Poll a
running job every 2 seconds until it finishes, then read the result. Only the badge polls
while the panel is hidden or closed. On return, read Compass again to recover any job.

## When a read or press fails

| Condition | Panel response |
|---|---|
| Compass home missing | Point to the plugin setting and the daemon's home. |
| No healthy board | Ask the reader to start Compass on the daemon machine. Explain unsupported Docker and second-host setups separately. |
| Several boards | Use the newest healthy one and identify its port in technical details. |
| Board too old | Explain that Compass needs an update before the plugin can work. |
| No provider id yet | Show the agent starting. Retry the lookup when the id appears. |
| Session missing in Compass | Say Compass has not found this session. Do not substitute another session. |
| Unsupported provider | Say Compass can't check this kind of session yet. |
| AI use paused or daily cap reached | Distinguish `model-calls-paused` from `daily-cap`. Leave spending off and keep stored results identifiable. |
| Check failed or cancelled | Show the board's reason or cancellation. A stopped job alone does not prove success. Leave another press to the reader. |
| Revision conflict | On a refused save check the current revision. Keep the edit for comparison and reload before saving again. A check can also return `revision-changed`. |
| 400 `page-outdated` | No check started. Update the Compass plugin in Paseo. |
| 409 `send-settings-changed` | No check started. Show the current disclosure from `route` and ask the reader to review What is sent before pressing again. |
| Check already running | On 409 `in-flight`, follow the returned job if present. A busy slot can have no job. On 409 `not-running` after Cancel, reread before offering Cancel again. |

## Versioning and open questions

Both reads put the integer `contract_version: 1` at the top of every admitted JSON
reply, including errors. Check it on the first reply from the selected board.
A missing or different version is incompatible. The release version stays on health.
The session's `reading_route.consent_token` is an additive field in v1. The ordinary
Check progress write requires it. If a usable route lacks the field, disable only that
action and ask the reader to update and restart Compass on the board's computer.
Within a compatible contract, changes are additive only. Ignore unknown additions on a newer compatible board.
For an incompatible newer board, disable actions and ask the reader to update the plugin.
An older board missing required answers needs a Compass update. The minimum
is 3.9.0, the first release that tells a repeated copy apart from a refused one. 3.8.0
had the routes, but on a long Claude Code history it answered every new session as
ambiguous, and 3.8.1 fixed that. The plugin refuses an older board with the same update step. Both repositories must test against the same request and
response fixture, including absent values and refusal cases.

Compass publishes the [request and response fixture](../compass/skills/compass/tests/fixtures/paseo-session-v1.json).
Pin it at the merged Compass commit in the plugin repository and test each
`path`, `status` and `body` together.

- How should equal file ages break a tie? Which draft sources will Paseo offer for adoption?
- Settled 2026-12-14: when later entries also trigger Compass's `stale.kind: work`, the
  board keeps the check's level as `earlier_level` under Out of date, as the panel keeps it
  beside its new-entry count. Goal changes, withdrawn checks and newer withheld checks still
  keep none ([the ruling](design-reading-a-session.md#amended-2026-12-14-owner-new-work-keeps-the-earlier-level)).
- Which provider follows Claude Code and Codex? The mapping spike measured only those two.

## Publishing

The owner settled [#1416](https://github.com/spacedock-dev/compass/issues/1416) on 2026-12-12:

- The plugin is the folder `compass/` with id `compass` in paseo-plugins, listed as Compass under the registry slug `spacedock-dev/compass`.
- It follows that repository's conventions, as Spacedock Review does: a `BRIEFING.md`, one request function that refuses redirects, CI and the install test, and Release Please with `compass-v<version>` tags.
- Listing media are package-relative paths inside `compass/`, so they are pinned to the reviewed tag.
- The six registry checks join a release checklist shared by every plugin. That checklist is in the paseo-plugins [CONTRIBUTING.md](https://github.com/spacedock-dev/paseo-plugins/blob/main/CONTRIBUTING.md#before-you-merge-a-release-pull-request), and its repository checks run the parts a script can on every pull request.
- Issues stay in this repository.

The owner approves the text of each public post before it is sent, including a registry submission ([#1443](https://github.com/spacedock-dev/compass/issues/1443)). The registry categories are Workspaces, then Sidebar.

### The Paseo registry

- A plugin is submitted as an issue on getpaseo/plugins through its Submit a plugin form. The form takes a GitHub folder URL pinned to a tag, and categories.
- A bot opens a review pull request, and a reviewing agent inspects the code. The most common change requests are a missing English screenshot and a missing disclosure of what goes to a model provider.
- The registry does not update a Git plugin on its own. Every release is submitted again with its new tag.

Plugin 0.1.0 was submitted on 2026-12-14 as [getpaseo/plugins#5588](https://github.com/getpaseo/plugins/issues/5588). The review in [getpaseo/plugins#5589](https://github.com/getpaseo/plugins/pull/5589) read the manifest, lockfile and server code, requested no changes, and pinned the record to `compass-v0.1.0`. The [listing](https://paseo.sh/plugins/spacedock-dev/compass) uses the plugin's own description, icon, screenshots and `OVERVIEW.md`.

The approved mockup and the panel captures are in the plugin's [design folder](https://github.com/spacedock-dev/paseo-plugins/tree/main/compass/design).

The owner ruled on 2026-12-14 that Compass changes run the offline capture tests in the Paseo
plugin CI. Screenshot generation stays manual.

## Rules shared with the board

- [DEC-15](design-reading-a-session.md#dec-15-the-floor-and-the-overlay) requires a reader request.
  The [Live monitor amendment](design-reading-a-session.md#amended-2026-10-23-owner-the-live-monitor-may-evaluate-on-a-cadence-while-the-session-is-viewed)
  allows timed checks while viewed. The panel never starts it.
- [DEC-16](design-reading-a-session.md#dec-16-compass-does-not-write-into-a-session)
  permits the reader's draft and refuses sending.
  [Codex Steer back](design-reading-a-session.md#amended-2026-11-30-codex-steer-back-holds-messages)
  has no level. After Copy or insertion, hold every native user message through the
  next stored check's completion. A failed or withheld check leaves the hold open.
- Keep [DEC-17's shape contract](design-reading-a-session.md#dec-17-the-shape-contract).
  On track means Compass found no departure in what it read. It says nothing about completion.
  Give [every Can't tell one next step](design-reading-a-session.md#amended-2026-12-01-owner-every-cant-tell-says-one-plain-next-step).
- Use only the [glossary](design-calm-compass.md#glossary) on the first layer.
  Keep Check progress again and the Compass session words. #1425 adds the new phrases.
- Use demo data for public evidence under the [screenshot policy](design-calm-compass.md#screenshot-evidence-policy).

## Owner rulings

### Compass rules

The owner settled [#1421](https://github.com/spacedock-dev/compass/issues/1421) on 2026-12-12.

> 1. **Put in composer: allowed, as an amendment to DEC-16.**
>    - A reader-pressed insert into a host app's composer is allowed. It is never sent.
>    - It counts like Copy, so it is registered with Compass as a copied correction.
>    - SECURITY.md's "What can reach into a session" table gains a row for it.
>    - Sending stays refused.
> 2. **Phones and other Paseo apps: all of the owner's paired Paseo apps may read and press.** Paseo's pairing is the trust boundary. Record it as an accepted exposure in SECURITY.md, and say it in the listing.
> 3. **Providers: Claude Code and Codex in the first release.**
>    - Other providers show a plain state saying Compass can't check that kind of session yet.
>    - The #1417 spike decides which provider comes next.
> 4. **Codex: departures, no level.**
>    - Lead with "Departs from your goal · N" or "No departure found in what Compass read", with quotes and Steer back.
>    - Show no level word and no meter.
>    - Technical details say that Compass gives no level for Codex sessions.
> 5. **The Live monitor and presses:**
>    - The panel never starts the Live monitor.
>    - It shows a quiet line when the Live monitor is on.
>    - A press in the panel is a reader's press and sends no `typed_action`.

### Panel design and words

The owner settled [#1422](https://github.com/spacedock-dev/compass/issues/1422) on 2026-12-12.

> 1. **Panel shape:** one Compass workspace panel per workspace in the Explorer.
>    - It follows the focused agent tab, and keeps the last agent while a file or terminal tab has focus.
>    - On phones it is Paseo's full-screen Explorer overlay.
> 2. **Show in conversation:** in the first release, a quote shows its number and time (`#41 · 10:58`) with no button. The real jump comes when Paseo ships the request in #1419.
> 3. **Composer note and Sent:** both live in the panel, with no tint or note on Paseo's composer.
>    - The panel says "In the composer below. Edit it if you like, then send. Nothing is sent until you do."
>    - It switches to "Sent…" when the agent's next user message appears in the timeline.
> 4. **At a glance and What happened:**
>    - Keep the Running for and Files changed tiles; drop Tests.
>    - Keep What happened only if #1428 finds a source that needs no model call; otherwise cut it.
>    - Drop Full activity.
> 5. **Out of date:** a check is out of date when the goal changed after it, or when Compass marks it stale or withdrawn. New entries only add "· N new entries since", and the level stays.
> 6. **Badge order:** Off course (danger; also Slightly and Way off course), then Out of date (warning), then On track (success).
>    - Hidden when no session in the workspace has a stored check.
>    - Can't tell and departure-only Codex sessions show nothing.
>    - "Needs you" is Paseo's own and is not drawn by the plugin.
> 7. **Meter:** four segments map to Compass's four levels.
>    - Hidden for absence words and for Codex.
>    - The level word carries the meaning; screen readers hear the word, not the meter.
> 8. **Goal history:** the Goal card expands to a read-only list of earlier goals, newest first, each with its time and source.
> 9. **First-press notice and What is sent:**
>    - The first-press notice shows inside "Is it on track?" while that first check runs, in Compass's own disclosure text.
>    - "What is sent" expands the same text in place under the privacy line. No dialogs, no browser.
> 10. **Words:** the follow line uses Compass's session words (Working, Waiting on you, Quiet, Ended). Add glossary rows in both glossaries for the new phrases, worded as in the mockup.

### A check without a cited departure (owner, 2026-12-14)

Keep "Can't tell". Add "The check cited no departure" only when the session reply
includes `no_departure_cited: true`. Compass sends that field when it withheld a
level above None or low on the current Can't tell answer because the check cited
no departure. A departure still counts as cited when the panel cannot show it
because no reading route is available. The analysis must match the session,
check time and goal revision.
A withheld low level can carry the same `line-not-shown-by-a-check` reason, so
neither the reason nor `withheld` alone justifies the sentence. A failed check
keeps its own answer and advice.

For an eligible saved check, offer "Check progress again" beside "Edit" even when
the next step opens the goal editor. The reader can keep the goal as written.
A pause or a later direction that needs an answer still blocks the check.

## What the spikes measured

[The agent mapping spike](https://github.com/spacedock-dev/compass/issues/1417#issuecomment-7645154158)
on 2026-12-12 found the same lookup on Paseo 0.20.2 and 0.21.1 on macOS.
Use `<provider>:<runtimeInfo.sessionId>` from the agent, never its tab id.
Read at `agent.turn.after` or refresh after `agent.create.after`.

| Provider | How long the id stayed null | What Compass found |
|---|---|---|
| Claude Code SDK | 16 to 30 seconds after creation, into the first turn | `claude:<sessionId>` by transcript name, listed as headless. SessionStart and Stop hooks ran. |
| Codex app-server | About 0.5 seconds after creation | `codex:<sessionId>` by rollout thread id. Hook firing was unconfirmed. |

Neither lookup used the full-history fallback. Listing agents took 1 to 7 ms.
Use `workspaceId` from the agent. Two workspaces can share a folder. A Claude Task
subagent appeared as a tool call. Paseo's own orchestrated subagents were unmeasured.

[The desktop, web and Docker results](https://github.com/spacedock-dev/compass/issues/1418#issuecomment-7645170311)
and [the iPhone results](https://github.com/spacedock-dev/compass/issues/1418#issuecomment-7645846906)
explain why the panel manages its own polling.

- Follow `focusedTabId` to the tab's `params.agentId`. Keep the last agent in panel
  state when the focused tab has none. Desktop web and the native app kept a hidden
  panel mounted. Safari on the phone unmounted it. Poll only when mounted,
  `explorer.visible` is true and the Explorer pane's `activeTabId` equals `tab.id`.
- Plugin reload lost server memory and remounted the panel. Keep job state in Compass.
  A daemon restart left the subscription in `error` for the 45 seconds observed, until
  page reload. Poll with retry. Both phone clients reconnected after a lock.
- `insertText` appended to an existing saved prompt even off screen. Drafts stayed on
  the device that inserted them. When `layout.compact` is true, insert without
  `focus()`. Focusing raised the keyboard over half the phone screen.
- The turn hooks supplied no usable message text. A timeline tail read returned the
  next `user_message`. Its appearance signals a send without proving which words went
  out. There was no entry target for [the requested jump](https://github.com/getpaseo/paseo/discussions/13051).
- Docker's loopback refused the connection. The container lacked the agent stores and
  reaching the Mac by its host alias failed the board's Host check with 403. Docker
  and second hosts are unsupported setups. The second host was ruled out without a test.

### Paseo API floor

Set `requirements.paseo` to `>=0.20.2`, the oldest measured release. The spike found
no need for a separate `requirements.app`. The published `@getpaseo/plugin` types
gave these floors, with the client SDK row based on observation.

| API | First release with it |
|---|---|
| `addWorkspacePanel`, `locations`, `addCommandCenterItem` | 0.12.0 or earlier |
| `timeline.refetch` | 0.14.0 |
| `agent.turn.after` hook | 0.15.0 |
| `addWorkspaceRowBadgeItem`, `useComposers`, `client.composers`, `insertText`, `addComposerItem`, `defineSubscription`, `useSubscription` | 0.16.0 |
| `useWorkspaceLayout`, `focusedTabId` | 0.19.0 |
| `minWidth`, `tab.setTitle`, `addComposerPillItem` | 0.20.0 |
| `runtimeInfo.sessionId` (client SDK) | measured on 0.20.2 |
