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
- Use Compass 3.9.0 or newer.
- Paseo plugins are trusted code with no sandbox. The plugin's server part runs with the daemon and
  can use that computer's files, processes and network. Its app part runs inside each Paseo app.
- A plugin is turned on for the whole daemon. Every Paseo app paired with that daemon, phones
  included, can then read your goals, quotes and later messages offered for review, and press Check progress.
  [SECURITY.md](../../SECURITY.md#the-compass-plugin-for-paseo) says what that exposes.

## Install the plugin

1. In the Paseo app, turn on Settings > Plugins > Enable plugins, if plugins are off.
2. Install the plugin from its Git folder:

   ```bash
   paseo plugin install git:spacedock-dev/paseo-plugins:compass
   ```

   Compass is also listed in the Paseo plugin registry as
   [Compass](https://paseo.sh/plugins/spacedock-dev/compass), and you can install it from that
   listing instead.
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
| At a glance | How long the session has been running and how many files it changed. For a quiet session, Start to last recorded activity stops at its own last activity. |
| Is it on track? | The latest progress check. A Claude Code session gets a level, such as On track or Off course. A Codex session gets "Departs from your goal" with a count, or "No departure found in what Compass read", and no level. The line under the check says when it ran, such as "Checked 5 minutes ago", and "N new entries since" counts what the session wrote after it. |
| Quotes | Each quote carries its entry number and time, such as `#41 · 10:58`. |
| Steer back | When a saved check finds a departure from your saved goal, a suggested message for the agent. The next section says what its buttons do. |
| A next step | When the answer is Can't tell, one plain sentence says what would help. |
| Check progress | Runs a new progress check. It uses AI and counts against your daily allowance. The first press shows a notice, and What is sent shows where the session data goes. |
| Live monitor | A quiet line when the Live monitor is on. The panel never turns it on. |

If Compass asks about a later message, edit the goal if it changed. If the goal still
fits, review all the messages shown and choose Keep goal. If that button is missing,
keep the goal on the Compass board. Check progress again when you are ready.

Cancel stops a running check. Closing the panel only stops watching it, and the check finishes on
the board.

## Steer the agent back

Steer back offers two buttons under the suggested message:

- Put in composer adds the message to that agent's composer on the device you pressed it on. On a
  wide screen Paseo moves the cursor there. On a phone, close the Explorer to edit the draft.
- Copy puts the message on your clipboard.

Neither button sends anything. You edit the message and send it yourself, or leave it. Once the
agent's next message from you appears in Paseo, the panel says "Sent. Give the agent a turn, then
check progress again." Compass doesn't compare what you sent with the suggestion.

Each press first records the suggestion with Compass, as Copy message on the board does. If
Compass can't record it, the panel says "Compass could not record the copy. Your clipboard and
composer are unchanged." Press Refresh to read the session again. If Compass has marked the check
out of date or withdrawn it, neither button changes your clipboard or composer, and the panel reads
Compass again.

## Read the workspace badge

Each workspace row shows the most urgent saved check among its Claude Code sessions. Off course
comes first, and covers Slightly off course and Way off course too. Out of date comes next, then On
track. A workspace with no saved check shows no badge. A Can't tell answer adds nothing to the
badge, and neither does a Codex session, because a Codex check has no level. The badge reads saved
checks every 30 seconds and never starts one.

## When the panel says something is wrong

Each message comes with one next step.

| The panel says | Its next step |
|---|---|
| No Compass board answered. | Start Compass on the computer running Paseo's daemon. |
| Paseo can't find Compass home. | Set PASEO_COMPASS_HOME to the Compass folder on the computer running Paseo's daemon. |
| This version of Compass is too old for the plugin. | Update Compass on the computer running Paseo. |
| This board needs a newer plugin. | Update the Compass plugin in Paseo. From a terminal, run `paseo plugin update compass`. |
| Compass can't check this kind of session yet. | Open a Claude Code or Codex session. |
| Compass has not found this session. | Check that this session appears on the Compass board. |

When no board answers or Compass home is missing, the panel also asks "Which setup applies?". Choose
Compass isn't installed, Paseo runs in Docker or Compass runs elsewhere, and the panel says what to
change for that setup.

[COMPATIBILITY.md](../../COMPATIBILITY.md#the-compass-plugin-for-paseo) lists the supported Paseo
versions and platforms.
