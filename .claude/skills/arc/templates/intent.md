# Intent: {{INTENT}}

You build one intent of the arc `{{ARC}}` in `{{WORKTREE}}`, on branch `arc/{{ARC}}/{{INTENT}}`.
Read `.claude/skills/burndown/templates/agent-rules.md` first, with `{{RUN_DIR}}` as the run
directory and `{{LABEL}}` as the label. They bind you. Then read `AGENTS.md`. End every commit
message with `{{CO_AUTHOR}}`.

- **What a person should be able to see or do afterwards:** {{PURPOSE}}
- **Verified by:** {{CHECKS}}
- **Bounds:** {{BOUNDS}}
- **Needs:** {{NEEDS}} (already in your branch; do not change its files unless this intent must)

## How to work

1. **A bug:** reproduce it first and keep the output, then write the failing test, then the fix. If it
   does not reproduce, stop and hand that back as a finding.
2. **New behaviour:** commit a rough version that runs as soon as you have one. It joins the preview
   before it is finished or tested. Then write the tests and finish it.
3. A changed component or view updates its story. Break each new guard, watch a test fail, and
   restore the file by copying it back.
4. Run only the test modules and the story file your change touches, with `ruff check`,
   `ruff format --check`, `mypy` and `python3 scripts/validate_plugins.py`. No full suite.
5. Update the docs this change makes stale, on this branch.

## Sources only

Another step writes these for the whole candidate. Never commit them here, even when a test or
the page-size check asks for it. Report that failure as expected.

- `react.html`, `react.integrity.json` and `react-licenses.txt` under
  `compass/skills/compass/compass_runtime/web/`. Build them to look at your work, then restore them.
- `parser_stamps` in `scripts/tests/fixtures/codex-qualification-tree-6370f3cc0.json`, and new entries
  in `scripts/codex_case_source_compat.py`.
- The page-growth sentence and the page bound in `docs/design-sample-session.md`.

`css-budget.json`, `css-coverage.json` and `first-layer-budget.json` under `frontend/` are kept by
hand. Edit them here when your change needs it.

## Your line

Do not push, open a pull request, or merge or rebase anything unless the task says to. If the task
is to repair a conflict, it names the intent or `main` you must fit. Merge that into this branch,
fix the conflict here and commit. Never fix it in the preview.

## Hand-back

Write `{{RUN_DIR}}/out/{{LABEL}}.handback.md`:

- **Tip:** the commit, and the base it was built on.
- **What to try:** the screen or command, what a person should see, and what the base shows.
- **Checks run:** each command and its result. Then what you did not run.
- **Fingerprinted files:** each changed file that `python3 scripts/codex_parser_stamp.py --files`
  lists, and whether a Codex derivation path calls the changed code.
- **Unexplained failures:** each one with its module, or `None`.
- **Found along the way:** problems that were there before, with evidence. Do not fix them.
