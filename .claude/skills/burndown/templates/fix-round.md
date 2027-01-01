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

Run the modules you edited while you work. For each frontend directory you
touched, run every Vitest file in it (`pnpm exec vitest run <dir>`), `*.differential.test.ts`
included: they hold the retired page's recorded answers, and running only your own files misses
them. Run static checks. Unless the findings waive full suites, run the dashboard suite
through the lock and the scripts suite only if you touched `scripts/`.
If you touched `compass/`, always run
`python3 -m unittest scripts.tests.test_owned_observer scripts.tests.test_validate_plugins`.
Otherwise, for a file `python3 scripts/codex_parser_stamp.py --files` lists, run only
`python3 -m unittest scripts.tests.test_codex_case_sources scripts.tests.test_codex_parser_stamp`.
Report any expected raw-stamp failure separately.
Regenerate page files last as the original task says.
Do not commit Codex parser stamps. The coordinator refreshes them once after the final
rebase. For fingerprinted edits, report whether any Codex derivation path calls the changed
code (trace callers per `docs/abstention/README.md`).

## Check against the base

Report what you checked for each class in the hand-back.

1. **One table row per new rule** (a mask, refusal, exemption, acceptance or scan): the nearest input
   it must not catch or let through, that input's result on the base and on the head, and the test
   that goes red when the rule is removed. A row worse than the base means not finished.
2. **What the base hid stays hidden.** If you change masking, put each new kind of value inside every
   other kind of hidden value, and each of those inside it. List the kinds and the callers from the
   code. Compare base and head at each caller's finished output, not at the engine. Then search
   for every later step that filters or trims that output again, the text sent to a model included,
   and compare there too.
3. **Every surface agrees.** The terminal, the board (including its TypeScript twin of a Python rule),
   older saved data, JSON output and model text must give the same answer for the same input.
4. **Every spelling and entry point.** Launchers, wrappers, `--` terminators, absolute paths, short
   and long options, encoded and quoted forms, other harnesses: apply the rule to all, not the first.
5. **Ordering and late replies.** Where requests, events, a save or a page can overlap, decide
   what wins under one lock. Write the full grid, each arrival against each newer kind: a test or a
   reason per cell.

## Hand-back

Write it to `{{RUN_DIR}}/out/{{LABEL}}.handback.md`: **Commits** (SHA and subject, the last being
the head), **Fixed** (each finding, its test, its reproduction before and after), **Not fixed**
(with the reason), **Suites** (exact counts, and the affected modules you ran), and
**Unexplained failures** (or `None`).
