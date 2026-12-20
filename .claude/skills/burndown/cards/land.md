# Submit and land

AGENTS.md "Parallel Work" governs queues.

## Before opening

- `python3 $S/surface_lock.py claim <run-dir> <g>` records diff surfaces.
  If the fingerprint read fails, the old claim stands. Retry with `--repo <checkout>`.
  Recheck actual paths and Codex callers against plan including fixes. Stop and ask again
  if impact changes.
- `can-queue <run-dir> <g>` requires first place on each serial surface to ready or queue,
  not to draft. `can-stack <run-dir> <g> --on <parent>` refuses parents in REVIEW or FIX.
- Check independent diffs from `git merge-base origin/main HEAD`. Hold web edits under
  `Needs the page line`.
- **Zero-call replay**: personally run `$S/replay.py` locally on named real sessions at group head,
  `--baseline` last run (first on `main`). Keep files local. Record levels, sentences, steps and
  staleness (`run_state.py set <run-dir> groups.<g>.replay <out>`). Model calls fail replay.
  Failed replay or unintended diff blocks ready.

## Stacks

- Keep dependent drafts together across hand-backs, never queue the base first within a slice
  of two or three. Hold upper slices on known bases until lower lands and Final heads allows sync.
  Open parallel drafts separately. Restack on parents after review if `can-stack` allows. Recheck.
  Builders commit and stop before restacks.
- New: `gh stack init --base main <b1>`, commit, `gh stack add <b2>`. Existing:
  `gh stack init --base main <b1> <b2>`. Only for permitted restacks use `gh stack rebase --no-trunk`.
  Stacked: `gh stack checkout <pr-url>` (bare number = stack).
- At hand-back `gh stack submit --auto` opens missing drafts. Update: `gh stack push`.
- Link open PRs via `gh stack link <bottom> … <top>`. Never link onto a queued PR.
- Independent PR: `git push -u origin HEAD`, then `gh pr create --draft --title … --body-file …`.

## Titles and bodies

Use per-branch scratch files for `gh pr edit <n> --title … --body-file <file>`.
Follow AGENTS.md "PR Workflow". Include adapter links (finishing links only on the layer finishing each issue)
and `## Verification` with commands and results. Read numbers only from
`gh pr list --head <branch>` stdout.

## Fix a lower layer

Save oldest parent tip first. After fixing, run `$S/restack.sh` bottom-up in an idle worktree
with profile values. It regenerates files and stops on source conflicts or page bounds
to re-measure (`$S/resolve_page.py`). Compare delegate resolutions against both sides for
shrinkage. Grep renamed symbols above. Empty `git diff <verified> HEAD` keeps verification.

## Final heads

Every sync must wait for review and fixes on all branches it touches.
Wait for all layers in the slice to finish review and fixes.
No main sync or rebase through REVIEW and FIX, even between lenses. At SUBMIT before ready
or arming, fetch main and integrate once if needed: `gh stack sync` or rebase an independent branch.
`Sync aborted` exits 0 without pushing. Run `gh stack checkout <pr-url>` and retry.
Regenerate affected files, reassess stamps and claims, rerun checks, probes and replay.
Check exit status and branch before any push. Push updated heads.
Check each `gh pr view <n> --json headRefOid` matches local tip before waiting on CI.
Only then `gh pr ready <n>`.

## Watch and land

Background per PR at repo root:
`python3 $S/watch_pr.py OWNER/REPO <n> --run-dir <run-dir> --group <g> [--arm]`.
Docstring defines green. Only required checks go red. `--arm` queues independent PRs
on green, never at creation. Set `groups.<g>.stage QUEUED` when queued.

Land when all target PRs are ready: `git fetch origin main:main`; current-head checks green;
`mergeStateStatus` `CLEAN` (`UNKNOWN`: ask again; `BLOCKED` with green checks: an open thread or
missing approval; `DIRTY`: rebase and re-verify); every thread resolved, Copilot's included.

- Merge the whole ready stack once with `gh stack merge --squash --yes`,
  at most five consecutive entries. If needed split via `gh stack merge <pr> --squash --yes`
  through that PR (exclude stack number collisions via `gh stack view`).
  After partial landing defer `gh stack sync` to Final heads and await new CI.
- Independent PR: `watch_pr.py --arm`, or `gh pr merge <n> --squash` once it reports `ci_green`.
- Batch independent PRs ready minutes apart back to back in one run. Never arm singly.
- No merge queue: follow the profile and AGENTS.md.
- Done means `MERGED`, not a returned command. Only after the whole stack lands run `gh stack sync --prune`.
  `surface_lock.py next <run-dir>` names the next unit for Final heads at SUBMIT.
- On ejection fix on-branch, re-verify HEAD and retry.
- After landing check independent PRs sharing stack stories for conflicts.

Never, on a stacked branch: `gh pr merge`, `gh pr update-branch`, a plain rebase onto `main`,
`--delete-branch`, or the "Rebase stack" button. Outside native stacks, deleting a feature base closes its PRs.

Then `groups.<g>.stage LANDED` and go to [reconcile](reconcile.md).
