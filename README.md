# Compass

[![Validate](https://github.com/spacedock-dev/compass/actions/workflows/validate.yml/badge.svg)](https://github.com/spacedock-dev/compass/actions/workflows/validate.yml)
[![Quality Gate](https://github.com/spacedock-dev/compass/actions/workflows/quality-gate.yml/badge.svg)](https://github.com/spacedock-dev/compass/actions/workflows/quality-gate.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Contributor Covenant](https://img.shields.io/badge/Contributor%20Covenant-2.1-4baaaa.svg)](CODE_OF_CONDUCT.md)

Agnostic agent cartography and visualization.

Run as many coding agents as you like. Compass tells you which ones need you, which ones are fine,
and when it is safe to walk away. One local screen, every harness you use, and nothing leaves your
machine that you cannot switch off.

Open a session, set a goal and press Check progress (Analyze drift) to compare its recorded work
with your goal. How goals work on the Goal card explains what the check reads and where it stops,
including what it can read against when you haven't described what done looks like. The Claude reader's
accuracy check has not passed, and its latest correction is unmeasured, so read a level as an
account of the evidence, not a measurement.

It answers five questions, in the order a working day hits them. Which of my agents are running.
What is each one doing, and when should I come back. Is anything waiting on me. Will I hit the quota
wall before the work finishes. Did anything die quietly.
[What Compass promises](docs/promise-map.md) states each answer, names the shipped capability
behind it, and says where it stops.

Under that, Compass maps live coding-agent activity on your machine into a single local dashboard.
It shows sessions, subagents, task progress, turn ETAs, quota windows, and token output rate across
ten harnesses: Claude Code, Codex, Pi, Gemini CLI, Antigravity CLI, GitHub Copilot CLI, OpenCode,
Cursor CLI, Goose, and Factory Droid. Gemini CLI stopped serving consumer accounts in June 2026 and
Antigravity CLI succeeds it there, but enterprise and API-key use continues, so that row reads
either historical or live sessions depending on the account.

This repo contains one plugin, `compass`, the agent cartography dashboard skill.

---

## Upgrading from before 2.0

Before 2.0, `--unasked-readings` checked only Codex sessions, and it waited for a Codex permission first. Since 2.0 it also checks Claude Code sessions, and those checks need no separate permission. If you started Compass with the flag before 2.0, Claude Code sessions are now included.

Each Claude Code check sends the goal you typed, your messages in that session, and any check or command that failed, with its exit status and the end of its output. It does not send the agent's replies or the checks that passed. Compass runs the Claude Code CLI on your machine, so the words reach Anthropic under your own Claude Code sign-in and count against your AI allowance. [SECURITY.md](SECURITY.md#unasked-readings) states the exact limits, and [MANUAL.md](MANUAL.md#model-use-and-quota) owns the flag.

The flag is still off by default. Pause all AI use in the page, or start Compass with `--no-observer-model`, to stop checks.

Compass also keeps session summaries in `compass-summaries.json`, in its home folder (`COMPASS_HOME`, or `.compass` in your home directory). A file this build cannot read, such as one an unreleased build wrote, reads as unavailable, and saves never overwrite it. To remove it, stop the dashboard and run `--forget`. That also deletes your observation history, recorded session ends and all stored summaries, and it pauses all AI use and turns summaries off, so read its row in [MANUAL.md](MANUAL.md#history-and-annotations) first.

---

## 1. How to set up

### Prerequisites

- Python 3.12+. The server is stdlib-only, so there is nothing to install alongside it. A
  [standalone binary](#standalone-binary) needs no Python at all.
- To install it as a plugin: Codex, Claude Code, Antigravity/AGY, or Gemini CLI.

You do not need all four. The dashboard maps every harness it finds on the machine regardless of
which one launched it, and it runs standalone with no client installed at all:

```bash
python3 compass/skills/compass/launch.py compass/skills/compass/server.py --port 4553 --daemon
```

`--daemon` detaches so the dashboard keeps running after this shell exits. Stop it with `--stop`;
drop `--daemon` to run it in the foreground instead.

### Standalone binary

Every [release](https://github.com/spacedock-dev/compass/releases) attaches a build of the
dashboard that carries its own Python, so there is nothing else to install. Pick the archive for your
machine, `compass_<version>_<os>_<arch>.tar.gz` with `os` `darwin` or `linux` and `arch` `arm64` or
`amd64`. For new releases, verify the archive's
[build provenance](SECURITY.md#release-workflow-the-deploy-key) with the GitHub CLI, then check
it against `checksums.txt` and run it.

```bash
archive="compass_<version>_<os>_<arch>.tar.gz"
gh attestation verify "$archive" --repo spacedock-dev/compass \
  --signer-workflow spacedock-dev/compass/.github/workflows/release.yml &&
  grep -F "  $archive" checksums.txt | shasum -a 256 -c &&
  tar -xzf "$archive" &&
  ./compass/compass --port 4553 --daemon
```

It takes the same options as `server.py`. There is no Windows binary yet, and macOS may ask you to clear a
quarantine flag on a copy downloaded through a browser; [COMPATIBILITY.md](COMPATIBILITY.md#standalone-binary)
has the details and the limits.

See the [command manual](MANUAL.md) for every launcher option, defaults, environment variables
and examples, including controls for model use, history and notifications.
[Use Compass from a terminal](HOW_TO_USE_TERMINAL.md) covers the everyday commands, such as
`--sessions` and `--drift`, and what they print.

### Claude Code installation

Compass is listed in the shared Spacedock marketplace, so if you already have that marketplace you
only need the second line.

```bash
# Add the Spacedock marketplace (one-time setup, shared with the other Spacedock plugins)
claude plugin marketplace add spacedock-dev/marketplace

# Install the compass plugin
claude plugin install compass@spacedock
```

Restart Claude Code after installation.

### Antigravity / AGY installation

```bash
# From a local checkout, install the native AGY plugin
agy plugin install "$PWD/compass"
```

Restart AGY after installation.

### Gemini CLI installation

```bash
# From a local checkout, install the native Gemini CLI extension
gemini extensions install "$PWD/compass-gemini"
```

Restart Gemini CLI after installation.

Gemini installs from its own directory rather than from `compass/`. Both Claude Code and Gemini CLI
load extension hooks from `<root>/hooks/hooks.json` and neither lets that path be moved, so one shared
root would hand each harness the other's event names. `compass-gemini/` carries the Gemini manifest,
Gemini's hooks, and the two hook scripts they run.

### Droid installation

```bash
# From a local checkout, install the native Droid plugin
droid plugin install "$PWD/compass-droid"
```

Restart Droid after installation.

Droid installs from its own directory rather than from `compass/`. Both Claude Code and Droid
load plugin hooks from `<root>/hooks/hooks.json` and Droid also reads `.claude-plugin/plugin.json`,
so installing the Claude root into Droid would run hooks with Claude's harness argument and send
events to `/api/events/claude`. `compass-droid/` carries the Droid manifest (`.factory-plugin/plugin.json`),
Droid's hooks mapping measured lifecycle events, and the two hook scripts they run. If you previously
installed `compass/` into Droid, remove it with `droid plugin uninstall compass` before installing
from `compass-droid`.

### Codex installation

```bash
# Add the marketplace from a local checkout, then install the plugin
codex plugin marketplace add .
codex plugin add compass@compass-marketplace
```

Restart Codex after installation.

Installing the plugin is most of the setup. What is left is configured by hand, because a plugin
cannot write it for you: the ask-lane MCP server, Claude's lifecycle hooks, Antigravity's status
line. See [HOW_TO_USE.md](HOW_TO_USE.md) for one procedure per task.

---

## 2. Skills

| Skill | What it does | Standalone invocation |
|-------|--------------|------------------------|
| `compass` | Live agent-cartography dashboard: maps sessions, subagents, task progress, ETAs, and token rate across ten coding-agent harnesses, with input-wait notifications (native on macOS, browser notifications elsewhere), plus terminal reads and AI use controls | `/compass:compass` |

In Codex, invoke it as `$compass`. In any harness you can also just ask: "open compass" or "monitor my agents".
Add `sessions` or `sessions waiting` (`/compass:compass sessions`, `$compass sessions`) to list your sessions in the session you typed it in, without opening the dashboard (measured on Claude Code; [COMPATIBILITY.md](COMPATIBILITY.md) has the rest). In Claude Code, `/compass:compass project` reads this session's project label, its other sessions and the project brief. `/compass:compass drift` prints that session's progress reading, asking for one when none is stored, and `drift again` asks for a new one; each request counts against the daily reading limit. The answer becomes part of that session's context and goes to its model provider: [what that includes](SECURITY.md#what-can-reach-into-a-session).

Claude Code also has `goal` to read your goal, `summary` to read cited phases (starting a summary
only when none is stored), `summary update` and `summary again` to request more, `monitor on` and
`monitor off` to control a terminal Live monitor, and `pause` and `summaries off` to pause all AI use
or turn off session summaries. [Ask Compass from inside a session](HOW_TO_USE.md#ask-compass-from-inside-a-session)
explains which actions can spend and how they are guarded.

You can also read a Codex session's project brief from your own terminal.
[Read your project's brief](HOW_TO_USE_TERMINAL.md#read-your-projects-brief).

## 3. How it works

Compass is a small Python server that runs on your machine. It reads the session records your agents
already write, never changes them, and serves one dashboard at `http://127.0.0.1:4553/`.

Six kinds of traffic can leave your machine, and you can switch off each one. The quota reading
is on by default: it sends your login token to your vendor, and no session content. Model calls, CI
check reads and counts-only reach nudges start from something you do. Declaring a tracker source for Work map
enables automatic reads through its installed CLI, such as `gh` for GitHub. Run with
`--no-plan-trackers` to stop those reads. The daily release lookup is also on by default. Turn off **Look for new versions once a day** in Settings or run with
`--no-update-check` to stop it. It requests the plain release URL with no query string and sends only a
`compass/<version> (<os>; <arch>[; ci][; internal])` User-Agent beyond urllib's standard headers,
with no identifier or session content. The route counts the lookup itself from its headers.
spacedock.md counts checks in PostHog without an IP and in Plausible
with the caller's IP and user agent; CI-marked checks are not counted. Plausible stores neither and
derives approximate location from the address. See
[SECURITY.md](SECURITY.md#scope) for all six. The server listens only on `127.0.0.1`. `--host`
exposes it to your network with no password, so read that section before you use it.

[How Compass works](docs/how-it-works.md) walks through a progress check in the example, lists
what can leave your machine and how to stop it, and explains the dashboard's tabs. To see a
completed check on the board, choose See an example above the Sessions list or in Help.

Work map puts goals and items from your files and configured trackers
beside the sessions doing the work. Compass reads GitHub and Linear through their own CLIs. Linear can supply
projects and their milestones. Waiting on you can also show open issues from
configured tracker sources that are assigned to you and have a label you chose. Until you set
it up, Work map offers a prompt your coding agent can follow to write the settings file. Work map links
to the GitHub or Linear sources and issues it can identify and shows the sessions it can match
to each item. Links written in your plan text show only their host name. Work map opens only in a
browser on the Compass computer.
[Set up Work map](docs/how-to/05-plan-board.md).

The Compass plugin for Paseo shows a session's goal and progress check in Paseo's Explorer, from a
dashboard on the computer running Paseo's daemon. [Use Compass in Paseo](docs/how-to/08-paseo-plugin.md).

The [skill body](compass/skills/compass/SKILL.md) holds terminal actions and start, status and stop.
Its bundled references cover [data sources and session states](compass/skills/compass/reference/dashboard.md),
[Goals and progress checks](compass/skills/compass/reference/intent-and-drift.md),
[notifications](compass/skills/compass/reference/notifications.md), and
[options and troubleshooting](compass/skills/compass/reference/options.md).

## 4. Validation

The canonical pre-PR suite lives in [AGENTS.md](AGENTS.md#pre-pr-checks): lint, types,
frontend lint, types and tests, the contract validator, tests under coverage, and the native plugin validators.
`python3 scripts/pre_pr.py` runs the part of it a change can fail, and `--all` runs all of it.
Contributors should start from [CONTRIBUTING.md](CONTRIBUTING.md), which walks through setting it up.

See [COMPATIBILITY.md](COMPATIBILITY.md) for the cross-platform contract.

## 5. Contributing

Contributions are welcome, and new harness support is especially useful. Start with
[CONTRIBUTING.md](CONTRIBUTING.md) for setup, validation, and PR conventions. This project follows
the [Contributor Covenant Code of Conduct](CODE_OF_CONDUCT.md). Please report security issues
privately, as described in [SECURITY.md](SECURITY.md).

## 6. License

Compass's code and documentation are licensed under the [Apache License 2.0](LICENSE). See
[NOTICE](NOTICE) for attribution. Compass bundles one variable Inter face in three subsets. Its
SIL Open Font License is in `compass/skills/compass/compass_runtime/web/fonts/`.
