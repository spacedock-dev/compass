# Compass profile

Repository facts; scripts read the JSON block. AGENTS.md stays the authority.

## Surfaces

- **Web surface**: `frontend/`, the built `compass_runtime/web/` files, and everything
  `pnpm build` reads. One line of history may touch it (AGENTS.md, Parallel Work).
- **Serial surfaces**, one pull request at a time in plan order: web, the shipped
  `compass/skills/compass/SKILL.md`, `config.py`, and
  `docs/flaky-tests.md`.
- **Fingerprint**: follow `docs/abstention/README.md`, "Changing a runtime file in the Codex parser
  fingerprint". The coordinator stamps each affected head after final rebase only.
  Unstamped PRs fail `test_codex_case_sources`: read the other failures.
- **macOS-sensitive** (`python3 scripts/ci_scope.py --paths <files>` prints `platform=true`): test
  on this Mac first. Don't wait for macOS CI.

## Checks

- Focused: `python3 -m unittest <module> -v`, `ruff check <files>`, `ruff format --check <files>`,
  `mypy`, `python3 scripts/validate_plugins.py`.
- `suite_lock.py --lock <run-dir>/suite.lock -- <command>`.
  Run dashboard before hand-back, scripts for `scripts/` edits and `fingerprint_run`
  for other fingerprint edits.
- One story file while iterating:
  `node node_modules/vitest/vitest.mjs run --config frontend/.storybook/vitest.config.mts <StoryFile>`.
  Read positions after layout settles
  (`settledLayout`, `settledRect`) and keep the browser shards when story coverage changes.
- After editing `docs/flaky-tests.md`: `python3 -m unittest scripts.tests.test_flaky_tally`.

## Restack values

```bash
RESTACK_GENERATED_PATHS=$'compass/skills/compass/compass_runtime/web/react.html\ncompass/skills/compass/compass_runtime/web/react.integrity.json\ncompass/skills/compass/compass_runtime/web/react-licenses.txt\nfrontend/css-budget.json\nfrontend/css-coverage.json'
RESTACK_REGEN='pnpm -s build'
RESTACK_CHECK='pnpm -s build:check'
RESTACK_PAGE_NOTES=docs/design-sample-session.md
RESTACK_PAGE_TEST=frontend/build/page-size.test.mjs
RESTACK_COMMIT_GIT=/usr/bin/git
```

At final rebase start from the parent's stamp table and qualification fixture. Recheck callers.
If derivation reaches the change, refresh only the fixture and require re-freeze. Otherwise
follow the compatibility proof above. Test each head on 3.12 to 3.15.
A page conflict or re-measure stop:
`$S/resolve_page.py --base <parent>`.

## Delegate sandbox

Proven on Codex CLI 0.173:

- `codex exec` with `codex_args`: workspace-write with network on; loopback bind works. `.git`
  paths stay read-only even with `--add-dir`, so Codex escalates `git commit` and its reviewer
  approves it; the commit hook runs (it needs `node_modules`). `--sandbox workspace-write` alone
  refuses the commit and the bind (`EPERM`).
- Resume takes `codex_resume_args` (below) as config, plus the run directory as a writable root.
- The suite lock is `<run-dir>/suite.lock`: the git common directory refuses it inside the sandbox.
  Dispatch sets `BURNDOWN_RUN_DIR` and `BURNDOWN_SUITE_LOCK` through
  `shell_environment_policy.set`, since `inherit = "core"` drops them.
- AGY adds `--add-dir` for its prompt, report and probe directories (writes there unproven); a
  lens adds `--dangerously-skip-permissions`. Claude is unproven to commit; commit for it if it
  cannot.

## Ports, queue and seed times

Review servers use ports 4800 to 4899; 4553 is the owner's dashboard. A job's cap is twice its
kind's seed minutes (below): pass `--typical 80` for a large two-issue layer, `--typical 45` for a
full-adversarial lens. CI takes about 25 minutes and a queue batch about 15.

```json
{
  "seed_minutes": {"build": 50, "fix": 35, "lens": 15, "arbiter": 15, "plan": 20, "other": 20},
  "weights": {"build": 1, "fix": 1, "arbiter": 1, "lens": 1, "lens_agy": 0.5, "plan": 0, "other": 0},
  "admission": {
    "min_free_pct": 30, "pause_free_pct": 20, "max_load_per_core": 1.5, "hard_load_per_core": 3,
    "agy_half_slot_below_load": 15, "heavy_slots": 3, "swap_growth_mb": 256
  },
  "rss_ceiling_mb": 16384,
  "hang_minutes": 20,
  "failure_strings": {
    "content_filter": ["flagged for possible cybersecurity risk", "this content was flagged"],
    "auth": ["401 unauthorized", "not logged in", "please run codex login", "invalid api key"],
    "sandbox": ["sandbox denied", "operation not permitted"],
    "model": ["model_not_found", "does not exist or you do not have access", "unknown model"],
    "quota": ["usage limit reached", "rate limit exceeded"]
  },
  "codex_args": ["--approve-for-me", "-c", "sandbox_workspace_write.network_access=true"],
  "codex_resume_args": [
    "-c", "approval_policy=on-request", "-c", "approvals_reviewer=auto_review",
    "-c", "sandbox_mode=workspace-write", "-c", "sandbox_workspace_write.network_access=true"
  ],
  "agy_args": ["--sandbox"],
  "claude_args": ["--permission-mode", "auto"],
  "strip_env": ["GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK"],
  "push_hosts": ["https://github.com/", "git@github.com:", "ssh://git@github.com/"],
  "suites": {
    "scope_command": ["scripts/ci_scope.py", "--paths"],
    "known_lanes": ["python", "lint", "platform", "workflows"],
    "commands": [
      {"name": "dashboard", "lanes": ["python_suites"], "typical_s": 616,
       "run": "python3 scripts/run_tests.py -s compass/skills/compass/tests -t . -j {j}"},
      {"name": "scripts", "lanes": ["python_suites"], "typical_s": 702,
       "paths": ["scripts/*"],
       "fingerprint_run": "python3 -m unittest scripts.tests.test_codex_case_sources scripts.tests.test_codex_parser_stamp",
       "run": "python3 scripts/run_tests.py -s scripts/tests -t scripts/tests -j {j}"},
      {"name": "vitest", "lanes": ["frontend", "contract", "frontend_docs"], "run": "pnpm -s test"}
    ]
  },
  "surfaces": {
    "serial": ["web", "shipped_skill", "config", "flaky_ledger"],
    "globs": {
      "web": ["frontend/*", "compass/skills/compass/compass_runtime/web/*", "package.json",
              "pnpm-lock.yaml", "pnpm-workspace.yaml", ".node-version", ".gitattributes"],
      "shipped_skill": ["compass/skills/compass/SKILL.md"],
      "config": ["compass/skills/compass/compass_runtime/config.py"],
      "fingerprint": ["scripts/codex_case_source_compat.py"],
      "flaky_ledger": ["docs/flaky-tests.md"]
    },
    "fingerprint_command": ["scripts/codex_parser_stamp.py", "--files"],
    "regen": {
      "web": "pnpm -s build && pnpm -s build:check"
    }
  }
}
```
