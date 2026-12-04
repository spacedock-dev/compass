# Compass profile

Repository facts the cards and scripts read. The scripts read the JSON block at the end; the prose
is for the coordinator. AGENTS.md stays the authority on the gate, the queue and parallel work.

## Surfaces

- **Web surface**: `frontend/`, the built `compass_runtime/web/` files, and everything
  `pnpm build` reads (`page.py`'s font table, the font rows of `styles.css`, the lockfiles). One
  line of history may touch it (AGENTS.md, Parallel Work).
- **Serial surfaces**, one pull request at a time in plan order: web, the shipped
  `compass/skills/compass/SKILL.md`, `config.py`, the Codex parser fingerprint (the files
  `python3 scripts/codex_parser_stamp.py --files` lists, plus
  `scripts/codex_case_source_compat.py`), and `docs/flaky-tests.md`.
- **Fingerprint**: follow `docs/abstention/README.md`, "Changing a runtime file in the Codex parser
  fingerprint". Stamps are the layer's last commit and are regenerated once per landing order, on
  the next group after each landing.
- **macOS-sensitive**: `python3 scripts/ci_scope.py --paths <files>` prints `platform=true`.

## Checks

- Focused: `python3 -m unittest <module> -v`, `ruff check <files>`, `ruff format --check <files>`,
  `mypy`, `python3 scripts/validate_plugins.py`.
- Full dashboard suite, once before hand-back:
  `python3 .claude/skills/burndown/scripts/suite_lock.py -- python3 scripts/run_tests.py -s compass/skills/compass/tests -t . -j {j}`.
  The scripts suite (`-s scripts/tests -t scripts/tests`) also runs when the layer touches the
  fingerprint or `scripts/`. Never `scripts/pre_pr.py` in a burndown.
- One story file while iterating:
  `node node_modules/vitest/vitest.mjs run --config frontend/.storybook/vitest.config.mts <StoryFile>`;
  the full `pnpm test:stories` once per layer. Read positions after layout settles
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

For a fingerprint stack add `scripts/codex_case_source_compat.py` to the generated paths and the
stamp command to `RESTACK_REGEN`. A measurement conflict keeps both paragraphs and the larger bound.

## Delegate sandbox

Proven on Codex CLI 0.173 with a real build-shaped run (commit and loopback bind, prompt on stdin):

- `codex exec --approve-for-me -c sandbox_workspace_write.network_access=true`: the workspace-write
  sandbox with network on. Loopback bind and connect work inside it. `git commit` cannot write the
  git common directory from the sandbox, so Codex escalates that one command and its automatic
  reviewer approves it; the commit hook runs.
- `--sandbox workspace-write` alone refuses both the commit and the loopback bind (`EPERM`).
  Adding `--add-dir <git common dir>` does not help: Codex keeps `.git` paths read-only.
- Resume takes the same policy as config:
  `-c approval_policy=on-request -c approvals_reviewer=auto_review -c sandbox_mode=workspace-write -c sandbox_workspace_write.network_access=true`.
- Codex runs the user's commit guard hook, so every building worktree needs `node_modules`.
- AGY runs with `--sandbox`; a lens adds `--dangerously-skip-permissions`. Claude reroutes run
  with `--permission-mode auto` (not yet proven to commit; commit for it if it cannot).

## Ports, queue and seed times

Review servers use ports 4800 to 4899; 4553 is the owner's dashboard. Enqueue at most five
consecutive stacked entries. Seed minutes per job kind are below; the cap is twice the seed, so
pass `--typical 80` for a large two-issue layer and `--typical 45` for a full-adversarial lens.
CI takes about 25 minutes and a queue batch about 15.

```json
{
  "seed_minutes": {"build": 50, "fix": 35, "lens": 15, "arbiter": 15, "plan": 20, "other": 20},
  "weights": {"build": 1, "fix": 1, "arbiter": 1, "lens": 1, "lens_agy": 0.5, "plan": 0, "other": 0},
  "admission": {
    "min_free_pct": 30, "pause_free_pct": 20, "max_load_per_core": 1.5,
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
  "log_jobs": "(?i)test|frontend|storybook",
  "surfaces": {
    "serial": ["web", "shipped_skill", "config", "fingerprint", "flaky_ledger"],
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
      "web": "pnpm -s build && pnpm -s build:check",
      "fingerprint": "the stamp command in docs/abstention/README.md, then the case-source tests on 3.12 to 3.15"
    }
  }
}
```
