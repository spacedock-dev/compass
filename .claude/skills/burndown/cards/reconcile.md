# Reconcile and finish

## After each landing

Only once the merge is on `origin/main`, reconcile each finished issue in dependency order with the
adapter's **Reconcile** section, and read every write back. A partly delivered issue stays open. A
slice that landed together is reconciled in one pass; a delegate doing it gets the confirmed merge
SHAs, verification and deferrals, and you write the receipts yourself if it cannot.

Then:

1. Record the counts: `run_state.py scope <run-dir> --closed <n> --open <n>` (and `--filed-in` or
   `--filed-out` when they changed). The supervisor raises `scope_alarm` when filing into scope
   outpaces closing; tell the owner with the numbers and ask whether to freeze.
2. Tear down what the landing finished with `wt.py remove` (it refuses unsafe removals). Keep a
   stack's worktree until the whole stack merges.
3. Refetch the scope (issues move outside the session) and recompute the plan. A change beyond the
   approval needs a new yes.
4. `run_state.py set <run-dir> groups.<g>.stage RECONCILED` for each group reconciled.
5. Read `checkpoint.py status`: what can start now, what waits, what collides. When a midpoint or
   event checkpoint is due, `checkpoint.py render <run-dir> <kind> --reason …` and give the file to a
   fresh subagent. Apply its apply-now items; record its skill changes with `checkpoint.py propose`.

## Discoveries

- **Introduced** by this run's change (an introduced finding a review deferred too): file it in the
  scope through the adapter, with a `blocks` edge to a non-owner-gated Verification issue when one exists, and
  `--filed-in` it. Group a review's minor deferred items into one issue. A small one may ride the next
  open layer or a running fix round.
- **Pre-existing**: file it in the separate backlog the adapter names, never in the scope, with its
  evidence. Name it in the report.
- When burning the introduced discoveries would pass the estimate, stop and ask with them grouped
  and sized.

## Verification issues

They run last, once every other issue is finished, on a live board built from `origin/main`. Move
their group to `VERIFY` when the walk starts. Each closes on its verdict comment. A defect one finds is fixed or filed as above. An owner-gated one goes
to the owner, not walked.

Delegated real-session verification gets the [verify task](../templates/verify.md).

The final check on real sessions confirms what the group replays showed: before the stage, replay
`origin/main` against the last group's baseline yourself and give the verify task only its result
without session content, then spend its few model calls on what a replay cannot show. A
difference from the replays is a discovery, filed as above.

## Finish

The scope is complete when a final refetch shows every issue (discoveries filed into it included)
with a verified disposition, every issue this run closed has a receipt, the Verification issues ran
last, and the container's acceptance is met. Closed children do not prove a parent's behaviour
shipped. Use the adapter's **Finish** section for the container.

For a multi-issue scope, from `main`, run `sync-docs` once to advance `COMPATIBILITY.md`'s
`docs-synced-through` marker over the merged range, as one docs-only PR. Report the issue count, PR
count and date range.

**Blocked**: no open issue can start. Record each blocker
(`run_state.py group <run-dir> <g> blocked_on="<what>"`), name it, and stop.

## Closeout

1. Move each finished group to `CLOSEOUT`, then `run_state.py set <run-dir> stage CLOSEOUT`, render
   the closeout checkpoint and give it to a fresh subagent.
2. `checkpoint.py proposals <run-dir>` lists the accumulated skill changes with their byte budgets.
   Ask the owner which to apply. Each applied change replaces or removes text and keeps its file
   within budget; its incident story goes to HISTORY.md.
3. Run [cleanup](cleanup.md).
4. Report: issues closed, PRs, what is still open and why, and for every delegated job its CLI,
   model, effort and wall clock (`status.html` has them). Delegated token spend is not on the
   session's meter; say so.
