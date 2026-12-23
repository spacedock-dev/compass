# Review and fix

Open a draft at hand-back. Mark ready only after [final checks](land.md#final-heads).
One lens round per PR. Keep main changes out through review and fixes.
Recheck packet impact on each fix before pushing.

## Lenses

- **Self-verify:** no lens. **Low risk** (standard tier, S or smaller, no serial surface): one lens.
  **Standard:** two lenses from different model families. **Full adversarial:** a third lens of
  another model, then an arbiter.
- **Lens b on Compass Python is Claude, not AGY**: AGY's sandbox refuses `setpgid`, so session
  tests wait out their timeouts and the lens is capped before it reports. AGY suits npm work.
- Pin the draft head and base SHAs once. Use the contained lower tip for an upper layer,
  `git merge-base origin/main <head>` for all main-based drafts (including parallel builds and stack roots).
- Give each lens a separate probe dir under the run dir and a detached checkout, never the builder's:
  `wt.py new <run-dir> rv-<g>-a --detach --base <head> --group <g>`.
- Sandboxed lenses cannot write `.git/worktrees`. Supply `{{BASE_DIR}}` via
  `wt.py new <run-dir> base --root <probe dir> --detach --base <base>`.
- Use those SHAs for every `{{BASE}}`, `{{HEAD}}` and
  `dispatch.py launch --kind lens --group <g> --probe <dir> --base-ref <base>`. Keep ancestry checks.
- The [lens template](../templates/lens.md) requires a reproduction for every finding, a base
  comparison marking it introduced, made worse or pre-existing, and a mutation test of each new guard.
- **Freeze the group while a lens reads:** no rebase, restack, amend or stack on top
  (`checkpoint.py status` lists frozen groups).
- **While lenses read**, run the suites in the background: `sized_suites.py run <wt> --base
  <base> --run-dir <run-dir> --group <g>`.

## Arbitrate

Read every lens report yourself. A lens or fix that ended without its report leaves the review open:
rerun its probes on the final head, and have someone who did not write the last commits read them.

- A blocking finding is reproduced before it buys a fix round: an arbiter job
  ([template](../templates/arbiter.md), `dispatch.py launch --kind arbiter --group <g> --label arb-<g>
  --probe <dir>`) reruns the lens's probe on the base and the head. Keep the
  lens worktrees until it has; `wt.py remove` refuses while the group is in REVIEW or FIX.
- The fix list gives each finding's reproduction as run, with its output; code reading is not a
  reproduction.
- Full adversarial always gets the arbiter. Its NO-GO is a stop.
- When lenses disagree on a rule, write the proposed rule and have the arbiter test it.
- Record each lens and the arbiter (verdict `GO`, `GO with should-fix` or `NO-GO`):
  `run_state.py lens-result <run-dir> <job> --verdict NO-GO --blocking 2 --reproduced 1 --refuted 1 --preexisting 3`.
  Always give `--reproduced`: it is what makes a blocker confirmed. A model that misses two confirmed
  blockers, and more than it catches, is dropped and `dispatch.py` refuses it as a lens.
- Pre-existing findings go to the adapter's backlog with their evidence, never into a fix round.

## Fix rounds

- A fix round fixes what this change introduced or made worse, and nothing else. The
  [fix-round template](../templates/fix-round.md) says so; a fix that adds an unrequested route,
  option or file is reverted, not reviewed.
- Resume the builder's Codex session (`dispatch.py launch --kind fix --resume-from <build job>`)
  with the arbiter's fix list, each naming the test to fail first. Run edited modules while fixing.
  Push its head and rerun `sized_suites.py run` the moment it hands back.
- Fold a small item this change introduced into a round already running; it costs no extra round.
- Fix rounds on different layers run in parallel when their files are disjoint; tell each builder
  what the other edits.
- After the round, rerun every lens probe and the arbiter's reproductions on the base and on the fix
  head yourself (positive controls). A probe that still fails on the head reopens the finding; one
  that now fails on the base was never testing the change. No second lens pass.
- A failure a skipped suite missed: `sized_suites.py miss <run-dir> --missed
  <what> --found-by <who>`. Closeout reports `sized_suites.py summary <run-dir>`.
- After a round with several fixes, walk the live board again (Mode 2).
- A second fix round needs a named user-visible regression; record it with
  `run_state.py set <run-dir> groups.<g>.regression_named true`. Without one, stop. The second round
  also renders an event checkpoint.

Then `groups.<g>.stage SUBMIT`. Remove the lens worktrees with `wt.py remove` once the branch is
pushed; before, their detached heads are on no remote and it refuses.
