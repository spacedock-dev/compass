# Reconcile and finish

## After each landing

Only once the merge is on `origin/main`, reconcile each finished issue in dependency order with the
adapter's **Reconcile** section, and read every write back. Compare each case the issue names with the
hand-back's `Not fixed` list: an undelivered case keeps the issue open, or moves to a linked issue on
the owner's yes.

Then:

1. Read the push run on `main` for the merge. A failed test stops the next landing. A leg that got no
   runner is not a pass: name it until a later run passes it.
2. Scope counts itself from the groups. Name an issue a group only part finished:
   `run_state.py group <run-dir> <g> partial=12`. On `scope_alarm` tell the owner the numbers.
3. Tear down what the landing finished with `wt.py remove` (it refuses unsafe removals). Keep a
   stack's worktree until the whole stack merges.
4. Refetch the scope (issues move outside the session) and recompute the plan.
5. `run_state.py set <run-dir> groups.<g>.stage RECONCILED` for each group reconciled.
6. Read `checkpoint.py status`: what can start now, what waits, what collides. When a landings (every
   third, and builds wait for its answer), midpoint or event checkpoint is due,
   `checkpoint.py render <run-dir> <kind> --reason …` and give the file to a
   fresh subagent. Apply its apply-now items; record its skill changes with `checkpoint.py propose`.

## Discoveries

- **Introduced** by this run's change (an introduced finding a review deferred too): fix it in a
  running fix round or the next open layer of the same issue. If it needs its own issue, file one per
  review, ask the owner about it by number and size, and `admit` it on their yes.
- **Pre-existing**: file it in the separate backlog the adapter names, never in the scope or on the
  target board, with its evidence. Name it in the report.
- A standing "take your recommendations" is not a yes to an issue the owner has not seen. Finish the
  approved scope, then offer the backlog as its own project.

## Verification issues

They run last, once every other issue is finished, on a live board built from `origin/main`. Move
their group to `VERIFY` when the walk starts. Each closes on its verdict comment. A defect one finds is a discovery.
An owner-gated one goes to the owner, not walked.

Delegated real-session verification gets the [verify task](../templates/verify.md).

Before the stage, replay `origin/main` against the last group's baseline yourself. Give the verify
task its result without session content, and spend its model calls on what a replay cannot show.

## Finish

The scope is complete when every issue has a verified disposition and a receipt, the Verification
issues ran last, and the container's acceptance is met. Closed children do not prove a parent's
behaviour shipped. Use the adapter's **Finish** section for the container.

For a multi-issue scope, from `main`, run `sync-docs` once to advance `COMPATIBILITY.md`'s
`docs-synced-through` marker over the merged range, as one docs-only PR, and record it with
`run_state.py set <run-dir> docs_marker <pr>`.

**Blocked**: no open issue can start. Record each blocker
(`run_state.py group <run-dir> <g> blocked_on="<what>"`), name it, and stop.

## Closeout

1. Move each finished group to `CLOSEOUT`, then `run_state.py set <run-dir> stage CLOSEOUT`, render
   the closeout checkpoint and give it to a fresh subagent.
2. `checkpoint.py proposals <run-dir>` lists the accumulated skill changes with their byte budgets.
   Ask the owner which to apply. Each applied change replaces or removes text and keeps its file
   within budget; its incident story goes to HISTORY.md.
3. Run [cleanup](cleanup.md).
4. Refetch the target and record it: `run_state.py refetch <run-dir> --open 1,2 --closed 3,4`. It
   names open issues nobody approved: move them to the backlog, or ask, then `admit` or `drop`.
5. `run_state.py finish <run-dir>` lists what is left. Never call the run finished, closed or burned
   down before it prints `finished`.
6. Report: issues closed, PRs, what is still open and why, and each delegated job's CLI, model,
   effort and wall clock (`status.html`).
