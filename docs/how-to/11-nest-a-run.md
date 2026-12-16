# Nest a launched run under its coordinator

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- A Claude Code or Codex coordinator, and a running dashboard that each child harness reports to.
- Codex hooks approved, when a child runs under Codex. [Approve Codex lifecycle hooks](06-codex-hooks.md) says how.

Keep Compass running and each child harness reporting to it. A declaration links
only to a parent already visible on that board; it creates no row. From a Claude Code
coordinator's shell commands, `CLAUDE_CODE_SESSION_ID` names that coordinator (measured on
Claude Code 2.1.325). After [choosing the installed copy](26-troubleshooting.md#several-installed-copies):

```bash
COORDINATOR_SID="$CLAUDE_CODE_SESSION_ID"
python3 "$SKILL/launch.py" "$SKILL/server.py" --set-group 'Parser team' \
  --session "claude:$COORDINATOR_SID"
COMPASS_PARENT_SESSION="claude:$CLAUDE_CODE_SESSION_ID" codex exec 'Review the parser tests'
COMPASS_PARENT_SESSION="claude:$CLAUDE_CODE_SESSION_ID" claude -p 'Review the parser documentation'
```

From a Codex coordinator's shell commands, `CODEX_THREAD_ID` names its own session
(measured on Codex 0.169.0):

```bash
python3 "$SKILL/launch.py" "$SKILL/server.py" --set-group 'Parser team' \
  --session "codex:$CODEX_THREAD_ID"
COMPASS_PARENT_SESSION="codex:$CODEX_THREAD_ID" codex exec 'Review the parser tests'
COMPASS_PARENT_SESSION="codex:$CODEX_THREAD_ID" claude -p 'Review the parser documentation'
```

Codex noninteractive runs silently skip untrusted hooks, so the child's SessionStart never
declares its parent. [Approve Codex lifecycle hooks](06-codex-hooks.md) first.

Outside those coordinator shells, use the published harness and session id in `/api/data`, keep
`session_id` from the coordinator's SessionStart hook input, or choose its UUID before starting
Claude Code with `--session-id UUID`. A full Claude UUID can identify a row that uses an
eight-character board key. UUID hex matching ignores case and keeps the published identity.
Compass refuses ambiguous matches.
The children keep their own goals and readings.

The label is local display metadata, at most 40 characters, and never part of a model prompt.
A linked child with no own label inherits it. To clear the Claude coordinator's own label and
restore inheritance (use `codex:$CODEX_THREAD_ID` for the Codex coordinator):

```bash
python3 "$SKILL/launch.py" "$SKILL/server.py" --set-group "" \
  --session "claude:$COORDINATOR_SID"
```

The write works through a pipe and fails when annotations are disabled. Its receipt describes
the normalized label, including a clear when all characters are removed by masking.
Parent declarations arrive only at SessionStart and survive a resume that omits the variable.
Received claims persist across dashboard restarts, under the bounds, expiry and failure rules in
the [security contract](../../SECURITY.md#launcher-parent-declarations-and-group-labels). `--forget`
removes them while retaining user-authored groups; `--no-events` neither loads nor saves them.
Persistence cannot recover a SessionStart never received, including a claim lost on a restart
before upgrading from the memory-only implementation. An unknown or expired parent remains
unlinked; self-links and cycles are refused.

## Check it worked

Once the child has started, run the launcher with `--sessions` (for a dashboard not on port 4553, add `--port PORT`). The coordinator's row carries
`Group: Parser team`. The child's row carries `Group: Parser team (from parent)` and `Child of` followed by the coordinator's title.

If the child has no `Child of` line, no link was made: the parent was not on the board when the child started, its id was misspelled,
the variable was not in the child's environment, or the child's SessionStart never reached the dashboard (for Codex, hooks not
[approved](06-codex-hooks.md)). The label is separate: `Group:` alone on the coordinator means only the first command worked.
