---
name: project-planning
description: Use when turning a request, audit or backlog into a Compass GitHub project, milestone or set of issues, when adding issues to one, or when a project has to be made ready for the burndown skill.
---

# project-planning

Write a project that ends. The [burndown](../burndown/SKILL.md) skill freezes whatever it is given
and closes it, so the finish line, the order and the proof are settled here, before anyone builds.

For a Linear target, `sync-project` owns the page shapes; apply the issue contract below by hand.

## 1. Settle the finish line

Write one sentence of outcome for the reader, then **Done when**: observations a person could make
once and stop. "No bad file ever breaks the board" has no end. "Each of the ten collectors passes
the 12-case bad-file kit, and an unreadable file costs only its own row" has one.

If the honest goal has no end, plan the first slice that does, and say what the next slice would be.

## 2. Reproduce, then rank

- Reproduce each problem and put the evidence in its issue. One you could not reproduce goes to the
  backlog, or becomes one issue whose acceptance is "reproduced and fixed, or closed with the probe
  that shows it holds".
- Rank by **likelihood** (seen in real use, reachable, or only in theory) and **impact** (what the
  reader loses). Only in theory with a small impact stays in the backlog, not the project.
- Look for the class before writing issues. Problems with one cause become one issue that states the
  rule and lists the places to sweep. Five issues listing examples of one rule get five fixes and a
  sixth example.

## 3. Lay out the milestones

In this order, leaving out what does not apply. Each description says what done means.

| Milestone | Holds |
|---|---|
| Shape | One issue per owner decision, each with a recommendation. Anything it settles is blocked by it |
| Guardrails | The test or check that proves the rule and stops it coming back. Before the work it guards |
| Build | The work, split so each issue can land alone |
| Verify | Proof on real use, against the Done when. Blocked by the Build issues it proves |

Keep it under 30 issues. Over 40 is two projects. One project per board: a second goal gets its own.

## 4. Give discoveries a home outside the project

Reviews always find older problems. The project readme carries this section. Use the label an
earlier project of the same subject used, or name one `<subject>-backlog` (step 6 creates it):

```markdown
## Found along the way

Problems that were already there go to issues labelled `<label>`, off this board and its
milestones. They are the raw material for the next project, not part of this one's Done when.
```

A "late finds", "follow-ups" or sweep milestone inside the project is the same as no finish line,
even when the owner asks for discoveries to be handled. Handle them by filing and ranking them, and
offer the next project once this one closes.

## 5. Write the issues

```markdown
<What happens today, who notices and when. The evidence.>

**Priority: high.** Likelihood: seen in real use. Impact: every other row of that tool vanishes.
**Size: M.**

## Rule
<What is true afterwards, as a rule. Then two or three examples.>

## Where
<Files, routes, screens to sweep, in backticks, and the command that lists them. Check they exist.>

## Bounds
<The set the rule covers and how it was listed. What Compass says for input outside it.
What this issue leaves out.>

## Acceptance
- <An observation>. Verified by: <the test, probe or walk that shows it>.
```

- A decision issue has `## Decide`, `## Recommendation` and `## Acceptance` instead.
- Sizes are XS, S, M and L. Split an L if its parts can land apart.
- `Where` is what lets the burndown put issues that share files into one pull request.
- Order comes from native `blocked by` links, never from text.

## 6. Check, ask, create

1. Write a JSON draft: `{"title", "readme", "milestones": [{"title", "description"}], "issues":
   [{"id", "title", "body", "milestone", "blocked_by": [ids]}]}`.
2. `python3 .claude/skills/project-planning/scripts/check_project.py --draft <file>`. Fix each gap by
   settling what it asks, not by adding the words it looks for. Read the notes and decide. It sees
   what is missing, not what is wrong: check paths, counts and issues that overlap yourself. Issues
   here are public, so run `python3 scripts/validate_plugins.py --public-text <file>` on each body.
3. Show the owner the finish line, the milestones with counts, the ranking, what was left out and
   each Shape decision with its recommendation. A ruling given now closes its issue before the
   burndown starts. Create nothing until they say yes.
4. Create the backlog label, milestones, issues and `blocked by` links, then the project and its
   items, and set the readme.
5. Run `check_project.py --project OWNER/N` on what was created. Hand over at 0 gaps.

The burndown runs the same check when it plans and refuses to start on gaps the owner has not
accepted.

## Adding to a project that is being burned down

Its scope is frozen. File the issue under the backlog label and tell the owner. It joins only when
they say so about that issue, through the burndown's `admit`.

## Planning from the backlog

List the label's open issues, drop what no longer reproduces, group by cause, rank, then start at
step 1. The project takes the groups worth finishing. The rest stay in the backlog.
