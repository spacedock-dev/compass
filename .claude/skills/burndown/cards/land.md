# Submit and land

AGENTS.md "Parallel Work" owns the queue rules; this card orders the steps.

## Before opening

- `python3 $S/surface_lock.py claim <run-dir> <g>` records the group's surfaces from its diff.
  `can-queue <run-dir> <g>` says if it is first in line on each serial surface; one that must wait
  builds and reviews, then waits unopened. `can-stack <run-dir> <g> --on <parent>` refuses a
  parent in REVIEW or FIX.
- Check an independent PR against `git merge-base origin/main HEAD`, so a moved `main` cannot make
  it seem to edit the page. Web-surface edits it needs wait under `Needs the page line`.
- **Zero-call replay** of the scope's named real sessions: you, never a delegate, run
  `$S/replay.py` on the group's head, `--baseline` the last run (the first on `main`). Its files
  stay on the machine. Record each session's level, sentence, step and staleness
  (`run_state.py set <run-dir> groups.<g>.replay <out>`). A model call fails it; an unintended diff
  blocks the PR.

## Stacks

- Two or three layers per slice. An upper slice stays on its known base until the lower lands,
  then restacks onto `main`; a layer built beside its lower one restacks onto it once `can-stack`
  allows, then is checked again. Builders commit and stop before any restack.
- New: `gh stack init --base main <b1>`, commit, `gh stack add <b2>`. Existing branches:
  `gh stack init --base main <b1> <b2>`, then `gh stack rebase`. A PR already in a native stack:
  `gh stack checkout <pr-url>` (a bare number reads as a stack number).
- `gh stack submit --auto --open` opens a ready PR for every layer without one. Submit a reviewed
  layer before adding an unreviewed one above it, unless that one makes it reachable. Then update
  with `gh stack push`.
- Push a lower layer and open its PR once it verifies; walk the board while CI runs.
- Open PRs become one stack with `gh stack link <bottom> … <top>`, landed in one queue run. Never
  link onto a queued PR.
- Independent PR: `git push -u origin HEAD`, then `gh pr create --title … --body-file …`.

## Titles and bodies

Set each with `gh pr edit <n> --title … --body-file <file>`, scratch files named per branch.
Titles follow AGENTS.md "PR Workflow". Bodies carry the adapter's issue links (finishing links on
the finishing layer only) and a `## Verification` section: what ran, what it said.
Read PR numbers with `gh pr list --head <branch>`, from stdout only.

## Fix a lower layer

Commit the fix, then run `$S/restack.sh` with the profile's restack values in an idle worktree,
oldest parent tip saved first, layers bottom-up; it rebuilds generated files and stops on a source
conflict. Then:

- A tree identical to a verified head (`git diff <verified> HEAD` is empty) stays verified.
- After a delegate resolves a conflict, compare each affected file with both sides for shrinkage.
- Check the exit status and branch before any push; grep renamed symbols in upper layers.
- When `main` moves and no lens is reading: `gh stack sync`. `Sync aborted` exits 0 having pushed
  nothing; `gh stack checkout <pr-url>` and sync again. Check each pushed head
  (`gh pr view <n> --json headRefOid`) is the local tip before waiting on CI.

## Watch and land

From the repository root, in the background, per PR:
`python3 $S/watch_pr.py OWNER/REPO <n> --run-dir <run-dir> --group <g> [--arm]`. Its docstring says
when a head is green; only required checks go red. `--arm` enqueues an independent PR then, never
at creation. Set `groups.<g>.stage QUEUED` once queued.

Land when every PR being landed is ready: `git fetch origin main:main`; current-head checks green;
`mergeStateStatus` `CLEAN` (`UNKNOWN`: ask again; `BLOCKED` with green checks: an open thread or
missing approval; `DIRTY`: rebase and re-verify); every thread resolved, Copilot's included.

- Stack: `gh stack merge --squash --yes`, or `gh stack merge <pr> --squash --yes` up to that layer
  (check `gh stack view` that no stack has that number). Enqueue at most five consecutive entries.
  After a partial landing, `gh stack sync` and wait for CI on the new heads.
- Independent PR: `watch_pr.py --arm`, or `gh pr merge <n> --squash` once it reports `ci_green`.
- Independent groups ready within minutes of each other land together, one stack or back to back,
  so one queue run builds them; do not arm each as it greens.
- No merge queue: see the profile.
- Done means `MERGED`, not a returned command. Then `gh stack sync --prune`;
  `surface_lock.py next <run-dir>` names who rebases and regenerates stamps.
- Fix an ejected entry on its branch, re-verify the new head, merge again.
- After a stack lands, check independent PRs on its story files for conflicts.

Never, on a stacked branch: `gh pr merge`, `gh pr update-branch`, a plain rebase onto `main`,
`--delete-branch`, or the "Rebase stack" button. A PR based on a feature branch outside a native
stack closes when that base is deleted.

Then `groups.<g>.stage LANDED` and go to [reconcile](reconcile.md).
