"""Starting the detached dashboard: fork or spawn it, and wait for its answer."""

from __future__ import annotations

import contextlib
import os
import queue
import select
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, BinaryIO

from compass_runtime import config as runtime_config
from compass_runtime import daemon_log, lifecycle, terminal_sessions
from compass_runtime import io as runtime_io
from compass_runtime.daemon_log import _LINE_LIMIT
from compass_runtime.redaction import rows

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from compass_runtime.config import RuntimeConfig


_FORK: Callable[[], int] | None = getattr(os, "fork", None)
_SETSID: Callable[[], int] | None = getattr(os, "setsid", None)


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
                f"Its output was:\n{daemon_log.log_tail(log_file)}"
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
            with (
                runtime_io.open_owner_append(log_file) as handle,
                daemon_log._log_lock(handle),  # noqa: SLF001
            ):
                daemon_log._append_log(handle, line)  # noqa: SLF001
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
        kind, health = lifecycle.probe_port(port, timeout=0.5)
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
        lifecycle.ensure_compass_home(config)
        with runtime_io.open_owner_append(log_file):
            pass
    except OSError as exc:
        runtime_io.diag(
            f"Compass: cannot use {runtime_io.value(lifecycle.compass_home(config))} "
            "for the daemon state and log "
            f"({type(exc).__name__}: {runtime_io.value(exc)}). "
            f"Point {runtime_config.COMPASS_HOME_ENV} at a "
            "writable directory; a start without --daemon needs it too.",
            diagnostic_sink,
        )
        return False
    return True
