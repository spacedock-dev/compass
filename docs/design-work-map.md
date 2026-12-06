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

## Published plan

A goal keeps its existing `lanes` list and gains ordered `steps`. Each step has `n`, `name`,
`doneWhen` (text or null) and `items` (IDs from that goal's `lanes` list). Step numbers are
unique, non-negative JavaScript-safe integers. A nonempty step list has at least one numbered
step. The Across all steps group uses `n: 0` and follows every numbered step.

Each distinct goal item must appear in one step and have a published item row at the time
the steps are shown. Missing or conflicting placement, a missing row or an invalid step list
leaves the goal flat with `steps: []`. The goal and its available items stay on the page.
The page derives each count from the items listed at that level and uses each item once
per goal. The API carries the rows and their membership.

The parser also accepts optional item dependencies, summaries, checklists, reasons and step
numbers, and optional ask kinds and item IDs. A session reference can still be a board key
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
uses. A matching review rule takes precedence when several sources name the same ask.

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
