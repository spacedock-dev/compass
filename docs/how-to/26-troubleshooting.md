# Troubleshooting

Find what you see, then follow the link beside it. The other guides hold the full procedures; this
page says which one applies. A problem that looks like a defect belongs in an issue, and a security
problem goes through [Reporting a vulnerability](../../SECURITY.md#reporting-a-vulnerability).

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](#several-installed-copies) shows.

## The board will not start

| You see | Do this |
|---|---|
| `python3` older than 3.12, or a traceback on start | [When `python3` is older than 3.12](02-old-python.md) |
| `Compass: port 4553 is already in use.` after `--daemon` | A dashboard is probably running already. Run `--status`, or `--stop` and then `--daemon` to restart it with your options |
| `--stop` finds nothing but the port stays held | [A port is stuck](#a-port-is-stuck) |
| `--daemon` printed no error and no browser opened | `--daemon` opens none. Go to http://127.0.0.1:4553/, which is IPv4 only, so not the `localhost` spelling |
| No graphical session | `python3 -m webbrowser` and `notify-send` need a desktop. Run `ssh -L 4553:127.0.0.1:4553 HOST` and open the same address. Under systemd use a **user** unit, because a system unit reads `~` as `/root` and hides every harness store |
| The board is up and empty | A different copy or `COMPASS_HOME` than your hooks use: [several installed copies](#several-installed-copies), then [ports and state](23-ports-and-state.md) |

Fixed when `--status` exits `0` and the page opens.

## A harness is missing

A collector skips a store it cannot read, so a wrong path and an idle machine look the same. Run
`--diagnose` and read the store lines, not the harness lines ([See why a harness is missing](10-missing-harness.md)).

| The store lines say | Likely cause and fix |
|---|---|
| The store is somewhere else | Set the harness's store variable and confirm the line moved ([ports and state](23-ports-and-state.md#point-each-client-at-the-new-port)) |
| Present but unreadable | A permission or a sandbox. Flatpak and Snap write inside theirs, and Snap hides dotfiles such as `.claude`. Run Compass where it can read the store |
| Read, but a session is absent | No activity inside the window (24 hours by default, `--window-hours`), marked handled, or on another dashboard |
| Windows, few sessions | Claude's project directory names are long, and without `LongPathsEnabled` a store can pass 260 characters. Those transcripts are skipped. Enable long paths |
| Copilot, no row | A session directory with no `events.jsonl` is not a Copilot row yet |

## No notifications

A notification needs a wait to report. Gemini CLI, Antigravity, Goose and Droid report none
([the harness matrix](../../COMPATIBILITY.md#harness-matrix)), and nothing here changes that.

| Harness or setting | Why nothing arrived |
|---|---|
| Any | [Quiet hours](22-quiet-hours.md) hold alerts back, and a session has a 60-second cooldown between them |
| Any, Linux or Windows | No native alert exists there. A browser notification needs an open tab and your permission. [The status line](20-status-line.md) and [nudges away from the desk](21-reach-nudges.md) work without one |
| Any, macOS | `osascript` exits zero under Do Not Disturb and with the hosting application's notifications off, so "handed over" does not mean a banner drew |
| Any | The hook posted to another port or `COMPASS_HOME`, or the dashboard started with `--no-events` ([ports and state](23-ports-and-state.md#check-it-worked)) |
| Claude Code | A permission prompt with no tab open needs the `Notification` hook, which the plugin does not write ([Make the board live](05-live-board.md)) |
| Codex | Untrusted hooks are skipped, and with approvals off no prompt opens ([Approve Codex lifecycle hooks](06-codex-hooks.md)) |
| Pi | The adapter is missing, events are off, or Pi restarted and lost a standing prompt ([Pi](08-pi-prompts.md)) |
| OpenCode | Only parent sessions report, from a plugin copied into each project with events on. A child's permission and question events are not read ([OpenCode](09-opencode-waits.md)) |
| Cursor | A wait is published only inside the activity window, so a session left at a prompt long enough never alerts. A subagent's gate is not read. Answer in the terminal or watch Needs you |
| Copilot | A headless `copilot -p` run without `--allow-all-tools` denies each gated call at once, so no wait opens |

Fixed when the test event in [Make the board live](05-live-board.md#check-it-worked) moves a row to
Waiting on you and, on a Mac, raises a banner.

## A check will not run

| You see | Do this |
|---|---|
| A reason in place of the button | Neither `claude` nor `codex` is an absolute path on the dashboard's PATH. Install one and restart |
| It reads only prompts and titles, and spends nothing | That harness has no observed-record reader ([the matrix](../../COMPATIBILITY.md#harness-matrix)) |
| The control is off for AI use | Pause all AI use, `--no-observer-model` or `--no-harness-usage`. Press Resume AI use or restart without it ([turn a feature off](25-turn-off.md)) |
| The daily limit is reached | Progress checks share 100 attempts over a rolling 24 hours. Read the stored result |
| Your Claude Code settings stopped it | [When Claude Code settings stop a check](13-managed-settings.md) |
| `Nothing has been typed for this session` | Save a goal on the session page, then press again ([Check progress](12-check-progress.md)) |

Terminal refusals are in [When something goes wrong](../../HOW_TO_USE_TERMINAL.md#when-something-goes-wrong).

## A session cannot reach the board, or a question never appears

| You see | Do this |
|---|---|
| A question never appears | The lane is off, or the first call was gated in the terminal. Check `"ask":true` in the payload, then the grant ([the ask lane](04-ask-lane.md)). `--no-ask` switches it off |
| The session cannot reach the dashboard but the page works | The command sees a different network, machine, `COMPASS_HOME` or port. Run `--status --port PORT` in your terminal and in the session, and use the one that can reach it |
| A hook works in one shell and not another | Two Pythons on the PATH. Use one interpreter |
| Waiting on you after you answered | It clears on the session's own next transcript write, `SessionEnd` on a clean Claude Code exit, or a restart. A killed session looks like one left at a prompt |
| The live header says "stalled" | Two refreshes were missed. Restart the dashboard; the page needs no reload |

## A port is stuck

Run `--stop` first: it stops the dashboard on that port and waits until the port is free. If a
program still listens, [Stop a dashboard, and unstick a port](24-stop-dashboard.md) shows how to find it,
including the Windows forms. A dashboard on another port is not stuck; [ports and state](23-ports-and-state.md)
covers running a second one.

## Several installed copies

<a id="find-the-copy-your-commands-will-run"></a>

Guide 1, [Find the copy your commands will run](01-find-launcher.md), points here. Every command runs `server.py` through the `launch.py` beside it. A checkout and several cached
versions can coexist. Use the installation your harness reports as active, even when a newer
version is cached. A cache search cannot tell you which one the harness loaded.

Run the listing for your harness from the project where you use Compass:

| Harness | Inspect | Which path to use |
|---|---|---|
| Claude Code | `claude plugin list --json` | The enabled Compass entry's `installPath`, then `skills/compass`. Check `scope` and `projectEnabled` for this project. The install records in `~/.claude/plugins/installed_plugins.json` also carry `installPath` and `scope`, but do not alone establish that a plugin is enabled. |
| Antigravity / AGY | `agy plugin list --json` | The enabled Compass entry's `path`, then `skills/compass`. The local listing exposed `name`, `enabled` and `path`; no Compass entry was installed there during verification. |
| Codex | `codex plugin list --json` | Use the loaded Compass skill's directory if the harness exposes it. The local CLI listing failed during verification, so an active-path field could not be verified. If you cannot identify it, choose explicitly from the candidates below. |

If a listing is unavailable, omits the path, or leaves several applicable entries, stop and choose
the copy you intend to run. Do the same for other harnesses or a checkout. Do not take the first
search result or the highest cached version as the active installation.

This Bash snippet lists candidates in the default install locations and waits for your choice. Paste
the absolute skill directory from the harness report, or your explicit choice, without quotes or a
`~` abbreviation. For a relocated installation, paste its absolute directory even if it is not listed.
An empty answer or a directory missing either launcher runs nothing and clears any earlier `SKILL`:

```bash
unset SKILL
find -L "$HOME/.claude/plugins/cache" "$HOME/.codex/plugins/cache" "$HOME/.gemini/config/plugins" \
  -type f -path '*/skills/compass/server.py' -exec dirname {} \; 2>/dev/null || true
printf 'Choose the active Compass skill directory (absolute path): '
if IFS= read -r compass_skill &&
   [ -f "$compass_skill/launch.py" ] &&
   [ -f "$compass_skill/server.py" ]; then
  SKILL="$compass_skill"
  python3 "$SKILL/launch.py" "$SKILL/server.py" --diagnose
else
  printf 'Choose a directory containing both launch.py and server.py; nothing ran.\n' >&2
  false
fi
```

`SKILL` holds what other pages write as `<skill-dir>`. Keep it for every command in this shell, including `--status` and `--stop`. Repeat the
selection after a plugin update or when switching harnesses. The `$SKILL` snippets were checked with
an isolated home and stub launchers, including paths with spaces; they did not contact a real board.

Use the same interpreter every time. The one that started the server is recorded in its state file,
and a second Python on the PATH is the usual reason a hook works from one shell and not another. On
native Windows `python3` is not a reliable spelling; use `python` or `py -3`.

Fixed when `--diagnose` runs against the directory you chose.
