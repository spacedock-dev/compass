# Working on the dashboard server

This guide covers `compass/skills/compass/server.py` and `compass_runtime/`. Read
[CONTRIBUTING.md](../../CONTRIBUTING.md) first for setup and pull request rules, and the
[module map](../design-runtime-architecture.md) before you add a file or an import. A test holds the
import graph, and its allowlist changes only with a reviewed decision about ownership.

## Write the tests

Every behavior change needs a regression test in `compass/skills/compass/tests/`. Use only the
standard library, with temporary directories and in-memory SQLite databases. There are three kinds,
and a change often needs more than one:

- Pure functions. Pass the platform and the clock as arguments, so one machine can test the Linux,
  macOS and Windows branches.
- Harness behavior. Use a realistic store. Check that it is found when present, quiet when absent,
  survives corruption without affecting other harnesses, and shows one row when two roots hold the
  same session.
- Docs that match the code. Tests compare the store paths and environment variables in the shipped
  skill with the ones Compass uses, and check its Python version and dashboard address.

Derive test classes from `support.RuntimeTestCase`, which blocks real desktop notifications. The few
tests that must run the notification code derive from `unittest.TestCase` and call
`support.short_circuit_native_notifications`, which stops only the final process.

Then break the behavior on purpose and confirm the test fails. Changing one `<` to `<=`, or one
`and` to `or`, is a quick way. Watch for two kinds of test that can't fail:

- `assertIn(word, text)` also matches part of a longer word.
- Comparing a function's output with the table it reads moves both sides together. Assert literal
  values instead.

## Rules for reading files

- Only read session stores. Never write to one or block a live agent. Open SQLite with `mode=ro` and
  a short timeout.
- Build SQLite URIs with `sqlite_ro_uri()`, never an f-string. Don't add a new use of
  `immutable=1`; on a live database it can return wrong results or `SQLITE_CORRUPT`.
- Skip a broken store or record. Never let it stop the server or a whole collector.
- Use `glob_under()` for globs. It escapes special characters in the path and sorts the results.
- Never `mmap` a file a live harness is writing, because a truncation kills the process. Read the end
  of a transcript with `reverse_lines()`.
- Compare times with `age()`, `is_fresh()` and `newest_plausible()`. They reject a time well
  in the future, which would otherwise read as "just now".
- Read nothing inside a user's project except what [SECURITY.md](../../SECURITY.md) permits. Never
  guess, scan or walk to find a project path.
- Keep tracker queries in their provider adapter, and the selector checks, executable lookup,
  deadline and result caps in the Plan runtime. Test with the recorded responses in
  `compass/skills/compass/tests/fixtures/plan/`.

## Rules for security

- Keep `127.0.0.1` as the default address. Never accept a Host the bind did not ask for.
- Use the existing helpers for network calls, executable lookup (`rooted_path`), files (`io`) and a
  plan's own files (`plan_files`).
- A new network opener, process launch or raw file operation fails `test_security_primitives.py`
  until it has a reviewed entry with a one-line reason. Check the real executable or path before
  adding one. Entries marked `KNOWN GAP` are debt, not examples to copy.
- A new HTTP route or method needs a row in `test_http_admission_matrix.py`. Keep its board-read
  allowlist in step with [SECURITY.md](../../SECURITY.md#known-and-accepted).

[The quality gate](../../AGENTS.md#quality-gate) describes what these tests check and what they
can't see.

## Rules for starting and stopping

- Load and verify the page before creating the log, binding the port or starting a child process.
- With `--daemon`, the child records its state, then binds the port, then says it is ready. The parent
  waits for that and reports any failure, so an error still reaches the person's terminal.
- `os.makedirs(exist_ok=True)` does not prove a folder is writable.
- If the React page is broken, refuse to start and say to reinstall. Never serve a stand-in page.
- Never use `os.kill`, even `os.kill(pid, 0)`. On Windows it ends the process. Ask `/api/health` instead.
- Stop the server over HTTP, on a separate thread, so the client isn't held open while it shuts down.
- Report a stop as finished only once the port is free. Test by binding the port; connecting to it
  can succeed after the server has stopped accepting.
- Put a guard in the function that does the write, not in its callers. Guarding callers has missed
  some of them twice.

## Changing dependencies or shipped files

The runtime has no dependencies. To change a development pin, edit its source file, then run the
command in the generated file's header. It needs [uv](https://docs.astral.sh/uv/). Pass
`--exclude-newer` with the date two weeks ago, even where the header leaves it out and even for a
bot's proposal.

| Edit | Regenerates |
|---|---|
| `requirements-dev.in` | `requirements-dev.txt` |
| `requirements-build.in` | `requirements-build.txt` |
| `requirements-cli.in` | `requirements-cli.txt` |
| `requirements-validation.txt` | `requirements-release.txt` |

When you add or change a shipped file:

- Add each new runtime file to `COMPASS_RUNTIME_FILES` in `scripts/validate_plugins.py`.
- Keep the plugin description identical in all five manifests, and leave the version fields alone.
- Write shared skills for every harness: no tool API names that only one has, and no
  `${CLAUDE_PLUGIN_ROOT}`. Keep the description within 300 characters, and the short description in
  `agents/openai.yaml` between 25 and 64.
- A bundled hook command must name files that ship inside the plugin.
- A skill under `.claude/skills/` needs an `agents/openai.yaml` and a matching symlink in
  `.agents/skills/`.
- Links and heading anchors in docs must resolve. Wrap a link target that has unbalanced parentheses
  in `<>`, and use fenced code blocks, not indented ones. Write the dashboard address as `127.0.0.1`.

## Why it works this way

These records hold the reasons and the rejected alternatives:
[platforms](../design-cross-platform.md), [starting and stopping](../design-daemon.md), [session
identity](../design-session-identity.md) and [Spacedock workflows](../design-spacedock.md).
