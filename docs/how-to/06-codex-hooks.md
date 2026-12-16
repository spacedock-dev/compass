# Approve Codex lifecycle hooks

## Before you start

- Codex with the Compass plugin installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.

Codex runs Compass's hooks only after you trust them, and skips untrusted ones silently,
so Codex sessions stay scan-only until then. On Codex 0.177.4:

1. Start `codex` interactively. `codex exec` cannot answer the review.
2. At **Hooks need review**, choose **Review hooks** and read each command.
3. Choose **Trust all and continue**. It covers every listed hook, other plugins' included.
   **Continue without trusting (hooks won't run)** leaves Compass's skipped.

The wording comes from the release's binary, not a live run. `--dangerously-bypass-hook-trust`
skips the review for one invocation and saves no trust; the offline parent-variable measurement
used it. Steps: [notifications.md](../../compass/skills/compass/reference/notifications.md#codex).

## Check it worked

1. Run the launcher with `--sessions` and note a Codex row's id from its `Resume: codex resume ID` line.
2. Send it the event Codex's hook sends:

   ```bash
   printf '{"hook_event_name":"PermissionRequest","session_id":"ID"}' \
     | python3 "$SKILL/launch.py" "$SKILL/event_hook.py" codex
   ```

3. Within a few seconds, `--sessions` lists the row as `Waiting on you`, with `Waiting for: Block reported`. If it still reads `Working`,
   run `--sessions` again. Send `UserPromptSubmit` the same way to clear it.

These commands reach the dashboard on port 4553. For another dashboard, add `--port PORT` to `--sessions` and its port last to
`event_hook.py`, as in `codex 4871`.

If the row does not move, the dashboard is not taking Codex events: see [Make the board live](05-live-board.md#check-it-worked). That check
cannot show whether Codex trusts the hooks. For that, ask a Codex session to run a command that needs approval. Its row should turn
`Waiting on you` before you answer, and stay a scanned row if you chose **Continue without trusting**. The trust review and
that live prompt were not run for this guide: Codex 0.177.4 was installed but not signed in.
