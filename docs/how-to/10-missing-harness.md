# See why a harness is missing

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.

A collector skips a store it cannot read rather than taking the dashboard down, so a wrong path and an
idle machine look identical on the board. `--diagnose` checks local paths and reports what it
finds. It can run read-only Git commands for project check scripts and configured plan files.
`--no-git` stops those commands. The report stays on the machine. Diagnostics write nothing and
start no server.

```bash
python3 "$SKILL/launch.py" "$SKILL/server.py" --diagnose
```

Two traps in reading its output, both reproduced:

- **Read the store lines, not the harness lines.** `[ok  ]` beside a harness means the collector ran,
  not that it read anything. A directory at mode `000` and a file that is not a SQLite database both
  still printed `[ok  ] <Harness> 0 session(s)`, with the real problem further down under the stores.
- **The `overrides` line is narrower than it reads.** It lists only the per-harness store variables,
  so `COMPASS_HOME` can move everything Compass writes while that line still says `none`.

[A harness is missing](26-troubleshooting.md#a-harness-is-missing) says what each result means and what to do about it.
