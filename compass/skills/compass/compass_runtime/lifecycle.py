"""Process lifecycle: the state file, port probes, stop, and daemon detach."""

from __future__ import annotations

import argparse
import atexit
import contextlib
import ctypes
import errno
import functools
import hashlib
import http.client
import json
import math
import os
import queue
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, BinaryIO

from compass_runtime import config as runtime_config
from compass_runtime import (
    http_api,
    reading_jobs,
    reading_long_recovery,
    summary_jobs,
    supervise,
    terminal_client,
    terminal_sessions,
    update_check,
)
from compass_runtime import interaction_prototype as runtime_interaction
from compass_runtime import io as runtime_io
from compass_runtime.redaction import rows

if sys.platform == "win32":
    import msvcrt

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState

_FORK: Callable[[], int] | None = getattr(os, "fork", None)
_SETSID: Callable[[], int] | None = getattr(os, "setsid", None)


def tcp_port(value: str) -> int:
    """An argparse type for a real TCP port, rather than any Python integer."""
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer from 1 to 65535") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("must be from 1 to 65535")
    return port


def compass_home(config: RuntimeConfig) -> str:
    """Where the state file and the daemon log live.

    One layout on every platform. Platform-correct runtime directories
    (XDG_RUNTIME_DIR, %LOCALAPPDATA%) would be three code paths and three ways
    for --status to look somewhere the server never wrote. A nonblank
    COMPASS_HOME is authoritative, which is the rule the harness store
    variables in STORE_ENV_VARS already follow, and ``build_runtime_config``
    has already applied it — so this reads the frozen value rather than the
    environment a second time.

    ``state_home``, not ``str(state_dir)``: round-tripping an override through a
    native Path rewrites its separators on Windows, which changes the string
    --status prints and breaks the dirname contract callers rely on.
    """
    return config.state_home


def state_path(config: RuntimeConfig, port: int) -> str:
    return os.path.join(compass_home(config), f"compass-{port}.json")


def log_path(config: RuntimeConfig, port: int) -> str:
    return os.path.join(compass_home(config), f"compass-{port}.log")


def ensure_compass_home(config: RuntimeConfig) -> str:
    """Create the state directory, owner-only, and return it.

    0o700 because the log carries tracebacks with local paths in them. The mode
    is tightened if the directory already exists with looser permissions. The
    mode is advisory, and Windows ignores it.
    """
    home = compass_home(config)
    runtime_io.ensure_owner_dir(home, mode=0o700, root=str(config.state_home))
    return home


class StateOwnershipError(OSError):
    """A recorded dashboard cannot safely be replaced from this environment."""


@contextlib.contextmanager
def state_folder_lock(config: RuntimeConfig) -> Iterator[None]:
    """Exclude cleanup and state publication in this folder, without stale holders."""
    try:
        ensure_compass_home(config)
    except OSError as exc:
        raise StateOwnershipError(
            f"Compass: cannot prepare lifecycle lock: {runtime_io.value(exc)}"
        ) from exc
    # Stable across every port and never unlinked: replacing a lock inode would
    # admit a second holder. Take this before the per-port publication lock.
    path = os.path.join(compass_home(config), "compass-lifecycle.lock")
    with runtime_io.held_file_lock(path, wait=0) as held:
        if held != runtime_io.LOCK_HELD:
            raise StateOwnershipError(
                f"Compass: could not take lifecycle lock {runtime_io.value(path)} ({held}); "
                "cleanup or dashboard startup may be in progress. Retry after it finishes."
            )
        yield


def origin_path(config: RuntimeConfig, port: int) -> str:
    return state_path(config, port) + ".origin"


def _identity_text(path: str) -> str:
    # Linux system identity is root-owned, so the user-owned harness/state
    # openers cannot admit it. Never let these fixed OS paths admit a FIFO or link.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.getuid()):
            raise OSError("System identity is not an owned regular file")
        raw = handle.read(1025)
    return raw.decode("ascii").strip() if len(raw) <= 1024 else ""


def _sysctl_text(name: bytes) -> str:
    libc = ctypes.CDLL(None)
    size = ctypes.c_size_t(256)
    value = ctypes.create_string_buffer(size.value)
    if libc.sysctlbyname(name, value, ctypes.byref(size), None, 0) != 0:
        raise OSError("System identity unavailable")
    return value.value.decode("ascii")


def environment_identity() -> dict[str, str] | None:
    """Machine, boot and visible namespaces; unavailable evidence is never sameness."""
    try:
        network = process = ""
        if sys.platform.startswith("linux"):
            machine = _identity_text("/etc/machine-id")
            boot = _identity_text("/proc/sys/kernel/random/boot_id")
            network = os.readlink("/proc/self/ns/net")
            process = os.readlink("/proc/self/ns/pid")
            if not network or not process:
                return None
        elif sys.platform == "darwin":
            machine = _sysctl_text(b"kern.uuid")
            boot = _sysctl_text(b"kern.bootsessionuuid")
        elif sys.platform == "win32":
            import winreg  # noqa: PLC0415 - Windows machine identity, no process launch

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography"
            ) as key:
                machine = str(winreg.QueryValueEx(key, "MachineGuid")[0])
            # SystemBootEnvironmentInformation starts with the boot's GUID.
            value = ctypes.create_string_buffer(32)
            ntdll = ctypes.WinDLL("ntdll")  # type: ignore[attr-defined]
            if ntdll.NtQuerySystemInformation(90, value, len(value), None) != 0:
                return None
            boot = value.raw[:16].hex()
        else:
            return None
        if not machine or not boot:
            return None
        return {
            "machine": hashlib.sha256((sys.platform + ":" + machine).encode()).hexdigest(),
            "boot": boot,
            "network": network,
            "process": process,
        }
    except (OSError, AttributeError, ValueError, UnicodeError):
        return None


def boot_started() -> float | None:
    """Measured wall-clock boot start; unavailable timing cannot authorize reboot cleanup."""
    try:
        if sys.platform.startswith("linux"):
            started = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
        elif sys.platform == "darwin":
            # kern.boottime is a timeval, not the textual UUID sysctl returns.
            value = (ctypes.c_long * 2)()
            size = ctypes.c_size_t(ctypes.sizeof(value))
            if (
                ctypes.CDLL(None).sysctlbyname(b"kern.boottime", value, ctypes.byref(size), None, 0)
                != 0
            ):
                return None
            started = value[0] + value[1] / 1_000_000
        elif sys.platform == "win32":
            kernel = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
            kernel.GetTickCount64.restype = ctypes.c_uint64
            started = time.time() - kernel.GetTickCount64() / 1000
        else:
            return None
    except (OSError, AttributeError, ValueError, OverflowError):
        return None
    return started if math.isfinite(started) and started > 0 else None


def _read_record(config: RuntimeConfig, path: str) -> dict[str, Any] | None:
    try:
        with os.fdopen(runtime_io.open_regular(path, root=config.state_home), "rb") as handle:
            raw = handle.read(config.state_read_cap_bytes + 1)
        data = json.loads(raw) if len(raw) <= config.state_read_cap_bytes else None
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _state_process_exists(pid: int) -> bool | None:
    if sys.platform == "win32":
        return _windows_state_process_exists(pid)
    return _recovery_process_exists(pid)


def _windows_state_process_exists(pid: int) -> bool | None:
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        return None
    # A Windows crash normally leaves no waitable process handle. Only error 87
    # proves that pid absent; access denial and resource failure are not death.
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.restype = ctypes.c_int
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            error = ctypes.get_last_error()  # type: ignore[attr-defined]
            return False if error == 87 else True if error == 5 else None
        try:
            waited = kernel.WaitForSingleObject(handle, 0)
        finally:
            closed = kernel.CloseHandle(handle)
        if not closed:
            return None
    except (OSError, AttributeError, TypeError, ValueError, OverflowError):
        return None
    else:
        return False if waited == 0 else True if waited == 0x102 else None


def state_gone(
    config: RuntimeConfig,
    port: int,
    state: dict[str, Any] | None,
    *,
    allow_reboot: bool = True,
) -> bool:
    """Prove the writer gone before applying local pid absence to shared state."""
    origin = _read_record(config, origin_path(config, port))
    if state is None or origin is None:
        return False
    pid, started = state.get("pid"), state.get("started")
    if (
        type(pid) is not int
        or pid <= 0
        or type(state.get("port")) is not int
        or state.get("port") != port
        or isinstance(started, bool)
        or not isinstance(started, int | float)
        or abs(started) > sys.float_info.max
        or not math.isfinite(started)
        or type(origin.get("pid")) is not int
        or type(origin.get("port")) is not int
        or isinstance(origin.get("started"), bool)
        or not isinstance(origin.get("started"), int | float)
    ):
        return False
    if any(origin.get(key) != state.get(key) for key in ("pid", "started", "port")):
        return False
    here, there = environment_identity(), origin.get("environment")
    if (
        here is None
        or not isinstance(there, dict)
        or set(there) != {"machine", "boot", "network", "process"}
        or any(not isinstance(value, str) for value in there.values())
        or not there["machine"]
        or not there["boot"]
        or here["machine"] != there["machine"]
    ):
        return False
    if here["boot"] != there["boot"]:
        if not allow_reboot:
            return False
        # Machine IDs are assumed unique. Clones sharing one ID and state folder
        # are treated as one machine, the stated limit of automatic reboot recovery.
        boot_start = boot_started()
        return boot_start is not None and started < boot_start
    return here == there and _state_process_exists(pid) is False


def forget_logs(config: RuntimeConfig) -> bool:
    """Called only after folder-wide refusal checks under the publication lock."""
    home = compass_home(config)
    ok = True
    try:
        with contextlib.ExitStack() as stack:
            parent = None
            if os.name == "nt":
                home = stack.enter_context(
                    runtime_io._windows_directory(home, root=home, create=False)  # noqa: SLF001
                )
            else:
                parent = runtime_io._owner_directory_fd(home, create=False)  # noqa: SLF001
                stack.callback(os.close, parent)
            for name in os.listdir(home if parent is None else parent):
                match = re.fullmatch(r"compass-([1-9][0-9]{0,4})\.log", name)
                if not match or int(match[1]) > 65535:
                    continue
                path = os.path.join(home, name) if parent is None else name
                try:
                    info = os.stat(path, dir_fd=parent, follow_symlinks=False)
                    runtime_io._check_regular(info, path)  # noqa: SLF001
                    if info.st_nlink != 1:
                        ok = False
                        continue
                    os.unlink(path, dir_fd=parent)
                except OSError:
                    ok = False
    except OSError:
        return False
    return ok


def forget_refusal(config: RuntimeConfig) -> str | None:
    """Require proof that every recorded writer is gone before deleting shared stores."""
    try:
        names = os.listdir(compass_home(config))
    except FileNotFoundError:
        return None
    except OSError:
        return (
            f"Compass: cannot inspect {runtime_io.value(config.state_home)}; nothing was changed. "
            "Stop every dashboard sharing that folder where it runs, then retry --forget."
        )
    for name in sorted(names):
        if not (name.startswith("compass-") and name.endswith(".json")):
            continue
        number = name[len("compass-") : -len(".json")]
        if not (number.isascii() and number.isdecimal()):
            continue
        target = os.path.join(compass_home(config), name)
        port = int(number) if len(number) <= 5 else 0
        # Even reboot cleanup's unique-machine-ID assumption is too weak for
        # deletion of shared stores: another namespace's pid is never local proof.
        if (
            name == f"compass-{port}.json"
            and 1 <= port <= 65535
            and state_gone(config, port, read_state(config, port), allow_reboot=False)
        ):
            continue
        stop = f"--stop --port {port}" if 1 <= port <= 65535 else "--stop"
        return (
            f"Compass: {runtime_io.value(target)} may belong to a dashboard "
            "this command cannot reach; "
            f"nothing was changed. Run {stop} in the environment where that dashboard "
            "runs, or press Ctrl+C in its foreground terminal, before retrying --forget. "
            "If it has already stopped, verify it is gone there before removing only "
            "that state file and its matching .origin file."
        )
    return None


def legacy_state(config: RuntimeConfig, port: int, state: dict[str, Any] | None) -> bool:
    """Only pre-origin payloads retain the old per-operation cleanup rules."""
    return (
        state is not None
        and "state_format" not in state
        and not os.path.lexists(origin_path(config, port))
    )


def start_refusal(config: RuntimeConfig, port: int) -> str | None:
    target = state_path(config, port)
    if not os.path.lexists(target):
        return None
    with runtime_io.held_file_lock(target + ".lock", wait=0) as held:
        if held != runtime_io.LOCK_HELD:
            return f"Compass: could not lock {runtime_io.value(target)}; state left alone."
        return _start_refusal(config, port)


def _start_refusal(config: RuntimeConfig, port: int) -> str | None:
    """Called only with the publication lock held, including the final serving-process check."""
    if not os.path.lexists(state_path(config, port)):
        return None
    state = read_state(config, port)
    kind, _ = probe_port(port)
    if kind == "compass":
        return (
            f"Compass: port {port} is already in use by Compass at "
            f"http://127.0.0.1:{port}/; state left alone."
        )
    if kind == "blocked":
        return terminal_client.sentence("loopback_blocked")
    if kind in ("foreign", "busy"):
        return render_status({"state": kind, "port": port})
    if legacy_state(config, port, state) or state_gone(config, port, state):
        return None
    return terminal_client.unreachable_dashboard(
        config.state_home, (port,), state_file=state_path(config, port)
    )


def write_state(
    config: RuntimeConfig,
    port: int,
    *,
    started: float,
    capabilities: dict[str, str] | None = None,
    diagnostic_sink: Callable[[str], None] = print,
) -> bool:
    """Record this process as the instance serving `port`.

    Written by every instance that binds, daemon or foreground: --status and
    --stop are worth having either way, and a file that exists only sometimes
    is a file whose absence tells you nothing.

    Written through a temp file and os.replace so a reader mid-write sees the
    old file or the new one, never half of one. Returns whether this process
    published the state, even if the separate origin write failed, so its clean
    exit can still remove its own record.

    `capabilities` is how an adapter learns its event-ingress token. This file is
    the only place it is published, and it is chmodded to owner-only for that
    reason: the token is what stands between a local process and the ability to
    forge lifecycle state. The mode is advisory, exactly as
    `ensure_compass_home`'s is, and Windows ignores it, so `SECURITY.md` records
    what that does and does not buy rather than implying isolation.
    """
    payload: dict[str, Any] = {
        "state_format": 1,
        "pid": os.getpid(),
        "port": port,
        "started": started,
        "version": config.release_version,
        "log": log_path(config, port),
        "python": sys.executable,
        "irreversible_enabled": bool(capabilities) and config.irreversible_enabled,
    }
    if capabilities:
        payload["capabilities"] = capabilities
    target = state_path(config, port)
    published = False
    try:
        ensure_compass_home(config)
        with (
            state_folder_lock(config),
            runtime_io.held_file_lock(target + ".lock", wait=0) as held,
        ):
            if held != runtime_io.LOCK_HELD:
                raise StateOwnershipError(  # noqa: TRY301 - refusal must escape the recoverable write error path
                    f"Compass: could not lock {runtime_io.value(target)}; state left alone."
                )
            if refusal := _start_refusal(config, port):
                raise StateOwnershipError(refusal)  # noqa: TRY301 - refusal must escape the recoverable write error path
            _confirm_log(log_path(config, port))
            runtime_io.atomic_write_owner_only(target, json.dumps(payload), root=config.state_home)
            published = True
            origin = {key: payload[key] for key in ("pid", "started", "port")}
            origin["environment"] = environment_identity()
            runtime_io.atomic_write_owner_only(
                origin_path(config, port), json.dumps(origin), root=config.state_home
            )
    except StateOwnershipError:
        raise
    except OSError as exc:
        if not published:
            raise StateOwnershipError(
                f"Compass: cannot publish dashboard state in {runtime_io.value(config.state_home)} "
                f"({type(exc).__name__}: {runtime_io.value(exc)}); refusing to serve."
            ) from exc
        runtime_io.diag(
            f"Compass: could not write origin for {runtime_io.value(target)} "
            f"({type(exc).__name__}: {runtime_io.value(exc)}); "
            "the published state still blocks --forget; crash recovery may require verification",
            diagnostic_sink,
        )
        return published
    else:
        return True


def read_state(config: RuntimeConfig, port: int) -> dict[str, Any] | None:
    """The recorded state for `port`, or None if there is none to trust.

    Read to a cap and with RecursionError caught, because "none to trust" has to
    include a corrupt file and not just a missing one. The payload write_state
    produces is a few hundred bytes; deeply nested JSON blows the recursion
    limit rather than raising ValueError, which tracebacked straight out of
    --status and --stop. do_POST already catches RecursionError for the same
    reason on the same parser.
    """
    return _read_record(config, state_path(config, port))


def remove_state(
    config: RuntimeConfig,
    port: int,
    *,
    owner_started: float | None = None,
    legacy_stop: bool = False,
) -> bool:
    """Remove a proven dead writer's record or this process's exact record; report success."""
    target = state_path(config, port)
    with runtime_io.held_file_lock(target + ".lock", wait=0) as held:
        if held != runtime_io.LOCK_HELD:
            return False
        state = read_state(config, port)
        own = (
            owner_started is not None
            and state is not None
            and state.get("pid") == os.getpid()
            and state.get("started") == owner_started
        )
        legacy = legacy_state(config, port, state)
        pid = (state or {}).get("pid")
        legacy_dead = legacy and (
            legacy_stop or not (isinstance(pid, int) and pid > 0 and pid_exists(pid))
        )
        if not own and not legacy_dead and not state_gone(config, port, state):
            return False
        if not own:
            kind, _ = probe_port(port, timeout=0.1)
            if kind != "closed" or not port_released(config, port):
                return False
        if not runtime_config.remove_state_file(target):
            return False
        runtime_config.remove_state_file(origin_path(config, port))
        return True


def probe_port(
    port: int, timeout: float = terminal_client.HEALTH_TIMEOUT_SEC
) -> tuple[str, dict[str, Any] | None]:
    """What is listening on `port`, or whether permissions blocked the probe.

    Returns ("compass", health), or ("foreign" | "closed" | "blocked" | "busy", None).
    "busy" is a dashboard at its connection cap for the whole timeout: it refused before
    reading the request, so it is not evidence of another program on the port.

    The distinction is the entire point of this function. "Something is
    listening" reading as "Compass is running" is how a stop command ends up
    aimed at an unrelated local server.
    """
    from compass_runtime.loopback_transport import Busy, exchange  # noqa: PLC0415

    try:
        status, body = exchange(
            "GET", port, "/api/health", timeout=timeout, cap=4096, wait_when_busy=True
        )
        if status != 200 or len(body) > 4096:
            return ("foreign", None)
        data = json.loads(body)
    except Busy:
        return ("busy", None)
    except (OSError, http.client.HTTPException) as exc:
        if terminal_client.permission_denied(exc):
            return ("blocked", None)
        return ("closed", None)
    except (ValueError, RecursionError):
        return ("foreign", None)  # answered 200 with something that is not JSON
    if not isinstance(data, dict):
        return ("foreign", None)
    pid = data.get("pid")
    reported_port = data.get("port")
    started = data.get("started")
    if (
        data.get("ok") is not True
        or not isinstance(pid, int)
        or isinstance(pid, bool)
        or pid <= 0
        or not isinstance(reported_port, int)
        or isinstance(reported_port, bool)
        or reported_port != port
        or not isinstance(started, int | float)
        or isinstance(started, bool)
        or not math.isfinite(started)
    ):
        return ("foreign", None)
    return ("compass", data)


def port_released(config: RuntimeConfig, port: int) -> bool:
    """Whether a new listener could take `port` — the question --stop's caller
    actually has, since what follows a stop is usually a start.

    By binding, because binding is the question. Tried and rejected: a TCP
    connect probe. Connecting to a listening socket that nothing is accepting
    from still completes, so it cannot see the window between `serve_forever()`
    returning and `server_close()` running — and worse, each probe leaves an
    unaccepted connection in the backlog, so after `request_queue_size` of them
    the probe starts reporting "gone" for a port that is still bound. Same
    reuse semantics as the real listener, so this answers for that listener and
    not for a hypothetical one with different options.
    """
    windows = config.os_name == "nt"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if http_api.reuse_address_allowed(config.os_name):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            # Windows-only, and the same option CompassHTTPServer.server_bind
            # sets. Without it the probe is more permissive than the listener it
            # answers for: a foreign socket holding the port with SO_REUSEADDR
            # admits a plain bind but not an exclusive one, so the probe would
            # report a port released that the real listener cannot take.
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None and not http_api.reuse_address_allowed(config.os_name):
                sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            sock.bind(("127.0.0.1", port))
    except OSError as exc:
        # Only "the address is in use" is evidence the port is held. EACCES on a
        # privileged port, or an exhausted fd table, says nothing about use —
        # and answering False there made --stop sit out its entire timeout and
        # then report an instance still listening when it had already stopped.
        # Where a bind cannot answer the question, say so by answering True: the
        # caller is deciding whether to keep waiting, not whether to trust it.
        winerror = getattr(exc, "winerror", None)
        if exc.errno == errno.EADDRINUSE or winerror == 10048:  # WSAEADDRINUSE
            return False
        # On Windows an in-use port also reports EACCES once SO_EXCLUSIVEADDRUSE
        # is in play — the same ambiguity bind_error_message already names.
        return not (windows and (exc.errno == errno.EACCES or winerror == 10013))
    return True


def await_release(config: RuntimeConfig, port: int, timeout: float | None = None) -> bool:
    """Wait for `port` to become bindable. Returns whether it did.

    Always probes at least once, so a zero timeout still answers.

    The default is read here rather than bound in the signature: a default
    evaluated at import cannot be patched, so a caller lowering the release
    timeout — every test that does — silently waited the full five seconds
    anyway.
    """
    limit = config.stop_release_timeout_sec if timeout is None else timeout
    deadline = time.monotonic() + limit
    while True:
        if port_released(config, port):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def pid_exists(pid: int) -> bool:
    """Whether `pid` names a currently running process."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            windll = getattr(ctypes, "windll", None)
            if windll is not None:
                synchronize = 0x00100000
                process_query_limited_information = 0x1000
                handle = windll.kernel32.OpenProcess(
                    synchronize | process_query_limited_information, False, pid
                )
                if not handle:
                    # ERROR_ACCESS_DENIED (5) means the process exists but is not accessible
                    return bool(ctypes.GetLastError() == 5)
                try:
                    # 0x00000102 is WAIT_TIMEOUT, meaning process is not yet signaled (still alive)
                    return bool(windll.kernel32.WaitForSingleObject(handle, 0) == 0x00000102)
                finally:
                    windll.kernel32.CloseHandle(handle)
        except (OSError, AttributeError):
            return True
    try:
        os.kill(pid, 0)
    except OSError as exc:
        winerror = getattr(exc, "winerror", None)
        return exc.errno == errno.EPERM or winerror == 5
    return True


def _recovery_process_exists(pid: int) -> bool | None:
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


def _recover_long_jobs(
    config: RuntimeConfig, state: RuntimeState, *, now: float
) -> reading_long_recovery.Recovery:
    """One serving-process startup pass; never called from poll, Resume or assembly."""
    alive = functools.partial(dashboard_alive, config)
    recovered = reading_long_recovery.recover(
        config,
        now=now,
        alive=alive,
        process_exists=_recovery_process_exists,
        startup_before_jobs=True,
    )
    for item in recovered.items:
        if item.owner == "dead" and item.outcome is not None and item.inspected.exact is not None:
            # Publication re-proves death/current ownership; the Item is no claim.
            # Failures/unknowns remain on disk for a later explicit inspection.
            with contextlib.suppress(Exception):
                reading_long_recovery.publish_terminal(
                    config,
                    state,
                    job_id=item.job_id,
                    now=now,
                    alive=alive,
                    process_exists=_recovery_process_exists,
                    startup_before_jobs=True,
                )
    return recovered


def dashboard_alive(config: RuntimeConfig, pid: int) -> bool:
    """Whether `pid` is a running dashboard on this state directory.

    A running process alone is not one: a pid is reused, and a reading-job
    marker whose pid now names an unrelated process would never be recovered
    (review F4). A dashboard writes a state file under `compass_home`, which is
    this state directory, before it serves, so one of those naming the pid is
    what makes it a dashboard.
    """
    if pid <= 0 or not pid_exists(pid):
        return False
    home = compass_home(config)
    try:
        names = os.listdir(home)
    except OSError:
        return False
    for name in names:
        prefix = "compass-"
        port = name.removeprefix(prefix).removesuffix(".json")
        if name.startswith(prefix) and name.endswith(".json") and port.isdigit():
            state = read_state(config, int(port))
            if state is not None and state.get("pid") == pid:
                return True
    return False


def sweep_stale_states(config: RuntimeConfig) -> list[int]:
    """Remove state files for dead runs whose port is closed and released.

    Returns the list of ports whose stale state files were removed.
    """
    removed: list[int] = []
    for port in terminal_client.published_ports(compass_home(config)):
        kind, _ = probe_port(port, timeout=0.1)
        if kind != "closed":
            continue
        if not port_released(config, port):
            continue
        if remove_state(config, port):
            removed.append(port)
        elif os.path.lexists(state_path(config, port)):
            runtime_io.diag(
                terminal_client.unreachable_dashboard(
                    config.state_home, (port,), state_file=state_path(config, port)
                ),
                lambda message: print(message, flush=True),
            )
    return removed


def instance_status(config: RuntimeConfig, port: int) -> dict[str, Any]:
    """Whether Compass is on `port`, and what to say about it if not."""
    kind, health = probe_port(port)
    if kind == "blocked":
        return {"state": "blocked", "port": port}
    state = read_state(config, port)
    recorded_log = (state or {}).get("log") or log_path(config, port)
    if kind == "compass" and health is not None:
        return {
            "state": "running",
            "port": port,
            "pid": health["pid"],
            "started": health.get("started"),
            "log": recorded_log,
        }
    if kind in ("foreign", "busy"):
        return {"state": kind, "port": port, "pid": (state or {}).get("pid")}
    return {
        "state": (
            "stale"
            if legacy_state(config, port, state) or state_gone(config, port, state)
            else "unreachable"
            if os.path.lexists(state_path(config, port))
            else "absent"
        ),
        "home": config.state_home,
        "port": port,
        "pid": (state or {}).get("pid"),
        "log": recorded_log,
    }


def render_status(status: dict[str, Any]) -> str:
    """One line describing an instance, for --status and --stop."""
    port = status["port"]
    state = status["state"]
    if state == "blocked":
        return terminal_client.sentence("loopback_blocked")
    if state == "running":
        started = status.get("started")
        since = "unknown"
        if isinstance(started, int | float) and started:
            # `started` arrives from whatever answered /api/health — the one
            # process probe_port has just declined to take on trust. A value
            # outside time_t, or NaN, raises here rather than printing a line.
            with contextlib.suppress(OverflowError, ValueError, OSError):
                since = datetime.fromtimestamp(started, tz=UTC).astimezone().strftime("%H:%M")
        return (
            f"Compass: running on port {port} (pid {status['pid']}, since {since}) "
            f"http://127.0.0.1:{port}/"
        )
    if state == "foreign":
        return (
            f"Compass: port {port} is held by another process — what answered "
            f"/api/health is not Compass. Nothing was stopped or removed."
        )
    if state == "busy":
        return (
            f"Compass: the dashboard on port {port} has every connection in use and asked to "
            f"be tried again shortly. Nothing was stopped or removed."
        )
    if state == "unreachable":
        return terminal_client.unreachable_dashboard(status["home"], (port,))
    if state == "stale":
        return (
            f"Compass: not running on port {port}. A stale state file remains "
            f"(pid {terminal_sessions.printable(status['pid'])}); --stop removes it. "
            f"Start it with `{terminal_client.launch_command('--daemon')}`."
        )
    return f"Compass: not running on port {port}."


def stop_instance(config: RuntimeConfig, port: int) -> tuple[str, int]:
    """Ask the instance on `port` to stop. Returns (message, exit code).

    Over HTTP, the same route any other local client uses — one implementation
    of stopping, and no per-platform signal semantics to reconcile. A server
    wedged badly enough not to serve cannot be stopped this way; SKILL.md keeps
    the platform kill commands for that.
    """
    status = instance_status(config, port)
    state = status["state"]
    if state in ("foreign", "blocked", "busy", "unreachable"):
        # The state file is evidence about a port we do not own, or cannot reach. Leave it.
        return (render_status(status), 1)
    if state == "running":
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        failure = ""
        answered: int | None = None
        try:
            conn.request("POST", "/api/shutdown", body=b"", headers={"Content-Length": "0"})
            response = conn.getresponse()
            response.read(1024)
            answered = response.status
        except (OSError, http.client.HTTPException) as exc:
            # Not evidence the stop failed. A concurrent --stop, or the page's
            # own button, may already have taken the server down while this
            # request was in flight — which reset the connection and reported a
            # failure for a stop that had in fact just happened. Let the port
            # decide instead of this connection.
            failure = terminal_sessions.printable(f"{type(exc).__name__}: {exc}")
        finally:
            conn.close()
        if answered is not None and answered != 200:
            return (f"Compass: the instance on port {port} refused to stop ({answered}).", 1)
        # Do not claim it stopped until the port is actually free. The handler
        # answers before shutting down, `shutdown()` takes up to one poll
        # interval to be noticed, and the listening socket closes only after
        # serve_forever() returns — so returning on the 200 alone reported a
        # completed stop while the port was still bound, and the obvious restart
        # (--stop then start again) failed on a busy port.
        if not await_release(config, port):
            if failure:
                return (f"Compass: could not stop port {port} — {failure}", 1)
            return (
                (
                    f"Compass: asked the instance on port {port} (pid {status['pid']}) to "
                    f"stop, and it agreed, but it was still listening "
                    f"{config.stop_release_timeout_sec:.0f}s later. "
                    f"Check --status before restarting."
                ),
                1,
            )
        return (f"Compass: stopped (pid {status['pid']}) on port {port}.", 0)
    # Nothing answered /api/health, which is not the same as nothing holding the
    # port: the serving process removes the state file *before* it closes the
    # listener, so a stop already in progress lands here with the port still
    # bound. Exit 0 has to mean a new listener can take the port, or the
    # unconditional --stop-then-start this promises is not safe.
    if not await_release(config, port):
        return (
            (
                f"Compass: nothing on port {port} answers /api/health, but something is "
                f"still holding the port. Nothing was stopped or removed."
            ),
            1,
        )
    if state == "stale":
        if not remove_state(config, port, legacy_stop=True):
            return (f"Compass: could not remove {state_path(config, port)}; state left alone.", 1)
        return (f"Compass: nothing running on port {port}; removed the stale state file.", 0)
    # Nothing there and nothing recorded. Stopping is idempotent on purpose:
    # a script that calls --stop unconditionally should not fail for it.
    return (f"Compass: nothing running on port {port}.", 0)


def fork_daemon(
    *,
    fork: Callable[[], int] | None = None,
    setsid: Callable[[], int] | None = None,
    exit_intermediate: Callable[[int], None] | None = None,
) -> tuple[str, int]:
    """Split this process into a detached daemon and a reporting parent.

    Returns ("parent", read_fd) in the original process, which must report what
    the daemon says and then exit, and ("daemon", write_fd) in the detached
    process, which must serve.

    Why the parent reports rather than the daemon: an agent's shell tool stops
    capturing output when the process it waited for exits, so a line printed by
    the detached child afterwards is simply lost. The pipe also makes the
    report *true* — the parent says "running" because the daemon said so.

    Why two forks: the first detaches from the caller, setsid leaves the
    session and its controlling terminal, and the second means the daemon is
    not a session leader, so it can never reacquire one.

    The hooks exist so the call sequence can be asserted without a test suite
    that forks itself.
    """
    do_fork = fork or _FORK
    do_setsid = setsid or _SETSID
    do_exit = exit_intermediate or os._exit
    if do_fork is None or do_setsid is None:  # pragma: no cover — POSIX-only path
        raise RuntimeError("--daemon needs fork/setsid; use the Windows re-spawn path")
    read_fd, write_fd = os.pipe()
    if do_fork() > 0:
        os.close(write_fd)
        return ("parent", read_fd)
    os.close(read_fd)
    do_setsid()
    if do_fork() > 0:
        do_exit(0)
    return ("daemon", write_fd)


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


def daemon_announce(write_fd: int) -> None:
    """Tell the waiting parent this process is serving, and how to name it."""
    with contextlib.suppress(OSError):
        os.write(write_fd, f"{os.getpid()}\n".encode())
    with contextlib.suppress(OSError):
        os.close(write_fd)


def await_daemon(
    config: RuntimeConfig,
    read_fd: int,
    port: int,
    log_file: str,
    timeout: float | None = None,
) -> tuple[str, int]:
    """Wait for the forked daemon's pid. Returns (message, exit code).

    POSIX only, and unreachable elsewhere: select() on Windows accepts sockets
    and nothing else, so watching a pipe fd raises there. The launcher gives
    Windows the re-spawn path and await_spawned instead.

    The timeout default is read here, not bound in the signature, for the same
    reason as await_release: a value frozen at import cannot be lowered.
    """
    limit = config.daemon_ready_timeout_sec if timeout is None else timeout
    deadline = time.monotonic() + limit
    seen = b""
    died = False
    pipe_error: OSError | None = None
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([read_fd], [], [], 0.1)
            if not ready:
                continue
            chunk = os.read(read_fd, 64)
            if not chunk:
                died = True  # closed the pipe without announcing
                break
            seen += chunk
            if b"\n" in seen:
                break
    except OSError as exc:
        seen = b""
        pipe_error = exc
    finally:
        with contextlib.suppress(OSError):
            os.close(read_fd)
    pid = seen.strip().decode("ascii", "replace")
    if pid.isdigit():
        shown = terminal_sessions.printable(log_file)
        return (f"Compass: http://127.0.0.1:{port}/ (pid {pid}, log {shown})", 0)
    if pipe_error is not None:
        return (
            (
                f"Compass: could not read the background server's readiness pipe "
                f"({terminal_sessions.printable(f'{type(pipe_error).__name__}: {pipe_error}')}) "
                f"— check {terminal_sessions.printable(log_file)}."
            ),
            1,
        )
    if died:
        # Distinguished from the timeout because it is a different thing to go
        # and look at, and reporting a 10s wait that in fact took a moment sent
        # readers hunting for a hang that never happened.
        return (
            (
                f"Compass: the background server exited before it began serving. "
                f"Its output was:\n{log_tail(log_file)}"
            ),
            1,
        )
    return (
        (
            f"Compass: started in the background, but it did not report ready "
            f"within {limit:.0f}s — check {terminal_sessions.printable(log_file)}."
        ),
        1,
    )


def _history_bound_argv(args: argparse.Namespace) -> list[str]:
    """The history bounds a respawn has to carry, and nothing it does not.

    Forwarded only when the operator moved one off its shipped default, the way
    --host is, and split out of `spawn_argv` only because two more branches put
    that function over ruff's complexity cap. Both halves matter: a respawn that
    dropped a narrowed retention window would widen a bound the operator
    tightened, which is the same class of failure as re-enabling a store they
    turned off, while an argv repeating every default would be one more thing
    for the Windows respawn assertions to keep in step with the parser.

    The namespace is read directly rather than through `getattr` with a default,
    so a history bound renamed in the parser and not here raises rather than
    quietly shipping the default.
    """
    argv: list[str] = []
    if args.history_days != runtime_config.HISTORY_RETENTION_DEFAULT_DAYS:
        argv.extend(["--history-days", str(args.history_days)])
    if args.history_max_bytes != runtime_config.HISTORY_MAX_BYTES_DEFAULT:
        argv.extend(["--history-max-bytes", str(args.history_max_bytes)])
    return argv


def _opt_out_argv(args: argparse.Namespace) -> list[str]:
    """Every `--no-*` switch the parent was given, read off the parsed namespace.

    Derived rather than listed (DRC-4655): the hand-kept list dropped
    `--no-annotations` and `--no-tripwires`, so a Windows daemon turned both
    stores back on. The namespace is what `cli.build_parser` produced, so its
    `no_*` destinations are exactly the parser's opt-outs, each under its
    canonical spelling: `--no-harness-usage` shares `--no-observer-model`'s
    destination and is forwarded once, as that. Only a value that is exactly
    True counts, which is what a store-true switch holds. Read from the
    namespace rather than the parser because `cli` imports this module, and
    the reverse edge would break the inward-only rule the import test holds.
    """
    return [
        "--" + name.replace("_", "-")
        for name, value in sorted(vars(args).items())
        if name.startswith("no_") and value is True
    ]


def spawn_argv(config: RuntimeConfig, args: argparse.Namespace) -> list[str]:
    """The complete argv for a re-spawned child, built from parsed values.

    One contract, not a flags-only helper plus a caller that prefixes an
    interpreter and a script: the whole list lives here, so a Windows-path
    assertion can check the thing that actually runs.

    ``config.launcher_path`` is the only respawn target. Every opt-out the
    parent was given is forwarded, because Windows has no fork and so a daemon
    is always a respawn: a flag dropped here is a flag silently ignored for
    every Windows daemon user. The opt-outs are every `--no-*` switch the
    parser put in `args` (`_opt_out_argv`), so a switch added later is
    forwarded without an edit here. --daemon is the one deliberate
    omission, since the child is an ordinary foreground run that happens to own
    no console and forwarding the flag would re-spawn forever. The unasked opt-in
    is not forwarded; the compatibility no-op flags need not be forwarded either.
    """
    argv = [
        sys.executable,
        str(config.launcher_path),
        "--port",
        str(args.port),
        "--window-hours",
        str(args.window_hours),
    ]
    argv.extend(_opt_out_argv(args))
    if config.claude_reading_model != runtime_config.CLAUDE_READING_DEFAULT_MODEL:
        argv.extend(["--claude-reading-model", config.claude_reading_model])
    if config.claude_monitor_model != runtime_config.CLAUDE_MONITOR_DEFAULT_MODEL:
        argv.extend(["--claude-monitor-model", config.claude_monitor_model])
    reach_url = getattr(args, "reach_url", None)
    if reach_url:
        argv.extend(["--reach-url", reach_url])
    quiet_hours = getattr(args, "quiet_hours", None)
    if quiet_hours:
        argv.extend(["--quiet-hours", quiet_hours])
    argv.extend(_history_bound_argv(args))
    # Forward the bind host only when the operator chose a non-default address,
    # so a Windows --daemon re-spawn keeps a --host 0.0.0.0 bind instead of
    # silently reverting to loopback.
    host = getattr(args, "host", "127.0.0.1")
    if host != "127.0.0.1":
        argv.extend(["--host", host])
    for name in config.allowed_hosts:
        argv.extend(["--allow-host", name])
    if config.login_proxy:
        argv.extend(["--login-proxy", config.login_proxy])
    for user in config.allowed_users:
        argv.extend(["--allow-user", user])
    return argv


def _capture_startup(stream: BinaryIO, log_file: str, result: queue.Queue[str]) -> None:
    # A cue can cross a read boundary. Omit an oversized report as a
    # whole and drain the rest so the starting child can still exit.
    text = ""
    try:
        with stream:
            data = stream.read(_LINE_LIMIT + 1)
            if len(data) > _LINE_LIMIT:
                text = "Compass: oversized diagnostic omitted"
                while stream.read(_LINE_LIMIT):
                    pass
            elif data:
                clean = rows.redact_secrets(data.decode("utf-8", "replace"))
                text = terminal_sessions.printable_text(clean).strip()
        if text:
            line = (text + "\n").encode("utf-8")
            if len(line) > _LINE_LIMIT:
                line = b"Compass: oversized diagnostic omitted\n"
            with runtime_io.open_owner_append(log_file) as handle, _log_lock(handle):
                _append_log(handle, line)
    except OSError:
        # A log refusal must still reach the launching terminal.
        pass
    finally:
        result.put(text[-2000:])


def _startup_output(proc: subprocess.Popen[bytes]) -> str:
    result = getattr(proc, "startup_output", None)
    if isinstance(result, queue.Queue):
        with contextlib.suppress(queue.Empty):
            if text := result.get(timeout=2):
                return str(text)
    return "(no output from this child)"


def spawn_detached(
    config: RuntimeConfig, args: argparse.Namespace, log_file: str
) -> subprocess.Popen[bytes]:
    """Re-spawn the launcher with no console attached (Windows has no fork)."""
    creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    proc = subprocess.Popen(  # noqa: S603 — fixed argv from parsed flags, no shell
        spawn_argv(config, args),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**os.environ, "_COMPASS_DAEMON_CHILD": "1"},
        creationflags=creationflags,
        close_fds=True,
    )
    # Transfer the pipe to its reader so Popen.__exit__ cannot close it
    # underneath the last read. Each launch owns its own failure report.
    if proc.stdout is not None:
        stream, proc.stdout = proc.stdout, None
        result: queue.Queue[str] = queue.Queue()
        proc.startup_output = result  # type: ignore[attr-defined]
        threading.Thread(
            target=_capture_startup, args=(stream, log_file, result), daemon=True
        ).start()
    return proc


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


def await_spawned(
    config: RuntimeConfig,
    proc: subprocess.Popen[bytes],
    port: int,
    log_file: str,
    timeout: float | None = None,
) -> tuple[str, int]:
    """Wait for the re-spawned child to answer. Returns (message, exit code).

    Windows cannot report the child's bind() to the parent, so the parent
    observes the consequence instead. That is what keeps the POSIX promise that
    a busy port explains itself on the terminal rather than only in a log.

    Which is why the answer has to be matched against the child's own pid. A
    dashboard already on that port answers /api/health perfectly well, and
    treating that as proof told the user their daemon had started when it had
    in fact lost the bind, handing back a pid belonging to someone else's
    process. The pid is in the health payload for exactly this reason.
    """
    limit = config.daemon_ready_timeout_sec if timeout is None else timeout
    deadline = time.monotonic() + limit
    foreign = False
    while time.monotonic() < deadline:
        kind, health = probe_port(port, timeout=0.5)
        if kind == "compass" and health is not None:
            if health.get("pid") == proc.pid:
                shown = terminal_sessions.printable(log_file)
                return (f"Compass: http://127.0.0.1:{port}/ (pid {health['pid']}, log {shown})", 0)
            foreign = True  # someone else's dashboard; our child lost the bind
        if proc.poll() is not None:
            return (
                (
                    f"Compass: the background server exited immediately "
                    f"(code {proc.returncode}). Its output was:\n{_startup_output(proc)}"
                ),
                1,
            )
        time.sleep(0.2)
    if foreign:
        return (
            (
                f"Compass: port {port} is already served by a different Compass, so "
                f"the one just started could not bind it. Look at that instance with "
                f"--status, or pick another port with --port."
            ),
            1,
        )
    return (
        (
            f"Compass: started in the background, but nothing answered on port "
            f"{port} within {limit:.0f}s — check {terminal_sessions.printable(log_file)}."
        ),
        1,
    )


def prepare_daemon_home(
    config: RuntimeConfig,
    log_file: str,
    *,
    diagnostic_sink: Callable[[str], None] = print,
) -> bool:
    """Whether the state home and log are usable. Reports why if they are not.

    Explains a home that cannot be used before detaching, while the launching
    terminal can still receive the refusal. A detached run also needs a log.

    The log is opened here too, while the launching terminal can still receive
    the error: makedirs(exist_ok=True) succeeds for a directory that already
    exists whatever its mode, so the likeliest bad home of all — one that exists
    and is not writable — got past the guard and raised in daemon_redirect_stdio
    (or spawn_detached) instead, after the point where a message can still reach
    the terminal that asked. Failing there produced a raw traceback and then told
    the user to check the very file that could not be opened.
    """
    try:
        ensure_compass_home(config)
        with runtime_io.open_owner_append(log_file):
            pass
    except OSError as exc:
        runtime_io.diag(
            f"Compass: cannot use {runtime_io.value(compass_home(config))} "
            "for the daemon state and log "
            f"({type(exc).__name__}: {runtime_io.value(exc)}). "
            f"Point {runtime_config.COMPASS_HOME_ENV} at a "
            "writable directory; a start without --daemon needs it too.",
            diagnostic_sink,
        )
        return False
    return True


def run_producer(
    server: http_api.CompassHTTPServer,
    *,
    stop: threading.Event,
    interval: float | None = None,
) -> None:
    """Keep the snapshot warm while at least one stream is connected.

    The fallback path. When a server carries a coordinator, `serve` runs that
    instead and this is never reached; it stays for a server assembled without
    one, which is what `--no-events` and a good many test doubles are.

    With no client this loop does nothing at all: no collection, no store
    access. An idle daemon costs what it costs today, which is nothing, and a
    timer that collected regardless would be exactly the regression this phase
    exists to avoid.

    A collection failure is swallowed and retried on the next tick. The
    per-harness failure boundary already reports the cause, and a producer that
    died on one bad read would leave every connected dashboard frozen with no
    indication why.
    """
    application = getattr(server, "application", None)
    if application is None:
        # A server double without an application: nothing to collect for, and a
        # thread that raised here would surface as an unhandled exception from a
        # daemon thread, which is noise rather than a signal.
        return
    period = application.config.stream_producer_interval_sec if interval is None else interval
    while not stop.wait(period):
        if application.state.streams.count == 0:
            continue
        try:
            application.collect_json(show_all=False)
        except Exception as exc:  # noqa: BLE001 (a bad read must not stop the loop)
            runtime_io.diag(
                f"Compass: producer collection failed: {runtime_io.value(exc)}",
                application.diagnostic_sink,
            )


# Every signal that ends a run without a traceback. SIGHUP is the terminal of a
# foreground run closing and SIGQUIT is Ctrl-backslash: a supervised CLI leads
# its own group and receives neither, so unless they unwind through `serve`'s
# `finally` too, the CLI outlives the daemon untimed (review F1, measured).
_EXIT_SIGNALS = ("SIGTERM", "SIGHUP", "SIGQUIT")

# Set by `serve` for the span of `serve_forever`, None otherwise. While it is
# set, the handlers ask the serving loop to stop instead of raising: a
# `SystemExit` landing inside socketserver's `Thread.start` surfaces from
# `Condition._acquire_restore` as "release unlocked lock", a plain Exception
# that `handle_error` swallows, and the server then served on. The request is a
# `SimpleQueue.put`, which Python documents as safe in a signal handler: a
# handler runs on the thread it interrupted, so a lock (an `Event`'s included)
# could deadlock against a second signal landing inside the first handler.
_serving_stop: Callable[[], None] | None = None


def _on_exit_signal(_sig: int, _frame: Any) -> None:
    stop = _serving_stop
    if stop is not None:
        stop()
        return
    sys.exit(0)


def _register_sigterm_exit() -> Any:
    """Exit cleanly on SIGTERM, SIGHUP and SIGQUIT so finally blocks can run.

    Returns the handlers it replaced, for `_restore_sigterm`.
    """
    if sys.platform == "win32":
        return None
    previous: dict[int, Any] = {}
    for name in _EXIT_SIGNALS:
        number = getattr(signal, name, None)
        if number is None:
            continue
        # An ignored hangup or quit stays ignored: `nohup`, and a background
        # job of a shell without job control, hand the server SIGHUP or SIGQUIT
        # as SIG_IGN on purpose, and exiting on it would undo that (verify N1).
        # SIGTERM is not among them: `kill <pid>` stops the server whatever it
        # inherited, as it always has.
        with contextlib.suppress(ValueError, AttributeError):
            if name != "SIGTERM" and signal.getsignal(number) is signal.SIG_IGN:
                continue
        with contextlib.suppress(ValueError, AttributeError):
            previous[number] = signal.signal(number, _on_exit_signal)
    return previous or None


def unignore_sigterm() -> None:
    """Let SIGTERM stop a process that inherited it ignored, before any handler is in.

    `serve` installs the clean exit, but only once it reaches the state file;
    until then an inherited SIG_IGN would drop a `kill` for good (DRC-4737).
    The default action is what a launch that inherited nothing would do, and
    before assembly there is nothing of this run's to clean up.
    """
    if sys.platform == "win32":
        return
    with contextlib.suppress(ValueError, AttributeError):
        if signal.getsignal(signal.SIGTERM) is signal.SIG_IGN:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)


def _restore_sigterm(handlers: Any) -> None:
    if not isinstance(handlers, dict):
        return
    for number, handler in handlers.items():
        with contextlib.suppress(ValueError, AttributeError, TypeError):
            signal.signal(number, handler)


def _remove_footer_lines(application: object) -> None:
    """On every exit path, `--stop` included, so a status line never reads a dashboard that is gone.

    A crash leaves the files to the client's staleness ceiling and the hourly sweep.
    """
    footer = getattr(application, "footer_lines", None)
    if footer is not None:
        with contextlib.suppress(Exception):
            footer.remove_all()


def serve(  # noqa: C901, PLR0915 - ordered signal, recovery, serving and shutdown lifecycle
    config: RuntimeConfig,
    server: http_api.CompassHTTPServer,
    port: int,
    *,
    started: float,
    announce_fd: int | None = None,
    before_ready: Callable[[], None] | None = None,
    diagnostic_sink: Callable[[str], None] = print,
) -> None:
    """Announce, record, serve, and clean up after only this instance.

    127.0.0.1, not localhost: on some systems "localhost" resolves to ::1
    first, and this listener is IPv4-only, so the literal address is the one
    that always connects.
    """
    observation = getattr(server, "observation", None)
    producer_stop = threading.Event()
    producer: threading.Thread | None = None
    # Before the state file, and the state file inside the `try`: a `kill` sent
    # the moment it appears must unwind through the cleanup below. Installed
    # after recovery, a SIGTERM that arrived first met the inherited ignore
    # and was lost, and the server served on (DRC-4737).
    global _serving_stop  # noqa: PLW0603 - read by the signal handler, which takes no arguments
    orig_term = _register_sigterm_exit()
    published = False
    try:
        published = write_state(
            config,
            port,
            started=started,
            # Published here rather than at assembly because the tokens name a
            # *serving* process. A run that never binds writes no state file, so
            # it publishes no capability either.
            capabilities=observation.capabilities() if observation is not None else None,
            diagnostic_sink=diagnostic_sink,
        )
        if published and before_ready is not None:
            before_ready()
        prototype = getattr(server, "interaction_prototype", None)
        if prototype is not None:
            try:
                prototype.start(port)
            except runtime_interaction.OriginUnavailableError as exc:
                runtime_io.diag(
                    f"Compass: interaction bootstrap unavailable ({runtime_io.value(exc)}).",
                    diagnostic_sink,
                )
                return
        runtime_io.diag(f"Compass: http://127.0.0.1:{port}/", diagnostic_sink)
        if announce_fd is not None:
            # After publication and binding, so readiness cannot hide a startup refusal.
            daemon_announce(announce_fd)
            announce_fd = None
        # Started here rather than at assembly: on the daemon path serve() runs
        # after the fork, so no thread is ever created in a process about to be
        # replaced. The coordinator subsumes the producer's periodic tick, so
        # exactly one of the two runs and they can never both collect.
        served = getattr(server, "application", None)
        if served is not None:
            served.long_recovery_probes = (
                functools.partial(dashboard_alive, config),
                _recovery_process_exists,
            )
            # In the serving process, after the fork, so the pid a marker is
            # compared against is a daemon's and never the parent that exits.
            with contextlib.suppress(Exception):
                reading_jobs.recover(served, alive=functools.partial(dashboard_alive, config))
            with contextlib.suppress(Exception):
                summary_jobs.recover(served, alive=functools.partial(dashboard_alive, config))
            with contextlib.suppress(Exception):
                _recover_long_jobs(config, served.state, now=time.time())
        update_check.start(config, producer_stop)
        if observation is not None:
            observation.start()
        else:
            producer = threading.Thread(
                target=run_producer, args=(server,), kwargs={"stop": producer_stop}, daemon=True
            )
            producer.start()
        stop_serving: queue.SimpleQueue[bool] = queue.SimpleQueue()

        def _shutdown_when_asked() -> None:
            stop_serving.get()
            server.shutdown()

        # `shutdown` blocks until `serve_forever` returns, so it cannot run on
        # the serving thread. One that arrives before the loop starts still
        # works: the loop sees the request and returns at once.
        # Armed first, so a signal inside this `start` is a request too.
        _serving_stop = functools.partial(stop_serving.put, True)
        threading.Thread(target=_shutdown_when_asked, daemon=True).start()
        server.serve_forever()
    finally:
        _serving_stop = None
        # First, while the jobs can still write what the kill did to them. A
        # supervised CLI leads its own group, so a foreground Ctrl-C no longer
        # reaches it, and without this it would outlive the daemon.
        with contextlib.suppress(Exception):
            supervise.kill_all()
        producer_stop.set()
        # `is_alive`, not a bare join: a SIGTERM can land inside `start()`
        # before the thread reports in, and joining it then raised over the
        # clean exit, turning it into exit 1 with the state file left behind.
        # A thread that reports in later sees the stop already set.
        if producer is not None and producer.is_alive():
            producer.join(timeout=2)
        if observation is not None:
            # Before the streams close: a coordinator mid-collection would
            # otherwise publish into a registry being torn down.
            with contextlib.suppress(Exception):
                observation.stop(timeout=config.stop_release_timeout_sec)
        # Converge every exit path on the same cleanup: --stop, a signal, and an
        # exception all have to release the streams, not just the endpoint.
        # getattr rather than a bare attribute: a test double may stand in for
        # the server without carrying an application, and cleanup must not be
        # the thing that raises on the way out.
        application = getattr(server, "application", None)
        if application is not None and published:
            with contextlib.suppress(Exception):
                application.state.streams.close_all()
            # And every parked ask poll. `POST /api/shutdown` declines them
            # too, but it is only one way out: a signal, an exception and a
            # `--stop` from another process all leave through here, and a poll
            # nobody declined holds silently until the process exits under it.
            with contextlib.suppress(Exception):
                application.state.asks.decline_all()
            _remove_footer_lines(application)
        if published:
            remove_state(config, port, owner_started=started)
        with contextlib.suppress(OSError):
            server.server_close()
        _restore_sigterm(orig_term)
