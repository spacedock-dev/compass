# Install or migrate Droid hooks

The dashboard maps Droid sessions without hooks. The hooks mark only session start and end.
Compass does not map Droid Notification or permission events.

## Before you start

Use Droid 1.33.0 and a [Compass clone](../../README.md#install). Run the commands from its root.

If you already have Compass in Droid, run `droid plugin list` and `droid plugin marketplace list`.
Match the ID after `@` to the marketplace source. Keep the copy from this clone's `compass-droid/`.
The shared marketplace offers the Claude Code plugin (`compass/`), which sends events to
`/api/events/claude`. Remove only a confirmed Claude copy in its original scope.
For example, if its listed ID is `compass@marketplace`, run `droid plugin uninstall compass@marketplace`.

## Install

Droid needs `plugin@marketplace`, not a folder path. For a clone named `compass`, run

```bash
droid plugin marketplace add "$PWD" && droid plugin install compass@compass
```

For another folder name, use the ID from `add` after `@`. If the marketplace already exists,
run `droid plugin marketplace list`. Run the install command alone only if that `MARKETPLACE`
ID's `SOURCE` matches this clone. Otherwise retry from a uniquely named clone.
The `DISPLAY NAME` is `compass-droid`.

## Check it worked

1. In `droid plugin marketplace list`, confirm the ID's `SOURCE` points to this clone.
2. Run `droid plugin list`. Look for `compass@compass` (or your ID) with status `Enabled`.
3. [Start the dashboard](../../README.md#install). Run the launcher with `--sessions` (for a dashboard not on port 4553, add `--port PORT`). Look for rows named `Droid`. Without hooks, look for
   `Idle, no finished turn seen` or `Ended`.

If sessions are missing, [check the session store](10-missing-harness.md).
