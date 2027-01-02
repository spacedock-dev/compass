# AGENTS.md

## Project Overview

This repository distributes Compass — an agnostic agent cartography and visualization tool — to Codex, Claude Code, Antigravity/AGY, and Gemini CLI. It contains one markdown-first plugin rather than a code application:

- `compass/` — the agent cartography dashboard skill, and the plugin root Claude Code, Codex
  and Antigravity all install
- `compass-gemini/` — a hooks-only Gemini CLI extension root. It exists because Claude Code and
  Gemini CLI both load extension hooks from `<root>/hooks/hooks.json` and neither lets that path
  be moved, so a shared root hands each harness the other's event vocabulary
- `compass-droid/` — a hooks-only Droid plugin root. It exists because Droid reads
  `.claude-plugin/plugin.json` and `<root>/hooks/hooks.json` by default, colliding with Claude Code's
  hook commands and sending events to `/api/events/claude` instead of `/api/events/droid`

Repository development skills are canonical under `.claude/skills/`. Claude Code discovers them
there; Codex discovers the same directories through relative symlinks under `.agents/skills/`.
Each canonical skill owns its `SKILL.md`, supporting files and `agents/openai.yaml` metadata.

The user-facing workflow lives in `compass/skills/compass/`. Every user-facing workflow must be usable as a skill so Codex can discover it; Claude-only agents and lifecycle hooks may remain in their native directories if ever added.

## Architecture

```
compass/                           # plugin root: Claude Code, Codex, Antigravity
├── .claude-plugin/plugin.json      # Claude Code manifest
├── .codex-plugin/plugin.json       # Codex manifest
├── plugin.json                     # Antigravity / AGY manifest
├── hooks/hooks.json                # Claude Code lifecycle hooks (its path, by convention)
├── hooks/codex-hooks.json          # Codex lifecycle hooks (declared in its manifest)
├── hooks.json                      # Antigravity lifecycle hooks (its path, at the root)
└── skills/
    └── compass/                   # the dashboard skill
        ├── SKILL.md                # shared action body, complete within 24,000 bytes (all harnesses)
        ├── reference/             # bundled dashboard, Intent, notification and option references
        ├── launch.py               # starts every hook, the MCP server and server.py; parses on Python 3.6
        ├── server.py               # the stable launcher: calls compass_runtime.entry.main
        ├── notify_hook.py          # loopback POST forwarder for the user-installed Claude hooks
        ├── event_hook.py           # posts Claude and Codex command-hook lifecycle events
        ├── auto_steer_hook.py      # Claude Code Stop and SessionEnd hook that hands a session its goal check
        ├── plan_summary_hook.py    # Claude Code SessionStart hook for the opt-in Work map summary
        ├── opencode_plugin.js      # passive per-project OpenCode parent permission events
        ├── pi_extension.js         # Pi extension UI prompt events in persisted sessions
        ├── omp_extension.js        # optional tool approval and ask events in saved OMP main sessions
        ├── agy_hook.py             # posts Antigravity's hook events
        ├── statusline_hook.py      # posts Antigravity's status-line state
        ├── mcp_server.py           # stdio MCP server: the one tool a session calls to ask the reader
        ├── compass_runtime/       # importable dashboard runtime package
        │                           # per-module map: docs/design-runtime-architecture.md
        │   ├── entry.py            # what server.py runs: terminal_client's short operations, else cli.main
        │   ├── declared_parent_store.py # private bounded launcher claims and visibility-aware expiry
        │   ├── terminal_client.py  # stdlib-only client for the loopback API and terminal operations
        │   ├── terminal_dispatch.py # which argument lists the client owns, and what each runs
        │   ├── terminal_footer.py  # stdlib-only: the status line's footer and quota forwarding
        │   ├── loopback_transport.py # whole-exchange deadlines for client and lifecycle probes
        │   ├── git_config.py       # Git config grammar shared by Work map's checkout and include reads
        │   ├── reftable.py         # Git's reftable format, read as far as a checkout's HEAD for Work map
        │   ├── terminal_monitor.py # detached per-session terminal lease holder
        │   ├── monitor_store.py    # private control records and persistent OS lock paths
        │   ├── context_windows.py # private Claude Code context limits shared by progress checks
        │   ├── terminal_drift.py   # stdlib-only: what --drift refuses, presses and waits for
        │   ├── terminal_reading.py # stdlib-only: a published drift view as terminal lines
        │   ├── terminal_intent.py  # stdlib-only: the goal a reading is held to, and where it came from
│   ├── codex_holds.py      # durable Copy message windows and native message admission
│   ├── codex_reading.py    # applies the hold rule to Codex readings
        │   ├── board_explanations.py # stdlib-only full-board sentence tokens and client resolution
        │   ├── terminal_sessions.py # stdlib-only: what --sessions prints, ported from the board's own rules
        │   ├── terminal_summary.py # stdlib-only: stored cited phases and explicit summary requests
        │   ├── terminal_goal.py    # stdlib-only: fresh Intent goal reads and guarded terminal saves
        │   ├── terminal_project.py # stdlib-only: --project, ported from the board's project brief
        │   ├── redaction/          # credential masking engine: patterns, lexer, recognizers, rows, words, prose; import each name from its module
        │   ├── collectors/         # one harness collector per file, one per supported harness
        │   ├── plan/               # Plan settings, guarded file and tracker CLI reads, lane summary, /api/plan
        │   └── web/                # the built React page, its integrity metadata and licenses, vendored
        │                           # terminal assets, fonts and the page loader (`page.py`)
        ├── agents/openai.yaml      # Codex presentation metadata
        └── tests/                  # dashboard unit tests and shared support
frontend/                           # React sources, unit tests, Storybook stories and on-demand browser proofs (Node and pnpm; not shipped)
├── .storybook/                     # offline component explorer and Chromium test config
├── stories/                        # component examples with play-function assertions
├── src/                            # the React page; `pnpm build` packages it into `web/react.html`
├── test/                           # test support, synthetic backends and the recorded answers
│                                   # (`test/golden/`: fixtures of record, never regenerated)
├── e2e/                            # Playwright release checks in CI and on-demand parity proofs
└── build/ dev/                     # the packager and the contributor development supervisor
sample-session/                    # the anonymized example session behind "Sample session (view only)"; not shipped
│                                   # (`milestone-session.jsonl` and its README). The page's fixture built from it
│                                   # is `frontend/src/sample/session.fixture.json`; `scripts/cut_sample_session.py`,
│                                   # `sanitize_session.py` and `build_sample_fixture.py` make both
compass-gemini/                    # extension root: Gemini CLI (hooks only)
└── hooks/
    ├── hooks.json                  # Gemini CLI lifecycle hooks
    ├── launch.py                   # byte-identical copy of the skill's launch.py
    ├── event_hook.py               # posts Gemini command-hook lifecycle events
    └── notify_hook.py              # loopback POST forwarder
compass-droid/                     # plugin root: Droid (hooks only)
├── .factory-plugin/plugin.json     # Droid plugin manifest
└── hooks/
    ├── hooks.json                  # Droid lifecycle hooks
    ├── launch.py                   # byte-identical copy of the skill's launch.py
    ├── event_hook.py               # posts Droid command-hook lifecycle events
    └── notify_hook.py              # loopback POST forwarder
tests/                              # pushback session fixtures (not shipped, not a test suite)
├── raw_sessions/<session_id>/      # steering-excerpts.txt; the full sanitized .jsonl is gitignored
└── annotated_sessions/<session_id>/ # annotation.md: goal -> drift -> steering per part
```

The Codex/AGY marketplace lives at `.agents/plugins/marketplace.json`. Droid's lives at
`.factory-plugin/marketplace.json`, whose one entry points at `./compass-droid` so Droid never
installs the Claude hooks; `scripts/validate_plugins.py` holds it to that entry. There is no Claude
marketplace in this repository: compass is listed in the shared
[spacedock-dev/marketplace](https://github.com/spacedock-dev/marketplace), which tracks the
`stable` branch that the Release workflow advances on every release.

## Documentation

Docs are owned, not shared. Each file below owns a subject; every other file links to the owner
rather than restating it. The full map, including the constraints the validator places on the
shipped skill body, lives in the `sync-docs` skill at `.claude/skills/sync-docs/SKILL.md`.

| File | Owns |
|---|---|
| `README.md` | The front door: what Compass is, install per harness, skill inventory, links out. |
| `docs/how-it-works.md` | The user-facing walkthrough of how Compass works: what runs where, everything that can leave the machine and its off switch, the dashboard's tabs and a session's page, and a worked drift check, with diagrams. It is the tour: it links the reference file that owns each feature and the guide that owns its setup rather than restating them. The README's "How it works" section is a short summary that links here; SECURITY.md stays the authority on outbound traffic. |
| `MANUAL.md` | The standalone `server.py` command reference: every option and alias, defaults, interactions, environment, files, exit status and examples. Keep its option rows current when changing `cli.build_parser`; the documentation suite checks their inventory. The installed skill remains self-contained. |
| `HOW_TO_USE.md` | A short redirect index: each section the old page had, as an explicit `<a id>` and one line naming the guide that holds it, kept so links from outside the repository still land. It holds no procedure; add one under `docs/how-to/`. |
| `compass/skills/compass/reference/dashboard.md` | Besides what the dashboard shows, its "Words on the board" table (with the Earlier wording column) is the reader-facing glossary; user pages link it. |
| `docs/how-to/` | Step-by-step setup guides, one task each, written so a reader or their coding agent can follow them. Guides own how to set a feature up; the shipped `reference/*.md` file owns what it is and its limits. Guides are numbered `01` to `29` in the order `README.md` gives, with no gap; a new guide renumbers the ones after it and needs a row in `DOC_SIZE_CEILINGS_BYTES`. `17-work-map.md` owns Work map setup and the Work map summary. `05-plan-board.md` is only a redirect to it, kept because boards already installed link the old name. |
| `docs/how-to/18-work-map-settings.md` | The Work map settings reference: where `compass-plan.json` lives, every tracker and file setting, what Sources and an item's session note can say, the branch matching limits and the `--diagnose` refusals. The setup guide links here instead of restating them. User-facing. |
| `HOW_TO_USE_TERMINAL.md` | Using Compass from a terminal: the everyday commands, what their output means, what costs a model call, and what only the board does. It links to `MANUAL.md` for options, the `docs/how-to/` guides for setup procedures and `SECURITY.md` for what is sent. |
| `AGENTS.md` | **This file.** The repository contract for agents, the canonical pre-PR command list, the parallel-worktree hazards measured while burning down the roadmap, and how much review a change is worth (**Calibrating Effort**). |
| `CLAUDE.md` | Claude-Code-only addenda; imports this file. |
| `CONTRIBUTING.md` | The human contributor journey: what every pull request needs, setup, checks, commits and opening the pull request. Keep it short; detail for one kind of change goes in a `docs/contributing/` guide. |
| `docs/contributing/*.md` | Contributor guides for one kind of change each: `testing` (which tests are worth keeping), `server` (the dashboard implementation constraints and its tests), `frontend` (the React page, stories, package updates, shadcn), `harnesses` (a collector or quota source) and `scripts` (the measurement scripts outside the gate). |
| `COMPATIBILITY.md` | The cross-harness and cross-platform contract, and the Python floor. |
| `SECURITY.md` | Security invariants, accepted exposures, the summary of what launches and what sends, and private reporting. Each section about one feature moved to a `docs/security/` page and left its heading behind with a link, so old anchors still land. |
| `docs/security/*.md` | The per-feature security sections, one page per area: `goal-checks`, `integrations`, `local-state`, `model-calls`, `outbound-lookups`, `reaching-sessions`, `readings`, `repository-ci`, `repository-reads` and `work-map`. Sections moved here whole from `SECURITY.md`, which links each one from its contents list. User-facing: no tracker keys. |
| `compass/skills/compass/SKILL.md` and `reference/*.md` beside it | The shipped product surface: the body holds terminal actions, disclosures and start/status/stop; bundled references hold the details. Validated artifacts — see the portability rules below. |
| `docs/promise-map.md` | **Canonical** user-facing promise: one promise per stage of the user's day, the shipped capability behind each, and where each stops. Release notes and the README lede restate it rather than reinvent it. |
| `docs/development-tracking.md` | **Canonical** development taxonomy: promise IDs, journey labels, board columns, moves and tracker copies. It links to the public promise map without putting tracker provenance into that map. |
| [`docs/design-calm-compass.md`](docs/design-calm-compass.md) | **Canonical** redesign record for the first layer, technical details, glossary, visual system, dated owner rulings and [screenshot evidence policy](docs/design-calm-compass.md#screenshot-evidence-policy). |
| `docs/design-work-map.md` | **Canonical** Work map source mappings, step ordering, item membership and named contract fixtures. |
| `docs/design-runtime-architecture.md` | **Canonical** module map: what each runtime file owns, which way dependencies run, and how config/state/application are held. |
| `docs/design-reader-state.md` | **Canonical** rule for what survives a board refresh: one row per thing a reader can leave in the page, which React owner keeps it, and — for the two it does not manage — why. The code cites it instead of repeating it. |
| `docs/design-frontend-migration.md` | The React frontend: its boundaries, the recorded answers it is held to, its deviations from the retired page and why, and the retired measurement method and its recorded figures. `scripts/frontend-migration.json` maps the retired page's parts, surfaces, routes, reader state and browser storage to owners and proofs; `scripts/frontend_inventory.py` checks that each row is owned and names proofs that exist. |
| `docs/design-reading-a-session.md` | **Canonical** record of the four rulings that govern what Compass may say about a session against the words a reader typed: the evidence floor and the reader-requested model overlay, whether an assessment may be stored, that Compass writes into a session only with the reader's permission (the goal check and the Work map summary), and the seven-rule shape contract a reading must satisfy. The runtime cites its headings, because three of those rules are built into the producer rather than checked after it. |
| [docs/design-paseo-plugin.md](docs/design-paseo-plugin.md) | The Compass plugin for Paseo, its contract with the board, owner rulings and measured host behavior. |
| [docs/design-adapter-packaging.md](docs/design-adapter-packaging.md) | **Canonical** adapter admission and packaging contract: identity normalizers, hook-shaped mappings, and implementation-language boundaries. |
| `docs/design-sample-session.md` | **Canonical** record of the Sample session (view only): the reserved route, the second shell, the view-only guard, the numbered marks, and what was rejected. |
| `sample-session/README.md` | What the sample session is made from: what is real and what is authored, the recorded exceptions to the transcript policy, the checks each transcript passed, and how to regenerate it. User-facing by default. |
| `docs/design-*.md` | Durable design rationale, including alternatives that were tried and rejected. Each links to the architecture owner rather than repeating its module map. A human-facing page links one only as a closing "why it works this way" pointer, never as the only home of a fact the reader needs; human pages link `reference/*.md` and never `SKILL.md`. |
| `docs/plans/*.md` | Transient plans for unshipped work. Delete a plan once its work ships. |
| `docs/roadmap-burndown/README.md` | The Spacedock workflow the roadmap burndown runs on: its stages, gates, and the measured rules each one earned. Machinery rather than prose — entity state lives on an orphan branch and is gitignored. |
| `docs/captures/` | Recorded hook payload shapes from real harness sessions: the evidence behind any adapter gate marked measured. Field names and timings, plus closed harness vocabularies such as `notification_type` and `reply`, each earned one at a time on the reasoning the captures README gives; never a value a person or a model wrote. |
| `.claude/skills/*/SKILL.md` | Canonical repository development skills (`sync-docs`, `sync-project`, `visibility-2x2`, `project-planning`, `burndown`, `arc`, `compass-release`, `visual-review-and-fix`, `test-fitness`) and their Codex presentation metadata. Not shipped with the plugin, so the portability rules below do not apply to them. Use `arc` for open-ended work with one purpose whose parts land one by one, and `burndown` for a fixed list of issues. `test-fitness` runs weekly and acts on the [weekly test report](#weekly-test-report). |
| `.agents/skills/*` | Codex discovery aliases for repository development skills. Each entry is a relative symlink to the matching canonical directory under `.claude/skills/`; `scripts/validate_plugins.py` rejects missing, copied, orphaned or misdirected aliases. |
| `docs/abstention/` | The abstention study procedure, Codex qualification gates, and public scoring records. [`docs/security/readings.md`](docs/security/readings.md#the-abstention-check) owns provider exposure, private retention and accounting. |
| `docs/abstention/qualification-authorizations.md` | The dated owner authorizations for abstention qualification runs, moved whole from `SECURITY.md`'s abstention section. Its bytes are part of the Codex protocol binding in `scripts/score_abstention.py`. Development record. |
| `docs/drift-levels/` | The evidence-only level study and its Claude and Codex replay procedures. The producer qualification procedure lives in `docs/abstention/`. |
| `docs/evidence/intent-and-drift/` | The optional exploratory teammate prompt and participant notice, archived cold-study protocol, and redacted run template for live Intent and drift feedback. Raw sessions and screenshots stay outside Git; issue attachments require participant review. The owner retired the cold-study acceptance requirement on 2026-10-06; application verification and producer qualification remain required. |
| `docs/flaky-tests.md` | The flaky-test ledger: one row per test that failed in CI and passed on the same code, with its runs, symptom and fixing pull request, and a second table of flakes seen only under local load, with their known causes. [Flaky tests](#flaky-tests) says when a row is added; `scripts/flaky_tally.py` prints what the ledger is missing. |
| `tests/README.md` | The pushback session fixtures under `tests/raw_sessions/` and `tests/annotated_sessions/`: what is committed (steering excerpts and annotations), why the full sanitized session logs stay local and gitignored, the redaction tags, and how the sessions were chosen. |
| `docs/drift-replay/` | The committed half of the drift replay check: a README saying what the files may hold, the run order (blind marks before any output) and how to argue with a result, plus the marks digest and, once scored, the outcome summary. The study is retired (owner, 2026-11-01) and the tooling that produced these records was removed, so the folder is a record rather than a procedure; the cases, marks and outputs it describes stayed under `~/.compass/drift-replay/` (or `COMPASS_HOME`), and the spend ledger under `~/.cargento/drift-replay/`. |
| `docs/visibility-2x2/` | The Visibility 2x2 prioritisation board and the blind-panel evidence behind its scores. A local working tool, opened by the `visibility-2x2` skill. |
| `docs/screenshots/` | Default local staging for browser or screen captures. Git ignores its contents apart from `.gitkeep`. Use descriptive filenames. Real-session captures may be attached only to issues in this project's Linear workspace. Never commit them or put them in a pull request, an artifact, a public doc or an externally shared review. Use the [Sample session route](sample-session/README.md) or [Storybook with synthetic data](docs/contributing/frontend.md#component-stories) for committed evidence and all other sharing. The [removal ruling](docs/design-calm-compass.md#drc-5506-owner-ruling-2026-11-22) directs removal of the earlier real-session captures from `main`. |
| `docs/reference_shots/` | Gitignored local reference captures from real sessions. Follow the [screenshot evidence policy](docs/design-calm-compass.md#screenshot-evidence-policy) before sharing any capture. |

`scripts/validate_plugins.py` gates the docs as well as the plugin: across the files above it
resolves every relative Markdown link **and heading anchor**, and rejects the `localhost` spelling of
the dashboard URL (the server is IPv4-only). Deleting or renaming any of them fails the build. It also
owns `COMPASS_RUNTIME_FILES`, the inventory of every file the shipped dashboard needs at runtime;
`--runtime-files <plugin root>` checks an installed copy without the repository around it.

It also holds each user-facing doc under a size ceiling in bytes (`DOC_SIZE_CEILINGS_BYTES`: the
README, `HOW_TO_USE.md`, `HOW_TO_USE_TERMINAL.md`, `MANUAL.md`, `COMPATIBILITY.md`,
`docs/how-it-works.md`, each `docs/how-to/` guide, `SECURITY.md`, each `docs/security/` page and
`docs/abstention/qualification-authorizations.md`) and caps the longest table cell in `MANUAL.md`
and `COMPATIBILITY.md` (`TABLE_CELL_CEILINGS_WORDS`). The ceilings were set at the size on the day
they landed and only move down, like the coverage thresholds: a pull request may lower an entry and
never raise one. The validator cannot see the merge base offline, so it does not enforce the
direction; a reviewer reads the diff of those two tables. A new guide or `docs/security/` page needs
an entry at its size, and the validator fails one that has none.

There is no blanket orphan-document gate. The documentation graph has no agreed scope or entry
roots, and an inbound-link count alone would not establish reachability from a reader's entry point.

Invoke the `sync-docs` skill before opening a PR (see Pre-PR Checks) so doc updates ride in the PR
that changes the code. Claude Code discovers it under `.claude/skills/`; Codex discovers the same
canonical directory through `.agents/skills/`.

The Linear surfaces are a separate subject with a separate failure mode, and `sync-project` owns
them: the project overview, the milestone descriptions and the shape of an issue. Repository docs go
stale, so `sync-docs` diffs them against the code. Tracker descriptions accrete instead, because
every burndown leaves behind a paragraph that was true when written and nothing removes one. Run
`sync-docs` first, since the promise wording is canonical in `docs/promise-map.md` and the tracker
copies it.

## Public documentation and release notes

User-facing docs and release notes may name supported trackers, including Linear, when describing
shipped behavior. Keep development issue keys (such as `DRC-1234`), tracker URLs (including
`linear.app` and `linear://` links) and references to Compass's own development tracking out of the
whole body, including examples, code fences, link definitions, HTML, copied PR titles and generated
release-note sections. Use public GitHub PR links for release traceability.
Do not remove a security fact, consent requirement or measured limitation just to remove its
tracker reference.

The user-facing set includes `README.md`, `HOW_TO_USE.md`, `COMPATIBILITY.md`, `SECURITY.md`,
`CODE_OF_CONDUCT.md`, `LICENSE`, `NOTICE` when present, all Markdown shipped in the plugin roots,
`docs/promise-map.md`, and the shared study entry point, participant kickoff and exploratory prompt
under `docs/evidence/intent-and-drift/`. New Markdown is user-facing by default unless it is in a
named development area. Shipped files remain user-facing even below a development-looking folder.

Development provenance may remain in `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, repository
development skills/agents, PR templates and bodies, tests and fixture annotations,
`docs/development-tracking.md`, the flaky-test ledger, `docs/plans/`, design records, capture schemas, roadmap/visibility
records, probes, feedback, exploration and abstention/drift study records. The facilitator protocol
and run records are development records; the shared study entry point, kickoff and prompt are
user-facing exceptions. The validator's audience classifier defines the exact development paths;
do not exempt an unknown document merely because it mentions engineering. Copying permitted
provenance into a public note does not preserve its exemption.

`scripts/validate_plugins.py` checks repository documents. Its `--public-text FILE` mode checks a
complete standalone draft before it is published. It flags Linear hosts, deep links and development
issue keys in raw text, including HTML-encoded and percent-encoded forms, and refuses unreadable or
invalid UTF-8 input. Validate the final assembled release body and any announcement, including
generated text. Read the whole draft for references to Compass's own development tracking, and
repeat both checks on the published body. The development taxonomy and tracker synchronization live
in [development tracking](docs/development-tracking.md).

## Commit Conventions

```bash
git commit -s -S -m "feat(skill): add new capability to compass"
```

**Format:** `<type>(<scope>): <description>` with sign-off (DCO required) and a signature

- For multi-line commit messages with backticks, apostrophes, or special characters, write to a temp file and use `git commit -F <file>` instead of heredocs to avoid shell escaping issues.
- **Sign off with `-s` only** (`git commit -s -F <file>`, or `git commit --amend -s`), which takes
  the identity in git's configuration. Never type a `Signed-off-by:` line into a message file, and
  never put an author address into a commit, PR or comment from anywhere else, such as an agent's
  session context. This repository is public: on 2026-11-25 an agent typed a personal address into
  a sign-off and pushed it, and the commit stayed fetchable by its SHA after the branch was
  corrected. Before pushing, check that `git log -1 --format=%B | grep Signed-off-by` names the
  address `git config user.email` prints.

## PR Workflow

- Always invoke the `sync-docs` skill right before opening a PR. Every code change must reconcile repository documentation against the code and pass the Step 10 verification checks before pushing and opening a PR. Any resulting doc updates must ride in the PR that changes the code.
- **`Closes #NNNN` is for GitHub issues, and this repository has almost none.** Work here is
  tracked in Linear as `DRC-NNNN`, which is not a GitHub issue number: `Closes #4589` points at
  nothing, and will point at the wrong thing once the repository's own numbering reaches it. Link
  Linear work as `Implements [DRC-NNNN](<issue url>)`, one per line, which is the form the merged
  PRs use. Reserve `Closes #NNNN` for an actual GitHub issue, and then use explicit lines, one per
  issue, never comma-separated, so autoclose works.
- PR titles must describe shipped behavior and follow the [public documentation rule](#public-documentation-and-release-notes). Generated notes copy these titles. Keep internal issue provenance in the PR body or development records.
- After requesting a PR review, always check for Copilot inline review comments in addition to top-level reviews.
- Land through the merge queue whenever `main`'s ruleset requires one: `gh pr merge <n>` then adds
  the PR to the queue rather than merging it, and `gh pr update-branch` is never needed. Which rule
  is in force, and how a stack lands, is in [Parallel Work](#parallel-work).
- Never commit or push to another author's PR branch without explicit confirmation from the user.

## Pre-PR Checks

**Run the focused tests for what you changed, then push and let CI gate the rest.** Focused means
the test modules for the files the change touches, with `ruff check`, `ruff format --check` and
`mypy` on those files, and the story file for a changed component. They take seconds to minutes and
keep an obvious break from costing a CI cycle. The required checks and the merge queue run the whole
list below on every pull request, so a full local run only repeats them: the owner ruled it out on
2026-11-09, after the local gate took 12 to 15 minutes per branch and held parallel builders behind
one lock for most of an hour. Fix a red check on the branch. Red twice on one head after a local
green means stop and find out why before pushing again.

`python3 scripts/pre_pr.py` is still the way to get CI's answer locally before pushing, when you
want one. It asks `scripts/ci_scope.py` which lanes the diff against the merge base with `origin/main` touches,
uncommitted and untracked files included, and runs those lanes' commands from the list below:

- Always: ruff, `ruff format --check`, mypy, `validate_plugins.py`, the Python half of
  `test_guard.py`, the two version checks (the
  version diff against the working tree, so an uncommitted bump counts), and the dashboard suite.
  With no Python suite lane on it also runs the validator and bump-version tests: that is what
  `validate.yml` runs on such a pull request, as the backstop described below.
- The pip install when `requirements-release.txt` or `requirements-dev.txt` changed.
- `actionlint` when the `workflows` lane is on and it is installed; the gate runs a pinned build.
- The scripts suite through `scripts/run_tests.py` when a Python suite lane is on. Both suites run
  **without coverage**. CI enforces the threshold; `--coverage` adds the coverage runs, here and
  for Vitest.
  When `ci_scope.py` answers `study=false` or `arc=false`, the scripts suite runs with
  `--study false` or `--arc false`, which leaves out the [study tests](#study-tests) or the
  [arc tests](#arc-tests), and the run says so.
- The pnpm steps and the frontend half of `test_guard.py` when the frontend lane is on, the Vitest files `ci_scope.py` names in
  `frontend_docs_tests` when it names any, and the `frontend-contract` job's commands when the
  runtime changed.
- CI also runs the direct-launch smoke, `pnpm build:preview` and the two release
  browser proofs. These are outside the local runner's command list.

It prints every command it skips and why, and the lanes CI will run. `--dry-run` prints that plan
and runs nothing; `-j N` caps each suite's workers; `--base REF` diffs against another ref. A lane
it does not know, from a newer `ci_scope.py`, runs the whole list. A run holds a lock in the git
common directory, so a second worktree's run waits instead of contending (see
[Parallel Work](#parallel-work)). The wait names the holder's pid and worktree, read from a record
kept beside the lock file (Windows will not let a run read a locked file) and lasts at most
`--wait-timeout` seconds (30 minutes by default, `0` to not wait); a run that gives up runs nothing,
lists every check it did not run and exits 75. The lock is the operating system's, so a holder that
died, even killed outright, releases it at once; only a live holder, hung or suspended, holds a run
up to the timeout. The lock tracks the runner, not its checks: stop a run with Ctrl+C or a plain
`kill <pid>`, which stop the check it is running (and on POSIX everything that check started) before
the lock frees. `kill -9`, or a runner killed outright on Windows, leaves that check running beside
the next run.

**The block below is the canonical pre-PR suite**, and `python3 scripts/pre_pr.py --all` runs all of
it in order. Every other document points here rather than keeping its own copy — divergent copies
are how the gate drifts. `scripts/tests/test_pre_pr.py` parses this block and fails when it and
`--all` differ, so a command added here needs its row in `pre_pr.py` too:

**One documented short path.** If the diff touches *only* prose — `HOW_TO_USE.md`, `AGENTS.md`,
`CLAUDE.md`, `CONTRIBUTING.md`, `COMPATIBILITY.md`, `CODE_OF_CONDUCT.md`,
`.github/PULL_REQUEST_TEMPLATE.md`, or a file under `docs/` outside the effective deny list below —
then the measurable quality-gate jobs skip. CI applies the same rule (see Quality Gate), so
the two agree by construction rather than by memory. Skipping those jobs is all the short path
buys: `validate.yml` is unfiltered by design and runs the same `unittest discover` on every PR, so
a prose edit that breaks an assertion still turns a required check red, and `scripts/pre_pr.py`
runs that suite too, for that reason. `validate_plugins.py` is not what catches a prose edit that
breaks an assertion — measured, one stranded row in `docs/captures/README.md`, which the detector
then called prose, left the validator at exit 0 and turned that suite red. **`SKILL.md` is not prose
for this purpose**: `tests/test_documentation.py` asserts its `~/...` paths against
`config.resolve_store_roots`. Neither are `SECURITY.md` and `README.md`, which that same module
opens by literal path — both sat on this list until someone read the tests. The effective docs deny
list has three sources: whole double-quoted paths found in dashboard tests, reviewed exceptions for
known composed paths (currently `docs/captures/README.md`), and every document the runtime cites a
heading anchor in, derived from the citation links themselves. That third source is derived rather
than listed because it *is* the citation checker's dependency set: the checker resolves each linked
target and requires the exact fragment, so renaming a heading in any of those documents turns
`test_documentation` red. Nine such documents were reachable and absent from the list on the commit
that introduced the checker, which is the same misclassification one layer up, so a hand-maintained
copy would have gone stale on the very change that created it.

Frontend and script-test sources also contribute quoted document paths and heading citations.
These measured dependencies are checked before the root prose allowlist, so a contributor doc
read by a frontend test cannot skip that test's job. Relevant frontend and release workflows are
code too. Composed reads still need a reviewed exception; a literal scan is not dependency analysis.

The literal scan is still not dependency analysis, and the first two sources do not discover every
way a test can read a document. Review new document dependencies against the list, and review the
root-document prose allowlist by hand. The validate suite remains the backstop for
misclassification on any PR the gate runs no Python suite on; the detector's job is to turn on the
lane that reads each of these dependencies (the Python suites for a document a Python test or the
runtime reads, the Vitest files that read a document only Vitest reads, and the whole frontend lane
for one any other frontend file reads). `scripts/ci_scope.py` owns the scan and the rules.

The interface is verified in Storybook: a visible change is proven by a story whose `play` function
asserts it. Run that story file while you work; CI's Storybook legs run `pnpm build:storybook` and
`pnpm test:stories` on every frontend change. The Playwright
parity proofs under `frontend/e2e` were retired from CI and from this list by the owner on 2026-10-12.
They run on demand with `pnpm test:*:browser`. CI runs `pnpm test:parser` and `pnpm test:installed`
on frontend or runtime contract changes. CI exercises macOS and Linux. Windows dashboard and frontend
checks require a local run. See [Quality Gate](#quality-gate) for the retained jobs.

```bash
# Both files are hashed: hash checking is all-or-nothing per pip command, so never pair the dev
# file with the unhashed requirements-validation.txt (requirements-release.txt is its hashed copy).
python3 -m pip install --require-hashes -r requirements-release.txt -r requirements-dev.txt
ruff check .
ruff format --check .
mypy
python3 scripts/validate_plugins.py
python3 scripts/test_guard.py python --base origin/main   # empty tests, and areas over their test budget
python3 scripts/bump_version.py --current   # version-field parity across all owned locations
# `--current` proves the three version fields AGREE; `version-guard` additionally proves they
# have not MOVED since the merge base. Check that half yourself — nothing local does. No
# `*marketplace.json` pathspec: neither marketplace file here carries a `version` key at all.
git diff "$(git merge-base origin/main HEAD)"..HEAD \
  -- '*plugin.json' '*gemini-extension.json' | grep -E '^[+-].*"version"'
pnpm install --frozen-lockfile   # exact Node from .node-version; pnpm from package.json
pnpm lint   # Biome: lint rules and formatting; `pnpm format` rewrites the formatting
pnpm typecheck
python3 scripts/test_guard.py frontend --base origin/main   # the same check for Vitest tests and stories
pnpm test:styles --base origin/main   # exact CSS count, scale and live imports; CI uses the actual PR base SHA
pnpm test
pnpm test:coverage   # enforces the frontend coverage thresholds in vitest.config.mts
pnpm build:storybook
pnpm test:stories
pnpm test:dev
pnpm build
pnpm build:check
pnpm exec playwright install chromium   # lockfile-pinned browser, once per installation
coverage erase
python3 scripts/run_tests.py --coverage -s compass/skills/compass/tests -t .
python3 scripts/run_tests.py --coverage -s scripts/tests -t scripts/tests
coverage combine
coverage report   # enforces the fail_under threshold from pyproject.toml
# scripts/run_tests.py is the gate's own runner: the same discovery, fixtures and
# verdict as `python3 -m unittest discover`, spread over every core, with per-worker
# coverage files that `combine` merges. `-j N` caps the workers. Plain
# `unittest discover` still works and reaches the same verdict, serially.
# It holds what a passing test prints, as `unittest -b` does; `--no-buffer` shows it.
# It runs a failed test once more on its own, and `REAL_TIME_TESTS` units in a worker of
# their own; `--no-retry` fails on the first failure. See Flaky tests under Parallel Work.
# Workers also exit if the test runner is killed outright.
# On Python 3.14, `COVERAGE_CORE=sysmon` cuts the coverage run several-fold, as CI does;
# older Pythons refuse it with branch coverage and fall back to the slow tracer.
# `test_capture_terminal_identity` and `test_capture_focus_raise` exercise AppleScript
# against Terminal.app, and this suite now sends nothing. It used to: measured on a macOS desk with Terminal
# open, `test_capture_terminal_identity` sent 91 `tell application "Terminal"`
# events and `test_capture_focus_raise` sent 2, none of it disclosed anywhere.
# Both are read-only property reads that select nothing, activate nothing and
# open no window, but they are still automation of someone else's application.
# Two switches hold it shut, with different audiences: the test module sets
# `COMPASS_NO_TERMINAL_QUERY=1` on every recorder subprocess it starts, which a
# real capture never sets, so what an operator records is unchanged; and the one
# test that talks to a live Terminal on purpose is behind
# `COMPASS_ALLOW_APPLE_EVENTS=1` and skips without it. CI never sets that flag,
# so the live read runs on an operator's desk or nowhere, and the static shape
# test beside it is what still guards those scripts in CI.
actionlint   # if installed; the gate's `actionlint` job runs a pinned, checksummed build
# Native validators, if the CLIs are installed (they are not available on stock runners):
claude plugin validate ./compass --strict
agy plugin validate ./compass
```

If your change edits a runtime file in the Codex parser fingerprint, `test_codex_case_sources`
fails with a message naming the files. The owner's rule for adding a compatible stamp, and the
helper that computes it, are in
[docs/abstention/README.md](docs/abstention/README.md#changing-a-runtime-file-in-the-codex-parser-fingerprint).

Then reconcile the docs before you push. Invoke the `sync-docs` skill in your agent — it is not a
shell command — and let it commit any doc updates onto this same branch. Then:

```bash
git push -u origin HEAD && gh pr create
```

The `sync-docs` skill is a docs-only pass that diffs the docs against the code and fixes the drift the change
introduced. It also holds the human-facing prose docs it touched to the voice standard written out
in its own "Voice and tone" section — those docs are written for people, and an agent topping them
up in model-default voice is how that erodes — and greps them for the tone tells, since nothing in
CI checks that. The optional third-party `humanizer` skill automates that pass but is not required
and is not vendored here. Its canonical body lives at `.claude/skills/sync-docs/SKILL.md`.

## Parallel Work

Burning down a milestone means several agents in several git worktrees at once: a stack of layers
built serially in one worktree, and independent groups built beside it.
That is the normal shape of work here, not an exception. Everything below was measured while doing
it, and each item is a thing that produced a wrong answer rather than a thing that might.

**Assume a sibling is running.** Before trusting a red, a merge base or a scratch file, ask whether
another worktree is mid-flight. `git worktree list` answers it.

**Concurrent test suites manufacture failures.** Three at once took the suite from 73 s to 590 s and
produced errors that look like regressions and are not:

- `test_http_api` fails on loopback port binds, because two servers want the same port.
- `test_lifecycle.InstalledContractCharacterizationTest` hits `subprocess.TimeoutExpired` on
  `server.py --diagnose`, which is a real subprocess racing for CPU rather than a broken launcher.
  It is today the only class in the dashboard suite that subprocesses that command. A second name
  stood here, `test_page.FrontendAssetContractTest`, and was measured: it existed when this bullet
  was written and `8d2585c` (#247) deleted the whole module as collateral when the next UI replaced
  the old one. Its `--diagnose` coverage was not carried forward, so the name is removed rather than
  repointed. Do not substitute a plausible successor: the sibling that looks closest asserts against
  a live server, where the deleted one asserted against none with the web assets unlinked.
- `test_quota` times out on socket reads.

Run the full suite **once**, and confirm any failure in those modules by running that module alone
before believing it. Report both results rather than the convenient one. A load average above about
10 makes this near-certain. `scripts/run_tests.py` starts one worker per core by default, so a second
worktree's suite running beside it oversubscribes the machine at once: give each `-j` a share of the
cores rather than both the default. `scripts/pre_pr.py` queues its runs behind one lock in the git
common directory, so two worktrees' pre-PR runs never overlap; a suite started by hand takes no lock.

**Build only the phase a test is exercising.** The study-guard tests added on 2026-10-06 took
Windows script tests from 97 seconds to 1,007 seconds. Rebuilding a 190-call predecessor ledger
for each later-lane test reread 76,362 reservation and settlement receipts per setup. Use a
test-only predecessor fixture checked by the real ledger validator for those setups, and retain
an end-to-end test of every reservation, settlement and the full 239-call ceiling. Do not cache
production receipt validation or relax durability to make a test faster.

**The built page is the conflict you will get.** `react.html`, `react.integrity.json` and
`react-licenses.txt` under `compass_runtime/web/` are build output. Two branches that change anything
the build reads (a source file, `page.py`'s font table, the font rows of `styles.css`, a lockfile)
produce a conflict where **each side is correct for a tree that no longer exists**, so a textual
resolution ships an artifact that matches neither. Resolve the sources, then rebuild with `pnpm build`
and check with `pnpm build:check`, which fails when the tracked files differ from a clean build of the
tree. Do not choose a side of the generated files.

**The recorded answers are the opposite case.** `frontend/test/golden/` holds what the retired page
said, and the page that produced it no longer exists, so it cannot be regenerated. A conflict or a diff
there is a mistake to undo, never something to resolve by re-recording. A change that needs a different
answer edits the test that asks for it and records the departure in
[the frontend migration record](docs/design-frontend-migration.md#held-to-recorded-answers).
The [Calm Compass record](docs/design-calm-compass.md) gives the reasons for redesign departures.

**These files are conflict hotspots** because multiple branches edit them:

- `SKILL.md`'s **Project** bullet. Three branches appending to that one sentence collided. Keep
  `SKILL.md` edits inside the paragraph your feature belongs to.
- `COMPATIBILITY.md`'s `docs-synced-through` marker. Every parallel `sync-docs` pass wants to
  advance it, all of them would collide, and none can honestly vouch for a sibling's work it never
  read. Leave it alone per branch and stamp it once from `main` after the merges, naming what the
  range actually covers.
- `config.py`, where every feature adds a threshold. Usually additive, occasionally not.
- `frontend/src/language/glossary.ts` and [the design glossary](docs/design-calm-compass.md#glossary).
  Add rows in the layer's own block and keep their order aligned in both files.

**Merges serialize even when builds do not, unless a merge queue serializes them for you.** Check
which rule `main` has before landing anything:
`gh api 'repos/{owner}/{repo}/rules/branches/main' --jq '.[].type'` lists `merge_queue` when a queue
is required.

- **With a merge queue,** no PR has to be up to date. `gh pr merge <n>` adds the PR to the queue
  (or turns on auto-merge until its checks pass; never `--admin`, which skips the queue). The queue
  builds it on top of `main` and every entry ahead of it, runs the required checks once on
  that merged result (the `merge_group` runs), and lands it with the queue's own merge method,
  squash. A sibling landing no longer puts the others behind, so never run `gh pr update-branch`.
  `gh stack merge --squash` enqueues a whole stack; while it is queued `gh stack sync` skips the
  queued branches and `gh stack modify` refuses. An entry whose group fails a check or conflicts
  leaves the queue: fix it on its branch and enqueue it again. An entry removed for a failed or
  timed-out check goes back in once per head commit on its own (`requeue-after-ejection.yml`), and a
  comment on the PR names the failed jobs. A second failure of the same commit, a conflict, a manual
  removal, or a missing `MERGE_QUEUE_TOKEN` secret leaves it out for you to queue again. It runs on
  `pull_request_target`, which GitHub refuses to start in a public repository without an Actions
  policy allowing it: a `startup_failure` on every run means that policy is gone
  ([docs/security/repository-ci.md](docs/security/repository-ci.md#merge-queue-re-queue-the-queue-token)). The queue
  runs no macOS leg ([Quality Gate](#quality-gate) says why), so a macOS runner shortage cannot hold
  it. If you queue it again yourself first, the workflow leaves it alone. If putting it back fails, that comment
  changes to say it is not in the queue and why. When GitHub refused the token, as it did once, the
  commit keeps its one automatic attempt; any other failure counts as the attempt, because it may
  have reached GitHub.
- **Without one,** the ruleset requires branches be up to date, so landing one PR puts every
  sibling `BEHIND` and each needs `gh pr update-branch` plus a full CI re-run. Plan for one cycle
  per PR. A native GitHub stack (`gh stack`) avoids most of that: when `main` moves,
  `gh stack sync` rebases every layer and they re-run in parallel, one cycle for the stack, and
  `gh stack merge --squash` lands the layers atomically.

Either way, pick the order deliberately: land the branch that changes the shared file first, so the
others resolve against it once instead of twice. Never run `gh pr update-branch` or `gh pr merge`
on a stacked branch; the `burndown` skill owns the procedure.

**A stale green will mislead you.** A CI run that finished before a branch update is still reported
green. Check `mergeStateStatus` is `CLEAN` (or `UNSTABLE` with only
[optional macOS jobs](#optional-macos-jobs) left) and that the checks belong to the current head
before merging. Do not trust `git merge-tree`'s three-argument form to reveal conflicts; it did not, and a
real conflict followed.

**Clean up worktrees before deleting branches.** `gh pr merge --delete-branch` fails while a
worktree holds the branch, and `git reset --hard` used to shuffle a commit onto a branch will
discard uncommitted work in the main checkout. It destroyed a file that way once.

**Agents may share one temp directory.** Two agents in separate worktrees, writing a commit message
to the same scratch path, overwrote each other between the write and the `git commit -F`. Namespace
scratch files per branch.

**A session you spawn leaves daemons behind.** Driving a harness to reproduce something starts that
harness's own hooks, and they outlive the sandbox. Thirteen of them survived a deleted directory
here and drove the load average to 18, which then caused the contention failures above. Kill what
you started, and scope the kill to what you started.

### Flaky tests

`scripts/run_tests.py` runs a failed test once more, on its own, after the rest of the suite. A
test that passes then does not fail the run. The runner lists it under "Passed only on retry", in
the job summary and as a `FLAKY-RETRY-PASSED: <test id>` line. A test that skips itself on the
retry still fails the run. More than five failures retry nothing, because that many at once is a
real break.

The Release workflow's tree verifier legs run the dashboard suite through the same runner, so a
release gets the verdict every pull request got. Until 2026-12-07 it ran plain `unittest discover`, and
v3.6.0 stopped twice on a flake every gate run had passed on its retry. Keep the two the same:
`test_release_workflow.py` fails when they differ.

A flake that passes alone and fails in a full run is usually state one test left behind for the
next in the same process. The test package installs guards against the known kinds at import
(`tests/__init__.py`). One of them refuses an unpatched `supervise.kill_all`, which shuts the
subprocess runner for the whole process: `lifecycle.serve` and `cli.main` call it on the way
out, so a test that runs either patches `supervise._SHUTDOWN` with its own `threading.Event`.

A test class that measures real time sets `REAL_TIME_TESTS = True` as a class attribute, with a
one-line comment naming what it measures; a module whose classes nearly all do may set it at module
level instead, and release a class with `REAL_TIME_TESTS = False`. A class's own value wins. The
runner runs those units one at a time in a worker of their own: beside the parallel workers when
`-j` leaves a core free, as a worktree's share of the machine does, and after they exit when the
workers take every core, as on CI. `--real-time beside` or `--real-time after` overrides that, and
the summary line gives each phase's wall time. Mark the class rather than the module: on 2026-11-16
the module-wide marker held 2,795 units in the macOS dashboard leg's serial pass, most of them tests
that timed nothing. Real-time waits for something that happens at once do not count as measuring.

Every flake goes in the ledger, [docs/flaky-tests.md](docs/flaky-tests.md):

- A test listed under "Passed only on retry", in any run.
- A CI failure in a test the change did not touch. Run that module alone first. If it passes
  alone, it is a flake. If it fails alone, it is a real failure: fix it or report it.

Add a row, or raise the count and last-seen date of the existing row, and name the run. Re-running
a job or re-queuing a pull request without recording the failure is not allowed. Mark a row fixed
with the pull request that removed the cause.

A flake found only under local load, with its cause known but not fixed, goes in the ledger's
second table with that cause. A review that finds one records it there before deferring the fix.

`python3 scripts/flaky_tally.py` reads the last week of CI runs through `gh` and prints what the
ledger is missing. It writes nothing. It retries a GitHub 5xx or dropped connection up to four
times with doubling waits; any other `gh` failure, or a 5xx that persists, exits 1 and prints no
partial tally. Its candidates from failed runs still need the module-alone
check above.

## Calibrating Effort

Rigor is a dial, not a constant. Measured across one run that merged five PRs: adversarial review
cost **4h27m of wall clock and 6.9M tokens across 35 agents**, against **3h07m and 1.35M tokens
across 5** for the implementation it was reviewing. Those 35 agents produced **10 findings that
actually blocked a merge** — 3.5 agents per finding — and exhausted the session token budget twice.

The checking earned its keep: every one of those five PRs shipped a real defect that fully green CI
missed, and none was findable by reading the diff. It was the **uniformity** that cost. A 339-line
additive PR with no callers got the same six-agent treatment as the one that owned both frontend
byte-pin oracles (a pair of tests since removed).

**Review depth — pick per PR, not per session.**

| The change | Review |
|---|---|
| No user-visible behaviour change and nothing calls it yet | Self-verify: read the diff, run the checks, merge. |
| Security, credential handling, or data loss | Full adversarial — two lenses from different model families, an arbiter. |
| Owns a conflict-prone surface (the built page, `SKILL.md`, `config.py`) | Two lenses. |
| Low risk: estimate S or smaller, and none of the rows above | One lens. |
| Anything else | Two lenses. |

The **arbiter reproduces findings rather than ranking them**, and it runs only when a lens reports a
blocking finding, before that finding buys a fix round. Full adversarial review always gets one.
Across that run it refuted 13 of the findings put to it, including two blockers the orchestrator
had asserted himself and several that were correct numbers attached to the wrong conclusion. A
standing arbiter on every two-lens review later refuted one of 22 and zero of 17 findings on two
layers, at 12 to 15 minutes a layer, which is why it now waits for a blocker.

**One review round per PR.** After a fix round, rerun the lenses' reproductions on the base and on
the fix head yourself instead of a second lens pass. A probe that still fails on the head reopens
its finding; one that now fails on the base was never testing the change. The exception is a fix round
that replaced the design: it gets one fresh lens, because the first ones read a design that is gone.
A finding that predates the change is filed to the backlog, never fixed in the round.

**One PR per conflict surface, not one per issue.** Issues are units of reasoning; PRs are units of
merge risk. Five issues became five PRs on that run where three would have done. The only
constraint that genuinely forces a split is that exactly one line of history may touch
`compass_runtime/web/`: one PR, or one stack whose layers build on each other (see Parallel Work).
Every extra PR costs a review, a fix round, a CI cycle, and a place in the merge order: a merge queue run, or, while the ruleset requires branches be up to date instead,
a merge serialization that puts every sibling behind.

**Review the diff in the worktree before opening the PR.** Reviewing after means every PR runs CI
twice: green, blocked by review, fixed, green again. That was roughly fifteen minutes per PR of
pure waiting, and it is avoidable by reordering two steps. A burndown (the `burndown` skill) instead opens a
draft PR as soon as a group's build hands back, so CI runs while its lenses read, and marks it ready
after review and any fix round: the owner ruled that on 2026-12-17, trading a possible second CI
run in runner minutes for the serial wait.

**Never promote a deferred finding into the current PR.** When an arbiter defers something, file
it. Promoting it buys another implement-and-CI round for a finding already judged not worth
blocking on. Four promotions on that run cost about an hour. A small item folded into a fix round
that is already running buys no extra round, and the burndown skill's
[fix-round rules](.claude/skills/burndown/cards/review.md#fix-rounds) say when that is the cheaper
choice.

**Give an estimate before starting.** A directive to spend tokens freely is not a directive to
spend a day. Say what the work costs at full rigor and at calibrated rigor, and let the person
choose. Nobody asked for twelve hours; they asked for the work.

### Models for qualification review and marking

AGY reviewers may use `gemini-4-hydrogen-medium` with effort `medium` or
`gemini-4-hydrogen-high` with effort `high` now. These are also the selected blind-marker
models. **AGY blind marking stays paused** until the owner approves and runs a qualification
of the new models. Keep each receipt bound to its original model and effort. See the
[owner ruling](docs/abstention/README.md#agy-models-for-review-and-blind-marking).

The scored producer qualification binds its own model separately. The current Claude Code target
is Sonnet 5.5. Reviewer acceptance and scored producer results retain their separate model identities.

## Quality Gate

Every PR must pass the `quality-gate` required check (`.github/workflows/quality-gate.yml`): ruff with `select = ALL` (curated ignores documented in `pyproject.toml`), `ruff format --check`, `mypy --strict`, a direct-launch smoke test on the Python 3.12 runtime floor (once) beside the whole suite there, run as parallel legs (`runtime-floor`: the dashboard suite in five shards and the script suite in three, one runner each, [balanced by measured time](#shard-balance)), and the same suite under `coverage` on 3.14 (for its `sysmon` tracer), run as the same parallel legs (`test`), whose data files one job (`coverage`, `Tests + coverage threshold`) combines and holds to the `fail_under` threshold from `pyproject.toml` once. A pull request runs those two Python versions. `platform-tests-current`, the dashboard suite on Python 3.15, runs on the push to `main`, the nightly run and a manual run, so a failure only 3.15 shows is found just after the merge. Every job the check waits for runs on Linux. [The macOS jobs are optional](#optional-macos-jobs). Python suite jobs use `scripts/run_tests.py`, one worker per core. The frontend suite has its own coverage threshold, 80% of statements, branches, functions and lines, set in `vitest.config.mts` and enforced by `Frontend tests + coverage threshold`. Each threshold only ratchets up; never lower one in a PR. A PR that must merge below either needs the `coverage-exception` label, which is visible in the PR timeline. Every pip install in every workflow passes `--require-hashes` and names only hashed files, wheels-only (`--only-binary=:all:`) everywhere but the Python 3.15 leg's PyYAML install. PyYAML published no 3.15 wheel before 6.0.4 (6.0.4 ships them, and pip prefers a wheel), so that leg first installs the build tools (setuptools, Cython) wheels-only from `requirements-build.txt`, then builds PyYAML's hashed sdist with `--no-build-isolation`, because an isolated build would fetch its build tools unhashed. A job that holds a write token or a secret, in any workflow, also runs no other installer (`uv sync`, `uvx`, `pipx` and the like). `HashPinnedInstallTest` in `test_release_workflow.py` fails any pip install that does not, judging each command on a line on its own. The hashed files are each generated from a source of direct pins, say in their headers how, and fail the test while a pin differs from its source's: `requirements-release.txt` from `requirements-validation.txt`, `requirements-dev.txt` from `requirements-dev.in`, `requirements-build.txt` from `requirements-build.in`, and `requirements-cli.txt` from `requirements-cli.in`, which the binary build installs with `--no-deps`. Every file PyPI listed for a pinned version is hashed, so each runner Python and OS finds its wheel, and a dependency the generator adds is held two weeks old with `--exclude-newer`. Hash checking is all-or-nothing per pip command, so the dev file is always installed beside `requirements-release.txt`, never beside the unhashed source. `validate` installs `requirements-release.txt` the same way on every pull request, so a hash that no longer matches its pin fails in review rather than at the next release. No gate job restores a pip cache: actions/cache extracts with `tar -P`, so an entry saved on main could write outside its path before any hash was checked, and the uncached install measured 7 seconds.

**The required context always reports; its constituent jobs run by lane.** A `changes` job runs
`scripts/ci_scope.py`, which decides which lanes the diff can affect, and each measurable job is
gated on its lane:

`lint` also runs `scripts/test_guard.py python` and `frontend` runs `test_guard.py frontend`: they
fail a new empty test and an area over its test budget
([what stops a pull request](docs/contributing/testing.md#what-stops-a-pull-request)). The nightly
and manual runs also hold each Python area to its CPU time budget, in a `runtime-floor` leg per suite.

The dashboard suite includes four security review tripwires. `test_security_primitives.py`
walks production Python ASTs in the runtime, top-level shipped scripts and Gemini/Droid hook
copies, and refuses new HTTP openers, subprocess sites or raw file operations outside its reviewed
inventory. A process entry pins its module, class-qualified lexical owner and argv shape; file
entries pin the module, qualified owner and call count. Nested functions retain their enclosing
owners too. Prefer the transport, `rooted_path`
and `io` primitives, and `plan_files` for a plan's own files. A guarded plan or Git reader counts
wherever its name is read, private ones included from another file when the name says `plan` or
`read`, and a star import is refused.
An exception needs a one-line reason and review of its executable or path, not just an added tuple to quiet a failure. Entries marked `KNOWN GAP` are limited to the reviewed
Vite development manifest and reader-authored project checks; Compass-written state readers cannot
claim them. These entries do not certify those external readers as safe. Synthetic rejection tests
exercise all three checkers. Non-gap file entries name the function enforcing the stated checks or owning
the exemption. The lexical checker follows static aliases, constant `getattr` and runner defaults,
and refuses unresolved attributes on primitive modules. It is not interprocedural dataflow or
dynamic-import analysis.

`test_filter_chains.py` lists every runtime function that puts one text through two redaction
filters, or uses a reading without header masks. A new one needs an entry with a one-line reason,
after the review [the redaction design](docs/design-redaction.md#header-masks-go-on-last) describes.

`test_http_admission_matrix.py` derives routes from the HTTP dispatch dictionaries and prefix
handlers, including terminal operations and the WebSocket, and holds every route to navigation,
same-site cross-port, duplicate-Host and allowed-name LAN requests. Cross-port GETs exercise both
no-cors subresources without Origin and CORS requests with Origin. Reading POSTs test admission
before body validation and availability; every loopback-only POST also gets a forwarding-header row.
Keep its explicit board-read
allowlists and expected statuses in sync with SECURITY.md. A new route needs a matrix row, and so
does a new request method. `test_http_api.py` follows every POST step and refuses a reply written
before the body was read or drained. A
duplicate admission header is refused with 403 by the admission gate; only a defective header block
is a 400.
`test_workflow_caches.py` and `test_release_workflow.py` scan all workflows and local action YAML:
remote `uses` need full commit SHAs, containers need SHA-256 digests, shell `run` blocks and
`actions/github-script` bodies take expressions through `env`, npm installs carry an effective
`--ignore-scripts` argument, and pip
installs use generated hashed files.

`CiVerifyCommandsTest` checks the release verifiers' commands against executable steps in the
required `quality-gate.yml` and `validate.yml` PR workflows. Release-only commands need a
reason in the test's exception list.

The weekly and manual Semgrep scan uses a digest-pinned image and commit-pinned security rules,
with registry lookups and metrics disabled. Every new WARNING or ERROR remains blocking.
Frontend `*.test.*` files under `frontend/src/` are excluded because they parse test-only DOM
fixtures and recorded HTML. Production modules, Storybook and browser proofs remain scanned;
reviewed false positives carry rule-specific `nosemgrep` comments beside their reasons.

The separate `sast.yml` workflow runs dependency audits weekly and on dependency-file pull
requests: npm at high severity and Python exact pins against OSV, without mutating a lockfile or
installing a Python audit tool. Its jobs have read-only tokens and no secrets. Dependabot covers
root npm, the pnpm bootstrap, pip and Actions with a fourteen-day version-update cooldown.
Security updates bypass that cooldown upstream, so the Python audit job also checks newly proposed
bot pins against publication dates (action commit dates) and fails if a pin is younger than fourteen
days or its age cannot be read. This is a separate workflow check, not a new required-check ruleset.
Keep the hashed requirements generation cutoff at two weeks even on bot proposals. Dependabot's
configuration is an unknown path to `ci_scope.py`, so changing it conservatively enables every lane.

| Lane | Jobs | Turned on by |
|---|---|---|
| `python` | lint, typecheck, `test` (coverage legs), `coverage` (combines them, enforces the threshold), `platform-tests-current` (3.15, Linux; not on a pull request or queue entry); with `platform`, the optional `platform-tests` (macOS, 3.12 and 3.15) | any `.py` file, other code in the plugin roots and `scripts/`, `pyproject.toml`, the requirements files |
| `lint` | lint alone | the `python` lane, or a Markdown file holding a Python block, which `ruff format` checks everywhere but `docs/plans/` |
| `frontend` | `frontend` (Linux), `frontend-coverage`, `frontend-production`, `storybook`; with `platform`, the optional `frontend-macos` | `frontend/`, the JS toolchain files, the built page under `web/`, every file `pnpm build` hashes into `react.integrity.json` (read from `package.mjs`, so `.gitattributes` too), docs a frontend file other than a Vitest test reads |
| `contract` | `frontend-contract` runs `pnpm test:dev`, the build tests and the Vitest files that name the runtime, on Linux; with `platform`, the optional `frontend-macos` runs too. `storybook` runs the two release browser checks on Linux. | `server.py` or `compass_runtime/` outside `web/`, when the frontend lane is off |
| `frontend_docs` | `frontend-docs` (Linux): `pnpm exec vitest run` on exactly the files the detector names in `frontend_docs_tests` | a document only Vitest files read, when the frontend lane is off. A citation in any frontend file counts as read by `frontend/test/docCitations.test.ts`, which resolves every frontend citation against the cited document's headings |
| `python_suites` | `runtime-floor`: both Python suites once, on 3.12, as parallel legs (dashboard; scripts in three shards) | data the Python tests read and nothing executes (docs a test or the runtime citation checker reads, Markdown in the plugin roots, `tests/`, `sample-session/`, `.claude/`, `.agents/`); any workflow under `.github/workflows/`, whose shape tests and release rehearsals the suites hold; and either full lane, because the Python suites read nearly every file under `frontend/` (measured 2026-11-01 with an audit hook) |
| `workflows` | `actionlint`: a pinned, checksummed actionlint over every workflow | any file under `.github/workflows/` or `.github/actions/`. It replaced a path-filtered `Lint Workflows` workflow no ruleset required |

`study` and `arc` are not lanes either: they say whether the script suite in `runtime-floor`,
`test` and `platform-tests` includes the [study tests](#study-tests) and the
[arc tests](#arc-tests).

`platform` is not a lane but a switch on three of them: a macOS job runs only when its lane and
`platform` are both on. It is on for the reviewed `PLATFORM_PATHS` in `scripts/ci_scope.py` (the
launchers, the exit watch, the daemon, file locks, the private folder a model call starts in,
osascript notifications, the development server
`pnpm test:dev` drives, Terminal automation and the harness drivers, and their tests; the scrub and
footer timing bounds that failed only on the slower macOS runners; the shared test config, which takes
`sys.platform`; and the toolchain and dependency pins the macOS legs install, whose native bindings
differ per OS), for the gate's own wiring and any unrecognised path, and for every push to main,
nightly run and manual dispatch. It is always off in the merge queue. On a pull request it starts no
macOS job (owner, 2027-01-02): it says the change needs a run on a Mac before it lands.

**Each event runs only what it alone can check.** The lanes say what a change can affect. The
event's mode, in `scripts/ci_scope.py`, says which of those jobs run:

| Event | Runs | Skips |
|---|---|---|
| Pull request | every job its lanes turn on, on Linux | `platform-tests-current` (3.15) and the macOS jobs |
| Merge queue entry | its lanes once on Linux: lint, types, the coverage run, the frontend jobs, Storybook, actionlint, and the 3.12 floor only when it is the entry's one suite run | the 3.15 and macOS portability legs. `platform` stays off even when the detector fails open |
| Push to main | the portability legs for every lane, macOS included | the jobs the queue just ran on the same commit, which is the commit that lands |
| Nightly schedule, manual dispatch | every job | nothing |

The queue checks integration. Each pull request runs the 3.12 floor its changes need.
The push to main requests all of them on what landed. Measured on 2026-11-25 over the last six
green runs of each kind: a queue run took 26.9 minutes from start to finish against 12.6 for a pull
request run, because it waited on macOS. On 2026-11-24 GitHub's arm64 macOS runners were short for
hours, and that removed one stack from the queue six times, though no test had failed. The push to
main repeated 45 Linux runner-minutes of work the queue had just finished on the same commit. A
fail-open gap or platform drift still surfaces within a day, from the nightly run.

`Scope.jobs` turns lanes and mode into one true or false per gate job, and the detector writes it
as the `jobs` output. Each job's `if:` is `fromJSON(needs.changes.outputs.jobs)['<job id>']`, and the
aggregator reads the same answer, so the two cannot disagree.

The gate's own wiring (`quality-gate.yml`, `validate.yml`, `release.yml`, `scripts/ci_scope.py`,
`scripts/coverage_exception.py`) turns on both full lanes, and so does any path the script does not
recognise. A move counts at both
its old and its new path (`git diff --no-renames`), because something may still read the file where
it was. The `quality-gate`
job itself always runs and always reports, so branch protection is never left waiting. That is the
failure mode that made a naive `paths:` filter unusable here: a required check a filter excludes
never reports, and GitHub reads a missing context as pending forever rather than as passing. The
detector **fails open**: anything it cannot compute turns every lane on. The aggregator accepts
`skipped` only for a job the detector said not to run, so a job skipped because an upstream
dependency died still fails the gate. It also fails when the detector's job list and its own
`needs` name different jobs, so a job added to one and not the other cannot pass unread. `validate` and `version-guard` are deliberately unfiltered for
the same required-check reason, and `validate` is in any case the check a prose change most needs:
it resolves every relative Markdown link and heading anchor, and it runs the dashboard suite when
the gate runs no Python suite at all. That step is **not** a duplicate of the gate's copy: on a PR
the detector called prose it is the only run of the suite, so deleting it would let a prose edit
that breaks a test merge green. When the gate does run the suites it skips, because it only
repeated them, and so do its validator and bump-version unit tests, which are in the script suite.
`validate.yml` says the same thing at the step itself.

**All three required workflows also run on `merge_group`,** so a merge queue entry reports every
required check; one that never reported would hold the entry forever. The queue builds each entry
on the head of the entry ahead of it, and `merge_group.base_sha` names that head, not `main`. So
the detector and `version-guard` diff an entry against its merge base with the branch it lands on
(`merge_group.base_ref`): a queue run turns on the lanes of every PR queued ahead of it as well as
its own, and a version bump anywhere in that range fails it, whichever grouping rule the queue
uses. The push to `main` once it lands runs the portability legs the queue skipped. `version-guard` keys its concurrency on
the entry's own ref so entries never cancel each other. The `coverage-exception` label counts only
on the entry's own PR, named by the queue's head ref (`scripts/coverage_exception.py`). An
unlabelled PR queued behind a labelled one is measured on both and needs its own label, as it did
before the queue once the labelled one landed. That check fails closed and warns, so a label it
cannot read leaves the threshold in force and says why in the log.

**CI exercises macOS and Linux.** Windows is no longer exercised by CI for the dashboard unit
suite or the frontend. The Linux coverage and runtime-floor jobs run both Python suites on every Python
change, and `platform-tests-current` runs the dashboard suite there on 3.15 after the merge. Also after the merge,
`platform-tests` runs the script suite on macOS on 3.12 and the dashboard suite on 3.12 and 3.15: the
exit watch takes kqueue there on 3.12 and `os.waitid` on 3.13 or newer.

<a id="shard-balance"></a>

**Shards are balanced by measured time.** `scripts/shard_costs.json` holds the seconds each test
module adds to a shard: its one-at-a-time tests at their own time, plus its other tests over the
runner's four cores. To refresh it, run `python3 scripts/test_fitness.py measure --suite dashboard
--suite scripts` and then `python3 scripts/test_fitness.py shard-costs`, and commit the file.
Refresh it when one leg runs well past the others. A module it does not list counts as 2 seconds,
so a stale file makes one leg slower and never drops a test. `release.yml`'s dashboard legs are held equal to the gate's by `test_release_workflow.py`.

<a id="study-tests"></a>

**The qualification study tests run only when they can be affected** (owner ruling, 2027-01-01).
The 35 modules in `run_tests.STUDY_MODULES` take over half the script suite's time. `ci_scope.py`
answers `study=true` when a changed path is a file those modules import, directly or through another
(a bare name passed to `import_module`, and an import in a program held in a string, count); a file
name that code quotes; a file in the Codex parser fingerprint (`codex_parser_stamp.py --files`); the
study's data (`scripts/tests/fixtures/`, `tests/`, `docs/abstention/`, `docs/drift-replay/`,
`docs/security/`); the detector, the runner, the import resolver, a workflow, `pyproject.toml`, a
requirements file or any `.gitattributes`; a deleted Python file; or an unknown path. A list it
cannot work out runs them all. Two imports are reviewed exceptions: the harness registry's imports
of collectors are not followed, so a collector nothing else imports skips them, and the paths
`validate_plugins.py` quotes are its inventory rather than study inputs.

The script suite legs pass the answer to `run_tests.py --study`, which leaves the modules out only
for the exact value `false` and prints how many tests it skipped and why, in the log and the job
summary. A study module that fails to import still fails the run. A class in a study module that
reads the whole tree, by walking it or through `runtime_source_digest`, sets `EVERY_CHANGE = True`
and always runs. A study test that only binds the runtime digest takes a fixed one from
`scripts/tests/runtime_stub.py`. The push to main, the nightly run and a manual run include all of
them. A merge queue entry is answered from its diff against the base branch, which holds every pull
request queued ahead of it, so it never leaves out tests that one of them could affect.

A pull request that skips them measures less of the study scripts, and its coverage comment says
so. A new study module goes in `STUDY_MODULES`; one that is not listed always runs.

<a id="arc-tests"></a>

**The `arc` skill's tests run on the same terms.** `arc=true` when a changed path is a file the
modules in `run_tests.ARC_MODULES` import, a file name that code quotes, anything under
`.claude/skills/arc/` or its Codex alias, the detector, runner, import resolver, a workflow,
`pyproject.toml`, a requirements file or any `.gitattributes`, any deleted file (the tests check
that the paths the skill names exist), or an unknown path. The parser fingerprint and the study's
data do not count. One import is a reviewed exception: `from tests.arc_support` also matches the
dashboard suite's `tests` package by name, which would pull in the whole runtime. The runs that
include every study test include every arc test, `--arc false` leaves the modules out as
`--study false` does, and a new arc test module goes in `ARC_MODULES`. Leaving them out does not
change the coverage figure: they import nothing under `compass/skills/compass` or `scripts/`
outside test folders.

<a id="optional-macos-jobs"></a>

**The macOS jobs are optional** (owner ruling, 2026-12-24) and run after the merge, not on a pull
request (owner ruling, 2027-01-02). `platform-tests` and `frontend-macos` run on the push to main and
nightly, and `quality-gate` neither waits for them nor reads their result. (`cli-package.yml`, which is
not a required check, still builds on macOS for a pull request that touches the packaged program.) GitHub's
macOS runners had held one stack for over an hour with every Linux check green, and the builders
already run the suites on a Mac. That leaves the rest to whoever lands the change:

- **Run it on a Mac first.** For a change that turns `platform` on, run its focused tests on macOS
  before it lands. No required check does.
- **A red macOS job is a real failure.** Look at the push to main after your change lands. Fix a
  failure there or in the nightly run in the next pull request, or record a flake as [Flaky tests](#flaky-tests) says.
- **A cancelled macOS job checked nothing.** GitHub cancels one that never gets a runner. Say it did
  not run, never that it passed.

A new job that can run on macOS goes in the aggregator's `optional` set, never in its `needs`;
`test_the_gate_waits_for_no_job_that_can_run_on_macos` holds that.

`Frontend (ubuntu-latest)` runs on every frontend change. It uses pinned Node and pnpm for lint,
strict types, the Node build tests and a clean preview build, checks the hand-written CSS record
against the actual pull request base, and exercises owned development startup and cleanup
(`pnpm test:dev`). It does not run Vitest a second time: `Frontend tests + coverage threshold` is the
Linux run of that suite. `Frontend (macos-latest)` runs `pnpm test`, `pnpm test:dev` and the preview
build natively after the merge. The parity proofs run on demand. Storybook verifies the interface.

`Frontend tests + coverage threshold` runs the Vitest suite under coverage on Linux (`pnpm test:coverage`)
and fails below the thresholds in `vitest.config.mts`, unless the PR carries `coverage-exception`. It keeps
the read-only token every frontend job has, because it runs third-party test dependencies; the sticky PR
comment comes from `Frontend coverage comment`, a separate job that holds the write token, runs no
repository or package code, and never gates. Vitest runs `.ts` tests under Node and `.tsx` tests in jsdom
on VM workers, and a `.ts` test that needs a DOM says so with an `@vitest-environment jsdom` comment.
The DOM workers recycle between files after their heap reaches `vmMemoryLimit: 1GiB`; a file may
exceed that trigger before it finishes. Logic tests stay on plain forks.

`Tests + coverage threshold` is split the same way. It runs the packages it installs, so its token is
read-only, and its sticky PR comment comes from `Coverage comment`, which
fetches the report from the run's artifact, runs only the pinned artifact and comment actions, and, like
the frontend's, never gates and is not in the aggregator's `needs`. No job in any workflow that holds a
write token or a secret, such as a deploy key, restores a cache or another run's artifact.
`test_workflow_caches.py` reads every job's permissions, inherited workflow environment/defaults, secrets and steps to hold that: a job with no
`permissions` anywhere counts as writing, so does any job that names a secret, and an action nobody has
read counts as restoring one.

`Frontend production bundle` runs on Linux: it rebuilds the tracked artifact from its sources and
compares it, and runs no proof. The `storybook` job runs as parallel legs, one runner each, with pinned
Chromium. The `proofs` leg builds the offline explorer and proves it renders offline on frontend changes, and
on frontend or contract changes runs the release's artifact parser and installed Python-only package checks.
On frontend changes one more leg for each batch `frontend/storybook/parts.mjs` splits the stories into runs
that batch's component assertions. Every leg installs Chromium fresh on
every run. The runner image already has every library Chromium needs, and `install-deps` only added nine font
packages that took about 10 minutes from the Ubuntu mirror while no story assertion reads a glyph. The
browser and the pnpm store are not cached: a restored entry's files run as they are (the
browser cache held the binary the stories start), and actions/cache extracts with `tar -P`, so an entry
can also write outside its path. An entry saved after third-party code ran in a main-branch job could
do either. The verification-log exposure is closed: every frontend job installs pinned pnpm through npm,
with scripts denied and no setup action to restore or save `lockfile-verified.jsonl`. The previous pnpm/setup
restored that log unconditionally, letting a saved verdict skip pnpm's supply-chain policy checks.
Every frontend job now starts without that shared verdict; the frozen lockfile, package integrity
checks and script-denied dependency install remain enforced. The bootstrap lock at
`tools/pnpm-bootstrap/package-lock.json` now pins the pnpm wrapper and its optional platform binaries
by sha512, generated by npm. All eight frontend jobs run
`npm ci --ignore-scripts --prefix tools/pnpm-bootstrap` and put that directory's `node_modules/.bin`
on `GITHUB_PATH` before the frozen project install. `COREPACK_ENABLE_NETWORK=0` disables the pnpm
wrapper's own download fallback: npm can silently skip a rejected optional binary, which must fail
when pnpm starts rather than fetch a replacement outside the lock. This does not invoke Corepack.
The hashes are repository-held byte pins, not the signing-key verification the old action provided. No job that holds a write token or a secret runs npm or pnpm. `test_workflow_caches.py` rejects both
implicit setup caches and explicit cache restore/save actions in these jobs.

To bump pnpm, update `packageManager` and `engines.pnpm` in the root `package.json` and the exact
`dependencies.pnpm` in `tools/pnpm-bootstrap/package.json` together. With the pinned Node active,
start with no `tools/pnpm-bootstrap/node_modules` and regenerate using
`npm install --package-lock-only --ignore-scripts --prefix tools/pnpm-bootstrap`, then run the
bootstrap `npm ci` command above. Review the generated sha512 values and confirm Linux and macOS
x64/arm64 entries remain present. With the bootstrap bin directory on PATH and the wrapper fallback
disabled, run `pnpm install --lockfile-only --ignore-scripts` and
`pnpm install --frozen-lockfile --ignore-scripts`; the frozen install proves the new lock. Regenerate and review
both `tools/pnpm-bootstrap/package-lock.json` and `pnpm-lock.yaml` in the same change; commit the resulting
lockfile edits with the manifest pins. The project lock can stay byte-identical if regeneration
finds no dependency change. Never type hashes by hand. Update the offline proofs' expected binary
version with the pins. Run the workflow guards, the offline bootstrap proofs
(`COMPASS_PNPM_TEST_CACHE` names an isolated npm cache populated by the bootstrap install), and the
canonical pre-PR checks. See [frontend development](docs/contributing/frontend.md#everyday-commands) for
contributors' toolchain setup.

Every other frontend package follows [Updating frontend packages](docs/contributing/frontend.md#updating-frontend-packages),
a Dependabot proposal included: the bot rewrites the manifest and lockfile and cannot rebuild the page.

Every frontend job, `frontend-contract`, `frontend-docs` and
`actionlint` are in the aggregator's `needs` (the comment job and `frontend-macos` are not), and a
skipped result passes only when its lane is off. The required status
checks on main remain `validate`, `version-guard` and `quality-gate`. Native harness canary Node
requirements remain independent of this build toolchain.

<a id="weekly-test-report"></a>

**The weekly test report only reports.** `weekly-tests.yml` runs every Monday and on request,
measures the four suites in legs with `test_fitness.py`, plants the faults in `scripts/faults/`
with `seeded_faults.py`, reads the latest nightly Quality Gate on `main`, and
`scripts/fitness_weekly.py` keeps one issue with the result. It compares each figure with
`scripts/fitness/` (the area baselines, added up as each suite's ceiling, and the coverage ceiling in `ceilings.json`) and with the last run,
whose figures it keeps in a comment at the top of the issue. It is not a required check. A dry run,
or a run from another branch, prints the report and writes nothing. A leg added to or removed from
the workflow changes `LEGS` or `FAULT_SHARDS` with it. What holds the issue token is in
[docs/security/repository-ci.md](docs/security/repository-ci.md#weekly-test-report-the-issue-token).

**A scheduled run that really fails opens an issue.** `scheduled-failure.yml` runs
`scripts/scheduled_failure.py` after every scheduled run on `main`. Each workflow has at most one
open issue. The next failure updates it, and it closes once every job it names has passed. A macOS
job that no runner took opens nothing and closes nothing. A new scheduled workflow goes in its `workflows:` list.

## Measured Invariants

Three rules the code keeps that a green suite does not enforce. Each was learned by shipping the
defect, more than once in two cases, and each is cheap to check while writing and expensive to find
afterwards.

**A structurally-present default is not a measurement.** A field every row carries whether or not
anything ran cannot be counted, and a figure derived from one reports a fact about the schema as
though it were a fact about the session. Three instances in one milestone, none caught by a suite:
both caps in the unasked lane counted departures raised, so a board of healthy sessions never
advanced either count and the lane ran unbounded, reproduced at 480 subprocesses in a simulated day
against a documented cap of twelve; whether a session had been checked was derived from the lane
being attached, so every row claimed to have been checked the moment the switch was on, including
rows the lane never reads; and a per-session departure figure read the length of a list
`base_session` declares empty on every row, so a session nobody checked reported zero departures as
a finding. The test is to ask what the figure reads when nothing happened, and whether that differs
from the figure when something happened and found nothing. If it does not, the count is on the wrong
thing. The frontend's own shared contract says the adjacent half: every count in a sentence is
derived from the collection the rows render from, never authored.

**A new per-session published field is declared by hand in three places, and they are kept apart on
purpose.** `sessions.base_session` at its absent value, `DECLARED_SESSION_FIELDS` in
`tests/test_sessions.py`, and the owning producer's own `published()` mapping. `events.PATCHABLE` is
a fourth when an envelope may write the field, and `history.OBSERVATION_FIELDS` a fifth when it
enters session history. Two tests bind it, a constructor set-equality check and a payload
set-equality check across every harness fixture; the payload half is the one that catches a key
added after construction, and an undeclared key once left 2,325 tests green without it.

**A store that compares against `ended_at` attaches after the overlay pass, not before.** Only
`_apply_overlays` writes that field, so attaching earlier reads `None` on every row. Attaching
first retracted every `final` reading on every collection, each with a sentence saying the end was
no longer published about an end published seconds later. The comment above the
`_attach_annotations` call in `Application.collect` records it; read that before reordering
anything in that sequence, because three of the calls around it are ordered for reasons of their
own and one of them is deliberately ordered by convention alone.

A change to a component or view updates its story and passes `pnpm test:stories`. Storybook is where the
interface is verified now: a story's `play` function asserts what a reader sees and does, in pinned
Chromium, offline. New UI or UX behaviour is proven there, not in a new browser proof.

**Make the first layer plain.** Before changing anything a reader sees, read the
[Calm Compass record](docs/design-calm-compass.md). Write for someone new to Compass, including
non-technical readers. Use its [glossary](docs/design-calm-compass.md#glossary) as the only
first-layer vocabulary, on the board first and then on the reader-facing surfaces the record names.
Keep CLI flags, skill action names, route slugs, data tokens and model prompts as written.
Keep technical evidence available through the shared **Show technical details** control where the
record calls for it. Reserve monospace, capitals for emphasis and raw identifiers for that layer.
Keep what Compass can't see visible on the first layer. Use icons through
[`frontend/src/ui/icons.tsx`](frontend/src/ui/icons.tsx). Use a modal only for an irreversible
action wider than its card.

## Code Comments

Comments record decisions. The code already says what it does, and a comment that restates it goes stale the first time the line changes.

Write one when the reader could not otherwise know:

- **Why not the obvious alternative.** A constant that looks arbitrary, a branch that looks inconsistent with the one beside it, an ordering that someone could "tidy up" into a bug. This is the common case here, because the alternative is not in the file.
- **What was measured.** A value derived from a real observation, with the observation named.
- **What was tried and rejected.** If it is small, a comment. If re-deriving it would cost a day, it belongs in `docs/design-*.md` and the comment is a pointer.

Do not write one to restate the line below it, to summarize a function its name already summarizes, or to defend every small choice.

Length follows the decision, not the code. A one-line change can deserve two lines of why; it rarely deserves six. If the explanation runs longer than the code it explains, the reason is durable enough for `docs/design-*.md`, and the comment shrinks to a reference.

The citation syntax is checked by `RuntimeDecisionCitationsTest` in `test_documentation.py`.
It reads `.py`, `.js`, `.css` and `.html` recursively under `compass_runtime`, without importing
those files or using the network. The finite local-label grammar is `D1`, `D-1`, `DEC-1`, `AC1`,
`AC-1`, `DR-1`, `N-1`, `NUI-1`, `Q-1`, `R-1`, `S-1` and `U-1`, with decimal digits in place of
`1` and exact token boundaries (no adjoining word character or hyphen). Each retained active label
must be the entire link text of a same-line link, such as
`[D-4](docs/design-cross-platform.md#d-4)`, without whitespace
inside the target. Paths are repository-relative, confined to root Markdown or Markdown below
`docs/`, and include an exact heading fragment or explicit HTML anchor. The checker uses
`scripts.validate_plugins.heading_slugs`; keep long links intact on their own line when needed.

Intentionally absent historical records may use this per-occurrence form:

```text
decision-history: DR-8 | 4de75d29 | repaired grouping bug; the bound now lives in sessions
```

The marker exempts only the label immediately after `decision-history:`. It requires a lowercase
hex commit (7–40 characters) or an ISO date (`YYYY-MM-DD`), and a nonempty reason after the second
` | `. A history marker never exempts another label on the same line. If the old ruling still
justifies current behavior, cite the current contract too, or replace the shorthand with that
contract. Remove unnecessary labels instead of inventing archival headings to preserve them.

This is a lexical reachability check, not a semantic review: a link to an existing but wrong owner
passes. Reviewers must check that the ruling supports the sentence and that a history claim is true.
Bare tracker keys such as `DRC-4396`, roadmap identifiers such as `A5` and `B2`, lint/encoding tokens,
and new label families are outside its grammar. It neither queries trackers nor requires globally
unique labels, and has no line-number allowlist. The rest of this comment standard remains a review
obligation, like the prose voice standard in `sync-docs`.

## Versioning and Releases

The plugin version must be identical in three places: `compass/.claude-plugin/plugin.json` (the
source of truth `bump_version.py` reads and writes from), `compass/.codex-plugin/plugin.json`,
and `compass-gemini/gemini-extension.json`. The plugin description must be identical in four:
those three manifests plus the Antigravity `compass/plugin.json` (`compass-droid/.factory-plugin/plugin.json`
carries only name and description without a version field). `scripts/validate_plugins.py`
enforces both.

Version fields are **owned by the tag-driven Release workflow** — never edit them in a PR (the `version-guard` check fails any PR that does).

**A tracked `RELEASE_HOLD` file at the repository root puts releases on hold**, and none is tracked
now. The hold that covered the React cutover lifted for 1.0.0, after the legacy page and its
`--frontend legacy` rollback were removed and the Python-only install and backend-connected
development checks passed on one build of `main`. The guard is not prose:
`scripts/release_transition.py resolve` refuses while the file is on `main`, for a fresh release and a
resume, before any verifier or credential, `assert-checkout` asks again before anything is published,
an unreadable `main` refuses rather than passing, and `scripts/tests/test_release_transition.py` rehearses it
against temporary repositories. Do not edit or delete the file to get a release through; the owner lifts
it in a reviewed pull request. The `compass-release` skill owns the procedure.

Which number to cut is a separate question from how to cut it, and the `compass-release` skill owns it: it reads the surfaces changed since the last tag rather than the commit prefixes, and its own history section carries the measured reason why. It also owns the pre-flight checks, the post-tag verification, and the optional announcements in Slack and in the Spacedock Discord's public `#changelog`. Invoke it rather than reasoning from the commit log by hand. To release:

```bash
git checkout main && git pull
git tag v0.2.0        # v-prefixed is canonical (bare 0.2.0 also works — pick ONE form per release)
git push origin v0.2.0
```

The Release workflow is nine jobs, split by what each may hold:

- `resolve` (read-only token, no key) validates the tag (must be on main, strict semver, strictly greater than every existing release tag — back-tagging is impossible) and fixes one **target** commit before anything runs: the main tip for a fresh release, or the existing `chore(release): <tag>` commit for a resume. A resume needs more than that subject and the manifest version, which a pull request can carry: the commit must have exactly one parent, be committed by the release bot (`BOT_EMAIL`), and change only the owned manifests' `version` values against its parent (the archive proof's own `check_changes`); `assert-checkout` asks again in the `release` job. Both modes refuse a version tagged under both spellings (`0.2.0` and `v0.2.0`).
- `verify-frontend` and `verify-tree` (read-only token, checkout with `persist-credentials: false`, no deploy key) check out exactly that target, on a resume as well as a fresh release. The first installs the pinned Node and pnpm with dependency scripts denied, rebuilds the React bundle and compares it with the tracked artifact, runs lint, types and tests, and runs the hostile inline parser and Python-only installed browser proofs. It installs Chromium as the gate's Storybook job does, in the same step with the same limit and no host package, and does not restore it from a cache: actions/cache extracts an entry with `tar -P`, so an entry another run wrote, after third-party code ran in it, could put files anywhere on the runner before any step checked them. The verification-log exposure described under [Quality Gate](#quality-gate) is closed here too: pinned pnpm is installed through npm, with no setup-action restore or post-job save. The pnpm store, verification log, Node, pip and Chromium are not cached, and no release job restores or saves a cache of any kind. The other is a matrix job that runs the dashboard test suite in the quality gate's five shards (`scripts/run_tests.py --shard N/5`), one runner each, and its first leg also runs the contract validator, its own tests and the bump-version tests, once. It exists because several of those start `node` whenever it is on PATH. Whole, the suite took 11 to 15 minutes of its 20-minute step limit on one runner, and a slow runner stopped v3.4.0 and v3.12.0 with no test failed. Each job records its verified commit, and `release` needs both. A matrix job has one output whichever leg writes it, so every leg refuses any commit but the target before it records one. Neither is the quality gate, which already ran on every commit that reached main. A release step that runs a command CI also runs has the same time limit as CI's step, held equal by `CiLimitsTest` in `test_release_workflow.py`: the first release run to share the frontend suite timed out at 3 minutes on a suite that had passed, because the gate gave it 6. If a CI step times out and you raise its limit, the test fails until the release step's limit matches.
- `build-cli` (read-only token, checkout of the target with `persist-credentials: false`, no deploy key) runs once per release target, on a host of that OS and architecture because PyInstaller cannot cross-compile: `macos-15`, `macos-15-intel`, `ubuntu-22.04-arm` and `ubuntu-22.04`. Each installs the toolchain from `requirements-cli.txt` (generated from `requirements-cli.in`, every file held to its sha256) wheels-only with `--require-hashes --no-deps`, under the Python 3.12 it embeds. The release and pull request build matrices pin the same Astral python-build-standalone release asset and SHA-256 for each target. Both workflows verify the download before extracting it. `scripts/package-cli.sh` runs the built executable and refuses OpenSSL below 3.5.0. `scripts/smoke-cli.sh` repeats the check on the unpacked archive. Release uploads the archive under a stable target name, replaces that artifact on a re-run and fails if the archive is missing. The binary is built before `release` bumps the manifests, so `package-cli.sh` stamps its `--version` from the release version it is given, and the smoke run checks that `--version` agrees with the archive name. The Linux hosts are the oldest images offered, because a PyInstaller binary needs at least the glibc of the machine that built it. `release` waits for all four, so a failed build stops the release before anything is pushed, tagged or published.
- `attest-cli` holds `contents: read`, `id-token: write` and `attestations: write`, with no deploy
  key or persisted checkout credentials. It downloads the four named build artifacts from this run.
  In dry-run mode, `scripts/publish-cli.sh` validates them and generates the same four-line manifest
  the uploader will use. A separate signer input adds the digest of the manifest itself. The pinned
  GitHub action publishes the five digests as build provenance. A failed attestation blocks the
  `release` job before it mutates refs or creates a public release.
- `release` is the only job with `RELEASE_DEPLOY_KEY`, and it runs no Node, pnpm, npm, corepack or frontend dependency code. Its first command is plain shell: fresh mode checks `HEAD` equals the target, resume mode detaches onto the target, so no repository script runs while `HEAD` is unverified. Then `assert-checkout` confirms every verifier recorded that same SHA, one `chore(release)` bump commit is written via `scripts/bump_version.py`, `git archive` of that exact commit is proven with Python and PyYAML only (installed wheels-only and with `--require-hashes` from `requirements-release.txt`, which lists the sha256 of every file PyPI published for the pin, so a file added to that release later is refused) (`scripts/verify_release_archive.py`: version parity, a diff confined to the `version` value of the owned manifests with duplicate JSON keys and file-mode changes refused, a byte-identical React bundle, the runtime inventory, the page integrity check and a launcher start under an empty PATH), and only then the bump is pushed, the tag moved onto it, `stable` advanced (forward only) and a GitHub Release published with an explicit `--latest` computed by `release_transition.py latest` from tags fetched immediately before publication. A higher tag in that snapshot keeps an older release from taking the Latest badge. An existing public release is left as it is. An existing draft stops publication. A resume keeps running the verified target's release scripts while the key is present: switching to main's copy would execute code outside the target the verifiers checked. Older targets without a required subcommand fail closed; they need a release target carrying the updated tooling.
- `attach-cli` holds the repository write token and can add release assets. It treats archives as data,
  keeping build dependencies and their output away from the deploy key. `scripts/publish-cli.sh`
  requires exactly four `compass_<version>_<os>_<arch>.tar.gz` files and hashes them. It requires the
  resulting `checksums.txt` to match the attested digest before it uploads all five files in one
  `gh release upload --clobber` call. The job reports the uploaded manifest's SHA-256 to Homebrew.
  The archives reach `releases/latest` about a minute after the release is created.
- `marketplace` (read-only token, checkout of the target with `persist-credentials: false`) runs after `release` and holds a different key: `MARKETPLACE_DEPLOY_KEY`, the private half of a write deploy key on `spacedock-dev/marketplace` alone, so it can neither push to main here nor move a tag. The listing tracks `stable`, so a release reaches installs without this job; it stamps the released version onto the `compass` entry's `version` field, which is what the marketplace displays and what an installed copy compares against to notice an update. `scripts/publish-marketplace.sh` clones the marketplace, runs `scripts/update_marketplace.py`, and pushes one `compass <version>` commit to its main, retrying from a fresh clone when another product's release lands first and never forcing. The updater refuses an entry that does not point at `stable` under `compass/`, and never moves the version backwards, so re-running only this job is always safe. It runs git, ssh, ssh-keygen, curl, jq and the Python standard library, and no dependency code. Rotating the key is replacing the deploy key on the marketplace repository and this repository's secret together.
- `homebrew` (read-only token, checkout of the target with `persist-credentials: false`) runs after `attach-cli`, because the formula it writes names the four archives and their published checksums, and holds a third key: `HOMEBREW_TAP_DEPLOY_KEY`, the private half of a write deploy key on `spacedock-dev/homebrew-tap` alone. `scripts/publish-homebrew.sh` takes that digest from `attach-cli`, fetches the release's public `checksums.txt` with `curl` (no token) over HTTPS only, redirects included, at TLS 1.2 or newer, and refuses the file unless its SHA-256 matches, before it renders anything. It then clones the tap, runs `scripts/update_homebrew.py` to render `Formula/compass.rb`, and pushes one `compass <version>` commit to its main, retrying from a fresh clone and never forcing. The formula installs the whole archive folder into `libexec` and links the program as `compass` and `spacedock-compass`, the name Spacedock looks for on PATH. It states `version` outright, and its test asserts that `compass --version` prints it. The renderer refuses a checksums file that is not exactly the four archives of the version and never moves the formula backwards, so re-running only this job is always safe. It runs git, ssh, ssh-keygen, curl, jq and the Python standard library, and no dependency code. Rotating the key is replacing the deploy key on the tap and this repository's secret together. Both publish scripts hand `ssh` the key and `known_hosts` paths through exported variables quoted inside a single-quoted `GIT_SSH_COMMAND`, so the scratch path is never parsed by the shell git starts. The key covers the whole tap, so it could also overwrite other products' formulas, the same trade-off Subspace's key makes.

Each distribution job binds `GITHUB_TOKEN` in the publish step's environment for the SSH host-key
lookup. `scripts/fetch-github-host-keys.sh` uses `ssh-keygen` from the runner's existing OpenSSH
client to check the keys before either clone. See the
[release credential boundary](docs/security/repository-ci.md#release-workflow-the-deploy-key).

The archives are what Spacedock's installer reads. Each unpacks to one `compass/` directory holding the `compass` program and the interpreter and modules it carries, so a user needs no Python, and Spacedock's install table row for it is kind `tree` with program `compass/compass`. The `CLI package` workflow (`.github/workflows/cli-package.yml`) runs the same build and smoke run on all four targets for any pull request that touches the runtime, the packaging scripts or `requirements-cli.txt`, so a break is found in review instead of in a release; it is not a required check, because a path filter would leave a required context pending. COMPATIBILITY.md owns what the binary does and does not cover.

The Git transition decisions live in `scripts/release_transition.py` and are tested against temporary repositories with a bare origin (`scripts/tests/test_release_transition.py`, `scripts/tests/test_verify_release_archive.py`). The job boundaries are pinned by `compass/skills/compass/tests/test_release_workflow.py`. The React bundle is version-independent, so a bump must leave it untouched; a changed bundle byte after verification stops the release before `stable` moves.

The final publish step queries GitHub by tag through GraphQL so it can see drafts. It creates a
release only when the query succeeds with HTTP 200 and a single valid JSON response explicitly
reports no release for that tag without GraphQL errors. A failed or ambiguous lookup stops the job
before it calls `gh release create`.

The tag move starts a second run. On its first attempt, read-only `resolve` returns `complete` when
the tag is on its own validated bot release commit and GitHub reports a published, non-draft,
non-prerelease release with one uploaded, nonempty asset for each expected filename. It compares
the four LF-terminated lines in `checksums.txt` with GitHub's archive digests. The length of those
four lines caps both the advertised asset size and the streamed body of a successful HTTP 200
download. Resolve reads the release metadata with `gh` and streams the checksum bytes with
`curl` because `gh` can buffer a JSON response until the download finishes. Missing assets or
digests, oversized manifests and mismatched checksums permit a resume. Malformed asset records
or failed GitHub reads fail the job.

An older, internally consistent asset set can still satisfy this completion check on the first
attempt. The check reads release metadata and digests, and attestation lookup is a separate part of
[reader verification](docs/security/repository-ci.md#release-workflow-the-deploy-key). Use **Re-run all jobs** on the
same run to bypass the check, rebuild and attest the resolved target's archives, replace the assets
and retry distribution. If attestation fails during a resume, the existing release keeps its assets
until a successful upload. A rerun can attest the same digests again, and the upload replaces the
existing assets by name.

Every step is idempotent: a re-run after a partial failure resumes cleanly, verifying and publishing that tag's own release commit rather than a newer main, and tagging the version the manifests already carry releases it as-is (that is how the initial 0.1.0 ships). If main advances while the verifiers run, the `release` job fails before it pushes or tags anything. Recovery is **Re-run all jobs** on the same run, never Re-run failed jobs (which keeps the stale target) and never pushing the tag again (it already exists, so nothing starts): only a full re-run runs `resolve` again, which takes the new tip or resumes the tag's own release commit. If main advances between the tag push and `resolve`, the release includes those extra commits. A resume of a release commit that predates the frontend toolchain cannot pass `verify-frontend` and needs a manual release. Release tags are immutable — a tag ruleset blocks deleting or moving them.

## Portability Rules

Shared skill bodies must work in every harness:

- No `${CLAUDE_PLUGIN_ROOT}` in skill bodies — resolve resources relative to `SKILL.md`.
- No `.claude/skills/` paths in skill bodies — reference the bundled skill path, not a user cache.
- No host-specific tool names (`mcp__claude_ai_*`, `ToolSearch(`, `Skill(skill=`, `subagent_type`) — describe capabilities semantically.
- The validator (`scripts/validate_plugins.py`) rejects all six of these markers in any bundled Markdown.

One exception is admitted on purpose: the shipped skill's `allowed-tools` frontmatter key, which
Claude Code reads and Codex and Antigravity ignore, holds `Bash(...)` rules naming
`${CLAUDE_SKILL_DIR}`. The validator admits only exact launcher commands there, with no wildcard,
and the reason is recorded in
[the design record](docs/design-reading-a-session.md#owner-ruling-2026-11-06-the-skill-pre-approves-its-own-actions-in-claude-code).

These rules apply to Markdown **under `compass/skills/`**. In `AGENTS.md` and `CLAUDE.md` the same
strings are the documentation of the rule and must stay.
