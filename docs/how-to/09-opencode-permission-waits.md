# Report OpenCode permission waits

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-your-launcher.md) shows.
- OpenCode, in each project you want reported.
- **Security.** No URL or remote destination can be configured.

OpenCode needs a copy in each project. From that project, with `SKILL` set to the
installed skill directory [chosen in the first guide](01-find-your-launcher.md):

```bash
mkdir -p .opencode/plugin
cp "$SKILL/opencode_plugin.js" .opencode/plugin/compass.js
```

Start Compass, then start a fresh OpenCode session. The adapter observes the passive
`permission.asked` / `permission.replied` pair; answer in OpenCode. A standing parent-session
permission appears in Needs you and clears after its last outstanding request is answered.
The default dashboard port is 4553. For a different local port, start OpenCode with
`COMPASS_PORT=48679 opencode`; set `COMPASS_HOME` in both processes if using a different state
home. No URL or remote destination can be configured.

To uninstall, remove `.opencode/plugin/compass.js` and start a fresh OpenCode session.
An already running session keeps its loaded plugin. Repeat the copy after a Compass update.
No global configuration is changed by this procedure.

Measured on the official OpenCode 1.18.30 macOS binary. Parent permissions only: child routing,
question events and terminal control are not covered. Missing state, disabled events, delivery
failure or a dashboard restart can lose an observation; a standing wait is not reconstructed.
Without a current event observation, the row says block state is unknown. The capability condition
names the installation requirement; it does not verify that a project has installed the file.
The adapter keeps at most 128 active/queued sessions and 64 outstanding requests per session;
request overflow retains that session's wait until the plugin restarts. It remembers the most recent
8,192 answered request identities to suppress duplicate delivery.
