# Plan

Reads only until approval. Under `--plan`, stop after printing the plan.

## Load the scope

Use the adapter's **Load** section. Page every collection to exhaustion. A link in a body is
context, not membership. Report an unavailable read; never treat it as empty. Things that need a
write (stale text, a missing relation, a wrong state) are **repairs**, done after approval. Set the
`Verification` issues aside: they run last. Record `run_state.py scope <run-dir> --planned <n>`.

## Tag each issue

- **Surface.** The profile's lists, for the files the issue names (no branch exists yet; `claim`
  records the diff's surfaces at SUBMIT).
- **Bounded or not.** A surface with open-ended inputs (parsing another tool's files, many harness
  stores, Git internals) is unbounded. For each, write down the safe answer ("can't tell") and a
  discovery budget.
- **Tier**, from AGENTS.md "Calibrating Effort": self-verify, low risk (one lens), standard, or full
  adversarial (`Security`, credentials, data loss, a boundary `SECURITY.md` names). Mark the layer that makes a
  behaviour reachable; review depth is spent there, on the combined diff.
- **Real payloads.** A parity or shape test plans its fixture from a captured payload
  (`docs/captures/`, a recorded hook, `scripts/session_smoke.py`).
- **Estimate.** XS 1, S 2, M 3, L 5. Mark an inferred estimate as yours.
- **Design reference.** When the design read is unavailable, leave the issue out and say so.

## Group

Issues share one PR when they change the same view or contract, no outside issue lies on a
`blockedBy` path between them, they share a tier, and they sum to 7 points or fewer. Code nothing
calls yet groups with the issue that makes it reachable, reviewed at the higher tier; above 7 points
they stay two layers, and the lower one waits unsubmitted for the upper one's review.

## Arrange

- One serial surface, one line of history: a single PR, or one `gh stack` that lands in
  `blockedBy` order. A layer whose source files (all but the profile's restack generated paths and
  page notes) overlap no lower layer's builds and is reviewed in parallel, on the lower layer's head
  or `main`, and is restacked with `restack.sh` before it lands. Overlapping layers build in order.
- Groups off every serial surface, touching no file another in-flight group touches, are independent
  PRs on `main`, built in parallel.
- Groups off the web surface that must land in order (a shared file, or a contract another group
  adds) form their own `gh stack`. Keep independent groups out of it: a red layer holds every layer
  above it.
- Order: an unblocked `Security`, Urgent or High group first; then the longest estimate-weighted path
  to the Verification issues; then the smaller estimate. With no Verification issue, say so. One that
  waits on the owner is named as owner-gated.

## Estimate and models

Give wall clock at full and at calibrated rigor (AGENTS.md "Calibrating Effort"), with CI and queue
times from the profile. Choose a model and effort per stage:

| Stage | Default | Step up | Step down |
|---|---|---|---|
| Plan | Sonnet, medium | Opus, high: a decision issue, a design reference, full adversarial, or a cited ruling | Sonnet, low: all S or smaller and self-verify |
| Build | Sonnet, medium | Sonnet, high: web surface L or more, `config.py`, shipped `SKILL.md`; Opus, high: full adversarial | Haiku, medium: self-verify XS or S, prose or tests only |
| Review | Sonnet, medium | Opus, high: full adversarial | none |

Under `--delegate`, use the [delegate card](delegate.md#models)'s mapping; without it, see
[who runs stage work](delegate.md#without---delegate). Record each answer as a rule keyed on tier,
size and surface. Never recommend `xhigh` or `max` unless asked. Never change a setting on your
own: recommend a step up when a stage keeps failing, and report a step-up stage that came back
clean on every group.

## Print the plan

One block: groups (issues, surfaces, bounded or not, tier, estimate, stack position or independent,
base), repairs, issues left out and why, the backlog label, order, the closing docs-marker PR,
estimate, and models with their reasons. Ask the stage questions and the approval together, recommendation first. Skip what
`--models` answered.

## After approval

1. Write each group: `run_state.py group <run-dir> <g> issues=[12,13] tier=standard order=1
   surfaces='["web"]' stack=s1` (`stack` only for a stack's layers). Then `run_state.py approve
   <run-dir>` moves the run and its groups to APPROVED, and `run_state.py set <run-dir>
   estimate_hours <h>` records the approved estimate. Rulings go under `rulings.<issue>`.
2. Do the repairs and read each write back.
3. Render the plan critic: `python3 $S/checkpoint.py render <run-dir> plan-critic`, and hand the file
   to a fresh subagent. Apply its apply-now items before the first build.
4. A plan change beyond the approval (new scope, a changed tier, a reordered stack) needs a new yes.
