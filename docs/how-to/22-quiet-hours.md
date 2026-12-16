# Quiet hours

## Before you start

- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-your-launcher.md) shows.

When configured, Compass suppresses non-urgent notifications (native popups, unasked checks,
tripwire alerts, and reach nudges) during a specified local time window:

```bash
python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --quiet-hours "22:00-08:00"
```

The window can also be set via the `COMPASS_QUIET_HOURS` environment variable or saved in
`~/.compass/quiet_hours`. The window format is `HH:MM-HH:MM` in 24-hour local time and can cross
midnight (e.g. `22:00-08:00`). Direct operator questions asking for input are not suppressed.
Quiet hours can be disabled for any run with `--no-quiet-hours`.
