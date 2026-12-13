# Use Compass in Paseo

The Compass plugin for Paseo shows a session's goal and its progress check in Paseo's Explorer,
beside the conversation. It also puts a badge on each workspace row. The plugin reads everything
from a Compass dashboard running on the same computer as Paseo's daemon. It works with Claude Code
and Codex sessions.

## Before you start

- Run Compass, Paseo's daemon and your agent sessions on one computer. The plugin talks only to
  `127.0.0.1` on the daemon's computer. A daemon inside Docker, or on a different computer from
  Compass, can't reach the dashboard.
- Use Paseo 0.20.2 or newer on the daemon and on every Paseo app you open it from.
- Use a Compass release newer than 3.7.1.
- Paseo plugins are trusted code with no sandbox. The plugin's server part runs with the daemon and
  can use that computer's files, processes and network. Its app part runs inside each Paseo app.
- A plugin is turned on for the whole daemon. Every Paseo app paired with that daemon, phones
  included, can then read your goals and quotes and press Check progress.
  [SECURITY.md](../../SECURITY.md#the-compass-plugin-for-paseo) says what that exposes.

## Install the plugin

1. In the Paseo app, turn on Settings > Plugins > Enable plugins, if plugins are off.
2. Install the plugin from its Git folder:

   ```bash
   paseo plugin install git:spacedock-dev/paseo-plugins:compass
   ```

   Once Compass is listed in the Paseo plugin registry, install it from its registry listing
   instead.
3. Run `paseo plugin ls` and check that `compass` shows `running`.

## Start Compass

1. On the daemon's computer, start Compass the way you usually do, for example by asking your agent
   to "open compass". [How to set up](../../README.md#1-how-to-set-up) lists every way to start it.
2. If you start Compass with `COMPASS_HOME` set, give Paseo's daemon the same folder as
   `PASEO_COMPASS_HOME` or `COMPASS_HOME`. A daemon started by the desktop app may not see the
   variables your shell sets.

The plugin looks for Compass in `PASEO_COMPASS_HOME`, then `COMPASS_HOME`, then `~/.compass`. It
looks only at the names and ages of the `compass-<port>.json` files there and never opens them.
When several dashboards are running, it uses the newest one that answers. Show technical details
in the panel names its port.

## Open the panel

1. Open a Claude Code or Codex session in Paseo.
2. Open Compass in the Explorer.

The panel follows the agent tab you focus. It keeps the last agent while a file or terminal tab has
focus. On a phone it opens as Paseo's full-screen Explorer.

| The panel shows | What it means |
|---|---|
| This session | The title of the session the panel follows, and its state in Compass's words: Working, Waiting on you, Quiet or Ended. |
| Goal | Your saved goal, or a draft Compass found. You can edit it. Goal history lists your earlier goals. |
| Is it on track? | The latest progress check. A Claude Code session gets a level, such as On track or Off course. A Codex session gets "Departs from your goal" with a count, or "No departure found in what Compass read", and no level. |
| Quotes | Each quote carries its entry number and time, such as `#41 · 10:58`. "N new entries since" counts what the session wrote after the check. |
| A next step | When the answer is Can't tell, one plain sentence says what would help. |
| Check progress | Runs a new progress check. It uses AI and counts against your daily allowance. The first press shows a notice, and What is sent shows where the session data goes. |
| Live monitor | A quiet line when the Live monitor is on. The panel never turns it on. |

Cancel stops a running check. Closing the panel only stops watching it, and the check finishes on
the board.

## Read the workspace badge

Each workspace row shows the most urgent stored check among its Claude Code and Codex sessions.
Off course comes first, then Out of date, then On track. A workspace with no stored check shows no
badge, and a Can't tell answer or a Codex session with no level adds nothing to it. The badge reads stored checks every 30
seconds and never starts one.

## When the panel says something is wrong

| The panel says | Do this |
|---|---|
| No Compass board answered. | Start Compass on the computer running Paseo's daemon. |
| Paseo can't find Compass home. | Point `PASEO_COMPASS_HOME` at the Compass folder on the daemon's computer. |
| This version of Compass is too old for the plugin. | Update Compass on the daemon's computer. |
| Compass can't check this kind of session yet. | Open a Claude Code or Codex session. |

[COMPATIBILITY.md](../../COMPATIBILITY.md#the-compass-plugin-for-paseo) lists the supported Paseo
versions and platforms.
