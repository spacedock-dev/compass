"""Bounded filesystem and read-only database operations."""

from __future__ import annotations

import contextlib
import errno
import glob
import json
import ntpath
import os
import posixpath
import re
import secrets
import shlex
import stat
import sys
import time
import traceback
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Any, BinaryIO, TextIO
from urllib.parse import quote

from . import git_config, git_status, records, reftable
from . import state as runtime_state
from .terminal_sessions import printable, printable_text

# The lock primitives are chosen here, once, with the module they call, rather
# than by re-reading sys.platform per call: a test that patched sys.platform
# around a collection sent its locks down the branch whose module was never
# imported (NameError on msvcrt). Held elsewhere, `msvcrt.locking` raises
# PermissionError (EACCES) and `flock` BlockingIOError, each for this and
# nothing else.
if sys.platform == "win32":
    import msvcrt

    _LOCK_BUSY: type[OSError] = PermissionError

    def _try_lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _release_lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    _LOCK_BUSY = BlockingIOError

    def _try_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _release_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


if TYPE_CHECKING:
    import sqlite3 as sqlite3_types
    from collections.abc import Callable, Iterator

    from .config import RuntimeConfig
    from .state import RuntimeState

try:
    import sqlite3 as _sqlite_module
except ImportError as exc:  # pragma: no cover - depends on the interpreter build
    SQLITE_IMPORT_ERROR: str | None = str(exc)
    sqlite_module: Any = None
else:
    SQLITE_IMPORT_ERROR = None
    sqlite_module = _sqlite_module


def open_regular(path: str | os.PathLike[str], *, root: str | None = None) -> int:
    """Strict state read: an owned regular leaf, with no untrusted descendant links."""
    path = os.path.abspath(path)
    parent = None
    guard = contextlib.ExitStack()
    if os.name == "nt":
        directory = guard.enter_context(
            _windows_directory(
                os.path.dirname(path),
                root=root if root is not None else os.path.splitdrive(path)[0] + os.sep,
                create=False,
            )
        )
        path = os.path.join(directory, os.path.basename(path))
    if os.name != "nt":
        parent = (
            _owner_directory_fd(os.path.dirname(path), root=root, create=False)
            if root is not None
            else _directory_fd(os.path.dirname(path), follow_links=False)
        )
    try:
        if os.path.islink(path):
            raise OSError(errno.ELOOP, "Refusing a state symlink", path)
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        fd = (
            _windows_file_fd(path)
            if sys.platform == "win32"
            else os.open(
                path if parent is None else os.path.basename(path),
                flags,
                **({} if parent is None else {"dir_fd": parent}),
            )
        )
        try:
            info = os.fstat(fd)
            _check_regular(info, path)
        except BaseException:
            os.close(fd)
            raise
        return fd
    finally:
        guard.close()
        if parent is not None:
            os.close(parent)


def open_harness(
    path: str | os.PathLike[str],
    *,
    follow_links: bool = True,
    _links: list[int] | None = None,
    _parent_fd: int | None = None,
) -> int:
    """Read an owned regular harness file from its admitted descriptor, never a FIFO."""
    _links = [0] if _links is None else _links
    if _links[0] >= 40:
        raise OSError(errno.ELOOP, "Too many harness links", path)
    path = os.fspath(path)
    if os.name == "nt":
        # On Windows the resolved target is checked by open_regular; no POSIX UID exists.
        return open_regular(os.path.realpath(path) if follow_links else path)
    parent = _directory_fd(os.path.dirname(path), links=_links, parent_fd=_parent_fd)
    try:
        name = os.path.basename(path)
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
        try:
            fd = os.open(name, flags, dir_fd=parent)
        except OSError as exc:
            if not follow_links or exc.errno != errno.ELOOP:
                raise
            target = os.readlink(name, dir_fd=parent)
            _links[0] += 1
            return open_harness(target, _links=_links, _parent_fd=parent)
        try:
            info = os.fstat(fd)
            _check_regular(info, path)
        except BaseException:
            os.close(fd)
            raise
        return fd
    finally:
        os.close(parent)


def open_harness_text(path: str, *, errors: str = "strict") -> TextIO:
    return os.fdopen(open_harness(path), "r", encoding="utf-8", errors=errors)


def _open_binary(path: str, *, follow_links: bool = True) -> BinaryIO:
    return os.fdopen(open_harness(path, follow_links=follow_links), "rb")


@dataclass
class ReadBudget:
    """Actual transcript-content bytes spent by one check-evidence scan."""

    limit: int
    spent: int = 0

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.spent)

    def charge(self, raw: bytes) -> None:
        self.spent += len(raw)


@dataclass(frozen=True)
class TranscriptRead:
    """Private evidence and extent for one input in a shared read budget."""

    lines: tuple[bytes, ...]
    consumed: int
    byte_end: int | None
    read_start: int
    complete: bool
    cutoff_reached: bool = False
    failed: bool = False


def _open_scan_binary(path: str, *, follow_links: bool) -> BinaryIO:
    """No BufferedReader prefetch may escape a check scan's byte allowance."""
    return os.fdopen(open_harness(path, follow_links=follow_links), "rb", buffering=0)


def scan_reverse_lines(
    config: RuntimeConfig,
    path: str,
    budget: ReadBudget,
    *,
    follow_links: bool = True,
) -> TranscriptRead:
    """Read the newest complete lines, charging each returned binary byte."""
    before = budget.spent
    byte_end: int | None = None
    position = 0
    chunks: list[bytes] = []
    failed = False
    try:
        with _open_scan_binary(path, follow_links=follow_links) as source:
            byte_end = os.fstat(source.fileno()).st_size
            position = byte_end
            while position and budget.remaining:
                size = min(config.reverse_chunk_bytes, position, budget.remaining)
                position -= size
                source.seek(position)
                raw = source.read(size)
                budget.charge(raw)
                if len(raw) != size:
                    failed = True
                    break
                chunks.append(raw)
    except (OSError, ValueError):
        failed = True
    data = b"".join(reversed(chunks))
    lines = data.split(b"\n")
    if data.endswith(b"\n"):
        lines.pop()
    if position or failed:
        # The first line might start before the bounded window. Its bytes
        # still cost the allowance; they cannot establish a record.
        lines = lines[1:]
    return TranscriptRead(
        tuple(lines),
        budget.spent - before,
        byte_end,
        position,
        not position and not failed,
        failed=failed,
    )


def scan_stood_lines(
    path: str,
    budget: ReadBudget,
    is_future: Callable[[bytes], bool],
    *,
    follow_links: bool = True,
) -> TranscriptRead:
    """Find the first future record or held EOF within the same byte budget."""
    before = budget.spent
    byte_end: int | None = None
    lines: list[bytes] = []
    reached = False
    failed = False
    try:
        with _open_scan_binary(path, follow_links=follow_links) as source:
            byte_end = os.fstat(source.fileno()).st_size
            while source.tell() < byte_end and budget.remaining:
                raw = source.readline(min(budget.remaining, byte_end - source.tell()))
                budget.charge(raw)
                if not raw:
                    failed = True
                    break
                if not raw.endswith(b"\n") and source.tell() < byte_end:
                    failed = True
                    break
                if is_future(raw):
                    reached = True
                    break
                lines.append(raw)
            else:
                reached = source.tell() >= byte_end
    except (OSError, ValueError):
        failed = True
    return TranscriptRead(
        tuple(lines),
        budget.spent - before,
        byte_end,
        0,
        not failed and reached,
        reached,
        failed=failed,
    )


def read_tail(
    config: RuntimeConfig, path: str, *, end: int | None = None, follow_links: bool = True
) -> list[str]:
    """The last `tail_bytes` of a file as lines, or of its first `end` bytes when given."""
    try:
        with _open_binary(path, follow_links=follow_links) as source:
            size = os.fstat(source.fileno()).st_size if end is None else end
            truncated = False
            if size > config.tail_bytes:
                source.seek(size - config.tail_bytes - 1)
                truncated = source.read(1) != b"\n"
            raw = source.read() if end is None else source.read(size - source.tell())
            data = raw.decode("utf-8", "replace")
    except OSError:
        return []
    lines = data.split("\n")
    if truncated:
        lines = lines[1:]
    return lines


class FirstRecord(dict[str, Any]):
    """Keep the open file's identity off the wire and out of the parsed fields."""

    def __init__(self, opened: os.stat_result | None, value: dict[str, Any] | None = None) -> None:
        super().__init__(value or {})
        self.opened = opened

    def descriptor(self) -> os.stat_result:
        if self.opened is None:
            raise OSError
        return self.opened


def read_first_json(config: RuntimeConfig, path: str) -> FirstRecord:
    try:
        with os.fdopen(open_harness(path), "rb") as source:
            opened = os.fstat(source.fileno())
            raw = source.readline(config.first_line_json_cap_bytes)
    except OSError:
        return FirstRecord(None)
    if opened.st_size > len(raw) and raw and not raw.endswith(b"\n"):
        return FirstRecord(opened)
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        return FirstRecord(opened)
    return FirstRecord(opened, value if isinstance(value, dict) else {})


def read_prefix_bytes(
    path: str, *, max_bytes: int, harness: bool = False, root: str | None = None
) -> bytes:
    with os.fdopen(
        (open_harness(path) if harness else open_regular(path, root=root)), "rb"
    ) as source:
        return source.read(max_bytes)


def iter_bounded_text_lines(
    path: str,
    *,
    max_lines: int,
    per_line_bytes: int,
) -> Iterator[str]:
    try:
        with os.fdopen(open_harness(path), "rb") as source:
            for _ in range(max_lines):
                raw = source.readline(per_line_bytes)
                if not raw:
                    break
                yield raw.decode("utf-8", "replace")
    except OSError:
        return


def reverse_lines(
    config: RuntimeConfig,
    path: str,
    end_pos: int | None = None,
    *,
    max_bytes: int | None = None,
    contains: bytes | None = None,
    follow_links: bool = True,
) -> Iterator[bytes]:
    """Yield complete lines from ``path`` newest-first, reading fixed chunks."""
    try:
        with _open_binary(path, follow_links=follow_links) as source:
            size = os.fstat(source.fileno()).st_size
            stop = size if end_pos is None else min(end_pos, size)
            floor = 0 if max_bytes is None else max(0, stop - max_bytes)
            pos = stop
            carry: list[bytes] = []
            while pos > floor:
                read_size = min(config.reverse_chunk_bytes, pos - floor)
                pos -= read_size
                source.seek(pos)
                chunk = source.read(read_size)
                if len(chunk) < read_size:
                    return
                last_newline = chunk.rfind(b"\n")
                if last_newline < 0:
                    carry.append(chunk)
                    continue
                carry.append(chunk[last_newline + 1 :])
                completed = b"".join(reversed(carry))
                parts = chunk[:last_newline].split(b"\n")
                carry = [parts[0]]
                if contains is None or contains in chunk or contains in completed:
                    yield completed
                    yield from reversed(parts[1:])
            if floor == 0 and stop > 0:
                yield b"".join(reversed(carry))
    except OSError:
        return


def admit_harness_root(path: str, *, tighten_permissions: bool = True) -> bool:
    """Validate an existing harness directory, tightening configured roots by default."""
    if os.name == "nt":
        return os.path.isdir(path)
    try:
        fd = _directory_fd(path)
        try:
            if tighten_permissions and stat.S_IMODE(os.fstat(fd).st_mode) & ~0o700:
                os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
    except OSError:
        return False
    return True


def glob_under(root: str, *pattern: str, tighten_permissions: bool = True) -> list[str]:
    """List sorted matches under an admitted directory, escaping the literal root."""
    if not admit_harness_root(root, tighten_permissions=tighten_permissions):
        return []
    return sorted(glob.glob(os.path.join(glob.escape(root), *pattern)))


def glob_stores(config: RuntimeConfig, key: str, *pattern: str) -> list[str]:
    return [path for root in config.store_roots.get(key, ()) for path in glob_under(root, *pattern)]


def any_glob_under(root: str, *pattern: str) -> bool:
    """Whether anything under ``root`` matches, without building the list.

    A predicate's answer is one bit, and `glob_under` pays for a full match list
    and a sort to produce it. `iglob` stops at the first hit. Same escaping
    contract as `glob_under`: the root is a real path and is escaped, the
    pattern is a pattern and is not.
    """
    return (
        admit_harness_root(root)
        and next(glob.iglob(os.path.join(glob.escape(root), *pattern)), None) is not None
    )


def any_glob_stores(config: RuntimeConfig, key: str, *pattern: str) -> bool:
    """`glob_stores` as a predicate: the first root that matches ends the walk."""
    return any(any_glob_under(root, *pattern) for root in config.store_roots.get(key, ()))


def any_store_dir(config: RuntimeConfig, key: str, *parts: str) -> bool:
    return any(
        admit_harness_root(root) and os.path.isdir(os.path.join(root, *parts))
        for root in config.store_roots.get(key, ())
    )


def existing_stores(config: RuntimeConfig, key: str) -> list[str]:
    return [
        path
        for path in config.store_roots.get(key, ())
        if admit_harness_root(os.path.dirname(path)) and os.path.isfile(path)
    ]


def sqlite_available() -> bool:
    return SQLITE_IMPORT_ERROR is None


def sqlite_ro_uri(path: str, *, immutable: bool = False, windows: bool | None = None) -> str:
    if windows is None:
        windows = os.name == "nt"
    absolute = (ntpath if windows else posixpath).abspath(path)
    if windows:
        absolute = absolute.replace("\\", "/")
        if not absolute.startswith("/"):
            absolute = "/" + absolute
    quoted = quote(absolute, safe="/:")
    if quoted.startswith("//") and not quoted.startswith("///"):
        quoted = "//" + quoted
    query = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    return f"file:{quoted}{query}"


_STORE_ERROR_MESSAGE_CHARS = 1024
_STORE_ERROR_TRUNCATION = "... [truncated]"


def record_store_error(state: RuntimeState, path: str, exc: BaseException) -> None:
    """Keep the real type and at most 1,024 message characters, including the marker."""
    # Even SQLite errors can carry store text:
    # [U-2](docs/design-unread-sources.md#u-2).
    message = records.redact_secrets(str(exc))
    if len(message) > _STORE_ERROR_MESSAGE_CHARS:
        message = (
            message[: _STORE_ERROR_MESSAGE_CHARS - len(_STORE_ERROR_TRUNCATION)]
            + _STORE_ERROR_TRUNCATION
        )
    with state.cache_lock:
        runtime_state.bounded_put(
            state.store_errors,
            path,
            f"{type(exc).__name__}: {message}",
            limit=state.config.max_cache_entries,
        )


def check_sqlite_file(path: str, *, harness: bool = False, root: str | None = None) -> None:
    """SQLite reopens by pathname; reject unsafe leaves before handing it one."""
    try:
        fd = open_harness(path) if harness else open_regular(path, root=root)
        os.close(fd)
    except OSError as exc:
        message = (
            "Database is not a regular non-symlink file"
            if exc.errno in {errno.ELOOP, errno.EINVAL}
            else "unable to open database file"
        )
        raise sqlite_module.OperationalError(message) from exc


def open_sqlite_read_only(path: str, state: RuntimeState) -> sqlite3_types.Connection:
    try:
        check_sqlite_file(path, harness=True)
        connection: sqlite3_types.Connection = sqlite_module.connect(
            sqlite_ro_uri(path),
            uri=True,
            timeout=0.2,
        )
    except sqlite_module.Error as exc:
        record_store_error(state, path, exc)
        raise
    connection.row_factory = sqlite_module.Row
    return connection


def value(value: object) -> str:
    """Untrusted diagnostic text as one terminal-safe line."""
    return printable(value)


DAEMON_LINE_BYTES = 65536


def daemon_report(kind: type[BaseException], error: BaseException, trace: Any) -> str:
    # A chain may span many writes. Mask it before splitting or bounding it,
    # and never let a broken formatter trigger Python's raw hook fallback.
    try:
        details = "".join(traceback.format_exception(kind, error, trace))
        clean = (
            printable_text(records.redact_secrets(details)).rstrip("\n").encode("utf-8", "replace")
        )
        budget = DAEMON_LINE_BYTES - 1  # print supplies the only terminator.
        if len(clean) > budget:
            # A deep stack must leave room for the final exception. Take
            # both pieces from the masked chain, never from the raw error.
            cause = clean.rfind(kind.__qualname__.encode() + b":")
            if cause > budget // 2:
                summary = clean[cause:][: budget // 2]
                clean = (
                    clean[: budget - len(summary) - 5].decode("utf-8", "ignore").encode()
                    + b"\n...\n"
                    + summary
                )
        message = clean[:budget].decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001 - a failing hook exposes the original exception
        message = "Compass: exception details unavailable"
    return message


def daemon_exception(kind: type[BaseException], error: BaseException, trace: Any) -> None:
    message = daemon_report(kind, error, trace)
    with contextlib.suppress(Exception):
        print(message, file=sys.stderr, flush=True)


def diag(message: str, sink: Callable[[str], object]) -> None:
    message = printable_text(message)
    try:
        sink(message)
    except (OSError, ValueError):
        with contextlib.suppress(OSError, ValueError):
            sink(message.encode("ascii", "backslashreplace").decode("ascii"))


def _is_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _windows_handle(path: str, *, directory: bool = False, append: bool = False) -> tuple[Any, Any]:
    """Open the reparse point itself; deny deletion while a directory is held."""
    # Imported here: on Python 3.14 `import ctypes` loads sysconfig, which reads the
    # user's home at import time, and only Windows needs it.
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    # The CRT seeks before appending, which requires GENERIC_WRITE rather than
    # FILE_APPEND_DATA alone. Deny directory write sharing too: an open directory
    # must not become a junction between admission and the child operation.
    access = 0x80 if directory else (0x40000080 if append else 0x80000000)
    share = 0x1 if directory else 0x3
    handle = kernel.CreateFileW(path, access, share, None, 4 if append else 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    try:
        attributes = (wintypes.DWORD * 2)()
        if not kernel.GetFileInformationByHandleEx(
            handle, 9, attributes, ctypes.sizeof(attributes)
        ):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]  # noqa: TRY301 - close the opened handle on refusal
        if attributes[0] & 0x400:
            raise OSError(errno.ELOOP, "Refusing a state reparse point", path)  # noqa: TRY301 - close the opened handle on refusal
        if directory and not attributes[0] & 0x10:
            raise OSError(errno.ENOTDIR, "State parent is not a directory", path)  # noqa: TRY301 - close the opened handle on refusal
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return kernel, handle


def _windows_file_fd(path: str, *, append: bool = False) -> int:
    import msvcrt  # noqa: PLC0415 - the CRT handle transfer exists only on Windows

    kernel, handle = _windows_handle(path, append=append)
    try:
        flags = os.O_APPEND if append else os.O_RDONLY
        return int(msvcrt.open_osfhandle(handle, flags | getattr(os, "O_BINARY", 0)))  # type: ignore[attr-defined]
    except BaseException:
        kernel.CloseHandle(handle)
        raise


@contextlib.contextmanager
def _windows_directory(path: str, *, root: str | None, create: bool) -> Iterator[str]:
    """Admit the root's target, then hold each non-reparse descendant until I/O ends."""
    absolute = os.path.abspath(path)
    anchor = os.path.abspath(path if root is None else root)
    if os.path.commonpath((absolute, anchor)) != anchor:
        raise OSError(errno.EPERM, "State directory is outside its configured root", path)
    relative = os.path.relpath(absolute, anchor)
    resolved = os.path.realpath(anchor)
    with contextlib.ExitStack() as held:
        if create:
            os.makedirs(resolved, mode=0o700, exist_ok=True)
        parts = () if relative == "." else relative.split(os.sep)
        for part in (None, *parts):
            if part is not None:
                resolved = os.path.join(resolved, part)
                if create:
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(resolved, 0o700)
            info = os.lstat(resolved)
            if _is_reparse(info):
                raise OSError(errno.ELOOP, "Refusing a state directory reparse point", resolved)
            _check_directory(info, resolved)
            if sys.platform == "win32":
                kernel, handle = _windows_handle(resolved, directory=True)
                held.callback(kernel.CloseHandle, handle)
        yield resolved


def _owned(info: os.stat_result) -> bool:
    return os.name == "nt" or info.st_uid == os.getuid()


class NotOwnedError(PermissionError):
    """A directory Compass's ownership rule refuses, as distinct from one the system refused."""


def _check_directory(info: os.stat_result, path: str, *, require_owner: bool = True) -> None:
    if not stat.S_ISDIR(info.st_mode) or (require_owner and not _owned(info)):
        raise NotOwnedError(errno.EPERM, "Directory is not owned by this user", path)


def _check_regular(info: os.stat_result, path: str) -> None:
    if not stat.S_ISREG(info.st_mode) or _is_reparse(info) or not _owned(info):
        raise OSError(errno.EINVAL, "Not an owned regular file", path)


def _platform_alias(path: str, target: str) -> bool:
    # Only the OS's known ancestor aliases bypass the user-ownership requirement.
    aliases = {"/tmp": "/private/tmp", "/var": "/private/var", "/etc": "/private/etc"}  # noqa: S108 - platform aliases, not temporary storage
    return sys.platform == "darwin" and aliases.get(path) == os.path.normpath(
        os.path.join("/", target)
    )


def _directory_child(
    fd: int,
    part: str,
    walked: str,
    *,
    create: bool,
    mode: int,
    links: list[int],
    follow_links: bool,
    directory_check: Callable[[int | None, str, os.stat_result], None] | None = None,
) -> int:
    child = os.path.join(walked, part)
    # Without O_DIRECTORY, nonblocking open plus fstat still refuses a planted FIFO.
    flags = (
        os.O_RDONLY
        | (getattr(os, "O_DIRECTORY", 0) or 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        return os.open(part, flags, dir_fd=fd)
    except FileNotFoundError:
        if not create:
            raise
        _check_directory(os.fstat(fd), walked)
        with contextlib.suppress(FileExistsError):
            os.mkdir(part, mode, dir_fd=fd)
        new_fd = os.open(part, flags, dir_fd=fd)
        try:
            _check_directory(os.fstat(new_fd), child)
            os.fchmod(new_fd, mode)
        except BaseException:
            os.close(new_fd)
            raise
        return new_fd
    except OSError as open_error:
        try:
            target = os.readlink(part, dir_fd=fd)
        except OSError:
            if directory_check is not None and open_error.errno in {errno.EACCES, errno.EPERM}:
                _check_unlisted(fd, part, directory_check)
            raise open_error from None
        trusted = (
            _platform_alias(child, target)
            and os.stat(part, dir_fd=fd, follow_symlinks=False).st_uid == 0
        )
        if not follow_links and not trusted:
            if directory_check is not None:
                raise OSError(errno.ELOOP, "Refusing a plan directory symlink", child) from None
            raise
        links[0] += 1
        if links[0] > 40:
            raise OSError(errno.ELOOP, "Too many directory links", child) from None
        return _directory_fd(
            target,
            parent_fd=fd,
            create=False,
            mode=mode,
            links=links,
            require_owner=not trusted,
            follow_links=follow_links,
            directory_check=directory_check,
        )


def _search_only_flag() -> int:
    """The open flag for a directory held for lookups only: enough for metadata, not a listing."""
    flag = getattr(os, "O_SEARCH", 0) or getattr(os, "O_PATH", 0)
    if not flag and sys.platform == "darwin":
        # A Python built against an older macOS SDK does not export O_SEARCH: on 2026-11-27 the
        # CPython 3.12.10 GitHub's macOS runners install failed only the test that needs it.
        # The SDK defines O_SEARCH as O_EXEC (0x40000000) | O_DIRECTORY. A kernel without it
        # refuses the open, and the caller then treats the folder as one it cannot examine.
        flag = 0x40000000 | (getattr(os, "O_DIRECTORY", 0) or 0)
    return flag


_SEARCH_ONLY = _search_only_flag()


def _check_unlisted(
    fd: int, part: str, directory_check: Callable[[int | None, str, os.stat_result], None]
) -> None:
    """Let a policy refuse a directory this user may not list, before EACCES does.

    A declared private root of mode 111 or 000 is still private: report it as such rather than
    as unreadable. Its identity and name come from metadata under the held parent; the parts
    of the policy that look inside it need a lookup-only open, which mode 000 refuses. Only
    the policy's refusal escapes; the walk never continues through the child.
    """
    try:
        info = os.stat(part, dir_fd=fd, follow_symlinks=False)
    except OSError:
        return
    if not stat.S_ISDIR(info.st_mode):
        return
    directory_check(None, part, info)
    if not _SEARCH_ONLY:
        return
    try:
        child = os.open(
            part,
            _SEARCH_ONLY
            | (getattr(os, "O_DIRECTORY", 0) or 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
            dir_fd=fd,
        )
    except OSError:
        return
    try:
        directory_check(child, part, os.fstat(child))
    except OSError:
        return
    finally:
        os.close(child)


def _directory_fd(
    path: str,
    *,
    create: bool = False,
    mode: int = 0o700,
    links: list[int] | None = None,
    require_owner: bool = True,
    follow_links: bool = True,
    parent_fd: int | None = None,
    directory_check: Callable[[int | None, str, os.stat_result], None] | None = None,
) -> int:
    """Walk held directories and bound link traversal, preserving platform ancestor aliases."""
    links = [0] if links is None else links
    # Relative link targets, including "..", belong to the held parent, not its
    # lexical name: an earlier directory link may have changed the physical depth.
    relative = parent_fd is not None and not os.path.isabs(path)
    absolute = path if relative else os.path.join(os.getcwd(), path)
    fd = (
        os.dup(parent_fd)
        if relative and parent_fd is not None
        else os.open("/", os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) or 0))
    )
    walked = "" if relative else "/"
    private = relative and require_owner
    try:
        if directory_check is not None:
            directory_check(fd, walked, os.fstat(fd))
        for part in absolute.split("/"):
            if not part:
                continue
            child = _directory_child(
                fd,
                part,
                walked,
                create=create,
                mode=mode,
                links=links,
                follow_links=follow_links,
                directory_check=directory_check,
            )
            os.close(fd)
            fd = child
            walked = os.path.join(walked, part)
            info = os.fstat(fd)
            if directory_check is not None:
                directory_check(fd, part, info)
            if private:
                _check_directory(info, walked)
            private = private or _owned(info)
        _check_directory(os.fstat(fd), path, require_owner=require_owner)
    except BaseException:
        os.close(fd)
        raise
    return fd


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


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def plan_private_identities(roots: tuple[str, ...]) -> frozenset[tuple[int, int]]:
    """A private declaration may name an alias. Only metadata is needed to identify it."""
    identities = set()
    for root in roots:
        info = os.stat(root)
        if not stat.S_ISDIR(info.st_mode) or not info.st_ino:
            raise OSError(errno.ENOTDIR, "Cannot identify private directory")
        identities.add(_identity(info))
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
            identities.add(_identity(info))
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


def _lookup_fd(path: str) -> int | None:
    """A directory held for lookups, or None when this user may not even enter it."""
    parent, name = os.path.split(path)
    if not name:
        return _directory_fd(path, follow_links=False, require_owner=False)
    held = _directory_fd(parent, follow_links=False, require_owner=False)
    try:
        flags = (getattr(os, "O_DIRECTORY", 0) or 0) | os.O_NOFOLLOW | os.O_NONBLOCK
        for mode in (os.O_RDONLY, _SEARCH_ONLY) if _SEARCH_ONLY else (os.O_RDONLY,):
            with contextlib.suppress(PermissionError):
                return os.open(name, mode | flags, dir_fd=held)
        return None
    finally:
        os.close(held)


def _checkout_prefixes(real: str) -> Iterator[tuple[tuple[int, int], tuple[str, ...]]]:
    """Every checkout at or above a folder: its common Git directory and the path in it.

    A nested repository's folder is also a tracked path in each repository around it.
    """
    parts = [part for part in real.split("/") if part]
    for depth in range(len(parts), -1, -1):
        directory = _lookup_fd("/" + "/".join(parts[:depth]))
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
        identity = _identity(info)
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
    return _directory_fd(path, follow_links=False, directory_check=policy.check)


@contextlib.contextmanager
def hold_plan_directory(
    path: str, policy: PlanPathPolicy, *, parent_fd: int | None = None
) -> Iterator[int]:
    try:
        if parent_fd is None:
            directory = _plan_directory_fd(path, policy)
        else:
            directory = _directory_fd(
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
        return _identity(os.fstat(directory))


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
        ancestry.append((name, _identity(info)))

    directory = _directory_fd(
        path, follow_links=False, directory_check=check, require_owner=require_owner
    )
    try:
        if leaf:
            info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or not info.st_ino:
                raise OSError(errno.ENOTDIR, "Not a directory", leaf)
            ancestry.append((leaf, _identity(info)))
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
            os.close(_directory_fd(path, directory_check=check, require_owner=False))
        except NotOwnedError:
            raise
        except OSError:
            # A failed readlink can leave the guarded walk reporting the no-follow open error.
            pass
        raise
    ancestry = _plan_ancestry(resolved, check, require_owner=False)
    if path != resolved:
        # Check the alias route too, without using it for the join.
        alias = _directory_fd(path, directory_check=check, require_owner=False)
        try:
            if _identity(os.fstat(alias)) != ancestry[-1][1]:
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
    except (PlanReadError, NotOwnedError):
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
    if not stat.S_ISREG(info.st_mode) or _is_reparse(info) or (require_owner and not _owned(info)):
        raise PlanReadError(PlanRefusal.NOT_REGULAR)
    if info.st_nlink != 1:
        raise PlanReadError(PlanRefusal.HARD_LINK)
    if info.st_size > max_bytes:
        raise PlanReadError(PlanRefusal.TOO_LARGE)
    if before is not None and _identity(before) != _identity(info):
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
    return _directory_fd(name, parent_fd=parent, follow_links=False, directory_check=policy.check)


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
        return _directory_fd(
            ".git", parent_fd=directory, follow_links=False, directory_check=policy.check
        )
    pointer = _read_plan_leaf_at(directory, ".git", _GIT_POINTER_BYTES)
    if pointer is None:
        raise PlanReadError(PlanRefusal.CHANGED)
    # A linked worktree or submodule names its Git directory, relative to the checkout.
    return _directory_fd(
        _git_pointer(pointer, b"gitdir: "),
        parent_fd=directory,
        follow_links=False,
        directory_check=policy.check,
    )


def _plan_common_dir(gitdir: int, policy: PlanPathPolicy) -> int:
    pointer = _read_plan_leaf_at(gitdir, "commondir", _GIT_POINTER_BYTES)
    if pointer is None:
        return os.dup(gitdir)
    return _directory_fd(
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
            identity = _identity(os.fstat(common))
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


# "ref: refs/heads/" plus a branch name; Git refuses longer names on most file systems anyway.
_GIT_HEAD_BYTES = 256
# How far above a session folder its checkout's root may sit.
_CHECKOUT_DEPTH = 64
_HEADS = b"refs/heads/"
_HEAD_REF = b"ref: " + _HEADS
# A reftable checkout's stack (`reftable.py`): its list names at most `reftable.MAX_TABLES`
# tables. A table holds every ref, so the main worktree's can be large; the cap on one table
# and on the stack keeps a refresh's read bounded, and a larger stack's branch goes unread.
_REFTABLE_LIST_BYTES = 16 * 1024
_REFTABLE_TABLE_BYTES = 4 * 1024 * 1024
_REFTABLE_TOTAL_BYTES = 8 * 1024 * 1024
# Git follows a symbolic ref at most five levels (refs.c `SYMREF_MAXDEPTH`), counting HEAD
# itself: so HEAD and three symbolic branches, with the branch at the end read as the fourth.
# A longer chain is one Git refuses, and this read names no branch for it.
_BRANCH_READS = 4
# Git's whitespace (git-compat-util.h `isspace`), which leaves out the vertical tab and form feed.
_GIT_SPACE = b" \t\n\r"
# A loose ref Git reads as a value, by the repository's object name length: an object name of
# exactly that length, then the end, a NUL or whitespace (refs/files-backend.c).
_LOOSE_OBJECTS = {
    length: re.compile(rb"[0-9a-fA-F]{%d}(?:[\0 \t\n\r].*)?" % (2 * length), re.DOTALL)
    for length in (20, 32)
}
# Git's `packed-refs`, which it reads for a branch with no loose file and stops on when the file
# is unreadable or holds a line it does not expect (refs/packed-backend.c): an optional header
# line starting `# pack-refs with: `, the space included (Git 2.56.1 stops on one without it),
# then `<object name> <ref>` lines of the repository's object name length, each optionally
# followed by one `^<object name>` peel line. Git checks less than this for one lookup; a file
# it might still read leaves the branch unread, never named wrongly.
_PACKED_REFS = {
    length: re.compile(
        rb"(?:# pack-refs with: [^\n]*\n)?"
        rb"(?:[0-9a-fA-F]{%d} [^\x00-\x20\x7f]+\n(?:\^[0-9a-fA-F]{%d}\n)?)*"
        % (2 * length, 2 * length)
    )
    for length in (20, 32)
}
# A `packed-refs` of about 100,000 refs; a larger one leaves the branch unread.
_PACKED_REFS_BYTES = 8 * 1024 * 1024
# Git takes a folder as a checkout when its HEAD is a commit or any `ref: refs/` line, and
# otherwise passes over it to the checkout above (setup.c `validate_headref`).
_GIT_HEAD = re.compile(rb"ref:\s*refs/.*", re.DOTALL)
_DETACHED = re.compile(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?\n?")
_DOTTED_SECTIONS = frozenset({b"remote", b"url"})
# Where Git keeps a remote defined outside the config, in its common directory.
_LEGACY_REMOTES = ("remotes", "branches")
# `\s` takes the vertical tab and form feed that Git keeps in a value, and the NUL excluded here is
# where Git cuts a value short: either one makes the URL something this read does not name.
_PLAIN_URL = re.compile(rb'"?([^\s"#;\\\x00]+)"?')
# What `git check-ref-format` refuses in a branch name. A refused name says the real branch is
# one this read cannot name, while the folder is still that checkout and its origin still names
# its repository. A reftable repository's HEAD file names `.invalid`; its branch is in its tables.
_REFUSED_REF = re.compile(
    r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|//|^/|/$|\.$|^@$|(?:^|/)\.|\.lock(?:/|$)"
)


@dataclass(frozen=True)
class PlanCheckout:
    """A session checkout's branch and its `origin` host and repository, for the lane join.

    Neither is published, logged or sent (docs/security/work-map.md#plan-session-join), so
    neither shows in a repr. A None branch is a detached HEAD or no checkout: no evidence either
    way.
    `branch_read` False is a checkout whose HEAD names a branch this read cannot see, such as
    a name Git would refuse or a reftable stack it cannot place: its branch might name any
    issue its origin allows. A None origin is
    unknown unless `origin_absent` says the config was read through and names no origin.
    """

    branch: str | None = field(repr=False)
    origin: tuple[str, str] | None = field(default=None, repr=False)
    branch_read: bool = field(default=True, repr=False)
    origin_absent: bool = field(default=False, repr=False)


# A checkout's origin repository and whether it has no origin remote at all: (None, False) is
# an origin this read cannot place.
type _Origin = tuple[tuple[str, str] | None, bool]
_UNKNOWN_ORIGIN: _Origin = (None, False)


def _head_branch(data: bytes) -> tuple[str | None, bool]:
    """The branch HEAD names and whether this read could see it.

    Raises for a HEAD Git would not take, since Git then reads the checkout above instead.
    """
    if _DETACHED.fullmatch(data):
        return None, True
    if not _GIT_HEAD.fullmatch(data):
        raise PlanReadError(PlanRefusal.UNREADABLE)
    if not data.startswith(_HEAD_REF):
        return None, False
    return _branch_name(data[len(_HEAD_REF) :].removesuffix(b"\n"))


def _branch_name(raw: bytes) -> tuple[str | None, bool]:
    """The branch a name under `refs/heads/` is, or (None, False) for one Git would refuse."""
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, False
    if not name or not name.isprintable() or _REFUSED_REF.search(name):
        return None, False
    return name, True


def _reftable_branch(head: reftable.Head | None) -> tuple[str | None, bool]:
    """The branch a reftable stack's HEAD names, under the same rules as a HEAD file's."""
    if head is None:
        return None, False
    if head.target is None:
        return None, True
    if not head.target.startswith(_HEADS):
        return None, False
    return _branch_name(head.target[len(_HEADS) :])


def _ref_storage(config: bytes | None) -> bytes | None:
    """Where Git keeps a repository's refs, from its common config: `files` or `reftable`.

    Git reads `extensions.refStorage` from that one file, includes not followed, and takes it
    only with `core.repositoryformatversion` 1. None is a value Git refuses, a location after
    `://` (the refs are elsewhere), a version Git refuses with it, or a config whose extensions
    Git refuses the whole repository for (`_format_refused`) or that sets a
    `compatObjectFormat`, which some builds of Git refuse, or a config Git's grammar rejects
    (Git dies on it). No config at all is `files`: Git reads that as version -1.
    """
    if config is None:
        return b"files"
    items = git_config.config_items(config)
    # Git dies on a config its grammar rejects ("bad config line"), so it names no branch.
    if items is None:
        return None
    version = _format_version(items)
    # Whether Git takes a second object format depends on how it was built, in a files checkout
    # as in a reftable one, so the branch is unread whichever Git this is.
    if _format_refused(items, version) or _sets_compat_format(items):
        return None
    storage = [
        item.value
        for item in items
        if item.section == b"extensions" and item.subsection is None and item.key == b"refstorage"
    ]
    if not storage:
        return b"files"
    # Git checks each value as it reads it and keeps the last; any explicit one needs format
    # version 1.
    if any(value not in {b"files", b"reftable"} for value in storage) or version != b"1":
        return None
    return storage[-1]


def _sets_compat_format(items: tuple[git_config.ConfigItem, ...]) -> bool:
    return any(
        item.section == b"extensions"
        and item.subsection is None
        and item.key == b"compatobjectformat"
        for item in items
    )


def _format_version(items: tuple[git_config.ConfigItem, ...]) -> bytes | None:
    """The last `core.repositoryformatversion` as written, which is the one Git keeps."""
    version: bytes | None = None
    for item in items:
        if (
            item.section == b"core"
            and item.subsection is None
            and item.key == b"repositoryformatversion"
        ):
            version = item.value
    return version


# The `extensions.<name>` keys Git 2.56 knows (setup.c): the first set at any format version, the
# second, which also checks its value as it reads it, only with version 1.
_V0_EXTENSIONS = frozenset({b"noop", b"preciousobjects", b"partialclone", b"worktreeconfig"})
_V1_EXTENSIONS = frozenset(
    {
        b"noop-v1",
        b"objectformat",
        b"compatobjectformat",
        b"refstorage",
        b"relativeworktrees",
        b"submodulepathconfig",
    }
)
# Keys Git refuses without a value, and the values a plain word may take for each (setup.c,
# hash.c, refs.c). A word in one pair of quotes, or before a comment, is that word to Git; a value
# quoted any other way is not judged here.
_EXTENSION_WORDS: dict[bytes, frozenset[bytes] | None] = {
    b"partialclone": None,
    b"objectformat": frozenset({b"sha1", b"sha256"}),
    b"compatobjectformat": frozenset({b"sha1", b"sha256"}),
    b"refstorage": frozenset({b"files", b"reftable"}),
}
_WORD = re.compile(rb'(?:([A-Za-z0-9_-]*)|"([A-Za-z0-9_-]*)")(?:[ \t]*[#;].*)?')
# Keys Git reads as booleans: a word other than these, in any case, is no number either, so Git
# refuses it (config.c `git_config_bool`). A value starting with a digit is not judged here.
_BOOLEAN_EXTENSIONS = frozenset(
    {b"preciousobjects", b"worktreeconfig", b"relativeworktrees", b"submodulepathconfig"}
)
_NOT_BOOLEAN = re.compile(rb"(?!(?i:true|false|yes|no|on|off)\Z)[A-Za-z][A-Za-z0-9_-]*")
_VERSION_ABOVE_1 = re.compile(rb"[1-9][0-9]+|[2-9]")


def _format_refused(items: tuple[git_config.ConfigItem, ...], version: bytes | None) -> bool:
    """Whether Git certainly refuses the repository for its format version or `extensions`.

    Git refuses a version above 1. It checks every extension as it reads it, so a later valid
    one does not rescue an earlier one: a key it refuses without a value, or a plain word it
    does not take. With format version 1 it also refuses any key it does not know, which
    includes every key under a subsection or a dotted section; with version 0, any key only
    version 1 knows. Only what Git refuses whatever its build is counted, so a config Git takes
    is never refused here: another spelling of the version, or a value quoted any other way than
    one word in one pair of quotes, is left to the callers.
    """
    if version is not None and _VERSION_ABOVE_1.fullmatch(version):
        return True
    for item in items:
        named = item.section == b"extensions" and item.subsection is None
        if item.key is None or not (named or item.section.split(b".")[0] == b"extensions"):
            continue
        key = item.key if named else None
        plain = None if item.value is None else _WORD.fullmatch(item.value)
        word = None if plain is None else plain[1] if plain[1] is not None else plain[2]
        if key in _EXTENSION_WORDS:
            words = _EXTENSION_WORDS[key]
            if item.value is None or (words is not None and word is not None and word not in words):
                return True
        if key in _BOOLEAN_EXTENSIONS and word and _NOT_BOOLEAN.fullmatch(word):
            return True
        if version == b"1" and key not in _V0_EXTENSIONS | _V1_EXTENSIONS:
            return True
        if version == b"0" and key in _V1_EXTENSIONS:
            return True
    return False


# The object name length of each `extensions.objectFormat` value Git takes, by exact name (hash.c).
_OBJECT_HASH_LENS = {b"sha1": 20, b"sha256": 32}


def _object_hash_len(config: bytes | None) -> int | None:
    """The object name length a repository's ref tables must carry, from its common config.

    Git checks every `extensions.objectFormat` as it reads it and keeps the last, SHA-1 without
    one, and refuses a table of another hash. A value Git might refuse, a config this read
    cannot parse, or a `compatObjectFormat`, which some builds of Git refuse, is None.
    """
    items = None if config is None else git_config.config_items(config)
    if items is None:
        return None
    formats: list[bytes | None] = []
    for item in items:
        if item.section != b"extensions" or item.subsection is not None:
            continue
        if item.key == b"compatobjectformat":
            return None
        if item.key == b"objectformat":
            formats.append(item.value)
    if not formats:
        return _OBJECT_HASH_LENS[b"sha1"]
    lengths = [None if value is None else _OBJECT_HASH_LENS.get(value) for value in formats]
    return None if None in lengths else lengths[-1]


def _config_items(data: bytes) -> tuple[git_config.ConfigItem, ...] | None:
    """The config's headers and keys, or None when this read cannot place them with confidence.

    Each of these could name an origin, or rewrite one, where this read does not look: a file
    Git's grammar rejects, an include, a dotted `remote` or `url` section (Git still reads the
    older names), a key on its header's line, and a remote Git refuses to load.
    """
    items = git_config.config_items(data)
    # Dotted include spellings are not includes to Git, so only the ones it follows count here.
    if items is None or git_config.includes_in(items, dotted=False):
        return None
    # Git dies loading any remote with an invalid refspec, so it fetches from none of them.
    if not git_config.remote_config_clear(items):
        return None
    for item in items:
        dotted = b"." in item.section and item.section.split(b".")[0] in _DOTTED_SECTIONS
        if dotted or item.inline:
            return None
    return items


def _names_origin(items: tuple[git_config.ConfigItem, ...]) -> bool:
    return any(
        item.key is None and item.section == b"remote" and item.subsection == b"origin"
        for item in items
    )


def _config_rewrites(items: tuple[git_config.ConfigItem, ...]) -> list[bytes] | None:
    """Every `insteadOf` prefix a config's `[url "<base>"]` sections declare, or None for a value
    not parsed.

    A comment, quoting or missing value this read does not follow could change the prefix.
    `pushInsteadOf` is another key and is not read.
    """
    rewrites: list[bytes] = []
    for item in items:
        if item.section == b"url" and item.subsection is not None and item.key == b"insteadof":
            if item.value is None or (plain := _PLAIN_URL.fullmatch(item.value)) is None:
                return None
            rewrites.append(plain[1])
    return rewrites


def _config_origin(data: bytes, worktree: bytes | None = None) -> _Origin:
    """The host and repository of the one plain `origin` URL, and whether there is no origin.

    The origin is unknown whenever Git might read another: a file this read cannot place (see
    `_config_items`), more or fewer than one plain URL, or an `insteadOf` rewrite in either
    config that covers the URL, since Git then fetches from somewhere else, such as a fork. A
    rewrite in the person's global or system config is not read: the guide records it as an
    accepted limit. Values are read as Git joins them, so a continued `url` or `insteadOf` is
    one value and a continued line that looks like a header is not one.
    """
    items = _config_items(data)
    extra = None if worktree is None else _config_items(worktree)
    if items is None or (worktree is not None and extra is None):
        return _UNKNOWN_ORIGIN
    if extra is not None and _names_origin(extra):
        # A worktree's own config could point origin elsewhere.
        return _UNKNOWN_ORIGIN
    if not _names_origin(items):
        return None, True
    urls = [
        item.value
        for item in items
        if item.section == b"remote" and item.subsection == b"origin" and item.key == b"url"
    ]
    if len(urls) != 1 or urls[0] is None or (plain := _PLAIN_URL.fullmatch(urls[0])) is None:
        return _UNKNOWN_ORIGIN
    for rewrites in (_config_rewrites(config) for config in (items, extra) if config):
        if rewrites is None or any(plain[1].startswith(prefix) for prefix in rewrites):
            return _UNKNOWN_ORIGIN
    return _url_origin(plain[1])


def _url_origin(url: bytes) -> _Origin:
    """The host and repository of a plain URL, or unknown when its bytes are not clean text.

    Text that is not valid UTF-8, or that holds a space or control character of its own, names
    no repository: a replacement character in the name would be one Git never fetched from, and
    `parse_remote` would trim a control byte at either end that Git keeps.
    """
    try:
        text = url.decode("utf-8")
    except UnicodeDecodeError:
        return _UNKNOWN_ORIGIN
    if not text.isprintable():
        return _UNKNOWN_ORIGIN
    # Only the host and repository leave here: the URL can carry a credential.
    host, repository = git_status.parse_remote(text)
    return ((host, repository.lower()), False) if host and repository else _UNKNOWN_ORIGIN


_BARE_REPOSITORY_KEY = "safe.barerepository"
_BARE_REPOSITORY_VALUES = {b"all", b"explicit"}
# config_items has already checked quotes and joined continuations. For these two words,
# quote boundaries can appear anywhere among their letters without changing the value.
_BARE_CONFIG_WORD = re.compile(rb'(?:[ \t\r]|"")*+([A-Za-z"]++)[ \t\r]*(?:[#;].*)?')
_COMMAND_CONFIG_KEY = re.compile(r"[A-Za-z0-9-]+\.(?:.*\.)?[A-Za-z][A-Za-z0-9-]*")
# Git passes -c options to child processes as single-quoted words, escaping ' and !.
_GIT_QUOTED_WORD = r"'[^']*'(?:\\['!]'[^']*')*"
_GIT_CONFIG_PARAMETER = re.compile(
    rf"({_GIT_QUOTED_WORD})(?:(=)({_GIT_QUOTED_WORD})?)?(?:\s+|$)", re.ASCII
)
# Git's numeric booleans use a signed int, C base prefixes and optional binary size suffixes.
_GIT_CONFIG_BOOL_NUMBER = re.compile(
    r"\s*([+-]?)(0x[0-9a-f]+|0[0-7]*|[1-9][0-9]*)([kmg]?)", re.ASCII
)
_GIT_CONFIG_BOOL_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}


def _skip_system_git_config() -> bool:
    value = os.environ.get("GIT_CONFIG_NOSYSTEM", "")
    if not value.isascii():
        raise ValueError("Invalid GIT_CONFIG_NOSYSTEM")
    value = value.lower()
    if value in {"true", "yes", "on"}:
        return True
    if value in {"false", "no", "off", ""}:
        return False
    match = _GIT_CONFIG_BOOL_NUMBER.fullmatch(value)
    if match is None:
        raise ValueError("Invalid GIT_CONFIG_NOSYSTEM")
    sign, number, unit = match.groups()
    base = 16 if number.startswith("0x") else 8 if number.startswith("0") else 10
    amount = int(sign + number, base) * _GIT_CONFIG_BOOL_UNITS[unit]
    if not -(2**31) <= amount < 2**31:
        raise ValueError("GIT_CONFIG_NOSYSTEM outside Git's integer range")
    return bool(amount)


def _usual_system_git_config() -> str | None:
    executable = git_status.executable(git_status.GIT_STATUS_ARGV[0], os.environ)
    if executable is None:
        return None
    try:
        binary = os.path.realpath(executable, strict=True)
    except OSError:
        return None
    # The canonical binary identifies UsrMerge and both aliases of a Homebrew keg.
    if sys.platform.startswith("linux"):
        return "/etc/gitconfig" if binary == "/usr/bin/git" else None
    if sys.platform == "darwin":
        brew = re.fullmatch(r"(/opt/homebrew|/usr/local)/Cellar/git/[^/]+/bin/git", binary)
        if brew is not None:
            return f"{brew[1]}/etc/gitconfig"
        if binary == "/opt/local/bin/git" and os.path.isfile(
            "/opt/local/libexec/git-core/git-subtree"
        ):
            return "/opt/local/etc/gitconfig"
    return None


def _bare_system_policy(policy: PlanPathPolicy) -> tuple[bytes | None, bool]:
    if _skip_system_git_config():
        return None, True
    override = os.environ.get("GIT_CONFIG_SYSTEM")
    if override is not None and sys.platform != "darwin":
        return _bare_config_value(override, policy), True
    default = _usual_system_git_config()
    path = default if override is None else override
    value = None if path is None else _bare_config_value(path, policy)
    # Apple Git can load a toolchain config even when GIT_CONFIG_SYSTEM is overridden.
    return (value, True) if default is not None else (None, False)


def _protected_config_parent(path: str, policy: PlanPathPolicy) -> int:
    def check(directory: int | None, name: str, info: os.stat_result) -> None:
        try:
            policy.check(directory, name, info)
        except FileNotFoundError as exc:
            raise PlanReadError(PlanRefusal.CHANGED) from exc

    # Walk one component at a time so an owned ancestor does not exclude an administrator's
    # directory. The first step retains the platform's verified root aliases.
    first, *parts = path[1:].split("/")
    directory = _directory_fd(
        f"/{first}", follow_links=False, directory_check=check, require_owner=False
    )
    try:
        for part in parts:
            child = _directory_fd(
                part,
                parent_fd=directory,
                follow_links=False,
                directory_check=check,
                require_owner=False,
            )
            os.close(directory)
            directory = child
    except BaseException:
        os.close(directory)
        raise
    return directory


def _protected_config_items(path: str, policy: PlanPathPolicy) -> tuple[git_config.ConfigItem, ...]:
    if path in {"", os.devnull}:
        return ()
    # Git normalizes system overrides differently from global overrides when links meet "..".
    if not path.startswith("/") or {"", ".", ".."}.intersection(path[1:].split("/")):
        raise PlanReadError(PlanRefusal.UNREADABLE)
    parent, name = os.path.split(path)
    try:
        directory = _protected_config_parent(parent, policy)
    except FileNotFoundError:
        return ()
    try:
        data = _read_plan_leaf_at(directory, name, _GIT_CONFIG_BYTES, require_owner=False)
    finally:
        os.close(directory)
    if data is None:
        return ()
    items = git_config.config_items(data)
    if items is None or git_config.includes_in(items, dotted=False):
        raise PlanReadError(PlanRefusal.UNREADABLE)
    return items


def _bare_config_value(path: str, policy: PlanPathPolicy) -> bytes | None:
    value = None
    for item in _protected_config_items(path, policy):
        if (item.section, item.subsection, item.key) != (b"safe", None, b"barerepository"):
            continue
        word = _BARE_CONFIG_WORD.fullmatch(item.value or b"")
        # A comment marker can end the word only after its quotes have closed.
        if word is None or word[1].count(b'"') % 2:
            raise PlanReadError(PlanRefusal.UNREADABLE)
        value = word[1].replace(b'"', b"")
        if value not in _BARE_REPOSITORY_VALUES:
            raise PlanReadError(PlanRefusal.UNREADABLE)
    return value


def _command_config_pairs() -> Iterator[tuple[str, str]]:
    count = os.environ.get("GIT_CONFIG_COUNT") or "0"
    if re.fullmatch(r"\s*[+-]?[0-9]+", count, re.ASCII) is None:
        raise ValueError("Invalid GIT_CONFIG_COUNT")
    size = int(count)
    if not 0 <= size < 2**31:
        raise ValueError("Invalid GIT_CONFIG_COUNT")
    for index in range(size):
        yield os.environ[f"GIT_CONFIG_KEY_{index}"], os.environ[f"GIT_CONFIG_VALUE_{index}"]
    parameters = os.environ.get("GIT_CONFIG_PARAMETERS", "")
    offset = 0
    while offset < len(parameters):
        pair = _GIT_CONFIG_PARAMETER.match(parameters, offset)
        if pair is None:
            raise ValueError("Invalid GIT_CONFIG_PARAMETERS")
        key = shlex.split(pair[1])[0]
        if pair[2] is None:
            key, _, value = key.partition("=")
        else:
            value = "" if pair[3] is None else shlex.split(pair[3])[0]
        yield key, value
        offset = pair.end()


def plan_bare_repository_allowed(policy: PlanPathPolicy) -> bool:
    """Whether protected Git configuration lets Work map use a discovered bare checkout."""
    try:
        value, system_known = _bare_system_policy(policy)
        user = os.environ.get("GIT_CONFIG_GLOBAL")
        if user is None:
            home = os.environ.get("HOME")
            xdg_home = os.environ.get("XDG_CONFIG_HOME") or (
                os.path.join(home or "/", ".config") if home is not None else None
            )
            if xdg_home is not None:
                value = _bare_config_value(os.path.join(xdg_home, "git/config"), policy) or value
            if home is not None:
                user = os.path.join(home or "/", ".gitconfig")
        if user is not None:
            value = _bare_config_value(user, policy) or value
        for key, setting in _command_config_pairs():
            lowered = key.lower()
            if (
                _COMMAND_CONFIG_KEY.fullmatch(key) is None
                or lowered == "include.path"
                or (lowered.startswith("includeif.") and lowered.endswith(".path"))
            ):
                return False
            if lowered == _BARE_REPOSITORY_KEY:
                value = os.fsencode(setting)
                if value not in _BARE_REPOSITORY_VALUES:
                    return False
    except (KeyError, OSError, PlanReadError, ValueError):
        return False
    # An unknown system location can only be resolved by a setting in a later scope.
    return value == b"all" or (value is None and system_known)


def _checkout_root(start: int, walked: frozenset[tuple[int, int]]) -> tuple[int, bool] | None:
    """Hold the nearest checkout boundary and record whether discovery found a bare layout.

    Each parent must be one the privacy walk to the folder admitted: a folder moved after that
    walk could otherwise climb into a private one.
    """
    current = os.dup(start)
    try:
        for _ in range(_CHECKOUT_DEPTH):
            dotgit = _present_at(current, ".git")
            if dotgit or _bare_layout(current):
                found, current = current, -1
                return found, not dotgit
            if _present_at(current, "commondir") and _present_at(current, "HEAD"):
                # Inside a linked worktree's Git directory, climbing could pick the main HEAD.
                raise PlanReadError(PlanRefusal.UNREADABLE)
            flags = os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) or 0) | os.O_NOFOLLOW
            parent = os.open("..", flags, dir_fd=current)
            identity = _identity(os.fstat(parent))
            if identity == _identity(os.fstat(current)):
                os.close(parent)
                return None
            if identity not in walked:
                os.close(parent)
                raise PlanReadError(PlanRefusal.CHANGED)
            os.close(current)
            current = parent
        raise PlanReadError(PlanRefusal.TOO_MANY)
    finally:
        if current != -1:
            os.close(current)


def plan_session_checkout(
    path: str, policy: PlanPathPolicy, bare_allowed: Callable[[], bool] | None = None
) -> PlanCheckout | None:
    """The branch a session folder's checkout is on, and for GitHub where its origin points.

    Checks the layout of the common Git directory before reading `HEAD` (a reftable repository's
    stack instead, see `_reftable_stack`), the branch's own ref and the repository's `config`
    files. Looks for an `origin` entry in its `remotes` and `branches` folders without opening
    it. Uses the same guards as a plan source: held directories, the privacy policy on every
    folder walked, no links and a byte cap. The caller runs it only for a folder whose ancestry
    was admitted. None means the checkout could not be read.
    """
    if os.name == "nt" or not os.path.isabs(path):
        return None
    if bare_allowed is None:
        bare_allowed = partial(plan_bare_repository_allowed, policy)
    try:
        return _held_checkout(os.path.realpath(path, strict=True), policy, bare_allowed)
    except (PlanReadError, NotOwnedError, OSError, UnicodeDecodeError, ValueError):
        return None


def _held_checkout(
    real: str, policy: PlanPathPolicy, bare_allowed: Callable[[], bool]
) -> PlanCheckout | None:
    walked: set[tuple[int, int]] = set()

    def check(directory: int | None, name: str, info: os.stat_result) -> None:
        policy.check(directory, name, info)
        walked.add(_identity(info))

    with contextlib.ExitStack() as held:
        folder = _directory_fd(real, follow_links=False, directory_check=check, require_owner=False)
        held.callback(os.close, folder)
        boundary = _checkout_root(folder, frozenset(walked))
        if boundary is None:
            return PlanCheckout(None)
        root, bare = boundary
        held.callback(os.close, root)
        # With both layouts, Git can fall back to the root if it refuses the .git entry.
        dual_layout = _present_at(root, ".git") if bare else _bare_layout(root)
        # A refused bare boundary cannot pass along evidence from an enclosing checkout.
        if dual_layout or (bare and not bare_allowed()):
            return None
        gitdir = root
        if not bare:
            gitdir = _plan_git_dir(root, policy, allow_bare=False)
            held.callback(os.close, gitdir)
        common = _plan_common_dir(gitdir, policy)
        held.callback(os.close, common)
        if bare and not os.path.samestat(os.fstat(root), os.fstat(common)):
            # A valid commondir does not prove the markers that stopped discovery are still here.
            _check_checkout_layout(root, policy)
        _check_checkout_layout(common, policy)
        head = _read_plan_leaf_at(gitdir, "HEAD", _GIT_HEAD_BYTES)
        if head is None:
            # Git passes over a folder with no HEAD to the checkout above it.
            return None
        branch, read = _head_branch(head)
        if read and branch is None:
            # A detached HEAD file is no evidence, so no config is read for it (SECURITY.md). A
            # reftable repository Git wrote keeps `.invalid` there, never a commit, and Git
            # ignores a HEAD file that holds one: the stack decides. Whether there is a stack is
            # one look for its folder; with one, the branch is one this read cannot place.
            return PlanCheckout(None, branch_read=not _present_at(gitdir, "reftable"))
        configs = _checkout_configs(gitdir, common, policy)
        storage = _ref_storage(None if configs is None else configs[0])
        branch, read = _stored_branch(gitdir, common, configs, storage, (branch, read), policy)
        if read and branch is None:
            return PlanCheckout(None)
        origin, absent = _checkout_origin(configs)
        return PlanCheckout(branch, origin, branch_read=read, origin_absent=absent)


def _check_checkout_layout(directory: int, policy: PlanPathPolicy) -> None:
    for name in ("objects", "refs"):
        with hold_plan_directory(name, policy, parent_fd=directory) as entry:
            # Opening a readable directory does not establish that Git can search it.
            os.stat(".", dir_fd=entry)


def _stored_branch(
    gitdir: int,
    common: int,
    configs: _Configs | None,
    storage: bytes | None,
    from_head_file: tuple[str | None, bool],
    policy: PlanPathPolicy,
) -> tuple[str | None, bool]:
    """The branch Git reports for a checkout whose HEAD file did not say it was detached.

    A reftable repository's HEAD is in its stack, and either storage's branch may itself be a
    symbolic ref, which Git follows to the branch at its end.
    """
    if storage == b"reftable":
        hash_len = _object_hash_len(None if configs is None else configs[0])
        if hash_len is None:
            return None, False
        own = _reftable_stack(gitdir, hash_len, policy)
        branch, read = _reftable_branch(None if own is None else own.head())
        if branch is not None:
            same_dir = os.path.samestat(os.fstat(gitdir), os.fstat(common))
            shared = own if same_dir else _reftable_stack(common, hash_len, policy)
            return _reftable_symref_end(branch, shared)
        return branch, read
    if storage is None:
        return None, False
    branch, read = from_head_file
    if branch is None:
        return branch, read
    if configs is None:
        hash_len = None
    elif configs[0] is None:
        # Git takes a repository with no config as SHA-1.
        hash_len = _OBJECT_HASH_LENS[b"sha1"]
    else:
        hash_len = _object_hash_len(configs[0])
    return _loose_symref_end(common, branch, hash_len, policy)


def _symref_branch(target: bytes) -> tuple[str | None, bool]:
    """The branch a symbolic ref's target names, unread for a target outside `refs/heads/`."""
    if not target.startswith(_HEADS):
        return None, False
    return _branch_name(target[len(_HEADS) :])


def _reftable_symref_end(branch: str, stack: reftable.Stack | None) -> tuple[str | None, bool]:
    """The branch Git reports when `branch` is itself a symbolic ref, followed as Git does.

    A branch no table holds, a deleted one or one holding an object is a plain branch: Git
    names it, even before it is born. Past `_BRANCH_READS` reads, or for a stack this read
    cannot place, no branch is named.
    """
    if stack is None:
        return None, False
    name = branch
    for _ in range(_BRANCH_READS):
        found = stack.ref(_HEADS + name.encode())
        if found is None:
            return None, False
        if found.target is None:
            return name, True
        following, read = _symref_branch(found.target)
        if following is None:
            return None, read
        name = following
    return None, False


def _loose_symref_end(
    common: int, branch: str, hash_len: int | None, policy: PlanPathPolicy
) -> tuple[str | None, bool]:
    """The branch Git reports when `branch` is itself a loose symbolic ref, followed as Git does.

    A branch with no loose file is a plain one (packed refs hold no symbolic ref, and a branch
    not yet born is named as it is), once `packed-refs` is absent or one Git reads (Git stops
    on one it cannot read, even for a branch it does not hold). A file that is no object name of
    the repository's length (`hash_len`, None when this read cannot tell it) or symbolic ref, one
    that cannot be read, or a chain past `_BRANCH_READS` names no branch. Git trims trailing
    whitespace, takes `ref:` and any whitespace before the target, and stops the target at a NUL.
    Reads go through the same held directories as the HEAD read, in the common directory a linked
    worktree shares.
    """
    value = None if hash_len is None else _LOOSE_OBJECTS.get(hash_len)
    try:
        name = branch
        for _ in range(_BRANCH_READS):
            data = _loose_ref(common, name, policy)
            if data is None:
                return (name, True) if _packed_refs_readable(common, hash_len) else (None, False)
            if value is not None and value.fullmatch(data):
                return name, True
            trimmed = data.rstrip(_GIT_SPACE)
            if not trimmed.startswith(b"ref:"):
                return None, False
            target = trimmed[len(b"ref:") :].lstrip(_GIT_SPACE).partition(b"\0")[0]
            following, read = _symref_branch(target)
            if following is None:
                return None, read
            name = following
    except (PlanReadError, NotOwnedError, OSError):
        return None, False
    return None, False


def _packed_refs_readable(common: int, hash_len: int | None) -> bool:
    """Whether the common directory's `packed-refs` is absent or one Git reads (`_PACKED_REFS`).

    With the repository's object name length unknown (`hash_len` None), a file that exists is
    not: Git stops on a record of the other length, and either length parses here. A link, a
    special file, a folder or a file over `_PACKED_REFS_BYTES` raises, as a loose ref does.
    """
    data = _read_plan_leaf_at(common, "packed-refs", _PACKED_REFS_BYTES)
    if data is None:
        return True
    pattern = None if hash_len is None else _PACKED_REFS.get(hash_len)
    return pattern is not None and pattern.fullmatch(data) is not None


def _loose_ref(common: int, branch: str, policy: PlanPathPolicy) -> bytes | None:
    """A branch's loose ref file under a held common directory, or None when it has none."""
    parts = ["refs", "heads", *branch.split("/")]
    folders, leaf = parts[:-1], parts[-1]
    with contextlib.ExitStack() as held:
        directory = common
        for name in folders:
            child = _plan_subdirectory(directory, name, policy)
            if child is None:
                return None
            held.callback(os.close, child)
            directory = child
        try:
            return _read_plan_leaf_at(directory, leaf, _GIT_HEAD_BYTES)
        except PlanReadError as exc:
            if exc.reason != PlanRefusal.NOT_REGULAR:
                raise
            # Git falls back to packed refs (or names an unborn branch) for a directory leaf.
            # Apply the same privacy walk as for a directory in the middle of the ref name.
            child = _plan_subdirectory(directory, leaf, policy)
            if child is None:
                raise PlanReadError(PlanRefusal.CHANGED) from None
            os.close(child)
            return None


# What a read holds for reuse: the stacks it used last, up to two of the largest stack read. A
# reply's checkouts come mostly from one or two repositories, and a linked worktree's own stack,
# which holds little more than its HEAD, is small.
_REFTABLE_KEPT_BYTES = 2 * _REFTABLE_TOTAL_BYTES
_REFTABLE_STACKS_KEPT = 64


def _reftable_stack(gitdir: int, hash_len: int, policy: PlanPathPolicy) -> reftable.Stack | None:
    """A Git directory's own reftable stack, or None if unread.

    A linked worktree keeps its HEAD in its own Git directory's stack, the main worktree in the
    common one, so either way it is `<gitdir>/reftable`. Each file goes through the same guards
    as the HEAD read, with a cap per table and on the stack; a link, a refused folder or a name
    that could leave the folder is None. The stack is kept for the rest of this read (one Plan
    reply), by the folder, its `tables.list` and every table's identity, size and times: Git
    writes a new table rather than change one.

    Git compacts a stack by writing a new table and list, then deleting the tables it replaced,
    so a table the list names can be gone by the time it is opened. Git then reloads the list and
    tries again. This reads the list again once, whether or not it changed: a second miss leaves
    the stack unread, as does a table that stays missing.
    """
    try:
        folder = _plan_subdirectory(gitdir, "reftable", policy)
        if folder is None:
            return None
        try:
            for _ in range(_REFTABLE_OPENS):
                stack, gone = _open_reftable_stack(folder, hash_len, policy)
                if not gone:
                    return stack
            return None
        finally:
            os.close(folder)
    except (PlanReadError, NotOwnedError, OSError):
        return None


# A stack is listed and opened twice at most: once, and once more if compaction removed a table
# between listing it and opening it (Git's reload).
_REFTABLE_OPENS = 2


def _open_reftable_stack(
    folder: int, hash_len: int, policy: PlanPathPolicy
) -> tuple[reftable.Stack | None, bool]:
    """One listing and opening of a held reftable folder: the stack or None, and whether Git was
    writing the stack under it, the one outcome that listing again can change.

    That is a listed table absent, a file replaced between its check and its open, or one
    rewritten while it was read. A link, a cap, a damaged stack or a refused folder is not.
    """
    try:
        return _read_reftable_stack(folder, hash_len, policy)
    except FileNotFoundError:
        return None, True
    except PlanReadError as exc:
        if exc.reason is PlanRefusal.CHANGED:
            return None, True
        raise


def _read_reftable_stack(
    folder: int, hash_len: int, policy: PlanPathPolicy
) -> tuple[reftable.Stack | None, bool]:
    listing = _read_plan_leaf_at(folder, "tables.list", _REFTABLE_LIST_BYTES)
    names = None if listing is None else reftable.table_names(listing)
    if names is None:
        return None, False
    identities = _table_identities(folder, names)
    key = (_identity(os.fstat(folder)), listing, hash_len, identities)
    kept = policy.reftable_stacks
    if key in kept:
        # The most recently used goes last, and is let go last.
        kept[key] = kept.pop(key)
        return kept[key][0], False
    tables: list[bytes] = []
    for name in names:
        data = _read_plan_leaf_at(folder, name, _REFTABLE_TABLE_BYTES)
        if data is None:
            return None, True
        if sum(map(len, tables)) + len(data) > _REFTABLE_TOTAL_BYTES:
            return None, False
        tables.append(data)
    size = sum(map(len, tables))
    while kept and (
        len(kept) >= _REFTABLE_STACKS_KEPT
        or sum(held for _, held in kept.values()) + size > _REFTABLE_KEPT_BYTES
    ):
        del kept[next(iter(kept))]
    stack = reftable.Stack.read(tables, hash_len)
    kept[key] = (stack, size)
    return stack, False


def _table_identities(folder: int, names: tuple[str, ...]) -> tuple[tuple[int, ...], ...]:
    """Each table's identity, size and times, looked at without following a link."""
    identities = []
    for name in names:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        identities.append(
            (
                info.st_dev,
                info.st_ino,
                info.st_mode,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
        )
    return tuple(identities)


def _legacy_remote(common: int, folder: str, policy: PlanPathPolicy) -> bool:
    """Whether a `remotes` or `branches` folder holds an `origin` entry, which Git still reads.

    The entry is only looked for, never read. The folder is held like every other one walked, so
    a link or anything but a plain folder raises rather than being followed.
    """
    directory = _plan_subdirectory(common, folder, policy)
    if directory is None:
        return False
    try:
        return _present_at(directory, "origin")
    finally:
        os.close(directory)


# The common config, the worktree's own config, and whether a legacy remote file names origin.
type _Configs = tuple[bytes | None, bytes | None, bool]


def _checkout_configs(gitdir: int, common: int, policy: PlanPathPolicy) -> _Configs | None:
    """A checkout's config files, or None when they could not be read."""
    try:
        config = _read_plan_leaf_at(common, "config", _GIT_CONFIG_BYTES)
        worktree = _read_plan_leaf_at(gitdir, "config.worktree", _GIT_CONFIG_BYTES)
        legacy = any(_legacy_remote(common, folder, policy) for folder in _LEGACY_REMOTES)
    except (PlanReadError, NotOwnedError, OSError):
        return None
    return config, worktree, legacy


def _checkout_origin(configs: _Configs | None) -> _Origin:
    # An unreadable config leaves the branch readable: a Linear key needs no repository.
    if configs is None or configs[0] is None or configs[2]:
        # A remote kept in a legacy file is as unknown here as one the config could not place.
        return _UNKNOWN_ORIGIN
    return _config_origin(configs[0], configs[1])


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


def _owner_directory_fd(
    path: str, *, root: str | None = None, mode: int = 0o700, create: bool = True
) -> int:
    """Anchor a configured root, then refuse every descendant directory link."""
    root = path if root is None else root
    absolute, anchor = os.path.abspath(path), os.path.abspath(root)
    if os.path.commonpath((absolute, anchor)) != anchor:
        raise OSError(errno.EPERM, "State directory is outside its configured root", path)
    fd = _directory_fd(anchor, create=create, mode=mode)
    try:
        if create and stat.S_IMODE(os.fstat(fd).st_mode) & ~mode:
            os.fchmod(fd, mode)
        relative = os.path.relpath(absolute, anchor)
        for part in () if relative == "." else relative.split(os.sep):
            try:
                child = os.open(
                    part,
                    os.O_RDONLY
                    | (getattr(os, "O_DIRECTORY", 0) or 0)
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_NONBLOCK", 0),
                    dir_fd=fd,
                )
            except FileNotFoundError:
                if not create:
                    raise
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, mode, dir_fd=fd)
                child = os.open(
                    part,
                    os.O_RDONLY
                    | (getattr(os, "O_DIRECTORY", 0) or 0)
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_NONBLOCK", 0),
                    dir_fd=fd,
                )
            os.close(fd)
            fd = child
            _check_directory(os.fstat(fd), path)
            if create and stat.S_IMODE(os.fstat(fd).st_mode) & ~mode:
                os.fchmod(fd, mode)
    except BaseException:
        os.close(fd)
        raise
    return fd


def ensure_owner_dir(path: str, mode: int = 0o700, *, root: str | None = None) -> None:
    """Resolve an owned configured root and privately create every missing parent."""
    if os.name == "nt":
        with _windows_directory(path, root=root, create=True):
            pass
        return
    fd = _owner_directory_fd(path, root=root, mode=mode)
    os.close(fd)


def open_owner_append(path: str, *, root: str | None = None) -> BinaryIO:
    """Open a private daemon log relative to its validated directory descriptor."""
    directory = os.path.dirname(path) or "."
    parent = None
    guard = contextlib.ExitStack()
    if os.name == "nt":
        directory = guard.enter_context(_windows_directory(directory, root=root, create=True))
        path = os.path.join(directory, os.path.basename(path))
    else:
        parent = _owner_directory_fd(directory, root=root)
    try:
        if os.path.islink(path):
            raise OSError(errno.ELOOP, "Refusing a log symlink", path)
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_APPEND
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        fd = (
            _windows_file_fd(path, append=True)
            if sys.platform == "win32"
            else os.open(
                path if parent is None else os.path.basename(path),
                flags,
                0o600,
                **({} if parent is None else {"dir_fd": parent}),
            )
        )
        try:
            info = os.fstat(fd)
            if (
                info.st_nlink != 1
                or not stat.S_ISREG(info.st_mode)
                or (os.name != "nt" and info.st_uid != os.getuid())
            ):
                raise OSError(errno.EPERM, "Log is not a privately owned regular file", path)  # noqa: TRY301 - close the admitted descriptor on refusal
            if os.name != "nt":
                os.fchmod(fd, 0o600)
        except BaseException:
            os.close(fd)
            raise
        return os.fdopen(fd, "ab", buffering=0)
    finally:
        guard.close()
        if parent is not None:
            os.close(parent)


def atomic_write_owner_only(
    target: str,
    content: bytes | str,
    *,
    encoding: str = "utf-8",
    sync: bool = False,
    replace: Callable[..., None] | None = None,
    root: str | None = None,
) -> None:
    """Atomically write `content` to `target` owner-only (0o600).

    Ensures the parent directory exists and is tightened to 0o700.
    The temporary file is opened with O_WRONLY | O_CREAT | O_EXCL and
    O_NOFOLLOW (where supported) with mode 0o600 and a randomized name
    beside `target`. Cleans up the temporary file on error. Existing symlinks,
    nonregular targets and foreign-owned files refuse. `sync` flushes the file
    before publication; `replace` preserves a caller's bounded sharing-violation
    retry. Directory durability remains the caller's policy.
    """
    directory = os.path.dirname(target) or "."
    parent = None
    guard = contextlib.ExitStack()
    if os.name == "nt":
        directory = guard.enter_context(_windows_directory(directory, root=root, create=True))
        target = os.path.join(directory, os.path.basename(target))
    else:
        parent = _owner_directory_fd(directory, root=root)
    tmp = f"{target}.{os.getpid()}.{secrets.token_hex(16)}.tmp"
    created = False
    file_options = {} if parent is None else {"dir_fd": parent}
    temp_name = tmp if parent is None else os.path.basename(tmp)
    target_name = target if parent is None else os.path.basename(target)
    try:
        with contextlib.suppress(FileNotFoundError):
            info = os.stat(target_name, follow_symlinks=False, **file_options)
            _check_regular(info, target)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(temp_name, flags, 0o600, **file_options)
        created = True
        with os.fdopen(fd, "wb") as handle:
            handle.write(content.encode(encoding) if isinstance(content, str) else content)
            if sync:
                handle.flush()
                os.fsync(handle.fileno())
        (replace or os.replace)(
            temp_name,
            target_name,
            **({} if parent is None else {"src_dir_fd": parent, "dst_dir_fd": parent}),
        )
    finally:
        if created:
            with contextlib.suppress(OSError):
                os.unlink(temp_name, **file_options)
        guard.close()
        if parent is not None:
            os.close(parent)


# What `held_file_lock` yields. Four answers rather than a bool and None,
# because the annotation store refuses a lock file it cannot use but falls back
# where the filesystem cannot lock at all, and the recovery pass runs in both.
LOCK_HELD = "held"
LOCK_BUSY = "busy"
LOCK_UNSUPPORTED = "unsupported"
LOCK_DENIED = "denied"
LOCK_UNCREATABLE = "uncreatable"

# The errnos with which a filesystem says it has no locks, rather than that
# this file refuses this user. ENOTSUP and EOPNOTSUPP are one value on Linux
# and two on macOS. Windows has none here: the CRT reports every `LockFile`
# failure as EACCES, which reads as busy and so refuses (not measured there).
_LOCKS_UNSUPPORTED = frozenset({errno.ENOLCK, errno.EOPNOTSUPP, errno.ENOTSUP})

# Why a lock file that does not exist could not be made: the directory cannot
# take a new file. A store beside it cannot be written then either, since its
# write is a temp file and a rename in that same directory. EMFILE and ENFILE
# are absent on purpose: they are this process running out of descriptors,
# which says nothing about the directory, so they stay a refusal.
_DIRECTORY_REFUSES = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.EROFS, errno.EACCES, errno.EPERM, errno.ENOSPC}
    | ({errno.EDQUOT} if hasattr(errno, "EDQUOT") else set())
)


@contextlib.contextmanager
def held_file_lock(
    path: str | os.PathLike[str], *, wait: float, root: str | None = None
) -> Iterator[str]:
    """Hold an OS lock on `path` for the block, waiting at most `wait` seconds.

    A supplied root anchors the open below strict state-directory admission.
    Yields `LOCK_HELD` while held, `LOCK_BUSY` when another holder kept it past
    the wait, `LOCK_UNSUPPORTED` when the filesystem reports it cannot lock,
    `LOCK_UNCREATABLE` when there is no lock file and its directory refuses a
    new one, and `LOCK_DENIED` when the file cannot be opened or locked for any
    other reason: a lock file left mode 000, one another user owns, a sharing
    violation. The caller decides what each means. An OS lock dies with its
    process, so a holder that crashed leaves nothing stale behind.

    Moved here from `reading_jobs`' recovery pass so the annotation store takes
    the same lock rather than a third mechanism (DRC-4661). `flock` on POSIX,
    one byte of `msvcrt.locking` on Windows. Locally each belongs to the open
    handle, so two opens in one process conflict. Where `flock` is emulated
    with POSIX locks, as Linux NFS clients do, the lock belongs to the process:
    a second open in it succeeds, and any close releases it. A caller with
    threads must let only one of them hold this at a time.
    """
    try:
        with contextlib.ExitStack() as guard:
            parent = None
            if root is not None:
                path = os.path.abspath(path)
                if os.name == "nt":
                    directory = guard.enter_context(
                        _windows_directory(os.path.dirname(path), root=root, create=True)
                    )
                    path = os.path.join(directory, os.path.basename(path))
                else:
                    parent = _owner_directory_fd(os.path.dirname(path), root=root)
                    guard.callback(os.close, parent)
            if os.path.islink(path):
                raise OSError(errno.ELOOP, "Refusing a symlink", path)  # noqa: TRY301
            flags = (
                os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            )
            fd = os.open(
                path if parent is None else os.path.basename(path),
                flags,
                0o600,
                **({} if parent is None else {"dir_fd": parent}),
            )
        try:
            _check_regular(os.fstat(fd), os.fspath(path))
            os.fchmod(fd, 0o600) if os.name != "nt" else None
        except BaseException:
            os.close(fd)
            raise
    except OSError as exc:
        if exc.errno in _LOCKS_UNSUPPORTED:
            yield LOCK_UNSUPPORTED
        elif exc.errno in _DIRECTORY_REFUSES and not os.path.lexists(path):
            yield LOCK_UNCREATABLE
        else:
            yield LOCK_DENIED
        return
    try:
        held = _lock_fd(fd, wait)
        try:
            yield held
        finally:
            if held == LOCK_HELD:
                _unlock_fd(fd)
    finally:
        os.close(fd)


def _lock_fd(fd: int, wait: float) -> str:
    """Lock `fd`, waiting a bounded time. One of `held_file_lock`'s answers."""
    deadline = time.monotonic() + wait
    while True:
        try:
            _try_lock(fd)
        except _LOCK_BUSY:
            if time.monotonic() >= deadline:
                return LOCK_BUSY
            time.sleep(0.05)
        except OSError as exc:
            return LOCK_UNSUPPORTED if exc.errno in _LOCKS_UNSUPPORTED else LOCK_DENIED
        else:
            return LOCK_HELD


def _unlock_fd(fd: int) -> None:
    with contextlib.suppress(OSError):
        _release_lock(fd)
