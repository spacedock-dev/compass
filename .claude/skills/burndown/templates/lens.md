# Review lens: {{LABEL}}

Review the pinned draft independently. Do not fix.
Read `{{RUN_DIR}}/templates/agent-rules.md` (binding) first.

- Your checkout `{{WORKTREE}}` is a detached worktree at the reviewed head `{{HEAD}}`. The base is
  `{{BASE}}`, checked out for you at `{{BASE_DIR}}`. Review `git diff {{BASE}}..{{HEAD}}`. Create no
  worktree: your sandbox cannot write `.git`.
- Do not edit tracked files, commit or push. Everything you write goes in `{{PROBE_DIR}}`.
- Run a full suite only if you need it, through the lock in the agent rules, with `-j 2`.

## What the change is for

{{TASK}}

## How to review

- **Reproduce before you report.** A finding counts only with a reproduction in `{{PROBE_DIR}}`: a
  command or test, its output, and the expected output. Leave it runnable: the coordinator reruns it
  on the base and on the fix head.
- **Compare with the base.** Run each reproduction in `{{BASE_DIR}}` too. Mark each finding
  **introduced**, **made worse** or **pre-existing**.
- **Mutation-test the new guards.** Break each new check in a copy under `{{PROBE_DIR}}`, or restore
  by file copy, and say whether a test goes red. A guard no test defends is a finding.
- {{PRODUCT_RULE}}
- Also check: test names read as sentences about the reader; tests assert published or rendered
  output; docs match the code. Check the builder's answers to the three questions in
  `docs/contributing/testing.md`: a new test that an existing one could have held is a finding.

## Report

Write it to `{{OUTPUT}}`, in this order:

1. **Verdict**: GO, GO with should-fix, or NO-GO. NO-GO only for a confident wrong answer, data
   loss, a security regression or a broken required check, introduced or made worse by this change.
2. **Findings**, most severe first: severity (blocking, should-fix, nit); introduced, made worse or
   pre-existing; file and line; what the reader would see; the reproduction path; a suggested fix.
3. **Mutation results**: each guard and whether a test went red.
4. **Checked and sound**, briefly.
