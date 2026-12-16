# Make the board live rather than polled

Without hooks, state comes from reading session stores on a cadence. With them, a harness pushes
events to the dashboard as things happen.
[notifications.md](../../compass/skills/compass/reference/notifications.md#notifications) owns the hook JSON, the event names, and
which ones matter. The snippets need an absolute path the shipped skill cannot name: resolve it with
`$SKILL`, which [Find the copy your commands will run](01-find-launcher.md) sets.

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-launcher.md) shows.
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

## Check it worked

Feed the dashboard the event Claude Code sends when it asks for permission, for a session already on the board. These commands reach the
dashboard on port 4553. For another dashboard, add `--port PORT` to `--sessions`, add its port last to `event_hook.py`, and give
`notify_hook.py` a URL, as the steps show.

1. List the sessions: run the launcher with `--sessions`. A session's `Resume:` line ends in its id.
2. Send the event, with that id:

   ```bash
   printf '{"hook_event_name":"PermissionRequest","session_id":"SESSION-ID"}' \
     | python3 "$SKILL/launch.py" "$SKILL/event_hook.py" claude
   ```

   Use `codex` for a Codex session. For a dashboard not on port 4553, add its port last, as in `claude 4871`.
3. Within a few seconds, run `--sessions` again. The row moves to `Waiting on you`, with `Waiting for: Block reported`. If it still reads
   `Working`, run `--sessions` again. Send `UserPromptSubmit` the same way and it returns to `Working`.
4. If you added the `Notification` hook, post its payload to the dashboard. Its first argument is a URL, not a port:

   ```bash
   echo '{"session_id":"SESSION-ID","message":"Claude needs your permission to use Bash","notification_type":"permission_prompt"}' \
     | python3 "$SKILL/launch.py" "$SKILL/notify_hook.py" http://127.0.0.1:4553/api/notify
   ```

   For another dashboard, change `4553` in the URL to its port. The row reads `Waiting on you` and `Waiting for:` repeats the message.
   A session still writing to its transcript reads `Working`, and so does one sent `UserPromptSubmit` in the last 90 seconds, until that
   passes. On a Mac this also raises a desktop banner.

If the row does not move, the hook found no dashboard to tell. Check that the port (for step 4, the URL) in the command is the one `--status`
reports, that the dashboard shares the hook's `COMPASS_HOME` ([ports and state](23-ports-and-state.md#check-it-worked)), and that it was not
started with `--no-events`. Quiet hours hold step 4 back. These payloads are trimmed to the fields the hook reads. They were
not run for this guide from a signed-in Claude Code or Codex session; a real permission prompt
should move the same row.
