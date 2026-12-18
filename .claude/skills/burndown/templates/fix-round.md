# Fix round: {{LABEL}}

You fix findings on the branch in `{{WORKTREE}}`. Read `{{RUN_DIR}}/templates/agent-rules.md`
(binding) first. End every commit message with `{{CO_AUTHOR}}`. If you built this branch, you
already know it; otherwise read the original task file `{{TASK_FILE}}` and the analysis
`{{ANALYSIS}}`.

## Findings to fix

{{FINDINGS}}

Note `git rev-parse HEAD` before you change anything: that is your starting head. Each finding
names the test that must fail first and the probe that reproduces it under `{{RUN_DIR}}`. For each:

1. Run its reproduction on the current head and see it fail.
2. Write the failing test, then the fix.
3. Run the reproduction again and see it pass.

## Limits

- Fix only these findings. Everything else, including problems you notice that predate this
  branch, goes in your hand-back, not in a commit.
- Add no new route, option, file, setting or public behaviour that a finding does not require. A
  fix that grows the change gets reverted, not reviewed.
- If a fix needs a decision (a contract choice, a scope change, a frozen derivation), stop and say
  so in the hand-back.

## Before hand-back

Run the modules you edited and every module
`python3 .claude/skills/burndown/scripts/affected_tests.py {{WORKTREE}} --base <your starting head>`
prints: a change reaches tests in modules you never opened. For each frontend directory you
touched, run every Vitest file in it (`pnpm exec vitest run <dir>`), `*.differential.test.ts`
included: they hold the retired page's recorded answers, and running only your own files misses
them. Then once the full dashboard suite
through the lock (and the scripts suite when you touched `scripts/` or the parser fingerprint),
plus the static checks in the agent rules. When the findings say no full suite is needed, do not
start one: waiting on the shared lock for a suite nobody asked for has cost a fix round its cap. Regenerate generated files last, as the original task
says.

## Hand-back

Write it to `{{RUN_DIR}}/out/{{LABEL}}.handback.md`: **Commits** (SHA and subject, the last being
the head), **Fixed** (each finding, its test, its reproduction before and after), **Not fixed**
(with the reason), **Suites** (exact counts, and the affected modules you ran), and
**Unexplained failures** (or `None`).
