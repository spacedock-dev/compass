# Submit and land

## Before opening

- `python3 $S/surface_lock.py claim <run-dir> <g>` records surfaces.
  If the fingerprint read fails, the old claim stands. Retry with `--repo <checkout>`.
  Recheck paths and Codex callers including fixes. Stop and ask again if impact changes.
- Drafts skip `can-queue <run-dir> <g>`. Ready and queue need first place on serial
  surfaces and shared fingerprint sources.
  `can-stack <run-dir> <g> --on <parent>` refuses parents in REVIEW or FIX.
- Diff independent PRs from `git merge-base origin/main HEAD`. Hold web edits under
  `Needs the page line`.
- **Zero-call replay**: personally run `$S/replay.py` locally on named real sessions at group head,
  `--baseline` last run (first on `main`). Keep files local. Record levels, sentences, steps and
  staleness (`run_state.py set <run-dir> groups.<g>.replay <out>`). Model calls fail replay.
  Failed replay or unintended diff blocks ready.

## Stacks

- Keep dependent drafts together across hand-backs, never queue the base first within a slice
  of up to five. Hold upper slices until Final heads after lower lands.
  Builders stop before restacks. Open parallel drafts separately.
  Restack on parents after review if `can-stack` allows. Recheck.
- New: `gh stack init --base main <b1>`, commit, `gh stack add <b2>`. Existing:
  `gh stack init --base main <b1> <b2>`. Only for permitted restacks use `gh stack rebase --no-trunk`.
  Stacked: `gh stack checkout <pr-url>` (bare number = stack).
- At hand-back open drafts with `gh stack submit --auto`. Update: `gh stack push`.
- Link open PRs via `gh stack link <bottom> … <top>`. Never link onto a queued PR.
- Independent PR: `git push -u origin HEAD`, then `gh pr create --draft --title … --body-file …`.

## Titles and bodies

Use per-branch files for `gh pr edit <n> --title … --body-file <file>`.
Follow AGENTS.md "PR Workflow". Include adapter links (finishing links only on the layer finishing each issue)
and `## Verification` with commands and results. Read numbers only from
`gh pr list --head <branch>` stdout.

## Fix a lower layer

Save oldest parent tip. Run `$S/restack.sh` bottom-up in an idle worktree
with profile values. It stops for source conflicts or page bounds (`$S/resolve_page.py`).
Compare delegate resolutions against both sides for
shrinkage. Grep renamed symbols above. Empty `git diff <verified> HEAD` keeps verification.

## Final heads

For fingerprint edits wait for any other armed or queued fingerprint stack or PR to land.
Every sync must wait for review and fixes on all branches it touches.
Wait for all layers in the slice to finish review and fixes.
No main sync or rebase through REVIEW and FIX, even between lenses. At SUBMIT before ready
or arming, fetch main and integrate once if needed: `gh stack sync` or rebase an independent branch.
`Sync aborted` exits 0 without pushing. Run `gh stack checkout <pr-url>` and retry.
The coordinator refreshes stamps once after the final rebase, bottom-up per affected head
(profile, Restack values). Rebuild, reassess stamps and claims, rerun checks, probes and replay.
Check exit status and branch before pushing. Push updated heads.
Check each `gh pr view <n> --json headRefOid` matches local tip before waiting on CI.
Only then `gh pr ready <n>`.

## Watch and land

Check before arming or merging: at most one fingerprinted PR per merge group unless
they land as one stack.

Background per PR at repo root:
`python3 $S/watch_pr.py OWNER/REPO <n> --run-dir <run-dir> --group <g> [--arm]`.
`--arm` queues independent PRs on required green, never at creation. Set `groups.<g>.stage QUEUED` when queued.

All targets ready, `git fetch origin main:main`; current-head checks green;
`mergeStateStatus` `CLEAN` (`UNSTABLE`: fine with only macOS left; `UNKNOWN`: ask again;
`BLOCKED` on green: open thread or no approval; `DIRTY`: rebase, re-verify); every thread
resolved, Copilot's too.

- Merge the whole ready stack once with `gh stack merge --squash --yes`,
  at most five consecutive entries. If needed split via `gh stack merge <pr> --squash --yes`
  through that PR (exclude stack number collisions via `gh stack view`).
  After partial landing defer `gh stack sync` to Final heads and await new CI.
- Independent PR: `watch_pr.py --arm`, or `gh pr merge <n> --squash` once `ci_green`.
- Batch other independent PRs ready minutes apart.
- No merge queue: follow the profile and AGENTS.md.
- Require `MERGED`. Only after the whole stack lands run `gh stack sync --prune`.
  `surface_lock.py next <run-dir>` names the next unit for Final heads at SUBMIT.
- On ejection fix on-branch, re-verify HEAD and retry.
- After landing check independent PRs sharing stack stories for conflicts.

Never, on a stacked branch: `gh pr merge`, `gh pr update-branch`, a plain rebase onto `main`,
`--delete-branch`, or the "Rebase stack" button. Outside native stacks, deleting a feature base closes its PRs.

Set `groups.<g>.stage LANDED`, then [reconcile](reconcile.md).
