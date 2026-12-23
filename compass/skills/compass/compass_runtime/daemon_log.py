"""The daemon's own log: its writer, its size bound, its lock and reading its tail."""

from __future__ import annotations

import atexit
import contextlib
import functools
import os
import queue
import stat
import subprocess
import sys
import threading
from typing import TYPE_CHECKING, Any, BinaryIO

from compass_runtime import io as runtime_io
from compass_runtime import terminal_client, terminal_sessions
from compass_runtime.redaction import rows

if sys.platform == "win32":
    import msvcrt

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class StateOwnershipError(OSError):
    """A recorded dashboard cannot safely be replaced from this environment."""


def _unraisable_exception(previous: Callable[[Any], None], args: Any) -> None:
    # Python prints the original object and traceback if the hook raises.
    # Neither can travel to the previous hook, even with a masked message.
    message = "Compass: exception details unavailable"
    try:
        message = runtime_io.daemon_report(args.exc_type, args.exc_value, args.exc_traceback)
        safe = type(args)((Exception, Exception(message), None, "Exception ignored", None))
        if previous is not sys.__unraisablehook__:
            # An installed hook can collect reports without printing them.
            with contextlib.suppress(BaseException):
                previous(safe)
        sys.__unraisablehook__(safe)
    except BaseException:  # noqa: BLE001 - Python's raw fallback must never run
        with contextlib.suppress(BaseException):
            print("Exception ignored:", message, file=sys.stderr, flush=True)


def _worker_exception(args: threading.ExceptHookArgs) -> None:
    if args.exc_type is not SystemExit and args.exc_value is not None:
        runtime_io.daemon_exception(args.exc_type, args.exc_value, args.exc_traceback)


_daemon_log: os.stat_result | None = None


def _confirm_log(path: str) -> None:
    # Forget can finish between redirection and publication. While holding
    # the folder lock, reconnect before announcing a now-unlinked writer.
    if _daemon_log is not None:
        with contextlib.suppress(FileNotFoundError):
            if os.path.samestat(_daemon_log, os.lstat(path)):
                return
        daemon_redirect_stdio(path)


_LOG_LIMIT = 1 << 20
_LINE_LIMIT = runtime_io.DAEMON_LINE_BYTES


@contextlib.contextmanager
def _log_lock(handle: BinaryIO) -> Iterator[None]:
    fd = handle.fileno()
    if runtime_io._lock_fd(fd, 1.0) != runtime_io.LOCK_HELD:  # noqa: SLF001
        raise StateOwnershipError("Compass: could not acquire the daemon log lock.")
    try:
        yield
    finally:
        runtime_io._unlock_fd(fd)  # noqa: SLF001


def _append_log(handle: BinaryIO, line: bytes) -> None:
    fd = handle.fileno()
    if os.fstat(fd).st_size + len(line) > _LOG_LIMIT:
        os.ftruncate(fd, 0)
    if line:
        os.lseek(fd, 0, os.SEEK_END)  # Windows byte-range locks seek to byte zero.
        handle.write(line)


def drain_log(ready: int) -> int:
    """Announce the lock over the control pipe, then drain into the validated log."""
    if sys.platform == "win32":
        ready = msvcrt.open_osfhandle(ready, os.O_WRONLY | os.O_BINARY)
    if (
        ready <= 2
        or not stat.S_ISFIFO(os.fstat(ready).st_mode)
        or not stat.S_ISFIFO(os.fstat(0).st_mode)
    ):
        return 1
    info = os.fstat(1)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or (os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077))
    ):
        return 1
    stream = sys.stdin.buffer
    with os.fdopen(1, "ab", buffering=0, closefd=False) as handle, _log_lock(handle):
        os.write(ready, b"1")
        os.close(ready)
        while line := stream.readline(_LINE_LIMIT + 1):
            if len(line) > _LINE_LIMIT:
                while line and not line.endswith(b"\n"):
                    line = stream.readline(_LINE_LIMIT)
                line = b"Compass: oversized diagnostic omitted\n"
            # Keep draining on disk failure so the board cannot block.
            with contextlib.suppress(OSError):
                _append_log(handle, line)
    return 0


def _start_log_writer(handle: BinaryIO) -> subprocess.Popen[bytes]:
    # Refuse unsupported locks in the launcher too. Only the writer holds
    # the lock from its readiness byte through the last buffered write.
    with _log_lock(handle):
        _append_log(handle, b"")
    # Imports and sitecustomize can write arbitrary stderr before the
    # writer takes the lock. Only the control pipe can announce readiness.
    reader, writer = os.pipe()
    try:
        control = writer
        startupinfo = None
        if sys.platform == "win32":
            # Windows inherits an OS handle, not the CRT descriptor.
            control = msvcrt.get_osfhandle(writer)
            os.set_handle_inheritable(control, True)
            startupinfo = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [control]})
        worker = subprocess.Popen(  # noqa: S603 - this installation's launcher
            terminal_client.launch_argv(),
            stdin=subprocess.PIPE,
            stdout=handle,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "_COMPASS_DAEMON_CHILD": f"writer:{control}"},
            close_fds=True,
            pass_fds=() if sys.platform == "win32" else (writer,),
            startupinfo=startupinfo,
            start_new_session=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except BaseException:
        os.close(reader)
        raise
    finally:
        os.close(writer)
    if worker.stdin is None:  # pragma: no cover - PIPE contract
        os.close(reader)
        raise StateOwnershipError("Compass: missing daemon writer pipe.")
    ready: queue.Queue[bytes] = queue.Queue()

    def wait_ready() -> None:
        try:
            ready.put(os.read(reader, 1))
        finally:
            os.close(reader)

    threading.Thread(target=wait_ready, daemon=True).start()
    with contextlib.suppress(queue.Empty):
        if ready.get(timeout=5) == b"1":
            return worker
    worker.stdin.close()
    worker.kill()
    worker.wait(timeout=2)
    raise StateOwnershipError("Compass: could not start the daemon writer or acquire the log lock.")


def _finish_log(worker: subprocess.Popen[bytes]) -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.flush()
    # Release both pipe writers before waiting for EOF. A descendant that
    # inherited a descriptor must not keep a stopped board alive.
    for fd in (1, 2):
        with contextlib.suppress(OSError):
            os.dup2(0, fd)
    with contextlib.suppress(subprocess.TimeoutExpired):
        worker.wait(timeout=2)


def daemon_redirect_stdio(log_file: str) -> None:
    """One bounded writer for Python prints, native output and error hooks."""
    sys.excepthook = runtime_io.daemon_exception
    threading.excepthook = _worker_exception
    sys.unraisablehook = functools.partial(_unraisable_exception, sys.unraisablehook)
    sys.stdout.flush()
    sys.stderr.flush()
    with open(os.devnull, "rb") as devnull:
        os.dup2(devnull.fileno(), 0)
    global _daemon_log  # noqa: PLW0603 - stdio belongs to this process
    with runtime_io.open_owner_append(log_file) as handle:
        worker = _start_log_writer(handle)
        _daemon_log = os.fstat(handle.fileno())
    atexit.register(_finish_log, worker)
    if worker.stdin is None:  # pragma: no cover - PIPE contract
        raise StateOwnershipError("Compass: missing daemon writer pipe.")
    # Changing the encoding can seek a stream originally backed by a
    # regular file. Do that before replacing its descriptor with a pipe.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(Exception):
                reconfigure(encoding="utf-8", newline="\n", line_buffering=True)
    with worker.stdin as pipe:
        writer = pipe.fileno()
        os.dup2(writer, 1)
        os.dup2(writer, 2)


def log_tail(log_file: str, limit: int = 2000) -> str:
    """The end of the daemon log — the only account of a failure the parent
    could not watch happen."""
    try:
        with runtime_io._open_binary(log_file) as handle:  # noqa: SLF001
            data = handle.read(_LOG_LIMIT + 1)
            if len(data) > _LOG_LIMIT:
                return "(oversized legacy log omitted)"
    except OSError:
        return f"(could not read {terminal_sessions.printable(log_file)})"
    # Older logs can predate the exception hooks. A tail cut can lose the cue.
    clean = rows.redact_secrets(data.decode("utf-8", "replace"))
    return terminal_sessions.printable_text(clean)[-limit:].strip() or (
        f"({terminal_sessions.printable(log_file)} is empty)"
    )
