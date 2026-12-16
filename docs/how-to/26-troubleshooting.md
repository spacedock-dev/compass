# Troubleshooting

## Before you start

- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-your-launcher.md) shows.

| Symptom | Likely cause | What to run |
|---|---|---|
| A harness's sessions are missing | Its store is elsewhere, or unreadable | `--diagnose`, and read the store lines rather than the harness lines |
| The board is empty and the harness is installed | You are running a different copy than you think | Re-pin `$SKILL` with [Find the copy your commands will run](01-find-your-launcher.md) |
| A question never appears | The lane is off, or the first call was gated in the terminal | Check `"ask":true` in the payload, then check the grant |
| The session cannot reach the dashboard but the page works | The command sees a different network, machine, `COMPASS_HOME` or port | Run the same `--status --port PORT` command in your own terminal and in the session; use the terminal that can reach it |
| The session says the lane is switched off | The dashboard was started with `--no-ask` | Restart without the flag |
| A hook works in one shell and not another | Two Pythons on the PATH | Use one interpreter for everything |
| Find goal, a summary or the Live monitor says your Claude Code settings stopped it | A managed setting can move the call or run a command | Follow [When Claude Code settings stop a check](13-claude-settings-stop-a-check.md) |

Anything that looks like a defect rather than a configuration problem belongs in an issue. The
security contact is in [SECURITY.md](../../SECURITY.md).
