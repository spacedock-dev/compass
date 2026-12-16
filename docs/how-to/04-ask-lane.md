# Let a session ask you a question

Compass ships one MCP tool, `ask_operator`. A session that hits a decision it cannot make calls it,
the question appears as a card on your dashboard, the tool call blocks until you click an option, and
the option you clicked is what the session gets back. Nothing else Compass does reaches into a
running session, and this only happens because the session asked.

Two harnesses can reach it: Claude Code, where the plugin registers the server for you, and Codex,
where you register it yourself. Antigravity and Gemini CLI cannot, for reasons below.

It pays off on unattended runs. An attended session usually does not call the tool at all, because
ending its turn already reaches you. That was measured both ways, so do not install this
expecting your next attended session to start asking questions.

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- A running dashboard. Without one the tool has nowhere to put the question and declines. [Start, check and stop the dashboard](../../HOW_TO_USE_TERMINAL.md#start-check-and-stop-the-dashboard) says how.
- **Security.** The option you click goes back into the session, so its model provider sees it. [The ask lane](../../SECURITY.md#the-ask-lane-ask_operator) has the full account.

Your copy has to contain `mcp_server.py`, beside `server.py`. If it is missing, your release
predates the ask lane and no configuration will help:

```bash
ls "$SKILL/mcp_server.py"
```

The examples below use port 4601, where they were run. The default is 4553.

## Claude Code: nothing to register, one permission to grant

The plugin declares the server itself, so there is nothing to add anywhere. Confirm the harness sees
it:

```bash
claude mcp list
```

```
plugin:compass:compass: python3 /.../compass/skills/compass/launch.py /.../compass/skills/compass/mcp_server.py - Connected
```

The tool arrives under a name qualified by both the plugin and the server key:

```
mcp__plugin_compass_compass__ask_operator
```

Guessing that name is the one setup step that fails silently, so read it from the harness rather than
writing it out.

The first call is gated in your terminal before it reaches Compass. At default permissions the call
is refused and nothing reaches the dashboard, so there is no card and no question. The session is
told:

```
Claude requested permissions to use mcp__plugin_compass_compass__ask_operator, but you haven't granted it yet.
```

Interactively that is a prompt; an unattended run has nobody to answer it, so grant it in advance. The grant is per project directory, in that
project's `.claude/settings.local.json`:

```json
{
  "permissions": {
    "allow": [
      "mcp__plugin_compass_compass__ask_operator"
    ]
  }
}
```

With that in place the same session called the tool, the card appeared, and the clicked option came
back with no permission denial recorded. [SECURITY.md](../../SECURITY.md#the-ask-lane-ask_operator) owns
what granting it means and what it does not.

If your dashboard is not on the default port or not under `~/.compass`, export `COMPASS_HOME` in
the shell you launch the harness from. The manifest passes no environment of its own and the server
inherits the harness's, which is how the runs above reached a dashboard on 4601 with its state under
a scratch directory. No port needs configuring.

## Register the MCP server in Codex

The plugin does not register it. Set `SKILL` to Codex's installed copy, then point Codex at
`launch.py` and the `mcp_server.py` beside it. The CLI writes the table for you:

```bash
codex mcp add compass --env COMPASS_HOME="$HOME/.compass" \
  -- python3 "$SKILL/launch.py" "$SKILL/mcp_server.py"
```

That is the whole configuration; writing it by hand into `~/.codex/config.toml` is equivalent.
Replace both paths with your copy's:

```toml
[mcp_servers.compass]
command = "python3"
args = [
  "/Users/you/.codex/plugins/cache/compass-marketplace/compass/0.12.0/skills/compass/launch.py",
  "/Users/you/.codex/plugins/cache/compass-marketplace/compass/0.12.0/skills/compass/mcp_server.py",
]

[mcp_servers.compass.env]
COMPASS_HOME = "/Users/you/.compass"
```

Three things about that block:

- The version is in the path. Upgrading installs beside the old copy and leaves the table on the
  version you registered, so re-run `codex mcp add` after an upgrade.
- The `env` block is only needed for a relocated `COMPASS_HOME`. Leave it out and the server looks
  in `~/.compass`, where a default dashboard publishes its state file.
- A port can be given directly instead: `args = [".../launch.py", ".../mcp_server.py", "4601"]` makes the server try
  4601 first. Verified with no state file at all to read.

Check it:

```bash
codex mcp list
```

`Auth: Unsupported` is normal, since the server has no authentication to support. The env value is
masked in that listing rather than dropped. Codex names the tool `mcp__compass__ask_operator`,
qualified by the server key alone, which is not the same shape as Claude's.

Codex gates the call too, and its own approval policy decides. Under a plain `codex exec`, whose
policy is `never`, the call never reaches Compass and the session is told `MCP tool call requires
approval, but approval policy is never`. With approvals available, `codex exec --approve-for-me`,
the same call went through end to end and Codex held the tool call for a 75 second wait before
delivering the answer. An interactive session raises an approval prompt on the first call instead.

Codex also has a per-server key for a standing grant:

```toml
[mcp_servers.compass]
default_tools_approval_mode = "auto"   # accepted values: auto, prompt, writes, approve
```

Codex validates those four values, but setting `auto` did not override `codex exec`'s `never` policy
and under `--approve-for-me` the call was approved either way, so nothing here proves what it does in
an interactive session. Treat it as the thing to try, not as verified.

One difference on the board: a Codex question arrives with no session id, so its card is answerable
but does not attach to a session row. [COMPATIBILITY.md](../../COMPATIBILITY.md) owns that contract.

## Antigravity and Gemini CLI cannot register it

Antigravity's MCP surface takes a non-empty `serverUrl` per entry, which is a URL. `ask_operator` is a
stdio server, a command and its arguments, and there is no field to put it in. Gemini CLI's extension
root carries hooks only and has no manifest surface to declare a server in. Neither is a gap waiting
on a small fix, and neither has a hand configuration you could add today.

<a id="checking-it-worked"></a>

## Check it worked

| Check | Command | Good looks like |
|---|---|---|
| The dashboard is up | `python3 "$SKILL/launch.py" "$SKILL/server.py" --port 4601 --status` | `Compass: running on port 4601 (pid ..., since 12:16)` |
| The lane is on | `curl -s http://127.0.0.1:4601/api/data \| python3 -c 'import json,sys; print(json.load(sys.stdin).get("ask"))'` | `True`. Anything else means the lane is off. Do not grep for `"ask":true`: the payload is serialised with spaces after the colon, so that never matches |
| The harness has the server | `claude mcp list` or `codex mcp list` | connected, or `enabled` |
| The tool is reachable | ask the session to name its ask tool | the qualified name above, not a guess |

If the lane reads anything but `True`, it is off: see [The off switch](#the-off-switch). In a folder Claude Code does not yet trust,
`claude mcp list` reports ``folder not trusted; run `claude` here`` instead of a connection. Open `claude` there and trust the folder first.
The last two rows were not run for this guide: no harness was signed in, and Claude Code 2.1.348 would not start the server in an
untrusted folder.

`--diagnose` will not help here: it reports where session stores are searched, says nothing about the
ask lane, and its `--json` output carries no ask-related key. Use it for a missing harness, not a
missing question.

Claude Code's own MCP log, on macOS at
`~/Library/Caches/claude-cli-nodejs/<encoded-cwd>/mcp-logs-plugin-compass-compass/`, records the
connection lifecycle only. It did not contain the server's own diagnostics on either the working or
the refused path, so do not look there for why a question was declined. The reason is in
the text the tool returned to the session, which is written to be quotable.

## The off switch

Start the dashboard with `--no-ask` and the lane is closed in both directions: the routes refuse, and
the page offers no control because the payload carries no `ask` flag.

```bash
curl -s -X POST -H 'Content-Type: application/json' \
  -d '{"question":"probe","options":["a","b"]}' http://127.0.0.1:4602/api/ask
```

```
{"ok":false,"reason":"disabled"}
```

That machine-readable reason matters. A session asking a lane-off dashboard is told the truth rather
than that nothing is running, and the server stops there instead of shopping the question to another
dashboard that has the lane on. There is no per-project or per-session setting: the flag belongs to
the dashboard process, so turning the lane back on means restarting without it.

## What the session experiences

One tool call, blocked, returning one string: the label on the card you clicked, character for
character, never text from anywhere else. [SECURITY.md](../../SECURITY.md#the-ask-lane-ask_operator) owns
why the answer travels as an index rather than a string.

A card shows up to 2,000 characters of the question and 240 of each option. Anything longer ends in
`…` inside that limit. When the question is shortened, the card also says how many characters the
session sent, or, when hiding a credential is what made it too long, says that instead. The label the
session gets back is the shortened one you clicked. The Sessions list and the project views show
the question's first three lines; the session's own page shows all of it.

Everything else resolves to a decline the session can act on rather than an error it has to
interpret. Observed: nothing listening, the lane switched off, and the dashboard stopped while a
question was outstanding, which released the waiting session in 12 seconds. Each one ends by telling
the session to use its own judgement and say what it chose. A question nobody answers is retired
after five minutes and the session is told the same thing.

A second click on the same card is a no-op. Four answers racing one question produced one accepted
and three no-ops, and the session saw the first.

Compass will not answer your harness's own permission prompts, type into a terminal, or reach a
session that never called the tool.

The two trials behind that are in [the ask lane design record](../design-ask-lane.md).
