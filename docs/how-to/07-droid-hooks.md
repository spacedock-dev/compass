# Install or migrate Droid hooks

Droid loads plugin hooks from `<root>/hooks/hooks.json` and supports Factory plugins via `.factory-plugin/plugin.json`.
The Droid hooks live in `compass-droid/`, but Droid 1.33.0 cannot install them from this repository.
It refused a folder path (`Invalid plugin format`) and accepts only `plugin@marketplace`, and no
marketplace offers `compass-droid/`. The shared marketplace lists only the Claude Code plugin, which
must not be installed into Droid: its hooks would send Droid's events to `/api/events/claude`.

## Before you start

- Droid. The dashboard needs none of these hooks, so this guide matters only for the Claude root copy or for hooks you intend to install later.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.

The dashboard needs none of these hooks and still maps Droid's sessions. Start it from a clone with
the launch step in the [install table](../../README.md#install).

If you previously installed the Claude root (`compass/`) into Droid, remove that copy:

```bash
droid plugin uninstall compass
```

Droid Notification and permission events are not mapped.

## Check it worked

1. Run `droid plugin list`. It prints `No plugins installed.`, or a list with no `compass` entry.
2. Run the launcher with `--sessions` (for a dashboard not on port 4553, add `--port PORT`). Your Droid sessions are rows named `Droid`. Without hooks an idle one
   reads `State not published`, and one that reported its end reads `Ended`.

If `compass` is listed, it is the Claude root: remove it with the command above, because its hooks send Droid's events to Claude's route.
A Droid session missing from the board is a store problem, not a hook one: see [See why a harness is missing](10-missing-harness.md).
Checked on Droid 1.33.0.
