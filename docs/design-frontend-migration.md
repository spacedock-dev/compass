# The React frontend

This record owns what the React frontend is, how it was held to the interface it replaced, the
deviations from that interface and why they stand, and the measurement method. The
[runtime architecture](design-runtime-architecture.md) owns the module map; the
[reader-state inventory](design-reader-state.md#the-inventory) owns what a redraw must keep. The
frontend preserves the [existing promises](promise-map.md), including their limits.

The interface it replaced is called the legacy page below. It is gone: it is not served, not
rendered, and its shell, its rollback flag and the tests that pinned its bytes were removed. What
remains of it is kept on purpose and is not part of any page or of the shipped product. The twenty
legacy script parts (`next-*.js` and `project.js`) left `compass_runtime/web/` for 1.0.0 and were kept
outside the plugin only because the paused Intent and drift study evaluated their text. The owner
retired that study on 2026-11-01 and the parts were deleted with it; a test under the dashboard suite
keeps all twenty names out of `web/`. The recorded answers the React page is held to are described in the next section.

## Conditional Plan destination

`#n=plan` opens Work map when the local route reports ready. A settings refusal opens its
explanation, and a missing settings file opens setup. With `--no-plan` or a browser off the
Compass computer, the bookmark opens Sessions and the page links omit Plan.
The [Work map stories](../frontend/stories/WorkMapPage.stories.tsx) cover the reader's controls.
The [route stories](../frontend/stories/PlanRoute.stories.tsx) and
[shell test](../frontend/src/plan/PlanRoute.test.tsx) cover setup, source states and refresh.
[Reader state](design-reader-state.md#plan-page-and-session-links) records who holds the current reply.

## Held to recorded answers

Departure (2026-12-30, first read): the recorded page counted zero before any board, and this page
then said only that nothing had arrived. While the first read runs, and nothing has failed, the
header on every page now says "Reading your sessions". The views that wait for the board also say
"Compass is reading your sessions. The first time after a start can take a minute." Help and Settings
do not need the board, so they show only the header line. No recording holds the earlier words, so
no comparison changed. A first read that failed keeps the words it had.

Departure (2026-12-28, change counts): the recorded page wrote "1 changed entries". The board now
says "1 change" and "3 changes". `frontend/test/entry_departure.ts` reads the recorded words that
way, and every other word is still held to the recording. The session page's "Worth a look" card is
new, so the session-page comparison sets it aside.

Departure (2026-12-28, failure counts): the recorded page wrote "Bash failed 7 times", but the record
names only the last failing tool. The board says "7 tool calls failed, most recently Bash", with the
longest run where it is shorter. `frontend/test/failure_departure.ts` reads that back into the
recorded shape.

On 2026-12-18 the direction comparison began keeping a message open at an old
receipt's exact cutoff (seed 56). The differential test takes that tie from the
recorded later directions. Only a reviewed identity can now close it.

The recorded page offered Steer back for Claude Code. The differential test compares the
recordings at that historical reach. The Codex correction stories verify the new offer, the
delivery hints and the held-message display.

Departure (2026-12-14, own result): the check scan's count of latest runs "with no recorded result"
now reads "whose own result the record does not show". A call records one exit status, which speaks
for the last stage of a command line, so the old words read as though the record held nothing.
`frontend/src/drift/workList.differential.test.ts` reads the recorded label as the new one and holds
every count to the recording. The recorded answers stay fixed.

Departure (2026-12-02, unloaded cites): a Can't tell line whose cited entries all sit in pages the
session page has not loaded read as citing nothing on the recorded page ("Can't tell: nothing recorded
shows this yet", with "Nothing recorded shows this yet" as its reason). The page now says "Can't tell:
what was read does not settle this" and "What it read neither shows nor contradicts this.", beside the
existing note about unloaded entries. `frontend/src/drift/result.differential.test.ts` maps the recorded
sentence to the new one for that case only. The recorded answers stay fixed.

Departure (2026-11-24, saved progress): the far-right Sessions cell shows the current saved departure pill,
Out of date or Goal too vague to check. `frontend/test/sessionCanvasRowDeviation.ts` sets aside that cell's
`data-next-drift-pill` or `data-next-row-absence` in the comparison. The Sessions canvas story checks the
new answers, styles and available space at 1280, 700 and 400 pixels.

Departure (2026-11-24, absence words): a Sessions row may draw one grey word in a far-right cell (Not
checked yet), which no recorded row had. `frontend/test/sessionCanvasRowDeviation.ts`
sets the page's line aside (`data-next-row-absence`), and the mounted tests, `rowAbsence.test.ts` and the
canvas row story hold it instead. Over an annotation store that cannot be read, the recorded row said No
goal yet or offered a prompt as the goal, which was wrong, and the page says Saved goal unavailable; the
mask sets the goal fact aside on both sides for that board. A session with saved outcome lines and no goal reads What "done" looks like in its Goal cell, where the recorded row said "No goal yet". Both "No goal yet" filter chips now keep the
rows whose Goal cell reads it, through one predicate, so the Progress check chip no longer keeps a
drafted row. The session page's progress card says Not checked yet for a draft a check would adopt. The
recorded answers stay fixed.

Departure (2026-11-24, later): a Sessions row says its end and git facts once. The page joins the
outcome and the git line into one line, drops "; git state not measured" and "Git state was not
measured", drops a git line the outcome already states, and leaves a bare "Session ended" to the
tile, the end age and the Now line. A dirty end, a known git state and a changed-entry count stay.
`frontend/test/sessionCanvasRowDeviation.ts` joins the recorded outcome and git line through the
same `outcomeLine` the page uses, so both recorded sentences still decide the compared text. The
ended outcome's check mark repeated the Ended tile and is gone. A row with no goal says "No goal
yet" with no link where the recorded row offered "Add a goal"; the same mask makes that one
substitution in the recorded goal cell. The recorded answers stay fixed.

Departure (2026-11-24): Sessions rows follow the redesign canvas. A row is its status tile,
title, a descriptor line (harness, project, start, and end once there is one), the Now line, any
held question or wait note, the outcome, the existing secondary lines, and then the goal. The
Project, Next and Blocked columns and the column strip are gone; the Waiting on you tile carries a
block. With nothing published about now, the current task stands in for the Now line. The
Sessions differential applies `frontend/test/sessionCanvasRowDeviation.ts`, which rearranges the
recorded row in that order and drops its Next value, Blocked label and block word. It still
compares every title, harness, project, end age, Now value, held question, outcome, goal, group
and link. The start age has no recorded answer, so the comparison sets the page's copy aside;
the mounted Sessions tests and the Sessions canvas row story check it. The recorded answers stay
fixed.

Departure (2026-11-23): Goal history uses searchable On the board now and Older sessions
groups. Rows show each published goal's source and time, and the binding and standing-quotation
caveats stay next to the saved or discarded record. Older records can lack a title because the
annotations endpoint publishes goal records independently of session history. The view
differential compares goal text, exact routes, titles, group membership and load states after
masking the old labels and account of the store. The retention disclosure explains both bounds
and identifies the session history copy's default duration.

Departure (2026-11-23): Needs you starts with Waiting on you, Worth a look and Ready to
wrap up. The view differential checks their membership against the board selector and
masks the replaced layouts, headings and action wording. The unchanged coverage, reports
and independent risk evidence retain their recorded answers. Quota warnings are drawn under
What Compass can't see even when the board cannot count sessions. Raw request and session
identifiers in other warnings open with Show technical details. Coming next belongs on the
session page. Dismiss and Mark as read both use the server dismissals store.

Settings adds an inline Your data explanation. Its Copy button copies the terminal commands for
the dashboard's listening port. The operation still runs in the terminal.

Settings reading limits now open inline under Customize. The four numeric fields become stepped
sliders with a marked recommendation. A release saves that slider, and a refused write restores
the last confirmed value. Route capacity still describes an estimate independently of the saved
limit. The Codex warning compares the two.

Settings saves confirmed switch preferences as they change. The global pull request preference
moved from session disclosures to Connections. Desktop notification permission moved from the
header to Connections, while the browser still watches the whole board for notifications.

The Settings follow-up names agent tests and builds and describes Live monitor on eligible
Claude Code sessions. Pending writes are visible beside the affected preference. A write that
returns a different value or omits a limit keeps the last confirmed controls. A damaged settings
file shows the recommended limits in use. Pull request read is published even on an empty board,
including when annotations are off. The browser rows wait for a board before offering a choice.

On 2026-11-23 legacy project focus fragments began opening the exact Session page, including
the older `held-to` alias. A focus with no harness uses the ID-only session form. The return
origin is the project. The grammar differential applies this departure to recorded project
focus answers. Unfocused project slugs and unrelated session links still compare directly.

On 2026-11-23 the project page moved the recovery strip and its workflow evidence, stage
conditions, steering and the terminal into Show technical details. The differential still
compares the recovery evidence and the Timeline facts and links. The project scope rail, Overview
layout and the labels Overview, Timeline, Decisions and Usage and alerts are checked in their new
surfaces. Copy a status update uses the existing briefing. Your notes writes to the project's
browser memo. The terminal brief, Timeline model and recordings keep their contracts.
The fix round keeps the raw source, confidence, fact and contributor values in the Timeline
comparison. It opens the shared technical control for that comparison and drops the retired
per-entry evidence trigger from the recorded markup. The recovery-strip comparison omits the
memo editor markup. The Overview notes story checks that the outcome memo has one editor and
survives a reload. The separate focus memo stays in technical details.

On 2026-11-23 Projects adopted uniform links, measured state chips and a shared legend. Its
differential keeps the recorded named projects and destinations across both groups. The new
grouping, order, expansion, headings and row copy are asserted in the Projects stories and
list model tests. Session rows with an exact identity open from the project page. Duplicate reports of one
identity count once, and an unlinked row still counts. A pending request takes precedence in
the project counts, while published clean or dirty end evidence remains in the Overview.
Projects and Overview use the instruction from working sessions when one was published and
label earlier instructions when shown. The recordings are unchanged.

On 2026-11-23 the Decisions filter label became Current work. Its stored choice and event
selection kept their existing contract. Usage and alerts uses sentence-case headings and
keeps one absence sentence for plan usage. The rail differential compares its recorded
measurements and actions after applying these wording changes and unwrapping the markup
that identifies recorded titles and questions. Usage and alerts copies the same command
or ID, with the raw value omitted from the control's accessible name and tooltip.

2026-11-23. The page offers Check progress and Check progress again with Uses AI at the
13 px supporting-text size. The route comparison projects those control names and the goal
wording onto recorded refusals. The browser comparison renames the recorded progress action and
its matching control in the card text, adds the cost note, and preserves reader-authored words.
The stored-result proof checks the visible repeat control and its adjacent note directly, and
compares the recorded verdict states and entry identities. The Activity log and session header
have their own stories. The level comparison keeps the recorded time with the current source
sentence. A Codex reading keeps its evidence without displaying a level. What is sent uses whole
KB for the goal and session summary limits. The Live monitor names test and build results in both
destination cases.

**2026-11-23, Session page and summary.** The session header holds Check progress. Right now
lists helpers and the next step. At a glance shows published figures, and Project links to the
project. The Session Storybook checks the new layout and placement. The `sessions__detail`
comparison masks the redesigned header chrome, helper wording and side cards while retaining
the exact request, technical activity and report comparisons. The summary uses one AI provenance
line, one open phase, plain Source links, and Off course here for evidence. Tool-reported failures
stay in the expanded story. The separate test-failure badge was removed because the summary
does not publish a test-specific outcome field. The Goal editor's save button says Save goal.
The recorded answers remain the baseline for the comparisons that still apply.

**2026-11-23, Session review fixes.** The story suppresses phase flags for a withdrawn, failed
or unreadable progress check. A flag from before newer work says so on the button. The first
phase timestamp waits for the citation times that establish it. Failed results use neutral
text with a visible legend. At a glance owns token figures and distinguishes a lower bound
from a complete entry count. The detail comparison omits the old token footer on both sides.
The Project card shows the sample project name as text. The recorded Needs you comparison
omits Coming next, which now appears in the session's Right now card. The word comparison
asks for Goal in the check hint, direction feedback and save feedback, and Agent in the first-layer block report.
The Storybook word audit checks every mounted Sessions and Session view and keeps exact
test-only allowances for inherited strings. The Sample story marks quoted labels and repo
paths as authored. The recorded fixtures stay unchanged.


**2026-11-23, session technical tabs.** The retired `sessions__detail` recording puts
command-shape reports, notifications and How it landed in the activity column. The reader finds
them under Reports now. The session layout stories assert the tab placement and the existing
report tests still assert the words and limits. The `drift__workList` builder still owns the
activity rows and their words. The added Evidence tab opens that same Activity log through the
numbered citations and does not change the recorded rows. The monitor and master pause left the
Drift settings header disclosure. The reading's inline What is sent keeps the same producer
sentences, with byte sizes shown in KB, while the copy in AI use and privacy shows exact bytes.
The route estimate has its own label and the saved prompt ceiling stays in Check settings.
Evidence uses the ruled progress level names and puts the annotation store notice, goal
revision caveat and inaccurate mark next to the stored evidence. The transition copy of the
departure labels uses sentence case. The recorded answers stay fixed.


2026-11-23, Sessions uses sentence case for column, row and goal-source labels. The Sessions
differential restates the recorded labels in sentence case and still compares the row content,
order and links. The search story checks that an ID match names the source without repeating
the ID. The recorded answers stay fixed.

2026-11-23, Sessions uses status tabs, search and an inline Filters panel. The Sessions
differential masks the active group heading and group counts while keeping the window-derived
history heading, row order and links in the comparison. The Sessions Search and filters stories
check the two headings and their counts directly. This slice introduced count-free level chips
and filtered No goal yet by published goal evidence. The [2026-11-24 Sessions amendment](design-reading-a-session.md#amended-2026-11-24-sessions-progress-follows-the-saved-check)
records when the level chips became active and what the row shows. The recorded answers stay fixed.

2026-11-23, Sessions replaces its operations heading, drift orientation and two fleet counters with
a greeting, one state summary and the At a glance cards. The Sessions differential masks the old
heading and fleet block and still compares the groups, rows and links. The observed-model
differential masks the retired ACTIVE NOW and WORKING counters and still compares exact requests and
reported blocks. The Sessions browser proof compares the recorded list from the first group and
asserts the opening separately. Sessions At A Glance covers greeting changes on refresh and
checks the style of the greeting, summary and actual card labels.

2026-11-23, the Needs you queues use the same session identities as the opening cards and badge.
An exact request stays in Waiting on you after a reported end and takes precedence over Ready to
wrap up. A measured label collision is evidence on each affected session's Worth a look row.
Quota, checkout warnings, unowned requests and location gaps without measured collisions stay
outside the session count. The view differential checks the new membership and compares details
for rows that keep their leading signal. It sets aside the old opening brief, queue counts and
the native wait reason newly shown alongside exact requests. The recordings stay fixed.

The Needs you coverage row says "Waits not reported" when an agent does not publish waits.
The view comparison projects that label onto the recorded row and still checks the rate and
coverage indicators.

2026-11-23, Needs you writes out waiting, end, stop and turn ages using the displayed payload's
clock. Older observations use the reader's clock or a short date. Absolute starts and scheduled
resets include the date and year when the payload has no usable clock. Impossible ages are
omitted while the reported wait or end remains visible. An unowned question shows its
independently published wait.

The comparison in
[`attention/model.differential.test.ts`](../frontend/src/attention/model.differential.test.ts)
projects waiting, end and turn ages, the `5m` wait caution, the numeric `stop observed:` stamp,
delegated-work clock values, and the time in the quota reset row. It compares the reset row
itself. [`attention/view.differential.test.tsx`](../frontend/src/attention/view.differential.test.tsx)
also projects the added wait suffix on unowned questions, the command report stamp, the quota
countdown and the `24h` empty-board spelling. The mounted tests check exact reset, countdown,
delegated-launch and distinct location-member times. The command report inherits Inter.

Sessions writes out the run, quiet, end and departure ages. Its
[`sessions.differential.test.tsx`](../frontend/src/sessions/sessions.differential.test.tsx)
projects the Now duration and the wait caution. It also removes only recorded zero ages
from future ends and quiet observations. The observed model comparison projects the new request
age and delegated-launch source fields that Needs you uses. The board's
[`terminalParity.test.ts`](../frontend/src/sessions/terminalParity.test.ts) and the terminal's
[`test_terminal_sessions.py`](../compass/skills/compass/tests/test_terminal_sessions.py) read
the same parity fixtures, including the unowned question age and unusable observations.
The Sessions parity test records state and progress pills from mounted rows and reads wait coverage
from the open Needs you disclosure. Its candidate generator records those answers from the board.
The [`recordedSessionStatus`](../frontend/test/recordedSessionStatus.ts) projection
sets aside the Sessions-only Now field and compares the wait caution in its written-out
spelling. The recorded answers remain unchanged.

2026-11-23, the Sessions filter and history explanations open below their triggers and keep
their open state across a refresh. The earlier sessions heading names the published window on a
bounded board. An all-history board uses Session history.
The old Sessions how-to body moved to the Goal card as **How goals work**. The two board-specific
caveats moved to **How session history works**. The Sessions parity readers project the recorded
heading and set aside the relocated text. The mounted and story proofs assert the new copies in
their destinations. How goals work remains in the Goal card when annotations are off, with no
editor. It describes the first press and distinguishes which harnesses contribute work from which
sessions show a level. The Goal explainer, Drift settings, and the two What is sent disclosures open inline. Closing a disclosure uses its own trigger.

The former quota table is now **Your AI allowance** on Sessions. One selected window supplies the
percentage and reset sentence. The native bar keeps the elapsed-time tick. **How the AI allowance
works** holds the pace, exact reset time, window, source, per-model sub-limits and projections.
When credential-backed reads are off, fresh local windows stay available. The card names a cached
credential window when there is no local window and holds back its figures. The mounted comparison
checks recorded percentages for local windows that appear in the recorded choices. The browser
proof selects each recorded window to check its measured facts, clock tick, and sub-limits. The
weekly projection comparison drops the old window heading and the countdown now carried by the
allowance sentence. The model comparison still checks the recorded figures and ranking directly.
QuotaLine stories check the card, focus and consent. The painted bar audit samples both the fill
and the track.

2026-11-23, the header names the `attention` and `intent` destinations Needs you and Goal history.
The active link gets a fill and Compass links to Sessions. The browser proof projects the recorded
nav, breadcrumb and tab-title words onto these names and still checks every fragment and its
history. The Needs you and Goal history view comparisons apply the same heading replacements.

One Working pill uses the displayed session state on every route. It replaces the event-backed
running count, the header's subagent total and the copy of those totals in the project More menu.
Readers can find observed subagents per session in Full activity. The Needs you badge replaces
the reported-block button and counts Waiting on you plus Worth a look, with one row per waiting
session. The keyboard proof uses `n` for Needs you and checks that `a` leaves the route alone.
The update notice keeps the release link and version-specific dismissal in a light banner.
The recorded answers stay fixed.

Filter warnings, the native wait's resume link and the Full activity link use Needs you and
Goal history for their existing destinations. The session comparisons project the new link name
and description only in the recorded Full activity pointer. The Goal history browser comparison
projects just the recorded level-one heading. The notification browser proof checks that focus
returns to the current Needs you link with its badge count after permission is granted.

A session with an exact request retains its native input signal on the same queue row and shows the
reported reason inside Asked you on entry. The generated attention comparisons set aside that
signal and its contribution to the additional-signal count. The browser comparison expects both
on the fixture's five waiting rows. The session comparisons set aside the added note inside
Asked you and compare the surrounding question and controls. The routed shell test checks both
facts in view and one link for the waiting session.

2026-11-23, Sessions shows one inline Worth a look flag beside the evidence-based status tile.
The dirty-end warning and its git evidence move from Now to that line on the copy with the
measurement. A session that counts as a wait keeps its request and one plain dirty-end fact.
The Sessions differential omits the new flag and only the recorded Now outcome that an inline
flag replaces. The shell tests compare the counted filter and each flag to the same selector
and check that repeated copies add no second dirty warning.

2026-11-23, Sessions rows lead with an accessible status tile. The harness follows the
title. The Sessions list drops its progress column. Status Tiles Without Progress checks both desktop row
templates in Chromium. The differential comparison uses
`frontend/test/sessionRowDeviation.ts` to set aside the old Drift mark and state presentation. It aligns
title and harness order and still compares groups, row order, facts and links. The Sessions
stories hold placement, contrast, the visible legend and the keyboard tooltip. Terminal
grouping keeps its shared recorded answers.
The row puts the assignment and location notice on separate lines. The status story
checks the 44 px tooltip target around its 40 px artwork. The browser proof for the Session
header keeps its recorded badge geometry and checks the approved Inter face, weight and
light palette colors.

2026-11-22, status, navigation and activity marks use Phosphor Bold SVGs. The Sessions and
Project comparisons mask the retired text marks at their render sites and compare the surrounding
words and structure. The observed-model and Project member comparisons project the old outcome
marks only for reported ends. The presentation proofs compare the new state and limit lines,
plan status words and helper counts against their own evidence. The recorded-answer comparisons
omit those fields and keep the surrounding text, order, identities and timing. The terminal parity fixture records Quiet for rows with a turn stop and State not published for
rows without one. Its group labels come from the rendered Sessions view, and the recorded
departure has no visible level in the absence of published stored progress. The activity proofs retain the hollow and marked circle distinction.
The browser title's attention cue keeps its text. The recorded answers stay fixed.

2026-11-23, reported ends take precedence over open questions in the Sessions row and the session
header. The published question still has its answer controls. The session header's request test
expects Ended when both are published and sends an answer. `Ended With An Open Question` in
Storybook shows the Ended label beside the enabled answer controls.

The Projects list and project header tally each member's displayed state. The
`omitProjectStateSubtotals` comparison keeps the total and the count of reported ends. It
omits the working, waiting, quiet and unclassified subtotals because declared child waits,
exact requests and idle rows without turn ends move between those buckets. The terminal-brief
comparison expects the revised web subtotals for its idle rows, which publish no turn end.
`Projects Quiet Rollup` and `Project Displayed State Rollup` in Storybook check both web surfaces.

The terminal Project brief prints Idle, no finished turn seen below an idle member without a recorded stop. State not published stays the filter value. Its parity
fixture records the board's separate limit. The progress-check and summary parity tests use the
board's AI use pause notice and Activity log citation notice directly. The paused progress-check
stories assert the new notice on the page.

Attention's coverage requires the same state evidence. `omitAttentionQuietSubtotals` masks
only the quiet and unclassified subtotals in the recorded comparisons. The observed-model
comparison also omits the board-wide Quiet total. A mounted test and `Attention Quiet Coverage`
prove the scan-only absence, and the mixed-board model test counts a recorded turn stop as
Quiet while preserving its Close the loop classification.

Raise now diagnoses a restarted dashboard only from an explicit `stale-capability` refusal.
Other 403 replies keep the server's refusal sentence, with a generic refusal for older HTML
replies. The live client-contract fixtures are regenerated with the server; the retired page's
golden answers remain unchanged.

2026-11-16, declared process children and local groups add relationship links, a waiting-child
state label, a Group facet and optional label buckets to Sessions. The retired page's payloads
carry none of these fields, so their asking tests and golden files stay unchanged. The new
`declared-sessions.json` fixture supplies one hand-authored answer for frontend and terminal
parity; mounted tests and the `Sessions/Declared children and groups` Storybook assertions cover
filter-hidden relatives, unmatched declarations, ended children, group inheritance and link clicks.


2026-11-16, a session page gives an owned open question priority over a turn-ended or
run-finished sentence in current activity and in its metadata under Full activity, matching
its Sessions row. While a question is open, metadata withholds a validated completion
without falling back to state detail; unrelated state detail remains. Without a question the
completion sentence remains. `Sessions/One-column page` asserts the idle question and the
question-free turn finish; `Sessions/Codex finished run` covers the open-question metadata
and question-free run finish. `sessions/detail.test.ts` covers both completion kinds.

2026-11-15, shared display labels use measured location evidence. One measured directory or
repository raises no label warning. Multiple measured locations count only measured members;
label fallbacks and inferred Claude worktree layouts remain unknown and say their location was
not measured. Attention links every member by title, worktree, id and start time, and the warning
heading opens the project. Concurrent working or waiting sessions with measured provenance and
the same opaque checkout key keep a separate warning across the whole board, including sessions
whose root and subdirectory labels differ. A warning spanning labels opens Sessions; one confined
to a label opens its project. Both models use the same identity-deduplicated warning members,
so repeated rows cannot leave an orphan card or inflate its member count. Sessions and
Projects location notes, including the project filter note, also count each harness/session
identity once. Repeating a lone session supplies no evidence of a shared label; beside a
measured session, a repeated unmeasured session counts as one unknown. The model test
`counts a repeated session once in the shared label note on Sessions and Projects` and
`Attention/Project locations` play assertions hold those cases. Matching worktree names alone cannot
establish checkout identity. Whitespace-only member titles and nonpositive start times disclose
missing values; positive timestamps still render. Stops, ends and tasks stay in their session
subjects instead of being folded into a label card, so the summary and queues agree.
The terminal project brief preserves location provenance through the session-list projection
and uses the same location disclosure. The [identity record](design-session-identity.md#checkout-evidence-is-distinct-from-repository-grouping)
owns checkout keys and inferred layouts. No golden file is changed.
The recorded generated boards have no measured sources and include repeated identities.
Their raw-row location notes are excluded from the model and rendered comparisons on both
sides, along with the derived "No shared display label observed" coverage caveat. The
dedicated model test and story assertions above hold their replacements. Reach checks still
count shared-label cases from the raw recorded HTML.
Published titles, row order, totals and unrelated fields remain compared. Attention
comparisons retain unaffected subjects and signals, while the
restored members and location cards are held by the mounted `attention/location.test.tsx` cases
and the `Attention/Project locations` Storybook play assertions. The recorded view comparison
omits numeric risk-card indices because removing a duplicate warning renumbers following cards;
its arrays still check their order. Queue announcements are checked
against their current queue counts because the recorded counts include the retired folding.
The on-demand project and Sessions browser proofs restate their recorded location notes without
changing published words, including an empty display label with null project members. Attention's browser comparison excludes
the replaced location cards; its unchanged queues still compare, and the new cards' exact routes are asserted in Storybook.


2026-11-14, the Intent boxes collapse the store's wider set of invisible characters. `records.safe_text`
now also turns the C1 controls (U+0080 to U+009F), the Arabic letter mark (U+061C) and the Unicode line and
paragraph separators (U+2028, U+2029) into one space, so `HELD_UNSAFE` in `intent/annotation.ts` collapses
them too and the box keeps showing what will be stored. The retired page's box collapsed fewer.
`annotation.differential.test.ts` now asks for the recorded class plus exactly those characters, and
`vocabulary.test.ts` still holds the class equal to the store's. No golden file is changed.

2026-11-12, a long held question is clamped where it is shown compactly. A session's question may now run to
2,000 characters, so the Sessions row's blocked note, the project's waiting rail, the Activity row and the
recovery strip show its first three lines, and the session page's answer block shows all of it. The whole text
stays in the DOM. The retired page drew the question whole in each place. No golden file is changed.
`rail.differential.test.tsx` removes the clamp class from the React side's rail question before comparing, so
every other class, attribute and word is still held to the recording. The `Sessions/Long question clamp` stories
hold the clamp in the Sessions row and the waiting rail at 1280 and 400 pixels.

2026-11-12, the owner raised browser-local note, tripwire and memo text limits to 2,000 code points.
Their boxes keep an over-limit paste whole, show a counter from 1,600, and block save or add with a
sentence naming the length and limit. Memo autosave pauses while over the limit; each memo key keeps
its draft and original across switching editors and remounts until Done or Escape. Escape restores
the value held when editing began unless another tab saved since, and then writes nothing. A reload drops an unsaved draft because draft memory lives only
in the tab. A fifty-first tripwire is refused with
"You have 50 tripwires on this project. Remove one to add another." and keeps the draft and every saved
rule. Each tripwire has a Remove control; removing one frees space for the refused draft.
Mutations read storage again so a cached list cannot overwrite another tab's saved rule.
The twenty-first note says "Older notes are not kept." while retaining the newest twenty receipts.
The `Steering/Local notes and limits` stories and the storage, steering and human-context Vitest files
hold these departures. No golden file is changed. The on-demand `storage-conformance.mjs`,
`console-parity.mjs` and `controls-continuity.mjs` still encode the retired 500-unit cuts, `maxlength`,
and last-fifty-on-add behavior; they were not run for this change and do not certify these new limits.

2026-11-12: outcome lines hold 800 characters, while the goal stays at 1,000. The
`intent-parity.mjs` comparison passes the current payload's `annotate_cap` and
`annotate_goal_cap` to `intentEditorDeviations`, which replaces only the recorded counter's
denominator (`38/240`, `29/240`, `16/240`) and retains its numerator. The annotation
differential test still asks for every recorded cap; only an absent or invalid published cap
uses the new fallback of 800. The recordings are unchanged.
Over-limit pastes now stay in the goal and line boxes and block Save until they fit. IntentCard's
Over Cap Line Blocks Save, Over Cap Goal Blocks Save and Refused Save Shows Reason stories
assert the retained text, counter, save control and refusal sentence. The correction cap rises
to 9,700 (6,560 for the goal and lines); its recorded 2,000-character edit arithmetic still uses
`RECORDED_CAP`. Model-written details retain their 240-character bound.

2026-11-05, the reading-scope sentence leaves out what Compass answered. The two sentences that say what a
reading reads (the offer before a first reading and the scope after one) now say the observed record in the
session's activity "except entries marked as Compass's answer", because the server marks what the agent ran and
said after the reader typed a Compass command and no reading reads it
([the ruling](design-reading-a-session.md#dec-16-compass-does-not-write-into-a-session)). The retired page's
words for both are recorded in `frontend/test/golden/e2e/drift-parity.json`, in 19 places, and the page departs
from them. No golden file is changed. Only the on-demand `frontend/e2e/drift-parity.mjs` reads that file, and
nothing in CI or the pre-PR list does, so no test turns red; the sentence in `frontend/e2e/session-first-view.mjs`
is updated to the new words, and a run of `drift-parity.mjs` will show the 19 differences. The `Drift/A Compass skill action` stories hold the label, the summary
count and the card that stays current.

2026-11-02, a Codex session is read at a turn stop
([the amendment](design-reading-a-session.md#amended-2026-11-02-owner-codexs-recorded-turn-finish-is-a-turn-stop)).
The retired page read a turn stop on Claude Code alone and said "Codex sessions can be analyzed only while a
turn is running." for an idle or stopped Codex session. The page now reads `["claude", "codex"]`, so a Codex
row's recorded `turn_end_at` is a stop, its hint reads "Reads the session up to its last turn against your
intent." or up to its last recorded entry, its list carries the "Last turn" label, and the refusal line is gone.
A stop read from a rollout is named "Codex's rollout" where Claude Code's is named its transcript. No golden
file is changed. The differential tests ask the legacy functions with the recorded payload, which cannot be
changed, and depart on this page's side only: `frontend/test/codexRecordedStop.ts` takes `turn_end_at` off
Codex rows for the observed, Sessions and Attention comparisons; `observed.differential.test.ts` compares a
Codex row's hint with the recorded one except where it names the last turn or the last entry;
`workList.differential.test.ts` removes the "from the last turn" words from a Codex list;
`route.differential.test.ts` reads the recorded Codex press line as the line every harness gets. The three
`Drift/Idle analysis and Steer back` Codex stories hold the new words and the label.

2026-10-30, a Codex session's checks are work. Its record now lists the checks it ran and the files it
patched ([the amendment](design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)),
so the page reads a Codex `tool_report` as work, draws the Drift level for a Codex session from a stored
reading, and now says "Compass reads work results from Claude Code, Codex, Pi and OMP only." with a line of Codex's
own under About this record. The retired page read no Codex work and said "Claude Code and Pi only". No
golden file is changed. `work.differential.test.ts` asks the legacy functions with the recorded `work: false`
on a Codex check and projects its answer to `work: true`; `workList.differential.test.ts` reads the recorded
sentence as the new one and compares a Codex list in the shape the retired page drew it, so every row,
number, flag and count is still held to the recording. The `Drift/Stages, harness limits and no reader` story for a Codex session and
the `Drift/Check scan sentence` story for a rollout with no exit status hold the new words.

2026-10-29, several later directions are listed by the picker alone. The question quoted every unsettled
direction whole, each under its time, above a Direction picker that listed the same directions again, so a
long session put 23 messages between the reader and the buttons. The page now says "You sent 23 messages after
your goal. Choose one to add or make the goal, or leave them all:", puts the picker under that sentence and
quotes only the direction it holds, which is the one Add as a line and Make it the goal act on. Every direction
is still read whole before any press, and Leave it still settles them all; the picker shows each by its time and
opening words. `IntentDirections.test.tsx` and the `Intent/Direction actions` and drift stories hold the new shape. The
recorded answer that holds the old list and its "N later directions:" sentence is
`frontend/test/golden/e2e/intent-parity.json`, which only the on-demand browser proof reads; it is unchanged
and the proof was not run for this change.

2026-10-29, a session waiting on a harness's own prompt says so on its page. The page carried the retired
page's 3px amber edge down the whole session page, and nothing else marked a wait whose question Compass cannot
read (a permission prompt, or a question not yet written to disk). On the one-column page that edge ran the page's full height and
over the title's first letter. The page now draws the edge only beside the title and its status, padded off the
text, and a "Waiting on you" block where the Asked-you block would stand. The block gives the wait's age and the
harness's own words for it, and says the prompt is answered where the session is running. Where Attention
holds a command back in (a Claude Code or Codex session with a resume token), it links there, since that command
stays off the session page. The browser tab is titled "● Needs you · "
before the session's title and its icon turns amber while the open session waits, the released id-only link
included. No golden file is changed.
`detail.differential.test.tsx` removes the block and its link from the React side, so every other word stays
held to the recording, and `Page.test.tsx` restates the one fixture title that waits. The `Sessions/One-column
page` stories hold the edge, the block, the title and the icon.

2026-10-27, the quota fetch is on until turned off
([the amendment](security/outbound-lookups.md#usage-quota-reads-the-quota-fetcher)). The recorded capacity answers hold the
retired page's question ("Read your quota from the vendor?", Read my quota and No thanks) and its switch
("Vendor quota fetch: on"), and the page now draws one line, "Quota is read with the Claude Code and Cursor
logins on this machine. No session content is sent.", with Turn off, or "Quota reading is off. ..." with Turn
on. No golden file is changed. `CapacityStrip.differential.test.tsx` leaves the quota line out of both trees and
still compares every row, model line, count and prospect; its Console rail comparison, which was only that
question and switch, is gone, and the test declares those recorded answers unread. `UsageConsent.test.tsx` and
the `Capacity/Quota line` story hold the new line and the requests it changes. The on-demand capacity browser
proof (`pnpm test:capacity:browser`) was restated in a follow-up the same day: it reads the recorded question
only to hold the page to its absence, proves every board read carries `usage=1` until Turn off and none after,
per origin and across a reload and a reconnect, and its quota mutations are restated (`unanswered-is-no`,
`off-hides-the-line`). The same pass restated its goal-summary steps, stale since the summary widening: the
controls ask no question, a Summarize press is one request for the exact session, and because development
fixtures must keep `--no-observer-model`, the press reaches the server and no model runs. It passed in the
development and production runs, and each of its five quota and summary mutations failed it.

2026-10-23, the Live monitor switch drives a lease the server holds and is not remembered
([the amendment](design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)).
Two recorded answers depart, and neither golden file is changed. First, the switch's hint: the recording says
"Shows a level after every turn, from checks and file paths, with no model call. The level shows here and in
the header." (`frontend/test/golden/e2e/drift-parity.json`), and the page now says it asks Haiku, through the
reader's Claude Code, where the latest turns are heading, about once a minute while the session is on screen, and
that the level comes from checks and file paths until a check returns. The estimate's own source line keeps its recorded words; the
monitor's level has a line of its own. Second, the storage key: `compass.next.live-estimate:` is dropped, so
the switch is off after a reload until it is pressed, and the codec owns eleven families where the recording
(`frontend/test/golden/e2e/storage-conformance.json`, the `live-estimate` entries) holds twelve. The on-demand
browser proofs that read those recordings or name the key (`frontend/e2e/storage-conformance.mjs`,
`intent-parity.mjs`, `drift-parity.mjs` and `support/intent-worlds.mjs`) were not edited and were not run for
this change; they will report those rows until they are restated on the recorded side, and nothing in the gate
reads them. The unit proofs that held the old behaviour (`flags.test.ts`, `reads.test.ts` and
`LiveMonitor.test.tsx`) now hold the new one, and `frontend_inventory.py` checks the reader-state row against
the code that exists.

2026-11-22, the Live monitor's switch helper reads "Checks progress about once a minute while
you watch". Drift settings retains the Haiku and Claude Code explanation before activation and
shows the server's sending disclosure while the switch is on. `LiveMonitor.test.tsx` and the
Live monitor and Session layout stories read the new helper. The recorded answers stay frozen.

2026-11-23, the Live monitor's accessible description pairs that helper with the existing Haiku
and Claude Code explanation. When the switch is unavailable, its reason follows the helper and
comes before the technical explanation. The Live monitor tests and the Live monitor, Drift
and Session layout stories assert the composed description.

2026-10-23, a session whose only prompt was a harness command is not said to have an unpublished title: on the
session page's heading, the browser tab title and the breadcrumb, a session with no title whose first prompt
was a command (`first_prompt_control`) reads "No name: the session opened with a command" where the
recording says "Title not published", since the prompt was published and Compass declined to name the session
by it. `detail.differential.test.tsx` restates that heading on the recorded side
(`projectRecordedCommandOpener`) so every other word stays held to the recording. A Sessions row, the
project and activity lists and the waiting panel say the same, because every surface that names a session says
the same thing for it. The generated differential tests restate the phrase on the recorded side for exactly the
rows marked `first_prompt_control` (`frontend/test/recordedCommandOpener.ts`), including the one coverage
caveat that lists each distinct reason a title is missing. Golden files are unchanged.
The on-demand project browser proof mirrors `restateLiveOpenerValue` on its snapshot copy for the
same phrase, including generated project-list rows. Every other word remains compared.

The session-page redesign in `715033e2` also removed the app shell's one-pixel border on each
side. The project browser proof adds those two pixels to the recorded panel and full-width
workstream-toggle widths at 375 and 1280 px, for Now and Course, while keeping the recorded
inset, content offset, tab margins and other workstream-toggle styles exact. The golden files retain the bordered shell's measurements.


2026-10-21, departure cards and Steer back read as the redesign draws them
([the amendment](design-reading-a-session.md#amended-2026-10-21-departure-cards-and-steer-back-read-as-the-design-does)):
a departure's headline says what happened and its What is one sentence, so the cards no longer carry the
constraint's sentence as a title or a list of quotes, and the correction box is labelled "Correction to paste"
where the recorded page said "Correction to copy". The recorded answers are unchanged: the only one that holds
the old label is `frontend/test/golden/e2e/drift-parity.json`, which the on-demand browser proof reads and no
test in the gate does. The proof restates that one label on the recorded side
(`frontend/e2e/support/session-deviations.mjs`) so the rest of the recorded card stays held to the recording;
the golden file is unchanged, and the proof was edited but not run for this change.

2026-11-15, a quiet headless Codex row with a standing rollout turn stop says "run finished" with
its age on Sessions and the session page. Interactive Codex keeps the quiet list reading and the
"waiting for you" turn sentence. This departs from the retired page's unconditional quiet and waiting
composition for headless Codex only. `finishedRunAt` shares the gate between the two composers;
`CodexFinishedRun.stories.tsx` proves both cases on the full App. The composing unit tests cover
missing stops and resumed work. No golden answer contains this new metadata combination, and all
recorded answers remain unchanged. This names a stopped run, never a session end; see
[the stop contract](design-reading-a-session.md#amended-2026-11-02-owner-codexs-recorded-turn-finish-is-a-turn-stop).

2026-10-21, the session header reads as one line, as the redesign draws it: the state, the identity, the measured words and the controls share one
row under the title, and the measured line no longer opens with the harness's label, which the identity beside it
already names. A session between turns shows no token rate, and a finished turn says "Turn ended 11:00 · waiting
for you" in the measured line and under CURRENT ACTIVITY where the recording says "awaiting your message". The
recorded text is restated before the comparison, in `detail.differential.test.tsx`
(`projectRecordedHarnessWord`, `projectRecordedTurnEnd`); every other word of the header stays held to the
recording, and the golden files are unchanged. The session page also draws What the session has done before the
Drift card, which the comparison already excluded with the panel. The session heading, the browser tab title and
the breadcrumb, which all read one session title, substitute the goal or the first prompt for a title that is
only an identifier (an issue key, a hex or UUID id, or the session's own id); a Sessions row keeps the title as
published. An issue key is upper-case letters with two or more digits; a hex or UUID id is matched separately.
The header's entry count reads "at least N entries" while the record is partly read, which is a deliberate
restatement of the recorded header: the count is a floor for as long as an older page is unread, whether or not
an intent window is open.

2026-10-21, the edges of the Drift card's states
([the amendment](design-reading-a-session.md#amended-2026-10-21-the-drift-card-has-one-state-at-a-time)):
the card says its read time once, so the analysis level's line is "Intent against cited checks and
messages." where the recording says "Analysis at 14:03 · intent against cited checks and messages."
(`level.differential.test.ts` projects the recorded line to the page's form and compares every other
field as before), What the analysis read names the model without the stamp's "read at" time, and
the delegated-work line is no longer drawn on the card, so `DepartureParts.test.tsx` no longer asks for
the answers recorded for it and says why with `allowUnreadGoldens`; the rows and the way back beside
them are still compared in full. A failed check a later pass of the same check followed is not a failed
check on the card (`failedChecksAfterPerson`), a departure from the retired page's list; no generated
case in `result.differential.test.ts` or `correction.differential.test.ts` reaches it, and
`FixedCheck.test.ts` holds it. Golden files are unchanged.

2026-10-21, the discard sentences name no revision
([the amendment](design-reading-a-session.md#amended-2026-10-21-the-edges-of-the-intent-card)):
`annotation_words.DISCARD_SENTENCES` now say "everything you asked of this session" and "your earlier saves"
where the earlier ones said "every revision". The recordings under `test/golden/e2e` that quote the old
sentences are unchanged and are not compared by any test that runs in CI; the client-contract fixtures are
regenerated from the live server, which is not a recorded answer of the retired page.

2026-10-21, a later direction is quoted where it is settled
([the amendment](design-reading-a-session.md#amended-2026-10-21-a-later-direction-is-quoted-where-it-is-settled)):
a saved line's source reads "added from your 11:05 message" where the retired page said "added from #7".
`derive.differential.test.ts` compares every other line source with the recording, and where the recording
numbers the entry it requires the time form and nothing else. The question's words and controls changed
with it and were never in a recording the differential tests compare. Golden files are unchanged.

2026-10-21, editing the goal keeps the reading's start
([the amendment](design-reading-a-session.md#amended-2026-10-21-owner-editing-the-goal-keeps-the-readings-start)):
no sentence on the page names a revision number any more. The stale line under a reading or a raise says
when it was made and when the intent changed ("This reading was made at 11:07 against an earlier version of
your intent. You changed it at 11:09, so it does not describe what you are asking for now."), a raise's
baseline reads "read against the intent as it stood then", a list row's reading note reads "read at 11:07;
intent changed at 11:09", and the saved line under the goal reads "typed 5m ago" with "older saves dropped"
past the store's bound, where the recordings say "This reading read revision 2. Revision 3 is current",
"read against revision 2", "read revision 2, 3 is current" and "revision 4 of 16 · typed 5m ago". The
Saved disclosure's second sentence is rewritten, since the recorded one ("Adding a line keeps this window;
saving new goal words opens another.") now says the opposite of what a save does, and Read from now is a
new control beside Save intent. `test/revisionWordDeviation.ts` masks the retired sentence and its
replacement to one token on both sides of `result.differential.test.ts`, `IntentLog.differential.test.tsx`,
`annotation.differential.test.ts`, `sessions.differential.test.tsx` and `DepartureParts.test.tsx`; every other
word around them is still held to the recording, which is untouched. The replacements are held by
`api/vocabulary.test.ts`. The on-demand browser recordings (`frontend/test/golden/e2e/intent-parity.json`)
still carry the retired wording and are not regenerated, so `pnpm test:intent:browser` will report those
lines until its comparison masks them the same way. Golden files are unchanged.

2026-10-21, the edges of the departure-backed level
([the clarification](design-reading-a-session.md#clarified-2026-10-21-the-edges-of-the-departure-backed-level)):
under a reading that stands with no level the card says when it is also hiding a live estimate the
reader switched on, says it is early over an empty verdict of a session minutes old, and names a
departure that cleared where a reading departs less often than the one before it, not only a clear
to zero. The how-to's sentence about a goal with no expected outcome line now says "Can't tell"
and draws no level. None of these is in a recording, and no golden file changed.

2026-10-21, a level needs a departure
([the amendment](design-reading-a-session.md#amended-2026-10-21-a-level-needs-a-departure)): the
analysis level the retired page drew from the server's row is no longer drawn at Medium, High or
Extreme beside a reading that shows no departure, and a server None or low the page holds back
names the row that held it. `level.differential.test.ts` projects both departures: where the
recording's level is above None or low and the page's shape carries no departure, the page's
level must read Not enough recorded yet and nothing else of that analysis is compared; and the
page's own held-back row is removed from its blockers before they are compared with the recorded
ones. Every other field of the analysis and of the live estimate is still held to the recording,
which is untouched. The card also draws no "Not enough recorded yet" bar or "Why not None or low"
under a reading that stands (the live estimate keeps both), and the header pill says "so far"
while the session runs; neither is in a recording. Golden files are unchanged.

2026-10-22, a goal alone gets a level or is refused
([the amendment](design-reading-a-session.md#amended-2026-10-22-a-goal-alone-is-read-or-refused)):
the retired page's answer reducer read a reading with no outcome line as "Can't tell" whatever its goal
row said, and `driftAnswer` now answers from the goal row alone, so a goal that departs, a failed check
or a goal consistent with a check each answer as they do over a line. A goal the model refused as too
vague (`goal too vague to analyze against`, on the goal row only) answers `goal-unclear` before every
other rule, draws no quiet row, level or Steer back, and its sentence stands under the Goal field and
clears when the goal is edited. The how-to's two sentences about an outcome line are rewritten.
`result.differential.test.ts` and `level.differential.test.ts` pass unchanged over their generated
readings, which never reach the new result and did not exercise the goal-only answer, so neither
comparison was edited and the recordings are untouched. The new
result and reason are held to the producer's by `api/vocabulary.test.ts`. Golden files are unchanged.

2026-10-20, from the usability review: Full activity draws its rows in number order, so a check
sits under the message whose number it carries even when it last ran later; it says "Last turn"
once, on the turn's newest row, with the numbers the turn spans; it puts each row's source sentence
behind a Source toggle in the row head instead of reading it out on every row; and it draws an
agent's `**emphasis**` as the words it marks. All four are presentation in `WorkListView` and
`EntrySource`: the `workList` model keeps the recorded order, words, per-row turn flag and source,
so `workList.differential.test.ts` is unchanged. Landing on a row now waits for the Full activity
panel to finish easing open (`drift/panelSettle.ts`); the hidden source line had been stretching
the page past the panel's clip, which is why a landing during the ease used to reach. The session
header names the token rate's unit ("44 tokens/min" where the retired page wrote "44 /m"):
`detail.differential.test.tsx` restates the recorded identity line in those words with
`projectRecordedRateUnit` before comparing. The header's entry count stays the session's total
once an intent is saved, with the entries since the intent's start beside it, and a chip for an
entry before that start keeps its number, muted. Golden files are unchanged.

2026-11-23. Show technical details opens one inline layer on the Session page. The Activity log
keeps all loaded entries and their citations together, including earlier and untimed entries.
The latter have no number. The heading qualifies partial counts, and rows before the current
goal's window carry a text label even when a retained citation tints them. Publisher numbers
are retained for dated entries. The `sessions__detail` comparison projects the new accordion
and tab chrome back to the recorded activity heading. The `drift__workList` comparison uses
the recorded scope for the row mix and masks the newly listed rows and their old omission
sentences. The Activity log stories cover the filters, counts and reading-window notice.
Direction actions stay on the progress card. Clickable reading citations show the log's `#n`
notation.

2026-11-24. The Activity log reserves space for the entry number and kind so messages,
commands and file paths start at the same left edge. Kind labels use the body face.
On desktop, status, Source and time share a column sized to its content and capped at half the row.
A fixed width squeezed long status lines and reserved unused space in plain rows. In a
narrow log, those details follow the content below the kind label. A finding's cited entry
has a border in the same space that ordinary rows reserve with padding, so the border still
singles out the citation in forced colors. The Session page stories check the desktop columns
after opening Source and following a citation, and check the log fits at phone width.

The historical row-level placement below was permitted by the
[2026-11-08 owner amendment](design-reading-a-session.md#amended-2026-11-08-owner-a-stored-departing-analysis-may-name-its-level-on-a-sessions-row).
The 2026-11-23 entry above describes the current presentation.

2026-10-20, usability review: each Sessions row leads with one state word (Working, Waiting on
you, Idle, Ended, or State not published where the board publishes no known state) in place of the
SESSION label, `NOW · <state>` and the QUIET or ENDED tag; WHERE is the project label alone, without
the hatched "Exact location not published"; and the drift chip of a departing stored reading names
the level the session header shows, from the same derivation ("Drift: Medium · 4m ago", or "Medium
or higher" with no meter before this tab holds the project's analysis). A raise alone names no level. `sessions.differential.test.tsx` now reads the recorded
legacy row with those three parts reworded as the page words them, and drops the state word and the
chip's level from the React row before comparing; it counts ended rows from the recorded markup.
The state word and the level are held by `SessionsView.test.tsx` and the Sessions stories. Golden
files are unchanged. The Drift card's answer-first layout
([the amendment](design-reading-a-session.md#amended-2026-10-20-the-answer-first-and-what-quotes-the-entry))
changed no differential comparison: `coverageLine`, `resultStale` and `evidenceRows` keep their
recorded answers, and the page draws new fields beside them.

2026-10-20: the owner ruled that Steer back's correction carries each departure's explanation
([the amendment](design-reading-a-session.md#amended-2026-10-20-owner-the-correction-carries-the-explanation)),
and the correction's cap rose from 2,000 to 4,216 characters to hold them. The retired page was
recorded at 2,000. `correction.differential.test.ts` now passes that recorded cap, as
`RECORDED_CAP`, to `correctionFit` when it compares the edit arithmetic with the recording, so the
cut is still held to the recorded answer at the recorded cap; the page's own cap is asserted in
`SteerBack.test.tsx` and the Steer back correction stories. The composition refusal sentence names
4,216 where the frozen page named 2,000. Golden files are unchanged.

2026-10-20, second ruling: the correction drops Compass entry numbers, draws its times in the
reader's zone and quotes the agent's own words
([the amendment](design-reading-a-session.md#amended-2026-10-20-owner-local-time-and-quoted-words)),
so the cap rose again, to 5,140. A placeholder is now drawn as nothing, where the retired page drew
"(#n in Compass)" and "(#n)". `correction.differential.test.ts` compares the recorded correction text
through `recordedWithoutNumbers`, which removes the recorded numbers, in place of the
`recordedNumbering` projection of 2026-10-14; the recorded cap is still passed as `RECORDED_CAP`.
On 2026-10-27 the cap rose to 5,900 when the goal's own cap rose to 1,000
([the amendment](design-reading-a-session.md#amended-2026-10-27-owner-the-goal-holds-1000-characters)),
and the refusal sentence now names 2,760.
On the same day the owner allowed Analyze drift on an idle Claude Code session with no recorded turn
finish, so Claude Code lost its own idle press line ("Last turn isn't recorded as finished. Run
another turn to open Analyze." on the retired page). `route.differential.test.ts` maps that recorded
line to the line every harness gets for an idle row. The same row now gets a line before the press,
"Reads the session up to its last recorded entry; its last turn was not recorded as finished.",
where the retired page's `nextObservedReadHint` returned nothing. `observed.differential.test.ts`
holds every other row to the recording and asserts the recording was empty for that one; the line
itself is asserted in `observed.test.ts`. Golden files are unchanged.

2026-10-20: unasked checks keep their opt-in flag and gain a destination-bound Codex grant
in the Drift card, with an Attention cue linking sessions waiting for it. Claude Code needs no
separate toggle. The page reads who the lane reaches from `unasked_routes`, never from
`reading_routes`, because on a harness with no producer of its own the lane prefers Claude Code
where Analyze prefers Codex. No golden recording or differential
comparison was changed for this addition. A provider-empty `no-record-reader` route now explains
why unasked checks cannot run, hides the grant offer and Attention cue, and keeps a stored Codex
grant revocable beside the note. Permission behavior is held by `UnaskedPermission.test.tsx`
and `UnaskedChecks.stories.tsx`.

2026-10-19: the owner renamed the master switch to Pause model calls / Resume model calls.
The pause reason is `model-calls-paused`. Resume changes permission without starting Analyze.
The summary switch stays visible and disabled while paused and keeps its saved answer through resume.
`intent-parity.mjs` filters the renamed master switch from the same moved-control comparison as before;
its recorded oracle is unchanged. Tests and stories assert the new words and behavior.


2026-10-19, owner ruling DEC-28: reader-started calls run opt-out with a notice, as
[the widening](design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts)
requires. The recorded `nextReadingConsent`, `nextReadingToolOutputGranted`,
`nextReadingNeedsAllow` and `nextReadingAnyConsent` admission answers in
`route.differential.test.ts` no longer apply: their oracle calls remain in sequence but those
four comparisons are withdrawn by name. Other route and refusal comparisons remain.
`ReadingCapBanner.test.tsx` uses `model-calls-paused` for its under-cap policy case in place of the
retired `consent-required` case; the budget and reset comparisons are unchanged. Analyze and
Keep run directly, notices accompany due calls, and a stored off requires Resume model calls before another analysis. Goal summaries also run on the explicit focused refresh without a browser consent card.
Golden files remain unchanged; the new behavior is asserted in component tests and Drift stories.
The CSS display census visits a running notice instead of the removed consent card. Its chrome
comparison maps only `reading-notice` to the recorded `reading-consent` recipe and
`observer-controls` to `observer-consent`; these preserve the same card styling, not the old admission behavior.
The on-demand browser proofs `drift-parity.mjs` and `journey-budget.mjs` still drive the removed
consent card, so `drift-parity.mjs` is no longer an oracle for the Analyze notice row of
`scripts/frontend-migration.json`, and the consent-step journeys in both are retired until they
are rewritten for the notice. Their shared fixture policy, once `UNCONSENTED`, is
`FIRST_PRESS`: readings on with no notice recorded.

The rename kept saved browser choices readable until 1.0.0: a missing Compass key read the matching
Cargento key through the shared storage adapter. 1.0.0 removed that fallback with the adapter code
and its test, so a saved choice made under a `cargento.` key is not carried over.


The owner renamed the application to Compass on 2026-10-12. The named
`frontend/test/recorded-name.ts` projection changes only the three case variants of the
former product name in recorded answers, including object keys used for browser storage.
The Vitest seam maps renamed arguments back to the recorded spelling before computing
lookup and state hashes, then projects the encoded answer before decoding it. The browser
seam projects recorded values when loading them and maps lookup labels and input digests
back to their recorded spelling, including storage labels before length-based truncation.
Live observations, assertion shapes,
case counts and all golden bytes remain unchanged. These are test projections, with no
runtime fallback for old stores, storage keys or environment variables.
The same mechanical rename changes literals in the retained retired-page script parts;
their earlier source bindings require renewed evidence.
The Python tests use `tests/recorded_name.py` to restore only the three name
spellings before comparing retained study source and final reading headers with their
historical byte pins. Every original size and digest remains unchanged, and all other
bytes are still checked. This comparison proves the mechanical rename, not qualification
of the renamed study or producer.

The DEC-27 correction keeps Sessions orientation in the compared header, qualified by the
annotation store and reading routes. Project instruction order follows instruction timestamps;
undated cards say Published instruction and saved rows say Your saved words. Ordinary projects
use plain attention states. The wording adapters change named UI regions and protect published
quoted values, including instructions containing an old label. The recorded fixtures stay intact.

The typography change to Inter updates the expected font families in the browser comparisons.
The Sessions chrome proof translates the recorded Space Grotesk stack to the Inter stack and
the recorded IBM Plex Mono stack to `ui-monospace, monospace`. The Project proof applies the same
monospace substitution to the Course workstream toggle at 375 and 1280 px. Both proofs keep
comparing the other computed styles and widths against the original fixtures.

While the legacy page existed, each port was proved against it: the pure functions by running the
legacy function next to its TypeScript twin over generated inputs, and each rendered surface by
serving one board to both pages in one Chromium and comparing what a reader can read. Those
comparisons are now fixtures of record. The legacy page can no longer be run, so what it said was
recorded once and the React page stays held to the recording:

- The vitest differentials replay `frontend/test/golden/vitest/<test file>.json.gz` through
  `frontend/test/legacy_goldens.ts`. A harness there stands in for the legacy functions. A key is a
  hash of the harness, the method, its arguments and the state the earlier calls left it in, so a
  call with no recorded answer fails with the name of the call, never passes.
- The browser parity proofs (retired from CI and the pre-PR suite on 2026-10-12, and kept to run on
  demand; Storybook now verifies the interface) replay `frontend/test/golden/e2e/<proof>.json` through
  `frontend/e2e/support/golden.mjs`. A key is the step name plus its label, an unread key fails the
  run, and a reading taken twice fails it. Several keys still contain the words "legacy page" or "both
  pages" because that text is the step name the key was recorded under.
- Entry numbers are labels, whole or dotted (`41`, `41.2`), where the retired page counted whole
  numbers, and a session entry now carries the server's `ordinal` and `ordinal_sub`. The recorded
  answers are keyed by call arguments, and the retired page was never handed those fields, so the
  harness drops the named fields (`withoutLaterFields` in `frontend/test/legacy_goldens.ts`) from
  every argument before it hashes one, and the differential tests give the retired functions their
  recorded whole-number maps while the new code reads the same numbers as text. Without fixed numbers
  a label is the count the retired page made, so every recorded answer still agrees. No recording was
  remade.
- A check entry now carries `resultReason`, the rule that withheld its result. The retired page had no
  such field, so `withoutLaterFields` drops it too, and the recorded answers stay unchanged.
- The annotation a row carries now names `prior_departures`, the earlier departures the store keeps
  beside a reading. The retired page had no such field, so `withoutLaterFields` drops it from the
  annotation the Intent differential tests hand the retired functions, and their recorded answers stay
  unchanged.
- The recordings cannot be remade. A changed generator, input, step or label has no recorded answer
  and fails. A deliberate departure from a recorded behaviour is an edit to the test that says so and an
  entry under the surface's deviations below, so the departure is a recorded fact rather than a
  silent change.

Each proof still holds the React side to its own assertions in every run. The recordings hold what the
legacy page said; they say nothing the React page was not also asserted to do. Sections below that say a
port was "run next to" or "compared with" the legacy page describe how it was proved while that page
existed.

The one-column session page is a deliberate departure (owner, 2026-10-19;
[the reversal](design-reading-a-session.md#amended-2026-10-19-owner-one-column-again)). The
`sessions__detail` comparison in `frontend/src/sessions/detail.differential.test.tsx` reads it back in
the recorded order and words before comparing: the state badge, which now leads the measured line
with a status dot, returns to the start of the title row without its dot, and the Full activity
trigger reads as the recorded "Session activity" heading. The header still comes first, the panel is
still outside the comparison, and every other sentence of the activity, in its recorded order, is
compared unchanged. The recording is untouched.

Base UI Select is a deliberate departure from native option DOM (owner, 2026-10-12). The Intent
editor comparison retires its native-menu column and excludes the combobox trigger from action
buttons; its browser role proof checks offered labels, order and pending adoption. The Console
comparison projects the selected native option onto the controlled value and disabled trigger.
The mounted stage comparison still enumerates every offered option, with effective disabled state,
over 80 generated boards. Goldens remain unchanged. [The Intent record](#the-intent-log-and-the-intent-panel)
records the popup, width, Escape and refresh behavior and the four adjusted field reference rows.

Accordion adoption keeps recorded labels, text and independent open-state observations, while
proofs locate the new triggers and panels by their slots. A session-facts part retains its recorded
logical part name after the former `details` tag becomes an Accordion root. The fixture files are
unchanged. The adoption record owns the component chrome reference and the mounted-panel limits.

Vitest DOM comparisons use `frontend/test/disclosures.ts` to read an Accordion disclosure as
native `details`: the trigger becomes its summary, `aria-expanded` supplies its open state, and
the panel's children remain its body even when closed with `hidden="until-found"`. The item,
header and panel wrappers, decorative chevron, generated trigger attributes and default vertical
orientation are component chrome rather than recorded content. Root surface attributes and body
markup remain comparable. Project and timeline summaries also compare ordered disclosure readings
with their summary, open state and body text. Mutation proofs reject missing or changed bodies,
renamed summaries, flipped open state, removed disclosures and reordered disclosures or evidence.
Missing triggers or panels and inconsistent open state fail normalization. These equivalents
preserve the legacy observations without changing a recording or dropping closed evidence.

The same normalizer reads a Popover disclosure as native `details`. The recorded closed
popover bodies include their evidence, and the current `keepMounted` portal retains those bodies
inside the app root. A cloned snapshot rejoins each popup to the trigger named by its
`aria-labelledby`, preserving summary text and `aria-expanded` state without opening the popup
or moving live nodes. Portal wrappers, focus guards and portal ownership markers are component
chrome. Missing or ambiguously labelled panels refuse normalization. Sessions and session-detail
comparisons use that snapshot and compare ordered summary, open state and body readings;
mutation proofs reject changes to each. The recorded fixtures and shipped bundle are unchanged.

Sessions display components keep the original semantic roots and text. The decorative notification
Separator adds no recorded text. Browser comparisons locate Card and Alert slots and map the
health slot back to its recorded logical part name; the health sentence is still compared.
The Vitest text summaries need no broader normalization. Goldens, disclosure readings, option
order and action lists remain unchanged. The [Sessions adoption](design-shadcn-adoption.md#sessions-layer)
owns the computed chrome reference and native decisions.

Intent, Drift and steering display components likewise retain their semantic roots, cell classes,
text, field keys, consent group and action order. Static Alert paragraphs retain their absence of
a live-region role. The existing DOM and text summaries therefore need no wider normalization;
unchanged recordings still compare consent, drafts and the first Copy press. The
[family adoption](design-shadcn-adoption.md#intent-drift-and-steering-layer) owns the computed chrome
reference and keep-native decisions.

Project, Console, Timeline, shell and terminal display components retain their semantic roots,
evidence and action order. The delegation DOM differential drops utility classes only on shared
Card, Badge and Alert roots, retaining semantic surface classes, attributes, text and children.
A mounted comparison rejects changed evidence, session identity, surface classes and live roles;
removing the normalization fails at its class comparison. ProjectTabs adds a display:contents
Root around the original nav and panel. The route still owns selection, ids and panel content.
The Button chrome summary ignores Base UI Tabs' redundant aria-disabled=false, while true
remains compared. Recorded fixtures are unchanged. The
[family adoption](design-shadcn-adoption.md#project-console-timeline-shell-and-terminal-layer)
owns the keyboard contract, measured reference and native decisions.

Attention, Capacity and consent display components keep their articles, sections, paragraphs,
spans, list order, numeric readings, clock ticks and action attributes. Existing display-component
utility-class normalization already handles these roots; no wider normalization or recorded-fixture
change is needed. The Attention text and Capacity tree differentials still compare each waiting
source and each window's own figures. A number-to-verdict mutation is checked against the existing
Capacity browser and mounted differentials. The [family adoption](design-shadcn-adoption.md#attention-capacity-and-consent-layer)
owns the chrome reference, rail inheritance and native bar decision.

Three owner departures of 2026-10-14 change what the retired page said, so the recordings are compared
through named projections and nothing is re-recorded. The reason for a withdrawn verdict began "The check
it cited does not show this" and now begins "What it cited does not show this", because the page cannot
tell a check from a write, or nothing, among cites the producer has emptied. A correction's entry
numbers read "(entry #n in Compass's activity list)" on every number, where the page said "(#n in
Compass)" on the first and "(#n)" after. The live estimate's line adds that files written by shell
commands are not seen. `retiredWording` in `frontend/src/drift/legacy.test.helper.ts` projects the
first back for the shape and result differentials, `recordedNumbering` in
`frontend/src/drift/correction.differential.test.ts` projects the second for the correction text, and
the drift browser proof restates the second and the third in the recorded steer box and live estimate.
Every other word, the placeholders dropped and their order stay held to the recording.

2026-11-23, Is it on track? shows one progress answer and a link to the cited entries. The
full criterion rows, claims, limits, and earlier departures moved to the Evidence tab.
The route differential projects the wording of progress controls and refusals before
comparing the recorded answer. The mounted finding tests open Evidence before reading
the former result rows. Shape and level derivations keep their tokens and recorded
comparison cases. Terminal wording tests project the board's two new refusal spellings.

2026-11-23, the Goal card opens a saved goal and its done lines for reading. Edit goal opens
the fields. The provenance line uses the shared timestamp formatter. The Goal card's More
trigger, separate saved stamp and saved-word disclosure are retired. How goals work holds their
explanations, and the editor holds Clear and Discard everything. The Intent editor derivation and
annotation readers still compare the underlying drafts and stored fields. Mounted tests that
exercise the editor enter it first. Recorded answers are unchanged.

2026-11-23, the progress card and header withhold stale levels and keep any stored assessment
in charge of the answer. A live estimate cannot fill the slot left by an unlevelled assessment.
The terminal parity test projects those two board rules onto its recorded views. The terminal
fixtures and recorded golden answers remain intact. The Goal editor and read view share the
done-lines label, and the later-direction question reports the date of the message instead of
interpreting it. The mounted tests and browser stories use the revised wording.

The Intent card's redesign of 2026-10-19 departs from the recorded editor in four places, and nothing is
re-recorded. The draft marks' dashed "from your prompt" badge and its excerpt cue became one plain source line
beside the count, "From your prompt · first|latest|HH:MM · not saved." with the cap sentence the 2026-10-13
departure ruled ("Analyze reads at most the first 1,000 characters of any prompt.") and, for an excerpt, the
excerpt cue. The checklist's label reads "Expected outcome · up to 6 lines" where it read "Expected outcome
(optional)". Every character count reads "n / cap" where it read "n/cap". And the prompt menu's trigger is named
"Use your prompt". `intentEditorDeviations` in `frontend/e2e/support/intent-editor-deviations.mjs` projects the
first three onto the recorded editor; the browser proofs that read the retired badge or the old menu name now
read the source line and the new name.

The Goal field's layout and copy changed again on 2026-10-23 (owner request), and nothing is re-recorded. The
Intent heading's lede moved to a hint under the Goal box, beside the count, and reads "Write what should be
true when this session is done. Compass checks the session's work against it and never writes into the
session." The source line moved from beside the count to directly above the box, under any ended-goal note,
and says what the words are rather than where they were found: "Drafted from your first prompt · not saved"
(latest, or "the prompt you chose"), "Your edit of your first prompt · not saved", "From your /goal at 11:53 ·
not saved" or "· saved", "Found in your prompts at 23:11 · not saved", "You typed this · not saved" or "· saved
at 18:54", and "From your first prompt · saved". A cut /goal appends "· Shortened to fit 1,000 characters; Analyze
reads this shortened goal" (the box's own cap) and a cut prompt "· Shortened here; Analyze reads the whole
prompt". The cleared note no longer names the draft ("; the draft below is ..."): the source line directly
under it does. `intentEditorDeviations` projects the recorded badge onto the new source-line wording, and the cap sentence it
used to add is gone from that line, so the on-demand proof reads the line as the page draws it.

The Drift card header says "Analysis last run 14:03" where the retired page said "Analysis at 14:03"
(owner, 2026-10-19), because the old words read as a time inside the session. The analysis level's own line
no longer carries a time at all (2026-10-21): the header is the card's one read time. The `drift__level`
comparison in `frontend/src/drift/level.differential.test.ts` projects the recorded line to the page's form
before comparing, and every other field of the analysis level stays held to the recording, which is
untouched. The departure cards that replace "Model assessment" in the same change draw from the same
`result.ts` functions, which the `drift__result` comparison still holds unchanged. The first analysis
journey proof (`frontend/e2e/journey-budget.mjs`, run on demand) now finds the departure's account in
its card and its cited entries under What; each entry's recorded time moved behind Evidence. (Amended 2026-10-23: the result has no Evidence fold now; see [the design record](design-reading-a-session.md#amended-2026-10-23-owner-the-citations-are-the-source).)

## The ownership map

[The machine-readable inventory](../scripts/frontend-migration.json) maps each legacy script
part, visible surface, route, reader-state row and persisted browser key to its migration owner
and the proofs that hold it. One row has one owner. A shared helper was migrated before its
callers, rather than copied into each view. The shell owns the revision/value helpers that
Intent reads from the project renderer.

`python3 scripts/frontend_inventory.py` checks the map without importing the dashboard or reading
local session stores. Every row names a migration owner, a contract and oracles that exist inside the
checkout; a row that names a file that is gone refuses the map. The reader-state rows must match the
table in the reader-state inventory, and the storage rows must match the keys the React codec owns
(`frontend/src/storage/keys.ts`). The `parts` rows are the historical map of the twenty legacy parts
and are checked for form only, because their source was removed and is no longer a thing to derive coverage
from. Surface and route rows are a reviewed enumeration, not proof that a static scanner can discover
every workflow. Differential tests protect semantic contracts; they cannot certify native undo,
composition, open option lists or browser layout, which the browser proofs cover.

## One page

There is one renderer. A request or URL never selects it, and neither does an environment variable
or a stored setting. `server.py` refuses `--frontend`: the option existed only as the process-level
switch to the legacy page during the migration, and the parser has abbreviations off so
`--frontend react` is refused rather than read as the start of `--frontend-dev-manifest`. A build that
cannot load refuses before the socket is bound and never serves a stand-in, because a dashboard that
looks fine over a damaged installation would hide the damage. While the candidate was being built,
React was the opt-in page and any route it had not ported said so in the page, naming the later step
by what it brings, never by a tracker key, because that text ships in the page.

The served page and published build identity refer to the same document. Identity is derived from
deterministic content, independent of release versions and per-run capabilities, and keeps its
`react-` prefix (`react-dev-` under the contributor command). `/api/data` no longer publishes a
`frontend` field: nothing read it once there was one renderer, and the committed client-contract
fixtures were regenerated without it. The focus capability is injected at startup at an unambiguous
template position; it is never built into the tracked artifact.

## Build and development boundaries

React/TypeScript source lives outside the plugin. Pinned Node 26 and pnpm build a tracked Vite
artifact, so repository, tag, stable and source-archive installs work without Node. Core HTML is
self-contained and offline. Packaging decides whether the existing optional xterm assets remain
lazy same-origin files or become part of that HTML, with their size/startup cost measured. Fonts
and bundled modules retain their licenses and provenance. Canonical builds use Linux unless a
cross-platform probe establishes byte equality.

The Tailwind toolchain imports theme and utilities without Preflight, with the existing sheets in
the `legacy` layer. Its source boundary, scale reset and CSS ratchet are owned by
[the adoption record](design-shadcn-adoption.md#toolchain-layer). The packager includes
`components.json`, the entry stylesheet and vendored source in provenance, and ships the upstream
MIT text for copied shadcn code alongside bundled package licenses.

The shared Button owns the 46 button elements and the styling recipe used by ten plain anchors.
ActionButton keeps its caller props, focus registration and pending-store subscription. The Button
owns the ghost label, spinner and suppression of repeated pending activation. Tabs and switches keep
their explicit roles. See [the Button adoption](design-shadcn-adoption.md#button-layer).

In development Python owns the document and API origin. The explicitly enabled page imports
Vite modules and the React-refresh preamble from a validated loopback child. Strict ports,
an owned-child handshake and exact origin checks prevent accidentally loading a different local
process. Production exposes no HMR path. Build plugins and dependency scripts never receive
release push credentials; publication verifies the exact fresh or resumed target tree.

## Lint and format

Biome, pinned exactly, lints and formats `frontend/**/*.{ts,tsx,mts,mjs}`, the two root tool configs
and `biome.json`. `pnpm lint` runs `biome check` with warnings as errors, so one command covers rules
and formatting; `pnpm format` rewrites. CSS, HTML and the captured JSON fixtures are outside the file
set: the fixtures are byte-exact Python captures, and the previous linter never read the CSS or HTML.
Line width is 100, the same as ruff's.

These checks replaced `scripts/lint_embedded.py`, which syntax-checked the legacy page's JavaScript,
checked its CSS structure and its DOM ids, and ran as a step of the lint job. Its targets are gone, and
each thing it guarded has an owner now: Biome covers rules and formatting over the React sources and
scripts, `tsc` strict covers types, the unit suite covers behaviour, the hostile-literal parser proof
(`pnpm test:parser`) executes hostile JavaScript and CSS values in the built page, and `pnpm build:check`
fails when the tracked `react.html` differs from a clean rebuild of its sources. The lint job keeps its
name in the workflow because a branch ruleset may require that exact context; the frontend sources are
linted by the `frontend` job.

`biome.json` starts from no preset and enables, rule by rule, what the ESLint configuration it
replaced enforced: the JavaScript recommended set, typescript-eslint strict without type
information, the react-hooks rules and react-refresh. Biome's own recommended preset adds
accessibility and style policy that configuration never carried, so it stays off. Import organizing
is off for the same reason, and because CSS side-effect imports are order-sensitive.

After a Biome upgrade, probe one defect per rule class and confirm `pnpm lint` fails on it. The
React Compiler checks (set-state-in-effect, purity, refs, immutability, globals, static components,
error boundaries, `useMemo` returns, set-state-in-render) come from `nursery/useReactCompiler`,
which is experimental and can change between releases without a deprecation. The compiler reports
only on functions that look like components or hooks and return JSX.

Three kinds of difference were weighed and settled:

- **Stricter in Biome, so relaxed.** `noShadowRestrictedNames` rejects any global name, where ESLint
  rejects only a handful; `noUnsafeOptionalChaining` rejects a cast over an optional read, which a
  test uses on purpose; `useComponentExportOnlyModules` rejects unexported helper components, which
  react-refresh skips in `*.test.*` files. Each is off for test files only. `useErrorCause` does not
  require a catch parameter, matching ESLint's default.
- **No equivalent, accepted.** `no-dynamic-delete` (Biome's `noDelete` flags static keys instead,
  the opposite rule), `ban-ts-comment` for `@ts-nocheck` and undescribed `@ts-expect-error`
  (`@ts-ignore` is covered, and none is used), `triple-slash-reference`, `no-invalid-regexp` for
  string-built patterns, `no-useless-assignment`, empty or constructor-only classes, and unused
  trailing parameters in the `.mjs` scripts (`tsc` covers them in TypeScript). Biome also has one
  global set, so a browser-only global in a Node script is not rejected.
- **Not applicable.** The compiler's `config`, `gating`, `unsupported-syntax` and
  `incompatible-library` diagnostics: no compiler configuration is in use, and the build does not
  run the compiler.

A suppression carries its reason in the `biome-ignore` comment. Three exist: the timeline's context
read re-runs on the board revision without reading it, the terminal test harness exports nothing,
and one `hasOwnProperty.call` stays because `Object.hasOwn` would change the shipped page.

## Candidate packaging

The core page embeds compiled JavaScript and CSS as base64 data resources. These are packaged
bytes, not HTTP asset downloads. Encoding adds roughly a third to their size, which counts against
the HTML budget. It preserves comparison operators, regular expressions and tagged raw templates
without allowing their text to change the HTML parser's state. A global replacement of `<` would
break operators; replacing only script end tags would miss HTML comment and script parser states.
The browser tests must execute hostile literals, rather than infer safety from a string check.

The JavaScript resource ends with a fixed `sourceURL=compass-bundle.js` comment. Without
that short name, Chromium captured the full 1.1 MB data URL in callback source locations;
repeated production drift loads reached 8.3 GiB renderer RSS while the JavaScript heap
stayed below 65 MiB. The short name kept the same proof below 478 MiB. The callback-stack
check in `frontend/e2e/parser.test.mjs` bounds those names with a production-sized module.
The comment changes no fetch URL or executable bytes.

A data module has its own `import.meta.url`. The build must therefore refuse residual imports,
chunk-relative resource construction and unexpected emitted assets instead of silently resolving
them against that URL. API requests must use the document's Python origin; the typed client layer
must prove that boundary on the served page. Packaging smoke proves the embedded core and served
build identity. The page reads only that origin through the typed client. The existing framing policy
remains in force.

The three packaged Inter subsets and their ranges come from the canonical descriptors and WOFF2
payloads. The Inter license and source record ship with them. Bundled JavaScript has its own
full license inventory derived from actual compiler module ownership, not the list of development
dependencies. Missing ownership or licenses refuse packaging. Build provenance uses relative paths
and content hashes; release versions, machine paths, timestamps and per-run capabilities do not
enter the artifact.

The optional terminal remains a lazy same-origin exception. Its JavaScript and CSS total 495,775
raw bytes before embedding overhead, which every reader would otherwise download at first open.
There is no measured startup benefit to bundling it. Installed checks distinguish the React core's
offline launch from the existing terminal renderer's local asset and read-only stream checks;
they do not stand in for the React terminal's own browser proof, described under Sessions below.

Python verifies the selected document and license payload against packaged integrity metadata.
That detects missing, corrupt or stale build output. It does not authenticate a local actor who
replaces the artifact and its metadata together. A selected bad build fails before binding;
recovery commands remain available.

## Integrated development

The contributor command owns a Vite worker and the actual foreground Python launcher. Python
serves the document, APIs and SSE; Vite serves modules and hot refresh. Its startup ticket is
read once, and a fresh HMAC challenge binds both exact loopback origins, the worker PID and both
process generations. The shared secret stays in owned IPC and a private startup file, which the
supervisor removes after readiness. This prevents adopting an accidental listener; it does not
authenticate against another process able to read the same user's private files.

Vite's built-in host, CORS, token and filesystem settings do not establish the whole boundary.
They accept extra loopback authorities, and the measured source-directory symlink test escaped
the configured filesystem allowlist. Admission therefore checks exact raw Host/Origin headers
and canonical filesystem paths before Vite dispatch. An unbound public WebSocket dispatcher
receives only admitted upgrades. HMR retains Vite's token check; its token-free ping protocol
still passes the same exact host, origin and path admission.
Python keeps its own origin, framing and capability checks; its routes never proxy through Vite.

All harness and platform data-location inputs point inside the owned scratch tree, and Python
checks the actual resolved collector candidates before starting. Windows retains only the system
directory inputs its socket loader requires. Model calls, quota fetching and native actions are
disabled. Normal development exposes no focus capability; a separate inert fixture verifies
capability transport and refusal without claiming a terminal was raised.

Hot refresh preserves the document's development identity. Explicit Python restart waits for the
old child to close, repeats the worker admission and changes the backend generation and build.
The contributor reloads for that instance. Worker failure stops Python too; interruption, EOF and
failed startup clean only captured children and owned files. Production uses its committed page
and content identity, with no development modules or HMR endpoint.

## Typed client and store

The React data layer lives in `frontend/src/{api,store,transport,storage}` and owns every request,
timer, event stream and browser-storage key the page uses. Components subscribe to one external
immutable store and never fetch, poll, open a stream or touch `localStorage` themselves. A runtime
owner starts and disposes those resources explicitly. It is idempotent under StrictMode and HMR
replacement, aborts only requests it started, closes only streams it opened, and holds the
pending-action registry and the one per-document storage instance for as long as it lives.

The legacy source won wherever a prose description disagreed with it, because the port had to stay
compatible with the page a reader could roll back to; the recorded answers keep that outcome. Measured
differences from the first written port map, all resolved toward the legacy code: the guardrail cap kept the first fifty valid rules on read and the last fifty on add (the owner's 2026-11-12 departure above replaces eviction on add with refusal);
the twelve-hold select deferral resets only when a deferred commit is waiting, never past the cap;
the usage load counts an empty-key entry against its 200 before dropping it; and a real navigation
does not release the leader lease, because the stream reports closed before `pagehide` fires.
The refresh controller, election and revision logic were checked differentially against the real
legacy files over thousands of random schedules with no divergence, before the legacy page was removed.

Rules the layer keeps that a green suite does not enforce on its own:

- An action is sent once. A POST is never retried, a second focus press while one is in flight is
  answered locally as throttled, and an empty harness, session or capability sends nothing.
- A refusal, an outage and an unreadable body stay distinct from an empty healthy board, and the
  last accepted data survives a failed read.
- The exact harness and session pair is the identity of a request. The compatibility key
  (`sid`, falling back to the display session) names storage entries only.
- A read of any storage family writes nothing, so a mount or poll cannot trim or rewrite a value
  an earlier build wrote and would still accept.

The fixtures under `frontend/test/fixtures/client-contract/` are captured from the real
application and HTTP server with models, quota fetching and native actions off, and a guard counts
that none ran. `python3 scripts/regen_client_fixtures.py` rewrites them and `--check` fails when
the server's answer has drifted. The Python suite regenerates every file and compares bytes, and
the TypeScript suite replays each recorded request and classification, so a backend change breaks
both sides. The standard library's error pages vary by Python version, so an error page is recorded
as its status and the markers it must contain rather than as raw text, and the stream heartbeat is
cut at its first frame so its bytes do not depend on reader speed. Routes that need a model, a
native action or a per-run value are listed with their reason in the index instead of being
written by hand.

Storage conformance holds the codec to what the legacy page did with its storage, in both directions for
all twelve recorded families (the codec owns eleven since 2026-10-23: the live monitor's key is retired, and
[held to recorded answers](#held-to-recorded-answers) says so). The legacy page ran in Chromium against the real backend when the answers were
recorded, and the proof now hands the real codec a blank same-origin page and applies each recorded
change to it, so the codec reads exactly what that page wrote and every codec write is checked against
what the legacy page did with it. A direction is labelled by what exercised it: the page's own UI,
passive page behaviour, a legacy function run in the page when no reachable control exists without a
model or credential path, or a codec-level check (`recorded-ui`, `recorded-passive`,
`recorded-function` and `codec-level` in the receipt it prints). The receipt counts each kind and does
not fold them into one total.

## React shell, routes and controls

Deviation (DEC-27, 2026-10-12): Sessions precedes Projects in the primary tab order. The
shell proof normalizes that recorded array swap and still compares every route, label and origin.

The shell is a React page, not a layer over the legacy one. One tree holds the page and
five live regions as siblings, and the regions are never inside the subtree a route replaces, because
a node that arrives carrying its text is the one a reader's software skips. Announcements are
written once per standing key, forgotten when the pending action that caused them ends so the next
press is spoken again, and counted under StrictMode so a double effect cannot repeat one.

Routes keep the released fragment grammar exactly. The router was checked against the real legacy
parser over hundreds of generated fragments, and a browser test compares the canonical hash, document
title, current navigation item, breadcrumb, history depth after Back, reload and Escape for every route
contract with what the legacy page did. A bare or malformed
fragment lands on the Sessions view, a retired held-to alias opens its exact session, and an
unknown `from` is dropped. `?all=1` is the only query that widens data, and the retired `next` query
is never read by the page.

Absences are stated. Before the first payload the page says it is waiting, a refresh failure shows
nothing at one failure and a notice naming the retry interval at two consecutive failures, a newer
server build asks for a reload, and no view prints a count it has not measured. Two deliberate
differences from the legacy page: the header says "Reading your sessions" before the first
payload, or "Waiting for the first board." once that read has failed, where legacy printed zeros
that read as a measured empty board, and Retry uses `aria-disabled` instead of `disabled` so
keyboard focus survives its own removal.

A POST refused because a loopback tunnel's local port differs from the listening port shows the
fixed same-port instruction in a shell notice. It survives refresh and route changes; the
[reader-state record](design-reader-state.md) owns its lifetime. The API client recognizes only
403 with the closed `tunnel-port-mismatch` reason and never renders arbitrary error-body text. A
POST refused with the closed `loopback-only` reason, which a board read through a login proxy or a
`--host` bind receives for actions only a reader on the Compass computer may run, shows a second
fixed notice the same way and with the same lifetime.

Copy briefing announces why it cannot copy (the project is no longer in the payload) instead of blaming
the clipboard. The control that copies a session link, the project briefing, the "Attention updated"
announcement and the notification control are each built in the step that owns the surface they sit on.

Shared controls keep reader state the redraw would otherwise discard. A keyed focus lane restores
the same control or a named fallback without scrolling an offscreen one, a field memory keeps an
unsaved draft, caret, undo and composition across live updates, and an open Base UI Select holds the
background board paint for at most twelve consecutive attempts and catches up once when the popup closes. React retains its value and open state through manual refresh and paints past the cap.
Disclosures keep their node and derive open state from the subscribed keyed store, hold background
commits for 220 ms around the 200 ms motion, and skip the hold under reduced motion. The
[reader-state record](design-reader-state.md#disclosure-write-precedence) owns write precedence,
independent grouping, native fragment revelation and popover dismissal. The Base UI popup exposes listbox and option roles, so Chromium now inspects the open list, its position, keyboard choice and close paths directly.

## Sessions, session detail, the timeline and the terminal

Deviations (DEC-27, 2026-10-12): Sessions precedes Projects in primary navigation and retains
its landing route. Every goal cell, including saved words, opens the session with the existing
Intent focus rule. The header keeps its orientation and shared how-to on checked and unchecked
boards; the row-splitting and goal-source sentences move intact into that popover. Exact requests
and reported blocks move to Attention, while the two active/working counters and all row facts
stay. Assignment labels on Sessions and session detail become Current task, and the Sessions
command-surface eyebrow goes. The single-column header places the title, orientation, optional
unchecked clause and how-to in reading order. The disclosure chrome reference replaces the two
retired triggers with the measured row-filling how-to; its fonts, inks and borders remain unchanged. Recorded-side
normalizers account for labels and counter placement; the proof asserts the first-step controls
and counts one click on each of four active/recent, saved/drafted fixtures. Goldens stay unchanged.

Deviation (2026-10-20): ACTIVE NOW counts the cards listed under Active now, which include a
session holding recorded drift. The legacy count left drift out, so a browser walk read
"ACTIVE NOW 0" above a listed drift card. WORKING is unchanged and still never counts an idle
session with drift. The recorded side of `sessions.differential.test.tsx` sets that one count to its
own active group's rows; every other fact still compares.

The observed model that Sessions, the header counts and session detail all stand on is a full port of
the legacy `next-observed.js`, checked by executing the real legacy file next to it over hundreds of
generated payloads with no difference, and by mutants that show the comparison can fail. The header
counts and the rows come from the same collection, never an authored number. The Sessions screen and
the detail page were compared the same way against the real legacy views over about a thousand seeds,
then in one Chromium against the same board: group membership and order, row text, absence sentences
and the one-step link to each session. A harness whose store could not be read is named, which the
legacy page does not do. A question answer posts one numeric `index`, only a confirmed answer retires
the question, and a second press while one is in flight sends nothing.

The timeline filter keeps `active`, `all` and `decisions` per project and session in the existing
graph-mode storage key, with the caller's choice over the stored one over the default, and the old
empty-scope key dropped. The terminal stays lazy, local and offline: nothing loads before the press,
then exactly the two vendored xterm assets. It is output-only in the strongest sense the legacy page
allows, since the legacy page sends no client frame at all and the server revokes a socket that sends
one, so the browser proof asserts zero client frames while typing, pasting and pressing keys. Its
lifetime follows the exact harness and session, so leaving the route and returning keeps the retained
screen and StrictMode opens one socket. Follow is measured against the live position, not the scroll
maximum, because the legacy page's own textarea rule makes xterm's helper element 44 px tall.

The timeline and the terminal are mounted in the project view's Decisions and Console tabs.

Deviations (DEC-27, 2026-10-11): Sessions rows no longer offer Copy ID; session headers
no longer offer Copy ID, Copy link or Copy command, and departure rows no longer offer Copy
command. The header's resume absence and explanation go with that control. Terminal raise and
its limits remain on blocked sessions; the unblocked absence and Why are retired from the recorded
side. An unblocked header now follows the panel, before activity, with its evidence intact. Resume commands remain on Attention, the waiting panel and the project rail;
Steer back still copies a correction. The unused absolute-session-link builder is retired.
Recorded-side normalizers remove just these controls and the resume explanation; the current
page still has to assert their absence. The fixture recordings are unchanged.

## The Intent log and the Intent panel

The Intent log (`#n=intent`) and the panel on the session page (the goal and expected-outcome editor,
the prompt menu, later directions, Keep, discard and the live monitor switch) are ports of the legacy
`next-intent.js` and the editor half of `next-cockpit.js`. Every pure function was checked by running the
legacy function next to its TypeScript twin over generated inputs, with mutants that show the comparison
can fail; the differential caught one real divergence (a chosen prompt kept past a store that was
switched off). A browser proof serves one board to the legacy page and the React page in one Chromium and
compares the log and each editor state.

The editors are native. A revision announced over the real stream, a poll, StrictMode and an IME
composition leave the node, text, caret, selection and native undo where they were; the proof types, moves
the caret, composes through the debugger protocol and lets revisions land. Unsaved text survives leaving
the route and returning, but the node and its undo history do not, because the Intent view unmounts; that
limit is stated rather than hidden. Nothing is sent by a mount, StrictMode, a poll or a route change, a
save is one POST and never retried, and a save in flight when the reader navigates away is sent once.

What the Analyze step builds on is exported from `frontend/src/intent`: `DirectionQuestion` (Keep settles
through the annotation route until a reading is supplied), `openPendingDirection` for Update intent
instead (one direction read, nothing saved), `intentForReading`, the live monitor switch and the shared
reading-feedback lane. The per-entry Add to my intent buttons of the legacy activity list are drawn by the
Drift step's numbered activity list.

Deviations (owner, 2026-10-12): prompt, stage and direction choices now use shadcn Base UI Select. The prompt
later became a button that opens a list in a popover (2026-10-21), which is why its trigger is a button and not a
combobox, and its popup is `data-slot=popover-content`.
The prompt opens immediately, shows "Loading your prompts" as a disabled item while fetching,
and keeps that popup open for choices or a stated absence for an empty read or a failed read after an empty or failed
read. The trigger stays "Use your prompt" at rest and carries `aria-busy` during the request.
Beside a saved typed goal its face reads "Replace with your prompt" (2026-10-20), because "Use your
prompt" beside "Typed · saved" read as the goal's source; its accessible name stays "Use your prompt".
Its width is 18rem on wide screens and the remaining label-row width on narrow screens. The Goal label and trigger retain one row on narrow screens, preserving the first-view positions of Analyze, results, direction questions and Steer back. The popup drops
below the trigger, scrolls without shifting the page, and clamps each titled item to two lines.
Escape closes only the popup before any disclosure or route dismissal. A choice fills a pending
adoption and saves nothing. The request still runs once per opening, never on a poll or mount.

Direction action feedback now stays beside the exact control pressed, including
activity-row Add and Update intent instead. It is held across polls until the next press or an intent edit, including the pending line,
announced through the existing persistent polite region, and keeps focus at a
failed action. The two source refusal tokens have separate page-owned sentences;
no failed Goal adoption focuses the Goal box. The prompt menu shows newest choices
first and states an unfinished search beside the list. These repairs are covered
by `IntentDirections.test.tsx`, `PromptSelect.test.tsx` and
`IntentDirections.stories.tsx`, including the phone pending-line layout. No
recorded golden answer was regenerated.

`PromptSelect.test.tsx` covers same-popup loading, arrival, absence and dismissal.
`intent-parity.mjs` checks first-frame opening and stable widths at 1280, 375 and 320 px, with
`auto-prompt-width` and `wide-select` mutations. The four select rows in
`field-chrome-reference.json` now name trigger buttons: two prompt identities, workflow stage
and later direction. They record flex display and inline chevron padding explicitly, while
retaining border, ink, font and the 288 px desktop prompt width. Other field rows are unchanged.
The Button chrome sweep excludes these triggers because the field sweep owns them.

The StageConditions mounted differential projects a trigger and its portalled options onto the
recorded choice inventory, including effective disabled state inherited from a disabled root.
That text comparison forces the real popups open to enumerate unavailable choices too; the
interaction tests separately open enabled choices by gesture. The editor comparison retires its
native option-DOM column and excludes the new trigger from ordinary action buttons; the popup's
role proof checks offered prompt labels, order and pending adoption. The Console comparison projects the selected native option onto the controlled value and disabled trigger; its Save, Rearm and Remove proof chooses real options by role. The mounted stage differential still compares every offered value and disabled state across 80 boards. No golden file changes.

The controls proof measures popup node, position, value and options across held polls, and keeps
it open across manual refresh and the twelve-poll cap. The fluidity driver measures a nonempty
chosen prompt and open popup over thirteen fallback polls, separately from native editor focus
and undo. A synthetic transcript for its current session supplies the real prompt endpoint;
cohort rows retain the baseline shape. Removing the native prompt-wrapper rule lowers hand-written CSS by 100 bytes to 123,040; its coverage key is retired with the rule.

DEC-27 trims the first view: one optional outcome line, its Add and Remove controls after use,
Undo after a goal edit or prompt choice, and six groups in the session-scoped More disclosure. Saved reads-from and
Clear move there with Live monitor, Discard everything, Delegated work, Pause model calls and
neutral later-direction state. The idle monitor explanation and editor hint move with their owners.
The count-only Direction summary draws no text, so every Keep requires the whole-text opening
press before settlement. Activity Add stays mounted and becomes visible on hover or focus.
Below 1101 px the panel precedes the activity in one column; from 1101 px the activity reads on the left
and the panel on the right, level at the top (owner request, 2026-10-12). The unblocked header moves into
the activity area.
The owner reversed that on 2026-10-19: the page is one column at every width, More is retired, and
each of its parts has a new home in the Intent card, the Drift card or the "What is sent" popover
([the inventory](design-reading-a-session.md#where-everything-in-more-went)).
From 761 px the Intent section is a card like the Drift card, 24 px above it, and its text fields show
three lines; at 760 px and below the earlier compact spacing and one-line fields stay so the goal and the
primary control remain in the 375 by 667 first view. The field chrome reference table records the card's
background, border, radius and padding for the wide Intent panel; nothing else in it changes.
The ended-session note appears beside the Goal field before typing. Claude's idle session without
 an observed stop is analyzed up to its last recorded entry since 2026-10-20, so it carries no
refusal; the route projection maps the retired page's refusal sentence to the line every harness
gets for an idle row. Recorded-side projections adapt those placements and
controls; field values, evidence and requests remain asserted.
The idle drafted panel has a 90-word ceiling outside field values and closed bodies; the browser
first-view proof checks the viewport, the control set, a one-button mutation and the limit paths.
The CSS proof projects the relocated control identities on the reference side. More uses the
existing tier-2 chrome and a 49.266 px natural width, with the same font-metric allowance as other
summaries. Closed More bodies may be hidden; opened widths retain their recorded checks. At wide
viewports, nudges keep 16 px margins and reading jobs and consent keep their 33.75 rem cap against
the wider row. The relocated subtitle uses the 15 px prose step. No recording under
`frontend/test/golden/` is edited.

DEC-27 replaces What analysis does with the keyed How Intent and drift works popover beside
the Intent heading. Its three steps explain the goal, Analyze and the correction. Its limit line
uses the shared work and steering harness lists and the board's reading route, including a
missing reader's reason; it kept the promise that Compass never writes into sessions until 2026-12-30.
The shared Popover proof covers click, keyboard, Escape, outside press, focus return and 320 px.
No browser storage or first-visit marker is added. The old disclosure is removed only from the
recorded-side Drift snapshot; the remaining limits and privacy disclosures are still compared.

On 2026-12-30 five lines stopped saying that Compass never writes into a session, because the
[goal check](design-reading-a-session.md#amended-2026-12-29-owner-a-goal-check-with-permission) does so
with permission. The hint under the Goal box, the how-to's limit line and the sample's goal note now say
that, on its own, Compass sends the goal to the agent only with the goal check on. "On its own" has to
stay, because the goal has other ways in. An agent that runs the `goal`, `drift`, `monitor on` or
`sessions` action, asked to or not, can read a goal in what it prints, and `sessions` prints other
sessions' goals too. A person can also paste a correction or the goal check card's message. Nor do the
lines say the goal check is the only write: the opt-in Work map summary, which uses the plan's own goal,
is another. The line under a departure says Compass never sends a
departure to the agent on its own, and Steer back says it never sends the correction itself. Nothing is
re-recorded: the page tests ask for the new words, and `journey-budget.mjs` and `popover-continuity.mjs`
were edited to match but not run.

## The Drift card, Analyze and Steer back

A missing passing check alone leaves a live estimate at Not checked yet. The card offers
Check progress. A last turn that fell short while the session waits asks the reader to
continue it. When the only evidence for a consistent goal is the agent's messages and
that alone costs the reading its level, the card says so. Without recorded checks the
card and rows suggest naming a recorded result. The evidence verdict leaves advice to
those steps.

The Drift section of the session page (the live and analysis levels, the reading card, Analyze and its
consent, the result, Cancel, Steer back and the departures raised while the reader was away) and the
numbered activity list it cites are ports of the drift half of `next-cockpit.js`. The pure parts (the
reading shape contract, result wording, route and refusal ranking, level, correction arithmetic, the
numbered list) were run next to the lifted legacy source over hundreds of generated cases each; the flip
ledger and job cues are covered by behaviour tests. One browser proof serves a scripted board to the legacy
page and the React page and compares the whole card in every state: no reading, pending, withheld,
completed, failed, cancelling, superseded, a gap and the lane off.

Only an explicit press after consent starts a reading. Mounting, StrictMode, a poll, a reconnect, a route
change, hover, focus and a key press send nothing, and every POST is one attempt that is never retried. One
exception is stated rather than hidden: a Steer back box the reader opened and left unedited composes again,
once, when the record it was composed from changes. That is a deterministic server read of the correction the
reader asked for, never a model call; a closed box and an edited one send nothing. A press sends what the card
it was made on showed: the receiver, both destinations, the model and the revision floor as drawn. Where the
board has moved since (a card can be held while a board arrives), nothing is sent and the card says why: a
changed destination or reader, or the revision sentence. A server refusal of a changed destination answers
with the stated reason and sends nothing more. A refusal on an adopted prompt is drawn from the shared request lane the Keep
action writes. Steer back composes an editable correction (2000 code points) that is only ever copied, never
written to the session; the proof drives typing, caret, selection and native undo through board ticks, IME
composition through the debugger protocol, a paste over the cap, and a pointer held through the click.

Deviation (2026-10-20): the line saying what put Steer back on offer names a departure by its first cited
entry, the one its result row and its reason line name. The legacy line took the latest of all its citations,
so one card read "Departs; evidence #3" beside "Departure evidence at #4". A failed check
without a departure draws no line at all (amended 2026-10-21): the card offers Steer back only with a
departure, so the wording that stood here, "A check the agent ran failed", was unreachable and went with its
branch. `correction.differential.test.ts` gives the recorded side the same first citation, still asks it for
the failed-check line because its answers are keyed by call order, and compares only a departure's.

Deviation (2026-10-21): the card is drawn one state at a time, where the retired page drew every control
in every state. Pause model calls and the Live monitor sit behind Drift settings, the stale notice is a line
in the card's header beside a re-run control that stays there from the first reading on, a run over a
reading keeps that reading in view dimmed, the one-time notice collapses under What is sent when its
analysis ends, the verdict sentence replaces the result's own heading, Steer back is offered only with a
departure, and Where the work went moved under What the analysis read (the delegated-work limit left the card on the same day). No pure
function changed, so the differential tests and the recorded answers are as they were; the
[design record](design-reading-a-session.md#amended-2026-10-21-the-drift-card-has-one-state-at-a-time) owns
each ruling and what was rejected.

Deviation (2026-10-21): an unsettled line says why in view, a claims row quotes its claim, and a claim
alone draws no line beside Steer back
([the amendment](design-reading-a-session.md#amended-2026-10-21-the-record-settles-a-line)). `resultStatus`
and `claimStatus` keep the retired page's words, so `result.differential.test.ts` is unchanged: the quiet
row draws `Can't tell · <line>` and its reason, and `What the agent claimed · "<claim>"` with the claim's
tail, from `cantTellReason` and `claimHeading`, new functions the recording has no answer for. The retired
page's `Claim to check at #n · age` is the one trigger answer that departs: `correction.differential.test.ts`
asks the recorded side with the claim taken out of the offer, and every other trigger is still held to it.
The page also lets a written path carry a departure stored as `recorded-write`, which `checkSupports` takes
as a flag, and a passing command carry one stored as `recorded-command`, a second flag of the same kind; the
recorded checks and every recorded answer for a row stored without either are unchanged. Golden files are
unchanged.

Deviations, each recorded rather than hidden. The card, the numbered list and the departures hold the last
board they drew while the reader is in the correction box (untouched or edited), composing, or holding a
pointer on a control they left it for, and say "Updates are paused" instead of the legacy whole-page queue,
because the shell's display gate is wired to open selects. The box keeps its node, caret, selection and undo
for as long as it holds focus; a stale mark that moves it after the reader leaves it remounts the box, and the
words survive but native undo does not. A failed read of the project's observed record says "could not be
read" where the legacy page, which reads only the focused session's record, says "not read yet": the Intent
panel here reads both, and neither sentence is an empty record. Dismissal has no legacy web surface (nothing in
the web assets calls the dismiss route), so none was built.

Two departures from the recorded answers, 2026-10-13. The coverage line's adopted-source sentence said
"Analyze read up to 1,000 characters" for every adopted source whatever the prompt's length, so it read as
a limit that had bitten. The cap is real (a reading takes the head of a prompt's words) and the sentence now
says only that: "Analyze reads at most the first 1,000 characters of any prompt." `result.differential.test.ts`
swaps the retired sentence for the new one before comparing, and no other recorded text changes. And a
reading that cites an entry the page holds none for, while older entries remain to load, adds one sentence
naming the count and pointing at Show more. The criterion carries that count as `unloaded`; the retired page
had no such field, so both differentials drop it before a recorded answer's key is computed
(`withoutKey` in `legacy.test.helper.ts`). The page still loads no record page by itself
([reader state](design-reader-state.md#the-inventory)).

One more departure, 2026-10-22. The shape carries `goalVerdict`, Compass's test of the harness's goal-met verdict
(`reading.goal_verdict`), which the retired page never had, so `shape.differential.test.ts` and
`result.differential.test.ts` drop it with `withoutKey` as they drop `unloaded`. No recorded answer changes.

One more, 2026-10-27. The shape carries `ci`, what an Analyze press read of the bound pull request's CI checks
from GitHub (`reading.ci`, stored beside `criteria`), which the retired page never had, so the same two files drop
it with `withoutKey`. The card says where the checks came from and when under the goal verdict note
(`CiReadNote.tsx`), and the "What is sent" disclosure carries the page's switch for the read. The page rebuilds the
checks as entries from the stored record (`ciEntries`) and reads a reading's citations against them beside the
session's own, so a line that rests on a counting pass holds and one that rests on a pending check or a moved head
is refused, as `reading_rules.check_supports` refuses it. They join no list and no numbering. Both are held by the
`Drift/Pull request CI read` stories. No recorded answer changes.

Departures the drift proof restates, 2026-10-21, with the recording unchanged. The retired page printed
"N of M left today" under each reading; commit 4f6512bb removed that line, and under the cap the page prints no
budget (`ReadingResult.test.tsx`). `session-deviations.mjs` retracts the sentence from the recorded side of the
drift card, and only where the count is under the cap. Commit 4f6512bb also reworked the card's mark ("Not
accurate?" became "Mark as inaccurate"), "What the analysis read", and the send disclosure, which the page now
draws under "What is sent" (`DriftReadability.test.tsx`). The steps that show those wordings (a stored result, a
marked result, a superseded reading, new work, a later direction and Steer back) still compare every other key
of the recorded card and skip its text and buttons; each asserts the page's own words, and the vitest files and
the Drift stories hold the states. The activity panel labels an agent message "said" beside its speaker
(`WorkListView.test.tsx`), so the new-work state skips the panel and asserts its count line. With annotations
off the server still publishes the session's observed record (only the analysis levels are gated in
`focused_context.py`), so the page reads it: a read record with no entry naming the session, where the retired page
said the record had not been read. That sentence and the meta line's entry count are restated for that state
alone, and the step asserts the page's sentence.

DEC-27 row 3 removes Analyze again from a current result; the count, disclosure and cap stay.
A stale result keeps one run control in its reason callout, and a direction question replaces it.
Finding buttons jump by stored fact id to the current activity rows, reveal cited rows outside
the display bound, label them with the finding's stored words and current numbers, and focus
the first. Each button names its constraint and stored clause; Enter and Space both activate it.
A selection is discarded when its session, reading or resolved citations disappear, so returning
cannot restore its marks. After a keyboard-started analysis finishes, the current result heading
inherits the running title's focus key. Reduced motion scrolls instantly. The drift proof compares
retained content against unchanged recordings with the new jump buttons removed from its comparison snapshot and
the obsolete current-result run button removed from the recorded side. Dedicated assertions
cover every added button, missing citations, renumbering, focus, scrolling and zero non-GET requests
or launches, including while ordinary GET polling continues.

### The redesign pass (2026-10-20)

Decisions taken while bringing the page in line with the redesign mockup, each with what it replaced.

- Steer back is the primary press whenever a departure stands, including on a session waiting for the
  reader. The earlier rule kept it secondary there so the awaited answer came first (the Blocked
  Session story pinned it); the owner ruled that Steer back leads. Update intent instead sits left of it,
  dashed and sized to its text.
- The shell sets a 44px minimum size on every link in `#app`. On a citation that stretched each
  bullet's line height and the gap between numbers, so citations opt out with `min-h-0 min-w-0`. An
  arbitrary `[min-inline-size:0]` utility was tried first and did not take effect in the built
  sheet, while the physical-property utilities did.
- Entry numbers in Compass's own sentences are citation links through one component (`CitedText`),
  applied only to text Compass wrote. Applying it to a model's words would link "PRs #9325". The
  Intent card's own `#n` source labels stay text: a link inside a form label would take clicks meant for
  the field.
- The citation card uses Base UI's preview card. Storybook's dependency pre-bundle list needs
  `@base-ui/react/preview-card` named, because the card imports a CommonJS shim the bundler does not
  discover on its own, and every story that imports it fails without the entry.
- The Drift card now precedes What the session has done, so the sample tour's numbered marks were
  reordered to match, and a popover at the foot of the page is drawn above its control when there is no
  room below, which a story asserts either way.

### The first analysis click budget

[DEC-27](design-reading-a-session.md#dec-27-the-first-view-of-a-session-is-the-goal-analyze-drift-and-the-result)
holds the path from a Sessions row's goal link to a stored analysis to these ceilings.
`frontend/e2e/journey-budget.mjs`, run by `pnpm test:journey:browser`, observes trusted
browser activations. A pointer press or Enter activation of a control or link counts once,
including clicking into the goal box. Typing, focus moves and waiting for the background job
do not count. The how-to is opened and closed outside the counted path.

| Fixture | Counted path | Click ceiling |
| -- | -- | -- |
| Accept the first-prompt draft, with no later direction | Row goal link, Analyze drift, Allow and analyze | 3 |
| Accept the draft, with two later directions | Row goal link, Keep my intent twice, Allow and analyze | 4 |
| Type over a draft on a running session | Row goal link to Intent heading, goal box, Save intent, Analyze drift, Allow and analyze | 5 |
| Type with no draft on a running session | Row goal link into the box, Save intent, Analyze drift, Allow and analyze | 4 |

Both draft paths run for a running session, an ended session and a Claude turn-stop with its
last turn recorded. The first Keep draws every direction whole and saves nothing; the second
settles them and opens consent. Neither draft path presses Save intent. A typed save sets the
goal's baseline to now, leaving no later direction at that moment.

Each fixture has a fresh browser context and no Allow for the route's receiver, its words
destination or its tool-output destination. The synthetic Intent backend performs saves and
prompt adoption; the Drift script supplies the model job and stored assessment without calling
a model. Completion requires the level, findings and cited evidence with recorded times to be
read in place without another activation. A goal-only result draws no level and reads "Can't tell" unless the goal departs ("Not enough recorded yet" is the live estimate's word, not a result's).
The nondeparture fixture keeps the same three-click ceiling and reads the cited entry in
Session activity without another press; a departure is not required to qualify as a result.

Two refusal fixtures also remain on the path: a goal typed on an ended session states before
typing that what they save now is kept but will not be checked against, then says "saved after this session ended"
with no result; idle without a recorded stop keeps Analyze inert and shows its refusal sentence.
Their attempted paths cost four and two activations respectively, without a model request.

The proof runs in development and `COMPASS_E2E_BUNDLE=production` modes, packaging only
its worktree scratch copy. `JOURNEY_MUTATION=confirm-step` adds a confirmation before Allow;
it must fail the three-click draft ceiling at four clicks. Production shard a carries the
proof once, with shard membership pinned by `test_frontend_quality_gate.py`.

The other end of the journey, from a stored reading to a copied correction, is held by a unit
test in the pre-PR suite, `frontend/src/drift/CopiedCorrectionPresses.test.tsx`. It starts on the
Sessions list and counts activations the same way: the row's goal link, Steer back, Copy, three
in all, with no model request and no post besides composing the correction and recording the
copy. Making Copy need a second press fails it on the clipboard assertion.

## Project views, steering and the Console

Deviations (2026-10-12): The recovery strip uses Where this project stands, Current task,
Running now, Needs you, Latest result and Latest instruction. Its source and absence labels say
instruction rather than goal; the session's own words remain intact. The steering bar is
Your note (this tab only), shortened to stay on one line at 375 px. Its explanatory sentence
is unchanged. The authority gloss is conditional on a first-officer
session or an enabled stage source, and Workflow stage conditions becomes Stage alerts with
its enabled-source gate retained. Needs you still names a waiting session above the tabs.
Task evidence uses Evidence · task source and Task evidence not published; the workflow
continuation says FO CONTINUES · Continue current task. Instruction sources say latest
instruction. Missing child tasks and sources say task unavailable and task source unavailable
in the recovery and Decisions render layers, while internal sentinels and published values
stay intact. Observed-model comparisons rename only the derived instruction-source fields;
the Console proof normalises the recorded contributor region while preserving published values.
Member rows request the Sessions goal link's Intent focus in one click. Project parity changes
only the recorded labels and conditional gloss; chrome references retain measured styles and
note the renamed instruction surface. The shorter task-source disclosure measures 173.969 px
at both 1280 and 375 px, replacing the recorded 227.891 px text width; its styles and row
filling are unchanged. The no-workflow fixture rejects old labels and counts
member clicks. Goldens stay unchanged.

The Projects list and history, project detail with its workflow plans, the scope tree and switcher, the
recovery briefing, the human-context notes, Now and Course, the workstream panel, the steering bar, local
and workflow-stage tripwires, the Decisions timeline with its lanes and the Console operating rail
(delegation, waiting, capacity as the project page draws them) are ports of the project half of the legacy
page. The pure functions were run next to the legacy source, the whole legacy page loaded in one `vm`
for the project model, over hundreds to thousands of generated boards each, with sensitivity mutants and
non-vacuity floors so a green run cannot be an empty comparison. Two browser proofs serve one board to the
legacy page and the React page in one Chromium: the project views over the list and every project state
(no sessions, stale focus, a failed read, no plan, ended without an end stamp, hostile text), and the
steering, tripwire, Decisions and Console surfaces over a real backend, including the retained terminal.

Drafts and notes are native editors keyed by the exact project or session: text, caret, selection and
native undo survive board revisions, tab changes and a route away and back, and are never reused for
another project, which is the defect the Intent step found. Tripwires and steering text are browser
preferences. They are never sent to a session and the surfaces say they are not enforcement. A stage
condition saves through one explicit POST with the shared 15 second bound, never retried, and a lost or
non-JSON answer says "Could not save the stage condition." The workstream observes the board from the
first payload (the shell starts it) and keeps the legacy collapse key without adopting the old
unnamespaced one; a missing window reads "since this tab opened", never zero.

Deviations, each recorded rather than hidden: Add human context is not offered at a focused session (the
legacy page offered a button that opened an editor nothing drew); the recovery strip, Now and Course build
delegation lanes from the project-scope assignments, where the legacy page read a cache the Decisions tab
happened to seed, while the Decisions tab builds them from the selected scope's own context read, a
focused session's when one is selected, as the legacy page does; a
non-record member of the hierarchy is skipped where legacy throws; the tripwire box takes focus when it
opens and gives it back to its button, and an Enter that commits an IME composition adds no rule; a usage
entry with no harness name states the absence where legacy throws; disclosures use the shared accordion;
panels are plain sections inside the shell's tab panel. Not ported because nothing in the legacy source
calls them: `nextCockpitNowState`, `ActiveDelegation`, `NeedsYou`, `SystemDetails`, `TaskSubject`,
`MemoFields`, `ProjectStatus`, `RecoveryOutcome` and `nextProjectWorkstream`.

## Attention, notifications, capacity and the consent controls

Deviation (DEC-27, 2026-10-12): Exact requests and reported blocks move here from Sessions,
with their wording, figures and notes unchanged. Mounted and browser assertions check them
beside the existing Attention evidence; the recorded queues and notification comparisons remain.

The Attention view (exact-owner asks and checkpoints, gates, risks, outcomes and coverage), the
notification control and owner, the capacity strip, the usage consent and the observer-model consent
controls are ports of `next-attention.js`, `next-notify.js`, `next-capacity.js` and the Console observer
parts of `next-cockpit.js`. The models and text builders were run next to the legacy source over
hundreds to thousands of generated boards, the owner in lockstep over 300 sequences, and two browser
proofs compare the rendered pages in one Chromium and use a scripted `Notification` API: nothing here
ever creates a native notification.

Consent is a press and nothing else. The quota parameter rides `/api/data` only after an explicit yes
answered on this origin and stops when it is turned off; unanswered and declined send nothing and read no
credential, through mount, StrictMode, polls, reconnects, route changes, reload and another tab's storage
event. An answer removed from storage is withdrawn at the next read, where the legacy page kept a copy in
memory alive until reload. The observer-model press names the consent and the offer the reader saw and is
refused locally, with a rendered sentence and no request, if either changed; quota consent never
authorizes it, and a double click sends one request. The notification prompt opens only from its button,
a reload with permission already granted raises nothing for gates already on the board, a native lane
suppresses the browser's, and the lane report is one attempt that names no session. The runtime now says
whether this tab holds the live stream, so only that tab raises a workflow stage banner.

Deviations from the legacy page, recorded rather than hidden: the lane report is sent as soon as the
reader grants rather than at the next payload; a stamp that is not a date prints without a time, where the
legacy Attention view throws and draws nothing; a board that published no session collection says so
instead of printing "0 of 0"; a usage entry with no harness name is drawn with the absence stated; the
unknown reading count clause is dropped where legacy printed "null readings"; answering the usage
question refreshes the board by hand, as legacy did, and focus lands on the new switch instead of being
lost; and Console usage sits in the Console rail where the project page draws its operating rail. A board
with usage but no session collection (the server always publishes one) draws the Sessions view's absence
sentence without the capacity strip.

## Reader state and storage

Each reader-state row specifies stable identity, stored state, retained deferral or a mechanism
that can be retired only after a browser proves it unnecessary. Unmanaged text selection remains
an explicit limit, not an invented guarantee. Native editors may require uncontrolled elements
and refs: replacing a textarea or writing its value can erase undo even when its text looks right.
Open selects, composition, disclosure motion and pointer dispatch retain their tested behavior.

Browser storage stays readable by earlier builds, which a reader's browser may still hold, and by this
one. Key formats, value types, scope, TTLs and bounds are kept, including dormant keys until their
retirement is justified. Unsaved Intent and correction text remains in memory rather than browser storage.
Actions run only after explicit reader presses; mounting, StrictMode and HMR cannot start readings,
clipboard writes, saves or credential-backed usage fetches.

## Fluidity measurements

Measure the assembled production page against controlled small, median and large session cohorts.
Record fixture sizes, page digest/bytes, browser version, platform and sampling method. Use repeated
new-document loads and actual background polls to measure first render, poll-to-paint and long tasks.
Count removed nodes and whether edited/open nodes keep identity. Track listener, timer and socket
counts over repeated navigation, without calling an unobserved metric zero.

Before cutover, compare the same fixtures, browser and method. Set timing budgets from measured
baseline medians with a documented noise margin; bundle growth has its own explicit allowance.
Edited or open nodes must not be replaced by unrelated updates. Resource counts must settle rather
than grow with navigation. A fast component test is not a browser performance measurement.

Retired on 2026-10-14. The tooling that composed and checked these measurements
(`scripts/frontend_cutover.py`, the fluidity driver and its fixture) and the three receipts it read
(`docs/frontend-baseline.json`, `docs/frontend-fluidity.json` and `docs/frontend-cutover-receipt.json`) were
removed once the default had flipped to React and the legacy page was gone. The baseline they compared
against could not be re-measured, and the Python suite checked the fluidity receipt against the digest of the
built page, so every change to the page turned the suite red until someone re-measured in Chrome and
recomposed the receipt. What follows is the record of what was measured and ruled. The files are in git
history at `16591221` and earlier. Nothing now re-measures these budgets, so a change that could move first
render, poll-to-paint or retained listeners is measured by hand, the way the method above describes.

The pre-React baseline recorded three complete runs: three first-render observations and nine poll
observations per cohort. The probe and the fixture that produced it were removed with the legacy page, so it
could not be re-measured. Its budgets and medians derived from the runs it embedded. The 5/50/250 cohorts
are controlled scenarios, not a measured distribution of real users. Each run started a fresh browser profile; later cohorts shared that profile and may reuse browser/font
caches. Update samples invoked the actual `nextRefreshPoll` path, not a manual refresh that bypasses its
open-select hold. The metric ends two animation frames after the title marker appears, so it is a
frame-boundary proxy rather than proof of compositor presentation.

The baseline bound the runtime page and both measurement scripts by digest. On the same recorded
machine/browser/method, the timing budget is the baseline median multiplied by 1.5 plus 50 ms.
The historical core HTML budget allowed 25% growth; packaging accounts separately for the optional terminal. These are
comparison budgets, not cross-platform CI deadlines. Native goal typing kept words, caret and
focus in every run, while its node was replaced. Correction undo and composition remain separate
browser obligations. TCP, EventSource resource counts and retained detached nodes were not measured.

The React measurement held three complete runs of the fluidity driver against the assembled React page, on
the same platform, fixtures, browser family and method as the baseline. The driver began as the baseline
driver and differed from it in seven ways. The React page has no global poll function, so the update
trigger is the page's own 20 second fallback-poll callback, captured from `setInterval` and invoked: the
background-poll path with its open-select and motion deferrals, not a manual refresh. The runs also count
open streams and removed nodes per update, hold an opened disclosure and the prompt select beside the typed
goal, check that native undo survives, and read a second navigation series after a forced collection. The
shared instrumentation was held line by line to the baseline's own text, apart from the additions it
declared, while the baseline probe existed. A control block, taken on the day of the runs, re-ran the
unchanged baseline driver and page with the same Chrome, so machine drift was visible: its medians sat
within noise of the recorded baseline.

The figures below are historical. Later layers recorded their measurements in
[the adoption record](design-shadcn-adoption.md#toolchain-layer).

At the legacy page's retirement on 2026-10-10 (Chrome 156.0.8078.12 against the baseline's 156.0.8078.4, a load average near 4 on ten
cores, measured against the final shipped page after the last rebuild) every timing budget passed by a wide
margin. First-render medians were 124.3, 95.0 and 128.5 ms against budgets of 199.1, 159.5 and 192.8;
poll-to-paint medians were 46.8, 47.0 and 63.5 ms against 119.8, 121.4 and 146.4; no run recorded a long
task. Against the legacy page re-run on 2026-10-09 with the same Chrome (control medians of 90.9, 62.6 and
96.5 ms first render, taken under a heavier load of about 5), React's first render is slower by 37%, 52% and
33%, inside every budget, and poll-to-paint is level (46.8, 47.0 and 63.5 ms against 47.3, 47.3 and
64.2). The core page is 1,376,448 bytes against the ceiling the baseline recorded, 1,816,276, and the legacy
page's 1,453,021,
which is 5.3% smaller; the optional terminal assets (488,663 and 7,112 bytes) are accounted apart, as they
were. The typed goal, an opened disclosure and the focused prompt select kept their nodes through a poll
that changed every row title, and the draft, caret, focus and native undo survived, where the baseline
replaced the goal node on every poll. The cohort polls removed no node; the editor update removed two.

The ceiling stopped being the baseline's. On 2026-10-10 the owner re-based it to a fixed 2,000,000 bytes
because the page is served from the reader's machine and the time budgets measure the cost the size stood in
for. The baseline's own record kept its figure and its digest. A layer that needed more raised the ceiling in
its own pull request with its measured times; see [the adoption record](design-shadcn-adoption.md).

Read the baseline's way, with no collection forced, the page's JavaScript event listeners grow by 37 per
navigation round (1,815 to 2,000 across five rounds through Projects, Attention and Sessions) where the
legacy page held 48, and its node count grows by 531 a round where the legacy page's grew by 583 with no
listeners on those nodes. Timers, intervals, WebSockets and the one live stream stay flat. After a forced
collection before each reading, listeners, nodes and documents are exactly constant (207, 664 and 1) in all
three runs, so the raw growth is detached nodes the browser had not yet collected, not retained ones. The rule
is that resource counts must settle rather than grow with navigation, and retained growth is what matters, so
the settle criterion is evaluated after a forced collection: every counter must be exactly constant across
the five rounds, and a mutation that left a count higher after collection failed it. The uncollected series
was kept in the receipt as `gc_pending`, round by round beside the legacy page's own, informational and not a
budget. The forced-collection criterion was ruled by the migration lead at cutover review on 2026-10-09,
under the owner's standing delegation; the owner has not reviewed it. The first composition judged the
raw listener series and recorded it as a failed budget, and that receipt was recomposed from its own runs
under the ruling. A later rebuild changed the page, and the runs recorded here were taken against that final
page and judged under the ruling from the start.

## The cutover receipt

Retired on 2026-10-14 with the fluidity tooling. The mapped receipt mapped every row of the ownership map
(20 parts, 39 surfaces, 17 routes, 49 reader-state rows and 12 storage families) to the React-side proof that
stood for it: a vitest file and test title, a browser proof and its step, a Python test for server code both
pages share, or a fluidity verdict. A row was proven, proven with a recorded deviation, deferred to a named
owner, or an explicit gap, and a Python test checked that every named file, title and step still existed, so a
renamed proof could not leave a row quietly unproven. It proved that the named proof existed, not that it was
adequate: each mapping was chosen against the row's contract text, and a reviewer owned that judgement. A
second block recorded, for each surface class, the proof for keyboard operation, 320 and 375 CSS px, 200% zoom
and native editor continuity. It held no gaps.

What checks the map now is `python3 scripts/frontend_inventory.py` (see [the ownership map](#the-ownership-map)):
every row has an owner, a contract and oracles that exist as files. It does not check test titles or browser
step names, so renaming a proof is no longer caught by a check of its own. The proof either still runs or its
own suite fails.

Every parity proof can run against the shipped `react.html` rather than the development server:
`COMPASS_E2E_BUNDLE=production` makes the Python backend serve the minified page, `pnpm
test:production:browser` runs all twelve, and CI runs them as the `Frontend production bundle` job in two
shards. The limits of that run are these. The controls
proof mounts the controls gallery, a combination of shared controls no one page draws together, so in the
shipped composition those controls are proven through the shell, sessions, project, intent, drift and
attention proofs and not by the gallery's own cases. The storage proof's React side is the storage codec
bundled minified in a browser, not a served page. Three harness-only readings are replaced on the shipped
page by what a reader can observe (the terminal owner's counters become the renderer count and the open
sockets, the console's accepted-board count becomes the count of board answers, and a manual refresh
becomes another tab's revision announcement), and the proofs say so where they do it. StrictMode double
effects exist only in development, so every development proof remains runnable locally. Since
2026-10-11, CI keeps the macOS frontend checks, including hot refresh, storage, shell, controls and
sessions, and the Linux production job's two shards. The separate `Frontend proofs` job and the
Linux and Windows development matrix legs have been retired after the major refactor. Windows is
also no longer exercised by the dashboard unit suite in CI; macOS and Linux still are. The local
pre-PR command list is unchanged.

The legacy compatibility seam `next-cockpit-compat.js` has no React twin by design. The React timeline and
terminal are native components, so nothing lends them globals.

## Retiring the legacy page and final verification

The default flip came first: React was made the default through one constant, `DEFAULT_FRONTEND`, which
the parser, `build_runtime_config` and the detached child's argument list all read, with
`--frontend legacy` as the explicit process-level rollback. Candidate parity, native editor checks,
degraded states and measured budgets were complete before it. The removal followed, and left nothing that
can serve, assemble, select or roll back to the legacy page:

- The legacy page's assembly, its shell (`index.html`), its style rules and its tests are gone (`styles.css`
  keeps only the font-face rows the build embeds): the byte-pin
  and source-text tests, the Python harness that evaluated its JavaScript, `scripts/lint_embedded.py` and
  `scripts/regen_byte_pins.py`. A test that was about Python server behaviour and only used that harness
  was kept and adapted rather than deleted.
- `--frontend`, `DEFAULT_FRONTEND`, `FRONTENDS`, `RuntimeConfig.frontend`, `lifecycle.probe_frontend`, the
  status and in-use sentences that named the renderer on a busy port, and the rollback text in the
  load-failure message are gone. `load_frontend_page()` and `build_id()` take no argument.
- The twenty legacy script parts and their loader were kept outside the plugin after 1.0.0, unchanged, for
  the paused study's source binding. The owner retired the study on 2026-11-01 and both were deleted
  with it, so the recorded answers under `frontend/test/golden/` are the only trace of what that page
  said.
- What replaced the removed oracles is a behavioural or build-integrity check for each: the recorded
  vitest and browser differentials above, the React-side behaviour and browser proofs the
  inventory names, the hostile-literal parser proof, the installed
  smoke proof and `pnpm build:check`. The inventory rows that named a deleted Python test now name those.

Candidate parity runs against the shipped bytes as well as the development server. Setting
`COMPASS_E2E_BUNDLE=production` makes the shared proof support (`frontend/e2e/support/world.mjs`) start the
Python backend with no development ticket, so it serves the minified `react.html`;
the default stays the development server, and a StrictMode-specific assertion keeps running there because
the production build has no double effect. A proof that serves a scratch copy of the tree (a harness
entry, the controls gallery or a deliberate mutation) has that copy packaged with the same `packageFrontend`
the tracked artifact comes from, so it is served a production build too. Measured on a desktop, all twelve
parity proofs passed in production mode with no behavioural difference from development; the harness-hosted
proofs differ from the shipped page in composition, which the limits above state.
`pnpm test:production:browser` runs them, and CI runs two shards of it as `Frontend production bundle`.
The two native `frontend` legs share their proofs with a second job, `Frontend proofs`, so no leg runs
every proof in one sitting.

The hold was a tracked `RELEASE_HOLD` file at the repository root, and was lifted for 1.0.0. `release_transition.py resolve`
refuses while main carries it, so a fresh release and a resume stop in the credential-free job
before any verifier, tag move or push, and `assert-checkout` reads main again in the publishing job, so a hold
merged while the verifiers ran still stops a resume before the bump, the tag move or `stable`; the owner lifts it by deleting the file in a reviewed pull
request. The release skill owns the procedure. Hold releases until the final same-main-build browser,
Python-only install and backend-connected development checks pass.

### Final verification record

The evidence pass ran on the merged retirement (the tree of its last pull request head, byte for byte) and
on the one product change it found.

- Browser: every development and production-bundle proof, the computed-style proof and the hostile-literal
  parser proof passed on that tree on a desktop, and the same proofs ran on Linux, macOS and Windows in CI. The
  hosted runs needed two reruns for failures outside the change (a Windows-only race in the annotation store's
  thread test, and the drift proof's teardown described below); neither touched code the change altered.
- Fluidity: three fresh runs on 2026-10-10 judged against the same budgets, none failed (figures above).
- Installed: a copy of the plugin without Node passes the runtime inventory (119 files) and the installed smoke
  proof, which refuses external requests and hides Node from Python.
- Development: the Python plus Vite proof (hot refresh, event stream, backend restart, refused origins) passes.
  It failed in 4 of 29 local runs before a fix and in none of 30 after: Chromium reported a response the restart
  cut short as `net::ERR_CONTENT_LENGTH_MISMATCH`, which the proof's allowance for restart-time network errors
  did not name.
- Teardown: the drift proof failed on the hosted Ubuntu runner in two of three runs with an unhandled
  `route.fetch: Request context disposed`, from a scripted handler still in flight when the proof closed its
  context. Closing a context mid-fetch reproduced it on demand; the handlers now set aside only that closing error.
- Release transition: in a throwaway clone whose remote is a local bare repository, `rehearse` refused while
  `RELEASE_HOLD` was present, before verifying, bumping or tagging anything. With the file removed in that clone
  only, a fresh release of an invented tag ran resolve, verify, bump, archive proof, tag move and `stable`, the
  bump changed only the three owned manifests and left `react.html` byte for byte, and a second run resumed the
  same release commit. Nothing touched the real remote.
- Defect: the computed-style proof found `box-shadow: var(--e-raise)` in the project popover naming a custom
  property the previous page declared in its root block and `shell.css` did not, so the popover drew no shadow.
  It is declared now, the proof's pin is gone, and the page was rebuilt and measured again.

What this cannot show: real GitHub Actions, the deploy key and the repository rulesets behave as the rehearsal
does, because no disposable fork was available; the Release workflow's job boundaries are pinned by tests and
actionlint, not exercised. Controlled fixtures prove frontend behaviour, not model accuracy. The hold stays until
the owner lifts it in a reviewed pull request.

The owner retired the Intent and drift study on 2026-11-01. Controlled reading fixtures prove
frontend parity, not model accuracy. Earlier failed measurements stay failed.


### Activity list order

The retired page listed the numbered activity oldest first and showed "Add to my intent" only on hover.
The owner ruled on 2026-10-12 that the list reads newest first and that the button is always drawn. The
numbers are the oldest-first ones every "#<n>" and citation names, so the column
reads from the highest down to #1. `frontend/src/drift/WorkListView.test.tsx` holds both. The drift
parity proof restates the rows in number order on a copy before it compares them with the recorded
answer, which is unchanged. The list is ordered by time over every kind of entry; a check or a message
the agent wrote sits between the prompts either side of it. Where the rows look grouped, the record read
for the session holds no entry of the other kind in that stretch: the agent's messages come from the record pages, within the harness limits in the [page contract](design-session-record-pages.md#route-contract).

Opening a session reads its newest fifty message entries through `/api/session-record`, and reads
the newest page again whenever the session's published activity changes, merging it by `fact_id`
so an entry that arrives while the page is open is never lost when the board's tail-bound context
moves past it. Show more alone requests each older page, up to fifty entries; no poll, manual
refresh or idle control prefetches one. The page merges context and record facts by `fact_id`, with the record
winning a conflict; checks and workflow facts still come from context. An unsaved direction
opened from a record page keeps its words in the existing intent store across leaving and
returning. Discarding record pages does not prove that its older source entry is gone; reconciliation
waits for that entry or the record start, without retaining the old page. Every loaded timed entry
in the intent window is listed, together with cited or revealed entries and open later directions.
The former twenty general rows and ten agent messages are retired. Where the server
publishes fixed numbers, each entry is drawn with its own and loading older entries renumbers nothing;
where it does not, loading older entries in the window recomputes every number, oldest first, and the list
says "Numbers count from the oldest entry loaded." The full merged set remains available for citations.

Focus remains on Show more after an append. If it disappears, focus reaches the first new row,
or the boundary sentence when the page added no visible row, without scrolling. A later focus
chosen by the reader wins. The paging control states loading, failure and retry, a byte or time stop with its measured MB,
record start, unsupported harness and a stale restart. A stale response drops held pages and
restarts once; another stale response waits for the reader. Once the oldest loaded record entry
predates the intent window, the control is replaced by "Everything since your intent's window
opened is listed." The [reader-state row](design-reader-state.md#the-inventory) owns the record's lifetime, its
newest-end refresh and the abort on leave. `frontend/src/drift/record.test.tsx` and
`frontend/src/transport/record.test.ts` hold paging and survival; `frontend/stories/RecordPages.stories.tsx`
asserts each control state and scroll and focus during an append in Chromium.

The recorded-side `projectRecordedLoadedSource` in the work differential replaces the old
source slice and its shown count with the recording's full source. `projectRecordedLoadedActivity`
in `frontend/test/recorded-loaded-activity.ts` retains every existing recorded row, reconstructs
only rows hidden by the old caps from the recorded full source, and removes only the retired cap
caption. Both full comparisons still run every recorded seed. The golden files are unchanged.
The browser parity snapshot omits the new paging region on its cloned panel; its scripted backend
now answers record reads from its synthetic facts. No browser parity run is claimed.

The header appends "Started about <duration> ago" to the existing identity line. It reads
`started_at`, falling back to `first_prompt_at`, and draws nothing when neither is published.
The title contains exact local time; the fallback says "From the first message in the record".
`projectRecordedSessionAge` in the session detail differential appends the age from the
recording's published timestamp before comparing the retained header. The shared browser recorded-side projection in `frontend/e2e/support/session-deviations.mjs` does the same for session headers, guarded by its Node tests. Session detail tests and
`frontend/stories/SessionAge.stories.tsx` hold start, fallback, absence and phone wrapping.

The same ruling shortens the row head. The actor and type now say "Agent said" once. The model
keeps the original `toolReportLine` words exactly, while a check shows "No result", "Passed" or
"Failed" beside a Phosphor mark. Each mark carries the full result words as its accessible name and
hover tooltip; "About this record" also states every mark in its Marks legend. "Before the last
change" and "An earlier run failed" are icon-only alongside the result. All marks use muted caption
ink, including the hollow absence circle. Time moves into the head's right cluster after flags and
"Last turn", whose accessible name and tooltip remain "from the last turn". The entry's own words
remain in its body.

A passing check gains one more mark, an eye-slash with "May not cover subagent work", when the scan counts
subagent transcripts it did not read; its accessible name says the pass was as the tool reported and how many
were not read. Unread calls get no row mark: each is recorded as a change, so a pass before it already carries
the stale mark and a pass after it saw it. A failure and a check with no recorded result are never marked, and a
count that is not a whole positive number is ignored. The scan sentence states both counts ("No check ran in the
part of the transcript read; 2 subagents and 4 calls were not read."), so "no check ran" never stands for work
that was not read. The mark is in the Marks legend.

Three or more consecutive eligible checks fold into a closed Collapsible. Failed checks, checks
with an earlier failure, cited checks, selected finding entries and written files split a run and
stay listed. The header states counts, number range and newest-to-oldest times. Members stay mounted
under `hiddenUntilFound`; expanding shows them in drawn order. The footer still counts entries.
Open state belongs to the existing disclosure store under the oldest member id, project and exact
session scope. A new check at the newest end does not close it. The [reader-state inventory](design-reader-state.md#the-inventory)
and both migration records map that state to the mounted survival test.

`frontend/test/recorded-activity.ts` projects only the retired "Agent said" type to "said" on the
recorded side of the model differential. No fixture or assertion is loosened. On its cloned panel,
`frontend/e2e/drift-parity.mjs` flattens mounted fold members, omits headers and the new legend,
restates heads from `data-next-entry-words`, and puts time and the full last-turn phrase back in the
body before comparing oldest first. It applies the same exact actor correction to the recorded
head. The browser proof was edited but not run for this change. Component stories assert marks,
hover, fold opening, failure splits and narrow head wrapping. No browser or fluidity measurement
is claimed by those stories.

### Popover snapshot ancestry

Popover bodies move through a portal inside the app root, retaining their mounted content while
closed. Sessions' recorded text snapshots included closed native bodies. The proof rejoins a
cloned popup body to its labelled trigger in a virtual snapshot; it never moves the live nodes.
Popover triggers are now native buttons, so the snapshot's existing action-button list excludes
those triggers just as it excluded native summaries. The controls and popover proofs check their
new button role, focus and target floor directly. The computed Button reference uses the same
trigger identity for portalled descendants and reads their actual computed styles. The recorded
fixtures are unchanged. [The adoption record](design-shadcn-adoption.md#popover-layer) owns the
component and cascade decisions.
