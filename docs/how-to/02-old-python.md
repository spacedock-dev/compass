# When `python3` is older than 3.12

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.

Every hook, the MCP server and the start command run through `launch.py`, so an older `python3`
gets one sentence instead of a traceback. Claude Code shows it once, when a session starts, as a
hook-error notice. Codex, Gemini CLI and Droid treat the nonzero exit as non-blocking and carry on;
whether each shows the sentence has not been measured. Every later hook stays silent. The MCP server and `server.py` print it and exit
with status 1. Antigravity's hooks have no session-start event, so they print only the `{}` it reads.

```
Compass needs Python 3.12 or newer; python3 here is 3.9.6 (/usr/bin/python3). Install Python 3.12 or newer, or run `uv python install 3.12`.
```

If `uv` is on your PATH and already holds a Python 3.12 or newer, the launcher uses it and you see
nothing. Only PATH entries that are full paths count: a relative entry such as `.` or `bin` is
skipped, because a hook runs inside your project. It never downloads one. The lookup is this command, bounded at two seconds, and it prints
the interpreter it would use:

```bash
uv python find '>=3.12' --no-python-downloads --no-project --no-config --system
```

If it prints nothing useful, `uv python install 3.12` installs one for good. That one is not run
by Compass and was not run for this guide.

## Check it worked

1. Run `python3 --version`. It prints `Python 3.12` or newer.
2. Run the launcher's diagnostic with that interpreter:

   ```bash
   python3 "$SKILL/launch.py" "$SKILL/server.py" --diagnose | head -3
   ```

   Its second line names the version, such as `platform   darwin (python 3.12.13)`, and its third
   the interpreter it ran under.

If it prints the `Compass needs Python 3.12 or newer` sentence instead, that `python3` is still the
old one: put the newer Python first on your PATH, then run both again. A hook runs the `python3`
your harness finds, which can differ from your shell's.
