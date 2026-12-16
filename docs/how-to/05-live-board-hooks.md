# Make the board live rather than polled

Without hooks, state comes from reading session stores on a cadence. With them, a harness pushes
events to the dashboard as things happen.
[notifications.md](../../compass/skills/compass/reference/notifications.md#notifications) owns the hook JSON, the event names, and
which ones matter. The snippets need an absolute path the shipped skill cannot name: resolve it with
`$SKILL`, which [Find the copy your commands will run](01-find-your-launcher.md) sets.

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-your-launcher.md) shows.
- A running dashboard. [Start, check and stop the dashboard](../../HOW_TO_USE_TERMINAL.md#start-check-and-stop-the-dashboard) says how to start one.
- **Security.** Hooks post events to the dashboard on this computer. [notifications.md](../../compass/skills/compass/reference/notifications.md#notifications) owns what each event carries.

The plugin registers its own lifecycle events: ten for Claude Code, eight for Codex (approve them
when Codex asks, or its rows are only scanned) and two for Antigravity. Left to you: Claude Code's `Notification` hook, with a `SessionEnd` hook beside it; Antigravity's status line.
"Hooks" here are yours; the plugin's are "events".

Check progress reads a Claude Code session's last turn once Claude Code records it finishing, which
it does when the Stop event is registered (the plugin registers it), whichever board you view. An
idle Claude Code session whose last turn has no recorded finish, such as an interrupted turn, is
read up to its last recorded entry instead, and the result says so. A Codex session is read the same
way: through its last turn once its own record shows a turn finished, with or without hooks reaching
this board, and up to its last recorded entry when it shows none. Any other harness can be read
after its session ends only when its hooks reach this board.
