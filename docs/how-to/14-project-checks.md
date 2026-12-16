# List a project's checks

## Before you start

- Compass is installed. [The install table](../../README.md#install) lists every way.
- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.

Compass counts a command as a check when it is a known test or lint runner, or a test, lint or build script
that a project's own `package.json`, Makefile or justfile declares. A custom script or `bazel test //...` is
neither, so a session that ran it reads as having run an ordinary command. To say it is a check, list it for the
project in `compass-project-checks.json` in the Compass home (`~/.compass`, or `COMPASS_HOME` where you moved
it). You write the file; Compass only reads it.

```json
{
  "projects": {
    "~/code/widgets": ["bazel test //...", "./scripts/verify.sh"]
  }
}
```

A project is the absolute path of its repository (`~/` works, and a linked worktree counts as its repository),
or the project key the board publishes for it. A command counts when a session in that project types exactly
those words. A program found on the PATH (`bazel`) counts from any folder. A script named by a relative path
(`./scripts/verify.sh`) counts only when it runs from the project's root, and not when the session wrote or
edited that file. The page marks such a check "counted because you listed it". A listing applies only while the
session's folder still exists: a deleted folder or worktree matches nothing.

What does not count, however it is listed: a shell builtin, `echo`, `printf`, `true`, `:`, `exit`, a command that
only reads (`ls`, `git status`), a command that writes (`--fix`, `--write`), and a line that is not one plain
command (`&&`, a pipe, a redirect, a substitution), including such a command behind `sudo`, `nice` or `env`.
The file is read up to 64 KiB, 64 projects, 32 commands for each project and 512 characters for each command,
and a file over the size cap is not read at all. An entry past the other limits is ignored, and `--diagnose`
names it, or counts the projects it did not read.
A `.compass` folder inside a repository is never read. A session that writes this file, with a write tool or by
a shell command that names it and does more than read it (`cat` and `grep` only read), has the listing
withdrawn for that session, and the page says so.

## Check it worked

1. Run the diagnostic:

   ```bash
   python3 "$SKILL/launch.py" "$SKILL/server.py" --diagnose
   ```

2. Read `Reader-listed checks`. It names the file and, if it could not read it, says `not read:` and why, such as `not read: could not be parsed`. Otherwise it gives a count such as `1 command(s) for 1 project(s) count as checks`. Each entry
   Compass ignores follows with its reason, for example `echo` with `ignored: cannot fail, so it is never a check`, or `make` with
   `ignored: is not one plain command`.
3. Press Check progress on a session that ran a listed command. Its check is marked "counted because you listed it".

If the section says `none listed`, the file is missing or in the wrong Compass home. If a count is lower than your list, an entry was
ignored or past a limit, and the section says which. Step 3 was not run for this guide: it is a model call.
