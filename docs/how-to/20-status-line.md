# Show waiting sessions and quota in the Claude Code status line

Claude Code can run a command to draw its status line. `--footer` is a command for that: it prints one
short line with the number of your other sessions that are waiting on you and your tightest quota window,
for example `1 waiting · 5h 82% resets in 2h 9m`. It needs no browser, but it needs a running dashboard
to know about the waits: `spacedock-compass --daemon` starts one. Compass edits no settings file and
never replaces a status line you have, so both procedures below are yours to apply.

## Before you start

- Claude Code, with a status line you can edit in its settings.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- A running dashboard, for the waiting count: `spacedock-compass --daemon` starts one.
- **Security.** `--footer` sends no request and starts nothing. `--forward-usage` sends only the five-hour and seven-day percentages and reset times, to the dashboard on this computer. [SECURITY.md](../../SECURITY.md#usage-quota-reads-the-quota-fetcher) owns what is sent and kept.

Checked on Claude Code 2.1.319. Its [`statusLine.refreshInterval`](https://code.claude.com/docs/en/statusline)
re-runs the command while you are idle, in seconds, with a minimum of 1. Without it, a change in the footer may wait until the next turn to appear. Claude Code runs a status line per open session.

What the line says, and when it says nothing:

- `AI use paused` appears while the shared permission store confirms the pause. Choose Pause all AI
  use on the board or run `spacedock-compass --pause-model-calls` from any shell. Choose Resume AI
  use on the board to clear the message on the next footer refresh.
- Slightly off course or Off course follows the session's Sessions row while the saved evidence
  still matches.
- `Live monitor on` means this session's monitor is on. Start it from the session page, type
  `/compass:compass monitor on` inside the session, or run
  `spacedock-compass --monitor --session claude:ID` from another terminal. A short reason such as
  `monitor off: session ended` can appear for five minutes after it stops. Turning the monitor
  off yourself is silent.
- `N waiting` counts other sessions waiting on you and pending questions in the Needs you queue.
  The count leaves out the session showing the status line, and is left
  out when it is zero, when the dashboard is not running, or when the file is more than a minute old.
  While nothing is collecting, the dashboard restamps a file whose content has not changed every 15 seconds,
  so a state that changes only with the passing of time is not seen until the next event or collection.
- `waits not reported for Goose, Droid` names the harnesses on your board that cannot say when they are
  waiting, so a quiet line is not read as a quiet board. These are the names the board's coverage note uses.
- `5h 82% resets in 2h 9m` is whichever of the five-hour and seven-day windows is the more used. Claude
  Code supplies it, only for Pro and Max subscriptions and only after the session's first reply. A window
  that has already reset, or whose percent it cannot read, is left out rather than shown as zero.
- Anything it cannot tell, it leaves out and still exits `0`. A status line discards error text, so it
  prints none.

It sends no request and starts nothing. On the owner's machine, 15 runs with real status-line JSON
took a median of about 50 milliseconds for `--footer` alone. A session is found from the
`--session claude:SESSION_ID`, then from the `session_id` Claude Code sends, then from
`CLAUDE_CODE_SESSION_ID`. [SECURITY.md](../../SECURITY.md#the-status-line-files) owns what the dashboard writes
for it.

## A status line of its own

Add this to the Claude Code settings file you choose (`~/.claude/settings.json` for every project),
using the `server.py` you pinned in [Several installed copies](26-troubleshooting.md#several-installed-copies):

```json
{
  "statusLine": {
    "type": "command",
    "command": "python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --footer",
    "refreshInterval": 5
  }
}
```

The installed directory carries the plugin version, so the path moves on every update. The
[standalone binary](../../README.md#standalone-binary) takes the same option and does not move: use
`/path/to/compass/compass --footer`.

## A status line you already have, such as Barista

A status line command has one slot, so keep your command and add Compass to it with a wrapper. The wrapper
reads the JSON once, because it arrives on standard input and can be read only once, hands it to your
existing command, hands the same text to `--footer`, and prints both. Save it as
`~/.claude/statusline-with-compass.sh` and make it executable:

```bash
#!/bin/bash
input=$(cat)

# Your existing status line command, unchanged. For Barista, the barista.sh you already run.
existing=$(printf '%s' "$input" | "$HOME/.claude/barista/barista.sh")
footer=$(printf '%s' "$input" | python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --footer)

if [ -n "$footer" ]; then
  printf '%s  %s\n' "$existing" "$footer"
else
  printf '%s\n' "$existing"
fi
```

Then point `statusLine.command` at that script and set a 10-second refresh:

```json
{
  "statusLine": {
    "type": "command",
    "command": "~/.claude/statusline-with-compass.sh",
    "refreshInterval": 10
  }
}
```

The wrapper's cost is the wrapped command's: Barista takes about 470 ms per run and the footer about
50 ms. In 15 runs on the owner's machine with real status-line JSON, Barista alone had a 472 ms
median; this wrapper had a 525 ms median and a 1,337 ms maximum. Each open Claude Code session runs
its own copy, so the wrapper uses a longer interval.

If your command is the one Claude Code names in `statusLine.command` today, put that exact command in place of the
`barista.sh` line.

Barista already has a module that shows quota, so for Barista the footer's quota segment repeats it. Take
it out by giving `--footer` a copy of the JSON without `rate_limits`; the waiting count is unaffected:

```bash
footer=$(printf '%s' "$input" | jq -c 'del(.rate_limits)' | python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --footer)
```

Barista 1.8.0 does not run a module file you drop into its `modules` directory: it decides which
modules exist from fixed lists in `barista.sh`, and it hands the status line JSON only to its own
`context`, `model` and `cost` modules. A wrapper is the route that works without editing Barista. This
was run against a scratch copy of Barista 1.8.0 and its own `barista.conf`, with the `--footer` line
appended as in the script above. The wrapper was also run inside a live Claude Code 2.1.317 session on
macOS, started with a scratch settings file through `claude --settings` so nothing in the user's own settings
was touched: the bar showed Barista's row followed by the footer segment. The `resets_at` Claude Code sends
is a number of epoch seconds, and the [payload record](../captures/claude/status-line-2.1.317-macos.jsonl)
holds the field names and types. [Checking it](#checking-it-worked-on-your-own-status-line) below shows how
to see the same on yours.

## Show Claude's allowance on the board from your status line

Your AI allowance can leave Claude out even while Claude Code works normally. Compass reads Claude's
figures with the login Claude Code stored, and on a Mac that login can sit in a Keychain item Compass
does not read: Claude Code names the item after the folder it keeps its settings in, and Compass reads
only the default name and never searches the Keychain for another. The board's log then says
`[claude] usage fetch: no oauth token`.

Claude Code also hands the same two figures to its status line, and `--forward-usage` passes them on to
the board. It reads the status line's JSON on standard input and sends the five-hour and seven-day
percentages and reset times to the running dashboard, and nothing else from that JSON: not the session
id, the transcript path, the folder or the model. It reads no credential, prints nothing, never starts a
dashboard and always exits `0`. [SECURITY.md](../../SECURITY.md#usage-quota-reads-the-quota-fetcher) owns
what is sent and kept.

A status line command has one slot, so add it to a wrapper beside your own command, as for the footer
above. For a status line you already have, such as Cortado, save this as
`~/.claude/statusline-with-compass.sh`, make it executable, and point `statusLine.command` at it:

```bash
#!/bin/bash
input=$(cat)

# Your existing status line command, unchanged. For Cortado, the cortado.sh you already run.
printf '%s' "$input" | "$HOME/.claude/cortado/cortado.sh"
# Claude's quota for the board. It prints nothing, so the line above is all the bar shows.
printf '%s' "$input" | python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --forward-usage >/dev/null 2>&1
```

If you already use the Barista wrapper above, add only the last line to it. If your status line is
`--footer` alone, the wrapper is the footer and the forwarder, each given the same JSON:

```bash
#!/bin/bash
input=$(cat)

printf '%s' "$input" | python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --footer
printf '%s' "$input" | python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --forward-usage >/dev/null 2>&1
```

The [standalone binary](../../README.md#standalone-binary) takes the same option:
`/path/to/compass/compass --forward-usage`.

What to expect:

- Claude appears in Your AI allowance after a session's first reply. Claude Code sends no figures
  before that, and a session that has not replied yet changes nothing on the board.
- Claude Code sends these figures only for Claude subscriptions such as Pro and Max.
- Every open session's status line sends its figures, idle ones included. The board keeps the higher
  figure within each window. It usually keeps the later reset, though a window with an earlier
  reset can replace one that has gone unreported for five minutes.
- A window leaves the board once it resets, or once no session has reported it for the activity
  window, 24 hours by default.
- Turn off quota reading hides Claude's figures from this source too, in Your AI allowance, a
  project's Usage and alerts view and Needs you. The dashboard still receives and keeps them;
  `--no-usage` makes it drop them on arrival.
- Where Compass can also read the login, the two sources make one Claude row, and the per-model
  weekly limits come from the login. They disappear when the status line reports a new week,
  until a fetch supplies limits for that week.
- Two Claude accounts on one machine share one Claude row, because the status line does not say
  which account it reports.

This was checked with hand-built payloads in the shape Claude Code documents, through the wrapper
with a stand-in for the existing command, against a dashboard on a spare port: the wrapper printed
the stand-in's line alone, a payload without `rate_limits` changed nothing, and the next payload put
Claude's two windows in `/api/data` with nothing else from it. On 2026-11-24 it ran live: a Claude
Code session's status line, through this wrapper with Cortado as the existing command, put Claude's
five-hour and weekly figures in Your AI allowance. In five runs each on a machine under heavy load,
`--footer` took a median of about 0.9 seconds
and `--forward-usage` about 1.2 seconds; the 50 millisecond footer figure above was measured on an
unloaded machine.

To check yours without waiting for Claude Code, feed it a payload by hand while the dashboard runs,
with a reset two minutes from now:

```bash
printf '{"rate_limits":{"five_hour":{"used_percentage":40,"resets_at":%d}}}' $(( $(date +%s) + 120 )) \
  | python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --forward-usage
```

What you see depends on what the board already holds:

- If Your AI allowance showed no Claude five-hour figure, it shows 40% within a few seconds, when the
  board next collects, and the test figure leaves the board when its two minutes are up.
- If it already showed one, that figure usually stays: it resets later than the test figure, and the
  board keeps the later window, the same rule that stops an idle session pulling a real reading back.
- The exception is a figure that came from the status line when no session has posted for more than
  five minutes, which is common without `refreshInterval`. The test figure then replaces it, and two
  minutes later Claude's five-hour figure leaves the board until a session's status line next
  updates. Nothing is lost: the next update brings the real figure back.

To see that the dashboard took the post either way, send the same body to its route directly. The
answer `{"ok":true,"usage":1}` means one window was received; `"usage":0` means it was refused, for
example because the reset had already passed; a 404 means the dashboard is a release without the
route:

```bash
printf '{"rate_limits":{"five_hour":{"used_percentage":40,"resets_at":%d}}}' $(( $(date +%s) + 120 )) \
  | curl -s --data-binary @- -H 'Content-Type: application/json' http://127.0.0.1:4553/api/usage/claude
```

<a id="checking-it-worked-on-your-own-status-line"></a>

## Check it worked

Without waiting for Claude Code to redraw, feed the command a payload by hand, with a session id from your
board:

```bash
printf '{"session_id":"YOUR-SESSION-ID"}' | python3 /path/to/skills/compass/launch.py /path/to/skills/compass/server.py --footer
```

A second session left waiting on a permission prompt makes the first one's line read `1 waiting`, such as
`1 waiting · waits not reported for Droid`. To check the allowance, send the payload in the section above, to the dashboard on port 4553 or, for another dashboard, its port, and read
`{"ok":true,"usage":1}`.

If the allowance post answers `"usage":0`, the window was refused, or the dashboard was started with `--no-usage`, which drops the figures on arrival.
If `--footer` prints nothing, that session has no file yet, which takes one dashboard collection after the session first appears. On Windows the standard input is read in a thread that is given a quarter of a second and
then abandoned, because a pipe cannot be polled there. That path has not been measured.

Background: [the recorded idle refresh check](../design-runtime-architecture.md#r-1-one-responsibility-per-file-and-the-launcher-owns-none), which used scratch settings.
