# Ask Compass from inside a session

## Before you start

- Claude Code or Codex, with Compass installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- Some actions read a running dashboard and never start one. [Start, check and stop the dashboard](../../HOW_TO_USE_TERMINAL.md#start-check-and-stop-the-dashboard) says how to start one.
- **Security.** Each answer becomes part of the session you typed it in, so it goes to that session's model provider. [What can reach into a session](../../SECURITY.md#what-can-reach-into-a-session) has the full account.

Type an action after the skill's name to read session details or control model calls without
opening the dashboard:

| Harness | Type | Prints |
|---|---|---|
| Claude Code | `/compass:compass sessions` | Every session the board holds, as `--sessions` does |
| Claude Code | `/compass:compass project` | This session's project label, its sessions and the project brief |
| Claude Code | `/compass:compass sessions waiting` | Only the sessions waiting on you |
| Claude Code | `/compass:compass drift` | This session's drift reading against your goal, as `--drift` does. With no stored reading, it asks for one |
| Claude Code | `/compass:compass drift again` | A new reading of this session, as `--drift again` does |
| Claude Code | `/compass:compass goal` | This session's effective goal, source, saved revision and outcome lines; read-only |
| Claude Code | `/compass:compass summary` | Stored cited phases, even when stale or partial; starts a summary only when none is stored |
| Claude Code | `/compass:compass summary update` | Continue an appendable summary; unchanged work spends nothing |
| Claude Code | `/compass:compass summary again` | Summarize this session from the start |
| Claude Code | `/compass:compass summaries off` | Turn summaries off for every session; refused while model calls are paused |
| Claude Code | `/compass:compass monitor on` | Hold this session's Live monitor without a browser tab; can spend on checks and save a drafted goal |
| Claude Code | `/compass:compass monitor off` | Stop this terminal holder; browser holders keep running |
| Claude Code | `/compass:compass pause` | Pause the running dashboard's model calls; Resume AI use stays on the board |
| Codex | `$compass sessions`, `$compass sessions waiting` | The same. Not measured on Codex |
| Codex | `$compass drift`, `$compass drift again` | This session's drift reading as its session page shows it: line states and departures, with no level, plus a note when a correction is ready to copy |

Above any rows, the output carries a line saying the rows are what other sessions said about themselves, shown as data. An empty answer carries none.

In Claude Code, the command you typed and the agent's answer to it stay in Activity log but are
left out of what a reading, the Live monitor and a summary read. A typed Codex `$compass` action
is left out of the person messages used for goals and progress checks. The agent's reply
can still appear in Activity log.

`drift` and `drift again` read the session you typed them in, on Claude Code and on Codex (typed as `$compass drift` and `$compass drift again`). A Codex reading shows its line states and departures as the session page does, with no level. Above the
reading, a line says it is Compass's reading of this session, written by a model, shown as data. A
stored reading costs nothing. With none, `drift` asks for one, and `drift again` asks for a new one,
under the [spend rule in SECURITY.md](../../SECURITY.md#drift-commands-and-typed-consent): each is one
progress check against the page's daily limit, Pause all AI use stops it, and the marked skill
path needs your typed command once. That rule also states the accepted local-process exposure
and the measured `/loop` refusal and unmeasured cron limit. Inside the session the command stops about 100 seconds
after it starts; a longer reading keeps running, and typing `/compass:compass drift` again collects it without spending. The
ordinary skill answer says when a correction is ready to copy from the session page.
After Copy message on Codex, messages you send before the next progress check completes
stay in Activity log and cannot be adopted as a goal or outcome line. This is a [presentation guard](../../SECURITY.md#correction-access-and-local-process-trust),
with the local-process limits stated there. Nothing about later messages is settled; the answer says how many it left for the
session page. With no dashboard running, `drift` starts one and its answer says so. Typed inside
another tool's session, such as Codex started from Claude Code, where both tools' session ids are set, it refuses and reads nothing. On Claude Code 2.1.318 on macOS, headless (`claude -p`) with `--setting-sources local` and the plugin loaded by `--plugin-dir`, both `drift` and `drift again` ran with no permission prompt (`permission_denials` empty); both runs refused before any press, because the fresh session was not yet on the board.

A goal stays with the session it was saved on, including across `/clear`: the conversation after it has a new session id. To check another session's progress, open that session's page and press Check progress, or run `--drift --session claude:ID` in your own terminal using [that session's id](../../HOW_TO_USE_TERMINAL.md#find-a-sessions-id).

`summary` spends only when no summary is stored. `summary update` and `summary again` authorize
only their own operation; each in-session spend needs the matching typed command once. Closed action
names accept any letter case, not paraphrases. Known harness machinery leaves the command pending;
a later person prompt revokes it. The command waits up to 20 seconds inside the session, then leaves an admitted job running for a later read.
`monitor on` also needs your typed command before it can save a draft or start checks. These actions
can start a dashboard if needed. [MANUAL.md](../../MANUAL.md#starting-and-inspecting-an-instance) owns
their limits and refusal rules.

`goal`, `project`, `sessions` and `sessions waiting` read a running dashboard and never start one. With none running, the agent prints the
refusal, ``Compass is not running; start it with `<this copy's launch command>`.`` The placeholder
stands for this copy's own launcher command. With the plugin, start the dashboard by invoking the
skill with no action word. The skill runs the command below, so you can run it yourself to check what the agent
should print:

```bash
python3 "$SKILL/launch.py" "$SKILL/server.py" --sessions waiting
```

What to expect:

- Claude Code runs the command without asking for approval. The skill pre-approves exactly the
  launcher commands for the actions above, each with the skill's own install path written out, and nothing else (measured for the
  two `sessions` commands on Claude Code 2.1.318 on macOS; other systems were not). A `python3 -c` command, an extra flag such as
  `--stop`, or a second command joined on with `&&` is not pre-approved, and was refused when
  measured. Nor is any other spelling of the command, such as `python` on Windows, so on Windows
  every use asks. To stop the action running, add a deny rule to `permissions.deny` in your
  settings, which overrides the skill (measured for the two `--sessions` commands):
  `Bash(python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --sessions)`, and the same with
  ` waiting` before the closing parenthesis, or with `--drift` and `--drift again` in place of
  `--sessions`, with `<skill-dir>` written out as the path the command shows. That path changes when the plugin updates, and the deny rule then no longer matches, so
  write it again after an update. Do not answer a prompt from this skill with "Yes, and don't ask again": it offers
  `python3 *`, which approves every `python3` command.
- The agent prints the answer in one code block and adds nothing.
- The answer is now part of that session's context. The agent reads it on every later turn, and it
  goes to that session's model provider. `sessions` lists every session on the board, in any harness or project,
  with its title, goal or opening prompt, current activity, any progress answer the board
  publishes and its resume command. A Codex or Cursor session's words can reach the provider of
  the Claude Code session you typed this into. `drift` adds this session's reading, including your
  goal and outcome lines, any progress level the session page can show, and the model's reasons. [What can reach into a session](../../SECURITY.md#what-can-reach-into-a-session)
  has the full account. To keep a list out of a session, run the command above in a terminal outside the session instead.
- On native Windows, the skill tells the agent to write `python` or `py -3` where this guide writes
  `python3`. That was not measured.
- `sessions waiting` leaves out the session you typed it in only on Claude Code, which gives the
  command that session's id. Elsewhere the list can include it. When Compass cannot tell which session is asking and someone is waiting, a line above the list says so. It cannot say so when the shell inherited a Claude Code session id, such as Codex started inside Claude Code: the id then names the outer session, and the session you typed it in is not left out.
