"""The loopback HTTP service: one server instance, one application, one assembled page."""

from __future__ import annotations

import base64
import contextlib
import copy
import errno
import functools
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import select
import socket
import socketserver
import sys
import threading
import time
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple, cast
from urllib.parse import ParseResult, parse_qs, urlparse

import compass_runtime.plan.publish as plan_publish
from compass_runtime import (
    analyze_capacity,
    analyze_diagnostics,
    board_explanations,
    ci_read,
    codex_goal_sources,
    codex_holds,
    codex_reading,
    compass_turns,
    context_windows,
    copied_corrections,
    correction,
    departures,
    dismissals,
    drift_view,
    entry_numbers,
    focused_reading,
    git_status,
    goal_find,
    live_estimate,
    live_lease,
    live_monitor,
    notifications,
    paseo,
    quota,
    reading_evidence,
    reading_goal_proof,
    reading_long_admission,
    reading_long_coordinator,
    reading_long_history,
    reading_long_markers,
    reading_long_preview,
    reading_long_recovery,
    reading_policy,
    record_pages,
    records,
    row_progress,
    session_outline,
    settings,
    summary_jobs,
    summary_store,
    supervise,
    terminal_sessions,
    tripwires,
    typed_press,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import asks as runtime_asks
from compass_runtime import config as runtime_config
from compass_runtime import events as runtime_events
from compass_runtime import io as runtime_io
from compass_runtime import observer as runtime_observer
from compass_runtime import project_context as runtime_project_context
from compass_runtime import reading as runtime_reading
from compass_runtime import reading_jobs as runtime_reading_jobs
from compass_runtime import reading_route as runtime_reading_route
from compass_runtime import records as runtime_records
from compass_runtime import snapshot as runtime_snapshot
from compass_runtime import (
    state as runtime_state,
)
from compass_runtime import stream as runtime_stream
from compass_runtime.collectors import codex
from compass_runtime.frontend_dev import DevelopmentFrontend
from compass_runtime.redaction import rows as redaction_rows

_WEBSOCKET_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# The Find goal presses running now, by state directory and session: one call per session at a
# time, so a second press while one runs is refused rather than charged again.
_GOAL_FINDING: set[tuple[str, str, str]] = set()
_GOAL_FINDING_LOCK = threading.Lock()

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from _typeshed import WriteableBuffer

    from compass_runtime.aggregate import Application
    from compass_runtime.config import RuntimeConfig
    from compass_runtime.interaction_prototype import InteractionPrototype
    from compass_runtime.observation import Observation


def _websocket_accept(value: str) -> str | None:
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        return None
    if len(raw) != 16:
        return None
    # RFC 6455 requires this SHA-1 handshake response, not a collision-resistant signature.
    digest = hashlib.sha1(  # nosemgrep: python.lang.security.insecure-hash-algorithm-sha1
        value.encode("ascii") + _WEBSOCKET_GUID, usedforsecurity=False
    ).digest()
    return base64.b64encode(digest).decode("ascii")


# How much of a body one socket write may carry. The handler's timeout bounds each write, so
# a whole body in one write gave a slow reader the timeout for the whole page: measured, a
# 2.3 MB page read at 150 KB/s arrived short. 64 KiB drains within the timeout at any rate a
# reader that is still reading can manage.
WRITE_SLICE_BYTES = 65_536
ROW_PROGRESS_PASS_ROWS = 4
ROW_PROGRESS_PASS_SEC = 0.25


def _write_in_slices(write: Callable[[memoryview], object], payload: bytes) -> None:
    """Write `payload` through `write`, at most WRITE_SLICE_BYTES at a time."""
    view = memoryview(payload)
    for start in range(0, len(view), WRITE_SLICE_BYTES):
        write(view[start : start + WRITE_SLICE_BYTES])


class _DeadlineSocketIO(socket.SocketIO):
    """A connection's read side that gives up at one deadline for the whole request.

    The socket timeout bounds each wait for a byte, so a peer that sends one byte inside every
    wait never meets it. Before each receive the timeout is narrowed to what is left of the
    deadline, and put back after, so a write that follows still has the whole per-wait timeout
    and a narrower timeout someone set for a drain is kept.
    """

    def __init__(self, sock: socket.SocketType, seconds: float) -> None:
        # Typed as SocketType and cast for SocketIO: the launch-and-send table's scan reads a
        # `socket.socket` annotation as opening a connection, which this reader never does.
        super().__init__(cast("socket.socket", sock), "rb")
        self._connection = sock
        self.restart(seconds)

    def restart(self, seconds: float) -> None:
        self._deadline = time.monotonic() + seconds

    def readinto(self, b: WriteableBuffer) -> int | None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request read deadline passed")
        previous = self._connection.gettimeout()
        if previous is not None and previous <= remaining:
            return super().readinto(b)
        self._connection.settimeout(remaining)
        try:
            return super().readinto(b)
        finally:
            with contextlib.suppress(OSError):
                self._connection.settimeout(previous)


def _websocket_frame(opcode: int, payload: bytes) -> bytes:
    length = len(payload)
    if length < 126:
        header = bytes((0x80 | opcode, length))
    elif length <= 65_535:
        header = bytes((0x80 | opcode, 126)) + length.to_bytes(2, "big")
    else:
        header = bytes((0x80 | opcode, 127)) + length.to_bytes(8, "big")
    return header + payload


def _annotation_body_refused(payload: dict[str, Any]) -> bool:
    """Whether an annotate body carries a field of the wrong shape, which answers 400.

    The text fields are strings or absent: `rows.safe_text` does
    `str(value or "")`, so a dict would publish its repr. The outcome lines are
    a list of strings and nothing else, because a line sent as an object would
    be a client naming its own source, which only the server may do
    (`annotations._sourced`). `origins` names the stored position each posted
    line came from, so two lines sharing text keep their own entries; the
    store checks the text, so a position can keep a source and never claim one.
    """
    goal, output = payload.get("goal"), payload.get("output")
    lines, expected = payload.get("lines"), payload.get("expected_revision")
    origins, replace = payload.get("origins"), payload.get("replace")
    # `add_direction` names the fact and `text` is the reader's review of it;
    # the server, not the body, makes the line an entry line.
    texts = (
        goal,
        output,
        payload.get("expected_resume_id"),
        payload.get("add_direction"),
        payload.get("text"),
    )
    # Not accurate is a bool naming the reading it marks by its time
    # (`annotations.mark_not_accurate` checks it against the reading it holds).
    marked, read_at = payload.get("not_accurate"), payload.get("read_at")
    return (
        (
            "group" in payload
            and (
                annotation_store.group_text(payload["group"]) is None
                or any(
                    key in payload
                    for key in ("clear", "adopt", "add_direction", "not_accurate", "settle_through")
                )
            )
        )
        or any(value is not None and not isinstance(value, str) for value in texts)
        or (
            "not_accurate" in payload
            and (
                not isinstance(marked, bool)
                or isinstance(read_at, bool)
                or not isinstance(read_at, (int, float))
            )
        )
        or (
            replace is not None
            and (isinstance(replace, bool) or not isinstance(replace, int) or replace < 0)
        )
        # Read from now is a switch the reader pressed, so it is a bool or absent.
        or not isinstance(payload.get("read_from_now", False), bool)
        or (
            lines is not None
            and (not isinstance(lines, list) or not all(isinstance(line, str) for line in lines))
        )
        or (expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)))
        or (
            origins is not None
            and (
                not isinstance(origins, list)
                or not isinstance(lines, list)
                or len(origins) != len(lines)
                or not all(
                    item is None
                    or (isinstance(item, int) and not isinstance(item, bool) and item >= 0)
                    for item in origins
                )
            )
        )
    )


def _withdraw_raises(application: Application, outcome: str, harness: str, sid: str) -> bool:
    """Take the cleared words out of the departure store as well.

    A withdrawal is one act over two stores. A departure quotes the cleared
    clause and carries a model's paragraph about it, and `/api/annotations`
    serves both for sessions that have left the board, so clearing the
    annotation alone left the words readable there: measured, a goal cleared and
    replaced served the old clause verbatim. `departures.withdraw` blanks them
    and keeps the row, because the row is what bounds the lane's spend.

    Only after a clear that landed. A refused or unwritable clear left the words
    in the annotation store, and taking the raises out beneath them would leave
    the two stores disagreeing about whether the withdrawal happened.

    Returns whether the quotations are where the reply is about to say they
    are. `persisted` and `outcome` stay about the annotation store, which is
    what the reader typed into, so this is a second answer and not a
    correction to the first: the entry is gone whatever this says. It used to
    be discarded, and the board then printed "nothing raised against those
    words quotes them any more" over rows it was redrawing with those words in
    them -- `departures.withdraw` answers False on a store it could not write,
    and `unasked.published` goes on serving every row it did not blank.
    """
    if outcome != annotation_store.OUTCOME_STORED:
        # Nothing was owed, so nothing is out of step. The caller's other
        # tokens already say the clear did not land.
        return True
    return departures.withdraw(
        application.config, harness, sid, diagnostic_sink=application.diagnostic_sink
    )


def normalize_host(value: str) -> str:
    """Reduce a ``Host`` header to a bare, lowercased hostname.

    Naive ``rsplit(":", 1)`` mishandles two legitimate forms: a bracketed IPv6
    authority (``[::1]`` with no port becomes ``[:``) and any host whose case
    differs from the allowlist, even though DNS names are case-insensitive and
    ``LOCALHOST`` is as valid as ``localhost``. Both were rejected as non-local.
    """
    host = (value or "").strip()
    if host.startswith("["):
        end = host.find("]")
        if end < 0:
            return ""
        # Only a port may follow the bracketed literal. Without this check
        # "[::1]evil.example" reduced to "::1" and passed as loopback.
        rest = host[end + 1 :]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return ""
        return host[1:end].lower()
    if host.count(":") > 1:
        return host.lower()  # bare IPv6 with no port
    if ":" not in host:
        return host.lower()
    name, _, port = host.rpartition(":")
    # Same rule as the bracketed branch: only a numeric port may follow, so
    # "localhost:evil.example" does not reduce to "localhost".
    return name.lower() if port.isdigit() else ""


def _same_host(first: str | None, second: str | None) -> bool:
    """Whether two parsed hostnames name one host: equal addresses, or equal names."""
    if not first or not second:
        return False
    try:
        return ipaddress.ip_address(first) == ipaddress.ip_address(second)
    except ValueError:
        return first.lower() == second.lower()


def reuse_address_allowed(os_name: str) -> bool:
    """Whether the listening socket should set ``SO_REUSEADDR``.

    On POSIX the option only bypasses ``TIME_WAIT``, which is what lets the
    dashboard restart immediately after a kill — worth keeping. On Windows the
    same option means something else entirely: a second process may bind a port
    that is *already bound*, with undefined delivery between the two sockets. A
    stray second Compass would silently steal half the requests, and any local
    process could hijack the port of a server handing out local session data.
    """
    return os_name != "nt"


def bind_error_message(
    exc: OSError,
    port: int,
    host: str = "127.0.0.1",
) -> str:
    """Explain a failed bind instead of dumping a raw traceback."""
    winerror = getattr(exc, "winerror", None)
    if exc.errno == errno.EADDRINUSE or winerror == 10048:  # WSAEADDRINUSE
        # 0.0.0.0 is a bind address and not a destination, so the hint keeps
        # loopback there — the wildcard is not connectable, which
        # `_host_admitted` says in as many words. Any other bind is where the
        # printed curl was pointing at the wrong machine.
        reachable = "127.0.0.1" if host in ("127.0.0.1", "0.0.0.0") else host  # noqa: S104
        return (
            f"Compass: port {port} is already in use. If that is a dashboard "
            f"already running, use it: curl -s http://{runtime_io.value(reachable)}:"
            f"{port}/api/data. "
            f"Otherwise pick another port with --port."
        )
    if exc.errno == errno.EACCES or winerror == 10013:  # WSAEACCES
        # On Windows this is also what an in-use port reports once
        # SO_EXCLUSIVEADDRUSE is set, so name both causes.
        return (
            f"Compass: not permitted to bind port {port} — it may already be "
            f"held by another process, reserved by the system, or blocked by "
            f"local policy. Try another port with --port."
        )
    return (
        f"Compass: cannot bind {runtime_io.value(host)}:{port} — "
        f"{type(exc).__name__}: {runtime_io.value(exc)}"
    )


class _RowProgressInputs(NamedTuple):
    key: bytes
    activity: Any
    transcript: row_progress.Transcript | None


class CompassHTTPServer(ThreadingHTTPServer):
    """Loopback listener that refuses to share its port on Windows.

    It owns exactly one application and its assembled page, all read from the
    instance rather than from module globals, so two servers can run in one
    interpreter without either one answering with the other's data.
    """

    # Pending accepts are separate from the 64 active handlers below. A 150-hook raw-socket
    # burst on macOS/Python 3.12 delivered 49/150 at backlog 5 and 150/150 at 256.
    # Hooks do not retry, so leave room for a full burst before an accept runs.
    request_queue_size = 256

    def handle_error(self, request: Any, client_address: Any) -> None:
        # socketserver consumes these exceptions before the worker hook sees them.
        error = sys.exception()
        if error is not None and sys.excepthook is runtime_io.daemon_exception:
            runtime_io.daemon_exception(type(error), error, error.__traceback__)
        else:
            super().handle_error(request, client_address)

    # Every connection costs a thread and a descriptor for as long as it lives. Most of the
    # long-lived ones are bounded already: 8 SSE streams (`stream_max_clients`),
    # 8 terminal sockets (INTERACTION_STREAM_LIMIT), 8 kept Paseo connections
    # (PASEO_CONNECTION_LIMIT) and one browser's 6-socket pool per origin.
    # Ask polls are not: each asking session holds one for up to `ask_poll_timeout_sec`, and
    # nothing bounds how many sessions ask at once. 64 is more than twice the bounded sum, and
    # well under macOS's default soft limit of 256 descriptors, which the collection's own file
    # reads share. The refusal carries Retry-After, and the MCP poll and the two health probes
    # wait it out rather than reading it as an answer.
    CONNECTION_LIMIT: ClassVar[int] = 64

    # Concurrent read-only terminal sockets. Above Chrome's six per origin, for the reason
    # `stream_max_clients` is: a board's own tabs never meet it.
    INTERACTION_STREAM_LIMIT: ClassVar[int] = 8

    def __init__(
        self,
        address: tuple[str, int],
        application: Application,
        page_bytes: bytes,
        observation: Observation | None = None,
        *,
        interaction_prototype: InteractionPrototype | None = None,
        injected_page_bytes: bytes | None = None,
        bind_and_activate: bool = True,
    ) -> None:
        self.application = application
        # Authentication material only; pages and transcript bytes are never cached.
        self.record_cursor_key = os.urandom(32)
        self.correction_copy_key = os.urandom(32)
        self.page_bytes = page_bytes
        self.injected_page_bytes = (
            injected_page_bytes if injected_page_bytes is not None else page_bytes
        )
        # None under --no-events, and None for the many test doubles that only
        # need a page and an application. `serve` reads it to decide whether to
        # run the coordinator or the older periodic producer.
        self.observation = observation
        self.interaction_prototype = interaction_prototype
        # Instance attribute, set before the bind that reads it: the class
        # default would be sampled from the host os.name at import, which is
        # the ambient read
        # [D-4](docs/design-cross-platform.md#d-4)
        # exists to stop.
        self.allow_reuse_address = reuse_address_allowed(application.config.os_name)
        # The bind host from the constructor address, read by _local_ok to
        # decide whether a non-loopback Host header is the operator's opt-in
        # (--host 0.0.0.0) rather than a DNS-rebinding probe.
        self.bound_host = address[0]
        self.connection_slots = threading.BoundedSemaphore(self.CONNECTION_LIMIT)
        self.stopping = threading.Event()
        self.paseo_slots = threading.BoundedSemaphore(runtime_config.PASEO_CONNECTION_LIMIT)
        self.interaction_stream_slots = threading.BoundedSemaphore(self.INTERACTION_STREAM_LIMIT)
        self.model_switch = threading.Lock()
        self._row_progress_start = threading.Lock()
        self._row_progress_closed = threading.Event()
        self._row_progress_worker: threading.Thread | None = None
        self._row_progress_attempted: dict[tuple[str, str], tuple[float, _RowProgressInputs]] = {}
        super().__init__(address, _RequestHandler, bind_and_activate=bind_and_activate)
        if hasattr(application, "warm_row_progress"):
            application.warm_row_progress = self.warm_row_progress

    def warm_row_progress(self, collection: dict[str, Any]) -> threading.Thread | None:
        """Start at most one local focused pass over the already-collected rows."""
        if not collection.get("annotate") or collection.get("annotate_unreadable"):
            return None
        with self._row_progress_start:
            worker = self._row_progress_worker
            if self._row_progress_closed.is_set() or (worker is not None and worker.is_alive()):
                return worker
            now = self.application.clock()
            state = self.application.state
            candidates = []
            with state.row_progress_lock:
                memos = state.row_progress.copy()
            for row in collection["sessions"]:
                if not row_progress.eligible(row):
                    continue
                owner = row_progress.identity(row)
                attempted = self._row_progress_attempted.get(owner)
                last, previous = attempted or (float("-inf"), None)
                memo = memos.get(owner)
                prior_transcript = (
                    memo.transcript if memo else previous.transcript if previous else None
                )
                current = (
                    row_progress.current_transcript(state, owner, prior_transcript.path)
                    if prior_transcript is not None
                    else None
                )
                key = row_progress.key(row, *row_progress.derive_inputs(row, collection))
                inputs = _RowProgressInputs(key, row.get("own_activity"), current)
                if memo and memo.matches(row, key, current):
                    due = now - max(last, memo.at) >= row_progress.MAX_AGE_SEC / 2
                else:
                    due = previous != inputs or now - last >= row_progress.RETRY_SEC
                if due:
                    candidates.append((last, row, inputs))
            if not candidates:
                return None
            candidates.sort(key=lambda candidate: candidate[0])
            worker = threading.Thread(
                target=self._warm_row_progress_pass,
                args=(
                    collection,
                    [(row, inputs) for _, row, inputs in candidates[:ROW_PROGRESS_PASS_ROWS]],
                ),
                name="compass-row-progress",
                daemon=True,
            )
            self._row_progress_worker = worker
            worker.start()
            return worker

    def _warm_row_progress_pass(
        self, collection: dict[str, Any], rows: list[tuple[dict[str, Any], _RowProgressInputs]]
    ) -> None:
        app = self.application
        deadline = time.monotonic() + ROW_PROGRESS_PASS_SEC
        changed = False

        def yield_to_board() -> None:
            # Message masking is CPU-heavy. Between messages let the poll finish its own
            # scan. The poll never takes the message index or page-record locks.
            with app.state.collect_memo_lock:
                pass

        def progress_changed() -> None:
            nonlocal changed
            changed = True

        try:
            entries = {
                (entry["harness"], entry["sid"]): entry
                for entry in annotation_store.active(app.config, app.state)
            }
            for row, inputs in rows:
                if self._row_progress_closed.is_set() or time.monotonic() >= deadline:
                    break
                owner = row_progress.identity(row)
                project = reading_evidence.project_key(row)
                runtime_state.bounded_put(
                    self._row_progress_attempted,
                    owner,
                    (app.clock(), inputs),
                    limit=app.config.max_cache_entries,
                )
                entry = entries.get(owner)
                if not project or not entry or not entry.get("reading_evidence"):
                    continue
                floor = annotation_store.direction_floor(entry, row)
                if not focused_reading.evidence_held(app, {}, row, entry, floor).ok:
                    continue
                try:
                    with runtime_project_context.message_checkpoints(yield_to_board):
                        assemble_project_drift(
                            app,
                            collection,
                            project,
                            owner,
                            self.record_cursor_key,
                            refresh=False,
                            model_consent=False,
                            with_lease=False,
                            on_progress_change=progress_changed,
                        )
                except Exception as exc:  # noqa: BLE001 - the next row can still be warmed
                    runtime_io.diag(
                        f"Compass: row progress could not be warmed ({exc.__class__.__name__}).",
                        app.diagnostic_sink,
                    )
        finally:
            if changed:
                app.snapshot.clear()

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        try:
            super().serve_forever(poll_interval)
        finally:
            # The listener stays open while lifecycle.serve stops workers and removes state.
            self.stopping.set()

    def process_request(self, request: Any, client_address: Any) -> None:
        # Refused on the accept thread rather than queued: a waiting connection would hold
        # its socket until a slot freed, which is the exhaustion this cap exists to stop.
        if not self.connection_slots.acquire(blocking=False):
            self._refuse_connection(request)
            return
        try:
            super().process_request(request, client_address)
        except RuntimeError:
            # The thread never started, so nothing else will return the slot.
            self.connection_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connection_slots.release()

    def _refuse_connection(self, request: Any) -> None:
        # Non-blocking, because the accept loop must never wait on a peer. A fresh socket's
        # send buffer is empty, so the write lands whole or not at all. Whatever of the request
        # has already arrived is read first, so the close sends FIN rather than an RST that
        # could discard the 503 before the client reads it.
        with contextlib.suppress(OSError):
            request.setblocking(False)
            request.send(
                b"HTTP/1.0 503 Service Unavailable\r\nRetry-After: 1\r\n"
                b"Content-Length: 0\r\nConnection: close\r\n\r\n"
            )
            for _ in range(16):
                if not request.recv(65_536):
                    break
        self.shutdown_request(request)

    def server_close(self) -> None:
        self.stopping.set()
        state = getattr(self.application, "state", None)
        if state is not None and hasattr(state, "session_outline_lock"):
            with state.session_outline_lock:
                outline_worker = state.session_outline_worker
            if outline_worker is not None:
                outline_worker.join()
        with self._row_progress_start:
            self._row_progress_closed.set()
            worker = self._row_progress_worker
        if worker is not None:
            worker.join()
        if getattr(self.application, "warm_row_progress", None) == self.warm_row_progress:
            self.application.warm_row_progress = None
        if self.interaction_prototype is not None:
            self.interaction_prototype.stop()
        # The ticker and any check in flight end with the server, whichever way it stops.
        self.application.live_leases_closed = True
        leases = getattr(self.application, "live_leases", None)
        if isinstance(leases, live_lease.Leases):
            leases.close()
        super().server_close()

    def server_bind(self) -> None:
        # Windows-only socket option, and the complement of the reuse policy
        # rather than an independent switch: Winsock rejects SO_REUSEADDR on a
        # socket already carrying SO_EXCLUSIVEADDRUSE (WSAEINVAL 10022), so both
        # have to come from one decision. Clearing SO_REUSEADDR stops *us* from
        # hijacking someone else's port; this stops anyone else hijacking ours.
        # Gated on this application's config, not the host: reading the host
        # here let a posix-configured application on a Windows host ask for both
        # and fail every bind. Also gated on the constant existing, which it does
        # not on POSIX, where getattr returns None.
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None and not self.allow_reuse_address:
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            except OSError as exc:
                # Bind anyway, but say so: without this option the port can be
                # hijacked, and silently dropping the guarantee is worse than
                # a noisy one-line warning at startup.
                runtime_io.diag(
                    f"Compass: could not claim the port exclusively ({runtime_io.value(exc)}); "
                    "continuing",
                    self.application.diagnostic_sink,
                )
        # Deliberately NOT `super().server_bind()`. `HTTPServer.server_bind`
        # resolves the bind address to a name with `socket.getfqdn()` — a
        # reverse DNS lookup, on the startup path, for a value nothing here
        # reads. Where the resolver has no answer for 127.0.0.1 it does not fail
        # fast, it waits: on the macOS CI runner that was ~17.5s per bind, which
        # is most of what made the macOS test leg take 316s against Ubuntu's 29s,
        # and it is the same stall a person starting the dashboard on a machine
        # with a slow resolver would sit through before the page came up.
        #
        # `server_name` and `server_port` are still set, because the base class
        # promises them; the name is the host as given rather than whatever the
        # resolver would have called it.
        socketserver.TCPServer.server_bind(self)
        # Read off the bound socket rather than the requested address, so a
        # port of 0 reports the port the OS actually gave.
        bound = self.socket.getsockname()
        self.server_name = str(bound[0])
        self.server_port = int(bound[1])


def _session_context(
    application: Any,
    row: dict[str, Any],
    reach: runtime_project_context.PressWindow | None = None,
) -> dict[str, Any]:
    """One session's project context, without refreshing anything.

    `reach` is an Analyze press's own request to read the session's messages back to its window
    start; every other caller leaves it unset and reads the 400,000-byte tail as before.
    """
    context = runtime_project_context.collect(
        application.config,
        application.state,
        [row],
        str(row.get("project_key") or row.get("project") or ""),
        now=application.clock(),
        refresh=False,
        focus=(str(row.get("harness")), str(row.get("sid"))),
        model_consent=False,
        message_reach=reach,
    )
    marked = compass_turns.mark(application.config, application.state, context, [row])
    marked = copied_corrections.mark(marked, [row])
    return codex_holds.mark(application.config, marked)


# An Allow with no `words_destination` at all comes from a page older than the
# binding (regressions major 1, ui5): a tab left open across the upgrade. It
# names no destination, so it binds nothing and is refused. The 79bcedae page
# answers any 409 by drawing the consent card again with a line about tool
# output, so a reader pressed Allow forever. Rendered against this server, the
# one reply that page shows verbatim is a route with no provider, whose `note`
# it draws in the button's place and keeps until its next poll, so the refusal
# is a 400 carrying such a route, and its note says to reload.
# A settings body is a few keys and integers; anything near this is not one.
SETTINGS_BODY_CAP_BYTES = 1024
# The body `--forward-usage` sends is two windows of two numbers, under 200 bytes. A body this
# large is not one, and refusing it on the declared length means nothing bigger is ever read.
CLAUDE_USAGE_BODY_CAP_BYTES = 2048


def published_settings(config: RuntimeConfig) -> dict[str, Any]:
    """Stored preferences and separate route estimates, identical on GET and POST."""
    value, updates_off, readable = settings.preferences(config)
    model = config.claude_reading_model
    learned = context_windows.lookup(
        config,
        context_windows.route_key("claude", model, runtime_reading_route.destination("claude")),
    )
    if learned is not None and not learned.applies(value.analyze_prompt_bytes):
        learned = None
    return {
        "store_readable": readable,
        **settings.published(value),
        "update_check": {
            "disabled": updates_off,
            "default_enabled": runtime_config.UPDATE_CHECK_DEFAULT_ENABLED,
            "cli_disabled": config.update_check_disabled,
        },
        "capacities": {
            "claude": analyze_capacity.preview(
                "claude", model, runtime_observer.CLAUDE_READING_SYSTEM_PROMPT, learned=learned
            ),
            "codex": analyze_capacity.preview("codex", runtime_observer.OBSERVER_MODEL, ""),
        },
    }


PAGE_OUTDATED_REASON = "page-outdated"
PAGE_OUTDATED = (
    "Compass could not confirm what this check would send. No check started. "
    "Reload this page and review What is sent."
)

# The page shows its own copy of this sentence (frontend/src/shell/Notices.tsx), never this one.
LOOPBACK_ONLY_SENTENCE = (
    "This action works only on the computer running Compass, or through an ssh -L tunnel to it. "
    "Through a web proxy or a network address you can read the board but not run it."
)


def _outdated_route(route: runtime_reading_route.Route) -> runtime_reading_route.Route:
    """The route an older page draws as "reload", in place of the one that runs."""
    disabled = route.copy()
    disabled.pop("consent_token", None)
    return {
        **disabled,
        "provider": "",
        "reason": PAGE_OUTDATED_REASON,
        "note": PAGE_OUTDATED,
        "disclosure": "",
        "disclosure_parts": [],
    }


def _latest_revision(entry: annotation_store.Annotation | None) -> int:
    """The number of an entry's latest revision, or 0 where it holds none."""
    return entry["revisions"][-1]["n"] if entry and entry["revisions"] else 0


_with_message_ordinals = focused_reading.with_message_ordinals


# The longest question a cut count may claim. The stdio server reads one frame of
# at most 1 MiB (`mcp_server.MAX_FRAME_BYTES`), so no question it forwards had
# more characters than that.
_ASK_SENT_CHARS_MAX = 1 << 20


class AskText(NamedTuple):
    """A question and its options as the card shows them, and what the card says
    about a cut."""

    question: str
    options: tuple[str, ...]
    question_sent_chars: int | None
    dropped_options: int


def ask_text(payload: dict[str, Any], config: runtime_config.RuntimeConfig) -> AskText | None:
    """The card's text for a register body, or None if the body is unusable.

    The one normaliser for a question and its options: `records.cut_text`, which
    redacts the whole text before it cuts and keeps every cut inside its cap. The
    stdio server sends its strings uncut, runs that same function on them, and
    withdraws a question whose registered text differs from its own, so the label a reader
    clicks is the string the session gets back. A test double of this route
    calls this rather than copying it.

    Past `ask_max_options` the leading options are kept rather than a sample,
    and an option that bounds to empty refuses the whole request rather than
    being dropped. Both follow from the answer being an index: the asking peer
    resolves it against its own copy of the list, so keeping a prefix stays
    aligned with that copy while dropping a member from the middle would
    silently shift every later index onto the wrong option.

    A non-string question or option is refused rather than coerced.
    `rows.safe_text` does `str(value or "")`, so it does not fail on one:
    `[{"a": 1}]` published the label `{'a': 1}`, and falsiness rather than type
    decided the rest, which is why `[1, 2]` was accepted while `[0, 1]` was
    refused. The answer is an index into this tuple, so a stringified option is
    a choice the asking session never offered.
    """
    raw_question = payload.get("question")
    raw_options = payload.get("options")
    if not isinstance(raw_question, str) or not isinstance(raw_options, list):
        return None
    whole = config.ask_body_cap_bytes
    question, cut = records.cut_text(raw_question, config.ask_question_cap_chars, whole)
    offered = raw_options[: config.ask_max_options]
    if not all(isinstance(item, str) for item in offered):
        return None
    options = tuple(
        records.cut_text(item, config.ask_option_cap_chars, whole)[0] for item in offered
    )
    # Two is the floor for a question worth putting on the board: one option is
    # not a choice, and nothing can be rendered from an empty list. Two options
    # the cut made identical are refused too: a reader cannot tell the buttons
    # apart, and the asking session cannot tell the answers apart.
    if not question or len(options) < 2 or not all(options) or len(set(options)) != len(options):
        return None
    return AskText(
        question=question,
        options=options,
        question_sent_chars=_ask_sent_chars(
            payload.get("question_sent_chars"), cut=cut, arrived=len(raw_question.strip())
        ),
        # Leading options are kept, so the dropped ones are the tail: the card
        # says how many rather than leaving a reader to think the session
        # offered only these.
        dropped_options=len(raw_options) - len(options),
    )


def _ask_sent_chars(claim: Any, *, cut: bool, arrived: int) -> int | None:
    """How many characters the session's question had, when this route cut it.

    None unless the question's made-safe text was past the cap, so a card never
    reports a cut nobody made: a sender cannot claim one by ending a short
    question in "…". Otherwise the length that arrived, which is the whole
    question since the stdio server sends it uncut. A sender's own
    `question_sent_chars` is taken only where it is larger and no larger than
    one frame, for a client that cut before sending. Any local process can post
    a question, so that is consistency with a real cut rather than proof of
    where the number came from. A bool is refused although it is an int, for
    the reason `/api/answer` gives.

    It can be under the cap: redacting a short credential lengthens it, so a
    question the session sent at 1,995 characters can still be cut. The page
    words that case by comparing this with the text it shows.
    """
    if not cut:
        return None
    if isinstance(claim, int) and not isinstance(claim, bool) and claim <= _ASK_SENT_CHARS_MAX:
        return max(arrived, claim)
    return arrived


_LEASE_ACTIONS = frozenset({"start", "beat", "confirm", "stop"})
_TAB_ID_CAP = 128


def _lease_request(payload: Any, identity_cap: int) -> tuple[str, str, str, str, bool, str] | None:
    """A lease request's fields, or None when any is missing, mistyped or unbounded.

    The final fields are what the action carries (`visible` or `answer == "yes"`) and
    the validated holder kind. Only start uses kind; later actions preserve ownership.
    """
    if not isinstance(payload, dict):
        return None
    harness, sid, tab, action = (payload.get(k) for k in ("harness", "sid", "tab_id", "action"))
    if not (
        isinstance(harness, str)
        and isinstance(sid, str)
        and isinstance(tab, str)
        and isinstance(action, str)
        and harness
        and sid
        and tab
    ):
        return None
    if (
        action not in _LEASE_ACTIONS
        or len(tab) > _TAB_ID_CAP
        or len(f"{harness}:{sid}") > identity_cap
    ):
        return None
    if action == "confirm" and payload.get("answer") not in {"yes", "no"}:
        return None
    visible = payload.get("visible", True)
    kind = payload.get("holder_kind", "browser")
    if (
        (action in {"start", "beat"} and not isinstance(visible, bool))
        or not isinstance(kind, str)
        or kind not in {"browser", "terminal"}
    ):
        return None
    extra = bool(visible) if action in {"start", "beat"} else payload.get("answer") == "yes"
    return harness, sid, tab, action, extra, kind


def _lease_answer(
    leases: live_lease.Leases,
    harness: str,
    sid: str,
    tab: str,
    action: str,
    extra: bool,
    holder_kind: str = "browser",
    *,
    prepare: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The lease's answer to one request already read and bounded."""
    if action == "start":
        return leases.start(
            harness, sid, tab, visible=extra, holder_kind=holder_kind, prepare=prepare
        )
    if action == "beat":
        return leases.beat(harness, sid, tab, visible=extra)
    if action == "confirm":
        return leases.confirm(harness, sid, tab, yes=extra)
    return leases.stop(harness, sid, tab)


_LEASES_LOCK = threading.Lock()


def _lease_row(application: Any, harness: str, sid: str) -> dict[str, Any] | None:
    """The row for a lease, or a marker where the board lists the session twice.

    Which of two rows is the session is not known, so the ticker skips the check and keeps the lease
    rather than ending it as though the session had gone.
    """
    for show_all in (False, True):
        _, body = application.collect_json(show_all=show_all)
        rows = [
            row
            for row in board_explanations.expand(json.loads(body))["sessions"]
            if row.get("harness") == harness and row.get("sid") == sid
        ]
        if rows:
            return (
                rows[0] if len(rows) == 1 else {"harness": harness, "sid": sid, "ambiguous": True}
            )
    return None


def _published_row_of(application: Any, harness: str, sid: str) -> dict[str, Any] | None:
    """This session's row as the board publishes it, which is after `_apply_overlays`.

    The default variant first, which is warm within `collect_memo_sec`, and the all-sessions one
    only when the default lacks the row.
    """
    for show_all in (False, True):
        _, body = application.collect_json(show_all=show_all)
        rows = [
            row
            for row in board_explanations.expand(json.loads(body))["sessions"]
            if row.get("harness") == harness and row.get("sid") == sid
        ]
        if rows:
            return rows[0] if len(rows) == 1 else None
    return None


def _lease_inputs(
    application: Any, harness: str, sid: str, row: Mapping[str, Any]
) -> live_lease.Inputs | None:
    """What one Live monitor check reads for a session: transcript, record, goal, estimate."""
    config = application.config
    if not config.annotations_enabled:
        return None
    transcript = runtime_observer.resolve_transcript(config, application.state, harness, sid)
    if not transcript:
        return None
    entry = annotation_store.find(annotation_store.active(config, application.state), harness, sid)
    saved = live_estimate.saved_intent(row)
    facts = _facts_of(_session_context(application, dict(row)))
    floor = annotation_store.direction_floor(entry, row)
    estimate = live_estimate.for_session(
        config,
        row,
        transcript,
        facts,
        floor=floor,
        now=application.clock(),
        remotes=application.state.ci_remotes,
    )
    words = " ".join(part for part in (saved.goal, *saved.lines) if part.strip())
    return live_lease.Inputs(transcript, facts, words if saved.saved else "", estimate)


def _held_leases(application: Any, keys: frozenset[str]) -> None:
    """Tell the transcript owner map which Claude ids a lease holds, so their history stays."""
    application.state.claude_lease_sids = frozenset(
        sid for harness, _, sid in (key.partition(":") for key in keys) if harness == "claude"
    )


def _live_leases(application: Any) -> live_lease.Leases:
    """The application's lease table, made on first use."""
    with _LEASES_LOCK:
        if not isinstance(application.live_leases, live_lease.Leases):
            application.live_leases = live_lease.Leases(
                application.config,
                clock=application.clock,
                row_for=lambda harness, sid: _lease_row(application, harness, sid),
                inputs_for=lambda harness, sid, row: _lease_inputs(application, harness, sid, row),
                diagnostic_sink=application.diagnostic_sink,
                # A table made after the server closed runs no ticker.
                start_thread=not application.live_leases_closed,
                on_held=lambda keys: _held_leases(application, keys),
            )
        leases: live_lease.Leases = application.live_leases
        return leases


def _with_lease(
    application: Any, context: dict[str, Any], rows: list[dict[str, Any]], focus: tuple[str, str]
) -> dict[str, Any]:
    """The focused session's Live monitor lease, on `sources.work` and on no row.

    Read with the row's own `ended_at`, which is after the overlay pass, so a session that has
    ended ends its lease here as it does on the ticker's next pass.
    """
    harness, sid = focus
    if harness != live_lease.HARNESS:
        return context
    row = next((r for r in rows if (r.get("harness"), r.get("sid")) == focus), None)
    if row is None:
        return context
    published = _live_leases(application).state(harness, sid, ended=bool(row.get("ended_at")))
    return _attach_lease(context, published)


def _attach_lease(context: dict[str, Any], published: Mapping[str, Any]) -> dict[str, Any]:
    raw_sources = context.get("sources")
    sources: dict[str, Any] = raw_sources if isinstance(raw_sources, dict) else {}
    raw_work = sources.get("work")
    work: dict[str, Any] = dict(raw_work) if isinstance(raw_work, dict) else {}
    work["live_monitor"] = published
    return {**context, "sources": {**sources, "work": work}}


def _remember_progress(
    application: Any,
    row: dict[str, Any],
    memo: row_progress.Memo | None,
    on_progress_change: Callable[[], None] | None,
) -> None:
    changed = row_progress.remember(
        application.config, application.state, row_progress.identity(row), memo
    )
    if on_progress_change is None:
        if changed or (memo and memo.token != row.get("stored_progress")):
            application.snapshot.progress_changed()
    elif changed:
        on_progress_change()


def _drift_context(context: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Keep the focused scan and other inputs shared by derivation and the cache key."""
    raw_sources = context.get("sources")
    sources = raw_sources if isinstance(raw_sources, dict) else {}
    raw_work = sources.get("work")
    work = raw_work if isinstance(raw_work, dict) else {}
    raw_semantic = context.get("semantic")
    semantic = raw_semantic if isinstance(raw_semantic, dict) else {}
    work_inputs = {
        key: work.get(key) for key in ("omitted", "line_requests", "analysis_levels", "live_levels")
    }
    scan = drift_view.work_row(context, "tool_reports", row)
    work_inputs["tool_reports"] = [scan] if scan is not None else []
    monitor = work.get("live_monitor")
    work_inputs["live_monitor"] = (
        {"on": monitor.get("on"), "level": monitor.get("level")}
        if isinstance(monitor, dict)
        else None
    )
    return {
        "semantic": {"facts": semantic.get("facts")},
        "sources": {"work": work_inputs},
    }


def _cites_helper(row: dict[str, Any], context: dict[str, Any]) -> bool:
    assessment = runtime_records.as_dict(row.get("annotation_assessment"))
    if assessment.get("revision_read") != row.get("annotation_revision"):
        return False
    ids = {
        f["fact_id"]
        for f in _facts_of(context)
        if isinstance(f, dict)
        and f.get("subject") == "helper"
        and isinstance(f.get("fact_id"), str)
    }
    return bool(ids) and any(
        runtime_reading.is_outcome_line(key)
        and isinstance(line, dict)
        and line.get("result") == runtime_reading.RESULT_CONSISTENT
        and isinstance(line.get("cites"), (list, tuple))
        and any(isinstance(c, str) and c in ids for c in line["cites"])
        for key, line in runtime_records.as_dict(assessment.get("criteria")).items()
    )


def _replay_helpers(
    application: Any, row: dict[str, Any], context: dict[str, Any], path: str | None = None
) -> dict[str, str]:
    if not _cites_helper(row, context):
        return {}
    lines = tuple(
        str(row.get(f"annotation_line_{i}") or "")
        for i in range(1, runtime_reading.MAX_OUTCOME_LINES + 1)
    )
    return runtime_project_context.local_helpers(
        application.config, application.state, row, _facts_of(context), lines, path=path
    )


def _helper_sources(
    application: Any, focus: tuple[str, str]
) -> tuple[row_progress.Transcript, ...]:
    config, state = application.config, application.state
    harness, sid = focus
    path = runtime_observer.resolve_transcript(config, state, harness, sid)
    if not path:
        return ()
    children = (
        runtime_observer.codex_child_rollouts(config, state, path)
        if harness == "codex"
        else runtime_project_context._subagent_transcripts(path)  # noqa: SLF001 - stamp exactly the streams the join reads
    )
    stamps = []
    for source in (path, *children):
        stamp = row_progress.transcript(source)
        if stamp is None:
            return ()
        stamps.append(stamp)
    return tuple(stamps)


def _with_drift_view(  # noqa: C901, PLR0913 - the panel needs the exact record page used for numbering
    application: Any,
    context: dict[str, Any],
    payload: dict[str, Any],
    focus: tuple[str, str],
    project: str,
    cursor_key: bytes,
    transcript_at_start: row_progress.Transcript | None = None,
    *,
    panel_page: dict[str, Any] | None = None,
    on_progress_change: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """The focused session's Drift card answer and the source of the Sessions progress memo.

    The page's own derivation (`drift_view`), held to the page by a parity check, so a terminal
    prints what the card shows and not what the server's published fields alone would say: a level
    the page withholds, a departure it demotes, an earlier departure it keeps in view. The
    reading route's `_session_context` still receives no level
    ([DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)).

    Called after `_with_lease`, because the view reads the lease, the levels and the line requests,
    and after the copied and Compass-turn marks and the ordinals, because it counts and numbers the
    facts as marked. Unlike `_with_levels` it has no harness gate: Codex gets its line states,
    departures and earlier departures, and no level, which is what the page shows for the same
    reading. It can never cost the page its context: a view it cannot derive is explicitly
    unavailable.
    """

    def attach(view: dict[str, Any]) -> dict[str, Any]:
        raw_sources = context.get("sources")
        sources = raw_sources if isinstance(raw_sources, dict) else {}
        raw_work = sources.get("work")
        work = dict(raw_work) if isinstance(raw_work, dict) else {}
        work["drift_views"] = [copy.deepcopy(view)]
        return {**context, "sources": {**sources, "work": work}}

    harness, sid = focus
    unavailable = {"harness": harness, "sid": sid, "state": "unavailable"}
    matching = [
        row
        for row in payload.get("sessions", [])
        if row.get("harness") == harness
        and row.get("sid") == sid
        and project
        in {str(row.get("project_key") or row.get("project") or ""), str(row.get("project") or "")}
    ]
    if len(matching) != 1:
        shown_harness, shown_sid = runtime_project_context.masked_focus(focus)
        return attach(
            {
                **unavailable,
                "harness": shown_harness,
                "sid": shown_sid,
                "reason": "identity-not-unique",
            }
        )
    row = matching[0]
    record: list[dict[str, Any]] | None = None
    try:
        page = _record_page(
            application,
            matching,
            harness,
            sid,
            cursor_key=cursor_key,
            limit=record_pages.PAGE_SIZE,
            before=None,
        )
        record = page["entries"] if page.get("state") == "ok" else None
        if panel_page is not None and record is not None:
            panel_page.update(page)
    except Exception as exc:  # noqa: BLE001 - the page without its record still shows the context
        runtime_io.diag(
            f"Compass: the session record could not be read for the drift view "
            f"({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )
    try:
        # Pass the exact derivation inputs as well as digesting them. Collector age/turn clocks
        # must not rebuild an unchanged reading, and a new dependency must enter this projection.
        session, inputs = row_progress.derive_inputs(row, payload)
        keyed_context = _drift_context(context, row)
        # Assignments can change while every published fact stays the same.
        assessment = row.get("annotation_assessment")
        sources = _helper_sources(application, focus) if _cites_helper(row, context) else ()
        digest = hashlib.sha256(
            json.dumps([session, inputs, keyed_context, record, sources], sort_keys=True).encode()
        ).hexdigest()
        state = application.state
        with state.drift_view_lock:
            view = state.drift_view_cache.get(digest)
        if view is None:
            helpers = _replay_helpers(application, row, context, sources[0].path) if sources else {}
            if sources and sources != _helper_sources(application, focus):
                helpers = {}
            view = drift_view.derive(
                json.loads(json.dumps(session)), inputs, keyed_context, record, helper_lines=helpers
            )
            with state.drift_view_lock:
                runtime_state.bounded_put(
                    state.drift_view_cache,
                    digest,
                    view,
                    limit=min(128, application.config.max_cache_entries),
                )
        if isinstance(assessment, dict) and any(
            isinstance(f, dict) and f.get("subject") == "helper" for f in _facts_of(context)
        ):
            view = {**view, "read_at": assessment.get("read_at")}
        memo = None
        if transcript_at_start is not None:
            memo = row_progress.make_memo(
                row,
                row_progress.key(row, session, inputs),
                transcript_at_start,
                row_progress.token(view) if record is not None else None,
                application.clock(),
                on_track=record is not None and row_progress.stored_on_track(view),
            )
    except Exception as exc:  # noqa: BLE001 - an unavailable view costs no context
        memo = None
        view = {**unavailable, "reason": "derivation-failed"}
        runtime_io.diag(
            f"Compass: the drift view could not be derived ({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )

    try:
        _remember_progress(application, row, memo, on_progress_change)
    except Exception as exc:  # noqa: BLE001 - a board update cannot undo the page's answer
        runtime_io.diag(
            f"Compass: row progress could not be updated ({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )
    return attach(view)


def _with_levels(
    application: Any,
    context: dict[str, Any],
    rows: list[dict[str, Any]],
    focus: tuple[str, str],
    project: str,
    *,
    with_live: bool = True,
) -> dict[str, Any]:
    """The focused session's project context with its two drift levels (DRC-4696, DRC-4695).

    On this route alone, the page's: `_session_context` is what the reading
    route and the unasked lane read, and neither is given a level (item 5 of
    [DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)).
    With annotations off there are no saved words to estimate against, and no
    reading either.
    """
    config = application.config
    harness, sid = focus
    # The project too, as `project_context` selects it: under another project the
    # context holds none of the session's facts, so its later directions read none.
    matching = [
        r
        for r in rows
        if r.get("harness") == harness
        and r.get("sid") == sid
        and project
        in {str(r.get("project_key") or r.get("project") or ""), str(r.get("project") or "")}
    ]
    if (
        harness not in live_estimate.HARNESSES
        or not config.annotations_enabled
        or len(matching) != 1
    ):
        return context
    row = matching[0]
    entry = annotation_store.find(annotation_store.active(config, application.state), harness, sid)
    floor = annotation_store.direction_floor(entry, row)
    raw_sources = context.get("sources")
    sources: dict[str, Any] = raw_sources if isinstance(raw_sources, dict) else {}
    raw_work = sources.get("work")
    work: dict[str, Any] = dict(raw_work) if isinstance(raw_work, dict) else {}
    work.update(focused_reading.stored_work(application, context, row, entry))
    transcript = (
        runtime_observer.resolve_transcript(config, application.state, harness, sid)
        if with_live
        else None
    )
    if transcript:
        live = live_estimate.for_session(
            config,
            row,
            transcript,
            _facts_of(context),
            floor=floor,
            now=application.clock(),
            remotes=application.state.ci_remotes,
        )
        work["live_levels"] = [live]
    return {**context, "sources": {**sources, "work": work}}


def assemble_project_drift(  # noqa: PLR0913 - the background pass batches progress changes
    application: Any,
    collected: dict[str, Any],
    project: str,
    focus: tuple[str, str] | None,
    cursor_key: bytes,
    *,
    refresh: bool = False,
    model_consent: bool = False,
    goal_call: reading_policy.GoalCall | None = None,
    with_lease: bool = True,
    panel_page: dict[str, Any] | None = None,
    on_progress_change: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Assemble the page context, including its focused reading view when requested.

    Marks and ordinals precede levels and lease state. The view then merges the newest record
    page. The reading route's `_session_context` still receives no levels.
    """
    rows = collected["sessions"]
    transcript_at_start = None
    if focus is not None and collected.get("annotate") and not collected.get("annotate_unreadable"):
        matching = [row for row in rows if row_progress.identity(row) == focus]
        if len(matching) == 1 and row_progress.eligible(matching[0]):
            path = runtime_observer.resolve_transcript(
                application.config, application.state, *focus
            )
            transcript_at_start = row_progress.transcript(path) if path else None
    result = runtime_project_context.collect(
        application.config,
        application.state,
        rows,
        project,
        now=application.clock(),
        refresh=refresh,
        focus=focus,
        model_consent=model_consent,
        goal_call=goal_call,
        # A pending summary previews history and saves it only with the accepted family.
        update_history=with_lease and panel_page is None and goal_call is None,
    )
    result = copied_corrections.mark(result, rows)
    result = codex_holds.mark(application.config, result, publish_versions=True)
    if focus is not None:
        result = compass_turns.mark(
            application.config,
            application.state,
            result,
            [row for row in rows if (row.get("harness"), row.get("sid")) == focus],
        )
        result = _with_message_ordinals(application, result, focus)
        result = _with_levels(application, result, rows, focus, project, with_live=with_lease)
        if with_lease:
            result = _with_lease(application, result, rows, focus)
        result = _with_drift_view(
            application,
            result,
            collected,
            focus,
            project,
            cursor_key,
            transcript_at_start,
            panel_page=panel_page,
            on_progress_change=on_progress_change,
        )
    return result


class FooterMonitorSource:
    """The footer's serving-only bridge to existing monitor leases."""

    def __init__(self, application: Any) -> None:
        self.application = application

    def state(self, row: Mapping[str, Any]) -> Mapping[str, Any]:
        leases = self.application.live_leases
        if leases is None:
            return {"on": False}
        published: Mapping[str, Any] = leases.state(
            str(row["harness"]), str(row["sid"]), ended=bool(row.get("ended_at"))
        )
        return published


def _read_ci(
    application: Any,
    row: dict[str, Any],
    entry: annotation_store.Annotation,
    transcript: str,
    facts: list[Any],
    hooks: runtime_reading_jobs.Hooks,
) -> dict[str, Any] | None:
    """`_bind_and_read_ci`, which can never cost the reader their reading.

    The checks are an extra read beside the one the reader pressed for, and a reading's capacity
    is spent after this returns, so an unexpected failure here is no reason to lose the press.
    """
    try:
        return _bind_and_read_ci(application, row, entry, transcript, facts, hooks)
    except Exception as exc:  # noqa: BLE001 - the read is best effort; the reading goes ahead without it
        runtime_io.diag(
            f"Compass: the pull request check read failed ({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )
        return None


def _bind_and_read_ci(
    application: Any,
    row: dict[str, Any],
    entry: annotation_store.Annotation,
    transcript: str,
    facts: list[Any],
    hooks: runtime_reading_jobs.Hooks,
) -> dict[str, Any] | None:
    """The bound pull request's CI checks, read from GitHub or GitLab on this press, or None.

    Runs only inside an admitted Analyze job, so the pause, the cap and `--no-observer-model`
    have already refused the press before this launches anything, and `ci_read.setting` is
    the off switch beside them. Nothing here is reached from the Live monitor, the live
    estimate, a summary, the unasked lane or `--diagnose`.
    [DEC-30](docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)
    """
    config = application.config
    harness = str(row.get("harness"))
    if config.model_calls_disabled or ci_read.setting(config) != ci_read.SETTING_ON:
        return None
    folder = (
        runtime_project_context.session_folder(config, application.state, harness, transcript)
        if transcript
        else ""
    )
    identity = ci_read.probe_session(config, folder)
    links, pushes = (
        ci_read.scan_records(config, transcript) if harness == "claude" and transcript else ((), ())
    )
    goal = row.get("session_goal")
    revisions = entry["revisions"]
    binding = ci_read.bind(
        [
            str(goal.get("text") or "") if isinstance(goal, dict) else "",
            str(revisions[-1]["goal"]) if revisions else "",
        ],
        links,
        pushes,
        (identity.host, identity.repository) if identity else ("", ""),
    )
    # Last, so a Cancel that landed while the folder and the records were read launches nothing.
    if binding is None or hooks.cancelled():
        return None
    if not folder:
        # No recorded folder means no commit to match the pull request's head to, so nothing a
        # launch could read would settle anything. Said, rather than left to look like no read.
        return ci_read.refused(
            binding,
            ci_read.ERROR_NO_FOLDER,
            session_head="",
            caution=False,
            now=application.clock(),
        )
    if identity is None:
        # A folder whose commit cannot be read never matches the pull request's head, so a launch
        # could settle nothing either. Said, rather than left to look like a read that found no
        # pass.
        return ci_read.refused(
            binding,
            ci_read.ERROR_NO_COMMIT,
            session_head="",
            caution=False,
            now=application.clock(),
        )
    written = (
        str(fact.get("summary") or "")
        for fact in facts
        if isinstance(fact, dict)
        and fact.get("type") == runtime_reading.TOOL_REPORT_TYPE
        and fact.get("subject") == runtime_reading.WRITE_SUBJECT
    )
    return ci_read.read(
        binding,
        session_head=identity.head,
        caution=ci_read.changed_ci_configuration(written),
        now=application.clock(),
        floor=ci_read.FLOOR,
        on_spawn=hooks.ci_spawned,
        # A merged pull request counts when its merge commit is in the folder's own history: a
        # stack merged into the session's branch has a head no folder will ever be on again.
        contains=lambda commit: git_status.is_ancestor(
            folder, commit, identity.head, timeout_sec=config.git_probe_timeout_sec
        ),
    )


# One sentence per refusal a direction lookup gives, for pages that predate its token.
_DIRECTION_WHY = {
    "out_of_reach": "Compass's search stopped before reaching that direction "
    "in the session's record. Nothing was opened.",
    "changed": "The session wrote to its record while Compass was reading it. "
    "Nothing was opened. Press again.",
    "not_found": "Compass could not find that later direction "
    "in the session's current record. Nothing was opened.",
}


def _prompt_facts(
    application: Any,
    row: Mapping[str, Any],
    facts: list[Any],
    coverage: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Verify this session's person words from the native source when the menu opens."""
    harness, sid = str(row.get("harness") or ""), str(row.get("sid") or "")
    wanted = {"harness": harness, "sid": sid}
    path = runtime_observer.resolve_transcript(application.config, application.state, harness, sid)
    if not path:
        source = []
    elif harness == "codex":
        source = codex_goal_sources.prompt_facts(
            application.config, application.state, path, sid, coverage
        )
    else:
        source = runtime_project_context.transcript_user_facts(
            application.config,
            application.state,
            path,
            harness,
            sid,
            goal_choices=True,
            coverage=coverage,
        )
    copied_ids = {
        fact.get("fact_id")
        for fact in facts
        if isinstance(fact, dict)
        and fact.get(runtime_reading.COPIED_FLAG) is True
        and fact.get("source_session") == wanted
    }
    ambiguous = coverage.pop("ambiguous_facts", []) if coverage is not None else []
    marked = copied_corrections.mark({"semantic": {"facts": [*source, *ambiguous]}}, [row])
    sources, versions = codex_holds.classify_facts(
        application.config,
        marked["semantic"]["facts"],
        focused_sid=sid if coverage is not None and harness == "codex" else None,
    )
    if coverage is not None and sid in versions:
        coverage["hold_version"] = versions[sid]

    def eligible(items: list[Any]) -> list[dict[str, Any]]:
        return [
            fact
            for fact in items
            if fact.get("source_session") == wanted
            and fact.get("fact_id") not in copied_ids
            and fact.get(codex_holds.HELD_FLAG) is not True
            and runtime_reading.author_of(fact) == runtime_reading.AUTHOR_PERSON
        ]

    if coverage is not None and annotation_store.prompt_choices(
        row,
        eligible(sources[len(source) :]),
        application.config.annotation_goal_cap_chars,
    ):
        coverage["ambiguous"] = True
    return eligible(sources[: len(source)])


def _with_prompt_choices(
    application: Any,
    context: dict[str, Any],
    rows: list[dict[str, Any]],
    focus: tuple[str, str],
    project: str,
) -> dict[str, Any]:
    """The focused session's own prompts a reader may adopt, as `prompt_choices` (Q7).

    Before `for_page`, which drops each message's whole words: the choices
    are built from them here, clipped to the goal's cap, and the words
    themselves still never reach the page. `[]` when annotations are off, on a
    harness no prompt is adopted from, or when the row is not in this project.
    """
    harness, sid = focus
    matching = [
        r
        for r in rows
        if r.get("harness") == harness
        and r.get("sid") == sid
        and project
        in {str(r.get("project_key") or r.get("project") or ""), str(r.get("project") or "")}
    ]
    coverage: dict[str, Any] = {"state": "unavailable", "bound": None}
    choices = (
        annotation_store.prompt_choices(
            matching[0],
            _prompt_facts(application, matching[0], _facts_of(context), coverage),
            application.config.annotation_goal_cap_chars,
        )
        if application.config.annotations_enabled and len(matching) == 1
        else []
    )
    latest = (
        _latest_prompt_offer(application, matching[0])
        if application.config.annotations_enabled and len(matching) == 1
        else None
    )
    return {
        **context,
        "prompt_choices": sorted(choices, key=lambda choice: -choice["at"]),
        "prompt_scan": {
            "state": coverage["state"],
            "bound": coverage["bound"],
            **({"ambiguous": True} if coverage.get("ambiguous") else {}),
        },
        **({"prompt_hold_version": coverage["hold_version"]} if "hold_version" in coverage else {}),
        **({"latest_prompt": latest} if latest is not None else {}),
    }


def _latest_codex_source(application: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    sid = str(row["sid"])
    path = runtime_observer.resolve_transcript(application.config, application.state, "codex", sid)
    if path is None:
        return None
    fact = codex_goal_sources.latest(application.config, path, sid, row)
    if fact is None:
        return None
    marked = copied_corrections.mark({"semantic": {"facts": [fact]}}, [row])
    (source,) = marked["semantic"]["facts"]
    return (
        cast("dict[str, Any]", source)
        if runtime_reading.author_of(source) == runtime_reading.AUTHOR_PERSON
        else None
    )


def _latest_prompt_offer(application: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    """Verify the focused fallback when the passive row cannot name its native source."""
    if (
        row.get("harness") != "codex"
        or row.get("prompt_states_work") is not True
        or row.get("first_prompt_control") is True
        or annotation_store.prompt_candidate(row, "first-prompt")[1] is not None
        or annotation_store.prompt_candidate(row, "latest-prompt")[1] is not None
    ):
        return None
    displayed = runtime_reading.valid_prompt_time(row.get("prompt_at"))
    if displayed is None or not isinstance(row.get("title"), str) or not row["title"].strip():
        return None
    sid = str(row["sid"])
    source = codex_holds.fact_reference(_latest_codex_source(application, row), sid)
    if source is None:
        return None
    windows = codex_holds.for_session(application.config, sid)
    displayed_ref: codex_holds.NativeReference = {**source, "at": displayed}
    if codex_holds.held(windows, source) or codex_holds.held(windows, displayed_ref):
        return None
    return {
        "text": row["title"],
        "at": source["at"],
        "displayed_at": displayed,
        "hold_version": codex_holds.version(windows),
    }


def _adopted_goal_sources(
    application: Any, row: dict[str, Any], path: str, revision: Mapping[str, Any]
) -> list[dict[str, Any]]:
    config, state = application.config, application.state
    harness, sid = str(row["harness"]), str(row["sid"])
    facts = (
        codex_goal_sources.prompt_facts(config, state, path, sid)
        if harness == "codex" and revision.get("goal_source_digest")
        else runtime_project_context.transcript_user_facts(
            config, state, path, harness, sid, goal_choices=True
        )
    )
    marked = copied_corrections.mark({"semantic": {"facts": facts}}, [row])
    return codex_holds.mark_facts(config, marked["semantic"]["facts"])


_press_content = runtime_reading_route.press_content
_analysis_levels = focused_reading.analysis_levels
_facts_of = focused_reading.facts_of
_line_requests = focused_reading.line_requests
_record_page = focused_reading.record_page
_request_sources = focused_reading.request_sources
_scan_of = runtime_project_context.scan_of
_command_counts_of = runtime_project_context.command_counts_of
_helper_counts_of = runtime_project_context.helper_counts_of


class _RequestHandler(BaseHTTPRequestHandler):
    server: CompassHTTPServer
    # Loopback-origin requests only: the Host check defeats DNS rebinding,
    # the Origin check defeats cross-site fetch()es from web pages (both
    # reach 127.0.0.1-bound servers through the victim's browser).
    LOCAL_HOSTS: ClassVar[set[str]] = {"127.0.0.1", "localhost", "::1"}

    # Per socket operation, not per request: `StreamRequestHandler.setup` applies it, so a
    # connection that sends nothing, or stops partway through its request, ends and returns
    # its slot. Between Paseo requests the shorter idle limit applies. The two
    # long-lived routes only write (SSE sets its own equal `stream_write_timeout_sec`, the
    # terminal socket reads only when `select` says a frame arrived); and an ask poll's
    # 10-second hold is a wait on a condition, off the socket.
    timeout = 10.0

    # The whole request, line, headers and any body, must arrive within this many seconds of
    # acceptance or the first byte after a kept response. `timeout`
    # alone bounds each wait, so a peer sending a byte inside every wait kept its slot for as
    # long as it liked, and 64 of them held the board. Every caller writes its request at once:
    # hooks, the MCP server, the terminal client and the status line's 128 KiB usage receipt over
    # loopback; the page's largest body is a copied correction (about 118 KB), which a slow
    # remote link delivers within the deadline at about 4 KB/s. Only reading is bounded: a
    # stream, the terminal socket and an ask poll's hold all begin after the request is read,
    # and none of them reads `rfile` again.
    REQUEST_DEADLINE_SEC: ClassVar[float] = 30.0

    # Each of these is a single value. `headers.get` answers with the first of a repeated
    # field, so a second copy could say one thing to a proxy and another to this gate.
    SINGLE_ADMISSION_HEADERS: ClassVar[tuple[str, ...]] = (
        "Host",
        "Origin",
        "Sec-Fetch-Site",
        "Sec-Fetch-Mode",
        "Sec-Fetch-Dest",
    )

    # A request that passed through a proxy is not a loopback request, whatever socket it
    # arrived on and whatever Host the proxy forwarded.
    PROXY_HEADERS: ClassVar[frozenset[str]] = frozenset({"forwarded", "via", "x-real-ip"})

    # How much of a POST body to discard on refusal or shutdown. This covers
    # every accepted payload without letting a declared length force an unbounded read.
    REJECT_DRAIN_CAP_BYTES: ClassVar[int] = 1 << 20

    # How long to spend draining a rejected body. Bounded in time as well as in
    # bytes: a peer may declare a length it never sends, which a limit test does
    # on purpose and a hostile client would do to stall a handler.
    REJECT_DRAIN_SECONDS: ClassVar[float] = 0.25

    # The store's token for the settlement a Keep press wrote, or None when the
    # press carried none. Reset per request: a kept-alive connection reuses
    # this handler for the next one.
    _keep_outcome: str | None = None
    _reading_adoption_receipt: dict[str, int] | None = None
    _keep_at: float | None = None
    _press_revision: int | None = None
    _long_press_row: dict[str, Any] | None = None

    # Body bytes this request has already taken off the wire. Reset per request,
    # and a class default so a handler-level test that calls one method directly
    # still has it.
    _body_consumed: int = 0

    _paseo_slot = False
    _paseo_requested = False

    class _ResponseDisconnectError(Exception):
        """Unwind the route without running work that depends on a delivered reply."""

    class _ShortBodyError(Exception):
        """EOF before Content-Length, even if the prefix parses as valid JSON."""

    def setup(self) -> None:
        super().setup()
        self.rfile.close()  # the plain reader, never read from; the socket stays open
        self._reader = _DeadlineSocketIO(self.connection, self.REQUEST_DEADLINE_SEC)
        self.rfile = io.BufferedReader(self._reader)

    def handle(self) -> None:
        try:
            while True:
                # Only a framed reply can opt back in through send_header. The default
                # stays HTTP/1.0 even on the second request, including errors and streams.
                self.close_connection = True
                self.handle_one_request()
                if self.close_connection:
                    return
                # The next line may already be buffered. Replacing the reader or
                # waiting on the socket alone would lose it or time it out.
                self._reader.restart(runtime_config.PASEO_IDLE_SEC)
                try:
                    if not cast("io.BufferedReader", self.rfile).peek(1):
                        return
                except OSError:
                    return
                self._reader.restart(self.REQUEST_DEADLINE_SEC)
        except self._ResponseDisconnectError:
            self.close_connection = True
            print("Client disconnected during response.", file=sys.stderr)
        except self._ShortBodyError:
            self.send_error(400, "Incomplete request body. Resend the full body.")
        finally:
            if self._paseo_slot:
                self.server.paseo_slots.release()

    def _paseo_keep_alive(self) -> bool:
        return (
            self.headers.get_all(runtime_config.PASEO_CLIENT_HEADER)
            == [runtime_config.PASEO_CLIENT_VALUE]
            and self.request_version == "HTTP/1.1"
            and [v.lower() for v in self.headers.get_all("Connection", [])] == ["keep-alive"]
            and self.headers.get_all("Host") == [f"127.0.0.1:{self.server.server_port}"]
            and self._direct_loopback()
            and "Origin" not in self.headers
            and "User-Agent" not in self.headers
            and not any(name.lower().startswith("sec-fetch-") for name in self.headers)
        )

    def _framed_request(self) -> bool:
        lengths = self.headers.get_all("Content-Length", [])
        if self.command == "POST":
            # do_POST refuses transfer coding before dispatch, including on reuse.
            return "Transfer-Encoding" in self.headers or (
                len(lengths) == 1 and re.fullmatch(r"[0-9]+", lengths[0].strip(" \t")) is not None
            )
        return "Transfer-Encoding" not in self.headers and lengths in ([], ["0"])

    def _read_body(self, length: int) -> bytes:
        """Read a declared body, remembering how much of it is now gone.

        Every refusal that follows a successful read used to re-drain the same
        bytes: `_drain_body` reads Content-Length again, the peer has nothing
        left to send, and `read1` blocks until REJECT_DRAIN_SECONDS gives up. So
        a validation 400 — an unusable question, a bad option list — cost its
        handler thread the full 250ms drain, measured on the shipped /api/ask
        route. Counting what was consumed leaves the drain for what it is for: a
        peer still mid-write.
        """
        body: bytes = self.rfile.read(length)
        self._body_consumed += len(body)
        if len(body) != length:
            raise self._ShortBodyError
        return body

    def _drain_body(self) -> None:
        """Read and discard a rejected request's body before answering.

        Closing a socket that still holds unread inbound data makes the OS send
        RST rather than FIN, and an RST can discard the reply already written.
        The client then sees ECONNRESET, or WSAECONNABORTED on Windows, instead
        of the 403 or 413 it was told to expect. That is what failed on the
        macOS and Windows runners.

        Bounded three ways, and all three are load-bearing. By the declared
        length, so a well-behaved client is drained exactly. By
        REJECT_DRAIN_CAP_BYTES, so a hostile declared length cannot turn a
        refusal into an unbounded read. And by REJECT_DRAIN_SECONDS, because a
        peer that declares more than it sends would otherwise stall this handler
        until the connection timeout: `read1` blocks for at least one byte, and
        a request-limit test sends exactly that shape deliberately.
        """
        try:
            declared = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        self._discard(max(0, min(declared - self._body_consumed, self.REJECT_DRAIN_CAP_BYTES)))

    def _discard(self, remaining: int) -> None:
        """Read and drop up to `remaining` bytes, within REJECT_DRAIN_SECONDS."""
        if not remaining:
            return
        deadline = time.monotonic() + self.REJECT_DRAIN_SECONDS
        previous = None
        try:
            previous = self.connection.gettimeout()
            self.connection.settimeout(self.REJECT_DRAIN_SECONDS)
        except (OSError, AttributeError):
            previous = None  # not a real socket, as in a handler-level test
        try:
            while remaining > 0 and time.monotonic() < deadline:
                try:
                    # read1, not read: one syscall returning what is available,
                    # rather than blocking until the full count arrives.
                    chunk = self.rfile.read1(min(remaining, 65_536))
                except (OSError, ValueError, AttributeError):
                    return
                if not chunk:
                    return  # end of stream, or nothing more is coming
                remaining -= len(chunk)
        finally:
            if previous is not None:
                with contextlib.suppress(OSError):
                    self.connection.settimeout(previous)

    def _reject(self, code: int, why: str | None = None) -> None:
        """Refuse a POST without stranding the peer mid-write.

        `why` reaches the caller in the status line and the error body. Passed
        only where the refusal is a rule the client can obey rather than a
        malformed request: a client told "this names a session" can stop sending
        one, where a bare 400 reads as a bug in its own encoder.
        """
        self._drain_body()
        if why is None:
            self.send_error(code)
        else:
            self.send_error(code, why)

    def _refuse_transfer_coding(self) -> None:
        """Refuse a body framed by a transfer coding, and close the connection.

        Every route sizes its body by Content-Length, so a chunked body read as zero bytes
        and the route ran on an empty payload. No caller sends one: urllib, http.client and
        Node's `request(...).end(body)` all send Content-Length, and the page's fetches send
        string bodies. 501 is RFC 9112's answer to a transfer coding a server does not
        implement. The Content-Length drain cannot be trusted with a body it does not frame,
        so whatever has already arrived is discarded within the same bounds, only so the
        close sends FIN rather than an RST that could swallow the 501.
        """
        self.close_connection = True
        self._discard(self.REJECT_DRAIN_CAP_BYTES)
        self.send_error(501, "Transfer-Encoding is not supported; send Content-Length")

    def _host_admitted(self, host: str) -> bool:
        """Whether a host string is local enough for this server's bind.

        Any bind admits the DNS names the operator explicitly trusted, and a remote
        bind also admits reachable IP literals. Never resolve a name to decide admission:
        that would admit an attacker's name as soon as its DNS rebinds here.
        """
        # Measured rebinding exposure: SECURITY.md's Known and accepted section.
        if self._loopback_host(host):
            return True
        bound = getattr(self.server, "bound_host", "127.0.0.1")
        if self._loopback_host(bound):
            # A login proxy on this machine reaches a loopback bind, so a trusted name needs no
            # wider one. exe.dev's does: docs/captures/exe-dev/login-proxy-headers-2026-11-26.jsonl
            return self._name_allowed(host)
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            return self._name_allowed(host)
        if bound == "0.0.0.0":  # noqa: S104
            # The operator asked for every interface, so any address a client
            # could have arrived on is theirs. The wildcard itself is not a
            # connectable destination, and neither is a multicast group.
            return not (literal.is_unspecified or literal.is_multicast)
        # `cli.BIND_HOSTS` no longer produces a bind that reaches here, but this
        # server is constructible directly, so the gate answers for whatever
        # address it was actually given rather than assuming the launcher.
        return host == bound

    def _loopback_host(self, host: str) -> bool:
        host = normalize_host(host)
        if host in self.LOCAL_HOSTS:
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def _name_allowed(self, host: str) -> bool:
        config = getattr(getattr(self.server, "application", None), "config", None)
        names = getattr(config, "allowed_hosts", ())
        return (
            isinstance(names, tuple)
            and host.isascii()
            and host.lower().removesuffix(".") not in self.LOCAL_HOSTS
            and host.lower().removesuffix(".") in names
        )

    def _allowed_authority(self, value: str) -> tuple[str, int | None] | None:
        name, separator, port_text = value.partition(":")
        try:
            name = runtime_config.normalize_allowed_host(name)
        except ValueError:
            return None
        if not self._name_allowed(name):
            return None
        port = None
        if separator:
            if not (port_text.isascii() and port_text.isdigit() and len(port_text) <= 5):
                return None
            port = int(port_text)
            if (
                port == 0
                or str(port) != port_text
                or port not in {80, 443, self.server.server_port}
            ):
                return None
        return name, port

    def _allowed_origin_ok(self, host: str, origin: str) -> bool:
        scheme, separator, authority = origin.partition("://")
        if not separator or scheme.lower() not in {"http", "https"}:
            return False
        source = self._allowed_authority(authority)
        target = self._allowed_authority(host)
        if source is None or target is None:
            return False
        source_name, source_port = source
        target_name, target_port = target
        # A proxy may terminate TLS on 443 while Compass listens on 8000.
        # Plain HTTP is direct access only; port 80 is never a trusted named origin.
        if scheme.lower() == "https":
            source_port = 443 if source_port is None else source_port
            admitted = source_port == 443
        else:
            admitted = source_port == self.server.server_port and source_port != 80
        return (
            source_name == target_name
            and (target_port is None or source_port == target_port)
            and admitted
        )

    def _request_target_ok(self, authority: str) -> bool:
        try:
            source = urlparse(getattr(self, "path", ""))
            target = source.netloc
            if not target:
                return True
            if self._name_allowed(normalize_host(authority)):
                identity = self._allowed_authority(authority)
                return identity is not None and self._allowed_authority(target) == identity
            host = urlparse("//" + authority.strip(" \t"))
            default_port = {"http": 80, "https": 443}.get(source.scheme)
            source_port = source.port if source.port is not None else default_port
            host_port = host.port if host.port is not None else default_port
            matches = (
                source.username is None
                and source.password is None
                and source_port == host_port
                and (
                    source.hostname == host.hostname
                    or ipaddress.ip_address(source.hostname or "")
                    == ipaddress.ip_address(host.hostname or "")
                )
            )
        except ValueError:
            return False
        return matches

    def _development_authority_ok(self) -> bool:
        config = getattr(getattr(self.server, "application", None), "config", None)
        dev = getattr(config, "frontend_dev", None)
        # Only an admitted immutable startup identity selects this policy.
        if not isinstance(dev, DevelopmentFrontend):
            return True
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        return hosts == [dev.python_origin.removeprefix("http://")] and (
            not origins or origins == [dev.python_origin]
        )

    def parse_request(self) -> bool:
        """Parse as the standard library does, then refuse any header block it reports a
        defect or a payload for.

        At a line such as `Name : value` the parser records a defect and stops, leaving every
        later header in the message payload, where admission never looks: a `Sec-Fetch-Site`
        or `Transfer-Encoding` after it went unseen. RFC 9112 section 5.1 asks for a 400 on
        whitespace before the colon. The rule is wider than that line: the parser also records
        a defect for a `multipart/*` or `message/rfc822` Content-Type, which no Compass caller
        sends, and those are refused too. Curl-style headers, empty values and folded lines
        raise no defect.
        """
        if not super().parse_request():
            return False
        # Closing a ThreadingHTTPServer leaves its daemon handlers alive.
        if self._paseo_slot:
            stopping = getattr(self.server, "stopping", None)
            if self.server.socket.fileno() < 0 or (stopping is not None and stopping.is_set()):
                return False
        if self.headers.defects or self.headers.get_payload():
            self.close_connection = True
            self.send_error(400, "Unreadable header block")
            return False
        self._keep_outcome = None
        self._reading_adoption_receipt = None
        self._keep_at = None
        self._press_revision = None
        self._long_press_row = None
        self._body_consumed = 0
        self._paseo_requested = self._paseo_keep_alive()
        if (
            self.command == "POST" or self._paseo_slot or self._paseo_requested
        ) and not self._framed_request():
            self._reject(
                400,
                "Send one Content-Length header with the byte count in decimal digits."
                if self.command == "POST"
                else "Invalid request framing",
            )
            return False
        return True

    def _single_admission_headers(self) -> bool:
        """Exactly one Host, at most one of each other admission header, none combined.

        Unconditional, on every bind: the named-host branch below used to be the only place
        that counted, so a loopback Host ahead of an allowed name skipped the count.
        """
        for name in self.SINGLE_ADMISSION_HEADERS:
            values = self.headers.get_all(name, [])
            if len(values) > 1 or (name == "Host" and not values):
                return False
            if any("," in value for value in values):
                return False
        return True

    def _local_ok(self, *, allow_cross_site_navigation: bool = False) -> bool:
        if not self._single_admission_headers():
            return False
        authority = self.headers.get("Host") or ""
        host = normalize_host(authority)
        if (
            not self._development_authority_ok()
            or not self._host_admitted(host)
            or not self._request_target_ok(authority)
        ):
            return False
        named = self._name_allowed(host)
        if named and self._allowed_authority(authority) is None:
            return False
        if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site" and not (
            allow_cross_site_navigation and self._is_document_navigation()
        ):
            return False
        origin = self.headers.get("Origin")
        if named:
            return (
                getattr(self, "command", "GET") in {"GET", "HEAD"}
                if origin is None
                else self._allowed_origin_ok(authority, origin)
            )
        return not origin or self._address_origin_ok(authority, origin)

    def _address_origin_ok(self, authority: str, origin: str) -> bool:
        # Compare the whole origin, not just the host. Every port on this
        # machine is the *same site*, so Sec-Fetch-Site reports "same-site" for
        # a page served from another local port — and a hostname-only check
        # then trusted it. Any unrelated local dev server could POST here
        # (text/plain is CORS-safelisted, so no preflight would stop it).
        parsed = urlparse(origin)
        # A serialized origin is a scheme and an authority and nothing else. Rebuilt and
        # compared whole, because urlparse drops an empty "?" or "#" and reads past userinfo.
        if (
            parsed.scheme != "http"
            or origin[len("http://") :] != parsed.netloc
            or "@" in parsed.netloc
            or self._name_allowed(parsed.hostname or "")
            or not self._host_admitted(parsed.hostname or "")
        ):
            return False
        target = urlparse("//" + authority.strip(" \t"))
        listening_port = getattr(self.server, "server_port", None)
        try:
            # Browsers omit the port when it is the scheme default, so
            # "http://localhost" is a legitimate same-origin value on port 80.
            origin_port = parsed.port if parsed.port is not None else 80
            host_port = target.port if target.port is not None else 80
        except ValueError:
            return False  # unparseable port in the Origin or Host header
        # The page that sent this was served from the authority the request names. Under
        # --host 0.0.0.0 an origin on another admitted address is another site's page.
        return (
            _same_host(parsed.hostname, target.hostname)
            and origin_port == host_port == listening_port
        )

    def _is_document_navigation(self) -> bool:
        """Whether this is the browser navigating a tab to us, top level.

        Chrome labels *any* navigation whose initiator was another origin
        ``Sec-Fetch-Site: cross-site`` — including one the user started by
        clicking a link to the dashboard. Rejecting those returned 403 for a
        perfectly ordinary way to open the page.

        Serving them is safe: the initiating page cannot read a cross-origin
        document, so there is nothing to exfiltrate, and the Host check above
        still blocks DNS rebinding. Everything else cross-site — ``fetch``,
        XHR, an iframe, a subresource — *can* be read by its initiator and
        stays blocked, which is what ``Sec-Fetch-Dest: document`` distinguishes
        (an iframe reports ``iframe``). GET only: a cross-site form submission
        is also a "navigation", so POST never takes this path.
        """
        return (self.headers.get("Sec-Fetch-Mode") or "").lower() == "navigate" and (
            self.headers.get("Sec-Fetch-Dest") or ""
        ).lower() == "document"

    def _is_frame_navigation(self) -> bool:
        """Whether a browser is navigating a FRAME to us rather than a tab.

        The routes that hold a socket open refuse this, and the reason is the
        browser's connection pool rather than this server's own budget. Measured
        2026-09-07, Chrome, eight frames on `/api/stream` from a page on another
        loopback port: the frames took SIX sockets, not eight, because a browser
        caps concurrent HTTP/1.1 connections per origin at six, so the eight-slot
        stream budget was never drained and a seventh client still got a 200.
        What the six frames did drain was Chrome's own pool for that origin, and
        the board then would not load AT ALL in the same browser -- the
        navigation sat pending and committed the instant the frames were removed.
        `stream_max_clients` being above the browser's six is why the budget was
        never the vulnerable resource; see the note in `config`.

        So this buys exactly one thing: the framed request is refused before it
        can hold a socket, instead of holding one for as long as the framer likes.
        It is worth what `frame-ancestors` is worth and no more, since a local
        process the attacker controls sends no `Sec-Fetch` headers at all and a
        `curl` caller sends none either. SECURITY.md's disclaimer paragraph owns
        that reasoning.

        Every port on this machine is the same site, so `Sec-Fetch-Site` reads
        `same-site` for a frame from another local port and never reaches the
        cross-site check, and a frame navigation carries no `Origin` for the
        check below it. `Sec-Fetch-Dest` is the header that distinguishes it.
        """
        return (self.headers.get("Sec-Fetch-Dest") or "").lower() in {"iframe", "frame"}

    def _send(
        self,
        body: bytes,
        ctype: str,
        code: int = 200,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # A route can answer without consuming the body. Never treat the rest
        # of that body as a request line.
        if (
            self._paseo_requested
            and self.headers.get("Content-Length", "0") == str(self._body_consumed)
            and urlparse(self.path).path != "/api/shutdown"
        ):
            if not self._paseo_slot:
                self._paseo_slot = self.server.paseo_slots.acquire(blocking=False)
            if self._paseo_slot:
                self.send_header("Connection", "keep-alive")
        self.send_header("Cache-Control", "no-store")
        # No default-src: the core script, stylesheet and fonts use data: URLs.
        # These directives close framing, plugins and base-URL rewriting without
        # restricting those resources. frame-ancestors requires a response header.
        self.send_header(
            "Content-Security-Policy",
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        try:
            self.end_headers()
            _write_in_slices(self.wfile.write, body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            raise self._ResponseDisconnectError from exc

    def _health(self) -> None:
        """Liveness and identity, with no filesystem access.

        `/api/data` can answer "is a dashboard here?" only by scanning every
        harness store on the machine. The daemon readiness wait and --status ask
        that question in a loop, so they need an answer that costs nothing. The
        pid is part of it because "something is listening on the port" is not
        the same claim as "Compass is running on the port".

        ``started`` is the value ``build_runtime_state`` captured, read straight
        off this server's own state. Sampling a clock here instead would make
        every poll report a different uptime for the same process.
        """
        self._send(
            json.dumps(
                {
                    "ok": True,
                    "pid": os.getpid(),
                    "port": getattr(self.server, "server_port", 0),
                    "started": self.server.application.state.server_started,
                    "version": self.server.application.config.release_version,
                }
            ).encode(),
            "application/json",
        )

    def _shutdown(self) -> None:
        """Stop the server: `--stop` and any local client land here.

        Not the page: the dashboard's stop control was removed during the UI
        promotion
        ([D-7](docs/design-daemon.md#d-7)),
        so nothing the board serves
        posts to this route.

        Answer first, then stop. `socketserver.shutdown()` blocks until the
        accept loop notices the request and exits, which can take up to one
        poll interval (0.5s by default) — running it on its own thread lets
        this handler return and the connection close immediately, instead of
        holding the client for that long. It also keeps this correct if the
        server class ever stops being a threading one: on a non-threading
        server the handler runs on the serve loop's own thread, and calling
        `shutdown()` inline would then deadlock, exactly as `BaseServer.
        shutdown`'s docstring warns.
        """
        # --stop sends an empty body. Other clients may send one, so require it
        # in full before waking anyone, within the same bound as other discarded bodies.
        try:
            length = int(self.headers["Content-Length"])
        except ValueError:
            length = -1
        if not 0 <= length <= self.REJECT_DRAIN_CAP_BYTES:
            self._reject(413, "Send an empty body to stop the board.")
            return
        self._read_body(length)
        # Wake every stream first. shutdown() stops the accept loop but never
        # touches handler threads, and a stream is asleep in wait() rather than
        # in the socket, so nothing else would tell it to stop.
        with contextlib.suppress(Exception):
            self.server.application.state.streams.close_all()
        # And every parked poll, for the same reason: a poll is asleep in
        # wait(), not in the socket, so nothing else would tell it to stop.
        # Measured without this line, a poll mid-stop holds silently for the rest
        # of its timeout and then loses the connection when the process exits.
        # The asking session reads that as a transport failure rather than as the
        # decline the contract promises it.
        with contextlib.suppress(Exception):
            self.server.application.state.asks.decline_all()
        if self.server.interaction_prototype is not None:
            with contextlib.suppress(Exception):
                self.server.interaction_prototype.stop()
        try:
            self._send(b'{"ok":true,"stopping":true}', "application/json")
            with contextlib.suppress(OSError, ValueError):
                self.wfile.flush()
        except (OSError, ValueError):
            # The request was accepted even if the peer vanished before it
            # could read the reply. Do not let that disconnect cancel the stop.
            pass
        finally:
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def do_GET(self) -> None:
        if not self._local_ok(allow_cross_site_navigation=True):
            self.send_error(403)
            return
        url = urlparse(self.path)
        if url.path == "/" and "next" not in parse_qs(url.query, keep_blank_values=True):
            page = (
                self.server.injected_page_bytes
                if self._direct_loopback()
                else self.server.page_bytes
            )
            self._send(page, "text/html; charset=utf-8")
        elif url.path.startswith("/assets/"):
            self._interaction_asset(url.path)
        elif not self._get_api(url):
            self.send_error(404)

    def _direct_loopback(self) -> bool:
        return (
            ipaddress.ip_address(self.client_address[0]).is_loopback
            and not self._proxied()
            and self._loopback_host(self.headers.get("Host") or "")
        )

    def _loopback_resource_ok(self) -> bool:
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        return (
            self._direct_loopback() and site not in {"same-site", "cross-site"} and self._local_ok()
        )

    def _signed_in_reader(self) -> bool:
        """Whether a trusted login proxy on this machine names a reader the operator listed.

        Only with `--login-proxy` and `--allow-user`, and only for a loopback peer whose Host is
        an allowed name: the proxy connects from loopback, and a peer on any other interface
        could set the header itself. Exactly one header value, compared whole after the CLI's
        own normalization. Forwarding headers are never read here: the capture behind this,
        docs/captures/exe-dev/login-proxy-headers-2026-11-26.jsonl, shows a client's
        X-Forwarded-For and X-Real-IP reach Compass unchanged. A process on this machine can send
        the header too, but it already holds every power a direct loopback reader has, so the
        header gives it nothing new.
        """
        config = getattr(getattr(self.server, "application", None), "config", None)
        header = runtime_config.LOGIN_PROXY_USER_HEADERS.get(getattr(config, "login_proxy", ""))
        users = getattr(config, "allowed_users", ())
        if (
            header is None
            or not users
            or not ipaddress.ip_address(self.client_address[0]).is_loopback
        ):
            return False
        authority = self.headers.get("Host") or ""
        if not self._name_allowed(normalize_host(authority)) or (
            self._allowed_authority(authority) is None
        ):
            return False
        values = self.headers.get_all(header, [])
        if len(values) != 1:
            return False
        try:
            return runtime_config.normalize_allowed_user(values[0].strip(" \t")) in users
        except ValueError:
            return False

    def _reader_resource_ok(self) -> bool:
        """`_loopback_resource_ok`, or the same checks for a signed-in reader a login proxy names.

        The reader routes: what the board's own buttons spend or open. The native desktop, the
        terminal interaction and the status line's receipt stay `_loopback_resource_ok` alone,
        because they act on this machine's screen and processes rather than on the board.

        A signed-in reader must also send `Sec-Fetch-Site: same-origin`, not merely lack a
        cross-site value: the proxy's sign-in cookie rides a top-level link from another site, and
        on a browser without fetch metadata that link would otherwise pass for the board's own
        fetch on the GET routes, where no Origin is sent and one of them can spend a model call.
        """
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        return self._loopback_resource_ok() or (
            self._signed_in_reader() and site == "same-origin" and self._local_ok()
        )

    def _proxied(self) -> bool:
        """Whether a proxy says it forwarded this request.

        A local reverse proxy connects from loopback and may pass the client's Host through,
        so neither the peer nor Host shows the request came from elsewhere. Only these do.
        """
        return any(
            name.lower() in self.PROXY_HEADERS or name.lower().startswith("x-forwarded-")
            for name in self.headers
        )

    def _resource_admitted(self) -> bool:
        """`_reader_resource_ok` for a POST, which a document navigation never carries."""
        return not self._is_document_navigation() and self._reader_resource_ok()

    def _refuse_resource(self) -> None:
        """Refuse a loopback-only POST, saying why when the request came from somewhere else.

        A board read through a login proxy or a `--host` bind passes admission, so its reader sees
        every button, and a bare 403 left the page to report a failed summary or an unreadable
        message instead. The reason is closed and the sentence fixed: neither echoes a header, and
        both are sent before the body is read, so availability and body validity stay undisclosed.
        A direct loopback request refused for its fetch metadata, or any navigation, keeps the bare
        403: those are another page's requests, not this board's reader.
        """
        if self._is_document_navigation() or self._direct_loopback():
            self._reject(403)
            return
        self._paseo_requested = False
        self._drain_body()
        self._send(
            json.dumps(
                {"ok": False, "reason": "loopback-only", "message": LOOPBACK_ONLY_SENTENCE}
            ).encode(),
            "application/json",
            403,
        )

    def _loopback_read_ok(self) -> bool:
        """`_loopback_resource_ok` for a GET a page fetches and never navigates to."""
        return (
            self._loopback_resource_ok()
            and not self._is_document_navigation()
            and not self._is_frame_navigation()
        )

    def _interaction_asset(self, path: str) -> None:
        if not self._loopback_resource_ok():
            self.send_error(403)
            return
        asset = {
            "/assets/xterm.js": ("xterm.js", "text/javascript"),
            "/assets/xterm.css": ("xterm.css", "text/css"),
        }.get(path)
        if self.server.interaction_prototype is None or asset is None:
            self.send_error(404)
            return
        name, content_type = asset
        try:
            vendor = Path(__file__).parent / "web" / "vendor"
            body = (vendor / name).read_bytes()
            sources = (vendor / "SOURCES.txt").read_text(encoding="utf-8")
            digests = re.findall(
                rf"^  (?:lib|css)/{re.escape(name)}\s+\d+ bytes\s+"
                r"sha384-\S+\s+sha256-([0-9a-f]{64})$",
                sources,
                re.MULTILINE,
            )
        except OSError:
            self.send_error(404)
            return
        except UnicodeError:
            self.send_error(503)
            return
        if len(digests) != 1 or hashlib.sha256(body).hexdigest() != digests[0]:
            self.send_error(503)
            return
        self._send(body, content_type)

    def _get_api(self, url: ParseResult) -> bool:
        """Route one GET API path, or return False so `do_GET` can 404 it.

        Split off the page arm rather than kept as one chain: adding the
        observer route took the single method to mccabe 11 against ruff's cap
        of 10, and this file has never needed a complexity exemption. The
        split keeps the next route free rather than buying it one.

        The exact matches are a table now, for the reason `do_POST` gives at
        its own: adding `/api/annotations` took the ladder back to 11, and a
        table adds the route after it for nothing. The two prefix arms stay
        ahead of it so they cannot be shadowed by an exact key.
        """
        if url.path.startswith("/api/interaction/"):
            self._interaction_get(url)
            return True
        if url.path.startswith("/api/ask/"):
            self._ask_poll(url.path[len("/api/ask/") :])
            return True
        # Two tables, split by whether the handler reads the query rather than
        # by anything about the route, so neither grows a branch per entry.
        with_url = {
            "/api/data": self._data,
            "/api/session": self._session,
            "/api/paseo/session": self._paseo,
            "/api/paseo/checks": self._paseo,
            "/api/live-monitor": self._live_monitor_state,
            "/api/summary": self._summary_get,
            "/api/sessions": self._sessions,
            "/api/observe": self._observe,
            "/api/project-context": self._project_context,
            "/api/session-record": self._session_record,
            "/api/reading-long-plan": self._reading_long_plan,
            "/api/reading-long-history": self._reading_long_history,
        }.get(url.path)
        if with_url is not None:
            with_url(url)
            return True
        bare = {
            "/api/overlays": self._overlays,
            "/api/cleared": self._cleared,
            "/api/annotations": self._annotations,
            "/api/settings": self._settings_get,
            "/api/plan": self._plan_get,
            "/api/stream": self._stream,
            "/api/health": self._health,
        }.get(url.path)
        if bare is None:
            return False
        bare()
        return True

    def _plan_get(self) -> None:
        if not self._loopback_read_ok():
            self.send_error(403)
            return
        application = self.server.application
        if not application.config.plan_enabled:
            application.state.plan_trackers.invalidate()
            self.send_error(404)
            return
        payload = plan_publish.payload(
            application.config,
            application.state,
            clock=application.clock,
            monotonic=application.monotonic,
        )
        self._send(json.dumps(payload).encode(), "application/json")

    def _interaction_get(self, url: ParseResult) -> None:
        prototype = self.server.interaction_prototype
        if prototype is None:
            # Run-wide, and published by the 404 already: answered before the guard so a
            # reader it refuses is still told the terminal is off, not that it failed.
            self.send_error(404)
            return
        # Live terminal output, so loopback-only like `_interaction_asset`, and never a
        # navigation: `do_GET` relaxes its check for a cross-site tab, which nothing here is.
        if not self._loopback_read_ok():
            self.send_error(403)
            return
        route = url.path[len("/api/interaction/") :]
        query = parse_qs(url.query)
        if route == "origin":
            self._interaction_origin(prototype, query)
            return
        if query:
            self._reject(400)
            return
        if route == "stream":
            self._interaction_stream_bounded(prototype)
            return
        handler = {"state": prototype.state, "view": prototype.view}.get(route)
        if handler is None:
            self.send_error(404)
            return
        result = handler(self.server.server_port)
        self._send(json.dumps(result, separators=(",", ":")).encode(), "application/json")

    def _interaction_origin(
        self, prototype: InteractionPrototype, query: dict[str, list[str]]
    ) -> None:
        if set(query) != {"harness", "sid"}:
            self._reject(400)
            return
        harness, sid = query["harness"], query["sid"]
        if len(harness) != 1 or len(sid) != 1 or not harness[0] or not sid[0]:
            self._reject(400)
            return
        result = prototype.resolve_session(self.server.server_port, f"{harness[0]}:{sid[0]}")
        self._send(json.dumps(result, separators=(",", ":")).encode(), "application/json")

    def _interaction_stream_bounded(self, prototype: InteractionPrototype) -> None:
        slots = self.server.interaction_stream_slots
        if not slots.acquire(blocking=False):
            # A refusal, not a queue, as `/api/stream` refuses past its budget.
            self._reject(503)
            return
        try:
            self._interaction_stream(prototype)
        finally:
            slots.release()

    def _interaction_stream(self, prototype: InteractionPrototype) -> None:
        """Upgrade one output-only socket; any client frame revokes the connection.

        A write to a peer that stopped reading gives up at the handler's socket timeout, so
        a stalled viewer releases its slot instead of holding it.
        """
        if self.headers.get("Upgrade", "").lower() != "websocket":
            self._reject(426)
            return
        connections = (
            value.strip() for value in self.headers.get("Connection", "").lower().split(",")
        )
        if "upgrade" not in connections or self.headers.get("Sec-WebSocket-Version") != "13":
            self._reject(400)
            return
        accept = _websocket_accept(self.headers.get("Sec-WebSocket-Key", ""))
        if accept is None:
            self._reject(400)
            return
        self.send_response(101)
        self.send_header(
            "Content-Security-Policy",
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        sequence = 0
        try:
            while True:
                readable, _, _ = select.select([self.connection], [], [], 0)
                if readable:
                    self.connection.recv(2)
                    reason = b"read-only-capability"
                    payload = (1008).to_bytes(2, "big") + reason
                    _write_in_slices(self.connection.sendall, _websocket_frame(8, payload))
                    break
                frame = prototype.wait_stream(self.server.server_port, sequence, 0.2)
                if frame.get("state") != "streamed":
                    payload = json.dumps(frame, separators=(",", ":")).encode()
                    _write_in_slices(self.connection.sendall, _websocket_frame(1, payload))
                    break
                next_sequence = frame.get("sequence")
                if isinstance(next_sequence, int) and next_sequence > sequence:
                    payload = json.dumps(frame, separators=(",", ":")).encode()
                    _write_in_slices(self.connection.sendall, _websocket_frame(1, payload))
                    sequence = next_sequence
        except (ConnectionError, OSError, ValueError):
            pass

    def _project_context(self, url: ParseResult) -> None:
        """Read the observer and timestamped event sources for one project."""
        if not self._local_ok():
            self.send_error(403)
            return
        project = parse_qs(url.query).get("project", [""])[0]
        application = self.server.application
        if not project or len(project) > application.config.ask_project_cap_chars:
            self.send_error(400, "a bounded project label is required")
            return
        focus_raw = parse_qs(url.query).get("session", [""])[0]
        focus: tuple[str, str] | None = None
        if focus_raw:
            harness, separator, sid = focus_raw.partition(":")
            if (
                not separator
                or not harness
                or not sid
                or len(focus_raw) > application.config.ask_project_cap_chars
            ):
                self.send_error(400, "a bounded harness:session identity is required")
                return
            focus = (harness, sid)
        refresh = parse_qs(url.query).get("refresh", ["0"])[0] == "1"
        if refresh and focus is None:
            self.send_error(400, "observer refresh requires an exact focused session")
            return
        requested = (
            refresh
            and parse_qs(url.query).get("observer_model") == ["1"]
            and not self._is_document_navigation()
            and self._reader_resource_ok()
            and application.config.observer_model_enabled
            and not application.config.model_calls_disabled
        )
        try:
            with (
                (
                    reading_policy.goal_call(application.config)
                    if requested
                    else contextlib.nullcontext()
                ) as call,
                session_outline.watch(application.state, focus) as ticket,
            ):
                body = self._project_response(url, project, focus, refresh, ticket, call)
        except reading_policy.GoalStoppedError as exc:
            self._goal_stopped(exc.reason)
            return
        self._send(body, "application/json")

    def _project_response(
        self,
        url: ParseResult,
        project: str,
        focus: tuple[str, str] | None,
        refresh: bool,
        ticket: session_outline.Ticket | None,
        goal_call: reading_policy.GoalCall | None,
    ) -> bytes:
        application = self.server.application
        consent = False
        if goal_call is not None:
            goal_call.kind = "summary"
            permission = reading_policy.status(application.config, now=application.clock())
            if permission["reason"] == "store-unavailable":
                raise reading_policy.GoalStoppedError("store-unavailable")
            seen = parse_qs(url.query, keep_blank_values=True).get("pause_id", ["0"])
            if permission["off"] or seen != [permission.get("pause_id", "0")]:
                raise reading_policy.GoalStoppedError
            consent = permission["consent"]
        _revision, body = application.collect_json(show_all=False)
        collected = board_explanations.expand(json.loads(body))
        result = assemble_project_drift(
            application,
            collected,
            project,
            focus,
            self.server.record_cursor_key,
            refresh=refresh,
            model_consent=consent,
            goal_call=goal_call,
        )
        if focus is not None:
            matching = [
                row
                for row in collected["sessions"]
                if (row.get("harness"), row.get("sid")) == focus
                and project
                in {
                    str(row.get("project_key") or row.get("project") or ""),
                    str(row.get("project") or ""),
                }
            ]
            outline, plan = (
                session_outline.for_session_with_plan(
                    application.config,
                    application.state,
                    *focus,
                    stopping=getattr(self.server, "stopping", None),
                    ended=bool(matching[0].get("ended_at")),
                    ticket=ticket,
                )
                if len(matching) == 1
                else (
                    session_outline.unmatched(
                        application.config, *runtime_project_context.masked_focus(focus)
                    ),
                    None,
                )
            )
            summary: dict[str, Any] = (
                summary_store.for_session(application.config, application.state, *focus)
                if len(matching) == 1
                else {
                    "state": "unavailable",
                    "exists": False,
                    "reason": "session_not_matched",
                    "job": None,
                }
            )
            summary["plan"] = plan if summary["state"] == "absent" else None
            summary["job"] = (
                summary_jobs.published(application, *focus) if len(matching) == 1 else None
            )
            result = {
                **result,
                "sources": {
                    **result.get("sources", {}),
                    "outline": outline,
                    "summary": summary,
                },
            }
            if parse_qs(url.query).get("prompts", ["0"])[0] == "1":
                result = _with_prompt_choices(
                    application, result, collected["sessions"], focus, project
                )
        # The page shows titles; a reader message whole is for a reading only.
        result = runtime_project_context.for_page(result)
        return json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()

    def _session_record(self, url: ParseResult) -> None:
        """A reader-requested backward page, under the project context's guards."""
        if not self._local_ok():
            self.send_error(403)
            return
        query = parse_qs(url.query, keep_blank_values=True)
        application = self.server.application
        project = query.get("project", [""])[0]
        focus = query.get("session", [""])[0]
        harness, separator, sid = focus.partition(":")
        cap = application.config.ask_project_cap_chars
        if (
            not project
            or len(project) > cap
            or not separator
            or not harness
            or not sid
            or len(focus) > cap
        ):
            self.send_error(400, "a bounded project and harness:session identity are required")
            return
        try:
            limit = record_pages.page_limit(query.get("limit", [str(record_pages.PAGE_SIZE)])[0])
        except ValueError:
            self.send_error(400, "limit must be an integer")
            return
        _revision, body = application.collect_json(show_all=False)
        rows = board_explanations.expand(json.loads(body))["sessions"]
        matching = [
            row
            for row in rows
            if row.get("harness") == harness
            and row.get("sid") == sid
            and project
            in {
                str(row.get("project_key") or row.get("project") or ""),
                str(row.get("project") or ""),
            }
        ]
        if len(matching) != 1:
            harness, sid = runtime_project_context.masked_focus((harness, sid))
        result = _record_page(
            application,
            matching,
            harness,
            sid,
            cursor_key=self.server.record_cursor_key,
            limit=limit,
            before=query.get("before", [None])[0],
        )
        result = runtime_project_context.for_page(result)
        self._send(
            json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode(),
            "application/json",
        )

    def _sessions(self, _url: ParseResult) -> None:
        if not self._loopback_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        _, body = self.server.application.collect_json(show_all=False)
        answer = terminal_sessions.list_payload(board_explanations.expand(json.loads(body)))
        self._send(
            json.dumps(
                runtime_project_context.for_page(answer), ensure_ascii=False, separators=(",", ":")
            ).encode(),
            "application/json",
        )

    def _live_monitor_state(self, url: ParseResult) -> None:
        """Read one lease without collecting history or renewing any holder."""
        if not self._reader_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        query = parse_qs(url.query)
        harness, sid = query.get("harness", [""])[0], query.get("sid", [""])[0]
        if (
            harness != "claude"
            or not sid
            or len(f"{harness}:{sid}") > self.server.application.config.ask_project_cap_chars
        ):
            self.send_error(400)
            return
        leases = self.server.application.live_leases
        state = (
            leases.terminal_state(harness, sid)
            if leases is not None
            else {
                "on": False,
                "terminal": False,
                "notice_due": False,
                "disclosure": None,
                "last_end": None,
            }
        )
        self._send(json.dumps({"state": state}, separators=(",", ":")).encode(), "application/json")

    def _paseo(self, url: ParseResult) -> None:
        if self._is_document_navigation() or not self._reader_resource_ok():
            self._reject(403)
            return
        batch = url.path == "/api/paseo/checks"
        pairs = paseo.request(url.query, batch=batch)
        if not pairs:
            status, answer = 400, {"reason": "invalid-request"}
        elif batch:
            status, answer = 200, paseo.checks(self.server.application, pairs)
        else:
            status, answer = self._paseo_panel(pairs[0])
        body = {"contract_version": paseo.CONTRACT_VERSION, **answer}
        self._send(
            json.dumps(runtime_project_context.for_page(body), separators=(",", ":")).encode(),
            "application/json",
            status,
        )

    def _paseo_panel(self, pair: paseo.Pair) -> tuple[int, dict[str, Any]]:
        app = self.server.application
        _, body = app.collect_json(show_all=False, passive=True)
        board = board_explanations.expand(json.loads(body))
        found = paseo.matches(app, board, [pair])
        if pair not in found:
            return 404, {"reason": "not-found"}
        row = found[pair]
        if row is None:
            return 409, {"reason": "ambiguous"}
        # The focused pass resolves the short key several times. Fence all of
        # those reads, including the lease and the final record page, with the
        # collector's native file. Both harnesses append during a focused read.
        owner = row_progress.identity(row)

        def current() -> row_progress.Transcript | None:
            path = runtime_observer.resolve_transcript(app.config, app.state, *owner)
            return row_progress.current_transcript(app.state, owner, path) if path else None

        proof = body.owners.get(owner[1]) if isinstance(body, codex.Board) else None

        seen = current()
        if owner[0] == "codex" and not paseo.codex_owner(app, seen, owner[1], proof):
            return 409, {"reason": "changed"}
        if owner[0] == "claude":
            paths = app.state.claude_transcript_owners
            if paths is not None and (
                (seen and (not row.get("resume_id") or paths.get(owner[1]) != seen.path))
                or (not seen and row.get("resume_id"))
            ):
                return 409, {"reason": "ambiguous"}

        def keep_badges() -> None:
            app.collect_json(show_all=False, passive=True)

        page: dict[str, Any] = {}
        context = assemble_project_drift(
            app,
            board,
            str(row.get("project_key") or row.get("project") or ""),
            row_progress.identity(row),
            self.server.record_cursor_key,
            panel_page=page,
            # Badges can prove a newly discovered memo against these same bytes.
            # If an older published proof no longer holds, replace it passively.
            on_progress_change=keep_badges,
        )
        answer = paseo.panel(app, board, row, context, page, seen)
        after = current()
        if (owner[0] == "codex" and not paseo.codex_owner(app, after, owner[1], proof)) or (
            seen
            and (
                not after
                or (seen.device, seen.inode) != (after.device, after.inode)
                or after.size < seen.size
            )
        ):
            return 409, {"reason": "changed"}
        return (
            (409, {"reason": "ambiguous"})
            if after and (not seen or after.path != seen.path)
            else (200, answer)
        )

    def _session(self, url: ParseResult) -> None:
        if not self._loopback_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        query = parse_qs(url.query)
        harness = query.get("harness", [""])[0]
        sid = query.get("sid", [""])[0]
        if not harness or not sid:
            self.send_error(400, "harness and sid are required")
            return
        application = self.server.application
        collect = application.collect_json
        if harness == "codex":
            scan = codex.RolloutScan()
            annotation_store.refresh(application.config, application.state, codex_scan=scan)
            collect = partial(collect, codex_scan=scan)
        # Keep board history on the server; a terminal needs only its session's row.
        answer: dict[str, Any]
        for show_all in (False, True):
            _, body = collect(show_all=show_all)
            collection = board_explanations.expand(json.loads(body))
            rows = [
                row
                for row in collection["sessions"]
                if row.get("harness") == harness and terminal_sessions.names(row, sid)
            ]
            if not rows:
                continue
            if len(rows) != 1:
                status, answer = 409, {"reason": "ambiguous"}
                break
            row = rows[0]
            status = 200
            focused_goal = collection.get("annotate") is True and query.get("latest_prompt") == [
                "1"
            ]
            if focused_goal and harness == "codex":
                row = self._terminal_goal_row(row)
            answer = {
                "session": row,
                **{
                    key: collection[key]
                    for key in (
                        "generated",
                        "annotate",
                        "annotate_unreadable",
                        "annotate_cap",
                        "annotate_goal_cap",
                    )
                    if key in collection
                },
            }
            if focused_goal:
                latest = _latest_prompt_offer(self.server.application, row)
                if latest is not None:
                    answer["latest_prompt"] = latest
            break
        else:
            status, answer = 404, {"reason": "not-found"}
        self._send(
            json.dumps(
                runtime_project_context.for_page(answer), ensure_ascii=False, separators=(",", ":")
            ).encode(),
            "application/json",
            code=status,
        )

    def _terminal_goal_row(self, row: dict[str, Any]) -> dict[str, Any]:
        """An opening draft needs the same unique native source as its Save."""
        if (
            row.get("annotation_goal")
            or annotation_store.prompt_candidate(row, runtime_reading.SESSION_GOAL)[1] is not None
            or annotation_store.prompt_candidate(row, "first-prompt")[1] is None
        ):
            return row
        first = codex_holds.prompt_reference(row, "first-prompt")
        if first is None:
            return row
        sid = str(row["sid"])
        refs = [codex_holds.fact_reference(fact, sid) for fact in self._codex_native_facts(sid)]
        if refs.count(first) == 1:
            return row
        native = {
            field: None
            if codex_holds.prompt_reference(row, source) == first
            else codex_holds.prompt_reference(row, source)
            for source, field in codex_holds.SOURCE_FIELDS.items()
        }
        return {**row, codex_holds.NATIVE_FIELDS: native}

    def _summary_get(self, url: ParseResult) -> None:
        if not self._reader_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        query = parse_qs(url.query)
        identity = {key: query.get(key, [""])[0] for key in ("harness", "sid")}
        if not self._summary_identity(identity):
            self.send_error(400)
            return
        harness, sid = identity["harness"], identity["sid"]
        row = self._published_row(harness, sid)
        if row is None:
            self._summary_reply(404, {"reason": "session-unavailable-or-ambiguous"})
            return
        application = self.server.application
        summary = summary_store.for_session(application.config, application.state, harness, sid)
        summary["job"] = summary_jobs.published(application, harness, sid)
        answer = {
            "session": row,
            "summary": summary,
            "summaries": summary_jobs.board(application.config, now=application.clock()),
            "citation_labels": self._summary_labels(summary, harness, sid),
        }
        self._summary_reply(200, runtime_project_context.for_page(answer))

    def _summary_labels(self, summary: dict[str, Any], harness: str, sid: str) -> dict[str, str]:
        cites = set((summary.get("lede") or {}).get("cites", []))
        for block in summary.get("blocks", []):
            for phase in block.get("phases", []):
                for bullet in phase.get("bullets", []):
                    cites.update(bullet.get("cites", []))
        if not cites:
            return {}
        application = self.server.application
        config, state = application.config, application.state
        path = runtime_observer.resolve_transcript(config, state, harness, sid)
        index = entry_numbers.message_index(config, state, path, harness, sid) if path else None
        if index is None:
            return {}
        labels = {fact: str(n) for fact in cites if (n := index.ordinal(fact)) is not None}
        if path and harness == "claude" and cites - labels.keys():
            reports, _scan = runtime_project_context.claude_tool_reports(
                config, path, sid, index_provider=lambda: index
            )
            for report in reports:
                fact = runtime_project_context._semantic_fact_from_event(  # noqa: SLF001 - page identity
                    report, report["kind"], "tool_report", ""
                )
                if fact["fact_id"] in cites and type(report.get("ordinal")) is int:
                    label = str(report["ordinal"])
                    if type(report.get("ordinal_sub")) is int:
                        label += "." + str(report["ordinal_sub"])
                    labels[fact["fact_id"]] = label
        return labels

    def _data(self, url: ParseResult) -> None:
        query = parse_qs(url.query)
        show_all = query.get("all", ["0"])[0] == "1"
        # `usage=1` is the page's consent to the quota fetch riding along
        # on its poll: the page sends it only with the feature switched on
        # and the first-run disclosure already answered. The fetch is a
        # background side effect behind its own floor and in-flight gates;
        # this request is answered from whatever is already cached. A bare
        # request without the parameter never triggers network traffic.
        #
        # Never on a document navigation, and that is a security check rather
        # than a tidy-up. `_local_ok` deliberately forgives a cross-site
        # navigation because the initiating page cannot READ a cross-origin
        # document, so serving one exfiltrates nothing. A side effect is the
        # case that reasoning does not cover: an attacker page that gets the
        # browser to open `http://127.0.0.1:4553/api/data?usage=1` in a tab
        # reads nothing back and still makes Compass read a harness
        # credential out of the Keychain and send it to the vendor, with the
        # disclosure never shown. The page's own poll goes through `fetch`, so
        # it reports `Sec-Fetch-Dest: empty` and is unaffected, and a `curl`
        # caller sends no fetch metadata at all. The body is still served on
        # the navigation; only the side effect is refused.
        if query.get("usage", ["0"])[0] == "1" and not self._is_document_navigation():
            self.server.application.request_usage_fetch()
        revision, body = self.server.application.collect_json(show_all=show_all)
        # The cursor rides in a header rather than the body, so the
        # documented JSON contract and every curl caller stay untouched.
        self._send(
            body,
            "application/json",
            headers={"X-Compass-Revision": runtime_snapshot.format_revision(revision)},
        )

    def _observe(self, url: ParseResult) -> None:
        """Trigger the observer analyzer on demand and return the sidecar JSON.

        A thin trigger, not a polling endpoint: read the transcript + entity
        dir, derive goal + stage + block, write the sidecar, return the JSON.
        The operator triggers it by clicking "observe" on a session card.
        Strictly same-origin: the route answers only loopback requests.
        """
        # Unlike a read, this GET writes. An old browser's cross-site image carries neither
        # Origin nor fetch metadata; a same-origin fetch must identify itself here.
        if not self._loopback_read_ok() or not (
            self.headers.get("Origin")
            or (self.headers.get("Sec-Fetch-Site") or "").lower() == "same-origin"
        ):
            self.send_error(403)
            return
        query = parse_qs(url.query)
        harness = query.get("harness", [""])[0]
        sid = query.get("sid", [""])[0]
        if not harness or not sid:
            self.send_error(400, "harness and sid are required")
            return
        application = self.server.application
        config = application.config
        state = application.state
        transcript_path = runtime_observer.resolve_transcript(config, state, harness, sid)
        if transcript_path is None:
            self.send_error(404, "session transcript not found")
            return
        # The same clock and window the collection runs on, so the observer's
        # freshness gate and a strip's agree about what is in flight.
        now = application.clock()
        result = runtime_observer.analyze(
            config,
            state,
            transcript_path,
            now=now,
            window_sec=config.window_hours * 3600,
        )
        if not runtime_observer.publish_sidecar(
            config, harness, sid, {**result, "observed_at": now}
        ):
            # Refused, not fallen back: the names reached the transcript resolver
            # so they are shaped ids, and there is no second place a sidecar goes.
            # A failed write reads the same here, so the message names the
            # outcome rather than one of its two causes.
            self.send_error(400, "the observation could not be recorded")
            return
        self._send(json.dumps(result).encode(), "application/json")

    def _overlays(self) -> None:
        """The live overlay ledger, for diagnosing a row the reducer produced.

        Strictly same-origin, unlike `/api/data`: nothing renders this, so
        `do_GET`'s navigation relaxation has no reason to reach it.

        503 rather than 404 with no coordinator, because under `--no-events` the
        route exists and the ledger does not, and a 404 would read as a build too
        old to have the route.

        Disputes ride along rather than getting a route of their own: they are
        read against the ledger that produced them, and two requests to compare
        them would be two instants.
        """
        if not self._local_ok():
            self.send_error(403)
            return
        observation = self.server.observation
        if observation is None:
            self.send_error(503, "no event coordinator on this server")
            return
        report = observation.ledger_report()
        state = self.server.application.state
        with state.dispute_lock:
            report["dispute_total"] = state.dispute_total
            # Copied, not referenced: an open episode's record is updated in
            # place under that lock, and serializing the live dict outside it
            # could publish a fresh `repeats` beside a stale `last_seen_at`.
            # Shallow is enough; the nested values are written once.
            report["disputes"] = [dict(record) for record in state.disputes]
        self._send(json.dumps(report).encode(), "application/json")

    def _stream(self) -> None:
        """The SSE revision stream.

        Strictly same-origin. `do_GET` relaxes its check for document
        navigations so a link to the dashboard works, and a long-lived data
        stream is not a document navigation, so re-checking here with the
        strict form is what keeps that relaxation off this route. A FRAME
        navigation is refused on top of that: it holds a socket the browser
        will not then give the real board. See `_is_frame_navigation`.
        """
        if not self._local_ok() or self._is_frame_navigation():
            self.send_error(403)
            return
        application = self.server.application
        state = application.state
        client = state.streams.register(limit=application.config.stream_max_clients)
        if client is None:
            # A refusal, not a queue: every stream costs a thread and a socket
            # for as long as it lives.
            self.send_error(503)
            return
        try:
            self._stream_forever(client)
        finally:
            state.streams.release(client)

    def _stream_forever(self, client: runtime_stream.StreamClient) -> None:
        application = self.server.application
        config = application.config
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        with contextlib.suppress(OSError):
            # A peer that stops reading must not pin this thread forever. The
            # unbounded default is the real risk here, not server_close.
            self.connection.settimeout(config.stream_write_timeout_sec)
        current = application.state.snapshot.current((config.window_hours, False))
        if current is not None and not self._emit(current[0]):
            return
        while True:
            revision = client.wait(timeout=config.stream_heartbeat_sec)
            # Checked after the wait, not in the loop condition: close() lands
            # while this thread is asleep, which is the whole point of it, and a
            # `while not client.closed` header reads to the type checker as a
            # value that cannot change inside the body.
            if client.closed:
                return
            if revision is None:
                if not self._write_raw(b": keepalive\n\n"):
                    return
                continue
            if not self._emit(revision):
                return

    def _emit(self, revision: runtime_snapshot.Revision) -> bool:
        rendered = runtime_snapshot.format_revision(revision)
        return self._write_raw(f"id: {rendered}\nevent: revision\ndata: {rendered}\n\n".encode())

    def _write_raw(self, payload: bytes) -> bool:
        """Write and flush, reporting whether the peer is still there.

        No lock is held here. A blocked write must never be able to stall a
        publisher or a collection.
        """
        try:
            self.wfile.write(payload)
            self.wfile.flush()
        except (OSError, ValueError):
            return False
        return True

    def _cleared(self) -> None:
        """The sessions marked handled: two identifiers and a timestamp each.

        Strictly same-origin, like `/api/overlays`: nothing navigates here, so
        `do_GET`'s navigation relaxation has no reason to reach it.

        A route of its own rather than a variant of `/api/data`. Publishing the
        cleared rows back into `sessions` behind a query flag would put them in
        front of every consumer that derives a total from that array — the tab
        title, the gate queue, calm's idle clip — and each would need to know
        which request it was answering. This answers a different question, so it
        is a different response.
        """
        if not self._local_ok():
            self.send_error(403)
            return
        application = self.server.application
        if not application.config.dismissals_enabled:
            self.send_error(503, "dismissals are disabled on this server")
            return
        entries = dismissals.active(application.config, application.state)
        self._send(
            json.dumps({"cleared": dismissals.rows(entries)}, separators=(",", ":")).encode(),
            "application/json",
        )

    def _settings_get(self) -> None:
        """The reader's settings, with each one's default and bounds (`settings.published`)."""
        if not self._local_ok():
            self.send_error(403)
            return
        config = self.server.application.config
        published = published_settings(config)
        self._send(json.dumps(published, separators=(",", ":")).encode(), "application/json")

    def _annotations(self) -> None:
        """Every session the reader has typed words against, including departed ones.

        Strictly same-origin, like `/api/cleared`: nothing navigates here.

        A route of its own for `_cleared`'s reason, and for one more. The Intent
        log is a top-level view, so it has no project key to hand
        `/api/project-context`, which is the fact that settled a question the
        plan left open between those two shapes. Folding the rows into
        `/api/data` would also put up to 256 sessions of the reader's own prose
        on a body polled every few seconds; here the words leave the server when
        someone opens the log.

        The store's rows and only the store's. Session history keeps a copy of
        the goal and each outcome line for fourteen days, and reading the log out of that
        instead would resurrect words a reader withdrew: `annotations.clear`
        removes the entry because clearing the field is withdrawing the request,
        while a history observation already appended is never retro-deleted.
        """
        if not self._local_ok():
            self.send_error(403)
            return
        application = self.server.application
        if not application.config.annotations_enabled:
            self.send_error(503, "annotations are disabled on this server")
            return
        # The visible list omits exactly the notes that can return after a collision.
        stored = annotation_store.refresh(application.config, application.state)
        if any(e["harness"] == "codex" for e in stored):
            application.collect_json(show_all=True, passive=True)
        entries = annotation_store.active(application.config, application.state)
        # Read once for the whole response, and served here rather than on the
        # polled payload for the reason this route exists at all: the payload
        # only carries sessions still on the board, and the rows this route is
        # for have left it. Reading both in one pass also keeps a row and its
        # raises consistent with each other.
        raised = departures.load(application.config)
        now = application.clock()
        rows = [
            {
                "harness": entry["harness"],
                "sid": entry["sid"],
                **annotation_store.published(
                    entry,
                    binding_why=(
                        annotation_store.BINDING_BY_PREFIX
                        if "claude_id" not in entry
                        and len(entry["sid"]) <= annotation_store.DISPLAY_ID_FLOOR
                        else annotation_store.BINDING_EXACT
                    ),
                ),
                # What was raised against these words, and — where nothing was
                # — which of the four reasons. `departures` owns both, so the
                # log cannot word a spent cap differently from the session page.
                #
                # `has_words` per entry and never a hard-coded True, even
                # though this route iterates annotations: an entry whose latest
                # revision is two empty strings is exactly what the board's
                # `clear` plus the save after it leaves behind, and a constant
                # here would look right and keep the defect on the one surface
                # that outlives the session (DRC-4560).
                "departures": departures.published(raised, entry["harness"], entry["sid"]),
                "departure_why": departures.why(
                    application.config,
                    raised,
                    entry["harness"],
                    entry["sid"],
                    has_words=annotation_store.has_typed_goal(entry),
                    discarded=annotation_store.is_discarded(entry),
                    now=now,
                ),
            }
            for entry in entries
        ]
        self._send(
            json.dumps(
                {
                    "annotations": rows,
                    "intent_revision": application.intent_revision(entries, raised, now=now),
                },
                separators=(",", ":"),
            ).encode(),
            "application/json",
        )

    def _ask_poll(self, ask_id: str) -> None:
        """One bounded hold on a question's answer, for the peer that asked it.

        Strictly same-origin, like `/api/cleared`: the poller is a local MCP
        server, and nothing navigates here.

        Bounded rather than held until a reader clicks. A request that returned
        only on an answer would pin a handler thread for as long as a human
        takes, with nothing to join it at shutdown; docs/design-ask-lane.md
        records why that was rejected in favour of a repeated short poll.
        """
        if not self._local_ok() or self._is_frame_navigation():
            self.send_error(403)
            return
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            # 503 rather than 404, the same call `/api/cleared` makes under
            # `--no-dismiss`: the route exists and the registry does not.
            self.send_error(503, "the ask lane is disabled on this server")
            return
        ask = application.state.asks.get(ask_id)
        if ask is None:
            self.send_error(404)
            return
        outcome = ask.wait(timeout=config.ask_poll_timeout_sec)
        if outcome is None:
            # 204 rather than an empty 200: "nothing yet, ask again" is already
            # in the status line, so there is no body for it to disagree with.
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        name, index = outcome
        answer: dict[str, Any] = {"state": name}
        if index is not None:
            answer["index"] = index
        # Released before the write, not after: the outcome is settled either
        # way, and a peer that vanished mid-reply must not leave a resolved ask
        # in the table for the deadline to sweep.
        application.state.asks.release(ask_id)
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _usage_receipt(self) -> None:
        """A harness's own quota, forwarded here by its status-line command.

        Guarded exactly like `/api/notify`: `_local_ok()` has already run, the
        declared length is checked before any read, a malformed or non-object
        body degrades to `{}`, and the shaping code publishes derived scalars
        only. Nothing here touches the network or the disk.
        """
        application = self.server.application
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= application.config.usage_receipt_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        response = quota.receive_statusline(
            application.state,
            payload,
            now=application.clock(),
            config=application.config,
        )
        self._send(json.dumps(response, separators=(",", ":")).encode(), "application/json")

    def _claude_usage_receipt(self) -> None:
        """Claude Code's two quota windows, forwarded by `--forward-usage` from a status line.

        Loopback only, unlike `/api/usage`: the status line that runs the forwarder is always a
        process on this machine, so a board exposed with `--host` has no producer for this route
        on the network and a LAN peer could only use it to forge the tile. A forwarding header is
        refused for the same reason, by `_loopback_resource_ok`.

        Its own route rather than `/api/usage`, which stores Antigravity's receipt and stamps any
        unusable body as an arrival: a Claude body there would erase Antigravity's reading, and a
        new client against an older dashboard now meets a 404 instead. The declared length is
        checked before any read; a malformed or non-object body degrades to `{}`, which stores
        nothing; and every admitted body is answered with success, because a status line must
        never see a Compass error.
        """
        if self._is_document_navigation() or not self._loopback_resource_ok():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= CLAUDE_USAGE_BODY_CAP_BYTES:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        application = self.server.application
        response = quota.receive_claude_statusline(
            application.state,
            payload,
            now=application.clock(),
            config=application.config,
        )
        self._send(json.dumps(response, separators=(",", ":")).encode(), "application/json")

    def _dismiss(self) -> None:
        """Mark one session handled, or put one back.

        Guarded exactly like `/api/usage`: `_local_ok()` has already run, the
        declared length is checked before any read, and a malformed or non-object
        body degrades to `{}` — which names no session and therefore does nothing.

        No capability token, and that is deliberate rather than an omission. This
        is an action the page takes on the reader's behalf, and `/api/shutdown` —
        a strictly larger power over the same server — is gated by `_local_ok()`
        alone. The body carries no timestamp, so the worst a forged request can do
        is hide a row until that session's next write.

        `persisted` is answered honestly: an unwritable home still hides the row
        for this run, and the page says so rather than implying the mark will
        survive a restart.
        """
        application = self.server.application
        config = application.config
        if not config.dismissals_enabled:
            # 503, not 404, for the reason `/api/overlays` answers 503 with no
            # coordinator: under `--no-dismiss` the route exists and the store
            # does not, and a 404 would read as a build too old to have it.
            self._reject(503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.dismissal_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        state = application.state
        harness, sid = payload.get("harness"), payload.get("sid")
        if payload.get("clear") is False:
            persisted = dismissals.restore(
                config, state, harness, sid, diagnostic_sink=application.diagnostic_sink
            )
        else:
            persisted = dismissals.dismiss(
                config,
                state,
                harness,
                sid,
                now=application.clock(),
                diagnostic_sink=application.diagnostic_sink,
            )
        # The published bodies are dropped rather than waited out. Without this
        # the next GET would serve the pre-dismissal payload for up to
        # `collect_memo_sec`, and a row that stays put for two seconds after the
        # click reads as a control that did not work.
        state.snapshot.clear()
        answer = {
            "ok": True,
            "persisted": persisted,
        }
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    # The five spellings a session's identity takes across this API. `/api/lane`
    # refuses a body carrying any of them, so this is a closed list on purpose:
    # it is the thing a reviewer checks against the rest of the surface rather
    # than a filter to keep widening.
    SESSION_IDENTITY_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"harness", "sid", "session", "session_id", "resume_id"}
    )

    def _settings_post(self) -> None:
        """Change some of the reader's settings: `{"values": {key: int, bool or null}}`.

        A same-origin page only, as `/api/summary` is: a setting decides how much of a session the
        next press sends to a model, so a cross-site form must not move it. Every value is checked
        before any is written (`settings.save`), and the answer is the whole published state, so
        the screen redraws from what the store now holds rather than from what it sent.
        """
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= SETTINGS_BODY_CAP_BYTES:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"null")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = None
        values = payload.get("values") if isinstance(payload, dict) else None
        if not isinstance(values, dict):
            self._reject(400, "the body names no values")
            return
        application = self.server.application
        config = application.config
        try:
            settings.save(config, values)
        except settings.InvalidSettingError:
            # The key is not echoed: it is the caller's text, and the reason reaches the status
            # line.
            self._reject(400, "a value names no setting, or is outside its bounds")
            return
        except OSError:
            self._reject(503, "the settings store could not be written")
            return
        if "analyze_prompt_bytes" in values:
            application.snapshot.clear()
        self._send(
            json.dumps(published_settings(config), separators=(",", ":")).encode(),
            "application/json",
        )

    def _lane(self) -> None:
        """Record that a dashboard tab has a working notification lane in it.

        [DEC-19](docs/design-reading-a-session.md#dec-19-the-page-may-report-a-lane-never-a-delivery):
        the page may report that a lane EXISTS and may never report a delivery.
        So the body carries two scalars about the tab and nothing about a
        session, the record is one float for the whole board, and the reply says
        only whether a lane was recorded.

        **A body naming a session is refused rather than sanitized.** Dropping
        the field and answering 200 tells a client its per-raise claim was
        accepted, and the next client to be written against this route would
        keep sending one. The named keys are the five identity spellings the
        rest of this API uses; an unknown key is ignored, because a page that
        adds a field must not start failing against an older server.

        Only a WORKING lane is a report. A tab reporting that it has no lane
        records nothing and clears nothing: several tabs can be open, and one
        without permission says nothing about another that has it. What the
        absence of any report means is the second sentence of
        [DEC-19](docs/design-reading-a-session.md#dec-19-the-page-may-report-a-lane-never-a-delivery),
        which `deliveries` owns.

        No capability token, for `/api/dismiss`'s reason: `_local_ok()` has run,
        and the largest thing a forged request can do here is claim a tab is
        open, which makes one sentence on a review surface read as weaker
        evidence than it is.
        """
        application = self.server.application
        config = application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.lane_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"null")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            # 400 rather than a degrade to `{}`, unlike `/api/dismiss`. There a
            # body naming nothing does nothing; here it would be read as a tab
            # reporting no lane, which this route must not invent.
            self._reject(400)
            return
        if any(key in payload for key in self.SESSION_IDENTITY_KEYS):
            self._reject(400, "the lane report names a session, and it may not")
            return
        reported = payload.get("supported") is True and payload.get("permission") == "granted"
        if reported:
            state = application.state
            with state.lane_lock:
                state.lane_reported_at = application.clock()
            # The published bodies carry the lane sentence, so they are dropped
            # for `/api/dismiss`'s reason: without this the next GET serves the
            # pre-report payload for up to `collect_memo_sec`.
            state.snapshot.clear()
        answer = {"ok": True, "reported": reported}
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _tripwire(self) -> None:
        application = self.server.application
        if not application.config.tripwires_enabled:
            self._reject(503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 1024:
            self._reject(413)
            return
        try:
            request = json.loads(self._read_body(length) or b"null")
        except (ValueError, RecursionError):
            request = None
        # Save/Rearm start from current files, even if the preceding GET was memoized.
        with application.state.collect_memo_lock:
            application.collect(show_all=False)
            answer = tripwires.mutate(
                application.config, application.state, request, application.clock()
            )
            application.snapshot.clear()
        self._send(json.dumps(answer).encode(), "application/json", code=answer["status"])

    def _invalid_paseo_keep(self, payload: dict[str, Any]) -> bool:
        if "paseo_keep" not in payload and not (
            "settle_through" in payload
            and self.headers.get(runtime_config.PASEO_CLIENT_HEADER)
            == runtime_config.PASEO_CLIENT_VALUE
        ):
            return False
        return (
            set(payload) != {"harness", "sid", "expected_revision", "settle_through", "paseo_keep"}
            or payload.get("harness") not in ("claude", "codex")
            or type(payload.get("expected_revision")) is not int
            or runtime_reading.valid_prompt_time(payload.get("settle_through")) is None
            or not isinstance(payload.get("paseo_keep"), str)
            or not re.fullmatch("[0-9a-f]{64}", payload["paseo_keep"])
        )

    def _annotate(self) -> None:
        """Record what the reader typed this session should achieve, or clear it.

        Guarded like `/api/dismiss`: `_local_ok()` has already run, the declared
        length is checked before any read, and a malformed body degrades to
        `{}`, which names no session and does nothing.

        The two text fields are type-checked BEFORE redaction, which is
        `/api/ask`'s discipline rather than `/api/dismiss`'s. `rows.safe_text`
        does `str(value or "")`, so a dict reaching it publishes its Python repr
        — including anything inside it — where a string would have been
        redacted. That is a 400 rather than a silent stringification, because
        the reader needs to know their words were not saved.

        `persisted` is answered honestly, for `_dismiss`'s reason: an unwritable
        home still holds the annotation for this run, and the page says so
        rather than implying it will survive a restart. `outcome` beside it is
        the store's own token (`annotations.OUTCOMES`), because `persisted` is
        one bit and the page has four sentences: a refusal and a failed write
        were both `false`, a minted revision and a repeat of the last one were
        both `true`. `persisted` keeps its meaning -- true whenever the words
        are on disk, which an unchanged save's are -- so nothing that reads it
        changes truth value (decisions.md, DRC-4543).

        Each HTTP 200 reply carries `reason`: a closed object for `line_too_long`,
        `too_many_lines`, `unmatchable_session`, `unreadable_revision` or `stale_found_goal`,
        and null on every other
        arm. Line diagnostics come from the store. An identity that cannot
        match a published row uses HTTP 200 with `outcome: refused`, rather
        than the malformed-body 400, so clients receive this structured
        explanation. Word saves share dismissals' matchability rule, applied
        to the store's normalized key; native Claude UUIDs must first resolve
        to the row's published sid. Discards and metadata updates can still
        reach entries stored under native Claude UUIDs by earlier builds.
        For every harness, Compass refuses saves and clears if the session
        id has 64 characters or more, contains a redaction marker or changes
        under masking, control removal or trimming.
        """
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            # 503, not 404: under `--no-annotations` the route exists and the
            # store does not, and a 404 would read as a build too old to have it.
            self._reject(503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        harness, sid = payload.get("harness"), payload.get("sid")
        # The identity is untrusted too, and it reaches `rows.safe_text` by
        # the same path the text does. An earlier version checked only the two
        # text fields, which let a dict harness land a store entry keyed on its
        # Python repr.
        if (
            self._invalid_paseo_keep(payload)
            or _annotation_body_refused(payload)
            or not isinstance(harness, str)
            or not isinstance(sid, str)
        ):
            self._reject(400)
            return
        state = application.state
        receipt: dict[str, int] = {}
        reason: dict[str, str | int] = {}
        outcome, withdrew, summary = self._annotation_outcome(
            harness, sid, payload, receipt=receipt, reason=reason
        )
        # Dropped rather than waited out, for `_dismiss`'s reason: the next GET
        # would otherwise serve the pre-save payload for up to `collect_memo_sec`.
        state.snapshot.clear()
        current = annotation_store.published(
            None
            if reason.get("code") == "unmatchable_session"
            else annotation_store.find(annotation_store.active(config, state), harness, sid)
        )
        answer = {
            "ok": True,
            "persisted": outcome
            in (annotation_store.OUTCOME_STORED, annotation_store.OUTCOME_UNCHANGED),
            "outcome": outcome,
            "reason": reason or None,
            "revision": current["revision"],
            # The save's own result under the write lock, not a later writer's revision.
            "saved_revision": receipt.get("saved_revision"),
            "revision_count": current["revision_count"],
            # When the discard this session carries a record of happened, or
            # None. Read back through `published` like the two above it, so
            # one clear arm cannot report a record the store did not make:
            # discarding a session that never had an entry answered exactly
            # like discarding two revisions of words (DRC-4565).
            "discarded": current["discarded_at"],
            # The second store's answer, and never folded into `outcome`: the
            # six `OUTCOMES` tokens are the annotation store's closed vocabulary and the
            # page's save path reads them too. True on every arm that owes no
            # withdrawal, so a reader of the wire sees one field with one
            # meaning rather than a key that appears only sometimes.
            "withdrew": withdrew,
            # The third store's answer, for the same reason: `deleted`, `absent` or a refusal
            # token when a discard took the session's summary, and `untouched` on every arm
            # that owes it nothing.
            "summary": summary,
            # How many revisions a discard took, counted under the store's lock, so a figure of
            # zero is a discard that found nothing and null is an arm that is not a discard.
            "removed": receipt.get("removed_revisions"),
        }
        if "group" in payload:
            answer["saved_group"] = (
                (annotation_store.group_text(payload["group"]) or None)
                if answer["persisted"]
                else None
            )
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _annotation_refusal(self, harness: str, sid: str) -> str:
        refusal = annotation_store.session_id_refusal(harness, sid)
        if harness == "codex":
            application = self.server.application
            if not refusal:
                stored = annotation_store.refresh(application.config, application.state)
                if annotation_store.find(stored, harness, sid) is not None:
                    application.collect_json(show_all=True, passive=True)
            if sid.strip() in application.state.codex_collisions:
                return annotation_store.CODEX_ID_COLLISION
        return refusal

    def _annotation_outcome(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        *,
        receipt: dict[str, int] | None = None,
        reason: dict[str, str | int],
    ) -> tuple[str, bool, str]:
        application = self.server.application
        config = application.config
        state = application.state
        settle_through = payload.get("settle_through")
        withdrew = True
        summary = "untouched"
        changes_words = "add_direction" in payload or (
            "not_accurate" not in payload and ("adopt" in payload or settle_through is None)
        )
        key = annotation_store._key(harness, sid)  # noqa: SLF001 - store identity
        if refusal := self._annotation_refusal(key[0] or harness, sid):
            reason.update(code="unmatchable_session", message=refusal)
            return annotation_store.OUTCOME_REFUSED, withdrew, summary
        if payload.get("clear") is not True and changes_words and not dismissals.is_matchable(*key):
            return annotation_store.unmatchable_key(key, reason), withdrew, summary
        if payload.get("clear") is True:
            # What went is what the store counted under its lock. The cached copy this route
            # used to read first can trail a save from another tab, and a discard decided on it
            # left the summary standing under words that were gone (DRC-4939).
            counted = receipt if receipt is not None else {}
            outcome = annotation_store.clear(
                config,
                state,
                harness,
                sid,
                reason=reason,
                diagnostic_sink=application.diagnostic_sink,
                receipt=counted,
                expected_resume_id=payload.get("expected_resume_id") or "",
                # Checked when sent, as Keep's is: a discard from a page drawn
                # before another tab's or dashboard's save is refused rather
                # than taking words its reader never saw.
                expected_revision=payload.get("expected_revision"),
            )
            withdrew = _withdraw_raises(application, outcome, harness, sid)
            # Only words that were really discarded take the summary with them. A clear over
            # nothing typed, or over a session already discarded, deleted nothing, and the
            # summary does not depend on saved intent.
            if outcome == annotation_store.OUTCOME_STORED and counted.get("removed_revisions"):
                reading_long_coordinator.stop(
                    application, f"{harness}:{sid}", reason="intent-changed"
                )
                try:
                    summary = summary_jobs.discard(application, harness, sid)
                except (OSError, ValueError):
                    summary = "unwritable"
        elif "add_direction" in payload:
            outcome = self._add_direction(harness, sid, payload)
        elif "not_accurate" in payload:
            # A fourth arm on this route, for the settle arm's reason: the
            # subject is the same session's annotation and the reply shape is
            # the same. Only the token is stored, and nothing else is read.
            outcome = annotation_store.mark_not_accurate(
                config,
                state,
                harness,
                sid,
                read_at=payload.get("read_at"),
                on=payload.get("not_accurate"),
                reason=reason,
                diagnostic_sink=application.diagnostic_sink,
            )
        elif "adopt" in payload:
            # With `settle_through` beside it this is Keep where no analysis
            # can start (no reader, or model calls paused): the draft is adopted and
            # the directions settled in one write, and nothing is read.
            outcome = self._adopt_prompt(
                harness,
                sid,
                payload,
                standalone=True,
                reason=reason,
                settle_through=settle_through,
                receipt=receipt,
                empty_intent_only=payload.get("empty_intent_only") is True,
            )
        elif settle_through is not None:
            outcome = self._settle_annotation(harness, sid, payload, reason)
        else:
            outcome = self._save_annotation_words(harness, sid, payload, receipt, reason)
        return outcome, withdrew, summary

    def _settle_annotation(
        self, harness: str, sid: str, payload: dict[str, Any], reason: dict[str, str | int]
    ) -> str:
        application = self.server.application
        guard = None
        reviewed = payload.get("reviewed")
        if "paseo_keep" in payload:
            # Rebuild the open set before taking the writer lock. Recheck its sources
            # under the lock in case the press had to wait behind another writer.
            _, panel = self._paseo_panel((harness, sid))
            target = panel.get("keep_goal")
            if not target or target["request"] != payload:
                return annotation_store.OUTCOME_REFUSED
            reviewed = [[item["fact_id"], item["at"]] for item in target["messages"]]
            guard = functools.partial(paseo.keep_current, application, target=target)
        return annotation_store.settle(
            application.config,
            application.state,
            harness,
            sid,
            through=payload["settle_through"],
            reviewed=reviewed or [],
            now=application.clock(),
            expected_revision=payload.get("expected_revision"),
            still_current=guard,
            reason=reason,
            diagnostic_sink=application.diagnostic_sink,
        )

    def _save_annotation_words(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        receipt: dict[str, int] | None,
        reason: dict[str, str | int] | None,
    ) -> str:
        application = self.server.application
        config, state = application.config, application.state
        goal, output = payload.get("goal"), payload.get("output")
        # One clock read for both, so the window start is "at or before"
        # the very save it is stored beside.
        now = application.clock()
        native_sources = None
        direction_source = None
        direction_digest = None
        if "found_goal" in payload:
            native_sources = self._found_goal_sources(
                harness, sid, goal, payload["found_goal"], reason
            )
            if native_sources is None:
                return annotation_store.OUTCOME_REFUSED
        if "direction_source" in payload:
            source = records.as_dict(payload["direction_source"])
            direction_source = codex_holds.native_reference(source)
            direction_digest = source.get("review_digest")
            if (
                harness != "codex"
                or native_sources is not None
                or direction_source is None
                or not isinstance(goal, str)
                or not goal.strip()
                or ("review_digest" in source and not self._source_digest(direction_digest))
            ):
                return annotation_store.OUTCOME_REFUSED
        native_lookup = None
        if direction_source is not None and isinstance(goal, str):
            native_lookup = functools.partial(
                self._direction_excerpt_facts, sid, direction_source, direction_digest, goal
            )
        elif native_sources is not None:
            native_lookup = functools.partial(self._codex_native_facts, sid)
        return annotation_store.annotate(
            config,
            state,
            harness,
            sid,
            expected_resume_id=payload.get("expected_resume_id") or "",
            goal=goal,
            group=payload.get("group"),
            output=output,
            lines=payload.get("lines"),
            expected_revision=payload.get("expected_revision"),
            origins=payload.get("origins"),
            now=now,
            window_start=self._typed_window_start(harness, sid, now)
            if any(k in payload for k in ("goal", "output", "lines"))
            else None,
            read_from_now=payload.get("read_from_now") is True,
            receipt=receipt,
            found_sources=native_sources,
            direction_source=direction_source,
            native_source_lookup=native_lookup,
            reason=reason,
            diagnostic_sink=application.diagnostic_sink,
        )

    def _typed_window_start(self, harness: str, sid: str, saved_at: float) -> float | None:
        """Where typed words saved now start reading work, or None for the save time.

        Read from the session's record as the reading route reads it. A save
        is never refused for it: a record that cannot be read opens the window
        at the save, which is what a build without window starts did. Found in
        the all-sessions collection, because a reader can save from that view
        and the default one leaves an aged session out.
        """
        try:
            row = self._published_row(harness, sid)
            if row is None:
                return None
            facts = self._session_facts(row)
        except Exception:  # noqa: BLE001 (an unreadable record costs the window, never the save)
            return None
        return runtime_reading.typed_window_start(
            codex_holds.eligible_facts(facts), harness, sid, saved_at
        )

    def _reading_refusal(self, payload: dict[str, Any], *, off: bool = False) -> int | None:
        """The status this press must be refused with, or None to proceed.

        Its own function rather than a ladder inside the handler, because
        `http_api.py` carries no complexity exemption in `pyproject.toml` and
        because every condition here is then unit-testable without a socket.

        Ordered cheapest-first and ALL of it before anything reaches the
        model. A gate that answers 503 after spending the reader's own
        capacity has not held, which is the property the route's tests assert
        by counting invocations rather than by reading status codes.

        Nine conditions against `/api/project-context`'s five. The two this
        adds beyond that route are the last two: a reading is the first thing
        in this product a reader spends capacity on by pressing a button, so
        the press is asserted rather than assumed, and nothing on render,
        poll, reconnect, resume, focus change or revision save carries it.
        """
        # Admission precedes availability reads: a remote peer learns neither body validity
        # nor whether a reading provider or its store is enabled.
        if self._is_document_navigation() or not self._reader_resource_ok():
            return 403
        config = self.server.application.config
        # Pause model calls also stops goal summaries, which need neither the
        # annotation store nor a qualified reading provider, so an off is
        # never refused for the absence of what Analyze needs.
        available = off or (
            config.annotations_enabled
            and not config.model_calls_disabled
            and annotation_store.any_reading_enabled()
        )
        # A table rather than a ladder, for the reason the POST routes below
        # are one: the conditions read as a list of what must be true, and a
        # ladder of early returns puts this function over ruff's return cap
        # without making any of them clearer. Every condition is a pure read,
        # so evaluating all of them costs nothing and the order is documentation.
        checks: tuple[tuple[bool, int], ...] = (
            # 503 rather than 404, for `_annotate`'s reason: under
            # `--no-annotations` the route exists and the store does not.
            # The button and this route read the same constants, so they agree
            # by construction and a local `curl` cannot outrun the check. Any
            # provider opens the route; which one may run is the route's
            # question, answered below from the harness.
            (not available, 503),
            (payload.get("observer_model") != 1, 400),
            (payload.get("press") is not True, 400),
        )
        for failed, status in checks:
            if failed:
                return status
        return None

    def _reading_long_plan(self, url: ParseResult) -> None:
        if self._is_document_navigation() or not self._reader_resource_ok():
            self._reject(403)
            return
        query = parse_qs(url.query, keep_blank_values=True)
        if (
            set(query) != {"harness", "sid"}
            or any(len(values) != 1 for values in query.values())
            or not reading_long_preview.identity(query["harness"][0], query["sid"][0])
        ):
            self._reject(400)
            return
        application = self.server.application
        if not application.config.annotations_enabled:
            self._reject(503)
            return
        preview = reading_long_preview.describe(application, query["harness"][0], query["sid"][0])
        self._send(json.dumps({"ok": True, "long_plan": preview}).encode(), "application/json")

    def _reading_long_history(self, url: ParseResult) -> None:
        if self._is_document_navigation() or not self._reader_resource_ok():
            self._reject(403)
            return
        query = parse_qs(url.query, keep_blank_values=True)
        if (
            set(query) != {"harness", "sid"}
            or any(len(values) != 1 for values in query.values())
            or not reading_long_preview.identity(query["harness"][0], query["sid"][0])
        ):
            self._reject(400)
            return
        application = self.server.application
        if not application.config.annotations_enabled:
            self._reject(503)
            return
        history = reading_long_history.read(
            application.config, query["harness"][0], query["sid"][0], now=application.clock()
        )
        self._send(json.dumps({"ok": True, "long_history": history}).encode(), "application/json")

    @staticmethod
    def _valid_long_discard(payload: Any) -> bool:
        return (
            isinstance(payload, dict)
            and set(payload) == {"harness", "sid", "job", "press", "observer_model"}
            and reading_long_preview.identity(payload["harness"], payload["sid"])
            and isinstance(payload["job"], str)
            and len(payload["job"]) == 32
            and all(char in "0123456789abcdef" for char in payload["job"])
            and payload["press"] is True
            and type(payload["observer_model"]) is int
            and payload["observer_model"] == 1
        )

    def _reading_long_discard(self) -> None:
        if not self._resource_admitted():
            self._refuse_resource()
            return
        application = self.server.application
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= application.config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, RecursionError):
            payload = None
        if not self._valid_long_discard(payload):
            self._reject(400)
            return
        refused = self._reading_refusal(payload, off=True)
        if refused is not None:
            self._reject(refused)
            return
        status, discarded, reason = self._discard_long_marker(payload)
        self._send(
            json.dumps({"ok": discarded, "discarded": discarded, "reason": reason}).encode(),
            "application/json",
            status,
        )

    def _discard_long_marker(self, payload: dict[str, Any]) -> tuple[int, bool, str]:
        application = self.server.application
        probes = application.long_recovery_probes
        if not application.config.annotations_enabled or probes is None:
            return 503, False, "discard-unavailable"
        # Attribute the request before the mutation owner takes its own publication lock.
        # Its locked reread validates this immutable job/header again; never nest that lock.
        marker = reading_long_markers.load(application.config, payload["job"])
        association = marker["header"].get("publication") if marker is not None else None
        if (
            association is None
            or association["harness"] != payload["harness"]
            or association["sid"] != payload["sid"]
        ):
            return 409, False, "marker-unavailable"
        try:
            result = reading_long_recovery.discard_terminal(
                application.config,
                application.state,
                job_id=payload["job"],
                now=application.clock(),
                alive=probes[0],
                process_exists=probes[1],
                diagnostic_sink=application.diagnostic_sink,
            )
        except Exception:  # noqa: BLE001 - an unavailable probe/store never proves retirement
            return 503, False, "discard-unavailable"
        if result.retired:
            application.state.snapshot.clear()
            return 200, True, "" if result.receipt_released else "receipt-unresolved"
        retained = {
            "clock-invalid",
            "marker-unavailable",
            "marker-changed",
            "owner-current",
            "owner-unresolved",
            "accounting-unknown",
            "publication-unattributed",
            "discard-unproved",
            "retirement-unresolved",
        }
        if result.reason in retained:
            return 409, False, result.reason
        return 503, False, "discard-unavailable"

    def _reading(self) -> None:
        """Read one session against the words typed against it.

        No capability token. The precedent is the quota fetch rather than the
        event ingress: the harm is a side effect on the reader's own capacity
        rather than a forged claim about a session, and it is held by the
        same-origin and navigation refusals above. The accepted exposure -- a
        local process with no fetch metadata can spend one reading -- is in
        SECURITY.md rather than left to be discovered.

        An unknown session answers 200 with `produced: false` and never 404,
        for `_focus`'s ruling: a harness name is public and a session id is
        not, so a 404 here would be an existence oracle.
        """
        if not self._resource_admitted():
            self._refuse_resource()
            return
        application = self.server.application
        config = application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        self._reading_dispatch(payload)

    def _reading_dispatch(self, payload: dict[str, Any]) -> None:
        application = self.server.application
        refusal: int | None
        if not self._resource_admitted():
            self._refuse_resource()
            return
        if not reading_long_preview.valid_ingress(payload) or (
            "typed_action" in payload
            and (
                payload["typed_action"] not in ("drift", "drift again")
                # Typed actions authorize ordinary drift only, never the long-mode branch.
                or payload.get("mode") == "long"
            )
        ):
            refusal = 400
        else:
            refusal = self._reading_refusal(
                payload,
                off=payload.get("consent") in ("off", "on")
                or payload.get("ci_read") in ("off", "on"),
            )
        if refusal is not None:
            self._reject(refusal)
            return
        if payload.get("mode") == "long":
            preview = reading_long_preview.describe(application, payload["harness"], payload["sid"])
            # Adoption must finish before the preview is bound to saved intent.
            # Refuse here, before legacy Keep/adoption can mutate that intent.
            changed = "adopt" in payload or reading_long_preview.changed(payload, preview)
            if changed:
                self._send(
                    json.dumps({"ok": False, "produced": False, "reason": "plan-changed"}).encode(),
                    "application/json",
                    409,
                )
            else:
                self._long_press_row = reading_long_preview._published(  # noqa: SLF001 - cached metadata only
                    application, payload["harness"], payload["sid"]
                )[0]
                self._reading_press(payload["harness"], payload["sid"], payload)
            return
        if self._reading_setting(payload):
            return
        harness, sid = payload.get("harness"), payload.get("sid")
        if not isinstance(harness, str) or not isinstance(sid, str) or not harness or not sid:
            self._reject(400)
            return
        if "unasked_grant" in payload:
            self._unasked_grant(harness, payload)
            return
        if "typed_action" in payload:
            self._typed_press(harness, sid, payload)
        else:
            self._reading_press(harness, sid, payload)

    def _typed_press(self, harness: str, sid: str, payload: dict[str, Any]) -> None:
        """A press marked as from inside a session, sent on only when the typed command backs it.

        The typed record is held before the press, so a concurrent press on it is refused, and
        given back unless a reading started: a refusal on the way (the daily cap, a pause, consent,
        a changed revision, one already running) must not use up the person's command.
        """
        uuid = self._typed_record(harness, sid, payload)
        if not uuid:
            return
        self._press_started = False
        try:
            self._reading_press(harness, sid, payload)
        finally:
            if not self._press_started:
                typed_press.release(self.server.application.config, uuid)

    def _typed_record(self, harness: str, sid: str, payload: dict[str, Any]) -> str:
        """The typed record's id when a press marked as from inside a session follows it, else "".

        Read from the transcript at press time, before Keep, adoption or any charge, so a refused
        press changes nothing. Answered when it does not. The owner's later ruling of 2026-11-06 in
        docs/design-reading-a-session.md, and `typed_press`, say why.
        """
        action = payload["typed_action"]
        if action not in typed_press.ACCEPTS:
            self._reject(400)
            return ""
        application = self.server.application
        transcript = (
            runtime_observer.resolve_transcript(application.config, application.state, harness, sid)
            if harness in ("claude", "codex")
            else None
        )
        reason, uuid = typed_press.admit(application.config, transcript, action, harness)
        if not reason:
            return uuid
        self._send(
            json.dumps({"ok": False, "produced": False, "reason": reason}).encode(),
            "application/json",
            409,
        )
        return ""

    def _reading_setting(self, payload: dict[str, Any]) -> bool:
        """Answer the body variants that change a setting, not a reading. True when one did."""
        application = self.server.application
        if "ci_read" in payload:
            self._ci_read_setting(payload["ci_read"])
        elif payload.get("consent") == "off":
            self._pause_model_calls()
        elif payload.get("consent") == "on":
            with self.server.model_switch:
                answer = reading_policy.resume(application.config, now=application.clock())
            self._reading_permission_reply(answer, off=True)
        else:
            return False
        return True

    def _ci_read_setting(self, answer: Any) -> None:
        """The page's switch for the GitHub and GitLab read: `on` or `off`, nothing else.

        Guarded as the route is, so a lured navigation or a cross-site fetch cannot flip it. It
        writes one marker and reads nothing, and `--no-ci-read` holds it off whatever is sent.
        [DEC-30](docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)
        """
        config = self.server.application.config
        if answer not in ("on", "off"):
            self._reject(400)
            return
        if config.ci_read_enabled and not ci_read.set_setting(config, on=answer == "on"):
            self._reject(503)
            return
        self.server.application.state.snapshot.clear()
        self._send(
            json.dumps({"ok": True, "ci_read": ci_read.setting(config)}).encode(),
            "application/json",
        )

    def _pause_model_calls(self) -> None:
        application = self.server.application
        with reading_policy.pause_sweep(application.config):
            # Live and unasked checks have no permission epoch. Finish their
            # sweep before Resume can admit replacements on this dashboard.
            with self.server.model_switch:
                active_summaries = summary_jobs.active_jobs(application)
                answer, permission, calls = reading_policy.pause(
                    application.config, now=application.clock()
                )
                # A poll during enumeration must not reuse a pre-pause snapshot.
                application.state.snapshot.clear()
                launches: list[supervise.Launch] = list(calls)
                # And an unasked check already running (owner, 2026-10-20).
                if application.unasked_lane is not None:
                    launches.append(application.unasked_lane.stop())
                launches.extend(live_monitor.launches(application.config))
                # And a Live monitor check in flight; its reply cannot publish.
                # [DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)  # noqa: E501
                if isinstance(application.live_leases, live_lease.Leases):
                    application.live_leases.stop_all("paused")
                else:
                    live_monitor.cancel_all(application.config, "model-calls-paused")
            launches.extend(reading_long_coordinator.stop_all(application, permission))
            launches.extend(runtime_reading_jobs.pause_all(application, permission))
            launches.extend(
                summary_jobs.stop_running(
                    application, "model-calls-paused", permission, active=active_summaries
                )
            )
            if pending := reading_policy.await_launches(launches):
                reading_policy.remember_pending(application.config, pending)
        reading_policy.await_goal_publications(calls)
        # Resume can land during a slow launch or save. A later read cannot repair a failed write.
        if answer["reason"] != "store-unavailable":
            answer = reading_policy.status(application.config, now=application.clock())
        self._reading_permission_reply(answer, off=True)

    def _unasked_grant(self, harness: str, payload: dict[str, Any]) -> None:
        """The Drift card's "Allow Codex to run unasked checks" toggle, and its revoke.

        A body variant of this route rather than a route of its own, so it is
        held by the same navigation, origin and press refusals. Only Codex takes
        a grant: the Claude Code producer runs unasked checks under the owner's
        acceptance with no grant of its own (owner, 2026-10-20). The grant binds
        to the destination the page showed, read from the lane's own route, and
        is refused while model calls are paused rather than lifting the pause.
        [DEC-18](docs/design-reading-a-session.md#amended-2026-10-20-unasked-checks-remain-reachable)
        """
        application = self.server.application
        allowed = payload["unasked_grant"]
        if not isinstance(allowed, bool):
            self._reject(400)
            return
        if application.unasked_lane is None:
            self._reject(503)
            return
        if not allowed:
            self._unasked_revoke()
            return
        route = runtime_reading_route.resolve(harness, config=application.config, unasked=True)
        reason = (
            route["reason"]
            if not route["provider"]
            else "no-grant-needed"
            if route["provider"] != runtime_reading_route.CODEX
            else "provider-changed"
            if payload.get("provider") != route["provider"]
            else "destination-changed"
            if payload.get("words_destination") != route["words_destination"]
            else "model-changed"
            if payload.get("model", route["model"]) != route["model"]
            else ""
        )
        if reason:
            # The page refreshes on this answer, and a memoized snapshot would
            # redraw the stale route it pressed against.
            application.state.snapshot.clear()
            self._send(
                self._reading_json({"ok": False, "produced": False, "reason": reason}),
                "application/json",
                409,
            )
            return
        answer = reading_policy.set_unasked_grant(
            application.config,
            True,
            now=application.clock(),
            provider=route["provider"],
            destination=route["words_destination"],
            destinations=runtime_reading_route.destinations(),
        )
        self._unasked_grant_reply(answer)

    def _unasked_revoke(self) -> None:
        """Delete the stored Codex grant whatever today's route is.

        The route and destination checks guard a grant only. A revoke that had to
        match today's route could not be made once Claude Code took the route,
        and the stored grant would take effect again the day Codex returned.
        """
        application = self.server.application
        codex = runtime_reading_route.CODEX
        destinations = runtime_reading_route.destinations()
        answer = reading_policy.set_unasked_grant(
            application.config,
            False,
            now=application.clock(),
            provider=codex,
            destination=destinations.get(codex, ""),
            destinations=destinations,
        )
        if answer["reason"] in {"", "daily-cap"} and application.unasked_lane is not None:
            application.unasked_lane.stop(codex)
        self._unasked_grant_reply(answer)

    def _unasked_grant_reply(self, answer: reading_policy.Status) -> None:
        application = self.server.application
        # The reader-requested cap is not the lane's bound, so a spent day still saves.
        accepted = answer["reason"] in {"", "daily-cap"}
        application.state.snapshot.clear()
        # Collect behind any in-flight pre-write board. The policy and revision
        # travel together from one immutable snapshot, exactly as /api/data serves
        # them; stamping the earlier `answer` with a later cursor would misorder a
        # concurrent grant. See docs/design-reader-state.md.
        revision, board = application.collect_json(show_all=False)
        self._send(
            self._reading_json(
                {
                    "ok": accepted,
                    "produced": False,
                    "reading": json.loads(board)["reading"],
                    "board_revision": runtime_snapshot.format_revision(revision),
                }
            ),
            "application/json",
            200 if accepted else 409 if answer["off"] else 503,
        )

    def _reading_press(self, harness: str, sid: str, payload: dict[str, Any]) -> None:
        """An admitted press on one session: Keep's settlement, route, permission, job."""
        self._reading_adoption_receipt = {}
        if "settle_through" in payload:
            if not self._keep(harness, sid, payload):
                return
        elif not self._press_revision_current(harness, sid, payload):
            return
        route = self._reading_route(harness, payload)
        if route is None:
            return
        if payload.get("mode") != "long" and not self._send_settings_match(payload, route):
            return
        permission = self._reading_permission(payload, route)
        if permission["reason"]:
            self._reading_permission_reply(permission, route=route)
            return
        self._reading_adoption(harness, sid, payload, route)

    def _send_settings_match(
        self, payload: dict[str, Any], route: runtime_reading_route.Route
    ) -> bool:
        token = payload.get("consent_token")
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
            self._reading_route_refusal(route, 400, PAGE_OUTDATED_REASON)
        elif token != route.get("consent_token"):
            self.server.application.state.snapshot.clear()
            self._reading_route_refusal(route, 409, "send-settings-changed")
        else:
            return True
        return False

    def _press_revision_current(self, harness: str, sid: str, payload: dict[str, Any]) -> bool:
        """Whether a plain press names the revision stored now, or names none (DRC-4732).

        Checked first, before the route, any Allow write, the adoption and the
        job: the analysis composes from the stored entry, so a page drawn
        against an older revision would have the model read words its reader
        never saw. Keep checks its own revision in the store write it makes.
        A press that names none is an older page's, and is read as it was.
        """
        if "expected_revision" not in payload:
            return True
        expected = payload["expected_revision"]
        if isinstance(expected, bool) or not isinstance(expected, int):
            self._reject(400)
            return False
        application = self.server.application
        # From disk under the store's lock, not this process's copy, which
        # misses a save another dashboard made since its last collection
        # (wire review F3).
        read = annotation_store.fresh(
            application.config, application.state, application.diagnostic_sink
        )
        if read.entries is None:
            self._store_unreadable(read.refusal)
            return False
        if expected == _latest_revision(annotation_store.find(read.entries, harness, sid)):
            self._press_revision = expected
            return True
        self._revision_changed()
        return False

    def _store_unreadable(self, reason: str) -> None:
        """503 for a press the annotation store could not be read for, saying why.

        Never the 200 "no annotated session by that name" a busy lock used to
        get: the session may have words that another dashboard's write is
        holding for now (`annotations.FRESH_BUSY`), or the store cannot be read
        (`annotations.FRESH_UNAVAILABLE`). Nothing was started or spent.
        """
        self._send(
            self._reading_json({"ok": False, "produced": False, "reason": reason}),
            "application/json",
            503,
        )

    def _revision_changed(self) -> None:
        self._send(
            self._reading_json({"ok": False, "produced": False, "reason": "revision-changed"}),
            "application/json",
            409,
        )

    def _composes_what_was_pressed(
        self, entry: annotation_store.Annotation, *, adopted: bool
    ) -> bool:
        """Whether the entry about to reach the model is the one this press was checked against.

        Read again at the job, because a save can land between the check and
        here. A plain press names its revision. A Keep names the revision it
        settled, so its own settlement must still sit on the latest revision.
        An adoption is held by `_adoption_matches` instead, since it minted
        the revision itself.
        """
        latest = _latest_revision(entry)
        if self._keep_at is not None:
            settled = entry.get("settled")
            return settled is not None and (settled["at"], settled["revision"]) == (
                self._keep_at,
                latest,
            )
        return adopted or self._press_revision is None or self._press_revision == latest

    def _reading_cancel(self) -> None:
        """Cancel the named running analysis (DRC-4693).

        Guarded as the reading route is, by `_reading_refusal`, so a lured
        navigation, a cross-site fetch and a non-loopback peer are refused
        alike. The job id is required and must be the running job's, so a
        stale tab cannot cancel a newer press. No job, another job's id, a
        sealed job and an unknown session all answer one `409 not-running`
        body, so the route is not an existence oracle. It writes no consent
        and reserves nothing, and it never waits for the reap: the job's own
        thread does that.
        """
        if not self._resource_admitted():
            self._refuse_resource()
            return
        config = self.server.application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        refusal = self._reading_refusal(payload)
        if refusal is not None:
            self._reject(refusal)
            return
        harness, sid, job_id = payload.get("harness"), payload.get("sid"), payload.get("job")
        if not all(isinstance(part, str) and part for part in (harness, sid, job_id)):
            self._reject(400)
            return
        key = f"{harness}:{sid}"
        running = runtime_reading.published_jobs(config).get(key, {})
        cancel = (
            reading_long_coordinator.cancel
            if running.get("mode") == "long"
            else runtime_reading_jobs.cancel
        )
        accepted = cancel(self.server.application, key, str(job_id))
        self._send(
            json.dumps(
                {"ok": True, "cancelling": True}
                if accepted
                else {"ok": False, "reason": "not-running"},
                separators=(",", ":"),
            ).encode(),
            "application/json",
            202 if accepted else 409,
        )

    def _live_monitor(self) -> None:
        """Start, beat, answer and stop the Live monitor lease for one Claude Code session.

        Guarded as the reading presses are, by the navigation and loopback refusals, and answered
        before any session is read. `start` is the call that begins to spend, so it alone carries
        the `observer_model` assertion a press does. Every refusal that can be known without the
        model is the lease's own, and comes back as `ok: false` with a reason.
        """
        # [DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)  # noqa: E501
        config = self.server.application.config
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = None
        parsed = _lease_request(payload, config.ask_project_cap_chars)
        starting = parsed is not None and parsed[3] == "start"
        if parsed is None or (starting and payload.get("observer_model") != 1):
            self._reject(400)
            return
        if starting and not config.annotations_enabled:
            self._reject(503)
            return
        answer = self._monitor_answer(payload, parsed)
        if answer is not None:
            self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _monitor_answer(
        self, payload: dict[str, Any], parsed: tuple[str, str, str, str, bool, str]
    ) -> dict[str, Any] | None:
        config = self.server.application.config
        starting = parsed[3] == "start"
        uuid = ""
        if starting and "typed_action" in payload:
            if payload["typed_action"] != "monitor on" or parsed[5] != "terminal":
                self._reject(400)
                return None
            uuid = self._typed_record(parsed[0], parsed[1], payload)
            if not uuid:
                return None
        accepted = False
        terminal: dict[str, Any] = {}
        try:
            answer = _lease_answer(
                _live_leases(self.server.application),
                *parsed,
                prepare=(lambda: self._prepare_terminal_monitor(parsed[0], parsed[1], terminal))
                if starting and parsed[5] == "terminal"
                else None,
            )
            accepted = answer.get("ok") is True
            if accepted and terminal:
                answer["terminal"] = terminal
                destination = answer["state"]["destination"]
                # Record only a start whose receipt can be printed. A failed write leaves it due.
                with contextlib.suppress(reading_policy.RefusedError):
                    reading_policy.note(
                        config,
                        kind="monitor",
                        provider=live_monitor.PROVIDER,
                        destination=destination,
                        content=reading_policy.WORDS_CONTENT_VERSION,
                        tool_output=destination,
                        now=self.server.application.clock(),
                    )
        finally:
            if uuid and not accepted:
                typed_press.release(config, uuid)
        return answer

    def _prepare_terminal_monitor(self, harness: str, sid: str, receipt: dict[str, Any]) -> str:
        application = self.server.application
        config, state = application.config, application.state
        application.state.snapshot.clear()
        row = _published_row_of(application, harness, sid)
        if row is None or row.get("ended_at"):
            return "unavailable"
        fresh = annotation_store.fresh(config, state)
        if fresh.entries is None:
            return "adoption-refused"
        entry = annotation_store.find(fresh.entries, harness, sid)
        receipt.update(
            page_url=terminal_sessions.session_url(
                self.server.server_port, str(row.get("project") or ""), harness, sid
            ),
            goal_status="existing" if annotation_store.has_typed_words(entry) else "missing",
        )
        draft = drift_view.intent_draft({"annotate": True}, row, annotation_store.published(entry))
        if not annotation_store.has_typed_words(entry) and draft:
            source = next(
                (
                    source
                    for source in (
                        "session-goal",
                        runtime_records.first_prompt_source(row),
                        "latest-prompt",
                    )
                    if annotation_store.prompt_candidate(row, source)
                    == (draft["text"], draft["at"])
                ),
                "",
            )
            saved: dict[str, int] = {}
            outcome = self._adopt_prompt(
                harness,
                sid,
                {
                    "adopt": source,
                    "expected_prompt": draft["text"],
                    "expected_prompt_at": draft["at"],
                },
                receipt=saved,
                empty_intent_only=True,
            )
            application.state.snapshot.clear()
            fresh = annotation_store.fresh(config, state)
            if fresh.entries is None:
                return "adoption-refused"
            entry = annotation_store.find(fresh.entries, harness, sid)
            if outcome == annotation_store.OUTCOME_STORED and saved:
                revision = (
                    next((r for r in entry["revisions"] if r["n"] == saved["saved_revision"]), None)
                    if entry
                    else None
                )
                if revision is not None:
                    receipt.update(
                        goal_status="adopted",
                        goal={
                            "text": revision["goal"],
                            "source": revision["goal_source"],
                            "at": revision["goal_source_at"],
                            "saved_revision": revision["n"],
                        },
                    )
                else:
                    receipt["goal_status"] = (
                        "existing" if annotation_store.has_typed_words(entry) else "missing"
                    )
            elif annotation_store.has_typed_words(entry):
                receipt["goal_status"] = "existing"
            else:
                return "adoption-refused"
        now = application.clock()
        board = live_monitor.board(config, now=now)
        receipt.update(
            notice_due=board["notice_due"],
            disclosure=live_monitor.disclosure(
                board["destination"], terminal=True, sid=str(row.get("resume_id") or sid)
            ),
        )
        return ""

    def _goal_find(self) -> None:
        """Find a goal in the reader's own prompts. One press, one call, nothing stored.

        Guarded as the reading route is, by `_reading_refusal`: a lured navigation, a cross-site
        fetch and a body without the press are refused before anything is read. Every refusal
        that can be known without the model comes before the prompts are collected, so a pause,
        a spent day and a harness with no prompts to read send nothing and charge nothing; the
        charge is the model seam's (`reading_policy.GuardedModel`), the same one Analyze pays at.
        An unknown session answers as a session with no prompts does, for `_focus`'s reason.
        """
        if not self._resource_admitted():
            self._refuse_resource()
            return
        config = self.server.application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        refusal = self._reading_refusal(payload)
        harness, sid = payload.get("harness"), payload.get("sid")
        if refusal is not None or not (
            isinstance(harness, str) and isinstance(sid, str) and harness and sid
        ):
            self._reject(refusal or 400)
            return
        try:
            # Keep the duplicate-press mark until the reply wins against Pause,
            # and release both before a slow socket can hold up another press.
            with contextlib.ExitStack() as marks, reading_policy.goal_call(config) as call:
                body, code = self._goal_find_reply(harness, sid, payload, call, marks)
        except reading_policy.GoalStoppedError as exc:
            self.server.application.state.snapshot.clear()
            self._goal_stopped(exc.reason)
            return
        self._send(body, "application/json", code)

    def _goal_find_reply(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        call: reading_policy.GoalCall,
        marks: contextlib.ExitStack,
    ) -> tuple[bytes, int]:
        if harness not in annotation_store.ADOPTION_HARNESSES:
            return self._goal_found(None, goal_find.WHY_NO_PROMPTS)
        route, refusal = self._resolve_reading_route(harness, payload)
        if refusal is not None:
            return self._route_refusal_body(route, refusal[1]), refusal[0]
        permission = self._reading_permission(payload, route)
        if permission["reason"]:
            return self._permission_response(permission, route=route)
        if payload.get("pause_id", "0") != permission.get("pause_id", "0"):
            raise reading_policy.GoalStoppedError
        key = (os.path.realpath(self.server.application.config.state_dir), harness, sid)
        with _GOAL_FINDING_LOCK:
            if key in _GOAL_FINDING:
                return json.dumps(
                    {"ok": False, "produced": False, "reason": "in-flight"}
                ).encode(), 409
            _GOAL_FINDING.add(key)

        def release() -> None:
            with _GOAL_FINDING_LOCK:
                _GOAL_FINDING.discard(key)

        marks.callback(release)
        return self._goal_find_session(harness, sid, route, call)

    def _goal_stopped(self, reason: str) -> None:
        self._send(
            json.dumps({"ok": False, "produced": False, "reason": reason}).encode(),
            "application/json",
            503 if reason == "store-unavailable" else 409,
        )

    def _goal_find_session(
        self,
        harness: str,
        sid: str,
        route: runtime_reading_route.Route,
        call: reading_policy.GoalCall,
    ) -> tuple[bytes, int]:
        application = self.server.application
        config = application.config
        row = self._published_row(harness, sid)
        prompts = self._goal_find_prompts(row, harness, sid) if row is not None else []
        if not prompts:
            return self._goal_found(None, goal_find.WHY_NO_PROMPTS, route=route)
        try:
            notice = reading_policy.note(
                config,
                kind="goal",
                provider=route["provider"],
                destination=route["words_destination"],
                content=reading_policy.WORDS_CONTENT_VERSION,
                tool_output="",
                now=application.clock(),
                cancelled=call.stopped.is_set,
            )
        except reading_policy.RefusedError as exc:
            return self._permission_response(exc.answer, route=route)
        try:
            adapter = (
                runtime_reading.ClaudeReadingModel
                if route["provider"] == runtime_reading_route.CLAUDE
                else runtime_reading.CodexReadingModel
            )
            model = reading_policy.GuardedModel(
                config,
                adapter(
                    config,
                    runner=runtime_observer.CheckedRunner.for_launch(supervise.run, call),
                    on_spawn=call.on_spawn,
                ),
                application.clock,
                provider=route["provider"],
                content=reading_policy.WORDS_CONTENT_VERSION,
                cancelled=call.stopped.is_set,
                # Only this event is safe under the spend transaction. Other
                # GuardedModel cancellation hooks read the permission store.
                reserve_with=functools.partial(
                    reading_policy.reserve,
                    provider=route["provider"],
                    destination=route["words_destination"],
                    content=reading_policy.WORDS_CONTENT_VERSION,
                    cancelled=call.stopped.is_set,
                ),
                destination=route["words_destination"],
                resolve_destination=lambda: runtime_reading_route.destination(route["provider"]),
            )
            result = goal_find.find(prompts, model, goal_cap=config.annotation_goal_cap_chars)
        except reading_policy.RefusedError as exc:
            # Another tab filled the day, or the pause landed, after this press was admitted.
            if notice is not None:
                call.on_publish.append(functools.partial(reading_policy.retract, config, notice))
            return self._permission_response(exc.answer, route=route)
        # The charge changes what the board publishes, so the memoised board is not served.
        application.state.snapshot.clear()
        if not result.called:
            # Nothing was sent, so the notice is withdrawn and the next press shows it.
            if notice is not None:
                call.on_publish.append(functools.partial(reading_policy.retract, config, notice))
            return self._goal_found(None, result.why, route=route, ok=False, status=503)
        found = (
            {**result.found, "found_at": application.clock()} if result.found is not None else None
        )
        if found is not None and harness == "codex":
            found = self._guard_found_goal(sid, found)
        return self._goal_found(
            found,
            result.why,
            route=route,
            notice=notice,
            ok=result.why != goal_find.WHY_MODEL_FAILED,
            status=502 if result.why == goal_find.WHY_MODEL_FAILED else 200,
        )

    def _found_goal_receipt(
        self, sid: str, goal: str, sources: list[codex_holds.NativeReference]
    ) -> str:
        body = json.dumps(["found", sid, goal, sources], separators=(",", ":"), sort_keys=True)
        return hmac.new(self.server.correction_copy_key, body.encode(), "sha256").hexdigest()

    def _found_goal_sources(
        self,
        harness: str,
        sid: str,
        goal: Any,
        value: Any,
        reason: dict[str, str | int] | None,
    ) -> list[codex_holds.NativeReference] | None:
        if harness != "codex" or not isinstance(goal, str):
            return None
        raw = records.as_dict(value)
        receipt, cited = raw.get("receipt"), raw.get("sources")
        if (
            not isinstance(receipt, str)
            or re.fullmatch(r"[0-9a-f]{64}", receipt) is None
            or not isinstance(cited, list)
            or not 0 < len(cited) <= goal_find.MAX_PROMPTS
        ):
            return None
        sources = [source for item in cited if (source := codex_holds.native_reference(item))]
        if len(sources) != len(cited):
            return None
        if not hmac.compare_digest(receipt, self._found_goal_receipt(sid, goal, sources)):
            if reason is not None:
                reason["code"] = "stale_found_goal"
            return None
        return sources

    def _codex_native_facts(
        self, sid: str, *, review: codex_holds.NativeReference | None = None
    ) -> list[dict[str, Any]]:
        application = self.server.application
        path = runtime_observer.resolve_transcript(
            application.config, application.state, "codex", sid
        )
        if path is None:
            return []
        return codex_goal_sources.prompt_facts(
            application.config, application.state, path, sid, review=review
        )

    @staticmethod
    def _source_digest(value: Any) -> bool:
        return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None

    @staticmethod
    def _direction_review_digest(text: str) -> str:
        # The browser already sees these bounded, redacted words. The native
        # record's digest stays private.
        return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()

    def _direction_excerpt_facts(
        self, sid: str, ref: codex_holds.NativeReference, digest: str | None, goal: str
    ) -> list[dict[str, Any]]:
        facts = self._codex_native_facts(sid, review=ref)
        if len(facts) != 1 or (words := facts[0].pop("direction_review_words", None)) is None:
            return []
        config = self.server.application.config
        if digest is not None:
            reviewed, _, _ = annotation_store.direction_review(
                words.text, config.annotation_line_cap_chars, cut=words.cut
            )
            return facts if self._direction_review_digest(reviewed) == digest else []
        # An open tab from before the digest can still save a current excerpt.
        choice = annotation_store.prompt_choice(
            ref["fact_id"], ref["at"], words.text, config.annotation_goal_cap_chars
        )
        if choice is None:
            return []
        text = records.strip_paste_wrapper(choice["text"])
        text = re.sub(r"^\s*(?:[0-9]+[.)]|[-*•])\s+", "", text).strip()
        return facts if text.startswith(goal.strip()) else []

    def _guard_found_goal(self, sid: str, found: dict[str, Any]) -> dict[str, Any] | None:
        sources = [codex_holds.native_reference(cite) for cite in found["cites"]]
        native = [codex_holds.fact_reference(fact, sid) for fact in self._codex_native_facts(sid)]
        windows = codex_holds.for_session(self.server.application.config, sid)
        if any(
            codex_holds.held(windows, source) or native.count(source) != 1 for source in sources
        ):
            return None
        references = [source for source in sources if source is not None]
        return {
            **found,
            "receipt": self._found_goal_receipt(sid, found["goal"], references),
            "hold_version": codex_holds.version(windows),
        }

    def _goal_find_prompts(
        self, row: dict[str, Any], harness: str, sid: str
    ) -> list[goal_find.Prompt]:
        """The reader's own prompts for one session, numbered as Full activity numbers them."""
        application = self.server.application
        facts = _prompt_facts(application, row, self._session_facts(row))
        path = runtime_observer.resolve_transcript(
            application.config, application.state, harness, sid
        )
        index = (
            entry_numbers.message_index(application.config, application.state, path, harness, sid)
            if path
            else None
        )
        return goal_find.prompts_from_facts(
            facts, ordinal=lambda fact_id: index.ordinal(fact_id) if index else None
        )

    def _goal_found(
        self,
        found: Mapping[str, Any] | None,
        why: str,
        *,
        route: runtime_reading_route.Route | None = None,
        notice: reading_policy.Notice | None = None,
        ok: bool = True,
        status: int = 200,
    ) -> tuple[bytes, int]:
        reply: dict[str, Any] = {
            "ok": ok,
            "produced": found is not None,
            "found": dict(found) if found is not None else None,
            "why": why,
        }
        if route is not None:
            reply["route"] = {
                key: route[key] for key in ("provider", "label", "vendor", "model", "harness")
            }
        if notice is not None:
            reply["notice"] = notice
        return json.dumps(reply, separators=(",", ":")).encode(), status

    def _reading_permission(
        self, payload: dict[str, Any], route: runtime_reading_route.Route
    ) -> reading_policy.Status:
        """The stored answer this Analyze press rests on. Analyze never writes one.

        An `allow: true` from an older page or a local client is read as a plain
        press: writing an Allow would lift Pause model calls without Resume model
        calls and grant the unasked lane to the provider named. Only the explicit unasked
        toggle grants it (owner, 2026-10-20). While a pause is stored the answer
        carries `model-calls-paused`, so the press is refused before any charge.
        Every provider's destination is computed by the one
        `reading_route.destination` the board publishes from, so the reply's
        `providers` is the board's and the job's reservation checks the same value.
        """
        del payload
        application = self.server.application
        today = {
            **runtime_reading_route.destinations(),
            route["provider"]: route["words_destination"],
        }
        return reading_policy.status(
            application.config,
            now=application.clock(),
            provider=route["provider"],
            destinations=today,
            content=_press_content(route["harness"]),
        )

    def _reading_route(
        self, harness: str, payload: dict[str, Any]
    ) -> runtime_reading_route.Route | None:
        route, refusal = self._resolve_reading_route(harness, payload)
        if refusal is None:
            return route
        self._reading_route_refusal(route, *refusal)
        return None

    def _resolve_reading_route(
        self, harness: str, payload: dict[str, Any]
    ) -> tuple[runtime_reading_route.Route, tuple[int, str] | None]:
        """The one provider this press may reach, or None once refused.

        From the payload's harness alone, so the answer says nothing about
        whether the session exists. Every refusal comes before any consent
        write or reservation: "Allow and check" allowed the provider the page
        named, and when that is not the provider that would run, the answer
        was given about a different receiver and records nothing. The same
        holds for where tool output goes: an Allow whose disclosure named
        another destination, or none, records nothing either. And for where the
        words go (owner, 2026-10-02): an Allow binds to `words_destination`, so
        one whose disclosure named another, or none where one is named now, is
        refused before it could bind to a destination the reader never saw.
        The Claude model on every press must also match the selection the page
        drew; a stale or missing selection records no Allow and spends nothing.
        """
        route = runtime_reading_route.resolve(harness, config=self.server.application.config)
        allow = payload.get("allow") is True
        refusal = (
            (503, route["reason"])
            if not route["provider"]
            else (409, "provider-changed")
            if payload.get("provider") != route["provider"]
            else (400, PAGE_OUTDATED_REASON)
            if allow and "words_destination" not in payload
            else (409, "destination-changed")
            if allow
            and (
                payload.get("words_destination", "") != route["words_destination"]
                or (route["destination"] and payload.get("tool_output") != route["destination"])
            )
            else (409, "destination-changed")
            if route["provider"] == runtime_reading_route.CLAUDE
            and payload.get("model") != route["model"]
            else None
        )
        return route, refusal

    def _reading_route_refusal(
        self, route: runtime_reading_route.Route, code: int, reason: str
    ) -> None:
        self._send(self._route_refusal_body(route, reason), "application/json", code)

    def _route_refusal_body(self, route: runtime_reading_route.Route, reason: str) -> bytes:
        if reason == PAGE_OUTDATED_REASON:
            route = _outdated_route(route)
        return self._reading_json(
            {"ok": False, "produced": False, "reason": reason, "route": route}
        )

    def _keep(self, harness: str, sid: str, payload: dict[str, Any]) -> bool:
        """ "Keep my intent and analyze": settle first, and answer 422 if that is refused.

        Before the route, the permission and the job, so a press that then
        cannot start an analysis -- another provider, the budget, one already
        in flight -- has still settled, as the owner ruled for DRC-4682. Over
        an unsaved draft the adoption rides in the same store write
        (`annotations.adopt`), and the adoption later in this press is then
        only checked, never repeated. Every reply after this carries the
        store's token as `settled`.
        """
        application = self.server.application
        through = payload.get("settle_through")
        expected = payload.get("expected_revision")
        # The settlement's own stamp, so the job can tell this press's
        # settlement from one written after it (`_composes_what_was_pressed`).
        now = application.clock()
        self._keep_at = now
        outcome = (
            self._adopt_prompt(
                harness,
                sid,
                payload,
                settle_through=through,
                now=now,
                receipt=self._reading_adoption_receipt,
            )
            if "adopt" in payload
            else annotation_store.settle(
                application.config,
                application.state,
                harness,
                sid,
                through=through,
                reviewed=payload.get("reviewed"),
                now=now,
                expected_revision=expected,
                diagnostic_sink=application.diagnostic_sink,
            )
            if payload.get("reviewed")
            and isinstance(expected, int)
            and not isinstance(expected, bool)
            else annotation_store.OUTCOME_REFUSED
        )
        self._keep_outcome = outcome
        if outcome in {annotation_store.OUTCOME_STORED, annotation_store.OUTCOME_UNCHANGED}:
            # Keep survives even a later refusal, which may never start a job to refresh the board.
            application.state.snapshot.clear()
            return True
        self._send(
            self._reading_json({"ok": False, "produced": False, "adoption_refused": True}),
            "application/json",
            422,
        )
        return False

    def _reading_json(self, answer: dict[str, Any]) -> bytes:
        """One reading-route reply, with Keep's settlement token when this press carried one."""
        settled = self._keep_outcome
        return json.dumps(
            {**answer, "settled": settled} if settled is not None else answer,
            separators=(",", ":"),
        ).encode()

    def _reading_adoption(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        route: runtime_reading_route.Route,
    ) -> None:
        if "adopt" in payload and self._keep_outcome is None:
            outcome = self._adopt_prompt(
                harness, sid, payload, receipt=self._reading_adoption_receipt
            )
            if outcome not in {annotation_store.OUTCOME_STORED, annotation_store.OUTCOME_UNCHANGED}:
                self._send(
                    json.dumps({"ok": False, "produced": False, "adoption_refused": True}).encode(),
                    "application/json",
                    422,
                )
                return
        if payload.get("mode") == "long":
            self._send_long_reading(payload)
        else:
            self._send_reading(
                harness, sid, route, adoption=payload if "adopt" in payload else None
            )

    def _send_long_reading(self, payload: dict[str, Any]) -> None:
        application = self.server.application
        row = self._long_press_row
        if row is None:
            self._send(
                self._reading_json(
                    {"ok": True, "produced": False, "reason": "no annotated session by that name"}
                ),
                "application/json",
            )
            return

        def rejected(started: reading_long_admission.Started, reason: str) -> None:
            reading_long_coordinator.finish_withheld(application, started, reason)

        admitted = reading_long_admission.admit(application, row, payload, on_rejected=rejected)
        if admitted.started is None:
            key = f"{payload['harness']}:{payload['sid']}"
            running = runtime_reading.published_jobs(application.config).get(key)
            self._send(
                self._reading_json(
                    {
                        "ok": False,
                        "produced": False,
                        "reason": "in-flight" if running else admitted.reason,
                        **({"job": running} if running else {}),
                    }
                ),
                "application/json",
                409,
            )
            return
        started = admitted.started
        job, route = started.context.active.job, started.context.route
        try:
            notice = reading_policy.note(
                application.config,
                kind="reading",
                provider=route.provider,
                destination=route.destination,
                content=route.content,
                tool_output=route.tool_destination,
                now=application.clock(),
            )
        except reading_policy.RefusedError as error:
            reading_long_coordinator.finish_withheld(application, started, error.answer["reason"])
            self._reading_permission_reply(error.answer)
            return
        job.notice = notice
        published = runtime_reading.published_jobs(application.config)[f"{job.harness}:{job.sid}"]
        try:
            reading_long_coordinator.launch(application, started)
        except RuntimeError:
            if notice is not None:
                reading_policy.retract(application.config, notice)
            self._send(
                self._reading_json({"ok": False, "produced": False, "reason": "no-thread"}),
                "application/json",
                503,
            )
            return
        self._press_started = True
        self._send(
            self._reading_json(
                {"ok": True, "job": published, **({"notice": notice} if notice else {})}
            ),
            "application/json",
            202,
        )

    def _adopt_prompt(  # noqa: PLR0913 - independent write guards and receipts
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        *,
        standalone: bool = False,
        reason: dict[str, str | int] | None = None,
        settle_through: Any = None,
        now: float | None = None,
        receipt: dict[str, int] | None = None,
        empty_intent_only: bool = False,
    ) -> str:
        application = self.server.application
        expected = payload.get("expected_revision")
        if settle_through is not None and not payload.get("reviewed"):
            return annotation_store.OUTCOME_REFUSED
        # Keep names its revision as Looks right does (`annotations.adopt`).
        guarded = standalone or settle_through is not None
        if guarded and (isinstance(expected, bool) or not isinstance(expected, int)):
            return annotation_store.OUTCOME_REFUSED
        # Read the source again rather than accepting client-authored provenance.
        application.state.snapshot.clear()
        for show_all in (False, True):
            _, body = application.collect_json(show_all=show_all)
            rows = [
                row
                for row in board_explanations.expand(json.loads(body))["sessions"]
                if row.get("harness") == harness and row.get("sid") == sid
            ]
            if rows:
                break
        if len(rows) != 1:
            if reason is not None and annotation_store.claude_prefix(harness, sid):
                reason.update(
                    code="unmatchable_session", message=annotation_store.CLAUDE_ID_UNPROVEN
                )
            return annotation_store.OUTCOME_REFUSED
        source = str(payload.get("adopt") or "")
        return annotation_store.adopt(
            application.config,
            application.state,
            rows[0],
            rollout=body.owners.get(sid)
            if harness == "codex" and isinstance(body, codex.Board)
            else None,
            source=source,
            reason=reason,
            expected_resume_id=payload.get("expected_resume_id"),
            expected_text=payload.get("expected_prompt"),
            expected_at=payload.get("expected_prompt_at"),
            now=application.clock() if now is None else now,
            expected_revision=expected if guarded else None,
            settle_through=settle_through,
            reviewed=payload.get("reviewed"),
            receipt=receipt,
            read_from_now=payload.get("read_from_now") is True,
            empty_intent_only=empty_intent_only,
            # Analyze and Keep (even without analysis) must not resurrect a discarded draft.
            # The explicit board adoption may deliberately replace a discard.
            reject_discarded=not standalone or settle_through is not None,
            native_source_lookup=(lambda: self._codex_native_facts(sid))
            if harness == "codex"
            else None,
            latest_source_lookup=(lambda: _latest_codex_source(application, rows[0]))
            if harness == "codex" and source == "latest-prompt"
            else None,
            whole_first_prompt=lambda: paseo.first_prompt_choice(application, rows[0]),
            expected_fact=payload.get("prompt_fact")
            if source == records.first_prompt_source(rows[0])
            else None,
            chosen=(
                self._chosen_prompt(rows[0], payload.get("prompt_fact"))
                if source == runtime_reading.PROMPT_CHOSEN
                else None
            ),
        )

    def _chosen_prompt(
        self, row: dict[str, Any], fact_id: Any
    ) -> annotation_store.PromptChoice | None:
        """The server's own choice for the fact id the page sent, or None (Q7).

        Resolve one of the five menu prompts or an explicitly selected later
        direction from this session's own record. The final adoption checks
        the offered words, source time and revision again before writing.
        """
        if not isinstance(fact_id, str) or not fact_id:
            return None
        choices = annotation_store.prompt_choices(
            row,
            _prompt_facts(self.server.application, row, self._session_facts(row)),
            self.server.application.config.annotation_goal_cap_chars,
        )
        choice = next((choice for choice in choices if choice["fact_id"] == fact_id), None)
        if choice is not None:
            return choice
        found = self._later_direction(row, fact_id)
        if found is None:
            return None
        at, words, cut, _version = found
        return annotation_store.prompt_choice(
            fact_id, at, words, self.server.application.config.annotation_goal_cap_chars, cut=cut
        )

    def _session_row(self, harness: str, sid: str) -> dict[str, Any] | None:
        """This session's published row, or None. See `_published_row`."""
        return self._published_row(harness, sid)

    def _published_row(self, harness: str, sid: str) -> dict[str, Any] | None:
        """This session's row as the board publishes it, or None.

        The default variant first, which is warm within `collect_memo_sec`, and
        the all-sessions one only when the default lacks the row: a reader can
        act from that view, and the default one leaves an aged session out. No
        clear, so the staleness floor is exactly a GET's (owner, 2026-10-02:
        the clear made every save a full all-sessions collection, about 900 ms
        of it). A row that old is what the page drew from, and what a save
        reads off it does not age: a direction's text and a window start's
        facts are read from the transcript again whatever the row's age, and
        the row supplies only identity, paths and the prompt fields
        `direction_floor` reads. The adoption arm keeps its own clear.
        """
        return _published_row_of(self.server.application, harness, sid)

    def _later_direction(
        self,
        row: dict[str, Any],
        fact_id: str,
        adopt_source: str | None = None,
        refusal: dict[str, str] | None = None,
        lookup: runtime_project_context.DirectionLookup | None = None,
        listed_facts: list[dict[str, Any]] | None = None,
    ) -> tuple[float, str, bool, str | None] | None:
        """A direction's time, whole raw text, whether it was cut and its hold version.

        Every check is the server's own: the fact must be a person's message
        in THIS session's published record, later than the words it would join
        (`annotations.direction_floor`), with its whole text read again from
        the bounded source (`project_context.direction_text`). A direction
        outside that bound is refused rather than stood in for by its summary
        (`annotations.direction_floor` cites the ruling).
        """
        application = self.server.application
        harness, sid = str(row.get("harness")), str(row.get("sid"))
        entry = annotation_store.find(
            annotation_store.active(application.config, application.state), harness, sid
        )
        floor = annotation_store.direction_floor(entry, row, adopt_source)
        if floor is None:
            return None
        lookup = lookup or runtime_project_context.direction_lookup(
            application.config, application.state, harness, sid, fact_id
        )
        if refusal is not None and lookup.reason:
            refusal["reason"] = lookup.reason
        if not lookup.words.text.strip():
            # A known earlier request is not out of reach, even when this read
            # misses it. Successful native reads already prove identity, author
            # and time; recomposing the project for each Keep source exceeded
            # the control deadline on the real long-session scratch board.
            listed = next(
                (
                    f
                    for f in (
                        listed_facts if listed_facts is not None else self._session_facts(row)
                    )
                    if f.get("fact_id") == fact_id
                ),
                None,
            )
            listed_at = runtime_reading.valid_prompt_time(listed.get("at")) if listed else None
            if (
                refusal is not None
                and listed is not None
                and (listed_at is None or listed_at <= floor)
            ):
                refusal["reason"] = "not_found"
            return None
        fact = lookup.fact
        if not isinstance(fact, dict):
            return None
        marked = copied_corrections.mark({"semantic": {"facts": [fact]}}, [row])
        fact = marked["semantic"]["facts"][0]
        if (
            fact.get("type") != "user_message"
            or fact.get("source_session") != {"harness": harness, "sid": sid}
            or fact.get(runtime_reading.COPIED_FLAG) is True
            or fact.get("at") != lookup.at
        ):
            return None
        at = runtime_reading.valid_prompt_time(fact.get("at"))
        if at is None or at <= floor:
            return None
        windows = codex_holds.for_session(application.config, sid) if harness == "codex" else None
        withheld = harness == "codex" and codex_holds.held(
            windows, codex_holds.fact_reference(fact, sid)
        )
        return (
            None
            if withheld
            else (at, lookup.words.text, lookup.words.cut, codex_holds.version(windows))
        )

    def _add_direction(self, harness: str, sid: str, payload: dict[str, Any]) -> str:
        """The `add_direction` arm: a verified later direction saved as an outcome line.

        On `/api/annotate` rather than a route of its own, for the settle
        arm's reason: the same session's annotation and the same reply. The
        fact is re-validated exactly as `POST /api/direction` opened it.
        """
        application = self.server.application
        row = self._session_row(harness, sid)
        adopt = payload.get("adopt")
        fact_id = str(payload.get("add_direction") or "")
        found = (
            self._later_direction(row, fact_id, adopt if isinstance(adopt, str) else None)
            if row is not None and fact_id
            else None
        )
        if row is None or found is None:
            return annotation_store.OUTCOME_REFUSED
        now = application.clock()
        return annotation_store.add_direction(
            application.config,
            application.state,
            row,
            source_id=fact_id,
            text=payload.get("text"),
            entry_at=found[0],
            expected_revision=payload.get("expected_revision"),
            now=now,
            replace=payload.get("replace"),
            adopt=adopt,
            expected_prompt=payload.get("expected_prompt"),
            expected_prompt_at=payload.get("expected_prompt_at"),
            window_start=self._typed_window_start(harness, sid, now),
            diagnostic_sink=application.diagnostic_sink,
            native_source_lookup=(lambda: self._codex_native_facts(sid))
            if harness == "codex"
            else None,
            latest_source_lookup=(lambda: _latest_codex_source(application, row))
            if harness == "codex" and adopt == "latest-prompt"
            else None,
            source_facts=_request_sources(application, row, self._session_facts(row)),
        )

    def _direction(self) -> None:
        """Open later directions' whole text for review (DRC-4682).

        Reads and writes nothing but the reply: the page opens the direction
        as a pending outcome line, and only the `add_direction` arm of
        `/api/annotate` saves one. Guarded as the reading route is, by the
        navigation and loopback-resource refusals, because this reply carries
        more of a prompt than any published field: the whole message, redacted
        and bounded, where the record holds its first sentence. Every
        direction it will not open answers one 200 body, never a 404, for
        `_focus`'s ruling.
        """
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            self._reject(503)
            return
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        harness, sid = payload.get("harness"), payload.get("sid")
        if not all(isinstance(part, str) and part for part in (harness, sid)):
            self._reject(400)
            return
        batch = "fact_ids" in payload
        ids = payload.get("fact_ids") if batch else [payload.get("fact_id")]
        if (
            not isinstance(ids, list)
            or not ids
            or (batch and ("fact_id" in payload or len(ids) > 64))
            or not all(
                isinstance(part, str) and part and (not batch or len(part) <= 256) for part in ids
            )
        ):
            self._reject(400)
            return
        row = self._session_row(str(harness), str(sid))
        lookups = (
            runtime_project_context.direction_lookups(
                config, application.state, str(harness), str(sid), ids
            )
            if batch and row is not None
            else [None] * len(ids)
        )
        listed_facts = (
            self._session_facts(row)
            if batch
            and row is not None
            and any(lookup and not lookup.words.text.strip() for lookup in lookups)
            else None
        )
        answers = [
            self._direction_answer(row, str(harness), fact_id, lookup, listed_facts)
            for fact_id, lookup in zip(ids, lookups, strict=True)
        ]
        answer = {"results": answers} if batch else answers[0]
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _direction_answer(
        self,
        row: dict[str, Any] | None,
        harness: str,
        fact_id: str,
        lookup: runtime_project_context.DirectionLookup | None,
        listed_facts: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        config = self.server.application.config
        refusal = {"reason": "not_found"}
        found = (
            self._later_direction(
                row, fact_id, refusal=refusal, lookup=lookup, listed_facts=listed_facts
            )
            if row is not None
            else None
        )
        if found is None:
            answer: dict[str, Any] = {
                "ok": False,
                "reason": refusal["reason"],
                "why": _DIRECTION_WHY.get(refusal["reason"], _DIRECTION_WHY["not_found"]),
            }
        else:
            text, clipped, fits = annotation_store.direction_review(
                found[1], config.annotation_line_cap_chars, cut=found[2]
            )
            choice = (
                annotation_store.prompt_choice(
                    fact_id, found[0], found[1], config.annotation_goal_cap_chars, cut=found[2]
                )
                if harness in annotation_store.ADOPTION_HARNESSES
                and not records.harness_control(found[1])
                else None
            )
            answer = {
                "ok": True,
                "fact_id": fact_id,
                "text": text,
                "clipped": clipped,
                "fits": fits,
                **({"hold_version": found[3]} if found[3] is not None else {}),
                "goal_choice": {**choice, "review_digest": self._direction_review_digest(text)}
                if choice and harness == "codex" and lookup is None
                else choice,
            }
        return answer

    def _correction(self) -> None:
        """Compose Steer back's correction for one session (DRC-4681).

        Stores nothing of its own. It reads: the reply is what
        `correction.compose` builds from the session's published row, its
        observed record and the later-direction floor, never from anything the
        page sends beyond which session. The collection `_session_row` runs may
        rewrite the semantic history store, as `/api/direction`'s does.
        Guarded as `POST /api/direction` is, because the reply carries the
        reader's whole goal and lines. Every session it will not compose for
        answers one 200 body, for `_focus`'s ruling.
        """
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            self._reject(503)
            return
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        harness, sid = payload.get("harness"), payload.get("sid")
        if not all(isinstance(part, str) and part for part in (harness, sid)):
            self._reject(400)
            return
        clock = correction.request_clock(payload)
        if clock is None:
            self._reject(400)
            return
        row = self._session_row(str(harness), str(sid)) if harness in correction.HARNESSES else None
        # An unknown session and another harness answer what a session with nothing to steer
        # from does, so a refusal says nothing about which sessions exist.
        answer: dict[str, Any] = {"ok": False, "reason": correction.REASON_NOTHING}
        if row is not None:
            entry = annotation_store.find(
                annotation_store.active(config, application.state), str(harness), str(sid)
            )
            route = runtime_reading_route.resolve(str(harness), config=config)
            context = _session_context(self.server.application, row)
            latest = entry["revisions"][-1] if entry and entry["revisions"] else None
            request_sources = (
                _request_sources(application, row, _facts_of(context), entry)
                if latest and latest["n"] == row.get("annotation_revision")
                else []
            )
            answer = correction.compose(
                row,
                _facts_of(context),
                helper_lines=_replay_helpers(application, row, context),
                clock=clock,
                person_at=_scan_of(context, str(harness), str(sid)).get("last_user_at"),
                floor=annotation_store.direction_floor(entry, row),
                bound_goal_fact=self._bound_goal_fact(row, latest, _facts_of(context)),
                line_requests=runtime_reading.line_request_floors(
                    latest, request_sources, str(harness), str(sid)
                )
                if latest
                else {},
                # The agent's messages carry a line verdict where no check can be sent
                # (owner ruling, 2026-10-03), as the previous page's `nextReadingOutputLimit` says.
                lines_judged=bool(
                    route["provider"]
                    and (
                        route["destination"]
                        or harness in runtime_project_context.AGENT_MESSAGE_HARNESSES
                    )
                ),
            )
            self._attach_copy_receipt(answer, str(harness), str(sid))
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _attach_copy_receipt(self, answer: dict[str, Any], harness: str, sid: str) -> None:
        if harness == "codex" and answer.get("ok") is True:
            answer["copy_receipt"] = self._codex_copy_receipt(sid)

    def _codex_copy_receipt(self, sid: str) -> str:
        return hmac.new(
            self.server.correction_copy_key, f"copy:{sid}".encode(), "sha256"
        ).hexdigest()

    def _correction_copied(self) -> None:
        """Register Copy message for a published session.

        Claude Code includes the clipboard text. Codex registers the press
        before writing to the clipboard and only needs the session identity.
        The resource guard protects the reader's next message. A Codex receipt
        authorizes reporting registration for that composed correction.
        """
        # The copy is the press, so it is timed on arrival: a board collection and
        # a lock wait come after, and a paste inside them would be dated before it.
        now = self.server.application.clock()
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            self._reject(503)
            return
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= copied_corrections.COPY_BODY_CAP_BYTES:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        harness, sid, text = payload.get("harness"), payload.get("sid"), payload.get("text")
        if not all(isinstance(part, str) and part for part in (harness, sid)) or (
            harness != "codex"
            and (
                not isinstance(text, str)
                or len(text) > copied_corrections.CORRECTION_CAP_CHARS
                or not copied_corrections.normalise(text)
            )
        ):
            self._reject(400)
            return
        if harness == "codex":
            self._register_codex_copy(str(sid), payload.get("receipt"), now)
            return
        outcome = (
            self._register_copy(str(harness), str(sid), str(text), now)
            if harness in copied_corrections.HARNESSES
            else copied_corrections.OUTCOME_REFUSED
        )
        unwritable = outcome == copied_corrections.OUTCOME_UNWRITABLE
        answer: dict[str, bool] = {
            "ok": not unwritable,
            "registered": outcome == copied_corrections.OUTCOME_STORED,
        }
        # Only a copy the store already holds says so. A refusal and a dropped copy keep the
        # bare answer, so an older client and a refused press read the same as before.
        if outcome == copied_corrections.OUTCOME_HELD:
            answer["unchanged"] = True
        self._send(
            json.dumps(answer, separators=(",", ":")).encode(),
            "application/json",
            503 if unwritable else 200,
        )

    def _register_codex_copy(self, sid: str, receipt: Any, now: float) -> None:
        if (
            not isinstance(receipt, str)
            or len(receipt) != 64
            or not receipt.isascii()
            or not sid.isascii()
            or not hmac.compare_digest(receipt, self._codex_copy_receipt(sid))
        ):
            self._send(b'{"ok":false}', "application/json")
            return
        application = self.server.application
        path = runtime_observer.resolve_transcript(
            application.config, application.state, "codex", sid
        )
        if self._session_row("codex", sid) is None or not path or not os.path.isfile(path):
            self._send(b'{"ok":false}', "application/json")
            return
        outcome = copied_corrections.register_codex(application.config, sid, now=now)
        if outcome == copied_corrections.OUTCOME_STORED:
            application.state.snapshot.clear()
            self._send(b'{"ok":true,"registered":true}', "application/json")
        else:
            self._send(b'{"ok":false}', "application/json", 503)

    def _register_copy(self, harness: str, sid: str, text: str, now: float) -> str:
        """Register a copy for a session the board publishes; returns the store's outcome."""
        application = self.server.application
        # Where the transcript ends is read before the lookup's collection too, for the
        # clock's reason: only a message past it can match.
        position = copied_corrections.transcript_position(
            application.config, application.state, harness, sid
        )
        if not self._session_row(harness, sid):
            return copied_corrections.OUTCOME_REFUSED
        outcome = copied_corrections.register(
            application.config,
            harness,
            sid,
            text,
            now=now,
            position=position,
            diagnostic_sink=application.diagnostic_sink,
        )
        # The lookup's own collection is memoised, and a paste written while it ran is in it
        # unrecognised, so a board read next would show that paste as the reader's words.
        if outcome == copied_corrections.OUTCOME_STORED:
            application.state.snapshot.clear()
        return outcome

    def _reading_permission_reply(
        self,
        answer: reading_policy.Status,
        *,
        off: bool = False,
        route: runtime_reading_route.Route | None = None,
    ) -> None:
        body, code = self._permission_response(answer, off=off, route=route)
        self._send(body, "application/json", code)

    def _permission_response(
        self,
        answer: reading_policy.Status,
        *,
        off: bool = False,
        route: runtime_reading_route.Route | None = None,
    ) -> tuple[bytes, int]:
        self.server.application.state.snapshot.clear()
        reason = answer["reason"]
        code = (
            200
            if off and reason != "store-unavailable"
            else 429
            if reason == "daily-cap"
            else 503
            if reason in {"store-unavailable", "run-disabled"}
            else 403
        )
        reply: dict[str, Any] = {"ok": code == 200, "produced": False, "reading": answer}
        if route is not None:
            # The press's own route, resolved now, so a page drawn before the
            # destination moved shows the changed line over today's `To:`
            # rather than over the one it drew (regressions minor 2, ui5).
            reply["route"] = route
        return self._reading_json(reply), code

    def _send_reading(
        self,
        harness: str,
        sid: str,
        route: runtime_reading_route.Route,
        *,
        adoption: dict[str, Any] | None = None,
    ) -> None:
        """Produce, store and answer. Split for the complexity cap alone."""
        application = self.server.application
        config = application.config
        state = application.state
        _revision, body = application.collect_json(show_all=False)
        rows = [
            row
            for row in board_explanations.expand(json.loads(body))["sessions"]
            if row.get("harness") == harness and row.get("sid") == sid
        ]
        # From disk under the store's lock, the entry the job is handed: the
        # cache can miss this press's own adoption, when a collection that read
        # the store before it assigned its copy after (the a11y lens's Keep over
        # a draft), and a save another dashboard made since the check.
        read = annotation_store.fresh(config, state, application.diagnostic_sink)
        if read.entries is None:
            self._store_unreadable(read.refusal)
            return
        entry = annotation_store.find(read.entries, harness, sid)
        if (
            not rows
            or entry is None
            or rows[0].get("annotation_goal_unreadable")
            or (
                annotation_store.claude_prefix(harness, sid)
                and rows[0].get("resume_id")
                and rows[0]["resume_id"] != entry.get("claude_id")
            )
        ):
            self._send(
                self._reading_json(
                    {"ok": True, "produced": False, "reason": "no annotated session by that name"}
                ),
                "application/json",
            )
            return
        if not self._composes_what_was_pressed(entry, adopted=adoption is not None):
            self._revision_changed()
            return
        if adoption is not None and not self._adoption_matches(entry, adoption):
            self._send(
                self._reading_json({"ok": False, "produced": False, "adoption_refused": True}),
                "application/json",
                422,
            )
            return
        if self._press_withheld(rows[0], entry):
            return
        key = f"{harness}:{sid}"
        # A press outranks a Live monitor tick holding this session's slot: the tick is
        # cancelled and waited for, its spend is not refunded, and the press takes the slot.
        # This is after Analyze's own route, consent and cap checks, so a refused press never
        # costs a tick.
        # [DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)  # noqa: E501
        job = live_monitor.start_with_priority(
            config,
            key,
            lambda: runtime_reading_jobs.start_job(
                config,
                key,
                provider=route["provider"],
                label=route["label"],
                now=application.clock(),
            ),
        )
        if job is None:
            # One in flight per session, and no retry: a second press starts
            # nothing and is handed the running job to show. A slot the unasked
            # lane holds has no job, and none is invented for it.
            running = runtime_reading.published_jobs(config).get(key)
            self._send(
                self._reading_json(
                    {
                        "ok": False,
                        "produced": False,
                        "reason": "in-flight",
                        **({"job": running} if running else {}),
                    }
                ),
                "application/json",
                409,
            )
            return
        self._launch_reading(job, route, rows[0], entry)

    def _launch_reading(
        self,
        job: runtime_reading.Job,
        route: runtime_reading_route.Route,
        row: dict[str, Any],
        entry: annotation_store.Annotation,
    ) -> None:
        application = self.server.application
        config = application.config
        key = f"{job.harness}:{job.sid}"
        try:
            notice = reading_policy.note(
                config,
                kind="reading",
                provider=route["provider"],
                destination=route["words_destination"],
                content=_press_content(job.harness),
                tool_output=route["destination"],
                now=application.clock(),
            )
        except reading_policy.RefusedError as exc:
            runtime_reading.end_job(config, key)
            self._reading_permission_reply(exc.answer, route=route)
            return
        job.notice = notice
        # Taken before the thread starts, which may finish before this reply.
        started = runtime_reading.published_jobs(config)[key]
        try:
            runtime_reading_jobs.launch(
                application, job, lambda hooks: self._compose_reading(row, entry, route, hooks)
            )
        except RuntimeError:
            # No thread to run it on; `launch` has already freed the slot, so
            # the next press can start one. Nothing was spent. A Keep press
            # has settled by now, so its reply says so rather than a bare 503.
            # Nothing was sent either, so the notice is withdrawn and the next
            # press shows it.
            if notice is not None:
                reading_policy.retract(config, notice)
            if self._keep_outcome is None:
                self._reject(503)
            else:
                self._send(
                    self._reading_json({"ok": False, "produced": False, "reason": "no-thread"}),
                    "application/json",
                    503,
                )
            return
        self._press_started = True
        self._send(
            self._reading_json(
                {"ok": True, "job": started, **({"notice": notice} if notice else {})}
            ),
            "application/json",
            202,
        )

    def _press_withheld(self, row: dict[str, Any], entry: annotation_store.Annotation) -> bool:
        """Answer a press the board already says cannot read, before any job, and say so.

        The same `reading.press_eligibility` the collection publishes as
        `reading_eligibility` and the job's own `eligibility` call reads, so the
        page, this check and the job cannot disagree (DRC-4758 slice A2). 200
        and not 202: nothing started, nothing was spent, and no attempt is
        counted. Recorded nowhere, because the published eligibility already
        says it on every collection. A recorded Allow stands, as it did when
        the job withheld this later.
        """
        application = self.server.application
        answer = runtime_reading.press_eligibility(
            row,
            entry["revisions"],
            now=application.clock(),
            settle_sec=application.config.reading_settle_sec,
            has_reading=bool(entry.get("assessment")),
        )
        reason = answer["reason"]
        if reason is None:
            return False
        self._send(
            self._reading_json(
                {
                    "ok": False,
                    "produced": False,
                    "reason": "withheld",
                    "withheld": reason,
                    "sentence": answer["sentence"],
                    "until": answer["until"],
                }
            ),
            "application/json",
        )
        return True

    def _adoption_matches(
        self, entry: annotation_store.Annotation, payload: dict[str, Any]
    ) -> bool:
        latest = entry["revisions"][-1] if entry["revisions"] else None
        saved = (self._reading_adoption_receipt or {}).get("saved_revision")
        return bool(
            latest
            and (saved is None or saved == latest["n"])
            and latest.get("goal_source") == payload.get("adopt")
            and (
                latest.get("goal_source_at") == payload.get("expected_prompt_at")
                or (saved == latest["n"] and latest.get("goal_source_digest"))
            )
            and latest["goal"]
            == redaction_rows.safe_text(
                payload.get("expected_prompt"),
                self.server.application.config.annotation_goal_cap_chars,
            )
        )

    def _bound_goal_fact(
        self,
        row: dict[str, Any],
        revision: Mapping[str, Any] | None,
        observed: list[Any],
    ) -> str | None:
        if row.get("harness") != "codex" or not revision or not revision.get("goal_source_digest"):
            return None
        if revision.get("n") != row.get("annotation_revision"):
            return ""
        sid = str(row["sid"])
        marked = copied_corrections.mark(
            {"semantic": {"facts": self._codex_native_facts(sid)}}, [row]
        )
        facts = codex_holds.mark_facts(self.server.application.config, marked["semantic"]["facts"])
        selected = reading_goal_proof.adopted_prompt(
            revision, facts, "codex", sid, observed=observed
        )
        return selected[0] if selected else ""

    def _compose_reading(
        self,
        row: dict[str, Any],
        entry: annotation_store.Annotation,
        route: runtime_reading_route.Route,
        hooks: runtime_reading_jobs.Hooks,
    ) -> tuple[runtime_reading.Assessment | None, str, bool]:
        """The model lane, with the observed record it reads.

        The route resolved before consent is the route that runs: one model,
        built here from it, and no second provider if that one is missing at
        launch or fails. A fresh press is the only retry.
        """
        # One check tally for the press: its listing and its output tails read the same build.
        with runtime_project_context.shared_tallies():
            application = self.server.application
            # Read at each press, so a change on the Settings screen applies to the next one.
            limits = settings.load(application.config)
            # After a context limit Claude Code reported, presses read less: no retry ran, so the
            # reader's next press is the smaller one (owner, 2026-12-01), and so is every press
            # after it until the reader changes the Prompt size limit (owner, 2026-12-02). Only on
            # the Claude route, whose CLI reported the figures.
            # docs/design-reading-a-session.md#owner-ruling-2026-12-02-the-smaller-size-lasts
            hooks.prompt_setting = analyze_diagnostics.PressSetting(
                limits.analyze_prompt_bytes, str(route.get("provider") or "")
            )
            budget, hooks.sizing = analyze_diagnostics.next_prompt_bytes(
                entry.get("prompt_sizing"), *hooks.prompt_setting
            )
            hooks.admission = analyze_capacity.Admission(
                route["provider"],
                route["model"],
                runtime_observer.CLAUDE_READING_SYSTEM_PROMPT
                if route["provider"] == runtime_reading_route.CLAUDE
                else "",
                requested_maximum=limits.analyze_prompt_bytes,
                config=application.config,
                destination=route["words_destination"],
            )
            budget, hooks.sizing = hooks.admission.size(budget, hooks.sizing)
            transcript = (
                runtime_project_context.focused_transcript(
                    application.config, application.state, row
                )
                or ""
            )
            if not transcript and row.get("harness") in {"claude", "pi"}:
                return None, runtime_reading.WITHHELD_RECORD_UNREAD, False
            press_stamp = runtime_project_context.transcript_stamp(transcript)
            # The window of the revision being read, not the previous reading's: a first press has
            # no stored one, and an edited Goal has moved it.
            revisions = entry["revisions"]
            reach = (
                runtime_project_context.PressWindow(
                    runtime_reading.window_start(revisions[-1]),
                    press_stamp,
                    limits.analyze_record_events,
                    limits.analyze_listed_checks,
                    limits.analyze_scan_megabytes * 1024 * 1024,
                )
                if revisions and press_stamp is not None
                else None
            )
            context = _session_context(application, row, reach)
            # What the press read back and the project cap kept, where it read back; else the
            # tail's.
            reached = (context.get("sources") or {}).get("message_reach")
            facts = _facts_of(context)
            read_ci: list[dict[str, Any] | None] = []

            recovered: list[dict[str, Any]] = []

            def goal_sources() -> list[dict[str, Any]]:
                recovered[:] = _adopted_goal_sources(application, row, transcript, revisions[-1])
                return recovered

            def ci() -> dict[str, Any] | None:
                # The live switch can veto this read, never add one the press did not cover.
                if route.get("ci_read") != ci_read.SETTING_ON:
                    return None
                read_ci.append(_read_ci(application, row, entry, transcript, facts, hooks))
                return read_ci[-1]

            row = annotation_store.with_settlement(row, entry)
            settled_through = row["annotation_settled_through"]
            outcome = codex_reading.produce(
                application.config,
                row,
                entry["revisions"],
                facts,
                helper_lines=runtime_project_context.local_helpers(
                    application.config,
                    application.state,
                    row,
                    facts,
                    runtime_reading.outcome_lines(revisions[-1]) if revisions else (),
                    path=transcript,
                    scan_bytes=limits.analyze_scan_megabytes * 1024 * 1024,
                ),
                # Handed over unread: `produce` runs it only once it has decided to read, so a press
                # it withholds launches no `gh` or `glab`.
                ci=ci,
                settled_through=settled_through,
                open_call_lookup=(
                    (
                        lambda: runtime_project_context.claude_open_call_at(
                            application.config, transcript
                        )
                    )
                    if row.get("harness") == "claude" and transcript
                    else None
                ),
                record_coverage_lookup=lambda: (
                    dict(reached)
                    if reached
                    else runtime_project_context.transcript_tail_coverage(
                        application.config,
                        transcript,
                        expected_stamp=press_stamp,
                    )
                    if press_stamp is not None
                    else {}
                ),
                command_counts_lookup=lambda: _command_counts_of(
                    context, str(row.get("harness")), str(row.get("sid"))
                ),
                helper_counts_lookup=lambda: _helper_counts_of(
                    context, str(row.get("harness")), str(row.get("sid"))
                ),
                goal_source_lookup=goal_sources,
                person_source_lookup=(
                    (
                        lambda wanted: (
                            runtime_project_context.transcript_window_words(
                                application.config,
                                transcript,
                                str(row.get("harness")),
                                str(row.get("sid")),
                                wanted,
                                expected_stamp=press_stamp,
                            )
                            if press_stamp is not None
                            else []
                        )
                    )
                    if row.get("harness") in {"claude", "codex"}
                    else None
                ),
                message_source_lookup=(
                    lambda wanted, cap: runtime_project_context.transcript_message_words(
                        application.config,
                        transcript,
                        str(row.get("harness")),
                        str(row.get("sid")),
                        wanted,
                        max_bytes=cap,
                        expected_stamp=press_stamp,
                    )
                ),
                # The newest recorded final reply, read whole from the source version stamped
                # above, before the context read: a file that moved since is refused there.
                # Only this press carries it; the unasked lane never builds this call.
                final_source_lookup=(
                    (
                        lambda wanted: runtime_project_context.transcript_newest_final_words(
                            application.config,
                            transcript,
                            str(row.get("harness")),
                            str(row.get("sid")),
                            wanted,
                            expected_stamp=press_stamp,
                        )
                    )
                    if press_stamp is not None
                    and row.get("harness") in runtime_project_context.AGENT_MESSAGE_HARNESSES
                    else None
                ),
                # A record never read withholds in its own sentence, not as an
                # empty one (DRC-4689).
                record_withheld=runtime_reading.record_withheld(
                    context, str(row.get("harness")), str(row.get("sid"))
                ),
                # The one caller that reads the outcome lines: the reader pressed
                # for this reading (item 12 of the ruling
                # `reading.MAX_OUTCOME_LINES` cites keeps them from
                # every other).
                read_lines=True,
                # And the one that sends what the agent said: the unasked lane
                # keeps the default and sends none of it (review, 2026-10-03).
                read_agent_words=True,
                # And the one that may read a turn stop, on the harnesses the
                # ruling `reading.TURN_STOP_HARNESSES` cites names; the unasked
                # lane keeps the closed default.
                admit_turn_stop=str(row.get("harness")) in runtime_reading.TURN_STOP_HARNESSES,
                # The job's phases, each told where it really begins (DRC-4686).
                on_phase=hooks.phase,
                max_prompt_bytes=budget,
                on_diagnostic=hooks.capture,
                **self._reading_arguments(
                    row,
                    entry,
                    route,
                    hooks,
                    limits.analyze_scan_megabytes * 1024 * 1024,
                    transcript,
                ),
            )
            assessment = outcome[0]
            if assessment is not None:
                # A stamped scan can see a message it cannot include. Keep
                # that boundary separate from the facts the reading used.
                snapshot = (reached or {}).get("snapshot_through")
                stop = (
                    runtime_reading.observed_stop(row)
                    if assessment.get("scope") == runtime_reading.SCOPE_LAST_TURN
                    else None
                )
                if (
                    snapshot
                    and snapshot <= assessment["read_at"]
                    and (not stop or snapshot <= stop[0])
                    and snapshot > (assessment.get("evidence_through") or 0)
                ):
                    assessment["snapshot_through"] = snapshot
                # With the CI checks the press read, as `produce` read them.
                harness, sid = str(row.get("harness")), str(row.get("sid"))
                read = list(facts)
                for record in read_ci:
                    read.extend(ci_read.facts(record, harness, sid))
                hooks.on_a_check = runtime_reading.lines_on_a_check(assessment, read)
                # What this check read, from the facts and the history update it read them with,
                # so its level stands only while that still holds (`reading_evidence`).
                semantic = context.get("semantic")
                history = semantic.get("history") if isinstance(semantic, dict) else None
                hooks.evidence = reading_evidence.capture(
                    row,
                    facts,
                    assessment,
                    floor=annotation_store.direction_floor(entry, row),
                    transcript_bytes=press_stamp[2] if press_stamp is not None else None,
                    mark=history.get("mark") if isinstance(history, dict) else None,
                )
                hooks.check_level = reading_evidence.check_level(
                    row,
                    revisions[-1],
                    assessment,
                    hooks.evidence,
                    read,
                    _scan_of(context, harness, sid),
                    recovered,
                    settled_through=settled_through,
                )
            return outcome

    def _session_facts(self, row: dict[str, Any]) -> list[Any]:
        """The observed record for one session, without refreshing anything."""
        return _facts_of(_session_context(self.server.application, row))

    def _reading_arguments(
        self,
        row: dict[str, Any],
        entry: annotation_store.Annotation,
        route: runtime_reading_route.Route,
        hooks: runtime_reading_jobs.Hooks,
        scan_bytes: int | None = None,
        bound_path: str | None = None,
    ) -> dict[str, Any]:
        """Everything `produce` takes beyond the record, from the route that ran."""
        application = self.server.application
        harness, sid = str(row.get("harness")), str(row.get("sid"))
        tool_output = None
        where = route["destination"]
        if harness in runtime_reading_route.TOOL_OUTPUT_HARNESSES and not where:
            # Nothing to grant: the reading runs on the reader's words and its
            # cutoff says the checks were not sent and why (owner, Q5).
            # The shell's removals are read here too: they test the harness's own verdict against
            # the record and go to no model, so a missing grant does not blind that test.
            press = runtime_project_context.press_checks(
                application.config,
                application.state,
                harness,
                sid,
                runtime_project_context.goal_texts_of(row),
                scan_bytes,
                bound_path=bound_path,
            )
            tool_output = runtime_reading.ToolOutput(
                destination="",
                label=route["label"],
                removals=press.removals,
                masked_values=press.masked_values,
                masked_values_partial=press.masked_values_partial,
                quotable=press.quotable,
            )
        elif harness in runtime_reading_route.TOOL_OUTPUT_HARNESSES:
            press = runtime_project_context.press_checks(
                application.config,
                application.state,
                harness,
                sid,
                runtime_project_context.goal_texts_of(row),
                scan_bytes,
                bound_path=bound_path,
            )
            tails = runtime_reading_route.tails_for(
                route["provider"], harness, press.tails, press.tier3_calls
            )
            tool_output = runtime_reading.ToolOutput(
                destination=where,
                label=route["label"],
                tails=tails,
                changed_after=press.changed_after,
                read_incomplete=press.read_incomplete,
                passes_and_writes=press.passes_and_writes,
                removals=press.removals,
                masked_values=press.masked_values,
                masked_values_partial=press.masked_values_partial,
                quotable=press.quotable,
            )
        return {
            "tool_output": tool_output,
            "now": application.clock(),
            # A discard record has no revisions, which is also what a session
            # nobody typed against has. `produce` is handed revisions and
            # cannot tell them apart, so the caller that holds the entry says
            # which (DRC-4565).
            "discarded": annotation_store.is_discarded(entry),
            # A stamp: what read it and when, from the route that ran. It once
            # carried a policy sentence, rendered where the design says a
            # stamp names the model and the moment. The policy belongs in the
            # route's disclosure above the button, seen BEFORE pressing.
            "stamp_text": (
                f"{route['model']} · read at "
                f"{time.strftime('%H:%M', time.localtime(application.clock()))}"
            ),
            "model": reading_policy.GuardedModel(
                application.config,
                runtime_reading.ClaudeReadingModel(
                    application.config,
                    runner=runtime_observer.CheckedRunner.for_launch(supervise.run, hooks.launch),
                    on_spawn=hooks.spawned,
                    analyze=True,
                )
                if route["provider"] == runtime_reading_route.CLAUDE
                else runtime_reading.CodexReadingModel(
                    application.config,
                    runner=runtime_observer.CheckedRunner.for_launch(supervise.run, hooks.launch),
                    on_spawn=hooks.spawned,
                ),
                application.clock,
                provider=route["provider"],
                destination=route["words_destination"],
                # The resolver the route came from, asked again at the
                # reservation, so the job checks today's value as the board does.
                resolve_destination=lambda: runtime_reading_route.destination(route["provider"]),
                on_reserved=hooks.reserved,
                before_reserve=hooks.before_reserve,
                cancelled=hooks.cancelled,
                content=_press_content(route["harness"]),
                admit_prompt=hooks.admission,
            ),
        }

    def _events(self, harness: str) -> None:
        """A harness's lifecycle events, forwarded by its own hook.

        The harness comes from the route, never from the body: a payload field
        naming its own source would let one adapter's token post as any harness.
        The route alone proves nothing about the caller, so the capability is
        checked as well, which is the difference between this and `/api/notify`.

        Order is deliberate. Unknown route first, so an unsupported harness is a
        404 and not an authentication oracle. Then the capability. Then the rate
        ceiling, which is independent of the token because a looping adapter holds
        a valid one by definition. Then the length, before any read.
        """
        coordinator = self.server.observation
        if coordinator is None or harness not in runtime_events.IDENTITY_NORMALIZERS:
            self._reject(404)
            return
        if not coordinator.authorized(harness, self.headers.get("X-Compass-Capability")):
            self._reject(403)
            return
        if not coordinator.within_budget(harness):
            self._reject(429)
            return
        config = self.server.application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.event_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        outcome = coordinator.submit(harness, payload)
        # Always 200, even for a rejected envelope. The hook must not learn to
        # retry, and must never be the reason an agent session stalls; the
        # outcome string is for diagnostics.
        self._send(
            json.dumps({"ok": True, "outcome": outcome}, separators=(",", ":")).encode(),
            "application/json",
        )

    def _summary_payload(self) -> dict[str, Any] | None:
        if not self._resource_admitted():
            self._refuse_resource()
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= self.server.application.config.annotation_body_cap_bytes:
            self._reject(413)
            return None
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            self._reject(400)
            return None
        return payload

    def _summary_identity(self, payload: dict[str, Any]) -> bool:
        cap = self.server.application.config.summary_store_key_cap_chars
        return all(
            isinstance(payload.get(key), str) and 0 < len(payload[key]) <= cap
            for key in ("harness", "sid")
        )

    def _summary_reply(self, code: int, answer: dict[str, Any]) -> None:
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json", code)

    def _summary(self) -> None:
        payload = self._summary_payload()
        if payload is None:
            return
        if set(payload) == {"consent"} and payload["consent"] in ("off", "on"):
            self._summary_consent(payload["consent"] == "on")
            return
        if (
            set(payload)
            not in (
                {"harness", "sid", "action", "origin"},
                {"harness", "sid", "action", "origin", "typed_action"},
            )
            or not self._summary_identity(payload)
            or payload["action"] not in ("start", "update", "rerun")
            or payload["origin"] not in ("press", "open")
            or (payload["origin"] == "open" and payload["action"] != "start")
        ):
            self._reject(400)
            return
        if "typed_action" in payload:
            expected = {"start": "summary", "update": "summary update", "rerun": "summary again"}[
                payload["action"]
            ]
            if payload["origin"] != "press" or payload["typed_action"] != expected:
                self._reject(400)
                return
            uuid = self._typed_record(payload["harness"], payload["sid"], payload)
            if not uuid:
                return
            self._summary_started = False
            try:
                self._summary_start(payload)
            finally:
                if not self._summary_started:
                    typed_press.release(self.server.application.config, uuid)
        else:
            self._summary_start(payload)

    def _summary_consent(self, allowed: bool) -> None:
        application = self.server.application
        try:
            answer = summary_jobs.set_consent(application, allowed)
            reason = answer["reason"]
        except (OSError, ValueError):
            reason = "store-unavailable"
        status = summary_jobs.board(application.config, now=application.clock())
        if reason in {"store-unavailable", "model-calls-paused"}:
            self._summary_reply(
                403 if reason == "model-calls-paused" else 503,
                {
                    "ok": False,
                    "reason": reason,
                    "summaries": {**status, "consent": False, "reason": reason},
                },
            )
        else:
            self._summary_reply(200, {"ok": True, "summaries": status})

    def _summary_start(self, payload: dict[str, Any]) -> None:
        application = self.server.application
        config = application.config
        answer = reading_policy.summary_status(config, now=application.clock())
        if answer["reason"]:
            code = (
                429
                if answer["reason"] == "daily-cap"
                else 403
                if answer["reason"] in {"summaries-off", "model-calls-paused"}
                else 503
            )
            self._summary_reply(
                code,
                {
                    "ok": False,
                    "reason": answer["reason"],
                    "summaries": summary_jobs.board(config, now=application.clock()),
                },
            )
            return
        harness, sid = payload["harness"], payload["sid"]
        row = self._published_row(harness, sid)
        reason = (
            "session-unavailable"
            if row is None
            else "session-running"
            if payload["origin"] == "open" and not row.get("ended_at")
            else "store-unavailable"
            if summary_store.load(config).state != "ok"
            else "summary-exists"
            if payload["action"] == "start" and summary_store.get(config, harness, sid)
            else ""
        )
        if reason:
            self._summary_reply(
                409 if reason != "store-unavailable" else 503, {"ok": False, "reason": reason}
            )
            return
        running = summary_jobs.published(application, harness, sid)
        if running is not None and running["state"] in summary_jobs.ACTIVE:
            # Before the source read, which can take seconds on a long transcript: a second
            # press on a running job must not pay it only to be refused at admission.
            self._summary_reply(409, {"ok": False, "reason": "in-flight", "job": running})
            return
        path = runtime_observer.resolve_transcript(config, application.state, harness, sid)
        if not path:
            self._summary_reply(422, {"ok": False, "reason": "source-unavailable"})
            return
        code, response = summary_jobs.start_source(
            application, path, harness, sid, action=payload["action"], origin=payload["origin"]
        )
        self._summary_started = code == 202
        if code == 202 and response.get("notice"):
            response["disclosure"] = summary_jobs.disclosure(response["notice"]["destination"])
        self._summary_reply(code, response)

    def _summary_cancel(self) -> None:
        payload = self._summary_payload()
        if payload is None:
            return
        if (
            set(payload) not in ({"harness", "sid"}, {"harness", "sid", "expected_job"})
            or not self._summary_identity(payload)
            or (
                "expected_job" in payload
                and (
                    not isinstance(payload["expected_job"], str)
                    or not 0 < len(payload["expected_job"]) <= 128
                )
            )
        ):
            self._reject(400)
            return
        try:
            accepted = summary_jobs.cancel(
                self.server.application,
                payload["harness"],
                payload["sid"],
                expected_job=payload.get("expected_job"),
            )
        except (OSError, ValueError):
            self._summary_reply(503, {"ok": False, "reason": "store-unavailable"})
            return
        self._summary_reply(
            202 if accepted else 409,
            {"ok": True, "cancelling": True}
            if accepted
            else {"ok": False, "reason": "not-running"},
        )

    def _summary_delete(self) -> None:
        payload = self._summary_payload()
        if payload is None:
            return
        if set(payload) != {"harness", "sid"} or not self._summary_identity(payload):
            self._reject(400)
            return
        try:
            outcome = summary_jobs.delete(
                self.server.application, payload["harness"], payload["sid"]
            )
        except (OSError, ValueError):
            outcome = "unwritable"
        self._send(
            json.dumps({"outcome": outcome}, separators=(",", ":")).encode(), "application/json"
        )

    def _focus(self) -> None:
        """Raise the terminal one session is running in. Answers one boolean.

        The check order differs from `/api/events/<harness>` deliberately, and
        the difference is the whole security property. That route 404s an unknown
        harness BEFORE consulting the capability, because a harness name is
        public and an unsupported one is not an authentication oracle. **A
        session id is not public.** So here the capability comes first, then the
        rate ceiling, then the session lookup — getting it backwards would turn
        this route into an oracle for which sessions exist.

        The ceiling is claimed AFTER the body is read rather than before it, and
        that ordering is load-bearing too: `_read_body` is a blocking read that
        a peer sending a `Content-Length` and then trickling its body can keep
        going until REQUEST_DEADLINE_SEC, so claiming the one-slot gate first
        let that peer hold focus shut for as long as it kept sending. Reading
        first takes no process-wide state on a request that may never finish,
        and the gate still precedes the raise,
        which is what "a repeated or looped request cannot repeat the raise"
        actually asks for. Nothing about the body distinguishes one session from
        another, so moving it ahead of the ceiling adds no oracle.

        The body names a session and a harness and never a target: the target
        comes from an authenticated event, and nothing in this body reaches an
        argv position. The answer is a single boolean, so an unknown session, a
        session with no terminal, a declined lookup and a failed command are all
        the same answer to a caller.
        """
        application = self.server.application
        config = application.config
        coordinator = self.server.observation
        if coordinator is None or not config.focus_enabled:
            # 503 rather than 404, for `/api/dismiss`'s reason: under `--no-focus`
            # or `--no-events` the route exists and the feature does not, and a
            # 404 would read as a build too old to have it. It leaks nothing
            # about sessions, being a run-wide fact.
            self._reject(503)
            return
        if not self._loopback_resource_ok():
            self._post_admission_refusal()
            return
        if not coordinator.focus_authorized(self.headers.get("X-Compass-Capability")):
            self._drain_body()
            self._send(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "stale-capability",
                        "message": "Raise refused: the dashboard restarted. Reload the page.",
                    }
                ).encode(),
                "application/json",
                code=403,
            )
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.focus_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        harness, sid = payload.get("harness"), payload.get("sid")
        if not coordinator.claim_focus():
            # The floor and the in-flight gate together: a repeated or looped
            # request cannot repeat the raise.
            self._reject(429)
            return
        try:
            target = (
                coordinator.focus_target(harness, sid)
                if isinstance(harness, str) and isinstance(sid, str)
                else None
            )
            focused = target is not None and coordinator.raise_focus(target)
        finally:
            coordinator.release_focus()
        self._send(
            json.dumps({"focused": focused}, separators=(",", ":")).encode(),
            "application/json",
        )

    def do_POST(self) -> None:
        self._body_consumed = 0
        if "Transfer-Encoding" in self.headers:
            self._refuse_transfer_coding()
            return
        if not self._local_ok():
            self._post_admission_refusal()
            return
        path = urlparse(self.path).path
        # Prefix-matched, so it cannot join the exact-match table below.
        if path.startswith("/api/events/"):
            self._events(path[len("/api/events/") :])
            return
        if path.startswith("/api/interaction/"):
            self._interaction_post(path[len("/api/interaction/") :])
            return
        # A table rather than a ladder of ifs: every entry is one route to one
        # handler, and the ladder had grown to the point where the last branch
        # carried a whole request body inline while the ones above it did not.
        route = {
            "/api/shutdown": self._shutdown,
            "/api/usage": self._usage_receipt,
            "/api/usage/claude": self._claude_usage_receipt,
            "/api/dismiss": self._dismiss,
            "/api/tripwire": self._tripwire,
            "/api/annotate": self._annotate,
            "/api/direction": self._direction,
            "/api/correction": self._correction,
            "/api/correction/copied": self._correction_copied,
            "/api/reading": self._reading,
            "/api/reading/cancel": self._reading_cancel,
            "/api/reading-long-discard": self._reading_long_discard,
            "/api/goal/find": self._goal_find,
            "/api/live-monitor": self._live_monitor,
            "/api/summary": self._summary,
            "/api/summary/cancel": self._summary_cancel,
            "/api/summary/delete": self._summary_delete,
            "/api/focus": self._focus,
            "/api/ask": self._ask,
            "/api/ask/withdraw": self._withdraw,
            "/api/answer": self._answer,
            "/api/notify": self._notify,
            "/api/lane": self._lane,
            "/api/settings": self._settings_post,
        }.get(path)
        if route is None:
            self._reject(404)
            return
        route()

    def _tunnel_port_mismatch(self) -> bool:
        if not (
            self._single_admission_headers()
            and self._direct_loopback()
            and self._development_authority_ok()
        ):
            return False
        authority = (self.headers.get("Host") or "").strip(" \t")
        origin = self.headers.get("Origin") or ""
        try:
            parsed = urlparse(origin)
            port = parsed.port if parsed.port is not None else 80
        except ValueError:
            return False
        # A diagnosis only, never an admission exception. Reflect no supplied authority.
        return (
            origin == "http://" + parsed.netloc
            and parsed.netloc == authority
            and "@" not in authority
            and 0 < port <= 65535
            and port != self.server.server_port
        )

    def _post_admission_refusal(self) -> None:
        self._paseo_requested = False
        if not self._tunnel_port_mismatch():
            self._drain_body()
            self._send(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "admission-refused",
                        "message": (
                            "Compass refused this request: board actions require "
                            "direct loopback access from the same origin."
                        ),
                    }
                ).encode(),
                "application/json",
                code=403,
            )
            return
        self._drain_body()
        self._send(
            json.dumps(
                {
                    "ok": False,
                    "reason": "tunnel-port-mismatch",
                    "message": (
                        "For an ssh -L tunnel, the local port must match the Compass server's port."
                    ),
                }
            ).encode(),
            "application/json",
            403,
        )

    def _interaction_post(self, route: str) -> None:
        prototype = self.server.interaction_prototype
        if prototype is None:
            self._reject(404)  # run-wide, as `_interaction_get` answers it
            return
        if not self._loopback_resource_ok():
            self._reject(403)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 8_192:
            self._reject(413)
            return
        try:
            body = json.loads(self._read_body(length) or b"null")
        except (ValueError, json.JSONDecodeError, RecursionError):
            body = None
        if not isinstance(body, dict):
            self._reject(400)
            return
        handler = {
            "register": self._interaction_register,
            "renew": self._interaction_renew,
            "probe-unregistered": self._interaction_probe,
            "probe-spoofed": self._interaction_probe_spoofed,
            "control": self._interaction_reject_control,
            "input": self._interaction_reject_control,
            "expire": self._interaction_expire,
            "disconnect": self._interaction_disconnect,
            "reconnect": self._interaction_reconnect,
            "reset": self._interaction_reset,
        }.get(route)
        if handler is None:
            self._reject(404)
            return
        result = handler(prototype, body)
        if result is None:
            self._reject(400)
            return
        self._send(json.dumps(result, separators=(",", ":")).encode(), "application/json")

    def _interaction_register(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        if set(body) != {"registration_token", "compass_session_id", "origin"}:
            return None
        token, session_id = body.get("registration_token"), body.get("compass_session_id")
        if not isinstance(token, str) or not isinstance(session_id, str):
            return None
        return prototype.register(token, session_id, body.get("origin"), now=time.monotonic())

    def _interaction_renew(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        if set(body) != {"origin_id", "lease_token"}:
            return None
        origin_id, lease_token = body.get("origin_id"), body.get("lease_token")
        if not isinstance(origin_id, str) or not isinstance(lease_token, str):
            return None
        return prototype.renew(origin_id, lease_token, now=time.monotonic())

    def _interaction_reject_control(
        self, _prototype: InteractionPrototype, _body: dict[str, Any]
    ) -> dict[str, str]:
        return {"state": "refused", "reason": "read-only-capability"}

    def _interaction_probe(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.probe_unregistered() if not body else None

    def _interaction_probe_spoofed(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.probe_spoofed() if not body else None

    def _interaction_expire(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.expire(self.server.server_port) if not body else None

    def _interaction_disconnect(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.disconnect(self.server.server_port) if not body else None

    def _interaction_reconnect(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.reconnect(self.server.server_port) if not body else None

    def _interaction_reset(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.reset(self.server.server_port) if not body else None

    def _notify(self) -> None:
        """Claude Code's Notification hook: {"session_id": ..., "message": ..., ...}."""
        application = self.server.application
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        # Checked before the read, so an oversized declared length costs nothing
        # and no path here ever reads an unbounded body.
        if not 0 <= length <= application.config.notification_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        response = notifications.handle_payload(
            application.config,
            application.state,
            payload,
            now=time.time(),
            popup_notifier=application.popup_notifier,
        )
        # Compact separators: the notify response is a fixed wire format, and the
        # hook and race tests assert the exact bytes. json.dumps' default spaces
        # would break them.
        self._send(json.dumps(response, separators=(",", ":")).encode(), "application/json")

    def _ask_unavailable(self, reason: str, *, body_read: bool) -> None:
        """Refuse an ask route at 503, saying which kind of no this is.

        503 for both reasons, because both are honest "not right now" answers
        rather than anything the caller got wrong. What the machine-readable
        reason adds is whether waiting helps: a `disabled` build will never take
        a question and a `busy` one will as soon as a slot frees. A bare 503 was
        indistinguishable from a wrong port, and the stdio server read it as one:
        it walked on to the next candidate and registered the question on a
        second dashboard that had the lane switched on, defeating `--no-ask`.

        `_reject` cannot carry a body, hence `_send` at 503. The drain `_reject`
        would have done is conditional here: on the refusal that happens before
        the body is read it is still required, because closing a socket over
        unread inbound data makes the OS send RST and the reply already written
        can be discarded. After the body has been read it would be actively
        wrong, since a second read on a keep-alive connection would consume the
        next request's bytes.
        """
        if not body_read:
            self._drain_body()
        self._send(
            json.dumps({"ok": False, "reason": reason}, separators=(",", ":")).encode(),
            "application/json",
            503,
        )

    def _ask(self) -> None:
        """Register a question a session is holding its tool call open for.

        Guarded exactly like `/api/dismiss`: `_local_ok()` has already run, the
        declared length is checked before any read, and a malformed or non-object
        body degrades to `{}`.

        Where it differs is that an unusable body is a 400 rather than a 200
        no-op, and the difference is the point. A dismissal naming nothing has
        nothing to do; a caller here is about to wait for an answer, and has to
        learn now that none is coming rather than after the deadline.

        This route also owns the server half of the ask notification, below the
        reply. The browser half is gated by `native_notify` in the payload, which
        is the same reading this makes — exactly one layer alerts for one
        question.

        The question and the options are bounded in `ask_text` and nowhere else
        on this side. `asks` imports nothing, so it cannot reach
        `rows.safe_text`, and every field read below was written by an agent.
        """
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            self._ask_unavailable("disabled", body_read=False)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        text = ask_text(payload, config)
        if text is None:
            self._reject(400)
            return
        label_cap = config.ask_option_cap_chars
        # harness and session_id share the option cap: they really are short
        # labels of the same order. `project` does not, and gets its own knob
        # below, because it is a filesystem path.
        harness = redaction_rows.safe_text(payload.get("harness"), label_cap).strip()
        native_sid = redaction_rows.safe_text(payload.get("session_id"), label_cap).strip()
        # The stdio server sends Claude's whole CLAUDE_CODE_SESSION_ID, and rows key
        # on the collector's sid, so an unmapped id attached to no row: the page
        # matches the two exactly. The event route's mapping is the one rule for
        # both. An id it cannot map is kept as sent, which still matches nothing
        # rather than guessing a row.
        session_id = runtime_events.normalize_session_id(harness, native_sid) or native_sid
        ask = runtime_asks.PendingAsk(
            harness=harness,
            session_id=session_id,
            project=self._ask_project(payload.get("project")),
            question=text.question,
            options=text.options,
            created=application.clock(),
            question_sent_chars=text.question_sent_chars,
            dropped_options=text.dropped_options,
        )
        if not application.state.asks.register(
            ask,
            limit=config.ask_max_pending,
            deadline=config.ask_deadline_sec,
            retention=config.ask_retention_sec,
        ):
            self._ask_unavailable("busy", body_read=True)
            return
        # The published bodies are dropped rather than waited out, exactly as a
        # dismissal drops them.
        application.state.snapshot.clear()
        # Dropping the body is not a wake path on its own: nothing collects until
        # something asks it to, and a dashboard with no browser tab open asks for
        # nothing. Measured before this call existed: 18.2 to 22.3 s to first
        # render on the default build, where the page's own 20-second fallback
        # poll was what eventually noticed.
        #
        # After `register` has returned, and never inside it: `note_ask` takes
        # `Observation._lock`, and `_due` reads the registry while holding that
        # lock, so this is the only order that stays acyclic. `AskRegistry` and
        # `Observation.note_ask` carry the same note.
        #
        # None under `--no-events`, where there is no coordinator to wake and
        # `lifecycle.run_producer` is collecting on its own timer instead.
        coordinator = self.server.observation
        if coordinator is not None:
            coordinator.note_ask()
        # The registered text goes back with the id, so the stdio server can
        # check that the card shows what it will answer with before anyone can
        # click it.
        reply = {"ok": True, "id": ask.id, "question": ask.question, "options": list(ask.options)}
        self._send(json.dumps(reply, separators=(",", ":")).encode(), "application/json")
        # Gated on the same expression `/api/data` publishes as `native_notify`,
        # and not on `notify_mac`'s own platform guard: the page decides whether
        # to raise its own notification by reading that field, so a second,
        # independent reading is a second place the one-layer rule can drift —
        # and it does drift for an injected notifier.
        #
        # After `_send` and not before, unlike `/api/notify`. osascript runs on
        # this handler thread with a 5s timeout, against the stdio client's 3s
        # register POST: a lost reply is not a retry there, it walks to the next
        # candidate port and registers the question on a second dashboard while
        # this one keeps a card nobody can withdraw, because its id was in the
        # reply that never arrived. `_send` writes through an unbuffered wfile, so
        # the bytes are on the socket by the time this runs.
        if application.native_notifier(config.platform_name):
            notifications.maybe_ask_popup(
                config,
                application.state,
                notifications.AskSubject(
                    harness=ask.harness,
                    sid=ask.session_id,
                    label=application.harness_label(ask.harness),
                    question=ask.question,
                    project=ask.project,
                ),
                now=ask.created,
                popup_notifier=application.popup_notifier,
            )

    def _ask_project(self, value: object) -> str:
        """The asking session's directory, bounded but still identifiable.

        `safe_text` truncates from the front, which is wrong for a path: the
        distinctive part is the tail. A 122-character cwd against the old
        120-char label cap published `.../e2e/adop` for a directory named
        `adopt2`, so the card named somewhere that does not exist. An over-long
        path therefore keeps its end and marks the cut.
        """
        config = self.server.application.config
        cap = config.ask_project_cap_chars
        # Stripped at the request body's own cap, not at `cap`: `safe_text`
        # truncates from the front, so pre-trimming to anything near `cap` throws
        # away the very tail this method exists to keep. The body cap already
        # bounds how much can arrive, so this cannot run long.
        project = redaction_rows.safe_text(value, config.ask_body_cap_bytes).strip()
        if len(project) > cap:
            return "\u2026" + project[-(cap - 1) :]
        return project

    def _withdraw(self) -> None:
        """Take a question off the board on its asking session's behalf.

        The session that asked is the one that gives up: its tool call was
        aborted, or its poll ran out. Without this route the card stayed
        clickable for the rest of the deadline, and the reader's click was
        accepted and thrown away, so a person answered a question nobody was
        listening for and was told nothing about it.

        A 200 for an unknown id, exactly as `/api/answer` gives one: a 404 would
        make this an oracle for which asks exist. The caller reads `withdrawn`.

        Bounded at the answer route's cap rather than the register route's: the
        body carries an id and nothing else.
        """
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            self._ask_unavailable("disabled", body_read=False)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_answer_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        ask_id = payload.get("id")
        withdrawn = isinstance(ask_id, str) and application.state.asks.withdraw(ask_id)
        if withdrawn:
            # The same reason an answer drops it: a card that has left the
            # registry has to leave the board on the next collection, or it goes
            # on offering a choice nobody can act on.
            application.state.snapshot.clear()
        self._send(
            json.dumps({"ok": True, "withdrawn": withdrawn}, separators=(",", ":")).encode(),
            "application/json",
        )

    def _answer(self) -> None:
        """Record the option the reader chose.

        Guarded exactly like `/api/dismiss`, and a no-op in the same way: an
        unknown id, a non-integer index and an out-of-range one all answer 200
        with `answered: false`. A 404 for an unknown id would turn this route
        into an oracle for which asks exist, so the page reads `answered` rather
        than the status line to decide whether anyone heard.
        """
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            self._reject(503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_answer_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        ask_id, index = payload.get("id"), payload.get("index")
        answered = (
            isinstance(ask_id, str)
            and isinstance(index, int)
            # A bool IS an int in Python, so `"index": true` would otherwise
            # answer option 1 for a body that named no option at all.
            and not isinstance(index, bool)
            and application.state.asks.answer(ask_id, index)
        )
        if answered:
            # The card has to leave the board on the next collection, or it goes
            # on offering a choice that has already been made.
            application.state.snapshot.clear()
        self._send(
            json.dumps({"ok": True, "answered": answered}, separators=(",", ":")).encode(),
            "application/json",
        )

    def log_message(self, *args: Any) -> None:
        pass  # keep the terminal quiet
