# Submit and land

AGENTS.md "Parallel Work" owns the queue rules; this card is the order of operations.

## Before opening

- `python3 $S/surface_lock.py claim <run-dir> <g>` records the group's surfaces from its diff.
  `can-queue <run-dir> <g>` says whether it is first in line for each serial surface; a group that
  must wait builds and reviews, then waits unsubmitted. `can-stack <run-dir> <g> --on <parent>`
  refuses a parent still in REVIEW or FIX.
- An independent PR is checked against `git merge-base origin/main HEAD`, so a moved `main` cannot
  make it look like it edits the page. Web-surface edits it needs wait for the page line, listed
  under `Needs the page line`.

## Stacks

- Two or three layers per slice. Keep an upper slice on its known base until the lower slice
  lands, then restack it onto `main`. A layer built beside its lower layer is restacked onto it
  once `can-stack` allows, then checked again. Builders commit and stop before any restack.
- New: `gh stack init --base main <b1>`, commit, `gh stack add <b2>`. Existing branches:
  `gh stack init --base main <b1> <b2>`, then `gh stack rebase`. A PR already in a native stack:
  `gh stack checkout <pr-url>` (a bare number is read as a stack number).
- `gh stack submit --auto --open` opens a ready PR for every layer without one. Submit a reviewed
  layer before adding an unreviewed one above it, unless it waits for the layer that makes it
  reachable. Afterwards update with `gh stack push`.
- Push a lower layer and open its PR once it verifies; walk the board while CI runs.
- Open PRs become one stack with `gh stack link <bottom> … <top>`, landed in one queue run. Wait
  for a queued PR to land before linking another onto it.
- An independent PR: `git push -u origin HEAD`, then `gh pr create --title … --body-file …`.

## Titles and bodies

`submit` names PRs after branches, so set each with `gh pr edit <n> --title … --body-file <file>`,
scratch files named per branch. Titles follow AGENTS.md "PR Workflow". Bodies carry the adapter's
issue links (finishing links only on the layer that finishes the issue) and a `## Verification`
section saying what ran and what it said. Read PR numbers with `gh pr list --head <branch>`, from
stdout only.

## Fix a lower layer

Commit the fix, then run `$S/restack.sh` with the profile's restack values in an idle worktree,
oldest parent tip saved first, layers bottom-up. It rebuilds generated files from source and stops
on a source conflict. Then:

- A tree byte-identical to a verified head (`git diff <verified> HEAD` is empty) keeps its
  verification.
- After a delegated conflict resolution, compare every affected file with both sides for shrinkage.
- Check the exit status and the branch before any push. Grep renamed symbols in the upper layers.
- When `main` moves and no lens is reading: `gh stack sync`. `Sync aborted` exits 0 having pushed
  nothing; import with `gh stack checkout <pr-url>` and sync again. Confirm each pushed head
  (`gh pr view <n> --json headRefOid`) is the local tip before waiting on CI.

## Watch and land

From the repository root, in the background, one per PR:
`python3 $S/watch_pr.py OWNER/REPO <n> --run-dir <run-dir> --group <g> [--arm]`. A head is green only
when every check completed and every job log was read, no test passed only on retry in a touched
module, every other retry has a flaky-ledger row, and a macOS job passed when `ci_scope.py` asks for
one, and only required checks go red. `--arm` enqueues an independent PR then, and only then;
never arm at creation. Set `groups.<g>.stage QUEUED` once queued.

Land when every PR being landed is ready: `git fetch origin main:main`; current-head checks green;
`mergeStateStatus` `CLEAN` (`UNKNOWN`: ask again; `BLOCKED` with green checks: an open thread or a
missing approval; `DIRTY`: rebase and re-verify); every thread resolved, Copilot's included.

- Stack: `gh stack merge --squash --yes`, or `gh stack merge <pr> --squash --yes` to land up to that
  layer (check `gh stack view` that no stack has that number). Enqueue at most five consecutive
  entries. After a partial landing GitHub retargets the rest: `gh stack sync`, then wait for CI on
  the new heads.
- Independent PR: `watch_pr.py --arm`, or `gh pr merge <n> --squash` once it reports `ci_green`.
- No merge queue: see the profile.
- Done means `MERGED`, not a returned command. Then `gh stack sync --prune`, and
  `surface_lock.py next <run-dir>` names who rebases and regenerates stamps next.
- An ejected entry is fixed on its branch, re-verified on the new head, and merged again.
- After a stack lands, check independent PRs touching its story files for conflicts.

Never, on a stacked branch: `gh pr merge`, `gh pr update-branch`, a plain rebase onto `main`,
`--delete-branch`, or the server-side "Rebase stack" button. A PR based on a feature branch
outside a native stack closes when that base is deleted.

Then `groups.<g>.stage LANDED` and go to [reconcile](reconcile.md).
