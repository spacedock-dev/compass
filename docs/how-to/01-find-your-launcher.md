# Find the copy your commands will run

Every command below runs `server.py` through the `launch.py` beside it. A checkout and several
cached versions can coexist. Use the installation your harness reports as active, even when a newer
version is cached. A cache search cannot tell you which one the harness loaded.

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.

Run the listing for your harness from the project where you use Compass:

| Harness | Inspect | Which path to use |
|---|---|---|
| Claude Code | `claude plugin list --json` | The enabled Compass entry's `installPath`, then `skills/compass`. Check `scope` and `projectEnabled` for this project. The install records in `~/.claude/plugins/installed_plugins.json` also carry `installPath` and `scope`, but do not alone establish that a plugin is enabled. |
| Antigravity / AGY | `agy plugin list --json` | The enabled Compass entry's `path`, then `skills/compass`. The local listing exposed `name`, `enabled` and `path`; no Compass entry was installed there during verification. |
| Codex | `codex plugin list --json` | Use the loaded Compass skill's directory if the harness exposes it. The local CLI listing failed during verification, so an active-path field could not be verified. If you cannot identify it, choose explicitly from the candidates below. |

If a listing is unavailable, omits the path, or leaves several applicable entries, stop and choose
the copy you intend to run. Do the same for other harnesses or a checkout. Do not take the first
search result or the highest cached version as the active installation.

This Bash snippet lists candidates in the default install locations and waits for your choice. Paste
the absolute skill directory from the harness report, or your explicit choice, without quotes or a
`~` abbreviation. For a relocated installation, paste its absolute directory even if it is not listed.
An empty answer or a directory missing either launcher runs nothing and clears any earlier `SKILL`:

```bash
unset SKILL
find -L "$HOME/.claude/plugins/cache" "$HOME/.codex/plugins/cache" "$HOME/.gemini/config/plugins" \
  -type f -path '*/skills/compass/server.py' -exec dirname {} \; 2>/dev/null || true
printf 'Choose the active Compass skill directory (absolute path): '
if IFS= read -r compass_skill &&
   [ -f "$compass_skill/launch.py" ] &&
   [ -f "$compass_skill/server.py" ]; then
  SKILL="$compass_skill"
  python3 "$SKILL/launch.py" "$SKILL/server.py" --diagnose
else
  printf 'Choose a directory containing both launch.py and server.py; nothing ran.\n' >&2
  false
fi
```

`SKILL` holds what other pages write as `<skill-dir>`. Keep it for every command in this shell, including `--status` and `--stop`. Repeat the
selection after a plugin update or when switching harnesses. The `$SKILL` snippets were checked with
an isolated home and stub launchers, including paths with spaces; they did not contact a real board.

Use the same interpreter every time. The one that started the server is recorded in its state file,
and a second Python on the PATH is the usual reason a hook works from one shell and not another. On
native Windows `python3` is not a reliable spelling; use `python` or `py -3`.
