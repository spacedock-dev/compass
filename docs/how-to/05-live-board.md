# Make the board live rather than polled

Without hooks, state comes from reading session stores on a cadence. With them, a harness pushes
events to the dashboard as things happen.
[notifications.md](../../compass/skills/compass/reference/notifications.md#notifications) owns the hook JSON, the event names, and
which ones matter. The snippets need an absolute path the shipped skill cannot name: resolve it with
`$SKILL`, which [Several installed copies](26-troubleshooting.md#several-installed-copies) sets.

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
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

Feed the dashboard the event Claude Code sends when it asks for permission, for a session already on the board. Set the port once; the
commands below use it. `4553` is the default; for another dashboard, change the line to its port (`--status` prints it).

```bash
PORT=4553
```

1. List the sessions: run the launcher with `--sessions --port "$PORT"`. A session's `Resume:` line ends in its id.
2. Send the event, with that id:

   ```bash
   printf '{"hook_event_name":"PermissionRequest","session_id":"SESSION-ID"}' \
     | python3 "$SKILL/launch.py" "$SKILL/event_hook.py" claude "$PORT"
   ```

   Use `codex` for a Codex session.
3. Within a few seconds, run `--sessions --port "$PORT"` again. The row moves to `Waiting on you`, with `Waiting for: Block reported`. If it still reads
   `Working`, run it again.
4. Send the event that clears it: run step 2's command with `UserPromptSubmit` in place of `PermissionRequest`. The row returns to `Working`.
   It stays `Working` for the next 90 seconds, whatever else arrives.
5. If you added the `Notification` hook, post its payload to the dashboard. `notify_hook.py` takes a URL, not a port; the default is
   `http://127.0.0.1:4553/api/notify`, and this one follows `PORT`:

   ```bash
   echo '{"session_id":"SESSION-ID","message":"Claude needs your permission to use Bash","notification_type":"permission_prompt"}' \
     | python3 "$SKILL/launch.py" "$SKILL/notify_hook.py" "http://127.0.0.1:$PORT/api/notify"
   ```

   Wait until 90 seconds have passed since step 4, then run `--sessions --port "$PORT"`. The row reads `Waiting on you` and `Waiting for:` shows the
   message, `Claude needs your permission to use Bash`. Sent inside those 90 seconds, the message is held until they pass. A session still writing to its
   transcript reads `Working`. On a Mac this also raises a desktop banner.

If the row does not move, the hook found no dashboard to tell. Check that the port (for step 5, the URL) in the command is the one `--status`
reports, that the dashboard shares the hook's `COMPASS_HOME` ([ports and state](23-ports-and-state.md#check-it-worked)), and that it was not
started with `--no-events`. Quiet hours hold step 5 back. These payloads are trimmed to the fields the hook reads. They were
not run for this guide from a signed-in Claude Code or Codex session; a real permission prompt
should move the same row.
