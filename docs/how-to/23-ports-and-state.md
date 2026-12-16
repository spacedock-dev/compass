# Move it: ports, a second dashboard, and where state lives

`--port` moves the listener. `COMPASS_HOME` moves everything Compass writes: its state
file, the dismissal, history and annotation stores and the daemon log. Two
dashboards on different ports coexist, each with its own state file.

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- **Security.** `--host 0.0.0.0` lets whatever reaches the port read and act on the whole board, with no authentication. Try the ssh tunnel below first. [SECURITY.md](../../SECURITY.md#known-and-accepted) states the scope.

## Point each client at the new port

`--port` moves the dashboard only. A client left at the default reaches nothing, or another dashboard. Only OpenCode and Pi read `COMPASS_PORT`.

| Client | What to give it |
|---|---|
| The plugin's bundled lifecycle events (Claude Code, Codex, Antigravity) | They name no port and reach only 4553. Add a hook per event, from [notifications.md](../../compass/skills/compass/reference/notifications.md#notifications), section 3, with the port last: `event_hook.py claude 4871`, `event_hook.py codex 4871`, `agy_hook.py <hook> 4871` |
| The `Notification` hook | The whole URL: `notify_hook.py http://127.0.0.1:4871/api/notify` |
| Antigravity's status line | The port: `statusline_hook.py 4871` |
| The ask-lane MCP server | Claude Code: no argument, the plugin registers it; start the session with the dashboard's `COMPASS_HOME`. Codex: nothing in the inherited `COMPASS_HOME`, else the port after `mcp_server.py` ([Codex](04-ask-lane.md#register-the-mcp-server-in-codex)) |
| OpenCode and Pi | `COMPASS_PORT=4871`, and the dashboard's `COMPASS_HOME` if it is not `~/.compass` |
| The Paseo panel | Nothing: it picks the newest dashboard from `compass-<port>.json` in `PASEO_COMPASS_HOME`, `COMPASS_HOME` or `~/.compass` ([guide](27-paseo-plugin.md)) |

A hook reads the dashboard's capability from `compass-<port>.json` in its `COMPASS_HOME`; the right
port in the wrong home does nothing. [Check it worked](#check-it-worked) shows how to tell.

The per-harness store variables `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GEMINI_CLI_HOME`, `COPILOT_HOME`,
`PI_CODING_AGENT_DIR` and `PI_CODING_AGENT_SESSION_DIR` point Compass at a store somewhere other
than its default. Set one and confirm with `--diagnose` that the store line moved, rather than
assuming it did.

`--host` moves the bind address, and it is the one flag here that changes who can read the board
rather than where you read it from. It takes two values: `127.0.0.1`, the default, and `0.0.0.0`,
every interface. Nothing narrower is accepted. `--host 10.0.0.2` is a usage error, not a bind, because
`--status`, `--stop`, the hook forwarders and the MCP server all reach the dashboard over loopback
and a single-interface bind does not answer there. Binding one interface is a reasonable thing to
want; it is refused rather than half-supported. IPv4 only, too: the server has never spoken IPv6, so
`--host ::1` is a usage error rather than a bind failure.

Nothing authenticates the reader that arrives. Whatever can reach the port reads the whole board:
every session's titles, prompts and project paths. It can also POST to the board, including stopping
the dashboard and answering a question a session is waiting on. The Host and Origin checks still
refuse a hostname, so a web page cannot rebind its way in, but they cannot tell one remote address
from another. [SECURITY.md](../../SECURITY.md#known-and-accepted) states the scope.

So the first thing to try is not this flag:

```bash
# On the machine you are reading from. Nothing on the dashboard host changes.
ssh -L 4553:127.0.0.1:4553 you@the-agent-machine
python3 -m webbrowser -t http://127.0.0.1:4553/
```

Keep both ports in `ssh -L` equal to the server's `--port`. A different local port can load the board, but actions are
refused with 403; the board shows that sentence when an action is refused this way.

That gets a remote board over a channel that already authenticates you, with the dashboard still
bound to loopback. Reach for `--host` when there is no ssh to be had, such as a container publishing
a port or a VM whose host browser cannot see its loopback:

```bash
python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --port 4553 --host 0.0.0.0 --daemon
```

Then open `http://<the machine's address>:4553/`. Not its hostname: a name is refused whichever
address it resolves to, and that is the rebinding defense rather than a bug. `--daemon` re-spawns
itself on Windows and carries the address across, so a detached remote-bound dashboard stays remote
bound.

A board opened this way, or through a login proxy with `--allow-host`, shows every session, but
the actions that spend a model call or open a message's whole text stay on the dashboard's own
machine: Summarize, Check progress, opening a later direction, corrections, Find goal, the Live
monitor and saving Settings. Pressing one shows "This action works only on the computer running
Compass, or through an ssh -L tunnel to it." Use the tunnel above for those.

On an exe.dev VM the proxy runs on the VM itself and connects over loopback, so keep the default
bind and name the VM with `--allow-host`; `--host 0.0.0.0` is not needed there. To let people the
proxy has signed in run those actions too, add `--login-proxy exe.dev` and one `--allow-user` per
email address. Everyone else, and anyone reaching the port some other way, still gets the
refusal above. This relies on the VM staying private: if you share it publicly with
`share set-public`, remove both flags. [MANUAL.md](../../MANUAL.md) has the rules for both flags, and
[SECURITY.md](../../SECURITY.md#known-and-accepted) says what they trust.

Both `--status` and `--stop` find a live instance by probing the port, so neither needs the home the
dashboard was started with. Tested: a dashboard started under a scratch `COMPASS_HOME` was stopped
by a `--stop` issued with no `COMPASS_HOME` at all, and its state file was cleaned up anyway, because
the process removes its own on the way out.

## Check it worked

For a second dashboard on port 4871 with its own home:

1. `COMPASS_HOME=~/.compass-b python3 "$SKILL/launch.py" "$SKILL/server.py" --port 4871 --status` prints
   `Compass: running on port 4871 (pid ..., since 12:16) http://127.0.0.1:4871/`.
2. `ls ~/.compass-b/compass-4871.json` lists the file. `--status` finds a dashboard by probing the port, so it answers from any home. This
   file is what tells a hook the dashboard is there.
3. Send a hook event with the port last, from that home, as in [Make the board live](05-live-board.md#check-it-worked):

   ```bash
   printf '{"hook_event_name":"PermissionRequest","session_id":"SESSION-ID"}' \
     | COMPASS_HOME=~/.compass-b python3 "$SKILL/launch.py" "$SKILL/event_hook.py" claude 4871
   ```

   The row moves on that dashboard.

If the row stays put, the port or the home differs from the dashboard's. The right port with another home leaves it as it was.

<a id="analyze-a-session"></a>
