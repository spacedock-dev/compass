# Report Qwen Code questions

Compass lists Qwen Code sessions with nothing added. With six hooks, a row also turns `Waiting on you`
while Qwen Code asks you a question, and says when a turn finished.

A permission prompt is never reported. Qwen Code says when one opens but not when you approve it, so
an approved command that runs for a minute would look like an open prompt.

This guide covers macOS and Linux only. It was written against Qwen Code 0.35.1 on macOS.

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- Find the full path of a Python 3.12 or newer, and set the port your dashboard uses:

  ```bash
  PORT=4553
  PY="$(python3 -c 'import sys; print(sys.executable)')"
  "$PY" -c 'import sys; print(sys.executable, "is new enough" if sys.version_info >= (3, 12) else "is too old")'
  ```

  If it is too old, set `PY` to the full path of a newer one, such as `PY=/opt/homebrew/bin/python3.12`,
  and run the last line again. An older Python makes every hook slower, and the hooks may do nothing
  without telling you.
- **Security.** Each hook sends the event's name and time, the session id and the folder to the dashboard on this
  computer. A session's start also sends the ids of the terminal it runs in. The question, your answer and the notification's
  message are never sent. No remote address can be configured.

## Add the hooks

1. Print the block, with your paths filled in:

   ```bash
   "$PY" - "$PY" "$SKILL" "$PORT" <<'EOF'
   import json, shlex, sys
   python, skill, port = sys.argv[1:]
   words = [python, f"{skill}/launch.py", f"{skill}/event_hook.py", "qwen", port]
   command = shlex.join(words) + " >/dev/null 2>&1 || true"
   hook = {"type": "command", "command": command, "timeout": 2}
   matchers = {
       "SessionStart": None,
       "UserPromptSubmit": None,
       "Notification": "permission_prompt|idle_prompt",
       "PostToolUse": "^ask_user_question$",
       "Stop": None,
       "SessionEnd": None,
   }
   print(json.dumps({"hooks": {
       event: [{**({"matcher": matcher} if matcher else {}), "hooks": [hook]}]
       for event, matcher in matchers.items()
   }}, indent=2))
   EOF
   ```

2. Copy the `hooks` part into your own `~/.qwen/settings.json`. If the file already has `hooks`, keep
   what is there and add each entry to the list for its event.
3. Start a new Qwen Code session.

Keep the end of each command, `>/dev/null 2>&1 || true`. Qwen Code can pass what a hook prints to the
model, and a hook that fails can stop your prompt. Leave `onFailure` out: set to `block`, it can turn
a failed hook into a refusal.

Use your own settings file rather than a project's. Qwen Code ignores hooks in a project's
`.qwen/settings.json` until you approve them in its dialog.

Qwen Code waits for most of these hooks. Each gives the dashboard a quarter of a second to answer. With
the dashboard stopped, a hook took about 60 ms on a Mac, and about 370 ms with it frozen.

Repeat step 1 after a Compass update that moves the skill directory. To uninstall, remove the six entries.

## Check it worked

These steps follow `PORT`: 4553, or the port of another dashboard.

1. Start the dashboard if it is not running, then send your new Qwen Code session a message and let
   it finish. List the sessions:

   ```bash
   "$PY" "$SKILL/launch.py" "$SKILL/server.py" --sessions --port "$PORT"
   ```

   Within half a minute the row named `Qwen Code` reads `Quiet`, with `Stop observed` under it.
2. Ask it: "Ask me which of two colours I prefer, with your question tool." Before you answer, the row
   reads `Waiting on you`. It clears when you answer.

If the row reads `Idle, no finished turn seen`, or never `Waiting on you`, no hook has reached the board. Send
one by hand. This takes the session that wrote last:

```bash
CHATS="${QWEN_RUNTIME_DIR:-${QWEN_HOME:-$HOME/.qwen}}/projects"
ID="$(basename "$(ls -t "$CHATS"/*/chats/*.jsonl | head -n 1)" .jsonl)"
printf '{"hook_event_name":"Notification","notification_type":"permission_prompt","message":"Qwen Code needs your permission to use ask_user_question","session_id":"%s"}' "$ID" \
  | "$PY" "$SKILL/launch.py" "$SKILL/event_hook.py" qwen "$PORT"
```

If the row now reads `Waiting on you`, the board is fine and Qwen Code is not running the hooks: check
the settings file. If it does not, the dashboard is on another port or `COMPASS_HOME`, or was started
with `--no-events` ([ports and state](23-ports-and-state.md#check-it-worked)). Clear it in the same shell:

```bash
printf '{"hook_event_name":"UserPromptSubmit","session_id":"%s"}' "$ID" \
  | "$PY" "$SKILL/launch.py" "$SKILL/event_hook.py" qwen "$PORT"
```

Steps 1 and 2 need a signed-in Qwen Code, so their session was not run for this guide. Every command here,
the six hooks included, was run against a separate home folder and dashboard.

## What it does not report

- Permission prompts, and anything a helper asks.
- A turn that ended in an API error. The row reads idle, with no finished turn.
- A question already open when the dashboard starts or restarts.

A question can stay on the board after you answered it, until a command in the same reply ends, because
Qwen Code reports the answer only then. One you refused can stay until that turn ends, because
Qwen Code reports no refusal while a command runs.

If you resume the same session in a second terminal, Compass can miss a question open in the first
one at that moment, or when you close the second.

[The notification reference](../../compass/skills/compass/reference/notifications.md#qwen-code) has every limit.
