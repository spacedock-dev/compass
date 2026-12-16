# Report Pi extension prompts

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- Pi installed.
- **Security.** The extension sends only to 127.0.0.1 and never answers a prompt.

This procedure was exercised with `@earendil-works/pi-coding-agent@0.85.1` on macOS.
1. Use the dashboard copy you selected with [Several installed copies](26-troubleshooting.md#several-installed-copies) and start Pi with its bundled extension:

   ```bash
   pi -e "$SKILL/pi_extension.js"
   ```

2. For automatic loading, copy that file to `extensions/compass.js` under the Pi agent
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

## Check it worked

1. Check that Pi accepts the file: `pi -e "$SKILL/pi_extension.js" --list-models`. A bad path prints `Failed to load extension`
   before anything else; a good one prints nothing about the extension.
2. In a Pi session that has had a model turn, open a prompt an extension draws: select, confirm, input, editor or custom.
3. The board lists the session as `Waiting on you`, with `Waiting for input` and how long it has waited. Answer or cancel the prompt,
   and the row clears.

If it never appears, check that Pi and the dashboard share `COMPASS_HOME` and `COMPASS_PORT`, that the dashboard was not started with
`--no-events`, and that the session has had a model turn. Without a reading the row says block state is unavailable. The
extension was driven with the two events Pi sends, and Pi 1.5.0 loaded it, but a real prompt was not run for this guide: that needs a
model. The measured version is 0.85.1.
