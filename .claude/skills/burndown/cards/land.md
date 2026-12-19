# Submit and land

AGENTS.md "Parallel Work" owns the queue rules; this card orders the steps.

## Before opening

- `python3 $S/surface_lock.py claim <run-dir> <g>` records diff surfaces. Recheck actual paths
  and Codex callers against plan including fixes. Stop and ask again if impact changes.
- `can-queue <run-dir> <g>` must place you first on every serial surface before ready or queue,
  but a draft may open while waiting. `can-stack <run-dir> <g> --on <parent>` refuses parents in REVIEW or FIX.
- Check independent diffs from `git merge-base origin/main HEAD`. Hold needed web edits under
  `Needs the page line`.
- **Zero-call replay**: personally run `$S/replay.py` locally on named real sessions at group head,
  `--baseline` last run (first on `main`). Keep files local. Record levels, sentences, steps and
  staleness (`run_state.py set <run-dir> groups.<g>.replay <out>`). Model calls fail replay.
  Unintended diffs block ready.

## Stacks

- Keep dependent drafts together across hand-backs, never queue the base first within a slice
  of two or three. Hold upper slices on known bases until lower lands, then restack onto `main`.
  Restack parallel layers on parents after review when `can-stack` allows, then recheck.
  Builders commit and stop before restacks.
- New: `gh stack init --base main <b1>`, commit, `gh stack add <b2>`. Existing branches:
  `gh stack init --base main <b1> <b2>`, then `gh stack rebase`. A PR already in a native stack:
  `gh stack checkout <pr-url>` (a bare number reads as a stack number).
- At hand-back `gh stack submit --auto` opens missing drafts. Update via `gh stack push`.
- Link open PRs via `gh stack link <bottom> … <top>`. Never link onto a queued PR.
- Independent PR: `git push -u origin HEAD`, then `gh pr create --draft --title … --body-file …`.

## Titles and bodies

Use branch-specific scratch files with `gh pr edit <n> --title … --body-file <file>`.
Follow AGENTS.md "PR Workflow". Include adapter links (finishing links only on final layer)
and `## Verification` with commands and results. Read numbers only from
`gh pr list --head <branch>` stdout.

## Fix a lower layer

Save oldest parent tip first. After fixing, run `$S/restack.sh` bottom-up in an idle worktree
with profile values. It rebuilds generated files and stops on source conflicts or page bounds
to re-measure (`$S/resolve_page.py`). Compare delegate resolutions against both sides for
shrinkage. Grep renamed symbols above. Empty `git diff <verified> HEAD` retains verification.

## Final heads

Wait for all layers in the slice to finish review and fixes.
No main sync or rebase through REVIEW and FIX, even between lenses. At SUBMIT before ready
or arming, fetch main and integrate once if needed: `gh stack sync` or rebase an independent branch.
`Sync aborted` exits 0 without pushing. Run `gh stack checkout <pr-url>` and retry.
Regenerate affected files, reassess stamps and claims, rerun checks, probes and replay.
Check exit status and branch before any push. Push updated heads.
Confirm each `gh pr view <n> --json headRefOid` matches local tip before waiting on CI.
Only then `gh pr ready <n>`.

## Watch and land

Background each PR from repo root:
`python3 $S/watch_pr.py OWNER/REPO <n> --run-dir <run-dir> --group <g> [--arm]`.
Docstring defines green. Only required checks go red. `--arm` queues independent PRs
on green, never at creation. Set `groups.<g>.stage QUEUED` when queued.

Land when every PR being landed is ready: `git fetch origin main:main`; current-head checks green;
`mergeStateStatus` `CLEAN` (`UNKNOWN`: ask again; `BLOCKED` with green checks: an open thread or
missing approval; `DIRTY`: rebase and re-verify); every thread resolved, Copilot's included.

- Merge the whole ready stack once with `gh stack merge --squash --yes`,
  at most five consecutive entries. If splitting is necessary use `gh stack merge <pr> --squash --yes`
  through that PR (exclude stack number collisions via `gh stack view`), then `gh stack sync`
  after partial landing and wait for new CI.
- Independent PR: `watch_pr.py --arm`, or `gh pr merge <n> --squash` once it reports `ci_green`.
- Batch independent PRs ready minutes apart back to back for one queue run. Do not arm singly.
- No merge queue: follow the profile and AGENTS.md.
- Done means `MERGED`, not a returned command. Then `gh stack sync --prune`;
  `surface_lock.py next <run-dir>` names the next unit for Final heads at SUBMIT.
- Fix an ejected entry on its branch, re-verify the new head, merge again.
- After a stack lands, check independent PRs on its story files for conflicts.

Never, on a stacked branch: `gh pr merge`, `gh pr update-branch`, a plain rebase onto `main`,
`--delete-branch`, or the "Rebase stack" button. A PR based on a feature branch outside a native
stack closes when that base is deleted.

Then `groups.<g>.stage LANDED` and go to [reconcile](reconcile.md).
