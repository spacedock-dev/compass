# Cleanup

Run at every stop and at closeout. Tear down what this run made without asking; count what else is
left and ask the owner about that.

## The ledger

`<run-dir>/ledger.jsonl` is the proof that this run started something. `dispatch.py` records job
pids, `wt.py` records worktrees, and the supervisor records itself. Record anything else when you
create it: `run_state.py ledger <run-dir> created branch <name> pr=<n>`, and likewise `port`, `ref`
and `monitor`. An orphan adopted from an earlier run is recorded with `adopted` when adopted.
Name prefixes repeat across runs; only the ledger says whose a thing is.

## Tear down this run

```bash
python3 $S/supervise.py stop <run-dir>
python3 $S/wt.py teardown <run-dir>
```

`teardown` stops ledger processes by pid and start time (a reused pid is left alone), then removes
ledger worktrees through the same refusals as `wt.py remove`, and lists branches and other items.

- `wt.py remove` refuses a worktree with modified or untracked files, commits on no remote branch
  (unless the PR is `MERGED`), an open PR, a live process inside it, a running job that names it, or
  a lens whose group is still in REVIEW or FIX. `--salvage <dir>` copies untracked files out first;
  only then does it force. It pauses between removals, because mass deletion wakes the indexers.
- After a capped kill, `wt.py sweep <run-dir> <worktree> --dry-run`, then without `--dry-run`. It
  works only in a worktree the ledger owns and stops only processes this run started (ledger pids,
  their trees, and anything carrying the run's `BURNDOWN_RUN_DIR`). Check the recorded port's
  listener too: a dev server can leave its process group.
- Delete a branch only when `gh pr view <branch> --json state` says `MERGED`; a squash merge leaves
  its commits off `main`, so `git branch -d` always refuses here. Delete backup refs this run made.
- Then `git worktree prune`, and `gh stack sync --prune` from a stack worktree before removing it.
- Stop each named subagent once it has delivered (in Claude Code, `TaskStop`).

## Count what else is left

`python3 $S/wt.py census --run-dir <run-dir>` lists worktrees under `.claude/worktrees/` the ledger
does not own, and orphaned processes (parent pid 1, over an hour old) that look like test runners,
servers, `codex` or `agy` and run from a `.claude/worktrees/` path or carry this run's marker. It
prints pid, name, CPU time and start, never a command line. Add merged local branches with no worktree, spare-port listeners (`lsof -nP -iTCP
-sTCP:LISTEN`), and scratch directories older than a week.

Never count or touch: the owner's dashboard on port 4553, `git stash`, a `.spacedock-state`
worktree, the main checkout, another author's branch, the Codex app-server daemons, or a process
you cannot name. A process holding files open in a worktree is not proof of use until you name it.

## Ask once

One question per category that has candidates, with the counts, recommendation first. A category
with none is reported, not asked. The answer covers this run only.

| Category | Options |
|---|---|
| Older worktrees | Remove the clean ones (Recommended); only those whose branch merged; keep them |
| Merged branches | Delete them (Recommended); keep them |
| Orphaned processes | Stop the named ones (Recommended); show me each first; leave them |
| Spare-port listeners | Stop them (Recommended); leave them |
| Old scratch | Remove those older than a week; keep them (Recommended, a hand-back may be unread) |

Stop a process with TERM, confirm it is gone, and use KILL only after a TERM that did not take.

## Report

What was removed by category and count, what was kept and why (dirty, unmerged, unnamed, excluded),
and what the owner skipped. Then quote `git worktree list` and the process check once more.
