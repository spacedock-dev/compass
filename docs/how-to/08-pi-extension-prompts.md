# Report Pi extension prompts

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-your-launcher.md) shows.
- Pi installed.
- **Security.** The extension sends only to 127.0.0.1 and never answers a prompt.

This procedure was exercised with `@earendil-works/pi-coding-agent@0.85.1` on macOS.
Use the dashboard copy you selected with [Find the copy your commands will run](01-find-your-launcher.md) and start Pi with its bundled extension:

```bash
pi -e "$SKILL/pi_extension.js"
```

For automatic loading, copy that file to `extensions/compass.js` under the Pi agent
configuration directory, then restart Pi or run `/reload`. Repeat the copy when updating
Compass. The default configuration directory is `~/.pi/agent`; a relocated
`PI_CODING_AGENT_DIR` changes it.

Pi and the dashboard must use the same Compass state directory and port. The extension
reads `COMPASS_HOME` (default `~/.compass`) and `COMPASS_PORT` (default 4553).
It reads the run's capability from the state file and sends only to 127.0.0.1.

After a normal model turn has persisted the session, an extension's select, confirm, input,
editor or custom prompt appears in Needs you. Answering or canceling it clears the wait.
The adapter never answers a prompt. Stock project trust and prompts before persistence are
outside this coverage; other Pi versions need their own evidence. Without an effective event
reading, the session reports block state as unavailable. A dashboard restart loses a standing
wait; it is not restored until another prompt event arrives. `--no-events` disables reporting.

Measured shapes and the contained replay procedure are in
[the Pi capture](../captures/pi/README.md).
