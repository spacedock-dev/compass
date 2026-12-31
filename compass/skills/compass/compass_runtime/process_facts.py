"""Read-only facts about a process another program started: is it there, and since when.

A leaf, so a collector can ask without importing `lifecycle` or `terminal_monitor`, which sit
above it. Every answer has an "unknown" that must not be read as "gone".
"""

from __future__ import annotations

import ctypes
import errno
import os
import subprocess
import sys
from datetime import datetime


def process_exists(pid: int) -> bool | None:  # noqa: PLR0911
    """Independent read-only death proof; unexpected probe failures are unknown."""
    if type(pid) is not int or pid <= 0:
        return None
    if sys.platform == "win32":
        # Windows os.kill(pid, 0) may terminate the process: use only waitable
        # native handles. Missing/inaccessible handles supply no absence proof.
        try:
            kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel.WaitForSingleObject.restype = ctypes.c_uint32
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel.CloseHandle.restype = ctypes.c_int
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE, no mutation rights.
            if not handle:
                return None
            try:
                waited = kernel.WaitForSingleObject(handle, 0)
            finally:
                closed = kernel.CloseHandle(handle)
        except (OSError, AttributeError, TypeError, ValueError, OverflowError):
            return None
        else:
            if not closed:
                return None
            return False if waited == 0 else True if waited == 0x102 else None
    try:
        os.kill(pid, 0)
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        return True if exc.errno == errno.EPERM else None
    except (ValueError, OverflowError):
        return None
    return True


def process_identity(pid: int) -> tuple[int, str, str] | None:
    if os.name == "nt":
        return None
    try:
        result = subprocess.run(  # noqa: S603
            ["/bin/ps", "-ww", "-o", "ppid=,lstart=,comm=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
        parts = result.stdout.strip().split()
        if result.returncode or len(parts) < 7:
            return None
        # On macOS comm is truncated when followed by another column, even with -ww.
        # Keep it last so an installed executable's full path survives.
        return int(parts[0]), " ".join(parts[6:]), " ".join(parts[1:6])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def running(pid: int) -> tuple[str, float] | None:
    """The live process `pid`'s command and its start to the second, or None when unreadable."""
    identity = process_identity(pid)
    if identity is None:
        return None
    try:
        # `ps` prints local time. In the hour a clock change repeats, a naive value is read as the
        # first pass, so the answer can be an hour early and never late.
        started = datetime.strptime(identity[2], "%a %b %d %H:%M:%S %Y").astimezone()
        return identity[1], started.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
