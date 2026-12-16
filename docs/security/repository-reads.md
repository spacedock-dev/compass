# Security: repository reads

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on
repository reads: the end-of-session git probe and its residuals, the committed-file read and the
reader's list of check commands. They moved here whole from SECURITY.md, which keeps the invariants,
the accepted exposures, the summary of what launches and what sends, and how to report a
vulnerability.

## Repository git reads (the end-of-session probe)

Compass already records each session's working directory; when a session ends, the server runs one
bounded git command there, so the board can show that a session stopped with work still in the tree.
The check-script and plan readers also run git in their declared repositories. All three use
`git_status.py`.

The end-of-session probe is exactly this command, or there is no probe. The identity read
in [Pull request CI reads](readings.md#pull-request-ci-reads) runs two other fixed commands and never this
probe:

    git -c core.fsmonitor= -c core.hooksPath=/dev/null -c status.showUntrackedFiles=normal --no-optional-locks status --porcelain

`status.showUntrackedFiles=normal` keeps non-ignored untracked entries visible. Measured
2026-09-08: one untracked file was suppressed by `status.showUntrackedFiles=no` through local
config, `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_COUNT`. This key override closes all three routes;
other operator configuration, including ignore and filter rules, remains in effect. Clean means
no porcelain entries under these rules, not discovery of ignored content.

Two things about how it is spawned are part of the boundary rather than details of it.

**The executable is resolved, not looked up by the child.** `git` above is the name the contract
prints; what runs is an absolute path resolved once against a PATH the probe controls. Measured
2026-09-07: with the bare name, any empty or relative element ahead of the first element holding a
real `git` supplied the binary instead, and it resolved from the session's own directory, which is
the one directory whose contents must not be trusted to supply a program. The rule is order rather
than position: a leading `.`, a leading empty element, an interior empty element and an interior `.`
all hijacked, and trailing forms did not.

Every non-absolute PATH element is dropped, and the resolution refuses a relative answer as well.
Both ends, not either: the first version of this dropped a named pair, the empty element and `.`,
which reads like the whole property and was not. Measured 2026-09-07, a bare `relbin` survived that
filter, and then the two directories parted company: the resolver validated a `git` under the
dashboard's own working directory while the child resolved the same relative string against the
directory being probed, which is session-supplied. It published seven changed entries for a
directory that is not a repository at all. So the filter now drops anything a resolver would
resolve against a working directory, and the resolution returns nothing for an answer that is not
absolute even if it is ever handed a PATH from somewhere other than that filter. A PATH left with no
absolute element publishes no reading at all rather than falling back to the ambient one.

**The child's environment is scrubbed of `GIT_DIR` and `GIT_WORK_TREE`.** Either one points git at a
different repository entirely. Measured the same day: a probe of a clean repository published a
dirty reading belonging to another one, and a directory that is not a repository at all published it
too, so the check that the path is a directory does not help.

The mechanism is subprocess execution rather than a file open. That is what separates this feature from
every other read Compass performs, and the three safety flags are load-bearing. The first two were measured
2026-08-28 at git 2.55.0 across four fresh repositories, one probe each, from an identical racy-clean
state; the third was measured 2026-09-07 at git 2.55.0 with git-lfs 3.8.0:

- Without `--no-optional-locks`, the probe writes `.git/index`. The write is git resolving a racy
  stat, not a per-invocation habit, and a repository a live session is editing is the normal case
  for it rather than a corner case.
- Without `-c core.fsmonitor=`, a `core.fsmonitor` script configured in the repository is executed
  under Compass's identity. A repository can carry that setting in from wherever it was cloned.
- Without `-c core.hooksPath=/dev/null`, a filter driver installs its own hooks inside the
  repository. Hashing a tracked path whose committed attributes name a driver invokes it, and
  git-lfs then asks git where hooks belong and writes there: four files at mode 0755, named
  `post-checkout`, `post-commit`, `post-merge` and `pre-push`. `.git/index` was untouched in that arm,
  so neither other flag sees it, and this one closes it by answering with a path git cannot write.

Each flag disarms a hazard the others do not, so none may be dropped. There is no fallback to a
plain `git status`.

### The residual: a filter driver can still run, and can still write

The third flag suppresses the hook installation and neither the invocation nor what the driver does
once running. Two separate residuals, and the first is reachable by a clone.

**A committed attribute alone reaches the operator's own driver.** Measured 2026-09-07: a fresh
`git clone` of a repository whose only unusual artifact is a committed `.gitattributes` saying
`*.bin filter=lfs`, with `git config --local --get-regexp '^filter\.'` returning nothing at all,
ran `git-lfs filter-process` on one probe and gained
`.git/lfs/objects/d5/3e/d53eda7a…` inside the repository. The flag was present. The driver was
never carried by the clone: it comes from the global config that `git lfs install` writes, which
most machines with git-lfs already have. So this is clone-portable, and the write is driver-caused
rather than git writing on the probe's behalf.

**An arbitrary, attacker-chosen driver command needs `.git/config`.** A repository with
`*.x filter=pwn` committed and `filter.pwn.clean` set in its own `.git/config` had that command
executed by one probe, with the flag present. That half is not clone-portable, and there the
comparison with `core.fsmonitor` holds: both need the inspected repository's own config to name a
program. The comparison does **not** extend to the git-lfs case above, where committed content plus
a ubiquitous global install is the whole precondition. The two are kept apart here because blurring
them is what made the first version of this section wrong.

The trigger is a tracked path matching a filter attribute whose content git must hash, and **it does
not require a modified file.** A tree git itself reports clean invoked the driver on each of three
consecutive probes, because the racy-clean state that makes git hash the path is exactly what
`--no-optional-locks` declines to clear. So this recurs rather than happening once. What genuinely
reaches nothing is a repository with no matching tracked path: the attribute on its own, with
nothing it applies to, installed and ran nothing, measured.

No flag closes it, and this was looked for rather than assumed. `--attr-source` and
`GIT_ATTR_SOURCE` pointed at the empty tree do suppress the driver, and on a real git-lfs
repository they then report a merely-touched pointer file as modified, so the answer stops being
true. Clearing the driver with `-c filter.lfs.clean= -c filter.lfs.process=` makes git fail the
command outright, which publishes nothing. `diff-files`, `diff-index` and `ls-files -m` each invoke
the driver anyway, and the first two also call a touched LFS file modified. `status --porcelain`
has to hash the path to answer at all, and hashing is what runs the driver, so this is stated
rather than fixed.

`/dev/null` as a hooks path is measured on darwin. It names a location git can find no hook under on
any supported platform, and `tests/test_git_status.py` skips rather than passes where the mechanism
cannot be armed, so the Linux and Windows arms are unmeasured rather than verified.

### The residual: the reading is about the repository, not about the directory

`git status` discovers repository metadata by walking upward from the directory it runs in. The
probe passes the session's own working directory as cwd and passes nothing that bounds the walk.
With an ordinary `.git` directory and no working-tree redirection, it answers about the containing
repository. That walk has two outcomes, and only one of them is what a reader wants.

The common outcome is the right one, and it is why the feature is useful at all. A session working
in `repo/src/components` gets `repo`'s reading, which is the answer to whether that session left
work behind. Measured 2026-09-07 against this tree: a probe at a dirty repository's root and a probe
three levels inside it published an identical `dirty=True, changed=3`, while a directory with no
repository above it published `null`.

The wrong outcome is a `$HOME` that is itself a repository. A session working somewhere under such a
`$HOME`, in no project repository of its own, gets `$HOME`'s reading, and its row then reports a
dirty tree that has nothing to do with that session. Anyone who keeps dotfiles as a repository
checked out at `$HOME` can reach this. It is not reachable on the machine these measurements were
taken on, where `git -C "$HOME" rev-parse --show-toplevel` finds no repository at all, and that is a
fact about one machine rather than a property of the design.

Decided 2026-09-07, and recorded rather than fixed. Three measurements settled it, and
the first is the one to read before proposing anything here:

- The confinement this was originally filed with does not work. `GIT_CEILING_DIRECTORIES` set to the
  probed directory changed nothing in either arm: the probe three levels inside the repository still
  published the parent's `dirty=True, changed=3`, identical to the same probe with no ceiling set.
  Only a ceiling at the probed directory's parent changes the outcome, and that publishes `null` for
  any session not sitting exactly at a repository root. So this is not a fix that was weighed and
  declined on cost. It was measured not to do the thing it was proposed to do.
- Confining the walk costs a reading people rely on. Of 48 recorded session directories still
  present on the machine measured, 30 sat at a repository root, 10 inside a repository below its
  root, and 8 in no repository at all. A parent ceiling would blank one in four of the
  repository-backed ones, and `null` means no reading available, so such a row could not even say why.
- The targeted alternative reopens DEC-3. Refusing only when the resolved repository root is `$HOME`
  keeps the subdirectory case and closes the dotfiles case, but learning that root needs a second git
  command, and this section's first bound is that the end-of-session probe is exactly the one command above or
  there is no probe.

So the trade was a common correct reading against a hazard nobody here can currently reach, and the
ruling keeps the reading. What it costs a reader is written down rather than left to be discovered: a
git reading names a session's directory, but the repository git discovers may be an unrelated
ancestor such as `$HOME`.

**Local metadata can also select a different working tree.** Git can read
`core.worktree` from the discovered `.git/config` and compare another directory's contents against
that repository's index. Measured 2026-09-08: a clean source pointing at a directory with nine
untracked entries returned `dirty=True, changed=9`; removing the setting restored clean/zero.
This is accepted local-config trust, distinct from inherited `GIT_WORK_TREE`, which the probe
scrubs. A `.git` file selects metadata elsewhere; it does not by itself establish that the remote
directory's contents were measured. In the gitfile control, changing files beside the target
metadata left the reading clean, while an untracked file beside the gitfile made it dirty. Metadata
selection and working-tree redirection are separate mechanisms. The probe retains its one-command
design and does not confine either one.

What the probe publishes, per session, is two fields and nothing else:

    {dirty: bool | None, changed: int | None}

Both fields are nullable, and `null` means no reading available: never attempted (including refused),
attempted without a usable result, or retired after resumed work. It makes no clean-tree inference.
The probe fires on `session_ended`, and most harnesses do not emit that event today, so most rows
carry `null`. `changed` counts porcelain entries rather than files: git collapses an untracked
directory into a single entry, so a new directory holding three files is one entry, not three.

What is never read:

- File contents, of any file, at any point.
- Diffs and blobs. Nothing asks what changed inside a file, only that something did.
- Branch and upstream state of any kind. The branch name, its tracking branch, and how far ahead or
  behind it sits are all outside this feature.

Porcelain output names paths. Those pathnames are matching hints and are never echoed to
`/api/data`, the same rule and the same wording this document applies to `cwd`.

The cadence is one-shot, on the `session_ended` edge. Never a poll, never on demand, and never on a
turn stop: the completion stamp written when a turn stops is a different edge, and probing there
would put one subprocess in the user's repository per turn for the life of the session.

The cadence is not a bound on how many probes run at once, and that took a second gate. One edge per
session at most once each still allowed 240 live probes per harness and 960 across the four event
sources, because the event budget refills for the whole of a probe's ten seconds, and each one is a
real `git status` in a real repository. So a session already being probed is refused a second probe,
and the process holds at most 32 in flight across every harness.

The two gates cost different things, and only one of them costs a stale reading. A session refused
because its own probe is already running keeps the reading that probe produces, which can be up to
ten seconds old and stays until another session end arrives. A session refused by the ceiling
publishes no reading at all: no first probe ran for it, and releasing a slot re-dispatches nothing.
There is no automatic recovery without another eligible end event. Measured with the ceiling set
to 2 and four distinct ends: after every in-flight probe drained and collection ran, the two probed
sessions read `dirty=True, changed=5`, both refused ones read null, and the dispatch count stayed
at 2. Redelivering `session_ended` for a refused key in the same process dispatched a third probe
and supplied its reading. The decision to retain refusal is recorded in
[N-9's rejected list](../design-needs-input.md#n-9-idle-was-two-situations-and-only-an-event-can-separate-them).

The off switch is `--no-git`. The probe is on by default and that flag turns it off. It mirrors
`--no-spacedock` at every one of that flag's sites, including the branch that forwards flags to a
respawned daemon, so a restart cannot re-enable a probe the user disabled. With the probe off no
git command runs at all, and both fields stay `null`.

A violation of any boundary in this section is a security bug: a git command other than the one
above, any of its fixed options dropped, a read of file contents or diffs or branch state, a pathname
reaching a response, a probe on any edge but session end, a probe while the feature is off, an
executable taken from anywhere but the resolved absolute path, a reading published about any
repository but the one git discovers from the directory it names, subject to the metadata and
working-tree selection described above, or any write inside the user's repository
that Compass's own argv could have prevented.

Two of those clauses are narrower than they read, and both narrowings are the residuals above rather
than relaxations. A filter driver the inspected repository configured for itself may write where it
likes, and no argv Compass can pass stops it; what the argv must prevent, and now does, is git
writing on the probe's behalf. And the reading clause says repository rather than directory on
purpose: git's discovery normally selects the containing repository, which is the correct answer
for a session in a subdirectory and the wrong one for a session under a `$HOME` that is a repository.
That selection also trusts local metadata: a gitfile can select external metadata, and
`core.worktree` can redirect the contents compared against the discovered index. The boundary does
not promise that those contents lie beneath the session directory or the discovered metadata.

### The committed-file read (project check scripts)

A Claude Code session that ran `pnpm typecheck` or `make lint` is read as having run a check when the
project's own `package.json`, Makefile or justfile says that script is a known test or lint runner.
The agent can write those files, so Compass reads them from git as a commit held them, not from the
work tree alone. This is a second command family in `git_status.py`, not the probe, and the probe's
own contract above is unchanged.

Four read-only subcommands, each behind `-c core.fsmonitor= -c core.hooksPath=/dev/null
--no-optional-locks`, through the same resolved executable and scrubbed environment as the probe:

- `rev-parse --show-toplevel`, in the session's directory;
- `rev-list -1 --first-parent --before=<ISO date in UTC> HEAD`, in the toplevel;
- `ls-tree -l -z <commit> -- <names>`, naming at most the seven declaring files;
- `cat-file blob <id>`, for each regular file of at most 256 KiB that the listing returned.

Every argument is a constant, an object id the module checked as hex, or a name that matched a closed
pattern, and the environment sets `GIT_NO_REPLACE_OBJECTS=1`, so a replace ref cannot swap a blob
for the bytes the work tree now holds. None reads the index, runs a filter or an fsmonitor, or writes. Measured 2026-10-27:
`--before=<digits>` is not a timestamp (git matched a commit newer than the bound), which is why the
date is written out. One five second deadline covers the entire read. Each command has a 64 KiB
stderr allowance. The stdout allowances are 32 KiB for the checkout path, 65 bytes for a full
object ID and newline, 2 KiB for the named tree entries, and 256 KiB for each blob. Compass drains
both streams through pipes and supervises the process group. Oversized or incomplete output makes
the command unreadable. A failed metadata read yields no declarations, and a failed blob read
skips that file.

What bounds the content: only the toplevel of the work tree the session began in; a link or special
file in the commit's tree is refused by its mode, and one in the work tree by `lstat` before any open,
which is non-blocking and refuses a link, so a FIFO cannot block the read; the work-tree file must
equal the commit's blob for the declaration in question, one script, target or recipe at a time, so
a session that rewrote a script's body leaves that script a command while an unrelated later edit, a
dependency bump, leaves the others alone (a package.json keeps its scripts through a change to its dependencies, version or other
publishing fields, and loses them all through a change to tool configuration such as `jest` or `eslintConfig`; a Makefile or justfile loses
every declaration through any change outside its recipes, such as an assignment, `export` or `.IGNORE`), and a cached read is checked against the work tree again before it is used; a recorded
write by a write tool withdraws that kind of file even if the session restored it. `make` reads the first of
`GNUmakefile`, `makefile` and `Makefile`, and so does this read. A file over the
cap, with more than 5,000 lines, with a line over 4,096 characters, with more than 500 scripts, that does not parse, or that is a Makefile using `include`,
conditionals, `define`, `.ONESHELL` or a custom `SHELL` adds nothing, and `--diagnose` lists it by
path and a closed reason. The commit is the newest first-parent commit of HEAD no newer than the
transcript's first record, since Compass does not record the commit a session began on. Workflow `run:`
steps are not read.

Nothing read from these files leaves the machine. The script bodies are never published, shown or
sent; what is published is the session's own command line, masked and clipped as any check's is, which
the vendor rule of [the command ruling](../design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor)
already covers. `--no-git` stops the read, and the scripts read as commands again. The residuals are
the probe's: a repository can carry configuration of its own, and an edit made by a shell command and
put back before the session ended is the one change neither the recorded write nor the comparison sees.
One more is accepted. The base commit is the newest one whose commit date is no later than the
session's first record, so a backdated `GIT_COMMITTER_DATE` can make a script the session wrote look
committed. That needs a deliberate act on the reader's machine, and a session that wants a false pass
can already type a runner from the closed list, so no skew check between author and committer dates is
made: a rebase makes the same skew honestly. [The ruling](../design-reading-a-session.md#amended-2026-10-28-owner-a-declaration-is-compared-one-script-at-a-time)
and [the one before it](../design-reading-a-session.md#amended-2026-10-27-owner-a-projects-own-scripts-are-tier-2-checks)
hold the rest.

### The reader's list of check commands

A reader can list commands that are checks for a project, in one file in the Compass home,
`compass-project-checks.json`. It is a plain file read to a 64 KiB cap, the way the other stores are, and
nothing is run to read it. The agent can write files in a repository, and a listing makes a command count as
evidence, so a `.compass` folder inside a repository is never read. A recorded write by the session to a file of
that name withdraws the listing for that session, and the page says so. So does a shell command that names the
file and is not only a read of it: a redirect, a `cp`, a `tee`, or an interpreter's code, including code sent
to it through a heredoc, a here-string or a pipe. A `cat`, `grep`, `head` or `wc` of it does not, nor does a
pure viewer such as `jq`, and neither does running a listed script. A listed script follows the same rule.
What this does not see is a write that builds the path indirectly, through a script or a variable. A listed
script named by a relative path counts only from the project's root and only when the session did not write
it. An entry that is a shell builtin, cannot fail, only reads, writes files or is not one plain command never
counts, so a listing cannot turn `echo ok` into a pass. A listed command that runs nothing (`pytest --collect-only`) is refused the same way. Nothing read from the file leaves the machine; the
session's own command line is published as any check's is.
The rulings, [the listing](../design-reading-a-session.md#amended-2026-10-27-owner-a-reader-may-list-a-projects-checks)
and [what counts as a write](../design-reading-a-session.md#amended-2026-10-28-owner-a-read-of-a-listed-file-is-not-a-write),
hold the rest.
