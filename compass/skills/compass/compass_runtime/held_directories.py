"""Open a path one held directory at a time, with links bounded and owners checked."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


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


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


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
