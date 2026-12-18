# paseo-plugins profile

Repository facts for spacedock-dev/paseo-plugins, the team's Paseo plugins: one top-level folder per
plugin, each with its own `package.json`. Its issues may live in another repository, such as
spacedock-dev/compass; the [GitHub adapter](../adapters/github.md#prerequisites) binds a group to
this checkout. Run every script for such a group with `BURNDOWN_PROFILE=paseo-plugins`, from this
checkout, with `$S` as an absolute path into the Compass checkout. The JSON block extends the
Compass profile: admission, delegate arguments and failure strings come from there, and `surfaces`
is replaced. The repository's own AGENTS.md, when it has one, owns the gate over this file.

## Surfaces

- No generated page and no fingerprint. Plugin folders are independent of each other.
- **Serial**: `.github/` (`ci_config`), which every plugin's CI runs, and the root Release Please
  files (`release_config`), where each plugin has one entry.
- Two groups in one plugin folder conflict like any shared file: build them serially, each landing
  before the next branches.

## Checks

- Focused, in the plugin folder: `npm ci`, then `npm run ci` (types, lint with no warnings, Vitest,
  the package check, and the API check where the plugin has one). `npm run gen:api --if-present`
  must leave the tree clean. A sandboxed delegate cannot write `~/.npm`, so `npm pack` and the
  install test fail with `EPERM`: export `npm_config_cache=<run-dir>/npm-cache` before any npm
  command.
- Install test, once before hand-back, from the repository root:
  `python3 $S/suite_lock.py --lock <run-dir>/suite.lock -- node .github/scripts/install-plugin.mjs <folder>`.
  It starts a throwaway Paseo daemon at the plugin's minimum Paseo version on loopback ports, so it
  takes the suite lock.
- A `.github/` change also runs `node --test '.github/scripts/*.test.mjs'` and
  `node .github/scripts/install-fixtures.mjs`.
- The coordinator's `sized_suites.py run` picks the `suites` below by changed path: the install
  test once per changed plugin folder (every plugin for a `.github/` change, as CI does), the
  `.github/` checks for a `.github/` change.
- No Python suites, Storybook, flaky ledger or `ci_scope.py`: `watch_pr.py` finds no macOS rule
  and no retry lines here.

## Pull requests

- Conventional-commit titles scoped to the plugin folder (`feat(compass): ...`). Release Please
  builds each plugin's version and changelog from them, and the squash commit is the title.
- A PR that changes a plugin's code updates that plugin's `BRIEFING.md`, or its body says
  `Briefing: no change`. The `briefing` job reads the body fresh, so editing it and re-running that
  job is enough.
- Closing links name the tracker repository: `Closes spacedock-dev/compass#N`.
- Network calls in a plugin go through its one request function, which refuses redirects; the lint
  rule refuses `fetch` anywhere else.
- Never edit a plugin's version, `CHANGELOG.md` or `.release-please-manifest.json` by hand. Merging
  a Release Please PR is a release: the owner's call, never armed.

## Landing

- No merge queue. `main` requires the `ci` check only, and branches need not be up to date.
  `watch_pr.py --arm` merges a green head directly, with `--match-head-commit`.
- No stacks here: land one PR at a time and re-read `mergeStateStatus` after each, since a sibling
  landing can leave the next one `DIRTY`.

## Zero-call replay

`replay_panel` below names the Compass panel's projection. Run `replay.py` with the Compass commit
the board runs on, plus `--panel-repo <this checkout> --panel-commit <group head>`.

## Worktrees and delegates

- `wt.py new <run-dir> <name> --repo <this checkout> --branch <b> --group <g>`. The root has no
  `package.json`, so it installs nothing and the commit guard checks nothing: the focused checks
  are the gate. Keep `.claude/worktrees/` in `.gitignore` or `.git/info/exclude`.
- Delegates run as the Compass profile says. The install test needs loopback, so only a delegate
  with network on runs it; a lens without network leaves it to the builder.

```json
{
  "extends": "compass",
  "replay_panel": {
    "folder": "compass",
    "install": ["npm", "ci", "--ignore-scripts"],
    "template": "replay_paseo_panel.ts"
  },
  "suites": {
    "commands": [
      {"name": "install", "paths": ["*/*"], "every_dir": [".github/*"], "run": "node .github/scripts/install-plugin.mjs {dir}"},
      {"name": "github", "paths": [".github/*"],
       "run": "node --test '.github/scripts/*.test.mjs' && node .github/scripts/install-fixtures.mjs"}
    ]
  },
  "surfaces": {
    "serial": ["ci_config", "release_config"],
    "globs": {
      "ci_config": [".github/*"],
      "release_config": ["release-please-config.json", ".release-please-manifest.json"]
    },
    "fingerprint_command": [],
    "regen": {}
  }
}
```
