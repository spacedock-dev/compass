# Quiet hours

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.

When configured, Compass suppresses non-urgent notifications (native popups, unasked checks,
tripwire alerts, and reach nudges) during a specified local time window. Set it:

```bash
python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --quiet-hours "22:00-08:00"
```

The window can also be set via the `COMPASS_QUIET_HOURS` environment variable or saved in
`~/.compass/quiet_hours`. The window format is `HH:MM-HH:MM` in 24-hour local time and can cross
midnight (e.g. `22:00-08:00`). Direct operator questions asking for input are not suppressed.
Quiet hours can be disabled for any run with `--no-quiet-hours`.

## Check it worked

These commands reach the dashboard on port 4553. For another dashboard, use its port in both.

1. Ask the dashboard whether it is inside the window now:

   ```bash
   curl -s http://127.0.0.1:4553/api/data | python3 -c 'import json,sys; print(json.load(sys.stdin)["in_quiet_hours"])'
   ```

   It prints `True` inside the window and `False` outside it. A saved `quiet_hours` file takes a few seconds to show.
2. Post a notification to the dashboard: `curl -s -X POST http://127.0.0.1:4553/api/notify -H 'Content-Type: application/json' -d
   '{"session_id":"x","message":"test","notification_type":"permission_prompt"}'`. Inside the window it answers
   `{"ok":true,"suppressed":"quiet_hours"}`.

If it prints `False` inside the window, the window is malformed (use `HH:MM-HH:MM`, with different start and end), `--no-quiet-hours` is set,
or the dashboard predates your flag or variable: restart it after changing either.
