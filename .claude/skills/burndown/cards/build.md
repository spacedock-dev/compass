# Build a layer

## Worktree

`python3 $S/wt.py new <run-dir> <name> --branch <branch> --group <g>` creates it from `origin/main`
(or `--base <parent branch>` for a stack layer), records it on the group, and installs what the
commit hook needs. One heavy job per worktree.
Copy no scripts in: use `<run-dir>/tools/`, or branch from their PR.
Overlapping stack layers are built serially in one worktree; a layer whose source files overlap no
lower layer's ([plan](plan.md#arrange)) gets its own worktree, on the lower layer's head or `main`,
and builds beside it.

## What the builder does

The [builder template](../templates/builder.md) carries these to a delegate; a Claude subagent gets
the same file.

1. **Failing test first** (`superpowers:test-driven-development`), then the code. A changed component
   or view updates its story. Each answer and absence state of a card or row that publishes an
   answer gets its own story (withdrawn, stale, failed over an earlier answer, unreadable, Codex where
   it applies), and each `play` asserts the exact words and excludes the other states' words. Check
   frontend matchers after a server sentence changes.
2. **Mutation proof.** Break each new guard in place, watch a test go red, restore by file copy,
   within the agent rules' limits.
3. **Focused tests while iterating**, and one story file at a time (profile, Checks). The full
   `pnpm test:stories` runs once per layer, and `pnpm exec vitest run` once per touched component
   directory.
4. **The full dashboard suite once** before hand-back, through `suite_lock.py --lock
   <run-dir>/suite.lock` (profile, Checks).
   On macOS keep `TMPDIR` outside `/private/tmp`. The reading workdir check rejects that
   shared ancestor. Use the system default.
   Time a nightly-only check the change can slow on base and head, and raise its limit in this layer.
   Run all scripts tests for `scripts/` edits. For other fingerprint edits run only the
   profile's `fingerprint_run`.
5. **Docs.** `sync-docs` in the layer that ships the behaviour, never once for the stack. Never
   advance `docs-synced-through` in a layer. A docs-only branch on a base with a new page layer reruns
   the Vitest files `scripts/ci_scope.py` lists in `frontend_docs_tests`.
6. **Generated files last.** A web-surface layer ends with `pnpm build`, the built files committed,
   then `pnpm build:check`. Report Codex callers. Leave stamps to the coordinator after final rebase.
7. **Commits** with `git commit -s`, through the hook. No push, no PR, no rebase.
8. **A criterion that depends on a later layer**: build the reachable part and report the rest under
   `Deferred to <issue>`. Ship working links and controls.
9. **Hand-back** goes to the run directory, never the worktree root: commit SHAs, what changed for
   the reader, tests and mutations, suite counts, and an `Unexplained failures` section.

## Check the hand-back

```bash
python3 $S/check_handback.py <run-dir>/out/<job>.handback.md --worktree <wt> --run-dir <run-dir> --job <job>
```

For an upper stack layer add `--base <lower head>`, so only this layer's commits are checked. Record
the head it names: `run_state.py group <run-dir> <g> head=<sha> next="<what comes next>"`.

It refuses a hand-back without the branch head or an `Unexplained failures` section, a dirty
worktree, and any unexplained or "under load" failure in a module the branch touches. Rerun such a
module alone on the base and on the head first; a failure only the head reproduces is the change's.

## The coordinator's part

- **Reproduce before dispatch.** Each finding a builder or fix round gets carries a reproduction
  you ran (a test, a probe, a rendered surface), recorded in its task with its output; code reading
  is not one. Probes live under the run directory, never a checkout. If one refutes a premise mid-build,
  `dispatch.py stop` the job with `--reason`, `wt.py sweep <run-dir> <worktree>`, then `relaunch`
  it with the fixed task as `--prompt` (`<job>-r1`, same worktree).
- **Mode 2 walk.** Invoke `visual-review-and-fix` in `Mode 2: after development`. What this layer
  introduced goes to the fix round; what predates it is filed with the base comparison. A walk that
  needs a paid reading needs the owner's yes; otherwise name the story or press test that stands in.
- **Real session.** At the first layer that makes a terminal or skill behaviour reachable, run
  `scripts/session_smoke.py` and put its summary in the PR's Verification. `--allow-spend` needs the
  owner's yes. Without a logged-in `claude`, say so in the PR. Check for processes it left behind.
- **Small fixes inline.** A few lines and their test: fix them yourself rather than starting a round.
- **Self-verify tier.** Read the diff and the checks yourself.

Then `groups.<g>.stage REVIEW`, or `SUBMIT` for self-verify.
