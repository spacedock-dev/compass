"""Which plan file or Git pointer may be read, and the guarded read of it."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from . import held_directories

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from . import reftable


class PlanRefusal(StrEnum):
    MISSING = "missing"
    UNREADABLE = "unreadable"
    NOT_REGULAR = "not an owned regular file"
    SYMLINK = "symbolic link"
    HARD_LINK = "hard link"
    PRIVATE = "private"
    TOO_LARGE = "over the byte cap"
    TOO_MANY = "over the brief folder entry cap"
    INSIDE_REPO = "settings are inside a repository"
    UNSUPPORTED = "guarded plan reads are unavailable on this platform"
    CHANGED = "file changed before it could be read"
    GIT_INCLUDE = "repository config includes another file"
    GIT_ALTERNATES = "repository borrows another object store"


class PlanReadError(Exception):
    def __init__(self, reason: PlanRefusal) -> None:
        self.reason = reason
        super().__init__(reason)


def _plan_refusal(exc: OSError) -> PlanReadError:
    reasons = {errno.ENOENT: PlanRefusal.MISSING, errno.ELOOP: PlanRefusal.SYMLINK}
    return PlanReadError(reasons.get(exc.errno or 0, PlanRefusal.UNREADABLE))


def plan_private_identities(roots: tuple[str, ...]) -> frozenset[tuple[int, int]]:
    """A private declaration may name an alias. Only metadata is needed to identify it."""
    identities = set()
    for root in roots:
        info = os.stat(root)
        if not stat.S_ISDIR(info.st_mode) or not info.st_ino:
            raise OSError(errno.ENOTDIR, "Cannot identify private directory")
        identities.add(held_directories._identity(info))  # noqa: SLF001
    return frozenset(identities)


def plan_directory_identities(paths: tuple[str, ...]) -> frozenset[tuple[int, int]]:
    identities = set()
    for path in paths:
        try:
            info = os.stat(path)
        except OSError:
            # An unavailable repo is a source refusal. The settings traversal separately
            # checks for repository metadata in its own ancestry before opening the file.
            continue
        if stat.S_ISDIR(info.st_mode):
            identities.add(held_directories._identity(info))  # noqa: SLF001
    return frozenset(identities)


@dataclass(frozen=True)
class PlanPrivatePrefixes:
    """Where private roots sit: below folder identities, and in a shared Git repository's tree.

    `commons` maps the common Git directory of the deepest checkout holding a root to the
    root's path in that checkout, so linked worktrees of the repository share it. An empty
    path means the root is a whole checkout.
    """

    folders: dict[tuple[int, int], set[tuple[str, ...]]] = field(default_factory=dict)
    commons: dict[tuple[int, int], set[tuple[str, ...]]] = field(default_factory=dict)


def _checkout_prefixes(real: str) -> Iterator[tuple[tuple[int, int], tuple[str, ...]]]:
    """Every checkout at or above a folder: its common Git directory and the path in it.

    A nested repository's folder is also a tracked path in each repository around it.
    """
    parts = [part for part in real.split("/") if part]
    for depth in range(len(parts), -1, -1):
        directory = held_directories._lookup_fd("/" + "/".join(parts[:depth]))  # noqa: SLF001
        if directory is None:
            # A root this user cannot enter cannot be checked for a .git entry.
            continue
        try:
            try:
                found = _present_at(directory, ".git")
            except PermissionError:
                # Linux opens a mode 000 root with O_PATH but refuses lookups inside it. Like
                # a root Compass cannot open, it cannot be checked for a .git entry. Every
                # folder above it was entered on the way, so this is only the root itself.
                if depth != len(parts):
                    raise
                continue
            if found:
                common = inspect_plan_git(directory, PlanPathPolicy(), contents=False).common
                yield common, tuple(parts[depth:])
        finally:
            os.close(directory)


def plan_private_prefixes(
    roots: tuple[str, ...], private_ids: frozenset[tuple[int, int]]
) -> PlanPrivatePrefixes:
    """Remember where each private root sits below directory identities and in Git trees."""
    prefixes = PlanPrivatePrefixes()
    for root in roots:
        # Identify the root itself by metadata under its held parent, so a root this user may
        # enter but not list (mode 111) still loads.
        real = os.path.realpath(root, strict=True)
        parent, name = os.path.split(real)
        ancestry = _plan_ancestry(parent, PlanPathPolicy().check, require_owner=False, leaf=name)
        if ancestry[-1][1] not in private_ids:
            raise PlanReadError(PlanRefusal.CHANGED)
        names = tuple(name for name, _ in ancestry)
        for index, (_, identity) in enumerate(ancestry[:-1]):
            prefixes.folders.setdefault(identity, set()).add(names[index + 1 :])
        for common, path in _checkout_prefixes(real):
            prefixes.commons.setdefault(common, set()).add(path)
    return prefixes


@dataclass(frozen=True)
class PlanPathPolicy:
    private_ids: frozenset[tuple[int, int]] = frozenset()
    marked_name: Callable[[str], bool] | None = None
    marker_files: tuple[str, ...] = ()
    settings_file: bool = False
    repo_ids: frozenset[tuple[int, int]] = frozenset()
    # One settings load is one read. Its marker scans are kept by the directory's identity and
    # times, which any added, renamed or removed entry changes.
    _scans: dict[tuple[int, int, int, int], PlanRefusal | None] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    # The reftable stacks this read has opened (`_reftable_stack`), so the checkouts of one
    # repository and the hops of a symbolic branch share one scan of its tables.
    reftable_stacks: dict[tuple[object, ...], tuple[reftable.Stack | None, int]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def check(self, directory: int | None, name: str, info: os.stat_result) -> None:
        """Refuse a directory by policy. Without a descriptor, only its metadata is checked."""
        if not info.st_ino:
            raise PlanReadError(PlanRefusal.UNREADABLE)
        identity = held_directories._identity(info)  # noqa: SLF001
        if identity in self.repo_ids:
            raise PlanReadError(PlanRefusal.INSIDE_REPO)
        if identity in self.private_ids or (self.marked_name and self.marked_name(name)):
            raise PlanReadError(PlanRefusal.PRIVATE)
        if directory is None:
            return
        if self.settings_file and _git_directory_at(directory):
            raise PlanReadError(PlanRefusal.INSIDE_REPO)
        if self.marker_files:
            self._check_markers(directory, info)

    def _check_markers(self, directory: int, info: os.stat_result) -> None:
        # The exact names cost one lookup each, so they are checked on every walk.
        if any(_present_at(directory, marker) for marker in self.marker_files):
            raise PlanReadError(PlanRefusal.PRIVATE)
        key = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)
        if key not in self._scans:
            if len(self._scans) >= 4096:
                self._scans.clear()
            try:
                self._scans[key] = (
                    PlanRefusal.PRIVATE if _marker_scan(directory, self.marker_files) else None
                )
            except PlanReadError as exc:
                self._scans[key] = exc.reason
        if (reason := self._scans[key]) is not None:
            raise PlanReadError(reason)


def _marker_scan(directory: int, markers: tuple[str, ...]) -> bool:
    folded = {unicodedata.normalize("NFC", marker).casefold() for marker in markers}
    with os.scandir(directory) as entries:
        for index, entry in enumerate(entries, start=1):
            if index > 4096:
                raise PlanReadError(PlanRefusal.UNREADABLE)
            if unicodedata.normalize("NFC", entry.name).casefold() in folded:
                return True
    return False


def _present_at(directory: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _git_directory_at(directory: int) -> bool:
    # Linked worktrees use a .git file. Bare repositories keep these entries at their root.
    return _present_at(directory, ".git") or all(
        _present_at(directory, name) for name in ("HEAD", "objects", "refs")
    )


def _plan_directory_fd(path: str, policy: PlanPathPolicy) -> int:
    if os.name == "nt":
        raise PlanReadError(PlanRefusal.UNSUPPORTED)
    return held_directories._directory_fd(path, follow_links=False, directory_check=policy.check)  # noqa: SLF001


@contextlib.contextmanager
def hold_plan_directory(
    path: str, policy: PlanPathPolicy, *, parent_fd: int | None = None
) -> Iterator[int]:
    try:
        if parent_fd is None:
            directory = _plan_directory_fd(path, policy)
        else:
            directory = held_directories._directory_fd(  # noqa: SLF001
                path, parent_fd=parent_fd, follow_links=False, directory_check=policy.check
            )
        try:
            yield directory
        finally:
            os.close(directory)
    except OSError as exc:
        raise _plan_refusal(exc) from None


def inspect_plan_directory(path: str, policy: PlanPathPolicy) -> tuple[int, int]:
    with hold_plan_directory(path, policy) as directory:
        return held_directories._identity(os.fstat(directory))  # noqa: SLF001


def _plan_ancestry(
    path: str,
    policy_check: Callable[[int | None, str, os.stat_result], None],
    *,
    require_owner: bool = True,
    leaf: str = "",
) -> list[tuple[str, tuple[int, int]]]:
    ancestry: list[tuple[str, tuple[int, int]]] = []

    def check(directory: int | None, name: str, info: os.stat_result) -> None:
        policy_check(directory, name, info)
        ancestry.append((name, held_directories._identity(info)))  # noqa: SLF001

    directory = held_directories._directory_fd(  # noqa: SLF001
        path, follow_links=False, directory_check=check, require_owner=require_owner
    )
    try:
        if leaf:
            info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or not info.st_ino:
                raise OSError(errno.ENOTDIR, "Not a directory", leaf)
            ancestry.append((leaf, held_directories._identity(info)))  # noqa: SLF001
    finally:
        os.close(directory)
    return ancestry


def _session_identities(
    path: str, check: Callable[[int | None, str, os.stat_result], None]
) -> frozenset[tuple[int, int]] | None:
    try:
        resolved = os.path.realpath(path, strict=True)
    except PermissionError:
        # Walk the given route: a private folder there may be what refuses the lookup.
        try:
            os.close(
                held_directories._directory_fd(path, directory_check=check, require_owner=False)  # noqa: SLF001
            )
        except held_directories.NotOwnedError:
            raise
        except OSError:
            # A failed readlink can leave the guarded walk reporting the no-follow open error.
            pass
        raise
    ancestry = _plan_ancestry(resolved, check, require_owner=False)
    if path != resolved:
        # Check the alias route too, without using it for the join.
        alias = held_directories._directory_fd(path, directory_check=check, require_owner=False)  # noqa: SLF001
        try:
            if held_directories._identity(os.fstat(alias)) != ancestry[-1][1]:  # noqa: SLF001
                return None
        finally:
            os.close(alias)
    return frozenset(identity for _, identity in ancestry)


def _link_target_has_private_name(path: str, marked_name: Callable[[str], bool]) -> bool:
    # Link text can exclude a session by name. Only the held walk can admit its ancestry.
    pending = list(reversed(path.split("/")))
    parent = "/"
    hops = 0
    while pending:
        name = pending.pop()
        if not name or name == ".":
            continue
        if name == "..":
            parent = os.path.dirname(parent)
            continue
        child = os.path.join(parent, name)
        try:
            info = os.lstat(child)
        except PermissionError:
            # We know the remaining names from the text, even when lookups stop here.
            return any(marked_name(part) for part in (name, *pending) if part)
        except (OSError, ValueError):
            return False
        if not stat.S_ISLNK(info.st_mode):
            if stat.S_ISDIR(info.st_mode) and marked_name(name):
                return True
            parent = child
            continue
        if hops == 40:
            return False
        try:
            target = os.readlink(child)
        except OSError:
            return False
        hops += 1
        _, root, relative = os.path.splitroot(target)
        parent = root or parent
        pending.extend(reversed(relative.split("/")))
    return False


def plan_session_ancestry(path: str, policy: PlanPathPolicy) -> frozenset[tuple[int, int]] | None:
    """The identities above a session folder, empty when it is or may be private, or is gone.

    None means the folder's identity chain could not be looked up, so it may sit below any lane
    folder. A chain that resolves but fails a policy check it cannot finish (a folder Compass
    does not own, a marker scan over the cap) may be private, so it joins no lane.
    """
    if os.name == "nt" or not os.path.isabs(path):
        return None
    # The recorded name can be private even if an earlier component denies lookup.
    if policy.marked_name and any(policy.marked_name(part) for part in path.split("/") if part):
        return frozenset()
    try:
        return _session_identities(path, policy.check)
    except (PlanReadError, held_directories.NotOwnedError):
        return frozenset()
    except OSError as exc:
        # A folder that is gone, not a folder, or a link raced in joins no lane. Any other
        # error (a refused lookup, too many open files, an I/O error) leaves it unexamined.
        gone = {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}
        private_target = (
            isinstance(exc, PermissionError)
            and policy.marked_name is not None
            and _link_target_has_private_name(path, policy.marked_name)
        )
        return frozenset() if exc.errno in gone or private_target else None
    except ValueError:
        return None


def _check_plan_leaf(
    info: os.stat_result,
    max_bytes: int,
    *,
    before: os.stat_result | None = None,
    require_owner: bool = True,
) -> None:
    if stat.S_ISLNK(info.st_mode):
        raise PlanReadError(PlanRefusal.SYMLINK)
    if (
        not stat.S_ISREG(info.st_mode)
        or held_directories._is_reparse(info)  # noqa: SLF001
        or (require_owner and not held_directories._owned(info))  # noqa: SLF001
    ):
        raise PlanReadError(PlanRefusal.NOT_REGULAR)
    if info.st_nlink != 1:
        raise PlanReadError(PlanRefusal.HARD_LINK)
    if info.st_size > max_bytes:
        raise PlanReadError(PlanRefusal.TOO_LARGE)
    if before is not None and held_directories._identity(before) != held_directories._identity(  # noqa: SLF001
        info
    ):
        raise PlanReadError(PlanRefusal.CHANGED)


def _inspect_plan_leaf(
    directory: int, name: str, max_bytes: int, *, require_owner: bool = True
) -> os.stat_result:
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    _check_plan_leaf(info, max_bytes, require_owner=require_owner)
    return info


def inspect_plan_source(path: str, policy: PlanPathPolicy, max_bytes: int) -> None:
    """Check a declared leaf by metadata for diagnostics and before any content open."""
    try:
        directory = _plan_directory_fd(os.path.dirname(path), policy)
        try:
            _inspect_plan_leaf(directory, os.path.basename(path), max_bytes)
        finally:
            os.close(directory)
    except OSError as exc:
        raise _plan_refusal(exc) from None


def open_plan_source(path: str, policy: PlanPathPolicy, max_bytes: int) -> int:
    """Recheck under a held parent. A leaf swap cannot redirect the content read."""
    try:
        directory = _plan_directory_fd(os.path.dirname(path), policy)
        try:
            name = os.path.basename(path)
            before = _inspect_plan_leaf(directory, name, max_bytes)
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                _check_plan_leaf(os.fstat(fd), max_bytes, before=before)
            except BaseException:
                os.close(fd)
                raise
        finally:
            os.close(directory)
    except OSError as exc:
        raise _plan_refusal(exc) from None
    return fd


def _content_stamp(info: os.stat_result) -> tuple[int, ...]:
    # The change time is the one field a same-size rewrite cannot restore: utime sets it too.
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _read_held_leaf(fd: int, max_bytes: int) -> bytes:
    """Read an open leaf, then refuse it if its metadata moved while it was read."""
    chunks: list[bytes] = []
    remaining = max_bytes + 1
    before = os.fstat(fd)
    while remaining > 0:
        chunk = os.read(fd, min(remaining, 64 * 1024))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    after = os.fstat(fd)
    data = b"".join(chunks)
    # A same-size rewrite in place keeps the inode, so the read could join two versions.
    if _content_stamp(before) != _content_stamp(after) or len(data) != after.st_size:
        raise PlanReadError(PlanRefusal.CHANGED)
    if len(data) > max_bytes:
        raise PlanReadError(PlanRefusal.TOO_LARGE)
    return data


def read_plan_source(path: str, policy: PlanPathPolicy, max_bytes: int) -> bytes:
    fd = open_plan_source(path, policy, max_bytes)
    try:
        return _read_held_leaf(fd, max_bytes)
    except OSError as exc:
        raise _plan_refusal(exc) from None
    finally:
        os.close(fd)


def read_plan_settings(path: str, max_bytes: int) -> bytes:
    # Before the lstat: a missing file reads as "not configured", which the page answers with
    # setup, and setup on native Windows would send the reader to write a file Compass refuses.
    if os.name == "nt":
        raise PlanReadError(PlanRefusal.UNSUPPORTED)
    try:
        os.lstat(path)
    except OSError as exc:
        raise _plan_refusal(exc) from None
    policy = PlanPathPolicy(settings_file=True)
    inspect_plan_source(path, policy, max_bytes)
    return read_plan_source(path, policy, max_bytes)


# Git's own pointer files (.git, commondir) are one short line.
_GIT_POINTER_BYTES = 4096
_GIT_CONFIG_BYTES = 256 * 1024
_GIT_ALTERNATES_BYTES = 64 * 1024
# 256 fan-out folders plus info and pack; a pack folder holds a few files per pack.
_GIT_OBJECT_ENTRIES = 16384


@dataclass(frozen=True)
class PlanGitFiles:
    """What a repository's own Git directories hold that could reach outside them."""

    common: tuple[int, int]
    configs: tuple[bytes, ...]
    alternates: tuple[bytes, ...]
    # A link among the object store's entries, or for a named loose object, to another store.
    linked: bool = False


def _read_plan_leaf_at(
    directory: int, name: str, max_bytes: int, *, require_owner: bool = True
) -> bytes | None:
    """A guarded leaf under a held directory, or None when it is absent."""
    try:
        before = _inspect_plan_leaf(directory, name, max_bytes, require_owner=require_owner)
    except FileNotFoundError:
        return None
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        _check_plan_leaf(os.fstat(fd), max_bytes, before=before, require_owner=require_owner)
        return _read_held_leaf(fd, max_bytes)
    finally:
        os.close(fd)


def _git_pointer(data: bytes, prefix: bytes = b"") -> str:
    # Git strips trailing line ends only, then takes the rest as a path.
    if not data.startswith(prefix) or b"\0" in data:
        raise PlanReadError(PlanRefusal.UNREADABLE)
    path = data[len(prefix) :].rstrip(b"\r\n")
    if not path:
        raise PlanReadError(PlanRefusal.UNREADABLE)
    return os.fsdecode(path)


def _plan_subdirectory(parent: int, name: str, policy: PlanPathPolicy) -> int | None:
    """A directory entry under a held parent, or None when it is absent."""
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        raise PlanReadError(PlanRefusal.SYMLINK)
    if not stat.S_ISDIR(info.st_mode):
        raise PlanReadError(PlanRefusal.NOT_REGULAR)
    return held_directories._directory_fd(  # noqa: SLF001
        name, parent_fd=parent, follow_links=False, directory_check=policy.check
    )


def _plan_git_dir(directory: int, policy: PlanPathPolicy, *, allow_bare: bool = True) -> int:
    try:
        info = os.stat(".git", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        if not allow_bare:
            raise
        # A bare repository is its own Git directory.
        return os.dup(directory)
    if stat.S_ISLNK(info.st_mode):
        raise PlanReadError(PlanRefusal.SYMLINK)
    if stat.S_ISDIR(info.st_mode):
        return held_directories._directory_fd(  # noqa: SLF001
            ".git", parent_fd=directory, follow_links=False, directory_check=policy.check
        )
    pointer = _read_plan_leaf_at(directory, ".git", _GIT_POINTER_BYTES)
    if pointer is None:
        raise PlanReadError(PlanRefusal.CHANGED)
    # A linked worktree or submodule names its Git directory, relative to the checkout.
    return held_directories._directory_fd(  # noqa: SLF001
        _git_pointer(pointer, b"gitdir: "),
        parent_fd=directory,
        follow_links=False,
        directory_check=policy.check,
    )


def _plan_common_dir(gitdir: int, policy: PlanPathPolicy) -> int:
    pointer = _read_plan_leaf_at(gitdir, "commondir", _GIT_POINTER_BYTES)
    if pointer is None:
        return os.dup(gitdir)
    return held_directories._directory_fd(  # noqa: SLF001
        _git_pointer(pointer), parent_fd=gitdir, follow_links=False, directory_check=policy.check
    )


def plan_git_common(directory: int, policy: PlanPathPolicy) -> tuple[int, int]:
    """The identity of the Git directory a checkout shares with its linked worktrees."""
    return inspect_plan_git(directory, policy, contents=False).common


def _linked_entry(directory: int, cap: int) -> bool:
    """Whether any direct entry of a held directory is a symbolic link, up to a bounded count."""
    with os.scandir(directory) as entries:
        for index, entry in enumerate(entries, start=1):
            if index > cap:
                raise PlanReadError(PlanRefusal.UNREADABLE)
            if entry.is_symlink():
                return True
    return False


def _linked_objects(
    common: int, policy: PlanPathPolicy, held: contextlib.ExitStack, loose: tuple[str, ...]
) -> tuple[list[bytes | None], bool]:
    """The alternates files, and whether the store links any of its entries elsewhere.

    Git follows a link for a fan-out folder, a pack or a loose object as readily as an
    alternates line, so the fan-out folders, packs, info files and each named loose object
    are checked for links. Hard links are not: the bytes are then the repository's own.
    """
    objects = _plan_subdirectory(common, "objects", policy)
    if objects is None:
        return [], False
    held.callback(os.close, objects)
    linked = _linked_entry(objects, _GIT_OBJECT_ENTRIES)
    alternates: list[bytes | None] = []
    for name in ("info", "pack"):
        folder = _plan_subdirectory(objects, name, policy)
        if folder is None:
            continue
        held.callback(os.close, folder)
        linked = linked or _linked_entry(folder, _GIT_OBJECT_ENTRIES)
        if name == "info":
            alternates.extend(
                _read_plan_leaf_at(folder, file, _GIT_ALTERNATES_BYTES)
                for file in ("alternates", "http-alternates")
            )
    for oid in loose:
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            info = os.stat(f"{oid[:2]}/{oid[2:]}", dir_fd=objects, follow_symlinks=False)
            linked = linked or stat.S_ISLNK(info.st_mode)
    return alternates, linked


def _bare_layout(directory: int) -> bool:
    # Git's own test for a Git directory: HEAD, objects and refs entries.
    return all(_present_at(directory, name) for name in ("HEAD", "objects", "refs"))


def inspect_plan_git(
    directory: int,
    policy: PlanPathPolicy,
    *,
    contents: bool = True,
    loose: tuple[str, ...] = (),
) -> PlanGitFiles:
    """Find a checkout's Git directory and common directory under the same guards as a source.

    With `contents`, also read its config files and alternate object lists, and check its
    object store and the named loose objects for links, so the caller can refuse a repository
    whose Git would read files outside it.
    """
    if os.name == "nt":
        raise PlanReadError(PlanRefusal.UNSUPPORTED)
    try:
        if _present_at(directory, ".git") and _bare_layout(directory):
            # When its .git entry is not a valid Git directory, Git reads the folder itself
            # as a bare repository, which these checks would not have looked at.
            raise PlanReadError(PlanRefusal.UNREADABLE)
        with contextlib.ExitStack() as held:
            gitdir = _plan_git_dir(directory, policy)
            held.callback(os.close, gitdir)
            common = _plan_common_dir(gitdir, policy)
            held.callback(os.close, common)
            identity = held_directories._identity(os.fstat(common))  # noqa: SLF001
            if not contents:
                return PlanGitFiles(identity, (), ())
            configs = (
                _read_plan_leaf_at(common, "config", _GIT_CONFIG_BYTES),
                _read_plan_leaf_at(gitdir, "config.worktree", _GIT_CONFIG_BYTES),
            )
            alternates, linked = _linked_objects(common, policy, held, loose)
            return PlanGitFiles(
                identity,
                tuple(data for data in configs if data is not None),
                tuple(data for data in alternates if data is not None),
                linked,
            )
    except OSError as exc:
        raise _plan_refusal(exc) from None


def list_plan_names(
    path: str, policy: PlanPathPolicy, matches: Callable[[str], bool], max_files: int
) -> tuple[str, ...]:
    try:
        directory = _plan_directory_fd(path, policy)
        try:
            names = []
            with os.scandir(directory) as entries:
                for index, entry in enumerate(entries, start=1):
                    if index > 4096:
                        raise PlanReadError(PlanRefusal.TOO_MANY)
                    if matches(entry.name):
                        names.append(entry.name)
                        if len(names) > max_files:
                            raise PlanReadError(PlanRefusal.TOO_MANY)
        finally:
            os.close(directory)
    except OSError as exc:
        raise _plan_refusal(exc) from None
    return tuple(sorted(names))
