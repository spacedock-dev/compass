# Work map

The owner ruled on 2026-12-06 that the Plan page becomes Work map, with views named By goal
and By status. The page calls a work row an item. Settings still call it a lane. Work that
has been built and is waiting to be shown counts as Done.

See the [runtime architecture](design-runtime-architecture.md) for the plan modules and
their responsibilities.

## GitHub project

| Level | Source |
|---|---|
| Goal | The named project. |
| Step | A milestone represented among the project's issues. |
| Item | A project issue, placed under its milestone. An issue without a milestone serves the whole goal. |

## GitHub milestone

| Level | Source |
|---|---|
| Goal | The named milestone. |
| Step | None. |
| Item | A milestone issue, listed directly under the goal bar. |

## GitHub parent issue

| Level | Source |
|---|---|
| Goal | The named parent issue. |
| Step | A direct sub-issue that has sub-issues of its own. |
| Item | A child of a step, or a direct sub-issue with no children that serves the whole goal. The map stops at this depth. |

## Linear project

| Level | Source |
|---|---|
| Goal | The named project. |
| Step | A milestone represented among the project's issues. |
| Item | A project issue, placed under its milestone. An issue without a milestone serves the whole goal. |

## Linear project milestone

| Level | Source |
|---|---|
| Goal | The named project milestone. |
| Step | None. |
| Item | A milestone issue, listed directly under the goal bar. |

## Plan files

| Level | Source |
|---|---|
| Goal | A goal line in the goals file. |
| Step | A line under its goal giving the step name and Done when, read in file order through a new template like the goal template. |
| Item | A lane brief whose `serves` field names the goal and whose new `step` field names the step. A brief with no `step` serves the whole goal. |

## Step order and completion

Linear steps keep the project's manual milestone order. GitHub milestone steps with a due
date sort by that date, with milestone number breaking ties. Undated milestones follow in
milestone-number order. For tracker steps, use the description line starting with "Done when"
if present, or the first sentence of the description. Apply the published text cap and link
masking. With no description, the step has no Done when sentence.

A goal with steps groups whole-goal items under Across all steps. Each of those items counts
once in the goal bar and is excluded from every numbered step. A goal with no steps lists
its items directly after the goal bar. This covers single-milestone sources and projects
whose issues have no milestones.

GitHub projects may include issues from several repositories. A milestone URL must name its
issue's repository. When different repositories reuse a milestone number, the published
step numbers remain unique and the native milestone numbers still break due-date ties.
Missing milestone evidence leaves a project flat. When GitHub cannot prove the next level
of a parent issue's hierarchy within the read limits, the direct sub-issues remain visible
as a flat list. A Linear milestone's completion condition can be absent even when its
membership and order were measured.

An item serving two goals counts once in each. The existing state authority still applies.
An explicit state from the file tracker or a project status field takes precedence over an
ordinary issue state. Conflicting explicit states leave the state unmeasured. Item IDs stay
stable when membership changes because `lane_folders` uses those IDs.

## Item states and precedence

Compass first settles the source state. A single file tracker row or a configured GitHub
project status takes precedence over ordinary issue state. Disagreeing states at the same
authority leave the source state unmeasured. A blank project status falls back to ordinary
GitHub issue state. A named status with no mapping has the existing unrecognised marker.
Other missing evidence leaves the state null. Neither contributes to progress. An unmeasured
tracker item retains that state when a label, ask or session wait is present. A file-only item
with no tracker state can become Waiting on you from a joined session.

Work map receives each item's settled state without a source precedence field. If published rows
for the same item disagree, every goal displays the item as Not measured and All work counts it
once as not measured.

Read the rules from top to bottom. The first measured rule applies. This run puts Done and
Dropped ahead of open asks and joined session waits. A tracker ask keeps its place in Waiting
on you when the item is Done, Dropped, Blocked or unmeasured. An unfinished dependency supplies
Waits on and leaves the state alone.

| State | GitHub project | GitHub milestone and parent issue | Linear project and milestone | Plan files | Fixture |
|---|---|---|---|---|---|
| Done | Status maps to `done`, or the issue is completed when project status is blank. | Issue closed as completed. | Name maps to `done`, or an unmapped name has workflow type `completed`. | The lane's tracker word maps to `done`. | `state-done.json` |
| Dropped | Status maps to `dropped`, or a dropped issue fallback applies. | Issue closed as not planned or duplicate. | Name maps to `dropped`, or an unmapped name has type `canceled` or `duplicate`. | The lane's tracker word maps to `dropped`. | `state-dropped.json` |
| Blocked | Status maps to `blocked` or a configured `blocked_labels` label matches. | A configured `blocked_labels` label matches. | Name maps to `blocked` or a configured `blocked_labels` label matches. | The lane's tracker word maps to `blocked`. | `state-blocked.json` |
| Waiting on you | Status maps to `waiting`, a matching open ask is assigned to the signed-in reader, or a joined session waits on the reader. | A matching open ask is assigned to the signed-in reader, or a joined session waits on the reader. | Name maps to `waiting`, a matching open ask is assigned to the signed-in reader, or a joined session waits on the reader. | The lane's tracker word maps to `waiting` or a joined session waits on the reader. | `state-waiting.json` |
| In progress | Status maps to `running`. | No native issue state supplies this. | Name maps to `running`, or an unmapped name has type `started`. | The lane's tracker word maps to `running`. | `state-in-progress.json` |
| Planned | Status maps to `not_started`, or the issue is open when project status is blank. | The issue is open. | Name maps to `not_started`, or an unmapped name has type `backlog`, `triage` or `unstarted`. | The lane's tracker word maps to `not_started`. | `state-planned.json` |

There is no built-in status-name mapping. Add your own name for work that is built and waiting
to be shown. Label matches use the exact names the tracker returned within the read limits. For the current
issue revision, a blocked label must agree across the copies with a blocked-label rule. An
assigned ask needs agreement about the viewer and a matching rule. If copies use different
labels under that rule, the reason omits the label name. An unrelated source can leave the
combined asks list unmeasured while an item still has a measured ask. A reason uses the mapped status, matching configured label, waiting session's
harness, file state, or a known close reason. If several facts establish the same state, a
mapped state takes precedence over a label and an assigned ask takes precedence over a
session wait. The issue link stays in the item's `link` field. Diagnosis names unmapped status
words from plan files and the last complete GitHub project or Linear read. The board saves a
screened list per tracker source under the digest of the settings it read. Diagnosis reads that
record locally and reports the age of stale reads. It checks the saved list for duplicates and
the 20-name cap before applying the expanded flag screen. An older board could save `Phase -P review`.
Diagnosis now shows one `Status not recognised` for all withheld names, in the position of the first.
It keeps the other names, the original cap notice and read time, and leaves the file alone.
Malformed records still invalidate the read, and so do names that fail the original flag or cue
checks, except a complete flag name such as `--secret-string` with no value, which the earlier
screen misread.

A session joined by folder publishes the matched folder's final name. A tracker folder
also names the matching `lane_folders` entry. A folder match wins over a branch because the
reader explicitly placed the lane there. A branch join names the branch that names the issue.
The join uses the same published session state as the board, including an open request
with a single matching session. The newest snapshot must still be usable for the board to
supply a wait. An ended session cannot make an item wait. Explanations that carry private
absolute paths are omitted while Compass keeps the measured state or session key.

## Published plan

A goal lists each published item ID once in `lanes`, in first-seen order, and has ordered
`steps`. Each step has `n`, `name`,
`doneWhen` (text or null) and `items` (IDs from that goal's `lanes` list). Step numbers are
unique, non-negative JavaScript-safe integers. A nonempty step list has at least one numbered
step. The Across all steps group uses `n: 0` and follows every numbered step.

Each distinct goal item must appear in one step and have a published item row at the time
the steps are shown. Missing or conflicting placement, a missing row or an invalid step list
leaves the goal flat with `steps: []` and `stepsReason: "unverified"`. The goal and its
available items stay on the page. Only a measured absence publishes `stepsReason: "no-steps"`.
The client keeps older payloads usable and treats an absent reason or discarded placement as
unverified.
The page derives each count from the items listed at that level and uses each item once
per goal. The API carries the rows and their membership.

The runtime publishes optional item dependencies, reasons, summaries and checklists, and optional
ask kinds and item IDs. The parser also accepts item step numbers. A session reference can be a board key
string, or it can be an object with that string as `key` and an optional `linkedBy` explanation.
Goal membership and step membership come from the goal's lists.

Work map details accepts an optional `waitsOnOmitted` count and a `planFile` object with
a validated GitHub file URL in `href`. A missing dependency list leaves the read unknown
even when an omitted count was published.

### Dependencies and asks

A tracker item publishes `waitsOn` when Compass can verify the list. It contains published item
IDs for blockers on the map and plain tracker references for blockers elsewhere. A measured empty
list is `[]`. A failed or incomplete read leaves the field absent. The cap is 20 blockers per
item. `waitsOnOmitted` reports how many more the tracker returned or counted. On-map items have
their usual state and link. Outside references carry neither field. The page derives Unblocks
from the published edges. GitHub reads `blockedBy` only after establishing membership. Linear
uses `blocks` entries from `inverseRelations` in the existing issue query.

The owner ruled on 2026-12-06 that a tracker ask is a Decision unless a matching ask label is also
in that source's `review_labels`, which makes it a Review. A session waiting on the reader is a
Reply. The page orders decisions, then reviews, then replies. Tracker asks have `kind` and carry
`itemId` only when their item is on the map. Sessions remain in the session data the page already
uses. When sources name the same issue, Compass applies the rules of sources that still contain
it to the current revision's assignment and labels. The list and item state use the same result
for that issue. A matching review rule takes precedence when several sources name the same ask.

### Ruling 10. Issue text

On 2026-12-06 the owner approved publishing the first paragraph of a GitHub issue body or
Linear issue description as `summary`, up to 280 characters, and its Done when checklist
as `checklist`, up to 20 lines of 200 characters each. The per-source `issue_text` setting
defaults to `true`. Set it to `false` to keep the item counts and drop the text. The checklist
count goes too: neither tracker exposes Markdown task counts separately in its issue schema,
and the page counts the lines it is given. A source
with the switch off skips the text reads. While a current read of that source lists an item,
its text stays hidden even if another source also lists the item.

The summary uses the first prose block. Compass skips headings, HTML comments, fenced and
indented code, image-led lines, HTML disclosure blocks, list items and template placeholders
such as `_No response_`.
It skips a closed YAML or TOML metadata block only at the start of the body, after any byte
order mark. Compass uses the first task list
under a heading starting with Done when, ignoring letter case, or the first task list in the
body if that section supplies none. Only `- [ ]` and `- [x]` entries with readable text count.
An indented sublist stays in its parent list even when it uses a different bullet marker.
Checkboxes count at every nesting depth outside code. Compass checks whether each line
still has readable text after sanitizing it, before counting it toward the 20-line cap.

Compass redacts credentials, reduces links to hostnames and removes control characters and
Unicode direction overrides and isolates. Ordinary right-to-left words stay readable. A long
summary or checklist line ends in an ellipsis. When the checklist exceeds 20 lines, a notice
in the summary slot takes the place of the checklist, since the page would count a partial
list as complete. A body read with no usable first paragraph can publish `summary: null`.
An unread body omits both fields. A body with no checklist omits `checklist`.

Membership is available for publication before the optional text read starts. The adapters ask
for up to 20 issue bodies or descriptions per query under a separate eight-second deadline.
Compass retains filtered text in memory per source, keyed by issue ID and update time. It reuses
text only with a current membership read at the same revision, requests missing revisions, and
drops entries for items that leave the source. Each failed batch leaves its issue text unavailable.
Other verified batches remain available.
A replay with 100 issues and a 335-byte description per issue added 49,181 CLI stdout bytes
across five GitHub calls or 45,145 across five Linear calls. The published item fields added
40,800 bytes of compact UTF-8 JSON per provider. The existing ceilings are 256 KiB per stdout
capture, 1 MiB across the refresh and 32 commands per source.
The [published fields boundary](security/work-map.md#published-plan-fields) owns the exposure contract.

## Missing and partial reads

The page measures the tracker freshness budgets from the start of the request using its
monotonic clock. A system clock adjustment leaves those budgets intact.

| What the reader sees | Published evidence |
|---|---|
| Set up the Work map | The response has `state: "not-configured"`. |
| A source Compass is still reading or couldn't read | Each source's `state` and closed `reason` identify a tracker read in progress, a failed or expired tracker read, or a refused file. |
| Counts cover the first 200 items | A verified tracker prefix publishes `itemCap` on its source and its goal. Linear checks the extra issue against the selected scope and the prefix identities. A GitHub parent read refuses a direct item that repeats the parent by node ID or issue address. A failed read with no verified prefix keeps its refusal reason. The cap travels with the tracker read and expires with it. |
| This goal has no steps | The goal has `stepsReason: "no-steps"`. Its `lanes` supply the direct list. |
| Compass couldn't tell how these items fit into steps | The available items are listed directly when placement is unverified. |
| No issues were found in the first 200 project items | The capped project prefix has no issue lanes. |
| Showing 25 of N | A step uses its checked `items` list. A flat goal uses `lanes`. The page applies Find and filters before limiting either list. Show all expands the list, and the bars count the full membership throughout. |
| Can't tell which sessions | A lane's `sessionsReason: "cannot-match"` says its matches are incomplete. An empty row says No session found only for `none-found`. `not-checked` keeps its own wording. The named unreadable stores come from `unreadSessionStores`, a list of harness keys from the same board snapshot that supplies the private completeness check and known matches. |

The absence card lists the source gaps and the unreadable session stores with a next step for
each. Sources gives the short state. All work qualifies its counts when a source couldn't be read
in full. The card disappears once the reads have no reported gaps. The page supplies the wording
from the published tokens and count.

## Named fixtures

The fixtures describe an invented paper planetarium. Each file is in the
[Work map fixtures directory](../compass/skills/compass/tests/fixtures/work-map/).

| Fixture | Case |
|---|---|
| `github-milestone.json` | A sole GitHub milestone gives a goal with a direct item list. |
| `linear-project-milestone.json` | A sole Linear project milestone gives a goal with a direct item list. |
| `github-project-with-unassigned-issues.json` | A GitHub project with milestone work also has a whole-goal item. |
| `github-project-without-milestones.json` | A GitHub project with only unassigned issues has no steps. |
| `linear-project-with-unassigned-issues.json` | A Linear project with milestone work also has a whole-goal item. |
| `linear-project-without-milestones.json` | A Linear project with only unassigned issues has no steps. |
| `github-parent-issue.json` | A direct sub-issue becomes a step when it has children. A direct leaf serves the whole goal, and deeper descendants stay out of the map. |
| `plan-file-steps.json` | Ordered step lines, named steps in briefs and a brief serving the whole goal. |
| `github-milestone-order.json` | Dated milestones first, then undated milestones in number order. |
| `linear-manual-order.json` | Manual order takes precedence over dates. |
| `step-done-when.json` | A named Done when line, the first-sentence fallback, the cap and link mask, and a missing description. |
| `item-shared-by-two-goals.json` | One issue ID, the existing state authority and one membership per goal. |
| `stable-item-ids.json` | A milestone move leaves the issue ID and its folder setting usable. |
| `published-plan.json` | The shared runtime and browser contract with three numbered steps, a whole-goal item and a goal with no steps. |
| `published-github-steps.json` | The runtime output of the synthetic GitHub project replay, for the Choose a step story. |
| `state-done.json` | The configured Built, not shown word counts as Done. |
| `state-dropped.json` | An issue closed as not planned has only the measured close reason. |
| `state-blocked.json` | An exact Blocked label wins and the open ask stays visible. |
| `state-waiting.json` | An assigned open ask outranks the In progress mapping. |
| `state-in-progress.json` | The configured In workshop word counts as In progress. |
| `state-planned.json` | An open issue with an unfinished blocker stays Planned. |

## Large work maps

On 2026-12-06, the Large Work Map story ran in Storybook's pinned, headless Chromium at
400 pixels on macOS arm64. The story generates four sources of 200 items each, with ten
numbered steps per goal, whole-goal and shared items, unmeasured states, and long titles.

| Run | First render | Find keystroke |
|---|---:|---:|
| 1 | 201.0 ms | 59.7 ms |
| 2 | 197.5 ms | 59.7 ms |
| 3 | 199.1 ms | 61.3 ms |
| Story budget | 345 ms | 110 ms |

First render starts when the synthetic API receives the request. It includes the
response, parsing and the React update. Find starts at the input event for the first
letter, `y`, from the unfiltered map. This removes the nonmatching long titles and opens
the fourth goal with its matches. Both measurements end after the relevant content appears
and Chromium has a frame to paint it. Each row comes from a fresh browser run.
The budgets leave about 72% headroom for the first render and 79% for Find over the slowest
standalone runs. Three runs of the whole story file peaked at 67.4 ms for Find. The exact-number search
for `#8799` runs separately after Clear.

On 2026-12-07 the story stopped judging one Find keystroke. It now types the same `y` five
times from the unfiltered map, clearing between attempts, and holds the fastest to the 110 ms
budget. Shared CI runners had read one keystroke at 79, 93, 117.9, 165.9 and 337 ms for code
that takes about 60 ms on a desk, and two of those readings failed pull requests that never
touched Work map. A slower filter slows every attempt, so the budget still catches it: with
0.15 ms added to each item's match, all five attempts read 197 to 261 ms and the story failed.
Three runs of the whole story file on macOS arm64 put the fastest attempt at 28.2 to 29.4 ms;
later attempts run on a warmed page, so this figure is lower than the first-keystroke column
above. The first-render budget is unchanged.

The existing opening rule was enough. Up to three goals with Waiting on you or
Blocked items open at first. If none need attention, the first goal with work in
progress opens. Closed goals keep their progress bars. The story finds an issue by
number in the fourth goal and confirms that a state filter reaches that goal too.

## Status label screen

`tracker_statuses.status_word` decides whether `--diagnose` may name a tracker or plan file status.
A label is named only when it passes every check below, and `Status not recognised` stands in for
one that fails. [The security page](security/work-map.md#plan-settings-and-source-admission) says
what a reader can rely on. This section holds the exact rules.

- **Shape.** At most 64 characters, one letter at least, and only letters, combining marks, decimal
  digits, spaces, commas, apostrophes and hyphens. No hidden filler characters, token-shaped runs or
  four-digit runs.
- **Credential flags.** The screen uses the redactor's `flags.CREDENTIAL_FLAGS` (in `redaction/flags.py`), including
  `--cookie` and every command-specific flag regardless of program, plus `--passwd`,
  `--client-secret`, `--access-token` and `--bearer`. A flag rules out a label when spaces,
  commas, apostrophes or hyphens and then a letter, digit or combining mark follow it. The page masks values after
  a leading comma or an unfinished quote, and the screen refuses any flag followed by a word.
  The longest complete name wins across literal and compound flags. Neither `Ops --secret-string`
  nor `Ops --service-key-password` supplies a value. Public options such as `--sort-key` do
  not count as compound credential flags.
  The original cues (`--password`, `--passwd`, `--token`, `--secret`, `--secret-string`, `--api-key`
  and `--apikey`) still count against a preceding word, as do `--client-secret`, `--access-token`,
  `--bearer` and `--passphrase`. Other flags start the label or follow a separator, so
  `Waiting--auth review` and `Review--pass rate` keep their dashes. A combining mark belongs
  to the preceding word, so `Café-P review` keeps either spelling of the accent, and a value can start with a combining mark. Values can
  touch `-p`, `-a`, `-N`, `-w` or `-b`. A single-dash flag cannot start on the second hyphen of a
  long option. `--passenger review` and `Ops --password` stay readable.
  The label grammar already excludes underscores. Mixed case, a long s, a dotted or dotless I
  and the Kelvin sign read as their ASCII letters.
- **Cues.** `Basic`, `default password`, `Token`, `Bearer`, `NTLM`, `Negotiate`, `Authorization`
  and `login` or `machine` followed by a name and `password`. Spaces or hyphens can separate the
  words of `default password` and of the login and machine forms. The scan also retries after
  each hyphen, because a hyphen can hide the opening boundary of a credential shape.
- **After `Basic` or `default password`.** One word, fewer than 16 letters, with at least two
  lowercase letters after each capital. A digit, punctuation mark, hyphen or second word rules the
  label out. So does a word that decodes from base64 to bytes containing a colon. A word one
  character past a group of four cannot decode, so its complete groups are checked for the colon
  instead, and `Basic setup` is still named. After `Basic`, a word with a capital that round-trips
  through base64 is also refused, even without padding. A `machine`, `login` or `account` before
  `default password` rules the label out, because a netrc file writes a password that way.
- **After the other cues.** Only a single lowercase word of up to 15 letters is named, as in
  `Token review`.

A five-character word after `Basic` holds one complete group of three bytes, so it is judged on
those bytes. An ordinary lowercase word passes, because the screen cannot tell it from the first
characters of a login that has not yet reached its colon.

## By status and item details, 2026-12-08

The owner reviewed the By status view and the item details panel on 2026-12-08 and approved a
redesign that keeps Work map calm to read:

- Planned comes first, then Waiting on you, Blocked, In progress and Done, so work reads left to
  right toward done. The state filters follow the same order. The earlier order put Waiting on
  you first. The Waiting on you list at the top of the page still puts waits ahead of everything
  else.
- Cards stay inside their column. A card is a one-track `minmax(0,1fr)` grid, its where line wraps
  to at most two lines with its full text on hover, and its issue link and session pill wrap onto
  a new line rather than being cut short. An `auto` track had grown to a session name's unwrapped
  width, which pushed the session pill and the where line past the card's edge. A long column
  shows its first 25 cards, as a long step does.
- When Find matches only items without a measured state, By status explains why there are no
  cards. View by goal keeps the Find text and shows the matching work.
- The details panel uses the same one-track grid. A long goal and step name in its header had
  widened the panel's track to 601 pixels inside a 480-pixel panel, which put the close button
  and the ends of its rows off the screen.
- A missing link is said once. An item from GitHub or Linear has no plan file, and a plan file
  item may have no issue, so the panel no longer says "No plan file link to show" beside an issue
  link. It says "No issue or plan file link to show" only when there is neither.
- Known sessions are not contradicted. When matches are incomplete and Compass still knows of a
  session, the panel lists it and says "Other sessions may also work on this", instead of saying
  it can't tell which sessions work on the item.
- Waits on and Unblocks are one bordered list each. A state is a dot and its word in a
  fixed-width column, so every title starts at the same place and stays on one line. A full badge
  had pushed long titles onto a line of their own.
