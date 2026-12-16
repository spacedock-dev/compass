# Report OpenCode permission waits

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- OpenCode, in each project you want reported.
- **Security.** No URL or remote destination can be configured.

OpenCode needs a copy in each project. From that project, with `SKILL` set to the
installed skill directory [chosen under Several installed copies](26-troubleshooting.md#several-installed-copies):

1. Copy the plugin in:

   ```bash
   mkdir -p .opencode/plugin
   cp "$SKILL/opencode_plugin.js" .opencode/plugin/compass.js
   ```

2. Start Compass, then start a fresh OpenCode session. The adapter observes the passive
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

## Check it worked

1. In the project, `ls .opencode/plugin/compass.js` lists the file. It is the only thing this guide changed.
2. In a fresh OpenCode session there, ask for something that needs a permission, and leave it unanswered.
3. The board lists the session as `Waiting on you`, with `Waiting for input` and the time. Answer in OpenCode and the row clears.

If the row never appears, the session is not a parent session, or it began before you copied the file, or the dashboard was started with
`--no-events` or a different `COMPASS_PORT` or `COMPASS_HOME`. A row with no current observation says block state is unknown, which is not
the same as nothing waiting. The plugin was driven with the two events OpenCode sends, against a dashboard on a spare port. A real
permission was not run for this guide: OpenCode v2.5.1 was installed but not signed in, and the measured version is 1.18.30.
