# Plan

Reads only until approval.

## Load the scope

Page all adapter **Load** collections fully. Body links give context only. Report failed reads
as unavailable. Never count unavailable reads as empty.
Defer **repairs** (stale text, missing relations, wrong states) until approval.
Keep `Verification` last.

GitHub: run `.claude/skills/project-planning/scripts/check_project.py --run-dir <run-dir>` with
`--project`, `--milestone` or `--issues`. Repair gaps to the
[contract](../../project-planning/SKILL.md#5-write-the-issues).

## Tag each issue

- **Surface.** Match named paths to profile lists. Claim actual surfaces at SUBMIT.
- **Bounded or not.** For open inputs (other tools' files, many stores, Git internals), specify
  the safe answer ("can't tell") and discovery budget.
- **Tier** (AGENTS.md "Calibrating Effort"): self-verify, low risk (one lens), standard or full
  adversarial (`Security`, credentials, data loss, `SECURITY.md` boundaries). Mark the layer
  making behaviour reachable for combined review.
- **Real payloads.** A parity or shape test plans its fixture from a captured payload
  (`docs/captures/`, a recorded hook, `scripts/session_smoke.py`).
- **Estimate.** XS 1, S 2, M 3, L 5. Label inferred estimates as yours.
- **Design reference.** If unavailable, omit the issue, saying so.

## Group

Combine issues changing one view or contract if no outside issue is on a `blockedBy`
path, tiers match and points total ≤7. Group unused code with its first caller at the higher tier.
Above 7, keep two layers and hold the lower unsubmitted until upper review.

## Arrange

- Per serial surface use one PR or one `gh stack` in `blockedBy` order. Stack off-web dependencies
  too (shared files or contracts). Keep independent disjoint nonserial PRs parallel on `main`
  so red layers cannot block them.
- Build overlapping layers in order. With no lower source overlap (exclude profile restack
  generated paths and page notes), build and review in parallel on the lower tip or `main`,
  then restack with `restack.sh` before landing.
- First unblocked `Security`, Urgent or High, then longest estimate-weighted path to Verification
  (note if absent), then smaller estimate. Flag owner-gated groups.

## Estimate and models

Estimate full and calibrated wall time with profile CI and queue times. In both estimates show
lens time separately. For standard and full adversarial include one fix round per group
(assume 60 min given the 40 to 80 min range), counted once on the critical path across parallel groups.

| Stage | Default | Step up | Step down |
|---|---|---|---|
| Plan | Sonnet, medium | Opus, high: a decision issue, a design reference, full adversarial, or a cited ruling | Sonnet, low: all S or smaller and self-verify |
| Build | Sonnet, medium | Sonnet, high: web surface L or more, `config.py`, shipped `SKILL.md`; Opus, high: full adversarial | Haiku, medium: self-verify XS or S, prose or tests only |
| Review | Sonnet, medium | Opus, high: full adversarial | none |

With `--delegate` use [delegate models](delegate.md#models), else
[stage owners](delegate.md#without---delegate). Never suggest `xhigh` or `max` unasked or change
settings yourself. Recommend stepping up on repeated failure.

## Print the plan

Intersect each group's predicted paths with profile fingerprint output (Compass:
`python3 scripts/codex_parser_stamp.py --files`). List exact matches or none,
unknown on failed or incomplete reads, inapplicable without the command. Trace Codex callers.
For each hit show reachability and packet decision. Changed derivation code requires re-freeze
and fresh marks on merged `main`. For a changed stamp require re-freeze unless the author supplies
the `docs/abstention/README.md` compatibility proof (no derivation path, PR explanation,
case-source tests on 3.12 to 3.15).

Print one block: this, groups (issues, surfaces, bounds, tier, estimate, stack position or
independent, base), repairs, exclusions with reasons, order, estimates, model rationale and the
backlog label, off the target board. Ask stage questions and approval together, recommendation
first, skipping `--models` answers.

## After approval

1. `run_state.py group <run-dir> <g> issues=[12,13] tier=standard order=1 surfaces='["web"]'
   stack=s1 review_minutes=90 fix_minutes=60` per group (stack layers alone set stack, review
   includes fixes, both zero for self-verify). Save approved hours via
   `run_state.py set <run-dir> estimate_hours <h>`, rulings under `rulings.<issue>`.
2. Repair, read back each write and rerun the check. `run_state.py approve <run-dir>` freezes
   issues and the overrun stop. Open gaps need `--accept-gaps "<owner's words>"`.
3. Give `python3 $S/checkpoint.py render <run-dir> plan-critic` output file to a fresh subagent.
   Apply its apply-now items before building.
4. A change beyond the approval needs a new yes, a new issue one that names it:
   `run_state.py admit <run-dir> --issues 12 --owner "<words>" --hours <h>`.
