#!/usr/bin/env python3
"""Regenerate the typed client's shared contract fixtures from the live server.

Every file under `frontend/test/fixtures/client-contract/` is a request sent over loopback
to a real `CompassHTTPServer` and the response it answered, recorded with the clock, the
build and the sessions pinned so the bytes are the same on every run. The TypeScript client
tests read those bytes; `tests/test_frontend_client_fixtures.py` regenerates them here and
requires equality, so a backend change fails Python before it can fail a client.

Nothing is written by hand. The only inputs are synthetic session rows, a fixed clock and a
scratch state directory; models, quota fetches, notifications and focus raises are off, and
the run refuses to spawn a subprocess at all. A state the real server cannot reach without a
model or a native action is listed in `UNREACHABLE` with the reason instead of invented.

    python3 scripts/regen_client_fixtures.py          # rewrite the committed files
    python3 scripts/regen_client_fixtures.py --check  # exit 1 if any file is stale

It also writes `frontend/test/fixtures/vocabulary.json`: the words, keys and rules the Python
producers and their React twins each spell, read from the Python modules at generation time. A
Python constant that changes without regeneration fails `--check`; a React constant that no longer
equals the fixture fails `frontend/src/api/vocabulary.test.ts`. The file sits beside the
client-contract directory, not in it, because that directory is recorded request and response
scenarios and the manifest and the client tests require every file in it to be one.

`frontend/test/fixtures/terminal-goal.json` records fresh Intent payloads, including a
transcript `/goal` before and after adoption. This script writes and checks the inputs;
COMPASS_WRITE_GOAL_PARITY=1 pnpm exec vitest run frontend/src/intent/terminalGoalParity.test.ts
records their expected text through React's Intent derivations.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import dataclasses
import datetime as dt
import hashlib
import http.client
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "compass" / "skills" / "compass"
FIXTURES = REPO / "frontend" / "test" / "fixtures" / "client-contract"
VOCABULARY = FIXTURES.parent / "vocabulary.json"
TERMINAL_GOALS = FIXTURES.parent / "terminal-goal.json"
sys.path.insert(0, str(SKILL))
from compass_runtime import analyze_diagnostics as runtime_analyze_diagnostics  # noqa: E402
from compass_runtime import (  # noqa: E402 - skill runtime path  # noqa: E402
    annotation_discard,
    annotation_file,
    annotation_locks,
    annotation_prompts,
    annotation_readings,
    annotation_view,
    annotation_words,
    focused_context,
    goal_verdict,
    reading_records,
    reading_wording,
    session_goals,
    terminal_sessions,
    tool_entries,
    transcript_lookup,
    transcript_words,
)
from compass_runtime import annotations as annotation_store  # noqa: E402 - skill runtime path
from compass_runtime import board_explanations as runtime_board_explanations  # noqa: E402
from compass_runtime import board_rows as runtime_board_rows  # noqa: E402
from compass_runtime import ci_read as runtime_ci_read  # noqa: E402 - skill runtime path
from compass_runtime import claude_settings as runtime_claude_settings  # noqa: E402 - runtime path
from compass_runtime import codex_holds as runtime_codex_holds  # noqa: E402 - runtime path
from compass_runtime import copied_corrections as runtime_copied_corrections  # noqa: E402
from compass_runtime import deliveries as runtime_deliveries  # noqa: E402
from compass_runtime import departures as runtime_departures  # noqa: E402 - runtime path
from compass_runtime import levels as runtime_levels  # noqa: E402 - skill runtime path
from compass_runtime import notifications as runtime_notifications  # noqa: E402 - runtime path
from compass_runtime import observation as observation_module  # noqa: E402 - skill runtime path
from compass_runtime import reading_evidence as runtime_reading_evidence  # noqa: E402
from compass_runtime import reading_jobs as runtime_reading_jobs  # noqa: E402 - skill runtime path
from compass_runtime import reading_policy as runtime_reading_policy  # noqa: E402 - runtime path
from compass_runtime import reading_route as runtime_reading_route  # noqa: E402 - runtime path
from compass_runtime import semantic_history as runtime_semantic_history  # noqa: E402
from compass_runtime import tripwires as runtime_tripwires  # noqa: E402 - runtime path
from compass_runtime import unasked as runtime_unasked  # noqa: E402 - runtime path
from compass_runtime.aggregate import Application  # noqa: E402 - skill runtime path
from compass_runtime.asks import PendingAsk  # noqa: E402 - skill runtime path
from compass_runtime.config import build_runtime_config  # noqa: E402 - skill runtime path
from compass_runtime.harness_registry import HarnessSpec  # noqa: E402 - skill runtime path
from compass_runtime.http_api import CompassHTTPServer  # noqa: E402 - skill runtime path
from compass_runtime.redaction import patterns  # noqa: E402 - skill runtime path
from compass_runtime.sessions import base_session  # noqa: E402 - skill runtime path
from compass_runtime.state import build_runtime_state  # noqa: E402 - skill runtime path

FORMAT = 1
NOW = 1_900_000_000.0
STARTED = 1_900_000_000.0
RESTARTED = 1_900_000_500.0
PAGE_A = b"<!doctype html><title>compass client fixture build A</title>"
PAGE_B = b"<!doctype html><title>compass client fixture build B</title>"

# Placeholders the request templates carry where the real value is chosen per run: the
# listening port is ephemeral and the focus capability is a per-process secret.
ORIGIN = "{origin}"
CAPABILITY = "{capability}"

# The response headers a client can read and that do not vary per run or per Python build.
KEPT_HEADERS = (
    "Cache-Control",
    "Content-Length",
    "Content-Security-Policy",
    "Content-Type",
    "X-Accel-Buffering",
    "X-Compass-Revision",
)

# What the generation run refused to do. The verifying test requires all zeros, so a
# fixture can never have been produced by spending a model or touching the desktop.
GUARD_COUNTS = {"model_launches": 0, "native_notifications": 0, "subprocess_spawns": 0}

# Routes and states a client must still handle that the real server cannot produce here
# without a model call or a native action, with the reason. The manifest carries this
# table so a consumer sees what is absent and why, rather than finding a silent gap.
UNREACHABLE: dict[str, str] = {
    "reading-started": (
        "POST /api/reading answering 202 with a job starts a model reading; the guard "
        "forbids launching one, so no job or publication shape is captured"
    ),
    "reading-cancel-accepted": "needs a running reading job, which needs a model launch",
    "context-refresh-granted": (
        "GET /api/project-context?refresh=1&observer_model=1 with a model enabled "
        "spends a model call; only the model-disabled answer is captured"
    ),
    "data-usage-consented": (
        "GET /api/data?usage=1 starts a quota fetch against a vendor credential"
    ),
    "data-malformed-fields": (
        "the application always publishes the full row schema, so a missing or malformed "
        "field cannot come from the real server; clients derive those cases by mutating "
        "the captured healthy body"
    ),
    "data-missing-revision-header": (
        "a 200 from /api/data always carries X-Compass-Revision; the header is absent "
        "only on the refusals captured as data-forbidden-*, and clients strip it from "
        "data-healthy for the proxy case"
    ),
    "answer-confirmed": "needs a registered ask, which an agent's own ingress token creates",
    "focus-real-raise": "a real terminal raise is a native action; only an inert runner is used",
    "health": "the body carries the process id, which differs on every run",
    "interaction": "the terminal prototype is not started by the board server in these runs",
}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def synthetic_row(
    harness: str,
    sid: str,
    project: str,
    *,
    title: str,
    state: str = "idle",
    age: float = 30.0,
    project_key: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    row = base_session(harness, sid, project)
    row.update(
        project_key=project_key or f"key-{_digest(harness + project)}",
        project_name=project,
        title=title,
        first_prompt=f"Synthetic task for {title}.",
        last_prompt="Keep going with the synthetic task.",
        prompt_at=NOW - age - 20,
        first_prompt_at=NOW - age - 600,
        last_activity=NOW - age,
        own_activity=NOW - age,
        started_at=NOW - 900,
        model="synthetic-model",
        active=state == "working",
        state=state,
        state_detail="running a synthetic tool" if state == "working" else "awaiting your message",
    )
    row.update(fields)
    return row


def healthy_rows() -> dict[str, list[dict[str, Any]]]:
    return {
        "claude": [
            synthetic_row(
                "claude", "a1b2c3d4", "alpha-app", title="Wire the parser", state="working"
            ),
            synthetic_row("claude", "e5f6a7b8", "alpha-app", title="Review the diff", age=240.0),
        ],
        "codex": [
            synthetic_row(
                "codex",
                "019c0000-1111-7222-8333-444455556666",
                "beta-api",
                title="Document the endpoint",
                age=90.0,
            ),
        ],
    }


def collision_rows() -> dict[str, list[dict[str, Any]]]:
    # One sid under two harnesses, and one project label shared by two distinct keys: the two
    # ways an identity built from the display half alone would merge unrelated work.
    return {
        "claude": [
            synthetic_row(
                "claude",
                "0123abcd",
                "shared",
                title="Claude side of the shared sid",
                project_key="key-shared-one",
            ),
            synthetic_row(
                "claude",
                "feedbeef",
                "shared",
                title="Same label, other repository",
                project_key="key-shared-two",
            ),
        ],
        "codex": [
            synthetic_row(
                "codex",
                "0123abcd",
                "shared",
                title="Codex side of the shared sid",
                project_key="key-shared-one",
            ),
        ],
    }


class Scratch:
    """One generation run's directory, removed on exit."""

    def __init__(self) -> None:
        self._dir = tempfile.TemporaryDirectory(prefix="compass-client-fixtures-")
        self.root = Path(self._dir.name).resolve()
        self._count = 0

    def subdir(self, name: str) -> Path:
        self._count += 1
        path = self.root / f"{self._count:02d}-{name}"
        path.mkdir()
        return path

    def close(self) -> None:
        self._dir.cleanup()


class Rig:
    """A real application and server, with synthetic rows and everything else inert."""

    def __init__(  # noqa: PLR0913 - one keyword per thing a scenario varies
        self,
        scratch: Scratch,
        name: str,
        *,
        rows: dict[str, list[dict[str, Any]]] | None = None,
        started: float = STARTED,
        page: bytes = PAGE_A,
        unavailable: tuple[str, ...] = (),
        with_focus: bool = False,
        blocked_state: bool = False,
        harness_specs: tuple[tuple[str, str, dict[str, Any]], ...] | None = None,
        **config_changes: Any,
    ) -> None:
        self.dir = scratch.subdir(name)
        self.focus_elapsed = 0.0
        self.now = NOW
        if blocked_state:
            # A regular file where the state directory belongs, so no store can be created or
            # locked under it on any platform without relying on permission bits.
            (self.dir / "state").write_bytes(b"not a directory")
        self.rows = healthy_rows() if rows is None else rows
        self.unavailable = set(unavailable)
        self.diagnostics: list[str] = []
        flags: dict[str, Any] = {
            "spacedock_enabled": False,
            "tripwires_enabled": False,
            "usage_fetch_enabled": False,
            "model_calls_disabled": True,
            "git_probe_enabled": False,
            "focus_enabled": with_focus,
            "irreversible_enabled": False,
            "ask_enabled": False,
            "reach_enabled": False,
            "quiet_hours_enabled": False,
            "history_enabled": False,
        }
        config = build_runtime_config(
            environ={
                "HOME": str(self.dir),
                "USERPROFILE": str(self.dir),
                "COMPASS_HOME": str(self.dir / "state"),
            },
            # Terminals are only recorded for focus on macOS, so that one rig claims it; the
            # label is a config input and nothing in it touches the host.
            platform_name="darwin" if with_focus else "linux",
            os_name="posix",
            launcher_path=SKILL / "server.py",
            port=4581,
            store_root_overrides={"claude.projects": str(self.dir / "projects")},
            **flags,
        )
        self.config = dataclasses.replace(config, **config_changes)
        self.state = build_runtime_state(self.config, started=started)
        specs = tuple(
            HarnessSpec(key, label, lambda *_: True, self._collector(key), **flags_for)
            for key, label, flags_for in harness_specs
            or (("claude", "Claude Code", {}), ("codex", "Codex", {}))
        )
        self.application = Application(
            self.config,
            self.state,
            specs,
            native_notifier=self._native,
            popup_notifier=self._popup,
            diagnostic_sink=self.diagnostics.append,
            clock=lambda: self.now,
            frontend_page_bytes=page,
        )
        if self.config.unasked_enabled:
            self.application.unasked_lane = runtime_unasked.Lane(
                self.config, clock=lambda: self.now, popup_notifier=self._popup
            )
        self.observation: Any = None
        self.focus_runner = SimpleNamespace(calls=[])
        if with_focus:
            self._attach_focus()
        self.server = CompassHTTPServer(("127.0.0.1", 0), self.application, page, self.observation)
        # Each case records a scripted request against a fixed store. A concurrent warm pass
        # would make the cold wire fixture depend on when its history generation was sampled.
        self.application.warm_row_progress = None
        self.port = self.server.server_port
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        with contextlib.suppress(Exception):
            self.server.serve_forever(0.01)

    def _native(self, _platform: str) -> str:
        # A capability probe the payload publishes, not a notification.
        return "disabled"

    def _popup(self, _title: str, _message: str) -> None:
        GUARD_COUNTS["native_notifications"] += 1

    def _collector(self, key: str) -> Callable[..., list[dict[str, Any]]]:
        def collect(*_: Any) -> list[dict[str, Any]]:
            if key in self.unavailable:
                msg = "synthetic store unavailable"
                raise OSError(msg)
            return [dict(row) for row in self.rows.get(key, [])]

        return collect

    def _attach_focus(self) -> None:
        self.observation = observation_module.Observation(
            self.application,
            clock=lambda: self.now,
            monotonic=lambda: self.focus_elapsed,
            diagnostic_sink=lambda _line: None,
        )
        server_pid = "84321"
        self.observation.submit(
            "claude",
            {
                "v": 1,
                "event": "session_started",
                "session_id": "a1b2c3d4-0000-4000-8000-000000000000",
                "tmux_socket": "default",
                "tmux_pane": "%3",
                "tmux_server": server_pid,
            },
        )

        def runner(argv: Any, **_kwargs: Any) -> Any:
            # An inert tmux: answers the two lookups the raise performs and the switch itself,
            # so no process is spawned and nothing on the host moves.
            self.focus_runner.calls.append(tuple(argv))
            if "display-message" in argv:
                return SimpleNamespace(
                    returncode=0, stdout=f"{server_pid} work\n".encode(), stderr=b""
                )
            if "list-clients" in argv:
                return SimpleNamespace(returncode=0, stdout=b"/dev/ttys007\n", stderr=b"")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        self.observation._focus_runner = runner  # noqa: SLF001 - the one inert-runner seam

    @property
    def capability(self) -> str:
        return str(self.observation.focus_capability())

    def write_transcript(self, sid: str, entries: list[dict[str, Any]]) -> None:
        """A Claude Code transcript where the resolver globs for one."""
        folder = self.dir / "projects" / "-work-alpha-app"
        folder.mkdir(parents=True, exist_ok=True)
        lines = "\n".join(json.dumps(entry) for entry in entries)
        (folder / f"{sid}-full.jsonl").write_text(lines + "\n", encoding="utf-8")

    def republish(self) -> None:
        """Drop the published bodies so the next read collects the current rows."""
        self.application.snapshot.clear()

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.state.streams.close_all()
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)

    def fill(self, text: str) -> str:
        return text.replace(ORIGIN, f"http://127.0.0.1:{self.port}").replace(
            CAPABILITY, self.capability if self.observation else ""
        )

    def send(self, request: dict[str, Any]) -> dict[str, Any]:
        """Send one templated request; return the response the real server wrote."""
        headers = {key: self.fill(value) for key, value in request.get("headers", {}).items()}
        if "body" in request and request["body"] is not None:
            payload = json.dumps(request["body"], separators=(",", ":")).encode()
        elif "body_text" in request:
            payload = str(request["body_text"]).encode()
        elif "body_padding_bytes" in request:
            payload = b" " * int(request["body_padding_bytes"])
        else:
            payload = None
        if payload is not None:
            headers.setdefault("Content-Type", "application/json")
        target = request["path"] + (f"?{request['query']}" if request.get("query") else "")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(request["method"], target, body=payload, headers=headers)
            response = connection.getresponse()
            body = response.read()
            return _response_record(response.status, response.getheaders(), body)
        finally:
            connection.close()


def _response_record(status: int, headers: list[tuple[str, str]], body: bytes) -> dict[str, Any]:
    kept = {name: value for name, value in headers if name in KEPT_HEADERS}
    record: dict[str, Any] = {"status": status, "headers": dict(sorted(kept.items()))}
    content_type = kept.get("Content-Type", "")
    text = body.decode("utf-8")
    if content_type.startswith("application/json"):
        record["body"] = json.loads(text)
    elif content_type.startswith("text/html"):
        # An error page is the standard library's, and its wording and markup change between
        # Python releases (413 reads "Request Entity Too Large" through 3.12 and "Content Too
        # Large" from 3.13; 3.14 adds a <style> block), so the exact text would make these
        # files depend on the interpreter. What a client can rely on is that the body is HTML
        # naming the status, so that is what is recorded and checked here.
        if f"<p>Error code: {status}</p>" not in text or "<h1>Error response</h1>" not in text:
            msg = f"unexpected error page for {status}: {text[:80]!r}"
            raise ValueError(msg)
        record["headers"].pop("Content-Length", None)
        record["error_page"] = {
            "contains": [f"Error code: {status}", "Error response"],
            "kind": "python-http-server",
        }
    else:
        record["text"] = text
    return record


def get(path: str, query: str = "", **headers: str) -> dict[str, Any]:
    return {"method": "GET", "path": path, "query": query, "headers": dict(headers), "body": None}


def post(path: str, body: Any = None, **headers: str) -> dict[str, Any]:
    return {
        "method": "POST",
        "path": path,
        "query": "",
        "headers": {"Origin": ORIGIN, **headers},
        "body": body,
    }


class Recorder:
    def __init__(self) -> None:
        self.scenarios: dict[str, dict[str, Any]] = {}

    def add(
        self,
        name: str,
        request: dict[str, Any],
        response: dict[str, Any],
        notes: str,
    ) -> None:
        if name in self.scenarios:
            msg = f"duplicate scenario {name}"
            raise ValueError(msg)
        self.scenarios[name] = {
            "format": FORMAT,
            "name": name,
            "request": request,
            "response": response,
            "notes": notes,
        }

    def capture(self, rig: Rig, name: str, request: dict[str, Any], notes: str) -> dict[str, Any]:
        response = rig.send(request)
        self.add(name, request, response, notes)
        return response


# ---- streams ---------------------------------------------------------------------------


def _read_more(
    sock: socket.socket, received: str, stop: Callable[[str], bool], deadline: float
) -> str:
    """Append what the stream sends until `stop(text)`, the peer closes, or the deadline."""
    while not stop(received) and time.monotonic() < deadline:
        chunk = sock.recv(4096)
        if not chunk:
            break
        received += chunk.decode("utf-8")
    return received


def _read_stream(
    rig: Rig,
    request: dict[str, Any],
    *,
    stop: Callable[[str], bool],
    frames: int,
    during: Callable[[], None] | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Open `/api/stream`, read frames until `stop(text)`, then drop the connection.

    A raw socket, because `http.client` closes a response it cannot frame by length. The head
    is parsed here so the status and headers are the server's own; the body is the event-stream
    text an EventSource would parse.
    """
    headers = {key: rig.fill(value) for key, value in request.get("headers", {}).items()}
    lines = [f"GET {request['path']} HTTP/1.1", f"Host: 127.0.0.1:{rig.port}", "Connection: close"]
    lines.extend(f"{name}: {value}" for name, value in headers.items())
    with socket.create_connection(("127.0.0.1", rig.port), timeout=timeout) as sock:
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        raw = b""
        deadline = time.monotonic() + timeout
        head, separator, body = b"", b"", b""
        while not separator and time.monotonic() < deadline:
            chunk = sock.recv(4096)
            if not chunk:
                break
            raw += chunk
            head, separator, body = raw.partition(b"\r\n\r\n")
        status_line, *header_lines = head.decode("iso-8859-1").split("\r\n")
        status = int(status_line.split(" ")[1])
        pairs = [
            (name, value) for name, _, value in (line.partition(": ") for line in header_lines)
        ]
        if status != 200:
            # An error page is framed by Content-Length, so read it out whole.
            while time.monotonic() < deadline:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                body += chunk
            return _response_record(status, pairs, body)
        received = body.decode("utf-8")
        if during is not None:
            # The server picks the connect-time revision on its own thread after the head is
            # sent, so a write made before that frame is read can become that frame and leave
            # nothing to wait for. Publish only once the connect-time frame has arrived.
            received = _read_more(sock, received, lambda text: "\n\n" in text, deadline)
            during()
        received = _read_more(sock, received, stop, deadline)
    record = _response_record(status, pairs, b"")
    # Cut to the frames the scenario is about. A reader that stalls past the heartbeat is
    # sent extra keepalive comments, and those are timing, not contract.
    record["text"] = "".join(f"{frame}\n\n" for frame in received.split("\n\n")[:frames])
    return record


def stream_heartbeat(recorder: Recorder, scratch: Scratch) -> None:
    """Its own function so a test can slow the reader for this scenario alone."""
    initial = get("/api/stream", **{"Sec-Fetch-Site": "same-origin"})
    rig = Rig(scratch, "stream-heartbeat", stream_heartbeat_sec=0.2)
    try:
        recorder.add(
            "stream-heartbeat",
            initial,
            _read_stream(rig, initial, stop=lambda text: "keepalive" in text, frames=1),
            "Before anything is published the stream carries only the comment heartbeat, "
            "which an EventSource never delivers as an event.",
        )
    finally:
        rig.close()


def stream_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    initial = get("/api/stream", **{"Sec-Fetch-Site": "same-origin"})
    rig = Rig(scratch, "stream-initial")
    try:
        rig.send(get("/api/data"))
        recorder.add(
            "stream-initial-revision",
            initial,
            _read_stream(rig, initial, stop=lambda text: text.endswith("\n\n"), frames=1),
            "A client that connects after the board has published sees the current revision "
            "at once; id and data are the same <started>.<counter> string.",
        )
    finally:
        rig.close()

    stream_heartbeat(recorder, scratch)

    rig = Rig(scratch, "stream-change")
    try:
        # Published once so the change below is revision 2, not the first publication.
        rig.send(get("/api/data"))

        def change() -> None:
            rig.send(post("/api/lane", {"supported": True, "permission": "granted"}))
            rig.send(get("/api/data"))

        recorder.add(
            "stream-revision-after-change",
            initial,
            _read_stream(
                rig,
                initial,
                stop=lambda text: text.count("event: revision") >= 2,
                frames=2,
                during=change,
            ),
            "The connect-time frame for revision 1, then revision 2 after an invalidating "
            "write and the read that republishes.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "stream-restarted", started=RESTARTED, page=PAGE_B)
    try:
        rig.send(get("/api/data"))
        recorder.add(
            "stream-restarted-build",
            initial,
            _read_stream(rig, initial, stop=lambda text: text.endswith("\n\n"), frames=1),
            "The same route from a server that restarted: the start stamp half of the "
            "revision differs, which a client must read as newer whatever the counter says.",
        )
    finally:
        rig.close()

    stream_refusals(recorder, scratch)


def stream_refusals(recorder: Recorder, scratch: Scratch) -> None:
    refusals = {
        "stream-forbidden-frame": (
            "A frame navigation is refused so a framing page cannot hold a socket.",
            {
                "Sec-Fetch-Site": "same-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "iframe",
            },
        ),
        "stream-forbidden-cross-site": (
            "A cross-site fetch of the stream is refused; the navigation exception does not apply.",
            {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
        ),
    }
    rig = Rig(scratch, "stream-refusals")
    try:
        for name, (notes, headers) in refusals.items():
            recorder.capture(rig, name, get("/api/stream", **headers), notes)
    finally:
        rig.close()

    rig = Rig(scratch, "stream-budget", stream_max_clients=1)
    try:
        held = http.client.HTTPConnection("127.0.0.1", rig.port, timeout=10)
        try:
            held.request("GET", "/api/stream")
            held.getresponse()
            recorder.capture(
                rig,
                "stream-budget-exhausted",
                get("/api/stream"),
                "With the one stream slot taken the next client is refused 503, never queued.",
            )
        finally:
            held.close()
    finally:
        rig.close()


# ---- scenario sections ------------------------------------------------------------------


def data_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(scratch, "data")
    try:
        recorder.capture(
            rig,
            "data-healthy",
            get("/api/data"),
            "Two harnesses, three synthetic sessions, both stores readable.",
        )
        recorder.capture(
            rig,
            "data-show-all",
            get("/api/data", "all=1"),
            "all=1 is the only query value that widens the window; the variant keeps its own "
            "revision.",
        )
        recorder.capture(
            rig,
            "data-forbidden-cross-site",
            get(
                "/api/data",
                **{
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "cors",
                    "Sec-Fetch-Dest": "empty",
                },
            ),
            "A refusal is an HTML error page with no X-Compass-Revision and no JSON body.",
        )
        recorder.capture(
            rig,
            "data-forbidden-host",
            get("/api/data", Host="evil.example"),
            "A Host that is not a loopback literal is refused before anything is read.",
        )
        recorder.capture(
            rig,
            "api-not-found",
            get("/api/not-a-route"),
            "An unknown API path answers 404 as HTML.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "data-empty", rows={"claude": [], "codex": []})
    try:
        recorder.capture(
            rig,
            "data-empty",
            get("/api/data"),
            "Both stores read cleanly and hold no sessions: empty, and no harness error.",
        )
    finally:
        rig.close()

    rig = Rig(
        scratch, "data-unavailable", rows={"claude": [], "codex": []}, unavailable=("claude",)
    )
    try:
        recorder.capture(
            rig,
            "data-unavailable",
            get("/api/data"),
            "The Claude store cannot be read: no rows, and the harness carries an error. "
            "Source availability stays distinct from an empty store.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "data-collisions", rows=collision_rows())
    try:
        recorder.capture(
            rig,
            "data-identity-collisions",
            get("/api/data"),
            "The same sid under claude and codex, and one project label under two project keys.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "data-restarted", started=RESTARTED, page=PAGE_B)
    try:
        recorder.capture(
            rig,
            "data-restarted-build",
            get("/api/data"),
            "The same board from a restarted server: a new start stamp in the revision header "
            "and a different build id, with the counter back at 1.",
        )
    finally:
        rig.close()


def session_states_rows() -> dict[str, list[dict[str, Any]]]:
    """Every state the terminal listing and the board's two groups have to agree about.

    Each row is named for the case it holds. The ask-owning and waiting rows are Claude Code's and
    Codex's, the two harnesses that report waits; the Gemini row stands for one that does not.
    """
    uuid_tail = "11111111-2222-4333-8444-5555"
    return {
        "claude": [
            synthetic_row(
                "claude",
                "a1b2c3d4",
                "alpha-app",
                title="Wire the parser",
                state="working",
                resume_id=f"a1b2c3d4-{uuid_tail}00000001",
            ),
            synthetic_row(
                "claude",
                "b2c3d4e5",
                "alpha-app",
                title="Choose the retry plan",
                state="needs_input",
                state_detail="waiting on a permission prompt",
                blocked_since=NOW - 300,
                resume_id=f"b2c3d4e5-{uuid_tail}00000002",
            ),
            synthetic_row(
                "claude",
                "c3d4e5f6",
                "beta-api",
                title="Review the schema",
                state="needs_input",
                state_detail="waiting on a permission prompt",
                blocked_since=NOW - 3700,
                wait_unconfirmed=True,
                resume_id=f"c3d4e5f6-{uuid_tail}00000003",
            ),
            synthetic_row(
                "claude",
                "d4e5f6a7",
                "beta-api",
                title="Stopped with uncommitted work",
                age=500.0,
                finished_at=NOW - 500,
                dirty=True,
                changed=3,
                resume_id=f"d4e5f6a7-{uuid_tail}00000004",
            ),
            synthetic_row(
                "claude",
                "e5f6a7b8",
                "beta-api",
                title="Ended clean",
                state="working",
                age=2000.0,
                ended_at=NOW - 1800,
                dirty=False,
                changed=0,
                resume_id=f"e5f6a7b8-{uuid_tail}00000005",
            ),
            synthetic_row(
                "claude",
                "f6a7b8c9",
                "gamma",
                title="Idle with a recorded departure",
                age=4000.0,
                resume_id=f"f6a7b8c9-{uuid_tail}00000006",
            ),
            synthetic_row(
                "claude",
                "a7b8c9d0",
                "gamma",
                title="Ended while it still asked for input",
                state="needs_input",
                age=5000.0,
                blocked_since=NOW - 5000,
                ended_at=NOW - 4000,
                dirty=False,
                changed=0,
                resume_id=f"a7b8c9d0-{uuid_tail}00000007",
            ),
            synthetic_row(
                "claude",
                "b8c9d0e1",
                "gamma",
                title="Ended dirty while it asked for input",
                state="needs_input",
                age=5200.0,
                blocked_since=NOW - 5200,
                ended_at=NOW - 4100,
                dirty=True,
                changed=2,
                resume_id=f"b8c9d0e1-{uuid_tail}00000008",
            ),
            synthetic_row(
                "claude",
                "c9d0e1f2",
                "delta",
                title="Stopped in the transcript only",
                age=6000.0,
                turn_end_at=NOW - 6000,
                resume_id=f"c9d0e1f2-{uuid_tail}00000009",
            ),
            synthetic_row(
                "claude", "d0e1f2a3", "delta", title="Idle and recent", age=60.0, resume_id=None
            ),
        ],
        "codex": [
            synthetic_row(
                "codex",
                "019c0000-1111-7222-8333-444455556666",
                "epsilon",
                title="Document the endpoint",
                state="needs_input",
                state_detail="approval needed",
                blocked_since=NOW - 120,
                resume_id="019c0000-1111-7222-8333-444455556666",
            ),
            synthetic_row(
                "codex",
                "019c0000-1111-7222-8333-444455557777",
                "epsilon",
                title="A token that starts with a dash",
                age=900.0,
                resume_id="-dangerous-token",
            ),
        ],
        "gemini": [
            synthetic_row(
                "gemini",
                "gem-0001",
                "zeta",
                title="A harness that publishes no waits",
                age=1200.0,
                resume_id="gem-0001",
            ),
        ],
    }


def register_session_asks(rig: Rig) -> None:
    """Two exact requests in the real registry: one an owner holds, one nobody owns."""
    for ask_id, session_id, project, question, options in (
        (
            "ask-fixture-1",
            "b2c3d4e5",
            "alpha-app",
            "Approve the retry plan?",
            ("Yes, run it", "No, stop"),
        ),
        (
            "ask-fixture-2",
            "no-such-session",
            "unknown",
            "Which environment should this deploy to?",
            (),
        ),
    ):
        ask = PendingAsk(
            harness="claude",
            session_id=session_id,
            project=project,
            question=question,
            options=options,
            created=NOW - 240,
        )
        # The registry mints a random id, which would make the recording differ on every run.
        ask.id = ask_id
        rig.state.asks.register(ask, limit=8, deadline=3600.0, retention=60.0)
    # A raise the unasked lane recorded, written through the store's own writer: the row's
    # `departures` list is derived from the store on every collection, so a synthetic row cannot
    # carry one itself.
    runtime_departures.record(
        rig.config,
        [
            {
                "harness": "claude",
                "sid": "f6a7b8c9",
                "at": NOW - 600,
                "constraint": "goal",
                "clause": "Keep the change to the parser",
                "reading": "The session began editing the lexer.",
                "evidence": "Edit of lexer.py at the third step.",
                "revision": 1,
                "cutoff": NOW - 600,
                "cutoff_text": "Read 12 messages.",
                "withdrawn": False,
            }
        ],
    )


def session_states_scenario(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(
        scratch,
        "data-session-states",
        rows=session_states_rows(),
        ask_enabled=True,
        harness_specs=(
            ("claude", "Claude Code", {"reports_needs_input": True}),
            ("codex", "Codex", {"reports_needs_input": True}),
            ("gemini", "Gemini CLI", {}),
        ),
    )
    try:
        register_session_asks(rig)
        recorder.capture(
            rig,
            "data-session-states",
            get("/api/data"),
            "Every state the Sessions screen and the terminal listing must agree on: a working "
            "row, a held exact request, a wait with no request and one unconfirmed, a stop with "
            "uncommitted work, two ends, a recorded departure, a stop only the transcript "
            "carries, an ownerless request, a Codex id the re-entry rule refuses and a harness "
            "that reports no waits.",
        )
    finally:
        rig.close()


def board_explanations_scenario(recorder: Recorder, scratch: Scratch) -> None:
    """Shared words with varying delivery outcomes and a stored departing analysis."""
    rows = {
        "claude": [
            synthetic_row("claude", sid, "shared-words", title=title, state=state)
            for sid, title, state in (
                ("11111111", "No stored words", "idle"),
                ("22222222", "Refused notification", "idle"),
                ("33333333", "Mixed notification outcomes", "idle"),
                ("44444444", "Stored departure", "working"),
            )
        ]
    }
    rig = Rig(scratch, "shared-words", rows=rows)
    try:
        rig.write_transcript("44444444", [])
        for sid, outcome, at in (
            ("22222222", runtime_deliveries.OUTCOME_REFUSED, NOW - 120),
            ("33333333", runtime_deliveries.OUTCOME_REFUSED, NOW - 180),
            ("33333333", runtime_deliveries.OUTCOME_HANDED_OVER, NOW - 60),
        ):
            runtime_deliveries.record(
                rig.config,
                harness="claude",
                sid=sid + "-full-id",
                lane="departure",
                outcome=outcome,
                now=at,
            )
        annotation_store.annotate(
            rig.config, rig.state, "claude", "44444444", goal="Build the parser", now=NOW - 600
        )
        assessment: Any = {
            "revision_read": 1,
            "revision_read_at": NOW - 600,
            "read_at": NOW - 240,
            "stamp": "Synthetic stored reading",
            "cutoff": "Read the recorded synthetic instruction.",
            "scope": reading_wording.SCOPE_MID_FLIGHT,
            "scope_text": reading_wording.SCOPE_TEXT[reading_wording.SCOPE_MID_FLIGHT],
            "criteria": {
                "goal": {
                    "result": reading_wording.RESULT_DEPARTURE,
                    "cites": ["synthetic-fact"],
                    "detail": "The work moved to the lexer.",
                    "clause": "Build the parser",
                }
            },
        }
        with mock.patch.object(annotation_readings, "time", FrozenTime()):
            annotation_readings.record_reading(
                rig.config, rig.state, "claude", "44444444", assessment=assessment
            )
        recorder.capture(
            rig,
            "data-shared-explanations",
            get("/api/data"),
            "Absent, prefix-bound, refused, mixed and eligible rows; a stored departing analysis.",
        )
        recorder.capture(
            rig,
            "session-shared-explanations",
            get("/api/session", "harness=claude&sid=33333333"),
            "Focused mixed outcomes stay self-contained.",
        )
    finally:
        rig.close()


def live_row_scenario(recorder: Recorder, scratch: Scratch) -> None:
    """A real focused model-free level beside a raise, with no stored analysis."""
    sid = "44444444"
    row = synthetic_row(
        "claude",
        sid,
        "shared-words",
        title="Live estimate without a stored reading",
        resume_id=sid + "-full",
        state="working",
    )
    rig = Rig(scratch, "live-row", rows={"claude": [row]})
    try:
        entries = [
            _transcript_entry("user", "Build the parser", NOW - 1200, 0),
            _transcript_entry("assistant", "I will inspect the parser", NOW - 900, 1),
            _transcript_entry("assistant", "", NOW - 800, 2),
            _transcript_entry("user", "", NOW - 799, 3),
        ]
        entries[2]["message"]["content"] = [
            {
                "type": "tool_use",
                "id": "fixture-check",
                "name": "Bash",
                "input": {"command": "pytest"},
                "caller": {"type": "direct"},
            }
        ]
        entries[3]["message"]["content"] = [
            {
                "type": "tool_result",
                "tool_use_id": "fixture-check",
                "content": "Exit code 1\n1 failed, 4 passed",
                "is_error": True,
            }
        ]
        entries[3]["toolUseResult"] = {}
        for item in entries:
            item["sessionId"] = sid + "-0000-4000-8000-000000000000"
        rig.write_transcript(sid, entries)
        annotation_store.annotate(
            rig.config,
            rig.state,
            "claude",
            sid,
            goal="Build the parser",
            lines=["Tests pass"],
            now=NOW - 1200,
        )
        runtime_departures.record(
            rig.config,
            [
                {
                    "harness": "claude",
                    "sid": sid,
                    "at": NOW - 600,
                    "constraint": "goal",
                    "clause": "Build the parser",
                    "reading": "Synthetic earlier check raised a departure.",
                    "evidence": "Synthetic fixture check",
                    "revision": 1,
                    "cutoff": NOW - 600,
                    "cutoff_text": "Synthetic fixture check.",
                    "withdrawn": False,
                }
            ],
        )
        recorder.capture(
            rig,
            "data-live-row",
            get("/api/data"),
            "A recorded raise without a stored analysis; saved intent admits a model-free "
            "live estimate.",
        )
        recorder.capture(
            rig,
            "context-live-row",
            get("/api/project-context", "project=shared-words&session=claude:44444444"),
            "The server's real model-free estimate, captured without a model call.",
        )
    finally:
        rig.close()


def task_preview_scenario(recorder: Recorder, scratch: Scratch) -> None:
    """The real parser's first clip follows 1,984 characters of skipped XML context."""
    for case, text in (
        (
            "xml",
            "<context>"
            + "x" * 1963
            + "</context>\n\n"
            + "Build the parser with bounded input and preserve every requirement.",
        ),
        ("whole", "Build the parser"),
    ):
        row = synthetic_row(
            "claude", "a1b2c3d4", "task-preview", title="Build the parser", state="working"
        )
        rig = Rig(scratch, "task-preview-" + case, rows={"claude": [row]})
        try:
            rig.write_transcript("a1b2c3d4", [_transcript_entry("user", text, NOW - 60, 0)])
            for kind, path, query in (
                ("data", "/api/data", ""),
                ("context", "/api/project-context", "project=task-preview"),
            ):
                recorder.capture(
                    rig,
                    kind + "-task-preview-" + case,
                    get(path, query),
                    "A task preview after skipped XML."
                    if case == "xml"
                    else "A complete task preview needs no ellipsis.",
                )
        finally:
            rig.close()


def terminal_project_scenario(recorder: Recorder, scratch: Scratch) -> None:
    """A project brief recorded through publication, including credential redaction."""
    rows = {
        "claude": [
            synthetic_row(
                "claude",
                "a1b2c3d4",
                "terminal-project",
                title="Build the parser",
                state="working",
                resume_id="a1b2c3d4-1111-2222-3333-444455556666",
                project_key="key-terminal-project",
                instruction={"label": "asked", "text": "Build the parser", "at": NOW - 60},
                subagents=[{"name": "Reader", "active": True, "assignment": "Review the parser"}],
            ),
            synthetic_row(
                "claude",
                "e5f6a7b8",
                "terminal-project",
                title="Review sk-abcdefghijklmnopqrstuvwxyz123456",
                first_prompt="Synthetic peer review task.",
                state="needs_input",
                project_key="key-terminal-project",
                instruction={
                    "label": "asked",
                    "text": "Check sk-abcdefghijklmnopqrstuvwxyz123456",
                    "at": NOW - 20,
                },
            ),
            synthetic_row(
                "claude",
                "deadbeef",
                "terminal-project",
                title="Finished migration",
                state="working",
                project_key="key-terminal-project",
                ended_at=NOW - 100,
                subagent_events=[
                    {
                        "kind": "subagent_complete",
                        "name": "Writer",
                        "at": NOW - 700,
                        "assignment": "Write migration",
                        "result": "Migration written",
                        "source": "parent dispatch",
                    }
                ],
            ),
        ],
        "codex": [
            synthetic_row(
                "codex",
                "019c0000-1111-7222-8333-444455556666",
                "terminal-project",
                title="Document the parser",
                project_key="key-terminal-project",
                age=90,
            )
        ],
    }
    rig = Rig(scratch, "terminal-project", rows=rows)
    try:
        rig.write_transcript(
            "a1b2c3d4",
            [
                _transcript_entry(
                    "user",
                    "Build the parser with bounded input "
                    + "and preserve every reader-facing explanation " * 4,
                    NOW - 60,
                    0,
                )
            ],
        )
        for name, path, query in (
            ("data-terminal-project", "/api/data", ""),
            ("sessions-terminal-project", "/api/sessions", ""),
            ("context-terminal-project", "/api/project-context", "project=key-terminal-project"),
        ):
            recorder.capture(
                rig,
                name,
                get(path, query),
                "Four project members: working, waiting, ended and quiet; "
                "child execution and redacted peer words.",
            )
    finally:
        rig.close()

    follow_ups = copy.deepcopy(rows)
    first, second, ended = follow_ups["claude"]
    first["state"] = "idle"
    first["last_activity"] = NOW - 120
    first["spacedock"] = {"role": "first-officer"}
    first["subagents"] = []
    first["subagent_events"] = [{"kind": "subagent_complete", "name": "First", "at": NOW - 100}]
    second["state"] = "idle"
    second["subagent_events"] = [{"kind": "subagent_complete", "name": "Second", "at": NOW - 100}]
    ended["subagent_events"] = []
    rig = Rig(scratch, "terminal-project-fo", rows=follow_ups)
    try:
        for name, path, query in (
            ("data-terminal-project-fo", "/api/data", ""),
            ("sessions-terminal-project-fo", "/api/sessions", ""),
            ("context-terminal-project-fo", "/api/project-context", "project=key-terminal-project"),
        ):
            recorder.capture(
                rig,
                name,
                get(path, query),
                "Only the first officer has follow-ups; tied child returns retain published order.",
            )
    finally:
        rig.close()


SESSION = {"harness": "claude", "sid": "a1b2c3d4"}
HOST_PORT_MISMATCH = "http://127.0.0.1:1"


def context_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(scratch, "context")
    try:
        key = healthy_rows()["claude"][0]["project_key"]
        recorder.capture(
            rig,
            "context-project",
            get("/api/project-context", "project=alpha-app"),
            "Project scope: no session, so no session levels; a model-disabled run says so in "
            "observer_model.enabled.",
        )
        recorder.capture(
            rig,
            "context-project-key",
            get("/api/project-context", f"project={key}"),
            "The stable project key is accepted where the display label is; two projects may "
            "share a label.",
        )
        recorder.capture(
            rig,
            "context-focused-session",
            get("/api/project-context", "project=alpha-app&session=claude:a1b2c3d4"),
            "Focused scope: the exact harness:sid pair, split at the first colon.",
        )
        recorder.capture(
            rig,
            "context-refresh-model-disabled",
            get(
                "/api/project-context",
                "project=alpha-app&session=claude:a1b2c3d4&refresh=1&observer_model=1",
            ),
            "An explicit summary request on a run with model calls off: answered 200 from "
            "local sources with no model called, and observer_model.enabled false.",
        )
        recorder.capture(
            rig,
            "context-missing-project",
            get("/api/project-context", ""),
            "No project scope is a 400, never an empty context.",
        )
        recorder.capture(
            rig,
            "context-overlong-project",
            get("/api/project-context", "project=" + "p" * 513),
            "A project past the 512-character identity cap is refused.",
        )
        recorder.capture(
            rig,
            "context-malformed-session",
            get("/api/project-context", "project=alpha-app&session=claude"),
            "A session without the harness:sid separator is refused rather than guessed.",
        )
        recorder.capture(
            rig,
            "context-refresh-without-session",
            get("/api/project-context", "project=alpha-app&refresh=1"),
            "refresh=1 needs an exact focused session.",
        )
        recorder.capture(
            rig,
            "context-forbidden-host",
            get("/api/project-context", "project=alpha-app", Host="evil.example"),
            "The strict origin check applies; the navigation exception is not inherited.",
        )
    finally:
        rig.close()


def annotation_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(scratch, "annotations")
    try:
        rig.write_transcript(SESSION["sid"], [])
        recorder.capture(
            rig,
            "annotations-empty",
            get("/api/annotations"),
            "An empty store reads as an empty list.",
        )
        goal = {
            **SESSION,
            "expected_resume_id": "a1b2c3d4-full",
            "goal": "Ship the parser",
            "lines": ["Tests pass"],
        }
        recorder.capture(
            rig,
            "annotate-stored",
            post("/api/annotate", goal),
            "First save: stored, revision 1, persisted true.",
        )
        recorder.capture(
            rig,
            "annotate-unchanged",
            post("/api/annotate", goal),
            "The same words again: unchanged, still persisted, no new revision.",
        )
        recorder.capture(
            rig,
            "annotate-stale-lines",
            post("/api/annotate", {**SESSION, "goal": "Ship the parser", "lines": ["Docs build"]}),
            "Replacing a stored outcome list without naming the revision it was drafted "
            "against is refused, so a stale tab cannot overwrite a newer one.",
        )
        recorder.capture(
            rig,
            "annotate-current-revision",
            post(
                "/api/annotate",
                {
                    **SESSION,
                    "goal": "Ship the parser",
                    "lines": ["Docs build"],
                    "expected_revision": 1,
                },
            ),
            "The same replacement naming the stored revision is stored as revision 2.",
        )
        recorder.capture(
            rig,
            "annotations-populated",
            get("/api/annotations"),
            "One annotated session with two revisions and the published binding and "
            "departure fields.",
        )
        recorder.capture(
            rig,
            "annotate-refused",
            post(
                "/api/annotate",
                {**SESSION, "sid": "00000000", "adopt": "last", "expected_revision": 0},
            ),
            "Adopting a prompt for a session the board does not publish is refused, with "
            "persisted false.",
        )
        recorder.capture(
            rig,
            "annotate-too-large",
            {**post("/api/annotate"), "body": None, "body_padding_bytes": 12_289},
            "A body over the 12288-byte annotation cap is refused 413 before it is read.",
        )
        recorder.capture(
            rig,
            "annotate-malformed-identity",
            post("/api/annotate", {"harness": ["claude"], "sid": "a1b2c3d4", "goal": "x"}),
            "A harness that is not a string is a 400, never stored under its repr.",
        )
        recorder.capture(
            rig,
            "annotate-forbidden-origin",
            {**post("/api/annotate", goal), "headers": {"Origin": HOST_PORT_MISMATCH}},
            "An Origin on another local port is not the same origin.",
        )
        recorder.capture(
            rig,
            "annotations-forbidden-host",
            get("/api/annotations", Host="evil.example"),
            "The annotation log is strict-origin.",
        )
    finally:
        rig.close()

    _annotation_store_failures(recorder, scratch)


def _annotation_store_failures(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(scratch, "annotate-untrusted")
    try:
        path = Path(annotation_locks.store_path(rig.config))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"this is not json")
        recorder.capture(
            rig,
            "annotate-untrusted",
            post("/api/annotate", {**SESSION, "goal": "Ship the parser"}),
            "The store file exists and cannot be read whole, so nothing is written over it.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "annotate-unreadable")
    try:
        rig.write_transcript(SESSION["sid"], [])
        path = Path(annotation_locks.store_path(rig.config))
        path.parent.mkdir(parents=True, exist_ok=True)
        held = {
            "harness": "claude",
            "sid": "a1b2c3d4",
            "claude_id": "a1b2c3d4-full",
            "revisions": [{"shape": "from a later build"}],
        }
        path.write_text(json.dumps({"entries": [held]}), encoding="utf-8")
        recorder.capture(
            rig,
            "annotate-unreadable",
            post(
                "/api/annotate",
                {**SESSION, "goal": "Ship the parser", "expected_resume_id": "a1b2c3d4-full"},
            ),
            "This session's own entry was written by a build that reads more than this one; "
            "it is kept raw and not written over.",
        )
        recorder.capture(
            rig,
            "annotate-unreadable-settle",
            post("/api/annotate", {**SESSION, "settle_through": NOW}),
            "A newer revision format prevents settlement even though the transcript matches.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "annotate-unwritable", blocked_state=True)
    try:
        rig.write_transcript(SESSION["sid"], [])
        recorder.capture(
            rig,
            "annotate-unwritable",
            post(
                "/api/annotate",
                {**SESSION, "goal": "Ship the parser", "expected_resume_id": "a1b2c3d4-full"},
            ),
            "The state home cannot hold the store or its lock: kept for this run only, "
            "persisted false.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "annotations-disabled", annotations_enabled=False)
    try:
        recorder.capture(
            rig,
            "annotations-disabled",
            get("/api/annotations"),
            "Run with annotations off: the route exists and the store does not, so 503.",
        )
        recorder.capture(
            rig,
            "annotate-disabled",
            post("/api/annotate", {**SESSION, "goal": "Ship the parser"}),
            "The same switch refuses the save with 503.",
        )
    finally:
        rig.close()


def action_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(scratch, "actions")
    try:
        recorder.capture(
            rig,
            "lane-reported",
            post("/api/lane", {"supported": True, "permission": "granted"}),
            "A tab reporting a working notification lane.",
        )
        recorder.capture(
            rig,
            "lane-names-session",
            post("/api/lane", {"supported": True, "permission": "granted", "sid": "a1b2c3d4"}),
            "A body naming a session is refused rather than sanitized.",
        )
        recorder.capture(
            rig,
            "lane-malformed",
            post("/api/lane", [1]),
            "A body that is not an object is a 400.",
        )
        recorder.capture(
            rig,
            "dismiss-persisted",
            post("/api/dismiss", SESSION),
            "Marking one exact session handled; persisted says whether it survives a restart.",
        )
        recorder.capture(
            rig,
            "cleared-after-dismiss",
            get("/api/cleared"),
            "The handled sessions, identified by harness and sid only.",
        )
        recorder.capture(
            rig,
            "notify-accepted",
            post("/api/notify", {"session_id": "a1b2c3d4", "message": "needs input"}),
            "The hook route answers 200 with a suppression reason rather than raising a "
            "native notification (the session was just dismissed).",
        )
        recorder.capture(
            rig,
            "notify-too-large",
            {**post("/api/notify"), "body": None, "body_padding_bytes": 70_000},
            "An oversized hook body is refused 413.",
        )
        recorder.capture(
            rig,
            "tripwire-disabled",
            post("/api/tripwire", {}),
            "Tripwires off for this run: the route exists and the feature does not, so 503.",
        )
        recorder.capture(
            rig,
            "answer-disabled",
            post("/api/answer", {"id": "no-such-ask", "index": 0}),
            "Question answering off for this run: 503, with no hint about which asks exist.",
        )
        recorder.capture(
            rig,
            "focus-disabled",
            post("/api/focus", SESSION, **{"X-Compass-Capability": CAPABILITY}),
            "Focus off for this run (the default): 503, whatever the capability.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "dismiss-disabled", dismissals_enabled=False)
    try:
        recorder.capture(
            rig,
            "dismiss-disabled",
            post("/api/dismiss", SESSION),
            "Dismissals off: 503.",
        )
    finally:
        rig.close()

    rig = Rig(scratch, "answer", ask_enabled=True)
    try:
        recorder.capture(
            rig,
            "answer-unknown-ask",
            post("/api/answer", {"id": "no-such-ask", "index": 0}),
            "An id that names no ask answers the same as any other refusal.",
        )
    finally:
        rig.close()


def copy_and_direction_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(scratch, "correction")
    try:
        recorder.capture(
            rig,
            "direction-not-found",
            post("/api/direction", {**SESSION, "fact_id": "fact-1"}),
            "A direction the session record cannot open answers one 200 body, never a 404.",
        )
        recorder.capture(
            rig,
            "direction-malformed",
            post("/api/direction", {"harness": "claude"}),
            "Missing identity fields are a 400.",
        )
        recorder.capture(
            rig,
            "direction-forbidden-origin",
            {
                **post("/api/direction", {**SESSION, "fact_id": "fact-1"}),
                "headers": {"Origin": HOST_PORT_MISMATCH},
            },
            "A wrong-port Origin is refused before the body is read.",
        )
        recorder.capture(
            rig,
            "correction-nothing-to-steer",
            post("/api/correction", SESSION),
            "A session with nothing to steer from answers one 200 body, which is also what an "
            "unknown session answers.",
        )
        recorder.capture(
            rig,
            "correction-copied-accepted",
            post("/api/correction/copied", {**SESSION, "text": "Please keep the diff small."}),
            "Claude Code reports whether Compass stored the copied correction.",
        )
        recorder.capture(
            rig,
            "correction-copied-malformed",
            post("/api/correction/copied", {"harness": "claude"}),
            "A copy with no sid or text is a 400.",
        )
    finally:
        rig.close()


def record_regranted_permission(recorder: Recorder, dormant: Rig, press: dict[str, Any]) -> None:
    runtime_reading_policy.set_unasked_grant(
        dormant.config,
        True,
        now=NOW,
        provider="codex",
        destination=runtime_reading_route.destination("codex"),
    )
    dormant.state.snapshot.clear()
    recorder.capture(
        dormant,
        "data-unasked-regranted",
        get("/api/data"),
        "A fresh Codex grant after revocation covers the current destination.",
    )
    collect = dormant.application.collect_json

    def grant_before_reply_collection(*, show_all: bool) -> Any:
        # A second reader's write lands after this revoke, before its reply
        # collects. Change the real store, never the recorded response.
        runtime_reading_policy.set_unasked_grant(
            dormant.config,
            True,
            now=NOW,
            provider="codex",
            destination=runtime_reading_route.destination("codex"),
        )
        return collect(show_all=show_all)

    with mock.patch.object(
        dormant.application, "collect_json", side_effect=grant_before_reply_collection
    ):
        recorder.capture(
            dormant,
            "reading-unasked-revoke-overtaken",
            post("/api/reading", {**press, "provider": "codex", "unasked_grant": False}),
            "Another reader grants after this revoke and before its reply collects: "
            "the reply's policy and revision describe that later grant together.",
        )


def record_send_refusals(recorder: Recorder, rig: Rig, ordinary: dict[str, Any]) -> None:
    recorder.capture(
        rig,
        "reading-missing-consent-token",
        post("/api/reading", ordinary),
        "An old page cannot confirm what the check would send. Reload before pressing.",
    )
    recorder.capture(
        rig,
        "reading-send-settings-changed",
        post("/api/reading", {**ordinary, "consent_token": "0" * 64}),
        "A stale press gets the current disclosure and starts no job.",
    )


def reading_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    press = {**SESSION, "observer_model": 1, "press": True}
    rig = Rig(scratch, "reading-disabled")
    try:
        recorder.capture(
            rig,
            "reading-model-disabled",
            post("/api/reading", press),
            "A run with model calls off refuses every reading with 503 before anything else.",
        )
        recorder.capture(
            rig,
            "reading-cancel-model-disabled",
            post("/api/reading/cancel", {**press, "job": "j1"}),
            "Cancel shares the admission and refuses the same way.",
        )
    finally:
        rig.close()

    # Both providers look usable and name a fixed destination, so the route a press resolves
    # does not depend on which CLIs or settings the machine regenerating this happens to have.
    # Only inputs to the route's own code are fixed; no reply is written here.
    patches = contextlib.ExitStack()
    patches.enter_context(
        mock.patch.object(shutil, "which", lambda name, **_kwargs: f"/synthetic/{name}")
    )
    real_destination = runtime_reading_route.destination
    empty_root = scratch.subdir("no-settings")
    patches.enter_context(
        mock.patch.object(
            runtime_reading_route,
            "destination",
            # The route's own resolution, against no environment variables and no settings files,
            # which is the shipped default and so names the vendor.
            lambda provider, **_: real_destination(
                # An account is named explicitly: with none, the route asks the POSIX password file,
                # which Windows lacks, and then names no destination there at all.
                provider,
                environ={"HOME": "/synthetic/home", "USER": "fixture"},
                root=empty_root,
                system="Linux",
            ),
        )
    )
    dormant = Rig(scratch, "unasked-dormant", model_calls_disabled=False, unasked_enabled=True)
    try:
        runtime_reading_policy.set_unasked_grant(
            dormant.config, True, now=NOW, provider="codex", destination="old.example"
        )
        recorder.capture(
            dormant,
            "data-unasked-dormant",
            get("/api/data"),
            "A stored Codex grant for an earlier destination covers no words today.",
        )
        recorder.capture(
            dormant,
            "reading-unasked-revoked",
            post("/api/reading", {**press, "provider": "codex", "unasked_grant": False}),
            "Revoking the dormant Codex grant clears its binding even on a Claude-routed session.",
        )
        recorder.capture(
            dormant,
            "data-unasked-revoked",
            get("/api/data"),
            "After revocation no Codex permission or destination-change note remains.",
        )
        record_regranted_permission(recorder, dormant, press)
    finally:
        dormant.close()

    rig = Rig(scratch, "reading", model_calls_disabled=False)
    try:
        drawn = runtime_reading_route.resolve("claude", config=rig.config)
        ordinary = {**press, "provider": "claude", "model": drawn["model"]}
        same_site = {"Sec-Fetch-Site": "same-site"}
        recorder.capture(
            rig,
            "reading-malformed-press",
            post("/api/reading", {**SESSION, "press": True}),
            "A press that does not carry observer_model=1 is a 400.",
        )
        recorder.capture(
            rig,
            "reading-too-large",
            {**post("/api/reading"), "body": None, "body_padding_bytes": 12_289},
            "A body over the annotation cap is refused 413.",
        )
        recorder.capture(
            rig,
            "reading-forbidden-origin",
            {**post("/api/reading", press), "headers": {"Origin": HOST_PORT_MISMATCH}},
            "A wrong-port Origin never reaches the reading gate.",
        )
        recorder.capture(
            rig,
            "reading-forbidden-same-site",
            post("/api/reading", press, **same_site),
            "A same-site fetch from another local port is refused: a reading spends the "
            "reader's own capacity.",
        )
        recorder.capture(
            rig,
            "reading-provider-changed",
            post("/api/reading", {**press, "provider": "codex"}),
            "The page named a provider that is not the one this press would reach: 409, with "
            "nothing consented or spent.",
        )
        recorder.capture(
            rig,
            "reading-revision-changed",
            post("/api/reading", {**press, "expected_revision": 5}),
            "A press drawn against a revision that is not the stored one: 409.",
        )
        recorder.capture(
            rig,
            "reading-adoption-refused",
            post("/api/reading", {**press, "settle_through": 1.0}),
            "Keep without the revision it settles: refused 422 before any route or model.",
        )
        recorder.capture(
            rig,
            "reading-stale-model",
            post("/api/reading", {**press, "provider": "claude", "model": "stale-model"}),
            "The Claude model the page drew is not the one the route selects: 409, nothing "
            "recorded and nothing spent.",
        )
        recorder.capture(
            rig,
            "reading-page-outdated",
            post("/api/reading", {**ordinary, "allow": True}),
            "An Allow from a page that predates words_destination is refused 400 and records "
            "no consent.",
        )
        recorder.capture(
            rig,
            "reading-destination-changed",
            post(
                "/api/reading",
                {
                    **ordinary,
                    "allow": True,
                    "words_destination": "Somewhere else",
                },
            ),
            "An Allow given for a destination other than today's is refused 409, and records "
            "no consent.",
        )
        record_send_refusals(recorder, rig, ordinary)
        # A fresh store no longer refuses a press (DEC-28), so the refusal recorded is a
        # stored Pause model calls, the one answer that still stops a reader-started call.
        rig.send(post("/api/reading", {**press, "consent": "off"}))
        off = recorder.capture(
            rig,
            "reading-off",
            post("/api/reading", {**ordinary, "consent_token": drawn["consent_token"]}),
            "With model calls paused, a resolved route answers 403 model-calls-paused and "
            "names its route; nothing is read.",
        )
        route = off["body"].get("route", {})
        # A press never lifts the pause it was refused under; Resume model calls does.
        rig.send(post("/api/reading", {**press, "consent": "on"}))
        recorder.capture(
            rig,
            "reading-unknown-session",
            post(
                "/api/reading",
                {
                    **press,
                    "sid": "00000000",
                    "provider": route.get("provider"),
                    "model": route.get("model"),
                    "consent_token": route["consent_token"],
                },
            ),
            "With the route's provider and model echoed back, a session that is not published "
            "answers 200 produced:false, never a 404 that would reveal which sids exist.",
        )
        recorder.capture(
            rig,
            "reading-cancel-not-running",
            post("/api/reading/cancel", {**press, "job": "j1"}),
            "No running job by that id: 409 not-running, the same answer for an unknown session.",
        )
        recorder.capture(
            rig,
            "reading-cancel-malformed",
            post("/api/reading/cancel", press),
            "A cancel without a job id is a 400.",
        )
    finally:
        rig.close()
        patches.close()


class FrozenTime:
    """The `time` module with `time()` pinned, patched into one module's namespace only."""

    @staticmethod
    def time() -> float:
        return NOW

    def __getattr__(self, name: str) -> Any:
        return getattr(time, name)


FIRST_PROMPT = "Add retry with backoff to the webhook handler."
LATER_PROMPT = "Keep the diff small and leave the tests alone."


def _transcript_entry(kind: str, text: str, at: float, index: int) -> dict[str, Any]:
    stamp = dt.datetime.fromtimestamp(at, dt.UTC).isoformat().replace("+00:00", "Z")
    return {
        "type": kind,
        "uuid": f"u{index}",
        "parentUuid": f"u{index - 1}" if index else None,
        "isSidechain": False,
        "cwd": "/work/alpha-app",
        "sessionId": "a1b2c3d4-0000-4000-8000-000000000000",
        "timestamp": stamp,
        "message": {"role": kind, "content": [{"type": "text", "text": text}]},
    }


def codex_prompt_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    row = healthy_rows()["codex"][0]
    sid = row["sid"]
    rig = Rig(scratch, "codex-prompts", rows={"codex": [row], "claude": []})
    try:
        folder = rig.dir / ".codex" / "sessions" / "2026" / "11" / "29"
        folder.mkdir(parents=True)

        def stamp(at: float) -> str:
            return dt.datetime.fromtimestamp(at, dt.UTC).isoformat()

        records = [
            {
                "type": "session_meta",
                "timestamp": stamp(NOW - 120),
                "payload": {"id": sid, "cwd": "/work/beta-api", "source": "cli"},
            }
        ]
        for at, text in (
            (NOW - 119, "Document the endpoint."),
            (NOW - 30, "Follow up on the delivery queue.\nShip the parser."),
            (NOW - 30, "Follow up on the delivery queue.\nShip the tokenizer."),
        ):
            records.append(
                {
                    "type": "response_item",
                    "timestamp": stamp(at),
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": text}],
                    },
                }
            )
        (folder / f"rollout-{sid}.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
        )
        response = recorder.capture(
            rig,
            "context-codex-ambiguous-prompts",
            get("/api/project-context", f"project=beta-api&session=codex:{sid}&prompts=1"),
            "Two Codex prompts sharing a fact ID are withheld beside a usable choice.",
        )
        body = response["body"]
        if not body["prompt_scan"].get("ambiguous") or len(body["prompt_choices"]) != 1:
            msg = "Codex prompt fixture did not reproduce the collision and independent choice"
            raise AssertionError(msg)
    finally:
        rig.close()


def adoption_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    first_at, later_at = NOW - 3600, NOW - 1800
    row = synthetic_row(
        "claude",
        "a1b2c3d4",
        "alpha-app",
        title="Retry work",
        state="working",
        age=5.0,
        resume_id="a1b2c3d4-full",
        first_prompt=FIRST_PROMPT,
        first_prompt_at=first_at,
        last_prompt=LATER_PROMPT,
        prompt_at=later_at,
    )
    rig = Rig(scratch, "adoption", rows={"claude": [row], "codex": []})
    try:
        rig.write_transcript(
            "a1b2c3d4",
            [
                _transcript_entry("user", FIRST_PROMPT, first_at, 0),
                _transcript_entry("assistant", "Done.", first_at + 60, 1),
                _transcript_entry("user", LATER_PROMPT, later_at, 2),
            ],
        )
        scope = "project=alpha-app&session=claude:a1b2c3d4"
        context = recorder.capture(
            rig,
            "context-focused-facts",
            get("/api/project-context", scope),
            "A focused session whose transcript the server reads: the observed record carries "
            "one fact per person message, each with a stable fact_id.",
        )
        recorder.capture(
            rig,
            "context-focused-prompts",
            get("/api/project-context", scope + "&prompts=1"),
            "prompts=1 adds the menu of prompts this session can adopt as its goal.",
        )
        for name, query, note in (
            (
                "record-newest-to-start",
                scope + "&limit=50",
                "The newest message facts reach the start of this short synthetic record.",
            ),
            (
                "record-stale",
                scope + "&before=invalid",
                "An unauthenticated cursor returns stale without a boundary claim.",
            ),
            (
                "record-unavailable",
                "project=alpha-app&session=claude:unknown",
                "An unknown source establishes no record start.",
            ),
            (
                "record-malformed-session",
                "project=alpha-app&session=claude",
                "The exact identity guard refuses a missing sid.",
            ),
        ):
            recorder.capture(rig, name, get("/api/session-record", query), note)
        facts = context["body"]["semantic"]["facts"]
        later = next(
            fact for fact in facts if fact.get("type") == "user_message" and fact["at"] > first_at
        )
        recorder.capture(
            rig,
            "annotate-adopted",
            post(
                "/api/annotate",
                {
                    **SESSION,
                    "adopt": "first-prompt",
                    "expected_resume_id": "a1b2c3d4-full",
                    "expected_prompt": FIRST_PROMPT,
                    "expected_prompt_at": first_at,
                    "expected_revision": 0,
                },
            ),
            "Adopting the first prompt as the goal: stored, and saved_revision names the "
            "revision this adoption wrote.",
        )
        original_config = rig.application.config
        rig.application.config = dataclasses.replace(original_config, direction_scan_max_bytes=16)
        recorder.capture(
            rig,
            "direction-out-of-reach",
            post("/api/direction", {**SESSION, "fact_id": later["fact_id"]}),
            "A known direction beyond the search allowance is distinct from a missing record, "
            "still HTTP 200.",
        )
        rig.application.config = original_config
        recorder.capture(
            rig,
            "direction-opened",
            post("/api/direction", {**SESSION, "fact_id": later["fact_id"]}),
            "A later direction read back whole for review.",
        )
        recorder.capture(
            rig,
            "direction-batch-mixed",
            post(
                "/api/direction",
                {**SESSION, "fact_ids": ["fact:missing", later["fact_id"], later["fact_id"]]},
            ),
            "One batch returns the single-id answer shapes, including repeated ids, "
            "in request order.",
        )
        recorder.capture(
            rig,
            "direction-batch-invalid",
            post("/api/direction", {**SESSION, "fact_ids": ["x"] * 65}),
            "More than 64 ids is refused before scanning.",
        )
        recorder.capture(
            rig,
            "annotate-direction-added",
            post(
                "/api/annotate",
                {
                    **SESSION,
                    "add_direction": later["fact_id"],
                    "text": LATER_PROMPT,
                    "expected_revision": 1,
                },
            ),
            "The reviewed direction saved as an outcome line, revision 2.",
        )
        recorder.capture(
            rig,
            "annotate-direction-refused",
            post(
                "/api/annotate",
                {
                    **SESSION,
                    "add_direction": "fact:0000000000000000",
                    "text": "x",
                    "expected_revision": 2,
                },
            ),
            "A fact the session record does not hold is refused, persisted false.",
        )
        with mock.patch.object(annotation_discard, "time", FrozenTime()):
            recorder.capture(
                rig,
                "annotate-cleared",
                post("/api/annotate", {**SESSION, "clear": True, "expected_revision": 2}),
                "Clearing withdraws every revision and stamps the discard. The server stamps it "
                "from the wall clock, so this module's clock is pinned for the one request.",
            )
    finally:
        rig.close()


def codex_hold_read_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    row = healthy_rows()["codex"][0]
    row.update(active=True, state="working")
    sid = row["sid"]
    first_at, held_at = NOW - 80, NOW - 30
    rig = Rig(scratch, "codex-hold-reads", rows={"codex": [row], "claude": []})
    try:
        folder = Path(rig.config.store_roots["codex.sessions"][0]) / "2030" / "03" / "17"
        folder.mkdir(parents=True)
        entries = [
            {"type": "session_meta", "payload": {"id": sid, "cwd": "/work/beta-api"}},
            *[
                {
                    "timestamp": dt.datetime.fromtimestamp(at, dt.UTC).isoformat(),
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": words}],
                    },
                }
                for at, words in ((first_at, FIRST_PROMPT), (held_at, LATER_PROMPT))
            ],
        ]
        (folder / f"rollout-{sid}.jsonl").write_text(
            "".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8"
        )
        if not runtime_codex_holds.register(rig.config, sid, NOW - 50):
            raise RuntimeError("could not open the synthetic Codex hold")
        scope = f"project=beta-api&session=codex:{sid}"
        recorder.capture(
            rig,
            "context-codex-hold-reads",
            get("/api/project-context", scope + "&prompts=1"),
            "The context and picker each name the ranges they used. Held words stay in activity.",
        )
        recorder.capture(
            rig,
            "record-codex-hold-reads",
            get("/api/session-record", scope + "&limit=50"),
            "The record page names the ranges that classified its reader messages.",
        )
    finally:
        rig.close()


def stale_found_goal_scenario(recorder: Recorder, scratch: Scratch) -> None:
    row = healthy_rows()["codex"][0]
    rig = Rig(scratch, "codex-stale-find", rows={"codex": [row], "claude": []})
    try:
        recorder.capture(
            rig,
            "annotate-stale-found-goal",
            post(
                "/api/annotate",
                {
                    "harness": "codex",
                    "sid": row["sid"],
                    "goal": "Document the endpoint",
                    "expected_revision": 0,
                    "found_goal": {
                        "receipt": "0" * 64,
                        "sources": [{"fact_id": "fact:expired", "at": NOW - 30}],
                    },
                },
            ),
            "A well-formed Find receipt a server cannot verify is refused with a reason.",
        )
    finally:
        rig.close()


def drift_view_scenario(recorder: Recorder, scratch: Scratch) -> None:
    _drift_view_recording(recorder, scratch, medium=False)
    _drift_view_recording(recorder, scratch, medium=True)
    for case in ("missing-evidence", "stale", "inaccurate", "withdrawn", "completed", "held"):
        _drift_view_recording(recorder, scratch, medium=True, case=case)


def _drift_view_recording(
    recorder: Recorder, scratch: Scratch, *, medium: bool, case: str = ""
) -> None:
    """A stored reading with a departure, and a direction given after the words were saved.

    The page demotes that departure to "can't tell" (a later direction still unsettled), and
    `drift_views` is the server's copy of that answer: the recorded pair is what the page's own
    derivation is held to on the real server's bytes.
    """
    first_at, later_at = NOW - 3600, NOW - 1800
    suffix = ("-" + case) if case else ("-medium" if medium else "")
    goal_at = first_at if medium else first_at - 60
    row = synthetic_row(
        "claude",
        "a1b2c3d4",
        "alpha-app",
        title="Retry work",
        state="working",
        age=5.0,
        resume_id="a1b2c3d4-full",
        first_prompt=FIRST_PROMPT,
        first_prompt_at=first_at,
        last_prompt=FIRST_PROMPT if medium else LATER_PROMPT,
        prompt_at=first_at if medium else later_at,
    )
    completed = case in {"completed", "held"}
    if completed:
        row.update(
            state="idle",
            active=True,
            state_detail="awaiting your message",
            finished_at=NOW - 600,
            last_output="The local parser checks passed.",
        )
    entries = [
        _transcript_entry("user", FIRST_PROMPT, first_at, 0),
        _transcript_entry("assistant", "Done.", first_at + 60, 1),
        *([] if medium else [_transcript_entry("user", LATER_PROMPT, later_at, 2)]),
    ]
    scope = "project=alpha-app&session=claude:a1b2c3d4"
    # The reading cites a fact id, and a fact id is a hash of the record, so it is read from a
    # probe of the same transcript. The probe is its own rig because a board once collected is
    # held for the run, so the words saved afterwards would not reach it.
    probe = Rig(scratch, "drift-view-probe" + suffix, rows={"claude": [row], "codex": []})
    try:
        probe.write_transcript("a1b2c3d4", entries)
        facts = probe.send(get("/api/project-context", scope))["body"]["semantic"]["facts"]
    finally:
        probe.close()
    first = next(
        fact
        for fact in facts
        if (
            fact["type"] == "agent_message"
            if medium
            else fact["type"] == "user_message" and fact["at"] == first_at
        )
    )
    child_sid = "12345678-1234-4234-8234-123456789abc"
    children = (
        [
            synthetic_row(
                "codex", child_sid, "alpha-app", title="Check build", state="working", age=5
            )
        ]
        if completed
        else []
    )
    rig = Rig(scratch, "drift-view" + suffix, rows={"claude": [row], "codex": children})
    try:
        if case == "held":
            observer = observation_module.Observation(
                rig.application, clock=lambda: NOW, diagnostic_sink=rig.diagnostics.append
            )
            rig.application.overlays = observer
            observer.submit(
                "codex",
                {
                    "v": 1,
                    "event": "session_started",
                    "session_id": child_sid,
                    "declared_parent": {"harness": "claude", "sid": "a1b2c3d4"},
                },
            )
        rig.write_transcript("a1b2c3d4", entries)
        # The store stamps its write from the wall clock, which would move the board's revision.
        with (
            mock.patch.object(annotation_store, "time", FrozenTime()),
            mock.patch.object(annotation_readings, "time", FrozenTime()),
        ):
            saved = annotation_store.annotate(
                rig.config,
                rig.state,
                "claude",
                "a1b2c3d4",
                goal="Add retry with backoff",
                lines=[],
                now=goal_at,
            )
            if saved != annotation_words.OUTCOME_STORED:
                raise RuntimeError(saved)
            assessment: Any = {
                "revision_read": 1,
                "stamp": "",
                "cutoff": "",
                "scope": reading_wording.SCOPE_LAST_TURN,
                "scope_text": reading_wording.SCOPE_TEXT[reading_wording.SCOPE_LAST_TURN],
                "ended_at_read": None,
                "read_at": NOW - 600,
                "evidence_through": NOW - 600,
                "revision_read_at": goal_at,
                "window_start": goal_at,
                "criteria": {
                    "goal": {
                        "result": reading_wording.RESULT_DEPARTURE,
                        "cites": (first["fact_id"],),
                        "detail": "It asked for a different change",
                        "why": reading_wording.WHY_STANDS,
                        "clause": "Add retry with backoff",
                    }
                },
            }
            stored = annotation_readings.record_reading(
                rig.config,
                rig.state,
                "claude",
                "a1b2c3d4",
                assessment=assessment,
                evidence=_press_record(rig, row, assessment),
            )
            if stored != annotation_words.OUTCOME_STORED:
                raise RuntimeError(stored)

        if case == "missing-evidence":
            rig.write_transcript("a1b2c3d4", entries[:1])
        elif case == "stale":
            annotation_store.annotate(
                rig.config,
                rig.state,
                "claude",
                "a1b2c3d4",
                goal="Document retry with backoff",
                now=NOW - 300,
            )
        elif case == "inaccurate":
            with mock.patch.object(annotation_store, "time", FrozenTime()):
                annotation_store.mark_not_accurate(
                    rig.config,
                    rig.state,
                    "claude",
                    "a1b2c3d4",
                    read_at=NOW - 600,
                    on=True,
                )
        elif case == "withdrawn":
            # The cited assistant text is now absent. The frozen reading remains stored,
            # but publication withdraws the verdict whose evidence it can no longer find.
            rig.write_transcript(
                "a1b2c3d4",
                [
                    *entries[:1],
                    _transcript_entry("assistant", "I will inspect the files.", first_at + 120, 2),
                ],
            )

        recorder.capture(
            rig,
            "data-focused-drift" + suffix,
            get("/api/data"),
            "The board with a stored reading on one session: the row the page derives the Drift "
            "card from, beside the focused context captured next.",
        )
        recorder.capture(
            rig,
            "context-focused-drift" + suffix,
            get("/api/project-context", scope),
            f"The focused context after {case}; analysis is recomputed from current evidence."
            if case
            else "The focused context has a supported departure and draws Medium."
            if medium
            else "The focused context of that session: sources.work.drift_views holds the Drift "
            "card's answer. The reading departs, and a message the reader sent after saving "
            "the words is still unsettled, so the departure reads as can't tell.",
        )
    finally:
        rig.close()


def _press_record(rig: Rig, row: dict[str, Any], assessment: Any) -> Any:
    """The record a press stores beside its reading, over the press's own collect.

    Without one the focused context withholds the stored level (`reading_evidence`), so the recorded
    view would carry no level for the page to be held to.
    """
    transcript = transcript_lookup.resolve_transcript(
        rig.config, rig.state, str(row["harness"]), str(row["sid"])
    )
    stamp = transcript_words.transcript_stamp(transcript or "")
    context = focused_context._session_context(rig.application, row)  # noqa: SLF001
    history = context["semantic"].get("history") or {}
    entry = annotation_file.find(
        annotation_file.load(rig.config), str(row["harness"]), str(row["sid"])
    )
    record = runtime_reading_evidence.capture(
        row,
        focused_context._facts_of(context),  # noqa: SLF001 - the facts the press reads
        assessment,
        floor=annotation_prompts.direction_floor(entry, row),
        transcript_bytes=stamp[2] if stamp else None,
        mark=history.get("mark"),
    )
    if record is None:
        msg = "the press captured no record"
        raise RuntimeError(msg)
    return record


def tripwire_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    key = "0" * 63 + "1"
    request = {"id": key, "stage": "review", "action": "remove", "expected_revision": ""}
    rig = Rig(scratch, "tripwire", tripwires_enabled=True)
    try:
        recorder.capture(
            rig,
            "tripwire-invalid",
            post("/api/tripwire", {}),
            "A body that is not exactly id, stage, action and expected_revision is a 400 with "
            "the reason in JSON.",
        )
        recorder.capture(
            rig,
            "tripwire-stale-revision",
            post("/api/tripwire", {**request, "expected_revision": "a" * 32}),
            "A condition that changed since the page read it is a 409; nothing is saved.",
        )
        recorder.capture(
            rig,
            "tripwire-removed",
            post("/api/tripwire", request),
            "A writable store accepts the change: 200 with the resulting rule (none, after a "
            "removal).",
        )
    finally:
        rig.close()

    # A state home that cannot hold the store fails in a different place on each platform
    # (unreadable first on one, unwritable first on another), so each state is made at the one
    # function the route calls for it, and the route's own answer to it is what is recorded.
    rig = Rig(scratch, "tripwire-blocked", tripwires_enabled=True)
    try:
        with mock.patch.object(runtime_tripwires, "load", lambda *_args, **_kwargs: None):
            recorder.capture(
                rig,
                "tripwire-unreadable",
                post("/api/tripwire", request),
                "A store that cannot be read: 503, nothing saved, and the sentence says no stage "
                "condition is being checked.",
            )
        with mock.patch.object(runtime_tripwires, "save", lambda *_args, **_kwargs: False):
            recorder.capture(
                rig,
                "tripwire-unwritable",
                post("/api/tripwire", request),
                "A store that refuses the write: 503, nothing saved.",
            )
    finally:
        rig.close()


def focus_scenarios(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(scratch, "focus", with_focus=True)
    capability = {"X-Compass-Capability": CAPABILITY}
    try:
        recorder.capture(
            rig,
            "focus-focused",
            post("/api/focus", SESSION, **capability),
            "An observed terminal and an inert runner: the answer is one boolean, true. It "
            "says the command exited zero, not that a window came forward.",
        )
        recorder.capture(
            rig,
            "focus-throttled",
            post("/api/focus", SESSION, **capability),
            "A second press inside the floor is 429 and raises nothing.",
        )
        rig.focus_elapsed += 60
        recorder.capture(
            rig,
            "focus-declined",
            post("/api/focus", {**SESSION, "sid": "00000000"}, **capability),
            "A session this run never observed a terminal for answers focused:false, the same "
            "answer as a failed raise.",
        )
        recorder.capture(
            rig,
            "focus-forbidden-capability",
            post("/api/focus", SESSION, **{"X-Compass-Capability": "stale-capability"}),
            "A capability from a previous run is 403: reload for a new page.",
        )
        recorder.capture(
            rig,
            "focus-missing-capability",
            post("/api/focus", SESSION),
            "No capability header is 403 as well.",
        )
        recorder.capture(
            rig,
            "focus-too-large",
            {**post("/api/focus", **capability), "body": None, "body_padding_bytes": 1_025},
            "A body over the 1024-byte focus cap is refused 413.",
        )
    finally:
        rig.close()


def unsupported_record_scenario(recorder: Recorder, scratch: Scratch) -> None:
    rig = Rig(
        scratch,
        "record-unsupported",
        rows={
            "claude": [synthetic_row("pi", "s1", "alpha-app", title="Synthetic unsupported record")]
        },
    )
    try:
        recorder.capture(
            rig,
            "record-unsupported",
            get("/api/session-record", "project=alpha-app&session=pi:s1"),
            "An unsupported harness is not an empty record and establishes no start.",
        )
    finally:
        rig.close()


SCENARIO_SECTIONS: tuple[Callable[[Recorder, Scratch], None], ...] = (
    board_explanations_scenario,
    live_row_scenario,
    data_scenarios,
    session_states_scenario,
    terminal_project_scenario,
    task_preview_scenario,
    stream_scenarios,
    context_scenarios,
    unsupported_record_scenario,
    annotation_scenarios,
    action_scenarios,
    copy_and_direction_scenarios,
    reading_scenarios,
    adoption_scenarios,
    codex_hold_read_scenarios,
    codex_prompt_scenarios,
    stale_found_goal_scenario,
    drift_view_scenario,
    tripwire_scenarios,
    focus_scenarios,
)


@contextlib.contextmanager
def guarded() -> Iterator[None]:
    """Refuse every model launch and every subprocess for the length of a run."""

    def refuse_launch(*_args: Any, **_kwargs: Any) -> None:
        GUARD_COUNTS["model_launches"] += 1
        msg = "a fixture run tried to launch a model reading"
        raise AssertionError(msg)

    def refuse_spawn(*_args: Any, **_kwargs: Any) -> None:
        GUARD_COUNTS["subprocess_spawns"] += 1
        msg = "a fixture run tried to spawn a subprocess"
        raise AssertionError(msg)

    for key in GUARD_COUNTS:
        GUARD_COUNTS[key] = 0
    resolve_controls = runtime_claude_settings.resolve
    with (
        tempfile.TemporaryDirectory(prefix="compass-capacity-fixture-") as settings_root,
        mock.patch.object(
            runtime_claude_settings,
            "resolve",
            lambda model, **_: resolve_controls(
                model,
                environ={"HOME": "/synthetic/home", "USER": "fixture"},
                root=Path(settings_root),
                system="Linux",
            ),
        ),
        mock.patch.object(runtime_reading_jobs, "launch", refuse_launch),
        # A history bucket's lineage is random per store; a recorded focused context carries it,
        # so the run mints a fixed one and the bytes do not move between runs.
        mock.patch.object(
            runtime_semantic_history,
            "secrets",
            SimpleNamespace(token_hex=lambda nbytes: "5" * (2 * nbytes)),
        ),
        mock.patch.object(subprocess.Popen, "__init__", refuse_spawn),
        mock.patch.object(shutil, "which", lambda _name, **_kwargs: None),
    ):
        yield


def canonical(value: Any) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def manifest_of(scenarios: dict[str, dict[str, Any]], files: dict[str, bytes]) -> dict[str, Any]:
    rows = [
        {
            "name": name,
            "method": scenario["request"]["method"],
            "route": scenario["request"]["path"],
            "status": scenario["response"]["status"],
            "sha256": hashlib.sha256(files[f"{name}.json"]).hexdigest(),
        }
        for name, scenario in sorted(scenarios.items())
    ]
    return {
        "format": FORMAT,
        "placeholders": {
            ORIGIN: "http://127.0.0.1:<the listening port>; the port is ephemeral per run",
            CAPABILITY: "the focus capability the page was served with; a per-process secret",
        },
        "normalised": {
            "headers": "Date, Server and Connection are dropped; Content-Length is dropped "
            "from error pages",
            "error_page": "stdlib error pages are recorded by status, not by text, because "
            "their wording differs between Python releases",
            "reading_route": "the CLI lookup is pinned to a present binary, which is a machine "
            "fact; the destination is the route's own resolution against an empty environment "
            "and no settings files, which is the shipped default and names the vendor; "
            "capacity controls use the real resolver with a synthetic Linux account and empty "
            "settings root, independent of the host environment",
            "json_body": "bodies are re-serialised with sorted keys; the wire order is not kept",
        },
        "scenarios": rows,
        "unreachable": dict(sorted(UNREACHABLE.items())),
    }


def generate() -> dict[str, bytes]:
    """Every fixture file, by file name, regenerated from the live server."""
    recorder = Recorder()
    scratch = Scratch()
    try:
        with guarded():
            for section in SCENARIO_SECTIONS:
                section(recorder, scratch)
    finally:
        scratch.close()
    files = {f"{name}.json": canonical(scenario) for name, scenario in recorder.scenarios.items()}
    files["index.json"] = canonical(manifest_of(recorder.scenarios, files))
    return dict(sorted(files.items()))


def generate_terminal_goals() -> list[dict[str, Any]]:
    """Fresh Intent payloads; React records the expected text in terminalGoalParity.test.ts."""
    scratch = Scratch()
    cases: list[dict[str, Any]] = []
    try:
        with guarded():
            row = healthy_rows()["claude"][0]
            row["resume_id"] = row["sid"] + "-full"
            rig = Rig(scratch, "terminal-goal", rows={"claude": [row]})
            try:
                first_at, goal_at = NOW - 600, NOW - 100
                condition = "The placeholder parser handles every token type and its tests pass"
                transcript = [_transcript_entry("user", row["first_prompt"], first_at, 0)]
                rig.write_transcript(row["sid"], transcript)

                def save(body: dict[str, Any]) -> None:
                    answer = rig.send(
                        post(
                            "/api/annotate",
                            {**SESSION, "expected_resume_id": row["resume_id"], **body},
                        )
                    )
                    if answer["status"] != 200 or not answer["body"].get("persisted"):
                        msg = f"terminal goal fixture save failed: {answer}"
                        raise AssertionError(msg)

                def capture(name: str) -> None:
                    answer = rig.send(get("/api/session", "harness=claude&sid=" + row["sid"]))
                    if answer["status"] != 200:
                        msg = f"terminal goal fixture read failed: {answer}"
                        raise AssertionError(msg)
                    cases.append({"name": name, "payload": answer["body"]})

                save({"goal": "Ship the placeholder parser", "lines": ["The parser tests pass"]})
                capture("typed-with-outcomes")
                save({"goal": "", "expected_revision": 1})
                capture("empty-goal-with-prompt-draft")
                # The sentinel and printed answer were measured in
                # docs/captures/claude/goal-2.1.308-macos.jsonl; only the prose is synthetic.
                sentinel = _transcript_entry("attachment", "", goal_at, 1)
                del sentinel["message"]
                sentinel["attachment"] = {
                    "type": "goal_status",
                    "met": False,
                    "sentinel": True,
                    "condition": condition,
                }
                answer = _transcript_entry("system", "", goal_at, 2)
                del answer["message"]
                answer.update(
                    subtype="local_command",
                    commandRun={"command": "goal", "args": condition},
                    content=f"<local-command-stdout>Goal set: {condition}</local-command-stdout>",
                )
                rig.write_transcript(row["sid"], [*transcript, sentinel, answer])
                transcript_path = (
                    rig.dir / "projects" / "-work-alpha-app" / f"{row['sid']}-full.jsonl"
                )
                row["session_goal"] = session_goals.session_goal(
                    rig.config, rig.state, str(transcript_path)
                )
                rig.republish()
                capture("harness-goal-draft")
                save(
                    {
                        "adopt": "session-goal",
                        "expected_prompt": condition,
                        "expected_prompt_at": goal_at,
                        "expected_revision": 2,
                    }
                )
                capture("adopted-harness-goal")
                _sent_goal_cases(rig, row, save, capture)
            finally:
                rig.close()
    finally:
        scratch.close()
    return cases


def _sent_goal_cases(
    rig: Rig,
    row: dict[str, Any],
    save: Callable[[dict[str, Any]], None],
    capture: Callable[[str], None],
) -> None:
    """A session another session started (#1354), after the cases saved before it.

    The first prompt is that session's message: drafted and saved as sent by it, then read once
    the row no longer names the sender. The record shapes are in
    docs/captures/claude/peer-message-shapes-2.1.337-macos.jsonl.
    """
    row["session_goal"] = None
    row["first_prompt_sender"] = "boardwalk-47"
    rig.republish()
    save({"goal": "", "expected_revision": 3})
    capture("sent-prompt-draft")
    save(
        {
            "adopt": "sent-prompt",
            "expected_prompt": row["first_prompt"],
            "expected_prompt_at": row["first_prompt_at"],
            "expected_revision": 4,
        }
    )
    capture("adopted-sent-prompt")
    row["first_prompt_sender"] = None
    rig.republish()
    capture("adopted-sent-prompt-without-its-sender")


def _code_point_ranges(pattern: Any) -> list[list[int]]:
    """The BMP code points a compiled pattern matches as one character, as [first, last] runs."""
    runs: list[list[int]] = []
    for point in range(0x10000):
        if not pattern.fullmatch(chr(point)):
            continue
        if runs and runs[-1][1] == point - 1:
            runs[-1][1] = point
        else:
            runs.append([point, point])
    return runs


def vocabulary() -> dict[str, Any]:
    """What the Python producers and their React twins must each spell the same way.

    Every entry is read from the Python module that owns it, so a change there moves this file and
    `--check` says so. The React side is held to it by `frontend/src/api/vocabulary.test.ts`, which
    imports the React constants where they live and compares them, so a change on either side fails
    until the other follows. These replaced the Python tests that compared the retired page's
    source text with the same constants.
    """
    # The registry labels a harness; a titled alert and a popup body are composed in two layers.
    labels = ("Claude Code", "")
    wait_bodies = [
        {"project": "alpha/app", "state_detail": detail} for detail in ("", "Run the migration?")
    ]
    ask_details = [
        {"question": question, "project": project}
        for question, project in (
            ("Which branch?", "alpha/app"),
            ("Which branch?", ""),
        )
    ]
    return {
        "board_explanation_slots": list(runtime_board_explanations.SLOTS),
        "format": FORMAT,
        "assessmentKeys": list(reading_records.ASSESSMENT_KEYS),
        "criterionKeys": list(reading_records.CRITERION_KEYS),
        "leanTokens": list(reading_records.LEAN_TOKENS),
        "whyTokens": [
            token for token in reading_wording.WHY_TOKENS if token != reading_wording.WHY_STANDS
        ],
        "whyStands": reading_wording.WHY_STANDS,
        "goalVerdictKeys": list(goal_verdict.GOAL_VERDICT_KEYS),
        "goalVerdictChecks": list(goal_verdict.GOAL_VERDICT_CHECKS),
        "goalVerdictWhys": list(goal_verdict.GOAL_VERDICT_WHYS),
        "goalVerdictRemovalKeys": list(goal_verdict.GOAL_VERDICT_REMOVAL_KEYS),
        "goalVerdictRemovalWhys": list(goal_verdict.GOAL_VERDICT_REMOVAL_WHYS),
        "goalVerdictQuotedKeys": list(goal_verdict.GOAL_VERDICT_QUOTED_KEYS),
        "goalVerdictQuotedWhy": goal_verdict.GOAL_VERDICT_QUOTED,
        "goalVerdictQuotedMax": goal_verdict.MAX_QUOTED_SPANS,
        "ciBuckets": list(runtime_ci_read.BUCKETS),
        "ciSources": list(runtime_ci_read.SOURCES),
        "ciReadErrors": list(runtime_ci_read.ERRORS),
        "ciEntryResults": dict(runtime_ci_read._RESULT),  # noqa: SLF001 - the producer's own words
        "ciEntryWords": dict(runtime_ci_read._WORDS),  # noqa: SLF001
        "ciEntryWordsGitlab": dict(runtime_ci_read._WORDS_GITLAB),  # noqa: SLF001
        "ciEntrySource": runtime_ci_read.SOURCE_TEXT,
        "ciEntrySourceGitlab": runtime_ci_read.SOURCE_TEXT_GITLAB,
        "ciHeadMoved": runtime_ci_read.HEAD_MOVED_TEXT,
        "ciHeadMovedGitlab": runtime_ci_read.HEAD_MOVED_TEXT_GITLAB,
        "ciCaution": runtime_ci_read.CAUTION_TEXT,
        "workEvidenceByHarness": {
            harness: sorted(types)
            for harness, types in reading_records.WORK_EVIDENCE_BY_HARNESS.items()
        },
        "checkResultWords": dict(reading_records.CHECK_RESULT_WORDS),
        "checkNotRecorded": reading_records.CHECK_NOT_RECORDED,
        "commandResultWords": dict(reading_records.COMMAND_RESULT_WORDS),
        "commandNotRecorded": reading_records.COMMAND_NOT_RECORDED,
        "resultSubjects": sorted(reading_records.RESULT_SUBJECTS),
        "checkEarlierFailed": reading_records.CHECK_EARLIER_FAILED,
        "checkBeforeLastChange": reading_records.CHECK_BEFORE_LAST_CHANGE,
        "checkListedByReader": reading_records.CHECK_LISTED_BY_READER,
        "checkNotRecordedReasons": dict(tool_entries.CHECK_NOT_RECORDED_REASONS),
        "results": list(reading_wording.RESULTS),
        "longWithheld": {
            reason: reading_wording.WITHHELD[reason]
            for reason in reading_wording.LONG_WITHHELD_REASONS
        },
        "withheldReasons": list(reading_wording.WITHHELD),
        "promptSources": list(reading_records.PROMPT_SOURCES),
        "promptChosen": reading_records.PROMPT_CHOSEN,
        "sessionGoal": reading_records.SESSION_GOAL,
        "maxOutcomeLines": reading_records.MAX_OUTCOME_LINES,
        "turnStopHarnesses": list(reading_wording.TURN_STOP_HARNESSES),
        "recordedStopHarnesses": list(terminal_sessions._STOP_HARNESSES),  # noqa: SLF001
        "scopeTextMidFlightIdle": reading_wording.SCOPE_TEXT_MID_FLIGHT_IDLE,
        "correctionCapChars": runtime_copied_corrections.CORRECTION_CAP_CHARS,
        "levelReasons": list(runtime_levels.REASONS),
        "levelSources": {
            "live": runtime_levels.LIVE_SOURCE_LINE,
            "analysis": runtime_levels.ANALYSIS_SOURCE_LINE,
        },
        "annotationFields": sorted(annotation_view.published(None)),
        "cueWindowSeconds": annotation_words.CUE_WINDOW_SECONDS,
        "unsafeChars": {
            "pattern": patterns._UNSAFE_CHARS.pattern,  # noqa: SLF001 - the rule is the contract
            "codePoints": _code_point_ranges(patterns._UNSAFE_CHARS),  # noqa: SLF001
        },
        "titles": {
            "waiting": {label: runtime_notifications.waiting_title(label) for label in labels},
            "asking": {label: runtime_notifications.asking_title(label) for label in labels},
        },
        "waitBodies": [
            {**case, "body": runtime_board_rows._wait_popup_body(case)}  # noqa: SLF001
            for case in wait_bodies
        ],
        "askDetails": [
            {**case, "detail": runtime_notifications.ask_popup_detail(**case)}
            for case in ask_details
        ],
        # The closed copy of a failed check and the sizing bounds the page's projection admits.
        "checkFailure": {
            "reasons": sorted(runtime_analyze_diagnostics.CLI_FAILURE_REASONS),
            "sources": sorted(runtime_analyze_diagnostics._CLI_FAILURE_SOURCES),  # noqa: SLF001
            "returncodes": list(runtime_analyze_diagnostics.CLI_FAILURE_RETURNCODES),
            "statuses": list(runtime_analyze_diagnostics.CLI_FAILURE_STATUSES),
            "reportedMax": runtime_analyze_diagnostics._REPORTED_MAX,  # noqa: SLF001
            "sizingFloor": runtime_analyze_diagnostics.SIZING_FLOOR_BYTES,
            "sizingCeiling": runtime_analyze_diagnostics.SIZING_CEILING_BYTES,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if a committed file is stale")
    args = parser.parse_args()
    files = generate()
    present = {path.name: path.read_bytes() for path in FIXTURES.glob("*.json")}
    words = canonical(vocabulary())
    goals = generate_terminal_goals()
    recorded_goals = json.loads(TERMINAL_GOALS.read_bytes()) if TERMINAL_GOALS.is_file() else []
    goal_inputs = [{"name": case["name"], "payload": case["payload"]} for case in recorded_goals]
    if args.check:
        stale = sorted(
            {name for name in files if present.get(name) != files[name]}
            | (present.keys() - files.keys())
        )
        if not VOCABULARY.is_file() or VOCABULARY.read_bytes() != words:
            stale.append(str(VOCABULARY.relative_to(REPO)))
        if goal_inputs != goals:
            stale.append(str(TERMINAL_GOALS.relative_to(REPO)))
        for name in stale:
            print(f"stale: {name}", file=sys.stderr)
        return 1 if stale else 0
    expected = {case["name"]: case.get("expected") for case in recorded_goals}
    for case in goals:
        case["expected"] = expected.get(case["name"])
    TERMINAL_GOALS.write_text(
        json.dumps(goals, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    VOCABULARY.write_bytes(words)
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name in present.keys() - files.keys():
        (FIXTURES / name).unlink()
    for name, body in files.items():
        (FIXTURES / name).write_bytes(body)
    print(f"wrote {len(files)} files to {FIXTURES.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
