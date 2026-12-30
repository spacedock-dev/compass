"""The end-of-session git probe: one bounded command, two counts and a few shown names.

The committed-file readers return a few named files as a commit held them. The plan reader
also reads first-parent line attribution and committer timestamps from local history.

This is the only place in the runtime that runs a program inside a directory the
user chose, and `SECURITY.md`'s "Repository git reads (the end-of-session probe)"
section is the contract it implements. The bounds are
[DEC-3](docs/security/repository-reads.md#repository-git-reads-the-end-of-session-probe)'s
ruling (Linear DRC-4122) as amended, not this module's preferences.

Why the argv is a constant and not built per call: all three safety flags are
independently load-bearing, and each disarms exactly one hazard that was measured.
The first two were re-measured 2026-08-28 at git 2.55.0 across four fresh
repositories, one probe each, from an identical racy-clean state; the third was
measured 2026-09-07 at git 2.55.0 with git-lfs 3.8.0:

- without `--no-optional-locks`, git rewrites `.git/index` to resolve a racy stat,
  which breaks the read-only posture the product states for everything it touches;
- without `-c core.fsmonitor=`, a `core.fsmonitor` script named by the inspected
  repository's own config executes under Compass's identity;
- without `-c core.hooksPath=/dev/null`, hashing a tracked path whose COMMITTED
  attributes name a filter driver lets that driver install its own hooks: four
  files at mode 0755 — post-checkout, post-commit, post-merge, pre-push — written
  inside a repository the probe was only meant to read. `.git/index` was untouched
  in that arm, so neither of the other two flags sees it.

Neither of the first two disarms the other's hazard, the third disarms one they
both miss, so none may be dropped and there is no fallback to a plain
`git status`. `tests/test_git_status.py` asserts all three against real
repositories, because these are properties of git rather than of this file.

What the third flag does NOT close, measured the same day: the filter driver still
RUNS. A repository whose `.git/config` names a clean filter had that command
executed by one probe. Only the hook installation is suppressed, because git-lfs
asks git where hooks belong and is answered with a path it cannot write. Arbitrary
filter execution needs `.git/config` rather than committed content, which is the
threat model `SECURITY.md` already accepts for `core.fsmonitor`, and that section
states the residual rather than this comment restating it.

`/dev/null` as a hooks path is measured on darwin only. It is a path git cannot
find a hook under on any supported platform, but the suppression itself was
observed here, and `tests/test_git_status.py` skips where the mechanism cannot be
armed rather than passing vacuously.

What the status probe returns is `GitStatus` or `None`, and `None` means not probed
rather than clean. Porcelain names paths. The entries are counted, and the first few names
are kept for the reader, masked and bounded by `_shown_name`; no other pathname leaves here.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import threading
import time
import unicodedata
from array import array
from contextlib import contextmanager
from dataclasses import dataclass, field
from io import BytesIO
from typing import TYPE_CHECKING, Any, BinaryIO, Final

from . import rooted_path, supervise
from .redaction import rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

# Bound 1 of
# [DEC-3](docs/security/repository-reads.md#repository-git-reads-the-end-of-session-probe),
# as amended. A tuple rather than a list so a caller cannot
# append to the argv it was handed.
#
# `GIT_STATUS_ARGV[0]` stays the bare name because it is what the contract prints
# and what the oracles compare. What actually spawns is `_executable()` below,
# resolved once against a PATH the probe controls: measured 2026-09-07, a bare
# name let ANY empty or relative PATH element before the first real `git` supply
# the binary, and it resolved from the session-supplied directory being probed.
GIT_STATUS_ARGV: Final[tuple[str, ...]] = (
    "git",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "status.showUntrackedFiles=normal",
    "--no-optional-locks",
    "status",
    "--porcelain",
)


# Removed from the child's environment, not merely ignored by this module. Either
# one redirects git at a different repository entirely: measured 2026-09-07, a
# probe of a CLEAN repository published a dirty reading belonging to another one,
# and a directory that is not a repository at all published it too, so the
# `isdir` gate below does not help.
DETACHING_ENV: Final = ("GIT_DIR", "GIT_WORK_TREE")


def _rooted(part: str) -> bool:
    """`rooted_path.rooted`, under the name the probe's tests and history use (DRC-4469)."""
    return rooted_path.rooted(part)


def probe_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The child's environment: the caller's, minus what detaches the reading.

    Kept public and separate so a test can assert the scrub without spawning
    anything, and so the two names above have exactly one place that drops them.

    Every non-absolute PATH element goes, not a named list of them. The named
    list is what this was, and it was wrong: `{"", "."}` reads like the whole of
    the property but a bare `relbin`, `./bin`, `..` and `sub/bin` all survived it
    (DRC-4454, measured 2026-09-07). Any element the resolver would resolve
    against a working directory is untrusted, because the working directory
    during a probe is the session's own and the child's is the directory being
    probed — which is how one relative element let the probed directory supply
    the program. `_rooted` rather than `os.path.isabs` is what makes that
    sentence true on Windows as well (DRC-4469).
    """
    return rooted_path.child_environment(
        {key: value for key, value in environ.items() if key not in DETACHING_ENV}
    )


def executable(name: str, environ: Mapping[str, str]) -> str | None:
    """Where the named program is, resolved once against the scrubbed PATH, or None.

    None means the same published thing as every other refusal in this module:
    not probed. `shutil.which` is given the scrubbed PATH explicitly rather than
    reading the ambient one, because the ambient one is what the hijack uses.

    `_rooted` is applied here AS WELL AS in the scrub, and the duplication is the
    point rather than an oversight: the scrub is one filter and that filter has
    already been wrong twice, so a future change to it cannot reopen the hijack
    while this end refuses too. This is also the end that holds if `which` is ever
    handed a PATH from anywhere but `probe_environment` — and on Windows `which`
    answers with a path built from the PATH element it matched, so a driveless
    root reaching it would otherwise be handed straight to the child.
    """
    return rooted_path.executable(name, environ)


def _executable(environ: Mapping[str, str]) -> str | None:
    """Where `git` is; `executable` with the name this module runs."""
    return executable("git", environ)


# How many changed entries are named, and how long a name may be.
SHOWN_NAMES: Final = 3
SHOWN_NAME_CHARS: Final = 80


@dataclass(frozen=True)
class Checkout:
    """The repository a reading was taken in, so a later read can tell it is the same one.

    `identity` is the git directory, the repository's own, and the folder. `device` is not part
    of it, because a disk gets another number when it is attached again.
    """

    root: str
    identity: tuple[str, int, str, int, int]
    device: int = field(compare=False)


@dataclass(frozen=True)
class GitStatus:
    """What one probe observed. Frozen: a reading, not a mutable row field.

    Equality is the two counts alone; the rest says when and where they were read.
    """

    dirty: bool
    # Porcelain ENTRIES, not files. Git collapses an untracked directory into one
    # entry, so a new directory holding three files counts 1. Every rendering of
    # this number has to say entries, or it is a file count under a false name.
    changed: int
    # Kept out of `repr`, which is where a name would reach a log by accident.
    files: tuple[str, ...] = field(default=(), compare=False, repr=False)
    read_at: float = field(default=0.0, compare=False)
    # "read", "unreadable" (the counts are from `read_at`) or "gone" (the checkout that was
    # read is not there any more, which says nothing about what became of its changes).
    state: str = field(default="read", compare=False)
    checkout: Checkout | None = field(default=None, compare=False)
    tried_at: float = field(default=0.0, compare=False)
    # On a clean re-read, the last reading that still saw work: what makes this session one to
    # keep checking, and what the row goes back to when the checkout can no longer be seen.
    last_work: GitStatus | None = field(default=None, compare=False, repr=False)

    def published(self) -> dict[str, Any]:
        return {"read_at": self.read_at, "state": self.state}


def checkout_digest(checkout: Checkout | None) -> str:
    """A one-way name for a checkout, so a stored end can be matched to it and hold no path.

    Of its identity too, because a worktree's path is used again. Cut to 12 digits so that 512
    stored ends with one each fit `end_read_cap_bytes`.
    """
    if checkout is None:
        return ""
    named = "\0".join(str(part) for part in (checkout.root, *checkout.identity))
    return hashlib.sha256(os.fsencode(named)).hexdigest()[:12]


def checkout_of(folder: str) -> Checkout | None:
    """The repository `git` would discover from `folder`, by file stats alone; None where unsure."""
    try:
        # Resolved first, as git does: the parents of a link are not the parents of its folder.
        current = os.path.realpath(folder)
        while not os.path.lexists(os.path.join(current, ".git")):
            parent = os.path.dirname(current)
            if parent == current:
                return None
            current = parent
        found = _gitdir_of(os.path.join(current, ".git"))
        if found is None:
            return None
        gitdir, common = found
        if gitdir == common and _stat_or_absent(os.path.join(gitdir, "commondir")) is not None:
            return None  # A linked worktree whose repository could not be read.
        held = os.stat(current)
        identity = (gitdir, os.stat(gitdir).st_ino, common, os.stat(common).st_ino, held.st_ino)
    except (OSError, ValueError):  # ValueError: a `.git` file naming a path with a NUL in it.
        return None
    return Checkout(current, identity, held.st_dev)


def _stat_or_absent(path: str) -> os.stat_result | None:
    """None only where nothing is there; any other failure is raised, because it is not absence."""
    try:
        return os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def checkout_state(checkout: Checkout) -> str:
    """`"same"`, `"gone"` or `"unreadable"`: what stands where a reading was taken.

    Gone takes a warning down, so it needs the folder that was read to be seen missing from a disk
    that is still there. Anything less certain is unreadable, which keeps the warning.
    """
    if checkout_of(checkout.root) == checkout:
        return "same"
    try:
        return "gone" if _folder_removed(checkout) else "unreadable"
    except (OSError, ValueError):
        return "unreadable"


def _folder_removed(checkout: Checkout) -> bool:
    path = checkout.root
    seen = _stat_or_absent(path)
    if seen is not None and seen.st_ino == checkout.identity[-1]:
        return False  # The folder stands, and its files with it, whatever became of its repository.
    while seen is None:
        path, below = os.path.dirname(path), path
        if path == below:
            return False
        seen = _stat_or_absent(path)
    # Another device where the folder was: its own disk is probably not mounted.
    return seen.st_dev == checkout.device and not _worktree_moved(checkout)


def _worktree_moved(checkout: Checkout) -> bool:
    """Whether the main repository's record of this linked worktree now names another folder."""
    gitdir, inode, common = checkout.identity[:3]
    if gitdir == common:
        return False
    record = _stat_or_absent(gitdir)
    if record is None or record.st_ino != inode:
        return False  # Removed, or a later worktree given the same name.
    named = _read_regular(os.path.join(gitdir, "gitdir"), 8192)
    if named is None or "\ufffd" in named:
        return True  # The record stands and cannot be read, so it does not say "removed".
    folder = os.path.dirname(os.path.join(gitdir, named))
    return os.path.realpath(folder) != checkout.root and _stat_or_absent(folder) is not None


# Git's C-style quoting of a path holding a space, a quote, a control or a non-ASCII byte.
_QUOTED_ESCAPE = re.compile(rb"\\([0-7]{3}|.)", re.DOTALL)
_ESCAPE_BYTES: Final = {
    b"a": b"\a",
    b"b": b"\b",
    b"f": b"\f",
    b"n": b"\n",
    b"r": b"\r",
    b"t": b"\t",
    b"v": b"\v",
}
_QUOTED_PATH = re.compile(rb'"(?:\\.|[^"\\])*"', re.DOTALL)


def _unescape(match: re.Match[bytes]) -> bytes:
    code = match[1]
    if len(code) == 3:
        return bytes((int(code, 8) & 0xFF,))
    return _ESCAPE_BYTES.get(code, code)


def _shown_name(line: bytes) -> str:
    """One porcelain line's path as the reader may see it: masked, printable and bounded."""
    status, path = line[:2], line[3:].rstrip(b"\r")
    if b"R" in status or b"C" in status:
        source = _QUOTED_PATH.match(path)
        skip = source.end() if source else 0
        path = path[skip:].partition(b" -> ")[2] or path
    if len(path) > 1 and path.startswith(b'"') and path.endswith(b'"'):
        path = _QUOTED_ESCAPE.sub(_unescape, path[1:-1])
    # Masked before it is cut, so a cut cannot leave half a credential unrecognised.
    text = rows.redact_secrets(path.decode("utf-8", "replace"))
    text = "".join(
        "\ufffd" if unicodedata.category(char)[0] == "C" or char in "\u2028\u2029" else char
        for char in text
    )
    return text if len(text) <= SHOWN_NAME_CHARS else "\u2026" + text[1 - SHOWN_NAME_CHARS :]


def probe(
    cwd: str,
    *,
    timeout_sec: float,
    runner: Callable[..., Any] = subprocess.run,
) -> GitStatus | None:
    """Run the one bounded command in `cwd`, or return None having run nothing.

    None is the whole of the disclosure for a row that was not probed, and it
    covers every cause: the directory is gone or is not a repository, git is not
    on PATH, the probe timed out, or git refused. `False` is never substituted for
    it — a confident clean over no evidence is the DRC-4101 failure, one field
    over.

    `stdin` is closed rather than inherited so that a repository configured to ask
    for a credential or an askpass answer cannot block the probe until its
    timeout; the timeout would catch it, but a probe that reliably burns its full
    budget is a probe that stalls its own worker.
    """
    if not os.path.isdir(cwd):
        return None
    environ = probe_environment(os.environ)
    resolved = _executable(environ)
    if resolved is None:
        return None
    try:
        result = runner(
            # The fixed argv above, with argv[0] replaced by the resolved absolute
            # path: no shell, no interpolation, nothing from the payload.
            #
            # The child's OUTPUT is not capped, and that is deferred rather than
            # overlooked: `subprocess.run` reads to EOF and takes no size limit, so
            # a cap means `Popen` plus a bounded read loop, and seven tests inject
            # through this `runner=` seam — two of them pinning `env`, `stdin` and
            # `timeout` as keyword arguments, so a rewrite has to preserve the
            # kwarg surface and not only the argv. What bounds the output today is
            # `timeout_sec` on how long git has to produce it, and `_reading`
            # counting one line at a time rather than materialising every line.
            (resolved, *GIT_STATUS_ARGV[1:]),
            cwd=cwd,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout_sec,
            check=False,
            env=environ,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        # OSError covers git absent from PATH and a cwd that vanished between the
        # isdir check and the spawn; SubprocessError covers the timeout. Caught as
        # one because every one of them means the same published thing: not probed.
        return None
    if getattr(result, "returncode", 1) != 0:
        # Not a repository, or a repository this process may not read. stderr is
        # deliberately not read, logged or returned: it quotes pathnames.
        return None
    return _reading(getattr(result, "stdout", b""))


# What the pull request read needs of a session's folder: the commit it is on and where its own
# `origin` points. Read-only plumbing with the same flags as the status probe that matter here,
# because the hazards are the same program run in the same inspected directory. The remote URL can
# carry a credential (`https://user:token@host/...`), so it is parsed here and only host and
# repository leave this module; the raw string is never returned, logged or stored.
HEAD_ARGV: Final[tuple[str, ...]] = (
    "git",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "--no-optional-locks",
    "rev-parse",
    "--verify",
    "--quiet",
    "HEAD",
)
REMOTE_ARGV: Final[tuple[str, ...]] = (
    "git",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "--no-optional-locks",
    "config",
    "--get",
    "remote.origin.url",
)
_HEAD_RE = re.compile(r"[0-9a-f]{40}")
_REMOTE_FORMS = (
    re.compile(r"https://(?:[^/@\s]+@)?(?P<host>[A-Za-z0-9.-]+)(?::\d+)?/(?P<repo>[^\s?#]+)"),
    re.compile(r"ssh://(?:[^/@\s]+@)?(?P<host>[A-Za-z0-9.-]+)(?::\d+)?/(?P<repo>[^\s?#]+)"),
    re.compile(r"(?:[^/@\s]+@)?(?P<host>[A-Za-z0-9.-]+):(?P<repo>[^\s?#/][^\s?#]*)"),
)


@dataclass(frozen=True)
class GitIdentity:
    """The commit a folder is on, and the host and repository its `origin` names (maybe empty)."""

    head: str
    host: str
    repository: str


def parse_remote(url: str) -> tuple[str, str]:
    """`(host, "owner/repo")` from an `origin` URL, or two empty strings.

    The user part, any port, a trailing `.git` and everything past the repository are dropped.
    A URL with more or fewer than two path parts names no repository this module will hand on.
    """
    for form in _REMOTE_FORMS:
        matched = form.fullmatch(url.strip())
        if matched is None:
            continue
        parts = matched["repo"].removesuffix("/").removesuffix(".git").split("/")
        if len(parts) == 2 and all(parts):
            return matched["host"].lower(), f"{parts[0]}/{parts[1]}"
    return "", ""


def _read_regular(path: str, limit: int = 1024) -> str | None:
    """The first `limit` bytes of a regular file, or None for anything else or on any error.

    A named pipe, a device or a socket planted where a git file belongs would block a plain
    `open` for ever and the thread collecting a board with it, so the type is checked first and
    the file is opened without waiting, then checked again on the descriptor it gave.
    """
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        return os.read(descriptor, limit).decode("utf-8", "replace").strip()
    except OSError:
        return None
    finally:
        os.close(descriptor)


def _gitdir_of(dot_git: str) -> tuple[str, str] | None:
    """The git directory and the common directory a `.git` entry stands for, or None.

    A linked worktree's `.git` is a one-line file naming its own directory, whose `commondir`
    file names the repository's, where the shared `config` and so the remotes live.
    """
    if os.path.isdir(dot_git):
        return dot_git, dot_git
    line = _read_regular(dot_git)
    if line is None or not line.startswith("gitdir:"):
        return None
    base = os.path.dirname(dot_git)
    gitdir = os.path.normpath(os.path.join(base, line[len("gitdir:") :].strip()))
    common = _read_regular(os.path.join(gitdir, "commondir"))
    if common is None:
        return gitdir, gitdir
    return gitdir, os.path.normpath(os.path.join(gitdir, common))


def remote_stamp(folder: str) -> tuple[Any, ...] | None:
    """What a cached `origin` reading of `folder` is keyed on, or None where it cannot be.

    The stat of the repository's `HEAD` and of the `config` that names its remotes, found by
    walking up to the nearest `.git`, a linked worktree's included. It reads two stats and one
    short file and runs no program. A global or included config can also move a remote, which
    this does not see: a reading is then stale until one of those two files moves, which is the
    price of starting no git for a folder that has not changed.
    """
    current = os.path.abspath(folder)
    while True:
        found = _gitdir_of(os.path.join(current, ".git"))
        if found is not None:
            break
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    stats: list[tuple[int, int, int]] = []
    for path in (os.path.join(found[0], "HEAD"), os.path.join(found[1], "config")):
        try:
            seen = os.stat(path)
        except OSError:
            return None
        # The inode is in the stamp because a same-size rewrite inside one clock tick keeps the
        # other two; an editor or `git config` that replaces the file gets a new one.
        stats.append((seen.st_mtime_ns, seen.st_size, seen.st_ino))
    return (found, *stats)


# Folders with a poll are the session folders plus the few a call `cd`s into, so a few hundred
# only bounds a process that runs for weeks.
STAMP_CACHE_ENTRIES: Final = 256


class StampCache:
    """Readings of a folder's `origin`, each kept while `remote_stamp` of its folder is unchanged.

    Held on `RuntimeState`. It lives here, and not with the reader that fills it, because the
    state module is imported by the one that reads.
    """

    def __init__(self, limit: int = STAMP_CACHE_ENTRIES) -> None:
        self._limit = max(1, limit)
        self._lock = threading.Lock()
        self._held: dict[str, tuple[tuple[Any, ...], tuple[str, str]]] = {}

    def get(self, folder: str, stamp: tuple[Any, ...]) -> tuple[str, str] | None:
        with self._lock:
            held = self._held.get(folder)
        return held[1] if held is not None and held[0] == stamp else None

    def put(self, folder: str, stamp: tuple[Any, ...], remote: tuple[str, str]) -> None:
        with self._lock:
            if folder not in self._held and len(self._held) >= self._limit:
                self._held.pop(next(iter(self._held)))
            self._held[folder] = (stamp, remote)


def identity(
    cwd: str,
    *,
    timeout_sec: float,
    runner: Callable[..., Any] = subprocess.run,
) -> GitIdentity | None:
    """HEAD and the parsed `origin` of the repository at `cwd`, or None having run nothing.

    None covers every cause the status probe's None does. A folder that is a repository with no
    `origin` still answers, with an empty host and repository, so the caller can tell a folder it
    cannot place from one it could not read.
    """
    if not os.path.isdir(cwd):
        return None
    environ = probe_environment(os.environ)
    resolved = _executable(environ)
    if resolved is None:
        return None

    def run(argv: tuple[str, ...]) -> str | None:
        try:
            result = runner(
                (resolved, *argv[1:]),
                cwd=cwd,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=timeout_sec,
                check=False,
                env=environ,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        raw = getattr(result, "stdout", b"")
        if getattr(result, "returncode", 1) != 0 or not isinstance(raw, (bytes, bytearray)):
            return None
        # Capped before decoding: a remote URL is one short line, and anything longer is not one.
        return bytes(raw[:2048]).decode("utf-8", "replace").strip()

    head = run(HEAD_ARGV)
    if head is None or _HEAD_RE.fullmatch(head) is None:
        return None
    # An absent `origin` is exit 1 with no output, which `run` reports as None: the head stands.
    host, repository = parse_remote(run(REMOTE_ARGV) or "")
    return GitIdentity(head, host, repository)


# Whether a commit is in the history of the folder's own commit: how a merged pull request's checks
# reach a session whose folder has moved on past the pull request's head. Plumbing with the same
# flags as the two reads above; both commits are 40-hex ids checked before any process starts, so
# no option or revision expression can be smuggled in.
_ANCESTOR_ARGV: Final[tuple[str, ...]] = (
    "git",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "--no-optional-locks",
    "merge-base",
    "--is-ancestor",
)


def is_ancestor(
    cwd: str,
    commit: str,
    head: str,
    *,
    timeout_sec: float,
    runner: Callable[..., Any] = subprocess.run,
) -> bool:
    """Whether `commit` is `head` or an ancestor of it in the repository at `cwd`.

    False for anything else, including a commit the folder does not have and every failure:
    `merge-base --is-ancestor` exits 0 for yes and 1 for no, and only a 0 is an answer.
    """
    if not (_HEAD_RE.fullmatch(commit) and _HEAD_RE.fullmatch(head)) or not os.path.isdir(cwd):
        return False
    if commit == head:
        return True
    environ = probe_environment(os.environ)
    resolved = _executable(environ)
    if resolved is None:
        return False
    try:
        result = runner(
            (resolved, *_ANCESTOR_ARGV[1:], commit, head),
            cwd=cwd,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout_sec,
            check=False,
            env=environ,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return getattr(result, "returncode", 1) == 0


def _reading(stdout: object) -> GitStatus:
    """Count porcelain entries. The only thing that ever looks at the output."""
    if isinstance(stdout, str):
        raw = stdout.encode("utf-8", "replace")
    elif isinstance(stdout, (bytes, bytearray)):
        raw = bytes(stdout)
    else:
        raw = b""
    # One entry per line. Only the first `SHOWN_NAMES` lines are parsed for a name; the rest
    # are counted.
    #
    # One line at a time rather than `raw.split(b"\n")`: re-measured with
    # tracemalloc at N=20000 on Python 3.12.13, the split allocates a flat ~41 B
    # per entry ON TOP OF each line's own bytes — 1.69 MB beside an 880 KB output
    # at a 43-byte porcelain line, and 1.20x to 5.07x the output as path length
    # falls from 204 characters to 9, so there is no single multiple to quote.
    # This loop's own peak is one line (271 B in that arm).
    names: list[str] = []
    entries = 0
    start = 0
    size = len(raw)
    while start < size:
        stop = raw.find(b"\n", start)
        if stop < 0:
            stop = size
        if raw[start:stop].strip():
            entries += 1
            if len(names) < SHOWN_NAMES:
                names.append(_shown_name(raw[start:stop]))
        start = stop + 1
    return GitStatus(dirty=entries > 0, changed=entries, files=tuple(names))


# The committed-file read: a second command family beside the status probe, for the one reader that
# needs a file as a commit held it, a project's own check scripts. The ruling:
# [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
# Same resolved executable and scrubbed environment as `probe`, with the two of its three flags
# that matter to commands that never touch the work tree or the index. Every argument is a
# constant, an object id this module validated as hex, or a name the caller passed that matched
# a closed pattern: nothing session-supplied is interpolated.
_SAFE_READ: Final[tuple[str, ...]] = (
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "--no-optional-locks",
)
_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_TREE_ENTRY = re.compile(rb"^(\d{6}) (\w+) ([0-9a-f]+) +(\d+|-)\t(.+)$", re.DOTALL)
_PATH_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
# The least a repository can be asked to name: a regular file (100644 or 100755).
_REGULAR_MODES: Final = frozenset({"100644", "100755"})
# Same closed reason as plan_files.PlanRefusal.CHANGED. The Git reader stays independent of it.
_PLAN_CWD_CHANGED: Final = "file changed before it could be read"
# One SHA-256 object ID and its newline. Seven tree records fit in 2 KiB
# even with 64-byte names, SHA-256 IDs and decimal blob sizes.
_COMMITTED_ID_STDOUT_LIMIT: Final = 65
_COMMITTED_TREE_STDOUT_LIMIT: Final = 2 * 1024


@dataclass(frozen=True)
class CommittedEntry:
    """One named file as a commit holds it. `content` is None unless it was read."""

    name: str
    mode: str
    size: int
    content: bytes | None = None
    capture_oversized: bool = False


@dataclass(frozen=True)
class CommittedFiles:
    """The toplevel of a work tree, the commit read, and the named files that commit holds."""

    toplevel: str
    commit: str
    entries: tuple[CommittedEntry, ...]


def _read(
    args: tuple[str, ...],
    cwd: str,
    environ: Mapping[str, str],
    resolved: str,
    *,
    deadline: float,
    stdout_limit: int,
    runner: Callable[..., Any] | None,
) -> tuple[bytes | None, bool]:
    try:
        content = _run_read(
            args,
            cwd,
            environ,
            resolved,
            deadline=deadline,
            stdout_limit=stdout_limit,
            runner=runner,
        )
    except supervise.OversizedError:
        return None, True
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, False
    return content, False


def _require_plan_cwd(cwd: str, directory: int) -> None:
    try:
        held = os.fstat(directory)
        current = os.stat(cwd, follow_symlinks=False)
    except OSError:
        raise PlanGitError(_PLAN_CWD_CHANGED) from None
    if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != (
        held.st_dev,
        held.st_ino,
    ):
        raise PlanGitError(_PLAN_CWD_CHANGED)


def _run_read(
    args: tuple[str, ...],
    cwd: str,
    environ: Mapping[str, str],
    resolved: str,
    *,
    deadline: float,
    stdout_limit: int,
    runner: Callable[..., Any] | None = None,
    verify_cwd: Callable[[tuple[str, ...]], None] | None = None,
) -> bytes | None:
    command = (resolved, *_SAFE_READ, *args)
    env = dict(environ)

    def verify() -> None:
        if verify_cwd is not None:
            verify_cwd(args)

    if runner is None:
        captured = _capture_git_read(
            command, cwd=cwd, env=env, deadline=deadline, stdout_limit=stdout_limit, verify=verify
        )
        verify()
        return captured

    verify()
    # Measured after the check, which walks the folder's ancestry and can take a while.
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(args, 0)
    result = runner(
        command,
        cwd=cwd,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=remaining,
        check=False,
        env=env,
    )
    verify()
    if getattr(result, "returncode", 1) != 0:
        return None
    out = getattr(result, "stdout", b"")
    return bytes(out) if isinstance(out, (bytes, bytearray)) else None


def read_committed(
    cwd: str,
    at: float,
    names: tuple[str, ...],
    *,
    max_bytes: int,
    timeout_sec: float,
    runner: Callable[..., Any] | None = None,
) -> CommittedFiles | None:
    """The named files at the toplevel of `cwd`'s work tree, as the commit HEAD named at time `at`.

    None means nothing was read: not a repository, git absent, a deadline passed, or no commit
    that old. The commit is the newest first-parent commit of HEAD whose commit date is at or
    before `at`, because Compass does not record the commit a session began on (the transcript
    carries a branch name at most). A commit the session made after `at` is therefore never the
    base. A file whose blob is over `max_bytes` is listed with no content; a mode other than a
    regular file (a link, a submodule) is listed with no content either, so the caller can say why
    it read nothing.

    Measured 2026-10-27 at git 2.x: `--before=<digits>` is not a timestamp (it matched a commit
    newer than the bound), so the bound is written as an ISO date in UTC.
    """
    if not os.path.isdir(cwd) or any(_PATH_NAME.fullmatch(name) is None for name in names):
        return None
    # A replace ref can point a blob at another one while `git status` still reads the file as
    # modified, so none of the four reads honours one.
    environ = {**probe_environment(os.environ), "GIT_NO_REPLACE_OBJECTS": "1"}
    resolved = _executable(environ)
    if resolved is None:
        return None
    deadline = time.monotonic() + timeout_sec

    def run(args: tuple[str, ...], where: str, stdout_limit: int) -> tuple[bytes | None, bool]:
        return _read(
            args,
            where,
            environ,
            resolved,
            deadline=deadline,
            stdout_limit=stdout_limit,
            runner=runner,
        )

    top, _ = run(("rev-parse", "--show-toplevel"), cwd, _GIT_METADATA_STDOUT_LIMIT)
    toplevel = top.decode("utf-8", "replace").strip() if top else ""
    if not toplevel or not os.path.isdir(toplevel):
        return None
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(max(at, 0.0)))
    found, _ = run(
        ("rev-list", "-1", "--first-parent", f"--before={stamp}", "HEAD"),
        toplevel,
        _COMMITTED_ID_STDOUT_LIMIT,
    )
    commit = found.decode("ascii", "replace").strip() if found else ""
    if _OBJECT_ID.fullmatch(commit) is None:
        return None
    listing, _ = run(
        ("ls-tree", "-l", "-z", commit, "--", *names), toplevel, _COMMITTED_TREE_STDOUT_LIMIT
    )
    if listing is None:
        return None
    entries: list[CommittedEntry] = []
    for raw in listing.split(b"\0"):
        match = _TREE_ENTRY.match(raw)
        if match is None:
            continue
        mode, kind, oid = match[1].decode(), match[2], match[3].decode()
        size = int(match[4]) if match[4] != b"-" else 0
        name = match[5].decode("utf-8", "replace")
        content = None
        capture_oversized = False
        if (
            kind == b"blob"
            and mode in _REGULAR_MODES
            and size <= max_bytes
            and _OBJECT_ID.fullmatch(oid)
        ):
            content, capture_oversized = run(("cat-file", "blob", oid), toplevel, max_bytes)
        entries.append(CommittedEntry(name, mode, size, content, capture_oversized))
    return CommittedFiles(toplevel, commit, tuple(entries))


class PlanGitError(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


_PLAN_REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,254}")
_PLAN_TREE_PART = re.compile(r"[A-Za-z0-9._ -]{1,128}")
_BLAME_NUMBER = re.compile(rb"(?<!\S)([0-9]{1,9})\) ")
_MAX_UTC_TIMESTAMP = 253402300799
# 64 full SHA-256 IDs fit in Windows' command line even with the fixed flags.
_PLAN_LOG_BATCH = 64
_PLAN_MARKER_ENTRIES = 4096
# A rooted path, a named tree entry or 64 SHA-256 IDs with timestamps fits well below this.
_GIT_METADATA_STDOUT_LIMIT: Final = 32 * 1024
_GIT_STDERR_LIMIT: Final = 64 * 1024
_GIT_DRAIN_CHUNK: Final = 64 * 1024
# Kill/reap can finish after the shared work deadline without authorizing late output.
_GIT_CLEANUP_GRACE: Final = 0.25
# Include the directory prefix, entry name and SHA-256 metadata for all admitted entries.
_PLAN_MARKER_STDOUT_LIMIT: Final = 8 * 1024 * 1024
# Short blame repeats an object ID and line number for each line, plus the old path on renames.
_PLAN_BLAME_STDOUT_LIMIT: Final = 32 * 1024 * 1024
_PLAN_TREE_METADATA = re.compile(rb"\d{6} (?:blob|tree|commit) [0-9a-f]{40}(?:[0-9a-f]{24})?")


@contextmanager
def _git_pipe() -> Iterator[tuple[int, BinaryIO]]:
    read_fd, write_fd = os.pipe()
    try:
        with os.fdopen(write_fd, "wb", buffering=0) as writer:
            os.set_blocking(read_fd, False)
            yield read_fd, writer
    finally:
        os.close(read_fd)


@dataclass
class _GitStream:
    fd: int
    remaining: int
    output: BytesIO | None = None

    def drain(self, deadline: float) -> bool:
        """Read available bytes within the allowance, returning whether the writer closed."""
        while time.monotonic() < deadline:
            try:
                chunk = os.read(self.fd, min(_GIT_DRAIN_CHUNK, self.remaining + 1))
            except BlockingIOError:
                return False
            if not chunk:
                return True
            self.remaining -= len(chunk)
            if self.remaining < 0:
                raise supervise.OversizedError
            if self.output is not None:
                self.output.write(chunk)
        raise subprocess.TimeoutExpired("git", 0)


def _capture_git_read(
    command: tuple[str, ...],
    *,
    cwd: str,
    env: dict[str, str],
    deadline: float,
    stdout_limit: int,
    verify: Callable[[], None],
) -> bytes | None:
    # Pipes apply backpressure even when Compass cannot poll. A temporary file can
    # grow at the writer's full speed until the next poll and while the kill lands.
    with (
        _git_pipe() as (out_fd, out_writer),
        _git_pipe() as (err_fd, err_writer),
        BytesIO() as output,
    ):
        out = _GitStream(out_fd, stdout_limit, output)
        err = _GitStream(err_fd, _GIT_STDERR_LIMIT)

        def drain_output() -> None:
            err.drain(deadline)
            out.drain(deadline)

        result = supervise.run(
            command,
            cwd=cwd,
            input=b"",
            stdout=out_writer,
            stderr=err_writer,
            env=env,
            deadline=deadline,
            # Filesystem checks can block, so they run outside the spawn lock. Waiting for
            # the lock can widen the race. The caller rechecks admission before using the bytes.
            prepare_spawn=verify,
            output_poll=drain_output,
            cleanup_deadline=deadline + _GIT_CLEANUP_GRACE,
        )
        out_writer.close()
        err_writer.close()
        # The leader can exit between polls. Only a complete, bounded capture can be used.
        if not err.drain(deadline) or not out.drain(deadline):
            raise supervise.UnstoppedError
        return output.getvalue() if result.returncode == 0 else None


@dataclass(frozen=True)
class PlanTreeReader:
    """Read admitted tip blobs and their line attribution from a local repository."""

    cwd: str
    timeout_sec: float
    _environ: Mapping[str, str]
    _resolved: str | None
    _runner: Callable[..., Any] | None
    request_deadline: float | None = None
    directory: int | None = None
    # Raises PlanGitError when the working folder no longer passes its admission checks.
    verify_cwd: Callable[[tuple[str, ...]], None] | None = None
    _marker_names: dict[tuple[str, str], frozenset[str] | str] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def _verify_read_cwd(self, args: tuple[str, ...]) -> None:
        # Git takes cwd as a path. An ancestor replaced by a link can lead the read
        # somewhere private, so use the ancestry check when the Plan caller supplies it.
        if self.verify_cwd is not None:
            self.verify_cwd(args)
        elif self.directory is not None:
            _require_plan_cwd(self.cwd, self.directory)

    def _run(
        self,
        args: tuple[str, ...],
        deadline: float,
        *,
        stdout_limit: int = _GIT_METADATA_STDOUT_LIMIT,
    ) -> bytes:
        if self.request_deadline is not None:
            deadline = min(deadline, self.request_deadline)
        if time.monotonic() >= deadline:
            raise PlanGitError("git timed out")
        if self._resolved is None:
            raise PlanGitError("git unavailable")
        try:
            result = _run_read(
                args,
                self.cwd,
                self._environ,
                self._resolved,
                deadline=deadline,
                stdout_limit=stdout_limit,
                runner=self._runner,
                verify_cwd=self._verify_read_cwd,
            )
        except subprocess.TimeoutExpired:
            raise PlanGitError("git timed out") from None
        except (OSError, ValueError, subprocess.SubprocessError):
            raise PlanGitError("unreadable") from None
        if time.monotonic() >= deadline:
            raise PlanGitError("git timed out")
        if result is None or len(result) > stdout_limit:
            raise PlanGitError("unreadable")
        return result

    def tip(self, ref: str) -> str:
        if _PLAN_REF.fullmatch(ref) is None:
            raise PlanGitError("branch missing")
        deadline = time.monotonic() + self.timeout_sec
        if self._run(("rev-parse", "--show-prefix"), deadline) != b"\n":
            raise PlanGitError("outside declared root")
        full = f"refs/heads/{ref}"
        # An exact name comparison avoids revision DWIM and rejects symbolic aliases.
        found = self._run(
            (
                "for-each-ref",
                "--count=1",
                "--format=%(refname)%00%(objectname)%00%(objecttype)%00%(symref)",
                "--",
                full,
            ),
            deadline,
        )
        fields = found.removesuffix(b"\n").split(b"\0")
        if len(fields) != 4 or fields[0] != full.encode("ascii") or fields[2:] != [b"commit", b""]:
            raise PlanGitError("branch missing")
        oid = fields[1].decode("ascii", "replace")
        if _OBJECT_ID.fullmatch(oid) is None:
            raise PlanGitError("branch missing")
        return oid

    @staticmethod
    def _check_path(tip: str, path: str) -> None:
        if (
            _OBJECT_ID.fullmatch(tip) is None
            or len(path) > 1024
            or any(
                part in {".", ".."}
                or part.startswith("-")
                or _PLAN_TREE_PART.fullmatch(part) is None
                for part in path.split("/")
            )
        ):
            raise PlanGitError("outside declared root")

    def tree_file(self, tip: str, path: str, *, max_bytes: int) -> bytes:
        self._check_path(tip, path)
        deadline = time.monotonic() + self.timeout_sec
        listing = self._run(("ls-tree", "-l", "-z", tip, "--", path), deadline)
        if not listing:
            raise PlanGitError("not in branch")
        entry = _TREE_ENTRY.fullmatch(listing.removesuffix(b"\0"))
        if not listing.endswith(b"\0") or entry is None or entry[5] != path.encode("ascii"):
            raise PlanGitError("unreadable")
        if entry[2] != b"blob" or entry[1].decode() not in _REGULAR_MODES:
            raise PlanGitError("not a regular file in branch")
        oid, size = entry[3].decode(), entry[4]
        if _OBJECT_ID.fullmatch(oid) is None or not size.isdigit():
            raise PlanGitError("unreadable")
        if len(size) > 19 or int(size) > max_bytes:
            raise PlanGitError("over the byte cap")
        data = self._run(("cat-file", "blob", oid), deadline, stdout_limit=max_bytes)
        if len(data) != int(size):
            raise PlanGitError("unreadable")
        return data

    def check_markers(self, tip: str, path: str, markers: tuple[str, ...]) -> None:
        if not markers:
            return
        self._check_path(tip, path)
        folded = {unicodedata.normalize("NFC", marker).casefold() for marker in markers}
        deadline = time.monotonic() + self.timeout_sec
        for parent in ("", *(path[: index + 1] for index, char in enumerate(path) if char == "/")):
            key = (tip, parent)
            if key not in self._marker_names:
                try:
                    self._marker_names[key] = self._tree_names(tip, parent, deadline)
                except PlanGitError as exc:
                    self._marker_names[key] = exc.reason
            names = self._marker_names[key]
            if isinstance(names, str):
                raise PlanGitError(names)
            if not folded.isdisjoint(names):
                raise PlanGitError("private")

    def _tree_names(self, tip: str, parent: str, deadline: float) -> frozenset[str]:
        args = ("ls-tree", "-z", tip)
        listing = self._run(
            (*args, "--", parent) if parent else args,
            deadline,
            stdout_limit=_PLAN_MARKER_STDOUT_LIMIT,
        )
        entries = listing.split(b"\0", _PLAN_MARKER_ENTRIES + 1)
        if entries[-1] or len(entries) > _PLAN_MARKER_ENTRIES + 1:
            raise PlanGitError("unreadable")
        prefix = parent.encode("ascii")
        names = set()
        for entry in entries[:-1]:
            metadata, tab, path = entry.partition(b"\t")
            name = path.removeprefix(prefix)
            if (
                not tab
                or not path.startswith(prefix)
                or not name
                or b"/" in name
                or _PLAN_TREE_METADATA.fullmatch(metadata) is None
            ):
                raise PlanGitError("unreadable")
            names.add(
                unicodedata.normalize("NFC", name.decode("utf-8", "surrogateescape")).casefold()
            )
        return frozenset(names)

    def blame(self, tip: str, path: str, *, line_count: int) -> array[int]:
        """Return committer times in tip line order for an already admitted blob."""
        self._check_path(tip, path)
        deadline = time.monotonic() + self.timeout_sec
        # A configured ignore-revs file or mailmap is a file the repository config names,
        # possibly outside it. Measured on Git 2.54 and 2.56: an empty blame.ignoreRevsFile
        # or --ignore-revs-file '' still read the configured file; --no-ignore-revs-file and
        # an empty mailmap.file do not open theirs.
        output = self._run(
            (
                "-c",
                "mailmap.file=",
                "-c",
                "color.ui=never",
                "-c",
                "blame.coloring=none",
                "blame",
                "-s",
                "-l",
                "--first-parent",
                "--root",
                "--no-ignore-revs-file",
                "--no-textconv",
                tip,
                "--",
                path,
            ),
            deadline,
            stdout_limit=_PLAN_BLAME_STDOUT_LIMIT,
        )
        lines = output.removesuffix(b"\n").split(b"\n")
        if len(lines) != line_count:
            raise PlanGitError("unreadable")
        commits = []
        for number, line in enumerate(lines, 1):
            oid, separator, rest = line.partition(b" ")
            # With a rename, Git inserts a padded original filename before the
            # line number. The filename may contain spaces and is discarded.
            if (
                not separator
                or not _OBJECT_ID.fullmatch(oid.decode("ascii", "replace"))
                or not any(int(match[1]) == number for match in _BLAME_NUMBER.finditer(rest))
            ):
                raise PlanGitError("unreadable")
            commits.append(oid.decode("ascii"))
        times = self.commit_times(commits, deadline=deadline)
        return array("Q", (times[oid] for oid in commits))

    def commit_times(
        self, commits: Iterable[str], *, deadline: float | None = None
    ) -> dict[str, int]:
        """Read only the committer times of full object IDs."""
        if deadline is None:
            deadline = time.monotonic() + self.timeout_sec
        oids = list(dict.fromkeys(commits))
        if any(_OBJECT_ID.fullmatch(oid) is None for oid in oids):
            raise PlanGitError("unreadable")
        times: dict[str, int] = {}
        for start in range(0, len(oids), _PLAN_LOG_BATCH):
            batch = oids[start : start + _PLAN_LOG_BATCH]
            output = self._run(
                (
                    "-c",
                    "mailmap.file=",
                    "log",
                    "--no-mailmap",
                    "--no-walk=unsorted",
                    "--format=%H %ct",
                    "--no-patch",
                    "--no-show-signature",
                    "--no-decorate",
                    "--no-notes",
                    *batch,
                    "--",
                ),
                deadline,
            )
            remaining = {oid.encode("ascii"): oid for oid in batch}
            for line in output.splitlines():
                oid_bytes, _, timestamp = line.partition(b" ")
                oid = remaining.pop(oid_bytes, None)
                if oid is None or not timestamp.isdigit() or len(timestamp) > 12:
                    raise PlanGitError("unreadable")
                value = int(timestamp)
                if value > _MAX_UTC_TIMESTAMP:
                    raise PlanGitError("unreadable")
                times[oid] = value
            if remaining:
                raise PlanGitError("unreadable")
        return times


def plan_reader(
    cwd: str, *, timeout_sec: float, runner: Callable[..., Any] | None = None
) -> PlanTreeReader:
    environ = probe_environment(
        {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("GIT_") and key.upper() != "XDG_CONFIG_HOME"
        }
    )
    environ.update(
        # Only the repository's own config is read; the caller checks it for includes first.
        # GIT_CONFIG_GLOBAL needs Git 2.32; an older Git looks under HOME, which names no folder.
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        HOME=os.devnull,
        GIT_CEILING_DIRECTORIES=os.path.dirname(cwd),
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_LITERAL_PATHSPECS="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        # Also prohibit transports on versions that predate GIT_NO_LAZY_FETCH.
        GIT_ALLOW_PROTOCOL="",
    )
    return PlanTreeReader(cwd, timeout_sec, environ, _executable(environ), runner)
