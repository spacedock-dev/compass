"""A project's own check scripts, read as the commit a session began on held them.

`pnpm typecheck` or `make test` is a check only when the script behind it is one. The file that
declares the script (`package.json`, a Makefile, a justfile) is something the agent can write, so
this module reads it only where it cannot have been changed by the session:

- from the git object database, at the newest commit of HEAD that is no newer than the session's
  first recorded time, never from the working tree alone. Compass does not record the commit a
  session began on, so this is the stand-in; a commit the session made later is never the base;
- only at the toplevel of the work tree the session began in;
- and only for a declaration whose body in the work tree equals its body at that commit, in a
  file that is a regular file. A later change to something else in the file (a dependency bump in
  `package.json`) leaves a script's declaration alone; a changed body withdraws that script, and
  so does a changed or added `pre` or `post` hook around it. A change to a `package.json` key
  that is not a dependency or publishing field, or to anything outside the recipes of a Makefile
  or justfile (an assignment, `export`, `.IGNORE`, `set`), withdraws the whole file. A file the
  session wrote and then restored is caught by the recorded write (`declared_scripts`), which a
  comparison cannot see.
  `make` reads the first of `GNUmakefile`, `makefile` and `Makefile`, and so does this module.
  The rule is in
  [DEC-29](docs/design-reading-a-session.md#amended-2026-10-28-owner-a-declaration-is-compared-one-script-at-a-time).

Every bound is a constant here and not a setting: one file at most `MAX_FILE_BYTES`, at most
`MAX_SCRIPTS` declarations, at most `len(DECLARING_FILES)` files, one `GIT_TIMEOUT_SEC` deadline for
all of git. A symlink, a FIFO, a file over the cap, one that will not parse, or one that uses
syntax this reader does not follow adds nothing, and `problems()` says so for `--diagnose`.

Workflow `run:` steps are out of scope: no YAML parser ships with Compass.

Nothing read here leaves the machine. Only a session's own command line, matched against these
declarations, is ever published, as any check's line is; the scripts' bodies never are
([DEC-31](docs/design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor)).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import git_status

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# The files `make` looks for, in the order it looks, and it reads the first it finds only.
MAKE_FILES: Final = ("GNUmakefile", "makefile", "Makefile")
DECLARING_FILES: Final = (
    "package.json",
    *MAKE_FILES,
    "justfile",
    "Justfile",
    ".justfile",
)
# Package-manager config a session can write to change what `pnpm lint` runs (`script-shell` in an
# `.npmrc`, `yarnPath` in a `.yarnrc.yml`) without touching the `package.json` it reads. A write of
# one, in any folder, withdraws the package declarations like a write of `package.json` does.
STEERING_FILES: Final = (".npmrc", ".yarnrc", ".yarnrc.yml")
# The package managers that read each file a script shell or a yarn binary can be set in. A manager
# that never reads a file is not steered by a write of it (measured, 2026-11-01: npm and yarn 1
# take `script-shell` from an `.npmrc`, yarn from `.yarnrc`, `.yarnrc.yml` and `yarnPath`; pnpm 8 to
# 10 read it from `.npmrc` and `npm_config_script_shell`, pnpm 11 and 12 only from
# `pnpm-workspace.yaml`). The npm file stays listed for pnpm because the transcript does not say
# which pnpm ran, and a missed latch reads a steered run as a pass. The versions are in
# docs/design-reading-a-session.md.
SCRIPT_SETTING_FILES: Final = {
    ".npmrc": ("npm", "pnpm", "yarn"),
    ".yarnrc": ("yarn",),
    ".yarnrc.yml": ("yarn",),
    "pnpm-workspace.yaml": ("pnpm",),
}
# A recorded write that changes which shell or binary a package manager runs scripts with, in the
# same set as the listing writes so a paged read carries it (`Declarations.listing_writes`).
SCRIPT_SHELL_PREFIX: Final = "script-shell:"
MAX_FILE_BYTES: Final = 256 * 1024
MAX_SCRIPTS: Final = 500
MAX_LINES: Final = 5000
MAX_BODY_CHARS: Final = 4096
# One line of a Makefile or justfile, before or after its continuations are joined. Without it a
# single long whitespace line is the input a backtracking pattern spends minutes on.
MAX_LINE_CHARS: Final = 4096
GIT_TIMEOUT_SEC: Final = 5.0
# A load is reused this long. The base commit and the file's bytes change on a human's time scale,
# and every collect asks again.
CACHE_SECONDS: Final = 30.0
_CACHE_ENTRIES: Final = 32
_PROBLEMS_MAX: Final = 64

SIZE_REASON: Final = "over the byte cap"
GIT_READ_REASON: Final = "Git output could not be read"
LINES_REASON: Final = "has too many lines"
LINK_REASON: Final = "a symlink, not a regular file"
SPECIAL_REASON: Final = "not a regular file"
MISSING_REASON: Final = "missing from the work tree"
EDITED_REASON: Final = "differs from the commit the session began on"
SHADOWED_REASON: Final = "a Makefile make reads first has been added or removed"
PARSE_REASON: Final = "could not be parsed"
FEATURE_REASON: Final = "uses syntax this reader does not follow"
COUNT_REASON: Final = "declares too many scripts"
LINE_REASON: Final = "has a line over the length cap"


@dataclass(frozen=True)
class Script:
    """One declared script: its command lines, and the declared scripts it needs first."""

    lines: tuple[str, ...]
    needs: tuple[str, ...] = ()
    # The work tree's body for this declaration differs from the base commit's, so it counts as
    # nothing, and a script that needs it or runs it as a hook counts as nothing either.
    withdrawn: bool = False


@dataclass
class Declarations:
    """The scripts each declaring file held at the base commit, by kind."""

    toplevel: str
    commit: str
    package: Mapping[str, Script]
    make: Mapping[str, Script]
    just: Mapping[str, Script]
    skipped: tuple[tuple[str, str], ...] = ()
    # Names of the declaring files that were read and trusted, so a recorded write can say which
    # declarations to withdraw.
    files: frozenset[str] = frozenset()
    real_toplevel: str = ""
    # A digest of each trusted file's committed bytes, so a cached load can be checked against the
    # work tree again without asking git.
    digests: Mapping[str, bytes] = field(default_factory=dict, repr=False, compare=False)
    memo: dict[Any, bool] = field(default_factory=dict, repr=False, compare=False)
    # The words of each command the reader listed for this project (`reader_checks`), and whether
    # the session wrote the file they were listed in, which withdraws them.
    listed: frozenset[tuple[str, ...]] = frozenset()
    listed_written: bool = False
    # The project's root, which a listed relative path must run from, and the names of the files a
    # session wrote that a listing depends on: the listing file and each listed script's name.
    listed_root: str = ""
    listing_writes: frozenset[str] = frozenset()
    # The Makefile the load trusted, so a cached load notices a file make would now read first.
    make_file: str | None = None

    @property
    def steered_managers(self) -> frozenset[str]:
        """The package managers the session changed the script shell of, in any call."""
        return frozenset(
            name.removeprefix(SCRIPT_SHELL_PREFIX)
            for name in self.listing_writes
            if name.startswith(SCRIPT_SHELL_PREFIX)
        )

    def at_listed_root(self, directory: str) -> bool:
        if not directory or not self.listed_root:
            return False
        try:
            return os.path.realpath(directory) == self.listed_root
        except (OSError, ValueError):
            return False

    def at(self, directory: str) -> bool:
        """Whether `directory` is the toplevel itself, and not a folder under it."""
        if not directory:
            return False
        try:
            return os.path.realpath(directory) == self.real_toplevel
        except (OSError, ValueError):
            return False

    def without(self, written: frozenset[str], *, withdraw_listing: bool = False) -> Declarations:
        """These declarations less every kind whose declaring file the session wrote, and the
        listing when `withdraw_listing` says the session wrote it."""
        gone = {_kind(name) for name in written if name in DECLARING_FILES}
        if written & set(STEERING_FILES):
            gone.add("package")
        if not gone & {"package", "make", "just"} and not withdraw_listing:
            return self
        empty: dict[str, Script] = {}
        return replace(
            self,
            package=empty if "package" in gone else self.package,
            make=empty if "make" in gone else self.make,
            just=empty if "just" in gone else self.just,
            files=self.files - written,
            memo={},
            listed=frozenset() if withdraw_listing else self.listed,
            listed_written=self.listed_written or withdraw_listing,
        )

    def kind(self, kind: str) -> Mapping[str, Script]:
        return {"package": self.package, "make": self.make, "just": self.just}[kind]


_lock = threading.Lock()
_cache: OrderedDict[tuple[str, int], tuple[float, Declarations | None]] = OrderedDict()
_problems: OrderedDict[tuple[str, str, str], tuple[float, str | None]] = OrderedDict()


def problems(home: str = "") -> list[dict[str, str]]:
    """Each declaring file this process skipped, with why, for `--diagnose`. No file content.

    A path under `home` is shown from it (`~/repo/package.json`), so a report pasted into an issue
    does not carry the reader's account name.
    """
    with _lock:
        newest: dict[tuple[str, str], tuple[float, str | None]] = {}
        for (top, name, _commit), (at, reason) in _problems.items():
            if (top, name) not in newest or at >= newest[top, name][0]:
                newest[top, name] = (at, reason)
        return [
            {"file": _from_home(os.path.join(top, name), home), "reason": reason}
            for (top, name), (_at, reason) in newest.items()
            if reason is not None
        ]


def _from_home(path: str, home: str) -> str:
    for base in {home, os.path.realpath(home)} if home else ():
        root = base.rstrip(os.sep)
        if root and path.startswith(root + os.sep):
            return "~" + path[len(root) :]
    return path


def reset() -> None:
    """Forget every cached load and every noted problem (tests)."""
    with _lock:
        _cache.clear()
        _problems.clear()


def _record(toplevel: str, name: str, commit: str, at: float, reason: str | None) -> None:
    """Note this load's verdict on one file: a reason, or None for a clean read.

    The entry is kept per base commit because two sessions of one project can start from different
    commits, and `problems` shows only the newest session's verdict per file, so a file repaired in
    a newer commit stops being reported and one file never appears twice. A clean read is kept, not
    dropped, so a later load of an older session cannot bring the older commit's problem back.
    """
    key = (toplevel, name, commit)
    with _lock:
        _problems[key] = (at, reason)
        _problems.move_to_end(key)
        # Over the bound, a clean verdict goes first: evicting by age alone let enough healthy
        # projects push a broken file out of `--diagnose`.
        while len(_problems) > _PROBLEMS_MAX:
            clean = next((k for k, (_at, why) in _problems.items() if why is None), None)
            del _problems[clean if clean is not None else next(iter(_problems))]


def load(
    session_dir: str,
    at: float,
    *,
    runner: Callable[..., Any] | None = None,
    now: Callable[[], float] = time.monotonic,
) -> Declarations | None:
    """The trusted declarations for the work tree `session_dir` is in, or None."""
    if not session_dir or not os.path.isabs(session_dir):
        return None
    key = (session_dir, int(at))
    with _lock:
        held = _cache.get(key)
        fresh = held is not None and now() - held[0] < CACHE_SECONDS
        if fresh and held is not None:
            _cache.move_to_end(key)
    if fresh and held is not None and (held[1] is None or _still_committed(held[1])):
        return held[1]
    loaded = _load(session_dir, at, runner)
    with _lock:
        _cache[key] = (now(), loaded)
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_ENTRIES:
            _cache.popitem(last=False)
    return loaded


def _still_committed(held: Declarations) -> bool:
    """Whether every trusted file in the work tree still holds the bytes it was read with.

    The cache outlives a shell edit by up to `CACHE_SECONDS` otherwise, and a declaration read in
    that window would be one the session wrote. No git run is needed: the digests are held, and are
    of the work tree's bytes at load, so a later edit of any kind runs the load again.
    """
    if held.make_file is not None and _first_make(held.toplevel) != held.make_file:
        return False
    for name, digest in held.digests.items():
        working, reason = _working_bytes(os.path.join(held.toplevel, name))
        if reason is not None or working is None or hashlib.sha256(working).digest() != digest:
            return False
    return True


def _load(session_dir: str, at: float, runner: Callable[..., Any] | None) -> Declarations | None:
    committed = git_status.read_committed(
        session_dir,
        at,
        DECLARING_FILES,
        max_bytes=MAX_FILE_BYTES,
        timeout_sec=GIT_TIMEOUT_SEC,
        runner=runner,
    )
    if committed is None:
        return None
    top = committed.toplevel
    by_kind: dict[str, dict[str, Script]] = {"package": {}, "make": {}, "just": {}}
    skipped: list[tuple[str, str]] = []
    trusted: set[str] = set()
    digests: dict[str, bytes] = {}
    committed_make = next(
        (name for name in MAKE_FILES if any(e.name == name for e in committed.entries)), None
    )
    for entry in committed.entries:
        if _kind(entry.name) == "make" and entry.name != committed_make:
            continue
        parsed, working, reason = _declarations(entry, top, committed_make)
        if reason is not None or parsed is None or working is None:
            skipped.append((entry.name, reason or PARSE_REASON))
            _record(top, entry.name, committed.commit, at, reason or PARSE_REASON)
            continue
        _record(top, entry.name, committed.commit, at, None)
        trusted.add(entry.name)
        digests[entry.name] = hashlib.sha256(working).digest()
        # A name two files of a kind both declare is read from the first, as `just` does; `make`
        # reads one file, so only one is here.
        for name, script in parsed.items():
            by_kind[_kind(entry.name)].setdefault(name, script)
    try:
        real = os.path.realpath(top)
    except (OSError, ValueError):
        return None
    return Declarations(
        top,
        committed.commit,
        by_kind["package"],
        by_kind["make"],
        by_kind["just"],
        tuple(skipped),
        frozenset(trusted),
        real,
        digests,
        make_file=committed_make,
    )


def _kind(name: str) -> str:
    if name == "package.json":
        return "package"
    return "make" if name.lower() in ("gnumakefile", "makefile") else "just"


def _declarations(
    entry: git_status.CommittedEntry, toplevel: str, committed_make: str | None
) -> tuple[dict[str, Script] | None, bytes | None, str | None]:
    """A committed file's declarations as the work tree still holds them, its work-tree bytes,
    and why it declares nothing, if it does not.

    Each declaration is compared with its own body in the work tree: one whose body is unchanged
    stands, whatever else the file now says, and one that differs is kept as `withdrawn`, so a
    script that names it, or a hook around it, is refused too and does not read as absent.
    """
    content = entry.content
    reason = _committed_refusal(entry)
    working, refusal = (
        (None, reason) if reason else _working_bytes(os.path.join(toplevel, entry.name))
    )
    if refusal is None and _kind(entry.name) == "make" and _first_make(toplevel) != committed_make:
        refusal = SHADOWED_REASON
    if refusal is not None or working is None or content is None:
        return None, None, refusal or SPECIAL_REASON
    return _compare(entry.name, content, working)


def _compare(
    name: str, content: bytes, working: bytes
) -> tuple[dict[str, Script] | None, bytes | None, str | None]:
    parsed, reason = _parse(name, content)
    if reason is not None or parsed is None:
        return None, None, reason or PARSE_REASON
    if working == content:
        return parsed, working, None
    now, _why = _parse(name, working)
    if now is None:
        return None, None, EDITED_REASON
    kind = _kind(name)
    if _outside_declarations(kind, content) != _outside_declarations(kind, working):
        return None, None, EDITED_REASON
    carried = _carry(kind, parsed, now)
    if parsed and all(script.withdrawn for script in carried.values()):
        return None, None, EDITED_REASON
    return carried, working, None


# Top-level `package.json` keys a later edit may change without withdrawing the file. Anything
# else (`jest`, `eslintConfig`, `mocha`) configures the tool a script runs and can turn a failing
# check into a passing one, so a change there withdraws every script in the file.
_PACKAGE_FREE_KEYS: Final = frozenset(
    {"dependencies", "devDependencies", "peerDependencies", "optionalDependencies", "version",
     "name", "description", "keywords", "license", "author", "homepage", "repository", "bugs",
     "packageManager", "engines", "files", "main", "module", "types", "exports", "bin",
     "private", "scripts"}
)  # fmt: skip


def _outside_declarations(kind: str, data: bytes) -> object:
    """What a file says beyond its declarations, which a later edit may not change."""
    return _package_outside_scripts(data) if kind == "package" else _directives(kind, data)


def _package_outside_scripts(data: bytes) -> object:
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    return {key: value for key, value in parsed.items() if key not in _PACKAGE_FREE_KEYS}


def _directives(kind: str, data: bytes) -> tuple[str, ...]:
    """The lines of a Makefile or justfile that are not blank, a comment, a recipe line or an
    ordinary recipe header: assignments, `export`, `.IGNORE` and the like, `set`, `alias`. Each
    changes what a recipe means without touching the recipe, so a work tree whose set differs from
    the commit's withdraws the whole file. `.PHONY` is left out: naming one more is harmless."""
    try:
        text = data.decode("utf-8")
        lines = _logical_lines(text) if kind == "make" else text.splitlines()
    except (UnicodeDecodeError, _LineTooLong):
        return ("\0",)
    found: list[str] = []
    for line in lines:
        stripped = line.strip()
        # make reads a line that does not start with a tab as a directive even when a space
        # indents it, so only a justfile's indented line is a recipe line here.
        recipe_lead = ("\t",) if kind == "make" else ("\t", " ")
        if not stripped or stripped.startswith("#") or line[:1] in recipe_lead:
            continue
        ordinary = _make_ordinary(stripped) if kind == "make" else _just_ordinary(stripped)
        if not ordinary:
            found.append(stripped)
    return tuple(found)


def _make_ordinary(line: str) -> bool:
    if _MAKE_ASSIGNMENT.match(line):
        return False
    rule = _make_rule(line)
    if rule is None:
        return False
    names, colons, rest = rule
    # `%: .SHELLFLAGS = ...` is a target-specific variable, so an `=` before any `;` recipe makes
    # the line a directive however plain its target looks.
    if "=" in rest.partition(";")[0]:
        return False
    # A target built from a variable or a pattern (`$(T):`, `%.o:`) can be an existing target's
    # name with a later recipe, which make runs in place of the committed one, and the working
    # parse cannot name it, so it counts as a directive.
    return names == [".PHONY"] or (
        len(names) == 1
        and colons == ":"
        and not names[0].startswith(".")
        and not any(ch in names[0] for ch in "$%*")
    )


def _just_ordinary(line: str) -> bool:
    if line.startswith(("alias ", "set ", "export ", "unexport ")) or _JUST_ATTRIBUTE.match(line):
        return bool(_JUST_ATTRIBUTE.match(line))
    return _just_header(line) is not None


def _committed_refusal(entry: git_status.CommittedEntry) -> str | None:
    if entry.mode == "120000":
        return LINK_REASON
    if entry.mode not in ("100644", "100755"):
        return SPECIAL_REASON
    if entry.capture_oversized or entry.size > MAX_FILE_BYTES:
        return SIZE_REASON
    return GIT_READ_REASON if entry.content is None else None


def _first_make(toplevel: str) -> str | None:
    """The file `make` would read in this work tree, by exact name: on a case-insensitive disk
    `lstat("makefile")` finds `Makefile`, which would read as a file that was added."""
    try:
        present = {entry.name for entry in os.scandir(toplevel)}
    except OSError:
        return None
    return next((name for name in MAKE_FILES if name in present), None)


def _carry(
    kind: str, committed: dict[str, Script], working: dict[str, Script]
) -> dict[str, Script]:
    """The committed declarations, each marked withdrawn where the work tree's body differs.

    A script is changed when its body, or what it needs, is not what the work tree holds, and a
    declaration the work tree no longer parses counts as changed. For a package, a `pre` or `post`
    hook that was added or changed withdraws the script it wraps, since the package manager runs
    it around that script.
    """
    changed = {name for name, script in committed.items() if working.get(name) != script}
    if kind == "package":
        for name in committed.keys() | working.keys():
            if committed.get(name) != working.get(name):
                changed.update(
                    name[len(prefix) :] for prefix in ("pre", "post") if name.startswith(prefix)
                )
    return {
        name: replace(script, withdrawn=True) if name in changed else script
        for name, script in committed.items()
    }


class _Refused(Exception):  # noqa: N818 - a refusal with its reason, not an error the caller reports
    """A declaring file the work tree does not hold as a plain, bounded, regular file."""


def _working_bytes(path: str) -> tuple[bytes | None, str | None]:
    """A regular file's bytes, read without following a link or waiting on a pipe, or why not."""
    try:
        return _read_regular(path), None
    except _Refused as refusal:
        return None, str(refusal)


def _read_regular(path: str) -> bytes:
    """`lstat` first so a FIFO or link is refused before it is opened; the open is non-blocking
    and refuses a link, and the opened descriptor must be the file `lstat` saw."""
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise _Refused(MISSING_REASON) from None
    except OSError:
        raise _Refused(SPECIAL_REASON) from None
    if stat.S_ISLNK(before.st_mode):
        raise _Refused(LINK_REASON)
    if not stat.S_ISREG(before.st_mode):
        raise _Refused(SPECIAL_REASON)
    if before.st_size > MAX_FILE_BYTES:
        raise _Refused(SIZE_REASON)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        descriptor = os.open(path, flags)
    except OSError:
        raise _Refused(SPECIAL_REASON) from None
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_ino, opened.st_dev) != (
            before.st_ino,
            before.st_dev,
        ):
            raise _Refused(SPECIAL_REASON)
        data = os.read(descriptor, MAX_FILE_BYTES + 1)
    except OSError:
        raise _Refused(SPECIAL_REASON) from None
    finally:
        os.close(descriptor)
    if len(data) > MAX_FILE_BYTES:
        raise _Refused(SIZE_REASON)
    return data


def _parse(name: str, content: bytes) -> tuple[dict[str, Script] | None, str | None]:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None, PARSE_REASON
    if "\0" in text:
        return None, PARSE_REASON
    kind = _kind(name)
    if kind == "package":
        return _parse_package(text)
    return _parse_line_file(kind, text)


def _parse_line_file(kind: str, text: str) -> tuple[dict[str, Script] | None, str | None]:
    if text.count("\n") > MAX_LINES:
        return None, LINES_REASON
    if any(len(line) > MAX_LINE_CHARS for line in text.splitlines()):
        return None, LINE_REASON
    try:
        scripts = _parse_make(text) if kind == "make" else _parse_just(text)
    except _LineTooLong:
        return None, LINE_REASON
    if scripts is None:
        return None, FEATURE_REASON
    return (scripts, None) if len(scripts) <= MAX_SCRIPTS else (None, COUNT_REASON)


class _LineTooLong(Exception):  # noqa: N818 - a refusal with a closed reason, not an error
    """A logical line over `MAX_LINE_CHARS` once its continuations are joined."""


def _parse_package(text: str) -> tuple[dict[str, Script] | None, str | None]:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None, PARSE_REASON
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if scripts is None:
        return {}, None
    if not isinstance(scripts, dict):
        return None, PARSE_REASON
    if len(scripts) > MAX_SCRIPTS:
        return None, COUNT_REASON
    return {
        key: Script((value,))
        for key, value in scripts.items()
        if isinstance(key, str)
        and isinstance(value, str)
        and len(key) <= 200
        and 0 < len(value) <= MAX_BODY_CHARS
    }, None


# Make features that change which recipe runs or what it means, which a line-by-line reading
# cannot follow: the file is not read at all rather than read wrongly.
_MAKE_UNSUPPORTED = re.compile(
    r"^[ \t]*(?:-?include|sinclude|define|endef|ifn?eq|ifn?def|override|vpath"
    r"|export[ \t]+-?\w+[ \t]*:?=)\b"
    r"|^[ \t]*\.(?:ONESHELL|SHELLFLAGS|DEFAULT|SECONDEXPANSION|POSIX|EXPORT_ALL_VARIABLES)\b"
    r"|^[ \t]*SHELL[ \t]*[:?+]?=",
    re.MULTILINE,
)
_MAKE_ASSIGNMENT = re.compile(r"^[A-Za-z_][\w.\-]*\s*(?:[:+?!]|::)?=")
_PUNCTUATION = re.compile(r"[:=#]")


def _make_rule(line: str) -> tuple[list[str], str, str] | None:
    """The target names, the colons and the text after them of a rule line, or None.

    Found by index, not by a pattern: a lazy group between two whitespace runs backtracks
    quadratically on a long line of spaces. A `#` comment after the colons is dropped, unless the
    line also holds a `$` or a `\\#`, which this reader does not follow.
    """
    if not line or line[0] in ":=# \t":
        return None
    found = _PUNCTUATION.search(line)
    if found is None or found.group() != ":":
        return None
    at = found.start()
    colons = "::" if line[at + 1 : at + 2] == ":" and line[at + 2 : at + 3] != "=" else ":"
    rest = line[at + len(colons) :]
    if rest[:1] == "=":
        return None
    if "#" in rest:
        if "$" in line or "\\#" in line:
            return None
        rest = rest.partition("#")[0]
    return line[:at].split(), colons, rest


_RECIPE_PREFIX = "@+"


class _MakeReader:
    """Rules and recipe lines in file order: the target the current block belongs to."""

    def __init__(self) -> None:
        self.targets: dict[str, dict[str, Any]] = {}
        self.unusable: set[str] = set()
        self.phony: set[str] = set()
        self.current: str | None = None
        self.block_has_recipe = False

    def header(self, line: str) -> None:
        self.current, self.block_has_recipe = _make_header(
            line, self.targets, self.unusable, self.phony
        )
        if self.current is not None and (inline := line.partition(";")[2].strip()):
            self.recipe(inline)

    def recipe(self, line: str) -> None:
        if self.current is None:
            return
        entry = self.targets[self.current]
        if not self.block_has_recipe:
            self.block_has_recipe = True
            entry["blocks"] += 1
        while line[:1] in tuple(_RECIPE_PREFIX):
            line = line[1:].lstrip()
        # A leading `-` ignores the line's failure, and a `$` is expanded by make before the shell
        # sees it: neither is a command this reader can say anything about.
        if not line or line.startswith("-") or "$" in line:
            self.unusable.add(self.current)
        else:
            entry["lines"].append(line)

    def scripts(self) -> dict[str, Script]:
        return {
            name: Script(tuple(entry["lines"]), tuple(entry["needs"]))
            for name, entry in self.targets.items()
            # Two blocks with recipes for one target: make keeps one and warns, or runs both.
            if name not in self.unusable
            and entry["blocks"] <= 1
            # A target with no prerequisite and no `.PHONY` line is a file name: `make test` beside
            # a `test/` directory prints "up to date" and runs nothing.
            and (name in self.phony or entry["needs"])
        }


def _parse_make(text: str) -> dict[str, Script] | None:
    if _MAKE_UNSUPPORTED.search(text):
        return None
    reader = _MakeReader()
    for line in _logical_lines(text):
        if line.startswith("\t"):
            reader.recipe(line.strip())
        elif line.strip() and not line.lstrip().startswith("#"):
            reader.header(line)
    return reader.scripts()


def _make_header(
    line: str, targets: dict[str, dict[str, Any]], unusable: set[str], phony: set[str]
) -> tuple[str | None, bool]:
    """The target a rule line opens, or None for an assignment, a pattern or a special target."""
    if _MAKE_ASSIGNMENT.match(line):
        return None, False
    rule = _make_rule(line)
    if rule is None:
        return None, False
    names, colons, rest = rule[0], rule[1], rule[2].partition(";")[0]
    if names == [".PHONY"] and colons == ":":
        phony.update(rest.split())
        return None, False
    if len(names) != 1 or colons != ":" or names[0].startswith("."):
        unusable.update(names)
        return None, False
    target = names[0]
    prerequisites = rest.replace("|", " ").split()
    if "/" in target or any(re.search(r"[$%*?\[]", word) for word in (target, *prerequisites)):
        unusable.add(target)
        return None, False
    entry = targets.setdefault(target, {"needs": [], "lines": [], "blocks": 0})
    entry["needs"].extend(word for word in prerequisites if word not in entry["needs"])
    return target, False


def _logical_lines(text: str) -> list[str]:
    """Physical lines with a trailing backslash joined to the next, as make and just read them."""
    joined: list[str] = []
    carry = ""
    for raw in text.splitlines():
        physical = raw.lstrip() if carry else raw
        if physical.endswith("\\"):
            carry += physical[:-1] + " "
            if len(carry) > MAX_LINE_CHARS:
                raise _LineTooLong
            continue
        if len(carry) + len(physical) > MAX_LINE_CHARS:
            raise _LineTooLong
        joined.append(carry + physical)
        carry = ""
    if carry:
        joined.append(carry)
    return joined


_JUST_UNSUPPORTED = re.compile(
    r"^(?:import|mod)\b|^set\s+(?:windows-)?shell\b|^set\s+(?:script-interpreter)\b",
    re.MULTILINE,
)
_JUST_NAME = re.compile(r"(@?)([A-Za-z_][A-Za-z0-9_-]*)(\s.*)?")


def _just_header(line: str) -> tuple[str, str, str] | None:
    """The recipe name, its parameter text and the text after the colon, or None.

    Split at the first colon by index: the pattern this replaces spent cubic time on a long line.
    """
    at = line.find(":")
    if at < 0 or line[at + 1 : at + 2] == "=":
        return None
    head = _JUST_NAME.fullmatch(line[:at])
    if head is None:
        return None
    return head[2], head[3] or "", line[at + 1 :].strip()


_JUST_ATTRIBUTE = re.compile(r"^\[(.*)\]\s*$")
_JUST_QUIET_ATTRIBUTES = ("private", "group", "doc")


def _parse_just(text: str) -> dict[str, Script] | None:
    if _JUST_UNSUPPORTED.search(text):
        return None
    scripts: dict[str, Script] = {}
    unusable: set[str] = set()
    pending_unusable = False
    name: str | None = None
    lines: list[str] = []
    needs: tuple[str, ...] = ()

    def close() -> None:
        if name is not None and name not in unusable:
            scripts.setdefault(name, Script(tuple(lines), needs))

    for line in text.splitlines():
        indented = line[:1] in (" ", "\t")
        if indented and name is not None:
            _just_body(line.strip(), lines, unusable, name)
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        attribute = _JUST_ATTRIBUTE.match(line.strip())
        if attribute is not None:
            pending_unusable |= any(
                not part.strip().startswith(_JUST_QUIET_ATTRIBUTES)
                for part in attribute[1].split(",")
            )
            continue
        close()
        name, lines, needs = None, [], ()
        header = _just_header(line)
        if header is None or line.startswith(("alias ", "set ", "export ")):
            pending_unusable = False
            continue
        recipe, params, rest = header
        dependencies = rest.split()
        if (
            pending_unusable
            or (params and params.strip())
            or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", dep) for dep in dependencies)
        ):
            unusable.add(recipe)
        name, needs = recipe, tuple(dependencies)
        pending_unusable = False
    close()
    return {key: value for key, value in scripts.items() if key not in unusable}


def _just_body(line: str, lines: list[str], unusable: set[str], name: str) -> None:
    if not line or (line.startswith("#") and not line.startswith("#!")):
        return
    while line[:1] == "@":
        line = line[1:].lstrip()
    # A shebang makes the recipe a script of its own, `{{ }}` interpolates, and a leading `-`
    # ignores the line's failure: none is a command this reader can say anything about.
    if not line or line.startswith(("#!", "-")) or "{{" in line:
        unusable.add(name)
        return
    lines.append(line)
