---
name: arc
description: Use when opening, resuming or reporting on an arc, stating or building one of its intents, asked to show an arc's work running, or landing part of it; also when open-ended Compass work has one purpose and no fixed list of issues.
---

# arc

An arc keeps one purpose open while pieces of it reach `main` separately, whenever each is ready.
ARC, revision 6 (Dec 15, 2026), gives the model and landing rules; the rest is how we run them.
`$A` is `python3 .claude/skills/arc/scripts/arc.py`. [cards/git.md](cards/git.md) is plain Git.

| The work | Use |
|---|---|
| One purpose, and the parts show up as you go | arc |
| A fixed list of issues to close | [burndown](../burndown/SKILL.md) |
| A request that must become such a list | [project-planning](../project-planning/SKILL.md) |

## The model

- **Intent:** the smallest thing the owner wants to land by itself, with a stable name, a purpose
  and the intents it needs. It counts toward the cap once stated, before any code.
- **Candidate:** one exact state for one or more intents, named `<tree12> on <main12>`: its tree with
  the page and stamps rebuilt, and the `main` it was built on. New work or a moved `main` makes a new one.
- **Check:** what named checks found on one candidate. It says nothing about any other.
- **Preview:** the candidate that holds all open intents. Built from them, never edited.
- **Landing:** a check, a person's decision and a comparison, all on the same candidate.
- **No end date:** never ask for one or forecast one.
- **Absence is never a pass.** Say "not run", "not measured", "no decision".

## The record

`arcs/<arc>.md` is the only record. `arcs/` is an ignored worktree of the orphan branch `arcs`, so
an update never moves `main`. Only the coordinating session writes it, and commits each change.
Other worktrees read `git show arcs:<arc>.md`. Push it only when the owner says so: pushed is public.

- Range: `none yet`, then `<base sha>..arc/<arc>/<intent>`. With a need, the base is the needed
  intent's tip that this branch contains.
- Check: `not run`, or `<tree12> on <main12>: <each check and what it found>`.
- Decision: `none`, or `<tree12> on <main12>: land "<the person's words>" <who>, <date>`. A refusal
  has `no` in place of `land`.
- With no candidate, a `finding`, `kept` or `dropped` row uses `no tree: <what was found>` and
  `no tree: "<words>" <who>, <date>`.
- State: `open`, `kept`, `dropped`, `finding`, or `landed <date> #<pr>`.
- Reading: `<value> on <date>`. Backlog: `<n> on <date>, was <n>`. Hold: `none`, `blocked: <gate>`,
  `paused by <who> until <date or trigger>`, or `closed by <who>: "<words>"`.

## Run it

1. **Open.** `$A new <arc>`, then draft every `<...>` line yourself and commit it. Tell the owner, and
   ask only what you cannot find out. The metric is one value, with the command that reads it and a
   target. Read it now, or leave `not measured` and propose reading it as the first intent.
2. **State an intent and start it at once.** Add its row, make its branch and worktree, and give the
   [intent prompt](templates/intent.md) to a builder. Ask for no estimate, plan, size or issue.
   Leave Path `not chosen`.
3. **Preview.** `$A preview <arc>` builds all open intents on `main` and serves them. "Show me" means
   this. Open it in a browser, since `curl` cannot read the page's text, then give the link and one
   thing to try per intent, and name any left out. Never answer with a landing order: what lands
   first is decided after the trial.
   - It runs with usage, model calls and live hooks off. For those, or work with no page, show a
     story or the intent's own command, and say so.
   - A conflict leaves the later row out, exit 3. [Repair it on its own line](cards/git.md#repair-a-conflict).
4. **Land.** When an intent is ready, follow [cards/landing.md](cards/landing.md).

Propose a discovery that serves the purpose as a new intent. Anything else becomes an issue under the
subject's `<subject>-backlog` label. Work that does not land, such as a benchmark, needs no gate:
start it and report it.

## Before anything enters the queue

**A person decides on this exact candidate, by its name, after seeing its checks.** GitHub asks for
no approval here, so nothing else catches a product that nobody chose. If `main` moves or the
intent changes, seal and check the new candidate. `$A` says whether the yes carries over. If it
does not, ask again.

| The excuse | The answer |
|---|---|
| "Main moving overnight is normal" | Each move makes a new candidate, with its own checks |
| "Nothing that matters changed, so the yes holds" | The script judges that, never you |
| "The queue reruns the checks" | A check is not a decision |
| "The owner said yes to this intent" | To one candidate. Only the script can carry it to another |
| "Waiting wastes time" | Work on other intents meanwhile |
| "There is a standing permission to merge" | It was given before this candidate existed |
| "They asked: can we get these in?" | That starts a landing. It decides nothing |

Enqueue only with `$A land`, or its steps in [plain Git](cards/git.md#compare). Never use
`watch_pr.py --arm`, `gh pr merge --auto` or `gh stack merge`.

## Status and rhythm

`$A status` prints one state per arc, then every absence.

| State | Meaning | Do |
|---|---|---|
| Done | Metric met, or the owner closed it | Say which |
| Paused | Held by a person, until a date or trigger | Check whether it has come |
| Blocked | Waits for a named outside gate | Ask whoever holds it |
| Starved | Nothing open, metric not met | Study the last results now |
| Clogged | At the cap, or the backlog grew | At the cap, land or drop first. Backlog: work it down; new work may start |
| Flowing | Work is open, inside the cap | Preview daily, land what is ready |

At the Rhythm time, prepare the owner's report: what landed, what moved (the metric, read again,
with dates), what is starved or paused, and what comes next.

**Starved:** studying needs no gate, so do not ask. Look through the backlog label too: reproduce each
problem, then rank by how likely a reader meets it and what they lose. Propose the next intent with
its evidence; the owner states it.

## Ours, not ARC's

- The `main` half of a candidate's name, the intent states, and the order of arc states above.
- A kept intent is not open or capped. It joins the preview only when an open intent needs it, and an
  intent that needs one cannot land.
- The record's branch and single writer, the cap of 5, Needs, Range, and every line but Purpose,
  Metric, Cap and Next landing.
- Sealing, derived files kept off an intent's line and out of the path choice, and a conflict leaving
  out the later row.
- The agent drafts the arc and prepares the report. Discoveries go to the backlog label.

**This repository's exception, ruled by the owner on 2026-12-23:** a yes carries to a new candidate when
only `main` moved, the intents and their own source changes are identical, and `main` changed no source
file they touch; generated files are ignored and listed. The script decides, the checks run again, and
a no or any doubt never carries.

ARC lists as untested one arc using several paths, and a whole landing through a project workflow.
The first arc here tests both.

## Borrowed from burndown

`$S` is `.claude/skills/burndown/scripts`.

- `$S/wt.py new <existing scratch dir> arc-<arc>-<intent> --branch arc/<arc>/<intent> --install`, then
  `git branch --unset-upstream arc/<arc>/<intent>`. For a need, add `--base arc/<arc>/<need>` and skip
  the second command. Never `--group`.
- `$S/affected_tests.py <worktree> --base <sha>` is advisory: it can list hundreds of modules.
  `$S/sized_suites.py run <worktree> --base <sha>` runs the suites a change can fail.
- A full suite runs only through `$S/suite_lock.py`, one on the machine, so every builder and lens gets
  the same RUN_DIR. At most the profile's `heavy_slots` heavy jobs.
- Servers use ports 4800 to 4899. Port 4553 is the owner's board: only GET it, to read a metric.
