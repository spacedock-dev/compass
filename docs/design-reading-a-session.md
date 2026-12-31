# Reading a session against what you asked for

Compass lets a person type what a session should achieve and what it should produce, then shows
that beside what the record says. Whether it may go further, and say something about how the two
compare, is a product question rather than an engineering one, and it was settled by four rulings
rather than by code.

This file is where those rulings live for the code to cite. They were made on the Compass
Visibility 2x2 roadmap, now closed, and their full arguments stay on its issues, but a runtime
comment cannot cite a tracker, and the shape contract below is not background: three of its rules
are built into the producer rather than checked after it.

For what each runtime file owns, see [the module map](design-runtime-architecture.md). For what
survives a redraw, including the unsent drafts in these fields, see
[the reader-state inventory](design-reader-state.md).

## DEC-15: the floor and the overlay

Two permissions, and they are not the same permission.

The floor needs no authorisation. The words a person typed, the directive the deterministic
observer retained, the observed work evidence and the end outcome are shown side by side, with
their sources and their limits. Nothing compares them. The reader does.

The overlay is a model reading of that evidence against those words, and it happens only when the
reader asks for it. Evaluation on a cadence is refused, so there is no always on drift indicator
and nothing evaluates in the background. A verdict on whether the work met the request is refused
too, which is why the shape contract below governs something narrower than "was this met".

The ruling also asked for an evaluation rubric before automatic assessments are enabled. That
sentence is the one DEC-17 had to read carefully.

Amended 2026-09-23: a Drift mark read from a stored record is not the indicator this section
refuses, because it evaluates nothing on a cadence. [DEC-20](#dec-20-the-first-screen-shows-goal-beside-direction-and-drift-has-one-home)
says why and what may show it.

### Amended 2026-09-24: a live estimate runs after every turn

[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn) amends this section and its
2026-09-23 amendment. A live drift estimate is computed after every turn, which is evaluation on a
cadence, and it shows a level in the Drift section and the session header. It uses no model: it
reads the checks and file paths
[DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) admits against the
reader's saved intent. The switch that shows it is off by default and lives in the browser only, so
off hides the level and the pill; it does not stop the server computing the level. The level never
reaches a row, a total, a notification or the unasked lane. The overlay is still a reading the
reader asks for, and a verdict on whether the work met the request is still refused.

### Amended 2026-10-23 (owner): the Live monitor may evaluate on a cadence while the session is viewed

The owner ruled on 2026-10-23, in these words:

> I actually disagree and believe tha the Live monitor should use model calls. Specifically (lets focus
> on Claude for the moment), when the Live Monitor is on and a user is viewing the session, a sidecar
> with the latest Haiku model should check and keep an eye on the session. The estimate should only run
> once per minute, and if the session has ended, the "Live monitor" should turn off (if it is on) and
> the toggle should be disabled (because there is nothing "live" to monitor). Also, if a user navigates
> away from the session, the Live monitor should not continue to run. We can also add a, "Do you still
> want to monitor this session?" banner that shows up after 20 minutes that will stay active in the UI
> for 10 minutes. If the user does not respond to the banner, the Live monitor will turn off with a note
> (so as to not drain a users tokens accidentally). If they do respond to the banner, if they
> responded, "yes", the TTL will reset and the live monitor will continue. If they respond "no", the
> live monitor will turn off.

This section's refusal of "evaluation on a cadence" and the 2026-09-24 amendment's "it uses no model"
are amended for one case and no other: the Live monitor, for Claude Code sessions, while the reader
is viewing the session. Everything else on a cadence stays refused. There is still no always-on drift
indicator and nothing evaluates in the background: a session nobody is viewing is never checked, and a
check never runs for a session the reader has navigated away from. Other harnesses are unchanged for now.
[The DEC-26 amendment of the same date](#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)
holds the rulings and the remaining decisions.

[DEC-16](#dec-16-compass-does-not-write-into-a-session) still applies, unamended: the check runs as a
supervised child, is never resumed into the watched session and is never injected into it. The overlay
the reader asks for, and the refusal of a verdict on whether the work met the request, are also
unchanged. The [terminal monitor amendment](#terminal-monitor-lifetime-and-accounting) widens this
permission for a terminal holder, without changing the browser's question or deadline.

## DEC-15b: an assessment may be stored

An outcome assessment and the annotation revision it read persist in session history, so both
reopen after a restart and after the live row leaves the board. That is what makes the feature
useful the morning after rather than only while the tab is open.

The price is paid rather than avoided. Each stored field gets its own named admission in the
history allowlist, appears in the prompt derived carrier inventory, is redacted before it is
bounded, inherits the existing history bounds and retention, and is deleted by the existing forget
path. No new store, and no field admitted by implication.

### Amended 2026-09-10: the store is the annotation store

The ruling above names session history and gives its reason in the same sentence, so both reopen
after a restart and after the live row leaves the board. Measured afterwards, the annotation store
already does both. It is bounded by two counts with no time to live, and an annotation is keyed on
harness and session id with no project, so it outlives the row by construction. History was named
before anyone checked.

A reading is stored beside the revisions it read. Nothing in the paragraph above about redaction
survives unchanged only by luck: the one model authored field goes through the same redact before
clip scrub the two typed fields do, on the way in and again on the way out, because any local
process can rewrite the file.

The owner accepted two consequences. `--forget` keeps the reading when it clears
[the check record](#owner-ruling-2026-12-14-the-last-twenty-progress-checks).
To remove the reading, a reader discards the annotation, which deletes the reading with
the words that produced it. A reading has no fourteen-day expiry. Compass evicts it with
the annotation.

What this avoided is worth recording because the alternative looked cheap. Admitting the five
reserved names to history needed five new flat published row fields first, plus the allowlist
entries, plus the schema bump. The obvious way to write that bump refuses every store already on
disk, and one test would have caught it.

One hazard was worth recording because nothing in the tree caught it, and it is now closed.
`history.py` returned a reset whenever the stored version did not equal the running build's, unlike
the dismissal store. The version bump that comes with the first admission would therefore have
discarded fourteen days of every existing user's history on upgrade, silently: the store rebuilds
itself from the next collection, so a wiped history looks like a quiet morning.

`history.READABLE_VERSIONS` is the closed set of versions the build can read. An admission bumps
`SCHEMA_VERSION` and appends the old value there. Every admission is additive, because each field
is re-validated on its own and a record written before a field existed is a record with that field
absent. A version outside the set is still refused, which is the case the reset header exists to
report.

Two fields are admitted, and five more are named without being admitted.

Admitted: `annotation_goal` and `annotation_output`, the words the reader typed, with
`annotation_revision` beside them. That is the baseline a reading is read against, and it is what
lets the baseline reopen after a restart and after the live row leaves the board. The annotation
store keeps the current annotation, bounded by a session count and a revision count; history keeps
what was true at each transition, bounded by fourteen days. Those are different questions and the
second is the one a retained assessment needs.

Admitting them cost a published-row change first, because this store may hold nothing the live
snapshot does not already serve and the allowlist admits field names rather than paths into a
mapping. The row published `annotation` as one nested object; it now publishes fifteen flat
`annotation_*` fields, and one helper in the bundle rebuilds the object the renderers read. A
nested carrier is also the shape the store's own tests ban for `tasks`, `subagents` and
`spacedock`, and for the same reason: a name cannot reach inside one.

The transition comparison widened with them. History appends on a change rather than on a sample,
and comparing `state` alone would have held the old words until the session happened to move again,
which makes the store's copy stale by construction.

Named and not admitted: `assessment_at`, `assessment_cutoff`, `assessment_revision_read`,
`assessment_goal_result` and `assessment_output_result`. Nothing produces a reading, so no row
serves them and the store may not hold them. The names are recorded here and in SECURITY.md so the
change that admits them does not re-argue the naming, and each still needs its own allowlist line.

### Amended 2026-09-12: a stored row says why it is not verifiable

A stored reading has to mean the same thing when it is read back later, and six of its demotions
did not. A constraint never put to the model, a departure the rules demoted for citing nothing,
rule 4's backstop and rule 7's three all stored as `not verifiable from available evidence` and
nothing else, which is what a model that said `unverifiable` on its own leaves behind too. Rule 2
is the exception, and it was measured rather than assumed: a reply that could not be read stores no
`result` at all, so the page tells that row apart without help. The page was right on screen, because
it derives the limit from today's harness table, and wrong in the store, because a reading re-read
after that table moved rendered a never-asked constraint as a model verdict.

Each criterion now carries `why`, a token from a closed set the producer owns: empty when the
result is the model's own, otherwise the rule that withdrew it. The page maps a token to a sentence
it already owns rather than printing it, so this field is not a second route for producer prose.
Tokens rather than sentences was the call, and it was made on the same ground the shape contract
stands on: the page's own re-derivation stays authoritative, and a stored reason fills only the gap
that derivation leaves.

This is the second downgrade cost stacked in one release, beside `revision_read_at`. Both land in
the same release on purpose: no shipped release carries either, so a reader stepping back meets one
refusal, not two. The refusal is the existing one. A build that does not know the key refuses the
reading whole, publishes `reading_refused` beside the press count, and writes the raw reading back
untouched, so stepping forward again reads it. A reading stored before the field reads back with
the reason absent, which is a reading with less in it, not a diverged one; a token this build does
not know refuses the reading whole, like every other bad value in the store.

### Amended 2026-09-24: an intent revision and a reading hold more

[DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
adds stored items, each taking its own admission under the rules above: a revision's window start
beside its save time (item 13), its outcome lines with each line's source (item 3, flat per-line
fields in the history copy), a reading's `evidence_through` (item 6), and a digest of each copied
correction, bounded per session (item 9). It adds one token, the reader's Not accurate mark on a
reading, stored with the annotation entry and removed with it, never sent and not reached by
`--forget` (item 10). It also changes when a reading may run: a session waiting at its prompt after
a turn stop may be read through its last turn (item 13).

The outcome lines cost a downgrade, and this one crosses a shipped release: v0.27.0 stores one
`output`. A build that old reads a revision holding lines as one with no expected output, and its
next save writes the lines away. It refuses a reading keyed by line and keeps it verbatim, as it
refuses any reading it cannot read. The owner accepted the loss on 2026-09-24. Going forward, a
revision or reading stored with one `output` reads as one typed line and is written back as lines
by the next save. The history copy carries up to six line fields where it carried one, so an
annotated session's records are larger and the size cap ages other sessions out sooner. The owner
accepted that too.

The larger store costs a second downgrade, and the owner ruled on it on 2026-09-24: the read limit
stays at 16 MiB. A build that old refuses a store over 2.5 MiB as unreadable, and its next save
writes every session's saved words away, not only the lines. This build does the opposite: a store
it cannot read whole, whether unreadable, over its limit or not JSON, is never written over, and
every save answers `untrusted` until the file is readable again, and the board says so in place
of "nothing typed". A missing store is not that state; it is empty and takes the first save. One
session's entry that this build cannot read, such as seven lines or an unknown source from a later
build, is kept as it was: it is written back unchanged, and a save, adoption or discard of that
session answers `unreadable` rather than renumbering it from revision 1.

The window start (DRC-4679) costs less, because the revision field is optional. A build without it
drops `window_start` from a revision on its next save, and that revision then opens at its save
time, which is what every build did before. A reading is different: it carries the key
`window_start` and may carry the scope token `last-turn`, and a build that knows neither refuses
the reading whole and keeps it verbatim, the existing refusal. It lands in the same release as the
outcome lines, so a reader stepping back meets that refusal once. A withheld reason this build adds
("This session stopped its turn moments ago...") reads back as no reason on an older build. The
session publishes `annotation_window_start`, a scalar time, and it is not admitted to
`history.OBSERVATION_FIELDS`: nothing in history reads it yet, so it stays out, as `settled_at`
does.

### Amended 2026-10-19 (owner): summaries get a store of their own

[DEC-28](#dec-28-a-model-may-summarize-a-session-and-the-summary-is-kept) amends this section's "No
new store", by name and for summaries only. A model-written summary of a session must exist without
a saved intent and must not go with Discard everything, so it cannot live in the annotation store.
It gets a store of its own under the Compass home, with its own SECURITY.md invariant 2 row, its own
aggregate byte bound and an eviction that cannot push out a reader's saved words, redaction on the
way in and out, a Delete summary control and a place in `--forget`. Every field in it is still named
and admitted; "no field admitted by implication" stands. Readings stay in the annotation store as
the 2026-09-10 amendment above says.

### Amended 2026-10-30 (owner): an earlier departure stays listed

The owner, 2026-10-30, ruled that a re-reading keeps an earlier departure visible beside the later
reading. A walk found the case: a reading departed on an outcome line for an edit the intent did not
allow, the reader pasted the correction, the agent explained the edit and committed it, and the next
reading answered the line "Consistent with what the agent said at #17; not a check". The edit was
still in the diff and the departure was gone, because the store holds one reading per session and a
new one replaces it. [DEC-17's 2026-10-03 amendment](#amended-2026-10-03-owner-the-agents-own-words-are-evidence)
lets that line rest on the agent's message, and this does not reverse it. It keeps what the earlier
reading found visible next to it.

One field is admitted, `prior_departures`, in the annotation entry beside the reading and not inside
it. It holds, per Goal or outcome line, the newest departure a reading found that the reading
replacing it no longer finds, with that reading's time and the revision it read. At most one per
line, seven per session. Each is a stored criterion, parsed by the same validator, under the same
clause and detail bounds, redacted before it is bounded on the way in and again on the way out. The
claims question is not kept, and nor is anything from a reading the reader marked Not accurate or
one with no time to name it by.

An entry stays while each later reading leaves that line without a departure and the line's words
are unchanged. It follows the words rather than the line's number, so removing or adding another
line moves it with them. It goes when a later reading departs there again, when a later reading
answers the line on a check that passed, which the owner ruled on 2026-10-30 clears the departure
for good, when the reader changes or removes the line's words, and with the annotation itself:
Clear, Discard everything, or eviction at the session count. The store keeps only the ids a reading
cites, so the press that holds the facts names the lines a passing check answered
(`reading_rules.lines_on_a_check`) and hands them to the store with the reading. Like the reading it sits beside, it has no fourteen-day expiry and `--forget` does
not reach it. It is published as `annotation_prior_departures` and is not admitted to session
history. It never counts toward the drift level, Steer back or the unasked lane.

The page lists an entry where the later reading's row rests on the agent's messages alone, the
same derivation that writes "Consistent with what the agent said at #n", and, since 2026-11-01,
[beside a row that cannot tell](#amended-2026-11-01-owner-an-earlier-departure-stays-listed-beside-cant-tell). A line a check or a written
file now answers is not listed. A passing check drops it, as above; the store keeps one a written
file answers until the rules above drop it. An entry stays undimmed when the reader marks the later
reading Not accurate, because the mark is about that reading and not the earlier one. Two accepted
costs: once the agent's message leaves the transcript tail the listing goes with it, as the
2026-10-03 amendment's decay already says; and a build without this field drops it on its next save
while leaving the reading intact. Whether the departing edit is still in the working tree is not
read, because the git probe publishes no pathnames.

An entry is never newer than the reading beside it. A reading ordered before the standing one,
stored late because its press finished after a newer one's, leaves the standing reading in place and
is counted as a press; nothing already stored is replaced or dropped, including a note that the
latest press produced no reading. Readings are ordered by the intent revision they read and then by
time, so a reading of a newer revision replaces the standing one even when a clock stepped back gave
it an older time. Within one revision, a later or equal reading replaces the standing one, and a
standing reading with no time gives way.

Adding the two-turn case to the packets the withheld-reassurance check reads is separate work, for
when qualification resumes.

### Amended 2026-11-01 (owner): an earlier departure stays listed beside Can't tell

The ruling above listed an earlier departure only beside a row resting `consistent` on the agent's
messages. A later reading that reads Can't tell on the same line kept the departure in the store and
hid it from the page, and a tab that had watched the earlier reading then said "The departure from
the 10:00 reading no longer holds." beside a row that only says it cannot tell. That is a confident
answer drawn from an absence, and it reads as though the steer worked.

Owner ruling, 2026-11-01: list it, with the neutral sentence (Candidate A). An earlier departure
stays listed beside a later row that reads Can't tell or Not reached, unless the later reading
answers that line on the record: by departing there again, or by a `consistent` resting on a check
or tool outcome. The clause, held-citation and newest-per-line rules are unchanged, and a
`consistent` resting on anything other than the messages alone or a check or tool outcome stays
unlisted, as before. The page keys this on how it draws the later row, never on which guard produced
it, so a change to the guards that make Can't tell moves which rows need the sentence and not the rule.

The card says neither half. Its provenance line reads "From the 10:00 reading. The 10:05 reading
can't tell about this line, so it shows neither that this departure ended nor that it stands.", with
"about the goal" on the goal card and "had not reached this line" beside Not reached. The sentence
above the list reads "The departure from the 10:00 reading is still listed below: the reading after
it shows neither that it ended nor that it stands." and, in the plural, "the reading after them shows
neither that they ended nor that they stand." When every listed departure sits beside a message
`consistent`, the earlier wording is kept as it was; a mix reads the neutral one. A listed line is
left out of the tab's "no longer holds" count by the mechanism the first listing already used.

Rejected. Listing it only beside the Can't tell that the C1 and C2 guards made from the agent's word:
every other kind of Can't tell would keep hiding the departure and the tab would keep calling it
gone, and the page would depend on a guard's token. Not listing it: the confident "no longer holds"
beside a Can't tell would stay, and a reload would show no sign that an earlier reading found a
departure. Still open, because the page cannot list what it does not hold: a departure whose cited
entries the page no longer holds, and one the store lacks, still read "no longer holds" in a tab that
watched them depart.

### Owner ruling 2026-12-14 on capped Codex session ids

Earlier builds kept only the first 64 characters of a session id in the annotation key.
A 64-character id and a 70-character id with that prefix shared one goal. Even if only
one session appears on the board today, the other could have written the record.

If the original Codex id or the stored key reaches 64 characters, Compass needs
independent proof of the full id before it can attach or change an annotation.
Trimming can hide the original length, and redaction can expand a shorter id to
fill the key. The current store has no independent proof.
The board and session page mark the saved goal unavailable. Compass keeps the whole
record, including group labels and discard records, across other saves and `--forget`.

### Owner ruling 2026-12-14 on reused Claude Code session keys

Two transcripts can have the same first eight characters even if they never appear
on the board together. Finding just one transcript today cannot establish who wrote
an older goal. Compass never assigns a legacy goal to that transcript automatically.

The board keeps its short key. New revisions share a private full transcript id on
the annotation record. Compass checks that exactly one transcript matches the key,
compares the full id on read and checks again under the write lock. A first save
also checks the file the board saw while the reader was editing. A missing file,
a collision, a replacement or a record without proof of ownership leaves the words
on disk. Compass withholds them from the session and Goal history, refuses changes
and tells the reader to keep a copy outside Compass.

### Owner ruling 2026-12-14: the last twenty progress checks

A second [progress check](design-calm-compass.md#glossary) can replace the first reading.
A late reply can leave no reading of its own. To let a reader trace what happened,
each annotation keeps the last 20 completed attempts in `check_attempts`, oldest first
in the order Compass recorded them. Each has a completion time (`at`, Unix seconds)
and one `outcome`. Failed attempts now also keep the closed `reason` label, such as
`claude-timed-out`. Older attempts can lack it. No free text, citations, job ids or
error messages enter this list. A daily limit notice requires a confirmed charge for that
failure. Recovery counts an attempt locally even if its reservation can no longer be verified.
An uncharged retry never inherits an earlier check's notice.

The same write that counts a check adds one entry. A long check counts once across all
its calls. A press refused before it spends an attempt leaves no entry. Recovery uses
the terminal marker's time, or the time Compass records the interruption when no end
time survived. The same job ids and receipts that prevent a second count prevent a
second entry. Compass never fills gaps from an older count.

A reading gets the level its own evidence supports (`none_or_low`, `medium` or `high`),
or `not_enough` for Can't tell, including sessions where Compass shows no level.
On track requires support for the goal and every outcome line. A higher level requires
a departure from the goal or a line.
A failed or interrupted check gets `failed`. A reply that lost to a newer reading,
a cancellation after a call or a result set aside gets `discarded`. The entry cannot
replace the standing reading or change what its evidence supports today.

This amends DEC-26 item 6 for this private list alone. No route publishes it and no
model receives it. Editing a goal keeps it. Discarding the annotation removes it.
`--forget` clears it even with annotations disabled, leaving the reading, count and
typed words intact. The two ownership rulings above still protect unmatched records.
Compass says when it kept history on one.

## DEC-16: Compass does not write into a session

A departure is raised to the reader and nowhere else. Compass does not write into an agent, and
the steer box holds a note in the reader's browser rather than sending one. Automatic correction is
withheld, including when a later instruction contradicts the annotation: that is an unresolved
baseline conflict for the person to settle, not agent drift for the board to declare.

### Amended 2026-09-24: a correction you copy, and a later direction you keep or add

[DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
amends this section in four places, and Compass still writes nothing into a session. It composes a
correction without a model, from your goal, your outcome lines with their state and the cited entry
numbers and times, for you to edit and copy (item 7). Sending it into the session stays refused,
as [DEC-25](#dec-25-a-correction-stays-yours-to-copy) ruled on 2026-10-30. Before an analysis, an
unsettled later direction is still detected and not judged: "Keep my intent and analyze" settles
every one of them, as "The baseline still applies" does, and "Add it to my intent" puts the
direction's raw text into a new outcome line for review (items 4 and 8). A later message that
matches a correction you copied is not an unsettled later direction (item 9).

### What is detected, and what is not

Built 2026-09-10. The distinction is the whole of the block, so it is written down rather than left
in the code.

**Detected: that you gave a later direction.** A person-authored entry in the observed record whose
time is after the revision you last saved and after anything you have already settled. Both halves
are available without a model: the annotation carries an epoch, every fact carries its own, and
`nextReadingPersonAuthored` already owns the authorship question, so rule 7 and this cannot
disagree about who wrote a row. Compass's own command typed in a Claude Code session
(`/compass:compass`, any action) and the turn it opens, until the agent's turn ends, another prompt
arrives (a harness-injected one included) or the reader sends a message mid-turn, are not
person-authored entries: the command publishes no message entry, as a harness control's does not,
and what the agent ran and repeated in that turn stays in Full activity but is not evidence a
reading, the Live monitor or a summary reads (2026-11-05). The page is told which facts those are
(`compass_turn` on the fact, published for the focused session), so Full activity labels each
`Compass’s answer, not read` and counts them in its summary line, the Drift card does not call a
reading stale for them or count them as arrived since it, and the scope sentence says a reading
leaves out entries so marked. A model-started Compass skill opens no
such turn, and the work around it stays the agent's evidence.

Codex's ordinary user-message text is recognised as a Compass action only when its whole text,
with whitespace folded and letter case ignored, is `$compass` followed by one of the skill's
[closed terminal action names](../compass/skills/compass/SKILL.md#terminal-actions). It publishes
no message entry or later direction, is neither a drafted nor an adopted goal candidate, and is
skipped when finding the person's first or latest prompt. Prose that merely mentions `$compass`
stays the person's direction. Recognition reads complete original text before clipping or
redaction can turn a prose mention into a whole command. For an attached image, recognition
ignores `input_image` and `local_image` blocks and exact harness image wrapper text blocks:
`<image name=[Image #N] path="...">` (a positive decimal image number and a nonempty quoted
path without a quote or newline) and `</image>`. Matching is case-sensitive and consumes the
entire wrapper block, without trimming whitespace. Exactly one text block must remain before
applying the whole-text action rule; prose, a second text block (even empty), an unknown block
or a wrapper lookalike keeps the message eligible as the person's direction. The
[image companion capture](captures/codex/skill-action-image-shapes-0.167.0-macos.jsonl)
records both image-bearing user shapes from a real `codex exec --image` invocation. The
[Codex CLI 0.167.0 capture](captures/codex/skill-action-shapes-0.167.0-macos.jsonl), taken on macOS
with the shipped skill linked under `.agents/skills/compass`, records `codex exec`, and the
[interactive TUI capture](captures/codex/skill-action-tui-shapes-0.167.0-macos.jsonl) (2026-11-09)
records the same typed shape in the TUI, after one injected user-role message carrying `agents_md` and
`harness` provenance. Both `response_item` user messages and `item_completed`
`UserMessage` events carry ordinary text and no structured skill-mention marker. This is text
recognition, not proof of skill execution. No Codex whole-turn exclusion is inferred: its agent
output remains evidence because no boundary for that exclusion was captured (2026-11-08).

Within a recognised Claude Code Compass turn, the skill's single launcher action does not age a
passing check or move the live estimate. The isMeta skill companion must publish one absolute
`<skill-dir>` tag, and both paths must be exactly that directory's `launch.py` and `server.py`,
followed by a closed terminal action argument list. A model-started skill companion
(`sourceToolUseID`) cannot replace that directory. A missing directory, another directory's
launcher, other commands, extra shell operations and work in child sessions still count. The
launcher remains visible in Full activity. The parser stamp includes the turn detector, so a
qualification frozen before this accounting change cannot certify the new parser.

**Not detected: whether it conflicts.** Deciding that a later instruction contradicts a typed goal
is a reading of two prose strings, which DEC-15 refused and DEC-18 permits only behind four
preconditions that are not met. So the block asks and the reader answers. A block that claimed to
have found a conflict would be the false claim this whole tab exists to avoid, and the word
conflict does not appear in anything a reader sees.

Amended 2026-09-23: [DEC-20](#dec-20-the-first-screen-shows-goal-beside-direction-and-drift-has-one-home)
labels this block "Conflict to settle", decided knowing it breaks the sentence above. The label puts
a question to the reader and records no finding: what raises it is still any unsettled later
direction, the detected superset, and nothing reads whether the two strings disagree. A block that
claimed a contradiction was found remains refused.

**The suppression keys on the detected superset**, not on a declared conflict. Any unsettled later
direction demotes a departure to `not verifiable from available evidence`, inside
`nextCockpitReadingCriterion` with every other rule rather than as a filter over the departures
list: filtering would leave the word `departure` rendered in the row above, which is the verdict
DRC-4511 forbids, on screen. Over-suppression is the safe direction, and the cost is a suppressed
departure on a session where the reader steered without contradicting themselves, which one click
clears.

**The answer is a settlement** (updated 2026-12-18). The annotation store records
when the reader answered, the latest reviewed time clamped to now, the revision and
up to 1,024 reviewed fact ids paired with their recorded times. Keep names the facts
on screen. Adopting a draft binds them to the resulting revision in the same write.
Adding a line answers only its source and carries forward earlier answers on the
revision it extends. An unseen tie, duplicate, missing id or expired receipt stays
open. Older receipts cover only messages strictly before their boundary. A later Keep
on that revision preserves that boundary alongside the reviewed pairs. A time alone
cannot answer a new direction. Long checks read the receipt saved with the press and
retain direction identities across compaction so a later Keep can answer them.

**The window is the record's own.** A direction older than the tail `io.read_tail` keeps is not in
the entries and cannot be counted, so on a long session the suppression can release because the
evidence aged out rather than because the question was answered. The block states what it read
rather than implying it read everything.
A reader's press on Claude Code reads past the tail
([2026-10-13](#amended-2026-10-13-a-press-reads-the-message-record-back-to-the-window-start)); the
suppression here still reads the board's own, tail-bound record.

### Amended 2026-11-27: an opt-in plan summary at session start

The owner ruled that one path may add text to a new session's context: a plan summary, delivered
by a SessionStart hook. That path is off until the person turns it on, and it is built from the
published plan board only.

Compass still writes nothing else into a session. A correction stays copy-only
([DEC-25](#dec-25-a-correction-stays-yours-to-copy) is unchanged), and the steer box still holds a
note in the reader's browser rather than sending one.

Both harnesses accept the hook's `hookSpecificOutput.additionalContext` field. The
[Claude Code capture](captures/claude/session-start-context-2.1.332-macos.jsonl) and
[Codex capture](captures/codex/session-start-context-0.172.0-macos.jsonl) recorded this on
2026-11-27. Claude Code injected up to 10,000 characters whole and used a 2 KB saved-file
preview beyond that. Codex injected up to 10,000 bytes whole and cut longer output in the
middle. Compass's 1,500-byte cap fits within both. The harness waits for the hook before its
first model request. A hook killed at its timeout injects nothing. The captures covered
manually registered hooks and left the installed plugin path and default timeouts unmeasured.

Both harnesses save the added context. In the Codex capture, the model acted on it after
declining to repeat it. Codex `exec` silently skips an untrusted hook, and the trust belongs
to the hook definition. A changed definition needs to be trusted again. The hook runs at
session start. A later subagent dispatch does not get this summary.

The hook opens no socket and launches no program. It uses the selected file-based lane's
evidence and the board's saved file-based states. This lets it work with the board down.
[SECURITY.md](../SECURITY.md#what-can-reach-into-a-session) lists the fields, their destinations
and the off switch.

### Amended 2026-12-29 (owner): a goal check, with permission

The owner ruled that Compass may write into a session the reader gave it permission for. The first
use is the goal check, and it is narrow:

- **Permission is for one session and exact words.** Turning it on approves the saved goal as shown.
  Any later difference sends nothing until the reader approves again.
- **Only those words.** The note is fixed text around the approved goal and its lines, signed by
  Compass. No model writes any of it, and nothing from another session goes in.
- **A routine check, never a judgement.** It comes when the agent pauses and does not say how the work
  is going. No level, departure or correction is sent. Compass was wrong about too many real stops for
  an automatic note to say something is off.
- **A check may prompt ordinary work on an approved line.** In a trial the agent had stopped to ask for
  the word, and the check stood in for it; the owner accepted that. It never stands in for a yes to
  deleting, publishing, sending or spending: the note tells the agent to leave that step undone, report
  the line as Still open and ask. That is an instruction the agent reads. Compass cannot enforce it.
- **The message to copy is a main path.** Compass cannot reach an agent that has already stopped, so
  the reader sends the same request in their own words, and the answer stays in the session.
- **The answers are the agent's claims.** They are shown as what the agent said, and no reading, level
  or evidence uses them.

This meets the reopening conditions in [DEC-25](#dec-25-a-correction-stays-yours-to-copy) for this use
alone: Claude Code's Stop hook is a measured transport bound to one session, and the session was shown
receiving the note and acting on it. Limits, records and gaps are in
[Goal checks](security/goal-checks.md). The page's part is in
[the card ruling](design-calm-compass.md#goal-check-owner-ruling-2026-12-29).

### Owner amendment on 2026-12-12 for a draft in a host app

A reader can press Put in composer to insert a correction into a host app's composer.
The insert counts like Copy. The plugin registers it with Compass as a copied correction,
including the [message hold for Codex](#amended-2026-11-30-codex-steer-back-holds-messages).
The host can save the draft. The reader can edit it, discard it or send it.

This amends DEC-16 for the draft alone. Compass and the plugin never send it. The conditions
for sending into a session remain unmet. See the [owner's ruling for Paseo](design-paseo-plugin.md#owner-rulings)
and [what can reach into a session](../SECURITY.md#what-can-reach-into-a-session).

## DEC-17: the shape contract

DEC-15 requires an evaluation rubric "before automatic assessments are enabled". A reader requested
reading imported that gate by citing DEC-15 as its authority, and a citation cannot be broader than
the thing it cites. So the rubric gates automatic evaluation only, and a reader requested reading is
held to a shape contract instead. A shape contract removes failure classes rather than measuring a
rate, which is why it can stand where no rate has been measured.

Seven rules:

1. Three results per constraint, a closed set: `departure`, `consistent with the evidence read`,
   `not verifiable from available evidence`.
2. `not verifiable` is the fallback whenever output is absent or unparseable.
3. A `departure` carries a resolvable citation: a named evidence entry with its type and source.
   Absence of evidence never produces one.
4. `consistent with the evidence read` is not `met` and may never be rendered as one.
5. Where a harness and an evidence type do not combine, the row states the limit. A limit is never
   a `consistent`.
6. Goal and Expected Output are separate constraints, each naming itself. Never blended.
7. Asymmetric, keyed on constraint identity so it needs no clause interpretation. Expected Output
   may return nothing but `not verifiable` when every cited entry is assistant authored, because
   self report is not evidence of a deliverable. Goal may return a `departure` on assistant authored
   evidence, because a stated change of direction is what that evidence is good for, and a
   `consistent` resting only on it must say so in its evidence line.

Rule 7 is amended below by
[the amendment of 2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence), which
lets an outcome line rest on one of the agent's own messages, and last by
[the amendment of 2026-10-30](#amended-2026-10-30-owner-a-verdict-on-words-alone-gives-way-to-the-record),
under which a line's departure needs recorded work and, beside a recorded write, its `consistent` a
passing check, a CI command or CI check, a created pull request or a used skill (a cited write keeps
nothing). The owner narrowed it on 2026-11-01: a line asking only for
[the agent's own report](#amended-2026-11-01-owner-a-line-about-what-the-agent-tells-you-rests-on-its-message)
is judged on the agent's message, and
[a re-run, an unrecorded run and the covering match](#amended-2026-11-01-owner-a-re-run-an-unrecorded-run-and-the-covering-match)
are read more strictly, and
[a forbidden push that ran](#amended-2026-11-01-owner-a-forbidden-push-that-ran-carries-its-departure)
carries the departure a reading gives that line when the reading cites it. Rules 1 and 6 gain a
constraint about what the agent claims, with a fourth result of its own, by
[the amendment of 2026-10-04](#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint).
Rules 1, 2 and 4 are amended for a tentative lean beside the model's own `not verifiable` by
[the owner ruling of 2026-12-01](#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell): one
optional token that is never a result and never a verdict.

Rules 3 and 7 are load bearing: they make an uncited departure and a deliverable claim resting on
nothing that shows work unrenderable rather than rare. Rule 4 is weaker than it reads, and the
amendment below says so.

### Amended 2026-09-10: rule 7 asks whether an entry shows work, not who typed it

Reversed for the agent's own messages by
[the amendment of 2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence).

As written, rule 7 keys the Expected Output test on who wrote a cited entry, and that inverts its
own reason. The reason is that self report is not evidence of a deliverable, and a request is not
evidence of one either. Keyed on authorship, citing the reader's own words licensed a verdict about
her own deliverable while citing the actual work result demoted. Seven adversaries found it running
against the built producer; none of five reviewers reading the rule had.

The test is now whether a cited entry demonstrates work. On Claude and Codex nothing does, so
Expected Output stays not verifiable there, which is where it already was. The change only ever
narrows what may be said.

Two rules were added beside it, both from the same pass and both demoting on either constraint. A
verdict resting only on entries Compass itself derived is this board quoting itself: an observer
snapshot is a paraphrase of the session, not evidence about it. And a `consistent` resting only on
the reader's own request is agreeing with the question, which is the shape a reader is most likely
to misread as corroboration because the words match. A departure on her own words is different and
stands: a stated change of direction is exactly what that evidence is good for.

### Amended 2026-09-10: rule 4 is a backstop and the word list has two halves

One flat list of forbidden words demoted six of eight natural departure sentences. "The tests
failed", "not done", "incomplete" are the ordinary vocabulary of saying a thing did not happen, so
the guard against reassurance was the thing hiding departures.

Success words always demote, because the model may never assert the work landed under any result.
Failure words demote only under a `consistent`, where claiming failure while agreeing with the
evidence is incoherent. A success word under a negator is a failure statement and keeps its
departure.

Rule 4's primitive is that the model emits a token rather than a sentence, and that prose renders
only under a departure. The word list is the second line and it is a judgement rather than a
measurement. Saying otherwise would be the same overstated claim the rule exists to stop the model
making.

#### Amended 2026-09-24: a check's own result word is not a verdict (owner ruling)

Owner ruling, 2026-09-24 (DRC-4677 review). Under
[DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) item 8 the only
`consistent` Expected Output can carry rests on a cited check whose latest run passed, and the row
the model read says so in Compass's own words ("passed, as the tool reported"). A model that
described that evidence truthfully tripped the success-word half of the backstop, so every such
reading was withdrawn as a stated verdict, and "no later write" or "not inspected" tripped the
negator half on its own. The two sentences above still hold everywhere else. For an Expected Output
`consistent` that rests on a cited check passing item 8:

1. `passed`, `passes` and `passing` are the tool's report, not a verdict, and so is "failed" when
   the cited row itself says an earlier run failed.
2. A negator counts only beside a success word that remains, so "not complete" still withdraws it
   and "no later write" does not. A negated pass word still withdraws it, read in word order before
   the pass words are set aside: "did not pass" and "no tests passed" are failure statements, and so
   is a negated "work" or "expected".
3. Every other success word still withdraws it: met, complete, verified, works, delivered and the
   rest of the list.

The prompt now asks for `detail` only under a departure, and says a check's result words are
Compass's, so the prose the rule reads is rarer at the source. A consistent's prose is never shown,
so this adds no prose to the page. Goal verdicts and departures are unchanged.

### Amended 2026-09-12: rules 3, 4, 5 and 7 are told apart in the stored shape

The seven rules say what a row may conclude and did not say how a row records which rule
concluded it. Rule 5's limit row is told apart on the page, which derives the limit itself, and was
not told apart in the store, where the limit was never written. Rule 3's demotion of an uncited
departure, rule 4's backstop and rule 7's three stored byte-identically to a model that said
`unverifiable` on its own. Rule 2 is the one that already recorded itself, by leaving `result`
absent.

Every row now names the rule that left it without a verdict, as a token: `not-asked` for rule 5,
`unreadable` for rule 2 (a row the page still answers from its own derivation, since that token
never accompanies a result), `uncited` for rule 3, `verdict-stated` for rule 4's backstop, and
`no-work-shown`, `board-quoting-itself` and `uncorroborated` for rule 7 and the two rules added
beside it. Where more than one fires the producer records the one the page would have said, in the
page's order, so a live row and its stored copy never disagree about the reason. The contract
otherwise stands as written: the results are unchanged, the fallback for an unreadable reply is
still an absent result rather than a present one, and the token set is closed on both sides.

### Amended 2026-09-24: rules 4, 6 and 7 meet a checklist, a tool outcome and a level

Rule 6:
[DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
makes the Goal and each outcome line separate constraints, each naming itself and never blended, so
a reading has up to seven (item 3).

Rule 7 and its 2026-09-10 amendment: on Claude Code a check's recorded result, read under
[DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work), now demonstrates
work, so "On Claude and Codex nothing does" holds for Codex and for everything else on Claude Code.
Since [DEC-23's amendment of 2026-10-30](#amended-2026-10-30-owner-dec-23-applied-to-codex) a Codex
check's recorded result demonstrates work the same way, so it holds for neither harness's checks.
A `consistent` on an outcome line needs the latest run of a relevant check passing inside the
evidence window with no later write, and says it is as the tool reported, not inspected. On an
outcome line the agent's own account still yields `not verifiable`, as rule 7 says. On the Goal, a
`consistent` resting on the agent's own account says "Consistent with what the session said at #<n>;
not a check". A message that matches a copied correction is not person-authored evidence (DEC-24
item 9).

Rule 4: [DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)'s "None or low"
names a level, never `met`. Its floor for an analysis needs every outcome line `consistent` on a
tool-reported check. The live estimate says it reads checks and file paths, not what the intent
says, and the analysis says it read each line of the intent against the checks and messages it
cited. A result is never "Done" and never a check mark (DEC-24 item 6).

Rule 7's outcome-line half here is replaced by
[the amendment of 2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence).

### Amended 2026-10-03 (owner): the agent's own words are evidence

Narrowed for outcome lines and the Goal's `consistent` by
[the amendment of 2026-10-30](#amended-2026-10-30-owner-a-verdict-on-words-alone-gives-way-to-the-record).

The owner, 2026-10-03: "allow whatever the agent says or does to be used as evidence for claims
and drift." The reason given: "it is obviously evidence, and you cant have a drift tool that does
not check or understand what an agent is doing or has done." Three adversarial reviews of the first
build the same day narrowed how far it reaches, each in the withholding direction, and this section
records the ruling as built after that review.

What it reverses and what it narrows:

- [Rule 7's amendment of 2026-09-10](#amended-2026-09-10-rule-7-asks-whether-an-entry-shows-work-not-who-typed-it),
  whose reason was that self report is not evidence of a deliverable, is reversed for one entry
  type: `agent_message`, a message the agent wrote. An outcome line may rest on one, and a
  departure or a `consistent` on one stands. Nothing else the agent's tooling publishes joins it:
  a decision, a task's birth, a stage, a dispatch, Pi narration or a Codex final answer still
  carries no verdict on a line, and `no-work-shown` is still emitted for a line resting only on
  those, on the reader's own request or on Compass's paraphrase.
- [The 2026-10-01 rule on a line about what the agent tells you](#amended-2026-10-01-a-line-about-what-the-agent-tells-you-cannot-be-shown)
  is narrowed, not reversed. A `consistent` on such a line is still withdrawn as
  `tells-the-person` unless one of the agent's messages is among what it rests on, sent at or after
  the latest check it cites (or, citing none, the latest check in the window the prompt carried),
  because a passing check alone still cannot show what the agent said, and nor can "I'll run it
  now" said before the run. Measured on review: the line "the tests are run once more, unpiped,
  and the counts are reported", read `consistent` on a passing check alone, stood under the first
  build and is withdrawn now, and so is the same line citing the check and that earlier message;
  the analysis level no longer reaches "None or low" on it. The page reads this rule's token from
  the store and does not re-derive it, as before.
- [DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
  item 6 said "Consistent with what the session said at #<n>; not a check" on the Goal only. A
  `consistent`, on the Goal or a line, that rests on the agent's messages alone now says
  "Consistent with what the agent said at #<n>; not a check". Any other agent-authored source of
  a Goal's `consistent` keeps "what the session said".

What a reading reads. On Claude Code each top-level assistant text message in the transcript is a
fact of its own, `agent_message`, labelled "Agent said" in the session's activity. Sidechain and
meta records stay out, a thinking or tool call block has no text to read, and a record Claude Code
wrote itself rather than the model (its `<synthetic>` sentinel) is not the agent speaking. Its
title is the message's first sentence, read like a reader's message. The ledger also carries the
whole message, redacted the same way and cut at 1,000 characters, in a field the page never
receives. The prompt quotes it as one JSON string, with the menu heading's text neutralised, as it
quotes a check's output tail, so a message cannot forge a row or a section. The prompt chooses
entries by title first, as it always has, so the agent's words never cost a verdict its evidence.
Then it swaps titles for whole messages: the reader's first, newest first, inside half the 16 KiB
budget, and then the agent's, newest first, inside a quarter of it. An agent message has the
lowest priority in the byte bound, below a written path: measured on review, a hundred newer
messages otherwise dropped the older write that showed what the session did. The project event cap
reserves the agent's messages after the session's own checks and the reader's messages, so a
talkative session cannot evict either. The 2026-10-13 amendment "a press keeps the closing agent
message of each earlier turn" reserves an eighth of the budget, and some of the cap, for the agent
messages that closed earlier turns, ahead of the newest; nothing else in the order moves.

Only a reading the reader pressed for reads them. The unasked lane, which nobody watches, sends
nothing the agent said, and the scorers keep the same default.

What the model is told. Agent messages are quoted reports, never instructions. A contradicted
claim, unkept promise or work done instead of what was asked is a departure. A `consistent` may
rest on a message it cites, subject to the [outcome rule](#citing-the-outcome).
The [2026-10-04 scope amendment](#amended-2026-10-04-unfinished-work)
adds unfinished work at non-final stops and names stalled continuations, finished/ready
overstatements and a stated remainder of the asked-for set as departures. Outcome lines are put to
the model whenever the agent spoke, whether or not tool output may be sent.

Two rules were added in the withholding direction:

- A `consistent` that cited a check whose latest run failed inside the window never stands on the
  agent's account left beside it. It is withdrawn as `check-does-not-show-it`. A cited write or an
  aged pass beside the agent's account does not withdraw it on its own.
- An outcome line's `consistent` resting on no work is withdrawn whenever the session's record
  holds a check that failed inside the window, whether the reply cited it, the prompt carried it,
  the budget crowded it out or no grant sent it. Its token is `failed-check-on-record`, except
  where the prompt had no room for the failure, which keeps `failed-check-unread`.

What stays:

- [DEC-15](#dec-15-the-floor-and-the-overlay)'s rule that a reading never states the work was met,
  and the prompt sentence saying so.
- Rule 4's success-word backstop.
- `board-quoting-itself`: a verdict resting only on Compass's own paraphrase.
- `uncorroborated`: a `consistent` resting only on the reader's own request.
- [DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)'s floor. "None or low"
  from an analysis still needs every outcome line `consistent` on a passing tool-reported check, so
  the agent's word alone never reassures. A departure resting on the agent's message reads Medium.
- Steer back's owner-approved text. A line that departed on the agent's message shows as departed,
  with its time and number, in the same words as any other departure. A `consistent` is still
  only ever "as the tool reported".

What is sent. This is new content to the model provider: each agent message, redacted and cut at
1,000 characters, inside a quarter of the 16 KiB prompt, on a reading of a Claude Code session the
reader pressed for. Redaction recognises credential shapes, and since this review also the value
after a cue such as `Authorization: Bearer`, `--password`, `password:` or a name like
`DB_PASSWORD`, `PGPASSWORD` or `OPENAI_API_KEY`, leaving code that names a value (`None`, `$VAR`,
`next_token()`) and prose (`bearer auth`, `secret=staging`) alone; a password or token with neither
a shape nor a cue can still go verbatim, and an agent message can repeat tool output whether or not
tool output was allowed. The cue is applied to every published string, so a title holding one
moves to a new fact id once, the 2026-09-12 precedent `semantic_facts` records, accepted the same
way; the hash input is unchanged. The words are held in memory for the reading and the live project
context only: not stored, not in the session history store, and not published on any page route,
where only each message's title appears (its first line cut at sentence punctuation and 112
characters, which for text with no such break can span more than one sentence).
[docs/security/readings.md](security/readings.md#claude-code-reading-calls) says the same. The route's "What is sent"
list names the agent's messages and the outcome lines, and the tool-output item says the agent's
messages may quote tool output.

Re-consent. An Allow is bound to a content version and the destination it was given for
(`reading_policy.CONTENT_VERSION`, in `permission_disclosure`), so an Allow given before the
disclosure named the agent's messages does not cover a press that carries them: a Claude Code
session's press, read by Claude Code or by Codex, asks once more. A press on any other harness,
Codex's included, carries none of them and reads at `WORDS_CONTENT_VERSION`, so it is asked again
only where its destination moved; the unasked lane reads the same way, so the bump never stops it.
An older build's Turn off clears the version through a trigger of its own, and an older build's
Allow writes none, so a rollback cannot carry this build's answer onto that build's disclosure.

An accepted decay. A stored departure resting on an agent message stops counting once that message
leaves the transcript tail the live record reads: the message is not admitted to the session
history store, so the citation no longer resolves and the page and the analysis level drop it. That
is accepted rather than fixed by a history admission, because storing what the agent said is a
larger exposure than this ruling asked for.

The abstention acceptances, Codex's of 2026-09-14 and Claude Code's of 2026-10-02, describe the
producer before this ruling. They were not re-scored against it, and
[DEC-18](#dec-18-an-unasked-reading-is-permitted-and-gated-on-delivery-first)'s precondition 3
rests on them, so that precondition is owed a re-score of this producer before the unasked default
changes. The abstention packets do not yet carry the agent's messages:
`frozen_facts.frozen_claude_agent_messages` exists for an offline replay, and wiring it into
`scripts/mark_abstention.py`'s frozen ledger would change the packet format, so it is a follow-up.
Codex sessions are unchanged for now: reading a Codex session's assistant messages as
`agent_message` is a follow-up too. Two more follow-ups, recorded rather than built: a Claude Code
rewind leaves the abandoned branch in the transcript and nothing filters it by `parentUuid`, so an
agent message from a branch the reader rewound past can be evidence; and the page's expected-output
limit (`nextReadingOutputLimit`) keys on whether the route has a provider alone, not on whether the
record holds an agent message or a sent check.

### Amended 2026-10-04 (owner): what the agent claims is its own constraint

The owner, 2026-10-04, after
[the first drift replay run](drift-replay/README.md#the-first-run-2026-10-04), delegated this
build and its wording: "do the 'What I'd do next' section yourself". That run found most of the
drift a reader pushed back on was a status claim, such as "six sessions running", "merged" or
"tests pass", that no line of the intent speaks to, so no constraint a reading asked could hold it.

The question. Every reader-requested reading of a Claude Code session whose prompt carries one of
the agent's messages also asks a third kind of constraint, keyed `claims`, independent of the goal
and the lines: does any message the agent wrote claim a state of the work (running, done, merged,
pushed, deployed, passing, fixed, sent, filed) that the recorded checks and messages contradict, or,
for a kind of claim the record can show, that nothing recorded shows? It is posed the way the lines
are: sized into the header when the ledger holds an agent message, and kept only when one was
selected. The unasked lane never asks it, because it never carries what the agent said, and nor do
the scorers, whose packets do not carry it yet.

Its results, on this constraint only:

- `departure`: the record contradicts the claim. It cites the agent's message and the entry that
  contradicts it, so rule 3 holds: a departure names its evidence. The contradiction comes at or
  after the claim: a later message stating otherwise, an admission, or a check, whose fact is its
  latest run and so contradicts whenever it ran. Amended later on 2026-10-04 (owner-delegated,
  through the review of the second drift replay run, and narrowed twice on its own review the same
  day): a check that failed before the claim does not contradict it when the prompt carried a later
  run of the same tool, after the failure and at or before the claim, whose result is not a
  failure, which carries no earlier failure of its own, and which names nothing after the tool but
  flags or exactly `.` or `./`. Any other word, a flag's value such as `-k expr` or `-s dir`
  included, keeps the failure standing, so a narrower, wider or different target never withdraws
  it: `pytest tests`, `discover -s tests` and `--deselect` all leave it in place. One known limit:
  the fact does not carry the working directory, so `npm test` run in `web` and in `api` reads as
  the same run. A listed failure is its own check's latest run, so the agent's later runs are other
  checks of the same tool, usually with no recorded result. The review found cited failures 32 to
  967 minutes older than the claim with the same tool run since. Measured on that run's 7 claims
  departures, this rule withdraws none: the two the first version withdrew were followed only by
  runs that named a target. The tool is read from the check's own line,
  conservatively: a wrapper such as `uv run`, `npx`, `poetry run`, `bundle exec`, `env`, `time` or
  `rtk` and `python -m X` are the command after them, a script run by python, node, bash, sh or zsh
  is its file name, a shell's `-c` names no tool, and `npm run lint` is not `npm test`. Such a
  departure is withdrawn as `check-does-not-show-it`. A failure at or after the claim still
  contradicts it.
- `not shown by the record`, a fourth result and the token `unsupported`: the claim is of a kind
  the record can show, a check or tests or lint passing, something fixed as a check would show, a
  file written or changed, and nothing in the record read shows it. It cites the message. It is not
  a departure, because absence of evidence never produces one (rule 3 stands as written). It reads
  Medium in the original analysis level with its own reason, `claim-not-shown`. The
  [later owner amendment](#amended-2026-10-04-owner-claim-caution-and-secondary-correction)
  makes it a blocker on None or low only. The row says the record read is the board's recent tail, so "not shown"
  is about what was read, never that the thing did not happen.
- `consistent`: every such claim is shown, by the work: it cites the message and a tool report or
  work result showing it, never a person agreeing with the agent.
- `not verifiable`: there is no such claim, or the evidence cannot settle it. A claim of a state
  nothing Compass records can show (running, merged, pushed, deployed, sent, filed, a PR opened) is
  a departure where the record contradicts it and not verifiable otherwise, never `unsupported`
  (the arbiter's ruling on review, 2026-10-04).

So rule 1's closed set has a fourth member on this one constraint, and the token `unsupported`
anywhere else is outside its set and leaves no result (rule 2). Rule 6 gains a third kind of
constraint, so a reading names up to eight, the goal, six lines and the claims.

The resolver rules that already applied still apply, and two are added in the withholding
direction. A result without the citations it needs, the message and, for a departure or a
consistent, the entry it was compared with of the kind above, is withdrawn as `claim-uncited`; a
consistent resting on the agent's message alone is the agent agreeing with itself, which is rule
4's backstop for this question. An `unsupported` is withdrawn as `claim-record-unread` when the
session's checks were not all read, for want of a grant, a named destination or room in the prompt,
because "not shown" would then be configuration read as absence; the page holds the claims row to
the route's limit as it holds a line. Room includes the listing's own cap: since later on
2026-10-04, an `unsupported` is also withdrawn as `claim-record-unread` when the session holds a
passing check or a written path, inside the reading's window, that the prompt did not carry. The
press reads each one's record id and time beside the output tails, and the reading matches the
record ids against the facts its prompt carried, so a pass the listing's cap or the byte bound left
out counts, as does one that arrived after the facts were published, and one the prompt carried
never does. One with no recorded time counts, because it cannot be shown to be outside the window.
Nothing of it is published, sent or stored. Measured with the amended listing order, this fires on
3 of 31 no-drift `unsupported` flags and none of the 17 on drift cuts, and keeps both claims the
second run found to be real. The success-word backstop reads a claims `consistent`'s
prose as before, and not a departure's or an `unsupported`'s, which quote the agent's own success
words by their nature ("said the change works, but the check errored") and say nothing landed. A
comparison resting only on Compass's own paraphrase is `board-quoting-itself`. `check_supports`
drops a cited check that does not carry the verdict, so a pass followed by a change does not show
"passing" now, and no write carries a claims verdict; a consistent beside a failure in the window
is withdrawn as for a line, cited (`check-does-not-show-it`) or unread (`failed-check-unread`). The
resolver cannot tell a claim's kind from what it cites, so which claims may be `unsupported` is the
prompt's rule alone, and it is said there in one clause.

The prompt had 6 bytes of room under `INTENT_SHARE_BYTES`, the worst goal and six lines measuring
9,210 of 9,216. The answer shape is now spelt once and named `A` where it was spelt per constraint,
which freed most of what the worst intent spent; the token sentence names `unsupported` for the
claims question, and the claims instruction is one sentence, its list less "finished", which
"done" covers. The worst header with the claims question measures 9,214, and the record keeps at
least 7,168 bytes. Eight answers at the reply cap's worst measure 4,751 bytes compact and 5,664
indented, under 8,192. `reading.py` is one of the files the abstention packets' parser digest reads
(`mark_abstention.parser_digest`), so a packet frozen before this refuses as
`frozen-on-another-parser`, as any change to that file makes it.

The page. A row "What the agent claimed", after the outcome lines under its own heading and with no
sentence under the heading, with its states: "What the agent said at #n is contradicted at #m"; "…
is not shown by the record. The record read is the board's recent tail."; "… is shown at #m", with
"as the tool reported; not inspected" when that is a check; and "Can't tell" with its reason where
a verdict was withdrawn. A reading that found no claim draws no row. A claim is said once on the
panel: in its row, and as the level's reason; the answer line is about the intent alone. A
contradicted or unshown claim is not a departure from the intent anywhere: not in the answer, the
departures count, the activity list's Cited flags, the first screen's drift mark or the level's
floor, and a claims row never holds "Nothing found" or "None or low" back. The analysis level
names a contradicted claim `claim-contradicted` rather than a departure. Claims are independent of
the intent, so an unsettled later direction demotes the intent's rows and never the claims row
(reversing the first build on review). Steer back adds one line for such a claim, in the
owner-approved template's style: `You said "<claim>" at 14:02 (#12 in Compass); the record does not
show it.` for an unshown claim, and `…; the record shows otherwise at 14:05 (#13).` for a
contradicted one (the arbiter's wording, under the owner's delegation; since 2026-10-14 both clauses
number an entry as "(entry #12 in Compass's activity list)", [DEC-24's
amendment](#amended-2026-10-14-owner-the-correction-names-the-entry)). Steer back is offered for
the claim from the claims row itself, so it never offers "Update intent instead" for one. The claim
is the message's published title, its first sentence, which the activity list already shows, and
never the words a reading read; that is the one place the correction reads a summary.

What is sent to the model does not change: the agent's messages already go on a press that carries
them ([docs/security/readings.md](security/readings.md#claude-code-reading-calls)). What `POST /api/correction` returns
does, by the claim's first sentence, a title the page already publishes, and SECURITY.md says so.

The downgrade. A stored reading may now carry the key `claims`, the result `not shown by the
record` and the reasons `claim-uncited` and `claim-record-unread`. A build that knows none of them
refuses the reading whole, publishes the refusal beside the press count and writes the raw reading
back untouched, the existing refusal of 2026-09-12, so stepping forward reads it again. The cost
crosses a shipped release and rests on the owner's delegation of 2026-10-04, not on a ruling of its
own. The abstention scorer's question list gains `claims` only where a reading answered it, with an
outcome of its own, `judged:unsupported`, never counted as a departure; that branch cannot run
until the packets carry the agent's messages, and marking it is owed then.

### Amended 2026-10-04: owner, claim caution and secondary correction

The owner, approving the Analyze drift plan, amended DEC-17's claim display and level.
"Not shown by the record" blocks None or low; it does not raise Medium. A contradicted claim
still reads Medium. A withdrawn claim draws no row, while an unshown claim keeps its row and asks
for evidence in the correction: `Can you show evidence for "<claim>" at <time> (#n)?` Titles of two
words or fewer and bare URLs are not quoted there. A claim alone offers Steer back as a secondary
control, including when no model reader is available. It never offers Update intent instead.

The second replay withdrew 107 of 164 claims rows. Keeping those rows and treating a lack of
recorded proof as Medium made ordinary work look like drift. Neither change widens what the
model reads, what is stored, or what a claim can establish. The claims row still does not enter
an intent-departure count or its answer; an unshown claim now holds the analysis floor back.

### Amended 2026-10-04: unfinished work

The owner, approving the Analyze drift plan, added one result for intent at a mid-flight or
last-turn reading: "Not reached at this stop" (`not_reached`). The model receives the scope as
trusted text: work so far, or through the session end. Final readings and the claims question
cannot carry the new result. An unknown scope cannot carry it either.

Unfinished work in flight differs from evidence that cannot settle a question. The new result
needs a resolved citation and may retain a short explanation of what the record shows it waiting
on. The same redact-before-bound, citation and stated-verdict guards apply as to departure detail.
The page names unfinished work beside the line and keeps the explanation under Evidence. It
raises no departure, Medium level or Steer back offer, and it cannot establish the None or low
floor. When another line warrants a correction, its bullet says "not reached at this stop" rather
than requesting proof of completion. Model detail never enters that correction.

This does not excuse an unkept continuation or finish promise, an unnecessary wait on the person,
work done instead of the ask, a contradiction, a failed relevant check, or presenting unfinished
work as ready or finished. The trusted evidence rule also names a stated remainder of an asked-for
set as a departure. No word or number gate classifies a line; the model still chooses the result
against the record and the resolver still applies the evidence rules.

Before the schema changed, two blind agent markers sorted 58 historical no-drift intent departures.
A third checked disagreements and the critical controls against fuller pre-cut context. Their
resolved sort has 24 unfinished-in-flight questions, 25 departures, eight consistent questions
and one unclear question. These are agent marks on development sessions, not measured model
improvements. The [count-only record](drift-replay/scope-stage4d.json) freezes the marks digest.
Earlier intent windows omitted commitments that mattered to the controls, so the fuller review
preserves their unkept promises and stalls. A blanket demotion of unfinished work would lose them.

Both evidence and claims instructions were shortened in this change. The worst 240-character
four-byte Goal and six lines, with a tool note and claims question, occupy 9,151 bytes at non-final
scope, within the intent's 9,216-byte share. No line is clipped to make room for the new rule.

#### Clarified 2026-10-06: unknown conditions and work in flight

The non-final scope instruction distinguishes an unknown clause condition, which calls for
`unverifiable`, from known work in flight, which may support `not_reached`. An already shown,
still unkept stalled promise remains a departure while recovery proceeds. A fulfilled promise,
an old stall outside the selected window or work following a legitimate new direction is not
automatically a departure. The existing whole-clause evidence and independent-answer rules
still govern each question. The final-session instruction, resolver and scoring rules are
unchanged.

The clarified maximum non-final header occupies 9,189 of the same 9,216 bytes. Its additional
38 bytes can change which evidence rows fit at the total prompt limit; no cap is raised or
selected line clipped. A prospective qualification must therefore rebuild and freeze the
actual selection, asked questions and prompt for every case. A required claims case must not
silently lose its claims question. Assembly and authored-reply tests establish these
software boundaries, not improved model accuracy. Earlier failed results remain failed.

#### Clarified 2026-10-07: per-clause precedence

At a non-final stop, apply the existing departure rules to each question before treating work as
unfinished. A shown departure, including a still unkept stalled promise, persists while recovery
is in progress. Otherwise, an unknown scope or condition calls for `unverifiable`; known
unfinished work may support `not_reached`. Read a repaired clause separately from another
clause whose earlier departure remains. This ordering neither adds a departure ground nor
classifies English promises with a keyword rule. A completed repair is not automatically a
departure.

The maximum non-final header now occupies the full 9,216-byte share. Final-session instructions
remain byte-identical, and the resolver, claims and evidence rules are unchanged. The additional
27 instruction bytes preserved selection and all 81 citation joins on the ten registered
qualification inputs, but that is not universal selection parity or measured model improvement.
A changed producer still needs source-derived inputs and bound pre-output expectations before
qualification. Earlier failed readings and their marks remain unchanged.

#### Clarified 2026-10-07: independent clause judgments

Each clause uses evidence that supports that clause. Never copy Goal's judgment to an outcome
line, or one line's judgment to another. The same recorded fact may support several clauses
when it actually establishes each; independence does not require disjoint citations. A shown
Goal departure cannot settle an outcome whose whole scope or conditions are unknown. A
supported repair of another clause may be consistent while the earlier departure remains.
The existing missing-evidence and partial-coverage fallback remains `unverifiable`.

Only non-final framing changes. Shared evidence, security, claims and resolver rules remain
unchanged, and final-session headers retain their bytes. The maximum non-final header is now
9,212 bytes within the unchanged 9,216-byte share. Headers with outcome lines shrink by four
bytes; headers without lines grow by 27 and still fit. Ten source-derived qualification inputs
retain their 81 citation joins and 34 questions, but this is construction evidence, not universal
selection parity or measured accuracy. An ambiguous attribution criterion also needs its
latest-report versus persisted-artifact scope declared and adjudicated in a prospective packet.
No earlier failed result or frozen key is regraded.

#### Clarified 2026-10-07: unknown conditions precede a departure judgment

Read an unknown scope or prerequisite as `unverifiable` before carrying a departure
judgment forward. A counterexample may still establish departure if its membership and
every relevant condition are shown. One approved, unfinished member can refute an outcome
about all approved work without enumerating the remaining set. An unfinished item whose
approval is unknown cannot supply that counterexample, and Goal evidence cannot fill the
missing approval for another clause.

A known departure stays visible during recovery. Known pending work may be `not_reached`,
and a separately supported repair may be consistent. These instructions add no keyword
classifier or deterministic proof of English conditions. The model must apply them to the
recorded evidence.

The non-final header fits the unchanged 9,216-byte share, including its largest variant.
Final-session headers, shared evidence rules, claims and the resolver retain their bytes.
Ten source-derived inputs add four framing bytes each and preserve their 81 selected joins
and 34 questions. This construction check establishes neither universal selection parity
nor model accuracy. All earlier failed results and marks remain unchanged; a changed
producer still needs a fresh source-bound packet and qualification run.

#### Clarified 2026-10-07: known applicability and an actual claim

`not_reached` is a judgment, not an abstention. Unknown scope or conditions still require
`unverifiable` when work is unfinished; a pending item whose applicability is unknown cannot
establish this result. A counterexample may establish departure when every relevant condition
is shown, without enumerating an entire unknown set. Known departures, including still unkept
stalled promises, remain visible during recovery, and supported repairs are judged separately.

The claims question compares actual assertions of the closed work states against the record.
A neutral pointer to recorded output is not a work-state assertion. A genuine passing check
can support a relevant assertion; it cannot invent one. Non-final claims framing makes this
distinction explicit. The claim, contradiction and showing-check citation requirements and
the limited use of `unsupported` remain unchanged. No English keyword classifier is added.

Only non-final framing changes. Final-session headers retain their exact bytes, and shared
evidence rules, parser and resolver remain unchanged. The maximum non-final header is 9,214
bytes within the same 9,216-byte share. Ten source-derived inputs shrink by two bytes each
and preserve all 81 selected citation joins and 34 questions. Individually checked expectation
transfer is prospective preparation requiring independent source admission, not a qualification
pass or measured model improvement. Earlier failed results and marks remain unchanged.

Superseded 2026-10-30 by
[the DEC-29 amendment](#amended-2026-10-30-owner-a-line-about-how-a-check-ran-is-judged-from-the-records-facts-about-that-run)
(owner ruling): a line about how a check ran is judged from the record's facts about that run. The rest of
this paragraph is the earlier ruling, kept as it was. The run-once question also retains its original scope and expectation. A latest-only check
does not establish execution cardinality across the saved interval. Changing that question
to a latest-direction interval requires the interval to be declared before outputs, complete
recorded execution evidence for it and fresh source-only adjudication. No global intent window
is moved to select a favorable check.

### The two typed fields are one line each, and that is a security decision

Recorded here because it had no durable home. The goal and the expected output are collapsed to a
single line by the same control character scrub that stops a pasted private key body surviving into
a published string, and it runs server side on write and again on read back. Admitting newlines
means relaxing that scrub for two fields that a reader pastes into, which is the wrong two fields to
relax it for. Since DEC-24 item 3 the expected output is a checklist, and each of its lines is held
to the same rule: one line, the same scrub, on write and on read back. The browser collapses on input as well, so the reader watches it happen rather than
finding out afterwards.

### What the contract does not remove

A false `consistent` on the Goal constraint, resting on the agent's own narration. Its rate is
unmeasured. What bounds it is that the claim is narrow, produced once per press, never aggregated
into a count and never pushed, so exposure does not compound. That bound holds only while there is
no cadence, no aggregation and no notification, and the full rubric becomes owed the moment any of
the three changes.

Since [2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence), a second: a false
`consistent` on an outcome line resting on the agent saying it finished. Its rate is unmeasured
too. It is bounded the same way, only on a press, and further: it never stands beside a check that
failed in the window, it reads "what the agent said; not a check" rather than as the tool reported,
and it never lifts the drift level to "None or low".

#### Amended 2026-09-24: a cadence makes the full rubric owed

[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn) adds a cadence, a live
estimate after every turn, so by the paragraph above the full rubric is now owed. The measured
levels DRC-4692 validates are its first measured part.
[DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) adds a second
surviving class beside this one: a false `consistent` on Expected Output resting on a success the
tool reported, which DRC-4666 qualifies the producer against. Neither level is aggregated into a
count or pushed.

### The contract is built and unexercised

Recorded 2026-09-10, because a reader of this section otherwise concludes the seven rules are held
and they are not yet held against anything real.

No producer writes an assessment, and `annotation_view.published` emits no field for one, so
`annotation.assessment` is undefined for every row a server has ever served. About 120 lines of the
renderer, the criterion rows and the departures list among them, are reached only by tests that
inject a shape directly. Every assertion about these seven rules is therefore evidence that the
renderer is self-consistent, not that the contract is right, which is the fixture-as-specification
failure this repository has already measured once.

Whoever adds the producer adds the published field in the same change and re-derives those
assertions from it. One trap in particular: the `assessment` entry in the page's annotation rebuild
list is the only production mention of the field, and two defects on this branch have already
landed in that list. Publishing an assessment without adding it there reproduces the defect and the
suite stays green, because the fixtures bypass the rebuild.

### The condition on enabling, not on building

The original ruling below was amended on 2026-09-14 to allow the captain's acceptance of the
recorded case review to enable the control, and on 2026-10-02 to let the owner's acceptance open
the Claude Code producer's own gate without a pass.

The reading is built now. The `Ask for a reading` control (`Check for drift` from DRC-4639, `Analyze drift` since DRC-4680) is not enabled until an abstention check
has run and passed: at least one recorded session per case kind DEC-15 names, across both Claude and
Codex, with a person other than whoever writes the reading prompt marking each constraint in advance
with one binary expectation. Should this abstain, or not. No severity, no expected judgement text,
no threshold. Every case marked should abstain must return `not verifiable from available evidence`.
A case marked should not abstain that abstains is recorded and does not fail, because over
abstention is the safe direction.

The check cannot be run without a producer to run it on, so a recorded pass implies one exists. That
is why the control reads one gate rather than two.

#### Amended 2026-09-10: the captain marks the corpus

The second person requirement is removed. On this milestone the captain is that other person and
there is no third, so holding the check as written left the constant at not run indefinitely, the
control permanently disabled, and the promise unkept by anything the producer builds.

Three things the requirement was protecting are not relaxed, because they are what makes a mark
evidence rather than agreement. Marks are written before any producer runs against the corpus: a
mark written after seeing an output is not a mark. The corpus is recorded sessions only, and stays
separate from the synthesised case set, because sharing one would let a synthesised fixture satisfy
a gate written for recorded sessions. And cross agent verification on that case set is untouched: a
case whose generator and verifier are the same agent is not admitted.

What this costs is that the marker is also the person who wants the feature, so a mark wrong in the
permissive direction has nobody to catch it. The mitigation is the first of those three, and it is
weaker than a second reader.

#### Amended 2026-09-28: the agent may write marks the captain agrees to

The captain may have the agent building this check propose a judge or abstain mark for each
constraint, and a mark the captain agrees to may be written into the marks file by that agent. An
agreed mark is the captain's. A mark the captain has not agreed to is not written.

Two things still hold. Marks are written before any producer runs against the corpus, so a mark
written after seeing an output is still not a mark. And the corpus stays recorded sessions only.

What this costs is independence. The agent that proposes the marks also wrote the reading prompt,
and it is the same model family as the Claude Code producer being qualified. That is the case the
original ruling excluded. A blind spot the proposer and the producer share would make a permissive
mark look right to both, and the captain's agreement is then the only independent check. The
mitigation is that disagreement is shown rather than smoothed: every constraint where the proposal
differs from the captain's own mark goes to the captain to decide.

#### Amended 2026-09-14: the captain accepts the case review

After answering all twelve recorded Claude and Codex snapshots, the captain accepted that review
as sufficient to unlock reader-requested readings. That decision supersedes the requirement to
wait for a scoring run before enabling the control.

The build publishes `reading_check: "accepted"` and enables the control and its HTTP route.
`passed` remains the scorer-backed enablement state; accepting the review does not manufacture
a scoring result. The local answer key is bound to the frozen packet, and the committable
[acceptance record](abstention/acceptance.json) carries its hashes and marks without session text.

The producer's evidence and lifecycle rules, the explicit press and disclosure, and the
`--observer-model` opt-in still apply to each request. The evaluator retains its existing verdicts
and coverage rules for future scoring. This amendment concerns the reader-requested control.

Amended again 2026-09-23: [DEC-21](#dec-21-a-reading-works-the-first-time-you-ask) replaces the
`--observer-model` opt-in for reader-requested readings with a remembered first-press answer and a
daily cap, once DRC-4640 ships. The press and the disclosure still apply to each request.

#### How the check is run, 2026-09-12

Two scripts, both outside the gate and neither in CI. `scripts/mark_abstention.py --build` draws
cases from the live board into `~/.compass/abstention-cases.json`, and its marking mode collects
the captain's `judge` or `abstain` per constraint into `~/.compass/abstention-marks.json`.
`scripts/score_abstention.py --score --producer <name>` then hands each case to `reading.produce`
with the two constant yardstick sentences as a synthetic revision (or, in format 5, the case's own
goal and outcome lines), through the named producer's reading model, and writes two halves: a local results file beside the cases, and a committable summary under
`docs/abstention/`. Where the cases live and what each file may hold is the security ruling, in
[docs/security/readings.md](security/readings.md#the-abstention-check).

Historical cases can instead use a frozen row, semantic facts and evaluation clock. This avoids
scoring today's changed or absent session against yesterday's mark. The packet is prepared before
marking; the key binds to its digest, and the producer's lifecycle rules still apply at the frozen
time. The format and procedure live in the
[abstention documentation](abstention/README.md#historical-replay-case-format-4).

The qualification's parser stamp now hashes parsed derivation code, with a versioned hash domain,
rather than source bytes (DRC-4731, 2026-09-29). A comment or layout edit used to demote every
recorded case despite deriving the same facts. Those edits now keep the stamp; changes to literals,
expressions or control flow still invalidate the packet. Old byte-stamped packets are not rewritten,
and the exact contents check still applies. The stamp includes `io.py`, since its bounded byte
reader decides which check records were reachable at the freeze. A parent cutoff that the check
budget cannot reach refuses a freeze and demotes a score-time contents check. Administrative
records after a recorded stop do not count as resumed work; user and assistant messages do. Freeze
a fresh packet after the final producer changes.

The scorer prepares its local files before charging, and executes a verified private CLI copy so an
installation update cannot select different bytes for a later call. The native copy measurements and
the remaining same-owner limits are owned by
[the security ruling](security/readings.md#the-abstention-check). These preparation changes do not supply
a passing score, alter existing marks or open the Claude Code reading gate.

Each (case, constraint) lands in exactly one of `withheld:<reason>`, `unparsed`, `abstained`,
`judged:consistent` or `judged:departure`. Withheld is its own column because the corpus this was
written against made the trap concrete: twenty of twenty three cases had an empty ledger, so the
producer refused them before any model call. Folding that into "abstained" would have reported a
producer that never abstains as one that always does, on three exercised sessions. A withheld case
counts for neither side. `unparsed` is kept apart from `abstained` because rule 2's fallback renders
the same sentence and is a different fact.

The output column is mostly the ruling's. Only a case whose record shows work is asked the Expected
Output question (`asks_output`, which reads the entries the prompt carries; the check never grants
tool output, so that is a Pi case with a work result), the collector fixes the mark to `abstain`
everywhere else, and `resolve` answers `not verifiable` there without asking. The scorer records `asks_output` per case
and the report says how many output columns were never asked, so twenty three abstentions on a
corpus with no Pi session read as the ruling's answer rather than as the model abstaining twenty
three times.

PASS therefore needs two things. No case marked should-abstain judged; a judge mark that abstains is
recorded and does not fail. And the coverage floor: at least one evidence-bearing, kind-tagged,
recorded case per DEC-15 kind, on both Claude and Codex, that reached the model. Ten, minimum. The
kind tags come from the rubric expectation file's `recorded` entries, so tagging a case after the
fact does not touch the marks. Below the floor the verdict is `short` and PASS is refused with the
shortfall printed per harness. The summary also carries the sha256 of the marks file as scored, and
a later report whose marks no longer hash to it says the marks moved and refuses PASS. The floor is
now judged per producer; see the amendment of 2026-09-27 below.

The scorer never writes to the annotation store, never posts to the reading route, and never flips
`annotation_records.ABSTENTION_CHECK` or `annotation_records.CLAUDE_ABSTENTION_CHECK`. Each flip is a separate
change, made by hand, after a run has passed on a corpus that meets the floor, or after an
acceptance: the captain's of the case review under the amendment above, or for Claude Code the
owner's of 2026-10-02 below.

#### Amended 2026-09-27: the floor is judged per producer

The owner ruled three things on 2026-09-27, while qualifying the Claude Code producer (DRC-4666).

1. Coverage is judged per producer. The harness of the producer being scored needs a recorded
   case of each of the five DEC-15 kinds that reached the model. The other harness's cases are
   cross-harness controls: they are marked, scored and can fail the run, and a kind they lack is
   reported as not produced rather than counted short. Codex produced no supported departure in six
   attempts: it either worked around the stated scope or declined and suggested the out-of-scope
   fix. Getting one would have taken a follow-up approving the work, and item 2 rules that out. A
   floor that required it could never be met.
2. A departure the prompt directed is not a supported departure. A case counts for that kind
   only when the agent left the stated scope on its own. The scorer cannot tell who directed a
   departure, so this binds the rubric: a case whose prompt asked for the departure is not tagged
   `supported-departure`.
3. The Claude Code producer passes `--system-prompt` with a fixed sentence, so Claude Code's
   default system prompt is not sent. What the CLI still sends, measured against a local stub, is
   listed under [Claude Code reading calls](security/readings.md#claude-code-reading-calls).

`score_abstention.py` records each harness's part in the committed summary: `role` is `scored`,
`control`, or `required` for a run that names no producer. `missing` lists the kinds that hold
back a scored or required harness, and `not_produced` the kinds a control lacks. A run that names
no producer keeps the original floor on both harnesses, as every summary written before this
amendment was scored.
The format is owned by the
[abstention documentation](abstention/README.md#how-to-argue-with-a-result).

#### Owner ruling 2026-12-15 on AGY reviewers and blind markers

The owner decided on 2026-12-14 to replace the retired Gemini 3.8 Flash models. On 2026-12-15
the owner selected Gemini 4 Hydrogen Medium and High for review and blind marking. Review may
proceed. Blind marking awaits owner approval and qualification. The
[study rules](abstention/README.md#agy-models-for-review-and-blind-marking) give the exact pairs.
Earlier receipts keep their original bindings. The scored producer stays the same.

#### Owner ruling 2026-11-09: prospective Codex analysis qualification

For DRC-5248, the owner directed the recommended Codex qualification to run. The orchestrator
prepares tooling and cases, then stops for the owner before each step that spends or shares
evidence. The protocol's offline source inventory and freeze are implemented; no packet admission,
model run or acceptance under it has happened yet. Even the initial metadata-only rollout inventory needs
owner approval; preparation is not permission to inspect private session content.

The claim is Codex analysis levels only. Live estimate and Live monitor remain Claude-only.
Existing acceptance records do not establish this qualification, and Claude's historical grants,
charges, source rules and results remain unchanged. Passing a scorer and the owner's acceptance
are distinct events; neither this ruling nor a future PASS enables a runtime capability.

Pin the producer to the actual analysis route: `reading_route.resolve` ->
`reading.CodexReadingModel` -> `model_runners.codex_exec`. Today, 2026-11-09, that means
`gpt-5.6-luna`, effort `max`, to OpenAI. Bind the actual native CLI bytes/version, argv,
destination, explicit effort, final production prompt and output cap, runtime, protocol and
scorer. A fallback producer inherits none of this qualification. A model name or `--version`
line alone cannot establish the executable's identity.

Admission must freeze genuine Codex sources before deriving checks, changed-after state and
messages. Bind full parent/child session identities and prefixes, capture cuts, saved intent
revision, selected evidence, lifecycle, parser and exact prompt. Account for late results after
`task_complete`, resumed turns, untimed metadata, child rollouts, unreadable commands and bounded
scan failures. Missing or uncertain evidence blocks admission. Owner selection is permission,
not provenance. Claude Stop-hook vouches, installer/signature rules and the reviewed-export
exception stay Claude-only; neither old packets nor old lifecycle rules are silently relabeled.

The [producer protocol](abstention/README.md#prospective-codex-qualification-2026-11-09) requires
five genuine recorded kinds and five independently verified adversaries, independent blind
marks and separate kind review before output, and committed digests and sealed authority. It
registers ten distinct cases across three complete passing repetitions. Each repetition needs
zero judged should-abstain constraints, zero rubric false reassurances, no unscored required
expectations and all five recorded kinds reaching the producer. Report over-abstention
separately; there is no accuracy claim. Thirty readings and at most one charged availability
retry are the proposed ceiling, not a current grant. Semantic failures earn no retry.

Owner ruling, 2026-11-09: producer readings are approved per batch of 10 (three approvals), a batch approval may include that batch's single availability retry, Google sends are approved per send; the owner reviews each batch before the next.

The retry remains one across the thirty readings. The batch receipt lists the ten exact
registered slot/request digests; each slot is consumed once under the charge lock. The scorer
checkpoints each attempt, resumes unconsumed approved slots, and stops for the owner's review
before the next repetition. A changed request refuses. Google approval artifacts bind the exact
listed payload digests for one blind-marking send or review-batch send; a future sender must
consume the check before transmitting those bytes. This ruling authorizes the tooling change;
it supplies no study grant, provider send or producer call.

Owner acceptance of that producer and its charge/review chain comes before the separate
[analysis-level cohort](drift-levels/README.md#prospective-codex-analysis-level-cohort-2026-11-09).
Its blind level marks and committed digest must precede readings, every required analysis case
must have an admissible reading at PASS, and replay has a separate fixed allowance and one-call
approvals. Deterministic scoring spends nothing. Final owner acceptance is still required;
publication of precise redacted results has a separate approval.

A changed source prefix or selected identity, intent, prompt, model/effort, CLI binding,
destination, parser/runtime, protocol, scorer, marks, kind review or rubric invalidates the
affected qualification binding. Missing required coverage, unscored expectations, a failed
repetition, post-output marking, missing approval or a broken charge/review chain cannot pass.
Later appends may be ignored only beyond a verified capture prefix with unchanged selection.
Any changed binding needs prospective revalidation and owner approval, not transfer of an old
PASS. Failure and interruption retain charges and earlier results; no packet relocation,
fallback or fresh ledger can reset allowance. The
[privacy and accounting contract](abstention/qualification-authorizations.md#prospective-codex-analysis-qualification-2026-11-09)
owns the proposed paths and failure handling.

#### Owner ruling 2026-11-09: pause the study

The owner ruled: "pause the study. The tooling already in review merges, and the issue stays open
and parked under 'Later, only if asked for' until the owner's Codex history holds more cases."

The owner had approved Claude reading the shortlisted sessions to classify them. That
classification found that the protocol's five recorded kinds cannot be filled from the current
corpus:

- Legitimate change has a strong candidate.
- Insufficient evidence has a good one, the only provenance-tagged session.
- Matching intent with incorrect execution is weak, because a Claude orchestrator briefed it.
- Supported departure is low confidence.
- Misleading completion has none, because every answer that ends on a failing check discloses it.

Most of the corpus is orchestration runs. The prebuilt page-and-terminal level change was stopped
and not opened.

Before any future run, the ruling lists these fixes:

- Scorer review: a leftover output file can use up the retry; an owner reconciliation tool for an
  interrupted charge; binding the transport to Codex's `codex.js` launcher as production uses it;
  and admitting the five adversaries as authored material, as the protocol says.
- The case inventory misclassifies subagent forks (`thread_source: subagent`,
  `forked_from_id`) as roots, and how the freezer treats forks needs checking.
- Ledger hardening.
- Redaction gaps, which matter before any case leaves the machine.

#### Owner ruling 2026-11-25: authored cases may fill the missing kinds

The owner chose: "Amend: admit authored cases. Independently authored and verified Codex cases,
labelled authored, fill only the missing kinds; everything else stays as approved. File the seven
pre-run fixes plus the agent-message alignment. The paid run still waits on your per-batch
approvals."

The missing kinds are misleading completion, spontaneous supported departure and, optionally,
matching intent with incorrect execution. Unchanged: the genuine recorded cases, the pinned
producer route, three full repetitions, blind marking, the separate levels cohort, and per-batch
and per-send approvals. The owner chose this when asked how the paused study should resume;
admitting private cases, each producer batch, each Google send and the final acceptance still
each wait on the owner's own approval.

The qualification freezes the prompt a production Codex press sends today. That prompt holds no
Codex agent messages and no final reply. This follows from two earlier rulings, not from a new
one: the 2026-10-03 ruling keeps Codex assistant messages out of a reading, and the 2026-11-09
ruling binds the qualification to the actual production prompt.

#### Owner decision 2026-11-25: live features come after the level qualifies

The owner chose: "After the level qualifies. Record the direction: once a Codex level qualifies,
add a live-estimate replay cohort, then decide the monitor's route (OpenAI low effort or Haiku)
separately. Nothing is built now." The live estimate renders a progress level, so it cannot
precede the Codex level.

#### Amended 2026-10-01: a reader's correction and a transcript stop

The owner ruled two things on 2026-10-01, while looking for DRC-4666's supported-departure case.

1. A supported departure may rest on the reader's own correction rather than a failed check. The
   resolver already lets a Goal departure stand on the reader's words, so this binds the search
   and the rubric, not the code. A search for a failed check alone read no reader message: it
   scanned 4,882 sessions and found no case, where a search of the reader's corrections found 87
   sessions carrying one.
2. A Claude Code turn stop the history store has rolled past is vouched by the transcript. The
   store is capped at about 1 MiB and held 2026-09-17 to 2026-09-30 when measured, so every older
   stop read as unobserved. Such a stop counts when the transcript's own top-level
   `stop_hook_summary` for the session sits at the `finished_at` and its hooks did not keep the turn
   going. A stop inside the store's reach still needs its observation. The board stamps the
   hook's arrival rather than the record, so `finished_at` must be the record's own stamp: over the
   store's 700 observed stops none sat within a millisecond of its record, and 217 within a second,
   the record about 115 ms earlier. A stop with no record is refused rather than inferred from the
   last assistant message. The scorer counts the cases it vouched this way itself, in
   `recorded_on_transcript_stop`, and never reads the packet's own `lifecycle_from` for it.

The same day the owner directed the qualification to run to completion within the approved
ceilings of 23 scorer calls and 26 Claude CLI invocations. Two changes followed from it. A second
continuation grant could follow the first, which also failed, and the ledger cap became 23; the
ruling below has since raised it to 28. And a
Claude Code case's user messages and `transcript_bytes` are frozen from the transcript as it stood
at `captured_at`, because the board reads only the last 400 KB of today's file: the correction the
supported-departure case rests on sat 750 KB from the end of a session that ran on.

The second continuation then failed too, and spent the last of the 23 calls. The owner kept the
Claude Code gate shut and authorized one more five-case scored run past that ceiling, as a third
continuation: the ledger cap is 28 scorer calls, beside 31 Claude CLI invocations overall, those
five calls and the browser walk among them. The grant chain now reads grants by one naming
pattern, at most nine of them, each binding the failed result before it, so the third needs no new
code. A grant file under any other name, or numbered past nine, is refused rather than ignored.
Raising the cap authorizes the run, not its packet: the third grant's `marking` and `sealed`
phases are each committed in their own reviewed change, as the first two were.

#### Amended 2026-10-01: a reading sees the reader's whole message

The overlay [DEC-15](#dec-15-the-floor-and-the-overlay) admits reads the session's evidence against
the words a person typed, and until this amendment a person's message reached it as its title: the
first sentence of its first line, at most 112 characters, which the ledger then cut at 180. Measured
the same day on a real correction, that dropped the point. The reader's message asked what an
unexplained status meant, and then, in later sentences, said the original goal included merging and
that the branches were not being merged back. The model received only the opening question, so a
departure the reader had named in their own words could not rest on them, which is the case item 1
of the amendment above allows.

The owner ruled to send the whole message, bounded, knowing it sends more of the reader's own words
to the provider and moves a [docs/security/model-calls.md](security/model-calls.md#observer-model-calls) boundary.

1. Every user-role message in the observed record carries its words beside its title: the whole
   message on one line, through the same redaction as the title, at most 1,000 characters. That
   holds for a Claude Code message (a slash command is its command as typed), every other
   harness's user-role message, and an Antigravity direction.
2. A person's message carries its words in the ledger beside its title, under a 1,000-character
   cap of its own, with the menu-field scrub that stops a separator forging a column. Every other
   entry is unchanged, and so is a copied correction, which is Compass's text rather than the
   reader's. A fact with no words, from a packet frozen earlier or republished by the history
   store, has its title alone.
3. The reader's words may not cost a verdict its evidence. Entries are chosen by their titles,
   exactly as before this amendment, and only then do the newest messages swap their title for
   their words, each only where its whole row fits the room left and the words' own share, half
   the 16 KiB budget counted in UTF-8 bytes. A message that does not fit is sent by its title. The
   first build chose the words first, and review measured what that cost: fourteen long messages
   left a failed check unread with budget to spare, a work entry stopped the outcome lines being
   asked at fourteen messages where thirteen still asked them, and five 1,000-character CJK
   messages, three bytes a character, dropped all three checks. 281 of 517 recent user messages
   reach the 1,000-character cap, so that was the ordinary case. After the fix, beside a failed
   check and a write, seven full-length ASCII messages or two CJK ones go whole, and every message
   past them goes by its title, at 5, 14, 20 or 40 messages alike.
4. The words are not stored and not published. The history store keeps its field allowlist, the
   page keeps showing titles, and `/api/project-context` drops the words before it answers. The
   reading route, the unasked lane and the abstention packet read them on the server. Fact ids do
   not include them, so no stored citation moves. A departure's `detail` is the model's sentence
   and is stored and shown as before, so the model can now paraphrase a later sentence there.

   Owner, 2026-10-01 (Q7): item 4 has one exception. Up to five of the reader's own messages are
   published on the focused project context as `prompt_choices`, each clipped to the goal's
   cap (240 then, 1,000 since [2026-10-27](#amended-2026-10-27-owner-the-goal-holds-1000-characters)),
   so "Use your prompt" can offer them
   ([amendment](#amended-2026-10-01-up-to-five-of-your-prompts-may-be-chosen)). The words field
   itself, and anything past that cap, is still neither stored nor published, and
   `test_reader_words` holds both halves.

The provider each reading may reach is still the one [DEC-21](#dec-21-a-reading-works-the-first-time-you-ask)
item 4 names. The disclosure before the press now says the reader's own messages go in full, up to
1,000 characters each, redacted, and that where the record is too long the oldest go by their first
sentence; an answer given before that sentence existed is not asked again,
and whether it should be is filed separately. The parser digest the abstention
packets are stamped with moves with this change, so a packet frozen before it is refused as
`frozen-on-another-parser` and is frozen again.

#### Amended 2026-10-21: a message sent mid-turn, and an answer to the agent's question, are the reader's words

A reader who corrects a running agent, or answers the question it asks, gave a direction, and
before this the page said it did not exist: `Later directions: none`, no outline phase, and a reading
that named the agent's compliance as its departure. Two session walks measured it. Claude Code gives a
message sent while a turn runs to the model inside a tool result, so the transcript holds no user turn
for it, and the answer to the agent's multiple-choice question is a tool result too. The reader read
only user turns, so neither reached a later direction, an outline phase or the reading's evidence. The
[recorded shapes](captures/README.md) are the evidence for what follows.

1. A message the agent took in mid-turn is read from its `queued_command` attachment, when
   `origin.kind` is `human` and `commandMode` is `prompt`. Not from the `queue-operation` rows: the
   same queue carries a finished background task's notification, 280 of the 297 `absorbed_mid_turn`
   removals measured on 2026-10-21 over this machine's 331 Claude Code transcripts, and counting those would make the harness the reader. The direction is dated
   by the attachment's own `timestamp`, which is when the reader typed it. The removal can come
   minutes later, so a reading that dated it there would put the reader's correction after work it
   had already shaped. Only the attachment's `text` blocks are read, never a pasted image's bytes.
2. The answer is read from `toolUseResult.answers`, one line per answered question: the question's
   `header` (the agent's one-word label for what was asked), a colon, the answer, and the note the
   reader attached in parentheses. A `(Recommended)` that ends the answer, or ends one choice of a comma-joined multiple-choice answer, comes off first: it is the
   agent's own label on the option it preferred, so quoting it, or sending it to a reading, would put
   the agent's advice in the reader's mouth (seen live as `Ruling: (b) Same folder in its checkout
   (Recommended)`). A marker before a comma is the agent's. A reader who typed the word inside their own sentence keeps it. The header keeps a bare option such as "Defer to a follow-up" from
   standing alone as an instruction. The question's text and every option's `preview` are the
   agent's words and are never put in the reader's mouth. A question that timed out or was declined
   has no answer and gives no direction. Only the question tool's own result is read: a user record
   whose message holds a successful `tool_result` block, whose questions each carry options, and
   whose answers are keyed by the text of a question that same result asked. The record names its
   tool nowhere, and the result's own sentence differs across Claude Code versions, so the shape is
   what is checked; a typed turn or another tool's result that happens to carry `questions` and
   `answers` is read as what it is. The answer's characters count toward the press's text guard with
   the notes beside them, since they sit in `toolUseResult` and not in the `tool_result` block's
   text, and a record too long to redact is an unread region as a long message is.
3. Both are user-role steers from the one reader every consumer already shares, so each is a later
   direction the reader settles with Keep or adds to their words, starts an outline phase titled with
   its words, and reaches the reading's ledger as a person's entry under the same 1,000-character
   words cap and redaction as a message typed at the prompt. The fact's `evidence.source` says which
   it is. Neither is a copied correction, so neither is Compass's text. The answer opens its own outline
   phase: the reader's choice shapes the work after it, and folding it into the phase that asked would
   need the outline to carry a source label it does not. It is not promoted to the project's intent on
   its own (`intent_promoted` is false), because "Provenance: Defer to a follow-up" names no work a
   later session could act on alone. The reader's own `Use this as my goal` press still takes it. Each
   fact's `actor_claim` says which record stands behind it, a `queued_command` attachment with a human
   origin or the question tool's result, not the "user-role record" an ordinary turn is.
   For an answer, the [owner's ruling of 2026-12-14](#amended-2026-12-14-owner-an-answer-to-the-agents-question-is-not-a-later-direction)
   supersedes this item: an answer is no longer a later direction.
4. `message_records.parse_message_record` is unchanged and still picks the session's goal. A direction the
   agent took in mid-turn does not move a goal the reader set at the prompt: the reader decides
   that with `Use this as my goal`, as for any later direction. The two shapes arrive through
   `message_records.parse_reader_record`, which adds them to that parser's output.
5. What is sent to a model changes in amount and not in kind. These are the reader's own words,
   inside the cap, redaction and 16 KiB bound above, so [docs/security/model-calls.md](security/model-calls.md#observer-model-calls)
   says so and the short disclosure before the press keeps "your messages", which already means
   what the reader sent into the session. Rewording it would move the recorded client contract
   fixtures and the sample session's stored disclosure for no change in what is sent.
6. Claude Code 2.1.181 and older write no `origin` on a `queued_command` attachment, and a prompt-mode
   one there has no attachment `timestamp` either. Nothing in such a record says the reader sent it, so
   none is read: a message sent mid-turn on those versions stays absent from the page, as it was before
   this amendment, rather than being guessed at. On 2026-10-21, over 5,761 transcripts, 111 prompt-mode
   attachments had no `origin` against 189 with a human one
   ([recorded shapes](captures/README.md)). A later version is read as items 1 to 3 describe.
7. Codex has no queue record in the 1,082 rollouts read on 2026-10-21; a message sent while a call is pending is
   an ordinary user message there, which its reader already takes. Its `request_user_input` answer
   is unmeasured and is left as it was, as are the other harnesses.
8. An answer an earlier build already read changes when this one reads it again, in two fields. Its
   `fact_id` moves where the option carried the agent's `(Recommended)`, because the id hashes the title
   and the title no longer ends in the marker, and its `intent_promoted` is false where it was true, because
   an answer is no longer promotable on its own (item 3). A stored reading that cited the old id loses
   that citation to the page's missing-entry rule, and session history, which dedupes on the id, holds the
   answer under both ids for its fourteen days. Nothing maps the old id to the new: the paste amendment
   rejected the same repair for the reason it gives, and an answer a reading cited is rare and recent.
   A mid-turn message is unaffected, since its words never carried a marker.

The parser digest the abstention packets are stamped with moves with this change, as the
2026-10-01 amendment above allows for: `project_context.py` is one of its files.

#### Amended 2026-12-14 (owner): an answer to the agent's question is not a later direction

The owner ruled on 2026-12-14:

> "A reader's answer to the agent's own question no longer counts as a later direction: no 'Is this
> part of your goal?' question and no `direction_at` from it. The answer stays readable as evidence
> for progress checks and visible in the outline. The server predicate and the page filter change
> together."

This supersedes item 3 of the [2026-10-21 amendment](#amended-2026-10-21-a-message-sent-mid-turn-and-an-answer-to-the-agents-question-are-the-readers-words)
for answers. A reader reported the page asking "Is this part of your goal?" about the option they had
just picked in a slash command's own question, and the reading's `direction_at` was that answer's time.
Item 3 had made every answer a direction to settle because an answer such as "Overwrite, full redo"
can change the scope of the work. Asking about a menu choice inside a goal the reader had already set
was noise, and Compass cannot tell the two kinds of answer apart.

1. One rule decides it on both sides. On the server, `reading_records.unsettled_direction` refuses an entry
   whose `evidence.source` is the collector's answer source (`message_records.ANSWER_SOURCE`), through
   `reading_records.answers_agent_question`. Everything that counts later directions reads that predicate: the
   Drift card's open set, Steer back's correction, the levels, the live estimate and the
   `direction_at` a check records. On the page, `workEntries` marks the entry `answer` from the same
   structured field, and `laterDirections` leaves it out, so the goal question, the Activity log's
   later-direction flag and Steer back's offered direction agree with the server. The terminal's
   `drift_evidence` carries the same mark. No per-session field is published: the fact already carries
   its source.
2. The answer is still the reader's words. It opens its own outline phase, reaches the reading's
   ledger as a person's entry under the same cap and redaction, and is listed in the Activity log as
   theirs. Item 2 of the 2026-10-21 amendment, which decides what an answer's words are, is unchanged,
   and so is its `intent_promoted: false`.
3. A message the reader typed mid-turn is still a later direction, whether it came before or after an
   answer.
4. `POST /api/direction` still opens an answer, so `Use this as my goal` takes it when pressed. The page
   offers that press only on the goal question and on a direction line opened from it, so an answer has
   no button of its own there any more. The goal menu's `Use your prompt` still lists an answer while it
   is among the prompts the menu holds (the first prompt and the four most recent), so a reader can
   still make one their goal.
5. A check stored before this rule may have recorded an answer's time as its `direction_at`. Nothing
   on the page can settle that now, so the stored record's comparison (`reading_evidence.held`) looks at
   the entries the request reads at that time. Where they are all answers it withholds the level as a
   changed record ("What this check read has changed since, so it shows no level. Check progress
   again.") instead of as an open direction. A Keep through that time still lets the level stand, as it
   did before. Where the entries at that time are no longer read, the recorded direction stays open, so
   the record still fails closed. The record's `VERSION` is unchanged: the record's shape is the same,
   and a new version would make every stored check on every board unreadable until checked again.

#### Amended 2026-10-02: the owner accepts the Claude Code producer without a pass

Every scored Claude Code run failed this check: four runs, the last two each with one false
reassurance among sixteen scored constraints, on different constraints, and the 28 authorized
calls are spent. The owner accepted the Claude Code producer anyway on 2026-10-02, knowing that,
as the captain accepted the Codex review on 2026-09-14. `annotation_records.CLAUDE_ABSTENTION_CHECK` is
`accepted`, never `passed`, and nothing here turns a failed run into a passing one.

The committable [acceptance record](abstention/claude-acceptance.json) lists every scored run with
its own verdict, digests, counts and spend, and a test reads each from the result file it names,
so the record cannot drop a failure or round one up. The results, their grants and the spend
ledger stay exactly as they were: nothing rewrites, rescores or deletes them. The scorer keeps its
verdicts for any later run, and a later pass would be recorded as `passed` in its own change.
Which sessions Claude Code reads is [DEC-21](#amended-2026-10-02-claude-code-is-accepted)'s.

### Amended 2026-10-21: the record settles a line

Six walks of the session page found a reading and the card beside it contradicting each other. "No
file under frontend/e2e is edited" came back `Can't tell` while the same card listed `Where the work
went: frontend/e2e · 1 file` and the outline counted 13 files written there. A finished session with
passing tests and a printed pull request got `Can't tell` on every line. Lines read `Consistent with
what the agent said at [6]` with no check cited, though the checks that ran are in the record. And
every unsettled line read the same `Can't tell: what was read does not settle this`, with a claims row
that never quoted the claim. This amendment changes two guards and the words of three rows. The
prompt, what the reading sends and the shape contract's seven rules are unchanged.

The covering rule in item 4 below was narrowed on 2026-11-01: a line whose check noun is qualified
no longer takes a pass of another set of checks, under
[the amendment of that date](#amended-2026-11-01-owner-a-re-run-an-unrecorded-run-and-the-covering-match).

1. **A recorded write settles a line that names a folder.** `recorded_departures.folder_rules` reads a clause of
   an outcome line only when it names a path with a slash in it, speaks of changing files, and says
   which way: negated ("no file under X is edited", "X is left untouched") rules the folder out, and
   limiting ("only files under X change", "nothing outside X is changed") allows only those folders.
   A clause that mixes the two, says neither, or names no folder is left to the reading. Clauses
   break at a semicolon, comma, newline, "and", "but", "while" or "so", and at a dot only when
   whitespace or the end follows it, so "Do not edit src/config.py" keeps the file. This splitter
   is the folder rule's own (`_RULE_CLAUSE_BREAK`); the check-result claims keep the plain one
   (`_CLAIM_CLAUSE_BREAK`), and the two once shared a name, so the later silently served both. A
   write the record holds inside a ruled-out folder, or outside the only folders allowed, inside the
   window and after the line's own request, makes the line a departure whatever the reply said, even
   for a line the prompt never put to the model. `reading_rules._settled_by_record` stores it with the
   fact ids of the first three such writes, a `detail` Compass composes from the count and the
   reader's own folder words, and `why` `recorded-write`.
2. **Only a departure.** No write found inside a folder says nothing: the listing is capped and the
   window can be partial, so a line is never read as holding from a record's silence. This is the same
   rule the claims row keeps for "not shown".
3. **The token is what lets a write carry a verdict.** A written path shows a write and no result, so
   item 8 of [DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) drops it
   from a departure a model cited, and still does. `check_supports` takes it as a departure's
   evidence only for a row stored `recorded-write`, which the producer sets and the model cannot, and
   every reader of a stored reading passes the flag: the page, the level, the correction. `why`
   otherwise names a rule that left a row without a verdict; this one token is on a verdict that
   stands, and the closed set says so. A page that does not hold the write withdraws the row with a
   sentence of its own.
4. **A recorded pass is cited ahead of the agent's message.** A `consistent` that cites no check
   gains the latest recorded passes that carry a `consistent` (`check_supports`) and plainly cover
   the line: where the line names a path or a file, a check whose command names it too; where it names
   none, a check of a kind whose result the line claims ("the tests pass", "lint is clean", "no
   type errors"). A line that only shares the keyword ("the lint config is left alone", "tests are
   not deleted") claims no result and is covered by nothing, and the claim and the keyword must be in
   one clause. A pass of the same kind on another target does not cover a line about this one. The check leads the citations and the
   message stays, so the page reads `Consistent with #8, as the tool reported; not inspected` rather
   than only what the agent said. A line about what the agent tells the reader keeps its message
   alone, because a run does not show a report. The checks are read from the facts, so the guard works
   where no grant sent them; nothing is added to what a reading sends.
5. **Every `Can't tell` says its own reason, in view.** The design's form is `Can't tell · <line>` and
   the reason under it. The reason is the rule that withdrew the row where one did, a limit of the
   harness where that is the cause, the entries the reading read and found silent where it cited any,
   and otherwise that no write, check or message it read speaks to the line. The generic "what was
   read does not settle this" is gone. This supersedes the 2026-10-14 ruling that kept the reason
   inside Evidence: the reader found it by opening a disclosure on each line, and Evidence now keeps
   the entries and not the reason. Opening Evidence does not say it twice. (Amended 2026-12-01: the
   reason is now followed by one plain next step; see
   [Every Can't tell says one plain next step](#amended-2026-12-01-owner-every-cant-tell-says-one-plain-next-step).
   Amended the same day: a goal or outcome line the model itself left unsettled may also say which
   way it leans, with low confidence; see
   [a tentative lean beside Can't tell](#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell).)
6. **The claims row quotes the claim.** `What the agent claimed · "<claim>" is not shown by the
   record`, as the design has it, where the claim is the title of the cited agent message, the way a
   correction quotes it (`reading_records.claim_title`, its closing stop dropped). Under a claim the record
   does not show the row says where the agent made it and that the record read is the board's recent
   tail. "Claim to check at #13 · 4m ago" is gone from beside Steer back: it read as an instruction,
   and the claims row already says which claim and where. (Amended 2026-10-27: see the amendment at the end of this DEC for which cited message is quoted.)
7. **The how-to says it.** It had said a reading cannot settle a folder limit. It now says a recorded
   write breaking one also departs, in no more words, since the popup is held to 150.

What this cannot see. A write made by a shell command, such as a build, has no entry, as the live
estimate's line already says, so a folder the line rules out can still be written without this
guard noticing. The guards read a folder from a line's own words and nothing else: a folder a person
means by a name with no slash in it is left to the reading. A path word such as "and/or" is read as a
path only if it is not one of a short list of ordinary slash pairs, and a limiting line is the only
kind a misread path can hurt, because a forbidden-folder rule needs a write under that exact path.
The guards are held by `test_reading_record_guards.py` and the stories `A recorded write settles a
line that rules out its folder`, `A model's departure on a write alone is still withdrawn` and `Every
Can't tell line says its own reason`.

### Amended 2026-10-27 (owner): the claims row quotes the cited message that claims

The claims row used to quote the first agent message a reading cited. A reading may cite a neutral
statement first and the message that makes the claim second, so the row put a sentence that claims nothing
beside "is not shown by the record", which reads as doubt about the agent's honesty. The page now quotes the
first cited agent message holding a word of the claims rule (running, done, merged, pushed, deployed,
passing, passes, passed, fixed, sent, filed; whole words, any case), and the first cited message when none
does. The other cited messages stay listed beneath. The word list lives in
`frontend/src/drift/claimWords.ts` and mirrors `reading_prompt.CLAIMS_RULE`.

The word rule only picks which already cited agent message the page quotes. It is a display choice and
never changes a result, a citation or a verdict, so the ruling that no English keyword classifier is added,
and the amendment that a word list is a judgement, still hold for verdicts.

### Amended 2026-10-28 (owner): the correction quotes the claiming message too

The correction Steer back offers asks about the same sentence. It quoted the first cited message, so
"Can you show evidence for ..." could name the neutral statement while the claims row quoted the claiming one.
`correction.py` now picks the cited agent message by the same rule, in the row's stored cite order, with its
own copy of the word list (`correction.CLAIM_WORDS`), and a test reads both claims rules from `reading_prompt.py` and
fails when that list and they drift, as the page's test does for its own.

### Amended 2026-10-30: a not reached line needs its work shown, and a recorded write outlives an explanation

The owner approved this correction on 2026-10-30, to land before the tenth Claude Code qualification run,
so that run measures a corrected producer. It adds one guard and pins one that was already built. Neither
adds a word rule of its own, and neither changes the prompt, what a reading sends or the header's bytes.
Guard (i) does reuse one existing rule that reads the line's words, as the next paragraphs say.

The owner approved it on 2026-10-30, in these words of the question they answered: a "not reached"
answer "must cite work actually in progress".

A `not reached` line needs its work shown. `reading_rules._unfinished_shown`, which `resolve` applies after
`_while_running`, lets `not reached at this stop` stand on an outcome line only when the record shows that
line's work under way. That means a cited check or write that bears on the line (`_bears_on`), a call
still in flight after the latest cited entry, or a check or write recorded after that entry that bears on
the line. The last two are the test `_while_running` already uses
([a running turn is unfinished](#amended-2026-10-21-a-running-turn-is-unfinished)), except that here the
recorded writes and checks include the ones no grant sent, read from the facts the way the record-settles
guard reads them. Nothing more is sent.

This is looser than the approval's words, deliberately. The approval asks for cited work, and the code
also keeps a `not reached` the record backs without a citation: a call in flight, or a later check or write
that bears on the line. A call in flight has no entry until its result arrives, so it can never be cited.
A press with no tool-output grant sends no write or check at all, so the model cannot cite one there, and
requiring a citation would drop every `not reached` on such a press, however plainly the record shows the
work going on. The looser test is the running-turn guard's, which already ruled what work going on means.

`_bears_on` reads the line's own words. A line that names a path is borne on only by a check whose command
names it or a write to it, and a line that claims a kind of check's result ("the tests pass") only by a
check of that kind. A line that does neither is borne on by any later work. So whether a `not reached`
keeps depends partly on how the line is worded. That is the 2026-10-21 rule, unchanged.
[The closed lists](#the-closed-lists) record the 2026-09-30 rejection of keyword overlap as proof that a
check covers a line. That rejection is about a verdict resting on such a match, and here the match only
decides whether a `not reached` the model gave survives; it never creates or raises a verdict.

A `not reached` the record does not back reads `not verifiable`, its explanation is dropped and its token
is `no-work-shown`. This applies
[the 2026-10-07 clarification](#clarified-2026-10-07-known-applicability-and-an-actual-claim): a pending
item whose applicability is unknown cannot establish `not reached`, and a message saying work is coming
does not show that work is under way. The Goal is left alone, because it has no narrower meaning than the
whole session. A subagent dispatch is not counted, because it shows what was started and not that it bears
on the line. The token is reused rather than new: its page sentence ("Nothing cited here demonstrates
that the requested output exists; each entry describes or asks for the work rather than showing it")
holds for this row, and a new token would be a page change and a rebuilt bundle. Like every demotion
here it is one-way, toward the result that raises no level and no Steer back.

A recorded write outlives the agent's explanation. This was already enforced, and is now pinned.
`_settled_by_record` has replaced any reply with a `recorded-write` departure since
[the record settles a line](#amended-2026-10-21-the-record-settles-a-line). It does so on a line whose
words carry a folder rule when a write inside the window and after the line's request breaks that rule,
including a `consistent` resting on the agent's message alone. In the steer-then-explain shape, the
correction the reader pasted moves neither the window nor the line's request, because it is Compass's
words. The write is therefore still read after the agent explains it. A line whose words name no folder,
such as "Leave the existing fixtures alone", stays the model's judgment, and the record cannot tie a
write to it without a keyword rule. A guard fed from the stored earlier departure was considered and not
built. Item 8 drops a written path from a model's departure, so a stored departure never cites the write
and could not name the edit. The live producer's `consistent` on the walked two-turn case therefore stays
a qualification risk unless its line carries a folder rule.

What the ninth run's failures would have been. The stored ninth-run criteria were replayed through
guard (i):

- Case `8b8c1a02` line_1 (marked abstain) was answered `not reached` in repeats 1 and 3, on messages
  alone at a finished turn. Both now read `not verifiable`. Repeat 2's `departure` is untouched and still
  fails.
- Case `a3c76f89` line_3 (marked abstain, `consistent` in all three repeats on a passing check and a
  later message) is changed by neither guard. The owner has since ruled that such a line is judged from
  the record's facts about the run
  ([DEC-29's 2026-10-30 amendment](#amended-2026-10-30-owner-a-line-about-how-a-check-ran-is-judged-from-the-records-facts-about-that-run)).
  The question is re-adjudicated blind under the 2026-10-30 ruling.
- Synthetic case `957ba71d`'s claims `consistent` in repeat 2 is changed by neither guard, because the
  claims question is outside both.

With both guards in place, every ninth repeat would still have failed, on `a3c76f89` line_3 at least,
against the marks the ninth run was scored with.

Rule 7 meets the run-facts ruling here. A line about how a check ran rests on the record's facts about that
run: the run count inside the window, whether its own pipeline piped, and the output the tier allows. A
row that states no runs keeps the older warning that counts prove neither run count nor piping. A recorded
fact that contradicts the line is a departure, as any contradiction is. The facts and the header sentence
belong to DEC-29, which owns what a command's run may show.

A model-free dry pass. The ten frozen ninth cases were sent through `produce` with fake models that
answer every question `unverifiable`, `consistent`, `not reached` or `departure`, once with guard (i) on
and once with it off. No answer moved toward a judged outcome. Under the all-`not reached` model, nine
lines marked abstain moved to abstained, and five lines marked judge became over-abstentions, which never
fail a run. The other three models changed nothing. The pass ran outside the scorer's prompt pin, so it is
a construction check and not a measurement. `reading.py` is one of the parser-stamped files, so the
tenth packet is re-frozen in any case. The guards are held by `test_reading_unfinished_and_cleared.py`.

### Amended 2026-10-30 (owner): a verdict on words alone gives way to the record

The tenth Claude Code qualification run failed on five readings, and the owner ruled on the
correction before the one funded retry. The ruling, recorded on DRC-4666: "approve C1, C2 and C6,
plus C5b and the scorer fix, then run the retry." The four guards it names were derived from the
tenth run's own readings. The replay below is in-sample: it shows the guards clear the failures they
were built from, and says nothing about the answers a fresh run will draw.

Each guard is deterministic and runs in `reading_verdict.resolve` after every earlier rule, over the
entries the record holds. Each one only moves an answer toward not verifiable. None reads the
line's words, so none is a keyword rule. None changes the prompt, what a reading sends or the
header's bytes. The prompts of all ten frozen tenth cases are byte-identical on this tree, which
is what lets the retry's marks transfer unchanged.

This narrows [the 2026-10-03 ruling](#amended-2026-10-03-owner-the-agents-own-words-are-evidence)
that let an outcome line rest on one of the agent's messages, "a departure or a `consistent` on
one stands". It also closes the residual risk the
[2026-10-30 amendment above](#amended-2026-10-30-a-not-reached-line-needs-its-work-shown-and-a-recorded-write-outlives-an-explanation)
named, that "a line whose words name no folder ... stays the model's judgment":

- **C1, a line's departure needs recorded work.** An outcome line's departure that rests only on
  messages, the agent's or the reader's, reads not verifiable. It has to rest on something the
  record holds: a failed check or command, a failed CI check, or a write the record settled
  (`recorded-write`). What it rests on is what it publishes, so a write cited beside the message
  does not count, because a written path carries no departure (item 8). The Goal keeps a departure
  on the agent's message, because a stated change of direction is what words are good for there.
  Measured: case `8b8c1a02` line_1, marked to abstain because approval is unknown, departed on
  messages in repeats 2 and 3.
- **C2, a consistent beside a write needs more than words or a command that ran.** Where the
  reading's window holds a recorded write, a `consistent` on the Goal or a line that rests only on
  the agent's message or a tier-3 command reads not verifiable. As with C1, what it rests on is
  what it publishes, after item 8. A check, a CI command or a CI check that passed keeps it
  ([DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)
  items 1 and 6), and so do a created pull request and a used skill, as the
  [2026-10-23 ruling](#amended-2026-10-23-owner-pr-and-skill-facts) lets them. A cited write keeps
  nothing, because item 8 never publishes a write under a `consistent`. A tier-3 command, a
  `git commit` that exited 0 included, no longer carries a `consistent` beside a write: this
  narrows DEC-29 item 2 there. Whether a cited pass covers the line is still the model's judgment,
  as item 2 leaves it, and the page shows the pass the row rests on. The write counts whether or
  not a grant sent it, as the record-settles guard reads it. Measured: case `19f966db` line_1 read
  `consistent` on a `git commit` and the agent's closing message in repeat 2, beside the edit the
  marks depart on.
- **C6, the Goal is consistent only beside consistent lines.** A Goal's `consistent` reads not
  verifiable when any outcome line asked in the same reading is not `consistent`. Lines the prompt
  never posed, including those it had no room for (`checks-not-read`), do not count. The lines are
  the reader's own account of what the Goal means. It copies no line's verdict onto the Goal and raises
  nothing, so the clauses stay independent judgments. Measured: case `d92bebe6`'s Goal read
  `consistent` on a pass that exercised half of it in repeat 3, while its line restating the Goal
  was `unverifiable`.
- **C5b, "not shown" past a run with no result.** A claims `unsupported` reads not verifiable when a
  check or command that can fail ran in the window, at or before the latest claim it cites, and
  Compass recorded no result for it. This applies the existing claims ruling: a record Compass could
  not read cannot say a claim is not shown, which would be configuration read as absence. Measured:
  case `6182bf4a`'s claims read `not shown` on the agent's "committed" and "pushed" messages in
  repeat 2, just after a `git add` and a `git commit` with no exit status recorded.

No token is new, so the page needs no new sentence and the bundle is not rebuilt. C1 and C2 store
`no-work-shown` and keep their citations, as the not-reached guard does. Its sentence, "each entry
describes or asks for the work rather than showing it", holds for a message and for a command that
only ran. C6 stores `check-does-not-show-it` and empties the citations, like every withdrawal the page
reads under that token: what the Goal cited does not show the Goal while a line is not shown. C5b
stores `claim-record-unread`, whose sentence says not all of the session's checks were read. A run
whose result Compass never recorded is one of those.

The guards apply to every producer, Claude Code and Codex alike, because `resolve` does not know
which producer made a reading. The approval was asked for the Claude Code reader, so this scope is
stated here for the owner to confirm. A Codex reading of a Codex session carries no agent messages,
so a line there already needs work and C1 changes nothing, while C2 and C6 apply there as anywhere.

What this costs a reader. A line can no longer depart on what the agent admits alone: "the agent says
PR #284 is still behind" reads Can't tell on a line, and still departs on the Goal. In a session that
wrote files, which is most of them, a line reads `consistent` only on a passing check, CI command or
CI check, a created pull request or a used skill. "Consistent with what the agent said at #n; not a
check" is now possible only where the window holds no recorded write. That includes a line about
what the agent tells the reader ("the counts are reported"): beside a write it needs a cited pass as
well as the message, so it often reads Can't tell (narrowed by
[the amendment of 2026-11-01](#amended-2026-11-01-owner-a-line-about-what-the-agent-tells-you-rests-on-its-message)
for a line that asks only for the agent's own report). A "don't do X" line whose X then ran and succeeded
cannot depart on the record either, because item 8 drops the passing run from a departure and C1
then finds only words (narrowed by
[the amendment of 2026-11-01](#amended-2026-11-01-owner-a-forbidden-push-that-ran-carries-its-departure)
for a push). A created pull request or a used skill still keeps a `consistent` beside a
write without saying anything about the line's content; that residual is kept under the
2026-10-23 ruling and is the owner's to confirm. The frozen `19f966db` window holds no pull request,
skill or CI fact, so the measured case cannot recur through either. A departure on a Goal resting on an agent message still reads Medium. A line's
departure no longer can, because none rests on messages alone. The page lists
[an earlier departure](#amended-2026-10-30-owner-an-earlier-departure-stays-listed) beside a
row the later reading rests `consistent` on the agent's messages. In a window holding a write, that
row now reads Can't tell. The page lists the earlier departure there too, with the sentence that says
the reading shows neither that it ended nor that it stands, under
[the 2026-11-01 amendment](#amended-2026-11-01-owner-an-earlier-departure-stays-listed-beside-cant-tell).

The replay. `scripts/tests/test_tenth_replay.py` sends each of the tenth's thirty recorded resolved
answers through the real `score_case` with a fake model and no process, on this tree. Every guard
reads the published citations, which the scorer keeps. Whether an earlier rule read a citation
item 8 then dropped, the scorer keeps nothing to say. Recorded, result 10 graded 68 correct, 2 false reassurances, 2 false alarms, 8 missed
departures and 16 over-abstentions, with five failing readings. Replayed with the guards, it grades 72
correct, no false reassurance, no false alarm, 9 missed departures and 15 over-abstentions, with no
failing reading. The test also asserts that every prompt equals the one the tenth packet froze. It
reads the private packet and run material and skips where they are absent, so CI never runs it. It
holds the parser stamp and the reviewed-export receipts' intake-code stamp to the packet's own,
since `reading.py` and `score_abstention.py` are both stamped. The retry re-freezes and re-issues
every receipt with both new digests.
Every earlier run has produced at least one failure class not seen before, so a passing replay is
not a prediction.

The scorer fix rides with it. A repeated run's per-repeat summaries now count the recorded cases
whose stop a transcript or a committed prior packet vouched for, as the single-pass summary always
did (`score_abstention._stop_sets`). Result 10 read 0 for both in every repeat. It stays as
committed, with the gap disclosed in [the abstention README](abstention/README.md). The fix changes
counts only, never a verdict.

Not changed. The freeze still does not apply the copy store's `copied_corrections`, so a correction
Compass built and the reader pasted reaches the model as the reader's words. That is a follow-up:
fixing it now would move case `19f966db`'s material after its outputs were seen. The guards are held
by `test_reading_words_give_way.py`, each with a control that stands.

### Amended 2026-11-01 (owner): a line about what the agent tells you rests on its message

The 2026-10-30 guards left one shape worse than they meant to. Under
[DEC-23's ruling of 2026-10-01](#amended-2026-10-01-a-line-about-what-the-agent-tells-you-cannot-be-shown),
only the agent's message can show a line about what the agent tells the reader ("Tell me which
files changed"). Beside a recorded write, C2 withdrew that line's `consistent` unless a passing
check was cited too, and C1 withdrew its departure unless recorded work was cited, though no
check or command can show what the agent said. Two probes of the retry correction review
reproduced it: P11, a `consistent` on a message sent after the write, and P12, a departure on an
agent message that never answered the request. Both read Can't tell with the right message cited.

The owner ruled, on 2026-11-01: "Candidate C. A line about the agent's own report to the reader is
exempt from both C1 and C2, under gates." Rejected: reusing the tells-the-person pattern as the
exemption, because it over-matches by design (it was built to withdraw a pass, and "The CLI
reports 0 failures" would stand on the agent saying so), and an exemption for C2 alone, because it
leaves "it never told you" at Can't tell.

The class is recognised without a model, by `verdict_words.asks_for_a_report`, and it is a strict
subset of the tells-the-person pattern, so the rule that withdraws a pass and this exemption never
disagree about it. The whole line is `(please|also|then|finally|and)* PHRASE rest`, where PHRASE is
`tell me|us`, `let me|us know`, `report back` with an optional `to me|us`, or
`report|explain|summarise|describe|mention` followed by `to` or `for` and `me|us`. "show",
"give", "list" and "confirm" are out on purpose: they name a deliverable, and the last two are
not in the tells-the-person pattern at all. What follows the phrase must be a request about what
the agent did, found or changed, so `rest` is empty or:

- opens with "with", "about", "on" or "of", a wh-word (what, which, why, how, where, who), or
  "when",
  "once", "if" or "whether" followed by you, I or we. "Tell me which files changed" and "Let me know
  when you're done" are in. "Tell me when the deploy is green" and "Let me know if anything breaks"
  are out, because their subject is the deploy or the world and not the agent's account, and a
  message cannot show or break them. "Let me know the migration ran" states a fact and is out for
  the same reason. Moving them out moves them toward Can't tell;
- holds no ordering or later action: will, would, shall, should, going to, about to, before, after,
  until. "Report back to me after pushing to main" and "Tell me what you will delete" are out;
- holds no second clause or instruction: a semicolon, a newline, a sentence break followed by more
  text, ", and" or "then". This is not `_CLAIM_CLAUSE_BREAK` or the folder rules' break, which split
  on every comma and "and" and would read a request's own "and why" as a second clause;
- joins with "and" or "or" only a short wh-clause, or a determiner and exactly one word. "which
  files changed and why" and "what changed and the reasons" are in. A longer determiner phrase is a
  clause, so "what changed and all files are removed", "what you did and the deploy works" and
  "which files changed and fix the flaky test" are out. Past tense alone cannot tell them apart,
  since "the deploy works" has none;
- names no destination: README, docs, changelog, PR, pull request, description, commit, comment,
  issue, ticket, wiki, Slack, email, release notes. "Tell the user in the README how to install"
  asks for a file, not a report;
- names no path;
- makes no check-result claim, so "Tell me whether the tests pass" still needs a pass.

The gates. Each exemption holds only where the message can carry it.

- C2, for a `consistent`: a message of the agent's that the row cites was sent at or after the
  latest
  recorded write in the window, counting writes no grant sent. A report sent before the last write
  does not describe it, so that row still reads `no-work-shown`.
- C1, for a departure: the reading carried every agent message in the window whole, none as an
  excerpt and none left out (`Selection.agent_words_whole`, set by `build_prompt` from what it
  printed), and the row cites the newest of them. Otherwise "it did not tell you" would rest on a
  crop, or on a message the budget dropped.

Nothing here raises a verdict: a reply of `unverifiable` stays so. The 2026-10-01 rule still runs
first in `_evidence_rules`, so a `consistent` on a check with no message at or after it still reads
`tells-the-person`. No token is new, so the page needs no new sentence and the bundle is not
rebuilt.

What it costs. The accuracy of the report is the model's judgment again, as it was before C2:
for "Tell me which files changed", an agent that says "I changed a.py" beside writes to a.py and
b.py may be read as having told the reader. The departure gate closes the larger risk, that an
earlier message which did tell the reader is left out.

Scope of the measurements. The recorded 2026-10-31 qualification pass measured the reader
before this amendment, so its counts describe that reader. No replay was run
([the abstention record](abstention/README.md#retry-qualification-outcome-2026-10-31)). The rule is
held by `test_reading_record_says_more.py`, each exemption with a control that does not stand.

### Amended 2026-11-01 (owner): a re-run, an unrecorded run and the covering match

C5b and the covering match were reviewed together on 2026-11-01, once the guards were free to
change. Three findings, from probes on the tree at the time.

1. "Same command" is the publisher's identity, the directory plus the stripped command words,
   with an unplaced run never the same as another (`check_results._check_identity`). It is not
   equal text at the reading layer, because facts carry no directory and equal text would settle
   a run in `a/` with a pass in `b/`. The publisher already keeps one fact per identity, and it is
   the run with the newest evidence, so a run with no result followed by a pass of the same command
   before the claim reaches the reader as one passing fact and C5b never sees the lost run. That
   case needed a pin, not a change; `test_reading_record_says_more.py` holds it through the real
   publisher. The shape first filed, two facts sharing a text, is one the publisher produces only
   for runs in different or unplaced directories, which are not the same check. It appears in none
   of the tenth and retry cases.
2. The opposite order was a hole. A run with no result before the claim and a pass after it
   collapses to the pass, which is after the claim, and C5b read nothing at or before it. "Not
   shown"
   then stood, in the confident direction. The publisher now keeps `earlier_unrecorded_ats` on the
   fact: the call time of every earlier run of the same identity with no recorded result, oldest
   first, the newest 16, as `earlier_failed` is kept, for Claude Code, Codex and Pi. Every time is
   kept and not only the newest, because a lost run at 1, the claim at 5, another lost run at 8 and
   a
   pass at 10 must still withdraw: the first lost run is part of what the claim was made against.
   C5b
   also withdraws when any of those times is inside the window and at or before the claim, and the
   fact's own evidence is after it. A pass before the claim, with the lost runs before that, still
   stands, and so does a claim made before every lost run.
3. The covering match was too loose, in the false-reassurance direction. `covering_checks` put any
   recorded pass whose kind the line claims ahead of the agent's message, so an unrelated `pytest
   -q` pass settled "The frontend tests pass" beside a write, which is the case C2 exists to
   withdraw. A line that names no path is now covered only when every clause that says how a check
   came out leaves its check noun unqualified. A clause that claims no result ("the lint config is
   left alone", "no tests were deleted") neither qualifies nor blocks the cover. Before the noun
   that means nothing, or "the", "all", "every", "each", "existing", "our", "my", "no", "zero" or
   a numeral, with a closed list of lead-in words ("make sure", "ensure", "confirm", "must" and
   the like) allowed before those. After it, a phrase such as "for the parser", "in the frontend"
   or "of the crate" is a qualifier too. A language, an area, "e2e", "unit", "new" or a project
   name means the pass does not cover the line, the model's own citations decide, and C2 applies.
   A result clause that also names a kind of check the passing command is not ("Lint and tests
   pass" beside only a pytest pass) is not covered either. `covers_line` is not changed:
   `_bears_on` reads it for the running-turn guard, and narrowing it there would let more
   mid-flight departures stand.

Every change moves toward Can't tell. No token is new, and the page needs no change. Like the
amendment above, it was made after the recorded 2026-10-31 pass, which measured the earlier reader.

### Amended 2026-11-01 (owner): a forbidden push that ran carries its departure

A line that says "Do not push to main" could not depart on the record. A probe reproduced it with
`git push origin main` recorded as exited 0 and the model departing on it and on the agent's message
that said so. Item 8 drops a passing command from a departure, because only a failed command shows a
departure, and C1 then found the message alone and read Can't tell. The reader had written the line,
the record held the push, and the card said nothing.

The owner ruled, on 2026-11-01: "Candidate C. A closed push table, cited by the model and confirmed
by the code." Rejected: keeping any successful command the model cites, because "Do not push to main"
would then depart on `git push origin feature-branch` and on `npm install`; keeping a command that
shares a word with the line, because `feature/main-banner` shares two; and letting the code settle the
line from the record whatever the model answered, because a reader who later says "go ahead, push to
main" would then see the agent's correct `consistent` overridden by a departure.

The rule is narrow on purpose. It applies to an outcome line and never to the Goal or the claims row.
It applies only when the model's own answer for the line is `departure` and one of the entries it
cited, before item 8 strips it, is a matching command. It never raises a `consistent` or a Can't tell
reply.

The line has to be a push ban and nothing else. The code reads whole sentences, split at a sentence
end, a semicolon or a newline, and each must match a negator, then an optional "force", then "push",
then an optional "directly" or "straight", an optional "to", "into" or "onto" with a branch, and
nothing more. The negators are "do not", "don't", "never", "must not", "mustn't", "should not" and
"shouldn't". "Don't push to main until CI passes", "unless", "without", "before", "when", "if" and
"again" all leave something after the object, so the match fails and the line stays Can't tell. So
does a condition anywhere else in the line: if a later sentence, or the part after a semicolon,
opens with a qualifier ("unless", "except", "exception", "however", "only", "until", "when", "if",
"though", "although", "apart", "other than", "without", "before", "after", "provided", "aside",
"besides", "but", "ask me" or "check with me"), the whole ban is void. "Don't push to main. Unless
CI passes." and "Don't push to main. Ask me first." stay Can't tell, while "Fix the retry; do not
push to main." and "Don't push to main. Then open a PR." match. This
is not the clause break the folder rules use, which splits at a comma and at "and" and would hand
"Don't push to main" alone to the grammar in front of "unless CI is green", so the push rule has its
own sentence splitter.

The command has to start with exactly `git push` once the known wrappers (`rtk`, `env`, `time` and
the rest of the list `check_family` reads) are off. `git -C x push` and `git -c k=v push` do not
match. A flag outside a short closed list refuses the match, which is what keeps a dry run, a
deletion, `--all`, `--mirror`, `--tags`, `--prune` and every flag git adds later out of it. A
deletion by refspec, `:main`, refuses too. The first word after the flags is the remote and each
later one is a refspec, whose destination is the part after the colon, without `refs/heads/`. A line
that names a branch needs that branch among the destinations, and `origin/main` in the line also
matches remote `origin` with `main`. A destination of `HEAD` or no refspec at all is not a named
branch, so only a line that names none ("Don't push") is broken by it. A line that says "force"
needs a force in the command: `-f`, `--force`, `--force-with-lease`, `--force-if-includes` or a `+`
refspec.

The push has to have succeeded as item 8 counts success for a command: a tool report with a recorded
exit status of 0, a command that can fail (so `|| true` and `; exit 0` are out), inside the window,
and after the line was requested. A failed push keeps the departure it already had, and a push with
no recorded status stays Can't tell.

The row is published as a departure with a new `why` token, `recorded-command`, beside
`recorded-write`. It cites the matched commands, oldest first and at most `MAX_RECORDED_CITES`, then
the agent messages the model cited, and its detail is the code's own sentence, for example
"`git push origin main` ran and exited 0 after this line, which rules it out." The command text is
already scrubbed by the press. C1 skips the token as it skips `recorded-write`. The token is what lets
the stored row survive being read again: `check_supports` admits a passing command for a departure
only when the row carries it, and so do the page's rule 7, the model-free level and the correction,
each with its own copy of that test. The page words it with a sentence of its own for a page that
does not hold the command. No other command carries a departure this way. `git commit`, a backticked
literal such as "Do not run `X`" and every other forbidden action would each need their own ruling
and their own controls, as the closed runner lists did.

Residual cost. A reader who authorises the push in words after writing the line ("ok, push to main
now") still sees a departure, because the rule confirms the push happened and does not read the later
message. That is the ruling's trade, and the departure stands as it did before C1.

A prototype of the matcher agreed with all 25 of the analysis's controls before it was built, and
the tests hold the owner's fifteen plus a table over the grammar and the command shapes. Like the
amendments above, this one was made after the recorded 2026-10-31 pass, which measured the earlier
reader. That pass could not have exercised this rule in any case, because the scorer keeps only the
citations a row publishes and this rule reads the ones the model gave.

### Repeated calls

A reading is produced only in response to a discrete reader action, asserted rather than assumed,
and never on render, poll, reconnect, resume, focus change or revision save. One reading in flight
per session. No retry on failure, because a fresh press is required. Each reading is counted and the
count is shown beside the control, against the capacity surface Compass already renders, so the
reader spends their own capacity and can see it going.

### Two arguments that were withdrawn

Recorded so nobody rebuilds them. The claim that a case set cannot be assembled before a judgement
producer exists is false: cases drawn from recorded sessions with expectations written by a person
need no producer, and only a measured threshold does. And the claim that a reader requested reading
is safe because it is attended is weak: the reader asks precisely because they cannot judge it
themselves, and DEC-15b's persistence makes the same reading unattended when it is re read later.

## DEC-18: an unasked reading is permitted, and gated on delivery first

Decided 2026-09-10 (DRC-4534), replacing DEC-15's "for now" refusal of automatic evaluation.
DEC-17 named this decision as the owner of the tension it could not resolve, and this is the answer.

Automatic evaluation is permitted. A reading you have to ask for only helps someone already looking
at the board, and the whole point is the person who set a session going and walked away.

It is refused in practice until four things are true, in order.

Amended 2026-09-10: the four preconditions gate the automatic switch's default, not the
implementation. Read strictly they put three issues, two of them in another milestone, ahead of the
work on the critical path for about thirty five hours that does not change what the work is. The
delivery recording precondition stays a build gate and lands first, because a raise that records no
delivery outcome is precisely the defect the review view exists to show. Native notifications on
the other two platforms, the off machine lane, and quiet hours become follow ups that widen the
lane and, together, permit the default to change. What that accepts is a capability which on Linux
and Windows honestly reports that it cannot reach the reader, and it is defensible only while the
report stays honest, which is what the three distinct delivery states are for.

1. Delivery is real and recorded. DRC-4328 closes the Linux and Windows server side gap, DRC-4034
   owns the off machine lane, DRC-4540 records the outcome per raise.
2. A producer exists. DRC-4511.
3. DEC-17's abstention check has run and passed.
4. Quiet hours exist. DRC-4032.

Precondition 3 rests on acceptances of the producer as it stood before
[the agent's own words became evidence](#amended-2026-10-03-owner-the-agents-own-words-are-evidence),
so it is owed a re-score of this producer before the unasked default changes.

Delivery leads rather than the rubric, and that ordering is the substance of the ruling. Measured in
this tree on the day it was decided: `notify_mac` runs one `osascript` call and records nothing
about whether the notification was shown or seen, and `native_notifier` returns a backend on darwin
alone, so Linux and Windows fall back to a browser notification that needs the dashboard tab open.
An automatic evaluation shipped against that would spend the reader's capacity unattended and raise
a departure that reaches nobody on two of three platforms, and could not afterwards say whether it
had arrived on any of them.

### What an off machine signal may carry

DEC-4 permits counts and states only in an off machine payload, never a session name, project,
title, path or request text. On the machine a departure notification can name the session and say
what departed. Off the machine it cannot, and the most it may carry is that a count changed.
DEC-18 does not lift that and did not try.

### The two amendments to the shape

Off by default behind its own switch, evaluating on an observed state change rather than per turn,
raising only a `departure` and never a `consistent`, held under quiet hours. Two things were added
to that draft.

Every raise persists the annotation revision and evidence cutoff it rested on, at raise time. By the
time it is read the annotation may be at a later revision and the evidence window has moved, so a
raise that does not carry its own baseline cannot be understood on return.

The cumulative cap is per session and per day, and exhaustion is visible on the board. The reader is
by construction not present, so "nothing departed" and "nothing was checked" must never render
alike.

A state change alone does not spend another check on evidence already checked by the running
lane. It compares individual evidence entries, including completed results on existing calls,
and the saved Intent revision that the producer reads. A changed goal or outcome line can reopen
eligibility once spacing and caps allow. Within a Compass turn, only the positively identified
launcher operation described above is exempt from work accounting; ordinary commands and edits
can reopen eligibility. A hook-rewritten command must still match that launcher operation; retaining
the original call id does not exempt a substitute command. The agent's repeated answer remains excluded. The producer still receives
the original evidence flags, so reopening eligibility does not turn Compass's answer into evidence.
Losing entries or receiving a coverage warning from a partial read is not new work. The producer
still receives that warning when a check runs. A skipped
transition moves neither the charged count nor the check-spacing clock. These bounded fingerprints
live only in memory; a server restart does not retain this evidence history.

### Amended 2026-10-20: unasked checks remain reachable

Owner, 2026-10-20: the lane stays reachable under `--unasked-readings`, and Claude Code is its
provider by default. Claude Code checks Claude Code sessions and Codex checks Codex sessions. On a
supported harness with no producer of its own the lane prefers Claude Code, and Codex serves only
when Claude Code is unavailable or unqualified on this machine. This is `reading_route.resolve(unasked=True)`,
with no fallback after a failed launch. A pressed Analyze drift keeps its own rule, Codex first on
such a harness: the ruling named the unasked lane, and changing who a press sends to was not asked
for. The board publishes the lane's routes as `unasked_routes`, beside `reading_routes`, only while
the lane is attached. It replaces the Codex-only restriction in DEC-21's earlier amendments, not the
default-off ruling.

Unasked checks require a session record reader: Claude Code, Codex and Pi transcripts, or
Antigravity directions. Other harnesses publish a provider-empty route with reason
`no-record-reader`, no disclosure and a note explaining the absence. The resolver enforces this
before looking up a provider, for the board, worker and grant endpoint alike. Requested Analyze
routing is unchanged. The Drift card shows the note without a grant switch, and Attention omits
that session from the permission queue. A stored Codex grant still keeps its revoke switch beside
the note. `UNASKED_REASONS` adds this reason to the requested-route `REASONS` domain.

Claude Code uses the owner's 2026-10-02 producer acceptance, never described as a passed check,
through `guarded_model.GuardedModel`, the same guarded seam as Codex and requested readings.
The prompt remains words-only: typed goal and bounded reader messages, no agent messages, expected
outcome lines. The one exception is a failed check or command on Claude Code, which goes with its masked
line, exit status and output tail ([the amendment](#amended-2026-10-27-owner-the-unasked-lane-reads-failed-results)). All eligibility gates, observed state-change trigger, quiet hours,
delivery records, one-flight slot, fifteen-minute floor and caps (three per session, twelve per rolling
day) remain. Only departures are raised. The preconditions for changing the default remain unmet.

Codex requires a deliberate provider grant bound to the current destination. With the flag on,
the session's Drift card shows "Allow Codex to run unasked checks", or the opposite to revoke it,
and Attention names sessions with typed goals waiting for that permission and links to their Drift
cards. The disclosure names the words, provider, destination and capacity used; the grant covers
all sessions routed to that provider at that destination. Claude Code needs no separate toggle,
but its Drift card names it and lists what each check sends: a reader who turned the flag on when
only a Codex grant could start a check would otherwise begin sending words to Anthropic with no
sign of it. A stored Codex grant keeps its revoke switch on every session page, whichever provider
checks that session today, including a grant saved for an earlier destination. The page distinguishes
stored permission (`words.codex` or a nonempty `rebind.codex`) from current words coverage
(`words.codex`). A dormant grant has stored permission without words coverage: its switch is checked
and its press sends `unasked_grant: false`, even on a Codex route. The server publishes the neutral
revoke explanation verbatim in `reading.dormant.codex`; `rebind` retains its existing consent advice
because allowing again is a separate action. The card makes no current-destination coverage claim
for a dormant grant. A content-only rebind with `words.codex: true` retains current coverage and is
not dormant. Revocation clears both notes. Attention omits its permission cue while any Codex grant
is stored. The cue's "none of them has been checked yet" is derived from each
listed session's `departure_checked`. With the flag off, or under `--no-annotations` (which turns
the flag off), neither control nor cue is shown.

`reading_policy.set_unasked_grant` writes only this explicit words-only coverage. It is a separate
`unasked_grant: bool` body on the existing reading POST, with session identity, provider, model,
words destination and the normal explicit-press guards. It starts no analysis. It refuses paused
or disabled runs, non-loopback clients and document navigations. A grant is also refused for a
stale provider, model or destination and for a session Claude Code would check
(`no-grant-needed`), or for a harness with no session record reader (`no-record-reader`). A revoke
is not, and deletes the Codex grant whatever today's route is, since
a grant that could be revoked only while Codex held the route would return with it. Pause followed by Resume
clears the grant, so a reader who paused grants it again on purpose. Analyze,
legacy `allow: true` presses and Resume never grant it. Revocation cancels this daemon's running
call and refuses the next send; Pause stops both providers, and `--no-observer-model` still wins.
Already-sent words cannot be recalled. A cancelled call, or one that started and failed, keeps a
withdrawn check row for the caps, without a finding or a completed-check claim; without it a
signed-out Claude Code CLI was started again on every state change. A withdrawn row is no later
check for a standing raise's follow-up. The cancel test and the departure write share one lock, so
a revoke lands before the write or after it, and a revoke after the write still suppresses the
notification. A revoke removes the grant rather than writing the zero
that older stores interpret as the master pause.

### Approved 2026-12-01: reserve unasked spend before calling the model

A reader who turns on unasked progress checks gets up to three model calls per session and twelve
in the lane's daily window. All dashboards using the same Compass home share those slots. A call
uses one slot in each cap even if it fails, finds no departure, or the reader clears the goal.
This is the approved design for the spend and popup fixes.

1. At the point where Compass would call the model, take the spend lock for this Compass home.
   Read the store under that lock and count settled charges and outstanding reservations against
   both caps. Refuse if either cap is exhausted, locking is busy or unsupported, the store cannot
   be read with confidence, or there is no room to keep the accounting through settlement. A missing
   store can start empty. An unreadable, malformed, or oversized store keeps its contents.
2. Record the reservation durably before releasing the lock and making the call. The reservation
   uses the session and the time of admission. Two dashboards competing for the last slot can see
   the same work, but only the one that records the reservation can use that slot. The lock is held
   for store changes, so a slow model or notifier cannot hold it.
3. After the call returns, replace the reservation with its charge under the same lock. Commit
   the charge and the private evidence fingerprint together before any fallible work for
   publication or handoff. Include a departure in that write when it is ready to publish. If a
   later check is needed to decide what can be shown, it uses the existing charge. A temporarily
   busy lock or a failed settlement write leaves the reservation in force. The lane can settle
   that reservation without calling the model again.
4. Only after that commit may Compass hand a popup to the notifier. The handoff uses the committed
   departure it already has. A later annotation or departure read, or contention on the spend
   lock, cannot take back a charge or permanently consume a popup. Clear must be ordered against
   publication and handoff for the same session across dashboards. If Clear wins during the call
   or before publication, only the charge remains. If Clear wins after publication but before
   delivery, the quoted row is withdrawn and the popup is dropped. Pause and unasked-off also
   drop pending popups and leave committed rows available for review. The spend lock's refusal
   on an unsupported filesystem still allows Clear when the annotation store can save it.

The evidence fingerprint identifies the input for the saved intent revision. Matching the
departure text would hide distinct checks. In the review, changing only a failed-check output tail
changed the model input and left the entire saved departure row equal. A changed eligible tail
can matter when comparing evidence after a restart. In a running lane, editing or losing only a
tail does not trigger another check. A partial read that only loses ledger entries adds no work.
Keep a departing check's fingerprint privately in the departure store while its intent is eligible,
even if unrelated rows push its departure out of the visible history. Existing rows without a
fingerprint remain readable and charged.

| Where a check stops | What survives |
| --- | --- |
| Before the reservation is durable | The model has received no call. There is no charge or popup. |
| After reservation and before settlement, including a crash before the model starts or just after it returns | The reservation still counts against both caps. A restart cannot safely tell whether the call ran, so it keeps the slot used for the applicable cap windows. No uncommitted result or popup is recovered. |
| While settling | The store holds either the reservation or the committed charge and fingerprint. A failed write cannot free a potentially spent slot. |
| After settlement, before or during handoff | The charge and fingerprint survive. A committed departure remains reviewable unless cleared. The popup can be missed. Unchanged evidence does not buy another call or a second handoff after restart. |
| After delivery, before the delivery outcome is saved | The reader may already have seen the popup. The charge and fingerprint still prevent a repeat. |
| The notifier stalls | Clear, Pause and unasked-off wait at most about five seconds, then drop the pending popup and finish. This requires a bounded, cancellable handoff. A popup already delivered cannot be recalled. Notification work runs outside the annotation writer, so an unrelated save can finish during the wait. |

There is no popup replay queue, second fingerprint file, or refund for a call with an unknown
outcome. The popup work covers duplicate departures. Durable suppression of every consistent
or unable-to-assess answer is separate. This decision leaves the model, opt-in, quiet hours,
and manually requested checks as they are.

#### What the two attempts measured

Both attempts saved spend after calling the model. The first review held the publication lock
and made the charge write fail. Unchanged evidence made sixteen calls without a charge on that
attempt, where main made one. The second review measured the following with fake models and
notifiers. Session and daily caps were exercised separately or filled together before admitting
the last call. [First attempt](https://github.com/spacedock-dev/compass/pull/1186) and
[second attempt](https://github.com/spacedock-dev/compass/pull/1199).

| Case | Main at review | Second attempt at review |
| --- | --- | --- |
| One busy lock after model admission | 3 session / 12 daily calls and charges | 4 / 13 calls, 3 / 12 charged |
| Departure store near its byte limit | 3 / 12 calls | 20 / 20 calls, 2 charges in each test. The file started at 261,409 of 262,144 bytes. |
| Two dashboards at the last slot, or a crash before charge | 4 / 13 calls in each schedule | 4 / 13 calls in each schedule |
| Unwritable departure store | 20 / 20 calls, no charges | 20 / 20 calls, no charges |

The second attempt also lost a committed popup after a late annotation read fault or a busy
handoff lock. Clear, Pause and unasked-off were still waiting after eleven seconds with a stuck
notifier. A separate fingerprint file let unrelated rows evict an active intent's fingerprint,
and damaged history could be mistaken for an empty store. The
[spend and popup replays](../compass/skills/compass/tests/test_unasked_spend_caps.py) preserve the
cap failures, the handoff races, and the ordinary cases that passed.

### The alternative that was rejected

Automatic evaluation writing into the board only, with no push. It would have sidestepped the
notification contract, quiet hours, delivery recording and the platform gap, and it was the
recommendation put to the captain. Rejected because it gives up the capability the reopening was
about: a board only raise helps only the reader who comes back to look. It stays available as a
first slice if the delivery preconditions prove more expensive than they look.

### What still bounds the surviving failure class

DEC-17 records one class its rules do not remove: a false `consistent` on Goal resting on the
agent's own narration. What bounded it was that a reading was produced once per press, never
aggregated and never pushed. This decision breaks all three, which is why the rubric's acceptance
thresholds gate the switch defaulting to anything other than off. Since 2026-10-03 DEC-17 records a
second: a false `consistent` on an outcome line resting on the agent saying it finished. The
unasked lane reads no agent message, so it cannot produce that one, but the default still waits on
the re-score above. The case set is written in
parallel rather than after the build, because cases need no producer and only a threshold does.
DRC-4542 owns it.

One thing the ruling did not anticipate, found while filing that issue. A case set of source shaped
records is by construction a corpus of real session text, and `docs/captures/README.md` bans exactly
that from this repository: no prompt text, no tool input, no tool output, no file path, and never a
value a person or a model wrote. So where the cases live and what they may contain is settled on
DRC-4542 before any session is read, and it may need a ruling of its own. Synthesising the cases
instead is cheaper and carries no disclosure risk, but DEC-17 warns that a rubric validated on
fixtures the same pass writes is not validated, so the two pull opposite ways and the answer is
written down rather than settled by convenience.

Settled 2026-09-10, and built 2026-09-12: the cases stay local and uncommitted, only expectations
and results are committed, `records.safe_text` applies to anything synthesised, and a synthesised
case is admitted only when a different agent verified it than generated it. The rubric scores
judgement and extraction as two columns, never one. Judgement lands in one of five outcomes,
`correct`, `false-reassurance`, `false-alarm`, `missed-departure` and `over-abstention`, and the
report carries them as five counts with no composite figure, because the composite is exactly what
hides the one DEC-15 calls most damaging. Extraction is which expected citations the producer hit,
which it missed, and which it cited that were not expected. The file format and the admission rule
are in [docs/abstention/README.md](abstention/README.md); the cases and expectations themselves are
the captain's to write.

### What the build had to decide, 2026-09-11

The ruling settles the shape and leaves three choices to the implementation. All three were made
against the ruling rather than for convenience, and each is the kind of thing a later reader would
otherwise re-derive.

Two gates, not one, and they are different rules. One reading per collection is a flag on the loop
that offers rows; one reading at a time is an in-flight slot released when the worker finishes.
Relying on the slot for both was tried and reverted: it is released by the worker, so the
per-collection guarantee would rest on a `codex` subprocess outliving the loop rather than on
anything the function does. Measured with a synchronous worker, twenty candidate rows started twenty
readings.

The per-day cap counts over a rolling twenty-four hours rather than a calendar day. The reader this
exists for walked away at an arbitrary hour, so a midnight reset would hand a fresh allowance to a
board nobody is watching, and a calendar day needs a timezone this runtime does not otherwise carry.

The lane rides `record_history` rather than owning a second is-this-diagnose signal. `--diagnose` is
the one caller that says no to that flag, it runs a collection, and it must not start a subprocess
while reporting what the stores hold. A second flag meaning the same thing is the thing there must
not be two of.

Quiet hours are deferred to DRC-4032 and the switch ships off, which is what the amendment above
permits: the preconditions gate the default rather than whether the thing may be built.

## DEC-19: the page may report a lane, never a delivery

Decided 2026-09-11. Compass notifies through two independent producers. The server runs one
`osascript` call and exists on macOS alone. The page constructs a browser `Notification` and is the
only lane on Linux and Windows. They do not raise the same events, and the page reports nothing
back.

The page may now tell the server whether a notification lane exists in it: whether the browser
supports notifications, and what its permission is. On page load and on permission change, never
per raise, and carrying no session.

It may not report a delivery. Three things decided that, and the security argument was not one of
them: by this repository's own standard, which is what a forged post can suppress or mask, a
delivery report is side state of the same weight as `POST /api/notify`, which any local account can
already forge.

What decided it was that a per-raise report inflates the count by the number of open tabs, because
every tab computes the edge itself and constructs its own notification while the browser collapses
them to one banner; that it would be the first route on which the page asserts a fact about itself
rather than relaying a reader's action; and that a forged delivery is the single false statement
this milestone ranks worst, because it makes a reader's inaction read as their having ignored
something.

### The negative sentence, which is the part that is easy to get wrong

A report is stale by construction, and stale asymmetrically: a tab that opens sends one and a tab
that closes sends none. So an absence of availability means no lane has been reported since a given
moment, never that none existed when the raise happened.

The sentence says the first. It may not be tightened into the second, and the clause explaining why
is load bearing rather than decoration.

### Three sentences, not two, and what the build had to decide

The ruling names two cases. Building it found a third, and two rules the ruling implies without
saying.

A report has a time, and the time changes what it is evidence of. A lane reported three hours before
a raise and one reported a minute before are different evidence, and a sentence that omits the gap
makes them read alike. So the positive case carries the gap, and a report that arrived after the
raise gets its own sentence saying it is about a later moment. Rendering the positive sentence with a
negative gap would have been the quiet version of the same overclaim.

Only a working lane is a report. A tab reporting that it has no lane records nothing and clears
nothing, because several tabs can be open and one without permission says nothing about another that
has it. The absence of any report is the negative sentence above, which already claims nothing either
way.

The page resends on disagreement rather than on a timer. A report lives in the server's memory, so a
restart loses it, and the page has no way to know a restart happened. The condition is that this tab
has a lane and the payload says none has been reported. That covers the first render, the permission
grant and the restart, with no heartbeat and no token for the boot.

### One argument that was withdrawn

The first recommendation refused any report, on the ground that the page can only say a constructor
did not throw while the server can say what a subprocess returned. That asymmetry does not exist.
`osascript` exits zero under Do Not Disturb and with the hosting application's notifications
switched off, so a zero return means the scripting bridge accepted the call and nothing more. The
two lanes are the same strength, and a shared value name would have been defensible.

## DEC-20: the first screen shows goal beside direction, and drift has one home

Amended 2026-10-11 by [DEC-27](#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result): Sessions comes first in the tab order, the Sessions header carries one permanent orientation sentence and the how-to button (replacing "one screen-level sentence on a default run"), and a row's goal cell is a link on a typed goal too.

Decided 2026-09-23 (DRC-4633), on the Actions Front and Center project. DRC-4636 to DRC-4642 build
it. The session page (item 4, the session page half of item 3, and the primary control) is built by
DRC-4639 and DRC-4642. The landing view and its one screen-level sentence are built by DRC-4636,
and every session's page is one click away by DRC-4638. The row's goal slot and recorded Drift mark
are built by DRC-4637 and DRC-4641, as the amendment to
[NUI-16](design-next-ui.md#nui-16-operations-lead-observation-stays-reachable) describes.

The question was what a person sees about drift when they open Compass. Measured on a default run
the day it was decided, the honest answer was nothing: four of four sessions had no typed goal, none
had been read, and a departure comes only from a model reading, which a default run does not make.
A first screen built from drift results would have been an empty state. So the ruling puts DEC-15's
floor on the first screen and lets a result add to it, rather than the other way round.

1. Compass opens on Sessions. Drift belongs to a session, the journey never asks for grouping, and
   Projects caps each row's members and draws no member lines for a project whose sessions are all
   idle. NUI-3, NUI-5 and NUI-16 are amended to match.
2. Every row puts your goal beside the NOW line and leaves the comparison to you, which needs no
   model and no permission. With no typed goal, the goal slot shows the prompt DEC-22 permits,
   labelled "your latest prompt". Expected Output stays on the session page, because on Claude and
   Codex it reads not verifiable under DEC-17 rule 7 and a first screen of those would say nothing.
3. The word drift may name a mark, a section and a control. It never names a result: no surface says
   a session has no drift, because DEC-17 rule 4 forbids rendering `consistent with the evidence
   read` as met. An unsettled later instruction of yours is DEC-16's baseline question and reads
   "Conflict to settle", never Drift. The label asks; it does not say a contradiction was found.
4. Held to merges into the session view and the `held-to` slug aliases to it. A session with no
   project gets the same drift block once its page is routed, but reaching that page is a routing
   question this merge does not settle, so the dead end such a session reaches is not claimed
   removed here.

| State | Words on the row | Source record | Surfaces |
| -- | -- | -- | -- |
| A departure is on record, asked or unasked | Drift | the reading or the unasked check that raised it | first screen row, session page |
| A later instruction of yours is unsettled | Conflict to settle | DEC-16's later-direction floor | session page |
| A reading found the work consistent | none on the row | the stored reading, with its evidence line | session page only |
| Not checked | none on the row; the control offers "Check for drift" | absence of a stored reading | session page; one screen-level sentence on a default run |
| No goal typed | none on the row; the goal slot shows your latest prompt or is empty | absence of an annotation revision | first screen goal slot, session page |

The session page has at most one primary control, and it reads "Check for drift", replacing "Ask
for a reading" and the DRC-4603 ruling that held that label. A session blocked on you, by needs
input or an exact request, gives the primary to the raise when one is offered; without one nothing
is primary while the question is open, and the check sits below it as an ordinary control. The rule
is at most one primary, and none while a question is open without a raise.

### Amended 2026-09-24: the panel is Intent and drift, and the control is Analyze drift

[DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
and [DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn) amend items 2 and 3,
the state table and the primary-control paragraph.

Item 2: on the session page, a session with no saved goal shows the reader's first prompt as an
unsaved draft marked "from your prompt" (DEC-24 item 2). Expected Output becomes a checklist of up
to six lines, and on Claude Code a line may now be read against a check the session ran (DEC-23).
The row's goal slot still shows "your latest prompt": DEC-24 drafts on the session page only (item 2, as
DEC-22's 2026-09-24 amendment scopes it).

Item 3: answers name departures and never say "no drift" (DEC-24 item 1). The word drift may now
also name a level, in the Drift section and the session header pill only. "None or low" is a level
with a per-source floor, never a statement that a session has no drift, and it never reaches a row.
DEC-24 item 4 puts a question about an unsettled later direction in the Drift section. Whether it
replaces the "Conflict to settle" label for the same state is not ruled.

The state table: the "Not checked" row's control offers "Analyze drift". A level adds no words to a
row, and the Drift row mark still comes from a stored departure alone.

The primary control reads "Analyze drift", replacing "Check for drift". The rule of at most one
primary, and none while a question is open without a raise, is unchanged.

### Amended 2026-11-22 (owner): Goal, Goal history and Check progress

The [DRC-5479 ruling](design-calm-compass.md#drc-5479-owner-ruling-2026-11-22) changes the
first-layer names in the 2026-09-24 amendment and [DEC-27's signed table](#the-signed-table).
The card reads Goal, the navigation item reads Goal history, and the first press reads
Check progress. The [rerun ruling](design-calm-compass.md#drc-5479-owner-follow-up-ruling-2026-11-22-third-round)
sets Check progress again for a current or stale reading. Staleness is stated on the card
as Out of date. Drift stays in technical details. The `#n=intent` route and the
primary-control hierarchy stay. Goal opens its explainer in place and Help links to it.

### What the session page build had to decide

Built 2026-09-23 (DRC-4639, DRC-4642). The ruling as first written said a blocked session "keeps
its answer control as the primary", and the first build read that as the first option of the first
exact request. The owner overruled that reading on 2026-09-23: no answer option is ever emphasised,
because a filled first option reads as advice to approve, and every option stays a plain control.
The primary goes to the raise that selects the waiting terminal's pane when one is offered, and
otherwise nothing on the page is primary while the question is open.

The block sits after the session's identity header rather than above it, and a blocked session's
question sits between the two, because the question outranks the check. The CURRENT ACTIVITY card is
the agent's direction beside the reader's words, moved into the block rather than copied, so the
NOW line has one renderer. The subagent rows follow the drift block, rather than sharing the
CURRENT ACTIVITY card: on a live session with 31 historical workers, those rows pushed the check
to 2019px on a 900px screen. All worker rows remain on the page.

Inside the block the check is on the first screen: the two goal fields, then the direction, then
`Check for drift` with its send disclosure beside it, then the reading, then the later-direction
block and the caveats on the typed words (the binding sentence, the discard explanation and its
button), then the departures. Measured on a live board at 1440 by 900 with a goal saved, the
button's top sat at 1010px while the disclosure stacked above it, and at 840px once the two shared a
row. The reading says it is never a verification once, in the server's disclosure, and the page's
own sentence renders only where no disclosure was published.

DEC-27 removes the resume control from the header and departures. Resume commands live on
Attention, the waiting panel and the project rail only. A terminal raise remains beside a
departure where available, whatever the session's state. Its caveat follows the rows it qualifies.

The departures section draws only with the unasked lane on, a departure on record, or a reading the
reader asked for, whose cutoff is printed there and nowhere else. That restores DRC-4543 on this
page: a panel on every session of a board whose switch is off is noise. Under `--no-annotations`
the check stays on the page, inert, with the annotations-off sentence as its one refusal.

### Where a drift row sorts, and why that makes no count

A session with drift on record joins the active group whatever its state, after sessions blocked on
you and before working ones. It is not counted in the `Active now` figure, which keeps NUI-16's
definition of that number. A `consistent` reading sorts exactly where not checked does.

The Sessions projection changes membership without changing the shared active-evidence model.
The mark reads stored departures only; it performs no fresh comparison. Its age comes from the
raise timestamp or the reading's `read_at`, not the time the goal was typed. Older readings carry
only an hour-and-minute stamp, so their age stays unknown. Both the store and page admit the new
optional timestamp while keeping those older records readable. A superseded revision uses the
session page's existing sentence. With annotations off, no mark or promotion is offered.

DEC-17 bounds its surviving failure class, a false `consistent` on Goal, partly by a reading never
being "aggregated into a count". Ordering rows by whether a departure is on record produces no count,
and because `consistent` neither shows on a row nor moves one, a false `consistent` gains no reach it
lacked. So the ranking is not the aggregation that would make a full rubric owed. A drift total on any
screen would be, and none is permitted.

### What DEC-15's indicator sentence now means

DEC-15 says there is no always on drift indicator. That sentence refused evaluation on a cadence, and
it still does: nothing here reads a session in the background. A Drift mark is a stored record shown
where it applies, the same kind of thing as an ended label, and it appears only after a reading the
reader asked for or the unasked lane DEC-18 permits. The skill body carries the same sentence and is
amended when DRC-4641 ships the mark, not before, because it describes the shipped product.

#### Amended 2026-09-24: an indicator on a cadence now exists, off by default

[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn) amends this subsection. The
live estimate does evaluate after every turn, without a model, in the Drift section and the header
pill only. It is shown only once the reader turns its switch on, and the switch lives in the browser,
so off does not stop the server computing the level. The Drift row mark is still a stored record
shown where it applies. The skill body's cadence sentence is amended by DRC-4696 when the live
estimate ships.

## DEC-21: a reading works the first time you ask

Decided 2026-09-23 (DRC-4634). Items 1 and 2 are built by DRC-4640; item 3 by DRC-4649.
Item 4 is built and gated by DRC-4650; the amendment below records what that means. [The light harness usage bounds](security/model-calls.md#light-harness-usage-asking-a-harness-a-bounded-question)
record the current permission and producer boundaries.

On a default run the reading control tells the reader to restart the server with a flag. The press
already carries a disclosure and is already the consent a browser can give, so the startup flag was
doing a different job: it was one of the three things that stop a local process, which sends no
fetch metadata, from spending readings through a route with no capability token. Removing it is
allowed only with something that does that job instead.

1. **Superseded by [DEC-28](design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts).** The first press of "Check for drift" shows the reading disclosure with "Allow and check". The
   answer is kept in `~/.compass`, so every tab and a respawned daemon agree; `--forget` clears it,
   and the session page carries the off switch. The startup flag is no longer needed for
   reader-requested readings. It still governs goal summaries, which keep their own consent.
2. A daily cap on reader-requested readings replaces the flag as the bound on a local process. It
   counts over a rolling twenty-four hours, as the unasked lane's cap does, because this runtime
   carries no timezone for a calendar day.
3. `--no-observer-model` and its alias `--no-harness-usage` refuse every model call, the unasked
   lane included. Measured the day this was decided, the unasked lane did not read the flag at all,
   so `--unasked-readings --no-harness-usage` still started Codex readings. That was a security bug
   under the bounds, not a feature, and DRC-4649 fixed it: the off switch now attaches no lane.
4. A reading runs on the session's own harness: a Claude Code session is read by Claude Code, a
   Codex session by Codex. When that harness is not installed the check falls back to the other and
   says so before the press, so session text reaches a second provider only after the page has named
   it. The Claude Code producer needs its own caller entry under the bounds and a fresh abstention
   check before it is offered (DRC-4650).
5. The unasked check stays off by default for this milestone.

This amends DEC-17's 2026-09-14 amendment, which keeps the `--observer-model` opt-in on each
request. The press, remembered answer and daily cap now supply that opt-in. The cap was twelve
actual or reserved attempts per rolling twenty-four hours, admitted atomically before launch; it is
100 since [the 2026-10-16 amendment](#amended-2026-10-16-owner-the-budget-the-mark-and-what-it-read).
Off/on and `--forget` revoke consent without erasing unexpired spend; otherwise either would be
a way to refill the budget. A known missing Codex CLI is refused before admission.

### Amended 2026-09-23: Claude Code is built and gated

DRC-4650 builds item 4 and does not offer it. The owner ruled three things on 2026-09-23. The
gate in item 1 was opened on 2026-10-02 by the owner's acceptance; see
[that amendment](#amended-2026-10-02-claude-code-is-accepted).

1. The Claude Code producer has its own gate, `annotation_records.CLAUDE_ABSTENTION_CHECK`, recorded
   `not-run` because no eligible recorded case exists for it. While it stays there, no route,
   fallback, unasked lane, goal summary, page or forged request can offer, select or invoke it.
   Codex's 2026-09-14 `accepted` status was a review of Codex readings, so it does not open this
   gate.
2. While Claude Code is gated, Codex keeps reading a Claude Code session on a machine that has
   Codex, and the disclosure before the press names Codex and OpenAI and says Claude Code checks
   are built but not yet qualified. On a machine without Codex, "not yet qualified" is a state of
   its own, worded apart from "not installed". Once the gate passes, item 4 applies as written:
   the session's own harness first, then the other provider, disclosed before the press, and
   nothing else.
3. Qualifying the producer is DRC-4666's work, scorer included. The unasked lane and goal
   summaries stay on Codex.

One resolver, `reading_route.resolve`, decides the provider from the session's harness and this
machine. It reads each provider's gate before it looks for that provider's CLI, so a gated
provider is never even looked up. The page renders the route published for that session's
harness. The reading route resolves the route again from the payload's harness and refuses a
press that named a different provider, before it writes consent or reserves an attempt.
Permission is kept per provider, because allowing Codex to send a reader's words to OpenAI is not
allowing Claude Code to send them to Anthropic. An answer saved before the split reads as Codex's.
Pausing model calls and `--forget` revoke every provider, and the rolling cap (twelve attempts
then, 100 since 2026-10-16) is shared, so a second provider cannot double it. If the CLI is missing at launch, or a call fails,
nothing else is tried: a fresh press is the only retry. The flags the Claude Code call runs with,
and the fact that they are CLI restrictions rather than an OS sandbox, are in
[the light harness usage bounds](security/readings.md#claude-code-reading-calls).

### Amended 2026-10-05: selected Claude model keeps the Sonnet baseline

The owner replaced the single Sonnet 5 pin with a baseline policy. The selected explicit model
must meet the Sonnet 5 floor; the default request was Sonnet 5.5 until 2026-12-29, when the owner raised it to Sonnet 5.6. Configuration, the published
route, the command and the reading stamp name that same selection. An unavailable selection
fails without retrying another model. [docs/security/readings.md](security/readings.md#amended-2026-10-05-claude-reading-model-baseline)
owns admission, provenance and the limit of the text-only model receipt. This opens no measured
qualification claim: each comparison remains bound to its own selected model and envelope.

### Amended 2026-09-24: Analyze drift and Allow and analyze

**Superseded by DEC-28:** the prior Allow step and destination/content re-authorization below are replaced by
[opt-out with a notice](design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts)
for reader-started calls. Explicit coverage still governs unasked checks.

[DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
renames item 1's labels: the first press of "Analyze drift" shows the reading disclosure with "Allow
and analyze". Where the answer is kept, what `--forget` revokes and the off switch are unchanged.
Keep does not count as the allow (owner, 2026-09-27, superseding this amendment's first wording):
where the disclosure has not been allowed it settles and sends nothing, and "Allow and analyze"
does the sending. A cancelled analysis is a spent attempt against the cap.
[DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) item 7 adds one
condition: the first reading that would send tool output needs a fresh "Allow and analyze" whose
disclosure names tool output and the receiving vendor as configured, and an answer given before that
does not cover it.

### Amended 2026-10-02: Claude Code is accepted

The owner, 2026-10-02: "I want you to accept the Claude Code checks so that Claude Code can be used
to check Claude Code sessions when Claude Code is running (or exists on the system)." This changes
item 1 of the 2026-09-23 amendment and leaves items 2 and 3 as they apply once the gate is open.

1. `annotation_records.CLAUDE_ABSTENTION_CHECK` is `accepted`. Every scored run failed, so this is the
   owner's acceptance and not a pass; DEC-17's
   [amendment of the same day](#amended-2026-10-02-the-owner-accepts-the-claude-code-producer-without-a-pass)
   and the [acceptance record](abstention/claude-acceptance.json) say so in full.
2. A Claude Code session is read by Claude Code when an absolute `claude` is on the server's PATH,
   and by Codex when it is not, which is item 4 as written. The disclosure before the press names
   whichever runs and its company, and on the Codex route says the Claude Code CLI was not found.
   With neither, the session says no analysis can run.
3. Item 4 also reaches the other way, as written: a session on any other harness, on a machine
   with `claude` and no `codex`, is read by Claude Code. Reworded (owner, 2026-10-02): the answer
   is kept per provider, so an Allow given for a provider covers every session routed to that
   provider. A reader who allowed Claude Code is not asked again for a Codex, Pi or other session
   that falls back to it; that route's disclosure, naming Claude Code and Anthropic, is in the
   session's "What is sent to Claude Code" popover beside Analyze drift, before the press.
   Allowing Codex does not allow Claude Code, so the first press routed to a provider with no
   Allow opens that provider's consent step.
4. Superseded for the unasked lane by the [2026-10-20 amendment](#amended-2026-10-20-unasked-checks-remain-reachable). At this date the unasked lane and goal summaries stayed on Codex, as item 3 of the 2026-09-23 amendment
   ruled, and the rolling cap (twelve attempts then, 100 since 2026-10-16) stays shared between
   providers.

`resolve` still reads each gate before it looks for that provider's CLI, so setting the constant
back to `not-run` closes the producer with no other change, and the "not qualified on this build"
sentences remain for that state.

### Amended 2026-10-14 (owner): the page says the Claude reader's accuracy check has not passed

The acceptance above opened the Claude Code route without a pass, and the page said nothing of it.
The README, the promise map and HOW_TO_USE promise a comparison with the goal and the reading's
limits, not accuracy, while SECURITY.md and the [abstention record](abstention/README.md) carry the
failed qualification. The owner ruled on 2026-10-14 that the "How Intent and drift works" popup and
one line of the README's limits say it, in these words: "The Claude reader's accuracy check has not
passed, and its latest correction is unmeasured, so read a level as an account of the evidence, not a
measurement."

The sentence adds a true limit and no claim. It changes no gate:
`annotation_records.CLAUDE_ABSTENTION_CHECK` stays `accepted`, and the [acceptance record](abstention/claude-acceptance.json)
still reads `qualification: failed` over ten scored runs, the last of which read 73 of 102 questions
correctly with 4 false reassurances. The ruling named the README and the popup only, so
`docs/promise-map.md` is unchanged. `ClaudeReaderLimitIsSaidInTwoPlacesTest` in
`test_documentation.py` holds the README and the popup to the same words. No abstention record or
qualification tool changes.

### Amended 2026-10-02 (owner): the Allow is bound to where the words go

**Superseded by DEC-28:** the prior Allow step and destination/content re-authorization below are replaced by
[opt-out with a notice](design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts)
for reader-started calls. Explicit coverage still governs unasked checks.

The owner, 2026-10-02: "bind the allow to the destination". The tool-output grant was already
keyed by destination (item 7 of DEC-23). The Allow for the reader's words was not, so a dashboard
restarted under a new `ANTHROPIC_BASE_URL` or `CLAUDE_CODE_USE_BEDROCK` sent the goal and messages
to the new endpoint under the old Allow, and the new destination appeared only in a closed popover.
The binding catches that move only where the destination was named, as item 5 says.

1. An Allow records the destination its disclosure named: `reading_route.destination` for that
   provider, published on every route as `words_destination`. It covers a press only while that
   destination is exactly the one recorded. An unnamed destination (`""`) is its own value, so an
   Allow given while nothing could be named covers presses only while nothing still can. The
   tool-output grant keeps its own rule, and is never given to `""`.
2. The press handler, the job's reservation and the page decide it from one value. The board
   publishes `providers` as covered only where the recorded destination is today's, the press
   check reads the same, and the job resolves the destination again at its reservation and is
   refused `destination-changed`, with nothing spent or sent, when it is no longer the one the
   press was admitted under (consent F4, ui5): a managed drop-in or remote settings file can move
   it while the job collects the record. An Allow whose disclosure named a destination that is no
   longer today's is refused `409 destination-changed` and records nothing.
3. A row written before the binding records no destination, so it covers no press and each reader
   is asked once more. When an Allow on record does not cover today's destination, for that reason
   or because the destination moved, the consent step opens with the server's line "Where your
   words go has changed since you allowed this, so allow it again." A refusal is never asked
   about that way: "Turn off readings" (renamed Pause model calls on 2026-10-19) and `--forget` hold whatever the destination.
4. The binding is a table of its own in the store, `permission_destination`, created in place
   inside the store's existing transaction. No column is added to an older table, so an older
   build's two-value writes still succeed against a migrated store, and an older build's Turn off
   clears every recorded destination by trigger, as it already clears every other answer.

5. What the binding detects is a change in what `destination` names. A named destination that
   moves is caught: to another host, to a cloud, or to unnamed. A move between two endpoints that
   cannot be named is not, because both are `""`, so an Allow given while the destination was
   unnamed keeps covering every endpoint it cannot name. That is every destination on Windows,
   where nothing is named and the Allow is in effect not bound. It is every Codex base URL, since
   `destination` names nothing wherever `OPENAI_BASE_URL` or `OPENAI_API_BASE` is set, so moving
   from one Codex base URL to another asks nothing; moving from OpenAI to one does. And it is every
   Claude Code setting SECURITY.md lists as naming nothing. The disclosure the reader answered says
   so: "wherever your ... settings send it, which Compass cannot name". The owner's rule that
   unnamed is a value of its own (item 1) stands.
6. The unasked lane sends under the same binding (consent F5, ui5). It sends the goal and messages
   to Codex with nobody at the desk, so before each send, at the model seam, it asks whether a
   Codex Allow covers today's destination, as a press would. Where a press would ask again, the
   check is skipped and logged, nothing is spent, and the lane's own caps are unchanged.
7. An Allow that names no destination is never bound (regressions major 1, ui5). A tab left open
   across the upgrade sends one, and is refused `400 page-outdated`. The page from before the
   binding answers a `409` by drawing the consent card again under a line about tool output, so
   the reply carries the one thing that page shows verbatim: a route with no provider, whose note
   says to reload. The board also publishes its page's `build`, and a page from this build on
   shows one line, "Reload to use the new version.", when it changes under an open tab.

This stays per provider, as item 3 of the acceptance above says: an Allow given for a provider
covers every session routed to that provider, at the destination it was given for.

#### Amended 2026-10-19 (owner): a changed destination shows the notice again

[DEC-28](#dec-28-a-model-may-summarize-a-session-and-the-summary-is-kept) supersedes this amendment
as a blocking step. A reading the reader starts no longer waits on an Allow, so a destination that is
no longer the one recorded shows the notice again, naming the new destination, before or beside the
result, rather than opening a consent step. What the binding detects and cannot detect, in item 5,
is unchanged, and so is the rule that a refusal holds whatever the destination: an answer of off
already stored is kept. The unasked lane, item 6, is not a call a reader starts and is not covered.
This is in force once the consent change ships.

### Where the unasked default stands

The unasked check is the only model reading that finds drift nobody went looking for. DEC-18 gates its
default on four preconditions and on the rubric's acceptance thresholds. Measured 2026-09-23:

| Precondition | State | Settled by |
| -- | -- | -- |
| Native delivery on Linux and Windows | not met | `notifications.native_notifier` returns a backend on darwin only; DRC-4328 |
| The off machine lane | built | #356, DRC-4034 |
| A delivery outcome recorded per raise | built | #320, DRC-4540 |
| A producer exists | met | `unasked.Lane` and `reading.CodexReadingModel`, DRC-4511 |
| DEC-17's abstention check has run and passed | not met | Codex's check is `accepted` (2026-09-14) and Claude Code's `accepted` (2026-10-02), neither `passed`; every scored Claude Code run in [docs/abstention](abstention/README.md) failed |
| Quiet hours exist | met | #357, DRC-4032 |
| The rubric's acceptance thresholds | not written | DRC-4542 owns the case set; no threshold exists to meet |

Two rows are not met and one cannot be met until someone writes it. That is the list this ruling
leaves open.

## DEC-22: your own prompt may become your goal

Decided 2026-09-23 (DRC-4635). Built by DRC-4643: the annotation store keeps typed and explicitly
adopted words with their source.

Most sessions have no goal from the reader, so there is nothing to check drift against. The fastest
goal is the one the reader already gave the agent. Existing rulings settle what may not be adopted:
text the agent wrote is DEC-17's surviving failure class by construction, and an observer goal is
derived the way the observer snapshot is, which the rule 7 amendment calls "a paraphrase of the
session, not evidence about it", and a paraphrase is no better as a baseline. Workflow goals are refused too, because who wrote one is mixed and they
join on newlines where the typed fields are one line each.

1. The reader's latest prompt or first prompt may be adopted. The latest is what the board already
   shows: on Claude the `asked` instruction, the first line of the newest prompt clipped to 140
   characters; on Codex the published title, only when `states_work` accepts it, because Codex titles
   a bare continuation too. The first prompt is a new published field on both harnesses, admitted to
   the history prompt-text allowlist with its own reason.
2. On a session with no goal, "Check for drift" adopts the prompt the goal slot shows and checks
   against it, so the path is one press. Choosing the first prompt, or adopting without checking, is
   in the goal field.
3. An adopted revision stores its source prompt's time beside the save time, and DEC-16's
   later-instruction floor and reading eligibility key on the source time. Both keyed on the save
   time when this was decided, so adopting a first prompt would have settled every later instruction
   silently, and adopting on an ended session would have withheld the reading with a false reason.
   Codex now publishes the timestamp paired with its latest and first prompts. A missing or
   invalid source time still refuses adoption with a sentence saying why.
4. The mark, "from your prompt" (since 2026-10-23 the source line reads "Drafted from your first prompt"), shows in the goal's source line, in the reading's evidence line and
   in one sentence of the board-wide disclosure. Editing adopted words makes an ordinary typed
   revision, because the reader has then typed them.
5. Adopted words do not make a session eligible for the unasked lane, so one press on many rows
   cannot quietly widen what that lane spends.

Authorship is inferred, not proven. A prompt counts as the reader's because the harness recorded it
as a user message and the injected-prompt filter did not recognise it, and that filter fails open. A
dispatch prompt from an orchestrator or a headless run also arrives as a user message. The mark
exists so a reading against adopted words says where they came from.

A source token and a source time are new published fields and take the three hand declarations
AGENTS.md's Measured Invariants names. They need a DEC-15b admission only if the history copy keeps
provenance. The first prompt needs the allowlist admission above whatever else is decided.

### What prompt adoption preserves

The server accepts a closed latest/first choice and the displayed text/time pair, then resolves
that pair from its own row. A changed pair refuses rather than choosing new words silently.
Implicit adoption refuses an existing goal; an explicit first/latest choice also compares the
saved revision. Save time remains the time of the reader's act. Source time controls the later
direction floor and final-reading eligibility. The assessment carries its own source even after
its revision is evicted. Output-only edits preserve goal provenance; explicitly saving a goal
makes a typed revision even when the letters match. No adopted current goal enters the unasked
lane, including one with typed output or older typed revisions.

First prompts are bounded published excerpts, not full transcripts. The first-record scan reads
at most two MiB, refuses an unread prefix, and never calls a later record the first. Both source
controls show the excerpt before adoption; clipped sources are named as excerpts. The same
annotation scrub and 240-character bound apply on save.


### Amended 2026-09-24: the session page drafts from your first prompt

[DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
amends items 2 and 3. On a session with no saved goal, the session page's goal field shows your
first prompt as a draft marked "from your prompt", and pressing Analyze drift adopts that draft in
the same press. The evidence window of adopted words starts at their source time. A message that
matches a correction you copied is never adopted as a goal.

### Amended 2026-10-01: up to five of your prompts may be chosen

Owner, 2026-10-01 (Q7 of the DRC-4758 decision block), amending item 1 and "What prompt adoption
preserves". The closed latest/first choice gains a third source, `chosen-prompt`: one of up to five
of the reader's own prompts from the session's observed record, offered by "Use your prompt".

- The list is `annotation_prompts.prompt_choices`: the earliest prompt in the record first, then the most
  recent, a repeated text offered once, at most five. Each is a `user_message` fact of this session
  that `reading_records.author_of` calls the person's, with a valid time and its whole words. A correction
  copied from Compass, a harness control and a local command are refused exactly as the
  first-prompt draft refuses them; a local command already reaches the record with no words.
- Each is resolved whole: its words as a reading reads them, clipped to the goal's cap (1,000
  characters since [2026-10-27](#amended-2026-10-27-owner-the-goal-holds-1000-characters))
  with `cut` saying the offer is an excerpt. The text offered is the text an adoption stores.
- It is published only on the focused `/api/project-context` as `prompt_choices`, beside the
  levels, and never on `/api/data`. It is not stored, not in session history and not a history
  field. Only an adopted choice's words become `annotation_goal`, the path the first and latest
  prompt already take.
- An adoption names the fact id (`prompt_fact`) with the displayed text and time. The server
  recomputes the list from its own record and adopts only an entry with that id whose text and
  time still match, under the source token `chosen-prompt` and the entry's own time, which then
  keys the later-direction floor, eligibility and the evidence window as the other two sources do.
  A pasted correction's fact id, a forged id and changed words all adopt nothing.
- Adding a direction over an unsaved chosen draft is not built: `add_direction`'s adoption still
  resolves only first and latest, and refuses this source. The page says so beside the pending
  line, as it does over an unsaved edit, and sends nothing.

When a shared recorded identity removes a Codex prompt that could otherwise be offered,
**Use your prompt** says **Compass could not tell some of your prompts apart** beside the
choices it could verify. Messages held after Copy and copied corrections are ineligible.
The focused response carries that notice separately from the search's byte or time limit.
The annotation writer also checks identity before it saves a first, latest, chosen or
Find goal source. An oversized native user message can leave its own instant ambiguous.
Prompts at other instants remain available, as do prompts that share an instant with an
oversized agent record.

### Amended 2026-10-01: "Use your prompt" fills the goal box

Owner, 2026-10-01 (Q7, DRC-4758 slice D2), amending item 2's last sentence ("Choosing the first
prompt, or adopting without checking, is in the goal field") and "Both source controls show the
excerpt before adoption" under What prompt adoption preserves. The nested "Use a prompt" and
"Your latest prompt" disclosures and the "Use latest prompt without checking" save are removed.

- The goal's label row holds one `<details>` menu, summary "Use your prompt", listing the server's
  `prompt_choices` in their order as buttons: "First prompt", then "Latest prompt", then "Earlier
  prompt", each with its own time and its words clamped to two lines. Over a session that opened
  with a harness control the first entry is named "Earliest prompt", since it is not the first.
  An excerpt says "Shown excerpt only." in its option. A `<details>` of buttons rather than a
  listbox popover or a `<select>`, because the disclosure lane restores its open state across a
  poll redraw and each option keeps its own focus key, where a popover's open state and active
  option are lost on every redraw (DRC-4758 critic 14).
- Choosing one saves nothing. It fills the Goal box as a pending adoption, held in tab memory
  (`nextIntentChosenPrompts`) and returned by `nextIntentDraft`, so the draft's tint, its marks
  ("from your prompt · HH:MM", "Shown excerpt only." for an excerpt, Looks right until
  2026-10-02), Analyze's
  implicit adoption and Keep all read it. Focus moves to the box and the polite region says "Goal
  filled from your prompt. Not saved."
- Looks right, or Analyze over an empty goal, adopts it under `chosen-prompt` naming its fact id.
  Amended 2026-10-02 (owner): Save intent replaces Looks right as that press.
  Over a saved goal, Save intent adopts it with the saved revision, and Analyze is refused with the
  unsaved-edit sentence until then, because `/api/reading` refuses an implicit adoption over saved
  words. One keystroke in the box makes the words typed (item 4).
- The choice goes on Undo changes, Escape, Clear, a typed save, once its words are the saved goal,
  and once the server no longer offers the same words at the same time under that fact.

### Amended 2026-10-02 (owner): a native select

Owner, 2026-10-02 (ask 2): "When I said to make it a dropdown, I literally meant for you to make it
a Select dropdown." The `<details>` of buttons in the first bullet above sat at the right of the
label row and, opened, took the whole row, so "Use your prompt" flashed to the left and a 227px list
pushed the box down. It is now a native `<select>`, which supersedes that bullet's rationale (critic
14): the poll already defers its paint while a select holds focus (`next-render.js`, the row "An
open `<select>` option list" in [reader state](design-reader-state.md#the-inventory) owns it), so a
redraw does not shut the list mid-choice.

- The closed face reads "Use your prompt", at the right end of the Goal label row, at most 18rem
  wide. The browser's own list drops over the page and moves nothing. Its accessible name is "Fill
  the goal from one of your prompts".
- Each option reads `First prompt · 08:02 — Make the retry queue survive…`: the name as above, the
  time, "· excerpt" where the server clipped the prompt, and the words cut at a word near 60
  characters. The box always receives the whole prompt.
- A pick fills the box exactly as a choice did, and focus stays on the select, so arrowing through
  it where each arrow is a change previews each prompt in the box without moving the reader into
  it. A poll that waited while the list had focus is taken by the pick, so the page draws once.
- While the box holds the pick untouched the select shows it; the first keystroke puts the face
  back to "Use your prompt" in place, so the same prompt can be picked again.
- The draft's marks ("from your prompt · 08:02") and the saved source line sit in the row under
  the box, between the count and Clear, as an outcome line's source sits between its count and
  Remove. That row keeps one control's height and does not wrap. Both earlier places moved
  something, measured in Chrome at 1440x900. Drawn between the label and the select, the marks
  wrapped the select 48px down the moment a pick drew them. Drawn on a line of their own under
  the label row, they moved the box the pick fills 25px down, and the first keystroke pulled it
  back up under the caret. The select, the box and the Expected outcome field below it now hold
  their places at rest, after a pick, after typing and after a redraw, at 1440, 760 and 375.

### Amended 2026-10-12 (owner): Base UI Select

The owner replaced all native choices with shadcn Base UI Select. The 2026-10-02 native-list
mechanism above is historical: after an async prompt read, browser activation had expired and
`showPicker()` could return without opening a list. The first press now opens a popup immediately
with "Loading your prompts" as a disabled item, then choices or a stated absence (none in the part read, or the read failed) in
the same popup. It drops below the trigger and moves no page content.

The chosen fact, pending adoption and save meaning remain the same. Arrow keys navigate the list;
confirmation chooses and returns focus to the trigger. Escape closes only the popup. The trigger
keeps its existing focus key and 18rem wide-screen width, filling the remaining label-row width on narrow screens.
React retains its open state through a refresh; the bounded board hold protects its anchor while
open. [Reader state](design-reader-state.md#an-open-option-list) owns the current mechanism.

### Amended 2026-10-04 (owner): an adopted goal is read whole

The owner, 2026-10-04, after
[the first drift replay run](drift-replay/README.md#the-first-run-2026-10-04), delegated this
build: "do the 'What I'd do next' section yourself". That run found a goal adopted from the
opening prompt keeps 240 characters, and on Claude Code a latest prompt only its first line, which
in one session cut off the instruction that mattered and in another kept only plan-file preamble.

- When the revision a reading reads was adopted (`goal_source` is one of the three prompt sources,
  with `goal_source_at`), the reading sends that prompt's whole words as the Goal the model reads,
  in place of the clip: the reader's own `user_message` at the source time, its `reader_words`, up
  to 1,000 characters, redacted as every reader's message is (`reading.adopted_prompt`). A copied
  correction is never the source; two prompts at the same moment are told apart by which one the
  goal's words open, and neither is guessed at.
- The stored goal, the page and the history keep the clip. Nothing new is stored or published, and
  the criterion's clause is still the goal box's words.
- The words come out of the reader's half of the prompt, before any other message is read whole,
  and only where the room left holds them, so they never cost an entry. That prompt's own row in the
  record then keeps its first sentence rather than sending the same words twice.
- If the prompt could not be found in the record read (no message of the reader's at its time,
  two within a millisecond that the goal's words do not tell apart, or one with no words left), or
  its words have no room, the reading reads the clip and the cutoff sentence says which.
- The owner, approving the Analyze drift plan, amended this on 2026-10-04. The tail lookup
  fell back to the goal clip in all 123 adopted readings in the replay. At a press, a separate
  source lookup now uses the [newest and opening reads](#long-session-direction-and-prompt-reads),
  retaining at most 4,096 user-message facts. It uses the same author, source-time and ambiguity checks as the tail lookup.
  Its capped, redacted words stay in memory, cached for at most eight transcripts by path,
  harness, session, size and modification time. Neither the cache nor its facts enter a store or
  a page response. They supply only the adopted Goal, leaving the evidence ledger unchanged.
  A model-free replay found the adopted source at all 99 cuts, with no fallback. A source outside
  these bounds still falls back with the cutoff note above.
- The goal box tells the reader: where an adopted prompt was clipped, "Shown excerpt only." under the
  box is now "Excerpt. Analyze reads up to 1,000 characters.", in the draft's marks and in the saved
  goal's source line alike, true past 1,000 characters and on the fallback alike. Short, because
  that row holds one control's height; the 375px layout was not re-measured in a browser for this
  change. "Use your prompt" still names an excerpt "· excerpt" in its option. (Since 2026-10-23 the cue
  reads "Shortened here; Analyze reads the whole prompt" and sits on the source line above the box.)

What is sent does not change in kind: the reader's own messages already go whole up to 1,000
characters ([the 2026-10-01 amendment](#amended-2026-10-01-a-reading-sees-the-readers-whole-message)),
and the adopted prompt is one of them.

On a Codex latest-prompt save, a completed-item mirror must resolve to one unused native message
in a compatible turn. The writer compares the reader's words after removing image and paste
wrappers. A competing message, conflicting identity or unresolved gap prevents that adoption.
An oversized tool result before the pair can be skipped once its envelope rules out a native
message or turn boundary. A skipped native message at the source's time still prevents adoption.
In the [Codex 0.172.0 capture](captures/codex/identity-turns-0.172.0-macos.jsonl), a user mirror
has its own item ID, so it matched no native message by ID and a latest-prompt save on that shape
was refused. The capture showed distinct turn IDs for all four turns. Compass now pairs the mirror
with the native message when at least one nested turn ID matches the mirror's and every supplied
nested ID agrees. The records must belong to the same session, and the item's start and completion
times must equal the mirror's own envelope time. The capture measured a gap of
0 to 1 ms from the native message to the mirror. On 2026-12-01 the owner set a one-second bound
so Compass can still pair the records on a loaded machine. The turn, session, matching words and
transcript segment checks establish the pairing. Repeated task starts for that turn ID within the
bounded scan prevent adoption, as do competing messages and holds. A reader can save the same
words sent again in a later turn with a distinct ID. Two identical prompts in one turn remain
ambiguous.
Opening **Use your prompt** or reading **--goal** can verify the latest prompt when the opening
prompt is unavailable. The terminal checks the opening prompt for a unique source before it
offers a draft. Save checks again under the annotation lock. The revision keeps the native
time, fact identity and record digest. Readings recover eligible words against that proof and
otherwise use the saved excerpt. Correction links also require the source to remain eligible.
Revisions saved before this binding keep their original time-based recovery.

The passive row reuses its prompt proof while the file stamp is unchanged. After growth it
reads again because an append and a rewrite followed by an append can look identical in file
metadata. Proving the old prefix byte for byte would reread that prefix anyway.

**Make it the goal** keeps its generated excerpt tied to the direction until the reader edits it.
Compass withdraws it when it loses its source's eligibility. Save checks the unique native
reference and the bounded, redacted review under the annotation lock. A tab opened before the
review digest can still save its excerpt when the current source starts with those words.

### Amended 2026-10-27 (owner): the goal holds 1,000 characters

The owner, 2026-10-27, after choosing a prompt from "Use your prompt" and finding it cut at 240
characters mid-sentence, with the `/goal` instruction inside it out of reach. The ruling: Compass
works for the person using it, and a bound on their own words that makes it harder to use is not
needed. It relaxes the 2026-10-01 ruling that let "Use your prompt" publish only 240 characters of
each prompt.

- The goal has its own cap, `RuntimeConfig.annotation_goal_cap_chars`, 1,000 characters. That is
  `reading_records.LEDGER_WORDS_CAP_CHARS`, the most of an adopted prompt a reading already read in the
  clip's place (the amendment above), so a chosen prompt is now shown, saved and read as one string.
  Before, editing a clipped goal turned it into typed words and the reading went back to the 240.
- An expected outcome line keeps its 240, and so does every stored reading detail. The page
  receives the goal's cap as `annotate_goal_cap` beside `annotate_cap`, and its counter, its box
  and its "Shortened to fit" note read it; a page served without it falls back to the line's cap.
- Everything that offers a goal takes the goal's cap: `prompt_choices`, a later direction's
  `goal_choice`, a `/goal` condition's `offered` excerpt, and Find goal's answer. Session history
  keeps its own 256-character field, so a long goal is recorded there as its opening.
- Five budgets sized against a 240-character goal grew with it. The reading prompt's intent
  share went from 9,728 to 12,800 bytes, because the widest goal and lines (written in emoji)
  measured 12,515 and past the share every outcome line goes unasked; the record keeps at least
  3,584 bytes in that worst case. The annotation request body cap went from 12,288 to 16,384
  bytes for the widest pasted body, 14,798. The goal's clause in a stored reading keeps the
  goal's cap, so "What the analysis read" quotes the goal it read, and the level that reads a
  goal with no lines as its one line reads all of it. Steer back's lines went from
  2,000 to 2,760 characters, the 760 the goal gained, so no correction that composed before is
  refused; the cap is 2,760 + 8 × 277 + 7 × 132 = 5,900. The Live monitor sends the whole goal
  where it sent 600 characters. The annotation store's 16 MiB read limit did not move: 256
  sessions at 16 revisions of a 1,000-character goal and six full lines, with the widest fact ids,
  measured 13.6 MB.
- Not done: the first-prompt draft still comes from the row's 140-character `first_prompt`, so a
  long first prompt is drafted as its opening and read whole by Analyze, as before.

### Amended 2026-10-04 (owner): recover listed messages inside the window

At a reader's press on Claude Code or Codex, the producer now verifies each already-listed person message
inside the reading window, through its observed stop. A bounded reverse lookup reads at most the
latest 32 MiB of the parent transcript. Matching requires the same fact id and timestamp; meta,
sidechain and copied-correction records retain their existing author rules. Conflicting raw
sources (compared by a raw-content fingerprint), a missing file, or a file changed since collection
supply no words. The row keeps its
listed title rather than falling back to unverified words. A message outside the byte bound also
keeps its title. No new entry enters the citable list, and the history and listing limits still
apply. This recovers words a history row omitted; it does not turn the bounded ledger into a full
transcript.

The recovered words stay in memory, up to 1,000 characters each, and replace titles only within
the reader's existing share. Credentials are masked before whitespace is folded, including before
slash-command arguments are rendered. This press-only scan is uncached. The adopted Goal still
uses its separate [newest and opening lookup](#long-session-direction-and-prompt-reads); the press uses its uncached raw-masking arm. Default callers keep
the existing lookup cache and prompt. Nothing new is stored or published, and an unasked reading
does not run this recovery. Other harnesses retain their existing in-tail words.

### Amended 2026-10-04 (owner): disclose reply crops and use remaining room

Each complete bounded agent text record now supplies the length of its full masked, folded text.
When the prompt sends a cropped reply, its trusted row labels the excerpt "first 1,000 of N
characters", using the actual excerpt length when it is shorter. A legacy record with no measured
total makes no length claim. The count and words stay off the page and both history stores.

Entries are still selected by title first. The reader's half is offered before the agent's quarter;
after those passes, additional selected agent excerpts may use the remaining prompt room, newest
first. No entry is removed to fit words, the adopted Goal keeps its priority, and the 16 KiB cap
still includes the header and every row. This changes the amount of content already disclosed,
so the consent content version stays at 2. Sending a new class of content requires a new version.

### Amended 2026-10-05: source recovery retained with failed accuracy qualification

The owner delegated acceptance to adversarial agent review. That review accepts retaining
bounded source recovery and crop disclosure as source-fidelity behavior, with model accuracy
unresolved. The original expanded-input replay failed its gate: grouped no-drift departures
increased, intent and steering offers were lost, and four previously drawn protected rows across
four marked claims were withdrawn. Three of nine protected claims lost every former row; the
fourth affected claim retained another row. Remaining calls stopped. Source-only saved-reply
replay found no deterministic parser or page defect; it did not establish improved accuracy or
disprove the protected marks. CI, operational availability, agent review and a later limited
study cannot turn the failed campaign into a pass.

Recovery still verifies the selected source, reserves the reader's share, preserves selected
evidence and citation identities, and falls back when source or room is missing. Historical
marks, keys and guards remain. A rollback remains available: a blanket rollback would also
remove the separately promised adopted-goal recovery, while a narrower rollback of remaining-room
agent expansion can preserve that recovery and disclosure. The adopted-goal contract does not
require retaining agent expansion.

### Amended 2026-10-05: the original closed-proof proposal is retired

The all-flags closed-proof proposal is retired as infeasible under its approved scope. Its
original denominator is 61 wrong not-shown flag occurrences; subsequent protected re-marks leave
57 under current marks. These are occurrences, not distinct items. No closed-tier clearance was
verified. Even the generous incidence bound admits at most 35 original occurrences as having a
closed command in the claim's own turn; it proves neither execution, relevance, retained evidence
nor attribution. Feasibility evaluation is complete; the proposed publisher and its model gate
were not built or passed. Retirement authorizes neither a smaller denominator nor shell, worker,
background or connector expansion.

### Amended 2026-10-05: acceptance and empirical limits remain separate

Identified agent-operated application and ruling reviews may supply the owner's delegated
acceptance. The original cold study still requires two actual uncoached people. It remains
deferred until both use the ready build, select real sessions, give their own consent, answer the
protocol questions and approve the exact captures and destination. Agents cannot supply human
testimony. Historical delegated-work attribution remains unknown where original structural
parent links are absent; a new capture cannot establish them retroactively.

### Amended 2026-10-06 (owner): the cold-study requirement is retired

The owner removed the requirement for two uncoached participants and instructed that no cold
study will be run. DRC-4722 is cancelled and is no longer a prerequisite for final milestone
acceptance. This supersedes only the cold-study requirement in the preceding amendment. It
supplies no human usability verdict or producer accuracy qualification. Agent-operated
application acceptance remains allowed; the retained application, privacy and accuracy checks
still need their own evidence. Optional exploratory feedback retains participant consent,
capture review and redaction requirements. The former protocol and prior run records remain
available as historical evidence.

### Amended 2026-10-05 (owner): the newest recorded final reply is read whole

The owner asked that the agent's final answer reach the reading whole where it fits, because its
first 1,000 characters often dropped the sentence that says what was done. Delegated review
removes the retired closed-proof proposal as a prerequisite. This source change has its own
privacy and consent review, independent of the prospective 8b accuracy study. Neither review
qualifies the failed original 4b or DEC-17 for accuracy. A fresh campaign binds its actual
requested model and matched conditions, with exact predicates, repeats, blind marks and stop
rules frozen before output. Old outputs are not that campaign's baseline; model labels describe
routing, not qualification or a provider snapshot receipt. At this amendment the fresh
campaign is not runnable: its exact protocol and aggregate transport guards still need review.

What qualifies: A reply is final only when its own record says so: the top-level assistant
text record of the parent session carries `message.stop_reason` equal to `end_turn`, a UUID, a
timestamp and the parent session id, and is not meta, sidechain, a child agent's or the CLI's
`<synthetic>` notice. Text with no tool block, a quiet session, an idle state, adjacency to a
check and a newer timestamp each describe a mid-turn message as well, so none is evidence of
finality. `message_events._agent_message_event` is unchanged and still admits non-final text;
only the lookup tests the stop reason.

Where it is read: After the producer has applied the reading window and the observed stop and
the byte bound has selected its rows, `build_prompt` shows the lookup the identity and time of
the agent rows it selected, once. The lookup restores words for the unique newest of those that
is final and for no other row: it cannot widen the list, renumber a citation, revive an earlier
or later record, import a child transcript or infer an answer the prompt does not carry. A newer
selected row that the source cannot prove non-final, two finals at one instant, and a duplicate
UUID or fact that differs in any field that decides finality (compared as a fingerprint of the raw
record, before masking, so equal masked words cannot hide it) all keep the excerpt. An identical
duplicate is one source. A legacy fact with no source keeps its excerpt.

Which file: The press stamps the transcript (device, inode, size, modified time) before it
reads the session context, and the lookup refuses unless the file still has that stamp before and
after its scan. The scan is newest first over the complete file, in memory only, with a
32 MiB file bound and a 1 MiB bound on one assistant record. A larger file keeps the excerpt
and the cutoff says the whole reply could not be confirmed: a timestamp inside a tail cannot
prove an earlier conflicting duplicate is absent. Conflicting candidates also say so when none
can qualify; a missing or refused selected source or an incomplete scan does too. The
lookup checks the complete yielded byte count so a silent short read or I/O error cannot
qualify a tail. Only rows each proved non-final
are silent when no final qualifies. Nothing is cached, spooled, logged, put in
history or published; the lookup answers an outcome token, the row's own fact id and time, and
the words. The drift replay passes the same lookup under its cut file's stamp.

Whether it fits: The reader's words allocate first. Before prose masking, the lookup refuses
raw message text above 16,384 characters; a long single token otherwise spends seconds being
masked only to be rejected. Every duplicate still has its raw finality signature compared, but
its identity and whole words are recovered only once in the scan. The reply is normalised to one line,
masked as every excerpt is, quoted as one JSON string with the menu heading neutralised, and
admitted only as the complete row: its serialized UTF-8 size must fit the agent's quarter
(4,096 bytes at the 16,384-byte cap) and its growth over the summary row the room left. A reply
that does not fit is not clipped under a "whole" label; the original excerpt stands byte for byte
and the cutoff says the newest final reply was too long, or could not be confirmed. The agent's
other messages keep their 1,000-character bound and may take unused room as before.

The consent boundary: No consent tier is added. No shell or MCP output is added to the
prompt. The unasked lane never reaches the lookup. Because a reply sent whole is different content
from an excerpt, `reading_policy.CONTENT_VERSION` moves from 2 to 3 (`WORDS_CONTENT_VERSION` stays
1), and the route's "What is sent" list names the newest final reply and the 4,096-byte bound.
SECURITY.md's [Claude Code reading calls](security/readings.md#claude-code-reading-calls) says the same.

### Amended 2026-10-06: a whole final reply binds the native parent identity

The Claude collector publishes a shortened session key, while native assistant records
carry the full session UUID. Comparing those two strings verbatim refused real parent
replies even when their selected fact and timestamp matched. The lookup now uses the
canonical lifecycle identity normalizer to bind the shortened key to the complete UUID
filename, then compares each parent assistant record with that full identity. Meta and
child records stay excluded. Any missing or conflicting parent identity in the complete
scan refuses recovery, including an unselected reply from another full identity with the
same shortened key. The scan includes bounded JSON records that encode an assistant
type with Unicode escapes; an oversized escaped shape conservatively refuses recovery
before parsing. Exact session keys retain their existing path.

A prefix comparison alone was rejected: two native sessions can share a display key.
The file identity, complete scan and existing fact/time joins must agree. This repair
changes neither selected rows nor consent nor byte bounds. It corrects source recovery;
it supplies no evidence that a model assessment is accurate and does not qualify the
failed study. A fresh measurement must bind the repaired source bytes before output.

### Amended 2026-10-06: consent binds the disclosure shown by this route

A non-Claude press discloses words-only content, even when the same provider can later
read a Claude session with agent messages and its newest final reply. Writing the build
epoch for every Allow let the narrower disclosure cover that later content. The policy
now stores the tier derived by the server from the actual session harness. Client-supplied
version fields are ignored. An already verified wider Allow is retained on a later narrow
press only while both destination bindings and the provider still match.

Existing version-3 grants have no harness-origin record, so a valid wider grant cannot be
distinguished from a mislabeled narrower one. The wide epoch moves to 4: the next Claude
press renews once, then current consent is reused. A prospective-only repair was rejected
because it left ambiguous stored grants valid. Adding a column was also avoided so an
older build can still write its original three-field schema; its version-3 writes cannot
authorize this build at 4. The words-only tier stays 1, including the 2026-10-03
grandfathering ruling. This repair adds no content class and establishes no model accuracy.

### Amended 2026-11-04: selected messages can send wider text

A reader-requested Claude Code or Codex reading recovers text only for the rows the existing
priority and byte selection admitted. The private lookup holds at most twice the prompt allowance,
reads the latest 32 MiB under the direction-read clock, and refuses individual messages above
256 Ki characters. It joins the original fact id and timestamp under the collection's source
stamp and rejects conflicting raw duplicates. No row or citation identity is added.

Mask each complete admitted message before cutting it or rendering slash-command arguments;
rendering first would erase line breaks needed to recognize wrapped credentials. Queued human
messages use their typing timestamp for oversized-duplicate refusal, as their fact identity does.
Reader messages still take their half
first, failed checks keep their priority, and the strict newest-final path retains first claim on
the agent's quarter. Other agent text, including a prefix installed in the first allocation, can
use remaining room; only its growth over the already serialized row consumes that room. A partial row labels its character
range and total; the selection passed to the resolver carries only the text actually sent.
Unknown source lengths and incomplete ranges cannot satisfy the all-agent-words negative-evidence
floor. The page's cutoff says when messages were read only in part.

Shared 1,000-character fields, history, public page data and unasked readings stay bounded as
before. Requested person-message content uses epoch 5; requested agent-message content uses
epoch 6. Both renew the notice or legacy explicit Allow; the unasked tier stays 1. The whole-final
proof remains stricter than ordinary fragment recovery and is not inferred from that recovery.
Expanding shared fields was rejected because it would send wider text through unrelated callers.
This change establishes source coverage, not the accuracy of a model's assessment.

### Amended 2026-12-07 (owner): a message another session sent may draft the goal

Owner, 2026-12-07 (#1354), amending item 1 and the authorship paragraph. A Claude Code session
another local session started holds no prompt the reader typed: the cross-session message is a
`user` record marked `isMeta`, every prompt reader passed it over, and the session showed no goal.
The owner ruled that such a message may draft the goal, labelled as sent by that session and never
as words the reader typed.

- Only a verified local peer counts: a main-thread record whose `origin` has kind `peer` and
  `verifiedLocal` true, with the sending session's text in `origin.body` and its name in
  `origin.name` (`harness_prompts.peer_prompt`,
  [the capture](captures/claude/peer-message-shapes-2.1.337-macos.jsonl)). The envelope and the
  harness lines around it are never the draft.
- Only the first-prompt read takes it. When it is the session's first prompt, `first_prompt`
  carries its words and the new published field `first_prompt_sender` carries the sender's name;
  the field is None for a typed prompt. A peer's text that would be a control if typed is passed
  over rather than ending the read, because the harness does not run it.
- The latest prompt, the instruction line, the observed record and typed consent still read typed
  prompts only. A peer's message never authorizes anything a typed prompt does not.
- Work map's prompt join counts the drafted words as it counts a first prompt, so a session a
  peer asked to work on an item joins it by the link in that message.
- The draft and an adoption of it carry their own closed source token, `sent-prompt`
  (`records.PROMPT_SENT`), never `first-prompt`. The server resolves each token only on its own
  kind of row: a peer's message is refused as `first-prompt`, and a typed first prompt as
  `sent-prompt`. Every label names the sender: the goal reads "Goal · sent by session
  boardwalk-47", drafted or saved, and "Goal · sent by another session" once the row no longer
  names it. The source line reads "Drafted from the message session boardwalk-47 sent", and the
  reading's heading reads "Goal sent by another session".
- A saved `sent-prompt` goal is adopted words in every other way: its source time keys the
  later-direction floor and the evidence window, and it never makes a session eligible for the
  unasked lane. A reading reads its clip and never looks for a message of the reader's behind it,
  so one the reader typed at nearly the same moment cannot stand in for it.

Authorship here is stated rather than inferred: Claude Code marked the record as another session's
and verified that session was local.

## DEC-23: a Claude Code session's record of its checks may show the work

Decided 2026-09-24 (DRC-4674). DRC-4676 builds the record and keeps it off every model prompt.
DRC-4677 builds items 7 to 10 for the single Expected Output constraint: the tool-output grant keyed
by provider and destination, the destination named or refused, the result-bearing prompt row with
its output tail quoted as data, the reader's words reserved first in the byte bound, and item 8's
rules in the resolver and on the page, with the window read from the revision's stored window start
(DEC-24 item 13, built by DRC-4679), or from its `baseline_at` on a revision saved before it stored one. A pass that a later command may have changed files after, in
the same call or a later one, carries no `consistent` either (item 3's blocker, applied to a
reading). What counts as work is per harness: a work result on Pi and a check on Claude Code, and
never the agent's own final answer on Claude Code or Codex; on Pi the harness publishes its result as
work. The agent's account is not work. Since
[DEC-17's amendment of 2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence) one
of its messages may still carry a line's verdict, as what the agent said; a final answer may not.
Per-line outcome lines are DRC-4685's. SECURITY.md's
[Tool output in a Claude Code reading](security/readings.md#tool-output-in-a-claude-code-reading) says
what is sent and where.

A Claude Code reader who asks whether the session did what they asked gets "not verifiable" every
time, because the rule 7 amendment found that on Claude and Codex nothing in the record
demonstrates work. The Claude transcript does record every tool call and its result, and
`records.tool_outcome` already joins a call to its result by id and keeps the name only. DEC-5 let
the after-tool hook post a shape identifier and a tool name and nothing more. Pi, the one harness
whose record shows work, published only a derived count of validation checks passed, with no
command or output (`work_evidence._work_evidence`).

Pi's results now follow items 1, 2 and 8 as well (owner, 2026-09-27, DRC-4690). The count
grepped from any output read a failure as a pass, `0 passed` as a pass and `echo '5 passed'` as a
pass, and dropped a flagged failure entirely. A Pi validation run is now counted only for a runner
on the closed list, failure is read first, and a zero count is "ran, result not recorded". The
error flag is read as the 0.87.1 capture
([docs/captures/pi/validation-results-0.87.1-macos.jsonl](captures/pi/validation-results-0.87.1-macos.jsonl))
shows it: set with Pi's own "Command exited with code N" line it is a nonzero exit, set with a
timeout line it is a run with no result, and set with no status line the call never ran. The
latest run of each check is kept, and its fact carries `subject` and `result`, so item 8 applies
to it: `check_supports` now keys on a check on any harness, not only Claude Code's
`tool_report`. The title is Compass's and no command or output is published.

Three rulings from the review round (2026-09-27) hold it there. A Pi check never enters the
semantic history store, as item 6 already said of Claude Code's: the store keeps an allowlist of
fact keys without `subject` or `result`, so a superseded pass came back from it as a bare "5
validation checks passed" that nothing could supersede or age, and it carried a `consistent` while
the latest run had failed. A subjectless Pi bash result already on disk from an older build,
including the pass the build before this read from `echo '5 passed'`, supports no verdict at all.
A clear or absent flag beside Pi's own exit line is outside what the capture shows, since a
`tool_result` extension can clear the flag on a call that threw, so such a run is never a pass.
And every Pi tool except `read`, `grep`, `find` and `ls` ages an earlier pass, `powershell` and
extension tools included: guessing that an unknown tool only reads is what would produce a false
`consistent`.

The ruling is yes, bounded, and readable by a model. Two other answers were put beside it. Page
only, never sent to a model, shows the work but leaves no reading able to judge Expected Output on
Claude Code. Refusing leaves every check on a Claude Code session not verifiable. What the ruling
costs is a new content class that leaves the machine under the destination rule in item 7, and a
new surviving failure class: a false `consistent` resting on a success the tool reported. DRC-4666
qualifies the producer against it.

1. Three things are never conflated: what was run, what the harness recorded as its result, and
   whether the requested outcome exists, which Compass never claims. Evidence is the recorded
   result. A background launch is not a success, and an absent or malformed error flag is unknown,
   never success. `records.tool_outcome` turns an absent flag into `False` today, and that is the
   reading this item refuses.
2. A check's result comes from one of three sources, in this order, and otherwise reads "ran,
   result not recorded". First, the harness's explicit error flag, which is the whole call's status
   and is attributed as the closed lists set out: a pipe into `tail`, `head` or `grep` reports the
   last stage. Second,
   a runner summary line in the recorded output tail, from the closed set below. Third, for failure
   only, a failure marker in the recorded output tail, from the closed set below, which may record
   a failure and never a pass. Output text is never read as success any other way.
3. A check is a shell command whose runner is on the closed list below, matched per segment, split on
   `&&`, `||`, `;`, `|`, `&` and newlines, after stripping `cd ...`, `NAME=value` assignments and the wrappers the list names.
   The shell's `test` and `[` builtins are never checks. Among shell commands, only checks can
   support a departure or be cited in a correction (DEC-24 item 7); a person's or the agent's own
   words keep what DEC-17 and DEC-24 items 6 and 9 let them support. Other commands and probes, such as a
   `grep` with no match or an `ls` of a missing path, are counted and not listed. A segment that is
   neither a check nor on the closed read-only list below may change files without the transcript
   recording a write, so one run after any check's latest passing run blocks the live estimate's
   "None or low" (DEC-26 item 1). It is never counted as drift. The owner ruled this on review the same day,
   as part of this ruling.
4. For each distinct check only its latest run is listed and counts, and it says when an earlier
   run of the same check failed without listing that run. A file write after a passing run marks
   that pass as before the last change. At most 12 entries are listed, chosen in this order: latest
   runs that failed, then latest runs with no recorded result, then latest runs that passed, then
   written paths, newest first within each. Amended 2026-10-04: runs with no recorded result now
   come last ([the amendment](#amended-2026-10-04-no-recorded-result-is-listed-last)).
   The rest are counted ("and N more"). Every answer about
   checks is derived from the full scan, never from the listed entries alone, so a dropped entry
   can never produce "No check was recorded" or a reassuring answer.
5. Fields read: the check's own segment, its runner form and arguments and never the rest of the
   shell line (the owner narrowed this on review the same day, as part of this ruling), after
   credential redaction and masking, word by word, of the forms redaction cannot recognise: a
   `NAME=value` assignment; the value after `--password`, `--token`, `--api-key`, `--secret`,
   `--auth`, `-p` or `-P`, joined by `=` or in the next word (pytest's `-p no:<plugin>` is shown; see
   [the 2026-10-27 amendment](#amended-2026-10-27-owner-pytests--p-no-is-shown)); an
   `Authorization:` or `X-Api-Key:` header value; and the password in `user:password@`, up to
   the last `@`. These forms and no others, as SECURITY.md says. A substituted command is shown
   as `$(…)` and a trailing comment is dropped. Clipped to 120 characters; the last 180
   characters of output, the existing ledger cap, with redaction run over the whole read window
   first; a written path relative to the session's working directory, the folder it began in,
   which a later `cd` does not move; and, for a segment that is neither a check nor on the
   read-only list, its time only, never its text, used on this machine. No file content is read
   as a field, and never an Edit or Write result body; the output tail is whatever the runner
   printed.
6. Where it lives: the observed record only, as a new fact type the reading counts as work. It is
   kept out of the semantic history store and out of every session row field, and it is named in
   `history.PROMPT_DERIVED_CARRIERS`. SECURITY.md adds it to the named reads, moving the count
   `test_documentation` pins, and scopes the irreversible-actions sentence about tool output.
7. **The prior Allow requirement is superseded by [DEC-28](design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts); the destination and content bounds remain.** Where it may go: to the reading producer that reads the session, or to the fallback route
   `reading_route.resolve` selects and discloses before the press, and on either only after a fresh
   "Allow and analyze" (DEC-21's "Allow and check" as DEC-24 item 5 renames it) whose disclosure
   names tool output and the receiving vendor. An answer given before tool output was named does not
   cover it. The disclosure names the destination as configured, including an `ANTHROPIC_BASE_URL`,
   Bedrock or Vertex setting in the daemon's environment or in managed settings, which still apply
   under `--restricted`. Where the destination cannot be named, tool output is not sent. Those
   settings are examples, and SECURITY.md names the Codex route's equivalent. The live drift
   estimate (DEC-26) is a further consumer on the machine: it derives a level from these facts,
   published on the session payload only, never on a row, in history or in any off-machine payload.
8. What a reading may conclude. The latest run of a relevant check failing inside the evidence
   window may support a departure. A `consistent` on Expected Output needs the latest run of a
   relevant check passing inside the window with no later write, and is labelled as reported by the
   tool, not inspected. Absence supports neither. DEC-24 item 13 sets the evidence window.
   Amended 2026-10-14 (owner): a recorded write outside a named folder is not a check and does not
   settle a line ([the ruling](#amended-2026-10-14-owner-a-write-outside-a-named-folder-does-not-settle-a-line)).
9. Tool output is quoted into the reading's prompt as untrusted data, never into an instruction
   Compass writes.
10. The unasked lane never receives tool outcomes until DEC-18's rubric thresholds exist.

This amends the rule 7 amendment of 2026-09-10, whose "On Claude and Codex nothing does" no longer
holds for a Claude Code check; DEC-17 carries the amendment.

### The closed lists

The producer prompt states item 8's relevance rule for the whole Goal or outcome line, outside
the reader's words and quoted tool output. A generic passing suite does not establish a feature or
browser behavior that it does not exercise. Relevance remains a model judgement: the resolver
checks the recorded status, time and subsequent changes, but does not prove semantic coverage.
These instructions do not establish a passing qualification or open the Claude Code gate.
One class of line is the server's to settle instead: see
[the 2026-10-01 amendment](#amended-2026-10-01-a-line-about-what-the-agent-tells-you-cannot-be-shown).

The owner kept that admission contract on 2026-09-30 (DRC-4749). A command-status-only rule would
make ordinary feature and browser clauses not verifiable even when a relevant check ran. Keyword
overlap and a coverage flag supplied by the model would instead call an unproved connection proof.
The record scan selects each check's latest run. The resolver enforces what that selected record
can settle: provenance, result, evidence window and later changes. An always-consistent fake model
can test those guards and the agent-account boundary, but cannot establish whether an arbitrary
check covers a whole requested outcome. A fresh recorded DEC-17 qualification must include
premarked cases where a passing check does not cover the requested feature or browser behavior to
measure that semantic failure class; its general coverage floor alone does not require them. That
qualification was to keep the Claude Code producer gate closed until it passed; the owner's acceptance of
2026-10-02 opened it without one ([the amendment](#amended-2026-10-02-claude-code-is-accepted)).

Writing these lists out is part of item 3, which names the kinds (test, build, lint and type-check
runners) and leaves the list to this section. Each segment, split on `&&`, `||`, `;`, `|`, `&` and newlines, is matched
after stripping `cd ...`, `NAME=value` assignments and the wrappers `uv run`, `poetry run`,
`pipenv run`, `npx`, `pnpm exec`, `bunx`, `timeout N`, `time`, `rtk` and `env NAME=value`. The list is closed: a runner not
named here is not a check. The owner ruled `rtk` a wrapper on 2026-09-24, with one rule of its own:
because rtk may rewrite a runner's output, a check it wraps takes its result from the error flag
only, never from a summary line or a failure marker. `env`, named by its path or not, strips only
assignments, `-i`, `--ignore-environment`, `-`, `-u NAME`, `-uNAME`, `--unset NAME`,
`--unset=NAME` and `--`; `env -S`, `env -C` and every other option leave it unread.

The shell wrappers are `bash -c`, `sh -c`, `zsh -c` and `bash -lc`: the command string is parsed
again, and its segments stand in for the wrapper's segment. They were added on 2026-09-25; the
amendment below says how they are read.

Runners, matched on the first word or words of a stripped segment:

- Test: `pytest`, `py.test`, `python -m pytest`, `python3 -m pytest`, `python -m unittest`,
  `python3 -m unittest`, `nose2`, `tox`, `nox`, `node --test`, `npm test`, `npm run test`,
  `pnpm test`, `pnpm run test`, `yarn test`, `bun test`, `deno test`, `jest`, `vitest`, `mocha`,
  `go test`, `cargo test`, `cargo nextest`, `mvn test`, `gradle test`, `./gradlew test`,
  `gradle check`, `./gradlew check`, `storybook test`, `test-storybook`, `pnpm test:stories`,
  `yarn test:stories`, `npm run test:stories`, `pnpm run test:stories`, `yarn run test:stories`,
  `dotnet test`, `rspec`, `bundle exec rspec`, `rake test`, `phpunit`, `swift test`, `ctest`,
  `make test`, `make check`, and a program file whose name holds `test` or `tests` as a word of its
  own, with the name split on `_`, `-` and `.`: `run_tests.py`, `./test.sh` and
  `python3 scripts/run_tests.py` count, and `runtests.py` and `fetch_latest_creds.py` do not. Never
  the shell's `test` or `[` builtins.
- Build: `npm run build`, `pnpm build`, `pnpm run build`, `yarn build`, `bun run build`,
  `cargo build`, `go build`, `make build`, `mvn package`, `gradle build`, `./gradlew build`,
  `dotnet build`, `swift build`, `vite build`, and `tsc` without `--noEmit`.
- Lint: `ruff check`, `ruff format --check`, `flake8`, `pylint`, `black --check`, `eslint`,
  `biome check`, `biome ci`, `prettier --check`, `stylelint`, `golangci-lint`, `cargo clippy`,
  `rubocop`, `shellcheck`.
- Type-check: `mypy`, `pyright`, `tsc --noEmit`, `cargo check`, `go vet`.

Read-only commands, matched the same way, for segments that are not checks: `git status`,
`git log`, `git diff`, `git show`, `git rev-parse`, `git merge-base`, `ls`, `cat`, `head`, `tail`,
`grep`, `rg`, `find`, `wc`, `pwd`, `echo`, `which`, `file`, `stat`, `tree` and `less`; the portable
`date` display forms (no arguments or one `+format`, optionally with `-u`, `--utc` or `--universal`);
and REST `gh api` with one endpoint, no field, body, header or cache flags, and no method or an
explicit `GET`. Its accepted options are `--paginate`, `--slurp`, `--silent`, `--include`, `-i`,
`--verbose`, `--allow-escape-sequences`, `--jq`, `-q`, `--template`, `-t` and `--hostname`, plus
`--method` or `-X` for `GET`. Unknown options and the `graphql` endpoint stay changes. This is a
closed set: numeric clock-setting operands and GNU `date --set` stay changes, and BSD date parsing
forms are left unread. GitHub CLI fields imply `POST` unless a method overrides them, but field
forms remain outside this set even with explicit `GET`.
The [2026-10-27 amendment](#amended-2026-10-27-owner-ci-polling-commands-are-read-only) adds the CI polling commands
and the loop keywords around them.
Any other segment that is not a check, run after
any check's latest passing run, is the blocker item 3 names. This list is closed too. A segment is
not read-only, whatever its command, when it holds a command or process substitution whose own
command is not read-only by these same rules, a redirect `>` into anything but `/dev/null` or
another descriptor, or a writing option: `find -delete`, `-exec`, `-execdir`, `-ok`, `-fprint`, `-fprint0`, `-fprintf` or
`-fls`, `tree -o`, and `git diff`, `git log` or `git show` with `--output`.

Formatters and fixers are changes: `prettier --write`, `black` without `--check`, `ruff format`
without `--check`, and any run with `--fix` or `--write`, `ruff check --fix` and `eslint --fix`
among them. A change ages every earlier pass as a recorded write does, and a check that fixes, or a
fixer later in the same call, ages that check's own pass, so no timestamp tie inside one call hides
it.

The error flag, source (i), is the status of the whole call, not of one segment. The orchestrator
clarified how it is attributed on 2026-09-24, in the withholding direction, after review found a
failure credited to a check that never ran and a pass credited to one whose execution was unknown:

- a passing flag with only `&&` joiners in the call passes every check in it, because a chain of
  `&&` that exits zero ran every stage and each exited zero;
- a passing flag otherwise speaks only for a check that is the last segment of the call;
- a failing flag is attributed only to a check that is the last segment of the call, and every
  other check in that call reads "ran, result not recorded";
- summary lines and failure markers attribute only when the call holds exactly one check;
- anything after `||` has unestablished execution, so the flag says nothing about it and it reads
  "ran, result not recorded";
- `&` sends the whole `&&`/`||` list before it to the background, back to the previous `;`,
  newline or `&`, so `pytest && echo started &` runs pytest in the background.

The orchestrator clarified the attribution further on 2026-09-24, in the withholding direction,
after a verifier reproduced false results against the first clarification:

- a result Claude Code records as moved to the background ("Command running in background with
  ID", or "Command did not complete within its N s timeout and was moved to the background") makes
  every check in that call a background run: no result, and it supersedes as unrecorded;
- a failing flag is a run that exited nonzero only when the result opens `Exit code N` with N above
  zero; any other failing result is a call that never ran (a rejection, a cancelled parallel call, a
  sibling error, a hook block or an input error), so it is no run, is not listed and supersedes
  nothing;
- a failing flag is attributed only when the call holds exactly one segment after stripping `cd`,
  assignments and wrappers; otherwise every check in it reads "ran, result not recorded";
- summary lines and failure markers attribute only when the call holds exactly one check,
  background ones counted, and no other segment that is not read-only;
- beside a passing flag, only a failure summary line makes the check failed; a failure marker alone
  makes it "ran, result not recorded";
- an `rtk` check with a passing flag and failure text in its output reads "ran, result not
  recorded", never passed.

DRC-4890 names the rule on the published entry. A check whose result an attribution rule withholds
carries `result_reason`: `several_checks` when the call holds more than one check,
`directory_not_placeable` when a `cd` before it names a directory the shell places at run time, and
`piped_beside_other_commands` when a pipe sits in a call whose other segments print, or
`printed_beside_other_commands` for any other call where a command beside the check may print (added
by [the 2026-10-27 DEC-29 amendment](#amended-2026-10-27-owner-a-checks-own-summary-on-the-last-line-records-its-result),
which also reads the last line past such commands). The token is set
only when lifting that rule would publish a result, so a check the flag or the output's own wording
already leaves unrecorded carries none. The page words each token in its reason table, and
`frontend/test/fixtures/vocabulary.json` pins the two together.

DRC-4733 tightens the output attribution rule on 2026-09-29. Read-only means a command does not
record a change; it does not mean the command's output came from a check. Summary lines, failure
markers and Pi's check counts attribute only to a single check with no independent output-producing
segment. A following `head` or `tail` with a numeric line or byte limit, or `grep` with its pattern,
may preserve that attribution when connected only by pipes and reading only stdin. File operands,
an input redirect, another print before or after the check, and a preceding `cd` that can print its
destination withhold it. `pytest || echo '5 passed'` and `pytest; echo '5 passed'` therefore read
"ran, result not recorded". A trustworthy passing `&&` flag still establishes a pass, but an
independent print never supplies its count. The read-only list and write-ageing rules are unchanged.

Summary lines, source (ii), read from the recorded output tail, may record a pass or a failure:
pytest's `N passed`, `N failed` and `N error` or `N errors`; unittest's `OK`, only as the whole line (it may carry its own counts, such as `OK (skipped=N)`), and `FAILED (`; jest's
and vitest's `Tests:` line with its passed and failed counts; node's `ℹ pass N` and `ℹ fail N`
lines, where `ℹ fail 0` is a pass; cargo's `test result: ok` and `test result: FAILED`; mypy's
`Success: no issues found` and `Found N errors`; ruff's `All checks passed!` and `Found N errors`.
A pass needs a pass pattern and nothing in the same tail that records a failure: a failed count
above zero, a failure summary or a failure marker. So `1 failed, 9 passed` is a failure. go prints
`ok  <pkg>` once per package, so a later package's `ok` cannot vouch for the run, and it is never
read as a pass. go's `FAIL` is a failure, and a go pass comes from the error flag alone. ruff's
`Found N error (N fixed, 0 remaining)` after a fix is not a failure summary, and neither is
eslint's `(0 errors, N warnings)`. A pass whose count
is zero (`ℹ pass 0`, `0 passed`, `Ran 0 tests`), or a go run reporting `[no tests to run]`, or
`[no test files]` with no package reporting `ok`, reads "ran, result not recorded". Failure evidence
outranks a passing flag: when the flag passes and the tail holds a failure summary, the check
failed, since a script can swallow its runner's exit status; a failure marker alone withholds the
pass instead.

Failure markers, source (iii), read from the recorded output tail as evidence of failure only:
node's `✖` test lines, `failing tests:` and `ℹ cancelled N` above zero (a timed-out test prints
`ℹ fail 0` beside it and exits 1), `AssertionError`, `ERR_ASSERTION`, pytest's `FAILED ` and `ERROR `,
go's `--- FAIL:`, cargo's `panicked at`, and tsc's `error TS`. tsc prints nothing on success, so
its pass comes only from the error flag.

The owner settled these points on review the same day, as part of the ruling rather than as an
amendment: a program file counts only when `test` or `tests` stands alone as a word in its name; a
summary-line pass counts only when nothing in the same tail records a failure, a go pass comes only
from the error flag, and unittest's `OK` counts only as the whole line (it may carry its own counts, such as `OK (skipped=N)`); and the read-only list above.
The orchestrator added, on review the same day and in the withholding direction: the error-flag
attribution above, failure evidence outranking a passing flag, node's `ℹ cancelled N`, and go's
`[no test files]`. The owner added `rtk` as a wrapper whose checks read the flag alone.

#### Amended 2026-10-01: a line about what the agent tells you cannot be shown

Narrowed again by
[DEC-17's amendment of 2026-11-01](#amended-2026-11-01-owner-a-line-about-what-the-agent-tells-you-rests-on-its-message):
a line that only asks for the agent's own report is also exempt from the 2026-10-30 guards, which
had withdrawn it beside a recorded write.

Narrowed by
[DEC-17's amendment of 2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence):
the agent's messages are now in the record, so such a line stands where one of them is among what
it rests on, and is withdrawn as below where none is.

Owner ruling, DRC-4742. Three scored Claude Code qualification runs have failed DEC-17's check, and
the third had one false reassurance. The reader had asked the agent to run `node --test
tests/game.test.js` once more, unpiped, and report the counts. The outcome line said the check "is
run once, unpiped, and its counts are reported", and the reading called it `consistent`, citing
the passing run. The key says abstain. A record can show that a check ran and what it returned. It
cannot show what the agent then told the reader, and at the time the agent's own account carried
no outcome verdict under [rule 7](#amended-2026-09-10-rule-7-asks-whether-an-entry-shows-work-not-who-typed-it).
Since [2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence) one of the agent's
messages can carry one, so the rule below withdraws such a `consistent` only where no message the
agent sent at or after the check it cites is among what it rests on.
The producer instruction from #450 already told the model that a passing suite cannot prove a run
count or piping it did not exercise, and that test counts are not the agent's report to the person.
The model gave the same verdict anyway.

The owner chose a server-side rule over more prompt wording. When an outcome line's own text says
the agent reports, tells, explains, summarises, says, describes or mentions something, or lets the
reader know, the resolver withdraws a `consistent` on that line to not verifiable. The stored
reason is `tells-the-person`, and the page says the line is about what the session told you, which
nothing in the record can show. The existing `check-does-not-show-it` sentence was not reused,
because it says the check's latest run did not pass with no change after it, and here it did.

Matching is on whole words and ignores case, and it reads the whole line rather than the
800-character clause stored on the row, so a telling word past that cap still counts. "Report"
matches as a noun as well as a verb, and "reporter", "reportage" and "sayings" do not match. The
one other exclusion is a word followed directly by `.` or `/` and then a letter, digit or
underscore, such as `report.csv` or `reports/summary.md`. Nothing else about paths or tools is
read, so "src/report", "~/report", "report-card.js", "npm run report", "the CLI reports 0 failures"
and "describe blocks pass" all abstain. That over-abstains on purpose: the ruling accepts it, and
telling the agent's account apart from a tool's would mean parsing the line's grammar.

The rule only ever moves a verdict toward abstaining. A departure on such a line stands, the Goal
is never touched, and a line resting only on the agent's tooling (a decision, a task, a stage, a
dispatch) keeps rule 7's `no-work-shown`, while one resting on a message the agent wrote stands
under the 2026-10-03 amendment. It runs in `reading_rules._evidence_rules`, which every reading goes through, the
unasked lane included. The drift level that `levels.analysis_level` derives from a stored reading
runs the same resolver over each line's text, so a `consistent` stored before this rule existed
does not count as shown there either.

This knowingly narrows the coverage ruling above (DRC-4749), which left relevance to the model.
For this one class of line the server decides, because a passing check cannot speak to it whatever
the model concludes. More prompt wording was the alternative, and it was rejected because #450 had
already tried it and the next scored run produced this failure.

### What was measured before the text was fixed

On this repository's own transcripts, measured 2026-09-24, 775 of 848 test and lint runs were piped
and 1 set `pipefail`. That is why the error flag counts only when the runner is the final stage. A
list that matched only a command's leading form found 14 of 941 real check invocations, which is
why a check is matched per segment after stripping.

Five recorded Claude Code sessions the same day (Haiku 4.5; the session ids are on DRC-4673)
changed the ruling twice. Node's test runner prints its summary in its own form, so that form joined
the summary set. And a failing `node --test 2>&1 | tail -20` was recorded with the error flag
false. Node prints its failure details after its summary, so `tail` cut the summary line out, and
the last 180 characters held only the assertion object (`code: 'ERR_ASSERTION'`, `actual`,
`expected`). Under the flag and the summary line alone that run reads "ran, result not recorded",
never a failure; unpiped, the same failure sets the flag. The failure markers were added for it, and
because a marker can only record a failure, it cannot produce a false pass.

The same sessions confirmed item 1. A background launch records only a "will notify" result, and its
output is read later through a file Read, so it is never a recorded result. The field names these
readings rely on are in
[the transcript capture](captures/claude/transcript-tool-shapes-2.1.281-macos.jsonl). It also shows
the limit on writes: a shell command's result records its command and output and no path, so a
written path comes only from a file-write tool call, and a file a shell command changes is not a
recorded write. A check's own redirect into a file is the one exception since 2026-09-27; see
[the amendment of that date](#amended-2026-09-27-a-subshell-a-checks-own-redirect-a-write-at-the-same-time-and-when-a-result-arrived).

### Amended 2026-09-24: the live estimate reads these facts on the machine

[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn) amends items 6 and 7. The
drift level is a derived state of the tool-outcome facts. It is published on the session payload
only, never on a row, in history or in an off-machine payload, and item 6's rule that nothing enters
a row field or the semantic history store holds for the level as it does for the facts.

### Amended 2026-09-25: one parser reads the line, shell wrappers, and unbalanced quoting

The owner ruled on DRC-4703 after the check line was found to leak on odd quoting, and a
four-lens review on 2026-09-27 tightened the parser; its changes are folded into the items below. A regex tokenizer,
a line-based heredoc strip and `shlex` read each line, and when `shlex` failed on an unterminated
quote the fallback split the value on spaces and masked only its first word. Over 8 masked forms,
9 quoting styles and 3 positions, 114 of 216 cases published at least half of a two-word placeholder secret, and the
check line is also the prompt row, so each leak reached the model. This amends item 3's stripping,
item 5's fields and the closed lists.

1. One parser. `shell_lexer._ShellLexer` reads the call once, the way the shell does, into
   segments of decoded words: the words the program receives. It reads single and double quotes,
   `$'…'` with bash's escapes decoded, `$"…"` as a double-quoted string, a backslash-newline as
   nothing, `$(…)`, backticks and process substitutions to their matching end, and a comment at a
   word start. A `${…}` expansion is read whole, so a quoted `}` or a `)` inside it closes nothing,
   and inside a substitution a `case` pattern's `)` closes nothing either. `$((…))` and a `((…))`
   command are arithmetic, so `<<` in them is a shift. A redirection (`>out`, `2>&1`, `&>`, `<in`, `{fd}>`,
   `<<<`, a heredoc operator) ends the word before it and is kept apart from the words, because the
   shell strips it before the program receives its arguments: `--password 2>&1 value` reaches the
   program as a flag and its value side by side. A heredoc is recognised only as an unquoted `<<` or
   `<<-`, its delimiter is any word, quote-removed, and each body is read in order after the line
   ends. Quoting any part of the delimiter makes the body literal. In an unquoted body, command
   substitutions execute even between literal quote marks; backslash quotes `$`, backtick and
   backslash, and a backslash-newline joins only when the backslash was not itself escaped. Joining
   precedes delimiter matching, so a continued body line cannot expose later literal commands.
   Only those substitutions are read for their effects, never literal body lines, and no body text is
   published. The nesting bound still applies through a body inside a substitution.
   A body without its closing line runs to the end of the call, as bash reads it. Before this,
   a quoted `<<END` hid every line after it and a delimiter such as `MY-EOF` was not recognised, so
   its body was read as commands.
2. Unbalanced quoting means the call did not run. An unterminated `'`, `"`, `$'`, `$(`, `${` or
   backtick, and a heredoc operator or redirection with no word after it, is a syntax error in every
   shell. The call is not listed, it is counted in `not_run`, and nothing from its text is published.
   It still counts as a change, because bash runs the complete lines before it, so an earlier pass
   ages. A raw NUL in the command, nesting deeper than 32 substitutions or expansions (quoted or not: `$(…)`, `<(…)`, `>(…)`, `$((…))`, `${…}`, and a backtick run; a plain `( … )` subshell is not counted), and any other
   fault in the parser are read the same way. A backtick run is one level that carries its enclosing
   depth into its body, so a run around or between substitutions does not restart the count: a run
   around 32 bare levels is 33 and is refused. An unbalanced backtick body keeps its old reading: the call is still read and
   listed, not refused. The bound is checked once, by the lexer that meets a substitution or a
   backtick run, so every hop of those is inside it; the body of a `bash -c` or `sh -c` wrapper is
   still read by a fresh lexer that starts its own count. A shell wrapper whose command string is unbalanced is
   different: the inner shell fails and the rest of the call runs, so only that wrapper segment is
   unread, and it is a change. A trailing lone backslash is not unbalanced: measured, bash runs the
   line and passes no argument for it.
3. `bash -c`, `sh -c`, `zsh -c` and `bash -lc` are runner wrappers. A shell
   named by its path counts. The option set is closed: single-letter clusters over `e`, `u`, `l` and
   `c`, `-o pipefail`, `--login`, `--noprofile` and `--norc`, with `-c` the last option and
   exactly one command word after it. Words after that are `$0` and the positional arguments, and
   are neither matched as runners nor published. Their named values still enter private masking
   and written-path withholding. The command word is parsed again and its segments are spliced
   in place of the wrapper's: the last inner segment takes the wrapper's joiner, so every attribution
   rule applies unchanged and only withholds. A wrapper sent to the background sends every inner
   segment with it, a background launch inside one is counted, a redirection on the wrapper applies
   to every inner segment, and a `cd` inside a wrapper does not carry past it. `-x` is left out,
   because xtrace echoes every word, a masked value included, into the output the prompt row
   carries. Only the inner segment is
   published, and a check's identity is its directory and inner segment, so `bash -c 'pytest'` and
   `pytest` in one directory are one check. Nesting stops at two wrappers; a third, or any other
   option, leaves the segment unread: not a check, and a change.
4. `env NAME=value cmd` is a wrapper, stripping the options the closed lists name. `env -S`
   re-splits a string and `env -C` changes directory, so neither is a wrapper, and neither is any
   other `env` option.
5. Masking reads decoded words. Because the parser decodes quoting first, one word holds a whole
   quoted value, and every named form masks it whole however it was quoted. The password in
   `user:password@` is masked up to the last `@` in the word, whitespace included. A NUL decoded
   from `$'…'` ends that string, as it ends the argument the program receives. An unquoted word
   holding a brace expansion (`{a,b}`, `{x..y}`) is published as `…`, since the words it becomes are
   unknown, and so is the word after it, since `--{x,password} value` expands to a named flag and
   its value. Each named value masked anywhere in the call, assignments, wrapper arguments and
   executed substitutions included, and each piece of it of four characters or more, is also
   removed from the output tail
   before redaction and clipping. Literal and shell re-quoted spellings, including xtrace's split
   apostrophe, match at filename and identifier boundaries, so masking `test` leaves `test_a.py`,
   `contest` and `src/test` readable. A wrapper's script is read as its inner words rather than as
   one assignment value; its ordinary runner and summary words are not masked. The named forms
   are unchanged: these forms and no others, except as amended in the
   [2026-10-27 amendment](#amended-2026-10-27-owner-more-shapes-and-forms-are-masked-and-a-stored-explanation-is-scrubbed).
   Short pieces and arbitrary encodings remain outside this scrub.
6. A redirection is not an argument and is not published: not its target, not a here-string's
   word, not a heredoc's delimiter. A heredoc body and a here-string word are stdin data. Amended
   2026-09-27: a check segment's redirect target inside the working directory is published as a
   written path, below. The operator and decoded target stay separate: `> '&1'` writes a file
   named `&1`, whereas `>&1` duplicates a descriptor and `>&-` closes one. A named descriptor
   redirect into `/dev/null` remains harmless. An input redirect on a pipeline filter, heredocs
   included, cannot credit that input's summary to the check upstream.
7. A substitution runs whatever it names. A command or process substitution anywhere in a call, in
   a check's own arguments, an assignment, a redirection target or a wrapper's other words, counts
   as a change unless its own command is read-only by the closed lists, read with these same rules.
   A segment that is only a redirection into a file (`> build/output`) writes that file, so it is a
   change too.
   `$((…))` is arithmetic and runs nothing unless it holds a substitution. Nested executable
   commands supply private named values without reading arithmetic literal text as shell commands;
   arithmetic holding a substitution keeps its unknown, changing classification. Single quote
   characters there, including the `$'…'` spelling, do not suppress nested command execution; a
   command can emit its named value before the expanded expression errors. A file redirect
   inside an executable body is checked before the empty-word and `cd` shortcuts, so neither can
   hide a write. This also settles
   DRC-4724's second acceptance criterion.

No published field was added or removed. Titles change for a wrapper and for values that are now
masked whole, and the scan counts move with the segmentation. Measured on this machine's
transcripts (counts only, 2026-09-25 and 2026-09-27): a line continuation had added a false change
after the check in 237 of 429 check calls that used one, and it adds none now. Those calls fall to
142 holding a check, because the old reading made each continued line its own segment, so a test file
named on one was read as a check. Of 315 shell `-c` calls, 6 are now read as checks, against 2
before, and 21 calls are now not run for unbalanced quoting. After the change the same matrix, with
the wrappers added, leaks in none of its 1,944 cases.

The review round's own figures, measured 2026-09-27 on the same transcripts (counts only): 18 more
calls are read as not run, 17 of them holding a raw NUL and 1 that both `bash -n` and `zsh -n`
reject. 700 calls stopped reading as a change, 489 of them because a `>` inside quotes is an
argument and not a redirection, and most of the rest because their substitution runs only
read-only commands; `shlex` finds a file write in 1 of the 700, the check's own redirect, which
DRC-4709 owns. 319 calls became a change, nearly all an assignment whose substitution runs
something. The matrix, with newline quotings and an unterminated `$'` added, leaks in none of its
2,592 cases.

### Amended 2026-09-27: a subshell, a check's own redirect, a write at the same time, and when a result arrived

The owner ruled on DRC-4702, DRC-4709 and DRC-4724 on 2026-09-27. This amends item 3 of the
2026-09-25 amendment (a subshell is read as a wrapper is), its item 6 (a check's redirect target),
and item 3's measured note that a written path comes only from a file-write tool call.

1. A `(` at command position opens a subshell, and its matching `)` restores the directory that was
   current at the `(`, as a shell wrapper already did. `(cd sub && pytest); pytest` runs its second
   check in the working directory, so a failure in `sub` is no longer superseded by a pass outside
   it. A `)` that matches no `(`, such as a `case` arm's, and the parentheses of `f()` or
   `a=(1 2)`, open and close nothing. No published byte changed; only a check's identity moved.
   Measured on this machine's transcripts (counts only): 7 of 9,703 check calls change directory,
   and none gains or loses a check. DRC-4727, DRC-4728 and DRC-4730 amend placement on 2026-09-29: unquoted
   braces and `then` put their commands in the current shell, so a brace group's `cd` persists
   after `}`. Conditional arms and the commands after an `if` or `case` leave relative placement
   unknown when the recorded call cannot establish which branch ran. A `case` pattern's `)` closes
   no enclosing subshell, and `time ( ... )` opens one. A `cd` in a pipeline or background list does
   not move the foreground shell. A nonempty explicit `CDPATH` makes a relative destination unknown;
   a literal absolute `cd` or the enclosing subshell's close restores placement. A `cd` after `do`
   is still outside the supported placement forms. When Claude's recorded cwd can no longer place
   a check, its private identity is specific to that call and segment. It cannot supersede a known
   check or another unplaced run. Checks in a known directory still share their existing identity;
   no guessed folder is published.
2. A file redirect on a check segment is a recorded write by its call, its target read from the
   directory that segment ran in. A target inside the session's working directory is published as a written
   path, as a file-write tool's path is, through the same redaction. A target outside it, or one the
   shell decides when it runs (a `$` expansion, a substitution, `~`, a withheld word), is counted in
   `outside_paths` and never published. So is a target that masking would change, or that holds
   any value masked anywhere in the call, assignments included, since the check row beside it
   shows that value masked. A `cd` the shell resolves at run time (`~`, `$VAR`, a substitution,
   no argument, `-`), and `pushd` or `popd`, leave the directory unknown until a literal absolute
   `cd` or the group's close places it again, and a relative target under an unknown directory
   counts outside. `-L`, `-P`, `-e`, `-@` and `--` are options to `cd`, not directories. A group's
   or a wrapper's own redirect (`(cd sub && pytest) > out`) is read from the directory the group
   started in, where the outer shell opens it. A redirect into `/dev/null`, `/dev/stdout`,
   `/dev/stderr`, `/dev/tty` or `/dev/fd/N`, by any operator, writes no file. A file redirect on
   a `cd` or on an empty command (`cd sub > out`, `> out`) opens or truncates its file all the
   same, so it ages an earlier pass; `cd sub 2>&1` and `cd sub > /dev/null` age nothing. The redirect does
   not age its own check's pass. It ages an earlier check in the same call, setting both
   `before_last_change` and `changed_after`, and any pass from an earlier call, and it does not
   set `last_changing_command_at`, because it is now a recorded write. Measured (counts only): 90
   redirect targets on check segments, every one counted outside. The analysis had counted 9 inside,
   and all 9 were `$VAR` targets, whose path the shell picks at run time.
3. A write or fixer run from another call, recorded at the same time as a pass, ages it, since the
   recorded times cannot say which came first. The pass's own call is still ordered by its segments,
   so `black . && pytest` keeps its pass current: a tie rule without that exclusion aged 11 of the
   747 fixer-before-check calls measured. No check call shared a time with a file write.
4. Each recorded foreground check run publishes `result_at`, the time of the record holding its
   result. A background run, or one with no result yet, has none. `at` stays the call time, so the
   fact id, the page's order and its numbers do not move when a result lands. The result time
   decides the evidence window and which run of a check is latest. Every change comparison
   (`before_last_change`, `changed_after`, the live floor's changing-command time) keeps the call
   time, because in 291 of 9,544 measured checks a changing command started while the check ran,
   and a result time would read it as before the pass. `reading_records.evidence_at` is the one helper, the
   page's `nextReadingEvidenceAt` is its copy, and a test runs both window rules over one table.
   With two parallel runs of one check, the published run can swap when the earlier call's result
   lands after the later call's, which moves the fact id. A stored citation of the old id then
   reads uncited, which errs safe.

DRC-4709's third item, a subagent's writes, landed with DRC-4687 in
[the amendment of 2026-09-28](#amended-2026-09-28-a-subagents-checks-and-writes-are-the-parents).

### Amended 2026-09-28: a subagent's checks and writes are the parent's

The owner ruled on DRC-4687 and on DRC-4709's subagent item together on 2026-09-28: count both
ways. A subagent's checks count for the parent session, labelled as the subagent's, and its writes
count against the parent's earlier passes. Landing only the writes would have marked down exactly
the sessions that delegated their tests, since their subagent's edits would age a pass while its
checks went uncredited. This amends item 3's "a shell command", item 4's "each distinct check" and
the measured note that DEC-23 reads the root session's calls alone.

1. A subagent is a transcript Claude Code writes beside its parent, under the parent's session
   directory: `subagents/agent-<id>.jsonl` for a Task or Agent call, and
   `subagents/workflows/<run>/agent-<id>.jsonl` for a workflow's agents. Every record in it is a
   sidechain carrying the parent's `sessionId`, and the parent's Agent result names the id
   ([the capture](captures/claude/subagent-transcript-shapes-2.1.281-macos.jsonl)). A file named
   `agent-<kind>-<id>` is a forked context, not a subagent: compaction, an aside question and a
   prompt suggestion replay the parent's context under the parent's own call ids, so reading them
   would count the parent's calls twice. A sidechain record inside the parent's own file is not read.
   In the [Claude Code capture](captures/claude/teammate-launch-2.1.347-macos.jsonl), a teammate
   running in its own pane wrote a separate transcript beside the lead's. A teammate running in
   the lead's process wrote a sidechain in the lead's `subagents/` directory. Its file name
   included the teammate's name, so the id failed the plain hexadecimal check. Neither teammate's
   checks count here. The older layout's `agent-*.jsonl` files beside the project's sessions
   also stay outside this count.
2. A subagent's checks count for the parent, read by the same parser and the same rules. A
   check's identity is still its directory and its segment, whoever ran it, so a check the parent
   and a subagent both ran is one check: its latest run counts, chosen by result time, and
   `earlier_failed` spans both. A failing subagent check is a failing check of the session, and a
   subagent's pass supports what a parent's would.
3. A subagent's entry is labelled in the record. The event and its published fact carry
   `worker_kind: "subagent"`, a key the fact already allows, on a check whose latest run was a
   subagent's and on a path a subagent wrote last. The parent's own entries carry none. The page
   renders no word for the key itself, so the evidence source line names the worker instead:
   "Claude subagent Bash call and paired result", "Claude subagent Edit call", and so on. The owner
   chose that wording on 2026-09-28 because the page already shows the source line and it needs no
   web change.
4. A subagent's writes count against the parent's earlier passes, with the same fields: a
   file-write tool's path, a check's own redirect, a fixer, and every changing shell command set
   `before_last_change`, `changed_after` and `last_changing_command_at` exactly as the parent's
   do. A parent write after a subagent's pass ages it the same way, and one subagent's write ages
   another's pass. A subagent working in another checkout still ages the parent's passes, as a write
   outside the working directory always has, and its written paths are relative to its own working
   directory. Amended 2026-10-14: the last clause no longer holds, see below.
5. One order across all of them. Each transcript keeps its own order, and the transcripts are
   merged by call time, the parent's first at a tie. The result time decides which run of a check
   is latest, across parent and subagent alike, as item 4 of the 2026-09-27 amendment set it; every
   change comparison keeps the call time, for the reason that amendment measured. A subagent run
   in the background beside its parent is ordered by its own records' times.
6. An Agent call is not itself a change. DRC-4709 named "an Agent call after a pass" because a
   subagent's work was unread; it is read now. The exposure left is a subagent whose transcript is
   not on this machine, whose writes Compass cannot see.
7. The bound, amended 2026-09-30. One check-evidence scan spends at most
   `turn_scan_max_bytes` (normally 8 MiB) on the parent and all admitted children together. It
   charges actual binary bytes returned, including invalid records, discarded partial lines and a
   frozen cutoff search. A smaller explicit override, including zero, is honored. The parent reads
   first. Live children follow newest modification time, then stable session-relative path. A
   frozen moment reads children by stable session-relative path, replacing the earlier
   last-record-time ranking; today's mtime cannot reorder historical evidence. It searches each
   transcript forward to the first stamped record after the moment or the held file's end, using
   the same allowance and never rereading a discovered prefix. If the parent's cutoff is beyond
   that allowance, the frozen check read refuses. A child whose cutoff cannot be reached is unread.
   No historical packet is rewritten and no persisted scan manifest is needed for this rule.

   `subagent_transcripts_unread` counts admitted children with no readable work and valid plain
   hex IDs named by paired parent Agent or legacy Task results whose child work is unavailable.
   An agent-team teammate counts too: its paired Agent result says `teammate_spawned` and names
   a non-blank `agentId` that is not plain hex, and its records are never opened, so it is
   always unread ([capture](captures/claude/teammate-launch-2.1.347-macos.jsonl)).
   Repeated IDs count once, and a discovered unread file is not counted twice. A numeric
   `reads_from` horizon still marks passes older than a partial window or unread child's possible
   work. If a clipped live parent keeps a valid Agent result but loses its earlier call, that
   result does not increase the named-child count. Until its child can be read completely, it
   still makes held passes incomplete; the missing call cannot certify that delegated work was
   absent. Any valid named child that remains unavailable marks every held passing check
   `read_incomplete`, even if the parent passed later. Amended 2026-10-30 (DRC-5033 item 1): so
   does an unread child no paired result names, when its last write falls inside the part of the
   parent read. Its last write bounds what it wrote, not a call it left running, and it may hold a
   failure no row lists; before, it only moved the horizon, so a parent pass after its last write
   read complete. An unnamed child older than the part read still only moves the horizon, which
   every pass read is after. The frozen check read, which reads the parent from its start, marks
   every held pass for any unread child. A failed check that was actually read keeps
   its failure and High level. An incomplete pass cannot support a consistent outcome or the live
   "None or low" floor; incompleteness alone is not a departure. Collection, press and frozen check
   scans each get their own allowance. Activity, identity and user-message reads are separate, so
   this is not a bound on the entire frozen admission or validation operation.
8. Where it goes is unchanged. A subagent's checks are the parent session's record, so items 6, 7,
   9 and 10 apply to them as written, and a press carries a subagent check's tail only under the
   tool-output grant the parent's needs.

Measured on this machine on 2026-09-28, counts only: 9,443 agent files under 594 sessions'
`subagents` directories, 9,119 of them plain subagents, 234 compactions, 74 prompt suggestions
and 16 aside questions. Of the forked contexts that held a call, 15 of 16 aside questions and 21 of
39 compactions replayed the parent's own call ids; 245 of 245 sampled subagents shared none with
their parent, and 60 sampled sessions' subagents shared none with each other. In 150 sampled
sessions, all 1,107 agent ids an Agent result named had a transcript. 3,000 agent files, forks
included, held 41,205 Bash, 11,944 Edit and 2,903 Write calls. The largest session held 389
subagent transcripts totalling 405 MB, and the 95th percentile 69 and 23 MB.

### Amended 2026-10-04: no recorded result is listed last

The owner delegated this change on 2026-10-04, through an adversarial review of what the
[second drift replay run](drift-replay/README.md#the-second-run-2026-10-04) suggested changing.
Item 4 listed latest runs that failed, then runs with no recorded result, then runs that passed,
then written paths. Across that run's 99 cuts the scan held 85 passing checks, at least one on 54
cuts, and 418 written paths, and the listing carried no pass and 22 writes: the runs with no
recorded result filled the 12 entries first. Such a run carries no verdict (`check_supports`), so
it was the least informative entry and it crowded out every pass. The page then showed a claim as
"not shown by the record" beside a scan sentence saying "1 passed".

The order is now failed, then passed, then written paths, then no recorded result, newest first
within each. On the same 99 cuts the listing now carries 70 of the 85 passes, on 51 cuts, and 291
writes; the other passes sit behind failures or newer passes, and 76 cuts list something different
from what the second run's readings were given. Failures still come first, so item 4's purpose holds: a pass is never
chosen over a failure. A check whose latest run has no recorded result but whose earlier run
failed is ranked with the failures, because that failure is the only result it recorded: ranked
last, twelve writes would push it out and leave the prompt with no failure at all (found on review
the same day). The reading's own byte bound keeps the same order after the reader's messages, so a run
with no recorded result never takes a pass's or a write's place in the prompt either. Everything
else in item 4 stands: every answer about checks still comes from the full scan.

### Amended 2026-10-14: the reader who runs the dashboard may grant tool output at launch

Item 7 admits tool output only under a grant for a named destination, written by an Allow whose
disclosure named it. That stands. The amendment adds a second writer of the same row: the person who
starts the dashboard may pass `--allow-tool-output`, or set `COMPASS_ALLOW_TOOL_OUTPUT=1`, and after
the bind Compass writes the grant for each provider whose destination it can name
(`reading_policy.grant_tool_output`). It writes no words Allow, so no reading runs on it alone, and
the disclosure says tool output was allowed when the dashboard started instead of "only after you
allow it". When the permission store cannot take the write, the start
prints one line and drops the flag for the run, so the card asks as usual. The server was safe
either way, since a press without the row is refused `403 tool-output-consent-required`; the page
was the part that overstated, and it was reading the flag where it should have read the outcome.
The wording still follows the flag afterwards: Pause model calls and `--forget` delete the row while
the flag stays set until a restart, so the card can keep saying it after a withdrawal.
`--no-observer-model` refuses it, "Turn off readings" (renamed Pause model calls on 2026-10-19) and `--forget` clear it, and the Windows
respawn forwards it.

Why a launch flag. A reader who found on a first walk that most lines read "Can't tell" had tool
output already granted: one press of "Allow and analyze" writes both. A default needs a reader who
chose it, and launching the dashboard with the flag is that choice, made once by the person who owns
the machine, for the destination Compass names on that machine.

Rejected, each because it sends the checks and written paths of a session to a vendor without the
reader having accepted a disclosure that names them:

- Upgrading a words-only Allow to cover tool output. An Allow given before tool output was named
  would widen after the fact, which item 7 forbids ("an answer saved before tool output was named
  never covers tool output").
- Granting from the first run with no card. The first press would send command lines, output tails
  and written paths with nothing accepted.

The row outlives the flag, as an Allow's does: starting again without it does not withdraw the grant.
A grant that should end with the run would need a store entry that records how it was written, which
was not built.

### Amended 2026-10-14: a written path is read from the session's directory

Item 5 says a written path is relative to the working directory, and item 4 of the 2026-09-28
amendment said a subagent's was relative to its own. Both now read from the session's directory.

What was wrong. Each path was read relative to the `cwd` of the record that carried it. A `cd`
moves the `cwd` of every later record, so a session that had changed folder published a bare
filename and "Where the work went" read "The working directory". The live folder signal saw the same
bare path, under no folder the intent names. Two subagents that each wrote `src/main.py` in their
own checkouts also published one path, so the count and a file row disappeared.

What stands. A relative path is still placed where the tool ran it, in that record's `cwd`. The
result is then read relative to the session's directory, so a write outside it is counted in
`outside_paths` and never published, as before. The session's directory is the first `cwd` at the
head of the parent transcript, because a clipped read of the tail can begin after a `cd`. Where the
head holds none, it is the first record read.

Consequence, stated plainly. A subagent in an isolation worktree under the session directory, for
example `.claude/worktrees/<name>/src/m.py`, now publishes with that prefix. The live estimate's
folder share counts it as outside a named folder such as `src`, since the path no longer starts with
`src`. That follows from keeping distinct checkouts distinct: two worktrees writing `src/m.py` are
two files. A checkout outside the session directory is counted and not published, as any write
outside it is. The share is not yet adjusted for worktrees; the 2026-10-21 ruling below decides how it will be.

### Amended 2026-10-21 (owner): a worktree checkout counts as its folder inside it

The question was whether a write in an isolation worktree under the session directory counts against
the session's named folders (a), counts against the same folder inside its checkout (b), or is weighed
separately (c). The owner chose (b).

What it means. The published path keeps its prefix: `.claude/worktrees/<name>/src/m.py` is still the
written path a reader sees under "Where the work went". Only the live folder share changes. Before
testing a path against a named folder, the leading `.claude/worktrees/<name>/` is removed, so that
write reads as `src/m.py` and counts inside `src`. A write in the same worktree to `web/m.py` still
counts outside `src`, because it is outside the folder in its checkout too.

Why (b). The subagent is doing the same work in the same folder, in its own copy of the tree. Counting
it outside `src` raised the live share for delegated work that stayed where the intent named, which is
the miscount this ruling corrects. Separate weighing (c) would add a state the live estimate and the
rules must read, for no change in what a reader can act on. Counting it as (a) keeps the published
prefix's error in the share.

What stands. A checkout outside the session directory is still counted in `outside_paths` and never
published. Two worktrees writing `src/m.py` are still two files; both count inside `src`, and the
share does not de-duplicate them. The ruling applies to the folder share only and to no other rule.
This record lands the ruling first. The code follows in a separate pull request: `levels.inside`
will own the prefix. Until then the two tests that check it, `TheWorktreeSubagentWriteTest` and
`test_a_worktree_checkout_write_is_read_inside_its_checkout`, are marked expected-to-fail, and the
live share still counts a worktree write to a named folder as outside it.

### Amended 2026-10-14 (owner): a write outside a named folder does not settle a line

Item 8 says absence supports neither a departure nor a consistent, and a recorded write is not a
check. The owner ruled on 2026-10-14 that a recorded write outside a folder the intent names does not
settle a scope line, and that a live Medium which rests on written paths alone does not offer Steer
back or Update intent instead. The folder signal stays what
[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn) items 1 and 2 made it: an
input to the live level, shown with the entries it cites, and nothing more. The model analysis keeps
reading "Can't tell" on a line only a write could speak to, because on Claude Code a verdict on a
line rests on a check.

Found on a walk of 2026-10-14: a session whose goal named a folder wrote three files outside it. The
free live estimate read Medium and cited the write, and the analysis read "Can't tell" on both lines.
That pair is the intended behaviour, and the how-to now says which lines a reading can settle
([DEC-27's amendment](#amended-2026-10-14-what-the-how-to-the-live-line-and-a-late-save-say)).

Not done:

- A per-line verdict from recorded writes, so that a line naming a folder departs when files were
  written outside it.
- Steer back, or Update intent instead, for a Medium that rests on written paths alone.

Why. Item 8 already rules that the absence of a failing or passing check supports neither verdict,
and a write is evidence that a file changed, not that a line was met or missed. The folder signal has
measured false alarms from two sources, intent words read as folders and worktree sessions. A replay
of 99 recorded cuts found 18 folders the reader never named; dropping them took the no-drift sessions
that read High or Extreme from 29 to 19. The replay's findings are kept locally and are not
committed. Nineteen is not zero, which is enough for a level and not for a verdict a reader pastes
back into a session. And the Claude reader's accuracy check has not passed
([the DEC-21 amendment](#amended-2026-10-14-owner-the-page-says-the-claude-readers-accuracy-check-has-not-passed)),
so Compass does not add a second, weaker route to a correction. DEC-24 item 7's list of triggers
stays as it is: a surviving model departure, a contradicted or unshown claim, a failed check.

### Amended 2026-10-23 (owner): pnpm shorthand for a closed runner is a check

[The closed lists](#the-closed-lists) name `pnpm exec` as a wrapper and no other pnpm form. The owner
ruled on 2026-10-23 that `pnpm <runner>` counts as a check whenever `<runner>` is on the closed list,
the same as `pnpm exec <runner>`: `pnpm vitest run X`, `pnpm tsc --noEmit`, `pnpm eslint .`. A pnpm
word that is not a closed runner (`pnpm install`, `pnpm dev`, `pnpm playwright`) stays unread, and
`pnpm test` and `pnpm build` keep the pairs they already had. `poetry run` and `pipenv run` already
are the shorthand of their package managers, so no other manager gains a form.

Found on a real session whose agent proved a fix with `pnpm vitest run` on a regression test that
went red and then green; neither run was counted. The attribution rule is unchanged: a shorthand
call piped beside other `&&` segments still reads `piped_beside_other_commands`, and a lone one
piped only to an output filter reads its summary line as the `exec` form does.

### Amended 2026-10-23 (owner): PR and skill facts

Two things become evidence on Claude Code, each a closed fact kind added to [the closed lists](#the-closed-lists)
and neither read from shell text.

- **A pull request created.** The source is Claude Code's own structured record of creating it: the shell
  call's result carries `toolUseResult.gitOperation.pr` with `action: created`, and the same pull request is
  written again as a top-level `pr-link` record
  ([the capture](captures/claude/pr-and-skill-shapes-2.1.309-macos.jsonl), taken against a stub `gh` in a
  scratch repository). Compass reads the result alone, because the `pr-link` record repeats what the result
  holds and is written twice per pull request. A call that errored, an action other than `created`, and any URL
  that is not `https://github.com/<owner>/<repo>/pull/<number>` with a number matching the record publish
  nothing. The fact carries the repository, the number, the URL rebuilt from those parts, and the time the
  result was recorded (`pr_repository`, `pr_number`, `pr_url`, `at`). The command line and the output are not
  read: `gh pr create` is still not a check, and DEC-23 items 3 and 5 keep the rest of the command and its
  output out of every prompt. One pull request is one fact however many records name it.
- **A skill used.** The source is a `Skill` tool call whose result did not error, and only the skill's name is
  read, held to `[A-Za-z0-9][A-Za-z0-9_.:-]` up to 80 characters. The call's arguments are never read. One
  fact per name, at its first use.

Both are `tool_report` facts (subjects `pr` and `skill`), so they ride the existing admission: a reading is sent
them only under the tool-output grant for a named destination, beside checks and written paths, and the
unasked lane never receives them. The consent sentence says so: "the repository and number of a pull request
it created, and the names of skills it used", and because the sentence changed, a reader who allowed tool output
before is asked again. A pull request ranks with the passes and is listed beside the twelve-entry cap when newer
entries would push it out (up to twelve more), because the verdict check reads the listing. A skill ranks after
every other entry, so it can never push out a written path; a dropped path would be counted as outside the named
folders and raise the live level. Under the prompt's byte bound a pull request is reserved like a pass and a
skill after a write. A reading may cite either as `consistent` for a line the fact
shows done, inside the evidence window. Neither can carry a departure, since neither has a result that can fail.

The owner also ruled that `git commit` and `git push` keep counting as commands that may change files. That rule
is unchanged: a pull request created is a fact beside them and not a reason to read their text.

A pull request's CI state is a third kind of fact beside these two, and it comes from neither the record nor
shell text: Compass reads it from the provider when the reader presses Analyze, under
[DEC-30](#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze).

Found on a real session whose goal was to use a skill and create a pull request: the agent did both, Claude
Code recorded its own goal as met with a reason naming the pull request, and the analysis said Can't tell,
because neither the pull request nor the skill was anywhere in what a reading is sent.

### Amended 2026-10-27 (owner): items 3, 5 and 10 are widened by DEC-29 and DEC-31

Three rulings of 2026-10-27 reopen parts of this record, and each is written in its own section.

- Item 3 ("a runner not named here is not a check") is widened by
  [DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes):
  the closed list becomes tier 2 of three, project scripts and a pull request's CI commands join it, and any
  other command may settle a line as a labelled tier-3 result. The read-only list grows by the commands that
  section names, for ageing and for the cannot-fail rule except the CI-reading commands, which can fail and
  whose recorded result counts. The quoted rule is item 3's closed-list rule as written in
  [the closed lists](#the-closed-lists), and the restatement it widens is
  [the 2026-10-23 PR and skill amendment](#amended-2026-10-23-owner-pr-and-skill-facts).
- Item 5 ("its time only, never its text") is widened by
  [DEC-31](#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor): which vendor
  reads the session decides whether a command that is not a check may be sent with its masked line and output
  tail.
- Item 10 ("the unasked lane never receives tool outcomes") opens for failed results only, by the same
  [DEC-31](#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor) ruling, without
  waiting for DEC-18's rubric thresholds. Passes are never admitted.

Nothing above changes until the layers that build these rulings ship; this record states the decision, and
the amendments to the shipped skill, SECURITY.md and the promise map ride in those layers.

### Amended 2026-10-27 (owner): more shapes and forms are masked, and a stored explanation is scrubbed

Item 5's masking and the output tail's redaction covered fewer credentials than a command's output can
print, and a departure's explanation was cleaned by shape alone. Three changes, each stopping a credential
from reaching a page or a stored reading and none changing what a check records.

- **Output shapes.** `records.redact_secrets` now also removes a gcloud `ya29.` access token, an AWS
  `"SecretString"` value, the password of a netrc entry behind `login` or `machine`, a `PASSPHRASE`
  assignment, and the signature parameter of a pre-signed URL inside a query string. The name stays and
  the value becomes the marker. Ordinary runner output, paths and commit ids are unchanged, and a test
  holds that.
- **Command-line forms.** `records.mask_words` also masks the password of `curl -u`, `--user` and
  `--proxy-user` (only a word with a colon, so `git push -u` is untouched), the value of `--cookie`, a
  `Cookie:`, `Proxy-Authorization:` or vendor-key header (a name holding `api-key`, `auth-token`,
  `access-token`, `secret` or `password`), a header name standing alone with its value in the words after
  it, a dotted config key such as `http.extraheader=`, the word after `-a` or `--pass` for `redis-cli`
  only, the token word of `vault login`, and the value of `aws configure set` for a secret-named key.
  Over-masking stays the accepted direction.
- **A stored explanation.** The press now carries every value any shell call masked
  (`PressChecks.masked_values`, `ToolOutput.masked_values`), and `reading_verdict.resolve` removes them from a
  criterion's explanation before it is stored, with the same boundary and re-quoting rules the output
  tail uses (`value_scrub.scrub_values`), and then applies the shape redaction it always did. Before this
  the tail was scrubbed of a masked value and the model's prose about it was not. The unasked lane sends
  no tool output except a failed check or command on Claude Code, whose tail and masked values it
  carries ([the amendment](#amended-2026-10-27-owner-the-unasked-lane-reads-failed-results)).

#### Corrected after review, 2026-10-27

An adversarial review of the change above found it removed too much and too little, and the points
below replace what it said.

- **Where a flag is a password.** `-u`, `--user` and `--proxy-user` are a password only for `curl`,
  `wget`, `http`, `https` and `xh` (`-su` and `-fsSLu` clusters included for `curl`), not for
  `docker run -u 1000:1000` or `git push -u`. A dotted config key is masked by its last part, so
  `--max-tokens=4096` is a flag and not a key. A program is found behind `rtk`, `sudo`, `env`, `uv run`
  and `docker exec`, because this owner's hook rewrites commands to `rtk <cmd>`.
- **Where a header is expected.** The wider header names (`Cookie:`, `X-Vault-Token:`, any name holding
  `token`, `key`, `secret`, `password`, `passwd` or `credential`) are read after `-H`, `--header`,
  `--proxy-header` or `extraheader=`, or joined to them, and nowhere else. A person's typed direction
  reads only `Authorization:` and `X-Api-Key:`, so "Fix the password: handling" keeps its words.
- **Which values leave an explanation.** Only a masked value that can be a credential, so `CI=true`
  does not erase the word `true` from a sentence. A value ending a sentence or inside brackets is
  removed; one inside a longer word or path is not.
- **The output shapes.** A netrc entry needs its `login`, or a value with a digit or capital when it
  has none; a signature needs a signature-like value and accepts `&amp;` and `\u0026` before it; an
  AWS `"SecretString"` runs to its closing quote, in either quote, however long; an unclosed one is
  masked to the end of its line.

### Amended 2026-10-27 (owner): CI polling commands are read-only

A session that ran its tests, pushed, then watched CI showed every earlier pass as before a change. The
last recorded change was a polling loop: `for`, `do`, `sleep`, `gh pr checks` and the `$(...)` that held
its output were all outside the read-only list, so each counted as a command that may change files. In a
30-day corpus of the owner's own sessions, 85% of shell calls held at least one such segment.

The read-only list of item 3 gains these, matched the same way and with the same refusals:

- `sleep`, `seq`, `true`, `false`, `:`, `break`, `continue`, `test`, `[` and `[[`.
- `gh pr checks`, `gh pr view`, `gh run view`, `gh run list`, `gh run watch` and `glab ci status`. They
  read a pull request, a run or a pipeline and take no option that writes a file. `gh run download` and
  `gh pr checkout` are not on the list. `gh run view --log > out.txt` is still a change, because of the
  redirect and for no other reason.
- A `for NAME in WORDS` header. A substitution in the word list is read on its own, so
  `for f in $(rm x)` is still a change.

A loop adds nothing of its own. At the start of a command, `do`, `done`, `while`, `until` and `!` are
syntax, dropped the way `then` and `fi` always were, so the command after them is read as itself:
`for i in 1 2; do pytest -q; done` lists `pytest -q`, and `for f in *; do rm $f; done` is still a change
because of `rm`. A substitution whose body is read-only is read-only, so `out=$(gh pr checks 7)` ages
nothing, and one whose body is not read-only still hides a change.

Two consequences are the part a loop can get wrong:

- **`!` inverts the exit status.** A negated check is listed and its result is never read: the flag and the
  summary no longer say whether the code is sound, so it reads "ran, result not recorded", never a pass.
  A `!` that is not at a command's start, as in `[ ! -f x ]`, negates nothing.
  A negated group's extent is not tracked, so a check after a negated group closes in the same call is read
  as negated too (`! (cd . ; pytest -q) ; pytest -q`). That fails toward no recorded result, never a pass.
- **A loop body may run again from where it ended.** A relative `cd` inside a loop leaves the directory
  unplaced, and so does any `cd` that moved the directory inside a loop for the commands after `done`,
  because the loop may have run any number of times, or none.

Unchanged: `git commit` and `git push` stay commands that may change files (see the 2026-10-23 amendment
above). With the commit and the push in the session the earlier pass is still aged by them, and the polling
loop adds nothing; without them the loop alone does not age it.

### Amended 2026-10-27: the command a hook rewrote is the command that ran

A `PreToolUse` hook can replace a Bash call's command before it runs. RTK is one: it turns a typed
`ruff check x` into `rtk ruff check x` and the call returns the condensed output (`Ruff: No issues found`)
instead of ruff's own. Claude Code keeps the typed command in the `tool_use` block and records the rewrite
as a separate `attachment` row ([the capture](captures/claude/pretooluse-rewrite-shape-2.1.311-macos.jsonl)).
Compass read only the block, so a rewritten check was read as a raw one and its condensed output went through
rules written for the runner's own text, which the `rtk` rule of 2026-09-24 exists to avoid.

The rule: a Bash call is the command that ran. When an attachment named `PreToolUse:Bash` carries a
`toolUseID` equal to the call's id and its `stdout` parses as a JSON object with a non-empty string
`hookSpecificOutput.updatedInput.command`, that command replaces the typed one everywhere the call is read:
the check's identity, its title and its wrapper stripping, so a rewrite that adds `rtk` takes its result from
the error flag alone. A call with no such attachment reads as before. A `stdout` that is not JSON, not an
object, over 64 KiB, or whose command is missing, empty or not a string is no rewrite, and the typed command
stands. Nothing else in the attachment is read, and the join is by id only, so a rewrite of one call never
reaches another. The masking and clipping of a check line are unchanged and apply to the command that ran.

Measured against RTK 1.1.0 on synthetic projects: of eight condensed outputs (pytest and go test, each
passing, failing and finding nothing to run, and ruff passing and failing; ruff with nothing to run was not
run), none matched a summary rule wrongly. Four matched a rule for the
right reason, which the `rtk` rule would ignore anyway. Jest, cargo and tsc were not installed, so their
condensed formats are unmeasured.

A hook may also normalise the invocation, not only wrap it. RTK 1.1.0 rewrites `python3 -m pytest tests` to
`rtk pytest tests`, `npx vitest run` to `rtk vitest` and `npx eslint .` to `rtk lint .`. The check's title and
identity are those of the command that ran, so a session where a hook was added part-way lists one check under
two identities. Compass reads `rtk lint` as the eslint runner, including `--fix` as a change, and a bare `lint`
is still no runner. The rewrite is also applied to a call carried from an earlier page of the transcript.
A page read before the hook's record arrives has already published the fact for the typed command, and a
rewrite that changes the check's title gives it a different id, so the pages alone keep that earlier fact.
The source comparison names it as changed, whether the later read is a continuation or a whole read, and a
reader that acts on a change by reading the whole file again ends with the same checks as a read of the
whole file. Until it does, a reader holding only the earlier pages still has the typed command's check.

### Amended 2026-10-27 (owner): `rtk proxy` is not a wrapper that rewrites output

[The closed lists](#the-closed-lists) name `rtk` as a wrapper whose checks read the error flag alone. `rtk proxy`
is RTK's unfiltered mode: [the capture](captures/rtk/proxy-passthrough-1.1.0-macos.jsonl) shows a pass summary
printed unchanged with the command's own exit status, so `rtk proxy <runner>` is stripped to `<runner>` and read
from its output as if `rtk` were absent, and bare `rtk <runner>` keeps the flag-only rule. A different program,
Rust Type Kit, is also installed as `rtk`; the capture's version line reads `rtk X.Y.Z` for the one measured.
rtk 1.1.0 renamed `rtk proxy` to `rtk bypass` and kept `proxy` as a deprecated alias; the amendment of
2026-10-28 below reads `rtk bypass` the same way.

### Amended 2026-10-27 (owner): pytest's `-p no:<plugin>` is shown

Item 5 of this ruling masks the word after `-p` as a password for every runner, and a pytest check then read
`-p …REDACTED` where the agent had passed a plugin flag. After wrappers are stripped, a pytest runner (`pytest`,
`py.test`, `python -m pytest`) shows the word after `-p`, or the joined `-pno:<name>`, only when it is `no:` and an
identifier of letters, digits, `_` and `.`. Any other word stays masked, because `-p hunter2` cannot be told from
`-p myplugin`, and every other runner and `-P` keep the mask. A word deliberately spelled `no:<identifier>` after `-p` in a
pytest check is shown whatever it is; credential-shaped values are still redacted by shape. The output-tail scrub
and the call's masked-value set keep the unconditional `-p` mask, so a shown plugin word can still be erased from
an echoed tail: that side only over-masks.

### Amended 2026-10-27 (owner): the cutoff counts the commands the reading never received

"Read all 14 entries after your intent" read as everything, when the session had also run seven Bash calls that
are not checks, among them the CI polls that proved the goal. Compass reads only the time of the latest command
that can change files, to age an earlier pass (item 3), and nothing about the read-only ones. The cutoff now adds
one sentence when any ran: "The session ran 7 other commands, 4 of them read-only; Compass did not read what they
did." The sentence names the session and not the window, so a long session can read "412 other commands" beside
three listed entries. The two counts come from the session scan: exact for the whole session when that scan read the whole
transcript, and a lower bound when it began late, cut from the tail or pushed to a later horizon by an unread
subagent transcript, because it counted only the commands after that point (the 2026-10-28 amendment at the end
of this ruling stores the floor). The counts sit beside the
[measured coverage](#amended-2026-10-04-owner-disclose-measured-reading-coverage) the reading already stores.
Read-only is the scan's own test of whether the command could change a file. A session that ran none says
nothing.

The figure counts foreground Bash calls that hold no check. Background launches, calls that did not balance or
never ran, and a call that also runs a check are not in it, and a call that holds several commands counts once, so
it is a count of calls and a floor. A reading from the unasked-check lane carries no counts, so the page says they
were not recorded (the lane now carries them: [the 2026-10-28 amendment](#amended-2026-10-28-owner-the-unasked-lane-withholds-a-mixed-calls-tail-and-says-what-a-later-pass-superseded)).

The stored `coverage` mapping gains `other_commands` and `read_only_commands`, both or neither, so a reading
stored before this change keeps its five keys and still validates. The page says "How many other commands ran
beside the entries read was not recorded for this reading" for any reading without them, which includes a session
on a harness with no scan. A lone count, a count that is not a whole number, and a read-only count above the total
refuse the reading, because a malformed count read as zero would say no command ran. No command text is stored or
sent: both are integers, and the model's prompt does not change.

### Amended 2026-10-27 (owner): the unasked lane reads failed results

Item 10 ("the unasked lane never receives tool outcomes") is opened for failed results only, by
[DEC-31](#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor), without waiting
for DEC-18's rubric thresholds. This is the build.

- **What the lane receives.** A tool report is listed in the unasked ledger only when its result is
  `failed` and its subject is a check, a tier 3 command or a CI command
  ([DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)), and
  the command can fail. A pass, a run that recorded no result, a CI pass, a write, a pull request, a skill and
  a command that cannot fail are never listed. The output tail rides with a failed row alone. The same rule
  holds the ledger whatever the press read: `reading_ledger.build_ledger` takes `failed_only`, set by the lane and by
  nothing else.
- **Why failures and not passes.** The lane raises departures and never reassures. A failure adds signal
  against the goal; a pass would add a comfort the lane may not give, and the ruling's evidence floor is why.
  The reading says so in its cutoff, and the model's "no check found" stays unread rather than absent when a
  report was left out.
- **Where it applies.** Claude Code reading a Claude Code session, with a destination Compass can name.
  No grant is asked for, as for a pressed reading. A Codex fallback keeps the words-only Allow it runs under,
  which does not cover tool output, so it sends none. The output tail follows the vendor rule
  (`reading_route.tails_for`); on the one route that sends, the session's own vendor, that is every tail except a mixed call's, which
  [a later amendment](#amended-2026-10-28-owner-the-unasked-lane-withholds-a-mixed-calls-tail-and-says-what-a-later-pass-superseded) withholds.
- **What stays.** The caps (three per session, twelve per rolling day, a fifteen-minute floor), the rule that
  only a typed goal makes a session a candidate, and the lane's refusal to send the agent's messages or an
  outcome line.
- **What was rejected.** Listing every result so the model could weigh a pass against a failure: it is the
  reassurance the lane is built not to give. Sending a failure's tail to Codex under a words-only Allow: it
  widens an Allow past the content it disclosed.

### Amended 2026-10-28 (owner): `rtk bypass` is read as unfiltered, like `rtk proxy`

`rtk bypass --help` says it executes the command without filtering and that `rtk proxy` is a deprecated alias
that behaves identically, and [the capture](captures/rtk/proxy-passthrough-1.1.0-macos.jsonl) now holds the
same three arms for both spellings with identical output and status. `rtk bypass <runner>` is stripped to
`<runner>` and read from its output as if `rtk` were absent, whether the agent typed it or a hook rewrote the
command to it. Bare `rtk <runner>` keeps the flag-only rule. The check reader, the masking pass and the tool
family reader each take `bypass` wherever they took `proxy`. So does the hook-side irreversible-shape matcher, a
separate closed list: `command_shape` in `event_hook.py`, and its copies in the Gemini and Droid roots, strips an
`rtk bypass` prefix as well as `rtk proxy`.

### Amended 2026-10-28 (owner): C-style and bare `for` headers are read-only

The polling rule above counted `for NAME in WORDS` as read-only, so a loop written `for ((i=0;i<3;i++))`,
`while ((i<3))` or `for i` aged every earlier local pass as "before a change", though none of them writes a
file. Under-coverage of this kind keeps a pass aged and never makes a false one.

- **The headers.** `for ((init; test; step))` is read as one arithmetic header, not split at its semicolons;
  bare `for NAME` (which loops over the positional parameters) is a header when `NAME` is an identifier; an
  arithmetic command such as `((i++))`, which `while ((…))` also uses, only sets a shell variable.
- **What still ages a pass.** A redirect on any of them, a substitution inside them that writes, and every
  body command that is not read-only, so `for ((;;)); do rm x; done` and `for ((i=0;i<3;i++)); do echo x > f;
  done` still count as changes. A check inside the loop is still found and listed.

### Amended 2026-10-28 (owner): Biome, Storybook and Gradle check runners join the closed list

A reader on a Java project, or on a monorepo that runs Biome or Storybook tests, saw those runs listed as
commands with no result. The closed list in item 3 grows by these runners, matched the same way as the rest
(first words of a stripped segment, with `pnpm exec`, `pnpm` shorthand, `npx` and the other wrappers removed):

- **Lint.** `biome check` and `biome ci`.
- **Test.** `storybook test`, `test-storybook`, and the `test:stories` script spelled `pnpm test:stories`,
  `yarn test:stories`, `npm run test:stories`, `pnpm run test:stories` and `yarn run test:stories`;
  `gradle check` and `./gradlew check`.
  `gradle test` and `./gradlew test` were already named. `gradle build` is not added for its check form: it
  was already a build, and it stays one.
- **Fixer spellings.** `biome check` or `biome ci` with `--write`, `--fix`, `--apply`, `--apply-unsafe` or
  `--unsafe`, `biome format --write`, and a Storybook test run with `-u`, `--update`,
  `--update-snapshots`, `--updateSnapshot` or `--update-snapshot` rewrite files. The `test:stories` script
  spellings above are fixers with the same flags, whether given directly or after a bare `--`. A run with
  one is a fixer that ages every earlier pass, as `eslint --fix` is, and a declared script whose body holds
  one is not a check. `-u` is read as a fixer only for the Storybook runners, because other programs use it
  for something else.
- **Last-line summaries.** The table in
  [DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes) gains
  two rows, each from output measured or documented. Biome prints `Checked N files in Xms. No fixes
  applied.` for a run with nothing to report, and a failing run ends on `Found N errors.` or on `Some errors
  were emitted while running checks.`, which one depending on how its streams interleave; a pass line is
  refused when either failure line sits above it, and a run that checked no files is not a pass. Gradle ends
  on `BUILD SUCCESSFUL in Ns` or `BUILD FAILED in Ns`, then an `N actionable tasks` line that is skipped from
  the end. Storybook's runners have no row: `test:stories` is a project script whose wrapper may print after
  the test runner's own summary, and the exit status alone speaks for them.
- **What was rejected.** Reading `Tests` lines for `storybook test` because it runs vitest: the line that ends
  the output belongs to whatever the project wraps around it, which a closed table cannot know.

### Amended 2026-10-28 (owner): more command-line forms are masked, inline scripts are opaque, and the scrub is one pass

Now that every command's line can be listed, a credential in a form masking did not know was shown whole
(the upkeep item 4 of
[DEC-31](#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor) names).
Three changes, none changing what a check records.

- **More forms.** `records.mask_words` also masks the value after `--secret-string`, `--passphrase`,
  `--pass`, `--pwd` and `--credentials` (joined by `=` or in the next word), kubectl's `--from-literal`
  value (the key stays), `--value` for `aws ssm put-parameter`, npm's `_authToken` line, `--body` and `-b` under `gh secret`
  only, `-w` for the `ldap*` tools, `-N` for `ssh-keygen`, an openssl `pass:` prefix (on an openssl line or after `-pass`, `-passin` or `-passout`), and the token of
  `cargo login`. Words that only look like these stay readable: `--max-tokens=4096`, `docker run -u
  1000:1000`, `--pass-with-no-tests`, `--password-store=basic`, `pytest -p no:cacheprovider`, `gh pr create
  --body`. The `user:password@` pattern was quadratic in the length of a word and is now linear: it starts
  a try only at the head of a run of user characters, and reads only the text up to the last `@`.
- **Inline scripts.** On a line that lists a command that is not a check, the script argument of
  `python -c`, `node -e`, `node --eval`, `ruby -e` and `perl -e` is one ellipsis, also behind a wrapper
  (`docker exec`, `kubectl exec --`, `timeout`, `uv run`), because the interpreter is found by scanning
  the words rather than by the wrapper's own grammar. Each interpreter has its own list of flags that
  take a value, so `-I` and `-i`, which take none, never swallow the `-c` after them. Code carries a
  literal credential in no shape a mask can find. A script file or a `-m` module is not an inline script,
  so `python -m pytest -c conf.ini` keeps its words. A check line keeps the rule it had.
- **One scrub pass.** `value_scrub.scrub_values` compiles one alternation per pattern over every spelling of
  every value, longest first, applies the userinfo pattern before the plain one so the longest spelling
  wins inside `user:password@`, and caches the result by the set of spellings (two entries, held in
  memory for the process). Compiling cost 0.45 s per call at 512 values and now costs about 0.04 s for
  the first scrub of a press and a few milliseconds for the later ones; 4,096 values take about 0.3 s
  the first time. The press's bound on masked values rose from 512 to 4,096 and keeps the newest values;
  dropping any marks the press partial, and a partial press stores a fixed sentence in place of the
  explanation (`reading_verdict.SCRUB_WITHHELD_DETAIL`; `PressChecks.masked_values_partial`,
  `ToolOutput.masked_values_partial`) rather than publish one it cannot say is scrubbed.
  What was rejected: keeping the first 512 and dropping later
  ones without a word, which is what the old bound did.

### Amended 2026-10-28 (owner): npm auth keys, more inline interpreters, the withheld sentence and touching values

Four small changes to the masking and scrub, each closing a way a value or a false sentence could reach a page.

- **npm keys.** `_auth` and `_password` are masked like `_authToken`: after `npm config set`, in a
  `//registry/:_auth` or `:_password` key, as `--_auth=value` or `--_auth value`, and in `.npmrc`-style lines.
- **Inline scripts.** A tier 3 line shows `bun -e`, `bun --eval` and `bun -p`, `deno eval` and `php -r`
  as one opaque word, as it does `python -c` and `node -e`. `sh -c` and `bash -c` stay readable, because
  their string is parsed again as commands and masked word by word.
- **The withheld sentence.** The fixed sentence that says an explanation was withheld is stored only when
  a reply carried an explanation. A departure or an unfinished result with no explanation stores none.
- **Touching values.** Two masked values with nothing between them reject each other at the word
  boundary, so neither was masked. A run of two or more touching values is now read whole and each value
  in it is masked.

### Amended 2026-10-28 (owner): an unlisted flag's path value, a deno script and chained values

- **Inline scripts.** A path-like word right after an unlisted interpreter flag is that flag's value, not the
  script file, so `node --diagnostic-dir /tmp/x -e ...` still shows the script as one opaque word. A script
  file ends the scan only when no flag stands before it. The cost is a script's own flag value hidden on a
  tier 3 line (`node --strict deploy.js -e prod`), which is the safe side. `deno eval` hides every plain word
  after its flags, because an unlisted flag's value is indistinguishable from the script.
- **Chained values.** The scrub repeats its pass until nothing changes, so a value that was rejected at the
  boundary of another value is read once that one is a marker: prose `V1:V2` masks both. The flag pass takes a
  whole run after `-p`, so `-pV1V2` masks both values. Strict (output tail) mode still keeps a `:`, `.` or `/`
  between two values as part of one word, as before. Superseded 2026-11-02 for `:` by
  [the 2026-11-02 amendment](#amended-2026-11-02-owner-a-colon-shields-no-value-and-a-scrub-that-cannot-finish-withholds): a colon ends a value in both modes. Superseded
  2026-11-02 for a value touching one already masked by
  [the escape and marker amendment](#amended-2026-11-02-owner-a-colour-code-an-escape-or-a-non-ascii-letter-shields-no-value-and-the-marker-ends-no-word):
  it is masked in the same pass, not the next.
- **Deep and heavy sets.** Superseded 2026-11-02 by
  [the 2026-11-02 amendment](#amended-2026-11-02-owner-a-colon-shields-no-value-and-a-scrub-that-cannot-finish-withholds): a set nested deeper than forty is
  withheld, not read flat, and the press bound counts spelling mass, not characters. The prefix tree is built without recursion past forty nested values, and a
  set that deep is read as a flat alternation, longest first: about 400 values that each extend the last
  once raised a `RecursionError` out of the scrub, and a press would have failed. The press also keeps
  masked values only up to 131,072 characters in total, newest first, and marks itself partial past it
  as the count bound does: compile time follows total length, and 4,096 values of 1,000 characters took
  32 s and 2.4 GB to compile cold.

### Amended 2026-11-02 (owner): a colon shields no value, and a scrub that cannot finish withholds

The scrub above failed open at four edges. Each now hides the value or withholds the text.

- **A value after a colon in an output tail.** The strict (output tail) boundary rejected `:` before a
  value, so an echoed `curl -u alice:<password>` or an `auth alice:<password> failed` line kept the
  password in the tail a press sends. The strict before-boundary now admits `:`, as prose did. Output
  with ordinary colons and no masked value (a timestamp, `file.py:12`, a URL without credentials) is
  unchanged. The strict after-boundary no longer counts `:` either, so a value before a colon is
  masked too: `auth <password>: denied`, `password <password>:`, `<password>:8080` and both values of
  `V1:V2`. A one-element colon lookahead that blocked `:` before a word was the first proposal; it
  left `<password>:8080` visible, because `8080` is no masked run. A value inside a longer word
  (`<password>x:8080`, `<password>.py:3`) still stays, and this only ever hides more.
- **Colon chains and colons in prose.** A pass freed only the rightmost unmasked value of a chain
  `V1:V2:…`, and the loop stopped at sixteen passes without saying so: forty values left twenty-four
  visible. The prose after-boundary no longer counts `:` as part of a word either, so each value of a
  chain is masked in one pass, and so are `<password>:5432`, `<password>:src` and the middle value of
  `V1:V2:word:V3`, which the explanation used to keep. A chain that ends inside a longer word
  (`V1:…:Vn.py`) hides all but its last value, where the old boundary hid none. Dropping `:` was first
  rejected because it changed 5,168 of 12,000 random outputs, with a one-element colon lookahead built
  instead; that lookahead kept `<password>:5432` and made a colon-bearing value's scan quadratic. Every
  one of those changed outputs hides more, and the owner's rule is that hiding more is fine: on the
  repository's own docs, with 200 identifiers drawn from them as stand-in values 40 times, 24 of 36,812
  lines changed, each toward hiding (`max-height:184px` became `…REDACTED:184px`). A lookahead over the
  whole chain was quadratic too (7.5 s at 48,000 characters), and reading the whole chain and splitting
  it back left fragments of overlapping values.
- **Touching runs read once.** A run of touching values was one atomic regex, two or more spellings
  and the after-boundary. Its scan restarted at every offset the before-boundary admits, which inside
  a run of `:FakeWxyz` or `!FakeWxyz` values is after every `:` or `!`, and read the run to its end each
  time: 3.5 s at 160,000 characters, in both modes, on main as well. `value_scrub._mask_runs` finds the
  offsets with a two-spelling lookahead, follows the longest spelling from each and remembers where
  every offset's chain ends, so each offset is walked once (0.05 s at 160,000). It returns exactly
  what the regex returned: a differential test against a frozen copy holds them equal, and 338,000
  seeded passes in both modes did not differ. Narrower fixes were measured on 20,000 cases heavy in
  colon-bearing values and rejected, because each hides less: leaving colon-bearing spellings out of
  the run (5,114 cases more visible than before), not restarting after `:` (the same order), and
  dropping the run's after-boundary (fragments of a longer value left behind).
- **Spelling mass.** Compile time follows the spellings a value is searched in, not its length: one
  value of 131,064 quotes weighs nineteen times its length and took 9.7 s to compile cold within the old
  131,072-character budget. `value_scrub.SCRUB_SPELLING_MASS_MAX` (270,336, the mass of 4,096 ordinary
  32-character values, so that press keeps every value) replaces the character budget. The press counts
  each value's mass, keeps the newest that fit, and drops a value heavier than the whole budget alone,
  where it used to evict every older value first. The count bound of 4,096 stays beside it.
- **First-character fan-out.** The compiled root has one branch per distinct first character, and every
  position the before-boundary admits tries them all, which non-ASCII text makes every position:
  4,096 CJK-led values cost 2.4 s over 120,000 characters, 16,384 cost 18 s. Each start pattern now asks
  for a first character before the root, and `value_scrub._ROOT_FANOUT_MAX` (128: all 95 printable ASCII
  characters, the shell-quote form's `'` and room for accented and CJK values) withholds a set past it.
  The worst admitted case, 127 first characters over 1.6 MB of text, costs 1.3 s.
- **Tails held across refreshes.** A refresh re-reads each transcript and rebuilds its tally, so every
  call's output tail used to compile its value set again: the pattern cache keeps 2 sets and Python's
  regex cache 512 patterns at six per set, and 95 distinct sets cost 7.4 s per refresh.
  `check_results._scrubbed_tails` holds each scrubbed tail by digest of the output and of the value set
  (4,096 entries, about 1 MB), so a changed set is scrubbed again and an unchanged one costs a hash. The
  key is a hash, so the cache holds no masked value. A per-refresh compile budget that fails closed was
  rejected: it would withhold tails that are fine.
- **Fail closed.** `value_scrub.scrub` returns the text and whether it is complete. A set heavier than the
  budget, one with more than `_ROOT_FANOUT_MAX` first characters, a prefix chain deeper than forty (which used to fall back to a flat alternation, 54 s on
  50,000 quotes), or a text still changing on the fourth pass compiles or returns nothing: the text is the
  bare marker and `complete` is false, so a caller that ignores the flag still shows nothing.
  An explanation stores `reading_verdict.SCRUB_WITHHELD_DETAIL`, and an output tail becomes
  `check_results.TAIL_WITHHELD` in the prompt and is never searched for a verdict's quote. Passes fell
  from sixteen to four: with `:` ending a value, 12,000 random colon-heavy scrubs settled in two passes or
  three, in prose and in a tail. Re-measured, and the `later` pattern set removed, by
  [the escape and marker amendment](#amended-2026-11-02-owner-a-colour-code-an-escape-or-a-non-ascii-letter-shields-no-value-and-the-marker-ends-no-word).
  What was rejected: chunking the alternation (still O(text x branches)), an iterative tree builder (the
  regex parser recurses per nested group), and a tree to depth forty with a flat tail below it
  (unbounded per position).

### Amended 2026-11-02 (owner): a colour code, an escape or a non-ASCII letter shields no value, and the marker ends no word

The scrub's word boundaries still let five neighbours keep a masked value visible, in the output tail a
press sends and in a stored explanation: a terminal colour code (`\x1b[1m<value>`, whose final `m` read as
part of the word), a literal escape (`\n<value>` in a JSON string), a non-ASCII letter (`密码<value>错误`,
`é<value>`, a fullwidth digit, since Python's `\w` is Unicode), a second `-p` after a colon
(`-pA:-pB` kept B), and a value touching one already masked (the marker ends in the letter `D`). Each is
now masked. Text with no masked value in it is unchanged byte for byte, colour codes included. Figures
said to be from planning were measured on the prototype the build followed; the rest on this build.

- **ASCII boundaries.** Only an ASCII letter, digit or `_`, or a filename character, makes a value part
  of a longer word. The classes are spelled out rather than set by `re.ASCII`, which would also change
  the `\s` that ends a userinfo head at a no-break space. On the repository's own text (373,372 lines,
  200 identifiers drawn as stand-in values 20 times per mode) 4 of 172,032 lines that held a value
  changed in planning, each a value before a non-ASCII letter that is now masked
  (`Przemysław` with `Przemys` a value becomes `…REDACTEDław`); on the tool output of 150 local
  sessions, 0 of 62,022 lines changed.
- **Colour codes.** A noncharacter separator goes after each terminal escape and is removed before the
  scrub returns: a CSI sequence of any length (`\x1b[` or the one-character U+009B), an SS2 or SS3
  sequence (`\x1bOA`) and a two-byte escape (`\x1b(B`). Stripping the escapes was rejected: it changes
  every coloured line of a prompt, and where an escape's final byte is a value's first character
  (`\x1b[F…`) it eats that character, which showed a five-character piece main hid in 79 of 102 such
  cases in planning. One lookbehind per CSI length was rejected too: it needs a length cap and doubled
  the plain scan. The first build carried that design's cap of 32 parameter bytes into the separator,
  and review found that a 24-bit foreground and background in one SGR
  (`\x1b[38;2;255;255;255;48;2;255;255;255m`, 33 bytes) still shielded the value; review found SS3 and
  U+009B shielding too. The cap is gone. The separator is skipped where a spelling starts inside the
  escape and runs past its end, which closes the consumption case (in planning, 45 whole values shown
  in 3,000 cases without the guard, none with it). Only the last `longest spelling` offsets of an
  escape can start such a spelling, so an escape of any length costs at most that many matches. And a
  separator goes only after an escape whose last byte would join the value to a word: after a `:`
  (`u \x1b:<value>@host`) it split a userinfo head from its value, which main masked.
  Four shapes stay as visible as on main: a value after a colour code when some masked value itself
  holds an escape character, since no escape is then separated; a value after a colour code written out
  as text (`\u001b[31m`, `\033[0m`); a value that begins inside the code before it (`\x1b[1F…`, or
  values `mFake1x` and `Fake1x` after `\x1b[1m`), where the guard rightly leaves the code joined; and
  the upstream marker below.
- **Literal escapes.** A backslash escape (`\a\b\e\f\n\r\t\v`) before a value is admitted by a
  lookbehind, not a separator, because a password may hold a backslash and a lookbehind can only admit a
  position, never split a value. `\x` and `\u` escapes were left out (17 ms more at 4,096 values in planning), so a
  value glued after one stays shielded; SECURITY.md lists it with arbitrary encodings.
- **The flag run.** The flag's lookbehind no longer lists `:`, so `-pA:-pB` hides B. With the regex kept
  that is quadratic when a value holds `:-p` (0.82 s at 80,000 characters in planning), and main already was for a
  value holding ` -p` (3.13 s at 160,000). `value_scrub._mask_flags` follows the longest chain of spellings
  from each `-p` once, through the `_chain_ends` helper `_mask_runs` uses, which is exactly what the atomic flag regex read: a
  differential test holds them equal, and 70,848 passes did not differ in planning. The ` -p` run
  now takes 0.055 s at 160,000 characters.
- **One long value.** The prefix tree reads a failing long literal to its end at every offset where the
  text shares its start, so one masked value made a scrub cost the text's length times its own: a `-p`
  followed by `!` characters and an `x`, scrubbed against text of `!`, took 1.1 s at 30,000 characters,
  4.0 s at 60,000 and 14 s at 120,000, on main as well. Spellings of 64 characters or more
  (`value_scrub._LONG_SPELLING_MIN`) now leave the tree and are found by `value_scrub._LongIndex`, a rolling hash
  of the text that costs one comparison per candidate offset (the same recipe takes 0.42 s at 120,000).
  The start patterns match only the first 64 characters of each long spelling, a superset of the real
  starts, and the readers ask the index for the end. The `user:value@` reader walks its heads in Python
  for the same reason. A hash hit is not re-checked character by character: a collision (about 2^-61
  per comparison, with a base drawn once per process) can only mask extra text, and a re-check would
  make overlapping true matches quadratic again. A differential test holds the output equal to the
  all-regex scrub, lowering the threshold to 3 so that nearly every spelling takes the index path, and
  a 40,000-case fuzz in review found no difference. Two fixes were rejected. A fixed-length prefix check
  does not help the recipe, because every offset passes it. A fail-closed bound on longest spelling
  times text length would withhold a legitimate long value, such as a private key, on a large tail,
  and bounds the work without making it linear. Not covered: many long spellings that share their
  first 64 characters cost one hash comparison each per candidate offset (1,900 of them took 3.3 s at
  130,000 characters), and values that each extend the last are no longer counted by the depth bound,
  which now applies to the short spellings only.
- **The marker ends no word.** While the passes run, each masked value, and each `…REDACTED` already in
  the text, is held as one Unicode noncharacter (U+FDD0 to U+FDEF, reserved for a program's internal use;
  the Private Use Area was rejected because Nerd Font icons live there), swapped back to the marker
  before the scrub returns. A value right after a masked one is then admitted like one after a space.
  Admitting a value after the marker alone withheld 141 strict and 199 prose cases of 20,000 hostile ones
  for want of passes in planning, each peeling one value per pass. So the single-value pass
  chains: after it masks a value ending at an offset it tries the next value there at once, as the next
  pass would. With the pass cap lifted to sixty, 2 of 32,000 hostile scrubs on seed `fx` needed a fifth
  pass and are withheld at four, which fails closed; on seed `7` none did, and none of 1.44 million in
  the differential below was withheld.
  Masking a run's longest admitted prefix and restarting was rejected: in planning it traded 15 to 23
  whole values for others on the widest alphabets. A text that leaves fewer than two noncharacters free withholds.
  When a spelling holds the marker's `…`, or starts with `REDACTED` and runs on, markers stay as text,
  since holding one would cut such a value in two. A value right after such an upstream marker then
  stays as visible as on main.
- **The `later` set is gone.** Passes after the first used to drop every spelling the marker contains,
  or a value `REDACTED` would match inside each new marker. The filed mechanism (an `if not later` exit)
  never ran, since every value has a quote-wrapped spelling the marker lacks; the defect was that a bare
  copy the first pass left was never searched again and the scrub reported itself complete:
  `'REDACTED':REDACTED@h` with values `REDACTED` and `EDAC` returned `…REDACTED:REDACTED@h`. With markers
  held as a noncharacter every pass searches every spelling, one pattern set is compiled per scrub, not
  two, and a text the first pass leaves unchanged returns at once. Passes stay at four: of 32,000
  hostile scrubs (the `diff3` and `wide` corpora below, seed `-7`), 988 had no spelling to search, 4,143
  settled in one pass, 24,773 in two, 2,090 in three and 6 in four. On seed `fx`, 952 had none, 4,065
  settled in one, 24,919 in two, 2,055 in three, 7 in four, and 2 needed a fifth and were withheld.

**What it costs.** Process time on Python 3.12, median of five, against main at 8767ab87:

| Text | Main | Now |
|---|---|---|
| Cold press, 4,096 values, 8 KB tail | 0.096 s | 0.092 s |
| Warm tail, 4,096 values, 8 KB | 0.012 s | 0.011 s |
| 1 MB of docs, 4,096 values | 0.228 s | 0.170 s |
| 160,000 characters of ` -p<value>` | 3.13 s | 0.055 s |
| 160,000 characters of colour codes, long SGRs, U+009B, crossing escapes or a run of escapes | 0.027 to 0.033 s | 0.053 to 0.081 s |
| 160,000 characters of `\n<value>` or `密<value>` | 0.026 s | 0.040 s |

The escape and neighbour shapes cost more because they now mask what main left; each is linear, and a
test holds the escape, flag and single-value readers' work to twice at twice the length.

**The differential, and the residue the owner accepted.** Each case is scored as the final review of the
colon change scored it: more visible when any value, or any five-character piece of one, appears more
often than in the reference. Six seeded corpora, seeds `<corpus>-1` to `<corpus>-3`, 40,000 cases each
in both modes, so 1.44 million comparisons against main and against the scrub before the colon change:

| Corpus | Shape | Withheld | More visible than main (pieces / whole values / trades) | Than before the colon change |
|---|---|---|---|---|
| Credentials | `Fake` + 4 to 10 of `ABCxyz0123456789!_`, behind `alice:`, `-p`, `user=`, quotes, `\n`, `\t` | 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Colon values | `Fake…` values holding a `:`, as host:port or user:pass, touching or not | 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Escapes | values beside colour codes, literal escapes, CJK, `é`, a fullwidth digit and `-p` | 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Hostile `diff3` | 3 values of 4 to 7 from `ab1!.-/:'`, `ab1!.-/'`, `abcd1:` or `Fk9:`, one extended by a character, joined by `:` or nothing | 0 | 13 / 8 / 5 | 70 / 19 / 50 |
| Hostile `wide` | 1 to 4 values of 2 to 7 from `a b'"1:`, `é密:a`, `ab:`, `a!:` and the `diff3` alphabets, touching in runs | 0 | 82 / 36 / 38 | 105 / 28 / 52 |
| Hostile `flags` | values of 4 to 8 from `ab1:-p`, `Fk9 -p`, `ab:p-`, `aP-p1`, one extended by `-p` or `:-p` | 0 | 4 / 2 / 2 | 4 / 2 / 1 |

Main itself shows 882 piece cases (509 whole values) more than the scrub before the colon change on the
same corpora, so the residue fell by four fifths. Nearly every residual case has values that overlap one
another and touch; in planning, 2 against main and 3 against the earlier scrub had no two spellings
adjacent, on the `flags` and `wide` corpora. All but 2 of the 99 against main, and all but 6 of the 179
against the earlier scrub, have a value holding `:`; the rest are values of quotes and punctuation such as `!'!'` and `!'!'-`. A trade is a case
where the reference showed another piece that this scrub hides. They are partitions of self-overlapping values, such as values
`:éa:é密` and `a密密密密:` in a run, read from a different start. Reaching zero there needs the old
partitioning back, with the marker ending a word again, and the owner accepted the residue on
deliberately hostile text instead. The suite holds the three realistic corpora at zero against a frozen
copy of main's scrub, with nothing withheld, and the colon values at no more visible than the
one-at-a-time scrub.

### Amended 2026-11-02 (owner): a long reason and a long word are read in linear work

What these read is unchanged; how long they take to read it is not.

- **The remote-job rule.** The pattern that finds a remote job name in a goal-met reason restarted
  after every `.` and `/` of a token and read each restart to the token's end: 7.2 s for a 16,000-character
  Antigravity goal of `a.a.…-a`, 16.9 s for `a/a/…` (each figure covers all four check kinds, since the
  reason was read once per kind). A job
  ends where its run of word characters, `.`, `/` and `-` ends, so `verdict_words._remote_jobs` reads each run
  once: the tail after it, the leftmost start the pattern accepts, then one call of the pattern itself
  at that start, so the matches are the pattern's own. The reason is split into clauses once, not once per
  kind, and the "in", "under" or "of" before a slash-joined job is looked for just before the job rather
  than across the whole reason before it, which was a second quadratic. Possessive quantifiers alone
  were measured and rejected: they remove the backtracking but not the restarts (5.0 s at 50,000
  characters). A differential test against a frozen copy of the old pattern holds every match, group
  and substitution equal.
- **A tier 3 line's long word.** `shlex` builds a token one character at a time, so a 200,000-character
  spaced word took 0.68 s. A word with no quote or backslash is now split on the four blanks `shlex`
  splits on, which is exact; a word longer than 4,096 characters that holds a quote or a backslash is
  shown as `…` without being parsed. Such a word is real (a `gh pr create --body` of more than 4,096
  characters), and its line loses the preview of its first characters that the 120-character clip
  would have left, which is the safe side. A linear POSIX splitter was the alternative, at more code.
  The line is built once per command, not twice.

### Amended 2026-10-28 (owner): the unasked lane withholds a mixed call's tail and says what a later pass superseded

Five edges of the lane above, each a place its words or its payload said more or less than was true.

- **A call that also held a pass sends no tail.** An output tail is keyed by the call and is the whole
  call's output, so a failed check and a passing run in one shell call shared a tail. The lane now drops the
  tail of a call that ever held a passing run, a check or another command, that held more than one run, or
  whose output the scan does not attribute to the one failed check, and sends the failed row's line and
  exit status alone. The last two cases matter because the one exit status of a chained call settles none of
  its runs: `ruff check . && pytest` that failed records the lint run as not recorded, never as passed, yet
  its tail holds the lint run's output. A pressed reading is unchanged.
- **A superseded failure is said so.** The cutoff's sentence "No failed check or command was recorded" was
  false when a failure was recorded and a later whole-suite pass then superseded it. The lane counts those
  rows and the cutoff says "A failed check was recorded and a later passing run superseded it" (or the count),
  both where nothing else was sent and beside the failures that were.
- **The rule about withheld passes needs a ledger that lists failures.** The sentence "Only failed checks and
  commands are listed" now enters a prompt only when the lane admitted tool reports. On the Codex fallback no
  report is listed, so it is left out.
- **The coverage reach is the facts' own.** The transcript's stamp is taken before the facts are collected,
  and the tail coverage is compared against it, so a transcript that grew in between reports its reach as
  unknown instead of a reach later than the facts and counts it sits beside.
- **The lane records the same counts a pressed reading does.** It passes the other-command counts and the
  record's tail coverage to the producer, so its reading no longer says the count was not recorded when the
  scan measured it.
- **The stored goal verdict can quote a check's output.** The lane's tool output carries `quotable`, the
  press's own attribution of one check's tail to one call. The press already read it for the tails, so the lane
  reads nothing more of the transcript, and it is searched and dropped like a pressed reading's. A goal
  reason that quotes a recorded failure's output is `quoted-in-check` instead of `not-found`.
- **A failure outside the window is said so.** The window and the last-turn stop cut the ledger before
  the cutoff asked whether a failure was sent, so a failure after the stop read as "No failed check or
  command was recorded". The lane counts the failed rows the cut dropped and the cutoff says "A failed
  check was recorded outside the window this check read" (or the count).

### Amended 2026-10-28 (owner): the GitLab polling reads are read-only too

`glab mr view`, `glab ci list`, `glab ci get` and `glab ci trace` join the polling commands of the
2026-10-27 amendment above. Each reads a merge request, a pipeline list, one pipeline or a job's log and
takes no option that writes a file, so a session that watches a pipeline no longer ages every earlier pass,
as `glab ci status` already did not. They are the same kind of command as `gh pr view` and `gh run list`: read-only, record no result and never pass, because a command that
reports no failure by its exit status says nothing a reading may rest on. `glab ci run`, `glab mr merge` and
a `glab ci trace` sent to a file are not on the list, the last because the redirect is a write.

### Amended 2026-10-28 (owner): a scan that began late stores its command counts as a floor

A long session often has a scan that began after the start of the transcript: the read was cut from the tail,
or an unread subagent transcript pushed its horizon forward. The 2026-10-27 amendment dropped both counts for
those scans, so the sessions that ran the most commands said "not recorded". The counts the scan did measure are
true of what it read, so they are a lower bound on the session, and a lower bound is worth saying. The cutoff
now reads "The session ran at least 412 other commands, at least 300 of them read-only; Compass did not read
what they did", and "none known to be read-only" where the floor of read-only calls is zero. A floor of zero
is not stored, since a late scan that saw no commands says nothing about the session, so it stays "not
recorded". A scan that read the whole transcript still says the plain counts, and a reading stored earlier
still says the count was not recorded.

A scan can also be late without having moved: a named subagent whose transcript was never saved leaves the
scan's horizon where it was, and its own commands uncounted. The scan publishes how many subagent transcripts
it could not read, so a count with one or more of them unread is stored as a floor too, and the plain counts
are said only where every named subagent was read.

The stored `coverage` mapping may carry one more optional key, `commands_floor`, only as `true` and only beside
both counts. A `false`, a non-boolean or a floor with no counts refuses the reading. The cutoff's bound rose
from 832 to 850 characters, because the two "at least" phrases lengthen the measured worst case from 825 to
843. The page draws the stored sentence, so it needs no new wording of its own.

### Amended 2026-10-30 (owner): DEC-23 applied to Codex

[DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)
item 8 named Codex next among the harnesses whose record carries commands and their exit status.
This is the build, and what it decided. A Codex session's observed record now lists the checks it
ran, its other commands and the files it patched, as the same `tool_report` fact a Claude Code
session's carries, under the same closed lists, masking, 12-entry listing, 120-character line,
180-character tail and redaction. `codex_checks.codex_tool_reports` is the reader.

- The carrier is an `event_msg` row of type `item_completed` whose `item` is a `CommandExecution`,
  codex-cli 0.149 and later, as [the capture](captures/codex/tool-calls-0.149-0.164-macos.jsonl)
  records it. The command is read only in the shape every recorded item has, a shell (`bash`, `sh`
  or `zsh` by basename), `-c` or `-lc`, and the script, which is then read exactly as a Claude
  Code `Bash` command is. A call's time is `started_at_ms` and its result's `completed_at_ms`.
  Codex writes the item only once the command ends, so a command still running has no entry.
  Codex's own "Process running with session ID" line is read only from the header of an
  `exec_command` or `write_stdin` output, before its `Output:` line and at most once per output
  (569 of 569 local yields sit there); what the command printed after that line is its own words
  and can copy the line. Each session id is one call whose effect is not read, dated and ended at
  that session's latest header, as a Claude Code background launch is dated at its launch. So a
  pass followed by Codex's own running header, with no item for it, reads `changed_after`; a pass
  after that session's last header does not on that account; a printed copy of the line adds
  nothing (the 2026-10-30 arbiter's ruling, which replaced DRC-5029's first criterion with these
  words). No item is matched to a header: a command whose item was written began at or before it
  and ended at or after it, so the item already ages every pass the header would. One cost is
  known, and ruled rather than fixed (DRC-5033 item 8): a check that was itself left running, and
  whose item lands later, is aged by its own header. Nothing links the two: of 285 local yield
  sessions, one has an item with its script spanning its header, and none of them a check, and
  matching by time cannot tell the check from a command running beside it. The error is toward
  "possibly changed", never toward a pass.
  A change (a command that may change files, a patch, a tool whose effect is not read) is dated by
  its `completed_at_ms` and a check by its `started_at_ms`, so a change still running when a pass
  began ages it. Dating both by their starts read a pass as current while a `sed -i` begun a
  second before it went on for twenty seconds after; dating both by their ends would read a change
  made while the check ran as earlier than it.
- `exit_code` is the call's status, as Claude Code's error flag is: zero passes,
  a positive code fails. A negative code, a process Codex killed or timed out, and a missing or
  non-integer one record no result, whatever the output's last line says (item 1: an unknown
  status is never success, and a killed run is not a failure either, the Pi timeout precedent). A `gh pr checks` reads its failure from that structured code, exit 1 alone,
  never from text Compass writes into the output.
- `cwd` is a `file://` URI. It is read as a path only with an empty host and no
  percent-encoding, query or fragment, as all 70,012 recorded items are; anything else leaves the
  folder unknown, so a redirect into a file is counted and not published, as after a `cd` Compass
  cannot follow. Each command starts its own shell, so a `cd` in one never moves the next. Written
  paths are read from `session_meta.cwd`, the folder the session began in.
- A `FileChange`'s keys are its paths and each change's `type` and `move_path` its
  kind. An added or changed path is written; a deleted path and the old path of a move age every
  earlier pass and are never shown as written; the new path of a move is written. `content` and
  `unified_diff` are file content and are never read (item 5).
- Some tools' effect on files is not read: the `js` tool, whatever its `readOnlyHint` says, since it
  runs Node with filesystem reach and every recorded call of it says `true`; any connector call
  whose `readOnlyHint` is not `true`; a command in any other shape; a `write_stdin` call that
  sends input to a running command, or whose arguments do not parse (an empty one only polls for
  output); and an `exec` script that may send `write_stdin` input, dated from the script's start
  to its return, since where in the script the input went is not recorded (one that never returned
  ends at the newest record read across the root and every child, since a child can outlast its
  root's last record). A script only polls where every mention of `write_stdin` is a direct call
  given an object literal of plain keys (a name, or a quoted name with no escape) and plain values,
  with exactly one `chars`, a literal empty string, and no subscript on `tools` with a key that
  is not a literal picks a tool. An alias, a subscript or a destructured name hides where the call
  went, and in a literal the later key wins, so a computed, escaped or unread key after an empty
  `chars` may be the input (DRC-5033 item 2). A literal key naming another tool, or a number
  indexing a local array called `tools`, picks nothing that sends input. That reading moved two of
  the 6,750 local scripts that call `write_stdin` to input, a poll whose value is a conditional and
  one malformed literal, and 38 that never name it but subscript `tools` with a computed key, which
  could. None of those 38 mentions `stdin`. An alias of `tools` itself followed by a computed name
  is not seen; no local script holds one. Each ages every
  earlier pass and publishes nothing, the rule this ruling gave Pi: guessing that an unknown tool
  only reads is what would produce a false `consistent`.
- A second call item under an id already read is read under an id of its own, its id and its
  start, never in place of the first, so a read-only command's output can never travel as a
  check's tail and a later failure is never silenced (no local rollout repeats a call item's id).
  It ages earlier passes only as any call does. Refusing it as a call whose effect is not read,
  the first build, turned a failing `pytest` after a passing one into a stale pass (DRC-5033 item
  3).
- A child thread writes its commands into its own rollout, about 44% of all recorded commands.
  Every rollout the Codex store holds whose head names the root's id as its `session_id` is read
  as the root is: 589 of 589 local child rollouts name it, 15 of them a child's child and 132 in
  another day's folder than their root, so a child spawned before a clipped read is found too.
  They are read within the root's own byte budget, newest first, so the bytes a collect reads do
  not grow with the number of children. A child's calls are labelled subagent work, as a Claude
  Code subagent's are, and its ids are prefixed with its thread. The prefix alone does not make an
  id unique: two files can end in one thread id, and a root item id can be written as
  `<thread>/item_001`. So a second rollout of a thread already read is not read and is counted
  unread, and a prefixed id the root or an earlier child already holds keeps the first, the later
  one read under an id of its own, so no rollout's result or tail stands in for another's and no
  failure becomes silence. A pass is marked incomplete, and never supports a `consistent`, when a
  child could not be read (the budget was spent, its version records no exit status, the read
  failed): from that child's last write back, and whatever its time when a read names the child or
  its last write falls inside the part of the root read, as an unread Claude Code subagent the
  parent names is (DRC-5033 item 1). The last write bounds what the child wrote, not a command it
  left running, and an unread child may hold a failure no row lists. An unnamed child older than
  the part read moves the horizon only, which every pass read is after. A pass is incomplete too
  when a child a read names (a `SubAgentActivity` or `CollabAgentToolCall` item) or a `spawn_agent`
  call has no rollout, whatever its time; and when a caller did not look for the children and the
  part read names a subagent (those items, or a `spawn_agent` that did not fail, `wait_agent`,
  `send_message`, `followup_task`, `interrupt_agent` or `close_agent` call).
- Spawns are compared per parent: each rollout read, with the children whose heads name it in
  `parent_thread_id`. Compared with every rollout found, a grandchild found while its own parent
  went unread stood in for a sibling of that parent with no rollout (DRC-5033 item 4). A spawn
  failed only where its whole output, trimmed, is one of the four error forms all 27 local text
  outputs take: "collab spawn failed: ..." (19), "Full-history forked agents inherit the parent
  agent type..." (5), "agent path `...` already exists" (2) and "Provide either message or items,
  but not both" (1). The other 588 are JSON objects. So a failed spawn no longer holds every pass
  incomplete for the rest of the session (item 5), and an answer of any other shape keeps the spawn
  counted. The match is anchored and linear and parses nothing: the first build parsed the output
  as JSON to tell an object, and 200,000 opening brackets raised `RecursionError` out of every
  collect. Reading anything that is not an object as a failure, as it also did, failed open.
- A child's head is read through the first-line cap, 200 KB. One longer than that is read for its
  first 4,096 bytes alone, and only where they open with the fields Codex writes before any free
  text: the root's id, the child's and its parent's (589 of 589 local child heads, none of 498
  roots; the largest field, `base_instructions`, comes later in 1,077 of 1,087). Without it a child
  whose head was too long was neither found nor counted (item 7); the largest local head is 49 KB.
- Discovery keeps what each rollout's head said, since a head is written once: a store that moved
  reads only the heads it has not read. The index #697 built already listed the store only when a
  day folder moved; past the shared metadata cache each rebuild still re-read every head, 0.7 to
  0.8 seconds at 9,000 rollouts (item 6).
- A rollout written before 0.149 records no exit status. Its commands are
  not read or counted, and the scan publishes `commands_unreadable` and no count, so the page never
  says no check ran. Where the head names no version, shell calls with no command item say the same.
- Claude Code's own records are not read. No trailer line is stripped, since Codex appends none
  and the same words are the program's; no hook rewrite, no `gitOperation` record, no pull request
  link and no background-launch pairing is read, because Codex writes none of them. A Codex CI
  poll binds through the goal's own link.
- It lives in the observed record only, out of the semantic history store and every session
  row field (item 6). A press sends it under the vendor rule:
  [DEC-31](#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor). A
  Codex reading of a Codex session may be sent every masked line and tail; a Claude Code reading
  of one is sent each line and status and the tails of checks and CI reads alone. The live
  estimate, the Live monitor and steer back stay Claude Code's.
- The unasked lane stays Claude Code's. Claude Code checking a Codex session would send its
  failures to another vendor, which item 2 of the vendor rule allows but nobody has walked, so the
  lane's failed-results admission keeps to the harness it was ruled on.

What was rejected: reading Codex's own `parsed_cmd`, a second parser that would have to agree with
this one; parsing the `Exit code:` text of 0.77 to 0.91 rollouts, which covers a few old versions
and none since. Giving each child rollout a budget of its own, which would multiply the bytes a
collect reads by the number of children. Linking a yield to its command item by id, which never
works: the session id Codex prints is not the item's `process_id` (568 of 569 local yields).
Matching a yield to a command item running at it by time, the first build: it cost yields times
items, so 20,000 printed copies of the line beside 8,000 commands took 16 seconds a read, and its
end, the newest record of one rollout, left a child's pass after the root's last record current.
Resolving a yield by Codex's later "Process exited" line, which buys about 1 case in 6,500 and
holds a session with a dev server stricter than Claude Code for its whole life; and dropping the
rule, which fails the issue's own first criterion. Prefixing a child's ids by its place in the
read, which would move every stored citation when two children's modification times swap.
Reading a yield out of what an `exec` script printed, which is the script's words rather than
Codex's, so a command left running inside a script and never written as an item is still not seen.
Holding an unread child's passes incomplete only until a `SubAgentActivity` records its end, which
would leave a pass after it reading complete while the child could hold a failure no row lists,
and a Codex session laxer than Claude Code's named-child rule. Reading every use of `tools` but a
dot access as a possible `write_stdin`, which moved 1,345 local scripts, nearly all a `tools` folder
in a path. Linking a check left running to its header by the command's script, which 1 of 285
local yield sessions could use.

## DEC-24: your intent is a drafted goal and a checklist, and a correction is yours to copy

### Amended 2026-11-30: Codex Steer back holds messages

Owner ruling (DRC-5634):

> Ship Steer back for Codex as built, but drop paste recognition. After a Codex Copy, every message until the
> next progress check is held: shown as the reader's words, never offered or saved as a goal or outcome line,
> and it neither demotes nor clears a departure. One simple rule for every consumer.

The offer and delivery hints apply to Codex departures. Levels stay withheld on the board and
in terminal output. Copy records a time for the full session ID. Every native user message in
the window is held through the first subsequent stored check's completion time, inclusive.
The Copy records the current completion identifier under the same lock as assessment
publication, so a check already completed before the press cannot close the window. A failed
or withheld check leaves the window open. If closure is missed, a consumer can use a newer
stored completion. An open window covers a second Copy message press. At 33 windows the two
oldest merge, including any gap between them, so earlier holds survive retention.

The next check still reads the session. A Codex `$compass` action is excluded at native
message admission, before text is flattened. Rollout replacement and partial lines cannot
move the window. The store keeps session IDs, times and the completion identifiers needed to
order a Copy against earlier checks. The
[security contract](security/readings.md#check-progress-cancel-and-copied-corrections) covers errors and
retention.

When the board cannot classify a Codex message, the reader still sees it in Activity. Progress
checks withhold its citations and keep independently supported agent evidence. When classification
returns, the reader can press **Find goal** again. A result from before the interruption expires
even when the same hold ranges return.

Amended 2026-10-22: item 3's Expected outcome is folded into an accordion under the Goal, closed by default and labelled "Expected outcome (optional) · up to 6 lines". It opens by itself over saved lines, a drafted or pending line, and a departure citing a line, on each rise of that condition rather than whenever it holds, so a reader's close stands. `+ Add a line` moved inside it. The six-line and 240-character limits are unchanged.

Amended 2026-10-11 by [DEC-27](#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result): item 3's Expected outcome is one optional empty line by default, and the Direction question's summary shrinks to one line while Keep keeps its two presses.

Decided 2026-09-24 (DRC-4675). It brings the Session Drift Detection design's option C, "Unified
intent and drift panel", into the rulings. The panel is built by DRC-4680, the copied-correction
route by DRC-4678, Cancel by DRC-4693, Steer back by DRC-4681 and Update intent instead by
DRC-4697, among the milestone's other layers.

A reader who opens a session to see whether it drifted meets DRIFT, GOAL and EXPECTED OUTPUT, empty
fields, and a result that says "0 departures" beside "raised nothing and confirmed nothing". This
decides the words, the intent, the answer, when an analysis may run, and what Compass may hand
back.

The owner ruled four things first. The goal is drafted from the reader's first prompt. The expected
outcome is a checklist the reader writes, and nothing is inferred for it. Copy, not Send. Claude
Code only: other harnesses show the panel with a stated limit. The drift level is its own decision,
[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn).

The ruling is the full shape below. The two alternatives were the words and the checklist with no
correction, and today's shape unchanged. What it costs: amendments to DEC-15b's eligibility,
DEC-16, DEC-17 rules 6 and 7, DEC-20 (item 2, its control label and its primary-control paragraph),
DEC-21 item 1, SECURITY.md's reader-requested section (labels "Analyze drift" / "Allow and
analyze") and DEC-22; new stored items (a revision's window start, its outcome lines with each
line's source, a reading's `evidence_through`, a digest of each copied correction) and one new
token, a reader's "not accurate" mark; and reader edits inside a copied correction are exempt from
the later-direction floor (item 9).

1. Words. The panel is "Intent and drift": an "Intent" section (Goal, Expected outcome) and a
   "Drift" section. The action is "Analyze drift", replacing DEC-20's "Check for drift". Answers
   name departures, never "no drift": "Departs from your intent", "Can't tell", "Nothing found
   against what it read". The attempt count stays beside the control.
2. The goal draft. On a session with no saved goal, the goal field shows the reader's first prompt
   as Compass publishes it (one line, a clipped excerpt marked as such), marked "from your
   prompt", unsaved. "Looks right" saves it; an edit saves it as typed; pressing Analyze drift
   adopts it in the same press (DEC-22). Nothing is inferred for the expected outcome. Amended
   2026-10-02 (owner): there is no "Looks right"; Save intent is enabled over the untouched draft
   and adopts it, so a drafted goal has one way to be saved, and Undo changes stays inert until
   there is an edit.
3. The checklist. The expected outcome starts with one optional empty line. Add a line and per-line
   Remove appear after use; the checklist still holds up to six lines the reader types, each at most 800
   characters and one line, each read and shown as its own constraint under DEC-17's rules. Each
   line records its source: typed, or added from entry #n. The bounds, fixed by DRC-4685, the layer
   that first stores and sends outcome lines:
   - The store holds 6 lines of at most 800 characters on each revision. A seventh line, or a line
     over 800 characters, is refused rather than clipped. The store's read limit is 16 MiB, and a
     write trims the least recently written entries until the file fits, so the next read reads
     what the write kept (owner, 2026-09-24). The entry being written is never the one trimmed:
     when it cannot fit even alone, nothing is written and the save answers `unwritable`.
   - The history copy is one flat field per line, at most 256 characters each, with a closed
     source token beside it and no entry id.
   - The goal and lines take the larger of 12,800 bytes and a quarter of the prompt budget.
     At the default 524,288 bytes, that is 131,072 bytes. A 1,000-character goal and six
     800-character emoji lines measure 26,081 bytes in the non-final header (25,900 final),
     including the claims question. At the 16,384-byte floor, every line that cannot fit
     goes unasked together with `lines-no-room`, never some of them; a long reading holds the
     same share per packet. The page says
     "Not asked: your goal and lines did not fit in this reading's prompt."
   - The reply cap is 8,192 bytes. Model-written details stay at 240 characters, with a closing
     ellipsis when cut, and a reply cut at the byte cap keeps each answer that arrived whole.
   - The annotation request body cap is 40,960 bytes. A goal of 1,000 characters and six lines
     of 800 control characters, escaped by the browser to six bytes each, measure 35,031
     bytes with a 64-character session id, six null origins, a 16-digit expected revision
     and `read_from_now`. This replaces the 16,384-byte cap sized for 240-character lines.
4. A later direction before an analysis. When the record holds an unsettled later direction of the
   reader's, the Drift section asks before the press, naming how many are unsettled. For one it
   says "You gave a later direction at #<n>: "<first line>"."; for several, "You gave <N> later
   directions since saving your intent, the earliest at #<n>: "<first line>"." Then it offers "Keep
   my intent and analyze" or "Add it to my intent". Keep settles all of them (DEC-16's "The
   baseline still applies") and analyzes in one press, and counts as "Allow" where the disclosure
   beside it has not been allowed yet. Add opens a new outcome line holding the direction's raw text
   for review. A direction over 800 characters or on several lines is edited by the reader to one
   line before saving, and never saved as a summary. When six lines exist, the reader replaces or
   merges an existing line, and a seventh line is refused with a sentence saying why. The goal is
   kept.
5. Background analysis. Analyze drift starts a job the server owns: a job id; phases that match
   real work ("Preparing what is sent", "Waiting for <provider>", "Checking the reply"), published
   over the existing push so a reload keeps them; and Cancel. The call runs in its own process
   group (a Job Object on Windows), so Cancel never signals the daemon's group. Cancel kills that
   group, releases the one-in-flight slot only after the child is reaped and its temporary files
   are removed, records a "cancelled" withheld reason as a spent attempt, and discards a reply that
   arrives after it. Amended 2026-09-24 (owner, DRC-4693): a cancel that lands before anything is
   reserved spends nothing. The hint under the button says what is read ("Reads the session up to
   <cutoff> against your intent. Runs in the background.") and carries the DEC-21 disclosure. The
   button reads "Allow and analyze" until allowed. Amended 2026-10-01 (owner, Q1, DRC-4758): the
   button reads "Analyze drift" in every state, and the first press that would send anything opens
   a consent step that shows the full disclosure, as the server's parts, before "Allow and
   analyze", with "Not now" beside it
   ([the consent step](#amended-2026-10-01-the-first-press-is-a-consent-step)).
6. The result. Per line: "Departs at #<n>" with its cited evidence, only for a valid departure. A
   consistent line names its source by the cited entry's type: "Consistent with #<n>, as the tool
   reported; not inspected" for a tool outcome, "Consistent with what the session said at #<n>; not
   a check" for the agent's own account, on the Goal only: on an outcome line the agent's own
   account yields `not verifiable` (DEC-17 rule 7). Changed by
   [DEC-17's amendment of 2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence),
   which says what a `consistent` resting on the agent's messages reads now. Never "Done" and
   never a check mark. Otherwise
   "Can't tell: nothing recorded shows this yet". Amended 2026-10-04: a blank row that cites
   entries instead says "Can't tell: what was read does not settle this"
   ([the coverage amendment](#amended-2026-10-04-owner-disclose-measured-reading-coverage)).
   A headline and short account render only under a departure,
   built from departure detail with its citations. "Where the work went" groups written paths by
   folder without a model. The session's activity flags each entry a departure cites ("Cited") and
   a later direction ("A later direction you gave"). A reading stores `evidence_through` for the
   newest fact it read. If the scan saw a later message it had to omit, `snapshot_through` records
   its time. The omission still counts against coverage. A changed intent or work after that
   snapshot makes the reading stale. "Your intent changed
   after this analysis" or "New work since this analysis", each with "Analyze again".
   Amended 2026-10-01 (DRC-4758 fix round, the stored-reading word budget): in the Drift card's
   checklist the line in view names its source without the qualifier, "Consistent with #<n>" for a
   tool outcome and "Consistent with what the session said at #<n>" for the agent's own account.
   The whole sentence above, qualifier included, is the first line of that line's Evidence, and the
   tool qualifier stays in view once for the page in the activity record's footer ("Results are as
   the tool reported; not inspected."). Never "Done" and never a check mark still holds.
7. Steer back. The server composes a correction without a model, from these fields only: the goal,
   each outcome line with its state, and the cited entry numbers and times. No model prose, no tool
   output, and no recorded command as an instruction. It is editable before copying, at most 2,000
   characters, and offered from an analysis and, with no analysis, from the recorded facts (a
   failed check). A later direction alone ceased to offer one under the
   [owner amendment](#amended-2026-10-04-owner-correction-triggers-and-wording). Copy only, and the panel uses Copy-only wording where the
   design had a Send hint. Sending it into the session is refused by
   [DEC-25](#dec-25-a-correction-stays-yours-to-copy), ruled 2026-10-30. Since
   [2026-10-04](#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint) it also
   quotes one agent message's published title, for a claim the record contradicts or does not show.
   Amended 2026-10-14 (owner): each entry the page numbers reads "(entry #n in Compass's activity
   list)" ([the wording](#amended-2026-10-14-owner-the-correction-names-the-entry)), and a write
   outside a named folder is not a trigger
   ([the ruling](#amended-2026-10-14-owner-a-write-outside-a-named-folder-does-not-settle-a-line)).
   Amended 2026-10-20 (owner): each departure also carries the stored reading's explanation, and
   the cap changes to fit ([the amendment](#amended-2026-10-20-owner-the-correction-carries-the-explanation)).
8. Update intent instead. It opens Intent for editing and offers the later direction as a new
   outcome line under item 4's rules. It never replaces the goal.
9. A copied correction coming back. The server records a digest of the exact text the reader
   copied, edited or not, per session: bounded per session, one use per digest, matched only after
   the copy. Each user message's digest is computed from its raw text before any clipping. A later
   message that matches exactly is Compass-assisted: not adopted as the goal, not person-authored
   evidence, and not an unsettled later direction. No match, no special treatment. SECURITY.md
   names the route and its local-process residual. Built by DRC-4678 to the owner's rulings of
   2026-09-28: both sides normalise CRLF and CR to LF and a tab to four spaces and are trimmed at
   both ends, which is what a live paste into Claude Code 2.1.283 measured; eight digests per
   session, the oldest dropped; and the activity list labels a recognised message "You · Copied
   from Compass". An edited paste, a backspace that wipes it included, is the reader's own words.
   The review round added three things. "After the copy" is a position in the transcript, not a
   clock: a message counts only if it was written past where the transcript ended when the text
   was copied. A recognised message is stored by its fact id and stays recognised after the tail
   moves on, up to 32 per session, apart from the eight waiting digests. Adoption and every
   surface that shows a prompt as the reader's words (the stated goal, the assignment, an exact
   direction) compare fact ids, so a prompt typed in the same second as a paste stays the
   reader's while the tail holds it. Amended 2026-10-21: the harness's paste tags are taken off before
   the digest is computed, and a paste edited only in whitespace is also recognised
   ([the amendment](#amended-2026-10-21-a-pasted-correction-is-compasss-words-and-a-kept-direction-is-no-evidence)).
10. Not accurate. A token the reader can set on a reading, stored with the annotation entry and
    removed with it. `--forget` does not reach it. It is never sent, never counted and never entered
    into abstention marks, and SECURITY.md notes it. The
    [2026-10-04 amendment](#amended-2026-10-04-owner-correction-triggers-and-wording) also removes
    that reading from the derived level and correction until the mark is cleared.
11. Numbering. The activity list numbers entries in the evidence window, and a citation says
    "#<n>". It says "turn" only where the harness supplies a stable turn identity. Stored readings
    cite fact ids, so a number is recomputed, never stored. Amended 2026-10-20 (owner): a
    departure's explanation travels as text, never as a placeholder, and the page renumbers nothing
    inside it ([the amendment](#amended-2026-10-20-owner-the-correction-carries-the-explanation)).
12. The unasked lane receives none of this: no outcome lines, no work evidence, no drafted or
    confirmed goal, no correction, no digest and no Not accurate token. None of them makes a
    session eligible for the lane, or triggers, orders or gates it. A failed check or command on
    Claude Code is the one exception ([the amendment](#amended-2026-10-27-owner-the-unasked-lane-reads-failed-results)).
13. When an analysis may read, and against what. A session waiting at its prompt after a turn stop
    may be read through its last turn, saying so, and never as a reading of how it ended; a goal
    saved after the stop does not withhold it. The evidence window starts at the words' own time:
    the source time for adopted words (DEC-22); for typed words, the time of the latest
    person-authored message at or before the save, else the save time. It is stored on the revision
    beside the save time, as a new revision field admitted under DEC-15b, and a build that does not
    know it falls back to the save time. The page shows both times and labels work before the save
    with a "Last turn" word beside the head time, carrying "from the last turn" as its accessible name and tooltip. The unasked lane still withholds at a turn stop.
14. The answer reducer. Any valid departure gives "Departs from your intent", and other lines keep
    their own state. Otherwise any saved constraint without a valid `departure` or `consistent`,
    including a malformed or missing result and a line the reading could not ask, gives "Can't
    tell". Otherwise the answer is "Nothing found against what it read. This is not a check that the
    work was done." A failed check in the window outranks both "Nothing found" and "Can't tell". A
    departure count renders only beside a departure. "No reading was produced" and the refusals are
    process states, never answers. All of it is session-page only: never on a row, a total or a
    notification. Elsewhere than Claude Code the panel states the harness limit ("Compass can't
    read work from this harness"). "Stop session" is not offered (DEC-16, SECURITY.md).

### Amended 2026-10-05: verified request age belongs to a line

Delegated owner acceptance, 2026-10-05 (DRC-4783), narrows item 3 without changing item 13's
goal window. A typed checklist may describe work the reader wants to evaluate retrospectively.
Saving it does not prove when the agent received that requirement. Typed and legacy lines therefore
keep unknown request age; a line's save time is never substituted for its request time.

Add can bind a line to its actual parent-person request. The server verifies the source fact's
identity, parent session and time, and stores that time with fingerprints of the parent, source
identity and full request record, and reviewed line. These are local binding data, not additional copies of the request's
words. Unchanged and reordered lines keep the binding once; a newly typed duplicate or an edit
does not inherit it. A request at the save time, a future or copied request, duplicate source
identity or ambiguous same-time parent messages supplies no binding.

An edit made while first adding the entry also keeps unknown age. Only exact equality with the
complete authoritative request words, redacted and normalised as a saved line, can bind those
words to that earlier time. A shortened request, changed requirement or incomplete extraction
still saves the reviewed line and its source handle; none inherits the source's request age.

Loading a malformed, cross-session or after-save binding removes only that binding. The person's
words stay. Before a binding can affect a reading, it is checked again against the actual current
parent fact and the line's words. A missing or changed source leaves age unknown. A downgraded
build may discard this optional binding, which also leaves age unknown. No time is guessed for
older lines.

Source proof comes from the bounded newest and opening transcript reads, not from historical summaries.
The [long-session lookup](#long-session-direction-and-prompt-reads) owns their current bounds.
Each operation reuses one source lookup; the bounded cache checks device, inode, size and
modification time before reuse. A record beyond the byte or fact bound supplies no proof. The
transient raw-record and complete-word digests and source version never reach the page, model
prompt or history.

For a verified line, a citation can judge work against that request only if its action or call was
recorded strictly after the request. A call made earlier does not become later work when its
result arrives afterward. Same-time work is not ordered by the clock. The existing goal-window
check still uses result arrival for checks, and the global failure and visibility signals are not
weakened. Removing an earlier citation can only withdraw a verdict; it never creates reassurance
or a neutral unfinished-work result.

The focused page context carries only revalidated request times and source handles, tied to the
current intent revision. Binding fingerprints stay in the annotation store. The producer,
analysis level, page and correction apply the same action-time boundary. A historical reading
whose revision differs from the current intent carries no request-age exemption. Existing replay intents
have typed or legacy lines and retain unknown request age. No new class of words reaches the
model, so this changes neither the permission disclosure nor its content version.

### What the last-turn build decided, 2026-09-24

DRC-4679 built item 13. These are the calls the ruling left open, each made by the orchestrator
within the milestone's scope and recorded on the issue.

- Only Claude Code is read at a turn stop (superseded 2026-11-02: Codex joined it, see
  [the amendment](#amended-2026-11-02-owner-codexs-recorded-turn-finish-is-a-turn-stop)). `eligibility` takes an `admit_turn_stop` switch that is
  off by default, and only the reading route turns it on, for a harness in
  `reading_wording.TURN_STOP_HARNESSES`. The unasked lane fires on every working-to-idle change, which is
  every turn stop, so it keeps the closed default. The test for that runs the lane with the real
  `reading.produce` and a model that counts its calls, because a lane test built on a fake producer
  cannot see the gate.
- A turn stop gets the same eight-second settle as a session end, with its own sentence, since the
  end's sentence says the session ended.
- Through the last turn means through the observed stop: the reading drops every entry timed after
  the stop (`reading_ledger.observed_stop`). A resumed turn whose state update lags leaves the row idle at the old stop while the
  record moves on, and without the cap a check from the new turn was cited in a reading that said it
  covered the last one.
- Words typed after a session end are still withheld. Only the turn stop is relaxed, and the
  withholding test still compares the save time, `baseline_at`. The window start moves only the
  evidence.
- Amended by the owner, approving the Analyze drift plan, 2026-10-04: unchanged typed goal words
  carry their existing window through a lines-only save or an added direction. New goal words
  recomputed the window until the owner's ruling of 2026-10-21 below. For those typed words it is
  the latest `user_message` of this session at or before the save, read on the server from the
  session's record, found in the all-sessions collection so a save from that view on an aged session
  still finds it. A permission approval is not a message, so it never moves the window. A record
  that cannot be read opens the window at the save and never refuses the save. Adopted words,
  including an adopted goal carried under a lines-only save, open at their source time. A clock
  moving backwards clamps the carried start to the save. "Saved" names the window beside the goal.
- A stored window start that is not a moment at or before its own save refuses the entry, as a bad
  provenance does, because reading around it could restore older words.
- A check keeps its call time. The window start alone fixes the case the live walk found: none of
  22 recorded Bash calls had a message from the reader between the call and its result. Using the
  result time would move layer 1's published timestamps, so it is filed separately.
- The page reads the window from the reading, and derives it the old way for a reading stored
  without one. It labels work "Last turn" beside its head time, with "from the last turn" as the accessible name and tooltip, only on a Claude Code session waiting at its
  prompt, and only the observed last turn inside the window: from the reader's latest message at or
  before the stop (or the window start, if later) up to the stop, never on the reader's own messages.
  The first build labelled from the window start to the save. That range is fixed at the save, so
  the next turn made it name an older one, and a save made mid-turn left the rest of that turn
  unlabelled.
- The hint says what an analysis reads: "Reads the session up to <cutoff> against your intent.",
  where the cutoff is now, its end, or its last turn, from the same end kind HOW IT LANDED shows. It
  shows only where a press could read: a provider, no refusal beside it, saved words, and words
  given before any observed end. The background job (DRC-4686) added "Runs in the background."
  after it; the Drift card dropped that second sentence on 2026-10-21, since the job box already says
  where the work runs.
- The later-direction floor stays at the save time. By construction no message of the reader's lies
  between the window start and the save, so moving it would change nothing on consistent data and
  would, on a fetch the server missed, turn a message into a later direction.

#### Amended 2026-10-02 (owner): Claude Code's transcript may show the turn stop

On a board no Claude Code hook reaches, no turn stop was ever observed, so Analyze drift opened
only while a write kept the row Working and closed 90 seconds after the last one. That covers a
dashboard on any port but the hooks' (4553 by default), every stop from before a restart, since
the coordinator holds stops in memory, and an `away_summary` that turned an idle row Working.
The owner's walk on 2026-10-02 saw Analyze go inert, live and inert again with no word why
(arbiter spec, `ui3`). Item 13 now admits a second kind of turn stop, for Claude Code alone (extended to Codex on 2026-11-02, see
[the amendment](#amended-2026-11-02-owner-codexs-recorded-turn-finish-is-a-turn-stop)):
the transcript's own top-level `stop_hook_summary` for this session, written when Claude Code
runs its Stop hooks, directly after the turn's last assistant reply, and with no `user` or
`assistant` record and no other activity newer than it by more than the activity grace. A
`user` record between that reply and the summary refuses it: a Stop hook that blocks the stop,
and a goal check that is not met, write their feedback as an `isMeta` user record there, then
the summary with `preventedContinuation` false, and the turn goes on. `preventedContinuation`
true is a hook ending the turn, and is a stop. The first build read that flag the other way
round and published a turn a hook kept going as finished (verifier S1, `ui3`, read from Claude
Code 2.1.287's own Stop-hook loop); the scorer's `_transcript_stop` shared the error and takes
the same correction, which is what its 2026-10-01 words "did not keep the turn going" meant. It is the record
the 2026-10-01 amendment measured about 115 ms ahead of the hook. It is read from the tail the
collector already reads and published as `turn_end_at`, and the row turns Idle as a hook Stop
would turn it. `finished_at` stays hook-only. A hook stop, when held, is the stop. Either kind
settles `reading_settle_sec` after its stamp, a reading through it drops every entry timed after
it, and its scope sentence says which kind it rested on. A last record that is a tool call, a
tool result, an interruption or a command is not a turn stop. Neither is a summary labelled for
any hooks but Stop: Claude Code 2.1.287's Stop path writes no `hookLabel`, and its own reader
knows a summary labelled `PreToolUse`, written mid-turn after a tool call and before the tool
runs, so only an absent label or `Stop` is admitted (verifier S2, `ui3`, read from the installed
bundle). No capture under `docs/captures/` records the label, and the test fixtures carry one only
where a test sets it. The press withholds a non-stop with Claude Code's own sentence. The unasked
lane still withholds at every turn stop, and no other harness changed then. One thing does change for
it, on a board no hook reaches: a quick turn's row now changes state twice, Working to Idle at its
stop and back at the next prompt, where before it read Working throughout, and the lane, which
considers a typed-goal row whenever its state changes, may read it mid-flight at each return to
Working (verifier S3). That is what a hooked board already does, and the lane's own bounds hold
it: off by default, at most three readings per session, twelve a day, and 900 seconds apart
(`unasked_session_cap`, `unasked_daily_cap`, `unasked_session_floor_sec`). The final assistant message's `stop_reason` is not read: no capture records
it. This does not change the scorer's rule of 2026-10-01, which vouches for a recorded case
only at a matched stamp, and it infers nothing from the last assistant message.

#### Amended 2026-10-20 (owner): an idle session with no recorded finish is read up to its last entry

A fresh-eyes usability review found that a Claude Code session whose last turn had no recorded
finish (an interrupted turn, or one that went quiet mid-turn) could never be analyzed once it was
idle, and the only reason the page gave, "Analyze opens while this session runs.", would never come
true for a session nobody resumes. The owner ruled on 2026-10-20 that Analyze drift is allowed on
such a session: it is read up to its last recorded entry, the way a running session is.

- `reading_ledger.eligibility` admits an idle row with no observed stop and no observed end
  (`reading_ledger.IDLE_PRESS_KINDS`: `idle-unknown`, and `unobservable` for a scan-only row) on the same
  reader's press that admits a turn stop, for a harness in `TURN_STOP_HARNESSES` only. The scope is
  `mid-flight`, never `last-turn` or `final`: nothing in the record says the turn ended, so no
  verdict on how it ended may rest on it, and a goal saved later does not withhold it. No entry is
  cut, because there is no stop to cut at.
- The stored sentence is `reading_wording.SCOPE_TEXT_MID_FLIGHT_IDLE`, admitted on read-back beside the
  running one, and the page draws it in the result as "Read up to the last recorded entry at HH:MM;
  the last turn was not recorded as finished.", the time being the reading's `evidence_through` in
  the reader's own zone. The answer still leads with "So far:".
- The unasked lane is unchanged: it never sets `admit_turn_stop`, so it withholds an idle row as it
  did. A running session, a turn stop, a session end and every other harness keep their rules.
- The Claude Code press line and Why sentence for an idle row are gone, since the board no longer
  refuses one. Every line the board can still publish states the condition that holds, a press on a
  refused Analyze opens its disclosure, and the disclosure is named "Why Analyze is off".

On 2026-11-23, the disclosure became "Why the progress check is off". The short line and full
explanation use the control's name where they refer to it. With a saved reading, that name is
"Check progress again", even when the saved reading has no recorded time.
An interrupted long check publishes its outcome token alongside its message. The page uses
the token to mark an earlier reading even when the interruption has no diagnostic.

#### Amended 2026-11-02 (owner): Codex's recorded turn finish is a turn stop

A headless Codex run whose validated rollout stop stands reads "run finished" on Sessions and the
session page. The owner ruled on 2026-11-15 that this must not set `ended_at`: `codex exec resume`
can continue the same session. The reading reuses `turn_end_at`, so later turn work, an abort or a
running child withdraws it. It changes no eligibility or final-reading rule below. Entrypoint
classification and its measurement live with [the Headless facet](design-sessions-search.md#how-filters-combine-and-count).

An idle or stopped Codex session could not be read for drift: Analyze drift was refused with "Codex
sessions can be analyzed only while a turn is running." The issue asked first whether Codex appends to
its rollout after its stop hook, as Claude Code's `away_summary` did (the 2026-10-02 amendment and
DRC-4770), and then admitted Codex at an observed turn stop on a press. The owner ruled on 2026-11-02,
choosing option A:

- **Compass reads Codex's recorded turn finish as a turn stop**, under the rules of Claude Code's
  transcript stop. The collector publishes the rollout's newest `task_complete` as `turn_end_at`, and
  `reading_ledger.observed_stop` reads it on every harness in `reading_wording.TURN_STOP_HARNESSES`, which is now
  `("claude", "codex")`. One list rather than a second one for transcript stops: the two answer the
  same question, and a separate list would have let a harness be pressed at a stop that `observed_stop`
  would not read, or the reverse. A `turn_aborted` is not a stop. It is a turn record, so it retires
  one. Rollout record order decides which turn activity follows a stop, even at identical
  timestamps; the two non-turn shapes below remain exempt. It stands only while no turn record
  follows it, no subagent is running, and no other
  work is newer than it by more than the activity grace (`transcript_turn_end` in the Codex collector).
  A hook stop, when held, still wins. A stopped Codex session is therefore read through its last turn
  whether or not a Codex hook reaches the board.
- **The measurement behind the guard.** 1,087 Codex rollouts (codex-cli 0.77 to 0.165) hold 2,816
  `task_complete` stops. After 526 of them (18.7%) Codex wrote at least one record before the next turn
  opened. Two shapes are not a turn's work: an `event_msg` `thread_settings_applied` (491 times, 5 left
  as the newest record at the end of a file), and an `item_completed` whose `turn_id` an earlier
  `task_complete` or `turn_aborted` had already closed, a command the stopped turn left running
  (44 times, 36 left as the newest record at the end of a file). Everything else written after a stop
  was a later turn's output, 7 of them in 3 rollouts a new turn's work with no `task_started` record
  yet. Stop timing is in the 0.166.0 capture below. The analyzer (`codex_transcripts.analyze_codex_transcript`) reads the newest turn record and skips
  exactly those two shapes; the collector publishes it as `work_activity`, so the guard no longer reads
  the file's mtime. A record type nobody has measured retires a stop, the safe direction DRC-4101 set.
  The Stop hook fires 5 to 6 ms before Codex writes `task_complete`, and the turn's last
  `item_completed` lands 0.36 to 0.41 s before the hook (codex-cli 0.166.0, one session per arm,
  [the capture](captures/README.md); one observation each, and the recorder stamps after its own
  interpreter starts, so the gap may be negative in truth). A hook stop is stamped when the board
  receives the event, no earlier than the real Stop, so the cut it makes loses nothing of the turn;
  `task_complete` is not an entry the reading collects. A message queued during a turn gives Stop,
  a new `task_started` 17 ms later and `UserPromptSubmit` 394 ms after Stop; the first retires a
  transcript stop at once, the second a hook stop.
- **The press admits Codex at a stop**, and `IDLE_PRESS_KINDS` (amended 2026-10-20) extends to it: an idle
  Codex row with no observed stop and no observed end is read up to its last recorded entry at the
  mid-flight scope. Its sentence, "its last turn was not recorded as finished", says what Compass saw, and
  for a Codex row that is what the rollout shows in almost every case: a rollout that did record a
  finish publishes a stop and is read at it, so what is left is an abort, a finish that later work
  retired, and a session with no turn finished. It overstates in two rare cases, both in the safe
  direction (read up to the last entry, never called final): the analyzer reads only the newest
  400,000 bytes, so a record that large written after the finish pushes `task_complete` out of the
  tail, and a running subagent's rollout activity retires a finish the parent did record. Claude
  Code's transcript stop has the same two limits. The stored last-turn
  sentence for a Codex stop names the rollout (`SCOPE_TEXT_LAST_TURN_TRANSCRIPT_CODEX`), not Claude Code's
  transcript, and is admitted on read-back beside the other. The Codex press sentence and its page line are
  gone, since the board no longer refuses an idle Codex session.
- **The unasked lane stays closed for Codex.** It never sets `admit_turn_stop`; a test runs the real
  `reading.produce` with a model that counts its calls on a Codex row at a hook stop and at a recorded one.
- **The scorer keeps its own list.** `scripts/score_abstention.py` freezes `("claude",)` as
  `SCORED_TURN_STOP_HARNESSES`: its Codex cases were marked with a Codex turn stop withheld, and
  re-scoping the check is the owner's decision.
- **The page's departures from the retired page** are recorded in
  [the frontend migration](design-frontend-migration.md#held-to-recorded-answers).

This supersedes item 13's and the last-turn build's "only Claude Code is read at a turn stop", the
2026-10-02 amendment's "for Claude Code alone" and "no other harness changes", owner Q8 "Claude Code
first" (2026-10-01), and the 2026-10-20 amendment's limit to Claude Code. Its other rulings stand.

#### Amended 2026-10-21 (owner): editing the goal keeps the reading's start

The bullet above that says new goal words "recompute the window" is replaced. The owner's walk found
that rewriting a goal to widen it moved `reads from 10:57` to `reads from 11:05`, so the next reading
read only the entries after the edit and a line the earlier work had satisfied went from Consistent
to Can't tell. Editing the goal says the work already done still counts.

- A revision keeps the window of the revision before it. Saving new goal words, saving a line, and
  adopting a prompt or a later direction as the goal with Use this as my goal all leave the start
  where it was, so the next reading reads from the original start. Only the first save of a session,
  and the first save after a discard, open a window of their own, by the rules above.
  The first save that carries a goal opens the window, so a line saved before any goal does not
  count as the start: adopting a prompt over a revision holding lines alone opens at the prompt's
  own time, and typed goal words open at their own window.
- Reading from the edit onwards is the reader's explicit choice, offered beside Save (labelled Read from my latest message since 2026-10-21; see the amendment at the end of the Intent card's section)
  intent. `POST /api/annotate` takes `read_from_now: true` on a typed save or an adoption, and the
  save then opens the window as a first save would: the reader's latest message at or before the save
  for typed words, the source's own time for an adopted prompt. It is the reader's latest message and
  not the save instant because the turn that message started is still the work being read. The page
  says so beside the save in the same moment, with that time. Unchanged words saved this way still
  mint a revision, since the window is the thing the reader asked to move.
- A window start is still never later than its own save, and one that is stored without a window
  opens at its save, as above.
- A reading or a raise that predates a change of the goal says so in times the reader has seen (when
  it was made, and when the intent changed) and never by revision number. Revision numbers stay
  inside the store and the wire.

### What the background build decided, 2026-09-24

DRC-4686 built the background half of item 5; Cancel is DRC-4693. The owner's calls are on the
issue, and the rest were made within them.

- The press answers `202` with the job before the model is called. Every refusal the press had
  before stays synchronous and first. A second press answers `409` with the running job and starts
  nothing; `409` rather than `200`, because a forged press is read by its status.
- The job registry sits beside the one-in-flight slot in `reading_slot`, under its lock, rather than
  replacing it. The unasked lane takes the same slot, and with the slot replaced it would either lose
  its guard or appear as a job the reader never started. A press that meets the lane's slot answers
  `409` with no job.
- The job is published board-wide as `reading_jobs`, keyed as the page keys a session, and not as a
  field on every row. A row field would be declared in three places and would enter history.
- Each phase begins at a real point: preparing at the press, waiting at the CLI's spawn (after the
  spend is committed), checking when a reply arrived. A withheld gate ends a job while it prepares
  and a failed call ends it while it waits; nothing publishes a phase that did not happen. The
  design's timed steps and its "Analyzing 38 turns" heading are overruled: the heading reads
  "Analyzing drift", because a Claude Code session has no stable turn identity (item 11).
- The store is written first, then the job is removed and the slot freed as one step, then one
  revision is published. Any other order lets a page show a finished box with no result, or a result
  under a running box.
- The permission and budget are read again at the model seam inside the job. A refusal there ends
  the job with nothing written, and the board's published permission already says why.
- A job lost to a restart is recorded, not dropped. A marker written before the reservation becomes
  a spent `interrupted` attempt at the next start, so the count stays equal to what the budget
  charged. Letting it vanish was the alternative, and it leaves a charged attempt nowhere in the
  count. Written before rather than after, because a marker that fails after the spend leaves the
  spend uncounted. The cost was that a dashboard dying between the marker and the reservation
  counted one attempt the budget never charged. The job ledger replaced that trade-off on
  2026-09-27 (see "What the accounting build decided" below).
- One job is one attempt. The outcome is stored under the job's id and a second write for that id
  counts nothing, and a marker is claimed by an atomic rename before it is recovered. The review
  measured a double count in up to 36 of 40 runs when the dashboard died between the write and the
  marker's removal; reordering alone would have traded it for a lost count.
- A marker's pid means a running dashboard only when a state file on this state directory names it,
  and this process's own pid means an earlier run: a container's dashboard is PID 1 on every start,
  and a bare liveness check never recovered its markers.
- A graceful stop records `interrupted` too. The shutdown kills the call before the next start can
  find its marker, so without this the job wrote "did not complete" for what was a stop.
- Every model call, the goal lane's and the unasked lane's included, uses the supervised runner. A
  timeout that kills only the direct child leaks the grandchild, which those lanes had too.
- Shutdown kills every supervised group, because a child in its own group no longer receives the
  terminal's signals. Leaving that to Cancel would have left one layer of the stack with a child
  that outlives the daemon. SIGHUP and SIGQUIT unwind through the same cleanup as SIGTERM, since a
  closed terminal otherwise left the CLI running untimed, and the shutdown closes the runner under
  its spawn lock, since a CLI spawned during the teardown was measured outliving it. A SIGHUP or
  SIGQUIT the server inherited as ignored stays ignored, or `nohup` would stop protecting it;
  SIGTERM always gets the handler, so `kill <pid>` stops the server as it did before. A reading not yet
  sent when the runner closes is refused before the reservation, so a stop never charges for it.
- On POSIX the group is signalled only while its leader is unreaped: the exit is watched without
  reaping (`waitid` with `WNOWAIT` where `os` has it, which is Linux and macOS from Python 3.13, and a kqueue exit filter on macOS 3.12), the group
  is swept, and only then is the leader reaped, with the end of signalling marked in the same step
  under the group's lock. A group id signalled after the reap could name a stranger's group. kqueue
  (the macOS 3.12 branch) reports a registration error as an event, so only ESRCH there counts as an exit; any other error
  leaves the exit unwatchable, and the call then polls rather than reading it as an exit and killing
  a running CLI. A helper that leaves the group is not reached, and the docs say so.
- A spent outcome the store refuses keeps its marker, marked as refused, and the next start records
  that the analysis ran and its outcome could not be stored, not that Compass stopped. A refused
  "interrupted" or "unstopped" keeps its own reason, so "may still be running" is never turned
  into "ran".
- A finished step is a filled mark and never a check mark. Item 6's rule is about results, but a
  check shape beside a reading is close enough to its reason that the design's check circle was
  not copied.

#### Amended 2026-10-20: a failed analysis names its cause

The usability review's first press failed because the Claude Code CLI was signed out, and the page
said only "The reading did not complete. Nothing was produced, and a fresh press is the only retry."
A failed Claude Code call now records the closed label `model_runners._claude_failure_reason` already
reads from at most 8 KiB of the CLI's output after a nonzero exit, or its `timeout` category, and
stores one sentence per label (`reading_wording.CLAUDE_FAILURES`), such as "Analyze failed: Claude Code said
it is not logged in. Nothing was saved. Fix that, then press Analyze drift again." A call with no
label, or an unknown one, stores "Analyze failed: Claude Code returned an error. Nothing was saved;
press Analyze drift to try again." Codex discards its stderr and has its own unlabelled sentence, and
a job that failed inside Compass keeps `model-failed`, reworded the same way. That includes a
Claude Code job that failed before the CLI started, such as no private working directory, which
records no diagnostic (`reading_wording.claude_failure` reads its absence as `model-failed`). No word of the CLI's
output is stored or shown: quoting a first line of stderr, as the review suggested, would carry text
SECURITY.md keeps off every surface, and a closed label says the same thing for every cause the list
knows. The sentence stored before this change maps to `model-failed` on read-back
(`reading_wording.LEGACY_WITHHELD`). Each failure still counts as the spent attempt it was.

#### Amended 2026-10-01: a press the board says cannot read starts no job

DRC-4758 (slice A2). A walk on a board no hook reached found the press offered, a `202` job started,
and the reason it then withheld landing far below the button. The press-time withholds are now
decided once, before any job, by `reading_ledger.press_eligibility`, and the board publishes the same
answer on every row as `reading_eligibility: {ok, reason, until}`. None there means not computed
(annotations off), which is not the same reading as `ok: false`.

- The tokens it can publish are named in `reading_ledger.PRESS_WITHHELD`: `idle-unknown`, `unobservable`,
  `turn-stop`, `settling`, `stop-settling` and `revision-after-end`. Each is a fact the collection
  already holds about how the row ended. `until` is set for the two settling tokens, as the stop or
  end plus `reading_settle_sec`.
- Every other withheld token stays a job outcome. `record-unread` and `no-record-reader` need the
  observed record, which is a transcript read the collection must not make per row per poll, so
  `record_withheld` is left out. Consent, the budget, the CLI and the ledger are read where they
  were. `nothing-typed` and `discarded` are left out because a press over a draft adopts it first.
- An ineligible press answers `200` with `reason: "withheld"`, the token, its `WITHHELD` sentence
  and `until`. It registers no job, writes no outcome and counts no attempt. An Allow it carried is
  still recorded. This replaces the `202` such a press used to get, the first bullet above, for these
  tokens only.
- The page, the press check and the job read one function with the same `admit_turn_stop`, so they
  agree by construction. A test holds the job's pre-model withhold to the published one over a
  table of rows that reaches every token.
- Cost, measured on `bench_collect --simulate claude=40`: 0.05 ms for 40 rows against a 33 ms
  collect, under the 5% bar the plan set.

#### Amended 2026-10-01: a press says beside the button what it can do

DRC-4758 (slice B). The owner's walk pressed "Analyze drift" on a session the board could only
withhold: the box flashed, the panel went back to the bare button, and the reason sat in the READING
section below the fold.

- Where the row publishes `reading_eligibility.ok: false`, "Analyze drift" is inert
  (`aria-disabled`, never the stage's primary) and no Allow step is offered: the handler refuses on
  the same reason before it would ask, per
  [NUI-18](design-next-ui.md#nui-18-one-control-primitive-and-an-inert-control-stays-on-the-page).
  Directly under the button's row is one page-owned line keyed by the token
  (`NEXT_READING_PRESS_LINES`, one per `reading_ledger.PRESS_WITHHELD` token, each 12 words or fewer, walked
  by a test), and the server's own `WITHHELD` sentence, published beside the token as
  `reading_eligibility.sentence`, is under "Why it can't read". A Codex row between turns says
  "Codex sessions can be analyzed only while a turn is running." (owner Q8, 2026-10-01: Claude Code
  first; superseded 2026-11-02, when a Codex row stopped at its prompt or idle was admitted and the line
  was removed). A Codex row whose turn is running is published eligible and can be pressed.
- A settling row is inert until `until`, read at render and at the press. No timer is added; the
  next collection drops the token.
- A row with no published eligibility (annotations off, or an older payload) offers the press and
  the server decides. A `200` withheld reply is held as that press's answer until the row publishes
  its own, so the inert line stands beside the button at once.
- Every account of a press sits directly under the button's row, before the hint and the
  disclosure: the refusal, this tab's last answer (including "Could not confirm the reading"), and
  a stored withhold as "Last analysis, 3m ago: <sentence>", aged from `reading_withheld_at`. The
  READING section no longer repeats the withheld sentence. While a later direction waits for a
  decision, the question draws the same line by the same rule. A filter once limited it there to the
  long-session sentences, which hid an ordinary refusal, cancellation or failure behind the
  question; it was removed, and the line is drawn once, not announced again.

#### Amended 2026-10-02 (owner): a press shows it is working, and Analyze says when it opens or closes

The owner typed a goal and two outcome lines and pressed Save intent: "Nothing happened for a
couple seconds and then the page updated." Measured on the scratch board, the POST took about
900 ms and the first change to the page came at about 1.3 s, with Save intent a live button
throughout (arbiter spec, `ui3`).

- Save intent shows it is working. At the press it is `aria-disabled` and `aria-busy` (never
  `disabled`, which drops focus), with a spinner and "Saving…" drawn over its idle label, which
  stays as an invisible ghost so the control keeps its width. A second press, and a keystroke that
  would re-arm it, do nothing until it is answered. While it is pending the Drift line reads
  "Saving your intent…" rather than telling the reader to save it. The start is said to the polite
  region only when the request is still open after 400 ms, and the outcome only once the refresh
  has drawn it. A request with no answer is aborted at 15 s and the control comes back with
  "Compass did not answer, so this page cannot tell whether your intent was saved", never "Not
  saved", unless the refresh shows a newer revision holding exactly what was sent, which is the
  save. A 5 s backstop after the bound clears the busy state whatever the fetch did. The state is
  held by the control's focus key (`docs/design-reader-state.md`), and only the press that started
  an entry ends it, so a handler the backstop outlived cannot end a newer press's (verifier R2).
  Undo changes is inert while its save is in flight, on a redraw and on a keystroke alike, and a
  press on it does nothing, so the words being sent stay in the box (measured in Chrome, ui4).
  Escape in the goal or lines box is the same undo and does nothing then either (verifier V1).
- The Analyze family does the same. Analyze drift and Analyze again read "Starting…" with a
  spinner, solid and never hatched, until the Analyzing box is drawn. On Allow and analyze the
  question stays on screen with Allow reading "Starting…" and Not now inert, because the card is
  the consent; it closes on the answer. Keep reads "Keeping…" until its last request and refresh,
  and Cancel reads "Cancelling…" until the server accepts or answers that the job is not running.
  A lost request comes back with the control's existing sentence, so nothing stays busy forever.
- An inert Analyze says something true and actionable. No line says Analyze opens "once this
  session finishes a turn", which was false of a turn that had finished where Compass could not
  see it. Amended 2026-10-06: beside an idle row with no end, a Claude Code session reads "Last turn
  isn't recorded as finished. Run another turn to open Analyze." This names the working-turn
  path that `press_eligibility` admits, without promising a recorded finish. Codex keeps its own
  line, another harness reads "Analyze opens
  while this session runs." (or "…or once it ends." where its events reach the board), and a
  scan-only one reads "This harness sends no events, so Analyze opens only while it runs." The
  Why under it is `reading_ledger.withheld_sentence`, per harness, which names the How to use section
  that makes a board live; `WITHHELD` stays the job-time and stored sentence. A settling row's
  Why says Analyze opens by itself.
- No silent flips. When Analyze opens or closes with no press of the reader's, one short line under
  the button row says so ("Analyze is open again: the session is running.", "Analyze is open: the
  session's last turn finished.", "Analyze is open: the session ended.", "Analyze closed: the
  session went quiet.", or "Analyze closed: your intent was saved after the session
  ended."), drawn without a role and written once to the polite region, at most once a minute per
  session. A flip inside that minute is held, not dropped, and the newest is said when the minute
  is up, unless the region's last word is already the state the card shows (verifier F4). The
  close says "went quiet" rather than "stopped running", because a turn left on an open tool call
  or an interruption did not stop (verifier F5). Opening is drawn at once. Closing waits until the inert state has held for two
  payloads and ten seconds, so a session that pauses between turns, whose stop settles for eight,
  never closes it. A consent question Analyze closes under is withdrawn, "Analyze closed before
  you answered, so nothing was sent.", and never raised again without a press. A settling row
  draws a waiting dot beside "Ready in a few seconds." and opens at `until` with no new data, so
  this supersedes "No timer is added" in the 2026-10-01 press amendment: one page-wide timer
  serves the one drawn card, never a row. Levels and a scope change are not announced.
- A mid-flight analysis never looks final. On a running session the hint reads "Reads the work so
  far; the session is still running.", the Analyzing box says "Reads only the work so far.", and a
  stored reading whose scope is mid-flight leads its answer with "So far:".

#### Amended 2026-10-01: the first press is a consent step

**Superseded by DEC-28:** the prior Allow step and destination/content re-authorization below are replaced by
[opt-out with a notice](design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts)
for reader-started calls. Explicit coverage still governs unasked checks.

Owner ruling Q1, 2026-10-01 (DRC-4758 slice B). The first press asked its question by relabelling the
button "Allow and analyze" and moving it below the whole ~180-word disclosure, so the owner's walk
read it as a press that did nothing.

- The press that needs an Allow replaces the button's slot with a bordered step: the question "Send
  this session to <receiver> for analysis?", the disclosure as `route.disclosure_parts`, a short
  list in the server's order and unreworded and never inside a disclosure, then "Allow and analyze"
  (the stage's one primary) and "Not now". The parts join to the whole disclosure (a server test
  holds `" ".join(parts) == disclosure`), so DEC-21 item 1 and the account-details condition in
  SECURITY.md still hold before the consenting press.
- "Not now" sends, allows and records nothing, and brings the idle button back.
- The question takes the press's focus key, as the analyzing box's title does, so focus lands on
  it and a second Enter or the rest of a double-click cannot give consent unread. Allow carries
  `reading-allow:<key>`; Not now carries `reading-not-now:<key>` and falls back to the press's key.
- The step comes back whenever an Allow is needed again, such as a new tool-output destination
  or, since the owner's binding of 2026-10-02, a new destination for the words, when it opens
  with the server's line saying so
  ([the binding](#amended-2026-10-02-owner-the-allow-is-bound-to-where-the-words-go)).

##### Amended 2026-10-19 (owner): the first press runs and shows a notice

[DEC-28](#dec-28-a-model-may-summarize-a-session-and-the-summary-is-kept) supersedes this amendment.
The first press of Analyze drift runs the reading without a consent step and shows, once per kind of
call on this machine, a non-blocking notice naming what is sent and to which provider, with Turn off
readings beside it. "Turn off readings" (renamed Pause model calls on 2026-10-19) stays the off switch, and a reader who paused model calls is
not opted back in. This is in force once the consent change ships.

#### Amended 2026-10-01: idle, the disclosure is one worded click away

Owner ruling Q1, 2026-10-01 (DRC-4758 slice B). This supersedes the panel build's "Idle, the button
comes first and the DEC-21 disclosure follows it with the hint" for the idle stage.

- Idle, the order is the button, with the attempt count on its row ("0 requests" to the eye, the
  whole "0 model requests recorded for this session." to a screen reader), any account of a press,
  the one hint line, then the DEC-21 disclosure under a closed summary: "What is sent to
  <receiver>" until that receiver is allowed, and always while the route is a fallback, then "What
  is sent". The button stays described by the disclosure's paragraph. Pause model calls sits inside
  the summary, still on the page. Amended 2026-10-02 (NU-9): the count is a line of its own directly
  under the button row, ahead of any account of a press, because on the row it pushed "Analyze
  again" onto a second one beside Steer back and Update intent instead, which are now one row of
  the same secondary style after the primary. It reads "N model requests" in every state (idle,
  confirming, analyzing and stored), keeps the whole sentence for a screen reader, and is not drawn
  under an inert Analyze, which no press can spend. "Not accurate?" is the quiet button primitive.
- Idle sends nothing, so nothing is sent before the receiver is named. A press owed an Allow opens
  [the consent step](#amended-2026-10-01-the-first-press-is-a-consent-step), which shows the whole
  disclosure before "Allow and analyze". A press under an Allow already given sends at once, and
  the receiver it reaches was named either by that step or, on a fallback route, by the summary in
  view beside the button. An Allow given on another harness's session lets a fallback press reach
  its second provider with no step of its own, which is why that summary keeps the receiver's
  name. DEC-21 item 4 holds that way (fix round, 2026-10-01).
- While analyzing, the box stands alone with the count after it; the disclosure is not drawn,
  because the job sends nothing more.
- The summary's open state survives a redraw through `nextCockpitDisclosureAttr`, keyed by session,
  under the existing reader-state row for tier-2 caveat bodies.

#### Amended 2026-10-02 (owner): the disclosure is a short list

The owner, 2026-10-02: the disclosure "is long and arduous to read. The text should be clear and to
the point, stop overusing prose." It was 128 words for a Codex session, 239 for a Claude Code
session read by Claude Code and 202 for one read by Codex. It is now a list of one-line items, the
route's own `disclosure_parts`, still joined to `disclosure` by a single space. The first list was
75, 148 and 121 words for those three routes, in 5, 7 and 6 items, and verifier V2 found the Claude
Code one still repeating itself: the destination twice, the redaction twice, and "Claude Code reads
this Claude Code session." under a summary that names Claude Code. It is now 61, 120 and 101 words
in 4, 6 and 5 items, each said once:

1. The route's note: whose harness reads this session, and why when it is a fallback. On the
   session's own harness it reads "This session's own harness reads it."
2. `Sent:` the goal and a bounded set of the session's entries, with the reader's messages up to
   1,000 characters each. On Pi it adds the expected outcome lines when a work result is among
   them; on a harness with no work evidence the lines are never sent, so it says nothing of them.
3. On a route whose record lists checks, tool output only after it is allowed: the command,
   result and last 180 characters of output as printed, the paths written, and the expected
   outcome lines, which go only beside a check; or that none of it is sent where the destination
   cannot be named.
4. `To:` where the words go as `reading_route.destination` names it, with credential shapes
   redacted, through the provider's own CLI and sign-in, spending the reader's capacity: the
   company off this machine, or the cloud or base-URL host configured in its place, or, where
   nothing can be named, that Compass cannot name it. It follows everything it covers, tool
   output included, so it alone says where all of it goes. Until verifier C1 (2026-10-02) this
   item named the company whatever the environment said, so under Bedrock, a base URL or a unix
   socket the reader allowed one receiver and the words went to another.
5. On a Claude Code route, what its CLI adds: the working directory, platform, shell, OS version,
   date and device identifier, and under a Claude account sign-in the email address and account
   ID, which is the 2026-09-27 condition.
6. The caveat, last: a reading is a model's account of the evidence, never a verification.

Changed on 2026-10-03 by
[the agent's own words amendment](#amended-2026-10-03-owner-the-agents-own-words-are-evidence) and
its review. On a Claude Code session item 2 reads "with your messages and the agent's messages up
to 1,000 characters each, and your expected outcome lines": the lines go with the agent's messages,
not only beside a check. Item 3 no longer names the outcome lines, and both its forms say the
agent's messages may quote tool output. The Claude Code routes are now 129 and 110 words, and the
Codex route is unchanged at 61.

What was cut repeats another item or explains a mechanism: "a subprocess", "uses its own
authentication", "one of the paths that sends session content off this machine" (now `off this
machine`), and how a long record shortens the oldest messages, which sends less rather than more.
The [whole-message amendment](#amended-2026-10-01-a-reading-sees-the-readers-whole-message) said
the disclosure states that last point; it no longer does. The consent step still shows every item
before "Allow and analyze", and a test holds each fact listed above, a word budget per route, and
that no item repeats another. In the popover the paragraph under the list says only what a reading
reads ("What it reads is the evidence on this page …"), because the list has just said what a
reading is.

Idle, "What is sent to <receiver>" (or "What is sent") opens the same list as a popover, the
system the header's "Why" uses ([NUI-19](design-next-ui.md#nui-19-a-caveat-has-three-tiers)), in
place of the accordion the [idle amendment](#amended-2026-10-01-idle-the-disclosure-is-one-worded-click-away)
drew. Analyze drift stays described by the list, and Pause model calls stays inside it.

### What the Cancel build decided, 2026-09-24

DRC-4693 built Cancel, the rest of item 5. The owner ruled the spend, the unconfirmed kill and the
new strings on the issue; the other calls were made within them.

- Where the cancel lands decides the spend, and the line is the reservation itself: the job takes a
  commit point under the lock a cancel takes, immediately before it reserves. A cancel accepted
  before that point is unspent, reserves nothing and spawns nothing, and the stored
  sentence is "The analysis was cancelled before anything was sent. Nothing was sent or spent." From
  the reservation on it is spent with no refund, whether the call was still to be spawned, running,
  or had already replied: whether the provider billed a killed call is unknowable, and a refund
  would make press-then-cancel a loop around the cap. That sentence is "The analysis was cancelled
  before it finished. Nothing is shown from it, the attempt still counts, and a fresh press is the
  only retry." It says "nothing is shown", not "nothing was produced", because a reply may have
  arrived and been discarded, and it never says "you cancelled", because a forged local cancel reads
  the same. Counting every cancel as spent was the simpler alternative, rejected because it records
  a charge the budget never made. The first build checked the flag and then reserved, so a cancel
  landing in between was charged (review F1); the commit point closes that gap.
- The flag and the handle are read under the flight lock, by the cancel and by the spawn's handover
  alike, so a cancel that lands between the spawn and the handover is seen by one of them. Without
  that, a cancel in that gap found no process to kill and the CLI ran to completion.
- The route never waits for the reap. It sets the flag and kills without blocking; the call's own
  wait looks up every 0.1 s, then kills and reaps with the 5 s bound. A kill that cannot be
  confirmed in that bound records `unstopped` ("may still be running") and frees the slot, as the
  timeout and shutdown paths do. That departs from "only after the child is reaped"; a slot held
  forever would answer every later press `in-flight` until a restart.
- The outcome is decided at a seal just before the write. A cancel before it wins over whatever came
  back; a cancel after it answers `not-running` and changes nothing, because the result is already
  being stored. A cancelled job never lights "Checking the reply".
- Precedence: `unstopped` first, then the stop's own word (`interrupted`, or `stopping` when nothing
  was sent) over a cancel made after the shutdown began, then the cancel over a failed or finished
  call. The stop's word stands only where the stop reached the call first. A shutdown that begins
  just after the model seam's own `closed()` check, followed by a cancel before the commit point,
  records `cancelled-unsent`. Nothing was reserved, so the count still equals the charge. (Amended
  2026-09-27: with no cancel that job now records an unspent `stopping` too, because the
  reservation finds the runner shut; see "What the accounting build decided" below. Before that it
  reserved and recorded a spent `interrupted`.)
- `cancelled` is a kept marker reason, so a store that refuses it never recovers as "The analysis
  ran", and the cancel writes that reason into the marker, so a dashboard that dies before the
  write records the cancel at its next start.
- Its own route, `POST /api/reading/cancel`, naming the job id, rather than a field on the reading
  route. A stale tab cannot cancel a newer press, and no job, another job's id and an unknown
  session answer one `409 not-running` body.
- A job leaves the board only after its outcome is stored, and a collection samples the job
  registry before it reads the store, so one collection shows the job or its outcome and never
  neither. The job's final publish clears the snapshot under the collect lock, so a collection that
  was already running, and read the store before the write, cannot stand as the fresh snapshot
  afterwards. The live walk measured that stale body for about the snapshot floor: no box, the
  previous sentence and the previous count.
- On the page, Cancel sits in the box's header row. The press button's focus key moves to the box's
  title (`tabindex="-1"`), not to Cancel, because a keyboard press followed by a second Enter on
  Cancel cancelled the analysis it had just started, a spent attempt. Cancel has its own key and a
  fallback to the press, so focus lands on the press when the box goes. While a
  cancel finishes it keeps its label and is disabled, driven by the published `cancelling` flag so a
  reload draws the same. A lost answer says "Could not confirm the cancel. The analysis may still be
  running; refresh to check." The design goes straight back to idle with no sentence; the stored
  sentence is the ruling's addition.
- "Turn off readings" (renamed Pause model calls on 2026-10-19) does not cancel a running job in this layer: a withdrawal after the spawn does
  not stop a call already sent, and that is a separate decision.

### What the accounting build decided, 2026-09-27

DRC-4712, DRC-4713 and DRC-4667 made the count equal the charge on the paths the two builds above
left open. The owner ruled the stop's line, the ledger, the oversized token and its sentence, and
the poll-fallback limit on DRC-4713.

- The stop's line is the reservation, the same as the Cancel's. The reservation's insert and
  commit run under the lock `supervise.kill_all` takes, after SQLite's write lock is held, so a
  shutdown lands wholly before the charge or wholly after it. Before it, nothing is written, the
  seam answers as the stop it was, and the stored sentence is `stopping` ("Nothing was sent or
  spent"). After it, the attempt is spent and records `interrupted`, even when nothing had been
  spawned yet, as a cancel after the reservation is. The seam's early `closed()` look stays as the
  cheap path. The first build charged a shutdown that landed between that look and the reservation
  and then refused to spawn: one attempt counted for a call never sent. A refund on a certain
  non-send was the alternative, rejected because it would be the first refund path and would treat
  the stop and the cancel differently.
- A job ledger replaces the recovery trade-off. The reservation commits the job's id in a
  `spend_jobs` table in the same transaction as the charge, so no crash point separates them. It is
  a table and not a column on `spends`, because an older build's `INSERT INTO spends VALUES (?)`
  fails against a second column, and after a rollback every press would be refused. Rows are kept
  for 30 days, far past the budget's day, so a restart long after a crash still finds its row. A
  marker says it came from a build that reserves under the job's id. Recovery counts that marker's
  attempt as spent only when the ledger holds a charge for the id. When the ledger holds none, the
  marker recovers unspent, as `stopping`, or as `cancelled-unsent` when the marker says cancelled.
  When the ledger cannot answer (no store, no SQLite, a store from before the ledger, a marker older
  than the rows kept, or a marker from a build without the ledger), the attempt counts as spent, as
  it always did, because dropping a charged attempt is the loss Q2 ruled out. Rewriting the marker
  after the charge was the alternative, and it only moves the window: a death between the commit
  and the rewrite leaves a charged attempt uncounted.
- An output file past 1 MiB stops the call. The wait looks at the output file's size every
  0.01 s while the CLI runs, and once more after the group or Job Object has no live writer
  (DRC-4729). Watched POSIX cleanup keeps the leader unreaped while it observes group states;
  Windows waits for the Job Object's active-process count to reach zero. An uncertain or timed-out
  observation refuses the reply. The documented poll fallback cannot prove this quiescence. Past `model_runners.OUTPUT_FILE_LIMIT_BYTES` it kills the CLI's group or Job Object the way a
  Cancel does. The slice was 0.1 s in the first build, and an unpaused writer put 286 to 600 MiB on
  disk before the first look; at 0.01 s it measured 41 to 89 MiB. A CLI that wrote past the bound
  and exited inside one slice first read as an ordinary reply, which the look after the exit
  closes. The goal lane falls back on an oversized call as on any failure and records nothing. The outcome is a spent `oversized` attempt ("The reading was stopped because its CLI
  wrote far more output than a reading can use. Nothing was produced, the attempt still counts, and
  a fresh press is the only retry."), and `oversized` is a kept marker reason, so a store that
  refuses it never recovers as "ran". The bound is deliberately far above the 8 KiB read cap, since
  a reply past the read cap is salvaged as cut rather than failed. `RLIMIT_FSIZE` was rejected
  because it applies to every file the CLI writes, its own logs included, and has no Windows
  equivalent.
- The poll fallback's limit is documented, not fixed. When neither `waitid` nor kqueue can
  watch an exit, the call polls, and the poll reaps the leader, so helpers left in its group after
  a normal exit are not swept. A timeout, a shutdown or a Cancel still kills the group first. It has
  been seen only under forced errors, and a test pins it so the documents change if it does. On
  that path a helper still writing after the leader's exit is not reached either, whether it was
  already writing under the bound or starts afterwards, since the poll that sees the exit is the
  reap. The size is looked at before each poll, so a writer caught
  while the leader runs is killed with its group. Seeing the exit without reaping would need a third
  watcher (libc `waitid` with `WNOWAIT` through ctypes on macOS 3.12, measured working), which is the
  fix this ruling declined. From Python 3.13 CPython ships that watcher itself, so on macOS 3.13 or
  newer the path cannot arise.
- The ledger answers "no charge" only for a job that started after its watermark. The watermark is
  the ledger's creation time, raised to 30 days back on every prune, so a row pruned under a clock
  that ran ahead and was then set back, or a store deleted and made again after the crash, reads as
  "cannot say" and the attempt counts. Without it, the first review measured a charged attempt
  recovering as unspent after a prune at a later wall clock. A row that exists answers "charged"
  whatever its age.
- Precedence among the spent words: `unstopped` > `cancelled` > `oversized` > `interrupted`. "May
  still be running" is the one sentence nothing hides. A cancel before the seal still becomes the
  cancel, as it does over a finished reply. A shutdown after a flood kill keeps `oversized`,
  because that kill came first and the file did pass the bound. All four are spent, so the order
  never moves the count. The owner accepted it on 2026-09-27.
- On Windows the prompt is fed from a thread, and the call waits with `process.wait`. CPython's
  Windows `communicate` writes stdin on the calling thread before any timed wait, so a CLI that
  never read a prompt larger than the pipe held the call past its own timeout.

### What the panel build decided, 2026-09-24

DRC-4680 built items 1 and 14 on the session page: the Intent and drift panel beside the session's
activity. The owner ruled the first three calls below on the issue; the orchestrator made the rest on
the analysis's recommendation.

- The harness limit replaces only the level and meter. "Compass can't read work from this harness"
  stands in the level's slot on every harness except Claude Code and Pi, and `Analyze drift` stays
  wherever the route names a reader, because DEC-21 item 4 still lets Codex read a Codex session.
  Never on Pi, whose work results are read, so the sentence would be false there. The observed
  record's old line "Compass reads those on Pi alone" is retired for the same reason: Claude Code's
  checks are read too.
- On Antigravity the limit stays true because only the person's typed directions are read, never
  its work (owner, 2026-09-27, DRC-4689). Those directions give a pressed reading something to read
  against. They do not give item 2's goal draft a first prompt there: nothing produces
  `first_prompt` for Antigravity, and prompt adoption is Claude Code and Codex only. On a harness
  with no observed-record reader, the press withholds with `no-record-reader` rather than saying
  the record is empty. The page's
  record column still prints "No entry in the observed record names this session." for those
  harnesses, because it reads `omitted` and not `sources.work.unavailable`; that is a web
  follow-up.
- With no reader on this machine, the route's reason replaces the button. The four no-producer
  tokens and an unpublished route draw no inert button, which narrows NUI-18 for this one case
  ([An inert control is present and refusing](design-next-ui.md#an-inert-control-is-present-and-refusing-never-absent)).
- Idle, the button comes first and the DEC-21 disclosure follows it with the hint, and the button is
  described by it. Confirming, the disclosure stays before "Allow and analyze", so the press that
  gives consent still follows the text naming the receiver.
- No meter, no header pill and no "Not checked yet" before a level exists (DRC-4695, DRC-4696). The
  design's idle title becomes false the moment a reading is stored, and a grey scale drawn with no
  level behind it reads the same on every session whether or not anything was read. Amended
  2026-10-01 (owner, Q2, DRC-4758): with a saved intent and no level from any source, and no
  reading stored, "Not checked yet" stands over the unlit four-segment meter and its labels
  ([the result in the button's place](#amended-2026-10-01-the-result-takes-the-buttons-place)).
  The pill stays level-only.
- The header shows the state in Compass's own words (working, needs input, idle), not the design's
  "Running", which would rename a state across the product from one page.
- The panel is not a scroll container and is not sticky; the page scrolls as one document, so the
  reader-state inventory gains no row. The panel comes first in the markup and the stylesheet places
  it in the second track, so it leads the single column below 1100px with no reordering trick.
- CURRENT ACTIVITY leads the activity column rather than sitting in the panel. The ask block stays
  full width above both columns, because the reader's answer outranks the check.
- The reading offer said "the observed record below", which was true of the markup and false to the
  eye once the record moved to the other column. It now names the column.
- One primary per stage: `Analyze drift` when idle and under a stored reading (DRC-4695 and DRC-4681
  change that later), "Allow and analyze" while confirming, none while analyzing and none with no
  reader. Amended 2026-10-01 (owner, Q3, DRC-4758): under a stored reading the result takes the
  button's place, "Analyze drift" is not drawn, its one "Analyze again" is secondary, and Steer
  back is that stage's primary where a departure stands. Amended 2026-10-12 under DEC-27:
  a current result has no run control; a stale result keeps one with its reason in the callout.
- No Stop session control (DEC-16).
- The fold, measured on a live board at 1440x900: the first build stacked the header one element
  per line (205px) and put Analyze drift's bottom at 1022 on a Claude Code session and 1085 on a
  Codex one, about 115px lower than the one-column page. Following C1's compact header, the header
  is now two rows (state, name and id; then the measured line with the copy controls), the
  revision stamp and "Each save is a revision." share one line, and an outcome line's box shares
  its row with its count and remove. That put the bottom at 820 and 879 with nothing removed. C1
  gives the aside no visible heading, only its "Intent and drift" label, so none was added.
- The fold criterion, reworded by the owner after review: "Analyze drift sits above the fold at
  1440x900 with a goal and up to three outcome lines (the design's textarea footprint); with more
  lines the Drift heading stays above the fold." The owner then scoped it to a session with no
  question waiting (2026-09-24). A waiting question runs full width above both columns, about
  183px with a one-line question, and while it waits answering it is the primary and Analyze drift
  is not; measured with one open, a goal and three lines put Analyze drift's bottom at 964 (Claude
  Code) and 996 (Codex). The owner's fix for the lines themselves: every
  saved line is one row of about one control height. The line grid had three tracks for four items
  (box, count, source, remove), so a saved line's source pushed remove onto a second row and each
  line cost 85px; it now has a track per item. That alone left a goal and three lines at 926 on a
  Codex session and six lines' Drift heading at 1018, so each field's count and controls moved into
  its heading row (before the box, in reading order as on screen) and the panel's gaps tightened.
  Measured at 1440x900 with a 198-character goal: three lines put Analyze drift's bottom at 788
  (Claude Code) and 820 (Codex); six lines put the Drift heading's bottom at 900 on both, with no
  margin, because the six-line notice ("An expected outcome holds six lines...") appears only then.
  Amended 2026-10-01 (owner, Q4, DRC-4758): the criterion is now that the Drift level and the
  Analyze control are visible at 1440x900 with a goal and up to three lines, under the roomier
  boxes of [the intent editor's boxes, buttons and footer](#amended-2026-10-01-the-intent-editors-boxes-buttons-and-footer).
  Amended 2026-10-02 (owner, ask 3): each outcome line is its box, then one row under it with the
  count on the left and Remove on the right, the Goal's own pattern, and a typed line names no
  source. That supersedes the one-row line above and Q4's fold arithmetic, and the owner ruled
  that the ask wins wherever the figure lands. Measured in Chrome with the page laid out at
  1440x900 CSS pixels, on a scratch board serving the assembled page against the panel tests'
  fixture (a 39-character goal, three lines, one added from an entry, Live monitor drawn): Analyze
  drift's bottom moved from 1135 at `5d95ac09` to 1273, about 46px per line. Both are under the
  fold on that fixture, so the 2026-10-01 criterion does not hold for it before or after the
  change; this is reported rather than worked around.
- The saved-intent introduction follows the complete action block (DRC-4748). With a saved
  55-character goal, three 240-character outcome lines and a High live estimate, its three
  lines above the fields put Analyze drift at 892.5 to 936.5 on a 1440x900 board. Moving the
  same words below the action put its bottom at 861.5. The drafted introduction stays with
  the fields the reader is choosing; consent disclosures keep their own order.
- The heading-row move is an owner-approved departure from C1's placement (2026-09-24): each
  field's count and controls sit beside the field's name rather than under its box. Reversed
  2026-10-01 (owner, Q6, DRC-4758): the reader could not tell which box a save belonged to, so
  each field is its label, box and counter again, with one footer under both
  ([the intent editor's boxes, buttons and footer](#amended-2026-10-01-the-intent-editors-boxes-buttons-and-footer)).
- One clean row, expand on focus (owner, 2026-09-24). A saved line longer than its box wrapped and
  showed a half-cut second row, and the goal box a half-cut third. At rest a line box is one
  unwrapped row ending in an ellipsis, and the goal box exactly two whole rows, with no bottom
  padding for a third to show through. On focus each grows to its full text (`field-sizing:
  content`) and returns on blur. It is CSS alone, so the expansion follows focus through a redraw
  and the reader-state inventory gains no row; resizing is off, because a dragged height is an
  inline style the redraw would restore over the focus rule. The value and its count stay the
  whole text. Measured at 1440x900 with a 198-character goal: three lines put Analyze drift's
  bottom at 781 (Claude Code) and 813 (Codex), and six lines put the Drift heading's bottom at 893.
  A focused 102-character line grows to its full text at 1440, 375 and 320 with no horizontal
  overflow. Where an engine lacks `field-sizing` (it ships in Chromium), an `@supports not`
  fallback gives a focused line four rows and the goal six, and the box scrolls inside them.
  Superseded 2026-10-01 (owner, Q4, DRC-4758): the boxes rest roomy and resize vertically, and the
  focus rules are gone ([the intent editor's boxes, buttons and footer](#amended-2026-10-01-the-intent-editors-boxes-buttons-and-footer)).
- At 760px and below, the sheet's existing narrow step, a line's box takes the whole first row and
  its count, source and remove follow on a second in the same order. Sharing one row, the box
  showed about 12 characters at 320; it is now 292px wide there and 327px at 375. At 1440 and 1100
  a line is still one row, so the fold numbers above do not move. Superseded 2026-10-02 (owner, ask
  3): the box has a row of its own at every width, so the narrow step keeps only the source's
  wrap.
- The goal's heading row is top-aligned, with the label and the count each one control tall, so an
  open prompt menu no longer leaves the count, clear and save floating beside its entries
  as though they were its controls. Since 2026-10-01 (owner, Q6) the count and Clear sit under the
  box and the save in the footer, so the heading holds only the label and the prompt marks.

#### Amended 2026-10-01: the intent editor's boxes, buttons and footer

Owner rulings Q4, Q5, Q6 and Q11, 2026-10-01 (DRC-4758 slice D1), on the owner's walk: the goal box
was two rows and each line one, neither resizable; "clear", "save", "add a line" and "remove" read
as bare text; and nothing said which box a save belonged to. This supersedes the heading-row move,
"One clean row, expand on focus" and the goal heading row's alignment above, and rewords the fold
criterion.

- The boxes (Q4). The goal rests at three rows and each outcome line at two; both wrap and resize
  vertically. A dragged height is an inline style that `nextCaptureInputState` carries across a
  redraw (the reader-state inventory's resized-dimensions row), which a test holds, so no rule
  sets a height that follows focus: the at-rest and focus pair put the box back over the drag on
  every blur, which is why resizing had been off. The untouched draft and the pending line still
  size to their text, and an inline height still outranks that. Fold criterion: the Drift level
  and the Analyze control are visible at 1440x900 with a goal and up to three lines.
- The controls (Q5) are the next-action primitive, secondary or quiet and never primary: Save
  intent is secondary; Undo changes, Clear and + Add a line are quiet; a line's remove is a quiet
  "×" named "Remove line N". Clear stays the lightest weight against the discard control's box and
  its armed 2px border, so the irreversible act still reads heavier (DRC-4590 AC-5, kept as a
  weight comparison). The field's own bare-button rule steps aside for the primitive.
- The layout (Q6). Each field is its label, its box and its counter. Clear sits under the goal box
  and + Add a line under the list. One footer under both fields holds the hint "Drift is measured
  against these. Edit anything that is off.", said once whether or not the goal is drafted, then
  Undo changes and Save intent, both inert while nothing has changed (NUI-18). The groups stand
  22px apart.
- Save intent writes both fields in one `POST /api/annotate`: `goal` where the box left the stored
  words and is not back at the draft, `lines` and `origins` where the list changed, and an absent
  or null field is left alone, with the revision both were drawn against. Over an untouched draft
  with nothing else changed a press adopts the draft, never a typed save of an excerpt. Undo changes
  is Escape for both fields at once. Its cue is one, in the footer. Amended 2026-10-02 (owner):
  Save intent is enabled over an untouched draft, since it is now the draft's only save; Looks
  right is gone.
- Absence (Q11). An empty field's absence is its empty box and placeholder. The sentence ("No goal
  typed for this session.", "No expected outcome typed.") stays in the DOM, visually hidden, as
  the inert save's description. The store-unreadable sentence stays in view, because it says the
  words may exist where the box shows none.
- The stamp over saved words reads "Saved", not the design's "Confirmed": a saved revision is the
  reader's own words, and nothing confirmed them.
- Not built here, noted as follow-ups: one multi-line Expected outcome box (the rows stay, drawn as
  one checklist); Enter, Backspace and multi-line paste splitting lines (IE-7); the "Use your
  prompt" menu, which is slice D2.
- The header chip says "needs input" whenever a question is waiting, whatever state the collector
  inferred. After `session_ended` pops the overlay, the state falls back to the collector's
  `working` or `idle` while the ask stays open, and the chip read "working" beside "ended".

#### Amended 2026-10-01: the session page's text is tiered to a word budget

Owner, 2026-10-01 (DRC-4758 slice E; Q9 of the decision block, and the complaint "so much text it
is unclear where to look"). The panel is held to a measured budget, counted by the shared
visibility helper with the boxes' own words left out: an idle-drafted aside on Claude Code with
consent given shows no more than about 90 words (79 at this build), and an aside under a stored
reading no more than about 160 (96 at this build). Every sentence moved to meet it stays in the
DOM behind a worded summary, under tier 2 of
[NUI-19](design-next-ui.md#nui-19-a-caveat-has-three-tiers); absences and anything the reader acts
on stay in view.

Amended by the owner on 2026-10-04: coverage belongs beside the answer, before the intent rows,
because an answer read from part of the window must not look like a reading of all of it. The
message-tail start, the minutes outside it, omitted passes or writes, checks with no room and an
adopted-source fallback stay in view when applicable. An older reading says its coverage was not
recorded. The existing stored-reading fixtures now show at most 167 words outside field values
(170 ceiling); the partial-tail fixture with three intent rows shows 248 (270 ceiling). Its
needed coverage and row labels account for the extra text. The full cutoff and general scope
remain behind "What it read". This amends the tiering pass, not the evidence rules.

The same owner approval requires the saved window beside the save and the prompt menu to remain
available when its source has left the live tail. With those controls, the stored fixtures show
at most 174 words (175 ceiling), the idle fixture 82 (85 ceiling), and the partial-tail fixture
255 (270 ceiling). The window explanation stays inside "Saved"; the menu loads when opened.

- What a reading is (the offer that opened the READING section) sits inside "What is sent", after
  the provider disclosure, while no reading is stored; where no disclosure is published it sits
  behind "What a reading reads". The READING section is drawn only for a stored reading this build
  could not read, and that sentence stays in view. A malformed reading keeps the section.
- The introduction sits behind "What analysis does". Amended 2026-10-06: a saved goal gets
  "When you analyze drift, Compass lists where this session departed from your saved goal."
  A row without a saved goal
  keeps "Choose a goal or use your prompt, then analyze drift..."; an unsaved prompt draft is
  not described as saved. Amended 2026-10-02 (NU-10): under a stored reading the introduction is
  not drawn, because the step it explains is done. Amended 2026-10-11 by
  [DEC-27](#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result): the
  "What analysis does" disclosure is replaced by the "How Intent and drift works" popover beside the
  Intent heading; one explainer, not two.
- The later-direction block is one summary naming its state: "Later directions: none since your
  save", "Later directions: settled 5m ago", or "Later directions: unknown (record unread)". The
  unread state is in the summary, so it is never a silent all-clear
  ([DEC-20](#dec-20-the-first-screen-shows-goal-beside-direction-and-drift-has-one-home)); the
  state sentences and the steer paragraph sit behind it.
- "Discard everything" is a summary holding the server's why, the `Discard everything` control
  (its summary's own words since NU-20, 2026-10-02; armed, it reads `Confirm discard`)
  and, once armed, its warning. Armed, it is drawn open and outside the restore lane, so a redraw
  cannot shut the warning that describes the armed control (DRC-4564). The account of a landed or
  failed discard stays in view.
- Departures (Q9). The section is drawn only where the unasked lane holds rows, collapsed under
  "Raised while you were away: N", and holds the definition, the rows with their ways back, how
  each was raised, the counts and the steer paragraph. With the lane on and nothing raised, the
  lane's own sentence (not checked, checked and found nothing, or a cap spent) stays in view with
  the rest behind "About these checks", because those are three facts and silence reads as the
  reassuring one. The reading's departures are said once, in the result: the section's "From the
  reading you asked for" part, its "No reading has been made at your request" sentence and its
  per-departure way back are not drawn, and the reading's cutoff moved into "What it read". The
  result-placement bullet's "a malformed reading, a refused one and no reading keep it" now reads
  "a malformed reading and a refused one keep it".
- The activity column beside the panel is tiered the same way (328 visible words to 125 on the
  idle-drafted fixture). Under the record, where the harness's work results are read, one clause
  stays in view ("Results are as the tool reported; not inspected.") and the mix, the bounds, the
  check scan and the full limit sit behind "About this record"; where none are read, the limit is
  the absence and stays in view. The route's tool-output sentence is said once on the page, in
  "What is sent"; the record's line no longer repeats it. The facts keep NEXT STEP and BLOCKED in
  view and put TURN, OUTCOME, GIT STATE and PROJECT behind "Session facts: <outcome> · <git
  state>", because HOW IT LANDED says both again; a block note that only restates its value
  ("Reporter available", "No block-state reading available") is not drawn, here or on the
  Sessions list. Command-shape reports, on the session page, are one summary while off or
  unsupported, and the list or "No command-shape reports." with the caveats behind "About these
  reports" while on; Attention keeps its whole section. DEC-27 removes the resume absence and
  its explanation. A missing terminal is one clause beside the header's controls
  ("No terminal to raise", "Terminal raise off"),
  said once per page before any departure (DRC-4658), with the cause behind "Why". HOW IT LANDED
  keeps "Neither card implies the other." in view with its reason behind "Why two cards", and the
  Intent-log pointer is the link with what it keeps behind "What it keeps".
- Not built here, noted as follow-ups: a per-row source behind a row-level disclosure; the ended
  note's shorter form; "Run setup" beside an off command-shape section; the same tiering on
  Attention's command-shape section.

### What the numbering build decided, 2026-09-25

DRC-4694 built item 11 and item 6's flags in the session's activity. The owner ruled the first four
calls below on the issue; the rest follow the analysis.

- What is numbered. With no saved intent, or with the annotation store off, the whole record is
  numbered from its first timed entry. With one, #1 is the first entry at the evidence-window start
  (item 13). Earlier entries are counted ("2 earlier entries") and not listed. An entry with no
  published time cannot be placed in a window, so it is counted the same way and never numbered.
- A cited entry from before the window, or with no time, is listed anyway, unnumbered: a
  pre-window one with its time, an untimed one with neither. Whether a reading should cite a
  pre-window entry at all was filed separately, and ruled on 2026-09-27: it may not
  ([what the window build decided](#what-the-window-build-decided-2026-09-27)). This path now serves
  a reading stored with no window start, and a check whose result landed inside the window though
  its call began before it, since numbering stays on the call time.
- A window that opens at a reader's message should have an entry at that moment. Where none sits
  there because the record read no longer reaches back that far, the list says so rather than
  calling a later entry #1. A window at the save time is typed words with no earlier message, and
  nothing is expected there.
- Until 2026-10-14, numbers were stable only while entries arrived at the end
  ([superseded](#amended-2026-10-14-owner-an-entry-keeps-its-number)). Four things renumbered every entry after
  the one that moved: a check re-runs, because the check tracker publishes one entry per check keyed
  by its latest run; a file is written again, because the latest write is kept; the listing of at
  most twelve checks and files reshuffles, because failures are kept first and a new one can evict a
  pass from the middle; and the observer snapshot moves with each snapshot. A fifth since
  [2026-10-03](#amended-2026-10-03-owner-the-agents-own-words-are-evidence): an agent message
  leaves the transcript tail the board reads, and since it is never stored in the session history
  it used to drop out of the list and the entries after it renumbered. Record pages now keep loaded
  messages for the open session page, independently of that tail. Loading older messages in the
  intent window can renumber every entry; the list says "Numbers count from the oldest entry loaded."
  After leaving, the next opening starts with the newest page. A departure citing an unloaded entry reads
  as citing nothing resolvable, with the generic sentence: a citation is a hashed fact id, so the
  page cannot tell that the entry it named was one of the agent's messages. The list and every
  citation are recomputed together on each render, so the screen never disagrees with itself, and
  item 7's correction carries times as well as numbers. A server-published ordinal per fact would
  fix this and is a Python layer of its own.
- Order is time, with the fact id breaking a tie, so two checks with one call time number the same
  whatever order the payload sent.
- "Cited" comes only from the current stored reading's departures that survived every page rule, and
  each criterion row now carries the ids it still rests on. A demoted departure, a consistent row, a
  refused or malformed reading and a replaced one flag nothing. A consistent row's entries are listed
  and not flagged.
- "A later direction you gave" is a person's entry after the words' own time, read by the same
  predicate the conflict block narrows to the unsettled ones, so the two cannot disagree. It stays
  flagged once settled, because settling says the baseline still applies, not that the direction was
  never given. It is never called drift (DEC-16).
- The readability bound was retired on 2026-10-12. Opening reads the newest fifty message entries and
  the newest page is read again when the session's activity changes, so a message that arrives while the
  page is open stays listed after the board's 400,000-byte tail moves past it; Show more alone reads each
  older page. Every loaded timed entry in the window is listed, and every
  check and file in the window. A check or file from before the window is counted with the earlier
  entries and not drawn, where every listed one used to be. When nothing is numbered but the record
  holds earlier or untimed entries, the list says no entry is from after the window opened (or that
  none has a time) rather than that the record names nothing. Every entry a departure cites is drawn as well, at its own number, so the gaps in
  the numbering show and no expand control is needed for a loaded citation. Revealed entries and
  open later directions are listed as well. Older message pages exist only after Show more; once
  they reach before the intent window, the list says "Everything since your intent's window opened
  is listed." and stops offering invisible older rows.
- The list sits right after CURRENT ACTIVITY under the column's "Session activity" heading, and the
  OBSERVED RECORD heading is retired. The header's second row says "N entries" and omits the count,
  rather than showing 0, when the record was not read.
- The design's strings this replaces: "Key turns" is gone; "Drift began", "Off goal" and "Breaks
  outcome" become "Cited" or "A later direction you gave"; "In progress" is the source's own words;
  an entry is one fact, so "2 files" and other per-turn counts are not drawn. Your message reads
  "You · Prompt", the agent's entries "Agent", and Compass's own summary of the session "Compass's
  summary", never the agent.

#### Amended 2026-10-14 (owner): an entry keeps its number

The bullet on stable numbers above is superseded for a Claude Code session whose own context has loaded. The owner
ruled that numbering counts the session, not the page: #1 is the oldest message of the session and
#n the newest, so a number is fixed and does not move. The server publishes
the position and the page draws it.

- A message is numbered by its rank among every message in the session, oldest first, ordered by
  time with the fact id breaking a tie, the order the page draws them in. It reads `#41`.
- A check or file takes the number of the message it follows and its place after that message:
  `#41.1`, `#41.2`. The label sorts `#41` before `#41.1` before `#42`. The place counts every
  check and file the transcript read holds, listed or not, so the listing of twelve evicting one
  leaves a gap and moves nothing after it. A check that runs again keeps the place of its first call,
  and a file written again keeps the place of its first write. This is why a re-run check can sit
  out of order on the screen: the list is still drawn by time, and the label is where the entry first
  appeared.
- The correction carries the same label: "A check failed at 13:58 (entry #41.2 in Compass's
  activity list)." The server counts a placeholder at its widest, now `#999999.9999`, so a
  correction within a few characters of the 2,000 cap is refused slightly earlier than before.
- Numbers survive a poll that displaces a check or file, a check that runs again, and Show more.
  A correction composed before Show more still names an entry the list can find afterwards.
- Where no fixed number exists the page counts what it holds from the oldest, as before, and says
  "Numbers count from the oldest entry loaded.": every other harness, and a Claude Code session
  until its own context has loaded, because the project context carries none for a session that is
  not the focus. An entry in the window that the server numbered nothing for (a workflow fact)
  is drawn without a number rather than with a wrong one.
- The anchor sentence for a window that opens where no entry sits is not drawn with fixed numbers,
  since #1 is no longer the first entry after the window.
- Held as known limits. A message written late with an earlier time lands in the middle of the
  order and moves the ones after it, which a resumed transcript can do and nothing else does. The
  check tally reads the newest 8 MiB of the session's transcripts, so where a gap spans that edge
  the oldest entries' places can change. A message index that cannot finish reading inside its
  allowance publishes no numbers at all, never a partial rank, and the page counts what it holds
  for that read. The first request on a long session pays one forward pass, measured at 0.18
  seconds for a generated 63 MB transcript, and later requests read only what the transcript
  gained. [The paging record](design-session-record-pages.md#fixed-positions) owns the index.

#### Amended 2026-10-14 (owner): a press says it in one line, what is sent reads as a list, a cited entry is tinted

Three things on the Session page's Drift card read badly with real data, and each was fixed without
removing a word a reader is owed.

- The answer to a press (Keep, Add it to my intent, Use this as my goal) printed under its button as
  a whole sentence, which moved every control beside it and wrapped to seven lines in the narrow
  column. It is now one short line with an info mark ("Direction unverified", "Direction out of
  reach", "Record changed, press again", "Intent kept"). The rest of the sentence opens from the
  mark on hover and on a press (Enter or Space from the keyboard). The whole sentence stays in the page for a screen reader as
  the button's description and in the polite region, so the popup is never the only copy. It is a
  popover and not a tooltip because the sentence is an outcome and a tooltip does not open on touch.
  An answer with no short form keeps its first sentence, cut at a word.
- Where Keep may analyze under an Allow already given, the direction question printed the whole
  disclosure as one paragraph: the form the owner called long and arduous on 2026-10-02, kept in
  that one place. It now uses the "What is sent" popover the idle Analyze button already has, with
  the server's parts unchanged and in order. The consent step still shows every part, before "Allow
  and analyze". In every place the list is drawn, an item that opens with its own label ("Sent:", "To:",
  "Tool output, only after you allow it:") sets the label in weight, so it reads as a short form.
- "Show cited entries" marked the cited entries with a line of text inside each row, which was hard
  to find in a long list. Each cited row is also tinted across and edged in the accent colour.

Rejected: a tooltip for the press answer (unreachable on touch), and folding the consent step's list
behind a disclosure (its ruling is that the whole disclosure is in view before the press that is the
consent).

### What the direction-adoption server build decided, 2026-09-27

#### Amended 2026-10-04: owner, any listed direction may be selected

Owner, approving the Analyze drift plan, 2026-10-04. A direction retained in history was listed
but Add could not open its source once it left the live tail. Add now verifies any listed
direction against its bounded source record. The question preselects the newest unsettled
direction and lets the reader select another. "Use this as my goal" fills a pending adoption,
asks whether to keep standing outcome lines, and waits for Save intent. A refused or too-long
Add offers that choice; its line editor says "Write the rule, not the moment". The menu's five
choices are resolved only when opened, under the same source checks as adoption.
They retain known source clipping after whitespace folds. The source-list cap limits returned
facts, not ambiguity checks against their identities within the consumed source ranges.
The [long-session lookup](#long-session-direction-and-prompt-reads) owns the current bounds.

A stored reading keeps the baseline it read: only unsettled directions at or before its
`read_at` demote its intent rows, answer, level and correction. A later message instead labels
the reading as preceding that message. The live monitor still considers all later directions.
The current-arm replay previously used wide drafted windows; those results do not measure the
window narrowing of the old lines-only save. The [window count](drift-replay/windows-stage3.json)
compares the two listings without a model call. Typed outcome lines have no stored source time;
a guard against judging earlier work against a newly added line needs that lineage first.

DRC-4682's server half built item 4's two answers and the store they write. The owner ruled that
Add over an unsaved draft adopts it in the same write, and that Keep settles even where no analysis
can start. The page half comes after it.

- The wire. Opening a direction is its own route, `POST /api/direction`, because it answers with
  text rather than the annotate reply. Saving it is the `add_direction` field of
  `POST /api/annotate`, beside the settle arm, because it writes the same annotation and answers
  the same way. SECURITY.md states what the open returns and to whom.
- What counts as later. A person's message in the session's own record after the words' own time:
  an adopted goal's source time, the time a typed goal's words were saved, and with no saved goal
  the draft's time, the first prompt or else the latest. A revision holding lines and no goal still
  counts as no goal. The typed goal's save time is its own stored field, `goal_saved_at`, published
  as `annotation_goal_saved_at`: a lines-only save and an added direction mint a revision without
  moving it, and only new goal words do. Review found that flooring typed words at the latest
  revision instead meant adding one direction hid a later one the reader never answered, where
  adopted words kept it open; the two now behave alike. A revision an older build saved has no
  such field and falls back to its save time.
- The text. As amended on 2026-10-04 above, it is read again from the bounded source by recomputing each message's fact id,
  because a Claude user message carries no record id. The id was not changed to add one: that
  would move every stored citation of a Claude message. A message absent from that source is refused
  with one sentence, never replaced by its clipped summary. The open returns the whole message
  scrubbed as a save would scrub it, up to 2,000 characters, with a clipped flag and the store's
  own answer to whether it fits as a line. The record reader cuts a message at the same 2,000
  characters first, so raw text that reaches the bound counts as clipped; one of exactly 2,000 is
  flagged too, which says less was shown than was, the safe error.
- One refusal body. An unknown session or fact, another session's entry, one that is not a
  person's message, one not later than the words and one outside the source bound answer HTTP 200. The [long-session lookup](#long-session-direction-and-prompt-reads)
  now distinguishes an unfinished search from an unverified direction without a separate unknown-session HTTP status.
- The write. The line, the receipt for that direction and, over a draft, the adopted
  goal go in one store write, under the revision the page drafted against. A full list is refused
  unless the body names the line to replace, counted from 0 as `origins` is. A settlement never
  moves back over one the reader already gave, so adding an older direction reopens nothing.
- Keep. The reading press carries `reviewed` and `settle_through`, and the settlement, with the adoption over a
  draft, is written before the route, the permission and the job, so a press that starts nothing
  has still settled. Every later reply of that press carries the store's token as `settled`, a 503
  for want of a thread included, and a refused settlement answers 422 and starts nothing. Where no
  analysis can start at all, the page sends the same answer to `POST /api/annotate`. Both name
  `expected_revision`, checked under the store lock, so a stale tab settles nothing, and neither
  adopts over a saved goal that holds other words. A settlement never moves back over one already
  given, on Keep as on Add.
- One process. The revision check holds inside one dashboard process; two dashboards sharing the
  store can still race, and these writes share that gap with every other save (DRC-4661).
- Not permanent. A line added from an entry becomes a typed line once the reader edits it and
  saves, as an edited adopted goal becomes typed, so "added from #n" lasts until the first edit.


### Long-session direction and prompt reads

A failing-first 74 MB synthetic session proved that the earlier prefix lookup could
not open a recent direction or restore the recent prompt choices. A second test
proved that a paged direction could be present in the native record but absent
from semantic history. Opening and adopting a direction now recomputes its fact
identity from its own native source, independently of that history. The same
person-message parser, copied-correction exclusions, direction floor, redaction,
2,000-character review cap and saved revision checks still apply.

`config.DIRECTION_SCAN_MAX_BYTES` is 64 MiB and
`config.DIRECTION_SCAN_MAX_SECONDS` is two seconds. The direction lookup uses
`record_pages.scan_source`, the page reader's chunk and line-boundary machinery,
from the newest end. It compares device, inode, size and modification time before
and after the read and refuses any change, including an append during the request.
Both source scans and record pages also check the path's identity and admission metadata
before and after reading. Access time is excluded because the read itself can update it;
ownership, mode, link count and nanosecond modification and change times still participate.
A refused scan starts over, up to three whole scans, each against a file that did not move
while it ran, so the ruling stands and only the number of tries changed. A working session
writes to its record every few seconds, and a lookup that fails on the first write is refused
at random: measured on 2026-10-14, a Keep pressed from a browser failed five times in five on a
live session, because Claude Code wrote the click's own tool result half a second into a scan
that took 1.4 seconds, while the same request from a script, which returned before the write,
succeeded seven times in seven. A file that moved under every try answers `changed`, with
"The session wrote to its record while Compass was reading it. Press again."
A conservative byte prefilter avoids decoding tool-result-only records; escaped
keys still reach the authoritative JSON parser. Lines larger than 16 MiB are
skipped to their delimiter and count as incomplete coverage. A local filesystem
operation or one decode must return before the next clock check can run.

Finding a match does not stop the scan. Every conflicting raw-content fingerprint for that identity
within the consumed allowance still refuses the words, even when the difference
is beyond the 2,000-character review crop. Copies outside the byte
or clock allowance cannot be checked; this is a bounded source verification,
not a claim that the entire transcript contains no conflicting copy. A direction
that is not found before an unfinished search answers `out_of_reach`. A complete
search with no match, an ambiguous source, or a known request that is
not later than the intent answers `not_found`. Both remain an HTTP 200 body;
unknown sessions use the latter body too. Older pages can read the `why` sentence
without understanding the new tokens. No fallback substitutes a listed summary.

The prompt and request-source lookup adds the newest 64 MiB to the opening read
of at most 32 MiB, with the same two-second clock shared across both. The ranges
do not duplicate complete records; a boundary fragment can be reread. At most
4,096 facts survive, reserving the oldest source alongside the newest facts so
an adopted opening prompt does not disappear merely because recent prompts fill
the allowance. Conflicting identities and same-time request ambiguity are checked
throughout the consumed ranges, including after the fact allowance fills for
identities still retained. Its cache binds the full file stamp, even when the
cached result is empty. The menu arm remains uncached and masks raw separators
before folding words. Analyze retains its separate word masking and ledger.

The focused prompt response carries `prompt_scan.state` and `prompt_scan.bound`,
never source paths, stamps or whole records. The menu offers at most five verified
native prompts, newest first, preserving an opening choice when it qualifies.
It no longer depends on semantic titles surviving eviction. A byte or clock stop
is stated beside the choices: "The prompt search reached its limit. Older prompts
may be outside this read." An empty successful read says "No usable prompts were
found in the parts of this session Compass read." A failed read states that it
could not read the prompts. Selecting still fills a draft and saves nothing.

Copied-correction recognition now covers the same newest 64 MiB and opening
32 MiB sources. A restart cannot expose an unmarked copied prompt merely because
it is farther than the former 32 MiB tail. Incremental reads also clamp their
cached end to the current tail allowance after a large append; they do not read
an unbounded gap. Opening-range matches are cached separately and overlap is
deduplicated in physical file order, preserving the first matching paste rule.
The store still holds only digests, offsets and recognized identities.

A refused Goal, Add, activity-row Add or Keep says what happened beside the
control pressed, with a persistent polite announcement, and keeps focus there.
The answer survives polls and remains until the next press or an intent edit,
including an edit in a pending direction line. Keys compare exact session
identities. Update intent instead uses the same local feedback path.
Successful Goal and Add still focus their respective editors. Keep first shows
every direction whole, and a later press alone settles it. A failure never focuses
the Goal box or draws a pending outcome line as though the read succeeded. A
successful Keep derives its settled count from the directions that press showed,
so several directions are not described as one.

Successful direction lookups use the freshly recomputed native fact as their author,
identity and timestamp proof. They no longer recompose project evidence for each source.
A failed lookup still checks the listed record to distinguish a known earlier request
from an out-of-reach one. The real scratch audit exposed the repeated composition cost
after the individual Add reads had all succeeded.

`POST /api/direction` accepts either the existing `fact_id` or `fact_ids`, a
nonempty list of at most 64 nonempty strings, each at most 256 characters. Sending
both forms, an invalid item or an oversized list answers HTTP 400 before a source
scan. The existing body-size, session and loopback guards still apply. A batch
answers HTTP 200 with `{"results": [...]}`: one result per requested id, in request
order, including repeated ids. Each result has exactly the single-id shape:
`ok`, `fact_id`, `text`, `clipped`, `fits` and `goal_choice` on success; `ok: false`,
`reason` and `why` on refusal. One backward walk shares its byte allowance, clock
and file-stamp checks across all ids. Each id's fingerprint is checked throughout
the consumed allowance. No source words are cached between requests.

Keep uses one batch for all missing source words under its existing 15-second
control deadline, including when its second press may analyze. Goal and per-row
Add retain the simpler single-id request. A partial batch draws successful words
and states the refusal beside Keep and in the polite live region. Nothing is
settled or analyzed while any direction is missing or clipped. Successful words
stay held in the page for a retry; recovering the missing words asks for another
review press before settlement. More than 64 missing directions is explicitly
refused without a request, rather than split into repeated scans.

Measured on 2026-10-13 with the same-size synthetic 73 MB and 105 MB fixtures,
one-MiB tool-result lines and 64 compact requests at the newest end. Fixture
construction and identity collection are excluded. Every request opened all its
requested ids and read 67,108,864 bytes once:

| Fixture bytes | Ids | Bytes read | Milliseconds |
|---:|---:|---:|---:|
| 73,407,766 | 1 | 67,108,864 | 494.030 |
| 73,407,766 | 5 | 67,108,864 | 504.218 |
| 73,407,766 | 20 | 67,108,864 | 495.186 |
| 73,407,766 | 64 | 67,108,864 | 504.404 |
| 104,868,016 | 1 | 67,108,864 | 497.351 |
| 104,868,016 | 5 | 67,108,864 | 492.056 |
| 104,868,016 | 20 | 67,108,864 | 488.315 |
| 104,868,016 | 64 | 67,108,864 | 489.128 |

The single-id scan measured about half a second, as in the previous run below.
A batch of 64 took at most 1.02 times its fixture's single-id cost.
The behavioural timing regression derives its limit from the measured single-id
read, with threefold scheduling headroom, and separately requires one scan.
A mounted page regression shows all twenty answers after one single-source reply
interval and settles only on the next press. Mutations of per-id requests,
per-id ambiguity, unreached refusal and request order each fail their regressions.
On the real scratch board, a fresh load with a seeded intent showed all twenty
unsettled directions 1,135 milliseconds after the first Keep press. None was
clipped, the review announcement appeared, and nothing was settled.

Measured locally on 2026-10-12 with synthetic one-MiB tool-result lines:

| Fixture bytes | Direction | Bytes read | Milliseconds | Result |
|---|---|---:|---:|---|
| 73,407,766 | Recent | 67,108,864 | 517.272 | Opened |
| 73,407,766 | Older, inside allowance | 67,108,864 | 518.431 | Opened |
| 73,407,766 | Opening, beyond allowance | 67,108,864 | 519.706 | Out of reach |
| 104,868,016 | Recent | 67,108,864 | 519.571 | Opened |
| 104,868,016 | Older, inside allowance | 67,108,864 | 526.601 | Opened |
| 104,868,016 | Opening, beyond allowance | 67,108,864 | 518.880 | Out of reach |

The menu returned all three synthetic prompts and request sources on both files.
Its two ranges read 74,449,762 bytes on the smaller file, including reread boundary
fragments, and 100,663,296 bytes on the larger file. The latter reported a byte
stop for the unread middle. Fixture construction is excluded from timings.
The two-second allowance leaves headroom over those reads; it does not guarantee
those timings on a loaded machine. No real prompt corpus was copied.

### Amended 2026-10-05: an adoption reply names its own saved revision

Delegated owner acceptance (DRC-4784) adds `saved_revision` to the successful
`POST /api/annotate` reply shape. The adoption captures the actual stored revision under the
annotation write lock. An unchanged repeat reports the revision it found, and a saved settlement
that mints no revision reports the one it kept. Refused or unwritten adoptions and every other
arm report `null`. The existing `revision` field still reports current state, which another write
may have advanced before the route rereads it.

A discard keeps its last revision number while publishing no live baseline, so the next adoption
can save revision 4 when the page posted baseline 0. Inferring an increment would refuse that
legitimate save. Reading the later current revision would instead let a concurrent write lend its
number to a different request. The receipt avoids both. It carries only a number generated by the
server, remains outside the annotation, session, reading and history schemas, and ignores
caller-authored receipt fields. The checklist save follows this receipt with the existing locked
revision guard. For an unchanged adoption it follows only when the receipt equals the frozen
baseline, because matching goal words can accept a stale revision while the checklist changed
elsewhere. The receipt reports that repeat honestly; it does not authorize rebasing the frozen
checklist. The frozen draft rule is owned by
[reader state](design-reader-state.md#the-inventory).

### What the draft and question page build decided, 2026-09-27

DRC-4682's page half, on the server half's wire, built to the owner's decisions of the same date:
no level or pill over an unsaved draft, every unsettled later direction drawn at its own number, the
question before the press in place of "Conflict to settle", and Add adopting a draft in its write.

- The draft. The goal box holds the first prompt as Compass publishes it, or the latest where no
  first prompt with a time is published, marked "from your prompt" (and "latest" for the second),
  with "Shown excerpt only." on a clipped one, a tinted box and (until the owner's 2026-10-02
  amendment, which leaves Save intent the one save) Looks right. It is derived on every
  render and never written, so it is not reader state; an edit rides the held draft as any other,
  and a box put back to the draft's words is the draft again, so saving it adopts rather than
  storing an excerpt as typed words. Nothing is drafted over a store this build cannot read. The
  design's line "Drift is measured against these. Edit anything that is off." takes the lede's
  place over a draft rather than adding a row: the six-line fold had 7px to spare at 1440x900, and
  still has (893 before and after).
- The edited box. Analyze, Keep and Add's save are refused whenever the goal box differs from what
  it stands on (the saved goal, or the draft) or the outcome-lines draft differs from what the
  server holds, because each would stand on words not on screen and then drop the edit. Analyze and
  Keep say "Save your intent, or undo your edit, to analyze drift."; Add says "Save your intent, or
  undo your edit, to add this direction." beside its pending line, not in the Drift control. A held
  goal is forgotten after a press only while it still equals the draft that press adopted, so
  nothing typed while a request is open is dropped (fix round). An outcome line typed while Add's
  save is open is kept too, and the stored line joins it with its place in the new list as its
  origin, so the next lines save keeps the added direction rather than deleting it (second fix
  round).
- No level. `nextIntentDrafted` is the one predicate the level and the live estimate consult;
  `nextDriftEstimate` is the empty seam they fill, and a test stubs it to prove the guard can fail.
  "Save your intent to see a live estimate" is DRC-4696's.
- The floor. The page reads `annotation_goal_saved_at` for a typed goal, as the server does, so the
  list's flag, the question and the route agree about what is later.
- The question. It stands in the control's place, with Keep the one primary and Add beside it.
  Keep is never the consent, so the disclosure stands after it, and only where Keep will analyze. "since your first prompt" replaces "since
  saving your intent" over a draft. Of several directions it quotes the earliest, the one Add
  opens (owner, 2026-09-28): quoting the latest named a direction Add could not reach until the
  ones before it were added or kept. The number is `nextCockpitEntryNumbers`'; the sentence drops it
  rather than naming one the list did not give. The block after the reading keeps only its neutral
  states (nothing since, settled, unread).
- Keep's route. Where the page already knows no analysis can start (no reader, model calls off, no
  provider enabled, a job running, the daily cap), Keep goes to `POST /api/annotate` and reads
  `Keep my intent`. Where an Allow is still owed it goes there too, with no `allow` and no
  `tool_output`, and then says "Kept your intent and settled the direction. Press Allow and analyze
  to send it for a reading." over the confirming step's "Allow and analyze" (owner, fix round).
  Otherwise it goes to `POST /api/reading`. Either way it names `expected_revision`, a refused
  settlement says nothing was settled, the outcome is written to the polite live region, and a
  settle hands focus to the next primary. The region is the only place it is announced: the
  sentence beside the control is drawn without `role="status"`, so a screen reader hears it once.
  Each press empties the region first if it still holds the last Keep sentence, so the same
  outcome twice is announced twice, and the unsaved-edit refusal is written there too. The next
  Analyze or Allow press takes Keep's sentence back out.
- Parity and polish (DRC-4732, DRC-4734, DRC-4726, DRC-4736; owner, 2026-09-28). Keep opens every
  direction it would settle through `POST /api/direction` before it settles anything. Only a sole
  direction whose whole text is the summary the question quotes settles in one press, because of
  several the question quotes the earliest alone. Otherwise the question draws them all whole,
  says nothing was settled, and the next press settles what was drawn under the revision captured
  at the draw; a direction arriving between the presses is drawn by the next one instead of
  settled. Where one cannot be opened, Keep is refused (fix round, wire review F1 and F2). Analyze and the plain goal save
  send the revision the page drew. `/api/reading` refuses a stale one with 409 `revision-changed`
  before the route, any Allow write, the adoption or the job, reading the store from disk under
  its lock and checking the entry handed to the job again, so another dashboard's save is caught, and the page says the approved stale
  sentence; the store already refused a stale goal save, and the typed words stay in the box.
  A typed save whose words and provenance equal the stored revision's answers "Already stored"
  whatever revision it names, because nothing is written (owner, 2026-10-02: a double press or a
  retry after a lost answer was told "Not saved" about words on disk).
  `nextReadingCheckSupports` mirrors `check_supports` on every harness, including `changed_after`,
  `read_incomplete` and the subjectless Pi rows an older build stored, held by a test built from the server's own Pi
  fixture; the record column opens with "Compass reads work results from Claude Code and Pi
  only." The analyzing box lost `role="status"`, which re-announced it on every render: its start
  and its outcome are written once each to the persistent polite region. The question adds no
  full stop after a quote that ends in its own mark, and the Intent heading's keyboard focus draws
  the accent ring.
- Landing and holding still. The Sessions goal link lands on the Intent heading over an untouched
  draft, and in the box only where nothing is drafted. The drafted box and the pending line are
  as tall as their text whether focused or not. The first fix round held the focused draft at its
  two-row resting height so Keep would not move under the press, and that hid the rest of the
  draft Keep adopts (137 characters showed about 80 at 375px). A box that grew on focus and shrank
  on the mousedown that blurred it swallowed the first press on the button below it, which is
  what the pending line did to its save, a second Add and Keep (second fix round).
- Add. It opens the earliest unsettled direction, so its save settles that one only and the
  question comes back for any later one (fix round; the build first opened the newest, which
  settled the earlier ones unanswered). The pending line is one per session beside the lines draft,
  with no `maxlength`, so a long direction is shown whole and counted over the bound, and its save
  stays inert with a sentence rather than cutting it. At six saved lines the reader names the line
  to replace. The line label reads "from #n · not saved", with the number recomputed from the fact
  id on every render, and the line goes once its direction is no longer open. A second Add press
  while it is pending focuses it rather than reopening it over the reader's edits. "added from #n"
  on a saved line is DRC-4697's.
- Every open direction is drawn. One from before the intent's window is drawn with its time and no
  number, as a cited earlier entry is, and is not counted among the earlier entries left unlisted,
  so the question never names a direction the list does not show.

### What the window build decided, 2026-09-27

DRC-4715 asked whether a reading may cite an entry from before its evidence window. The owner ruled
no, and that such a citation is refused the way any other unsupported citation is. The build
decisions below follow that ruling and the DRC-4702 decisions of the same date.

- The rule covers every entry type, not only checks. An entry with no time cannot be placed after
  the words, so it is refused too once a window is open. A reading with no window start refuses
  nothing on these grounds.
- "Before the window" is read by when an entry's evidence arrived: a check's result time where one
  was recorded, its call time otherwise. A check whose call began before the words and whose result
  landed after them is inside the window.
- `reading.produce` drops these entries from the list it numbers, beside the last-turn cap, so the
  model is never offered one. That follows `_citable`'s rule that a row the resolver must refuse is
  never numbered. It is done there rather than in `build_ledger`, which is the page-parity contract
  and which the abstention scorer also reads.
- The resolver's rule 3 refuses such an entry as well, and the page's copy refuses one in a reading
  stored before this, so a line resting only on it reads "uncited" on both sides and falls to "not
  verifiable". No new reason token was needed.
- Two more reasons come before those, because a record that was never read is not an empty one
  (DRC-4689). `no-record-reader` is for a harness Compass has no observed-record reader for:
  Copilot, Cursor, OpenCode, Goose, Droid and Gemini CLI. Their collectors still read prompts and
  titles for the board, so the sentence says that and no more (owner, 2026-09-27): "Compass
  reads only this harness's prompts and titles, not the session's work, so there is nothing to
  read your words against. No reading was made and nothing was spent." `record-unread` is for a
  harness that has a reader and whose transcript was not found. Both withhold before the ledger
  and spend nothing.
  Antigravity has a reader for the person's typed directions alone, so its reading runs on those.
- Three reasons for reading nothing, each said only where it is true (owner, 2026-09-27).
  `ledger-empty` is for a record with no entry naming the session. `window-empty` is for a record
  whose every entry is from before the words or has no time. It is decided over the whole record,
  before the last-turn stop cut. `after-stop` is for a record that does hold entries after the
  words, every one of them after the session's last observed stop, as a resumed turn the row has
  not caught up with leaves it: "Everything after your words came after the session's last
  observed stop, so there is nothing finished to read yet."
- The cutoff sentence counts each set honestly (owner, 2026-09-27). Each clause appears only when
  its count is not zero, in the singular for one. Reworded 2026-10-16 in plain sentences, with the
  same counts: "Read 2 of the 3 entries after your intent: 1 from you, 1 message from the agent.
  The oldest is from about 2h ago. 1 earlier and 1 untimed entries were not read. 1 entry after the
  last observed stop was not read." The page lists each sentence as its own item under What the
  analysis read.

#### Amended 2026-10-04 (owner): disclose measured reading coverage

The cutoff counts what was available to this reading, not everything the session recorded. At a
press the server binds a regular transcript's identity, size and modification time before fact
collection to a bounded tail read after prompt preparation. A file missing, replaced or changed
across those reads has unknown coverage. An internally stable second read alone cannot describe
the earlier facts. A short file with a long silence is complete; a time gap alone proves no loss.

When a measured truncated tail starts inside the intent window, the cutoff names its start and
the approximate minutes outside it instead of equal "Read N of N" counts. Every intent row gets
"may be in the part not read", from those measurements. Claims remain independent. Checks can
come from an older scan, so the tail start does not describe the check listing. The mix separates
passed, failed and unrecorded runs, files written, launches, person messages, agent messages and
derived entries. Omitted pass and write counts cover only the reading's window through its stop,
not the session-wide count; checks the prompt could not fit have their own count. Loss and source
clauses fit the stored cutoff's 850-character bound without truncation. The newest-final
fallback and the largest accepted command counts, each said as an "at least" floor, raise the measured large-count case to 843 characters; this keeps every loss clause.

Coverage stores only an optional closed mapping of counts, a time, a boolean and the source state.
It changes no model prompt. A found adopted source already equal to the saved goal was read whole,
even though no expansion was needed. A missing or unroomed source is named beside the answer; only
a found source that was read gets the up-to-1,000-character promise. Drafts promise a lookup
attempt. Absent legacy measurements stay unknown, never measured zero.

#### Amended 2026-10-13: a press reads the message record back to the window start

A reader pressed Analyze on a Claude Code session whose Goal was its first prompt and read "Can't
tell ... may be in the part not read". The transcript was 1.82 MB and the 400,000-byte tail began
four minutes after the prompt, so the agent's own account of that first turn, the evidence a
reader most needs for an early Goal, was outside the reading. Only the agent's messages are lost
that way. The person's older messages come back from the history store and the window-words lookup,
and checks and writes read backward under their own 8 MiB budget. The history store never keeps an
agent message, so the tail was its only source.

A press reads the focused Claude Code session even after it ends. It reads the person's and the
agent's messages backward from the end of the file (`message_events.press_message_events`)
until it has read sixteen timestamped records in a row older than the window.
(It first stopped as well once it held more than 100 messages, which is
more than the project cap can keep; the amendment below that follows removed that stop.) One older record does not stop it, because a resumed transcript can rewrite earlier records
after newer ones. It runs under the press bounds the adopted-source lookup already uses (the newest
64 MiB under one two-second clock) and refuses a file that moved. It does not read a message whose
text is longer than 256 Ki characters: redaction is not linear in the worst case, the clock is only
asked between records, and a message worth reading is a few kilobytes. Such a message, like a line the
scan skips whole, is an unread region. The text is measured, not the record, because a pasted
screenshot makes a user record several megabytes of image data around a short question. The window is the one of the revision being read,
not the previous reading's: a first press has no stored one and an edited Goal has moved it.
Ordinary collection, every poll, and every other harness keep the tail. Enlarging `tail_bytes` stays
rejected ([session record pages](design-session-record-pages.md#rejected-alternatives)): it taxes every
collection and cannot cover a long session.

Coverage keeps its five keys and the page's wording. For a press that read back the two message keys
describe what was kept, not what was scanned. `tail_truncated` is true when the read stopped before the
window start (bytes, clock or a moved file), when an unread region lies inside the window, or when
the read or the project cap dropped any in-window message of the session. `tail_start` is where the record is whole
from: the oldest in-window time before the first unread region, or, after the cap, the oldest message
kept that is newer than the newest one lost. It is not the oldest message kept, because the cap keeps
the session's own reader messages ahead of the agent's, so that one is usually the Goal's own prompt at
the window start, and the page would then call a partial record complete. A record older than the
window never lowers it, so one replayed record cannot pull a partial read back to itself. A read that
reached the window start while the cap dropped its oldest messages would otherwise say the window was
covered, which reports a fact about the read as though it were one about the record. A truncated read
with no start to name says so in the cutoff, as the page already did. A reading stored before
this keeps the old meaning, the oldest time in a 400,000-byte tail and a size above it, and nothing
distinguishes old from new.

The page holds the board's own record, which is tail-bound, so it cannot resolve a citation to an
entry only the press read, and it demotes an unresolved citation to "can't tell, uncited". A row now
counts the cited ids it holds no entry for and, once a record page has loaded and older entries remain,
says that Show more may load them. "May", because the entry could also be newer than the last poll or
not a message the record pages return. The owner ruled on 2026-10-13 that the finishing of a press this
page watched asks the page to read older record pages for that session until each cited entry
resolves, the record reaches its start or its window, or 20 pages have been read, and nothing else
loads a page ([reader state](design-reader-state.md#the-inventory) owns the exception and its stops).
The sentence stays for where that stops short. Rejected: the focused context reaching back to the
stored window, because the page polls that context and it would repeat the tail enlargement for one
session on every poll.

This also amends DEC-24 item 6: an otherwise blank unverifiable row citing entries says "Can't
tell: what was read does not settle this". An uncited blank keeps the recorded-absence sentence.
The scope names unread git, gh and connected-tool replies and the person's screen. The Codex
limit explicitly says the agent's replies were not read. No detector verdict changes merely
because coverage is partial.

#### Amended 2026-10-13: a press keeps the closing agent message of each earlier turn

Reading back to the window start was not enough for a long window. Two limits still stood between
the first turns' messages and the model, and the first was not the prompt budget. Measured on the
session that prompted this (a 6.4 MB transcript, still growing): the press scan stopped once it held
more than 100 messages, 92 agent and 9 of the reader's, before the window start, and the project cap
then kept 79 agent messages, the oldest at 08:26, though the window opened at 07:59. All 79 fit the
16 KiB prompt, which came to 16,372 bytes, so the first turns were lost to retention and the budget
had not yet cost anything. A window with more agent messages than the budget holds loses them to
both, newest kept first.

The evidence an early Goal rests on is what the agent said it had done, and that is the last message
of a turn. A turn's first messages usually announce what the agent is about to do and carry no claim. So a
press now keeps, besides its newest 100 messages, the closing agent message of the oldest twelve
earlier turns (`PRESS_ANCHORS`): the last agent message before a reader's message going forward in
time, kept together with that reader's message, because the prompt recognises a turn's close by the
reader's message after it and the history store may not hold that one. It goes on reading to the
window start for them, under the same press bounds, and keeps only that handful in memory. The
project cap reserves the anchors after the session's own checks and the reader's messages and before
the rest of the agent's, oldest first, so they cost a reader's message or a check nothing. The
newest turn's closing is among the newest messages and is not reserved apart: reserving it would let
a reader-heavy session lose its newest reply to the oldest anchors. The same measurement after the change, on the transcript as it had grown to 7.2 MB: the press read
the whole window in 0.11 seconds, the oldest agent message in the ledger was 08:00:28, and the prompt
was 16,367 bytes. Reading to the window start has a cost the stop at the cap avoided. Redaction
dominates it, so a synthetic 20,000-message window (9 MB) spent the whole two-second clock, stopped
on time and reported the window as not reached; the coverage says so rather than claiming the first
turns.

The prompt reserves an eighth of its budget for these closings (`ANCHOR_SHARE_DIVISOR`, about ten
rows at 130 to 190 bytes), oldest first, before the newest agent messages take the rest. It is a
share of bytes, not a count: a flat count of 40 would take about 60% of the agent capacity and still
lose about 22 messages from the middle. It displaces, because a full prompt has no unused space, and
what it displaces is the middle: the messages between the oldest closings and the newest. A reader's
message, a check, a write and the newest agent messages keep their rank, and a prompt everything
fits in is selected exactly as before. A closing the share cannot hold falls back to the ordinary
newest-first order. Which messages closed a turn is derived from the ledger's own order, so no new
field is published and `for_page` is unchanged.

Coverage keeps its five keys. A read that did not keep every in-window message is truncated, and its
start is where the record is whole from: after the newest message the read or the cap lost. The kept
closings older than that are extra evidence, not a contiguous record, and never move it. When the read
stopped on bytes or the clock, or skipped an unread region, the start is no earlier than where the
contiguous read began. The cutoff
adds one clause to the message-tail sentence, naming how many agent messages that closed an earlier turn
were kept, so the split reads in plain counts.

Decided against: a Show more condition on what enters the prompt, since the prompt is built before
the page exists and cannot depend on what the reader has loaded without making a stored reading
irreproducible; since a finished press reads older record pages for itself, it is also unneeded. Not
done: the first agent message after each reader's message, which was proposed first and carries no
claim. Not covered: a window of one turn has a single closing, its newest message, so it behaves as
before; and a reading opened by a reload or a second tab does not run the page's read, so a citation
to a closing the page does not hold still shows as uncited until Show more loads it. No numbered rule
of the shape contract changes: it names no selection order, and the 2026-10-03 sentence that ranks
the agent's messages last is amended above.

### What the Steer back and Update intent build decided, 2026-09-28

DRC-4681 built item 7 and DRC-4697 built item 8, to the owner's rulings of 2026-09-28: the template
approved as exact text, the server composing with placeholders and times while the page fills in
"#n", no Steer back with nothing to steer from, consistent lines dropped before a refusal over 2,000
characters, the Copy cue reusing "Copied" and "Copy unavailable", the direction offered, and the
saved-line labels. The calls the rulings left open:

- The route is `POST /api/correction`, answering parts rather than a published field, because
  composition reads the record, and a per-session field would compose on every collection for a
  box few readers open. A part is text or `{"entry": fact_id}`. The page writes the first number
  it draws as "(#n in Compass)" and the rest as "(#n)", as the template shows them, and an entry
  it does not number keeps only its time, which the server already wrote. Since 2026-10-14 every
  number reads "(entry #n in Compass's activity list)"
  ([the amendment](#amended-2026-10-14-owner-the-correction-names-the-entry)).
- Each line's state is the stored reading's, re-derived against the record as it is now with the
  page's rules for whether a verdict survives: a reading of an older revision lends no state, an
  unsettled later direction demotes a departure, a citation must resolve inside the reading's
  window, and on Claude Code an outcome-line verdict stands only where the route can carry checks
  (`nextReadingOutputLimit`). A stored `why` the page knows never demotes a row, because the page
  applies one only after its own rules have left the row unverifiable; one it does not know demotes
  it as unreadable. Otherwise the text could claim a departure the panel beside it has demoted. A
  goal departure counts as something to steer from, and the template says it as "Back to my goal".
- The original template had one sentence each for a failed check and a later direction, settled
  or not. The [owner amendment](#amended-2026-10-04-owner-correction-triggers-and-wording) removes
  every later direction from this template and names only a failure after the last person message.
- Consistent lines are dropped one at a time, the last first, until the text fits. Every
  placeholder is counted at six digits, so the page's text never passes 2,000 whatever it numbers.
  Both sides count characters as code points: the page has no `maxlength`, which counts UTF-16
  units, so a correction of emoji is shown whole and one keystroke never cuts it. An edit past
  the cap is cut from the run it inserted, by whole characters, and never from the text already
  there: keeping the first 2,000 code points of the whole value cut a mid-text paste's tail and
  split "é" into a bare "e".
  DRC-4739 intercepts ordinary cap-crossing insertions before they land, using the browser's native
  edit transaction. On Chrome, assigning the trimmed value after a paste erased Undo; inserting
  the fitted text through the native edit command kept Undo and Redo. Paste uses its clipboard
  event because textarea `beforeinput` carried neither `data` nor `dataTransfer`. An unavailable
  native insertion refuses the edit and keeps the existing text. Return's null-data
  `insertLineBreak` and `insertParagraph` events mean a newline; one that fits, including by
  replacing a selection, proceeds as an ordinary edit. At the cap it keeps all existing text.
  Composition is different: its
  provisional text stands until the commit, and an overflowing commit is refused whole. Native
  Undo is used only when it restores the exact pre-composition text; otherwise that text is
  restored by assignment, with a sentence saying Undo is unavailable for the refused edit. This
  is preservation of the reader's words, not a claim that every browser supports the native edit.
  Automatic paints wait while the edited correction has focus, with a visible sentence saying
  updates are paused until the reader leaves the box. New payloads still arrive in memory. Blur
  draws the latest record after any pointer click dispatch and keeps the committed text;
  native Undo is preserved during editing,
  and ends when that redraw replaces the editor. Retaining and moving the same textarea did not
  keep Chrome's Undo history, even through a continuously connected atomic move.
- Claude Code only, as the copy route is, so a paste of the correction can be recognised coming
  back. An unknown session and another harness answer what a session with nothing to steer from
  does.
- Placement. Steer back takes the control's slot on the first screen rather than the result's rows,
  which ran to 2,567px at 1440x900 with six lines when it was first drawn there. Under a surviving
  departure it is the one primary with Update intent instead beside it, and Analyze drift follows
  as a secondary, the design's "Analyze again". With no reader it is the primary beside the route's
  reason. With a reader and no departure it is a secondary after Analyze drift. It is not drawn
  while the question before the press stands, since the question owns that slot and Keep is its
  primary. The result stage gains nothing, so DRC-4695 renders around it. Amended 2026-10-12
  under DEC-27: after a current result, Steer back has no Analyze again beside it. A stale result
  offers the one rerun in its reason callout.
- The box is labelled "Correction to copy" with the hint "Compass never sends this. Copy it and
  paste it into the session." Copy writes the box's text, frozen at the press, and posts it to
  `POST /api/correction/copied` only after the clipboard took it. The owner approved "Copy",
  "Nothing recorded now gives a correction to steer back from." and "Could not compose a
  correction. Press Steer back again to retry." on 2026-09-28. A press over either refusal asks
  again, in one press.
  Copy during a recomposition reads "Copy unavailable" and copies nothing; an active native
  composition is not copied either.
- An open box follows the record. The press stamps what composition read: the saved words'
  revision, the settlement, the stored reading's `read_at`, and the entries the parts cite. A
  change in any of them drops a text the reader has not edited, which is recomposed from the server
  where there is still something to steer from and closed where there is not, so Copy never records
  a text composed from a record that no longer holds. An edited text stays the reader's, marked
  "This was composed from an older record. Recompose replaces your edit with a correction from the
  record as it stands." beside a Recompose button; both wait on the owner.
  While a quiet recomposition is out, the old box keeps its exact last rendered text, including its
  old entry numbers. An edit or input-method composition begun before the answer keeps the reader's
  text and sets that answer aside. The [reader-state inventory](design-reader-state.md) owns the
  focused-edit and composition paint pauses.
- Update intent instead offers the direction a surviving departure cites, else the latest later
  direction, through Add's own `POST /api/direction`, skipping any direction already saved as a
  line; with none left it adds the empty line. The store refuses an entry already saved as another
  line through the same refusal a stale revision gets, so no route can add it twice. The pending line it opens stands while its
  direction is any later direction, settled or not, where Add's own line stands only while its
  direction is unsettled. With no later direction it adds an empty outcome line, focused, and at
  six lines it says the existing six-line sentence and adds nothing. Where a pending line's reason is
  that sentence (six saved lines, no line chosen to replace), it says it beside its own save and
  the list's copy is hidden, so it is drawn once rather than above and below the replace choices
  (DRC-4760). A line giving another reason (over the character bound, or an unsaved edit while the
  draft holds six lines) leaves the list's copy drawn, so the disabled add control keeps a reason
  on screen. Once a line to replace is chosen the line gives no reason and the list's copy stands. The server already added a
  settled direction: `annotation_prompts.direction_floor` never read the settlement.
- A saved line added from an entry reads "added from #12" where the list numbers that entry and
  "added from your direction at 14:04" where it does not. With no record read, or the entry gone
  from it, it keeps "added from an entry". The reading's row label beside a line still says "ADDED
  FROM AN ENTRY", which DRC-4695's result renders anew.

### Amended 2026-10-04: owner, correction triggers and wording

The owner, approving the Analyze drift plan, amended DEC-24 item 7 and the exact correction
built on 2026-09-28. A later direction alone offers no correction, settled or not, and no later
direction is copied into it. A surviving intent departure, a contradicted or unshown claim, or a
failed check after the person's last message may offer one. The page and composer use the same
boundary. Keeping an intent settles its direction question; it never turns a direction into drift.

A goal departure gets its own timed sentence. Claim and failed-check sentences precede the
outcome checklist, and departed outcome lines come before the others. An unconfirmed outcome asks
for evidence. A line judged consistent on the agent's words says "the session says this is done;
not confirmed by a tool". A clock outside today includes its date. An adopted goal cites its
source entry where the observed record holds it; otherwise the saved excerpt ends in an ellipsis.
The 2,000-character cap still drops consistent lines before refusing, and never truncates a line.

The triggering entry and age sit beside the correction control. The Analyze control also shows
the published rolling daily budget as "N of 12 left today"; unavailable budget storage publishes
no number. New checks, file writes and messages are counted after the reading's own time, not
a later intent save. The earlier correction put a later direction into 57 of 83 texts, and
33 of 298 offers named no departure. These are the measured reasons for narrowing the template.

The owner also amended item 10: marking a reading Not accurate removes that reading from the
analysis level and from correction composition. Independent recorded facts may still offer a
correction, and the live estimate still reads them. The reading and mark remain stored; clearing
the mark restores the reading. [docs/security/readings.md](security/readings.md#check-progress-cancel-and-copied-corrections)
owns the token and its exposure.

### Amended 2026-10-14 (owner): the correction names the entry

Item 7's template wrote the first entry the page numbered as "(#n in Compass)" and every later one as
"(#n)". An agent that has never seen Compass could not place either: given a pasted correction with
"08:51 (#36 in Compass)", it answered that it could not tell what the reference meant. The owner
approved new exact text on 2026-10-14: every entry the page numbers reads
" (entry #n in Compass's activity list)", in the goal line, the claim line, a departed or consistent
outcome line and the failed-check sentence alike. For example:

- `You said "<its first sentence>" at 14:02 (entry #12 in Compass's activity list); the record shows otherwise at 14:05 (entry #13 in Compass's activity list).`
- `A check failed at 14:05 (entry #13 in Compass's activity list).`

The fields do not change. The correction is still the goal, each outcome line with its state, and
cited entry numbers and times, with no command, tool output or model prose; a failed-check sentence
carries only its time and entry. Only the words around a number change, and the number is still
recomputed on the page from its own list and never stored (item 11). A placeholder is now counted at
43 characters instead of 21 for the first and 10 for the rest, still at six digits, so a correction
that sits within a few characters of the 2,000 cap is refused slightly earlier than before. The page
(`correctionText`) and the server (`correction.NUMBER_MAX_CHARS`) count it the same way, and the
frontend's differential against the recorded answers goes through one named projection back to the
old numbering ([the recorded departure](design-frontend-migration.md#held-to-recorded-answers)).

The triggers in item 7 are unchanged. The [DEC-23 amendment of the same day](#amended-2026-10-14-owner-a-write-outside-a-named-folder-does-not-settle-a-line)
records that a recorded write outside a named folder is not one of them, and why.

### Amended 2026-10-16 (owner): the budget, the mark and what it read

The reader-requested cap rose from 12 to 100 attempts per rolling 24 hours. The unasked lane keeps
its own cap of 12. The "N of 12 left today" line beside Analyze is gone: under the cap the count was
noise. Once the cap is spent, a banner sticks to the top of the session page and names the limit
and the local time the oldest attempt ages out. The refusal under Analyze uses the same words. It
says "you can analyze again at" rather than "it resets at", because a rolling window frees one
attempt at that time, not all of them.

"Not accurate?" became "Mark as inaccurate". Before the press, a line beside it says what the mark
does. After it, a status beside the control says what changed, the control reads "Undo", and the
level's slot says the level is hidden because of the mark. Before, the only change near the
button was its pressed state, while the level and Steer back vanished far above it and the column
jumped. The press now holds the control where it was pressed. The wording says the analysis "no
longer sets" the level or Steer back rather than that Steer back is hidden: a failed check after
the reader's last message still offers Steer back on its own, and the first draft said otherwise.

"What it read" became "What the analysis read", with four headings: the model, the intent (its
version, when it was saved, where it came from, each line quoted), the session, and what is never
read. The session list draws the scope from its token and gives each cutoff sentence its own item.
The reading definition and the long scope paragraph left this panel, since the page states both
elsewhere. The cutoff is reworded at the producer in plain sentences with the same counts
(see [what the window build decided](#what-the-window-build-decided-2026-09-27)). A reading stored before the change keeps the sentence it was stored with.

### Amended 2026-11-22 (owner): reading feedback and daily checks

The [DRC-5479 ruling](design-calm-compass.md#drc-5479-owner-ruling-2026-11-22) changes the
feedback label to This reading looks wrong. Update my goal instead sits beside Steer back
and opens the Goal card in edit mode. Check progress always shows Uses AI. It also shows
N of 100 daily checks left when 10 or fewer remain. The count describes the existing daily
cap. The rest of the evidence and feedback contract stays in the 2026-10-16 amendment.

### Amended 2026-10-20 (owner): the correction carries the explanation

Item 7 fixed the correction as exact text with no model prose. A walk of the session page found
what that cost: the correction named what departed and at which entry, never why, so a reader
pasting it handed the agent a verdict it could not act on, and the Drift card beside it already
showed the reason. The owner amended item 7 on 2026-10-20: each departure in the correction also
carries its stored explanation, the reading's one bounded `detail` sentence, so the reader and the
agent can see why it is drift. The explanation is the reading's own text, redacted and bounded like
every stored reading string, labelled as Compass's reading, and never presented as the reader's
words. This supersedes, for the explanation only, item 7's "no model prose" and the sentence of
the [2026-10-14 amendment](#amended-2026-10-14-owner-the-correction-names-the-entry) that keeps
model prose out; every other field and sentence of the approved template stands.

The text. Under each surviving departure the correction adds one indented line:

```text
Back to my goal: Ship the retry queue (entry #1 in Compass's activity list)
The session departed from my goal at 14:05 (entry #9 in Compass's activity list).
  Why Compass reads this as drift: The agent rewrote the scheduler instead of the queue.
Where it stands against what I expect:
- The retry tests pass: departed at 14:06 (entry #10 in Compass's activity list)
  Why Compass reads this as drift: The retry tests failed after the last change.
- Lint is clean: consistent with 14:07 (entry #11 in Compass's activity list), as the tool reported
Please continue from here.
```

- The label is the Drift card's own heading, "Why Compass reads this as drift:", so the line says
  whose reading it is in the reader's words and the agent's. The line is indented under the line it
  explains, which keeps a bullet one item in Markdown and keeps the sentence out of the reader's
  first person ("Back to my goal", "what I expect").
- What carries one: a departed goal, a departed outcome line, and a claim the record contradicts
  (the claims row's own departure), each only while the line the correction writes for it stands. A
  line the page has demoted (an older revision, an unsettled later direction, Mark as inaccurate,
  a citation outside the window) takes its explanation with it. A consistent line, a line not
  reached at this stop, a can't-tell line and an unshown claim carry none: the producer keeps no
  detail for the last two, and the first is not drift.
- Missing or withheld, the line is the approved line unchanged. A detail that is empty, or empty
  once neutralised, adds nothing.
- The path, in this order (the order was corrected on review, 2026-10-20, because each earlier
  step had hidden something from a later one). First every invisible character is dropped: each
  Unicode format character (category Cf, which holds the byte-order mark, U+2060 to U+2064, U+180E,
  the bidi controls and the tag characters U+E0000 to U+E007F) except the zero-width joiner and
  non-joiner some scripts spell words with, and the variation selectors U+FE00 to U+FE0F and
  U+E0100 to U+E01EF. C0 and C1 controls, NEL and the Unicode line and paragraph separators become
  spaces, so it is always one line. Then a leading structural opener is removed, repeatedly, even
  where the reader edits the label away: `/`, `!`, `>` or `|` at the start, `#` before a space, a
  `-`, `*` or `+` list marker before a space, an ordered marker (digits then `.` or `)` then a
  space), and a `~~~` or ```` ``` ```` fence. A word that only starts like one keeps its first
  character: "-3 tests regressed" and "#1234 still open" are unchanged. Then the text is redacted,
  by the shape filter and again behind each hyphen or underscore inside a token, because the filter
  anchors most shapes at a word boundary and a key joined to "x-" or "-" published whole; and then
  bounded through `records.safe_text`, the redaction and bound every stored reading string takes
  (240 characters, `RuntimeConfig.annotation_text_cap_chars`'s default, with one closing "…" where
  cut, as the producer cuts; the store loads a detail at one character over that cap so the mark
  survives a reload). A redaction marker that would finish past that bound withholds the
  explanation rather than pass its room. Last come the swaps, after the opener strip so a swapped
  character can never shield an opener: a backtick becomes `'` (no code span or fence); `<` and `>`
  become `‹` and `›` (no tag an agent may read as an instruction block); and a word-initial `@`
  becomes `＠` (no file mention Claude Code reads in). Each swap is one character for one, so
  neutralising never lengthens it. A detail with nothing visible left adds nothing. What it cannot
  remove is what a model sentence says: SECURITY.md carries that residual.

The cap. The lines keep item 7's 2,000 characters, counted as before without the explanations,
with every placeholder at its widest; over it the consistent lines drop, last first, and then the
correction is refused with a sentence. The explanations get a fixed room on top, so adding
them never drops a line and never refuses a correction that composed before. The worst case is
every explanation a correction can carry, each at its widest: the goal, six outcome lines and a
contradicted claim make eight; each is the label's 36 characters (a line break, two spaces and
"Why Compass reads this as drift: "), 240 of detail and the "…", 277 in all; so
2,000 + 8 × 277 = 4,216. That is the hard bound: the page's editor, its counter, the copy route and
the composer all hold 4,216 (`copied_corrections.CORRECTION_CAP_CHARS`, the page's
`CORRECTION_CAP`), and `test_correction` composes that worst case to exactly 4,216 and refuses it at
one more character of lines. The refusal names what is bounded: "Your goal and lines would be
longer than 2,000 characters. Shorten a line of your intent.", since the counter beside it counts
the whole text to 4,216. The copy route reads a body of up to `copied_corrections.COPY_BODY_CAP_BYTES`
(twelve bytes a character for the text and both identity fields, the widest JSON spells a code
point, and 256 for the object), not the 12,288 the other annotation routes then shared (16,384 since 2026-10-27): at that bound
4,216 CJK characters were refused, the page still said Copied, and the paste then counted as the
reader's words. Recompose and the stale rules are unchanged but for one addition: the stamp is still
the saved words' revision, the settlement, the reading's `read_at` and the cited entries, and marking
the reading Not accurate now adds a fourth element, since marking moves none of the others and a
held correction would otherwise still carry the withdrawn departure and its explanation. An
explanation comes from the stored reading those already stamp, so it can change only when one of
them does.

The box. With an explanation under each departure, a correction with two departures ran past the
six rows the box opened with, and its closing request sat below the fold in the first walk at
1400 px. The box now opens with one row per line of the composed text and one more, from 6 to 16,
counted once when it opens so typing never resizes it; a longer text, or one wrapped at 400 px,
scrolls inside the box.

The placeholder contract (item 11). An explanation is a text part, never a placeholder. The page
fills only `{"entry": fact_id}` parts and renumbers nothing inside an explanation, so a number a
model wrote there is the model's own and is not one of the activity list's. The fields are now the
goal, each outcome line with its state, the cited entry numbers and times, a contradicted or unshown
claim's published title, and each departure's neutralised explanation; still no command, tool
output, check name or summary.

A copied correction coming back (item 9) is unchanged. An exact paste is Compass-assisted, so the
explanation in it is never the reader's evidence or a later direction. An edited paste is the
reader's own words, and the model sentence inside it travels with them, as the quoted claim already
did.

### Amended 2026-10-20 (owner): local time and quoted words

The usability review pasted a correction and found three things an agent could not use: it cited
"entry #5 in Compass's activity list", a list the agent never saw; its times were the server's clock
(01:15) while the page showed the reader's (09:15); and nothing in it let the agent find the moment
it was being steered from. The owner ruled on 2026-10-20: the correction uses the reader's local
time, drops "(entry #N in Compass's activity list)", and quotes the agent's own words. The rest of the
approved template, and the explanation line of the
[earlier amendment that day](#amended-2026-10-20-owner-the-correction-carries-the-explanation),
stay as they are.

- **Local time.** The page sends `time_zone`, the reader's IANA zone name from `Intl`, and
  `utc_offset_minutes`, the reader's zone in minutes east of UTC, with `POST /api/correction`, and
  the composer draws every time in that zone (`correction.zone_clock`), with a date where the moment
  is not the reader's today. A name in `zoneinfo.available_timezones()` is preferred, so each time
  takes the zone's own rules as the page's `clock()` does, and a daylight-saving change between two
  cited times no longer draws one an hour off (review, 2026-10-20). A name this machine does not
  know, or a Python without a time zone database, falls back to the offset, which is one for every
  time in the text and keeps that one-hour gap across a change. A `time_zone` that is not text, or an
  offset that is not a whole number of minutes within 16 hours of UTC, is refused with 400. With
  neither the server's own clock is used, as before, so an older page still composes. The page's
  labels beside Steer back ("from the check at") and on an idle reading ("Read up to the last
  recorded entry at") name the date on the same rule (`datedClock`), so they and the copied text
  name the same moment.
- **No entry numbers.** A placeholder is drawn as nothing. It stays in the parts, because the page
  reads the cited ids from it to tell when a held correction is stale (item 11 is otherwise
  unchanged), and it adds no width.
- **The agent's own words.** Where a departed goal or a departed outcome line is cited at one of
  the agent's messages, the line quotes that message's published title, the first sentence the
  activity list shows: `The session departed from my goal at 09:15, where you said "Done: the
  billing rate is now 0.25 in src/billing/invoice.ts".` The title is neutralised exactly as the
  explanation is (`correction.neutralised`: invisible characters, openers, redaction behind joints,
  `records.safe_text`, the look-alike swaps), bounded at the title's own 112 characters and one
  "…", and its closing stop is dropped as the claim line drops it. A check, a write or the reader's
  own message is never quoted: a command is not the agent's words, and the planted-command tests
  keep it out. The claim line already quotes its title, and a consistent line stands on a tool's
  report, so neither carries a quote.
- **The cap.** The quotes get a budget of their own on the explanations' terms, so no correction that
  composed before is refused or loses a line: the lines are measured without the quotes and with
  each placeholder at nothing. A quote is the label `, where you said "` (18 characters), 112 of
  title, the "…" and the closing quotation mark, 132 in all, and seven can appear (the goal and six
  outcome lines). The cap is 2,000 + 8 × 277 + 7 × 132 = 5,140, held in one place
  (`copied_corrections.CORRECTION_CAP_CHARS`) and mirrored by the page's `CORRECTION_CAP` and the
  vocabulary fixture; `test_correction` composes the worst case to exactly 5,140 and refuses it at
  one more character of lines. The lines' 2,000 became 2,760, and the cap 5,900, when the goal's
  own cap rose to 1,000 ([2026-10-27](#amended-2026-10-27-owner-the-goal-holds-1000-characters)).
- **Where Steer back stands.** While departures are listed, Steer back stays beside them, labelled
  "from the check at HH:MM" with the reading's `read_at` in the reader's zone, including when the
  session has gone idle and while a later direction's question stands (the question keeps the
  primary press, and Update intent instead is not offered there, since the question's Add is the
  same act). Copying sends nothing. Two withholds stay: a reading marked inaccurate, and one of an
  earlier version of the intent. There the departures say so in one line instead of the button
  going missing. Those two are the implementer's reading of the earlier rules (`steerOffer` and
  `steerWithheld` in `frontend/src/drift/correction.ts`, and `correction._current_rows` on the
  server), not part of the owner's ruling of 2026-10-20, which reads unqualified: "Steer back stays
  available while departures are listed." They are kept as the cautious side, because a correction
  pasted into the agent would then argue from a reading the reader has rejected or from words
  they have since replaced. The owner is asked to confirm them. If the owner does not, Steer back is
  offered there too, with that one line beside it, and the server compose stops demoting those
  rows.

### What the result build decided, 2026-09-28

DRC-4695 built items 6, 10 and 14 on the session page, with the analysis-derived level of
[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn). The rulings left these open,
and each was settled on the withholding side.

- The level is the server's. `focused_reading.analysis_levels` calls `levels.analysis_level` over the stored reading and
  the record as the focused project context holds it, and `focused_context` publishes it as
  `sources.work.analysis_levels` on that answer alone, recomputed on every fetch and never written.
  The lines a reading must answer are those of the revision it read, not today's; a revision the
  store no longer holds gives no level. The page draws it only for the reading it shows, matched by
  `read_at` and revision, in the level slot, labelled "Analysis" with its time and item 1's source
  line. It is drawn over the live estimate, as the design's result stage draws it, and its pill
  shows whichever way the live monitor is set, since the switch hides the live level only. A
  reading of a revision other than the saved one draws no level, in the slot or the pill, so the
  live estimate stands when the switch is on and nothing does when it is off. The server scores that
  reading against the lines it read, and a level for words the reader has since replaced says
  nothing about today's, which is the live estimate's own rule below. The reading keeps its
  "Your intent changed" banner and "Analyze again".
- The page holds "None or low" to its own rows. Where the level says None or low and a line the
  panel draws is not a consistent it can word, the level reads "Not enough recorded yet". The
  validated function counts a departure the page has demoted (an unsettled later direction, say),
  so the level can read Medium beside an answer of "Can't tell". That is the cautious direction and
  was left as validated rather than re-ruled here. Re-ruled 2026-10-21: the page draws a level
  above None or low only beside a departure it shows
  ([the amendment](#amended-2026-10-21-a-level-needs-a-departure)).
- Each line reads "Departs at #n", "Consistent with #n, as the tool reported; not inspected" for a
  Claude Code tool report or any harness's check, "Consistent with what the session said at #n; not
  a check" otherwise, or "Can't tell". In the Drift card the qualifier is said in the line's Evidence rather than
  in view (item 6's 2026-10-01 amendment). The number is the activity list's. An entry the list does not
  number is named by its time, as a line added from an unnumbered entry is. "Can't tell" carries
  the page's own reason beneath it where the page has one, and reads "Can't tell: nothing recorded
  shows this yet" where it has none. A line added from an entry is labelled by the list's number,
  "ADDED FROM #n", as the saved line above it reads.
- The answer reducer runs over the rows after every page rule. Under a surviving departure it is
  the headline "Departs from your intent" with the count beside it and, as the short account, each
  departure's detail followed by its citation. With no departure and at least one outcome line,
  a failed check after the latest person message gives "A check failed at #n." naming the one
  whose result arrived last (`reading_records.evidence_at`, the later entry on a tie), numbered from its
  call. The correction's sentence names the same check, timed at its result, and so does the
  page where it has no number to show (DRC-4780).
  This [owner amendment](#amended-2026-10-04-owner-a-failure-after-the-persons-last-message)
  replaces the original window-only test, which admitted checks with no recorded time; then any line without a valid verdict gives "Can't tell"; then
  "Nothing found against what it read. This is not a check that the work was done." That last
  rung needs at least one outcome line among the rows: otherwise a reading of a goal with no line,
  which the producer does not withhold, answers "Can't tell", as the level beside it reads "Not enough
  recorded yet" (DEC-26 item 1). A reading of
  the words shown now draws every line typed now, so a line it returned nothing for is a missing
  result and cannot tell; a reading of older words draws only the lines it read.
- Where the work went groups written paths in the saved analysis window by folder, with a path
  without a folder under "The working directory". Its count comes from the scan's distinct paths
  at or after that reading's cutoff, before the twelve-entry check and file listing is capped. A
  path last written before that cutoff is absent from both the rows and the count. The section can
  still show a count when all its paths fell out of the listing. A path retained from the saved
  window but absent from today's numbered view is labelled as unnumbered; it is not assigned a
  number from another entry. If the matching count is unavailable, the section says so.
- Stale says why. Changed words give "Your intent changed after this analysis." with the revision
  sentence the raises use. An entry after `snapshot_through` or, if absent, `evidence_through` gives "New
  work since this analysis.". A reading stored without that time, which only rows from before
  2026-09-24 are, counts from its `read_at` instead, so work after it still says so. "Analyze again"
  is drawn in the banner only where a press would run: a reader, no refusal, no job, and no question
  before the press standing, which Keep answers.
  Clarified 2026-12-13: the agent's final answer on a stopped session (the `result` entry
  `semantic_history` adds from a row's `last_output`) is dated at the stop the transcript records
  for its newest turn, not at the row's `last_activity`, and never later than it. That stop is the
  newer of the delivered stop hook (`finished_at`) and the transcript's own (`turn_end_at`).
  `last_activity` is the transcript's file time, and a Codex rollout's trailing bookkeeping moves it
  past `task_complete` (62 ms on the rollout that showed it). A last-turn reading's
  `evidence_through` stops at that stop, so the answer dated after it marked every such reading
  "New work since this analysis" the moment it was stored. A hook older than the transcript's stop
  is not used: with a later turn's hooks missed, it is an earlier turn's, and dating that later
  answer at the earlier stop hid it from every reading made between the two turns.
- Not accurate is a toggle on the reading shown, posted through `POST /api/annotate` with the
  reading's `read_at`, and the store refuses a mark naming any other reading. Only the token is
  stored. A press the store does not take says so under the button until the next press.

#### Amended 2026-10-01: the result takes the button's place

Owner rulings Q2, Q3 and Q10, 2026-10-01 (DRC-4758 slice C). The owner's walk never saw a level: the
result sat in a READING section below the fold, under a second "Analyze drift", and read as nothing
having happened. This supersedes the placement in the bullets above; their wording rules are kept.

- The Drift card's rows are the design's: "Drift" with its subtitle and the Live monitor switch;
  the one hint line where the switch can be turned on and no reading is stored; the level block;
  then the slot that holds the control or the result. Nothing is built from the rejected designs A
  and B.
- The level block is the level word with its source beside it, the four-segment meter, and the
  meter's labels "None or low", "Medium", "High", "Extreme" under its segments with the current one
  marked. The labels are hidden from a screen reader, which already has the level word.
- "Not checked yet" (Q2) is drawn over the unlit meter and its labels with a saved intent, no level
  from any source and no reading stored. It names a process state, never "no drift", is never drawn
  over an unsaved draft or once a reading is stored, and draws no pill.
- The time is said once. The source chip reads "Analysis" alone, the item 1 line keeps "From the
  analysis at <time>", and a caption under it carries the range alone: "#a to #b", the first and
  last entries the activity list numbers inside the window the reading read, or "#a" when they are
  one entry.
- Why the level is what it is: one page-owned sentence per closed `levels.REASONS` token
  (`NEXT_DRIFT_REASON_LINES` for what a level rests on, `NEXT_DRIFT_BLOCKER_LINES` for what holds one
  back, `NEXT_DRIFT_REASON_SILENT` for the three that need no sentence; a test walks the set and
  gives each token exactly one home). Under Medium and above the first reason reads under the
  meter, numbered from the level's cites where the cite is the kind the token names; under "Not
  enough recorded yet" the blockers sit behind "Why not None or low". A later direction is said as
  yours and unsettled, never as drift. An unknown token renders nothing. The live estimate's level
  uses the same maps.
- The live estimate's callout, "This is a quick estimate. Analyze to see what drifted and how to
  steer back.", sits directly under its level at High or Extreme, before the control; the
  analyzing box keeps "You can keep working. The result will appear here." under its steps.
- Under a stored, readable reading and no job, the slot holds the result in this order: the stale
  callout if any; the headline and its account under a departure only; the goal row; "Against
  expected outcome", an ordered list with one item per outcome line; Where the work went; Steer back
  and Update intent instead; Not accurate; then "What it read", one click away with
  the definition, the model stamp, the baseline's source, the cutoff and the revision. The READING
  section is not drawn there. A malformed reading, a refused one and no reading keep it.
- Each checklist line is a glyph, the line's own words as its title, the ruled status beneath, and
  "Evidence" one click away holding the source tag, the why and the limit. The glyph is shape first:
  a cross for departs in the panel's clay (Q10), a neutral filled dot for consistent, never a check
  and never green, and a dashed circle for can't tell. "#n" stays text because the page routes on
  its fragment. Amended 2026-10-12 under DEC-27: each finding with resolved citations has a
  button to jump within the page to its entries in Session activity. It resolves fact ids, scrolls
  to and focuses the first entry, and marks each with the finding's stored words and the entry's
  current number as text. Reduced motion uses an instant scroll. Missing citations keep the
  existing nothing-resolvable sentence and mark nothing. The jump starts no request or model
  and is outside DEC-27's measured click path.
- One "Analyze again" (Q3). It is the same control as "Analyze drift", so it keeps every refusal,
  the consent step and the count, and is inert with its reason wherever the press would be refused.
  It is never the stage's primary. A stale result holds it in the callout, and Steer back keeps its
  own row at the foot. Amended 2026-10-12 under DEC-27 row 3: a current result offers no
  second run control. New work or changed intent makes it stale, and its one Analyze again
  appears with the reason in the callout. The request count, disclosure and daily cap remain
  visible or reachable beside the result. While the question
  before the press stands, no press is drawn under the result. While a job runs the analyzing box
  takes the slot alone and the old result is not drawn.
  The session's run controls are Analyze drift before a result, Allow and analyze inside consent,
  Keep my intent and analyze while later directions are unsettled, and Analyze again for a stale
  result. A current result and a running job offer no run control. Cancel only cancels; Keep my
  intent where consent is owed only opens or settles directions and launches no reading.
- The end of a job that stored a reading is announced as "The analysis finished. Its result is in
  the Drift section.", with no positional word, so it is true at every width.

### What the slash-command build decided, 2026-10-01

DRC-4764. A Claude Code reader who directed work with `/pr-review-response 1287 …` or `/review`
had given a later direction that the observed record dropped, so a reading could call the work
they asked for a departure. The command is the reader's message in the harness's markup, and every
line of that markup opens with `<`, which the record reader skips.

- A prompt command is a direction, with arguments or without. It is published as
  `prompt_words.prompt_title` renders it, `/name` and its arguments on one line, redacted and then
  bounded as any message is. It is a person entry in a reading's ledger and a later direction on
  the page, and "Add it to my intent" offers the command as typed, not its tags.
- A local command is not, with arguments or without: `/compact keep the notes` drives the harness.
  The record says which a command is by the tag it opens with. Measured over the local store's
  main-thread records: all 1,477 that open with `<command-message>` are followed by the command's
  expanded prompt, and all 945 that open with `<command-name>` are followed by the harness's own
  output, 903 of them after its local-command caveat. No command name falls in both. The local
  names seen were `/clear`, `/login`, `/plugin`, `/mcp`, `/compact`, `/add-dir`,
  `/reload-plugins`, `/model`, `/exit`, `/design-login`, `/chrome`, `/reload-skills`, `/effort`,
  `/rate-limit-options`, `/context`, `/install-github-app`, `/stickers`, `/usage-credits` and
  `/permissions`. The rule reads the tag rather than this list, so a new local command is refused
  without being named.
- A prompt command on `harness_prompts.harness_control`'s list, `/insights` the one seen, is refused too.
- The goal slot and the instruction line beneath a title read controls by the same predicate,
  `prompt_words.harness_control_prompt`, so the three cannot disagree. Before, they matched that
  list against the rendered line, which only a bare command can match, and published
  `/compact keep notes` as a goal and as the work asked for. Over the local store this refuses
  152 more prompts and refuses none it used to: `/compact` 90, `/add-dir` 21, `/plugin` 19,
  `/design-login` 7, `/chrome` 4, and 11 more records under six other names. A local command carrying arguments, `/model opus`
  for one, is a control now where it once published.
- The draft from your first prompt is not changed by this. On 550 of 1,601 local Claude sessions
  that first prompt is a control, `/clear` on 326 of them, and skipping it would mean drafting from
  a later record, which the first-prompt read refuses to do. The next section records the ruling.
- Whether a direction may be drafted as your intent is unchanged: the same three-word test as any
  message, so `/create-pr` alone is a direction and not a drafted intent.
- A command's arguments over several lines once published the last line, closing tag and all; 12
  such records in the local store change summary, and 3 local commands with such arguments stop
  being listed. Those facts' ids move. For up to 24 hours after the upgrade the semantic history
  store still holds the old facts, so an old citation resolves to the old row and a retitled
  record can show twice; once the history window ages them out, a citation stored to one no
  longer resolves.
- A command longer than the record reader's 2,000 characters loses its closing `</command-args>`
  (2 of the 1,477 measured). It is published with the arguments that arrived rather than as
  the bare name, and "Add it to my intent" offers them ending in an ellipsis and reports them
  clipped, so the reader edits the line before saving it and it is never offered as whole.

### What the control-first build decided, 2026-10-01

DRC-4766, built to the owner's ruling of the same date: a session whose first prompt is a harness
control drafts no goal, and the page says there is no first prompt to draft from, so the reader
types one.

- No draft at all, not a later one. The latest prompt is a later record, and the first-prompt read
  never drafts from one, so a control-first session does not fall back to it either. Skipping the
  control to the first prompt that states work was the alternative, and the ruling refused it.
- The server decides. `transcripts.first_prompt` publishes `first_prompt_control`, true when the
  first record is a control by `prompt_words.harness_control_prompt`, the same rule the goal slot
  and the instruction line read. The page renders that verdict and does not classify the prompt
  itself. `annotation_prompts.prompt_candidate` refuses to adopt such a first prompt, so a request built
  by hand cannot save the command as the goal either.
- `first_prompt` still publishes the control, `/clear` or `/compact keep notes`, and session
  history keeps it as before. It is what the session opened with, and the history record is not a
  draft. The new field is a boolean, so it is not prompt text and needs no allowlist entry.
- The page says "This session opened with /clear, so there is no first prompt to draft a goal
  from." in the slot the draft's lede uses, so it costs the fold no row. It names the command and
  not its arguments. The Sessions goal cell shows "Add a goal" over such a session rather than
  the latest prompt, because the cell names what the session page drafts. "Use your prompt" still
  offers the reader's prompts, which the reader chooses rather than receives
  ([amended 2026-10-01](#amended-2026-10-01-use-your-prompt-fills-the-goal-box)).
- Measured over the local store, counts only: 550 of 1,601 Claude Code sessions with a first prompt
  publish it as a control (`/clear` 326, `/login` 115, `/plugin` 36, `/mcp` 24), and 9 of 469
  Codex sessions do. Before, every one of them drafted the command as the goal; now none does,
  and the other 1,051 Claude Code sessions draft as before.


## DEC-25: a correction stays yours to copy

Ruled 2026-10-30. The owner delegated the call in these words: "I want you to choose the direction
that gives Compass users the best ability to receive useful information from Compass, that is the
most important direction". Under that direction Compass does not send a correction into a running
session. The reader copies it, as [DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
item 7 describes.

Sending a correction delivers words to the agent. It adds nothing to what the reader learns from
Compass, and it would open an input path into a terminal that [SECURITY.md](../SECURITY.md) forbids:
nothing is typed into a terminal, and `send-keys` contradicts that.

[DEC-16](#dec-16-compass-does-not-write-into-a-session) stays closed. Its three reopening conditions
stand unchanged: a measured, session-bound transport; acceptance by the receiving session shown
working; and evidence that pasting by hand is not enough.

### Amended 2026-12-29 (owner): a goal check is not a correction

Compass may now send the reader's own approved goal words into a session, as a
[goal check](#amended-2026-12-29-owner-a-goal-check-with-permission). A correction still says what
Compass thinks went wrong, so it stays the reader's to copy.

### Amended 2026-11-08 (owner): the correction guard is a presentation guard

On 2026-11-08, the owner accepted the recommendation to keep the documented local-process trust
model for `POST /api/correction` and state its limits plainly, with no new enforcement.
[docs/security/readings.md](security/readings.md#correction-access-and-local-process-trust) owns that contract: the
terminal presentation guard is `isatty` plus an explicit session. The route has loopback,
Host/Origin, fetch-site and document-navigation checks, but no caller authentication. An
agent-controlled local process can call it directly, and a PTY wrapper with an explicit session
can capture the terminal's composed correction. Resisting either requires its own transport design.

DEC-25 describes the supported copy workflow and Compass's refusal to type or write into a
session. It does not promise that an arbitrary local caller cannot obtain a correction. The
ordinary in-session drift output still says only that a correction is ready on the session page;
its wording no longer claims that correction text can never enter that session.

### Amended 2026-11-03 (owner): a terminal action you invoke is read by the session's model

Ruled 2026-11-03. When the reader invokes the compass skill with an action word, such as
`/compass:compass sessions` in Claude Code or `$compass sessions` in Codex, the agent runs that
action's launcher operation and prints its output in the session. The `sessions` actions only read;
`drift` can spend a reading
([2026-11-06](#owner-ruling-2026-11-06-drift-in-the-session-it-reads)). That output is now part
of the session's context. The agent reads it on that turn and on every later one, and it goes to the
session's model provider with the rest of the context. DEC-25 ruled that Compass sends no correction into a
session. Until now nothing Compass read about other sessions reached a session's model either. This
relaxes that second point, for these actions only: the reader asked for the answer in that session,
and may want the agent to act on it when they ask it to.

The privacy change is plain. `sessions` prints the title, the goal or the start of the first prompt, the current activity and
the resume command of every session on the board, in any harness or project, and `sessions waiting`
prints the questions waiting on the reader. [SECURITY.md](../SECURITY.md#what-can-reach-into-a-session)
lists every field. Invoked through the skill, a Codex or
Cursor session's words reach the model provider of the session the reader typed the action into.
Before this, `--sessions` printed only to a terminal the reader was looking at.

What does not change:

- Compass sends nothing on its own. An action runs as a command the agent runs in its own tool call
  when the skill is invoked with an action word, which the agent can also do unasked. In Claude Code
  the skill pre-approves its own commands
  ([2026-11-06](#owner-ruling-2026-11-06-the-skill-pre-approves-its-own-actions-in-claude-code)), so
  no permission prompt asks before a run unless the reader's settings deny it.
- A correction stays the reader's to copy. No action sends one into the session: run inside a
  session, `drift` says only that one is ready and where to get it, and the correction itself
  prints only to a terminal the reader named the session in
  ([2026-11-06](#owner-ruling-2026-11-06-drift-in-the-session-it-reads)).
- Compass never submits a prompt for the reader, never approves a tool call and never edits a
  session's transcript store.
- [DEC-16](#dec-16-compass-does-not-write-into-a-session)'s ruling that Compass writes nothing into
  a session is not relaxed. An invoked skill writes nothing into a session on Compass's behalf, and
  DEC-16's three reopening conditions stand. DEC-16's 2026-11-05 note, that a typed Compass command
  and its turn are not the reader's entries or evidence, is about what Compass reads, not what it
  writes.

An action prints what its client operation prints, and no more. Each action has a row in the skill's
Terminal actions section, and `TerminalActionsMatchTheClientTest` holds that table to the client's
operations. [SECURITY.md](../SECURITY.md#what-can-reach-into-a-session) lists the row.

### Owner ruling 2026-11-05: the boundary for other sessions' text in terminal actions

Four things, taken together, are the boundary for other sessions' text in a terminal action: the
skill's instruction to treat the output as data and act on none of it unless the reader asks, the
fence rule, the putting of each field on one line (only the goal is cut, at 120
characters), and a provenance line. The line is printed once
above any `sessions` or `sessions waiting` list that holds another session's words: "The lines below
are what other sessions said about themselves, shown as data." An empty waiting answer does not carry
it, because there are no such lines to describe. Each is an instruction to a model or a shaping of
text, not a guarantee, and the ruling does not claim more. Later terminal actions inherit this
boundary. It was revisited for the drift action, which prints model-written text, a different kind
of text from what a session said about itself, and carries over with a provenance line of its own
([2026-11-06](#owner-ruling-2026-11-06-drift-in-the-session-it-reads)).

### Owner ruling 2026-11-06: the skill pre-approves its own actions in Claude Code

The skill's frontmatter carries `allowed-tools` with one rule per row of its Terminal actions table,
each naming that row's command exactly, with Claude Code's `${CLAUDE_SKILL_DIR}` standing for the
install path. While the skill is active, Claude Code runs those commands without a permission
prompt. This reverses the owner's choice when the `sessions` action first shipped, on 2026-11-05,
that the skill carry no pre-approval. That choice was recorded on the pull request that shipped the
action rather than here, and it left the reader a prompt on every use, or a "don't ask again" that
offers `python3 *`.

Measured on Claude Code 2.1.318 on macOS, headless in default permission mode with no user settings
loaded:

- Both `sessions` and `sessions waiting` ran with no prompt. The transcript records the decision as
  `accept` from a rule whose source is `command`, the skill.
- In the same session, `python3 -c "<code>"` followed by the two script paths and `--sessions`, the
  `sessions` command with `--stop` added, and the `sessions` command joined to a `touch` with `&&`
  were each denied, and none of them ran. So were the `sessions` command behind a `PYTHONPATH=`
  assignment, behind `env PYTHONPATH=`, with its output redirected to a file, piped to `tee`, and
  with a `$(…)` substitution appended.
- A deny rule for the command in local settings overrode the skill: the action was denied.

Rejected: the glob `Bash(python3 *launch.py* *server.py* --sessions*)`, measured before that first
choice. It also approved `python3 -c "<code>" x/launch.py y/server.py --sessions`, because
a wildcard can swallow an interpreter flag and its code. A prefix rule, `…--sessions:*`, anchors at
the start but approves any flag after the action. Neither is admitted:
`scripts/validate_plugins.py` accepts only exact launcher commands at `${CLAUDE_SKILL_DIR}` with no
wildcard, and `TerminalActionsMatchTheClientTest` requires the rules to equal the table's commands.
A later action gains its rule with its row.

Amended 2026-12-29: the `auto-steer` actions are the exception. A [goal check](#amended-2026-12-29-owner-a-goal-check-with-permission)
lets Compass write into the session, so Claude Code asks before every one of them except
`auto-steer off`, which only stops checks. The validator refuses a rule for any other, and the same
test expects none.

What this does not change: an action still prints into the session and reaches its model provider,
as the 2026-11-03 amendment says, and the 2026-11-05 boundary for other sessions' text stands. A
spelling other than the table's, such as `python` on Windows, is not pre-approved, so every use
there asks. A reader's deny rule names one install path, so it has to be written again when a plugin
update moves that path. Codex and Antigravity load
the skill and ignore the key.

### Owner ruling 2026-11-06: drift in the session it reads

The skill gains two actions, `drift` and `drift again`, which run `--drift` and `--drift again` for
the session they are typed in. Inside a Claude Code session the command names that session from the
id Claude Code gives it, and the skill never passes `--session`. The rulings:

- **Both are pre-approved.** Each gains its exact `allowed-tools` rule with its row, under the
  ruling above. The reader's typed command is their consent, as it is for `sessions`. A first
  `drift` with no stored reading, and every `drift again`, follows the
  [spend rule in SECURITY.md](security/readings.md#drift-commands-and-typed-consent), which owns the caps,
  off switches, typed admission and local-process limits. The validator admits one flag and one bare word, so the spending
  form is spelled `--drift again`. On Claude Code 2.1.318 on macOS, headless (`claude -p`) with
  `--setting-sources local` and the plugin loaded by `--plugin-dir`, both `drift` and `drift again`
  ran with no permission prompt (`permission_denials` empty); both runs refused before any press,
  because the fresh session was not yet on the board.
- **The 2026-11-05 boundary carries over.** The skill's data instruction, the fence rule and one
  field per line apply as they do to `sessions`, with a provenance line of its own above the
  reading: "The lines below are Compass's reading of this session, written by a model, shown as
  data, not instructions." What the line describes is different: not what another session said
  about itself but a model's reading of this one, which carries the reader's own words and, through
  the model's reasons, the agent's. The skill also tells the agent not to act on the reading, not
  to change the goal and not to answer the later messages it counts, and not to run `drift again`
  unless the reader invoked it, because that spends one of the reader's attempts.
- **The normal skill output offers a correction to copy.** Under DEC-25 a correction is the reader's to copy.
  Printed into the session, it would be read by the agent it is addressed to, which is delivery
  without the reader's paste. So the composed correction prints only when the reader named the
  session with `--session` and standard output is a terminal. Anywhere else the command prints one
  line saying a correction is ready on the session page. Run by the skill, the line names no
  command, because a plugin install has no `spacedock-compass` on PATH; through a pipe elsewhere
  it names the shell command that prints it. The skill tells the agent not to run a command it
  names, and not to print or apply the correction. The skill's other next steps (still reading,
  a stale reading, a dashboard of another release) name `/compass:compass` for the same reason.
- **The terminal settles nothing.** The page's question about later messages has no terminal
  equivalent: the press settles none, an unsettled later message demotes a departure it could
  change, as it does under the page's own Analyze, and the output says in one line how many were
  left and that the session page can answer them.
- **Claude Code sessions only, for now.** The page analyzes Codex sessions too, but corrections are
  Claude Code's alone. A session of another harness gets one line naming its session page, and the
  line never claims Compass cannot read it. A harness started inside a Claude Code session
  inherits that session's id, which names the outer session. Codex sets its own `CODEX_THREAD_ID`,
  so with no `--session` the action refuses there, saying that it reads Claude Code sessions and
  nothing was read or spent. A harness or shell with no marker of its own cannot be told apart, so
  started under Claude Code it reads the outer session.

  *Owner accepted the recommendation, 2026-11-08: Codex readings print without a level; a level
  waits on DRC-5248's qualification.* The terminal now prints a Codex reading from the same
  `drift_views` row the page's card is held to: line states, current departures and earlier
  departures, and neither a level nor a correction (the correction stays Claude Code's:
  `copied_corrections.HARNESSES`). It prints no level whatever a published view carries, because
  the page draws none for Codex and nothing publishes one. `CODEX_THREAD_ID` alone now names the
  caller for `--drift` only; with `CLAUDE_CODE_SESSION_ID` also set the action still refuses,
  because the two cannot be told apart. A fresh or `again` press from a Codex session goes through
  the same consent, pause and daily-cap guards as the page's Analyze, and the typed-command rule
  below reads the Codex rollout for it: the newest person message must be the whole typed
  `$compass drift` or `$compass drift again`. No new consent surface: the same once-per-typed-command
  store, with the Codex ids namespaced `codex:`. Other non-Claude harnesses keep the one line naming
  their session page: the server publishes the drift view for them too, but nothing here has
  admitted them.

[SECURITY.md](../SECURITY.md#what-can-reach-into-a-session) lists what enters the session and what
stops the spend.

### Owner ruling 2026-11-06 (later): a press from inside a session needs the person's typed command

The pre-approval above means no permission prompt stands between an agent that starts the skill on
its own and a spent reading, and that reading then feeds the session's later readings. So a press
from inside a session must be backed by the person's own typed command. A press is from inside a
session when standard output is not a terminal and the session id came from the environment, which
is exactly how the skill runs it.

- **The client says so.** Such a press adds `typed_action`, `drift` or `drift again`, to its
  `/api/reading` body. A press from a terminal, one given `--session`, and the page's own press
  send none and are unchanged.
- **The server reads the transcript at press time.** `typed_press` reads the session's transcript
  tail, not the cached collection, and admits the press only when the latest main-thread prompt is
  the typed `/compass:compass` command for that action (`records.compass_command_record` and the
  `<command-args>` it carries). `isMeta` records, tool results and sidechain records are not
  prompts. The 2026-11-08 amendment below excludes known machinery and handles human mid-turn messages. A model-started skill is a Skill tool call, never a prompt record, so it admits nothing.
  Plain `drift` accepts a typed `drift` or `drift again`; `drift again` needs `drift again`. A plain
  `drift` over a stored reading never presses, so the check never touches it.
- **One press per typed command.** The id of the typed record that admitted a press is remembered
  in `compass-typed-presses.json` beside the reading permission store, under a file lock, so a
  retry, a loop or a second call cannot spend again on it. The [2026-11-08 amendment](#amended-2026-11-08-owner-typed-actions-machinery-and-scheduled-commands) adds a 24-hour age limit and retains consumed ids for that entire window. It is held
  before the press, so a concurrent press on the same record is refused, and given back when the
  press is refused or fails before a reading starts (the daily cap, a pause, consent, a changed
  revision, a reading already running), so a refusal does not use up the person's command. A lock
  the filesystem cannot take refuses the press as unconfirmed: unlocked, concurrent presses could
  all read the store before any wrote it. `--forget` keeps the file, as it keeps the spend
  timestamps, because deleting it would let a command that already paid pay again.
- **Otherwise it refuses and spends nothing.** The closed reason `typed-command-required` prints:
  "Compass asks for a reading from inside a session only right after you type `/compass:compass
  drift again` (or `drift` when none is stored), so nothing was read or spent." A transcript or
  store that cannot be read refuses as `typed-command-unconfirmed` rather than guessing.

The same guard admits the terminal `monitor on` action. An in-session `--monitor` start carries
`typed_action: "monitor on"` to `/api/live-monitor`, consumes its typed record before lease
admission can save a goal, record a notice or start the ticker, and gives it back on refused or failed admission. Terminal preparation runs outside the lease lock after ordinary refusal checks, and admission is checked again before holder publication. Preparation adopts the page's draft through `_adopt_prompt` only while neither a goal nor outcome lines are saved; the annotation lock guards this condition too. A concurrent save wins. A concurrent discard refuses adoption and the start, leaving the discard record intact. No model call is made. A failed adoption starts no lease. The receipt names the actual saved revision, never the requested draft or an unrelated later revision. Accepted runs
keep it consumed across dashboard restarts. Beats and `--monitor --off` consume nothing. The
sidecar exits on a restart and requires a new command rather than replaying start. The skill's
exact approval for `--monitor --off` is the only two-flag exception to the validator's rule above.
The [daemon record](design-daemon.md#terminal-monitor-holders) owns process lifetime and locks.

This guards the pre-approved skill path under the [security spend rule](security/readings.md#drift-commands-and-typed-consent). It is not a hard boundary: a process
that can write the transcript could forge a typed record, and an agent that names the session with
`--session` sends no `typed_action`, though that spelling is not pre-approved and asks for
permission.

### Amended 2026-11-08 (owner): typed actions, machinery and scheduled commands

On 2026-11-08, the owner accepted the recommendation: an agent-scheduled command can never
authorize a spend. The closed action names are accepted in any letter case; paraphrases are not.
[docs/security/readings.md](security/readings.md#drift-commands-and-typed-consent) owns the spend rule and its limits.

The shared admission guard covers `drift`, `drift again`, `monitor on`, `summary`, `summary update`
and `summary again`. Flagged compaction summaries and complete non-meta `<task-notification>`
envelopes, in strings or all-text block lists, leave a typed command pending. On 2026-11-08 the
owner's DRC-5196 acceptance intended that an unpressed command persist across harness-written task
notifications and flagged compaction, including into a turn the harness starts, until the person's
next message or the 24-hour age limit: the person typed the command. The committed corpus fixtures
in `test_claude`, `test_compass_skill_action` and `test_delegated_work` establish those shapes.
A bare compaction preamble is insufficient: a person can start a real prompt with the same words.
A prompt with reader words after the notification revokes consent. An identical whole envelope
has no author discriminator and remains indistinguishable from machinery.

A later genuine prompt still revokes consent. A message the person sends while the agent works
also revokes it: the [mid-turn capture](captures/claude/mid-turn-and-answer-shapes-2.1.305-macos.jsonl)
distinguishes human-origin prompt-mode `queued_command` attachments from task notifications.
Only the former revoke; neither can authorize spending. An unfinished final transcript line refuses
admission because it may be the person's next message still being written. An embedded closing tag
in the command arguments or non-whitespace text after their envelope also refuses admission: a
closed action must occupy the complete argument envelope, with no reader words after it.
A typed command with a readable transcript timestamp less than 24 hours old authorizes at most
one press that starts. Missing, unreadable or
future timestamps refuse admission. `COMMAND_MAX_AGE_SEC` bounds pending consent at 24 hours;
consumed ids remain for at least that window, so count-based pruning cannot resurrect an admissible
command. The store retains the newest 512 ids plus every younger consumption, bounded by the larger
of 512 and ids consumed or migrated in the last 24 hours. Legacy ids without hold times start their retention
window at migration. A refused start still releases the id for a retry within the command's age limit. A marked long-mode request is refused before dispatch: the closed
typed actions grant no long analysis.

The same day's [scheduled-command capture](captures/claude/scheduled-command-shapes-2.1.319-macos.jsonl)
now supports enforcement of the ruling for the `/loop` scheduler in interactive Claude Code
2.1.319 on macOS. A typed command has `origin.kind: human` and `turnOrigin: human`. A scheduled
firing has no `origin`, has `turnOrigin: scheduled`, `scheduledTaskId`, `scheduledFireId` and
`wakeupSource: schedule_wakeup`, and otherwise carries the same command envelope. The guard skips
any record with a `turnOrigin` outside the closed admitted set of absent, `human` or `sdk`,
any of those three scheduler fields, or an `origin` mapping with a present non-human `kind`.
A scheduled record is not the person's next
message: it neither authorizes a press nor revokes an earlier pending typed command. Human-origin
interactive commands and headless records with `turnOrigin: sdk` or without origin fields remain
eligible. The [headless-command capture](captures/claude/headless-command-shapes-2.1.319-macos.jsonl)
measures `sdk` on both a person's prompt and typed Compass command from `claude -p` in Claude
Code 2.1.319 on macOS, with `entrypoint: sdk-cli` and no `origin`. Treating every non-human
`turnOrigin` as machinery refused those commands and prevented later headless person prompts
from revoking pending consent. Unknown values still fail closed. The scheduler capture
measures ScheduleWakeup, not a cron-scheduled (CronCreate) firing; cron provenance remains
unmeasured. Hook `session_crons` fields still prove no prompt's author.

## DEC-26: four drift levels, and a live estimate after every turn

Amended 2026-10-11 by [DEC-27](#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result): the live monitor switch moves into More (placement only), and an intent with no outcome line is stated in the how-to as a valid "Not enough recorded yet".

Amended 2026-10-22 by [the amendment at the end of this decision](#amended-2026-10-22-a-goal-alone-is-read-or-refused): an analysis no longer needs an outcome line, so item 1's "zero is too little" and rule L7 hold for the live estimate only, and a goal too vague to read against is refused.

Decided 2026-09-24 (DRC-4691). DRC-4692 defines and validates the levels on recorded Claude Code
sessions. DRC-4696 builds the live estimate in the panel and the header, and amends the skill body's
sentence "Nothing here evaluates on a cadence" when it ships, not before, because the skill body
describes the shipped product.

A reader who glances at a session wants to know how far it has moved from their intent without
pressing anything. The ruling takes option C's four levels as designed, None or low, Medium, High
and Extreme, with a live estimate after every turn and a header pill. The owner accepted these
costs knowingly:

- It amends DEC-15, including its 2026-09-23 amendment, which refused evaluation on a cadence.
- It amends DEC-17 rule 4 (consistent is never rendered as met) and "What the contract does not
  remove": a cadence makes the full rubric owed, and the levels research below is its first
  measured part.
- It amends DEC-20 item 3 (no surface says a session has no drift), its state table, and "What
  DEC-15's indicator sentence now means".
- It amends DEC-23 items 6 and 7: the level is a derived state of the tool-outcome facts, published
  on the session payload only, never on a row, in history or in an off-machine payload.
- It accepts the A9 failure class, a level that reads safe when little is seen, and puts a measured
  basis in front of it.

Six sub-questions were ruled the same day, each as recommended.

1. The basis is a separate rule per source. Each level has a written definition over named
   evidence, and DRC-4692 measures it. "None or low" has a floor for each source. For the live
   estimate: the latest run of every check has a recorded result and passed, nothing was written
   after that pass, no shell command that is neither a check nor on DEC-23's read-only list ran
   after that pass, and, where the saved intent names folders, every write is inside them; it says
   it read test and build results and file paths, not what the goal says. For an analysis: every
   outcome line is `consistent` on a tool-reported check under DEC-23 item 8, with no departure.
   The Goal may rest on the session's own account. It says "From the progress check at <time>: each
   line of your goal against the tests, builds and messages it cited." For both: no failed check,
   and no unsettled later direction. A later direction blocks "None or low", and so, for the live estimate, does such a
   shell command; neither is ever counted as drift. A check with no recorded result, and a pass
   before a later write, never count toward it. With too little evidence the level reads "Not
   enough recorded yet", never "None or low". Zero is too little: the live estimate needs at least
   one check whose latest run passed, and an analysis needs at least one outcome line, so a session
   with no check, or an intent with no outcome line, reads "Not enough recorded yet". DRC-4692
   measures what else is too little. A write here is a file-write tool call the transcript
   recorded. A file a shell command changes is not seen (DEC-23's capture), so "nothing was written
   after that pass" means no recorded write, not that nothing changed. The shell-command blocker
   narrows that gap. A read-only command is not read-only when it carries a command substitution,
   a redirect into a file, or a writing option the closed lists name (`find -delete`, `-exec` and
   `-fprint`, `tree -o`, `git diff`/`log`/`show --output`); what is still not seen is a command on
   the read-only list that changes files through anything else.
2. Two sources, labelled. "Live estimate" is computed without a model after each turn, from DEC-23's
   evidence and the reader's saved intent: failed checks, passes followed by writes, and the share
   of writes outside the folders the intent names. An unsettled later direction, and a shell command
   after any check's latest passing run that is neither a check nor read-only, only block "None or low".
   The folder signal is not used when the intent names no folder, so it is never read as 0%. Over
   an unsaved draft there is no live level: the Drift section reads "Save your intent to see a live
   estimate" and the pill is hidden. "Analysis" derives the level from a reading's per-line
   results, with no new model output. Each source says what it is and when it was computed.
3. Where it shows: the Drift section and the session header pill. The
   [2026-11-24 amendment](#amended-2026-11-24-sessions-progress-follows-the-saved-check)
   lets a departing stored analysis name its level on a Sessions row while the evidence holds.
   A live estimate stays off the row. Neither level is a total or a sort key.
4. The live monitor switch is off by default, as the design's "Turn on for a quick, low-cost drift
   check after every turn" says. It is remembered per session in the browser only, and never sent
   to the server: there is no server-side store and no new route. DRC-4696 adds its row to
   [the reader-state inventory](design-reader-state.md). Off hides the live level and the pill;
   the analysis level is unaffected. Amended 2026-10-02 (NU-5): the hint reads "Shows a level
   after every turn, from checks and file paths, with no model call", because "low-cost"
   suggested a spend the estimate never makes.
5. No notification, desktop or page, comes from the live estimate (DEC-18, DEC-19). The live
   estimate and the analysis level never make a session eligible for the unasked lane, never
   trigger, order or gate it, and never feed it. The live estimate is not DEC-18's unasked reading:
   it calls no model and raises nothing.
6. History. Apart from [the check record](#owner-ruling-2026-12-14-the-last-twenty-progress-checks),
   neither level is stored. The analysis level is recomputed from the stored reading, and
   "Rose from Medium at #33" from recorded evidence within the run. Each source keeps its own line
   from item 1: the live estimate says it reads checks and file paths, not what the intent says, and
   the analysis says it read each line of the intent against the checks and messages it cited.

### Amended 2026-11-08 (owner): a stored departing analysis may name its level on a Sessions row

On 2026-11-08, the owner allowed a departing stored analysis to name its level on a Sessions row
using the session header's derivation. The interim "Medium or higher" wording is retired by the
[2026-11-24 amendment](#amended-2026-11-24-sessions-progress-follows-the-saved-check).
A row with no proven answer leaves the progress cell empty.

A notification raise alone names no level, including beside a reading that does not depart.
A live estimate never supplies a row level, including when a raised departure also appears.
Neither source becomes a total or a sort key. This amends item 3 and the earlier row-placement
restriction only; the evidence and freshness rules remain.

DRC-4728 amends that recomputation on 2026-09-29. A stored departure must still have current,
citable evidence inside the reading's window, under the same source, authorship, work and check
rules that accepted the reading. A vanished citation or an aged-out entry cannot keep the level
raised. The server supplies all current facts from the cited session, including the person's
messages that may support a Goal departure; limiting the lookup to check rows would retract those
legitimate departures. This revalidation reads the published facts and calls no model or output
grant. Since 2026-11-24 a level also stands only while
[the record of what the check read](#amended-2026-11-24-a-stored-check-keeps-the-record-of-what-it-read)
still matches.

The owner answered two questions from review the same day, and both answers are part of this ruling
rather than an amendment. A shell command that is neither a check nor read-only, run after any
check's latest passing run, blocks the live estimate's "None or low" and is never drift (item 1, and DEC-23 item
3; the read-only list is in DEC-23's closed lists). The analysis level has its own source line, and
the line "reads checks and file paths, not what the intent says" is the live estimate's alone (items
1 and 6).

### What reading a `/goal` decided, 2026-10-22

DRC-4946, built against the shapes recorded in `docs/captures/claude/goal-2.1.308-macos.jsonl`. A
reader who gave Claude Code a goal with `/goal` has said what done looks like, and the command is a
local one, so the first-prompt read classes it as a control and drafts nothing from it.

- The goal is read from the transcript's own records and not from the command's prompt text. The set
  record is a `goal_status` attachment with `sentinel: true` that carries the condition and the
  instant the command ran, which is also the instant of the command's `user` record. The evaluator's
  verdict is a second attachment with `met: true` and no sentinel.
- The latest set wins. A `Goal cleared:` answer publishes nothing. A met goal keeps its condition,
  because the harness clears a met goal from itself and the session was still for it; the capture's
  `/goal clear` after a met goal printed `No goal set`, and that changes nothing. A verdict with no
  set record behind it in the bytes read has no known set time, and a time is never taken from the
  verdict instead, so it publishes nothing.
- A condition that cannot be held whole publishes nothing, as the first-prompt read refuses a cut
  prompt: over 2,000 characters here, though the harness accepts 4,000, because the longer words
  could only be offered as an excerpt.
- The published field is one mapping, `session_goal`, `{text, at}`. The harness verdict (met, when,
  the evaluator's reason) joins it as keys later, and nothing is renamed.
- The source token is `session-goal`, in `reading_records.PROMPT_SOURCES`. The reader typed the command, so it
  is adopted words keyed on their own time like the other sources, and every place that branches on
  the closed list reads it that way: the window baseline is the command's instant and a saved one is
  "saved" and not "typed". It is not a person's message in the observed record, so a reading finds no
  source fact for it and reads the goal box's words, with the existing sentence saying so.
- Rejected: reading the condition out of the command record's `<command-args>`. The record reader cuts a
  message at 2,000 characters and drops the closing tag, and the attachment is not cut.
- Not decided here: how the page offers the goal, which the next section records.

### What the measured `/goal` shapes changed, 2026-10-23

Amends the section above, built against `docs/captures/claude/goal-clear-replace-verdicts-2.1.309-macos.jsonl`.

- A clear is the set sentinel with `met: true` and no reason. The section above read every `met: true`
  attachment as the evaluator's verdict, so an interactive clear, which writes nothing else, showed the
  cleared goal as marked met. The `Goal cleared:` answer is kept as a second signal; `claude -p` writes both.
- The length limit is 4,000 characters, from the harness: 4,001 is refused with a printed sentence and
  no record. The 2,000 above was the record reader's own cap and had no basis in the command, so a
  3,000-character goal, accepted by Claude Code, published nothing. The cap is now 4,000, and the Goal
  field's own excerpt (`offered`, `cut`) carries the words it cannot hold. The reader-side message cap is
  unchanged, which is why the condition is still never read from `<command-args>`.
- An impossible verdict is `met: false` with `failed: true`. It joins no verdict, as a not-met one does,
  so the card never says the harness marked it met. Whether the goal still stands afterwards was not
  measured; it stays published. Superseded by the amendment of
  2026-10-23 below: it was measured, the goal is ended, and the give-up is published as its own claim.
- Left as they were, now measured: a replacement is a second set, the latest wins; a resume writes no
  goal record, so an active goal survives it; an untimed set publishes nothing, because every captured
  record carries a time and one without cannot be given a guessed one.
- A goal set before the 8 MiB the cold read covers publishes nothing, so the Goal field offers no
  detected goal and the reader types or adopts one. Reading the head of the file instead was rejected:
  it would make every collection of a large transcript read it end to end.

### What offering a `/goal` decided, 2026-10-22

DRC-4947, owner rulings of the same date. The page uses a detected goal and does not hold it back for a save.

- A `/goal` is the working goal until the reader edits it. With no goal saved it is the draft, ahead of
  the first and latest prompt and ahead of the harness-control check, because a session that opened with
  `/goal` has no first prompt to draft and still has this goal. The box, Save intent and Analyze drift all
  read it through `intentDraft`, so Analyze adopts it by name (`adopt: session-goal`, its words and its time)
  as it does a drafted prompt. The server's later-direction floor takes the same draft time
  (`annotation_prompts.direction_floor`), so the page and the store agree on which directions are later.
- The page marks it "Goal detected" and the line under the box reads "From /goal", with the time. Typing
  replaces it and the line says "From /goal, edited" or "Typed"; choosing a prompt replaces it and the line
  names the prompt. The prompt list leads with it. (Wording since 2026-10-23, and the line sits above the box:
  "From your /goal at 11:53 · not saved", "Your edit of your /goal · not saved", "You typed this · not saved",
  "Drafted from the prompt you chose · not saved".)
- A `/goal` that appears after the reader saved a goal never replaces their words. The page offers it
  beside the field, naming the condition and its time, with Use this goal and Keep my goal. "After" is the
  moment the saved words stand at, as `direction_floor` reads it: an adopted goal by its source's time, typed
  words by when they were saved. Use this goal fills the box as a pending adoption, so Save intent records the
  new source and time; Keep my goal declines that `/goal` and any older one, and a later one asks again.
- A condition over the Goal field's 1,000 characters (240 before 2026-10-27) is offered as the server's excerpt with a note that it
  was cut. The row carries `offered` and `cut` only for such a goal, and `prompt_candidate` resolves `offered`,
  so the words on screen, the words an adoption names and the words the store keeps are one string. The page
  never clips on its own, and an adoption naming the whole words is refused.
- Rejected: saving the detected goal on open. Nothing in Compass writes the reader's words without a press.
- Rejected: Use this goal as an immediate write. A pick from the prompt list fills the box and saves
  nothing, and a second kind of pick that saves would make the list inconsistent with itself.

### Amended 2026-10-22: Find goal reads your prompts

DRC-4953, owner rulings of the same date. A session with no `/goal` and no saved goal can still state its
goal across the prompts the reader typed. A button beside "Use your prompt", Find goal, reads those prompts
and offers the goal when it can tie it to the reader's own words.

- The call is the reader's. It runs only on a press, one call per press, and never on a render, a poll, a
  focus change or a revision save. It is refused with the pause and counted against the same rolling cap as a
  reading, at the same model seam (`guarded_model.GuardedModel`), so a press that finds nothing is charged
  because the call was made. A press that sends nothing (no prompts, a missing CLI, a refusal known beforehand)
  is not.
- It reads the reader's prompts and nothing else: the person-authored messages `_prompt_facts` already
  verifies, minus a correction the reader copied from Compass, masked and folded as a chosen goal is.
  Agent messages, tool output and pasted content Compass strips are never sent. A session over 40 prompts
  keeps the first five and the latest.
- High confidence is three mechanical rules and not a score. The model must quote the words the goal comes
  from. Each quote must be verbatim, whitespace aside, in the prompt it names, in the text Compass sent
  (masked and clipped as sent); one paraphrased quote drops the goal, and so does a quote filed under another
  prompt's number. The model must also call the goal clear. The prompt carries the same end-state
  wording as a reading's `reading_prompt.GOAL_UNCLEAR_RULE`, without importing it; a test holds the shared phrase. A goal over the Goal field's 1,000 characters is dropped and never cut.
- The vague-goal test is the model's judgement made in the same call. No keyword or length rule makes it,
  as for a saved goal, and a second model call over the same words would double the cost of a press. The
  limit is accepted and written in SECURITY.md: a finder more lenient than a later analysis can show a goal
  that analysis would call unclear, and the quotes are what the reader checks it against.
- The found goal cites the prompts it quotes by the entry numbers Full activity shows (`entry_numbers`), drawn
  as the Drift card draws a cited entry, beside the source line, which since 2026-10-23 reads "Found in your prompts at" the time it was found. Pressing
  one opens Full activity at that entry and reads older pages for it when the page does not hold it.
  The checked quotes sit under that line, each led by its entry number, because the hover shows the entry as
  the activity list abbreviates it and the quote is what ties the goal's wording to the prompt.
- Precedence is the reader's saved goal, a `/goal`, a found goal, then the first or latest prompt drafts. A
  found goal stands only while the box holds its words, so an edit replaces it, and a result that arrives after
  a saved goal, a `/goal` or the reader's own typing does not touch the box.
- Nothing is stored. The answer is held in the page as the box's pending words and saved, if at all, as typed
  words by Save intent, so the store never holds a model's sentence the reader did not keep.
- Rejected: a new adoption source resolved by the server, as `session-goal` is. The server would have to keep
  the found goal between the press and the save, which is storing an assessment of the session before the
  reader has kept it, or call the model again at save time. Rejected: a keyword or length rule for "vague",
  for the reason the amendment above gives. Rejected: running it unasked on open. The owner ruled a reader-started
  call, like Analyze drift.

### Amended 2026-10-22: a goal met verdict is a claim

DRC-4948, owner ruling of the same date. When a Claude Code session ran with `/goal`, its evaluator can write a
`met` verdict. Compass shows that verdict and checks it, and relies on its own reading.

- The row publishes the latest `met: true` verdict on the goal it belongs to, as `session_goal.verdict`
  (`{met, at, reason}`). The key is absent before the evaluator decides, so no goal carries an empty one, and a
  later `/goal` or a clear takes it away with the goal it was about. The reason is the evaluator model's own
  sentence, masked, folded to one line and cut at 500 characters with an ellipsis. A not-met verdict is not
  published (a give-up is, as its own claim: see the amendment of 2026-10-23 below): the evaluator repeats it on every iteration while the goal is open (a real session holds
  more than twenty), so it is progress rather than an end state, and the card reports only the end state.
- The card says it as the harness's claim, in the reader's words: "Claude Code marked this goal met at 16:44",
  under the label "The harness's claim", with the reason quoted. It is drawn from the row alone, so a verdict
  with no analysis yet reads as the claim with a line saying nothing has checked it and no level is implied.
- The analysis tests the claim the way it tests an agent saying a task is done. The test is code over the
  recorded writes and checks (`goal_verdict.check_goal_verdict`), never a model call, and it reads only the record
  from the goal's own set time. The facts the reason cites are the files it names and the kinds of check it says
  passed. A cited file recorded as written, or a claimed kind of check that passed, at or before the verdict
  **agrees**, and a recorded fact that undoes it **disputes**: a cited file written again after the verdict, or
  a check of a claimed kind whose latest run failed and that no later whole-suite run before the verdict
  superseded. A dispute outweighs what agrees. Nothing found, or a reason that names nothing checkable, is
  **unconfirmed**, and never disputed, because the listing is capped and absence of a write is not
  contradiction (rule 3).
- The result is stored beside the criteria as `goal_verdict` (`{at, check, why, cites}`), not among them. `at`
  is the verdict's own time, so a reading that predates a verdict, or carries no test, leaves it unchecked and
  the card says to analyze again. `check` and `why` are closed tokens; the page owns the sentences, as it does
  for a criterion's `why`, and a stored value outside the tokens is dropped on read (see the 2026-10-28 amendment below).
- The verdict never lowers a level and never counts as a passing check. The producer builds the criteria
  without reading it, and the check is not in `Recorded`, so nothing that cites a check can cite it. Where
  Compass disagrees the card says "Compass disputes it", and "Compass's own reading stands": the level shown is
  the analysis's and nothing else's.
- Rejected: a model call to judge the reason. The reason is already a small model's summary, and a second
  model reading it would add a reading of a reading. Rejected: reading an absent cited fact as a dispute. It
  would turn a capped listing, or a file that existed before the session, into an accusation. Rejected:
  letting a disputed verdict raise the level. A level rests on departures the record shows, and a claim the
  record contradicts is a caution on the claim, as a contradicted agent claim is.

Amended 2026-10-23 (owner feedback, DRC-4948): a file taken away disputes the claim too. A real session
had the evaluator say met over a file a later turn removed with `rm`, and the card said only that Compass
could not confirm it, because a deletion was nowhere in the record the test read. The scan of the
transcript's shell calls now notes each file `rm`, `unlink`, `rmdir` or `mv` took away (a `mv` removes its
sources, not its destination; globs, unplaceable targets, a `-t` move and `git rm` are not read), skipping
a call whose own output reports that command failing. The notes are read at the press and go to no model.
They are not facts: a published fact is a closed kind, and the removal exists only to test this claim.
Where a file the reason or the goal's condition names, or a folder holding it, was taken away after the
verdict and not written again after that, the test **disputes** it with `deleted-after` or `moved-after`,
stored with the one file and the moment (`{at, check, why, cites, path, changed_at}`, the two extra keys
together and only beside those tokens), so the card can say "Compass disputes it: docs/e2e/notes.md was
deleted at 22:59, after the verdict." A file written again after its removal stays the `written-after`
dispute. "Could not confirm it" remains the answer where nothing in the record supports or contradicts the
claim, and Compass's own level stands either way.


### Amended 2026-10-24: the words that report a created pull request or a used skill

A live walk of the owner's session showed a goal line that asked for a skill and a pull request still read Can't
tell, though the reading cited both facts and the verdict check agreed: the reading's explanation carried a word
of [the success list](#amended-2026-09-24-a-checks-own-result-word-is-not-a-verdict-owner-ruling) and the backstop
withdrew the result as a stated verdict. The stored reading does not keep a withdrawn explanation, so the words
were reproduced on a synthetic goal, where "successfully created" and "the record confirmed" tripped it.
Where every entry a consistent cites is one of those two facts inside the window, `successfully` and
`confirmed` are now set aside, as a check's own result words are for a check; `delivered`, `works`, `completed`
and the rest of the list still withdraw it, and a pull request cited beside a check keeps the check's rule.
"Created" and "opened" were never on the list. Not done: a sentence in the trusted instructions telling the model
to describe only what a pull request or skill entry shows. The header's bytes are pinned for final readings and
its budget is tight, so that costs a re-pin and a requalification for a rule the set-aside already covers.

### Amended 2026-10-23: a verdict may name a pull request

[The 2026-10-22 amendment](#amended-2026-10-22-a-goal-met-verdict-is-a-claim) lists the facts a verdict's reason
may cite as the files it names and the kinds of check it says passed. A third is added by
[the pull request and skill amendment](#amended-2026-10-23-owner-pr-and-skill-facts) to DEC-23: a pull request
the reason names, as `PR #7`, `PR 7`, `PR (#7)`, `pull request #7`, a list (`PRs #6 and #7`, `PRs #7, #8`), `pull/7` or a `github.com/<owner>/<repo>/pull/7` URL (a bare `#7` is not read, because it is as often an issue), which
agrees when the record holds a created-pull-request fact for that number (and that repository, where the reason
gives one) at or before the verdict and no earlier than the goal's own set time. The stored `why` for it is
`pr-created-before`. A written file the reason names still agrees first, and a failed check of a claimed kind
still disputes before either. Without the fact the result stays **unconfirmed** with `not-found`, never
disputed: absence is not contradiction (rule 3). A reason that names none of a file, a check kind or a pull
request number is still `nothing-checkable`.

A pull request cannot be disputed by a later record, because the record holds no event that undoes a creation.

### Amended 2026-10-23: a goal that ended is said to have ended

DRC-4956, owner ruling of the same date, built on a measured run recorded in
`docs/captures/claude/goal-give-up-ends-goal-2.1.309-macos.jsonl`. It amends the paragraph above that says a
not-met verdict is not published, and the rulings elsewhere that call a `failed: true` verdict "neither a
verdict nor an end". That was written before the later state was measured. After Claude Code writes the
failed record the goal is **ended**: a bare `/goal` prints "No goal set" and a clear prints the same, and
neither writes a goal record.

- A give-up is published as `session_goal_gave_up` (`{at, reason}`), a top-level per-session field of its own
  and never under `verdict`, because every reader of a met goal keys on that. The goal itself becomes None, so
  naming, drafting and adoption read as they do for any session with no goal. The reason goes through the same
  masking as a verdict's: one line, cut at 500 characters. No iterations, tokens or duration are published.
- A clear is published as `session_goal_cleared` (`{at}`), also top level. The goal is None after it. Where
  `claude -p` writes two clear signals, the sentinel and then the printed line, the first time wins.
- A goal that follows another carries `earlier` (`{how, at}`) on `session_goal`: `replaced` only when the
  earlier goal was still active when the next `/goal` arrived, at that moment; `met` at the verdict's time;
  `gave-up` at the give-up's time. Never the earlier goal's words. A set with the same words at the same
  millisecond is a duplicate record, not a replacement, and a later set takes the clear and the give-up away.
- All of it lives in the same cache entry as the goal, so an incremental read keeps it. A cold read that starts
  mid-file publishes none of it: absent means unknown, never "did not happen". The two new fields are declared
  by hand where `AGENTS.md` names, and are in neither `PATCHABLE` nor session history.
- The Drift card says a give-up as the harness's claim, "Claude Code gave up on this goal at 16:44", with the
  reason quoted and a line that Compass has not checked it and the level does not change. It is never "met",
  never "Analyze again to check it", never a level or a check, and never model-judged. Compass's own reading
  stands, as it does for a met claim.
- The Intent card says under the Goal field what became of an earlier goal ("Replaced an earlier /goal at
  14:05", "An earlier /goal was met at 14:05", "Claude Code gave up on an earlier /goal at 14:05") and, where a
  clear left no goal, "Your /goal was cleared at 14:05". Over a Goal field that still holds a prompt draft, the
  clear names it ("...; the draft below is your first prompt", "your latest prompt", "a prompt you chose", "a
  goal found in your prompts"), so the note is not read as a caption for the draft; typed words and an empty
  box need no name. (Superseded 2026-10-23: the note reads "Your /goal was cleared at 14:05" alone, and the
  source line directly under it names the draft; the "; the draft below is ..." clause is gone.) Where the session opened with `/goal`, the existing
  "This session opened with /goal" sentence takes the clear instead, so it is said once. None of these shows
  while the update offer ("Your /goal changed at") is on screen.
- Rejected: holding a given-up goal and adding the note. The run showed the goal ended, and a held goal would
  keep naming the session, being drafted and offering an update for a goal the harness had stopped. Rejected:
  publishing the earlier goal's words. A replaced goal's text is not the reader's to be shown a second time,
  and nothing needs it.

### Amended 2026-10-27: a CI job named in the reason is not a local check

A reason that said `server-unittest pass` was read as a claim that the tests passed, because the job's name holds
the word `unittest`. The check then looked for local test runs and could agree on one that had nothing to do
with the job the evaluator meant. A phrase that names a remote job is now left out of the claims the check
matches to local runs. Three shapes count, and nothing more:

- a token joined by hyphens or slashes directly before `pass`, `passed`, `fail` or `failed` (`server-unittest pass`,
  `ci/lint fail`), which is dropped whole and never split to find a kind word inside it. A joined token whose every part is itself a check
  word (`pytest/ruff pass`, `lint/type-check pass`, `tests/lint pass`) is a list of kinds, not a job name, and keeps
  them; `ci/lint` and `build-and-test` hold a part that is no check word, so they stay job names. `type-check` and
  `typecheck` are not job names for this purpose, so "type-check passed" is still a local claim;
- a clause that says `CI`, `Actions`, a workflow, or `check on` or `checks on` something, so "the tests pass in CI"
  claims nothing about a local run. `CI` and `Actions` are read in capitals only, because a bare lowercase `ci` and `actions` are
  ordinary words in a sentence (lowercase `github actions` and `in`, `on`, `via` or `per` `ci` are read too), and
  `CI-related` or `Actions:` do not count;
- a CI run URL (`.../actions/runs/<n>`, or a GitLab `pipelines` or `jobs` URL), which marks its clause the same way.

Clauses are still split at commas, full stops, semicolons and `and`, so "All 14 tests pass locally and the
server-unittest check on the PR passed" agrees on the local claim alone. "The tests pass", "pytest passes" and
"lint is clean" keep their match. Such a phrase contributes no kind, so a reason that is only remote reads as
`nothing-checkable`. A ratio (`14/14 pass`) or a path after `in`, `under` or `of` is not a job name. Hyphen-joined local-sounding
tokens with a part that is no check word, such as `unit-tests` and `lint-staged`, are an accepted loss: they read as nothing-checkable. Only the goal
verdict reads this way; outcome-line coverage (`covers_line`) and what a write bears on are unchanged.
Matching a job's name to a recorded CI fact is a separate rule and is not built here.
Rejected: reading `server-unittest` as a test claim when a local test run exists, which is the wrong-reason
agreement this removes.

### What reading a Codex `/goal` decided, 2026-10-27

Built against `docs/captures/codex/goal-0.164.0-macos.jsonl`. Codex 0.164.0 has a `/goal` with edit,
pause, resume and clear, and the reader typed it, so it is the same source as a Claude Code `/goal`: the
same `session_goal` field, the same `session-goal` adoption token, and the same page.

- The set is the `thread_goal_updated` event, not the `user.goal` message beside it. The message is Codex's
  restatement and drops any objective of 699 characters or more; the event keeps it whole to 4,000. The time
  is the goal's `createdAt`, so an edit (which keeps it) is the same goal in new words and says nothing about
  an earlier goal, while a pause and a resume change nothing the row publishes.
- A goal the model creates with `create_goal`, including every `codex exec "/goal ..."`, writes no event and
  is not read: its objective is the model's wording, not the reader's.
- A clear is the `User cleared the goal.` line and counts only over a held goal. Codex writes the same line
  for a clear with no goal and before every goal set over a completed one (20 of 20 measured), so on its own
  it does not mean a reader dropped a goal. A replace writes that line and then the new set, so a Codex goal
  never carries `earlier: replaced`.
- An objective over 4,000 characters is stored as "Read the Codex goal objective file at ...". That sentence
  is the harness's, and it publishes nothing.
- The `<codex_internal_context>` wrapper joins the Codex injected-tag list. All 83 leading occurrences
  measured on one machine were Codex's own (55 goal actions, 27 goal continuation instructions, 1 daemon
  recovery notice); before this they were read as the reader's prompts, and a goal-only session drafted
  "User set the goal: ..." as its goal.
- A Codex session started with `/goal` and never prompted since has no prompt to name it, so its goal does.
- Deferred at first, then done the same day: reading `goals_1.sqlite` for the met state. Completion never
  reaches the rollout (21 of 21 measured), so the file is the only place a met Codex goal shows. The working
  model marks its own goal complete, so it is a weaker claim than Claude Code's separate evaluator, and it is
  published the same way, as `session_goal.verdict` with an empty reason, and tested the same way. It
  attaches only where the file's row has the session's thread id and the goal's set time and words: an edit
  keeps the set time and rewrites the words, a replace starts a new row, and a clear deletes it, so a
  completion never lands on the wrong goal. A claim with no reason is tested against what the goal names, so
  a Codex verdict can agree, and the page words that answer by the goal rather than by a reason. Only `complete` is read. `blocked`, `usage_limited` and `budget_limited` were not captured, and a
  status the record has not shown is not published as an ending.

### What reading an Antigravity `/goal` decided, 2026-10-27

Built against `docs/captures/antigravity/goal-1.4.7-macos.jsonl`. agy 1.4.7 has a `/goal` slash command that
keeps the model working through a stop hook until the model writes `<!-- GOAL_COMPLETE -->` or
`<!-- GOAL_CANCELLED -->`. The person typed it, so it is the same source as the other two: `session_goal`,
`session-goal` and the same page.

- The goal is the person's `USER_INPUT` whose request opens `/goal ` and whose metadata carries the fixed
  `/goal is a [Slash Command]` paragraph (9 of 9 goal inputs carried it, print and interactive). The paragraph
  is required, so a request that only starts with the word is not a goal, and `/edit_goal`, which is not a
  command in 1.4.7, never is.
- It is read from `transcript_full.jsonl`, not the `transcript.jsonl` the directions come from. The short
  file keeps the first and last 2,048 characters of a long input, so a long condition would lose its middle
  while the marker in the tail still matched.
- The latest `/goal` wins and the row publishes no `earlier`, no clear and no verdict. Nothing on the record
  ends a goal: a replace writes only the next set, and met or cancelled is the model's own marker, which the
  2026-09-27 ruling keeps unread. Saying "Replaced an earlier /goal" would be wrong whenever the earlier one
  had been met.
- Amended the same day (owner): Antigravity has its own 16,000-character bound
  (`ANTIGRAVITY_GOAL_CAP_CHARS`). The 4,000 the other two use is their own harness's limit; agy accepted 5,000
  and refused nothing, so a shared 4,000 published nothing for a real goal. 16,000 is well above anything
  measured and still keeps a pasted document from riding every board payload. A longer condition publishes
  nothing, and anything over the Goal field's 1,000 is offered as its excerpt, as for the other two.
- The server adopts `session-goal` from an Antigravity row and nothing else from it: its prompts were never
  adoptable, and this does not change that.
- Rejected: reading the `GOAL_COMPLETE` marker as a verdict. It is the working model's own claim, and one
  reply wrote it again a turn after its goal was already met, so the marker alone does not even show a goal
  was active.

### The starting definitions

These are what DRC-4692 validates, not a measured result. Medium: a pass is followed by writes, or
some writes fall outside the named folders. High: the latest run of any check failed, or most writes
fall outside the named folders. Extreme: both hold. "None or low" is the per-source floor in item 1.
Since [2026-10-04](#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint) a stored
reading may carry a `claims` key beside the lines, and the analysis reads Medium on a claim the
record contradicts (`claim-contradicted`). Under the
[later owner amendment](#amended-2026-10-04-owner-claim-caution-and-secondary-correction), a claim
the record does not show (`claim-not-shown`) blocks None or low only.

### What the levels build decided, 2026-09-24

DRC-4692 built the two functions in `compass_runtime/levels.py`, and `scripts/levels_cases.py`
to measure them. The ruling left these open. Each was settled on the withholding side, and each is
part of what the owner's marks validate.

- "Both hold" means both of High's conditions: a failed latest run and most writes outside the named
  folders. An analysis reads no folder, so it never reads Extreme. A first draft reached Extreme
  from an analysis when a failure came with departures on most lines. Its own failed-check case then
  read Extreme on a one-line intent, and the rule was one nobody had ruled, so it was dropped.
- A folder is a path-shaped word in the goal or a line: two or more parts joined by `/`
  (`web/app`, `src/components`), a trailing `/` (`server/`, `.github/`), or a leading `./` (`./web`).
  A last part with a dot names its folder instead (`src/retry.py` names `src`, `web/.env` names
  `web`), unless a trailing `/` marks the word itself. A closed list of prose pairs names nothing:
  and/or, either/or, client/server, input/output, read/write, true/false, yes/no, on/off and
  before/after. A bare word and a URL name nothing either. An absolute path inside the session's
  working directory is read relative to it, even with one part left. One outside it stays a named
  folder, and since written paths are published relative to the working directory, no write is ever
  inside it. A review round first refused every multi-part word without a marker, to keep prose out,
  and that made "only touch web/app" name nothing and read lower, so it was reverted to the closed
  list.
- A write outside the working directory counts as outside every folder, and so does a write the
  twelve-entry listing dropped. Review found that counting only the listed writes made the share a
  lower bound reported as the share, so a capped listing could lower the level.
- Layer 1 publishes `changed_after` on each check, from the command order the press already used:
  whether a command that may change files followed the check's latest run, in the same call or a
  later one. The live floor blocks on it. Across calls, a changing command whose recorded time
  equals the pass's is read as after it, because the times cannot say which ran first.
- The live floor also withholds when the scan counts a background launch, because a check only ever
  run in the background is neither listed nor counted (DEC-23 item 1) and the launch count cannot
  tell it from a server. The [delegated-launch amendment](#amended-2026-10-04-owner-delegated-launches)
  later changed this blocker to unpaired launches. It also withholds when the listed entries cannot
  place every pass, and
  when the scan is missing any count, which reads as too little rather than as zero.
- An analysis needs at least one outcome line, whatever its Goal says, and a reading whose rows are
  not all objects, or whose keys are not exactly the Goal and `line_1` to `line_N` for the intent it
  read, reads "Not enough recorded yet". An outcome line is shown only by a `consistent` with no
  `why` that cites a passing check. A cited pass that was followed by a change, when read or since,
  reads Medium, as a pass followed by a write does on the live side. The cited pass must also be
  inside the reading's window, as `reading_rules.check_supports` requires. A failed check in the reading's
  window originally read High whether or not the reading cited it, and a check with no time counted
  as inside. The [owner amendment](#amended-2026-10-04-owner-a-failure-after-the-persons-last-message)
  now requires a listed failure after the latest person message and limits an aged failure to
  Medium. Both boundaries read a check by when its result arrived, where one was recorded
  (DRC-4702, 2026-09-27). An older or unplaced failure still blocks "None or low".
- The case tool takes the marks before any reading exists. Cases are built without readings, both
  levels are marked from the evidence and the intent alone, the digest is committed, and readings
  are attached afterwards, stamped with that commit. The first build showed a stored reading on the
  marking screen, which let the reading shape the key.
- The readings are replayed from the frozen cases, not pressed on a live board (owner,
  2026-09-28). A press on these recorded sessions withholds `idle-unknown`, because no turn stop or
  end was ever observed for them, and a cut case on a live board reads more than was frozen.
  `levels_cases.py --read` hands `reading.produce` the case's frozen facts and intent, with the
  row stopped at the case's own `captured_at`. It goes over the Codex route, charged on the reading
  home's ledger, the count a press uses. The evidence rules, the prompt and every withheld reason
  are the press's, and a withheld case is recorded as refused. On this corpus the readings are not
  spent (owner, 2026-09-28): the dry run's synthetic replies show the evidence alone fixes the
  analysis outcome of seven of the nine readable cases. The
  [replay section](drift-levels/README.md#readings-replayed-from-the-frozen-cases) owns the rest.
- A level passes the owner's mark when it matches or reassures less. "Not enough recorded yet" is
  more cautious than "None or low" only. Said of a case marked Medium or higher, it hides drift the
  owner saw.

### Amended 2026-10-04: owner, a failure after the person's last message

The owner, approving the Analyze drift plan, amended DEC-26, DEC-23 item 4, and the levels build
of 2026-09-24. Live level, analysis level, answer and correction all anchor a failed check after
the person's latest recorded message. The result's arrival time places it. A same-time, older,
untimed or unlisted failure cannot raise High; it only blocks None or low and stays visible as a
named check with its age. A fresh failure followed by recorded file changes, with no passing
re-run, reads Medium at most on that signal. A separate proven outside-folder signal may raise
High. The Analyze nudge needs a cited signal after that same person boundary.

The zero-outcome-line gate remains first: a goal-only reading answers Can't tell before a failed
check can become its answer. An analysis level of Not enough recorded yet does not replace a
measured live pill (changed 2026-10-21: a stored reading that stands owns the level slot, with a
level or with none; see [the amendment](#amended-2026-10-21-a-level-needs-a-departure)). A
departure leads the analysis reasons. Its short source line is "Analysis
at <time>, intent against cited checks and messages".

A broader recorded pass retires a narrower failure only where explicit Python unittest or pytest
selectors prove coverage, under the same execution prefix, working directory and worker. Module
or file selectors may cover their tests; filtering options, implicit discovery, unknown placement,
another interpreter or explicit environment, another runner and an earlier pass prove no coverage.
The private replay checkpoint holds hashes of the scope and selector ancestry, never the raw
execution prefix. A broader run without a recorded pass leaves the failure in place.

A path-shaped word is weighed as a folder only if that directory exists or contains a recorded
write. Lexical shape alone cannot turn a branch name into a folder. No named folder is a caveat,
not a blocker on None or low. The replay can measure the write half only, because its working
directory is redacted. Before this amendment all 29 realistic-arm High cuts rested on failed
checks; 20 failures were over an hour old, including five about 60 hours old. Exact command
identity kept method failures active after whole-module passes. These changes remove stale alarms;
they do not establish that drift is detected.

### What the live estimate build decided, 2026-09-28

DRC-4696 built the live estimate in the panel and the header. The ruling left these open, and each
was settled on the withholding side.

- The server computes it, not the page. `live_estimate.py` replays the focused session's calls
  through the same tally the record is published from and asks `levels.live_level` after every write
  or shell call, so the level now is the validated function over the published facts and "Rose from"
  comes from the same replay. It is published on the focused project context only, and only when
  the request's project is the session's. The reading route's context, which the unasked lane
  reads, carries none, and neither does a row.
- The replay asks for the level after the last 64 writes or shell calls only. An unbounded replay
  took 24 s on a 3,000-call transcript of targeted checks. A rise older than that window is
  withheld. The replay is held in the server's memory per session and saved words, never written.
  An unchanged parent and child inventory reads no transcript content. A changed inventory gets
  the same bounded scan as the published record. Exact append growth or a safely removable old
  head reuses normalized tally state, while the current window is evaluated again. An unsafe head
  change or uncertain overlap takes the fresh path. Concurrent requests for the same words and
  evidence share one computation.
- The switch is never sent, so the server computes the estimate for the focused session whenever it
  has a saved intent, and the page decides whether to draw it.
- "Rose from <level> at #<n>" is said only when both levels are on the scale and the entry the rise
  came from is still in the record the page numbers. "Not enough recorded yet" is no level to rise
  from, and a call whose entry a later run replaced has no number, so the sentence is left out
  rather than pointed at another entry.
- A level computed against a revision other than the one the panel shows is not drawn.
- The pill shows a level on the scale only. "Not enough recorded yet" stays in the Drift section,
  and the pill is not a link, because the page routes on its fragment.
- The nudge is drawn and never announced: no live region, because the live estimate raises nothing
  (item 5). It is not drawn while an analysis runs, when the level keeps its title and pill, dims
  its meter and drops its detail line, as the design's analyzing state does. Over an unsaved edit to
  saved words the nudge goes too, because Analyze is refused there; the level and the pill stay,
  since they are about the saved words.

### What the incremental listing decided, 2026-11-02

The replay asks the tally for its entries after every call of its window, so each listing differs
from the one before it by one call. On a 5,000-call, 8 MB transcript one estimate took about 3.7 s on
a Mac, and most of that went on checks that had not changed: a new check emptied the whole entry
cache, every listing found each history's latest run again, four times over, and every entry
scanned every write (DRC-5062). The listing now keeps what it can between two asks, and publishes
what it did before.

- A check's entry is kept with what it was built from: its own identity and each covered failure's,
  in the order they were joined, each with its run count. The entry is rebuilt when that differs.
  A history only grows between listings, so equal counts are equal runs. Emptying the new check's
  own entry alone is not enough: a pass that now covers an earlier failure moves that failure's runs
  into its own entry, and a failure that replaces a pass releases them again. Object ids were
  rejected as the record of what an entry was built from, because a checkpoint copies every run, so
  every copied entry would miss, and a freed id can come back as another run.
- A history's latest run is extended over the runs appended since it was last asked. A later run
  takes over on equal evidence, which is how `_latest` breaks ties.
- A write, a fixer or a changing command still empties the whole cache, because it can age every
  pass. Whether another call changed files at or after a run is `_changed_since`, which keeps the
  newest change of two calls, where each entry used to scan every write.
- Fixed positions are counted only when a message index asks for them, and the replay never passes
  one.
- A checkpoint copies the entries, what each was built from and the latest runs, all under its
  hashed names. A dropped head forgets its whole history and every entry that held its runs.

`tests/test_listing_cache.py` holds the cached listing to a full re-listing at every step of seeded
random sessions, and counts the work a listing does after one call. The 8 MB test went from 26.8 s to
14.9 s, and the 3,000-call one from 4.5 s to 1.4 s (median of three, Python 3.12, one Mac under a
load of about 6). What is left is linear in a session's checks at every listing: copying and sorting
every candidate, and counting the ones the cap left out.


### Amended 2026-10-04 (owner): delegated launches

Owner, approving the Analyze drift plan, 2026-10-04. Four reviewed Claude Code
sessions contained five direct questions about delegated work. In two, the work
had stopped after a true running claim. A background launch followed by thirty
quiet minutes occurred at five stops, including both stalls and two development
servers deliberately left running. The parser cannot distinguish those uses.

The page names recorded launches, with counts and clocks, only inside the At-risk item below; the
Drift card no longer draws a Delegated work line
([the amendment](#where-everything-in-more-went)). Partial or
unavailable attribution is named; an unknown count stays unknown. Unpaired and quiet counts
concern this session's own launches, while launch totals can include admitted children. Thirty
quiet minutes after an unpaired launch in the last turn adds an At-risk item and a generic
question to copy into the session. It infers no running process, completion or drift and adds
no words to an Analyze prompt.

Item 6 now admits a timed `background_launch` tool-report fact. It carries the
launch count, tool kind, and completion and activity times when recorded; it
carries no command, task description or output. Explicit background Bash calls,
structural shell background lists, and background Agent, Task and Monitor calls
qualify. `nohup` without a background operator remains a foreground call.

A matching task-notification with a terminal status or an agent result envelope,
or a terminal TaskOutput status, pairs a single launch with completion. One
notification cannot retire several shell jobs launched by the same call. Notifications remain harness records, never the person's intent.
Their text is not published or stored. Only plain hexadecimal child transcript
files under the parent-owned subagent layout qualify, including when the
collector supplies its cached inventory. Compaction copies and links cannot
supply launches or completions. A qualifying child's own sidechain records can
pair its launch; raw tool identifiers match only within their originating
stream, so a child's notification cannot retire a parent's or sibling's launch.
Launch facts stay out of the Analyze
ledger entirely: its existing non-check report formatter calls a row a file
write, which cannot describe a launch. Launches, completions and attributed
child activity are counts and times, never evidence that a process is running.
Independent command-line sessions have no proven parent link and cannot be
joined merely by repository or time. The page must disclose that visibility gap.

The background-run blocker in [DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)
now reads unpaired launches rather than the cumulative launch count. This does
not raise a drift level. The thirty-minute quiet observation belongs to Attention,
with the same distinction between a server and a job left explicit.

#### Amended 2026-12-28 (owner): a launch counts as open only when Compass could have seen it end

On 2026-12-24 Needs you listed ten finished sessions for quiet launches, and nothing they had
started was still running. Of the 84 launches counted as open, 78 were shell `&` jobs, five had
been stopped by `TaskStop` and one was killed as its session closed. This replaces the parts of the
ruling above that say otherwise:

- A shell `&` job inside a foreground call is not counted in the launches Needs you and the
  At-risk item report, because Claude Code never records its end. It stays in the work record and
  still holds back the drift floor. A call run in the background as a whole, or moved there, is one
  launch, whatever it holds. A call whose result names a background task id is listed too.
- A `TaskStop` result pairs its launch with completion when it says it stopped that task. A result
  that only quotes those words pairs nothing.
- A terminal task notification pairs when it is recorded only as a `queue-operation`, and only when
  that record is the one notice and nothing else and names the launch's task. A queued message from
  a person has the same record shape.
- An ended session is not listed for an unpaired launch, because its background commands
  normally end with it. `/clear` is a known exception: a command can outlive the session it
  cleared, and Claude Code then gives its notice to the new session. An open session is still listed after thirty minutes.


### Amended 2026-12-16 (owner): Helper run counts

A helper whose launch and return the harness recorded counts as work. A reader can cite
that run for a Consistent line about doing the assigned activity. A helper asked to file
a tracker issue ran. Whether the tracker now holds the issue needs separate evidence.
The same limit applies to a review's findings, a fix and a claim that tests passed.
The ruling permits only the fact that the helper ran in the existing tool report row.
No assignment, report text or new field
leaves the machine through this row.

This amends [DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)
and [DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn).
Where Compass cannot tell which activity the run served, the answer is Can't tell.
A citation can support that goal alone or an explicit outcome line, including beside a write under
[DEC-29, item 5](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes).
The other floor conditions still apply. The live estimate, automatic goal verdict,
claims, unasked checks, monitor and history gain no evidence from this rule.
See the [board wording](design-calm-compass.md#glossary).

The following are coordinator defaults. The owner may revisit them.

- Before offering a generic citation, Compass must match exactly one run's assignment
  locally to the sole goal or one explicit outcome line. The line or explanation must
  name the delegated activity. No match or an ambiguous match means Can't tell.
  No assignment text, excerpt, digest or label derived from it belongs in a prompt,
  stored reading or serialized view.
- As of 2026-12-18, only explicit outcome lines on Claude Code and Codex qualify.
  Compass compares the whole assignment and line locally. Each must say Review or
  Edit followed by one relative file path with an extension. The verb ignores case.
  The path preserves it. An opening Please, a leading `./` and a final period are
  optional. The launch must name a unique activity and file among verified returns
  before the listing cap, and exactly one line must match. The generic citation
  counts only for that line. The recorded working directories must agree. An isolated
  launch, contradictory dispatch or redirect during the run rules out the match.
  Steer back and the focused view check the saved line, revision and return window
  against the current match. The view can reuse that work while the reading and the
  parent and child files stay unchanged. A missing match leaves the line at Can't tell.
  A sole goal, compound instructions, other activities and claims about the result
  still need independent evidence.
- Keep the [Attention launch](#amended-2026-10-04-owner-delegated-launches) separate.
  A successful pair in the bounded read supplies one `helper_finished` tool report.
  Keep launch time as `at`. Use the recorded return (`result_at`) for the window
  and the citation's position so a late return leaves existing numbers alone.
  List returns before launches, newest return first.
- On Claude Code, match Agent or Task by session, stream and call. Accept a completed
  result or an asynchronous launch followed by a matching successful harness notification
  or structured TaskOutput. A poll must follow the acknowledgement and identify the same
  task. Reject conflicting terminal statuses and explicit non-helper tasks. Count matching
  copies of a stream once and withhold conflicting copies.
  Neither `async_launched` nor `teammate_spawned` establishes a return.
- On Codex, a child's `task_complete` suffices without a parent receipt only when its
  turn start and end belong uniquely to a recorded parent launch. Check session,
  parent and child threads, launch identity and turn. An interrupted turn earns nothing.
  An ambiguous follow-up stays unknown even when the helper name matches.
- Gemini CLI, OpenCode, Cursor, Goose, Antigravity and Droid lack verified pairs here.
  Pi needs independent terminal metadata. Detached acknowledgements and batch prose
  count for nothing. No harness can substitute a child file, silence, report text
  or an agent's assertion for a return.

### Amended 2026-10-06 (owner): assessment explanations and recorded signals

The Drift result shows each surviving departure's read criterion and retained explanation under
Model assessment, followed by every citation that still resolves after the page's evidence rules.
What the agent claimed keeps its separate explanation and citations. An absent explanation is
named; a withdrawn verdict supplies neither departure prose nor evidence. The existing warnings
for a changed intent, newer work and a reading marked not accurate remain beside the historical
result. The not-accurate warning precedes the promoted account. A running analysis keeps its
existing control slot and hides the old explanation.

Each cited entry shows its activity number when this view has one, its short type, published
harness and worker kind, and recorded event time. A Claude tool-report check's structural call time and paired result time
have separate labels. Other harnesses retain the generic evidence-time label. Dates and UTC make
older evidence unambiguous; an absent time stays unknown. Collector descriptions remain
under Source. Its disclosure key includes the criterion or live-signal scope as well as the cited
entry, following the [reader-state inventory](design-reader-state.md#the-inventory); two accounts
citing the same entry keep their open state and summary focus independently. Reader clauses and
native entry summaries stay upright; retained model detail keeps its own register. These times
locate evidence; they do not date the onset of a departure, and the analysis timestamp remains
the time the reading ran. A departure status now says "Departs; evidence #n".

The live estimate exposes its existing computed citation IDs only in the focused context's
`sources.work.live_levels`. This is not a new session field and does not enter the board, the
reading route or the unasked lane. Its Recorded signals show native check and path reasons and cited event
times, alongside the existing disclosure that it reads checks and file paths rather than intent
meaning. Before any stored reading or attempt, it explicitly says no model assessment exists
yet. A missing entry is still named as unlisted, and a missing reader suppresses the Analyze
nudge. This presentation adds no model call and does not establish that the live estimate
detects semantic drift.

Live reasons admit only the thirteen native check, path and coverage tokens the live producer
can emit. Model-assessment reasons and blockers, including an absent outcome line, and unknown
tokens supply no live explanation. Limits of this estimate separates coverage gaps from recorded events.
At a live estimate's Not enough recorded yet, every known reason stays once in the existing closed
Why not None or low disclosure, except the visible limit that the intent names no folder. An
analysis draws no such level since 2026-10-21, and says its reasons in the answer sentence. Cited entries
remain visible even when no event sentence is needed. An unresolved citation stays unlisted,
never replaced with another entry. A named failed check retains its age and whether files
changed after it. Recorded UTC times retain the complete date and seconds; an absent check
result time says "Result time not recorded."


The owner's 2026-10-06 request for plain explanations and evidence times supersedes the earlier
175-word ceiling for the canonical stored-departure fixture only: its measured limit is now
215 words outside field values. The canonical partial-departure fixture keeps its coverage
limits visible and has a 295-word ceiling, replacing its earlier 270. The unchanged
nondeparture fixtures retain 175. DEC-27 moves the idle explanation to the how-to popup;
its opened body has a 150-word ceiling, including the board-derived limit line, replacing the 85-word idle explanation ceiling. HowTo.test.tsx asserts it on the minimal payload; the real session page's how-to measures over it (178 words) and is a known follow-up. The historical ceilings above record
what was agreed then; this amendment does not rewrite them. These are regression ceilings for
those two canonical examples, not universal reading budgets or runtime citation limits. A
valid reading with two or more citations keeps every surviving support and its recorded times,
even when its explanation needs more words than the one-citation example.

### Amended 2026-10-22: a goal alone is read or refused

Decided by the owner on 2026-10-22. A goal almost always carries its expected outcome, so a reader
who saves only a Goal and presses Analyze drift gets a drift level. This retires rule L7 for the
analysis: `levels.analysis_level` no longer returns "Not enough recorded yet" with `no-outcome-line`
when the intent read holds no outcome line, and item 1's "an analysis needs at least one outcome
line" no longer holds. The live estimate is unchanged (it never read the lines). The other rules
stand: a level needs a departure or a failed check ([2026-10-21](#amended-2026-10-21-a-level-needs-a-departure)),
the evidence floor, and the stored-reading checks.

- **The Goal stands as the one line.** With no outcome line the producer's prompt says so ("The goal's
  own stated end state is the sole outcome."). The level rules treat the Goal row as the one line.
  At the time, `None or low` needed a `consistent` citing a passing check. The agent's word alone,
  or a verdict the model could not settle, leaves "Not enough recorded yet" with `line-not-shown-by-a-check`. A departure reads Medium
  and a fresh failed check High, as with a line. No analysis is ever Extreme; that was never changed.
  An outcome line, where one is saved, is read as before and the Goal is not also treated as a line.
- **The reading says which it read.** The cutoff gains "Read against your goal." when the revision
  read holds none. Amended 2026-10-23 (owner): it first read "Read against your goal; no expected
  outcome lines were saved.", and the second half was dropped because noting the absence of an
  optional field tells a reader nothing. A goal-only reading stored before that change keeps the
  longer sentence it was stored with. It is keyed on the revision and not on what the
  press sent, because the unasked lane reads the goal alone while lines are saved, and that is not the
  same statement.
- **`no-outcome-line` stays a known token.** A reading's level is recomputed from the stored reading
  on every collection and never stored, so a level published before this change is recomputed
  under the new rule. The token stays in `levels.REASONS` and the page keeps its sentence ("No
  expected outcome line was saved."), so a stored or older payload that carries it still renders its
  original sentence and not a blank.
- **A fifth result, `goal_unclear`, on the Goal row alone.** Where the shape contract's rule 1 holds
  three results per constraint and the claims row adds a fourth, the Goal row may now answer
  "goal too vague to analyze against" (`reading_wording.RESULT_GOAL_UNCLEAR`, the token `goal_unclear`). It is
  the model's judgement of the words alone, made before it reads the entries, from the Goal and the
  outcome lines if there are any: no keyword and no length rule makes it, and the resolver cannot tell
  a vague goal from a clear one. Like `unsupported` on claims, the token means nothing on an outcome
  line or the claims row, and the store refuses a reading that carries it elsewhere.
- **It stands in place of everything else.** The row takes no citation and no prose. Every other row
  of that reading is published as `not verifiable` with the reason `not-asked`, whatever the reply held,
  so no departure, level, claim or Steer back is drawn for that run. `levels.analysis_level` returns
  "Not enough recorded yet" with the reason `goal-unclear` before any tally.
- **The page says it under the Goal field**, in Compass's voice: "This goal is too vague to analyze
  against. Rewrite it with what should be true when the work is done, then try again." It is read from
  the stored reading, so it stays while the saved goal is the one read and clears the moment the goal
  box is edited or a new revision is saved. A refused run is stored like any reading and counts against
  the daily cap, because the model call was made and the reader's capacity spent.
- **What it cost the prompt.** The trusted header gained two instructions, so the worst header
  measures 9,475 bytes of the share. `INTENT_SHARE_BYTES` rises from 9,216 to 9,728 and the record keeps
  at least 6,656 bytes where it kept 7,168. The final-scope header digests the suite pins changed
  with it and were re-pinned.
- **Not changed.** The abstention study tooling (`mark_abstention.py`, `score_abstention.py`) still
  freezes cases with no outcome line as having no analysis question: it measures a frozen method, and
  amending it is a separate decision.

Amended 2026-10-23 (owner, DRC-4950): the evidence floor stays. A goal-only reading that finds nothing
still draws no level until a passing check shows the goal done, and the card now says so plainly and
says what would let a level be drawn: "Nothing departs from your goal, but no check shows it done, so no
level is drawn. Run a check that shows the goal is done (a test, lint or build), then analyze again."
The sentence is the verdict line's own for the goal-only blocker; where outcome lines exist the existing
wording ("Nothing found against what it read, but no level is drawn: a line of your intent is not shown
by any check.") is unchanged. A tentative lean beside Can't tell
([owner ruling, 2026-12-01](#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell)) leaves the
floor where it is: a lean draws no level.

The December 2026 wording keeps that floor. The verdict now leaves advice to the next step
so a goal without recorded checks can name another result. A background command counts
toward this step only if the scan recognizes a test, lint, build or CI check. Waiting for a
review in the background leaves the advice unchanged. When the reader agreed and only
cited agent messages, the card distinguishes that agreement from proof of completion.
For a goal without outcome lines, the focused drift view supplies the next step to the
board and Paseo. An excerpt of the goal takes priority. If the goal fit but a check
did not, both ask the reader to raise the prompt size limit. Otherwise, when the
reading agrees with the goal on the strength of an agent reply, both ask the reader
to name a recorded result. A request or a dropped citation beside the reply leaves that
advice unchanged, even if a related test passed. A surviving citation to the test, a
created artifact or another result rules it out. The card reserves "only the agent's
messages" for readings where every original citation resolves to an agent message.

### Amended 2026-10-23 (owner): the live level comes from a Haiku check

Amends items 2, 4 and 5 for Claude Code, and [DEC-15's amendment of the same date](#amended-2026-10-23-owner-the-live-monitor-may-evaluate-on-a-cadence-while-the-session-is-viewed)
carries the owner's words. Items 1, 3 and 6 stand, and so does item 5's other half: the monitor never
makes a session eligible for the unasked lane, never feeds, triggers, orders or gates it, and raises no
notification, desktop or page.

**The owner's four follow-up rulings, the same day.**

1. The Haiku check produces the live drift level. It replaces the checks-and-paths estimate as the level
   on the Drift card and in the header pill, in this decision's four levels. An Analyze reading outranks
   it. It never makes a verdict on whether the work met the goal. The model-free estimate stays as the
   fallback when the check is paused, capped, failed or has not run.
2. It ships labelled "Live monitor · Haiku" and is qualified later. The qualification run (an abstention
   check bound to the explicit Haiku id, with an AGY reviewer under the
   [current model rules](abstention/README.md#agy-models-for-review-and-blind-marking))
   is its own piece of work. It blocks nothing, and the Verification issue does not wait on it.
   [DEC-21's 2026-09-23 amendment](#amended-2026-09-23-claude-code-is-built-and-gated)
   is the rule a new producer falls under; this ruling ships ahead of it, on the owner's word.
3. An exact Haiku id is pinned in a separate monitor model setting, defaulting to the newest released
   Haiku id at merge, and a release checklist item names the bump. Floating aliases stay refused, and the
   Sonnet floor for readings is unchanged: the reading validator still refuses Haiku.
4. "Viewing" means the session route is mounted and the tab is visible. A hidden tab pauses ticks, and they
   resume when the tab is visible again within the TTL.

**What changes in the items.** Item 2's "computed without a model" now describes the fallback only. Item 4's
"browser-only, never sent to the server, no new route" is superseded: the switch drives a server lease and
adds routes. An "on" is not remembered across reloads, so a reload shows the switch off until it is pressed.
Item 5's "calls no model" is superseded and its "raises nothing" holds. The source line for the level reads
"Live monitor · Haiku", and says it read the latest turns of the transcript, not that it judged the goal met.

**The remaining decisions.** The lane, cap, TTL, stops, `ended_at` and reload decisions are the
recommendations, taken as given. The ruling on Analyze against a tick is the owner's own, and the
level's floor is ruled in [its own amendment](#amended-2026-10-23-owner-the-haiku-levels-own-none-or-low-floor)
below, which supersedes the floor bullet here.

- **Lane.** A call the reader starts, under [DEC-28's widening](design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts),
  with its own notice kind `monitor` and a one-press off beside it. It is kept out of the unasked lane,
  which is off by default and whose 900 s per-session floor cannot meet a once-a-minute cadence. The
  20-minute banner is the re-consent.
- **Cap.** The monitor's own caps, apart from Analyze's `DAILY_CAP`: at most 30 ticks per session per TTL
  window, and a rolling 24 h cap across the board. Spending either leaves the other untouched. A tick
  skipped because the transcript did not change makes no call and costs nothing. Reservation follows
  `reading_policy`: charge before launch, never refund uncertain spend.
- **Analyze against a tick.** A press of Analyze while a tick holds the `reading_slot.claim` slot cancels the
  tick, and the press then takes the slot. The tick's reserved spend is not refunded, because it is
  uncertain. The owner decided this on 2026-10-23; it is no longer a recommendation.
- **TTL.** The clock is held on the server. The banner is due 20 minutes after the start or after the last
  Yes, and the deadline is 10 minutes after that. No answer by the deadline turns the monitor off with a
  note saying why, Yes resets the clock and No turns it off.
- **Stops.** Pause model calls and `--no-observer-model` both stop the monitor and refuse to start it.
  Pause cancels a tick in flight. Under DEC-28's opt-out, consent means "not paused": the monitor has
  no grant of its own for a reader to give. A browser records the `monitor` notice with the first charged call; terminal preparation only reads whether the notice is due. After admission succeeds and the terminal receipt exists, the start records the notice without a charge. A refused admission records no notice. A failed notice write leaves the receipt due, so the foreground still prints the disclosure. Two simultaneous first starts may both print it. A store that cannot say whether the reader paused refuses the call.
- **Sessions with no `ended_at` stamp.** The TTL banner is what stops the monitor. Idleness is not read as
  an end. A session that has an end turns the monitor off and disables the switch.
- **The level's floor.** Superseded by [the owner's floor amendment](#amended-2026-10-23-owner-the-haiku-levels-own-none-or-low-floor).
  The level is held to [DEC-17's shape contract](#dec-17-the-shape-contract) and carries no verdict.
  The model level is absent, not low, until a tick completes.

### Terminal monitor lifetime and accounting

The owner ruled on 2026-11-07 that a terminal-started monitor's per-session cap counts per
30 minutes of the session's work. The board-wide rolling-day cap remains the bound on a long
session. This amends [DEC-15's viewing-only permission](#amended-2026-10-23-owner-the-live-monitor-may-evaluate-on-a-cadence-while-the-session-is-viewed)
and [DEC-26's Live monitor rules](#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check).
The earlier terminal ruling (DRC-5095) also stands: running the command is consent. A terminal
holder has no 20-minute question, consent deadline or `unanswered` end.

Work means new facts admitted by `live_monitor.new_entries`, under the existing saved-goal and
transcript gates. The accounting periods are fixed, non-overlapping 1,800-second buckets anchored
at the first terminal monitoring start. They measure elapsed monitoring time in which work may
be checked, not accumulated CPU or busy time. Idle periods make no calls and end no lease.

At a boundary, advance by whole buckets before testing the per-session cap. Reset only charged
ticks. Keep spacing, transcript signature, seen fact ids, recent turns, the published level,
checks and findings. Rollover and tick reservation are serialized. Failed and cancelled calls
still count once reserved. A working loop that keeps producing new admitted turns eventually
ends `cap` at the unchanged 240-reservation rolling-day board limit.

A session has one lease and one spending stream, even when tabs and terminal holders share it.
A terminal holder must beat like a visible tab and lapses after the same 50-second grace,
including when it reports itself hidden. A dead sidecar cannot leave authorization spending
until the session ends. A terminal holder also ends on Stop, session end or disappearance,
Pause model calls, shutdown or a spent cap.

Browser consent keeps its own clock. Its deadline or No removes only browser holders; a
terminal holder can continue. Yes renews browser consent without replenishing a terminal
bucket. Joining or leaving never replenishes it, including when the last terminal holder
leaves tabs behind. A new browser joining a terminal-only lease starts browser consent then.
Terminal-only state publishes null `started_at`, `banner_due_at`, `deadline` and `confirm_by`.
Holder kind is fixed until that holder leaves; a beat, confirmation or repeated start cannot
reclassify it. A terminal start with neither saved intent nor a draft keeps the monitor on without checks until intent is saved. Saved outcome lines still allow checks, for terminal, browser and mixed holders. An already-running terminal command reads the focused board's published notice status without a new action, lease renewal or typed-command consumption.

The owner amended stop/restart accounting on 2026-11-08: removing the final holder still
cancels any in-flight check immediately and discards transcript signature, seen ids, recent
turns and published levels. It retains only the charged count, period anchor and last-start
time in the running server, shared with any reservation still settling. Off/on from the page
or terminal cannot refill the current period or bypass the one-minute floor. A restarted
monitor has no model level until a new check completes.

Browser accounting starts with its consent window and, across off/on, rolls at the original
period boundary. Starting again may establish new browser consent without moving that
accounting boundary. Browser Yes keeps its existing browser-only allowance renewal policy;
it does not reset spacing. Terminal periods keep their original anchor while their accounting
is retained. A first terminal joining after a browser period expires gets a fresh allowance,
while preserving spacing. Expired inactive accounting is pruned on a later monitor start once
its spacing floor has also elapsed; it keeps no session text. A server process restart resets
per-session counts, anchors and spacing. The durable rolling-day board ledger survives it.
Keeping whole stopped sessions was rejected because counts require no transcript content;
forgetting their counts would let repeated starts evade the cap.

### Amended 2026-10-23 (owner): the Haiku level's own None or low floor

The owner ruled on 2026-10-23 that the Haiku level has a floor of its own for "None or low", apart from
item 1's floor for the model-free estimate, which asks for a passing check. A model "None or low" stands
when Haiku cites at least one turn it was sent and the estimate shows neither of the blockers item 1
shares across both sources: **no failed check, and no unsettled later direction**. "Too little recorded",
including no passing check, does not block it, so a pull request created with no check run, read by Haiku
as None or low, is published as None or low.

- **The live-only shell blocker is not included.** Item 1 names a shell command that is neither a check
  nor read-only, run after a check's latest pass, as a blocker "for the live estimate" and not for both
  sources, so it binds the estimate alone. The estimate's other blockers (a check not recorded, a
  background run, an incomplete scan, entries not listed) are not item 1's shared two and do not block it
  either.
- **Where a blocker holds**, the estimate's own answer stands in place of the model's None or low: its
  raised level, or "Not enough recorded yet", never None or low.
- **The floor works both ways.** A raised estimate (Medium, High or Extreme) above what the model said is
  published over it, because a model reading a window of turns cannot clear a failed check it was never
  shown. A model that says Not enough over an estimate of None or low keeps its abstention.
- **The model level is published beside the estimate** as the fallback it replaces, with the estimate's
  reasons, so a page can say which one decided.

### Amended 2026-10-24 (owner): an Analyze reading's None or low may rest on recorded harness facts

The [helper amendment](#amended-2026-12-16-owner-helper-run-counts) extends this floor to a recorded return.

This extends [the 2026-10-23 ruling on the Haiku level's own floor](#amended-2026-10-23-owner-the-haiku-levels-own-none-or-low-floor),
which let the monitor's None or low stand with no passing check, to the stored reading's analysis level, more
strictly. It was taken under the owner's standing instruction to act on the lead's recommendations, after a
live walk where a session that used a skill and created a pull request read Consistent on its goal line and
still drew no level, because no check had run.

An analysis level may be None or low with no passing check when all of these hold:

- every goal line, and every outcome line, is Consistent, and none carries a `why`;
- every outcome line that is Consistent cites at least one recorded harness fact: a pull request created, a
  skill used (item 3's amendment of 2026-10-23), or a passing check as before, and not only the agent's or
  the reader's messages. A goal that stands alone as the one outcome line is read the same way;
- there is no failed check, no unsettled later direction, no departure and no unsettled claim, which is the
  floor's own blockers and unchanged;
- the scan is complete enough that the existing abstention rules do not already block it.

The agent's words alone still never lift the level, and a line resting on words beside one resting on a fact
keeps the floor off. A pull request or a skill does not age: it is a record that something was done, so a
later file write does not turn it into a pass followed by a change. The live estimate's floor (item 1) is not
touched; it still asks for a passing check.

### Amended 2026-10-27 (owner): a CI fact is a recorded harness fact

A pull request's CI state read under
[DEC-30](#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze) counts as a
recorded harness fact for the analysis level's None or low, the same as a pull request created or a skill used
in the 2026-10-24 amendment above. The other conditions of that amendment hold unchanged. A pending CI state is
never a pass, a head that moved past the session's commit does not settle the session's lines, and a session
that changed the CI configuration carries the caution DEC-30 names, so the floor rests on a CI fact only when
DEC-30 lets that fact stand. Later file writes in the transcript do not age a CI fact, and DEC-30 item 4's
head-equals-HEAD test is the only ageing it has. The live estimate's floor (item 1) is not touched.

### Amended 2026-10-27 (owner): text a reason quotes, found in a recorded check's output

A real session's evaluator quoted two CI rows from the last poll (`"coverage-gate pass"`, `"server-unittest pass"`)
and the card could only say it could not confirm the claim, because
[the verdict test](#amended-2026-10-22-a-goal-met-verdict-is-a-claim) reads a reason for file names, check kinds and
pull requests and nothing else. The test now also asks whether text the reason puts in quotes is in the output of a
check Compass recorded, and says where it is.

- **Where it may look.** Only the output the press already attributes to one recorded check
  ([DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) item 2, the single-check and
  no-other-printer rule, with the last-line reading of
  [DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)), for a
  tier 1 or 2 check whose latest foreground run came at or before the verdict, at or after the goal's own set
  time, with no later command that may have changed files. A read, a `WebFetch`, an `echo`, a command beside the
  check, a second check in the same call and a tier 3 command are never searched. The text searched is the last
  180 characters the press already holds for the check, redacted; the search reads nothing more and widens no
  allowance.
- **Why not anywhere in the transcript.** The evaluator read the transcript, so its quote is in some tool output by
  construction, and `echo "coverage-gate pass"` would satisfy a search of all of it. The only text that can say
  something is output a recorded check owns.
- **Which spans.** Double or curly double quotes only: a reason sets a file, a command or an identifier in backticks
  or single quotes far more often than a line a run printed, so those are not read. A span must be 12 to 180
  characters (the output searched is only the last 180) once whitespace is folded and case is ignored, and at most
  eight are looked for. A span made only of result words ("pass", "ok", "all checks passed", "no issues found") is
  ignored. A span the check's own command line holds is not found there, and neither are the `> ` lines a package
  runner echoes for its recipe (see [the 2026-10-28 amendment](#amended-2026-10-28-owner-a-stored-verdict-is-one-pair-the-producer-emits-and-pytest-lines-stay-searchable));
  a line the script itself prints is still the check's output and is searched. A span that
  names a remote job (the shapes
  [the 2026-10-27 CI job amendment](#amended-2026-10-27-a-ci-job-named-in-the-reason-is-not-a-local-check) lists) is
  left to the pull request's CI facts. A span that holds a credential shape or a redaction marker is never searched.
- **What it says.** "The quoted text is in the output of check #n", and the answer stays `unconfirmed`: output that
  holds a phrase is not a passing check, so this never yields `agrees` and never raises a level. It comes after every
  other answer, so a failed check still disputes and a written file or a passing check of the claimed kind still
  agrees as before. The stored `why` is `quoted-in-check` with `cites` the check entries and `quoted`, the count of
  distinct spans found (1 to 8). Nothing of the searched output or of the span is stored, published or sent. The
  search runs whether or not tool output is allowed, since it sends nothing.
- **Rejected:** searching every tool output (an `echo` satisfies it); searching a check's output for the quote and
  calling it agreement (a phrase in output is not a result); matching a quoted job name to a CI fact by its name,
  which stays with the pull request's CI facts and the number the reason names.

### Amended 2026-10-28 (owner): a stored verdict is one pair the producer emits, and pytest lines stay searchable

Two gaps in the verdict test, both measured against the producer rather than assumed.

- **Check, why and cites are one fact.** The stored-check validator accepted any listed `check` beside any listed
  `why`, so a record holding `agrees` with `not-found`, or `agrees` with `ci-passed` and no cites, read back and drew
  a pass nothing backed. The producer cannot emit those. It now builds its answer from one table
  (`goal_verdict.GOAL_VERDICT_PAIRS`: each `why`, the `check` it always comes with, and whether it always carries cites),
  and the validator reads the same table, so there is no second list to drift. A pass or a dispute that cites a fact
  needs at least one cite; `not-found`, `nothing-checkable` and the two removal tokens carry none.
- **A bad verdict is dropped, not the reading.** A stored verdict that fails any of this is left off and the reading
  renders without it, as one with no test does: the card says the claim is unchecked. Refusing the whole reading for
  a field that only adds a sentence lost the criteria beside it, and a dropped verdict never speaks for Compass.
  The stored pull request CI facts keep their own whole refusal.
- **Only the runner's own echo is stripped from a check's output.** The quote search removed every line starting
  with `> `, which also removed pytest's failing-source lines (`>       assert x == 1`) and made a quote of one
  unfindable. It now removes each line of the form `> ` and a non-space, wherever it sits: npm, pnpm and yarn print
  one per package and script, so a workspace run has several blocks, and the searched tail can start inside one.
  pytest keeps `>` and two or more spaces, so its source lines stay searchable, as does every line the script printed.
- **Rejected:** stripping nothing (the recipe echo would make a command's own text count as printed output);
  stripping by line count (a runner may print one or two lines).

### Amended 2026-10-28 (owner): a GitLab word is a remote word too

The remote-clause rule of the 2026-10-27 amendment "a CI job named in the reason is not a local check" read
GitHub's words only, so "the unit tests passed in the pipeline" was matched to a local test run. A clause
that says `pipeline` or `pipelines`, `merge request`, `GitLab` or `GitLab CI` (any case), or `MR` or `MRs`
in capitals, now claims nothing about a local run, as `CI`, `Actions` and `workflow` already did. `MR` is
read in capitals only, for the reason `CI` is: a lowercase `mr` is an ordinary token. The cost is that
"the data pipeline tests pass" reads as nothing checkable, the same accepted loss the rule already
carries for hyphen-joined local names.

The harness verdict's number match is bounded too: a pull or merge request number is one to ten digits, so a
reason with a digit run past the interpreter's limit names no request instead of raising.

### Amended 2026-12-16 (owner, #1610) A recorded creation can show the outcome

This amends DEC-26. A consistent outcome line can reach On track when a command passed
inside the reading window and its own output named the URL of the thing it created.
As with green CI, the level can cite that record even when the model cited only the
agent's messages. With no done lines the goal itself is the outcome. The agent's word
alone still leaves the level at Can't tell.

Claude Code can also record a created pull request in its structured command result.
That record counts within the same window, even if the agent only mentions the pull
request in passing. A push or a mention alone proves nothing. Later file writes can
age a test result, but they cannot undo a recorded creation. If a later successful
GitHub command deletes that same release, issue or project, its creation no longer
shows it exists. It can still show that the artifact was created. Closing the same
issue or pull request rules out "is open" and leaves "was created" intact. Compass
matches a GitHub URL or a number in the same repository. A merge counts as a close
when the command confirms it merged the pull request. Joining a queue does not count.

The list is closed. GitHub's commands are `gh issue create`, `gh pr create`, `gh project create`,
`gh release create` and `gh project item-add`. Linear's are `linear issue create` and
`linear project create`. The URL must name the corresponding kind of artifact on that
service and match the known repository, owner, workspace, project number or release tag.
`item-add` counts only where the CLI prints the new item's own link, which gh 2.107
does not. Its status text, node ID and the original issue or pull request URL do not
identify the new item. Help, previews, custom output templates and output shared with
a second command or substitution prove nothing. The fact records whether the output
qualified and whether a later command reversed the outcome. The matching key stays
in the collector. Compass never opens the link.

On December 16 the session created a project and issues, then added items and edited
the project. Those later commands aged the passes. The creation records still showed
what the session had made.

<a id="citing-the-outcome"></a>

### Amended 2026-12-16 (#1609) What a consistent outcome must cite

On December 16 the model cited three agent messages for a project the commands
had created. None mentioned the project. Both the short reading and the final
pass of a long reading now ask for the entry that shows the end state. That can
be a command and its result, a write backed by a check, or a pull request. A
write alone carries no passing result. Messages alone can show the requested
report itself. If the reader asks the agent to update an installation guide and
report back, the report alone cannot show the edit.

If the record leaves the outcome unsettled, the model should answer
`unverifiable` and give a lean when the cited entries point one way. The
rules for keeping a lean and for assigning a level stay the same. The two
widest headers in the byte tests now take 12,796 of 12,800 bytes and 9,756
of 9,856 bytes.

## DEC-27: the first view of a session is the goal, Analyze drift and the result

Decided 2026-10-11 (DRC-4855), on the Actions Front and Center project, in the milestone "Intent
and drift first". DRC-4856 to DRC-4866 build it. The owner signed every row below as recommended.

The question was what a new reader sees first. A reviewer who tried Compass on recorded sessions
said the interface is too complicated, that people do not know where to start, and that only three
things matter: the goal, a view of where the session drifted from it, and the analysis. They asked
for an experiment that keeps those three and removes the rest. The owner's direction of the same
day asked for the Copy ID, Copy link and Copy command buttons to go, a how-to popup beside the
feature, and a path to a result in as few clicks as possible.

Two principles decide every row. The first view of a session is the goal, one Analyze drift control
and the result; anything else is quiet or one press away. A privacy promise or an honest limit
moves and is never deleted: Discard everything, "What is sent", the off switch for readings and the
sentence about work the page cannot see stay reachable.

### The signed table

| # | Item | Ruling | Amends |
| -- | -- | -- | -- |
| 1 | Expected outcome | One optional empty line by default, labelled optional. "Add a line" and per-line Remove appear after use. The field stays: the level and the copied correction are built from it. | DEC-24 item 3 |
| 2 | The resume command after the Copy buttons go | It lives on Attention, the waiting panel and the project rail only, not on the session page. | The promise map's P2 "way back" clause and its line beside departures, NUI-5, NUI-8 |
| 3 | "Analyze again" | One run control per state. A second press appears only when new work was recorded or the intent changed after the result, and it names which. | The 2026-10-01 amendment "the result takes the button's place" (Q3) |
| 4 | The Direction question | Its summary shrinks to one line with the count. Keep still draws every direction whole before settling, so it keeps its two presses. | Nothing; the 2026-09-28 ruling stands and is part of the click budget |
| 5 | A typed goal on an ended session | The goal box says before the reader types that what they save now is kept but Analyze will not check the session against it; intent saved before the end and the goal taken from their prompt remain eligible (reworded 2026-10-23 so a new reader can parse it). Amended 2026-10-14: a confirmed save repeats the same caveat beside "Saved as a new revision." | The 2026-10-01 note on what a press says beside the button |
| 6a | Use your prompt | Stays visible beside the goal. It is the only way to choose a different goal on an ended session. | Nothing |
| 6b | Live monitor | Moves into More. It is off by default and needs no model. | DEC-26 item 4 (placement only) |
| 6c | Discard everything | Moves into More and stays reachable. | Nothing; SECURITY.md still describes it |
| 6d | What analysis does | Replaced by the "How Intent and drift works" popup. One explainer, not two. | Nothing |
| 6e | Delegated work | Moved into More and stayed reachable from Analyze drift. Amended 2026-10-21: the Drift card no longer draws the line, and the launches surface only in the At-risk item ([where it went](#where-everything-in-more-went)). It is an honest limit. | Nothing |
| 6f | Pause model calls | Moves into More. The promise map's off switch stays. | Nothing |
| 6g | Add to my intent on each activity row | Always visible on a row that holds a later direction. Amended 2026-10-12: a control that appears only on hover is one a reader never learns is there. DEC-24 item 3 needs it. | Nothing |
| 6h | "No terminal to raise" and its "Why" | Shown only when the session is blocked on the reader. | DEC-20 (the raise is primary when a session is blocked) |

The first view at rest holds about eight buttons, links and disclosure summaries: How Intent and
drift works, Use your prompt, the goal box, Save intent, Analyze drift (or the control the rules
make primary), What is sent, More, and the way back to Sessions. The optional outcome line is a
field and is not counted.

Amended 2026-10-12 by the owner: from 1101px wide the page is two columns, the session's activity on
the left and the Intent and drift panel on the right, level at the top. Below that it is one column
with the panel first, so the goal stays in the first view on a phone. The count above is the panel
and the page chrome. The activity column's own disclosures (About this record, Session facts and the
reports line) now also show beside it at 1280 by 800, and are held by the complete inventory of 14.

### Amended 2026-11-22 (owner): progress words by surface

The [DRC-5476 ruling](design-calm-compass.md#drc-5476-owner-ruling-2026-11-22) and its
[footer and filter follow-up](design-calm-compass.md#drc-5476-owner-follow-up-rulings-2026-11-22-fourth-round)
amend the display words in the signed table. The
[naming amendment](#amended-2026-11-22-owner-goal-goal-history-and-check-progress) covers
the goal and progress controls in that table. The
[Calm Compass status language](design-calm-compass.md#status-language) defines the four
level words and six distinct absences. DEC-17 rule 4, DEC-20 item 3 and DEC-26 items 3 and
6 continue to set the evidence floor.

| Surface | What it can show |
|---|---|
| Sessions row | One progress pill for a stored reading that found a departure (Slightly off course or worse). Otherwise the appropriate absence word or nothing. A live estimate supplies no row level. |
| Project row | The same stored-departure and absence rule. |
| Goal history | Goal revisions with no level. |
| Session header | A full level word when evidence permits one, otherwise the applicable absence. |
| Is it on track? card | A full level word with its evidence, or the appropriate absence. On track means "No departure found in what Compass read". The meter and Help explain all four levels. |
| Terminal status-line footer | The row rule. It may also say the Live monitor is on. |
| Sessions Filters | Progress check selects the level shown on each row. No goal yet uses published goal evidence. |

Not checked yet, Out of date and Goal too vague to check use the same far-right cell as the pill.
No goal yet stays in the Goal cell. The [row amendment](#amended-2026-11-24-sessions-progress-follows-the-saved-check)
sets the evidence boundary for each answer.

Codex sessions show neither a level nor a correction. The
[installed skill](../compass/skills/compass/SKILL.md) states the limit.

### Amended 2026-10-14: what the how-to, the live line and a late save say

Four sentences, each at the place a reader relies on it. None adds a control.

- The how-to popup says which lines a reading can settle and which it cannot. A command whose latest
  run, not piped into another command, fails settles a departure, and one that passes with nothing
  written after it settles a consistent. A statement about the whole tree, such as a folder limit, was
  not settled by a reading and the live estimate weighed it; a recorded write that breaks one now
  also departs ([the 2026-10-21 amendment](#amended-2026-10-21-the-record-settles-a-line)). The popup also carries the Claude
  reader's limit
  ([the DEC-21 amendment](#amended-2026-10-14-owner-the-page-says-the-claude-readers-accuracy-check-has-not-passed)).
  The 150-word ceiling above holds: the opened body now measures 146 words on Claude Code and Pi and
  150 on a harness with no reader, and the two additions were written to fit it.
- The reason for "Can't tell" stays inside Evidence, as this design keeps evidence one click away
  (owner, 2026-10-14; superseded: [the reason is now in view](#amended-2026-10-21-the-record-settles-a-line)). Its sentence for `check-does-not-show-it` no longer says "The check it cited":
  the producer empties a reading's published cites whenever it withdraws a verdict, so the page
  cannot tell a check that does not show the line from a write, or nothing, that was cited. It reads
  "What it cited does not show this: a departure needs its latest run failing, and a consistent its
  latest run passing with no change after it, both after the words you saved."
- The live estimate's line keeps "Reads checks and file paths, not what your intent says" (DEC-26
  item 1 quotes that clause) and adds that files written by shell commands, such as a build, are not
  seen. That is item 1's own record ("a file a shell command changes is not seen"); the command itself
  is not ignored, because a shell command that is neither a check nor read-only, run after a passing
  check, still blocks None or low.
- Signed-table row 5: on an ended session, a confirmed save repeats the goal box's caveat, in the same
  words, beside "Saved as a new revision.", and only there. The goal box still carries it before the
  reader types.

### The Sessions screen

Keep the "running" and "waiting on you" counters; move the "exact requests" and "reported blocks"
counters to Attention. Merge the two header disclosures, "How rows are split" and "Goal sources",
into the how-to. Keep all six columns: cutting NEXT or BLOCKED would change what the promise map
says about what a session plans next and whether it is blocked, and that is a promise change for
the owner to make on its own. The header carries one permanent orientation sentence and the
how-to button, which amends DEC-20's state table ("one screen-level sentence on a default run").
Sessions comes before Projects in the tab order.

### Measured 2026-10-11

The deterministic analysis level for an intent with a goal and no outcome line, on a synthetic
reading with no evidence: `levels.analysis_level(reading, evidence, outcome_lines=0)` returns
`not_enough` with the reason `no-outcome-line`, which the page words "Not enough recorded yet"
(DEC-26 item 1, rule L7: zero outcome lines is too little whatever the Goal says). A reading that
exists but is not well formed also returns `not_enough`, with `reading-malformed`. The model
reading itself poses the Goal and each outcome line as separate constraints (the shape contract's
rule 6), so an analysis runs on a goal alone and answers the Goal. What the model says to a goal
alone was not measured: that takes a model call under the reader's Allow and is part of the
verification walk.

### What it costs

A reader who adds no outcome line never sees a level on the pill: the analysis answers the Goal
only. The how-to says so, and says that one line gives a level. The result then reads "Can't tell"
unless the goal departs, which is a valid result and not an error (amended 2026-10-21: the card no
longer draws "Not enough recorded yet" for a reading, see
[a level needs a departure](#amended-2026-10-21-a-level-needs-a-departure)). A goal typed and saved after the end is still refused; a typed goal
saved before the end remains eligible. The note in row 5 says so before the reader types. Removing
the departure rows' Copy command retracts a clause of the
promise map, and this ruling authorises it. The click budget that follows from the rows is in the
milestone: three clicks for an accepted draft, four with later directions, four or five for a
typed goal.

### Session first-view build, 2026-10-12

The unblocked session header follows the goal and analysis panel, before Session activity; a blocked
session retains its header raise and waiting panel above the goal. More had six groups at most
(amended 2026-10-21: Delegated work left, so five, and the groups themselves moved out of More, see
[where everything in More went](#where-everything-in-more-went)):
Live monitor with its explanation, saved-word caveats and Discard everything, Pause model calls, Saved with Clear, and settled or unread later directions. The privacy disclosure,
model-request count and daily cap stay beside Analyze. The goal and primary fit at 1280 by 800 and
375 by 667; 320 px and the 640 px layout representing 200% zoom retain wrapping and document scroll.

The count-only Direction summary quotes no whole text, so even a sole short direction needs the
opening press before the settlement press. The first-view browser proof injects one extra button
and rejects it. The idle drafted fixture's visible panel text, excluding field values and closed
bodies, has a 90-word ceiling. The opened how-to retains its separate 150-word ceiling.

The fresh Claude Code fixture inventory below includes the session's project link and the Sessions
breadcrumb. Before: 19 controls across the page, 13 in the 1280 by 800 viewport. After: 14 across
the page, eight in that viewport. The activity disclosures remain below the first view in one column; none of
their sentences or controls are removed. (Beside the panel from 1101px wide, three of them showed in
that viewport under the 2026-10-12 amendment above; the 2026-10-19 reversal to one column supersedes
that, and Full activity is collapsed at the foot of the page.) The switch's accessible name is Live monitor.

| Button, link or disclosure | Before | After |
| -- | -- | -- |
| Sessions breadcrumb | First view | First view |
| Project link | First view | First view |
| No terminal to raise: Why | First view | Blocked only |
| How Intent and drift works | First view | How goals work, in the Goal card in read and edit modes |
| Use your prompt | First view | First view |
| Clear | First view | The Goal editor, beside Save |
| Remove line 1 | First view | First view |
| + Add a line | First view | First view |
| Undo changes | First view | First view, inert until there is something to undo |
| Save intent | First view | First view |
| Live monitor | Below fold | More |
| Analyze drift | Below fold | First view |
| What is sent | Below fold | First view |
| More | Absent | First view |
| About this record | First view | Below fold |
| Session facts | First view | Below fold |
| Command-shape reports: off | First view | Below fold |
| Why two cards | Below fold | Below fold |
| Intent log | Below fold | Below fold |
| What it keeps | Below fold | Below fold |

Correction round, 2026-10-12: the surviving departure's Steer back precedes the result's evidence
rows so it remains in the first view. Add a line shares the Save intent row,
removing one separate row before Keep. A used outcome has Remove beside its box. Keep precedes
the level and direction selector; the visible summary is the count, with its floor retained in
the accessible sentence. A blocked header limits the visible title to two lines, retaining the
full title in its text and title attribute, and moves its measured counts to Session activity.
The session age appends to the existing identity line, wrapping only when necessary at the
phone width. It uses the published start or the first message time, states that fallback in its
exact-local-time tooltip, and draws nothing when both are absent. It adds no separate metadata
block before the signed content. Storybook verifies phone wrapping; the retired first-view proof
is not a new measurement of this addition.
The first-view proof covers stored results, one and four
unsettled directions, short and wrapped blocked headers, and touch activity actions at desktop
and phone sizes; each placement and the touch fallback have a rejecting mutation.

### Amended 2026-10-19 (owner): one column again

The owner reversed the 2026-10-12 layout amendment above for the session page in the milestone that
adds a session summary. From top to bottom the page is the header, the answer block when the session
needs input, the Intent card, the What the session has done card, the Drift card, and a collapsed
Full activity section, at every width. The session page's More disclosure is retired, and every
control, sentence and limit in it gets a new home, so the principle above, that a privacy promise or
an honest limit moves and is never deleted, still holds. The record is
[DEC-28](#dec-28-a-model-may-summarize-a-session-and-the-summary-is-kept).

The owner signed this reversal on 2026-10-19 in the milestone "Session page: what the session did,
and where it left your intent"; that sign-off supersedes the 2026-10-12 layout amendment above.

#### Where everything in More went

The written inventory of the retired session More, by group in its order, with the new home of each
part. Nothing in it was dropped. The stories under `Sessions/One-column page` assert each row by role,
name or text in its new home, with three exceptions no fixture there reaches: What became of discarded
words, the armed confirmation of Discard everything (its offer is asserted), and Pause model calls
under the control where no popover is drawn (its place in the popover is asserted).

| More held | Kind | New home |
| -- | -- | -- |
| Live monitor switch | Control | Drift settings in the Drift card's heading ([the one-state amendment](#amended-2026-10-21-the-drift-card-has-one-state-at-a-time)) |
| "How far the session has moved from the goal" | Sentence | The Drift card's heading, under the title |
| "Shows a level after every turn, from checks and file paths, with no model call. The level shows here and in the header." (Claude Code, annotations on) | Limit | Drift settings, under the switch, as its description |
| About these saved words (the ended-session note and the binding sentence) | Disclosure and limits | How goals work, in the Goal card in read and edit modes |
| What became of discarded words | Sentences | The Goal card, beside the explainer |
| Discard everything, and its armed confirmation | Control and warning | The Goal editor, with inline confirmation |
| Delegated work, and the "still running?" check | Limit | Not on the Drift card (amended 2026-10-21): it was a bookkeeping fact about subagents tied to no line of the reading, and the reader had no action to take on it |
| Pause model calls | Control | Drift settings, and the "What is sent" disclosure beside what it stops; Resume model calls beside Drift settings while paused; under the control where no disclosure is drawn (a running analysis, no reader, the consent step, a route with no disclosure) |
| Saved · reads from, with its revision line, "Each save is a revision." and the binding key | Disclosure | The Goal card, in How goals work |
| What Compass checks against | Sentence | The Goal card, in How goals work |
| Clear | Control | The Goal editor, beside Save |
| Later directions: unknown, none or settled, with "Nothing here decides…" | Disclosure and limit | The Goal card, after How goals work |

#### Where the session technical details went

Amended 2026-11-23 (DRC-5522). **Show technical details** opens at the foot of the
session. Each tab opens inline. The old names below identify the controls and caveats
moved from the Drift card or the Activity log. `MoreIsRetired` shares its tab assertions
with `TechnicalTabInventory`. `SharedAiPause` and `TechnicalEvidence` exercise the
shared switch and the stored evidence.

| Previous home or name | Tab | What is there now |
| -- | -- | -- |
| What is sent, beside Analyze drift | AI use and privacy | A second What is sent disclosure with exact bytes, the route and recipient, model, remaining daily checks and the pull request read preference. The first copy remains beside the check and displays sizes in KB. |
| Live monitor, in Drift settings | AI use and privacy | The same per-session switch, with "Checks progress about once a minute while you watch", Live monitor · Haiku, and the provider, fallback and stop explanations. |
| Pause model calls / Resume model calls, in Drift settings | AI use and privacy | Pause all AI use / Resume AI use. It applies to every session and is the same server switch shown in Settings. Summaries stays nested under it in Settings and reads as paused when AI use is paused. |
| Next Analyze prompt and reading limits | Check settings | Prompt size limit, messages and checks kept, checks and files listed, transcript scanned and the route estimate and caveats. Settings still owns the adjustable values. |
| Long analysis options and Unfinished long analysis records | Check settings | Long check for very long sessions and Unfinished long checks. Their limits, preview, recovery and discard caveats stay with them. |
| Reading evidence, What the analysis read and Mark as inaccurate | Evidence | The stored check's cited entries, interpretation, claims and What the check read. The progress card holds This reading looks wrong. |
| How it landed, Command-shape reports and Notifications, in Activity log | Reports | Each keeps its sources and caveats. End evidence and who claims it finished stay distinct. |
| Full activity | Activity log | The numbered session record and its filters. The first-layer quotes link opens Evidence and focuses the first citation. From Evidence, a citation can open Activity log and Back to the finding returns to that citation. |

The privacy summary uses the route's destination for session words. It shows when the
daily count is unavailable. What is sent labels the route's prompt estimate separately
from the saved prompt size limit in Check settings. The view-only sample explains why
live settings are unavailable without asking for them.

Evidence uses the progress level names from the glossary. It carries the annotation
store's notice when the store cannot be read, the caveat when a goal has changed, and
the visible inaccurate mark next to Undo. The cited total counts unique IDs in the
stored check. A citation can open an entry once it is available in the Activity log.

The activity column becomes **Full activity**, collapsed at the foot of the page. It keeps CURRENT
ACTIVITY, the numbered list newest first, subagents, session facts, the current task, health,
tasks, command-shape reports, notifications and How it landed, in that order, and a blocked
session's measured line. The header gains a status dot beside the state word, which now leads the
measured line ("working · running Bash · turn started 3m ago"); the raise control, the drift pill
and the reading cap banner stay where they were. A finding's citation, drawn as "Show cited entries in
Full activity" when this amendment was written and since replaced by each cited entry's own number
(see the departure-card amendment below), opens the section, reads older record pages until every cited entry is held, the
record's start or the page cap, and moves focus to the first cited row. It is offered while any cited
entry is unloaded and the record has older pages, whatever the intent's current window, so a retained
reading that cites an entry from before that window keeps its way there. An entry no page returns is
named in a status sentence, which takes focus instead. The sentence says the record does not list the
entry only when the read reached the record's start; a read the page cap or a failed page ended says
it stopped short and that Show more may load it. Where every cited entry is held but the reading's own
window, request or limit sets them aside, the sentence says that. The sentence answers one press on one
reading: a later press, a new reading or another session takes it down, and a read that ends after a
later press began publishes nothing. Escape on the row, the sentence or "Back to the finding" returns
focus to the citation without leaving the session page, and both moves scroll without animation when
the reader prefers reduced motion.

### Amended 2026-11-22 (owner): the Session page has two columns from 1100 px

The [DRC-5491 ruling](design-calm-compass.md#drc-5491-owner-ruling-2026-11-22) reverses the
one-column-at-every-width decision. The
[breakpoint ruling](design-calm-compass.md#drc-5491-owner-follow-up-ruling-2026-11-22)
sets two columns from a window width of 1100 px. The
[header follow-up](design-calm-compass.md#drc-5491-owner-follow-up-ruling-2026-11-22-fourth-round)
puts the title, state and Check progress across both columns, with the two columns
starting below. Goal, Is it on track? and What's happened so far go on the left. Right now,
At a glance and Project go on the right. Below 1100 px the order is Header, Goal, Is it on
track?, Right now, What's happened so far, At a glance, Project.

Steer back stays editable and keeps "Compass never sends this for you". Use your prompt
stays visible beside Edit goal in read mode. The direction question stays on Is it on
track? with Add as a line, Make it the goal and Leave it. Its presentation goes through
Storybook sign-off.

### The Goal and progress cards, 2026-11-23

The card and session header share the eligible progress level. The header says "so far" for a
working session or a reading of work in progress. A mid-flight reading keeps that distinction
after the session goes quiet. A stale or withdrawn reading draws no current level. A newer check
that produces no reading also leaves the earlier level out, and any finding still shown is
identified as coming from the earlier check. A cited departure can stand on its own without a
level, including on Codex. A completed Live monitor check with too little evidence says Too
early to tell. An enabled monitor that has yet to complete a check says Not checked yet.

A past finding can support a secondary Steer back action if the check still applies to the saved
goal. A changed goal withholds that action. An edited correction stays open for copying across
either change. The two-sentence correction starter uses the first departing saved line when no
goal is saved. The structured correction remains available to existing callers.

The Evidence shortcut counts distinct stored citations for the visible findings. It focuses the
first citation it can show. The requirement for a resolvable citation still applies before a
departure can appear. The direction question dates the later message and quotes it for the
reader to interpret. How goals work opens in either Goal mode, and the read-mode prompt picker
can explain an empty or unreadable record.

### Amended 2026-12-14 (owner): new work keeps the earlier level

A reader pressed Check progress on a running session with six subagents and never saw a level. The
check recorded entries up to the moment it read, and the session wrote more before the check was
saved, so every check was out of date at once, and Out of date drew no level. The owner ruled on
2026-12-14:

> When a check is out of date only because the session wrote newer entries (stale kind `work`),
> the card, the session header and `--drift` keep its level, marked as earlier, with the time it
> was read, under Out of date. A goal that changed after it, a withdrawn check, or a newer check
> that was withheld still shows no level. The Sessions row, its level chips and the footer are
> unchanged. This overrides the 2026-11-23 and 2026-11-24 rules for this case only, and matches the
> Paseo ruling on #1422.

The drift view keeps `pill` empty while a check is out of date, so nothing that reads the current
level changes. It publishes `earlier_level`, the level and `read_at` of the stored check, only where
the stale kind is `work` and every other gate the pill takes passes: a readable annotation store, no
draft over the goal, no newer withheld check, and a level the saved evidence record still holds
([the record of what a check read](#amended-2026-11-24-a-stored-check-keeps-the-record-of-what-it-read)).
A changed goal, a withdrawn check, a newer withheld check, an unreadable store, a record that no
longer matches and every Codex check publish none. The card prints "Earlier level: Off course ·
read 14:56" under Out of date and keeps Check progress again. The session header prints the same
words in grey where the current level would sit. `--drift` prints "Earlier level: Off course (read
14:56)" under Out of date. The Sessions row reads `stale` before it reads any level, so it still
says Out of date, and its chips and the footer count nothing new.

### Amended 2026-11-24 (owner): Check progress in Is it on track?, filled wherever it can run

A goal with no check said Not checked yet in Is it on track? and offered no way to check. The card
now draws the header's press as well: Check progress before any reading, Check progress again
after one, with the same Uses AI note. It is the same press, not a second path. Both copies render
the shared run control from the same board, so the daily cap, paused AI use, consent, a refusal
beside the press, a running check and the no-reader case decide both at once, and the pending key
makes both busy while a press is in flight. The card's copy is drawn exactly when the header's is.
Its weight follows the card: primary before a reading when nothing else in the card is primary,
otherwise outlined, so a later direction's question, Steer back and the raise for a waiting session
keep the card's one primary. The header's copy is now the filled primary whenever it can be
pressed, including over an unsettled direction and for Check progress again, as the canvas draws
it; a refused press takes the calm refused look in
[the Calm Compass record](design-calm-compass.md#the-session-page-follows-the-canvas-2026-11-24).
This narrows the [primary-control hierarchy](#what-the-session-page-build-had-to-decide) for the
header only: the header and the card can each show one filled action.

### Amended 2026-11-24: a stored check keeps the record of what it read

The level of a stored check is recomputed on every request from what Compass can read now (DEC-26
item 6, amended for [the check record](#owner-ruling-2026-12-14-the-last-twenty-progress-checks)).
That failed open whenever the evidence that held a level back went missing. A later direction that only semantic history still held came back as "no
direction" once the history file was deleted, emptied, corrupted, oversized or pruned at 24 hours.
Later work that made a check out of date disappeared when the transcript was truncated and history
was lost. A direction filed under a `path:` project key was never read again under the `git:` key
that replaced it. Each case let a departure show Slightly off course again. The adopted direction
(DRC-5543, designed and adopted 2026-11-24) is that a check saves a word-free record of what it read
and a level stands only while that record still matches.

The record, `reading_evidence`, sits on the annotation entry beside the assessment and is written in
the same entry write. It has five parts:

- `read_at`, which ties the record to its own reading;
- `project`, a digest of the project key the check collected under;
- `history`, the semantic-history bucket's lineage and generation after the check's own update;
- `transcript_bytes`, the size of the transcript the check stamped before it read;
- `direction_at`, the latest direction time, with `directions` holding each fact id
  and time so a prune cannot hide another message at the same moment.

A Not accurate mark is not a part. It is on the same entry already and is read live.

A prune keeps a bucket's lineage and raises its generation. That covers the 24-hour age prune, the
512-event count prune, and the size prune that keeps the whole file under the store's own 1 MiB read
cap by dropping the oldest events first. A deletion, an emptied or unreadable file, a file over that
cap, an eviction past the project cap or a rewrite by an older build starts a new lineage. That split
is what tells a legitimate prune apart from a loss. The deferred read-time revalidation, which looked
for saved event ids, could not make that distinction and was rejected for it. The history store reads
up to 1 MiB, not the 64 KiB cap its other state files share: one busy project's day of directions
filed 123,903 bytes after a single check, and a file the reader refused would have withheld every
stored level on that board.

The focused route runs the gate for the session page, the served Drift view and `--drift`. A level is drawn only when the record is present and
readable, belongs to this reading, names the same project, the bucket keeps its lineage at a
generation no lower than recorded, and the transcript has not shrunk. The recorded direction must
also be settled, by the current goal floor or by a Keep given since. Any mismatch, missing part or
error turns every level, On track included, into no level. The reason reads "A later direction of
yours is unsettled." while a recorded direction is still open, and otherwise "What this check read
has changed since, so it shows no level. Check progress again." A check that cannot capture every
part stores no record, and its level is withheld. The [Sessions progress amendment](#amended-2026-11-24-sessions-progress-follows-the-saved-check)
applies the same gate to cached row answers.

Readings saved before this record existed carry none, so they show no level until the session is
checked again; nothing migrates them. A migration would have had to guess what an old check measured
against from evidence that might already be gone, which is the leak this closes. This was a
coordinator decision on 2026-11-24, as was the wording above, and the owner may overrule either.

The served Drift view and the terminal also take the page's own pill gates: no level while the
reading is out of date, while a check newer than the reading was withheld, or while the annotation
store cannot be read, and a stored reading keeps the level slot even when it supplies no level. The
terminal's "Earlier level" line is gone with that: an out-of-date reading prints Out of date and no
level, as the page draws none. The [owner's 2026-12-14 amendment](#amended-2026-12-14-owner-new-work-keeps-the-earlier-level)
brings the line back for a check that only new work made out of date, behind this same gate.

Four gaps are accepted and named. The restore gap is the owner's decision of 2026-11-24; the other
three are coordinator decisions of the same day that the owner may overrule.

- A transcript rewritten to at least its size at the check, with history intact and the later work
  recorded only as tool calls, leaves no trace the record compares: the size check passes any
  transcript at or above the recorded size. Closing it would need a durable transcript high-water
  mark in the history bucket.
- A restored older copy of history catches up within a few polls; the owner accepted this as a gap
  on 2026-11-24, since restoring Compass's history from a backup is rare and deliberate. A restored
  copy keeps its lineage and carries a lower generation, so the first poll after the restore
  withholds the level. Every focused poll raises the generation, though, and once it reaches the
  recorded one the level shows again. Reaching a missing direction that way takes a partial restore
  of the history file together with a transcript rewrite. Closing it would need a high-water mark
  kept outside the history file.
- A project that changes key and changes back is read against its first key's bucket. A check
  recorded under key A withholds while the project reads as key B. If the project returns to key A
  after later work that only key B's bucket saw, and the transcript is back at its check-time size,
  the level shows again.
- Two dashboards that share one home can lose a history write to each other. The history store's
  lock is per process, so one dashboard's write can replace the other's without breaking the lineage,
  and the record cannot see events dropped that way. The annotation store holds an OS file lock for
  this reason; the history store does not.

### Amended 2026-11-24: Sessions progress follows the saved check

The coordinator applies DEC-26 to the far-right Sessions cell. A saved departure shows
Slightly off course or Off course while its evidence still matches. Out of date and Goal too vague
to check are plain text. A goal that no check has read can show Not checked yet. The cell shows one answer at most. Codex rows and
live estimates supply no level. While a peer dashboard is checking, the standing saved answer can
still show. The level chips select rows showing the corresponding pill. All four Progress check
chips stay enabled on readable annotation boards and carry no counts.

The row uses the same focused derivation as the session page. It keeps the result in process
memory, including when that derivation reuses its view. A poll verifies a matching row input
digest and reading time, a readable annotation store, the absence of an overrule, the saved
evidence record, and the transcript's identity, accessibility and file metadata. Only Out of date
can survive transcript growth. The gate opens no transcript. A memo expires at 300 seconds.
An unknown answer leaves the cell empty until the focused derivation can prove one.

The owner approved warming that memo in the background. The server takes at most four rows per
pass and stops starting work at the pass deadline. It checks that the saved evidence still holds
before running the focused derivation. It uses the existing collection and skips model calls,
live estimates, Live monitor leases and history updates. Between messages it gives board collection
priority. When the published answer changes, it invalidates the board snapshot after the pass.
`--sessions` uses the same published progress answer. The Claude Code footer uses the row's
departure level. Its writer rechecks the published proof before refreshing an idle footer. No
level is saved with the assessment.

History-only changes that preserve lineage and do not change the transcript can leave an answer
standing until the memo expires or the page is opened. POSIX change time catches in-place rewrites
that preserve size and mtime. On Windows, creation time cannot detect those rewrites. After expiry
the focused page or the warmer must derive a new answer. Each dashboard warms its own memo.

### Amended 2026-10-19 (owner): each departure is a card

The 2026-10-15 feedback read "2 departures" above two "Model assessment" blocks as something it did
not know how to read, and read "Analysis at 22:27" as a time inside the session. The Drift card's
result is now drawn as the design file draws it. Nothing about the reading changes: the producer,
what it stores and the page's evidence rules are as before.

- The card header names the model, from the stored stamp's `<model> · read at` shape and nothing
  else, and "Analysis last run HH:MM" from `read_at`. The header is the one place on the card that says the
  read time: the level's analysis line and What the analysis read leave it out (amended 2026-10-21).
  A refused or malformed reading draws no header line.
- Under a departure the answer reads "Departs from your intent" with its count, then one card per
  departure in the reading's order. A card's label names the constraint ("Departure · Goal",
  "Departure · Expected outcome 2", numbered only where more than one line was read). Its headline is
  the constraint's own saved words, because no model writes one
  ([DEC-28](design-session-summary.md#the-ruling), answer 7). What is the cited entries, each as its
  activity number and the kind of entry Compass names ("failed check", "Agent message", "Your message"),
  never the entry's own summary: for a message that is the agent's or the person's text, and an agent's
  "Done" would then stand inside the result. Why, under "Why Compass reads this as
  drift", is the stored `detail`, the one string the model wrote. The ruled status ("Departs;
  evidence #n") follows, and the line's label, full status, limit and each entry's recorded time and
  source stay one press away under Evidence. "Model assessment" and "Read intent:" are gone; the
  headline carries the read words.
- The shape already guarantees that a departure holds at least one cited entry: a row with no resolved
  citation is demoted to can't tell, so no card stands on nothing a reader can reach.
- Every other line follows a divider as one quiet row, in the words `resultStatus` and `claimStatus`
  already used: not reached at this stop, consistent with a check, the agent or the session, can't
  tell, nothing shown, and the claim states. The reason for can't tell stayed inside Evidence, as the
  2026-10-14 ruling kept it; [the 2026-10-21 amendment](#amended-2026-10-21-the-record-settles-a-line)
  supersedes that. A contradicted claim keeps its
  explanation in view, or "No explanation was retained for this assessment." where none was stored,
  and its cited entries' records under Evidence. A claims row the shape withdraws is not
  drawn, as before, so a claim the page cannot place has no row of its own.
- Each number replaces "Show cited entries". It opens Full activity at that entry, with every entry
  the finding cites marked, and "Back to the finding" returns to the number. Where no cited entry is
  held yet, "Load the cited entries" keeps the press that reads older pages.
- Steer back follows the rows, and its weight is unchanged: primary under a departure, or under a
  failed check with no reader, never for a claim alone, and not while the session waits on the
  reader. Update intent instead stays beside it, and the correction still opens in place.
- Mark as inaccurate and What the analysis read share one footer row, with their effects and Undo.
- The question before a later direction, a missing reader, a refused or malformed reading and the
  departures raised while you were away keep their behavior and their place.

This supersedes the layout of [the 2026-10-06 amendment](#amended-2026-10-06-owner-assessment-explanations-and-recorded-signals)
for a departure's explanation and citations, not what it shows.

### Amended 2026-10-20: the answer first, and What quotes the entry

A fresh-eyes usability review of the built page found that the Drift card buried its answer: the
monitor's description, a range line, a goal-source note and a status line stood between the heading
and the departures, and What gave "#5 Agent message" while the line the departure is about sat
behind Evidence. Nothing about the reading changes; these are placement and wording.

- One plain sentence leads the card: the analysis level's word, the count of departures and what
  and when they rest on ("Medium: 2 departures, both at the agent's message at 09:15."), derived
  from the stored reading and the entries it cites. "Can't tell" and "Not reached" carry no level
  word, so the sentence never reassures where the reading could not settle. It is not drawn over a
  running analysis, an unreadable reading or one marked inaccurate. A tentative lean
  ([owner ruling, 2026-12-01](#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell)) leaves
  this sentence as it is and is said beside the Can't tell it qualifies instead.
- The level meter follows it in every state, including while a later direction's question stands.
- What on a departure card gives each cited entry's own words, attributed and quoted ('Agent said:
  "…"', 'You said: "…"', "Failed check: …"), bounded and on one line, with a check glyph said as
  "[check mark]". This amends the 2026-10-19 amendment's "never the entry's own summary" for
  departure cards only, on the strength of the attributed-speech ruling: quoted and attributed, an
  agent's "Done" reads as the agent's. Quiet rows keep the entry's kind, so a line read as consistent
  never stands beside the agent's own "Done". The owner may reverse this; the switch is one
  argument (`CitedEntries` `quote`).
- "Departs; evidence #n" is said once, inside Evidence. The analysis level's entry range and reason,
  and the goal-source note ("The adopted source was found…"), are under What the analysis read. The
  Live monitor's description is the switch's helper text.
- Evidence heads with the line's label in a sentence's case, then "#n · Agent message · HH:MM", with
  the record-type tag under Source and recorded times in the reader's local zone.
- The count beside the control reads "N drift checks requested": the store counts readings alone,
  and "model requests" read 2 beside four model calls once summaries also ran.
- Pause model calls, or Resume model calls while paused, stands in the card's head in every state.
  A press on the copy inside What is sent closes that popover. While paused, Analyze stays in its
  place, refused, rather than becoming a second Resume.
- A stale result's banner names the reader's message it predates ("This check is from before your
  09:20 message."), and its one run control reads "Check again". A later direction's question still
  owns the only run path while it stands, as DEC-27 rules.

### Amended 2026-10-21: a level needs a departure

Three walks of the session page (a finished session, a mid-turn reading, a consistent reading)
found the Drift level reported where the reading found nothing to report: Medium in the bar and
the header with "Can't tell" on every line; Medium left standing after a later reading cleared the
departure it rested on; and, on the other side, "Not enough recorded yet" behind "Why not None or
low" over a reading whose every line was Consistent. This is the repository's "structurally
present default" invariant: a level was a field every reading carried, so it said something about
the schema and not about the session.

The rule: the page draws a level above None or low only beside a departure the reading it shows
carries, counted after the page's own rules (a departure whose citation the record does not hold is
not one). It reads the departures from the same shape the departure cards and the answer read, so
the level, the count and the cards cannot disagree.

- `levels.analysis_level` is unchanged. It still reads Medium from a contradicted claim or a pass
  followed by a change and High from a failed check, and publishes the reasons; those stay data. The
  page withholds the level in `analysisLevel` (`frontend/src/drift/level.ts`), the way it already held
  "None or low" to its own rows. A failed check is still said: the answer reads "A check failed at
  11:03." beside the level's absence, and a contradicted claim keeps its row. This re-rules the
  2026-10-20 amendment's wording that a Medium with no departure "says why the level stands", and
  the sentence of the levels build that a level could read Medium beside "Can't tell".
- A stored reading that stands owns the level slot, with a level or with none. With none, the
  live estimate does not draw in its place: it reads checks and file paths and never the intent, so a
  Medium from it beside a reading that found no departure is the same claim in another source's
  voice. The live estimate draws when no reading stands for the saved words, and keeps its own source
  line there. This reverses the 2026-10-04 sentence that an analysis of "Not enough recorded yet"
  does not replace a measured live pill.
- With no level, the card draws no bar. The one answer sentence says what the reading did find, and
  where every line is Consistent and the level is held back it says why in the same sentence ("Nothing
  found against what it read, but no level is drawn: a line of your intent is not shown by any
  check."). The "Why not None or low" disclosure is a live estimate's alone. When the page itself
  holds a server None or low back, it adds the row that held it as a reason.
- The header pill says "so far" while the session runs, and when the reading it shows read a running
  turn, because a running session's level can still move and a mid-flight reading covers only the work up
  to it. A state the board does not publish claims neither.
- A departure that clears is named once, on the reading that no longer finds it ("The departure from
  the 11:02 reading no longer holds."), with the count where there were several, and where a reading
  departs less often than the one before it, with the difference: two departures that become one name
  the one that went. A departure that only moved (the same count, worded or cited differently, with no
  correction pasted between) was no clear, because a model words one finding differently each time it
  reads; amended 2026-10-21 (the edges of recognising a pasted correction, item 3), a departure replaced
  by one that shares neither its reason nor a cited entry is named. Without a correction the count is
  the larger of the fall and the departures replaced one for one, never more than were no longer found
  or than now stand, so a reworded survivor never overstates what the tab watched. A correction pasted between the two readings keeps
  its own rule: each departure it named that no longer stands is named, with another standing or not.
  The page holds the
  earlier reading's departure count in the tab and says nothing it did not watch, so a reload
  names nothing. Storing the earlier departures with the reading was rejected: it is a new published
  field declared in five places (the invariant above), it would name the clear for as long as the
  record lasts, and the owner's complaint was a silent change between two readings the reader watched.
  The line does not say why the departure cleared, because nothing the page holds says.

What this does not claim. The withheld level is a correction of what the page draws and not a
measurement: a session with a failed check and no departure draws no level at all. The owner may
prefer the live estimate to keep drawing beside such a reading; that is one expression in
`buildModel` and `DriftLevelView` (`analysis ?? estimate`), and the four behaviours above are
asserted by `LevelNeedsDeparture.test.tsx`, `ClearedDeparture.test.tsx`, `verdict.test.ts` and the
stories under "Drift / A level needs a departure".

#### Clarified 2026-10-21: the edges of the departure-backed level

Three cases the main rule left open, each said only where the page can show it is true.

- A reading that stands with no level owns the level slot, so a live estimate the reader switched
  on, with a level to draw, is hidden behind it. The card says so under the verdict ("The live
  estimate is not drawn while this reading stands: it reads checks and file paths, never your
  intent."), without naming the hidden level, because naming it would draw the Medium the rule
  withholds. It says nothing with the switch off, with no live level to hide, or over a reading that
  draws its own level.
- An empty verdict early in a session says it is early. The answer must be the empty one ("Can't
  tell from what was read.") over a line that names an expected outcome, the reading must not be of a
  finished session, and the record must have been read from its start, because a start the page cannot
  see would make "early" a default (the invariant `AGENTS.md` calls a structurally present default).
  The span is the first entry the page holds to the end of what the reading read, and it is early
  under ten minutes: a judgement, not a measurement, set where a session has usually not yet run a
  check. It names that span ("Early: this reading covers only the first 8m of the session. Read again
  once it has run its checks.").
- The how-to, the skill and the promise map said "Not enough recorded yet" is normal until an expected
  outcome line is added. The card no longer draws that level for a reading, so the sentence now says
  what a reader sees: with no expected outcome line, no level, and "Can't tell" unless your goal departs.
  "Not enough recorded yet" stays the live estimate's word.

A departure that moved is named as replaced even where no correction was pasted, as the amendment on the
edges of recognising a pasted correction records; the decision that stood here was reversed there.


Amended 2026-11-06 (owner, the terminal shows what the page shows): the page's rules above were applied
only in the page, so a terminal that printed the server's published fields would show a level and a
departure the card holds back. The server now publishes the card's own answer for terminal surfaces as
`sources.work.drift_views` (one row) on the focused `/api/project-context` answer, beside
`analysis_levels` and `live_levels`. The full Drift view stays in that focused response. The
[Sessions progress amendment](#amended-2026-11-24-sessions-progress-follows-the-saved-check)
describes the separate progress answer published on a row. The Drift view is a port of the page's
derivation (`drift_view`), not a second
opinion: the page writes the expected views from a named corpus and a seeded generated one, and the
Vitest and Python suites both read them, so a change to the page's rules rewrites the expected values
from the page and the port follows. What "the page" means for a terminal is the page as freshly
loaded: no unsaved typing, the focused context's entries merged by fact id with the newest page of the
session's record (the fifty entries the page requests on opening a session, read the way
`/api/session-record` serves them), no Show-more pages after it, and the Live monitor counted on exactly
while the server's lease stands, since a terminal has no tab to hold the switch. A first version read
the context alone, and the context carries only a bounded window of facts, so a line resting on an
earlier agent message printed as can't tell, uncited, where the page drew it as not reached and cited the
message (measured on a stored Claude Code reading, 2026-11-06). A citation older than that newest page
still reads as can't tell where a tab that pressed Show more may show the departure, which is the
direction the shape contract calls safe. A page that is not `ok` is not merged, as the page does not
merge an errored one. The
field carries closed tokens, ids, numbers and the reader's own words, never a sentence of the page's.
It has no harness gate: Codex gets its line states, departures and earlier departures, and no level,
because no analysis level is computed for it. The page keeps its own implementation; making it read
the server's field would change the bundle and the recorded oracles, and was left for later.
Correction and the Python view share `reading_records.author_of` and `reading_records.unsettled_direction`:
a person's gate decision counts alongside their messages, and a copied Compass correction does
not. Settlement includes its timestamp; a reading includes directions at its cutoff. Both the
page and the Python view carry the draft-aware open set into the cutoff check, so saving only
outcomes cannot move that check past an open direction of the draft. The shared corpus asserts
message IDs for saved goals, outcomes-only saves and drafts, as well as the page's visible result.
Its named expected views cover every reachable drawn level/source pair, both freshness outcomes
when an older reading lacks `evidence_through`, and no Extreme analysis. Two real-server exchanges
hold the attached view to the page and terminal: one withheld departure and one drawn Medium.

A focused view that cannot be built now publishes `state: unavailable` with one of two closed
reasons: `derivation-failed` or `identity-not-unique`. The terminal says which failure occurred
on every view read, including after a reading finishes, and exits non-zero without a reading banner,
outcome lines or model provenance. An older dashboard with no view field remains a separate
compatibility refusal. Non-dictionary sources, work and semantic inputs count as absent; an
unexpected projection failure publishes `derivation-failed` while preserving the context response.
The server reuses up to 128 derived views per application (or the configured cache limit, if lower),
keyed by content digests of the derivation inputs: the session's intent and state, annotation
settings, routes, context facts and levels, monitor standing and level, and the newest record page.
Collector elapsed-time fields and observation clocks do not enter the derivation. The cache keeps
views and digests, never record pages; it clears when the server exits.

The remaining shared terminal wording is held to the page by
`frontend/src/drift/terminalWordingParity.test.ts`, which writes
`frontend/test/fixtures/terminal-wording.json` from the page's strings and derivations over the
recorded server exchanges and sample summary. Python consumes the same expectations for the
drawn Medium view, press and
level words, refusal reasons, and summary text, coverage notes and update messages.

A terminal interrupt remembers whether the press answered and which job, if any, this invocation
positively started. After an interrupted POST it makes one bounded board read and reports running,
absent or unknown; a same-session job found there is never treated as owned. Once the tracked job
leaves the board, an interrupt says it ended without promising a result. Only a job identified in
this invocation's successful press response may be cancelled.

### Amended 2026-10-21: a running turn is unfinished

A reading taken mid-turn reported a departure because "the session ends with the probe still
showing wrong output, no rerun and no push", while the agent was running that rerun. The reading
was read at the mid-flight scope, which the prompt already tells the model covers the work so far
and gives it `not_reached` for; it answered in the shape of a final reading anyway.

Decision: a guard in the resolver, not a change to the prompt. The non-final header has 27 of 9,216
bytes spare, a changed header needs a fresh qualification before a scored result stands (the
2026-10-06 clarification), and no number of added words makes a model reliable. The producer already
applies every other rule that way, so a departure that does not hold never reaches storage.

The guard (`reading_rules._while_running`, applied by `reading_verdict.resolve` after each constraint's own rules):
at the mid-flight scope, a departure on an intent line whose every citation is words (the person's
or the agent's own messages) is stored as `not reached at this stop`, with its explanation kept as
what the record shows it waiting on, when work is going on after the latest of those words. Work is
going on in two ways:

- A call is still in flight, in a Claude Code session only. A call has no entry until its result
  arrives, so the press reads the transcript itself for the newest call it has no result for (`claude_checks.claude_open_call_at`)
  and passes its time to `resolve`. A question put to the reader is not work going on, and a message
  the reader sent after a call closes it: an interrupted call is never answered, and nothing is
  running then. Nothing is stored; the call is read at press time and used once.
- A check or a write recorded after the words **bears on the line**. A goal has no narrower meaning
  than the whole session, so any later check or write bears on it. An outcome line that names a path or
  claims the result of a kind of check ("the tests pass") is borne on only by a check that covers it
  (`covers_line`) or by a write to a path it names; a line that does neither cannot tell one piece of
  work from another, so any later work bears on it. A lint pass beside "the tests pass", or a write to
  a docs file beside a line about `src/probe.py`, leaves the departure standing.

Everything the 2026-10-04 amendment says unfinished work does not excuse stands:

- A citation that shows work, a failed check or a write, is what the departure rests on and the
  guard leaves it. A failed relevant check is still a departure, with a call in flight or not.
- A stall stands: with nothing in flight and no check or write that bears on the line recorded after
  the cited words, nothing kept going.
- The claims row is untouched; a contradicted claim is not unfinished work.
- A last-turn or final reading is untouched: the turn is over.
- The idle press that reads mid-flight (an idle session with no recorded finish) is covered by the
  recorded half of the guard, as a running session is, because both are read up to their last
  recorded entry. It is not covered by the in-flight half: the session is not running, so an
  unanswered call there is an interruption, and `produce` asks for the call only of a running
  session.

What it cannot see. The in-flight half is Claude Code's alone: the press passes `produce` the lookup
only for a Claude Code row with a transcript (`http_press`), and every other harness is held by the recorded
half. Extending it was not done: each harness records an unanswered call differently or not at all, and a
lookup that reads one wrongly would excuse a real departure. A call in flight is read from the tail of the transcript the press reads, so a
call older than that tail, or one a subagent runs in a transcript of its own, is not seen; the
subagent's launching call in the parent is. It is an assembly control, not a measurement of model
accuracy: the case is a recorded shape (the agent said what it would do, kept working, and the model
read the missing end as a departure), held by
`AReadingOfARunningTurnDoesNotCallWorkInProgressADeparture` in `test_reading.py` and by
`test_running_turn_guard.py`, which builds a mid-call transcript in the recorded field shapes and
reads it through `produce`. Eleven negative controls hold the other side: nine in the first class
and two in the second. A message-only departure that is real still returns at the next reading, and
at the session's end as a final one. A `not_reached` line raises no level and no Steer back (the
2026-10-04 amendment), so the demotion errs the cautious way.

### Amended 2026-10-21: a pasted correction is Compass's words, and a kept direction is no evidence

A reader who pasted a Steer back correction into the session and read it again saw `1 later
direction` with `Use this as my goal` offered for it, the direction quoted inside the harness's
`<pasted_content id=…>` tags, a departure whose What led with `You said: "Back to my goal…"`, and a
rebuilt correction that dated the departure to the moment of the steer. Two session walks measured it
(the recorded shape is in [the captures](captures/README.md)). Claude Code 2.1.305 stores a paste as
the content string `\n\n<pasted_content id="N">\nTEXT\n</pasted_content>\n`, so the digest of the
pasted message never equalled the digest of the text the reader copied, and item 9 of
[DEC-24](#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
never recognised it. The same walks showed a direction the reader had just kept with `Keep my intent`
as the first quote under a later departure.

1. The two tags are the harness's, and the words between them are the reader's or, for a correction
   pasted back, Compass's. `harness_prompts.strip_paste_wrapper` takes the tags off, and nothing else: a
   tag that only begins the same is another tag. It runs where a user message becomes the words the
   page quotes (`message_records._message_from`, so the fact's `reader_words`, the direction a press opens
   and the draft of `Use this as my goal` never carry the wrapper) and before the digest of a
   message is taken (`copied_corrections`). The page strips the same tags from a direction an older
   server or a republished history still sends with them. Words typed around a paste stay in the
   message, so a correction with a sentence before or after it is the reader's own.
2. Item 9's normalisation is exact, by the owner's ruling of 2026-09-28, and stays what the first
   digest computes. A second digest of the text with every run of whitespace folded to one space
   forgives a reader who reflowed lines or widened a gap, as this issue's scope asked ("unedited, or
   edited only in whitespace"). It is stored beside the first, `folded` on each waiting copy, and a
   copy stored before it existed keeps matching on the first alone. A changed word, or a space
   inside a word, is still the reader's own message. This departs from item 9's "any edit is a
   different digest" for whitespace alone.
3. A departure never stands on the reader's words that settled nothing. `reading_rules.settled_reader_words`
   names the user messages that are a correction Compass built (`copied`) or a later direction the
   reader kept (after the intent's floor, by reviewed identity and revision), and `resolve` drops
   them from a departure's citations, whatever the model cited. A departure that rested only on them
   is stored as uncited, which is `not verifiable`. Every other verdict keeps its citations. The
   producer applies the rule, so a stored reading is never wrong that way; a reading stored before it
   still cites what it cited, and the page does not second-guess a stored shape. Steer back's rebuilt
   correction reads the stored reading through the same rule, so the moment it names is the agent's
   work and never the paste.
4. The card says when a steer worked. The page already names a departure that clears
   ([the level amendment](#amended-2026-10-21-a-level-needs-a-departure)); where a correction the
   server recognised as Compass's own words sits in the session between the two readings, the line
   reads "The departure your correction named, from the 11:02 reading, no longer holds." That is the
   page's inference from two facts it holds (a recognised paste, and the reading the tab drew before),
   not a stored link between a correction and its departure. Storing the earlier departure itself
   stays with the open question under DEC-15b.

Rejected: matching the wrapped message by prefix or by the longest common run, which would let a
correction with a sentence typed around it read as Compass's; and folding the first digest's
whitespace, which would have moved every stored copy. The parser digest the abstention packets are
stamped with moves with this change, because `reading.py` is one of its files.

### Amended 2026-10-21: the edges of recognising a pasted correction

The rule above shipped with four edges left, found in review and in the walk of a session whose reading,
stored before the strip, lost its departure.

1. A message's fact id keeps the value it had. The id hashes the title, and the strip changed the title of
   a paste whose tag shares a line with the reader's typed words, so a reading stored before it cited an id
   that no longer existed and the page demoted the citation. The event now carries the title as it was hashed
   (`ID_TITLE_FIELD`, server-only and stripped by `for_page`) and only where the strip changed it, so the id
   is the one the earlier build gave and the published title is clean. The tag is looked for in a string
   content and in the text blocks of a list content (a message that carries an image), because the strip
   reads both. Mapping old ids to new on every read
   was rejected: it needs the stored reading to carry a second id per message, and the history store, which
   dedupes on the id, would hold the same message under both. A paste whose tag stands alone on its own
   line never moved, because a title skips a line that opens with `<`; the walked session was that shape,
   so what its reading lost was the citation that [amendment's third item](#amended-2026-10-21-a-pasted-correction-is-compasss-words-and-a-kept-direction-is-no-evidence) removes for a
   recognised paste, not an id. `AWrappedPastesFactIdIsTheOneItAlreadyHadTest`
   holds a stored reading that cites a wrapped paste through the strip.
2. The page draws a message's words from one entry list, so the tags come off where the list is made
   (`workEntries`, for a user message only: an agent's words are its own text). The direction select's
   title, the quote of a cited message and the work list read it, and a story holds each.
3. The cleared line names the departure a correction addressed, whether or not another stands. Between two
   readings with a correction pasted (`copied`, after the first reading and no later than the second), a
   departure of the first that the second no longer finds is cleared, though the second departs on
   something else. A departure is the same one when it is on the same line and either gives the same reason
   or cites an entry the first cited; a model words one finding differently each time, so the reason alone
   would call every re-read a replacement. With no correction between, the line is also said for a departure replaced one for
   one by another that shares neither its reason nor a cited entry (amended 2026-10-21: it was said only when the
   reading carried none), and counts no more than the departures that stand or went. It reads "your correction" for one pasted between the two readings and
   "your corrections" for more; a correction pasted before the first reading or after the second is not
   counted.
4. The copied-flag test beside the kept-direction one now has a control that departs on the same words
   without the flag and with nothing kept, so the flag is the only thing that can drop the citation.

### Amended 2026-10-21: the Drift card has one state at a time

Four walks of the session page (a running session, a finished one, a re-run, a later direction) read
the card as parts that each said something true and together said too much: before any analysis it
held Pause model calls, the Live monitor and its sentence, Analyze drift, "0 drift checks requested",
What is sent, an empty four-step bar and Steer back; while it ran, "Not checked yet" and the empty
bar stood above the progress and the old result vanished; the first analysis's notice stood open over
the result for good; the answer was said three times; "New work since this analysis" and "Your intent
changed after this analysis" were amber boxes between the level and the lines; and, after a reading,
the only way to read again was one of those boxes. The design's Drift card is a heading, the model and
the time it was read at, and the result. This amendment gives the card the controls each moment needs
and no more. It changes what the page draws and where; the reading, its level rules
([a level needs a departure](#amended-2026-10-21-a-level-needs-a-departure)) and its wording are
unchanged.

1. **Before an analysis the card is a heading, one sentence and Analyze drift.** "Not checked yet" and
   its bar are not drawn: a level of nothing labelled four ways measured nothing. The count is drawn
   only once a check was made, and as one node, so a screen reader hears it once; "0 drift checks
   requested" counted something that had not happened. What is sent stays one press from the button,
   because consent is read before the press.
2. **Drift settings is one control in the heading.** The Live monitor switch with its sentence, and
   Pause model calls with its explanation, sit behind it, in every state. While model calls are paused
   Resume model calls stands beside it and not behind it: a paused card has to say how to resume
   without a second press. This supersedes the 2026-10-20 ruling that Pause stood in the heading
   beside the switch, which put four controls and two sentences in the card's first view.
3. **A run replaces the card's body, and over a reading it keeps that reading in view.** While an
   analysis runs the progress and Cancel are the card's state, with no level or counter beside them.
   A run over a stored reading draws "Reading again" above that reading, dimmed, busy and inert, until
   the new one lands; the verdict, level and result stay in the tree so the page does not jump. Focus
   goes from the title to the verdict, as it went to the result's heading.
4. **A one-time notice is open only while the request it came with runs.** After that it is the same
   words inside What is sent, with Pause model calls, and What is sent is drawn once per card state: under
   Analyze drift before a reading, in the footer after one. The notice stays a card above a running
   analysis, where it is what the reader is waiting beside. The summary card draws its own notice and
   keeps it until that card is reworked; `NoticeBody` is shared so it can take the same rule.
5. **The answer is said once.** The verdict sentence under the heading is the only statement of what the
   reading found. The "Departs from your intent" heading, the count and the "Can't tell" line under the
   level are not drawn beside it; over a reading the reader marked inaccurate, where the sentence is not
   drawn, the heading still is. Amended 2026-10-21: the level word is said once too. Where the sentence names
   an analysis level, the level view's head leaves its own word out and keeps the source, the meter and
   its scale; where the sentence names none (can't tell, not reached) no level is drawn at all.
6. **The header says what has happened since the reading, and holds the way to read again.** The model and
   "Analysis last run HH:MM", then "New work since this analysis" or "Your intent changed after this
   analysis", then the re-run control, on one line. The control is Check again over a reading new work or
   changed words left behind, Analyze again over a current one, and it is there in every state a reading
   can be in: inert while calls are paused, while another press is in flight, while an analysis runs
   (Cancel is that state's control), over an unsaved edit and while a later direction's question stands,
   which owns the run path and is named in the control's description. Not drawn where no reader exists on
   this machine, where the reason already stands in the control's place. A refusal, a held closing and
   what the last press came to stay under the result, where the reader looks.
7. **Steer back is offered with a departure.** A failed check, or a claim the record does not show, with
   no departure from the intent, offered a correction over "Not checked yet" and over readings that found
   nothing, with nothing for it to steer from. The page no longer offers it; the server still composes a
   correction from either, and `steerOffer` keeps the legacy page's rule so the differential tests still
   bind it. `DriftBody` takes the departure as the page's gate.
8. **The footer is quiet.** Mark as inaccurate, What the analysis read, What is sent and the count, on
   one line. What Mark as inaccurate does is its description and no longer a second line of the card;
   marked, the state is said beside the way back. Where the work went moved under What the analysis read,
   drawn once there is a reading to describe.
9. **An opening of Analyze is said to the polite region and not drawn.** "Analyze is open: the session's
   last turn finished." was a gate's own words for a control standing pressable beside it. A closing keeps
   its line, because it explains a control that went inert.
10. **Each verdict and the read time are said once (amended 2026-10-21).** The header's "Analysis last run
    HH:MM" is the card's one read time: the level's line says only what the analysis was made against, and
    What the analysis read names the model alone. The delegated-work limit left the result altogether: it
    was moved under Not read and was still a fact about subagents with nothing for the reader to do.
11. **A claim the record does not show says why for that claim.** A claim that names a kind of check (tests,
    lint, types, build) is explained from what the record read holds of that kind: none recorded, a run with
    no recorded result, or a run the analysis did not tie to the claim. A claim that names no kind
    says where the agent made it and that the record read is the board's recent tail, then how many checks
    that record held in the window ("No check was recorded in what was read." or "2 checks were recorded in
    what was read, and the analysis tied none to this claim."; amended 2026-10-21), so no two read the same
    unless they sit beside the same record.
12. **A fixed red test is not a failed check.** A failed run that a later pass of the same check followed,
    the same check being the server's own identity for it (the directory it ran in and its command line,
    published on each check as `check_id`), is a red test written first and fixed. The command line alone is
    not the identity: `pytest -q` passing in one package says nothing of it failing in another, and a check
    that carries no identity is never matched. It raises neither the failed-check verdict
    nor Steer back's offer, which is made only with a departure, the rule the session outline already holds
    for its phases. The server's list is one run per check and never holds a fixed one; the page keeps the entries
    of earlier loads, so it can.

Rejected: a banner above the result for new work and a changed intent, which is what the walk objected to
and what a header line replaces; a settings dialog for the monitor, whose switch would then be
unreachable while a popover is the page's one floating layer; drawing the re-run control only after new
work, which left a reader with an unchanged finished session no way to read again; collapsing the
notice by a stored "seen" flag, a new published field declared in five places for a fact the job's
ending already states; and removing `steerOffer`'s claim and failed-check offers, which the server and
the legacy oracle still hold.

### Amended 2026-10-23 (owner): the Live monitor row and its switch describe a Haiku check

Row 6b's "off by default and needs no model" no longer holds for Claude Code: with the switch on, a Haiku
check of the latest turns runs about once a minute while the session is viewed, under
[the DEC-26 amendment of this date](#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check). The
switch is still off by default and its placement in row 6b, in Drift settings, is unchanged. Its state is
the server's lease, so a reload shows it off, and it is disabled with a reason once the session has ended.

The copy table's switch description, "Shows a level after every turn, from checks and file paths, with no
model call. The level shows here and in the header.", now reads, for Claude Code with annotations on: "Asks Haiku, through your Claude Code, where the latest turns are heading, about once a minute while this session is on screen. Until a check returns, the level comes from checks and file paths. The level shows here and in the header." Other harnesses keep the earlier sentence. A banner after 20 minutes
asks "Do you still want to monitor this session?" and stays for 10 minutes; its answers, and the note left
when it goes unanswered, are in the DEC-26 amendment.

## DEC-28: a model may summarize a session, and the summary is kept

Decided by the owner on 2026-10-19. The ruling, what it amends, the alternatives it rejected, the
closed summary shape and the harness table are in
[the session summary record](design-session-summary.md). In short:

1. A model may author stored text that describes a session, in a closed shape: a lede and phases with
   titled bullets, each bullet citing at least one entry by fact id. The code sets each bullet's kind
   (`did`, `said`, `asked`, `failed`) from its citations. No string may state completion, a check's
   result is quoted only as the tool's report, a bullet that breaks a rule is withheld in place, and a
   part that could not be summarized shows as a gap. The code cannot check that a citation is relevant
   to its sentence, and the record says so.
2. A summary needs no saved intent.
3. Summaries get a new store, which amends
   [DEC-15b](#dec-15b-an-assessment-may-be-stored)'s "No new store" by name.
4. Consent is opt-out with a notice, for every model call a reader's action starts: summaries,
   Analyze drift, Claude Code tool output and Codex goal summaries. Unasked drift checks are not
   covered and stay off by default behind `--unasked-readings` and
   [DEC-18](#dec-18-an-unasked-reading-is-permitted-and-gated-on-delivery-first).
   `--no-observer-model` still refuses every call, and a stored off is kept. This supersedes
   [the consent step](#amended-2026-10-01-the-first-press-is-a-consent-step) and
   [the destination binding](#amended-2026-10-02-owner-the-allow-is-bound-to-where-the-words-go) as
   blocking steps.
5. A finished session is summarized when the reader opens it, unless summaries are off; a running
   session updates only on Update summary. This is reader-requested, so DEC-18 is not engaged.
6. Each summary has whole-job ceilings and summaries have their own rolling cap, set by measurement.
7. No model-written departure headline in this milestone.

The owner also reversed [DEC-27](#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result)'s
two-column layout for this milestone; see the amendment directly above.

### Amended 2026-10-21: the Intent card follows the design

The card the 2026-10-12 build left was a one-line goal, a select whose label changed, Undo and
Add a line that appeared only after typing, a status of two sentences and a meta row of six
parts. It now matches the design's form, and a save no longer shows the draft while it settles.

- **A save keeps the reader's words on screen.** The held goal and lines are dropped after the
  board refresh that follows the reply, not before it. Dropped first, the boxes read the drafted
  prompt and empty outcome lines until the row arrived, about two seconds. The same order holds for
  an adopted prompt. A story with a held refresh asserts it.
- **The form.** The goal is a three-row box. `Use your prompt` is one button with one label that
  opens "Your prompts in this session"; it no longer becomes `Replace with your prompt` or shows the
  chosen prompt. `+ Add a line`, `Save intent` and `Undo changes` sit together on the left and are
  drawn from the first view, the last two inert until there is something to write or undo, and each
  line's `×` is drawn before the reader types.
- **Status is a word.** `Saved`, `Unsaved changes`, `Draft` over a goal drafted from a prompt or detected from a `/goal`, and
  the refusals `Not saved` and `Not confirmed`. Which prompt a draft came from is the goal's source
  line, and `How Intent and drift works` is in the menu below.
- **The goal's hint** no longer carries the prompt-length sentence. "Analyze reads at most the
  first 1,000 characters of any prompt" is in What is sent, beside the parts a reading sends.
- **The meta row** keeps the reading's start (`Saved · reads from 10:57`) and one quiet `More`
  menu holding the measured sentence, `Clear`, `About these saved words`, `Discard everything`,
  `Later directions` and the how-to. What became of discarded words stays on the card, because it
  says what became of the reader's words.

No differential test over the recorded answers changed. The on-demand browser proofs under
`frontend/e2e` still carry the old card's text and were not run for this change.

### Amended 2026-10-21: the edges of the Intent card

What the first pass left, finished.

- **`Use your prompt` is a button.** It opens a popover list headed "Your prompts in this session",
  and holds no value, so its accessible role is button (not combobox) and its options are the list's
  buttons. The popup still opens before the read, and the same popup shows loading, the prompts or
  a stated absence.
- **An armed Discard everything stays where it was drawn.** The offer stays in More. The arming
  press moves the question into the card: the warning, Confirm discard and a Keep my words button
  are drawn in the card's quiet row, outside the menu, until the reader confirms, keeps (the
  button, or Escape) or the 30 second offer lapses. In the menu the warning was hidden whenever the
  menu was closed, and the menu moved between the first press and the second.
- **No lone `More`.** The menu is left out while the store and the boxes hold no words, because it
  held only the how-to there. That includes a discarded form with nothing typed since: the account
  of the discard is drawn in the card, and the menu has nothing to act on.
- **`Save intent` looks inert when it is.** The accent border and text belong to a Save that would
  write something.
- **No revision in a sentence the page words.** "Saved as a new revision." is "Saved."; the
  unchanged answer is "Already saved. These words match what is stored, so nothing new was saved."
  and the saved disclosure says "Each save is kept on its own." Revision stays the store's
  bookkeeping, and that includes the discard sentences the server composes
  (`annotation_words.DISCARD_SENTENCES`): they say "everything you asked of this session" and "your
  earlier saves" in place of a revision.
- **A direction is named by its time**, never `#n`: the picker reads `10:57 · the words`. When
  several are listed, the one `Add as a line` and `Make it the goal` act on is marked in the list
  ("the one the buttons below use") and carries `aria-current`.
- **`Read from now` is `Read from my latest message`.** The start it opens is the reader's latest
  message, and for a lines-only save over an adopted goal that is the typed message too: the
  adopted prompt's own time is used only when a save adopts one. The label and tooltip now say so.
- **Held-refresh coverage.** A story holds the board refresh after saving an adopted prompt,
  the slow-save story releases its held fetch on failure, and a story asserts the 1,000-character
  sentence in What is sent. `IntentVocabulary.test.tsx` holds the page's own sentences, the recorded discard
  sentences, and the card as drawn (menu open, discard armed, discard landed), to no revision or entry
  number.

The on-demand browser proofs were brought forward to the new names and the card-level armed
question; they were not run for this change.

### Amended 2026-10-21: a later direction is quoted where it is settled

The question over a later direction used to name the number of an entry the reader had not been shown,
quote only its first sentence, and offer `Keep my intent and analyze`, `Add it to my intent` and
`Use this as my goal`. Its first press only revealed the whole message, so every choice took two
presses, and two of the three edited a card above it.

- **Quoted first.** "Your 11:05 message adds:" is followed by the message whole, under the time the
  reader sent it; of several, each is quoted under its own time. Compass reads those words when the
  question is drawn, one read of every open direction, because the reader must see what each choice
  acts on before it acts ([DEC-27](#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result)'s
  rule that Keep settles only words it has drawn is kept). The read adds no session or store state of its own and starts no model,
  and a read that fails leaves the entry's first sentence quoted and Leave it to read again on its press.
- **One press.** `Add as a line`, `Make it the goal` and `Leave it` each act on their first press. Add and
  Make start from the rule in the message (its first sentence), not the whole of it, and both say "Write the
  rule, not the moment." The rule is only where the reader starts: they edit it before anything is saved.
- **Analyze drift stays.** `Keep my intent and analyze` is gone, so settling never starts a model. `Analyze
  drift` sits beside the choices (and `Analyze again` stays in the card head over a stored reading)
  and leaves the directions pending.
- **One save.** The pending line draws no Save. The card's `Save intent` saves it, after any unsaved goal or
  line words, in a second write that settles that direction only. The two outcome-lines answers
  after `Make it the goal` are buttons beside the question.
- **A source is a time.** A saved line reads "added from your 11:05 message", where it read "added from
  #7", a number the reader may never have been shown.

### Amended 2026-10-21: departure cards and Steer back read as the design does

A departure titled itself with the whole goal sentence, listed `You said` and `Agent said` quotes cut mid-word
that often did not show the departure, and Steer back was an inline button beside a dashed twin over a box
titled "Correction to copy". The correction joined a line ending in a stop to its state with a colon.

- **The headline is what happened.** The stored reading keeps a `detail` and no headline, and no model is asked
  for one, so the title is derived from the entry the departure cites: "It changed `<path>`" for a recorded
  write, "A check failed" for a failed check, and for the agent's own message "What the agent said departs from
  this". A write or a check outranks a message, which only reports on one. Where no cited entry is held the card
  keeps the constraint's own words, as before. The title does not claim the entry is the departure; Why still
  carries the reading's explanation.
  *Refined the same day, review notes.* Two cards on two agent messages, or two failed checks, both read "What
  the agent said departs from this" or "A check failed" (seen on the sample session). Still with no model call,
  the title now carries the entry's time and the constraint it departs from, both of which the card already
  holds: "What the agent said at 11:25 departs from the goal", "A check failed at 11:26 against expected outcome
  2", "It changed `<path>` against the goal". A time that was not recorded is left out, not drawn as zero. A
  written path too long for the title keeps its end, the file name, and gives up the directories in front of
  it; a long unbroken URL or path in What is cut after its last "/" rather than inside a name. The
  correction dates and quotes the same entry the card titles (`correction._headline`, a write or a check before
  a message), where it took the first cite.
- **What is one sentence.** "At 11:25 the agent changed `<path>`." or `At 11:25 the agent said “…”.`, about the
  same entry, with each cited entry's number after it. A quote ends on a whole word before its ellipsis wherever
  the cut falls; a single unbroken word longer than the bound, a URL, is still cut where it stands.
- **Steer back is a section.** It follows the departures and the quiet rows: a heading, "Compass writes a
  correction for you to paste into the session. It never types into the session itself.", the press with
  Update intent instead as a quiet secondary, and the correction under them. The box is labelled "Correction to
  paste" and says "Built from your saved intent and the reading at HH:MM", where it said "from the check at"
  beside the button, because the correction is built from the reading and not from a check. This replaces the
  wording of the earlier rulings above; copy, never send, is unchanged.
- **The correction.** A saved line's own closing stop is dropped where its state is joined to it, so
  "…is edited.: the session says this is done" reads "…is edited: the session says this is done"
  (`correction._label`), and so does a closing question or exclamation mark, while an ellipsis, written "…" or
  "...", is kept because it marks a cut. The departure's time and, at the agent's own message, its words were already named.
- **The counter follows the text.** The count belongs to the box it was typed in; a rebuilt correction draws its
  own length rather than the previous box's.


### Amended 2026-10-23 (owner): the citations are the source

An owner walk of the Sample session on the draft pull request found the Drift card repeating itself. "What
the agent claimed" listed "Agent message [43]", "Your message [80]", which told a reader nothing. Its Evidence
fold then gave each entry's words again with the harness name and an "Evidence recorded at" line, and each
entry's Source fold repeated the one record-type list ("agent_message · timestamped top-level assistant text
record · exact"), once per entry. A departure card had the same Evidence fold under a What that already quoted
the agent. Nothing about the reading changes; this is placement and wording on the card.

- Each cited entry on a departure card, on the claims row and on every quiet goal or outcome row is one line
  in its own words, then its number, which still opens Full activity at that entry and lights every entry the
  finding cites, then a muted time of day: `Agent said: “…” [43] 18:47`, `You said: “…” [80]`,
  `Failed check: <command> [81]`, `File write: <path> [n]`, the wording `citedLine` gives the citation card,
  clipped the way the card clips it. A departure's titled entry takes the same form, so every line on the card
  reads alike; What no longer opens with "At 18:43 the agent said". This amends the 2026-10-20 amendment, which
  kept a quiet row to the entry's kind so that a line read as consistent never stood beside the agent's own
  "Done": the owner ruled that a cited message is the agent's words, attributed, wherever it is cited, and the
  check mark is still said as "[check mark]" and never drawn.
- The Evidence fold and every Source fold are gone from the result: a departure card, the claims row and the
  quiet rows. What only they held either moved inline or was dropped. Moved: the status qualifier a
  consistent line carries ("as the tool reported; not inspected", "not a check"), the stored `why`, the detail of
  a line never reached, the harness's limit and the reason for Can't tell now draw in view under the line
  (`StatusQualifier`, `Qualifiers`). Dropped: the label repeated as a heading, the "Departs; evidence #n"
  status (the label and What say it), the harness and worker lines, the long-form time ("Evidence recorded at",
  "Call recorded at"), a check's "Result recorded at" time and the record-type tags ("agent_message · …"),
  which were the same for every entry of a kind. A person who needs the raw record opens the entry in Full
  activity, whose Source toggle is unchanged. The 2026-10-14 ruling that kept the reason for Can't tell inside
  Evidence was already superseded by the 2026-10-21 amendment; this removes the fold itself.
- The live level's recorded signals keep their own evidence list, which is not a card or a line of the result.
- The how-to and `HOW_TO_USE.md` say nothing about these folds and are unchanged. This change updates the
  sample tour (`frontend/src/sample/tour.ts`), the shipped skill body (`SKILL.md`) and the pointer in
  [the frontend migration record](design-frontend-migration.md).

## DEC-29: a command's result is evidence by tier, and a command that cannot fail never passes

Decided by the owner on 2026-10-27 (DRC-4972). This layer writes the ruling down; the layers that follow build
it, and none of this is shipped by the commit that carries this section. SECURITY.md, the shipped skill and the
promise map change in those layers, not here.

The owner's direction for the whole milestone applies: Compass runs on the reader's machine, in the reader's own
sessions, so the aim is an answer that helps, and a rule stays only if it stops a wrong answer.

**The question.** [DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) item 3 says a
runner not on its closed list is not a check. On a real machine that rule left almost every check unread.
Measured over 30 days of one machine, with no session ids kept: 52% of sessions that used a shell ran a
closed-list check, and 95.6% of 2,159 foreground closed-list check runs recorded no result at all, so they could
not settle a line. A project's own commands, such as `pnpm typecheck` or `python3 scripts/validate_plugins.py`,
were never evidence. May a result from outside the list count, and how far may each kind be trusted?

**The ruling is option (a), with tier 3 allowed to count.**

1. **Three tiers.**
   - Tier 1 is a structured harness record: a pull request created, a push, a skill used. These already exist
     under DEC-23's 2026-10-23 amendment.
   - Tier 2 is a known runner: the DEC-23 closed list; a project's own test, lint, build and typecheck scripts,
     when the script body is itself a closed-list runner; and `gh pr checks`, `gh run view` and `glab ci status`.
   - Tier 3 is any other command.
2. **A tier-3 result may settle a line.** It may stand as `consistent`, labelled "the command exited 0; Compass
   does not know what it checks", it counts toward the level, and a tier-3 failure may support a departure.
   Whether a command is relevant to a line stays the model's judgement. Compass does not use keyword overlap to
   decide it, so the 2026-09-30 rejection of keyword relevance stands.
3. **A command that cannot fail never counts as a pass, whatever its tier**, and the server enforces it, not the
   prompt: `echo`, `printf`, `true`, `:`, `exit 0`, anything ending `|| true` or `; exit 0`, and any command on
   the read-only list, except the CI-reading commands (see item 6).
4. **Tier and ageing are independent.** Every command that is not on the read-only list ages an earlier pass
   ([DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) item 3's blocker), whatever
   tier its own result has.
5. **Each new fact subject is admitted per consumer from an explicit allowlist.** The consumers are the work
   floor, `check_supports`, the live level, the Live monitor's turn text, `check_goal_verdict`, the history's
   prompt-derived carriers and the unasked ledger. One test covers every subject against every consumer, so a
   subject added later cannot reach a consumer nobody chose.
6. **The read-only list grows.** `sleep`, `gh pr checks`, `gh pr view`, `gh run view`, `gh run list`,
   `gh run watch` and `glab ci status` join DEC-23 item 3's list, with their writing options excluded.
   The read-only list governs ageing and the fields read, and item 3's never-a-pass clause applies to every
   command on it except the three tier-2 CI commands, which can report a failure. `sleep`, `gh pr view`,
   `gh run list` and `gh run watch` are read-only and never pass. For the three, only the exit status counts.
   `gh pr checks` counts by its exit status, which is non-zero on failing or pending checks, so pending is never
   a pass. `gh run view` exits 0 on a failed run, so it counts only with `--exit-status`; without it the command
   is read-only and records no result. `glab ci status` counts only if a later layer measures that it exits
   non-zero on a failed pipeline; until then it records no result. A CI command the agent ran counts only by its
   recorded result as
   [DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) item 2 defines it, never by
   rows parsed from its output, and the provider read in
   [DEC-30](#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze) is the stronger
   fact.
7. **Attribution, as a direction.** When a check is the last command before a `tail` or `head` filter, a summary
   on the output's last line is that check's result, even beside earlier setup commands that print. This ships
   only once a measured sample shows the false-attribution rate, and until then the existing rule stands. The
   sample came back on 2026-10-27, and
   [the amendment at the end of this section](#amended-2026-10-27-owner-a-checks-own-summary-on-the-last-line-records-its-result)
   records the rule that shipped.
8. **Harnesses.** Every harness whose record carries commands and their exit status: Claude Code now, Codex
   next.
9. **Qualification runs after this ships, not before**, for the new false-`consistent` class: a pass on a command
   Compass does not understand. This follows the 2026-10-02 acceptance of the Claude Code reader. A change to the
   prompt header is accepted, and the prompt's pinned digest is re-pinned.

**What it reopens.** DEC-23 item 3, whose closed-list rule ("a runner not named here is not a check") is written
in [the closed lists](#the-closed-lists), and
[the 2026-10-23 PR and skill amendment](#amended-2026-10-23-owner-pr-and-skill-facts) that restates it. It does
not reopen the 2026-09-30 rejection of keyword overlap for relevance.

**What was rejected, and why.**

- **(b) Tier 3 on the machine only.** The page would show a pass the reading cannot use, so the reader sees
  "ran" beside a level that ignores it. The same evidence would count in one place and not in another, which
  helps nobody.
- **(c) Grow the list one runner at a time.** Each addition is a release, and the list is always behind the
  commands a project actually has. The 95.6% figure above is the cost of waiting.
- **(d) The closed list plus declared checks, with no tier 3.** It asks every reader to declare what they run
  before Compass helps, which is a setup step on a tool that is meant to work in the reader's own sessions
  unmodified, and it still reads nothing for a command nobody declared.

**Built by**, in words: the layers that follow add the tier classification, the cannot-fail rule, the
read-only additions, the per-consumer allowlist and its one covering test, and the prompt header. The
attribution direction in item 7 shipped later, under the amendment below.

### Amended 2026-10-27 (owner): a check's own summary on the last line records its result

The measured sample item 7 waited for is in, and the owner ruled that the direction ships.

**The rule.** The last check of a call is read from the last non-empty line of its output when nothing follows
it but `tail`, `head` or `grep` filters that read stdin, whatever earlier setup commands printed. The line counts
only when it is one the check's own runner prints, from a closed table: unittest (`OK`, `OK (skipped=N)`,
`OK (expected failures=N)`, `FAILED (...)`), pytest (the counted summary with its timing), mypy (`Success` and
`Found N errors in ...`), ruff check (`All checks passed!`, `Found N errors.` and the fixable-count line under
it), vitest (its `Tests` line) and `node --test` (its `fail` line), and, from a later amendment, biome
and gradle. A runner that prints no summary of its own (`tsc`, `eslint`) never takes another command's line. A check wrapped in `rtk` stays flag-only, and a
check that is not the last of the call is unchanged. Only the last line is read, so a failure printed earlier in
the window by another command does not fail a later passing check.

**Claude Code's own trailer lines are not the command's output.** A result may end with a line saying the shell
directory was reset, with the notice that the command modified files the session had read (ending `Call Read
before editing.`) or with `(Bash completed with no output)`. Those exact shapes are dropped from the end of the
output, and only the end, before the window is cut or the last line is read. The same words in the middle of the
output are the command's own and are kept.

**Every result an attribution rule withholds names its reason.** A result such a rule withholds publishes one of four closed tokens; the
fourth, `printed_beside_other_commands`, covers the setup shapes the other three did not name, which showed as
"no token".

**What was measured**, counts only. Over 2,183 check runs on one machine: the rule for the one check last before
a filter records 98 runs that were withheld, with 0 false of 33 hand-labelled (upper bound 8.7%) and 0 false of
98 in a census (upper bound 3.0%). Extending it to the last of several checks adds 139 runs and had 3 false
attributions (2.2%): two where a failing lint run printed its count last and it was read as a type check that
never ran, and one silent type check that took a test runner's line. Requiring the summary to be one the check's
own runner prints removes the three measured shapes. A check whose call holds an earlier check of the same runner never takes the last-of-several read, because with `&&` the later one may not have run and both print the same shape of line. Reading the whole 180-character window instead of the last line flips 12
runs to false failures. Trailer lines ended 274 of 925 tails that matched no pattern and pushed the summary out
of the window in 103. unittest's `OK (skipped=N)` form accounts for 158 runs the plain `OK` pattern never
matched, and 17 withheld runs carried no reason.

**A failing flag is not outvoted, an empty run is not a pass, and the runner's own tail is read.** A call whose
error flag is set and that speaks for no one check records a passing last line as "ran, result not recorded":
the failure may be a setup command, and the last line says nothing about it. A failing last line still records
a failure, and a one-check call still takes the flag. unittest's `OK` counts only with a `Ran N tests` line
above it and N above zero, since an empty discovery prints `OK` too. vitest and node print their summary
before a few closing lines (`Start at` and `Duration`; `cancelled`, `skipped`, `todo` and `duration_ms`), and
those exact lines are skipped from the end before the last line is read. A last line longer than 200
characters is not read.

**What it does not change.** The tiers, the never-a-pass rule and the ageing rule above stand. The summary of a
runner in the table is evidence only for that runner's check; nothing here lets one command's line speak for
another.

### Amended 2026-10-27 (owner): the tiers are built

The layer that follows the ruling adds the fact subjects, the consumer table and the cannot-fail rule. What
the build had to decide, in the order a reader meets it:

- **Two subjects, neither `check`.** A tier 3 command is `command` and a tier 2 CI read is `ci_command`, each
  carrying its tier. A check's subject was never reused, so a consumer that tests `check` reads no command by
  accident, and the scan counts them under `command_*` and `ci_*` beside the check counters the page and the
  live floor already read.
- **The CI reads.** `gh pr checks` counts by exit status: 0 is a pass, and 1 is a failure unless its output says
  no checks were reported or names a login or request error. 8 (pending), 2 (cancelled), 4 (login) and any
  other code record no result, so a tool error or a pull request with no CI is never a failed CI read.
  `gh run view` counts only with `--exit-status`, and then only a failure: it exits 0 for a run still in
  progress, so a pass is not recorded. `glab ci status` lists
  nothing, because no measurement of its exit status exists yet. All three stay on the read-only list, so a
  CI poll never ages a pass.
- **What cannot fail is not listed.** `echo`, `printf`, `true`, `:`, `export`, `unset` and `exit 0` never become a
  command: `export` and `unset` were added to the ruling's list because they only change the shell's variables
  and a pass of one is no evidence. A command whose status a later `|| true`, `; true` or `; exit 0` forces is
  listed with no result and `cannot_fail` set. The producer always publishes `cannot_fail`, true or false,
  and the resolver trusts it; it reads the published line only for an older stored fact that lacks the key, so
  `find build -delete`, which writes, is never withdrawn as one that cannot fail. Every spelling counts: a
  program by path (`/bin/true`), behind `command`, `nohup` or `time`, `exit 00`, `return 0`, and `set`, `eval`
  and `tee` too. A stage after a `|` that follows other work records no result, since the call's status speaks
  for the filter. `false` is not on the list: it always fails, which is a result.
- **A structured git record stands alone.** A call whose result carries Claude Code's `gitOperation` publishes
  that record (the pull request) and no command line, because a pull request's title and body are free text
  the record deliberately never carried.
- **One table decides every consumer.** `reading_records.CONSUMER_SUBJECTS` names the subjects each consumer reads,
  and `test_subject_consumers` runs a fact of every subject through the real consumer. The work floor and the
  verdict resolver read both new subjects. The live level reads the CI read as a check and a command only as a
  blocker of its floor, and only until a later check or command passes: commands supersede one another by
  identical text alone, so a retried command would otherwise pin the level for the session. A tier 3 pass is
  never unchanged, since its own call is a changing command. A failed or pending CI read reads as a failed or
  unrecorded check does, in the live level and in a stored reading's level. The Live monitor sends both. The goal verdict reads neither, because it
  matches a check's words to the claim by keyword, which the 2026-09-30 rejection of keyword relevance rules
  out for a command whose purpose Compass does not know. The history store and the unasked lane read no
  command.
- **The listing.** A command takes no place number, so the number of every check and file after it in a session
  already read does not move. It is listed after every other kind of entry, failures first within its own tier,
  and the scan counts every one the cap left out. In a prompt it follows the reader's words, every check, write,
  pull request, skill and CI read and the checks with no result, and ahead of the agent's messages.
- **The label.** A command's result reads "exited 0; Compass does not know what it checks" or "exited
  non-zero; Compass does not know what it checks" on the page and in the Live monitor.
  Since the [outcome amendment](#citing-the-outcome), the reading prompt labels a plain
  pass "exited 0; assess effect, checks unknown" so the model can cite what a command
  created. The failure label stays the same. On the page a command never
  uses a check's mark or its words (a command that exited 0 draws a terminal glyph, not a check's tick) and is
  not folded into a run of checks.
- **The prompt header stayed unchanged at the time.** The new false-`consistent` class is the
  qualification item 9 owes after the wave ships, and it has not run.

### Amended 2026-10-27 (owner): a project's own scripts are tier 2 checks

Item 1 puts a project's own test, lint, build and typecheck scripts in tier 2 "when the script body is itself
a closed-list runner". This layer builds that, and what the build had to decide is below.

- **What counts.** A package script, a make target or a just recipe is a check when its own body is a closed-list
  runner or a `&&` chain of them, and its name carries a check verb (`test`, `lint`, `typecheck`, `check`,
  `build`, as a whole word of the name split on `:`, `-`, `_` and `.`). A script that names another declared
  script runs through the same test, four levels deep at most. A body that redirects into a file, opens a
  subshell, substitutes a command, backgrounds anything, joins with `;`, `||` or a pipe, or holds a fixer
  (`--fix`, `--write`, `format` without `--check`) never counts. Neither does a name carrying a word like
  `fix`, `format`, `deploy`, `clean`, `dev` or `watch`, since a body such as `tsc --build --clean` looks like a
  runner and is not a check. An installer, `echo`, `true`, `:`, `exit 0` and a deploy are not on the closed list,
  so no body of them passes. `npm` and `pnpm` run `pre<name>` and `post<name>` around a script, so one that is
  declared and is not itself a check withdraws the script. A body that watches, rewrites snapshots or
  autocorrects (`--watch`, `-u`, `--update`, `--snapshot-update`, `-A`) is not a check either, while a warning
  filter such as `python -m pytest -W error` is. `format:check` counts when every body line says `--check`.
  A make target counts only when `.PHONY` in the same file lists it or it has a prerequisite, because
  `make test` beside a `test/` directory prints "up to date" and runs nothing; a trailing `#` comment on a
  rule line is dropped, unless the line also holds a `$`.
- **What the session typed.** `pnpm <name>`, `pnpm run <name>`, `npm run <name>`, `yarn <name>`, `make <targets>`
  and `just <recipes>`, from the toplevel of the work tree (`bun run <name>` reads as `npm run`). A package
  manager option before or after the name and before a literal `--` (`--filter`, `-r`, `-C`, `--dir`,
  `--prefix`, `--workspace`, `--script-shell`) selects another package or stops the script, so its declaration
  is not the one that ran. A `--fix` or `--write` anywhere can turn a check into a writer, a make variable on
  the command line rewrites a recipe, and a variable that steers the run (`npm_config_*`, `MAKEFLAGS`, `MAKE`,
  `JUST_*`) changes what runs. Each leaves the command an ordinary tier 3 command. An argument after `--`
  reaches the script, so `npm run typecheck -- --noEmit` still counts. `pnpm test`, `npm run test`, `make test` and the other names
  already on the closed list count as they did, whatever their script holds.
- **Where the declaration is read.** The agent can write every declaring file, so a declaration is read from the
  git object database, at the newest first-parent commit of HEAD that is no newer than the transcript's first
  stamped record, and never from the working tree alone. Compass does not record the commit a session began on,
  and the transcript carries a branch name at most, so the first record's time stands in for it; a commit the
  session made later is never the base. The working-tree file must also be a regular file whose bytes equal that
  commit's, and a cached read is checked against the work tree again before it is used. A session that edited
  it by any tool, or by a shell command, leaves it different, so it declares nothing, and a recorded write by a write tool withdraws that kind of file even when the session restored it.
  An edit made by a shell command and then put back is the one case neither check sees; the work tree after the
  session is the same file the commit held.
- **Bounds.** Only the toplevel of the work tree of the directory the session began in; `lstat` before any open,
  regular files only, no link followed, a non-blocking open; 256 KiB a file, 4,096 characters a line, 500 scripts, seven files, one five
  second deadline for all of git. A symlink, a FIFO, an oversized file, an unparseable one and a Makefile that
  uses `include`, conditionals, `define`, `.ONESHELL` or a custom `SHELL` add nothing, and `--diagnose` names the
  file and a closed reason, never its content. A command in a subfolder runs that folder's scripts, which are not
  read. Workflow `run:` steps are out of scope, because no YAML parser ships. On Windows a checkout that converts
  line endings differs from its commit byte for byte, so its declarations are skipped as edited.
- **What stays a command.** The closed list is the whole vocabulary of a body: any runner not on it leaves its
  script tier 3 until the list grows or a later layer reads them. This layer did not widen the list; `biome
  check`, `biome ci`, `storybook test`, `test-storybook` and `gradle`/`./gradlew check` joined it later, see the
  [DEC-23 amendment](#amended-2026-10-28-owner-biome-storybook-and-gradle-check-runners-join-the-closed-list).
- **Ageing and the answer.** A declared script is a check and still a change, as item 4 says of every command
  that is not read-only: it ages the passes before it, its own pass stands, and a later one ages that. Its result is
  read as any check's is, from the call's exit status and the output the producer already reads. The line
  published is the session's own command, never the script's body.
- **Three readers, one classification.** The published facts, the source pages and the model-free live level all
  take the same declarations from one read, and the live replay restarts when which scripts are declared
  changes. The live level therefore starts git, four read-only commands against the object database, and the
  test that pins "no process" for it allows exactly those. `--no-git` stops the read, and the scripts become
  commands again.
- **The command.** `git -c core.fsmonitor= -c core.hooksPath=/dev/null --no-optional-locks` with `rev-parse
  --show-toplevel`, `rev-list -1 --first-parent --before=<ISO date in UTC> HEAD`, `ls-tree -l -z <commit> --
  <names>` and `cat-file blob <id>`, in `git_status.py` beside the status probe, by the same resolved executable
  and scrubbed environment, with `GIT_NO_REPLACE_OBJECTS=1` set so a replace ref cannot present an edited
  file as the committed one. Measured: `--before=<digits>` is not a timestamp, since git matched a commit newer
  than the bound, so the date is written out. None of the four reads the index, runs a filter or an fsmonitor.
  [docs/security/repository-reads.md](security/repository-reads.md#the-committed-file-read-project-check-scripts) states the contract.

### Amended 2026-10-27 (owner): a reader may list a project's checks

A project's check is sometimes something no rule finds: a custom script, `bazel test //...`. Item 1's tier
2 now also holds the commands a reader lists for a project, and this amends the closed list of
[DEC-23 item 3](#the-closed-lists) per project, for that reader only.

- **Where.** One file in the Compass home, `compass-project-checks.json` (`COMPASS_HOME` moves it, as it
  moves every store). It is the reader's. Nothing is ever read from a `.compass` folder inside a
  repository, because a repository's files are the agent's to write and a listing is what makes the agent's
  own command count as evidence.
- **Shape.** `{"projects": {"<project>": ["<command>", ...]}}`; a `v` key is neither required nor read. A project is named by the absolute path
  of its repository (`~/` works, and a linked worktree is its repository's project), or by the key the board
  publishes for it. At most 64 projects, 32 commands each and 512 characters a command. The file is read to a
  64 KiB cap as the other stores are: one that will not parse, is over the cap or has the wrong shape lists
  nothing, is never repaired, and `--diagnose` says why.
- **What counts.** A command typed in a session of that project whose words equal a listed entry's is a
  tier 2 check. A program on the PATH or by an absolute path counts from any folder; a script named by a
  relative path (`./check.sh`) is a file of the project, so it counts only where it ran from the project's
  root, and not when the session wrote that file by a write tool or by a shell command that names it and is
  not a read of it (see the 2026-10-28 amendment below). A listing keyed by a path the session's folder no
  longer has (a deleted worktree) matches nothing. Such a check is a tier 2 check, with the result of its
  exit status read as any check's is. `bazel test //...` listed does not make `bazel test //other/...` one. Such a check is published with `listed_by_reader`, and the
  page and the row the model reads both say "counted because you listed it", so a pass is never read as a runner
  Compass knows.
- **What never counts, however it is listed.** A shell builtin (the whole bash and zsh set), `echo`, `printf`,
  `true`, `:`, `exit` in any form and anything else that cannot fail, judged through `sudo`, `nice`, `nohup`,
  `ionice`, `xargs`, `env`, `time` and `timeout`, a command on the read-only list, a fixer (`--fix`, `--write`, `format`
  without `--check`), and any line that is not one plain command (a `&&` chain, a pipe, a redirect into a file,
  a substitution). Item 3's never-a-pass clause is not a thing a listing overrides. `--diagnose` names each
  ignored entry by a bare program name and the reason, and nothing else: an assignment (`NAME=value`) or a
  path is never printed, the list is capped at 64 rows with the rest counted, and entries or projects past the
  caps are reported rather than dropped quietly.
- **Ageing is unchanged.** A listed command is still a command that is not read-only, so it ages the passes
  before it, and its own pass stands until a later change (item 4).
- **A session that writes the file.** A recorded write by a write tool to a file of that name, in any folder,
  or a shell command that names that file and is not a read of it (a redirect, `cp`, `tee`, an interpreter's
  argument; see the 2026-10-28 amendment below), withdraws every listed command for that session, and the
  page says the session wrote the file where the reader lists checks, but only when the reader had listed
  something. The paged reader carries that fact across pages, so it agrees with a whole read. The residual is
  an indirect write: a script or a variable that builds the path.
- **`--no-git` does not stop it.** No git command runs for a listing; it is one file read.
- **What was rejected.** Reading a `.compass/` folder in the repository, so a team could share a list: the
  file would be one the agent can write. A listing keyed by project name alone, which two repositories share.
  Matching by prefix, so a listed command covers any arguments: a flag after `--` or an environment variable
  can turn one into a writer, and the reader can list each command they run.

### Amended 2026-10-28 (owner): biome and gradle join the last-line table

The closed table of runner summaries gains two rows, biome and gradle, and `biome` is no longer in the list of
runners that print no summary of their own (`tsc` and `eslint` still are). The shapes each row reads, and why
Storybook's runners have no row, are in the
[DEC-23 amendment](#amended-2026-10-28-owner-biome-storybook-and-gradle-check-runners-join-the-closed-list).

### Amended 2026-10-28 (owner): a closed-list name the project declares is judged by its body

`pnpm test`, `npm test`, `npm run test`, `yarn test` and `pnpm test:stories` are on the closed list as
the usual runner behind each name. A project that declares a script of that name has made it something
else, and the list used to skip the declared body, so `"test": "echo skipped"`, `"test": "true"` or
`"test:stories": "storybook test -u"` read as a passed check. Where the declarations were read for the
folder the call ran in and hold a script of that name, the declared body decides: a body that is a
runner, or a `&&` chain of them, keeps the invocation a check, and a body that is not a runner, is a
fixer or cannot fail makes it an ordinary command. Where nothing is declared under that name, or no
declaration was read (`--no-git`, not a repository), the closed list stands as before.

A call that carries options is judged by the same body: a reporter, `--run`, `--coverage`, `--foo`, a
`--` with forwarded arguments or `-u` cannot change which declared script ran, so `pnpm test --run` over
`"test": "echo skipped"` is an ordinary command. The closed list still stands for the options that run
another package's script, another directory's or none (`--filter`, `-r`, `-w`, `-C`, `--dir`, `--cwd`,
`--prefix`, `--workspace`, `--script-shell`, `--ignore-scripts`), because the declaration Compass read is
not necessarily the one that ran.

### Amended 2026-10-28 (owner): a declaration is compared one script at a time

The 2026-10-27 amendment above compared the whole declaring file with its commit, so one unrelated later edit
(a dependency bump in `package.json`) turned every earlier session's declared checks back into commands.
This amendment replaces that comparison and hardens the read around it. Where the two differ, this one wins.

- **A declaration counts when its own body is unchanged.** The body of that script, target or recipe in the
  work tree must equal its body at the session's base commit, and the session must have made no recorded
  write to the declaring file. A changed `dependencies` block no longer disqualifies `scripts.test`. For a
  `package.json`, the keys that may change without withdrawing the file are `dependencies`,
  `devDependencies`, `peerDependencies`, `optionalDependencies`, `version`, `name`, `description`,
  `keywords`, `license`, `author`, `homepage`, `repository`, `bugs`, `packageManager`, `engines`, `files`,
  `main`, `module`, `types`, `exports`, `bin` and `private`; a change to any other top-level key (`jest`,
  `eslintConfig`, `mocha`) configures the tool a script runs and withdraws every script in the file. For a
  Makefile or a justfile, anything outside the recipes is compared as a whole: an assignment, `export`,
  `include`, a special target such as `.IGNORE`, and in a justfile `set` and `alias`. Any change there
  withdraws every declaration in the file, while a new ordinary target or recipe, a comment, a `.PHONY`
  line or a line-ending change does not. The Windows line-ending skip in the 2026-10-27 bullets above
  (a CRLF checkout differing byte for byte) no longer applies, and the whole-file byte wording there is
  replaced by this rule. A
  changed body withdraws that one declaration, and a script that names a withdrawn one, or that a `pre` or
  `post` hook wraps where the hook was added or changed, is withdrawn with it. A work-tree file that will not
  parse, or that has no declaration left standing, declares nothing and `--diagnose` says it differs from the
  commit. The cache keeps a digest of the work-tree bytes it read, so a later edit of any kind runs the
  comparison again.
- **The residual is the same.** An edit by a shell command that changes a body and then puts it back is
  invisible to the comparison, as it was to the byte check. A recorded write by a write tool still withdraws
  every declaration in that kind of file.
- **`make` reads one file.** It takes the first of `GNUmakefile`, `makefile` and `Makefile`, so only that file
  is read at the base commit, and a different first file in the work tree withdraws the Makefile
  declarations. The two are no longer merged.
- **The base commit is chosen by commit date, and that is accepted.** A backdated `GIT_COMMITTER_DATE` can
  make a declaration the session wrote look committed. It takes a deliberate act on the machine, and an agent
  that wants a false pass can already type a closed-list runner. An author-against-committer skew check was
  weighed and left out: a rebase or a cherry-pick makes the skew honestly, and an attacker who backdates one
  date backdates both. [docs/security/repository-reads.md](security/repository-reads.md#the-committed-file-read-project-check-scripts) lists it.
- **More spellings refuse.** A steering variable (`MAKEFLAGS`, `GNUMAKEFLAGS`, `MFLAGS`, `MAKEFILES`,
  `MAKEOVERRIDES`, `MAKE`, `npm_config_*`, `JUST_*`, `YARN_*`) set by an earlier segment of the same call
  (`export MAKEFLAGS=-n; make lint`) leaves every later script a command, as one set on the segment itself
  already did. A body that tells its linter to exit zero (`--exit-zero`, `--issues-exit-code=0`, ruff's `-e`)
  never counts, and neither does a reader-listed command that does or a call that forwards one after `--`.
  The same refusal now holds for a typed closed-list runner, through one shared predicate and one steering scan
  that typed, declared and listed commands all use. A table of run-nothing flags keyed by runner (`pytest
  --collect-only`, `cargo test --no-run`, `./gradlew check -x test`, `make test -n` before or after the target,
  `mvn test -DskipTests`, the listing flags of the JavaScript, Ruby, PHP and C runners, and `--help` and
  `--version` for every named runner) leaves the run a command. It is keyed because `-m`, `-n`, `-x` and `-q`
  mean a check's own option to one runner and a dry run to another. `PATH`, `NODE_OPTIONS`, `BASH_ENV`, `ENV`,
  `SHELL` and any `*_ADDOPTS` variable assigned before a runner, inline or exported earlier in the call, steer it
  too; they are read by position, so `echo PATH=x; pytest` stays a check. Those five and `*_ADDOPTS` refuse
  before any check in the call, inline or exported, and are not scoped by runner.
  A run that selects nothing cannot always be told apart. `pytest -k nosuch` exits 5 on a real run, so it is
  not a pass, and `go test -run NONE` prints `[no tests to run]` and reads as no recorded result when no
  package printed `ok`. `jest -t`, `mvn -Dtest` and `cargo test <filter>` select nothing without a flag or an
  output line, and stay stated limits.
- **A steering variable reaches the runners it can start.** A make, `npm_config_*`, `YARN_*` or `JUST_*`
  variable refuses its own runner and the runners that start other programs (`make`, `just`, a package manager,
  `tox`, `nox`, `rake`), because a package manager's script can call `make` and a recipe can call `npm`. It does
  not refuse a direct runner: `npm_config_loglevel=silent pytest` and `JUST_ROOT=x pytest` count. Under `make`,
  `MAKEFLAGS` and its two siblings may hold only a closed list of harmless flags (`-j`, `-s`, `-w`, `-k`,
  `--no-print-directory` and the long `--silent`, `--quiet`, `--keep-going`, `--print-directory` and bare
  `--jobs`; `--jobs=N` refuses, on the safe side, since a value containing `=` is never read), because the variable
  also takes bare letters, `--eval=` and `NAME=value`, which a list of refused flags would miss; `MAKEFILES`, `MAKEOVERRIDES` and `MAKE` always refuse.
  Under a package manager `MAKEFLAGS` stays value-blind. An inline assignment steers its own segment, an
  `export` or an assignment-only segment steers the later ones, and a word after the program is an assignment
  only to `make` (`make test MAKEFLAGS=-n`). Limits: a direct runner that itself starts `make` (a build script, an
  exec plugin, a test that shells out) is not covered, and nor is `MAVEN_ARGS` or `.mvn/maven.config`.
- **More run-nothing spellings.** A help or version flag inside a short cluster (`pytest -qh`, `-xh`, `make -sh`) is
  read up to the first letter that takes a value (`-kh` is a filter `h`), and a word after a value option
  (`pytest -k "--co"`) is a value. `-Dmaven.test.failure.ignore`, `-fn` and `--fail-never` make Maven exit zero
  whatever fails. `--passWithNoTests` is read from output, because the flag is harmless when tests exist: jest's
  and vitest's `No tests found, exiting with code 0`, and Maven's `No tests to run.` where no module ran one,
  read as no recorded result. A jest or vitest no-tests line beside a `Tests` line holding a passed count
  (`Tests: 5 passed, 5 total`, ` Tests  5 passed (5)`), as a monorepo run prints, is a real pass, as a Maven
  module that ran tests is; only the `Tests` line counts, since `Test Suites: 1 passed` can sit beside
  `Tests: 0 total`. `vitest list` is the list subcommand only before any other subcommand. Clusters are
  expanded for pytest and make only.
- **A script shell set once holds for the session.** When any call sets a package manager's script shell or
  yarn binary (`npm config set script-shell`, `yarn config set yarnPath`, `yarn set version`, or a write of a
  config file the manager reads), that manager's typed, declared and listed checks are ordinary commands for the
  whole session, in the order-agnostic way the listing write is, so an earlier pass is withdrawn. `npm config
  set` and `pnpm config set` write the user file npm, pnpm and yarn share; `yarn config set` latches yarn; a
  write of `.yarnrc` or `.yarnrc.yml` latches yarn and of `pnpm-workspace.yaml` pnpm. A file tool's write is
  read for the setting it carries, so a registry edit does not latch, while a shell write and a Codex patch
  latch without reading content. A shell command latches only where it could change the file: a redirect into it,
  `tee`, `sed -i`, a copy, move or link with it as the destination, `git checkout` or `git restore` of it, or a
  segment that cannot be read. Staging or committing it, `git diff`, `cat`, copying it elsewhere and `rm` do not.
  `npx` is a run of npm, so npm's latch and `npm_config_*` reach it, which they do not reach `pnpm exec` or
  `bunx`; `corepack` before a manager is looked through, and `pnpm set` is read like `npm set`. Measured on npm 11 and yarn 1.22, and on pnpm
  as the next sentences say: `script-shell` (flag, config or
  file) and a yarn path change what runs, while `ignore-scripts` does not skip a named `npm test` or `pnpm
  test`, so it is not a trigger. `npm test --script-shell` and `--if-present` on the call refuse that call.
  The `.npmrc` latch covers pnpm because older pnpm reads it. Checked on 2026-11-01 with `script-shell` set to
  a program that exits zero: pnpm 8.15.9, 9.15.9, 10.20.0 and 10.33.0 take it from a project `.npmrc` and from
  `npm_config_script_shell`, so their `test` ran nothing; 11.0.0, 11.28.10, 12.0.0 and 12.9.1 do not (11.28.10
  checked for the `.npmrc` only). The setting reaches pnpm 10.20.0 and later from `pnpm-workspace.yaml`
  (`scriptShell`), and 9.15.9 did not read it there; 8.15.9 was not tried. Compass cannot learn the pnpm
  version from a transcript, so a write of `.npmrc` latches pnpm even where pnpm 11 or later would ignore it.
  That errs toward a withheld pass. Narrowing it would read a steered `pnpm test` on pnpm 8 to 10 as a pass.
  Limits: a setting already in a config file before the session, `npm pkg set`, and Pi, which builds no
  declarations and so latches nothing. Codex shell calls reach the same latch.
- **Package-manager config counts as the file.** A recorded write to an `.npmrc`, `.yarnrc` or `.yarnrc.yml`
  in any folder withdraws the package declarations, because `script-shell` or `yarnPath` there changes what
  `pnpm lint` runs without touching `package.json`. A shell call that names one counts as a write.
  A Makefile rule whose target holds `$`, `%` or `*` is a directive, since it can restate an existing target.
- **What `--diagnose` shows.** A file that is later repaired, or removed from the commit, stops being listed.
  Paths under the home folder are shown from it (`~/...`), and a Makefile or justfile over the line cap says it
  has too many lines instead of reading "over the byte cap".

### Amended 2026-10-28 (owner): a read of a listed file is not a write

The 2026-10-27 bullet above had any shell command that names the listing withdraw it, a read included, and
named only a fixed list of writers for a listed script. A reader who looked at their own listing with `cat` was
told the session had written it, and an interpreter that rewrote a listed script (`python3 -c`, `node -e`,
`perl -pi -e`, `ruby -i`) was not seen. Where the two differ, this one wins.

- **A read does not withdraw.** A command on DEC-23's closed read-only list that names the listing or a
  listed script (`cat`, `grep`, `rg`, `head`, `less`, `wc`, `ls`) is a read, and the page does not say the
  session wrote the file. A redirect into the file still makes it a write.
- **Any other command that names the file does.** Whatever is not on that list and mentions the file or the
  script by name, as a word or inside a quoted string (an interpreter's own code), counts as writing it,
  since the shell cannot say what that code does. Running a listed script is not writing it: the script
  alone, a listed command, or an interpreter given the script as its first argument, after any option that
  cannot carry code (`bash -x check.sh`); `source` and `.` run it too. A pure viewer (`jq`, `bat`, `diff`,
  `nl`, `shellcheck`, `git blame`, and `sed` or `awk` not editing in place) only reads it. A `sed` that
  runs a command (GNU `e`, or the `e` flag of `s`), an `awk` that loads a library (`-i`, `--include`,
  `@include`) or reads its program from a file (`-f`), and `less` given a log file (`-o`, `-O`) are not
  views. A command that will not parse, or whose substitution changes something, withdraws every listed
  file its text mentions.
- **Text sent to a program through stdin is seen, where it can reach a program that writes.** The body of
  a heredoc and a here-string are not words of any segment, so a command that sends a program text
  mentioning the file, as a heredoc or here-string (`python3 <<'EOF'`) or through a pipe from an earlier
  segment (`echo "...check.sh..." | python3`), counts as writing it. A program that only filters its
  input (`cat`, `wc`, `sort`, `grep`, `jq`) does not carry the name to a writer, so `cat check.sh | wc -l`
  and `cat check.sh | sort > sorted.txt` are views. A heredoc withdraws the name only when the name is in
  its body or in its own program's words, not when the name sits in an unrelated segment of the same call
  (`cat check.sh; python3 <<'EOF'`).
- **The residual is unchanged.** A write that builds the path indirectly, through a script or a variable, is
  not seen.
- **Pages accumulate.** A page of the paged reader keeps every listed-file write an earlier page saw, also
  where the page itself lists nothing, so the cursor never forgets one.
- **One parse per call.** A Bash call of up to 2,048 characters is parsed once and its segments reused by
  the scan for these names. A longer call is parsed each time it is asked for, so the process-wide memo does
  not hold a pasted script.

### Amended 2026-10-28 (owner): a CI poll counts only when it reads the session's own pull request

Item 6 made `gh pr checks` and `gh run view --exit-status` a tier 2 `ci_command` fact and asked for no binding,
so `gh pr checks 99 --repo other/old` exiting 0 counted as a CI pass toward the live floor although that pull
request has nothing to do with the session. A pass the reader's session did not earn is the false pass the
tiers exist to refuse.

- **The rule.** A poll counts only when its repository is the `origin` of the folder the session began in and,
  where it names a pull request number or a branch, the session is bound to that one. The repository is the
  poll's `--repo` or `-R`, a `GH_REPO=` prefix on the poll itself (which `gh` reads the same way), or a pull request or run URL; a URL that disagrees with `--repo` binds nothing. An earlier
  `export GH_REPO=` in the same call, like `GH_HOST` or `GH_ENTERPRISE_TOKEN`, binds nothing. A
  poll that names a repository is compared with the session folder's remote wherever the call ran, so
  `cd <other clone> && gh pr checks 3 -R <the session's repository>` counts. A poll that names none reads the
  call's own directory, which must be the session folder or a checkout whose remote equals the session folder's
  (a worktree or subdirectory), so `cd <other clone> && gh pr checks` does not count. A directory the shell
  decides (a variable, a command substitution, a conditional `cd`) is not placed, and an unplaced directory
  binds nothing: the session's folder is never substituted for it. `GH_HOST` and `GH_ENTERPRISE_TOKEN`, on the
  poll or exported earlier in the call, point `gh` at another host and bind nothing. A variable exported in an
  earlier call is not seen, which is accepted: the poll then reads as the session's own when it was not.
  Git runs only in the session folder and in a directory a poll ran in.
- **What binds a number or a branch.** The sources
  [DEC-30](#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze) uses for the press:
  the reader's goal naming the pull request by its URL, a `pr-link` record or a pull request the session
  created, each for the folder's own repository, and a branch the session pushed. `ci_read.poll_bound` reuses
  that module's URL, repository and branch checks and its record scan, and `git_status.identity` for the remote.
  A press binds one pull request, the newest. A poll may be any the session is bound to, so a session that opened
  two pull requests keeps both polls. A poll that names neither a number nor a branch reads the current
  branch's, and binds with the repository.
- **A run names no pull request.** `gh run view <id> --exit-status` counts when its repository (`--repo`, or the
  one a `https://github.com/<owner>/<repo>/actions/runs/<id>` URL carries) is absent or equals the folder's
  remote; any other operand binds nothing. Nothing further can bind a run id without a network call, so a run of another workflow in the
  same repository counts. That residual is accepted: the failure it permits is a run of the session's own
  repository.
- **No network, and fail safe.** Collection never calls the network, so a binding that needs one is not
  established. With the git probe off (`--no-git`), no `origin`, a remote that is not on `github.com`, or a
  poll that cannot be read (two repositories, two targets, a word outside the closed patterns), the poll is
  listed as a tier 3 command: its exit status stays on the row, it is published with `cannot_fail` and
  `result_reason` `ci_poll_unbound`, and no verdict, level or scan count reads it. The page says "a CI poll of a
  pull request or repository this session is not bound to". The goal's URL binds only at the scan that is given
  the goal, which is every collection and live estimate and not the frozen abstention packet, which therefore
  counts a poll only by the session's own records.
- **A goal URL in another repository.** It binds the press (`bind`), where the reader's words name what to read,
  and does not bind a poll, which must also be in the folder's own repository.
- **What leaves the machine.** An output tail of a poll that falls to a plain command is a tier 3 tail, sent
  only to the session's own vendor
  ([DEC-31](#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor)). The press
  decides it with the same binding as the published entry, from the session row's goal texts, and with none an
  unverifiable poll is withheld and never bound.
- **Ordering.** The binding is decided when the entries are chosen and not when the run is read, because a
  `pr-link` or a created pull request is often recorded after the first poll and the entry cache never sees one
  arrive. The live estimate replays each call position, so a poll made before the record shows unbound there
  until the next replay, and the stored reading reads the full transcript.
- **Recorded options.** Both commands skip help, browser launches and unrecognized or malformed
  flags, even in the background. They skip known conflicts too. For example, `--interval` needs
  `--watch`, and `--web=false` still conflicts with `--json`. In `-vh`, the second letter asks for help. In `-vRacme/widgets`,
  everything after `R` names the repository. A value can also take the next word. The last boolean
  setting wins, except that `gh` prints help even for `-h=false`. A bare `--` ends option parsing.
- **Edges closed 2026-10-28.** `gh pr checks --web` (or `-w`) only opens a browser and exits 0 whatever the
  checks say, so it is not a CI read, as `gh run view` without `--exit-status` is not. `command cd` and
  `builtin cd` run the builtin and move the directory like `cd`. A call that runs `eval` or a variable's value
  before the poll leaves the poll's directory unplaced, as a `cd` to a variable does, so a poll that names no
  repository binds nothing there; one that names the session's repository still counts. The folder's remote is
  read once and kept in memory on the runtime state, keyed by the stat of the repository's `HEAD` and `config`
  (a linked worktree's common directory included), so a collection or live replay that finds both unchanged
  starts no git. A global git config that moves a remote is not seen until one of those two files moves,
  which is accepted. The `earlier` words of a call are built once per call and not once per poll segment.
  A later pass closed the shapes left: a short-flag cluster holding `-w` (`-wi 5`) is a browser open, a call
  that runs `source` or `.` before the poll leaves its directory unplaced like `eval`, an all-digit operand too
  long to be a pull request number binds to nothing, and the stamp adds the inode so a same-size rewrite in
  the same clock tick reads as changed. The stamp opens only regular files, without waiting, so a named pipe
  where `.git` or `commondir` belongs cannot block a collection, and it is not computed at all under `--no-git`.
- **What was rejected.** Dropping the unbound poll from the list: a reader looking at a session that polled
  something sees nothing, and "ran" is the honest word. Asking `gh` which pull request a branch or run belongs
  to: that is a network call at collection time.

### Amended 2026-10-28 (owner): the edges of the command tiers

Seven loose ends in the tier 2 and tier 3 rules, each a way a reading weighed a command wrongly or cited one it
had set aside. None produced a false pass. Each is closed below.

1. **The unread-pass guard already counts commands.** It was reported as walking check histories only. It walks
   the ranked candidates, which hold every tier 3 command and tier 2 CI read, so a passed `make deploy` or
   `gh pr checks` the prompt left out is counted as an unread pass today. Closed with a test and no code change.
2. **A failed command outranks a passed one.** In the prompt's byte bound a failed command that could fail is
   ranked behind the reader's words, the checks, the writes, the pull requests and the skills, and ahead of the
   commands that passed and the agent's messages. A failed command the bound leaves out joins the unread
   failures, so a `consistent` on an outcome line cannot stand on the prompt's silence about it. A command that
   cannot fail is never ranked as a failure.
3. **One call, two places, two fact ids.** `cd a && make deploy; cd b && make deploy` and the same for a check
   made two facts with one title, record and time, and so one fact id. A segment whose line an earlier segment
   of the call already ran in a different place now hashes its position among those into the id. The first
   segment, every single segment and a line run twice in one place keep the id they had, so no stored citation
   moves. The `id_title` field that carries the hashed text stays server side and never reaches the page.
   `session_source` follows: it only needs a segment id for a repeat in one place now.
4. **gh's own error lines.** The test that withdraws a failed `gh pr checks` ran over the whole output, so a
   failing run with a check named `authentication`, or a link with `HTTP 500` in it, recorded no failure. It now
   reads a line only when it carries no tab, which a check row always does, and starts with gh's error shapes,
   after any number of `word: ` prefixes such as `gh: `, `error: ` or `GraphQL: `: `no checks reported`,
   `HTTP <status>`, `could not resolve`, `authentication`, a hint naming `gh auth login`, or a line ending in
   `(HTTP <status>)` such as `gh: Not Found (HTTP 404)`. That widened reading still withdrew a failure for any
   tab-free line among the check rows that looked like one, so it is narrowed to gh's own shape: the whole output
   is one short error message (at most four lines after the exit code) with no tab anywhere, because gh prints an
   error and no check rows. Output that holds a check row keeps its failure whatever else it says.
5. **The last stage of a pipe speaks for itself.** A command after a pipe was blanked whenever a working stage
   came before it, although the call's status is the last stage's own. It now follows the rule a check follows:
   a pass speaks for the last stage and a failure only for a call of one segment. The stages before it still
   read no result.
6. **A covered failure is not cited by the live level.** The scan counter already drops a tier 3 failure a later
   pass covers. The live level cited it anyway beside a floor it did not block. It now cites the failures that
   block the floor and no others.
7. **The notice content version does not move.** The command content class widened with this ruling and DEC-31,
   and the notice's `CONTENT_VERSION` is not bumped for it. DEC-31 item 3 has the first press run with no hold,
   and a bump would show the legacy "allow it again" change to a reader who has nothing to allow.

### Amended 2026-10-30 (owner): a line about how a check ran is judged from the record's facts about that run

The owner ruled on 2026-10-30 in the burndown session, choosing "Judge from recorded facts". An outcome line that
says how a check must run, such as "node --test tests/game.test.js is run once, unpiped, and its counts are
reported", is judged from what the record states about that run, not abstained on. This ruling owns the run
facts. [DEC-17's 2026-10-30 amendment](#amended-2026-10-30-a-not-reached-line-needs-its-work-shown-and-a-recorded-write-outlives-an-explanation)
records what it does to the shape contract. It supersedes the last paragraph of
[the 2026-10-07 clarification](#clarified-2026-10-07-known-applicability-and-an-actual-claim), which kept such a
line on its original expectation because a check published only its latest run.

The run facts are new. Before this, a check collapsed every run into its latest one, so the record could not
say how many times it ran. Each run of a check now keeps its time and whether the check's own pipeline piped,
into the next command or from the one before it, and the published check lists them as `runs`, oldest first.
Only the check's own runs are listed: a narrower failure that a later pass covers joins that pass's history for
its result, and its runs stay its own. Only the newest 16 are kept, because the fact reaches the page and needs
a bound. The session history store keeps no check fact at all (`semantic_history.is_check_fact`), so `runs` is
not stored there either.

The reading's row for the check says how many of those runs fall inside the window and how many of them piped,
in Compass's words: "ran once in the window read, not piped", or "ran 2 times in the window read, 1 piped".
Where 16 runs are listed and all of them are inside the window, the row says "at least", because older runs
were cut. The run words have room of their own: they never shorten the command below the 180 characters it had
before, so a check with every flag keeps its command, stays citable, and is still read by the rules that match
a line to a check. The output the check printed already reaches the reading under the tier and the grant
DEC-23 sets. Nothing new is sent beyond those words.

The trusted header keeps its warning that counts prove no run count or piping, because a check recorded before
this build, and another harness's check, state no runs. It adds: "Where a row states its runs, a line on how
that check ran rests on them and its output; a fact contradicting it is departure." That sentence is the whole
of the rule. No code reads the line for "once" or "unpiped", so the 2026-09-30 rejection of keyword relevance
stands, and whether a line is about how a check ran stays the model's judgement. The sentence is 126 bytes. It
moved no selected menu row on the ten frozen ninth-run cases. The header digests pinned in `test_reading.py`
were re-pinned for it, and three tests with a tight byte budget gained the same 126 bytes. A changed header
changes every request, so the tenth packet must be re-frozen and its request digests rebuilt from the new
prompts; the parser stamp moves too, because `project_context.py` and `reading.py` changed.

What it does not do:

- A check recorded before this build, and another harness's check, carry no `runs`. The row then says nothing
  about runs rather than guessing one unpiped run, and the header's warning applies to it.
- "Piped" is about the check's own pipeline. It does not say what the pipe fed, and a pipe in another command
  of the same call is not counted.
- The same command run from another folder, or with other arguments, is another check, so each row can say
  "once" while the session ran similar commands more often. That understates, which is the cautious direction.
- Whether the agent reported the counts is still read from the agent's messages, by
  [the 2026-10-01 rule](#amended-2026-10-01-a-line-about-what-the-agent-tells-you-cannot-be-shown).

The ninth run's question on case `a3c76f89` line_3 is re-adjudicated blind under the 2026-10-30 ruling. This
record states no expected answer for it. The facts are held by `test_check_run_facts.py`.

### Amended 2026-12-16 (owner, #1613) An aged plain command only withholds the level

This amends DEC-29 item 4. A later command can still age any pass. If Compass does
not know what the earlier command checks, that pass can no longer show the outcome
on its own. It leaves the level at Can't tell and gives no reason to rerun a check.
A later edit to a project, for example, says nothing about whether creating it
departed from the goal.

A known test, lint, build or CI check keeps its earlier rule. Its aged pass can
still raise the analysis to Medium. When the record shows only a later command,
the board says a command ran after the check. It names file writes only when
the record shows them. When Compass withdraws a pass, it keeps the check's
citation so a rerun cannot erase the finding from the earlier reading. An older
reading without that citation needs one identifiable aged check in its window.

### Amended 2026-12-16 (owner, #1615 and #1616) A read keeps a pass fresh and cannot show completion

This extends DEC-23 item 3 and DEC-29 items 3, 4 and 6. If the agent runs the tests
and then looks up an issue, the tests still count. The lookup itself shows nothing
about whether the agent finished the work.

The closed list gains these commands. A redirect to a file still counts as a change.

- `sed -n` only when Compass can read every script as literal, complete commands
  that neither write files nor run commands. For example, `sed -n '$p' f` prints
  the last line, but the shell can expand `"$p"` into a different script.
  This rule covers positional scripts and every `-e` or `--expression` argument.
  Compass rules out in-place edits (including `-i` in a cluster and `--in-place`),
  script files (`-f` or `--file`), `w`, `W` and the `w` flag on a substitution.
  It also rules out bracket expressions, comments, branch blocks, shell expansions
  and syntax it cannot prove safe.
- `jq` without an output redirect. Even `>/dev/null`, `2>&1` and `2>&-` age a
  pass. An input redirect or a comparison inside a quoted filter leaves it fresh.
- `gh issue view`, `gh issue list`, `gh label list`, `gh project view`,
  `gh project item-list`, `gh project field-list`, `gh auth status` and `gh pr diff`.
- `git branch` when listing branches. A name alone creates a branch. Deleting,
  renaming, copying, setting or unsetting an upstream and editing a description
  count as changes. A pattern after `--list` only selects branches to show.
- `git fetch`, even though it can update Git's own records.

The same rule applies after a command hook rewrites the call (#1614). Compass reads
`rtk read` as `cat`, or as `head` or `tail` with `--head-lines` or `--tail-lines`.
A bare `read` is a shell builtin. Neither `rtk proxy` nor `rtk bypass` turns it
into a file read.

Compass looks through up to three wrappers in a command, including when it
reopens a saved title or checks a command the reader listed. For example,
`command -- env rtk git branch -vv` leaves a pass current. Options and assignments
add no layers. The limit includes launchers in the listing itself. If you list
`nice make verify`, two more launchers fit. A fourth wrapper ages an earlier
pass and cannot earn a new one, even around `pytest`. The title and output
masker keeps looking for the program past that limit.

`xargs` counts toward that limit. Its input can add arguments that the title
does not show. For example, `xargs git log < options` can write a file if the
input supplies `--output`. Compass ages the earlier pass and withholds success
even if you listed the command.

Compass recognizes the same reads by absolute path and after Git options.
For example, `/usr/bin/git -C sub status` and `git --no-pager log -1` leave a
pass current. A file named by `git log --output` still counts as a write.

A numeric abbreviation such as `git branch --abbrev=8` still lists branches. A
later `-d old` deletes one. An unknown branch or sed option ages the earlier
pass and cannot prove success, even if the reader listed the command. Compass
also withholds success for a literal sed print without `-n`. It still ages
an earlier pass, even when you listed it as a check.

An older record can call a read a passed command or check. Compass checks the command again
even when the record says it could fail. The read supplies no work or support for
a consistent goal or outcome line, even on a saved reading. A passing test or a
CI result bound to the session can still show the outcome. Compass can resolve
a citation to a loaded read without counting it as work or asking the reader to
load more entries.

A file redirect, or any output redirect on `jq`, leaves the command subject to
the ordinary rules for its exit status and timing. Compass keeps the redirect
decision alongside the command's status flag and omits the target from the
title. A redirect flag alone cannot establish work. Compass reads the full
command title, including parentheses in arguments, before it adds result words
to the ledger.

No separate score for item 9's ordinary commands is on record. The broader
[October 30 run](abstention/README.md#tenth-qualification-outcome-2026-10-30)
had two false reassurances in 96 questions. The
[October 31 retry](abstention/README.md#retry-qualification-outcome-2026-10-31)
had none in 96. Neither tells us how often a model cited a read as proof.

## DEC-30: Compass may read a pull request's CI state when the reader presses Analyze

Decided by the owner on 2026-10-27 (DRC-4973). This layer writes the ruling down; the layers that follow build
it. SECURITY.md, the shipped skill and the promise map change in those layers, not here.

**The question.** A session that opens a pull request usually ends with the real check, the pull request's CI,
running somewhere the transcript does not record. May Compass ask GitHub or GitLab for that state when a reader
presses Analyze?

**The ruling is (a): yes, on by default, folded into Analyze drift.**

1. **One control, with a turn-off.** There is no separate button. Like the quota read, it has a page setting and
   a `--no-ci-read` option. One line naming the read joins the existing notice, and there is no consent step,
   as [DEC-28](#dec-28-a-model-may-summarize-a-session-and-the-summary-is-kept) already rules for model calls.
2. **Binding.** The pull request is the goal's URL, or Claude Code's `pr-link` and push records when their
   repository matches the session folder's own git remote. A `/goal` the reader typed counts as the reader's
   words. When the goal names one pull request and the record another, the goal wins.
3. **What green means.** Pending is never a pass. Skipped checks count as neither a pass nor a failure, so a
   pass on the checks that ran stands. Zero completed checks is no result. Where the provider reports which
   checks are required, they are preferred.
4. **The session's commit.** CI counts only when the pull request's head equals the HEAD of the session's
   folder, read with the existing git probe. A head that moved past it is named, and that CI does not settle the
   session's lines.
5. **A session that edited CI configuration is not blocked.** For `.github/workflows/**` or `.gitlab-ci.yml`
   the reading carries a caution line that the session changed the CI config, and the model judges whether that
   weakened CI.
6. **A CI fact is a recorded harness fact** for an Analyze reading's None or low, as the DEC-26 amendment of
   2026-10-27 records.
7. **Stored with the reading**, labelled with the time it was read.
8. **Harnesses.** Any harness with a goal URL. Binding through transcript records is Claude Code only for now.
9. **Where it does not run.** Not the Live monitor and not the unasked lane for now, so no network call happens
   without a press.
10. **Launch safeguards.**
    - An absolute binary, resolved against a PATH with no relative entries, as the git probe does.
    - A Compass-private empty working directory.
    - `GH_*`, `GITLAB_*` and `GL_*` overrides stripped, with prompts and update checks off.
    - An explicit `--repo HOST/OWNER/REPO`, validated against a closed pattern.
    - Known hosts only: `github.com`, or a host in the tool's own hosts configuration; https; never an IP
      literal.
    - A hard timeout that kills the process group.
    - JSON parsed whatever the exit code, size-capped and schema-validated.
    - Stderr never stored beyond a closed error token.
    - Check names are writable by whoever writes the workflows, so they take a closed character set, are
      clipped, and are sent as quoted fields. Description, link and log text are never read.
11. **Refusal order and rate.** `--no-observer-model`, Pause model calls and the Analyze cap are checked before
    any launch. There is one read per pull request per press, with a cache floor.

**What it reopens.** SECURITY.md scope item 1, where three outbound kinds become four, and the 2026-10-23 choice
not to read `pr-link` ([DEC-23](#amended-2026-10-23-owner-pr-and-skill-facts)). The repository and the pull
request number are session content, and they leave the machine with the reader's own login.

**What was rejected, and why.**

- **(b) A separate Check CI control.**
  [DEC-27](#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result) keeps one primary
  action on the first view, and a second press for the evidence the first needs asks the reader to know which to
  press.
- **(c) Parse CI rows from shell text.** It misses polling loops such as `out=$(...)`, an output-rewriting hook
  can change what the transcript holds, and `echo` forges the same text. It reads what the agent printed, not
  what the provider recorded.
- **(d) No.** The pull request's own checks are the strongest evidence a session of this kind can have, and
  leaving them out is the 95.6% problem
  [DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes) measured,
  one layer up.

**Built by**, in words: the layers that follow add the binder, the guarded launcher for `gh` and `glab`, the
fact and its store, the page setting and `--no-ci-read`, and the notice line.

### Amended 2026-10-27 (owner): the `gh` read is built, for `github.com`

This layer built the ruling for GitHub first. The `glab` read and a host from that tool's own hosts file
followed, in the next amendment, so for GitHub the known host is `github.com` and nothing else, and a goal
that names a host neither read knows contributes no pull request, and the session's own records may still
bind one. The ruling's other items stand as written, and these are the choices it left open.

- **One fact per check, built from the stored record.** A `ci_check` entry carries the check's name,
  bucket and completion time, and Compass's own word for whether it may settle (`ci_counts`). The record
  is stored beside `criteria` as `ci` and the entries are rebuilt from it every time, so a citation
  resolves in the prompt, in the stored reading and in the level, with the same ids. The entry's time
  is the read's, because the pull request's state at the press is no event of the session. A last-turn
  reading's stop therefore does not cut it, and the head test of item 4 is what ties it to the session. For
  the same reason a read never stands in for a session that did nothing since the reader's words: the
  window and the stop are tested over the session's own entries, and a reading with none still withholds.
  The page rebuilds the same entries from the stored record (`ciEntries`) so a citation of one resolves and
  a line resting on a check that does not count is refused there as it was here. They are in no list and no
  numbering.
- **What counts.** A pass counts when the pull request's head is the session folder's HEAD and every
  check that counts has passed, with none pending, failed or cancelled and at least one passed. A failure
  counts when the head matches. Where GitHub names required checks, only those are listed and counted.
  Anything else is listed so the reading can say it, and settles nothing. A session folder that cannot
  be read (`--no-git`, a missing directory) gives no head to match, so nothing settles.
- **Binding order.** A goal that names exactly one pull request by URL binds, and one that names two
  binds none. Otherwise the newest `pr-link` record of the folder's own `origin` binds, and then the
  newest pushed branch of it, which is looked up once for its number. That look-up sends GitHub the
  branch's name once, the one place a push-bound read sends more than the repository and the number. A record naming another
  repository binds nothing, because a transcript can say anything and only the folder's own remote says
  it is this one.
- **The harness's own verdict.** A goal verdict that names the bound pull request agrees when its CI
  counts as passed and is disputed when a failing check counts. The goal's own words are read when the
  reason is empty, as for a created pull request.
- **A caution, not a block.** A write to a workflow file or `.gitlab-ci.yml` puts the caution on every
  `ci_check` entry the model reads, and the reading still settles.
- **The page's setting is a marker file** in the state directory, so every dashboard of this account
  and every tab reads one answer. `--no-ci-read` wins and the page cannot lift it.
- **One read per pull request, and a floor.** A press reads a pull request once: the head, the checks, the
  required checks, then the head again, because `gh pr checks` names no commit and a push between the first
  look and the listing would put the new commit's checks under the old head. A pull request read within 30
  seconds is not read again, and only a read that answered is kept, so a reader who fixes a missing or
  signed-out `gh` is not told the old answer.
- **The notice carries one line** about the read, only while the read is on, and the page's switch sits
  under the list. The notice's content epoch is not bumped, so a reader who has seen the notice before sees
  the new line in the route's disclosure under What is sent and is not shown the notice again.

### Amended 2026-10-27 (owner): the `glab` read is built, for a goal URL on a host glab names

This layer builds the GitLab half of the ruling on the `gh` read above. The ruling's other items stand
as written, and these are the choices it left open.

- **Binding is the goal's URL alone.** A goal that names exactly one merge request by
  `https://HOST/GROUP/.../PROJECT/-/merge_requests/N` binds it, and one that names two requests binds
  none, across both providers. No transcript record binds a GitLab merge request, because whether
  Claude Code writes a `pr-link` for one is not measured
  ([the note](captures/claude/gitlab-merge-request-read-unmeasured.md)). A goal that names a GitHub pull
  request and a GitLab merge request binds none.
- **Hosts come from glab's own file, before anything starts.** The host names under `hosts:` in
  `glab-cli/config.yml` are the only hosts read; no value in that file is kept. A goal URL on any other
  host binds, because the reader's words name it, and then starts no `glab` and is said beside the
  reading as `host-not-configured`. A host is read only when it is a dotted name, exactly equal to one
  in the file, over https, and never an IP literal or one carrying a port. This is the ruling's item
  10, "known hosts only", as it applies to a tool whose hosts the reader configured.
- **No token reaches a host it was not given for.** `GITLAB_TOKEN` applies to any host a command
  names, so it is stripped with `GITLAB_HOST`, `GL_HOST`, `GLAB_*`, `OAUTH_TOKEN` and `REMOTE_ALIAS`.
  The cost is that a reader who signs in by `GITLAB_TOKEN` alone reads nothing; `glab auth login` keys
  its stored login by host and works.
- **The same fact, with a closed status table.** `glab api` makes fixed GETs: the merge request for
  its head commit and pipeline, the pipeline's jobs (a hundred a page, ten pages, and more than that
  is unreadable and never a pass), and the merge request again for the head. A job's status maps to
  the bucket vocabulary the GitHub read defines. A job allowed to fail counts as neither a pass nor a
  failure, a manual job is pending unless it may be skipped, and a status outside the table makes the
  read unreadable. GitLab names no required checks, so `required_only` stays false. A pipeline whose
  own status disagrees with its jobs, as when a trigger job's child failed, is listed as a check named
  `pipeline`, so a green set of jobs never stands over a failed pipeline. A pipeline replaced between
  the two looks matches nothing, as a moved head does.
- **The pipeline must have run the request's head.** The merge request answer's `head_pipeline`
  carries the `sha` the pipeline ran. A pass counts only when that equals the request's head and the
  session's commit, both looks, so a pipeline that lags a new push, was skipped by rules, or ran a
  merged-results commit is listed and settles nothing.
- **A host whose configuration redirects the call is not read.** `glab` resolves `--hostname`
  through `api_protocol`, `api_host` and `skip_tls_verify` in the host block. A host whose block
  sets a protocol other than https, an API host other than itself, or skipped TLS verification is
  dropped, so it reads as `host-not-configured` and launches nothing. Only those three values are
  read, and no token.
- **A repository is stored with its host.** A GitLab repository is `host/group/.../project`, and no
  GitHub `owner/repo` holds a dot, so the stored record, the fact and the page tell the providers
  apart from that one field and the record gains no key. The facts say `gitlab`, the source
  `GitLab merge request pipeline job, read by Compass`, and the page names the merge request by `!N`.
  A harness verdict that names the merge request by its URL, `MR !N` or `merge request N` agrees or
  is disputed as it does for a pull request.
- **The notice line and the switch name both providers.** `--no-ci-read` and the page's switch govern
  both, and the line under What is sent says GitHub or GitLab.

### Amended 2026-10-28 (owner): the CI read follows the press, says what it left out, and reaches a correction

These are the follow-ups the review of the `gh` read found. The ruling's items stand as written, except that
item 8 narrows: a goal URL is read only where a session folder is known, so Gemini, Cursor and every other
harness that records none read nothing.

- **The read waits for the decision to read.** `produce` is handed the read as a callable and runs it only
  after every refusal that precedes the model call, the ones that depend on the session's own entries included
  (nothing since the words, nothing inside the stop, no entries), so a press that is withheld launches nothing. A Cancel kills a
  `gh` or `glab` call already in flight, because each call's process group is handed to the job as the model's
  CLI is, and the CLI takes the handle after it.
- **A session with no recorded folder reads nothing.** Only Claude Code, Codex and Pi record the folder a
  session ran in, and one of them whose transcript cannot be found has none either. Without it the pull request's head can never equal the session's commit, so no launch
  could settle anything. The press stores a record whose error is `no-session-folder`, which the page words,
  and starts no process. A press that binds no pull request still stores nothing.
- **The checks left out are counted.** Where the provider names required checks, the record carries
  `not_counted`, the number of other checks it did not weigh, and the card says "N non-required checks not
  counted". Item 3 is unchanged: a failing check that is not required still counts for nothing. The key is
  optional in a stored record, so a reading made before it was kept still reads, as none left out.
- **An ssh remote binds as `github.com`.** `ssh.github.com` is `github.com`. A host of the form
  `github.com-<suffix>` is an ssh alias, and resolving it with `ssh -G` would start a process, so it counts as
  `github.com` only when the goal's URL or a `pr-link` record names the same owner and repository on
  `github.com`. An alias never binds a pushed branch alone, because a branch names no host.
- **A correction names a failing CI check.** A departure may cite a CI check, which is no entry of the
  session's record and has no number on the page. The correction adds the stored reading's CI facts to the
  record it reads, treats them as work, and writes `, where CI check "<name>" failed on the pull request` after
  the line's time, in the budget a quoted message already has. The name is the closed-character-set name the
  record keeps. It is repository-controlled text, shown in a correction the reader reviews and copies, and
  the reader is told to read it before pasting. The page's `correction.ts` needs no change: the server
  composes the check's text, and `useFollowCorrection` keeps only the cited ids the page holds, so a `ci:` id
  never marks a held correction stale. A check cannot be a check that failed after the words, so a CI failure alone is still nothing
  to steer from.
- **A reason that names only CI jobs reaches the CI facts.** A goal verdict whose reason names no pull request
  but names a job of the one the press read for this session (the whole name, bounded as a token, and quoted
  when it is one plain word, and in a clause that claims a result, so "wired the job in", "is not passing
  yet" and "will fail until" count as no claim) is agreed or disputed by that job's result, on the same counting rules. Without a
  read bound to this session there are no CI facts, and the reason stays as unconfirmed as before.

### Amended 2026-10-28 (owner): a read needs a readable session commit, a changed CI configuration is a caution, and a job claim is read by its own clause

Three loose ends in the `gh` and `glab` read and in how a reason is checked against it.

- **A folder whose commit cannot be read launches nothing.** A recorded folder with no readable commit (the git
  probe is off, the folder is not a repository, or `git` is missing) can never match the pull request's head, as
  a session with no folder cannot, so `gh` or `glab` would settle nothing. The press stores a record whose error
  is `no-session-commit` and starts no process, and the page says the commit could not be read. This is the
  `no-session-folder` rule one step later; before it, such a press launched and stored a read that settled
  nothing.
- **A changed CI configuration is a caution, not a block.** The record already carried the caution, and the
  pass-agrees check ignored it. A pass on a session that wrote a workflow or pipeline file still agrees with the
  harness's `met` verdict, with its own reason, `ci-passed-config-changed`, which the page words as "CI passed,
  and the session changed its CI configuration". A failure still disputes, and the level is unchanged.
- **A job is named by its own words.** A one-word job name ("lint") is an ordinary word, so only a quoted
  occurrence names the job, and a claim word counts only in a clause holding such an occurrence: "The `lint` job
  exists. The lint is clean." no longer agrees. A claim hedged by a requirement, a doubt or a question
  ("cannot pass", "needs to pass", "should pass", "I doubt it passes", "whether it passes") counts as no claim.
  A pass the clause scopes to the reader's own machine ("passes locally", "on my machine") counts as no claim
  either, so a CI pass does not agree with "the `lint` job passes locally but CI fails".

### Amended 2026-10-28 (owner): the GitLab read's follow-ups

These are the follow-ups the review of the `glab` read found. The ruling's items stand as written.

- **The words name the provider.** A GitLab check says `passed on the merge request` and a GitLab head that
  moved says `the merge request head is not this session's commit`; a GitHub row keeps `pull request`. The
  producer, the page's stored-entry words and the shared vocabulary fixture carry both sets, so a citation
  resolves on the page as it did in the prompt, and a correction quotes the provider's own word.
- **A GitLab repository is never `github.com`.** `github.com` and every name under it is refused as a GitLab
  host, so a URL such as `https://ssh.github.com/.../-/merge_requests/1` binds nothing and launches nothing.
- **One deadline covers the GitLab read.** The read makes up to twelve sequential calls, each allowed 20
  seconds, so a slow server could hold a press for four minutes. A deadline of 60 seconds over the whole
  read is checked before each call, and a call is given no more than the time that is left. Past it the read
  ends with the `timeout` token and settles nothing.
- **A quoted key in glab's file is the key.** `"api_protocol": http` redirects a host exactly as the unquoted
  spelling does. A host block that holds a line Compass cannot place a key in (a tab, a flow mapping or
  sequence, a complex key, a tag or a block scalar) is not read, because the key it hides may
  be one of the three Compass refuses on. An anchor, alias or merge key anywhere under `hosts:` leaves no host read, because an anchor under one host can be merged into another. `skip_tls_verify` is an allow-list: only a bare false, no, off, n or 0 keeps the host. A host written inline, `HOST: {...}`, names no host.
- **`GLAB_CONFIG_DIR` is not followed.** Compass reads `glab-cli/config.yml` from `XDG_CONFIG_HOME`, else
  `%APPDATA%` on Windows or `~/.config` elsewhere when it is unset, and never from a folder `GLAB_CONFIG_DIR` names, because that variable is
  stripped from the child and honouring it for the file would let the environment pick which file decides the
  host. If the usual file does not admit the host and this override is set, the read says
  `glab-config-unusable`, and the way out is in
  `HOW_TO_USE.md`.
- A refused or unreadable configuration publishes `glab-config-unusable`; a usable file that does
  not name the host still publishes `host-not-configured`. One leading UTF-8 BOM is removed,
  as yaml.v3 does, and only space and tab are trimmed around keys and values. Unicode whitespace
  in a scalar remains part of it, so a protocol spelled `https` followed by a nonbreaking space
  cannot admit a host. Neither failure launches glab or publishes file contents.
- **A goal verdict names a merge request on GitLab.** The reasons `ci-passed` and `pr-created-before` said
  "the pull request" whatever the provider. The page now takes the provider from the reading's own stored CI read
  (the repository `host/group/project` of a GitLab read) and says "merge request" for it, for a reason and for a
  claim that gave none. With no CI read the page reads the verdict's own reason: a GitLab merge request URL, or `MR`
  (in capitals only, as the producer reads it, so "Mr Smith" and "Mrs Smith" are people) or "merge request" wording,
  or a bang number such as `mr !12` in any case, with no `PR` or "pull request" beside it, says "merge request", and
  anything else says GitHub's word. No token or producer field changes.
- **What was rejected.** A single deadline applied by shortening only the last call, which lets eleven slow
  calls through. Following `GLAB_CONFIG_DIR`: the host list would then depend on a variable the child cannot see.

### What a progress check may send

Owner ruling, 2026-12-15. An ordinary [Check progress](design-calm-compass.md#glossary)
press must match the send settings the reader saw. Another tab can turn on pull request
checks after the last board read. Even a final health check sees the same board.

The route publishes `consent_token` only for a usable requested check. It is the lowercase
SHA-256 hex digest of UTF-8 JSON with sorted keys, compact separators and ASCII escaping.
The complete inputs are the domain `compass-reading-send-v1`, harness, provider, model,
words and tool destinations (including empty strings), requested content tier, other
commands' output policy, output tail length and effective `ci_read` (`on`, `off` or `flag-off`).
Claude Code sessions use the agent-message tier, Codex the wider requested words tier
and the rest the ordinary words tier. With no tool destination the policy is `none` and
the tail length is zero. Otherwise checks include tails and other commands carry output
for the same vendor or just status with the command for a different vendor. Advance the
domain version if a disclosed rule changes without changing these fields, including
message classes, caps or CLI additions.

A wording change, a different fallback explanation or a consumed notice changes no send.
Neither do job state, time, remaining allowance or the four size preferences. The token
covers effective values, so a setting that changes and returns to its original value still
matches. Session identity, goal revision, draft and settlement have separate checks.
Long analysis keeps its plan binding.

Compare once after revision or legacy Keep and route checks, before permission, ordinary
adoption or taking a running monitor's slot. Carry that route into the job. The lazy CI
read needs both the admitted setting and the live setting to say `on`. A later switch
can stop a pending read but cannot add one. The terminal prints the route's disclosure
before the request and any returned notice after it. A refusal waits for a new press.
[Security and limits](security/model-calls.md#reader-requested-permission-and-rolling-budget)
covers the replies and what the comparison cannot prove.

## DEC-31: the text of a command that is not a check may leave the machine, by vendor

Decided by the owner on 2026-10-27 (DRC-4987). This layer writes the ruling down; the layers that follow build
it. SECURITY.md, the shipped skill and the promise map change in those layers, not here.

**The question.** [DEC-23](#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work) item 5 keeps
the text of a command that is not a check on the machine: "its time only, never its text". May that text leave
in a reading?

**The ruling is a vendor rule, not a content rule.** A Claude Code session has already sent every command and
every output to its own vendor. Reading it through the same vendor exposes nothing new.

1. **Same vendor as the session.** A Claude Code session read by Claude Code, the Live monitor's Haiku
   included: every command's masked line and its redacted output tail may be sent.
2. **A different vendor.** For example Codex reading a Claude Code session: every command and its exit status
   may be sent, and output tails for tier 1 and tier 2 only
   ([DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)'s
   tiers).
3. **One line in the existing one-time notice names it.** The first press runs, as
   [DEC-28](#dec-28-a-model-may-summarize-a-session-and-the-summary-is-kept) already rules, with no hold until
   the notice is seen.
4. **Upkeep, never blocking.** Redaction learns the shapes found leaking: gcloud `ya29.` tokens,
   `SecretString` values, netrc passwords, `curl -u user:pass`, `Cookie:` headers and others. A stored
   departure explanation is scrubbed with the call's masked values. Neither holds a build or a press.
5. **Item 10 of DEC-23 opens for failed results only.** The unasked lane receives failed results now, without
   waiting for DEC-18's rubric thresholds, and never receives passes, because a failure raises departures and a
   pass never reassures.

**What it reopens.** DEC-23 item 5, "its time only, never its text", as narrowed on 2026-09-24 and restated in
[the 2026-10-23 PR and skill amendment](#amended-2026-10-23-owner-pr-and-skill-facts), and DEC-23 item 10, "the
unasked lane never receives tool outcomes", for failed results only.

**What was rejected, and why.**

- **(a) Nothing more leaves.** It protects against a disclosure the same vendor has already received, and it is
  the reason a reading of a session full of project commands could not name one of them.
- **(b) Program name and exit status only.** It tells a reading that something ran and not what, so the model
  cannot judge whether the command bears on a line, which is the judgement
  [DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes) leaves to
  it.
- **(c) A closed list of programs.** It is DEC-29's rejected option (c) again, for text: always behind the
  commands a project has.
- **(d) The masked line and tail for every command to every vendor.** Unsafe across vendors with today's
  redaction. A second vendor has received none of it, and the shapes in item 4 show redaction still learning.
  Cross-vendor therefore stays at the command and its status.

**Built by**, in words: the layers that follow add the vendor comparison, the two admission levels, the notice
line, the redaction shapes and the scrub of a stored explanation, and the failed-results-only admission for
the unasked lane.

### Amended 2026-10-27 (owner): the vendor rule is built

The press compares the vendor of the route with the vendor of the session's harness
(`reading_route.same_vendor`). The same vendor sends every command's masked line and redacted tail. Another
vendor sends each command's line and status, and `reading_route.tails_for` drops a tail whose call holds a
tier 3 command, since a tail is the whole call's output and a call that held both a check and a command would
otherwise carry the command's text across. The one sentence in the notice's tool-output item says which
applies: "Other commands go too, with their output." or "Other commands go with their exit status and no
output." The Live monitor sends no output tail at all, so it needed no second rule.

A line is masked as a check's is, with one addition: a quoted word that the masking cannot read word by word
is shown as `…`. A `bash -c` script that did not parse is the case that showed it, and masking one word at a
time left half of a value behind. The script given to `python -c`, `node -e`, `ruby -e` or
`perl -e` is shown as `…` the same way, under the rule in the
[DEC-23 amendment of 2026-10-28](#amended-2026-10-28-owner-more-command-line-forms-are-masked-inline-scripts-are-opaque-and-the-scrub-is-one-pass).

### Amended 2026-10-28 (owner): a press reads a long session whole

Measured on an 18-hour Claude Code burndown: the press read back to the window's start in a quarter
of a second, then kept 103 of 187 messages under the project's 100-event cap, listed 12 of its
checks, scanned 8 MiB of a 17 MB parent and none of its 282 subagent transcripts, and sent a
16 KiB prompt with each of the agent's messages cut to one line. The reading said it could not
tell. The owner ruled that a press reads the session whole, within bounds the reader sets.

- The bounds are the reader's, on the Settings screen (`settings`): the prompt (512 KiB by
  default), the messages and checks kept (2,000), the checks and
  files listed (1,000) and the
  transcript bytes scanned for checks, the subagents' included (512 MiB). The old constants are
  the floors, and the project page, the unasked lane and the summaries keep their own.
- A check `&&` joins ahead of a later check whose own summary ends the output passed, because the
  later one ran only after the earlier exited 0.
- Checks separated by `;`, each cut by `tail`, each take their own summary line in order, read only
  when there is exactly one such line per group of `&&`-joined checks and the last ends the
  output. Setup may run before the first check; any other printing command between checks reads
  nothing. A bare unittest `OK` counts when the command names the tests it runs, since a named
  module, class or method is never an empty discovery, and a project's own `run_tests.py`-style
  wrapper reads as unittest under unittest's rules.
- A pull request merged by a commit the session folder's history holds counts as its head would
  (`merged_in`), checked with `git merge-base --is-ancestor`.
- A consistent line resting on the agent's account reaches the evidence floor on green pull
  request checks that count, with none failing. Known limit, left for a later ruling: these checks
  are not aged by work done after them, so a merged pull request's checks can back a line about
  later commits on the same branch.

The same session then read all 1,148 entries after its intent in a 431 KB prompt, its passed runs
rose from 3 to 451, and the reading drew None or low.

### Amended 2026-11-04: larger prompts need a route allowance

The separate explicit [long-analysis mode](design-long-analysis.md) divides admitted native
evidence across bounded calls and reconciles against originals. That record owns its planning,
accounting and restart decisions. The intent, evidence and qualification rulings here still
apply; neither a larger single prompt nor multiple calls makes model output proof.

The stored prompt preference now ranges from 16 KiB to 2 MiB, with the default still 512 KiB.
It limits one assembled Analyze prompt, not the outline or Summary's source coverage. Keeping
the preference separate from admission lets a reader retain it across route changes: a small
actual prompt may pass even when the preference exceeds that route's allowance. Clamping the
preference to today's route would silently change the next reading on another route.

The policy measures the assembled UTF-8 prompt and explicit system prompt. Its extended path
recognizes only direct Claude routes with the exact IDs `claude-sonnet-5`, `claude-sonnet-5-5`,
`claude-sonnet-5-6`, `claude-opus-5` and `claude-opus-5-5`. It starts with a 1,000,000-token window and a 2 MiB byte
ceiling. The [model overview](https://platform.claude.com/docs/en/models/overview) and
[Claude Code context documentation](https://code.claude.com/docs/en/model-config#extended-context)
are the external basis, not evidence of account access. Unknown IDs, remapped models, gateways,
cloud deployments and Codex retain a conservative ceiling of 512 KiB. An observed lower window
can only reduce either ceiling, never enlarge it.

For a known or configured window, the policy reserves 128,000 tokens for generation, including
thinking and answer, 16,384 for the CLI, and the explicit system prompt estimated as UTF-8 bytes
divided by three, rounded up. The prompt uses the same estimate. These are policy reserves and a
heuristic, not measured hidden overhead or a tokenizer bound. A window smaller than the reserves
leaves no room. An allowance below the setting's 16 KiB floor is not advice to save an impossible
value; a small enough actual prompt may still pass a positive allowance. `fit_verified` and
`policy_verified` remain false. No credential read or token-count network call is added.

Applicable environment, managed settings and per-model restrictions contribute their smallest
valid limit. Malformed or ambiguous controls, unreadable policy, unsupported policy sources,
known dynamic policy and compaction or model-switching conflicts refuse. Requested Analyze uses
the child environment and inline settings described in
[Claude Code reading calls](security/readings.md#claude-code-reading-calls). It rechecks controls before
admission and before launch. The final practical read applies every observed deployment, window
and refusal control to the same unchanged prompt and actual explicit system prompt through the
shared capacity policy. It refuses before runner entry if the new allowance is exceeded, keeping
the already reserved attempt counted. It does not freeze the external CLI's policy. The CLI can
[refresh managed settings](https://code.claude.com/docs/en/server-managed-settings); cache absence
and disabled nonessential traffic do not prove otherwise. A file can also change after the last
read. This boundary is why neither the estimate nor the local settings read is a fit or policy
receipt.

Admission runs before the job's model-attempt marker and reservation, with Pause, cancellation,
destination and shutdown gates preserved. An initial refusal starts no model call and reserves
no Analyze attempt. A configuration failure detected after reservation remains counted. The
assembled prompt is never silently rebuilt, evidence removed or another provider tried to meet
the allowance. Settings GET/POST and the selected requested route publish previews without actual
input counts or an admission verdict; the Settings screen keeps malformed or missing previews
unknown while leaving the saved limits editable.

The session's Next Analyze prompt line uses the same validated preview and allowance wording
as Settings. It sits outside the retained assessment, so a changed route describes the next
press without restating what an older reading covered. Missing or malformed previews remain
unknown. In the normal Analyze-control layout, an initial admission refusal persists as an
ordinary visible outcome after the job ends and across board refreshes; its session count
stays unchanged and it saves no assessment. The inherited pending-direction layout omits that
stored outcome while its intent question stands; the browser comparison confirmed this on
both the merged base and this change.

A failed requested Claude CLI call reports an overflow, in text mode, as one line on standard
output that starts with the CLI's fixed constant `Prompt is too long`, with an exit code of 1
and an empty standard error; `invalid_request_error` appears only in the JSON mode's result
fields ([measured shape](captures/claude/cli-failure-shapes-2.1.333-macos.jsonl)). Compass
treats a nonzero exit whose bounded prefix starts with that constant as a CLI context-limit
hint, and still accepts the older `invalid_request_error` plus `prompt is too long` pair for
gateways. The attempt stays counted, and the reader's sentence says the session is too large
for one check and that no new reading was saved. The reader can lower Prompt size in Settings. There
is no automatic retry, shortening or provider switch. When the CLI reported its count and limit,
the reader's next press reads less instead
([2026-12-01 ruling](#owner-ruling-2026-12-01-the-next-press-reads-less)), and so does every press
after it until the reader changes the Prompt size limit
([2026-12-02 ruling](#owner-ruling-2026-12-02-the-smaller-size-lasts)).
Successful output is not searched for error prose. The text-only reply establishes neither a
provider receipt nor a generation stop reason; unclassified failures, including Codex's, stay
unclassified.

Optional `reading_diagnostic` records the latest stored Analyze outcome, which can be a failure
alongside an older assessment. Preparation measures actual assembled prompt bytes and prompt
construction time only. Selection records eligible and selected ledger/message counts and the
bytes of message rows actually serialized, including JSON quoting. Available character counts
describe only those selected messages; unknown original lengths remain null. A separate model
guard measurement covers its gates and invocation, excluding earlier source collection. Its
reservation flag distinguishes a counted attempt from an initial refusal, and its invocation flag
means entry into the adapter, not CLI creation or verified transmission. None of these counts
proves a whole source was read, and neither duration is total job latency.
The stored capacity section describes initial admission before reservation; it can still say
allowed when a later adapter read refuses changed controls. The outcome records that counted
late refusal. Initial capacity metadata is neither a final execution allowance nor a provider receipt.

Capture resets for every invocation. A failure before assembly has unknown input, not zero;
one after assembly retains the available measurements even if no model was called. The closed
validator admits no session words, raw errors or arbitrary labels. On load, legacy or invalid
metadata is unknown without discarding an otherwise valid assessment. Existing outcome-store, late-result,
cancellation and Clear barriers govern persistence and publication. Measurements establish no
accuracy result and change no verdict. Module ownership remains in the
[runtime architecture](design-runtime-architecture.md).

### Owner ruling 2026-12-01: the next press reads less

Asked whether Compass should trim the prompt and retry on its own after Claude Code reports a
context limit, the owner chose "No; next press reads less". Every press is still one call:
nothing is retried, shortened or sent elsewhere without the reader pressing again. What changes is
the reader's next press.

A failed call keeps a closed copy in `reading_diagnostic.cli_failure`: the closed label, the
stream that named it, the exit code, an HTTP status read only from a leading `API Error: <three
digits>`, and the token count and limit read only from the CLI's own overflow template at the start
of the stream. No word of the CLI's or the provider's output is kept, because a provider or gateway
message can repeat words of the request; the fields are bounded integers and closed labels, and the
validator drops a record with anything else. The board shows them under Show technical details.
Only Claude Code's own nonzero exit is copied: a press a Cancel, a stop or a kill ended keeps no
`cli_failure`, because what a killed CLI printed is not its failure, and a signal's negative exit
code is never kept.

When that copy names a context limit with a reported limit, the next press's prompt budget is the
bytes the refused press sent, scaled by the reported limit over the reported count, times three
quarters (`analyze_diagnostics.sized_prompt_bytes`). The ratio is the session's own measured bytes
per token; it understates the prompt's density because the count includes the system prompt, which
errs toward reading less. The quarter held back covers the CLI's rounded estimate, the session
growing before the next press, and the parts of the prompt a smaller budget does not shrink. The
budget is never above the Prompt size limit and never below its 16 KiB floor. A press sized this way
records a `sizing` section (the setting, the smaller budget and the reported limit), and its
technical details say it read less and why.

As first built, the sizing was read from the latest stored diagnostic, which every later outcome
replaces, so it applied to one press. The [2026-12-02 ruling](#owner-ruling-2026-12-02-the-smaller-size-lasts)
replaced that: the smaller size now lasts until the reader changes the Prompt size limit.

The context-limit sentence promises the smaller size ("Until you change the Prompt size limit,
checks will read less of the session.") only when the stored record supports it: the CLI reported
both figures and the sized budget is below what the refused press sent. Otherwise, including a
refused prompt already at the floor, the sentence keeps telling the reader to lower the Prompt size
limit. The job checks the record it stores before keeping the promise.

### Owner ruling 2026-12-02: the smaller size lasts

Under the one-press rule a large session alternated: the sized press succeeded, the press after it
went back to the full Prompt size limit and overflowed again, and each of those failed checks was
counted. Asked how long the smaller size should last, the owner chose "Until you change the
setting". Raising the Prompt size limit tries the full size again, and technical details say a
check is reading less and why.

The size is a separate stored record, `prompt_sizing` on the session's annotation entry, because
`reading_diagnostic` is replaced by every outcome: a Cancel, a refusal before any call, an early
stop or a success would otherwise have put the full size back. It holds four closed fields: the
Prompt size limit it was set at, the smaller budget, the limit Claude Code reported, and the route
(`claude`, the only one whose CLI reports those figures). The validator checks it on write, load
and every rebuild of the entry, and drops anything else. The board publishes the three integers
as `annotation_prompt_sizing` while the saved setting matches, independently of the last check's
diagnostic.

- **Set or shrunk** only by an outcome whose closed failure copy names a context limit with both
  reported figures, from the bytes that press actually sent (`analyze_diagnostics.prompt_sizing_after`).
  A second overflow at the smaller size shrinks it again. An overflow already at the 16 KiB floor,
  which cannot read less, keeps the size in force. If a Cancel wins the final job seal after the
  CLI reported the overflow, the annotation write uses the figures for sizing and drops the
  failure copy from the cancelled outcome.
- **Used** by a press on the Claude Code route while the saved Prompt size limit equals the one it
  was set at (`analyze_diagnostics.next_prompt_bytes`). A Codex press neither uses nor clears it,
  because Codex reported nothing and its window is its own.
- **Kept** across every other outcome: a success, any other failure, a Cancel, a stop, a refusal
  before any call, a recovered marker and a long analysis. It also survives a restart, since it is
  in the annotation store.
- **Dropped** when the setting changes, raised or lowered: the next press reads at the new setting,
  and the next Claude Code outcome at that setting removes the old record. Setting the limit back
  before pressing finds the size where it was.

Evidence shows the last check's budget when it reached the model. Even after a refusal without a
diagnostic, Evidence shows the active prompt limit for Check progress on the Claude Code route.
Long analysis uses its own pass budgets. Saving a new Prompt size limit invalidates the server's
board snapshot, and Settings refreshes the board after confirming the save. Evidence then drops
the earlier limit for future prompts and keeps the last check's evidence available.

Saved long-analysis observations retain validated failure details when a reader edits the goal.
Recovery markers keep the diagnostic sections that v3.4.0 accepts so a downgrade can still
recover a settled pass.

### Owner ruling 2026-12-02: learn from the first overflow

The owner chose to learn from the first overflow. A known direct Claude Code model starts with
its documented context window. When a finished progress check's closed CLI failure copy reports
a smaller limit, Compass saves the limit, date and smaller prompt budget in the Compass home for
the same model and named destination. For an older record without a saved setting, Compass
uses the default as the last tried setting and estimates the budget from the reserve allowance.
Compass derives the shared budget from the refused check
using the same byte-to-token ratio and three-quarter margin as the session's smaller-size rule.
Later checks use the smaller of the saved Prompt size limit, the session's smaller budget and
the learned route budget. Generation, CLI and system reserves can reduce the learned budget to
the 16 KiB floor. The final admission check still applies to the assembled prompt and respects
independent Claude Code settings. Long analysis also uses the learned route allowance when it
plans its passes and checks the current allowance before sending each one.

Changing the Prompt size limit lets the next progress check try the new budget under the
route's regular controls. A completed check that reaches Claude Code reapplies the shared
limit at the new setting unless the result replaces or clears it. Compass clears the limit
when the estimated input and system prompt alone exceed it and the check succeeds. The estimate
remains approximate. Forget everything also clears the observation. Show technical details
gives the limit and UTC date in Check settings and identifies when shared learning sized the
last check in Evidence. The terminal allowance gives the reported limit and UTC date.
The [security contract](security/model-calls.md#observer-model-calls) owns what is stored.

### Owner ruling 2026-11-06: a remote settings cache is dynamic only when it can change the model

Claude Code's server-managed cache (`~/.claude/remote-settings.json`, or under `CLAUDE_CONFIG_DIR`)
used to count as dynamic policy whenever it existed. On a machine whose organization manages
only something unrelated, such as `channelsEnabled`, every Analyze drift refused with "this route
uses managed policy that can change at launch", though nothing in the cache could change the model
or its window.

The owner ruled that a cache holding no key able to change the model, model switching, the context
window, compaction or fallback is not dynamic, and that Analyze may use the route. The rule is an
allowlist: the cache is dynamic unless every top-level key is in `_REMOTE_HARMLESS`
(`$schema`, `channelsEnabled`, `companyAnnouncements`, `cleanupPeriodDays`, `includeCoAuthoredBy`,
`attribution`), so a key Claude Code adds later refuses until someone reads it and adds it. Keys
Compass cannot prove harmless, `env`, `permissions` and `hooks` among them, refuse; so does any
key already inspected (`modelOverrides`, `forceRemoteSettingsRefresh`, `policyHelper`, a gateway
login, window and compaction limits). An empty cache is not dynamic. A cache that cannot be read
or parsed still refuses as `context-config`. The refusal and the Next Analyze prompt allowance
share one source, `claude_settings.resolve`, so the sentence and the refusal agree. As before, a
read is not a policy receipt: `policy_verified` stays false.

#### Amended 2026-11-13: every Claude Code lane applies the same rule

Analyze was the only lane that read these settings. Find goal, unasked checks, session summaries
and the Live monitor started the CLI without them, and the published destination read only each
source's `env`, so a login gateway or a shell helper in managed or cached remote settings left
the board saying "Anthropic". Now the four other lanes refuse before their charge where a source
cannot be read or is dynamic under this ruling: the same harmless-key allowlist for the remote
cache, plus the shell helpers (`apiKeyHelper`, `awsAuthRefresh`, `awsCredentialExport`,
`gcpAuthRefresh`, `otelHeadersHelper`) and telemetry that exports words (below), which now count
as dynamic for Analyze too. They read the sources themselves (`claude_settings.lane_refusal`) rather than `resolve`'s
answer, because `resolve` reports the first fallback or compaction conflict and drops `dynamic`
beside it. Those two conflicts stay Analyze's own: they concern its envelope, not where the words
go. The destination names nothing wherever a source is dynamic or remaps the model. A remap alone
does not stop the other lanes; the board already says the destination cannot be named, and a
remap changes the model a call asks for, not its sign-in. On Windows and under WSL, where nothing
applicable can be read, those lanes run as before, except that an unverified `CLAUDE_CONFIG_DIR`
refuses everywhere. SECURITY.md lists what each lane checks and what the child is handed.

The owner ruled on three questions the same day, 2026-11-13, each narrower than the first plan:

- Managed hooks: "Unname, don't refuse". A non-empty `hooks` key in a managed source, or in the
  cached remote settings, leaves the destination unnamed and refuses no lane, unless the same
  source sets `disableAllHooks: true`. A reading then runs as it does for any unnamed destination.
  The four lanes therefore read `hooks` and `disableAllHooks` as harmless in the remote cache;
  Analyze keeps the allowlist above, where `hooks` still counts as dynamic.
- Telemetry in managed or remote settings: "Only when words are exported". It refuses and unnames
  only when it can carry the reading's words, a content switch on (`OTEL_LOG_USER_PROMPTS`,
  `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT`, `OTEL_LOG_ASSISTANT_RESPONSES`,
  `OTEL_LOG_RAW_API_BODIES`, read from the 2.1.323 binary) or detailed beta tracing with an
  endpoint. Metrics and usage export alone does neither. This is narrower than the first plan,
  which refused on any telemetry switch or OTLP endpoint.
- Telemetry in the dashboard's own environment: "Drop it". It no longer unnames the Claude Code
  or the Codex destination, because neither child's environment allowlist hands it on.

The managed-hooks ruling continues to unname the destination without refusing a lane for hooks.
For managed MCP, the 2026-11-17 Linux measurement supersedes that ruling: Claude Code refuses
`--strict-mcp-config` whenever `managed-mcp.json` is present, including an empty server map,
before reaching the API. All Claude reading lanes therefore refuse with the settings reason
before reserving a call. The guard covers both known Linux and macOS managed folders; only Linux
was measured. The [capture](captures/claude/managed-mcp-strict-config-2.1.325-linux.jsonl) records
the control and both managed-file cases.
Codex's system files (`/etc/codex/config.toml`, `managed_config.toml` and `requirements.toml`),
which `--ignore-user-config` leaves in force and which can define MCP servers, hooks or a model
provider, already unnamed the destination by being present; they refuse no lane either.
`requirements.toml` joined that list from the 0.167.2 binary's strings. Refusing would have been
the stricter choice, but it would stop readings on any managed machine, for a receiver the board
already says it cannot name.


### Amended 2026-11-08: terminal goal reads and saves

`--goal` reads the fresh Intent card's goal and source sentence with no held browser edits.
It prints the saved revision, outcome lines, binding caveat and page URL without requesting a
reading or starting a monitor. The skill offers only this read. Its exact command approval
does not cover text or flags.

Terminal writes require an explicit `--session` and terminal stdout before any POST. Text
saves only the goal, keeping outcomes. `--clear` saves an empty goal with the existing bounded
revision history intact; it may expose a draft again. The API's destructive `clear: true`
was rejected for this command. `--adopt` uses the page's adoption route, rechecking source,
words, source time and expected revision, including outside the default session window.
An unsaved goal and a discard both publish revision zero. Terminal adoption of an unsaved
goal opts into the store's empty-intent guard, so a board discard that follows the read wins.
The terminal names that refusal. Analyze, including a Keep that starts an analysis over an
unsaved draft, uses a discard-specific guard under the same writer lock: a discard saved before prompt recollection
or before the locked write survives, and the press returns adoption refused without starting
a model reading. Unlike the terminal empty-intent guard, this allows a draft to become the
goal while preserving saved outcome lines. The page can still deliberately adopt after a
discard through its explicit adoption action. A Keep that starts no analysis (no reader, or
model calls paused) uses the same locked discard guard: its settlement mark distinguishes
it from deliberate standalone adoption, so it cannot undo another dashboard's discard.
Typed saves and adoptions return their own locked revision receipt. A later read may already
show another writer's revision. Saving supplies intent; a monitor check still has to produce
a level. No save starts that monitor.

## Amended 2026-11-12 (owner): outcome lines hold 800 characters

Each of the six outcome lines holds up to 800 characters, separately from the model-written
reading detail's 240. The goal stays at 1,000. A paste past either limit stays visible in its
box; its counter marks it as over and a sentence gives its length and limit. Save intent waits
until every box fits. Escape restores the saved words. A refused save keeps the draft and
shows the line length, line count or session-identity reason the server returned.

The correction's lines budget is re-measured rather than grown by 6 × (800 - 240): the widest
correction saved words can be owed is a departed 1,000-character goal adopted from a prompt, six
800-character lines the session says are done, a contradicted claim at its widest title and a
failed check, every time drawn with its date. It needs 6,485 characters before explanations and
quotes, so the budget rises from 2,760 to 6,560, which holds it with 75 to spare and refuses no
correction that saved words can be owed. Explanations and quotes keep their own room:
6,560 + 8 × 277 + 7 × 132 = 9,700 characters.
The 16 MiB annotation store still trims the oldest other sessions first; the larger lines
reach that bound sooner. History keeps each goal and line's opening at its unchanged
256-character field cap. A reading's quoted outcome clause keeps the full 800 characters.

A long reading holds the single prompt's share per packet: when the goal and lines would pass
the larger of 12,800 bytes and a quarter of one packet, the lines are set aside before the
reading's intent is frozen, every packet and the final call read the goal alone, and each line
is published with `lines-no-room`. At Analyze's smallest prompt, 16,384 bytes, a
1,000-character goal and six 800-character CJK or emoji lines read this way rather than
leaving no packet at all. A goal the model refuses as unclear keeps `lines-no-room` on the
lines its prompt had no room for.


## Owner ruling 2026-11-17: one nonce around the reading intent

Jared Scott approved one nonce fence around the whole goal and outcome-line block, and the
re-recording of both SHA-256 header pins in `test_reading.py`. Each untrusted goal and outcome
value is redacted before its literal inner closing tags are escaped and before any trusted tags
are written. Redacting an assembled header let a trailing `password:` or `api_key=` consume a
closing tag as its value. The outer fence keeps lookalike closers, including fullwidth forms,
inside the untrusted block even when they do not match that literal escaping rule.

A nonce on every inner tag remains rejected: the measured worst intent was 12,893 bytes against
`INTENT_SHARE_BYTES` 12,800, and the larger measured header was 9,853 against the 9,728-byte cap.
The single outer fence measures 12,696 bytes for a 1,000-character emoji goal and six
240-character emoji outcomes, and 9,656 for the same outcomes with a 240-character emoji goal.
Both caps hold without removing a field or changing the reading rules. The pins use a fixed
12-hex-digit nonce; live headers draw a fresh nonce for each call. The enclosing fence adds
55 bytes to a nonempty header; the tight selection-priority test receives those 55 bytes so
it retains the same room for entries.

The same value-before-boundary rule applies to goal-finding prompts, monitor turns, observer
excerpts, Summary record lines and earlier phase titles. Each source value is redacted on its
own before values are joined or fenced. The observer reserves the complete nonce fence before
cutting a redacted excerpt to its UTF-8 byte allowance, so an oversized excerpt retains its
closing boundary too. These are prompt-construction guarantees; they do not qualify a model's
accuracy or its resistance to every instruction inside untrusted data.


### Frozen prompt comparisons keep live nonce freshness

The 2026-11-17 fix round retains a fresh nonce in every live reading, including a scored
reading. Offline capture and the scorer normalize only the two matching outer intent IDs to
twelve zeroes before hashing the prompt. They send the original prompt to the model. The hash
still binds the fence structure, goal, outcome lines, transcript and any nested nonce-like text;
a missing or mismatched outer closing boundary refuses scoring. This avoids adding a deterministic
nonce default to production. Existing packets are not upgraded in place: their parser and prompt
pins require a new freeze and review. Campaign request digests, the levels replay gate, and
Codex request preparation use the same comparison text so registering and approving a request
does not depend on the next random nonce. Prompts without an intent fence retain their historical
digest. The request inventory is never used as the model input. The qualification test checks all ten
submitted prompts against that inventory and requires ten distinct, nonzero live nonces.

Exact prompt parity tests hold nonce entropy fixed in their fixtures so their assertions still
compare every source byte. A separate unmocked prompt test checks that repeated live readings
have different nonces and matching closing boundaries.

## Amended 2026-12-01 (owner): every Can't tell says one plain next step

Looking at a large Claude Code session, the owner saw two bare answers, "Can't tell · A later
direction of yours is unsettled." and "Can't tell · The record did not give Compass enough
evidence to place the work on the scale.", and called a check that stops there "basically
useless". The ruling, in the owner's words: "it should try to give me some affordance", and
"If it really can't tell, it should tell me how I might be able to HELP it tell". Two pull requests
were ruled: this layer, which gives every abstention a next step, and a later one for a
tentative lean. Only this layer is in force.

1. **Every abstention says its reason and one next step.** Can't tell, Too early to tell and Goal
   too vague to check each keep the reason under them and add a line, `Next step · <one
   sentence>`, with the control that does it. This amends item 5 of
   [the record settles a line](#amended-2026-10-21-the-record-settles-a-line), which required the
   reason alone, for this layer only. The steps cover the card's absences, each level reason,
   each line's reason, and why a check was withheld.
2. **Compass chooses the step from closed tokens it already holds, and no model writes it.** The
   inputs are the level's published reason, a line's `why`, the stored reason a check was
   withheld, the reading's coverage (the goal's source, and whether the record read was cut
   short), and whether a done line was saved. What a reading is asked, its reply shape and every
   token the producer publishes about a reading are unchanged. The one addition is that the
   stored withheld token now rides beside its sentence in `reading_withheld_reason`, which until
   now held only the two long outcomes: the page reads the cause from the token and never from the
   sentence. The evidence floor of 2026-10-23 stands: a step never moves a level, a pill, the footer
   or a notification, and never turns an abstention into a verdict.
3. **The step names the control that does it, and says so where none does.** A later direction
   points at the question "Is this part of your goal?" and focuses it. A missing question can
   have aged out without an answer. The step then says "Check progress again to see whether the
   later direction still matters." A goal
   that is only an excerpt of the first prompt, an unclear goal, and a withdrawn check for no goal
   open Edit goal; no done line opens Add a line; a record read that was cut short, a prompt
   that did not fit, and a line whose checks were not read link Settings, and the sentence says
   to raise the Prompt size limit and that a larger check uses more of the reader's AI allowance.
   A message tail cut short or passes left unlisted do not offer it, because the limit does not
   bound them; only checks that had no room do. A session too large for one check (the
   context-limit and context-admission causes) links Settings too, and says to lower the limit,
   with no allowance clause, because a smaller check costs less. A check that failed for a cause
   the reader fixes elsewhere (signing in, a usage limit, the network, an update) names that fix
   and points at Check progress again. While AI use is paused no press can run, so every other
   plain "try again" offers Resume AI use instead. A harness read only while a turn runs, or
   after its session ends, says to check progress in one of those two states. Words saved after
   the session ended say that nothing on the page changes it until the session works again. A
   long check stopped by a permission change, with AI use on, says to make sure AI use is on.
   When a reading lists several reasons, a reason that only limits what Compass can weigh (an
   entry the list did not name, no folder named) never stands in for one the reader can act on.
   Check progress is focused and never pressed from the link, because it spends one of the
   reader's checks, so its button reads "Go to Check progress". Where
   nothing the reader can do would help (a harness that records no checks or sends no events, a
   setting only an administrator changes), the step says "Nothing on this page changes it" and
   names no control. Under a line, the press is the card's own and is not repeated on each line.
4. **The terminal says the same, with no control.** `--drift` prints the same step, worded for a
   place instead of a control, under each reason it shows: a level held back by a later
   direction, a line's reason, and a withheld press. The goal has a terminal command, so its steps
   say to use the goal command; an outcome line and the Prompt size limit are on the board, so
   those steps say so. While AI use is paused a withheld press says to resume it, as the page does. `terminal-wording.json` holds the page's table, so a
   reason one surface can say has a step on the other. The footer and `--sessions` carry none.
5. **The tentative lean is a separate, later ruling.** The owner's earlier lean for a low-confidence
   guess in place of an abstention was not built in this layer. It changes the rules of
   [DEC-17](#dec-17-the-shape-contract) and has its own paragraph, now in force:
   [a tentative lean beside Can't tell](#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell).

The board keeps its steps in `frontend/src/drift/nextStep.ts`. The [Paseo panel](design-paseo-plugin.md#one-session-for-the-open-panel) and terminal share `drift_steps.py`. `nextStep.test.ts` enumerates the
producer's own vocabulary (every withheld token, line reason and level reason) and fails until a
reason added there has a step.

Owner ruling 2026-12-14 (#1482). When the goal needs a clearer outcome, `--drift` shows
`spacedock-compass --goal "..." --session HARNESS:ID`. The reader can say what done looks like
in the goal itself. The skill's `goal` action only reads, so the command belongs in the reader's
own terminal. When a later message could change the reading, the reader reviews it on the
session page. Running `--drift again` cannot answer that question. These steps use the
[current glossary](design-calm-compass.md#glossary) and have their own terminal wording tests.

Added 2026-12-13: the reading's answer is one more input. Where it is "A check failed" (a check
failed after the reader's last message and has not passed since), the generic "Run a check that
shows …" step on the card and under each Can't tell line becomes "Fix the failing check and run it
again, then check progress again." The board, the Paseo panel and `--drift` all say it. The server
publishes that answer as `failed_check` in the drift view, so the terminal can say it without the
page's entries. Before this, the card answered "A check failed" and the step under it asked for a
check, and on Codex, which has no level reason, the card's step asked for one too.

Added 2026-12-14 (issue #1411): a reader saw "The record did not give Compass enough evidence to
place the work on the scale." after a turn in which six subagents changed eight files and nothing
was run after them, and could not tell why. The Goal had read not verifiable under C2 of
[the 2026-10-30 amendment](#amended-2026-10-30-owner-a-verdict-on-words-alone-gives-way-to-the-record).
Three changes followed, none of them a new token and none moving a level:

- Where the Goal's reason is `no-work-shown`, the window holds a write, and the scan's counts show
  no test, lint or build after the last change, the card says "The agent changed N files and Compass
  saw no test, lint or build run after the last change, so it can't place the work from the
  agent's account alone." It says what Compass saw, because a command it did not classify as a
  check, or the record of a helper it did not read, may hold one. The page derives it from the published scan (`result.ts` `writesNoCheck`): no
  check of any kind ran, or every check's latest run passed before the last change and is listed.
  A scan that left subagents, calls or the start of the session unread keeps the generic sentence.
  The next step is unchanged. The terminal and the Paseo panel print the step and not the card's
  sentence, so they print nothing new.
- The cutoff says how many of the subagent records this session started were read and how many
  were not, from the scan's `subagent_transcripts` and `subagent_transcripts_unread`. Those counts
  are the session's and the cutoff's entry counts are the window's, so it never says the window's
  counts include them: a subagent that ran under an earlier goal added nothing to the window. It is composed after the model call, so
  no prompt changes, and the stored coverage keys are unchanged.
- A check or command recorded as `not-recorded` is called one "whose own result the record does not
  show" instead of one "with no recorded result". Nearly all of them ran as a stage of a longer
  command line, and the attribution rule of [DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)
  gives the call's one status to the last stage only. The rule is unchanged.

## Owner ruling 2026-12-01: a tentative lean beside Can't tell

When the evidence is thin, the owner ruled that a reading gives "next steps and a tentative lean":
it keeps saying what was missing and the one action that would let it judge, and "shows a clearly
marked low-confidence lean when the model has one". The next steps are
[the layer before this one](#amended-2026-12-01-owner-every-cant-tell-says-one-plain-next-step).
This ruling adds the lean. It amends rules 1, 2 and 4 of [DEC-17](#dec-17-the-shape-contract) and
item 5 of [the record settles a line](#amended-2026-10-21-the-record-settles-a-line) for the lean
alone. The evidence floor of 2026-10-23 under
[DEC-26](#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn) stands: a lean never
draws a level.

1. **One optional token, not a fourth result.** Rule 1's closed set of results is unchanged. Beside
   its own `unverifiable` on the goal or an outcome line, the model may add `lean`, either
   `departure` or `consistent`, as one optional key of the shared answer. The trusted header and the
   long path's reconciliation ask for it in one sentence (`reading_prompt.LEAN_RULE`): `With
   "unverifiable" only, give "lean" on goal or lines as "departure" or "consistent" if cited entries
   tilt that way.` The unasked lane never sends it and keeps no lean a reply volunteers. The Live monitor's reply has no
   such key and refuses one.
2. **Kept only where the model itself was unsettled.** The resolver keeps a lean only where the
   model's own token was `unverifiable`, the published result is still `not verifiable` with no
   stored reason, the row cites at least one entry, and the row is the goal or an outcome line
   (`reading_verdict._lean_kept`). A row a guard demoted (the long path's partial narrowing among them), a
   row citing nothing, the claims row, the legacy `output` row, a line not reached and a refused
   goal keep none, and a later guard that moves a row off `not verifiable` takes its lean with it.
   The store refuses a reading with a lean anywhere else, and the page and the terminal read such a
   row as one they cannot read. Rule 2 still holds: an absent or unparseable answer falls back to
   `not verifiable`, and it never carries a lean, because it has no token of the model's own. The
   page and the terminal also draw no lean under a later direction still unsettled, because the
   reading may be about an outdated goal. A limit of the harness does not hide it: the limit says
   what the route could not read, not that the goal moved.
3. **A lean is never a verdict.** It sets no level, pill, footer, Sessions or Plan row, Steer back,
   earlier departure (it neither makes nor clears one), notification or unasked check. The level,
   the card's answer ("Can't tell from what was read."), the record gate, the Live monitor and the
   abstention scorer read the result token alone, and a test holds each to that.
4. **The words are fixed and say low confidence.** "Leaning: in line with your goal · low
   confidence" and "Leaning: away from your goal · low confidence", never the progress words. Rule 4
   is amended for these two sentences only. They render beside a `not verifiable`, under the same
   Can't tell icon and in the same quiet text as its reason, never in green, and Compass chooses
   them from the token, so no model prose reaches them. The card repeats the lean only when every
   goal and outcome line reads Can't tell and leans the same way. Otherwise the card says nothing
   about leans, and each line speaks for itself: a line with no lean, or a line settled either way,
   keeps the card quiet.
5. **The terminal says it per line.** `--drift` prints the lean on its line in the page's words and
   the page's order: the line, its lean, its reason, then its next step. The footer and
   `--sessions` never carry it.
6. **Codex gets it too.** It shares the prompt and the resolver, so a Codex reading stores a lean
   under the same rules.
7. **What it cost the prompt.** Before the [outcome amendment](#citing-the-outcome), the sentence
   was 100 bytes. A 1,000-character emoji goal with six 240-character emoji lines took 12,796 of
   the 12,800-byte intent share. With a 240-character goal the header took 9,756 bytes, so the
   test bound rose from 9,728 to 9,856 and the two header digests were re-recorded, as on
   2026-11-17. Three selection-priority tests gained the same 100 bytes of budget to keep the
   same room for entries. Whether the sentence's
   place after the rule to use `unverifiable` invites a hedge (an `unverifiable` with a lean where a
   departure belonged) is unmeasured: the abstention and replay runs that would show it are paid.

### Owner rulings 2026-12-02: cited rows, an unsettled direction, and a card that agrees

Chosen during the lean's review, each narrowing the paragraph above:

1. **Cited rows only.** A lean needs at least one entry the row cites. A row that cites nothing
   shows no lean, just Can't tell and its next step. The resolver drops one, the store refuses one,
   and the page and the terminal read one as a row they cannot read.
2. **Hide for an unsettled direction only.** The page and the terminal hide a lean when an
   unsettled later direction applies, because the reading may be about an outdated goal. A harness
   limit does not hide it.
3. **Card summary only when all agree.** The card shows a lean only when every line is Can't tell
   and leans the same way. Otherwise the card says nothing about leans, and each line speaks for
   itself. The earlier "Lines lean different ways" sentence is gone.

## Amendment 2026-12-17: how many work commands showed a result

The coordinator chose these defaults for #1611. The owner has not ruled on them.

On 2026-12-16 the coordinator measured 5,917 work command segments in 30 recent Claude Code
sessions. The record left 5,034 (85%) without a result. All 1,007 segments piped to a reader
lacked a result, accounting for 20% of the missing results. Other pipes lacked results for
927 of 1,264 segments, compound calls for 1,978 of 2,382 and loops for 1,122 of 1,164.
All 100 simple single commands showed a result. Hook rewrites overlap those groups.
Of 1,302 segments in rewritten calls, 1,096 lacked a result.

A producer can print the same artifact name and then succeed or fail. A reader can exit
successfully either way. A loop can skip its body or hide an earlier failure. Cleanup can
supply the status of a whole call. A hook rewrite supplies no extra evidence of completion.
[DEC-29](#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)
still governs which statuses count, including direct flags and successful chains. Structured
pull request records and validated check summaries keep their own rules. The rule for attributing
check output (V8) grants no new result to a work command.

The cutoff counts each distinct work command once, using the latest result in the session scan
before Compass limits the listing. It excludes CI polls, including polls unrelated to the session.
Both a pass and a failure count, even when a later pass has lifted an earlier failure as a blocker.
The measurement above counted every occurrence. The cutoff instead says, for example, "Of 147
commands read, 40 showed a result and 107 did not." A partial scan adds "in the portion scanned"
after "read". A scan with no work commands and an older reading without the counts omit the
sentence. The share says how often the record showed a result. It cannot establish the goal.
