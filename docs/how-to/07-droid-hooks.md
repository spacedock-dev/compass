# Install or migrate Droid hooks

Droid loads plugin hooks from `<root>/hooks/hooks.json` and supports Factory plugins via `.factory-plugin/plugin.json`.
The Droid hooks live in `compass-droid/`, but Droid 1.33.0 cannot install them from this repository.
It refused a folder path (`Invalid plugin format`) and accepts only `plugin@marketplace`, and no
marketplace offers `compass-droid/`. The shared marketplace lists only the Claude Code plugin, which
must not be installed into Droid: its hooks would send Droid's events to `/api/events/claude`.

## Before you start

- Droid. The dashboard needs none of these hooks, so this guide matters only for the Claude root copy or for hooks you intend to install later.

The dashboard needs none of these hooks and still maps Droid's sessions. Start it from a clone with
the launch step in the [install table](../../README.md#install).

If you previously installed the Claude root (`compass/`) into Droid, remove that copy:

```bash
droid plugin uninstall compass
```

Droid Notification and permission events are not mapped.
