"""The listening server, and what a route group may use of one request."""

from __future__ import annotations

import contextlib
import errno
import os
import socket
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple

from compass_runtime import (
    annotation_file,
    annotation_prompts,
    focused_context,
    focused_reading,
    live_lease,
    message_events,
    reading_evidence,
    row_progress,
)
from compass_runtime import config as runtime_config
from compass_runtime import io as runtime_io
from compass_runtime import state as runtime_state

if TYPE_CHECKING:
    from compass_runtime import codex_holds, paseo, reading_policy
    from compass_runtime import reading_route as runtime_reading_route
    from compass_runtime.aggregate import Application
    from compass_runtime.interaction_prototype import InteractionPrototype
    from compass_runtime.observation import Observation

ROW_PROGRESS_PASS_ROWS = 4
ROW_PROGRESS_PASS_SEC = 0.25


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


class BoardServer(ThreadingHTTPServer):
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

    # The request handler, set by `http_api.CompassHTTPServer`.
    handler_class: ClassVar[type[BaseHTTPRequestHandler]]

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
        super().__init__(address, self.handler_class, bind_and_activate=bind_and_activate)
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
                for entry in annotation_file.active(app.config, app.state)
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
                floor = annotation_prompts.direction_floor(entry, row)
                if not focused_reading.evidence_held(app, {}, row, entry, floor).ok:
                    continue
                try:
                    with message_events.message_checkpoints(yield_to_board):
                        focused_context.assemble_project_drift(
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


class RouteBase(BaseHTTPRequestHandler):
    """What a route group may use of the request it answers.

    `http_api._RequestHandler` inherits every group and supplies what is declared below, so a
    group reaches the request, and another group's step, through `self`. The declarations are
    for the type checker alone: at run time they do not exist, so they cannot stand in front of
    the real methods.

    A group never decides admission itself. It calls `_local_ok` or one of its relatives, which
    only `http_api` defines. `http_api`'s own definition always wins over a group's. What a group
    could take over is a library method such as `send_error`, a verb `http_api` does not answer,
    or another group's step, and `test_http_admission_matrix` refuses all three.
    """

    server: BoardServer

    if TYPE_CHECKING:
        _keep_outcome: str | None
        _reading_adoption_receipt: dict[str, int] | None
        _keep_at: float | None
        _press_revision: int | None
        _long_press_row: dict[str, Any] | None

        def _read_body(self, length: int) -> bytes: ...
        def _drain_body(self) -> None: ...
        def _reject(self, code: int, why: str | None = None) -> None: ...
        def _local_ok(self, *, allow_cross_site_navigation: bool = False) -> bool: ...
        def _is_document_navigation(self) -> bool: ...
        def _is_frame_navigation(self) -> bool: ...
        def _send(
            self, body: bytes, ctype: str, code: int = 200, *, headers: dict[str, str] | None = None
        ) -> None: ...
        def _direct_loopback(self) -> bool: ...
        def _loopback_resource_ok(self) -> bool: ...
        def _reader_resource_ok(self) -> bool: ...
        def _resource_admitted(self) -> bool: ...
        def _refuse_resource(self) -> None: ...
        def _loopback_read_ok(self) -> bool: ...
        def _paseo_panel(self, pair: paseo.Pair) -> tuple[int, dict[str, Any]]: ...
        def _reading_refusal(self, payload: dict[str, Any], *, off: bool = False) -> int | None: ...
        def _typed_press(self, harness: str, sid: str, payload: dict[str, Any]) -> None: ...
        def _typed_record(self, harness: str, sid: str, payload: dict[str, Any]) -> str: ...
        def _reading_press(self, harness: str, sid: str, payload: dict[str, Any]) -> None: ...
        def _goal_stopped(self, reason: str) -> None: ...
        def _found_goal_receipt(
            self, sid: str, goal: str, sources: list[codex_holds.NativeReference]
        ) -> str: ...
        def _codex_native_facts(
            self, sid: str, *, review: codex_holds.NativeReference | None = None
        ) -> list[dict[str, Any]]: ...
        def _reading_permission(
            self, payload: dict[str, Any], route: runtime_reading_route.Route
        ) -> reading_policy.Status: ...
        def _reading_route(
            self, harness: str, payload: dict[str, Any]
        ) -> runtime_reading_route.Route | None: ...
        def _resolve_reading_route(
            self, harness: str, payload: dict[str, Any]
        ) -> tuple[runtime_reading_route.Route, tuple[int, str] | None]: ...
        def _reading_route_refusal(
            self, route: runtime_reading_route.Route, code: int, reason: str
        ) -> None: ...
        def _route_refusal_body(self, route: runtime_reading_route.Route, reason: str) -> bytes: ...
        def _reading_json(self, answer: dict[str, Any]) -> bytes: ...
        def _adopt_prompt(  # noqa: PLR0913 - the signature `http_intent` defines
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
        ) -> str: ...
        def _published_row(self, harness: str, sid: str) -> dict[str, Any] | None: ...
        def _reading_permission_reply(
            self,
            answer: reading_policy.Status,
            *,
            off: bool = False,
            route: runtime_reading_route.Route | None = None,
        ) -> None: ...
        def _permission_response(
            self,
            answer: reading_policy.Status,
            *,
            off: bool = False,
            route: runtime_reading_route.Route | None = None,
        ) -> tuple[bytes, int]: ...
        def _session_facts(self, row: dict[str, Any]) -> list[Any]: ...
        def _summary_identity(self, payload: dict[str, Any]) -> bool: ...
        def _summary_reply(self, code: int, answer: dict[str, Any]) -> None: ...
