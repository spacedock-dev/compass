from __future__ import annotations

import ast
import contextlib
import copy
import dataclasses
import email.message
import errno
import http.client
import http.server
import io
import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast
from unittest import mock
from urllib.parse import urlencode, urlparse

from compass_runtime import (
    aggregate,
    analyze_diagnostics,
    annotation_discard,
    annotation_file,
    annotation_locks,
    annotation_readings,
    annotation_records,
    annotation_view,
    annotation_words,
    claude_settings,
    cli,
    codex_reading,
    codex_transcripts,
    departures,
    focused_context,
    harness_registry,
    http_api,
    http_press,
    http_readings,
    http_server,
    http_settings,
    lane_permission,
    lifecycle,
    live_monitor,
    model_runners,
    notifications,
    outline_streams,
    press_checks,
    reading_policy,
    reading_prompt,
    reading_records,
    reading_slot,
    reading_wording,
    semantic_history,
    session_goals,
    session_outline,
    session_source,
    session_summary,
    store_coverage,
    summary_jobs,
    summary_store,
    terminal_client,
    terminal_drift,
    terminal_goal,
    terminal_sessions,
    tool_entries,
    transcript_lookup,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import asks as runtime_asks
from compass_runtime import ci_read as runtime_ci_read
from compass_runtime import config as runtime_config
from compass_runtime import git_status as runtime_git_status
from compass_runtime import io as runtime_io
from compass_runtime import observation as observation_module
from compass_runtime import project_context as runtime_project_context
from compass_runtime import reading as runtime_reading
from compass_runtime import reading_jobs as runtime_reading_jobs
from compass_runtime import reading_route as runtime_reading_route
from compass_runtime import sessions as runtime_sessions
from compass_runtime import settings as runtime_settings
from compass_runtime import state as runtime_state
from compass_runtime import supervise as runtime_supervise
from compass_runtime.board_explanations import expand
from compass_runtime.collectors import codex
from compass_runtime.config import COMPASS_HOME_ENV
from compass_runtime.state import build_runtime_state
from compass_runtime.web import page as frontend_page

from . import fixtures, test_history
from . import test_codex as codex_fixture
from .support import (
    PAGE_BYTES,
    SERVER_STARTED,
    STORE_KEYS,
    RuntimeTestCase,
    build_app,
    collect,
    collect_json,
    config_patch,
    handler_helpers_naming,
    handler_methods,
    make_config,
    make_runtime,
    make_server,
    poll_fast,
    serve_until_closed,
    short_circuit_native_notifications,
    state_of,
    store_patch,
    without_focus_meta,
)
from .test_ci_read import GOAL_URL, StubGh
from .test_claude_checks import Transcript
from .test_session_summary import Replies
from .test_summary_jobs import wait_job
from .test_terminal_sessions import PAYLOAD

# Every wait here is for something that happens at once on an idle runner, so a busy runner
# is slower and never red. A fake's hold outlasts the test's own wait, so a step that blocks
# fails that wait instead of slipping through when the hold gives up.
WAIT_SEC = 30.0
HOLD_SEC = 2 * WAIT_SEC


def _headers(fields: dict[str, str]) -> email.message.Message:
    """A header block as the server parses one: a message, never a plain dict."""
    message = email.message.Message()
    _replace_headers(message, fields)
    return message


def _replace_headers(message: email.message.Message, fields: dict[str, str]) -> None:
    for name, value in fields.items():
        del message[name]
        message[name] = value


def _application(os_name: str) -> Any:
    """An application whose config claims `os_name`, whatever the host is.

    The port-sharing tests below turn on a config that *disagrees* with the
    host, which is the only way to tell a config read from an ambient one.
    """
    config, state = make_runtime(os_name=os_name)
    return aggregate.Application(
        config,
        state,
        (),
        native_notifier=lambda _platform: "",
        popup_notifier=lambda _title, _message: None,
        diagnostic_sink=lambda _line: None,
    )


class CompassServerTest(RuntimeTestCase):
    def test_notify_endpoint_accepts_valid_non_object_and_deep_json(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        bodies = [
            json.dumps({"session_id": "12345678", "message": "before\u0000after"}).encode(),
            b"[1,2,3]",
            b"null",
            b'"text"',
            (b"[" * 1200) + b"0" + (b"]" * 1200),
        ]
        try:
            with mock.patch.object(notifications, "notify_mac") as notify:
                for body in bodies:
                    conn = http.client.HTTPConnection(
                        "127.0.0.1", httpd.server_port, timeout=WAIT_SEC
                    )
                    conn.request(
                        "POST",
                        "/api/notify",
                        body=body,
                        headers={"Content-Type": "application/json"},
                    )
                    response = conn.getresponse()
                    self.assertEqual(200, response.status)
                    self.assertEqual(b'{"ok":true}', response.read())
                    conn.close()
            self.assertNotIn("\x00", notify.call_args.args[1])
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_cross_site_fetch_metadata_is_rejected(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            conn.request("GET", "/api/data", headers={"Sec-Fetch-Site": "cross-site"})
            response = conn.getresponse()
            self.assertEqual(403, response.status)
            response.read()
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_cross_site_request_boundary(self) -> None:
        # Chrome labels *any* navigation whose initiator was another origin
        # "cross-site" — including a user clicking a link to the dashboard.
        # Rejecting those returned 403 for an ordinary way to open the page
        # (found by loading it in a real browser). Serving a top-level
        # document navigation is safe: the initiator cannot read a
        # cross-origin document. Everything that *can* read stays blocked.
        navigation = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        cases = [
            # (method, path, headers, expected status, why)
            ("GET", "/", {"Sec-Fetch-Site": "cross-site", **navigation}, 200, "link to page"),
            (
                "GET",
                "/api/data",
                {"Sec-Fetch-Site": "cross-site", **navigation},
                200,
                "link to api",
            ),
            ("GET", "/", {"Sec-Fetch-Site": "none", **navigation}, 200, "typed/bookmarked"),
            ("GET", "/api/data", {"Sec-Fetch-Site": "same-origin"}, 200, "the page's own poll"),
            # Readable by the initiator — must stay blocked.
            (
                "GET",
                "/api/data",
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "cors",
                    "Sec-Fetch-Dest": "empty",
                },
                403,
                "cross-site fetch",
            ),
            (
                "GET",
                "/",
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "iframe",
                },
                403,
                "framed by another site",
            ),
            # Served, and that is the hole the `frame-ancestors` header covers
            # rather than this gate: every port on this machine is the *same
            # site*, so a page on another local port frames the board with a
            # `same-site` label that never reaches the cross-site branch, and a
            # frame navigation carries no `Origin` for the check below it. The
            # request is answered; the browser is what refuses to render it.
            (
                "GET",
                "/",
                {
                    "Sec-Fetch-Site": "same-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "iframe",
                },
                200,
                "framed from another local port",
            ),
            # The two routes that hold a socket open refuse the same framed
            # request `/` above is answered on, and the resource being defended
            # is the BROWSER's connection pool rather than this server's budget.
            # Measured 2026-09-07 in Chrome: eight frames on `/api/stream` took
            # six sockets, not eight, because a browser caps HTTP/1.1
            # connections per origin at six -- so the eight-slot stream budget
            # was never drained and a seventh client still got a 200. What those
            # six frames did drain was Chrome's own pool, and the real board then
            # would not load at all until they were removed.
            (
                "GET",
                "/api/stream",
                {
                    "Sec-Fetch-Site": "same-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "iframe",
                },
                403,
                "a frame may not hold a stream socket",
            ),
            (
                "GET",
                "/api/ask/nothing-here",
                {
                    "Sec-Fetch-Site": "same-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "iframe",
                },
                403,
                "a frame may not hold the ask long poll",
            ),
            (
                "GET",
                "/api/data",
                {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example", **navigation},
                403,
                "cross-origin Origin header",
            ),
            # A cross-site form submission is also a "navigation", so POST
            # must never take the relaxed path.
            (
                "POST",
                "/api/notify",
                {"Sec-Fetch-Site": "cross-site", **navigation},
                403,
                "cross-site form POST",
            ),
            ("GET", "/", {"Host": "evil.example"}, 403, "DNS rebinding"),
        ]
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            for method, path, headers, expected, why in cases:
                with self.subTest(why=why):
                    conn = http.client.HTTPConnection(
                        "127.0.0.1", httpd.server_port, timeout=WAIT_SEC
                    )
                    body = b'{"session_id":"x"}' if method == "POST" else None
                    conn.request(method, path, body=body, headers=headers)
                    response = conn.getresponse()
                    self.assertEqual(expected, response.status)
                    response.read()
                    conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_every_sent_response_forbids_being_framed(self) -> None:
        # The request gate cannot close this: the case above is answered 200,
        # and the served document carries the focus capability, so a framed
        # board is one lured click from raising a terminal. The header is the
        # whole defense, and it has to be a header — CSP ignores
        # `frame-ancestors` delivered in a `<meta http-equiv>`, and no version
        # of `X-Frame-Options` was ever honoured in one.
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            # A POST among them, and that is the case this loop was missing.
            # The header is unconditional today, but wrapping the `send_header`
            # in `if self.command == "GET":` was applied in a scratch copy and
            # the whole suite stayed green while every POST reply -- answer,
            # notify, ask, focus, events, shutdown -- lost it over the socket.
            for method, path, body in (
                ("GET", "/", None),
                ("GET", "/api/data", None),
                ("POST", "/api/notify", b"{}"),
            ):
                with self.subTest(path=path, method=method):
                    conn = http.client.HTTPConnection(
                        "127.0.0.1", httpd.server_port, timeout=WAIT_SEC
                    )
                    conn.request(method, path, body=body, headers={"Sec-Fetch-Site": "same-origin"})
                    response = conn.getresponse()
                    self.assertEqual(200, response.status)
                    self.assertEqual(
                        "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
                        response.getheader("Content-Security-Policy"),
                    )
                    response.read()
                    conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_collect_json_single_flights_concurrent_cold_requests(self) -> None:
        calls: list[tuple[float, bool]] = []
        calls_lock = threading.Lock()

        # Read the window off the application under test, so a collect_json that
        # ignored its window argument is visible here rather than silent.
        def fake_collect(app: aggregate.Application, *, show_all: bool) -> dict[str, Any]:
            with calls_lock:
                calls.append((app.config.window_hours, show_all))
            time.sleep(0.02)
            return {"window_hours": app.config.window_hours, "show_all": show_all}

        # A memo window no runner can outlast: a request reaching the pool after the
        # shipped 2.5 s would collect again and read as a second flight.
        with (
            mock.patch.object(aggregate.Application, "collect", fake_collect),
            config_patch(collect_memo_sec=3600.0),
        ):
            with ThreadPoolExecutor(max_workers=12) as pool:
                bodies = list(pool.map(lambda _: collect_json(24, False), range(24)))
            alternate = collect_json(24, True)

        self.assertEqual(1, calls.count((24, False)))
        self.assertEqual(1, calls.count((24, True)))
        self.assertEqual(1, len(set(bodies)))
        self.assertNotEqual(bodies[0], alternate)
        # Both variants are published, separately, into the runtime's snapshot.
        snap = state_of().snapshot
        self.assertIsNotNone(snap.current((24, False)))
        self.assertIsNotNone(snap.current((24, True)))

    @staticmethod
    def _get_headers(port: int, path: str) -> tuple[int, email.message.Message, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_api_data_names_the_revision_it_served(self) -> None:
        """A client cannot hold a cursor it cannot see.

        The revision rides in a header, not the body, so the documented JSON
        contract and every curl caller are untouched.
        """
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            port = httpd.server_port
            _code, headers, body = self._get_headers(port, "/api/data")
            first = headers["X-Compass-Revision"]
            self.assertRegex(first, r"^\d+\.\d+$")
            # The body still parses and still carries its documented keys.
            payload = json.loads(body)
            self.assertIn("sessions", payload)
            self.assertIn("generated", payload)
            # A warm re-read serves the same revision.
            _code, headers, _body = self._get_headers(port, "/api/data")
            self.assertEqual(first, headers["X-Compass-Revision"])
            # A stale read mints a higher counter against the same start stamp.
            state_of().snapshot.clear()
            _code, headers, _body = self._get_headers(port, "/api/data")
            second = headers["X-Compass-Revision"]
            self.assertEqual(first.split(".")[0], second.split(".")[0])
            self.assertGreater(int(second.split(".")[1]), int(first.split(".")[1]))
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_only_api_data_carries_a_revision(self) -> None:
        """A page load or a liveness probe must not look like a cursor."""
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            for path in ("/", "/api/health"):
                with self.subTest(path=path):
                    _code, headers, _body = self._get_headers(httpd.server_port, path)
                    self.assertIsNone(headers.get("X-Compass-Revision"))
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_a_requested_window_reaches_the_collection_and_its_memo_key(self) -> None:
        # The window is a request-time argument: /api/data must collect and
        # report the window it was asked for, not the configured default.
        # Mutation-checked: dropping build_app()'s window override, so every
        # request silently used the configured window, passed the suite.
        with mock.patch.object(harness_registry, "default_harnesses", lambda **_kw: ()):
            requested = json.loads(collect_json(6, False))
            default = json.loads(collect_json(24, False))

            self.assertEqual(6, requested["window_hours"])
            self.assertEqual(24, default["window_hours"])
            snap = state_of().snapshot
            self.assertIsNotNone(snap.current((6, False)))
            self.assertIsNotNone(snap.current((24, False)))

    def test_collector_failure_is_exposed_in_harness_status(self) -> None:
        def fail(*_args: object) -> list[dict[str, Any]]:
            raise RuntimeError("broken store")

        harnesses = (
            harness_registry.HarnessSpec("test", "Test", lambda _config, _state: True, fail),
        )
        with (
            mock.patch.object(harness_registry, "default_harnesses", lambda **_kw: harnesses),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = collect(24, False)

        self.assertTrue(result["harnesses"][0]["discovered"])
        self.assertEqual("RuntimeError: broken store", result["harnesses"][0]["error"])

    def test_health_reports_identity_without_scanning_any_store(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            # The readiness wait and --status poll this in a loop. If it ever
            # reaches collect(), a liveness check costs a full multi-harness
            # filesystem scan.
            with mock.patch.object(aggregate.Application, "collect") as collect:
                conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
                conn.request("GET", "/api/health")
                response = conn.getresponse()
                status = response.status
                payload = json.loads(response.read())
                conn.close()
            collect.assert_not_called()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)
        self.assertEqual(200, status)
        self.assertTrue(payload["ok"])
        self.assertEqual(os.getpid(), payload["pid"])
        self.assertEqual(httpd.server_port, payload["port"])
        self.assertIsInstance(payload["started"], (int, float))

    def test_health_is_refused_from_a_non_local_host_header(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            conn.putrequest("GET", "/api/health", skip_host=True)
            conn.putheader("Host", "evil.example")
            conn.endheaders()
            response = conn.getresponse()
            self.assertEqual(403, response.status)
            response.read()
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


class SessionListRouteTest(RuntimeTestCase):
    @contextlib.contextmanager
    def serving(self, payload: dict[str, Any]) -> Any:
        httpd = make_server()
        with mock.patch.object(httpd.application, "collect", return_value=payload) as collect_board:
            thread = serve_until_closed(httpd)
            try:
                yield httpd, collect_board
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=5)

    @staticmethod
    def get(port: int, path: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            connection.request("GET", path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_a_person_downloads_the_list_without_history_or_unused_row_fields(self) -> None:
        payload = {
            **PAYLOAD,
            "sessions": [PAYLOAD["sessions"][i % 13] for i in range(3751)],
            "history": {"pad": "x" * (terminal_client.DATA_CAP_BYTES + 1)},
        }
        before = json.dumps(payload).encode()
        with self.serving(payload) as (httpd, collect_board):
            # Serialization must not depend on the gap between these requests.
            # Snapshot expiry has its own advancing-clock test in test_snapshot.
            httpd.application.clock = lambda: 1000.0
            with mock.patch.object(httpd.application, "request_usage_fetch") as fetch:
                status, body = self.get(httpd.server_port, "/api/sessions?usage=1&all=1")
                fetch.assert_not_called()
            self.assertEqual(200, status, body[:200])
            self.assertEqual(terminal_sessions.list_payload(payload), json.loads(body))
            self.assertNotIn("history", json.loads(body))
            self.assertNotIn("tokens", json.loads(body)["sessions"][0])
            self.assertLess(len(body), terminal_client.DATA_CAP_BYTES)
            self.assertEqual(
                expand(payload), expand(json.loads(self.get(httpd.server_port, "/api/data")[1]))
            )
            collect_board.assert_called_once_with(show_all=False)
        self.assertEqual(before, json.dumps(payload).encode())

    def test_a_persons_list_reuses_the_page_snapshot_and_sees_its_invalidation(self) -> None:
        payload = {
            "sessions": [{"harness": "claude", "sid": "s1", "project": "alpha", "title": "Before"}]
        }
        with config_patch(collect_memo_sec=3600.0), self.serving(payload) as (httpd, collect_board):
            self.get(httpd.server_port, "/api/data")
            status, body = self.get(httpd.server_port, "/api/sessions")
            self.assertEqual(200, status)
            self.assertEqual("Before", json.loads(body)["sessions"][0]["title"])
            collect_board.assert_called_once_with(show_all=False)
            collect_board.return_value = {
                "sessions": [{**payload["sessions"][0], "title": "After"}]
            }
            httpd.application.snapshot.clear()
            status, body = self.get(httpd.server_port, "/api/sessions")
            self.assertEqual(200, status)
            self.assertEqual("After", json.loads(body)["sessions"][0]["title"])
            self.assertEqual(2, collect_board.call_count)

    def test_a_persons_list_refuses_navigation_and_nonlocal_callers(self) -> None:
        with self.serving({"sessions": []}) as (httpd, collect_board):
            for headers in (
                {"Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"},
                {"Sec-Fetch-Site": "cross-site"},
                {"Host": "evil.example"},
                {"Origin": "https://evil.example"},
            ):
                with self.subTest(headers=headers):
                    status, _ = self.get(httpd.server_port, "/api/sessions", headers)
                    self.assertEqual(403, status)
            collect_board.assert_not_called()

    def test_a_persons_server_only_words_never_leave_the_list(self) -> None:
        payload = {
            "sessions": [
                {
                    "harness": "claude",
                    "sid": "s1",
                    "project": "alpha",
                    "annotation_assessment": {
                        "nested": [{"reader_words": "private", "agent_words": "private"}]
                    },
                }
            ]
        }
        with self.serving(payload) as (httpd, _):
            status, body = self.get(httpd.server_port, "/api/sessions")
        self.assertEqual(200, status)
        self.assertEqual({"nested": [{}]}, json.loads(body)["sessions"][0]["annotation_assessment"])
        self.assertNotIn(b"private", body)


class OverlayLedgerEndpointTest(RuntimeTestCase):
    """`/api/overlays`: the reducer's inputs, for a row `/api/data` cannot explain."""

    @staticmethod
    @contextlib.contextmanager
    def _serving(observation: Any) -> Any:
        httpd = make_server(observation=observation)
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    @staticmethod
    def _get(port: int, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", "/api/overlays", headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_the_ledger_is_served_as_json(self) -> None:
        coordinator = observation_module.Observation(
            _application(os.name), diagnostic_sink=lambda _message: None
        )
        coordinator.submit(
            "claude",
            {
                "v": 1,
                "event": "input_requested",
                "session_id": "abcdef12-3456-7890-abcd-ef1234567890",
            },
        )
        with self._serving(coordinator) as port:
            code, body = self._get(port)
        self.assertEqual(200, code)
        report = json.loads(body)
        self.assertEqual(["needs_input"], [row["kind"] for row in report["overlays"]])
        self.assertEqual("abcdef12", report["overlays"][0]["sid"])

    def test_recorded_disputes_are_served_beside_the_ledger(self) -> None:
        # One request, not two: a dispute is read against the ledger that
        # produced it, and two requests would be two instants.
        coordinator = observation_module.Observation(
            _application(os.name), diagnostic_sink=lambda _message: None
        )
        state = state_of()
        state.dispute_total = 3
        state.disputes.append({"sid": "abcdef12", "collector_state": "needs_input"})
        with self._serving(coordinator) as port:
            code, body = self._get(port)
        self.assertEqual(200, code)
        report = json.loads(body)
        self.assertEqual(3, report["dispute_total"], "the total outlives the ring")
        self.assertEqual(["abcdef12"], [row["sid"] for row in report["disputes"]])
        self.assertIn("overlays", report, "the ledger still rides in the same response")

    def test_no_coordinator_answers_503_rather_than_404(self) -> None:
        # Under `--no-events` the route exists and the ledger does not. A 404
        # would read as a build too old to have the route, which is the wrong
        # thing to conclude while debugging a missing overlay.
        with self._serving(None) as port:
            code, _body = self._get(port)
        self.assertEqual(503, code)

    def test_a_cross_site_navigation_is_refused_unlike_api_data(self) -> None:
        # `do_GET` relaxes its check so a link to the dashboard works. Nothing
        # renders this route, so the relaxation has no reason to reach it.
        with self._serving(None) as port:
            code, _body = self._get(
                port,
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            )
        self.assertEqual(403, code)


class UsageReceiptOptOutTest(RuntimeTestCase):
    """POST /api/usage honours the server-side usage opt-out.

    `test_quota.PushedReceiptOptOutTest` covers the gate itself. This covers the
    wiring, which is the half a refactor drops without any unit test noticing:
    the handler has to hand its application's config to the shaping call.
    """

    def _post(self, port: int, body: bytes) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request(
                "POST", "/api/usage", body=body, headers={"Content-Type": "application/json"}
            )
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_pushed_quota_is_discarded_when_usage_is_disabled(self) -> None:
        config, state = make_runtime(usage_fetch_enabled=False)
        application = cli.build_application(config, state, clock=time.time)
        httpd = make_server(application=application)
        thread = serve_until_closed(httpd)
        try:
            status, body = self._post(
                httpd.server_port,
                json.dumps({"quota": {"gemini-5h": {"remaining_fraction": 0.3}}}).encode(),
            )
        finally:
            httpd.shutdown()
            thread.join(timeout=5)
        # 200 on purpose: a status-line command must never see an error.
        self.assertEqual(200, status)
        self.assertEqual(b'{"ok":true,"usage":0}', body)
        self.assertEqual([], state.usage_receipts["antigravity"]["entries"])


class DismissEndpointTest(RuntimeTestCase):
    """The reveal routes over a real socket, and the writes beside them.

    `POST /api/dismiss` with `GET /api/cleared`, and `GET /api/annotations`,
    which is the annotation store's reveal and is here rather than beside
    `/api/annotate` because it is the same shape of route as `/api/cleared`:
    strictly same-origin, 503 behind its own switch, and serving a store rather
    than the live board. The class keeps its name because renaming it moves
    every reference for no behavioural gain.

    `test_dismissals` covers the store and the subtraction. This covers the
    wiring, which is the half that breaks silently: the request has to reach the
    store this application's config names, and the published bodies have to be
    dropped or the next GET serves the row for another two and a half seconds.
    """

    def _runtime(self, **changes: Any) -> Any:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        return make_runtime(
            claude_ids=("abcd1234-full",), state_home=home, state_dir=Path(home), **changes
        )

    @contextlib.contextmanager
    def _serving(self, application: Any) -> Any:
        httpd = make_server(application=application)
        thread = serve_until_closed(httpd)
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    @staticmethod
    def _post(port: int, body: bytes, *, declared: str | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            if declared is None:
                conn.request(
                    "POST", "/api/dismiss", body=body, headers={"Content-Type": "text/plain"}
                )
            else:
                conn.putrequest("POST", "/api/dismiss")
                conn.putheader("Content-Length", declared)
                conn.endheaders()
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    @staticmethod
    def _get(port: int, path: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", path, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_a_mark_reaches_the_store_and_the_next_read_reflects_it(self) -> None:
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=time.time)
        with self._serving(application) as port:
            # Warm the published body first: without `snapshot.clear()` in the
            # handler, this is exactly the response the GET below would reuse.
            first, _ = self._get(port, "/api/data")
            status, body = self._post(
                port, json.dumps({"harness": "claude", "sid": "abcd1234"}).encode()
            )
            listed_status, listed = self._get(port, "/api/cleared")
        self.assertEqual((200, 200, 200), (first, status, listed_status))
        answer = json.loads(body)
        self.assertIs(True, answer["persisted"])
        self.assertNotIn("cleared", answer)
        self.assertEqual(
            [{"harness": "claude", "sid": "abcd1234"}],
            [{k: v for k, v in row.items() if k != "at"} for row in json.loads(listed)["cleared"]],
        )
        self.assertIsNone(
            state.snapshot.current((config.window_hours, False)),
            "the published body survived the dismissal and would be served again",
        )

    def test_an_oversized_declared_length_is_refused_before_any_read(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _body = self._post(port, b"", declared="200000")
        self.assertEqual(413, status)

    def test_a_body_that_names_nothing_is_a_no_op(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for body in (b"[]", b"not json", b"{}", b'{"harness": "claude"}'):
                with self.subTest(body=body):
                    status, answer = self._post(port, body)
                    self.assertEqual(200, status)
                    self.assertNotIn("cleared", json.loads(answer))

    def test_an_unmatchable_key_returns_persisted_false_and_does_not_persist(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, body = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "12345678-1234-1234-1234-123456789abc",
                    }
                ).encode(),
            )
            listed_status, listed = self._get(port, "/api/cleared")
        self.assertEqual(200, status)
        self.assertEqual(200, listed_status)
        answer = json.loads(body)
        self.assertIs(False, answer["persisted"])
        self.assertNotIn("cleared", answer)
        self.assertEqual([], json.loads(listed)["cleared"])

    def test_the_rollback_switch_answers_503_on_both_routes(self) -> None:
        # 503, not 404: under `--no-dismiss` the route exists and the store does
        # not, and a 404 would read as a build too old to have the feature.
        config, state = self._runtime(dismissals_enabled=False)
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            post_status, _ = self._post(port, b'{"harness":"claude","sid":"abcd1234"}')
            get_status, _ = self._get(port, "/api/cleared")
        self.assertEqual((503, 503), (post_status, get_status))

    def test_intent_revision_identifies_the_captured_reveal_rows(self) -> None:
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=lambda: 1_800_000_000.0)
        application.harnesses = ()
        annotation_store.annotate(config, state, "pi", "departed", goal="Before discard")
        baseline = application.collect(show_all=False)
        original = departures.published

        def discard_after_capture(*args: Any, **kwargs: Any) -> Any:
            annotation_discard.clear(config, state, "pi", "departed")
            return original(*args, **kwargs)

        with self._serving(application) as port:
            with mock.patch.object(departures, "published", side_effect=discard_after_capture):
                status, body = self._get(port, "/api/annotations")
            next_status, next_body = self._get(port, "/api/annotations")
        self.assertEqual((200, 200), (status, next_status))
        captured, current = json.loads(body), json.loads(next_body)
        self.assertIn("intent_revision", captured)
        self.assertEqual(baseline["intent_revision"], captured["intent_revision"])
        self.assertEqual("Before discard", captured["annotations"][0]["goal"])
        self.assertEqual("", current["annotations"][0]["goal"])
        self.assertNotEqual(captured["intent_revision"], current["intent_revision"])
        self.assertEqual(
            application.collect(show_all=False)["intent_revision"], current["intent_revision"]
        )

    def test_the_annotation_reveal_serves_the_store_including_departed_sessions(self) -> None:
        """`GET /api/annotations`, the Intent log's source.

        The store's rows and only the store's: session history keeps a copy of
        the same two fields for fourteen days, and serving the log from there
        would republish words a reader withdrew, because `clear` removes the
        entry while a history observation is never retro-deleted.
        """
        config, state = self._runtime()
        annotation_store.annotate(config, state, "pi", "departed", goal="Prove it landed")
        annotation_store.annotate(config, state, "claude", "abcd1234", goal="Ship the cockpit")
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, body = self._get(port, "/api/annotations")

        self.assertEqual(200, status)
        rows = json.loads(body)["annotations"]
        by_key = {f"{row['harness']}:{row['sid']}": row for row in rows}
        # Neither session is on the board in this runtime; both are served,
        # which is the whole point of the surface.
        self.assertEqual({"pi:departed", "claude:abcd1234"}, set(by_key))
        self.assertEqual("Prove it landed", by_key["pi:departed"]["goal"])
        # The published shape, so the page's existing revision helper reads it
        # without a second wording of the same fact.
        self.assertEqual(1, by_key["pi:departed"]["revision"])
        self.assertEqual(1, by_key["pi:departed"]["revision_count"])

    def test_the_reader_sees_no_prefix_warning_for_a_goal_bound_to_its_transcript(self) -> None:
        config, state = self._runtime()
        annotation_store.annotate(config, state, "claude", "abcd1234", goal="Short id")
        annotation_store.annotate(config, state, "codex", "a-much-longer-identity", goal="Whole id")
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, body = self._get(port, "/api/annotations")

        self.assertEqual(200, status)
        by_sid = {row["sid"]: row for row in json.loads(body)["annotations"]}
        self.assertEqual("", by_sid["abcd1234"]["binding_why"])
        # And not on an identity long enough to be whole, or the caveat is
        # noise on every row and stops being read.
        self.assertEqual("", by_sid["a-much-longer-identity"]["binding_why"])

    def test_the_reveal_carries_what_was_raised_against_each_row(self) -> None:
        """DRC-4514. The one surface a retained assessment survives on.

        Departures ride the same request as the words rather than the polled
        payload, because the payload only holds sessions still on the board and
        the rows this route exists for have left it. It also keeps a row and its
        raises consistent with each other: they are read in one pass.
        """
        config, state = self._runtime()
        annotation_store.annotate(config, state, "pi", "departed", goal="Prove it landed")
        annotation_store.annotate(config, state, "claude", "abcd1234", goal="Ship the cockpit")
        departures.record(
            config,
            [
                {
                    "harness": "pi",
                    "sid": "departed",
                    "at": 1_000.0,
                    "constraint": "TYPED GOAL",
                    "clause": "Prove it landed",
                    "reading": "The work moved to the installer.",
                    "evidence": "turn transcript",
                    "revision": 1,
                    "cutoff": 1_000.0,
                    "cutoff_text": "",
                    "withdrawn": False,
                }
            ],
        )
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, body = self._get(port, "/api/annotations")

        self.assertEqual(200, status)
        by_key = {f"{r['harness']}:{r['sid']}": r for r in json.loads(body)["annotations"]}
        raised = by_key["pi:departed"]
        self.assertEqual(1, len(raised["departures"]))
        self.assertEqual("TYPED GOAL", raised["departures"][0]["constraint"])
        # A raise carries no absence sentence beside it.
        self.assertEqual("", raised["departure_why"])
        # And a session the lane never reached says that, rather than reading
        # as one that was checked and found clean.
        quiet = by_key["claude:abcd1234"]
        self.assertEqual([], quiet["departures"])
        self.assertEqual(departures.NEVER_CHECKED, quiet["departure_why"])

    def test_the_reveal_will_not_say_a_blanked_entry_was_checked_against_words(self) -> None:
        """DRC-4560. The route holds an entry for every row, so a hard-coded
        True here would look right and keep the defect.

        The entry standing with nothing typed in it is what the board's `clear`
        plus the save after it leaves behind, and the Intent log is a surface
        that outlives the session, so the wrong sentence outlives it too.
        """
        config, state = self._runtime()
        annotation_store.annotate(config, state, "pi", "blanked", goal="Prove it landed")
        annotation_store.annotate(config, state, "pi", "blanked", goal="")
        departures.record(
            config,
            [
                {
                    "harness": "pi",
                    "sid": "blanked",
                    "at": 1_000.0,
                    "constraint": "",
                    "clause": "",
                    "reading": "",
                    "evidence": "",
                    "revision": 1,
                    "cutoff": 1_000.0,
                    "cutoff_text": "",
                    "withdrawn": False,
                }
            ],
        )
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, body = self._get(port, "/api/annotations")

        self.assertEqual(200, status)
        row = json.loads(body)["annotations"][0]
        self.assertEqual(departures.NEVER_CHECKED, row["departure_why"])
        self.assertNotEqual(departures.NOTHING_DEPARTED, row["departure_why"])

    def test_the_reveal_never_serves_a_raise_under_the_never_checked_sentence(self) -> None:
        """DRC-4560. Both halves of the row are derived here, so they can disagree.

        The route serves `departures` and `departure_why` from one store read,
        and the page prints the second directly under the first. The blank save
        leaves the entry standing with nothing in it while the raise made
        against the earlier revision stays, so the sentence claiming nothing
        was read here would go out over the wire beside the quotation of what
        was read.
        """
        config, state = self._runtime()
        annotation_store.annotate(
            config, state, "pi", "blanked", goal="do not change the board while capturing"
        )
        annotation_store.annotate(config, state, "pi", "blanked", goal="")
        departures.record(
            config,
            [
                {
                    "harness": "pi",
                    "sid": "blanked",
                    "at": 1_000.0,
                    "constraint": "TYPED GOAL",
                    "clause": "do not change the board while capturing",
                    "reading": "Two turns edited the running board between captures.",
                    "evidence": "turn transcript",
                    "revision": 1,
                    "cutoff": 1_000.0,
                    "cutoff_text": "",
                    "withdrawn": False,
                }
            ],
        )
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, body = self._get(port, "/api/annotations")

        self.assertEqual(200, status)
        row = json.loads(body)["annotations"][0]
        self.assertEqual(1, len(row["departures"]))
        self.assertEqual("", row["departure_why"])

    def test_a_withdrawn_annotation_leaves_the_reveal(self) -> None:
        """The WORDS leave; a text-free record of the act stays (DRC-4565).

        The route used to serve nothing at all here, which is what made a
        discard erase the session from the one surface built to outlive it.
        What it serves now is a row carrying no goal, no expected output and
        no reading -- and saying so in sentences a session nobody typed
        against would never get.
        """
        config, state = self._runtime()
        annotation_store.annotate(config, state, "pi", "s1", goal="withdraw me")
        annotation_discard.clear(config, state, "pi", "s1")
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, body = self._get(port, "/api/annotations")

        self.assertEqual(200, status)
        rows = json.loads(body)["annotations"]
        self.assertEqual(1, len(rows))
        self.assertNotIn("withdraw me", body.decode())
        self.assertEqual("", rows[0]["goal"])
        self.assertEqual("", rows[0]["line_1"])
        self.assertEqual(annotation_words.DISCARDED_LINES, rows[0]["lines_why"])
        self.assertIsNone(rows[0]["assessment"])
        self.assertIsNotNone(rows[0]["discarded_at"])
        self.assertEqual(annotation_words.DISCARDED_GOAL, rows[0]["goal_why"])

    def test_the_annotation_reveal_is_503_under_the_off_switch(self) -> None:
        config, state = self._runtime(annotations_enabled=False)
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _ = self._get(port, "/api/annotations")

        # The route exists and the store does not, which a 404 would read as a
        # build too old to have it.
        self.assertEqual(503, status)

    def test_the_annotation_reveal_refuses_a_cross_site_navigation(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _ = self._get(
                port,
                "/api/annotations",
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            )
        self.assertEqual(403, status)

    def test_the_reveal_refuses_a_cross_site_navigation_unlike_api_data(self) -> None:
        # Same reasoning as `/api/overlays`: nothing navigates here, so `do_GET`'s
        # relaxation for document navigations has no reason to reach it.
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _ = self._get(
                port,
                "/api/cleared",
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            )
        self.assertEqual(403, status)


class AskEndpointTest(RuntimeTestCase):
    """The four ask routes over a real socket.

    `test_asks` covers the registry. This covers the ingress, which is the half
    that breaks silently: the untrusted question and options are bounded here
    and nowhere else, because `asks` imports nothing and so cannot reach
    `rows.safe_text` itself.
    """

    # Waits out the popup grace period to detect an unwanted asynchronous notification.
    REAL_TIME_TESTS = True

    # A bidi mark, which `rows.safe_text` strips: the same character class
    # that could make a question read as something it does not say. Spelled as
    # an escape rather than the literal, which ruff's PLE2502 rejects on sight.
    BIDI = "\u200f"

    def _runtime(self, **changes: Any) -> Any:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        # A short hold by default: every test that wants a 204 would otherwise
        # wait out the ten-second production poll.
        changes.setdefault("ask_poll_timeout_sec", 0.2)
        return make_runtime(state_home=home, state_dir=Path(home), **changes)

    @contextlib.contextmanager
    def _serving(self, application: Any, observation: Any = None) -> Any:
        # None is what `--no-events` builds, and what every test here but the
        # wake-seam one wants.
        httpd = make_server(application=application, observation=observation)
        thread = serve_until_closed(httpd)
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    @staticmethod
    def _post(
        port: int, path: str, body: bytes, *, declared: str | None = None
    ) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            if declared is None:
                conn.request("POST", path, body=body, headers={"Content-Type": "text/plain"})
            else:
                conn.putrequest("POST", path)
                conn.putheader("Content-Length", declared)
                conn.endheaders()
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    @staticmethod
    def _get(port: int, path: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request("GET", path, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def _register(self, port: int, **fields: Any) -> str:
        body: dict[str, Any] = {
            "harness": "claude",
            "session_id": "aaa1bbb2",
            "project": "repo/proj",
            "question": "Ship the migration now?",
            "options": ["Ship it", "Wait for review"],
        }
        body.update(fields)
        status, answer = self._post(port, "/api/ask", json.dumps(body).encode())
        self.assertEqual(200, status, answer)
        payload = json.loads(answer)
        self.assertIs(True, payload["ok"])
        return str(payload["id"])

    def test_a_question_is_registered_answered_once_and_then_gone(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port)
            self.assertEqual(1, state.asks.count)
            pending_status, pending_body = self._get(port, f"/api/ask/{ask_id}")
            answered_status, answered = self._post(
                port, "/api/answer", json.dumps({"id": ask_id, "index": 1}).encode()
            )
            delivered_status, delivered = self._get(port, f"/api/ask/{ask_id}")
            # Delivered exactly once: the poll releases the ask, so a second
            # poll finds nothing rather than replaying the answer.
            gone_status, _ = self._get(port, f"/api/ask/{ask_id}")
        self.assertEqual((204, b""), (pending_status, pending_body))
        self.assertEqual(
            (200, {"ok": True, "answered": True}), (answered_status, json.loads(answered))
        )
        self.assertEqual(
            (200, {"state": "answered", "index": 1}), (delivered_status, json.loads(delivered))
        )
        self.assertEqual(404, gone_status)
        self.assertEqual(0, state.asks.count)

    def test_a_whole_claude_session_id_is_keyed_on_the_rows_sid(self) -> None:
        # The stdio server sends CLAUDE_CODE_SESSION_ID whole; rows key on its
        # first eight characters, and the page matches the two exactly. Every ask
        # test before this one sent the short form, which is how a real ask came
        # to attach to no session.
        config, state = self._runtime()
        whole = "a5a5a5a5-4444-4555-8666-777788889999"
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            claude_id = self._register(port, session_id=whole)
            other_id = self._register(port, harness="codex", session_id=whole)
            unmapped_id = self._register(port, harness="unknown", session_id=whole)
            claude = state.asks.get(claude_id)
            other = state.asks.get(other_id)
            unmapped = state.asks.get(unmapped_id)
        assert claude is not None and other is not None and unmapped is not None
        self.assertEqual("a5a5a5a5", claude.session_id)
        self.assertEqual(whole, other.session_id, "Codex keys on the whole id")
        self.assertEqual(whole, unmapped.session_id, "an unmapped id is kept as sent")

    def test_registering_and_answering_both_drop_the_published_body(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            first, _ = self._get(port, "/api/data")
            ask_id = self._register(port)
            after_register = state.snapshot.current((config.window_hours, False))
            self._get(port, "/api/data")
            self._post(port, "/api/answer", json.dumps({"id": ask_id, "index": 0}).encode())
            after_answer = state.snapshot.current((config.window_hours, False))
        self.assertEqual(200, first)
        self.assertIsNone(after_register, "the published body survived the registration")
        self.assertIsNone(after_answer, "the published body survived the answer")

    def test_the_rollback_flag_reaches_configuration(self) -> None:
        # The four routes below key off `ask_enabled`, so the flag that sets it
        # is the half of the rollback switch a 503 test cannot see.
        parser = cli.build_parser()
        default, _ = cli.build_runtime(parser.parse_args([]), started=1.0)
        opted_out, _ = cli.build_runtime(parser.parse_args(["--no-ask"]), started=1.0)
        self.assertIs(True, default.ask_enabled)
        self.assertIs(False, opted_out.ask_enabled)

    def test_the_rollback_switch_answers_503_on_all_four_routes(self) -> None:
        # 503, not 404, for the reason `--no-dismiss` gives: under `--no-ask` the
        # routes exist and the registry is never filled, and a 404 would read as
        # a build too old to have the feature.
        config, state = self._runtime(ask_enabled=False)
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            register, _ = self._post(port, "/api/ask", b'{"question":"q","options":["a","b"]}')
            answer, _ = self._post(port, "/api/answer", b'{"id":"x","index":0}')
            withdraw, _ = self._post(port, "/api/ask/withdraw", b'{"id":"x"}')
            poll, _ = self._get(port, "/api/ask/anything")
        self.assertEqual((503, 503, 503, 503), (register, answer, withdraw, poll))

    def test_a_refusal_says_whether_the_lane_is_off_or_merely_busy(self) -> None:
        """A bare 503 read as "no dashboard here", so the peer walked to another.

        Measured: the stdio server treated any non-200 as a port that would not
        take the question, tried the next candidate, and registered on a second
        dashboard that had the lane switched on, which is exactly what `--no-ask`
        exists to prevent. Both cases stay 503 because both are honest "not right
        now" answers; the reason is what separates a permanent refusal from one
        that clears on its own.
        """
        body = json.dumps({"question": "q", "options": ["a", "b"]}).encode()
        off_config, off_state = self._runtime(ask_enabled=False)
        with self._serving(cli.build_application(off_config, off_state, clock=time.time)) as port:
            disabled_status, disabled_body = self._post(port, "/api/ask", body)
            withdraw_status, withdraw_body = self._post(port, "/api/ask/withdraw", b'{"id":"x"}')
        full_config, full_state = self._runtime(ask_max_pending=1)
        with self._serving(cli.build_application(full_config, full_state, clock=time.time)) as port:
            self._register(port)
            busy_status, busy_body = self._post(port, "/api/ask", body)
        self.assertEqual(503, disabled_status)
        self.assertEqual({"ok": False, "reason": "disabled"}, json.loads(disabled_body))
        self.assertEqual(503, withdraw_status)
        self.assertEqual({"ok": False, "reason": "disabled"}, json.loads(withdraw_body))
        self.assertEqual(503, busy_status)
        self.assertEqual({"ok": False, "reason": "busy"}, json.loads(busy_body))

    def test_a_withdrawal_clears_the_card_and_declines_the_peer(self) -> None:
        """An abandoned question has to leave the board, not sit out its deadline.

        Without this route a card whose asking session has already given up stays
        clickable for the rest of the deadline, and the click is accepted and
        thrown away: the reader is told nothing, and answered a question nobody
        is listening to.
        """
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port)
            ask = state.asks.get(ask_id)
            # Republished first, so the drop below is this route's doing rather
            # than the registration's.
            self._get(port, "/api/data")
            status, body = self._post(
                port, "/api/ask/withdraw", json.dumps({"id": ask_id}).encode()
            )
            after = state.snapshot.current((config.window_hours, False))
            poll_status, _ = self._get(port, f"/api/ask/{ask_id}")
        assert ask is not None
        self.assertEqual(200, status)
        self.assertEqual({"ok": True, "withdrawn": True}, json.loads(body))
        self.assertEqual(("declined", None), ask.outcome)
        self.assertEqual(0, state.asks.count)
        self.assertIsNone(after, "the published body survived the withdrawal")
        self.assertEqual(404, poll_status)

    def test_withdrawing_what_nobody_registered_is_a_200_no_op(self) -> None:
        # A 404 for an unknown id would make this an oracle for which asks
        # exist, exactly as it would on `/api/answer`, so the caller reads
        # `withdrawn` rather than the status line.
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            # A live ask on the board throughout, so the count below can tell a
            # no-op from a withdrawal that hit the wrong row.
            self._register(port)
            bodies: list[dict[str, Any]] = [{"id": "nosuchask"}, {"id": 7}, {}]
            for payload in bodies:
                with self.subTest(payload=payload):
                    status, body = self._post(
                        port, "/api/ask/withdraw", json.dumps(payload).encode()
                    )
                    self.assertEqual(200, status)
                    self.assertEqual({"ok": True, "withdrawn": False}, json.loads(body))
            malformed, malformed_body = self._post(port, "/api/ask/withdraw", b"not json")
            oversized, _ = self._post(port, "/api/ask/withdraw", b"", declared="8192")
        self.assertEqual(200, malformed)
        self.assertEqual({"ok": True, "withdrawn": False}, json.loads(malformed_body))
        self.assertEqual(413, oversized)
        self.assertEqual(
            1, state.asks.count, "an unusable withdrawal took a live ask off the board"
        )

    def test_a_non_string_question_or_option_is_refused_not_stringified(self) -> None:
        """`safe_text` calls `str(value or "")`, so a non-string publishes a repr.

        Measured on the shipped route: a question of `{"a": 1}` registered and
        the card read `{'a': 1}`; options `[{"a": 1}, {"b": 2}]` rendered as
        `{'a': 1}` and `{'b': 2}`; and `[1, 2]` was accepted while `[0, 1]` was
        refused, because falsiness rather than type decided. The answer is an
        index into these options, so a stringified one is a choice the asking
        session never offered.
        """
        config, state = self._runtime()
        bodies: dict[str, dict[str, Any]] = {
            "an integer question": {"question": 42, "options": ["a", "b"]},
            "an object question": {"question": {"a": 1}, "options": ["a", "b"]},
            "a list question": {"question": ["a", "b"], "options": ["a", "b"]},
            "a boolean question": {"question": True, "options": ["a", "b"]},
            "object options": {"question": "q", "options": [{"a": 1}, {"b": 2}]},
            "list options": {"question": "q", "options": [["x", "y"], ["z"]]},
            "integer options": {"question": "q", "options": [1, 2]},
            "integer options including zero": {"question": "q", "options": [0, 1]},
            "boolean options": {"question": "q", "options": [True, False]},
            "one non-string option": {"question": "q", "options": ["a", 2]},
            "a null option": {"question": "q", "options": ["a", None]},
        }
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for label, fields in bodies.items():
                with self.subTest(label=label):
                    body = {"harness": "claude", "session_id": "aaa1", "project": "p", **fields}
                    status, _ = self._post(port, "/api/ask", json.dumps(body).encode())
                    self.assertEqual(400, status)
        self.assertEqual(0, state.asks.count)

    def test_a_registration_wakes_the_coordinator_with_no_registry_lock_held(self) -> None:
        """The card is drawn by a collection, and a registration has to force one.

        The lock order is the other half of the contract: `Observation._due`
        takes the registry lock while holding `_lock`, and `note_ask` takes
        `_lock`, so calling it while still holding a registry lock is the one
        edge that would close the cycle.
        """
        config, state = self._runtime(ask_max_pending=1)
        application = cli.build_application(config, state, clock=time.time)
        coordinator = observation_module.Observation(
            application, diagnostic_sink=lambda _line: None
        )
        application.overlays = coordinator
        free: list[bool] = []
        original = coordinator.note_ask

        def note_ask() -> None:
            acquired = state.asks._lock.acquire(blocking=False)
            free.append(acquired)
            if acquired:
                state.asks._lock.release()
            original()

        with (
            mock.patch.object(coordinator, "note_ask", note_ask),
            self._serving(application, observation=coordinator) as port,
        ):
            self._register(port)
            refused, _ = self._post(
                port, "/api/ask", json.dumps({"question": "q", "options": ["a", "b"]}).encode()
            )
        self.assertEqual(503, refused)
        # Once, for the accepted registration only: a refused one woke a
        # coordinator that has nothing new to draw.
        self.assertEqual([True], free)
        self.assertEqual(1, coordinator._dirty.get(observation_module.ASK_GENERATION))

    def test_a_registration_works_on_a_server_with_no_coordinator(self) -> None:
        # `--no-events` builds a server with no coordinator at all, so the wake
        # seam has to be optional rather than assumed.
        config, state = self._runtime()
        httpd = make_server(application=cli.build_application(config, state, clock=time.time))
        thread = serve_until_closed(httpd)
        try:
            self.assertIsNone(httpd.observation)
            ask_id = self._register(httpd.server_port)
        finally:
            httpd.shutdown()
            thread.join(timeout=5)
        self.assertIsNotNone(state.asks.get(ask_id))

    def test_an_oversized_declared_length_is_refused_before_any_read(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            register, _ = self._post(port, "/api/ask", b"", declared="200000")
            # The answer body carries an id and an integer, so its cap sits far
            # below the register cap and a register-sized body is refused here.
            answer, _ = self._post(port, "/api/answer", b"", declared="8192")
        self.assertEqual((413, 413), (register, answer))

    def test_a_question_or_option_list_too_thin_to_answer_is_refused(self) -> None:
        config, state = self._runtime()
        bodies: dict[str, dict[str, Any]] = {
            "no question": {"question": "", "options": ["a", "b"]},
            "control characters only": {"question": " " + self.BIDI, "options": ["a", "b"]},
            "one option": {"question": "q", "options": ["only"]},
            "no options": {"question": "q", "options": []},
            "options not a list": {"question": "q", "options": "ab"},
            "an option that bounds to empty": {"question": "q", "options": ["a", " "]},
            "options the cut makes identical": {
                "question": "q",
                "options": ["x" * 2_000 + "-one", "x" * 2_000 + "-two"],
            },
            "identical options": {"question": "q", "options": ["same", "same"]},
        }
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for label, fields in bodies.items():
                with self.subTest(label=label):
                    body = {"harness": "claude", "session_id": "aaa1", "project": "p", **fields}
                    status, _ = self._post(port, "/api/ask", json.dumps(body).encode())
                    self.assertEqual(400, status)
        self.assertEqual(0, state.asks.count)

    def test_a_malformed_body_is_refused_rather_than_registered(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for body in (b"not json", b"[]", b"null", b""):
                with self.subTest(body=body):
                    status, _ = self._post(port, "/api/ask", body)
                    self.assertEqual(400, status)
        self.assertEqual(0, state.asks.count)

    def test_agent_written_text_is_bounded_and_stripped_at_the_ingress(self) -> None:
        config, state = self._runtime(ask_question_cap_chars=10, ask_option_cap_chars=4)
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(
                port,
                question="a" * 40 + " tail",
                options=["b" * 40, f"c{self.BIDI}d", *[f"opt{n}" for n in range(20)]],
            )
        ask = state.asks.get(ask_id)
        self.assertIsNotNone(ask)
        assert ask is not None
        self.assertEqual("a" * 9 + "\u2026", ask.question)
        self.assertEqual(config.ask_max_options, len(ask.options))
        self.assertEqual(("bbb\u2026", "c d"), ask.options[:2])

    def _published_ask(self, port: int, ask_id: str) -> dict[str, Any]:
        status, body = self._get(port, "/api/data")
        self.assertEqual(200, status)
        cards = [card for card in json.loads(body)["asks"] if card["id"] == ask_id]
        self.assertEqual(1, len(cards))
        return dict(cards[0])

    def test_a_question_over_the_cap_is_cut_with_a_mark_and_its_length_published(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, question="q" * 2_500)
            card = self._published_ask(port, ask_id)
        self.assertEqual(2_000, config.ask_question_cap_chars)
        self.assertEqual("q" * 1_999 + "\u2026", card["question"])
        self.assertEqual(2_500, card["question_sent_chars"])
        self.assertEqual(0, card["dropped_options"])

    def test_a_question_at_the_cap_is_published_whole_and_unflagged(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, question="q" * 2_000)
            card = self._published_ask(port, ask_id)
        self.assertEqual("q" * 2_000, card["question"])
        self.assertIsNone(card["question_sent_chars"])

    def test_a_senders_larger_count_for_a_question_it_trimmed_is_published(self) -> None:
        # A client that trimmed a long question before sending it can say how
        # long the whole was; the stdio server sends uncut and never needs to.
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, question="q" * 2_029, question_sent_chars=2_500)
            card = self._published_ask(port, ask_id)
        self.assertEqual("q" * 1_999 + "\u2026", card["question"])
        self.assertEqual(2_500, card["question_sent_chars"])

    def test_a_count_for_a_question_this_route_did_not_cut_is_not_published(self) -> None:
        # A sender cannot report a cut by ending a short question in the mark.
        config, state = self._runtime()
        claims: dict[str, tuple[str, Any]] = {
            "no cut mark": ("Ship it?", 5_000),
            "a mark on a short question": ("Ship\u2026", 1_000_000),
            "not longer than shown": ("Ship\u2026", 5),
            "a boolean": ("Ship\u2026", True),
            "a string": ("Ship\u2026", "5000"),
            "past anything the stdio server reads": ("Ship\u2026", (1 << 20) + 1),
            "a question exactly at the cap": ("q" * 1_999 + "\u2026", 2_500),
        }
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for label, (question, claim) in claims.items():
                with self.subTest(label=label):
                    ask_id = self._register(port, question=question, question_sent_chars=claim)
                    card = self._published_ask(port, ask_id)
                    self.assertEqual(question, card["question"])
                    self.assertIsNone(card["question_sent_chars"])

    def test_a_count_inconsistent_with_a_real_cut_falls_back_to_what_arrived(self) -> None:
        config, state = self._runtime()
        claims: dict[str, Any] = {
            "a boolean": True,
            "a string": "5000",
            "not past the cap": 2_000,
            "past anything the stdio server reads": (1 << 20) + 1,
        }
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for label, claim in claims.items():
                with self.subTest(label=label):
                    ask_id = self._register(port, question="q" * 2_100, question_sent_chars=claim)
                    self.assertEqual(
                        2_100, self._published_ask(port, ask_id)["question_sent_chars"]
                    )

    def test_a_question_redaction_grew_past_the_cap_publishes_what_the_session_sent(
        self,
    ) -> None:
        # Redacting a short credential lengthens it, so a 1,995-character question
        # can be cut. The count stays the length the session sent; the page words
        # a count no longer than the card's text differently.
        config, state = self._runtime()
        question = "x" * 1_815 + (" password=" + "q" * 8) * 10
        self.assertEqual(1_995, len(question))
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, question=question)
            card = self._published_ask(port, ask_id)
        self.assertTrue(card["question"].endswith("password=\u2026"), card["question"][-30:])
        self.assertLessEqual(len(card["question"]), 2_000)
        self.assertEqual(1_995, card["question_sent_chars"])

    def test_the_register_reply_carries_the_text_the_card_shows(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            body = {"question": "q" * 2_500, "options": ["o" * 300, "hold"]}
            status, raw = self._post(port, "/api/ask", json.dumps(body).encode())
            self.assertEqual(200, status, raw)
            reply = json.loads(raw)
            card = self._published_ask(port, reply["id"])
        self.assertEqual(card["question"], reply["question"])
        self.assertEqual(card["options"], reply["options"])
        self.assertEqual(["o" * 239 + "\u2026", "hold"], reply["options"])

    def test_a_cut_never_passes_its_cap_and_keeps_a_marker_whole(self) -> None:
        # A credential straddling the cut is redacted on the whole text first,
        # and the cut then moves back before its marker rather than finishing it
        # past the cap and adding the mark after that.
        config, state = self._runtime()
        key = "sk-ant-" + "A" * 35
        tail = " tail" * 20
        question = "x" * 1_993 + " " + key + tail
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(
                port, question=question, options=["x" * 233 + " " + key + tail, "hold"]
            )
            card = self._published_ask(port, ask_id)
        for text, cap in ((card["question"], 2_000), (card["options"][0], 240)):
            with self.subTest(cap=cap):
                self.assertLessEqual(len(text), cap)
                self.assertTrue(text.endswith("x\u2026"), text[-20:])
                self.assertNotIn("sk-an", text)
                self.assertNotIn("REDACT", text)
        self.assertEqual(len(question), card["question_sent_chars"])

    def test_a_credential_past_the_cap_is_redacted_before_the_cut(self) -> None:
        # Cutting first left the head of an access key on the card, and a head
        # too short to match was published as it stood.
        config, state = self._runtime()
        option = "x" * 225 + " AKIA" + "A" * 16 + " tail" * 20
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, options=[option, "hold"])
            card = self._published_ask(port, ask_id)
        self.assertEqual("x" * 225 + " AKIA\u2026REDACTED\u2026", card["options"][0])

    def test_a_glued_credential_crossing_the_question_cut_publishes_no_body(self) -> None:
        config, state = self._runtime()
        key = "ghp_" + "D" * 36
        question = "q" * 1_987 + "cfg_" + key + " tail" * 20
        option = "q" * 227 + "cfg_" + key + " tail" * 20
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, question=question, options=[option, "hold"])
            card = self._published_ask(port, ask_id)
        self.assertEqual("q" * 1_984 + "\u2026", card["question"])
        self.assertEqual("q" * 224 + "\u2026", card["options"][0])
        self.assertEqual(len(question), card["question_sent_chars"])

    def test_the_stdio_servers_own_copy_is_the_card_the_route_registers(self) -> None:
        # End to end through the real route: what `mcp_server` will answer with
        # is what the reply says the card shows, for the inputs that differed
        # when each side cut on its own.
        import mcp_server  # noqa: PLC0415 - the edge script, imported only here

        key = "sk-ant-" + "A" * 35
        cases = {
            "a redacted option under the cap": ["x" * 130 + " " + key, "hold"],
            "a key straddling the option cap": [
                "x" * 225 + " AKIA" + "A" * 16 + " tail" * 20,
                "no",
            ],
            "a marker straddling the option cap": ["x" * 233 + " " + key + " tail" * 20, "no"],
        }
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for label, options in cases.items():
                with self.subTest(label=label):
                    ask = mcp_server._arguments({"question": "q" * 2_500, "options": options})
                    assert not isinstance(ask, str)
                    body = {"question": ask.sent_question, "options": list(ask.sent_options)}
                    status, raw = self._post(port, "/api/ask", json.dumps(body).encode())
                    self.assertEqual(200, status, raw)
                    reply = json.loads(raw)
                    self.assertEqual(ask.question, reply["question"])
                    self.assertEqual(list(ask.options), reply["options"])
                    self.assertNotIn("A" * 12, raw.decode())

    def test_options_past_the_most_offered_publish_how_many_were_dropped(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, options=[f"opt{n}" for n in range(10)])
            card = self._published_ask(port, ask_id)
        self.assertEqual([f"opt{n}" for n in range(8)], card["options"])
        self.assertEqual(2, card["dropped_options"])
        self.assertIsNone(card["question_sent_chars"])

    def test_an_over_long_project_keeps_its_tail_and_marks_the_cut(self) -> None:
        """A path's identity is its end, so bounding it from the front is a lie.

        Found end to end rather than by reading: a 122-character cwd against the
        old 120-character label cap published `.../e2e/adop` for a directory
        named `adopt2`, so the card attributed the question to somewhere that
        does not exist.
        """
        config, state = self._runtime(ask_project_cap_chars=40)
        deep = "/private/tmp/" + "nesting/" * 12 + "the-real-dir"
        self.assertGreater(len(deep), config.ask_project_cap_chars)
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, project=deep)
        ask = state.asks.get(ask_id)
        assert ask is not None
        self.assertEqual(config.ask_project_cap_chars, len(ask.project))
        self.assertTrue(ask.project.endswith("the-real-dir"), ask.project)
        self.assertTrue(ask.project.startswith("…"), ask.project)

    def test_a_project_inside_the_cap_is_published_whole(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port, project="/repo/proj")
        ask = state.asks.get(ask_id)
        assert ask is not None
        self.assertEqual("/repo/proj", ask.project)

    def test_the_budget_refuses_past_the_cap(self) -> None:
        config, state = self._runtime(ask_max_pending=2)
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            self._register(port)
            self._register(port)
            status, _ = self._post(
                port,
                "/api/ask",
                json.dumps({"question": "q", "options": ["a", "b"]}).encode(),
            )
        self.assertEqual(503, status)
        self.assertEqual(2, state.asks.count)

    def test_an_answer_naming_nothing_is_a_200_no_op_not_an_oracle(self) -> None:
        # A 404 for an unknown id would tell a caller which asks exist, so every
        # unusable answer body gets the same 200 an unknown id gets.
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port)
            bodies: list[dict[str, Any]] = [
                {"id": "nosuchask", "index": 0},
                {"id": ask_id, "index": 7},
                {"id": ask_id, "index": -1},
                {"id": ask_id, "index": "1"},
                # True is an int in Python, and would silently answer option 1.
                {"id": ask_id, "index": True},
                {"id": ask_id},
                {},
            ]
            for body in bodies:
                with self.subTest(body=body):
                    status, answer = self._post(port, "/api/answer", json.dumps(body).encode())
                    self.assertEqual(200, status)
                    self.assertEqual({"ok": True, "answered": False}, json.loads(answer))
            ask = state.asks.get(ask_id)
        self.assertIsNotNone(ask)
        assert ask is not None
        self.assertIsNone(ask.outcome, "an unusable answer body resolved the ask anyway")

    def test_a_poll_refuses_a_cross_site_navigation_unlike_api_data(self) -> None:
        # Same reasoning as `/api/cleared`: nothing navigates here, so `do_GET`'s
        # relaxation for document navigations has no reason to reach it.
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            ask_id = self._register(port)
            status, _ = self._get(
                port,
                f"/api/ask/{ask_id}",
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            )
        self.assertEqual(403, status)

    @staticmethod
    def _settle_popups(notify: Any, expected: int, *, timeout: float = WAIT_SEC) -> None:
        """Wait for the ask popup, which happens after the reply is on the wire.

        `_ask` sends its reply and only then notifies, deliberately: osascript
        runs on the handler thread with a 5s timeout against the stdio client's
        3s register POST. So the client returns BEFORE the popup, nothing joins
        the handler thread, and `_serving` shuts the server down on the way out.

        That makes an immediate assertion a race in both directions, and the
        second one is the dangerous half. A `== 1` can miss a call that was about
        to happen, which is a flake. A `== 0` can PASS because the thread has not
        got there yet, which would hide a real double fire and look like a green
        test forever. So a zero expectation waits out a grace period rather than
        returning at once.
        """
        deadline = time.monotonic() + timeout
        while notify.call_count < expected and time.monotonic() < deadline:
            time.sleep(0.02)
        if expected == 0:
            time.sleep(0.5)

    def test_a_registered_question_pops_only_where_the_server_owns_the_popup(self) -> None:
        # Exactly one layer notifies (design decision D-3), and the split is read
        # off the same expression `/api/data` publishes as `native_notify`. The
        # platform comes from config, never from the host, so both halves run on
        # every runner (D-4).
        config, state = self._runtime(platform_name="darwin")
        with (
            self._serving(cli.build_application(config, state, clock=time.time)) as port,
            mock.patch.object(notifications, "notify_mac") as notify,
        ):
            ask_id = self._register(port)
            self._settle_popups(notify, 1)
        self.assertEqual(1, notify.call_count)
        self.assertEqual("Claude is asking you", notify.call_args[0][1])
        self.assertEqual("Ship the migration now? · repo/proj", notify.call_args[0][2])
        self.assertTrue(ask_id)

        config, state = self._runtime()
        with (
            self._serving(cli.build_application(config, state, clock=time.time)) as port,
            mock.patch.object(notifications, "notify_mac") as notify,
        ):
            self._register(port)
            self._settle_popups(notify, 0)
        self.assertEqual(0, notify.call_count, "the page owns this one")

        # The rollback switch: `_ask` answers 503 before the body is read, so the
        # notifier cannot be reached however the call site later moves.
        config, state = self._runtime(ask_enabled=False)
        with (
            self._serving(cli.build_application(config, state, clock=time.time)) as port,
            mock.patch.object(notifications, "notify_mac") as notify,
        ):
            status, _ = self._post(
                port, "/api/ask", json.dumps({"question": "q", "options": ["a", "b"]}).encode()
            )
            self._settle_popups(notify, 0)
        self.assertEqual(503, status)
        self.assertEqual(0, notify.call_count)

    def test_an_unattributable_question_never_names_a_harness(self) -> None:
        # `unknown` is the shipped default for every client but Claude Code, so
        # this is the common case rather than an edge. A raw fallback would title
        # it "unknown is asking you", and a 120-character value would reach
        # `safe_text(title, 60)`, which truncates from the FRONT and so deletes
        # the words " is asking you".
        for harness in ("unknown", "", "x" * 120):
            with self.subTest(harness=harness):
                # Its own runtime per case: the ask floor is shared across a
                # process, so a second registration inside 15s raises nothing.
                config, state = self._runtime(platform_name="darwin")
                with (
                    self._serving(cli.build_application(config, state, clock=time.time)) as port,
                    mock.patch.object(notifications, "notify_mac") as notify,
                ):
                    self._register(port, harness=harness, session_id="")
                    self._settle_popups(notify, 1)
                self.assertEqual(1, notify.call_count)
                title = notify.call_args[0][1]
                self.assertEqual("An agent is asking you", title)
                self.assertNotIn("unknown", title)
                self.assertNotIn("Claude", title)

    def test_the_popup_fires_after_the_reply_is_on_the_wire(self) -> None:
        # osascript runs with a 5s timeout on the handler thread, and the stdio
        # client's register POST times out at 3s. A lost reply is not a retry:
        # `_register` walks to the next candidate port and registers the question
        # on a second dashboard, while the first keeps a card that cannot be
        # withdrawn because its id was in the lost reply.
        #
        # So the client's reply arrives BEFORE the notifier runs, and nothing joins
        # the handler thread: asserting as soon as the POST returns raced the
        # thread, and lost on a slow macOS runner (DRC-4707). Wait on the notifier
        # itself, inside the server's lifetime, and on `handle_error` too so its
        # patch is still in place when the raised traceback reaches it.
        config, state = self._runtime(platform_name="darwin")
        calls: list[tuple[str, str]] = []
        notified = threading.Event()
        handled = threading.Event()

        def boom(title: str, message: str) -> None:
            calls.append((title, message))
            notified.set()
            raise RuntimeError("osascript exploded after the reply")

        application = aggregate.Application(
            config,
            state,
            harness_registry.default_harnesses(),
            native_notifier=notifications.native_notifier,
            popup_notifier=boom,
            diagnostic_sink=lambda _line: None,
            clock=lambda: 1000.0,
        )
        with (
            # The traceback is the point of the test, not a surprise: keep it out
            # of the run's output.
            mock.patch.object(
                http_api.CompassHTTPServer, "handle_error", lambda *_a: handled.set()
            ),
            self._serving(application) as port,
        ):
            status, body = self._post(
                port,
                "/api/ask",
                json.dumps(
                    {
                        "harness": "claude",
                        "project": "repo/proj",
                        "question": "Ship it?",
                        "options": ["yes", "no"],
                    }
                ).encode(),
            )
            self.assertTrue(notified.wait(WAIT_SEC), "the notifier never ran")
            handled.wait(WAIT_SEC)
        self.assertEqual(200, status)
        payload = json.loads(body)
        self.assertIs(True, payload["ok"])
        self.assertTrue(payload["id"])
        self.assertEqual(1, len(calls), "the notifier ran more than once")


class AskShutdownTest(RuntimeTestCase):
    """A held poll has to be declined, not dropped.

    Handler threads are daemons that nothing joins, so `server.shutdown()` never
    reaches a poll parked in `wait()`. Measured with the decline removed, the
    poll returns nothing at all inside these windows and would go on holding
    until the process exited under it, which the asking session reads as a
    transport failure rather than as the answer the contract promises it.
    """

    def _runtime(self, **changes: Any) -> Any:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        # Far longer than the assertion window, so a pass cannot be the poll
        # timing out on its own rather than the shutdown declining it.
        changes.setdefault("ask_poll_timeout_sec", 30.0)
        # `serve` really runs here, and its shutdown closes the model runner
        # for the life of the process: this test's own, so no later test in
        # the worker inherits a closed one.
        patcher = mock.patch.object(runtime_supervise, "_SHUTDOWN", threading.Event())
        patcher.start()
        self.addCleanup(patcher.stop)
        return make_runtime(state_home=home, state_dir=Path(home), **changes)

    def _register(self, state: Any, config: Any) -> str:
        ask = runtime_asks.PendingAsk(
            harness="claude",
            session_id="aaa1bbb2",
            project="repo/proj",
            question="Ship the migration now?",
            options=("Ship it", "Wait for review"),
            created=time.time(),
        )
        self.assertTrue(
            state.asks.register(
                ask,
                limit=config.ask_max_pending,
                deadline=config.ask_deadline_sec,
                retention=config.ask_retention_sec,
            )
        )
        return ask.id

    @staticmethod
    def _park_poll(port: int, ask_id: str, out: dict[str, Any]) -> threading.Thread:
        def poll() -> None:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            try:
                conn.request("GET", f"/api/ask/{ask_id}")
                response = conn.getresponse()
                out["status"] = response.status
                out["body"] = response.read()
            except (OSError, http.client.HTTPException) as exc:
                # A dropped connection rather than a decline is the whole bug,
                # so it is recorded and asserted on rather than raised here.
                out["error"] = repr(exc)
            finally:
                conn.close()

        thread = threading.Thread(target=poll, daemon=True)
        thread.start()
        return thread

    @staticmethod
    def _settle() -> None:
        """Let the parked poll reach `wait()` before the shutdown lands.

        There is no observable "is parked" signal to poll on. A settle is enough
        because arriving early does not weaken the assertion: the decline is
        recorded on the ask either way, and the poll then returns it.
        """
        time.sleep(0.3)

    def test_the_shutdown_endpoint_declines_a_parked_poll(self) -> None:
        config, state = self._runtime()
        httpd = make_server(application=cli.build_application(config, state, clock=time.time))
        thread = serve_until_closed(httpd)
        out: dict[str, Any] = {}
        try:
            ask_id = self._register(state, config)
            poller = self._park_poll(httpd.server_port, ask_id, out)
            self._settle()
            stop = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            stop.request("POST", "/api/shutdown", body=b"")
            stop.getresponse().read()
            stop.close()
            poller.join(timeout=WAIT_SEC)
        finally:
            with contextlib.suppress(Exception):
                httpd.server_close()
            thread.join(timeout=5)
        self.assertNotIn("error", out, "the poll lost its connection, not an answer")
        self.assertEqual(200, out.get("status"))
        self.assertEqual({"state": "declined"}, json.loads(out["body"]))

    def test_serve_cleanup_declines_every_outstanding_ask(self) -> None:
        # The endpoint is not the only way out: a signal, an exception and a
        # `--stop` all leave through `serve`'s finally, so the decline lives
        # there too rather than only on the route that happens to be polite.
        config, state = self._runtime()
        httpd = make_server(application=cli.build_application(config, state, clock=time.time))
        ask_id = self._register(state, config)
        ask = state.asks.get(ask_id)
        self.assertIsNotNone(ask)
        assert ask is not None
        thread = threading.Thread(
            target=lifecycle.serve,
            args=(config, httpd, httpd.server_port),
            kwargs={"started": time.time(), "diagnostic_sink": lambda _line: None},
            daemon=True,
        )
        thread.start()
        try:
            self._wait_until_serving(httpd)
        finally:
            httpd.shutdown()
            thread.join(timeout=WAIT_SEC)
        self.assertEqual(("declined", None), ask.outcome)

    @staticmethod
    def _wait_until_serving(httpd: Any) -> None:
        deadline = time.monotonic() + WAIT_SEC
        while time.monotonic() < deadline:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            try:
                conn.request("GET", "/api/health")
                if conn.getresponse().status == 200:
                    return
            except OSError:
                time.sleep(0.05)
            finally:
                conn.close()
        raise AssertionError("the serve loop never came up")


class HostAndSocketTest(unittest.TestCase):
    def test_a_bind_never_reverse_resolves_the_address(self) -> None:
        """`HTTPServer.server_bind` calls `socket.getfqdn()`; this one must not.

        It is a reverse DNS lookup on the startup path for a value nothing
        reads, and a resolver with no answer for 127.0.0.1 waits rather than
        failing fast. Measured on the macOS CI runner at ~17.5s per bind — seven
        tests that bind, or spawn something that binds, were 285s of that leg's
        316s, while the other 1936 finished in 31s.

        Asserted by patching the lookup rather than by timing it: on a machine
        with a working resolver the call is instant, so a duration assertion
        here would be a test that cannot fail.
        """
        with mock.patch.object(
            socket, "getfqdn", side_effect=AssertionError("bind reverse-resolved the address")
        ) as getfqdn:
            httpd = make_server()
            try:
                self.assertEqual(0, getfqdn.call_count)
                # Still set, because the base class promises them, and the port
                # is the one the OS actually handed out rather than the 0 asked
                # for.
                self.assertEqual("127.0.0.1", httpd.server_name)
                self.assertEqual(httpd.socket.getsockname()[1], httpd.server_port)
                self.assertNotEqual(0, httpd.server_port)
            finally:
                httpd.server_close()

    def test_host_header_forms_that_are_all_loopback(self) -> None:
        # rsplit(":", 1) mangled the bracketed IPv6 form into "[:" and never
        # folded case, so both were rejected as non-local.
        for value in (
            "127.0.0.1",
            "127.0.0.1:4553",
            "localhost",
            "LOCALHOST",
            "LocalHost:4553",
            "[::1]",
            "[::1]:4553",
            "::1",
        ):
            with self.subTest(host=value):
                self.assertIn(http_api.normalize_host(value), http_api._RequestHandler.LOCAL_HOSTS)

    def test_host_header_forms_that_are_not_loopback(self) -> None:
        for value in (
            "",
            "evil.example",
            "evil.example:4553",
            "127.0.0.1.evil.example",
            "[",
            "[]",
            "192.168.1.5",
            # Only a port may follow a bracketed literal. Ignoring the rest
            # made "[::1]evil.example" reduce to "::1" and pass as loopback.
            "[::1]evil.example",
            "[::1]xyz:99",
            "[::1].",
            "[::1]:notaport",
            # Unbracketed authorities need the same port validation, or
            # "localhost:evil.example" reduces to "localhost".
            "localhost:evil.example",
            "127.0.0.1:evil.example",
            "localhost:",
        ):
            with self.subTest(host=value):
                self.assertNotIn(
                    http_api.normalize_host(value), http_api._RequestHandler.LOCAL_HOSTS
                )

    def test_reuse_address_is_off_only_on_windows(self) -> None:
        # POSIX: SO_REUSEADDR just bypasses TIME_WAIT, so restarts work.
        # Windows: it lets a second process bind an already-bound port.
        self.assertTrue(http_server.reuse_address_allowed("posix"))
        self.assertFalse(http_server.reuse_address_allowed("nt"))

    def test_bind_errors_explain_themselves(self) -> None:
        in_use = OSError(errno.EADDRINUSE, "Address already in use")
        self.assertIn("already in use", http_server.bind_error_message(in_use, 4553))
        self.assertIn("4553", http_server.bind_error_message(in_use, 4553))
        denied = OSError(errno.EACCES, "Permission denied")
        self.assertIn("not permitted", http_server.bind_error_message(denied, 4553))
        other = OSError(errno.EINVAL, "Invalid argument")
        self.assertIn("cannot bind", http_server.bind_error_message(other, 4553))

    def test_windows_error_codes_are_recognized(self) -> None:
        # winerror, not errno, is what Windows populates. 10013 is also what an
        # in-use port reports once SO_EXCLUSIVEADDRUSE is set.
        for winerror, expected in ((10048, "already in use"), (10013, "not permitted")):
            with self.subTest(winerror=winerror):
                exc = OSError()
                exc.winerror = winerror  # type: ignore[attr-defined]
                self.assertIn(expected, http_server.bind_error_message(exc, 4553))

    def test_server_binds_and_serves(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            conn.request("GET", "/api/data")
            response = conn.getresponse()
            self.assertEqual(200, response.status)
            response.read()
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_local_ok_admits_non_loopback_host_on_wildcard_bind(self) -> None:
        # AC-2: a remote request to a 0.0.0.0-bound server is served, not 403.
        # Reverting the _host_admitted relaxation makes _local_ok return False
        # and the handler sends 403.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "192.168.0.2:4553"
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)
        self.assertTrue(handler._local_ok())

    def test_local_ok_rejects_non_loopback_host_on_default_bind(self) -> None:
        # AC-3: the default loopback bind still rejects non-loopback Host
        # headers (DNS-rebinding defense preserved). Removing the
        # bind-conditionality so the relaxation always applies makes this fail.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "192.168.1.5"
        handler.server = mock.Mock(bound_host="127.0.0.1", server_port=4553)
        self.assertFalse(handler._local_ok())

    def test_local_ok_admits_explicit_non_loopback_bind_host_only(self) -> None:
        # An explicit --host 10.0.0.2 bind admits that one address but not
        # another non-loopback address — the operator chose one interface.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.server = mock.Mock(bound_host="10.0.0.2", server_port=4553)

        handler.headers["Host"] = "10.0.0.2:4553"
        self.assertTrue(handler._local_ok())

        handler.headers.replace_header("Host", "10.0.0.3:4553")
        self.assertFalse(handler._local_ok())

    def test_local_ok_wildcard_still_admits_loopback(self) -> None:
        # A 0.0.0.0 bind still accepts loopback Host headers — loopback
        # remains one of its interfaces.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "127.0.0.1:4553"
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)
        self.assertTrue(handler._local_ok())

    def test_local_ok_wildcard_rejects_empty_and_unspecified(self) -> None:
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)

        handler.headers["Host"] = "0.0.0.0:4553"
        self.assertFalse(handler._local_ok())

        handler.headers.replace_header("Host", "")
        self.assertFalse(handler._local_ok())

    def test_wildcard_bind_origin_check_admits_non_loopback(self) -> None:
        # The Origin/Sec-Fetch-Site cross-site checks stay in both modes, but
        # the Origin hostname gate must admit the non-loopback address a
        # remote browser would send as same-origin.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "192.168.0.2:4553"
        handler.headers["Origin"] = "http://192.168.0.2:4553"
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)
        self.assertTrue(handler._local_ok())

    def test_wildcard_bind_refuses_a_dns_name_host(self) -> None:
        # The rebinding defense, which the bind relaxation must not spend. A
        # page on http://evil.example:4553 whose DNS points at this machine
        # sends that name as its Host, and `Sec-Fetch-Site` is `none` on the
        # navigation and `same-origin` on its own fetches, so neither of the
        # cross-site checks fires. Only the address gate stops it. Restoring the
        # `bool(host) and host != "0.0.0.0"` form makes this pass a name and
        # hands that page /api/data plus every POST route.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)
        handler.headers["Host"] = "evil.example:4553"

        for name in ("evil.example:4553", "compass.attacker.io", "dashboard.local:4553"):
            with self.subTest(host=name):
                handler.headers.replace_header("Host", name)
                self.assertFalse(handler._local_ok())

    def test_explicit_bind_refuses_a_dns_name_host(self) -> None:
        # Same gate on an explicit --host: the operator named an address, so a
        # name resolving to it is still refused.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "evil.example:4553"
        handler.server = mock.Mock(bound_host="10.0.0.2", server_port=4553)
        self.assertFalse(handler._local_ok())

    def test_wildcard_bind_refuses_a_dns_name_origin(self) -> None:
        # The Origin arm of the same gate. A Host the operator could have typed
        # with an attacker's Origin is the shape a rebinding fetch takes once
        # the page has the address, and `_is_local_origin` shares the check.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "192.168.0.2:4553"
        handler.headers["Origin"] = "http://evil.example:4553"
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)
        self.assertFalse(handler._local_ok())

    def test_wildcard_bind_refuses_multicast_and_unspecified(self) -> None:
        # Neither is an address a client can arrive on, so neither is the
        # operator's opt-in.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)
        handler.headers["Host"] = "224.0.0.1:4553"
        self.assertFalse(handler._local_ok())
        handler.headers.replace_header("Host", "0.0.0.0:4553")
        self.assertFalse(handler._local_ok())

    def test_wildcard_bind_origin_check_rejects_cross_site(self) -> None:
        # A drive-by web page still cannot POST to a remotely-bound dashboard:
        # the Sec-Fetch-Site check stays in both modes.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "192.168.0.2:4553"
        handler.headers["Sec-Fetch-Site"] = "cross-site"
        handler.server = mock.Mock(bound_host="0.0.0.0", server_port=4553)
        self.assertFalse(handler._local_ok(allow_cross_site_navigation=True))

    @staticmethod
    def _non_loopback_ip() -> str | None:
        """The machine's primary non-loopback IPv4, or None if there is none."""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            with contextlib.suppress(OSError):
                s.connect(("8.8.8.8", 80))
            ip = str(s.getsockname()[0])
            s.close()
            if ip not in ("127.0.0.1", "0.0.0.0"):
                return ip
        except OSError:
            pass
        return None

    def test_wildcard_bind_admits_a_remote_host_header_over_a_socket(self) -> None:
        # The Host gate end to end over a real socket, reached on loopback. A
        # 0.0.0.0 bind is listening on loopback too, so this needs no route back
        # to the machine and runs identically on all three CI platforms — the
        # sibling below covers the half only a real remote address can.
        # Reverting `_host_admitted` makes this 403. It says nothing about
        # whether `--host` reaches the bind tuple: this constructs the server
        # itself, and the launcher's own wiring is pinned in
        # `test_host_origin_dns_rebinding_and_request_limits_are_preserved`.
        with tempfile.TemporaryDirectory() as tmp:
            with store_patch(**dict.fromkeys(STORE_KEYS, tmp)):
                httpd = make_server(host="0.0.0.0")
            thread = threading.Thread(target=poll_fast(httpd), daemon=True)
            thread.start()
            try:
                port = httpd.server_port
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
                conn.putrequest("GET", "/", skip_host=True)
                conn.putheader("Host", f"192.168.0.2:{port}")
                conn.endheaders()
                response = conn.getresponse()
                self.assertEqual(200, response.status)
                response.read()
                conn.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=2)

    def test_wildcard_bind_serves_a_remote_host_header(self) -> None:
        # AC-1/AC-2: a server bound 0.0.0.0 accepts a connection to the
        # machine's non-loopback address and serves the page (200, not 403).
        # Constructing it on 127.0.0.1 instead makes the connection refused —
        # the launcher line that supplies the address is pinned in
        # `test_host_origin_dns_rebinding_and_request_limits_are_preserved`.
        #
        # The stores are redirected at an empty directory first, and not for
        # hygiene: without it this binds the developer's own dashboard, over
        # their real session stores, to every interface for the length of the
        # test.
        #
        # Two environment gates, both skips rather than failures, because each
        # is a property of the machine and not of the code: an address may not
        # exist at all, and the one that does may not be reachable back from
        # here — a host firewall, or a VPN whose address does not accept a
        # loopback-side connection. The hermetic sibling above still runs, so a
        # skip here does not leave the Host gate unexercised.
        ip = self._non_loopback_ip()
        if ip is None:
            self.skipTest("no non-loopback IPv4 address available")
        with tempfile.TemporaryDirectory() as tmp:
            with store_patch(**dict.fromkeys(STORE_KEYS, tmp)):
                httpd = make_server(host="0.0.0.0")
            thread = threading.Thread(target=poll_fast(httpd), daemon=True)
            thread.start()
            try:
                port = httpd.server_port
                try:
                    conn = http.client.HTTPConnection(ip, port, timeout=WAIT_SEC)
                    conn.putrequest("GET", "/", skip_host=True)
                    conn.putheader("Host", f"{ip}:{port}")
                    conn.endheaders()
                    response = conn.getresponse()
                except OSError as exc:
                    self.skipTest(f"{ip}:{port} is not reachable from this host: {exc}")
                self.assertEqual(200, response.status)
                response.read()
                conn.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=2)

    def test_loopback_bind_refuses_a_non_loopback_connection(self) -> None:
        # AC-1: the default (no --host) refuses a connection to the machine's
        # non-loopback address (connection refused). Reverting the bind tuple
        # to ("0.0.0.0", args.port) makes this fail (connection succeeds).
        ip = self._non_loopback_ip()
        if ip is None:
            self.skipTest("no non-loopback IPv4 address available")
        httpd = make_server()  # default host 127.0.0.1
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            self.assertEqual("127.0.0.1", httpd.server_address[0])
            port = httpd.server_port
            refused = False
            try:
                conn = http.client.HTTPConnection(ip, port, timeout=1.0)
                conn.request("GET", "/")
                conn.getresponse()
                conn.close()
            except OSError:
                refused = True
            self.assertTrue(refused, "a loopback bind must refuse non-loopback connections")
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


class ReviewFixTest(RuntimeTestCase):
    """Regressions found by the adversarial review passes on PR #7.

    `RuntimeTestCase` rather than a bare `TestCase`, because the origin cases
    below POST to `/api/notify`, whose accepted requests run the real notifier:
    the one that passed sent an audible banner to the machine running the suite
    (DRC-4431).
    """

    NOW = 1_700_000_000.0

    def test_a_page_on_another_local_port_cannot_post(self) -> None:
        # Every port on this machine is the same *site*, so Sec-Fetch-Site says
        # "same-site" for a page served from another local port. A hostname-only
        # Origin check trusted it, and text/plain is CORS-safelisted so no
        # preflight would have stopped the request.
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        port = httpd.server_port
        here, named = f"127.0.0.1:{port}", f"localhost:{port}"
        cases = [
            (here, f"http://127.0.0.1:{port}", 200, "the dashboard's own page"),
            (named, f"http://localhost:{port}", 200, "the page opened as localhost"),
            # localhost and 127.0.0.1 are two origins to a browser, so this is a page on
            # one posting to the other, never the dashboard's own page.
            (here, f"http://localhost:{port}", 403, "same port, other spelling"),
            (here, "http://localhost:9999", 403, "another local dev server"),
            (here, "http://127.0.0.1:9999", 403, "another local port"),
            (here, "http://localhost", 403, "port 80"),
            (here, "https://evil.example", 403, "remote origin"),
        ]
        try:
            for host, origin, expected, why in cases:
                with self.subTest(why=why):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
                    conn.request(
                        "POST",
                        "/api/notify",
                        body=b'{"session_id":"aaaaaaaa"}',
                        headers={"Host": host, "Origin": origin, "Content-Type": "text/plain"},
                    )
                    response = conn.getresponse()
                    self.assertEqual(expected, response.status)
                    response.read()
                    conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def _options_requested(self, os_name: str, exclusive_option: int) -> list[int]:
        """Socket options the listener asks for under a given configured OS."""
        options: list[int] = []
        real_setsockopt = socket.socket.setsockopt

        def traced_setsockopt(sock: Any, level: int, option: int, value: Any) -> Any:
            options.append(option)
            return real_setsockopt(sock, level, option, value)

        with (
            mock.patch.object(socket.socket, "setsockopt", traced_setsockopt),
            mock.patch.object(socket, "SO_EXCLUSIVEADDRUSE", exclusive_option, create=True),
            # The fake option number is rejected by the OS, so that path warns;
            # silence it here.
            mock.patch.object(runtime_io, "diag"),
        ):
            httpd = make_server(application=_application(os_name))
            httpd.server_close()
        return options

    def test_reuse_and_exclusive_options_are_never_both_requested(self) -> None:
        # Winsock rejects SO_REUSEADDR on a socket that already carries
        # SO_EXCLUSIVEADDRUSE (WSAEINVAL 10022), so these are complements of one
        # decision, not independent switches. Taking reuse from the config while
        # taking exclusivity from the host's socket module set BOTH on a Windows
        # host running a posix-configured application, and every bind there died
        # — including the two-server and health-stamp contracts below, which say
        # nothing about ports and were failing on Windows for this reason alone.
        exclusive = 0xFFFB
        posix = self._options_requested("posix", exclusive)
        windows = self._options_requested("nt", exclusive)

        self.assertIn(socket.SO_REUSEADDR, posix)
        self.assertNotIn(exclusive, posix)

        self.assertIn(exclusive, windows)
        self.assertNotIn(socket.SO_REUSEADDR, windows)

    def test_exclusive_port_option_is_requested_before_bind(self) -> None:
        # Clearing SO_REUSEADDR stops Compass hijacking someone else's port;
        # SO_EXCLUSIVEADDRUSE is what stops anyone hijacking Compass's. Only
        # meaningful if it is applied before bind(). The config has to say "nt"
        # for the option to be in play at all, so the assertion holds on every
        # host rather than only on Windows runners.
        order: list[str] = []
        real_setsockopt = socket.socket.setsockopt
        real_bind = socket.socket.bind

        def traced_setsockopt(self: Any, level: int, option: int, value: Any) -> Any:
            order.append(f"setsockopt:{option}")
            return real_setsockopt(self, level, option, value)

        def traced_bind(self: Any, address: Any) -> Any:
            order.append("bind")
            return real_bind(self, address)

        with (
            mock.patch.object(socket.socket, "setsockopt", traced_setsockopt),
            mock.patch.object(socket.socket, "bind", traced_bind),
            mock.patch.object(socket, "SO_EXCLUSIVEADDRUSE", 0xFFFB, create=True),
            # The fake option number is rejected by the OS, so that path warns;
            # silence it here.
            mock.patch.object(runtime_io, "diag"),
        ):
            httpd = make_server(application=_application("nt"))
            httpd.server_close()

        self.assertIn("setsockopt:65531", order)
        self.assertEqual("bind", order[-1], "options must be set before bind()")
        self.assertLess(order.index("setsockopt:65531"), order.index("bind"))

    def test_shutdown_endpoint_answers_before_it_stops_the_server(self) -> None:
        for body in (b"", b"x" * (1024 * 1024)):
            with self.subTest(size=len(body)):
                self.assert_shutdown_stops_server(body)

    def assert_shutdown_stops_server(self, body: bytes) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            conn.request("POST", "/api/shutdown", body=body)
            response = conn.getresponse()
            # This proves the client gets a 200 and that the server actually
            # stops (via the join/is_alive check below) — it does not pin how
            # shutdown is implemented, e.g. that it must run on its own thread.
            self.assertEqual(200, response.status)
            self.assertEqual(b'{"ok":true,"stopping":true}', response.read())
            conn.close()
            thread.join(timeout=WAIT_SEC)
            self.assertFalse(thread.is_alive(), "serve_forever did not return")
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_shutdown_still_runs_when_the_client_drops_during_the_reply(self) -> None:
        handler: Any = object.__new__(http_api._RequestHandler)
        handler.server = mock.Mock()
        handler.headers = _headers({"Content-Length": "0"})
        handler.rfile = io.BytesIO()
        handler.wfile = mock.Mock()
        stopped = threading.Event()
        handler.server.shutdown.side_effect = stopped.set
        with mock.patch.object(handler, "_send", side_effect=BrokenPipeError):
            handler._shutdown()
        self.assertTrue(stopped.wait(WAIT_SEC), "the failed reply cancelled the shutdown")
        handler.server.shutdown.assert_called_once_with()

    def test_shutdown_endpoint_refuses_a_cross_site_post(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            conn.request(
                "POST",
                "/api/shutdown",
                body=b"",
                headers={"Content-Length": "0", "Sec-Fetch-Site": "cross-site"},
            )
            response = conn.getresponse()
            self.assertEqual(403, response.status)
            response.read()
            conn.close()
            # Still serving: a refused stop must not stop anything.
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            conn.request("GET", "/api/health")
            self.assertEqual(200, conn.getresponse().status)
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


class AllowedHostTest(RuntimeTestCase):
    # Expectations come from the requested exact-name contract, not a URL builder.
    # Removing admission, broadening membership, or skipping authority validation
    # must respectively break the acceptance, rebinding, and malformed-input rows.
    def _handler(
        self,
        host: str,
        origin: str | None = None,
        *,
        bound: str = "0.0.0.0",
        method: str = "GET",
        path: str = "/api/data",
    ) -> Any:
        handler: Any = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = host
        if origin is not None:
            handler.headers["Origin"] = origin
        handler.command = method
        handler.path = path
        handler.client_address = ("127.0.0.1", 12345)
        handler.server = SimpleNamespace(
            bound_host=bound,
            server_port=8000,
            application=SimpleNamespace(
                config=SimpleNamespace(allowed_hosts=("vm.exe.xyz", "other.exe.xyz"))
            ),
        )
        return handler

    def _raw_response(self, request: bytes, *, observation: Any = None) -> tuple[int, bytes]:
        """Parse and dispatch real HTTP bytes without needing a listening socket."""
        handler = self._handler("vm.exe.xyz")
        with config_patch(allowed_hosts=("vm.exe.xyz", "other.exe.xyz")):
            handler.server.application = build_app()
        handler.server.page_bytes = PAGE_BYTES
        handler.server.injected_page_bytes = PAGE_BYTES
        handler.server.observation = observation
        handler.rfile = io.BytesIO(request)
        handler.wfile = io.BytesIO()
        handler.connection = SimpleNamespace()
        handler.handle_one_request()
        response = handler.wfile.getvalue()
        return int(response.split(b" ", 2)[1]), response.partition(b"\r\n\r\n")[2]

    def test_page_capability_is_only_delivered_to_a_direct_loopback_reader(self) -> None:
        raw = b"<!doctype html><html><head></head><body>board</body></html>"
        injected = cli.inject_focus_capability(raw, "a" * 64)
        for peer, host, extra, expected in (
            ("127.0.0.1", "127.0.0.1:8000", "", injected),
            (
                "127.0.0.1",
                "127.0.0.1:8000",
                "Sec-Fetch-Site: cross-site\r\nSec-Fetch-Mode: navigate\r\nSec-Fetch-Dest: document\r\n",
                injected,
            ),
            ("192.0.2.1", "vm.exe.xyz:8000", "", raw),
            ("127.0.0.1", "vm.exe.xyz:8000", "", raw),
            ("127.0.0.1", "127.0.0.1:8000", "Forwarded: for=192.0.2.1\r\n", raw),
        ):
            with self.subTest(peer=peer, host=host, extra=extra):
                handler = self._handler(host, path="/")
                handler.client_address = (peer, 12345)
                handler.server.page_bytes = raw
                handler.server.injected_page_bytes = injected
                handler.rfile = io.BytesIO(
                    f"GET / HTTP/1.1\r\nHost: {host}\r\n{extra}\r\n".encode()
                )
                handler.wfile = io.BytesIO()
                handler.connection = SimpleNamespace()
                handler.handle_one_request()
                response = handler.wfile.getvalue()
                self.assertIn(b" 200 ", response.split(b"\r\n", 1)[0])
                self.assertEqual(expected, response.partition(b"\r\n\r\n")[2])

    def test_allowed_host_and_origin(self) -> None:
        for host, origin in (
            ("vm.exe.xyz", None),
            ("other.exe.xyz", "https://other.exe.xyz"),
            ("vm.exe.xyz:8000", "http://vm.exe.xyz:8000"),
            ("vm.exe.xyz", "https://vm.exe.xyz"),
            ("vm.exe.xyz", "http://vm.exe.xyz:8000"),
        ):
            with self.subTest(host=host, origin=origin):
                self.assertTrue(self._handler(host, origin)._local_ok())

    def test_case_and_one_trailing_dot(self) -> None:
        for host, origin in (
            ("VM.Exe.XYZ.", "https://vm.exe.xyz"),
            ("vm.exe.xyz:8000", "http://VM.EXE.XYZ.:8000"),
            ("VM.EXE.XYZ.:443", "https://VM.EXE.XYZ."),
        ):
            with self.subTest(host=host, origin=origin):
                self.assertTrue(self._handler(host, origin)._local_ok())

    def test_ports(self) -> None:
        for host, origin, expected in (
            ("vm.exe.xyz:8000", None, True),
            ("vm.exe.xyz:80", "http://vm.exe.xyz", False),
            ("vm.exe.xyz:443", "https://vm.exe.xyz", True),
            ("vm.exe.xyz", "https://vm.exe.xyz:443", True),
            ("vm.exe.xyz:8000", "https://vm.exe.xyz:8000", False),
            ("vm.exe.xyz:9000", None, False),
            ("vm.exe.xyz:9000", "https://vm.exe.xyz:9000", False),
            ("vm.exe.xyz:8000", "https://vm.exe.xyz", False),
            ("vm.exe.xyz", "https://vm.exe.xyz:8000", False),
            ("vm.exe.xyz:80", "https://vm.exe.xyz:80", False),
            ("vm.exe.xyz:443", "http://vm.exe.xyz:443", False),
            ("vm.exe.xyz:0", None, False),
            ("vm.exe.xyz:65536", None, False),
            ("vm.exe.xyz:", None, False),
            ("vm.exe.xyz:abc", None, False),
            ("vm.exe.xyz:080", None, False),
            ("vm.exe.xyz:08000", None, False),
            ("vm.exe.xyz:00443", None, False),
            ("vm.exe.xyz", "http://vm.exe.xyz:080", False),
            ("vm.exe.xyz", "http://vm.exe.xyz:08000", False),
            ("vm.exe.xyz", "https://vm.exe.xyz:00443", False),
            ("vm.exe.xyz", "https://vm.exe.xyz:0", False),
        ):
            with self.subTest(host=host, origin=origin):
                self.assertEqual(expected, self._handler(host, origin)._local_ok())

    def test_other_names_and_suffix_tricks(self) -> None:
        for name in (
            "evil.com",
            "sub.vm.exe.xyz",
            "evil-vm.exe.xyz",
            "vm.exe.xyz.evil.com",
            "vm.exe.xyz..",
            "vm.exe.xyz%2e",
            "vm.exe.xyz,evil.com",
        ):
            with self.subTest(name=name):
                self.assertFalse(self._handler(name)._local_ok())
                self.assertFalse(self._handler("vm.exe.xyz", "https://" + name)._local_ok())

    def test_userinfo_and_malformed_authorities(self) -> None:
        for authority in (
            "evil.com@vm.exe.xyz",
            "vm.exe.xyz@evil.com",
            "user:pass@vm.exe.xyz",
            "[vm.exe.xyz]",
            "vm.exe.xyz/path",
            "vm.exe.xyz?x",
            "vm.exe.xyz#x",
            "vm.exe.xyz\\evil.com",
            "vm.exe.xyz\t",
            "vm.exe.xyz\n",
            "vm.exe.xyz:\uff14\uff14\uff13",
        ):
            with self.subTest(authority=authority):
                self.assertFalse(self._handler(authority)._local_ok())
                self.assertFalse(self._handler("vm.exe.xyz", "https://" + authority)._local_ok())

    def test_origin_scheme_and_same_authority(self) -> None:
        for origin in (
            "",
            "null",
            "ftp://vm.exe.xyz",
            "ws://vm.exe.xyz",
            "//vm.exe.xyz",
            "https://vm.exe.xyz/",
            "https://vm.exe.xyz?",
            "https://vm.exe.xyz#",
            "https://other.exe.xyz",
            "http://127.0.0.1:8000",
            "https://vm.exe.xyz:bad",
        ):
            with self.subTest(origin=origin):
                self.assertFalse(self._handler("vm.exe.xyz", origin)._local_ok())
        self.assertFalse(self._handler("127.0.0.1:8000", "http://vm.exe.xyz:8000")._local_ok())

    def test_duplicate_headers_are_refused(self) -> None:
        for field, extra in (("Host", "evil.com"), ("Origin", "https://evil.com")):
            with self.subTest(field=field):
                handler = self._handler("vm.exe.xyz", "https://vm.exe.xyz")
                handler.headers[field] = extra
                self.assertFalse(handler._local_ok())

    def test_allowing_localhost_keeps_loopback_origin_rules(self) -> None:
        handler = self._handler("localhost:8000", "https://localhost:8000")
        handler.server.application.config.allowed_hosts = ("localhost", "vm.exe.xyz")
        self.assertFalse(handler._local_ok())
        handler.headers.replace_header("Origin", "http://localhost:8000")
        self.assertTrue(handler._local_ok())

    def test_loopback_bind_admits_allowed_names_and_nothing_wider(self) -> None:
        # A login proxy on this machine connects over loopback, so a trusted name needs no
        # wider bind; an unlisted name and a remote address literal stay refused.
        for bound in ("127.0.0.1", "127.0.0.2", "127.255.255.254", "::1", "localhost"):
            with self.subTest(bound=bound):
                self.assertTrue(self._handler("vm.exe.xyz", bound=bound)._local_ok())
                self.assertTrue(self._handler("localhost:8000", bound=bound)._local_ok())
                self.assertFalse(self._handler("evil.example", bound=bound)._local_ok())
                self.assertFalse(self._handler("192.0.2.1:8000", bound=bound)._local_ok())

    def _signed_in(
        self,
        host: str = "vm.exe.xyz",
        emails: tuple[str, ...] = ("reader@example.com",),
        *,
        peer: str = "127.0.0.1",
        proxy: str = "exe.dev",
        users: tuple[str, ...] = ("reader@example.com",),
        bound: str = "0.0.0.0",
        method: str = "POST",
    ) -> Any:
        # A browser sends Origin on a same-origin POST and not on a same-origin GET.
        origin = "https://" + host.partition(":")[0] if method == "POST" else None
        handler = self._handler(host, origin, bound=bound, method=method)
        handler.headers["Sec-Fetch-Site"] = "same-origin"
        handler.headers["X-Forwarded-For"] = "198.51.100.7"
        for address in emails:
            handler.headers["X-ExeDev-Email"] = address
        handler.client_address = (peer, 12345)
        handler.server.application.config.login_proxy = proxy
        handler.server.application.config.allowed_users = users
        return handler

    def test_a_listed_reader_signed_in_through_the_proxy_reaches_reader_routes(self) -> None:
        for address in ("reader@example.com", "Reader@Example.COM", " reader@example.com\t"):
            with self.subTest(address=address):
                handler = self._signed_in(emails=(address,))
                self.assertTrue(handler._signed_in_reader())
                self.assertTrue(handler._reader_resource_ok())
                # The desktop, terminal and status-line routes stay this machine's alone.
                self.assertFalse(handler._loopback_resource_ok())

    def test_a_signed_in_reader_is_refused_whenever_any_part_does_not_hold(self) -> None:
        for label, handler in (
            ("unlisted reader", self._signed_in(emails=("other@example.com",))),
            ("no header", self._signed_in(emails=())),
            ("two headers", self._signed_in(emails=("reader@example.com", "reader@example.com"))),
            ("two addresses", self._signed_in(emails=("reader@example.com, a@example.com",))),
            ("unreadable address", self._signed_in(emails=("<reader@example.com>",))),
            ("remote peer", self._signed_in(peer="192.0.2.10")),
            ("container peer", self._signed_in(peer="172.17.0.2")),
            ("loopback Host", self._signed_in(host="127.0.0.1:8000")),
            ("unlisted name", self._signed_in(host="evil.example")),
            ("wrong named port", self._signed_in(host="vm.exe.xyz:9999")),
            ("no proxy configured", self._signed_in(proxy="")),
            ("unknown proxy", self._signed_in(proxy="cloudflare")),
            ("no readers configured", self._signed_in(users=())),
        ):
            with self.subTest(label):
                self.assertFalse(handler._signed_in_reader())
                self.assertFalse(handler._reader_resource_ok())

    def test_a_signed_in_reader_still_needs_the_board_origin_and_fetch_metadata(self) -> None:
        for label, change in (
            ("foreign origin", ("Origin", "https://evil.example")),
            ("no origin", ("Origin", None)),
            ("cross-site", ("Sec-Fetch-Site", "cross-site")),
            ("same-site", ("Sec-Fetch-Site", "same-site")),
            ("typed or bookmarked", ("Sec-Fetch-Site", "none")),
            ("no fetch metadata", ("Sec-Fetch-Site", None)),
        ):
            with self.subTest(label):
                handler = self._signed_in()
                name, value = change
                del handler.headers[name]
                if value is not None:
                    handler.headers[name] = value
                self.assertTrue(handler._signed_in_reader())
                self.assertFalse(handler._reader_resource_ok())

    def test_a_signed_in_reader_on_either_bind_needs_same_origin_fetch_metadata_on_a_get(
        self,
    ) -> None:
        # The GET routes carry no Origin, so fetch metadata is what tells the board's own fetch
        # from a top-level link on another site that the proxy's sign-in cookie rides along with.
        for bound in ("127.0.0.1", "0.0.0.0"):
            for site, admitted in (("same-origin", True), ("none", False), (None, False)):
                with self.subTest(bound=bound, site=site):
                    handler = self._signed_in(bound=bound, method="GET")
                    del handler.headers["Sec-Fetch-Site"]
                    if site is not None:
                        handler.headers["Sec-Fetch-Site"] = site
                    self.assertTrue(handler._signed_in_reader())
                    self.assertIs(handler._reader_resource_ok(), admitted)

    def test_loopback_proxy_does_not_grant_local_only_access(self) -> None:
        # Removing the authority check would authenticate the proxy's socket.
        for host, origin, expected in (
            ("vm.exe.xyz", "https://vm.exe.xyz", False),
            ("127.0.0.1:8000", "http://127.0.0.1:8000", True),
            ("127.0.0.2:8000", "http://127.0.0.2:8000", True),
            ("localhost:8000", "http://localhost:8000", True),
            ("[::1]:8000", "http://[::1]:8000", True),
        ):
            with self.subTest(host=host):
                handler = self._handler(host, origin, method="POST")
                handler.headers["Sec-Fetch-Site"] = "same-origin"
                self.assertTrue(handler._local_ok())
                self.assertEqual(expected, handler._loopback_resource_ok())

    def test_named_mutations_require_origin_even_with_referer(self) -> None:
        # Restoring the absent-Origin early return must fail every mutation row.
        for method, expected in (
            ("GET", True),
            ("HEAD", True),
            ("POST", False),
            ("PUT", False),
            ("PATCH", False),
            ("DELETE", False),
            ("OPTIONS", False),
        ):
            for referer in (None, "https://vm.exe.xyz/", "https://evil.example/"):
                with self.subTest(method=method, referer=referer):
                    handler = self._handler("vm.exe.xyz", method=method)
                    if referer is not None:
                        handler.headers["Referer"] = referer
                    self.assertEqual(expected, handler._local_ok())

    def test_named_origin_scheme_and_port_are_pinned(self) -> None:
        # Allowing HTTP's default or HTTPS on the backend port breaks these rows.
        for origin, expected in (
            ("http://vm.exe.xyz", False),
            ("http://vm.exe.xyz:80", False),
            ("http://vm.exe.xyz:8000", True),
            ("http://vm.exe.xyz:443", False),
            ("https://vm.exe.xyz", True),
            ("https://vm.exe.xyz:443", True),
            ("https://vm.exe.xyz:8000", False),
            ("https://vm.exe.xyz:80", False),
        ):
            with self.subTest(origin=origin):
                self.assertEqual(
                    expected, self._handler("vm.exe.xyz", origin, method="POST")._local_ok()
                )

    def test_named_http_default_is_refused_even_when_listening_on_80(self) -> None:
        for origin in ("http://vm.exe.xyz", "http://vm.exe.xyz:80"):
            with self.subTest(origin=origin):
                handler = self._handler("vm.exe.xyz", origin, method="POST")
                handler.server.server_port = 80
                self.assertFalse(handler._local_ok())

    def test_named_https_default_is_independent_of_listening_port(self) -> None:
        for port in (80, 443, 8000):
            for origin in ("https://vm.exe.xyz", "https://vm.exe.xyz:443"):
                with self.subTest(port=port, origin=origin):
                    handler = self._handler("vm.exe.xyz", origin, method="POST")
                    handler.server.server_port = port
                    self.assertTrue(handler._local_ok())

    def test_absolute_form_requires_matching_authority_for_every_method(self) -> None:
        # Removing the request-target check must admit the mismatched targets.
        for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            for host, target, expected in (
                ("vm.exe.xyz", "http://evil.com/api/data", False),
                ("vm.exe.xyz", "https://other.exe.xyz/api/data", False),
                ("vm.exe.xyz:8000", "http://vm.exe.xyz:443/api/data", False),
                ("vm.exe.xyz", "http://VM.EXE.XYZ./api/data", True),
                ("vm.exe.xyz:8000", "http://vm.exe.xyz:8000/api/data", True),
                ("127.0.0.1:8000", "http://evil.com/api/data", False),
                ("localhost:8000", "http://LOCALHOST:8000/api/data", True),
            ):
                with self.subTest(method=method, host=host, target=target):
                    origin = "http://vm.exe.xyz:8000" if host == "vm.exe.xyz:8000" else None
                    if host == "vm.exe.xyz":
                        origin = "https://vm.exe.xyz"
                    self.assertEqual(
                        expected,
                        self._handler(host, origin, method=method, path=target)._local_ok(),
                    )

    def test_named_zero_port_is_refused_even_with_zero_listening_port(self) -> None:
        for host, origin in (
            ("vm.exe.xyz:0", None),
            ("vm.exe.xyz", "http://vm.exe.xyz:0"),
        ):
            with self.subTest(host=host, origin=origin):
                handler = self._handler(host, origin)
                handler.server.server_port = 0
                self.assertFalse(handler._local_ok())

    def test_absolute_form_compares_ip_values_and_effective_ports(self) -> None:
        # Textual IP/port comparison breaks the equivalent-authority acceptance rows.
        for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            for host, target, expected in (
                ("127.0.0.1:80", "http://127.0.0.1/", True),
                ("127.0.0.1", "http://127.0.0.1:80/", True),
                ("127.0.0.1:443", "https://127.0.0.1/", True),
                ("127.0.0.1", "https://127.0.0.1:443/", True),
                ("[::1]:80", "http://[0:0:0:0:0:0:0:1]/", True),
                ("[0:0:0:0:0:0:0:1]", "http://[::1]:80/", True),
                ("127.0.0.1:8000 \t", "http://127.0.0.1:8000/", True),
                ("[::1]:8000\t ", "http://[::1]:8000/", True),
                ("127.0.0.1:80", "http://127.0.0.2/", False),
                ("127.0.0.1:80", "http://localhost/", False),
                ("127.0.0.1:80", "http://evil.com/", False),
                ("127.0.0.1:8000", "http://127.0.0.1/", False),
                ("127.0.0.1:80", "https://127.0.0.1/", False),
                ("127.0.0.1:80", "http://127.0.0.1:abc/", False),
                ("127.0.0.1:80", "http://127.0.0.1:65536/", False),
                ("127.0.0.1:65536", "http://127.0.0.1:65536/", False),
                ("127.0.0.1:80", "http://user@127.0.0.1/", False),
            ):
                with self.subTest(method=method, host=host, target=target):
                    handler = self._handler(host, method=method, path=target)
                    handler.server.server_port = 80
                    self.assertEqual(expected, handler._local_ok())

    def test_ip_literal_origin_names_the_host(self) -> None:
        for host, origin, expected in (
            # A page's Origin is the authority it was served from, which is the Host its own
            # requests carry; an Origin on another port is another page.
            ("127.0.0.1:9999", "http://127.0.0.1:8000", False),
            ("192.168.0.2:9999", "http://192.168.0.2:8000", False),
            ("192.168.0.2:8000", "http://192.168.0.2:8000", True),
            ("[::1]:8000", "http://[::1]:8000", True),
            ("192.168.0.2:8000", "https://192.168.0.2:8000", False),
            ("192.168.0.2:8000", "http://192.168.0.2", False),
            ("0.0.0.0:8000", None, False),
            ("224.0.0.1:8000", None, False),
        ):
            with self.subTest(host=host, origin=origin):
                self.assertEqual(expected, self._handler(host, origin)._local_ok())

    def test_cross_site_post_stays_blocked(self) -> None:
        handler = self._handler("vm.exe.xyz", "https://vm.exe.xyz")
        handler.headers["Sec-Fetch-Site"] = "cross-site"
        handler.headers["Sec-Fetch-Mode"] = "navigate"
        handler.headers["Sec-Fetch-Dest"] = "document"
        self.assertFalse(handler._local_ok())
        self.assertTrue(handler._local_ok(allow_cross_site_navigation=True))

    def test_raw_named_requests_enforce_origin_and_target_authority(self) -> None:
        for request, expected in (
            (b"GET / HTTP/1.1\r\nHost: vm.exe.xyz\r\n\r\n", 200),
            (b"GET / HTTP/1.1\r\n\r\n", 403),
            (b"GET http://evil.com/ HTTP/1.1\r\nHost: vm.exe.xyz\r\n\r\n", 403),
            (b"GET http://VM.EXE.XYZ./ HTTP/1.1\r\nHost: vm.exe.xyz\r\n\r\n", 200),
            (
                b"POST /api/notify HTTP/1.1\r\nHost: vm.exe.xyz\r\nContent-Length: 2\r\n\r\n{}",
                403,
            ),
            (
                (
                    b"POST /api/notify HTTP/1.1\r\nHost: vm.exe.xyz\r\n"
                    b"Referer: https://vm.exe.xyz/\r\nContent-Length: 2\r\n\r\n{}"
                ),
                403,
            ),
            (
                (
                    b"POST /api/notify HTTP/1.1\r\nHost: vm.exe.xyz\r\n"
                    b"Origin: http://vm.exe.xyz\r\nContent-Length: 2\r\n\r\n{}"
                ),
                403,
            ),
            (
                (
                    b"POST /api/notify HTTP/1.1\r\nHost: vm.exe.xyz:8000\r\n"
                    b"Origin: http://vm.exe.xyz:8000\r\nContent-Length: 2\r\n\r\n{}"
                ),
                200,
            ),
            (
                (
                    b"POST /api/notify HTTP/1.1\r\nHost: vm.exe.xyz\r\n"
                    b"Origin: https://vm.exe.xyz\r\nContent-Length: 2\r\n\r\n{}"
                ),
                200,
            ),
            (
                (
                    b"POST http://evil.com/api/notify HTTP/1.1\r\nHost: vm.exe.xyz\r\n"
                    b"Origin: https://vm.exe.xyz\r\nContent-Length: 2\r\n\r\n{}"
                ),
                403,
            ),
        ):
            with self.subTest(request=request):
                self.assertEqual(expected, self._raw_response(request)[0])

    def test_raw_absolute_form_accepts_equivalent_ip_authorities(self) -> None:
        # The IPv4 listener can receive IPv6 authorities in the HTTP bytes.
        for request, expected in (
            (b"GET http://127.0.0.1/ HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n", 200),
            (b"GET http://[0:0:0:0:0:0:0:1]/ HTTP/1.1\r\nHost: [::1]:80\r\n\r\n", 200),
            (b"GET http://[::1]:80/ HTTP/1.1\r\nHost: [0:0:0:0:0:0:0:1]\r\n\r\n", 200),
            (b"GET http://127.0.0.1:8000/ HTTP/1.1\r\nHost: 127.0.0.1:8000 \t\r\n\r\n", 200),
            (b"GET http://127.0.0.2/ HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n", 403),
            (b"GET http://127.0.0.1:abc/ HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n", 403),
            (b"GET http://127.0.0.1:65536/ HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n", 403),
        ):
            with self.subTest(request=request):
                self.assertEqual(expected, self._raw_response(request)[0])

    def test_raw_proxy_requests_cannot_change_local_settings_or_consent(self) -> None:
        for path, body in (
            (b"/api/settings", b'{"values":{"analyze_prompt_bytes":1000}}'),
            (b"/api/summary", b'{"harness":"claude","sid":"abcdef12"}'),
            (b"/api/reading", b'{"consent":"off","press":true,"observer_model":1}'),
        ):
            with self.subTest(path=path):
                request = (
                    b"POST " + path + b" HTTP/1.1\r\nHost: vm.exe.xyz\r\n"
                    b"Origin: https://vm.exe.xyz\r\nSec-Fetch-Site: same-origin\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
                )
                self.assertEqual(403, self._raw_response(request)[0])

    def test_raw_named_event_requests_reach_the_real_capability_check(self) -> None:
        coordinator = observation_module.Observation(build_app())
        body = b'{"v":1,"event":"turn_started","session_id":"abcdef12-3456-7890-abcd-ef1234567890"}'
        for token, expected in (
            (None, 403),
            ("invalid", 403),
            (coordinator.capability("claude"), 200),
        ):
            with self.subTest(expected=expected, missing=token is None):
                capability = b"X-Compass-Capability: " + token.encode() + b"\r\n" if token else b""
                request = (
                    b"POST /api/events/claude HTTP/1.1\r\nHost: vm.exe.xyz\r\n"
                    b"Origin: https://vm.exe.xyz\r\n"
                    + capability
                    + b"Content-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )
                status, reply = self._raw_response(request, observation=coordinator)
                self.assertEqual(expected, status)
                if expected == 200:
                    self.assertEqual({"ok": True, "outcome": "accepted"}, json.loads(reply))
                else:
                    self.assertEqual([], coordinator.overlays_for("claude", "abcdef12"))

    def test_allowed_host_over_loopback_socket(self) -> None:
        with config_patch(allowed_hosts=("vm.exe.xyz",)):
            application = build_app()
            coordinator = observation_module.Observation(application)
            httpd = make_server(host="127.0.0.1", application=application, observation=coordinator)
        # Exercise remote admission without opening a non-loopback listener.
        httpd.bound_host = "0.0.0.0"
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            for method, path, headers, expected in (
                ("GET", "/", {"Host": "vm.exe.xyz"}, 200),
                (
                    "POST",
                    "/api/notify",
                    {"Host": "vm.exe.xyz", "Origin": "https://vm.exe.xyz"},
                    200,
                ),
                ("POST", "/api/notify", {"Host": "vm.exe.xyz", "Origin": "https://evil.com"}, 403),
                (
                    "POST",
                    "/api/notify",
                    {
                        "Host": "vm.exe.xyz",
                        "Origin": "https://vm.exe.xyz",
                        "Sec-Fetch-Site": "cross-site",
                    },
                    403,
                ),
                (
                    "POST",
                    "/api/events/claude",
                    {"Host": "vm.exe.xyz", "Origin": "https://vm.exe.xyz"},
                    403,
                ),
                (
                    "POST",
                    "/api/events/claude",
                    {
                        "Host": "vm.exe.xyz",
                        "Origin": "https://vm.exe.xyz",
                        "X-Compass-Capability": "invalid",
                    },
                    403,
                ),
                (
                    "POST",
                    "/api/events/claude",
                    {
                        "Host": "vm.exe.xyz",
                        "Origin": "https://vm.exe.xyz",
                        "X-Compass-Capability": coordinator.capability("claude"),
                    },
                    200,
                ),
            ):
                with self.subTest(method=method, path=path, headers=headers):
                    conn = http.client.HTTPConnection(
                        "127.0.0.1", httpd.server_port, timeout=WAIT_SEC
                    )
                    try:
                        body = (
                            b'{"v":1,"event":"turn_started","session_id":"abcdef12-3456-7890-abcd-ef1234567890"}'
                            if path == "/api/events/claude"
                            else b"{}"
                            if method == "POST"
                            else None
                        )
                        conn.request(method, path, body=body, headers=headers)
                        response = conn.getresponse()
                        self.assertEqual(expected, response.status)
                        reply = response.read()
                        if path == "/api/events/claude" and expected == 200:
                            self.assertEqual({"ok": True, "outcome": "accepted"}, json.loads(reply))
                    finally:
                        conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


class _StubPrototype:
    """Answers every terminal route, so a test sees only whether admission let it through."""

    def state(self, _port: int) -> dict[str, Any]:
        return {"state": "viewed"}

    def view(self, _port: int) -> dict[str, Any]:
        return {"state": "viewed", "text": "terminal text"}

    def resolve_session(self, _port: int, _session: str) -> dict[str, Any]:
        return {"state": "registered"}

    def probe_unregistered(self) -> dict[str, Any]:
        return {"state": "refused", "reason": "unregistered-origin"}

    def stop(self) -> None:
        return None


# What each legitimate caller sends, written from the caller rather than from the gate: the
# page's same-origin fetch and POST and its terminal WebSocket (frontend/src/api/client.ts,
# frontend/src/terminal/useTerminalOwner.ts), and the hooks, MCP server, terminal client and
# tmux registration client, which send a Host and nothing else.
_PAGE_FETCH = (
    ("Host", "127.0.0.1:8000"),
    ("Sec-Fetch-Site", "same-origin"),
    ("Sec-Fetch-Mode", "cors"),
    ("Sec-Fetch-Dest", "empty"),
)
_PAGE_POST = (*_PAGE_FETCH, ("Origin", "http://127.0.0.1:8000"))
_PAGE_SOCKET = (
    ("Host", "127.0.0.1:8000"),
    ("Origin", "http://127.0.0.1:8000"),
    ("Sec-Fetch-Site", "same-origin"),
    ("Sec-Fetch-Mode", "websocket"),
    ("Sec-Fetch-Dest", "websocket"),
)
_LOCAL_CLIENT = (("Host", "127.0.0.1:8000"),)


class AdmissionHeaderTest(unittest.TestCase):
    """Admission reads one value per header, and a loopback-only route is never proxied.

    `headers.get` answers with the FIRST of a repeated field, so a loopback `Host` written
    ahead of an allowed name read as a loopback request while a proxy that checks the last
    `Host` read it as the name. A request only ever carries one of these fields.
    """

    ADMISSION = ("Host", "Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest")

    def _handler(
        self,
        headers: tuple[tuple[str, str], ...],
        *,
        bound: str = "127.0.0.1",
        peer: str = "127.0.0.1",
        method: str = "GET",
    ) -> Any:
        handler: Any = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        for name, value in headers:
            handler.headers[name] = value
        handler.command = method
        handler.path = "/api/data"
        handler.client_address = (peer, 12345)
        handler.server = SimpleNamespace(
            bound_host=bound,
            server_port=8000,
            application=SimpleNamespace(config=SimpleNamespace(allowed_hosts=("vm.exe.xyz",))),
        )
        return handler

    def test_every_ordinary_caller_is_still_admitted_to_loopback_only_routes(self) -> None:
        for name, headers, method in (
            ("page fetch", _PAGE_FETCH, "GET"),
            ("page post", _PAGE_POST, "POST"),
            ("page terminal socket", _PAGE_SOCKET, "GET"),
            ("hook, MCP or terminal client", _LOCAL_CLIENT, "POST"),
            ("terminal client read", _LOCAL_CLIENT, "GET"),
            (
                "page on localhost",
                (("Host", "localhost:8000"), ("Origin", "http://localhost:8000")),
                "POST",
            ),
            ("page on ::1", (("Host", "[::1]:8000"), ("Origin", "http://[::1]:8000")), "POST"),
        ):
            for bound in ("127.0.0.1", "0.0.0.0"):
                with self.subTest(caller=name, bound=bound):
                    handler = self._handler(headers, bound=bound, method=method)
                    self.assertTrue(handler._local_ok())
                    self.assertTrue(handler._loopback_resource_ok())

    def test_a_repeated_admission_header_is_refused_whatever_the_bind(self) -> None:
        for bound in ("127.0.0.1", "0.0.0.0"):
            for field in self.ADMISSION:
                with self.subTest(bound=bound, field=field):
                    repeated = dict(_PAGE_POST)[field]
                    handler = self._handler(
                        (*_PAGE_POST, (field, repeated)), bound=bound, method="POST"
                    )
                    self.assertFalse(handler._local_ok())
                    self.assertFalse(handler._loopback_resource_ok())

    def test_a_loopback_host_cannot_mask_a_second_named_host(self) -> None:
        handler = self._handler(
            (("Host", "127.0.0.1:8000"), ("Host", "vm.exe.xyz")),
            bound="0.0.0.0",
            method="POST",
        )
        self.assertFalse(handler._local_ok())
        self.assertFalse(handler._loopback_resource_ok())

    def test_a_combined_admission_value_is_refused(self) -> None:
        for field in self.ADMISSION:
            with self.subTest(field=field):
                value = dict(_PAGE_POST)[field]
                headers = tuple(
                    (name, f"{value}, {value}" if name == field else current)
                    for name, current in _PAGE_POST
                )
                self.assertFalse(self._handler(headers, method="POST")._local_ok())

    def test_a_forwarded_request_never_reaches_a_loopback_only_route(self) -> None:
        for name, value in (
            ("Forwarded", "for=127.0.0.1"),
            ("X-Forwarded-For", "127.0.0.1"),
            ("X-Forwarded-Host", "127.0.0.1:8000"),
            ("X-Forwarded-Proto", "http"),
            ("X-Forwarded-Port", "8000"),
            ("X-Real-IP", "127.0.0.1"),
            ("Via", "1.1 proxy"),
        ):
            for caller in (_PAGE_FETCH, _LOCAL_CLIENT):
                with self.subTest(header=name, caller=caller):
                    handler = self._handler((*caller, (name, value)))
                    # The board-wide routes are unchanged: a proxy was never refused there.
                    self.assertTrue(handler._local_ok())
                    self.assertFalse(handler._loopback_resource_ok())

    def test_a_browser_origin_must_name_the_host_it_was_sent_to(self) -> None:
        for host, origin, expected in (
            ("127.0.0.1:8000", "http://10.0.0.99:8000", False),
            ("10.0.0.5:8000", "http://10.0.0.99:8000", False),
            ("127.0.0.1:8000", "http://localhost:8000", False),
            ("localhost:8000", "http://127.0.0.1:8000", False),
            ("127.0.0.1:8000", "http://[::1]:8000", False),
            ("127.0.0.1", "http://127.0.0.1:8000", False),
            ("10.0.0.5:8000", "http://10.0.0.5:8000", True),
            ("127.0.0.1:8000", "http://127.0.0.1:8000", True),
            ("LOCALHOST:8000", "http://localhost:8000", True),
            ("[::1]:8000", "http://[::1]:8000", True),
        ):
            with self.subTest(host=host, origin=origin):
                handler = self._handler(
                    (("Host", host), ("Origin", origin)),
                    bound="0.0.0.0",
                    method="POST",
                )
                self.assertEqual(expected, handler._local_ok())

    def test_an_origin_carries_only_a_scheme_and_an_authority(self) -> None:
        for origin in (
            "http://user@127.0.0.1:8000",
            "http://user:pass@127.0.0.1:8000",
            "http://127.0.0.1:8000/",
            "http://127.0.0.1:8000/path",
            "http://127.0.0.1:8000?",
            "http://127.0.0.1:8000?x=1",
            "http://127.0.0.1:8000#",
            "http://127.0.0.1:8000#x",
            "http://127.0.0.1:8000;p",
        ):
            with self.subTest(origin=origin):
                handler = self._handler(
                    (("Host", "127.0.0.1:8000"), ("Origin", origin)), method="POST"
                )
                self.assertFalse(handler._local_ok())


class LoopbackOnlyRouteTest(unittest.TestCase):
    """The terminal routes and `/api/observe` answer only a loopback page or process."""

    READS = ("/api/interaction/state", "/api/interaction/view", "/api/observe?harness=claude&sid=s")

    def _status(
        self,
        request: bytes,
        *,
        peer: str = "127.0.0.1",
        bound: str = "127.0.0.1",
        bridge: bool = True,
    ) -> int:
        handler: Any = http_api._RequestHandler.__new__(http_api._RequestHandler)
        with config_patch(allowed_hosts=("vm.exe.xyz",)):
            application = build_app()
        handler.server = SimpleNamespace(
            bound_host=bound,
            server_port=8000,
            application=application,
            page_bytes=PAGE_BYTES,
            observation=None,
            interaction_prototype=_StubPrototype() if bridge else None,
        )
        handler.client_address = (peer, 12345)
        handler.rfile = io.BytesIO(request)
        handler.wfile = io.BytesIO()
        handler.connection = SimpleNamespace()
        handler.handle_one_request()
        return int(handler.wfile.getvalue().split(b" ", 2)[1])

    @staticmethod
    def _get(path: str, *headers: tuple[str, str]) -> bytes:
        lines = [f"GET {path} HTTP/1.1", *(f"{name}: {value}" for name, value in headers)]
        return ("\r\n".join(lines) + "\r\n\r\n").encode()

    @staticmethod
    def _post(path: str, *headers: tuple[str, str]) -> bytes:
        lines = [f"POST {path} HTTP/1.1", "Content-Length: 2"]
        lines += [f"{name}: {value}" for name, value in headers]
        return ("\r\n".join(lines) + "\r\n\r\n{}").encode()

    def test_the_page_and_a_local_client_still_reach_the_terminal(self) -> None:
        for headers in (_PAGE_FETCH, _LOCAL_CLIENT):
            with self.subTest(headers=headers):
                self.assertEqual(200, self._status(self._get("/api/interaction/state", *headers)))
                status = self._status(
                    self._get("/api/interaction/origin?harness=claude&sid=s", *headers)
                )
                self.assertEqual(200, status)
        self.assertEqual(
            200,
            self._status(self._post("/api/interaction/probe-unregistered", *_LOCAL_CLIENT)),
        )
        self.assertEqual(
            200, self._status(self._post("/api/interaction/probe-unregistered", *_PAGE_POST))
        )

    def test_a_peer_on_the_network_is_refused(self) -> None:
        host = ("Host", "10.0.0.5:8000")
        wildcard = "0.0.0.0"
        for path in self.READS:
            with self.subTest(path=path):
                status = self._status(self._get(path, host), peer="10.0.0.5", bound=wildcard)
                self.assertEqual(403, status)
        status = self._status(
            self._post("/api/interaction/probe-unregistered", host),
            peer="10.0.0.5",
            bound=wildcard,
        )
        self.assertEqual(403, status)

    def test_an_allowed_name_through_a_loopback_proxy_is_refused(self) -> None:
        name = (("Host", "vm.exe.xyz"), ("Sec-Fetch-Site", "same-origin"))
        for path in self.READS:
            with self.subTest(path=path):
                status = self._status(self._get(path, *name), bound="0.0.0.0")
                self.assertEqual(403, status)
        post = self._post(
            "/api/interaction/probe-unregistered", *name, ("Origin", "https://vm.exe.xyz")
        )
        self.assertEqual(403, self._status(post, bound="0.0.0.0"))

    def test_a_navigation_another_local_port_or_a_proxy_is_refused(self) -> None:
        host = ("Host", "127.0.0.1:8000")
        navigate = (("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Dest", "document"))
        for label, headers in (
            ("cross-site tab", (("Sec-Fetch-Site", "cross-site"), *navigate)),
            ("typed into a tab", (("Sec-Fetch-Site", "none"), *navigate)),
            ("frame", (("Sec-Fetch-Site", "same-origin"), ("Sec-Fetch-Dest", "iframe"))),
            ("another local port", (("Sec-Fetch-Site", "same-site"),)),
            ("a proxy", (("X-Forwarded-For", "203.0.113.9"),)),
        ):
            for path in self.READS:
                with self.subTest(caller=label, path=path):
                    self.assertEqual(403, self._status(self._get(path, host, *headers)))
        proxied = self._post(
            "/api/interaction/probe-unregistered",
            *_PAGE_POST,
            ("X-Forwarded-For", "203.0.113.9"),
        )
        self.assertEqual(403, self._status(proxied))

    def test_a_disabled_terminal_says_so_rather_than_refusing(self) -> None:
        # Whether the terminal is on is a fact about the whole run, so a reader the loopback
        # guard would refuse is still told it is off, and the page says "disabled" rather
        # than "local request failed".
        origin = "/api/interaction/origin?harness=claude&sid=s"
        proxied = (*_PAGE_FETCH, ("X-Forwarded-For", "203.0.113.9"))
        self.assertEqual(404, self._status(self._get(origin, *proxied), bridge=False))
        self.assertEqual(403, self._status(self._get(origin, *proxied)))
        post = self._post(
            "/api/interaction/probe-unregistered", *_PAGE_POST, ("X-Forwarded-For", "203.0.113.9")
        )
        self.assertEqual(404, self._status(post, bridge=False))
        self.assertEqual(403, self._status(post))


def _raw_responses(request: bytes) -> tuple[list[int], Any]:
    """Parse and answer raw request bytes on one handler, as the server's own loop would."""
    handler: Any = http_api._RequestHandler.__new__(http_api._RequestHandler)
    handler.server = SimpleNamespace(
        bound_host="127.0.0.1",
        server_port=8000,
        application=build_app(),
        page_bytes=PAGE_BYTES,
        observation=None,
        interaction_prototype=None,
    )
    handler.client_address = ("127.0.0.1", 12345)
    handler.rfile = io.BytesIO(request)
    handler.wfile = io.BytesIO()
    handler.connection = SimpleNamespace()
    stopped = time.monotonic()
    with mock.patch.object(time, "monotonic", lambda: stopped):
        handler.handle()
    statuses = re.findall(rb"^HTTP/1\.[01] (\d{3})", handler.wfile.getvalue(), re.MULTILINE)
    return [int(status) for status in statuses], handler


class ResponseDisconnectTest(unittest.TestCase):
    def _handler(self, failure: Exception) -> Any:
        handler: Any = object.__new__(http_api._RequestHandler)
        handler.server = mock.Mock()
        handler.rfile = io.BytesIO(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        handler.wfile = mock.Mock()
        handler.wfile.write.side_effect = [None, None, failure]
        handler._paseo_keep_alive = lambda: True
        handler.do_GET = lambda: handler._send(
            b"x" * (2 * http_api.WRITE_SLICE_BYTES + 1), "text/plain"
        )
        return handler

    def test_a_reader_leaving_mid_response_gets_one_quiet_line_and_no_second_reply(self) -> None:
        for error in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            with self.subTest(error=error):
                handler = self._handler(error())
                with contextlib.redirect_stderr(io.StringIO()) as log:
                    handler.handle()
                self.assertEqual(
                    log.getvalue().splitlines(), ["Client disconnected during response."]
                )
                self.assertTrue(handler.close_connection)
                handler.server.paseo_slots.release.assert_called_once_with()
                writes = [call.args[0] for call in handler.wfile.write.call_args_list]
                self.assertEqual(len(writes), 3)
                self.assertTrue(writes[0].startswith(b"HTTP/1.0 200"))
                self.assertEqual(writes[1:], [b"x" * http_api.WRITE_SLICE_BYTES] * 2)

    def test_a_reader_can_still_see_an_unrelated_response_failure(self) -> None:
        handler = self._handler(OSError("unexpected write failure"))
        with self.assertRaisesRegex(OSError, "unexpected write failure"):
            handler.handle()


class HeaderLineTest(unittest.TestCase):
    """A header line the parser cannot read refuses the request.

    The standard library stops parsing at a line like `Name : value` and leaves every later
    header in the message payload, where the gate never looks. RFC 9112 section 5.1 asks for a
    400 on whitespace before the colon.
    """

    HEALTH = b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:8000\r\n"

    def test_a_hidden_header_is_not_skipped(self) -> None:
        statuses, handler = _raw_responses(
            self.HEALTH + b"X : y\r\nSec-Fetch-Site: cross-site\r\n\r\n"
        )
        self.assertEqual([400], statuses)
        self.assertTrue(handler.close_connection)
        hidden_framing = (
            b"POST /api/no-such-route HTTP/1.1\r\nHost: 127.0.0.1:8000\r\n"
            b"X : y\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n"
        )
        self.assertEqual([400], _raw_responses(hidden_framing)[0])

    def test_ordinary_header_lines_are_still_read(self) -> None:
        for extra in (
            b"User-Agent: curl/8.7.1\r\nAccept: */*\r\n",
            b"X-Empty:\r\n",
            b"X-Folded: one\r\n two\r\n",
        ):
            with self.subTest(extra=extra):
                self.assertEqual([200], _raw_responses(self.HEALTH + extra + b"\r\n")[0])


class TransferEncodingTest(unittest.TestCase):
    """A POST body is framed by Content-Length alone; a transfer coding is refused.

    Read as the old route read it, a chunked body counted as zero bytes and the route ran on
    an empty payload. Closing on refusal keeps chunk bytes out of the next request.
    """

    def _responses(self, request: bytes) -> tuple[list[int], Any]:
        return _raw_responses(request)

    def test_a_post_with_a_transfer_coding_is_refused_and_its_connection_closed(self) -> None:
        for framing in (
            b"Transfer-Encoding: chunked\r\n",
            b"Transfer-Encoding: chunked\r\nContent-Length: 2\r\n",
            b"Content-Length: 2\r\nTransfer-Encoding: identity\r\n",
        ):
            with self.subTest(framing=framing):
                request = (
                    b"POST /api/no-such-route HTTP/1.1\r\nHost: 127.0.0.1:8000\r\n"
                    + framing
                    + b"\r\n2\r\n{}\r\n0\r\n\r\n"
                )
                statuses, handler = self._responses(request)
                self.assertEqual([501], statuses)
                self.assertTrue(handler.close_connection)

    def test_a_content_length_post_is_still_routed(self) -> None:
        request = (
            b"POST /api/no-such-route HTTP/1.1\r\nHost: 127.0.0.1:8000\r\n"
            b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}"
        )
        statuses, _handler = self._responses(request)
        self.assertEqual([404], statuses)


class ConnectionBoundTest(unittest.TestCase):
    """Every connection holds a thread, so connections are capped and a silent one ends."""

    # Measures idle and blocked-reader timeouts and slow-reader delivery on real sockets.
    REAL_TIME_TESTS = True

    def _serve(self, limit: int) -> http_api.CompassHTTPServer:
        bounded = type("Bounded", (http_api.CompassHTTPServer,), {"CONNECTION_LIMIT": limit})
        httpd: http_api.CompassHTTPServer = bounded(("127.0.0.1", 0), build_app(), PAGE_BYTES)
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()

        def stop() -> None:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

        self.addCleanup(stop)
        return httpd

    def _connect(self, httpd: http_api.CompassHTTPServer, timeout: float) -> socket.socket:
        client = socket.create_connection(("127.0.0.1", httpd.server_port), timeout=timeout)
        self.addCleanup(client.close)
        return client

    def _health_eventually(self, httpd: http_api.CompassHTTPServer) -> int:
        deadline = time.monotonic() + WAIT_SEC
        status = 0
        while time.monotonic() < deadline:
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5.0)
            try:
                connection.request("GET", "/api/health")
                status = connection.getresponse().status
            except (OSError, http.client.HTTPException):
                status = 0
            finally:
                connection.close()
            if status == 200:
                break
            time.sleep(0.05)
        return status

    def test_a_connection_over_the_limit_is_refused_at_once(self) -> None:
        httpd = self._serve(1)
        held = self._connect(httpd, WAIT_SEC)
        # A refusal is written as soon as the connection is accepted. Queued behind the held
        # one instead, it would wait out the whole idle timeout and then be served.
        refused = self._connect(httpd, 5.0)
        head = refused.recv(256)
        self.assertIn(b" 503 ", head.split(b"\r\n", 1)[0])
        self.assertIn(b"\r\nRetry-After: 1\r\n", head)
        held.close()
        self.assertEqual(200, self._health_eventually(httpd))

    def test_an_idle_connection_is_closed_and_returns_its_slot(self) -> None:
        with mock.patch.object(http_api._RequestHandler, "timeout", 0.3):
            httpd = self._serve(1)
            idle = self._connect(httpd, 5.0)
            self.assertEqual(b"", idle.recv(1), "the server must end a connection that is silent")
            self.assertEqual(200, self._health_eventually(httpd))

    def test_the_shipped_handler_ends_a_silent_connection(self) -> None:
        self.assertIsNotNone(http_api._RequestHandler.timeout)

    def _serve_page(self, page: bytes, limit: int = 64) -> http_api.CompassHTTPServer:
        bounded = type("Bounded", (http_api.CompassHTTPServer,), {"CONNECTION_LIMIT": limit})
        httpd: http_api.CompassHTTPServer = bounded(("127.0.0.1", 0), build_app(), page)
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()

        def stop() -> None:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

        self.addCleanup(stop)
        return httpd

    def _ask_for_the_page(self, httpd: http_api.CompassHTTPServer) -> socket.socket:
        client = self._connect(httpd, WAIT_SEC)
        client.sendall(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{httpd.server_port}\r\n\r\n".encode())
        return client

    @unittest.skip("flaky: skipped until fixed, see docs/flaky-tests.md")
    def test_a_slow_reader_receives_the_whole_page(self) -> None:
        # About 800 KB/s: the page takes five seconds, twice the timeout, so one write of the
        # whole body (one sendall, which the timeout bounds as a whole) cuts it short, while each
        # 64 KiB slice gets its own wait. The reader's receive buffer is kept small: macOS loopback
        # otherwise buffers megabytes, so a whole-body write returned early and the test could not
        # tell the two apart, and it frees send space in uneven steps (one slice measured over 1 s
        # on Python 3.15 against the 1 s timeout first used here). Measured with a 32 KiB buffer
        # on 3.12 and 3.15: slices peak near 0.4 s; a whole-body write is cut off at 1 s and 2.5 s.
        with mock.patch.object(http_api._RequestHandler, "timeout", 2.5):
            httpd = self._serve_page(b"x" * 4_000_000)
            client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.addCleanup(client.close)
            client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32_768)
            client.settimeout(WAIT_SEC)
            client.connect(("127.0.0.1", httpd.server_port))
            client.sendall(
                f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{httpd.server_port}\r\n\r\n".encode()
            )
            received = bytearray()
            while chunk := client.recv(16_384):
                received.extend(chunk)
                time.sleep(0.02)
        head, _, body = bytes(received).partition(b"\r\n\r\n")
        declared = re.search(rb"Content-Length: (\d+)", head)
        assert declared is not None
        self.assertEqual(int(declared.group(1)), len(body))

    def test_a_reader_that_never_reads_is_dropped_and_frees_its_slot(self) -> None:
        with mock.patch.object(http_api._RequestHandler, "timeout", 0.5):
            httpd = self._serve_page(b"x" * 16_000_000, limit=1)
            self._ask_for_the_page(httpd)
            started = time.monotonic()
            self.assertEqual(200, self._health_eventually(httpd))
        self.assertLess(time.monotonic() - started, 10.0)


class PaseoConnectionTest(RuntimeTestCase):
    # Measures idle expiry and the read deadline on a reused socket.
    REAL_TIME_TESTS = True
    MARK = b"X-Compass-Client: paseo\r\n"
    KEEP = b"Connection: keep-alive\r\n"
    OPT_IN = MARK + KEEP
    SAVE = b'{"harness":"claude","sid":"aaaaaaaa","goal":"Ship it","expected_revision":0,"expected_resume_id":"aaaaaaaa-full"}'

    def setUp(self) -> None:
        super().setUp()
        home = self.enterContext(tempfile.TemporaryDirectory())
        config, state = make_runtime(
            claude_ids=("aaaaaaaa-full", "bbbbbbbb-full", "cccccccc-full"),
            state_home=home,
            state_dir=Path(home),
            annotations_enabled=True,
        )
        self.httpd = make_server(application=cli.build_application(config, state, clock=time.time))
        thread = threading.Thread(target=poll_fast(self.httpd), daemon=True)
        thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.httpd.shutdown)
        self.host = f"Host: 127.0.0.1:{self.httpd.server_port}\r\n".encode()

    def connect(self) -> socket.socket:
        client = socket.create_connection(("127.0.0.1", self.httpd.server_port), timeout=2)
        self.addCleanup(client.close)
        return client

    def health(self, headers: bytes = OPT_IN) -> bytes:
        return b"GET /api/health HTTP/1.1\r\n" + self.host + headers + b"\r\n"

    def save(self, framing: bytes, headers: bytes = OPT_IN) -> bytes:
        return (
            b"POST /api/annotate HTTP/1.1\r\n"
            + self.host
            + headers
            + b"Content-Type: application/json\r\n"
            + framing
            + b"\r\n"
            + self.SAVE
        )

    def reply(self, client: socket.socket, *, kept: bool = True, status: int = 200) -> Any:
        with http.client.HTTPResponse(client) as response:
            response.begin()
            self.assertEqual(status, response.status)
            self.assertEqual(10, response.version)
            self.assertEqual(kept, response.getheader("Connection") == "keep-alive")
            body = response.read()
            self.assertEqual([str(len(body))], response.headers.get_all("Content-Length"))
            return json.loads(body)

    def verified(self) -> socket.socket:
        client = self.connect()
        client.sendall(self.health())
        self.assertTrue(self.reply(client)["ok"])
        return client

    def test_a_reader_changing_consent_does_not_see_the_previous_keep_result(self) -> None:
        client = self.verified()

        def reading(status: int, **fields: Any) -> Any:
            body = json.dumps({"press": True, "observer_model": 1, **fields}).encode()
            client.sendall(
                b"POST /api/reading HTTP/1.1\r\n"
                + self.host
                + self.OPT_IN
                + b"Content-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            return self.reply(client, status=status)

        keep = reading(422, harness="claude", sid="aaaaaaaa", settle_through=1)
        self.assertEqual("refused", keep["settled"])
        setting = reading(200, consent="on")
        self.assertTrue(setting["reading"]["consent"])
        self.assertNotIn("settled", setting)

    def test_a_reader_cannot_start_a_request_while_the_board_is_stopping(self) -> None:
        client = self.verified()
        self.httpd.shutdown()
        self.assertGreaterEqual(self.httpd.socket.fileno(), 0)
        client.sendall(self.health())
        self.assertEqual(b"", client.recv(1))

    def test_a_reader_saves_a_goal_on_the_board_the_plugin_checked(self) -> None:
        client = self.verified()
        client.sendall(
            b"GET /api/paseo/checks?session=claude%3Aaaaaaaaa HTTP/1.1\r\n"
            + self.host
            + self.OPT_IN
            + b"\r\n"
        )
        self.assertEqual("claude:aaaaaaaa", self.reply(client)["checks"][0]["session"])
        client.sendall(self.health())
        self.assertEqual(self.httpd.server_port, self.reply(client)["port"])
        client.sendall(self.save(f"Content-Length: {len(self.SAVE)}\r\n".encode()))
        self.assertEqual(1, self.reply(client)["saved_revision"])
        client.sendall(self.health())
        self.assertTrue(self.reply(client)["ok"])

    def test_a_browser_or_a_reader_without_both_headers_gets_one_response(self) -> None:
        for headers in (
            self.KEEP,
            self.MARK,
            self.MARK + b"Connection: close\r\n",
            self.KEEP + b"X-Compass-Client: other\r\n",
            self.OPT_IN + self.MARK,
            self.OPT_IN + b"Connection: close\r\n",
            self.OPT_IN + b"Sec-Fetch-Mode: cors\r\n",
            self.OPT_IN + b"Origin: http://" + self.host.removeprefix(b"Host: "),
            self.OPT_IN + b"User-Agent: Mozilla/5.0\r\n",
            self.OPT_IN + b"Via: proxy\r\n",
        ):
            with self.subTest(headers=headers), self.connect() as client:
                client.sendall(self.health(headers))
                self.assertTrue(self.reply(client, kept=False)["ok"])
                self.assertEqual(b"", client.recv(1))
        # A later request must opt in again, even when it was already buffered.
        client = self.connect()
        client.sendall(self.health() + self.health(self.KEEP))
        with client.makefile("rb") as stream:
            responses = stream.read(8192)
        self.assertEqual(2, responses.count(b"HTTP/1.0 200 "))
        self.assertEqual(1, responses.count(b"Connection: keep-alive"))

    def test_a_remote_reader_cannot_reuse_a_connection_with_a_loopback_host(self) -> None:
        self.httpd.bound_host = "0.0.0.0"
        finish = self.httpd.finish_request

        def remote(request: Any, address: Any) -> None:
            finish(request, ("192.0.2.10", address[1]))

        with mock.patch.object(self.httpd, "finish_request", remote), self.connect() as client:
            client.sendall(self.health())
            self.assertTrue(self.reply(client, kept=False)["ok"])
            self.assertEqual(b"", client.recv(1))

    def test_a_reader_cannot_reuse_a_connection_via_a_different_host_or_http_version(self) -> None:
        request = self.health()
        for other in (
            request.replace(b"127.0.0.1:", b"localhost:"),
            request.replace(b"HTTP/1.1", b"HTTP/1.0"),
        ):
            with self.subTest(other=other), self.connect() as client:
                client.sendall(other)
                self.assertTrue(self.reply(client, kept=False)["ok"])
                self.assertEqual(b"", client.recv(1))

    def test_a_reader_cannot_pass_a_body_with_a_health_check(self) -> None:
        for framing in (b"Content-Length: 1\r\n", b"Transfer-Encoding: chunked\r\n"):
            with self.subTest(framing=framing), self.verified() as client:
                client.sendall(self.health(self.OPT_IN + framing) + b"x")
                with http.client.HTTPResponse(client) as response:
                    response.begin()
                    self.assertEqual(400, response.status)
                    response.read()
                self.assertEqual(b"", client.recv(1))

    def test_a_reader_gets_no_further_replies_after_the_board_stops(self) -> None:
        client = self.verified()
        self.httpd.shutdown()
        self.httpd.server_close()
        client.sendall(self.health())
        self.assertEqual(b"", client.recv(1))

    def test_a_reader_gets_one_reply_when_the_route_skips_the_body_or_stops_the_board(self) -> None:
        app = self.httpd.application
        app.config = dataclasses.replace(app.config, ask_enabled=False)
        for path, body, code in ((b"/api/ask", b"{}", 503), (b"/api/shutdown", b"", 200)):
            with self.subTest(path=path), self.verified() as client:
                client.sendall(
                    b"POST "
                    + path
                    + b" HTTP/1.1\r\n"
                    + self.host
                    + self.OPT_IN
                    + f"Content-Length: {len(body)}\r\n\r\n".encode()
                    + body
                )
                with http.client.HTTPResponse(client) as response:
                    response.begin()
                    self.assertEqual(code, response.status)
                    self.assertTrue(response.will_close)
                    response.read()
                self.assertEqual(b"", client.recv(1))

    def test_a_reader_gets_a_new_slot_after_an_idle_plugin_disconnects(self) -> None:
        self.assertEqual(5, runtime_config.PASEO_IDLE_SEC)
        with (
            mock.patch.object(runtime_config, "PASEO_IDLE_SEC", 0.25),
            mock.patch.object(self.httpd, "handle_error") as error,
        ):
            clients = [self.verified() for _ in range(8)]
            for client in clients:
                self.assertEqual(b"", client.recv(1))
            error.assert_not_called()
            self.verified()

    def test_many_plugin_readers_hold_at_most_eight_sockets_and_threads(self) -> None:
        threads: list[threading.Thread] = []
        serve = self.httpd.process_request_thread

        def tracked(request: Any, address: Any) -> None:
            threads.append(threading.current_thread())
            serve(request, address)

        with mock.patch.object(self.httpd, "process_request_thread", tracked):
            clients = [self.verified() for _ in range(8)]
            for _ in range(16):
                client = self.connect()
                client.sendall(self.health())
                self.assertTrue(self.reply(client, kept=False)["ok"])
                self.assertEqual(b"", client.recv(1))
                clients.append(client)
            for thread in threads[8:]:
                thread.join(1)
            self.assertEqual(8, sum(thread.is_alive() for thread in threads))
            ended, _, _ = select.select(clients, [], [], 0)
            self.assertEqual(8, len(clients) - len(ended))
            clients[0].sendall(self.health())
            self.assertTrue(self.reply(clients[0])["ok"])
            clients[0].close()
            threads[0].join(1)
            self.verified()

    def assert_post_refused(
        self, client: socket.socket, request: bytes, status: int, retry: str = ""
    ) -> None:
        client.sendall(request)
        client.shutdown(socket.SHUT_WR)
        with http.client.HTTPResponse(client) as response:
            response.begin()
            self.assertEqual(status, response.status)
            self.assertTrue(response.will_close)
            response.read()
            if retry:
                self.assertIn(retry, response.reason)
        self.assertEqual(b"", client.recv(1))

    def test_a_reader_cannot_stop_the_board_with_an_incomplete_request(self) -> None:
        self.assert_shutdown_refused((b"3",), b"{}", 400, "Resend the full body")

    def test_a_reader_cannot_stop_the_board_with_an_oversized_request(self) -> None:
        self.assert_shutdown_refused(
            (b"1048577", b"9" * 5000), b"", 413, "Send an empty body to stop the board"
        )

    def assert_shutdown_refused(
        self, lengths: tuple[bytes, ...], body: bytes, status: int, retry: str
    ) -> None:
        state = self.httpd.application.state
        stream = state.streams.register(limit=1)
        assert stream is not None
        ask = runtime_asks.PendingAsk(
            harness="claude",
            session_id="aaaaaaaa",
            project="repo",
            question="Ship it?",
            options=("Yes", "No"),
            created=time.time(),
        )
        self.assertTrue(state.asks.register(ask, limit=1, deadline=60, retention=60))
        for length in lengths:
            with self.subTest(digits=len(length)), self.connect() as client:
                request = (
                    b"POST /api/shutdown HTTP/1.1\r\n"
                    + self.host
                    + b"Content-Length: "
                    + length
                    + b"\r\n\r\n"
                    + body
                )
                self.assert_post_refused(client, request, status, retry)
                self.assertFalse(stream.closed)
                self.assertIs(ask, state.asks.get(ask.id))
                self.assertFalse(ask.resolved)
                self.verified()

    def test_a_reader_can_save_a_goal_with_spaces_or_tabs_around_the_length(self) -> None:
        length = str(len(self.SAVE)).encode()
        for sid, value in (
            (b"aaaaaaaa", length + b" "),
            (b"bbbbbbbb", length + b"\t"),
            (b"cccccccc", b" " + length + b" \t"),
        ):
            with self.subTest(value=value), self.connect() as client:
                request = self.save(b"Content-Length: " + value + b"\r\n", headers=b"")
                client.sendall(request.replace(b"aaaaaaaa", sid))
                self.assertEqual(1, self.reply(client, kept=False)["saved_revision"])
        app = self.httpd.application
        self.assertEqual(3, len(annotation_file.active(app.config, app.state)))

    def test_a_reader_cannot_save_a_short_or_ambiguously_framed_goal(self) -> None:
        length = f"Content-Length: {len(self.SAVE)}\r\n".encode()
        short = f"Content-Length: {len(self.SAVE) + 1}\r\n".encode()
        digits = str(len(self.SAVE)).encode()
        for framing in (
            short,
            length + length,
            length.replace(b": ", b": +"),
            length.replace(digits, digits[:1] + b" " + digits[1:]),
            length + b"\t\r\n",
            b"",
        ):
            retry = (
                "Resend the full body"
                if framing == short
                else "Send one Content-Length header with the byte count in decimal digits"
            )
            for connect, headers in (
                (self.connect, b""),
                (self.connect, self.OPT_IN),
                (self.verified, self.OPT_IN),
                (self.verified, b""),
            ):
                with (
                    self.subTest(framing=framing, start=connect.__name__, headers=headers),
                    connect() as client,
                ):
                    self.assert_post_refused(client, self.save(framing, headers), 400, retry)
        app = self.httpd.application
        self.assertEqual((), annotation_file.active(app.config, app.state))

    def test_a_reader_gets_a_transfer_coding_refusal_before_or_after_health(self) -> None:
        for length in (b"", f"Content-Length: {len(self.SAVE)}\r\n".encode()):
            request = self.save(b"Transfer-Encoding: chunked\r\n" + length)
            for connect in (self.connect, self.verified):
                with self.subTest(length=length, start=connect.__name__), connect() as client:
                    self.assert_post_refused(client, request, 501)
        app = self.httpd.application
        self.assertEqual((), annotation_file.active(app.config, app.state))

    def test_a_readers_next_request_still_has_header_and_body_deadlines(self) -> None:
        with mock.patch.object(http_api._RequestHandler, "REQUEST_DEADLINE_SEC", 0.4):
            for opening in (
                b"GET /api/health HTTP/1.1\r\nX-Slow: ",
                self.save(b"Content-Length: 4096\r\n"),
            ):
                with self.subTest(opening=opening), self.verified() as client:
                    client.sendall(opening)
                    self.assertEqual(b"", client.recv(1))

    def test_a_reader_still_gets_a_full_read_deadline_after_waiting_between_requests(self) -> None:
        with mock.patch.object(http_api._RequestHandler, "REQUEST_DEADLINE_SEC", 0.4):
            client = self.verified()
            time.sleep(0.6)
            client.sendall(self.health())
            self.assertTrue(self.reply(client)["ok"])


class RequestDeadlineTest(unittest.TestCase):
    """The whole request, line, headers and body, arrives within one deadline or its slot goes.

    The per-wait socket timeout alone let a peer that sent one byte inside every wait keep its
    connection, and enough of them held every slot, `--stop` and `--status` included. Both
    bounds are shrunk here; the peer's byte interval sits inside the per-wait timeout, so only
    the whole-request deadline can end it.
    """

    # Measures request deadlines against trickling peers and stream heartbeats.
    REAL_TIME_TESTS = True

    PER_WAIT = 0.25
    DEADLINE = 0.6
    TRICKLE_EVERY = 0.08

    def setUp(self) -> None:
        for name, value in (("timeout", self.PER_WAIT), ("REQUEST_DEADLINE_SEC", self.DEADLINE)):
            patcher = mock.patch.object(http_api._RequestHandler, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _serve(self, limit: int = 1) -> http_api.CompassHTTPServer:
        bounded = type("Bounded", (http_api.CompassHTTPServer,), {"CONNECTION_LIMIT": limit})
        httpd: http_api.CompassHTTPServer = bounded(("127.0.0.1", 0), build_app(), PAGE_BYTES)
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()

        def stop() -> None:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

        self.addCleanup(stop)
        return httpd

    def _trickle(self, httpd: http_api.CompassHTTPServer, opening: bytes) -> threading.Event:
        """Send `opening`, then one byte per TRICKLE_EVERY until the server closes the socket.

        Returns an event set once the server has closed it. The peer keeps sending for the
        whole test otherwise, so a slot it still holds is never freed by the peer giving up.
        """
        client = socket.create_connection(("127.0.0.1", httpd.server_port), timeout=WAIT_SEC)
        self.addCleanup(client.close)
        client.sendall(opening)
        closed = threading.Event()
        stop = threading.Event()

        def run() -> None:
            while not stop.wait(self.TRICKLE_EVERY):
                try:
                    client.sendall(b"a")
                    readable, _, _ = select.select([client], [], [], 0)
                    if readable and not client.recv(1):
                        break
                except OSError:
                    break
            if not stop.is_set():
                closed.set()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()

        def end() -> None:
            stop.set()
            thread.join(timeout=2)

        self.addCleanup(end)
        return closed

    def _health_within(self, httpd: http_api.CompassHTTPServer, seconds: float) -> int:
        deadline = time.monotonic() + seconds
        status = 0
        while time.monotonic() < deadline:
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5.0)
            try:
                connection.request("GET", "/api/health")
                status = connection.getresponse().status
            except (OSError, http.client.HTTPException):
                status = 0
            finally:
                connection.close()
            if status == 200:
                break
            time.sleep(0.05)
        return status

    def _assert_the_slot_comes_back(self, opening: bytes) -> None:
        httpd = self._serve()
        closed = self._trickle(httpd, opening)
        self.assertTrue(
            closed.wait(WAIT_SEC), "a peer still trickling must be closed at the deadline"
        )
        self.assertEqual(200, self._health_within(httpd, WAIT_SEC))

    def test_a_peer_trickling_its_headers_is_closed_and_its_slot_admits_another(self) -> None:
        self._assert_the_slot_comes_back(b"GET /api/health HTTP/1.1\r\nX-Slow: ")

    def test_a_peer_trickling_its_request_line_is_closed(self) -> None:
        self._assert_the_slot_comes_back(b"GET /api/health")

    def test_a_peer_trickling_a_declared_body_is_closed_and_its_slot_admits_another(
        self,
    ) -> None:
        def opening(port: int) -> bytes:
            return (
                f"POST /api/usage HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                "Content-Type: application/json\r\nContent-Length: 4096\r\n\r\n"
            ).encode()

        httpd = self._serve()
        closed = self._trickle(httpd, opening(httpd.server_port))
        self.assertTrue(closed.wait(WAIT_SEC), "a body still trickling must be cut off")
        self.assertEqual(200, self._health_within(httpd, WAIT_SEC))

    def test_a_slow_but_honest_request_is_still_answered(self) -> None:
        # Each pause sits inside the per-wait timeout and the whole request inside the deadline,
        # so the server sees a request that took longer than one wait and still finishes it.
        # Wider figures than the class's: here a pause that a busy machine stretches past the
        # per-wait timeout fails the test, where a trickling peer is cut off either way.
        self.PER_WAIT, self.DEADLINE, self.TRICKLE_EVERY = 0.5, 1.5, 0.2
        self.setUp()
        httpd = self._serve()
        client = socket.create_connection(("127.0.0.1", httpd.server_port), timeout=WAIT_SEC)
        self.addCleanup(client.close)
        for piece in (
            b"GET /api/health HTTP/1.1\r\n",
            f"Host: 127.0.0.1:{httpd.server_port}\r\n".encode(),
            b"Accept: application/json\r\n",
            b"\r\n",
        ):
            client.sendall(piece)
            time.sleep(self.TRICKLE_EVERY)
        self.assertIn(b" 200 ", client.recv(256).split(b"\r\n", 1)[0])

    def test_an_event_stream_outlives_the_deadline(self) -> None:
        # The deadline bounds reading the request. A stream only writes after that, so it
        # keeps sending heartbeats long after the deadline has passed.
        httpd = self._serve(limit=4)
        httpd.application.config = dataclasses.replace(
            httpd.application.config, stream_heartbeat_sec=0.1
        )
        connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
        self.addCleanup(connection.close)
        connection.request("GET", "/api/stream")
        response = connection.getresponse()
        self.assertEqual(200, response.status)
        opened = time.monotonic()
        while time.monotonic() - opened < 2 * self.DEADLINE:
            self.assertTrue(response.readline(), "the stream ended before the client did")


class VerificationFixTest(unittest.TestCase):
    """Regressions found by the adversarial pass that tried to refute the fixes."""

    NOW = 1_700_000_000.0

    FUTURE = NOW + 86_400

    def test_origin_with_an_implicit_default_port(self) -> None:
        # Browsers omit the port when it is the scheme default, so
        # "http://localhost" is legitimate for a server on port 80.
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.headers = email.message.Message()
        handler.headers["Host"] = "localhost"
        handler.headers["Origin"] = "http://localhost"
        handler.server = mock.Mock(server_port=80)
        self.assertTrue(handler._local_ok())
        handler.server = mock.Mock(server_port=4553)
        self.assertFalse(handler._local_ok())


BODY_READS = {"_read_body", "_drain_body"}
REPLIES = {"_send", "send_error", "send_response", "send_response_only", "wfile"}


def own_step(node: ast.AST) -> str | None:
    """The name in `self.<name>`, or None for any other expression."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return node.attr if node.value.id == "self" else None
    return None


def either(first: bool | None, second: bool | None) -> bool | None:
    """The state after two paths join: read only if every path that gets here had read."""
    if first is None:
        return second
    return first if second is None else first and second


class _BodyFlow:
    """Whether the request body is gone at each reply, along each path through one method.

    A state is True once every path to here has read or drained the body. `None` means no path
    gets here. `enters` is what each step was called with, and `leaves` what it hands back.

    Not followed: `getattr(self, ...)` and a helper handed `self`, so a reply made either way
    is not seen. A read inside a lambda or a comprehension counts as run.
    """

    def __init__(self, methods: dict[str, str]) -> None:
        self.trees = {
            name: ast.parse(textwrap.dedent(source)).body[0] for name, source in methods.items()
        }
        self.enters: dict[str, bool] = {}
        self.leaves: dict[str, bool] = dict.fromkeys(self.trees, True)
        self.unread: dict[str, set[str]] = {}
        self.returns: list[bool] = []

    def walk(self, name: str, body: list[ast.stmt], read: bool | None) -> bool | None:
        for node in body:
            if read is None:
                return None
            read = self.statement(name, node, read)
        return read

    def statement(self, name: str, node: ast.stmt, read: bool) -> bool | None:
        if isinstance(node, ast.If):
            test = self.look(name, node.test, read)
            # The arm a caller that has already read takes starts as read.
            flag = ast.unparse(node.test)
            taken = self.walk(name, node.body, test or flag == "body_read")
            return either(taken, self.walk(name, node.orelse, test or flag == "not body_read"))
        if isinstance(node, ast.Try):
            return self.attempt(name, node, read)
        if isinstance(node, (ast.For, ast.While, ast.FunctionDef)):
            return self.aside(name, node, read)
        if isinstance(node, ast.Match):
            # Every arm starts from the subject, and no arm running is always a path.
            read = self.look(name, node.subject, read)
            after: bool | None = read
            for case in node.cases:
                if case.guard:
                    self.look(name, case.guard, read)
                after = either(after, self.walk(name, case.body, read))
            return after
        if isinstance(node, ast.With):
            for item in node.items:
                read = self.look(name, item.context_expr, read)
            return self.walk(name, node.body, read)
        read = self.look(name, node, read)
        if isinstance(node, ast.Return):
            self.returns.append(read)
        return None if isinstance(node, (ast.Return, ast.Raise)) else read

    def aside(self, name: str, node: ast.For | ast.While | ast.FunctionDef, read: bool) -> bool:
        """A loop's body or a callback's: it may never run, so nothing read in it counts after."""
        if not isinstance(node, ast.FunctionDef):
            read = self.look(name, node.iter if isinstance(node, ast.For) else node.test, read)
        self.walk(name, node.body, read)  # a callback runs no earlier than this
        if not isinstance(node, ast.FunctionDef):
            self.walk(name, node.orelse, read)
        return read

    def attempt(self, name: str, node: ast.Try, read: bool) -> bool | None:
        ran = self.walk(name, node.body, read)
        after = ran if ran is None else self.walk(name, node.orelse, ran)
        # A handler may run before anything in the body did, except for a read that opens it:
        # `json.loads(self._read_body(n))` has read before it can refuse.
        entry = read or self.opens_with_a_read(node.body)
        for handler in node.handlers:
            after = either(after, self.walk(name, handler.body, entry))
        # It runs on every way out, the body's own `return` and an uncaught error included.
        ended = self.walk(name, node.finalbody, entry)
        return None if after is None or ended is None else after or ended

    def opens_with_a_read(self, body: list[ast.stmt]) -> bool:
        """Whether the first statement cannot finish its expression without reading."""
        first = body[0]
        if not isinstance(first, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return)):
            return False
        # A scratch walker, so asking records no reply and no step entered.
        probe = copy.copy(self)
        probe.unread, probe.enters = {}, {}
        return first.value is not None and probe.look("", first.value, False)

    def look(self, name: str, node: ast.AST, read: bool) -> bool:
        """Visit one expression in the order it runs, and say whether the body is gone after."""
        if isinstance(node, ast.BoolOp):
            # Only the first operand is sure to run; each later one runs after those before it.
            read = state = self.look(name, node.values[0], read)
            for value in node.values[1:]:
                state = self.look(name, value, state)
            return read
        if isinstance(node, ast.IfExp):
            read = self.look(name, node.test, read)
            taken = self.look(name, node.body, read)
            return self.look(name, node.orelse, read) and taken
        if isinstance(node, ast.Call):
            step = own_step(node.func)
            if step is None:
                read = self.look(name, node.func, read)
            for argument in (*node.args, *(keyword.value for keyword in node.keywords)):
                read = self.look(name, argument, read)
            # The step itself runs after its arguments, so `self._send(self._read_body(n))` reads.
            return read if step is None else self.step(name, step, read, called=True)
        step = own_step(node)
        if step is not None:
            return self.step(name, step, read, called=False)
        for child in ast.iter_child_nodes(node):
            read = self.look(name, child, read)
        return read

    def step(self, name: str, step: str, read: bool, *, called: bool) -> bool:
        """One `self.` step. Only named, as a dispatch table names it, it has not run."""
        # A transfer-coding refusal has no length to drain by, so its bounded discard is the read.
        if step in BODY_READS or (step == "_discard" and name == "_refuse_transfer_coding"):
            return read or called
        if step in REPLIES:
            if not read and name != "_send":
                self.unread.setdefault(name, set()).add(step)
        elif step in self.trees:
            self.enters[step] = self.enters.get(step, True) and read
            return read or (called and self.leaves[step])
        return read


def unread_replies(methods: dict[str, str]) -> dict[str, list[str]]:
    """Each POST step that can write a reply before the body is gone, with what it writes."""
    flow = _BodyFlow(methods)
    # What a step is entered and left with only ever turns to unread, once each.
    for _ in range(2 * len(flow.trees) + 2):
        before = (dict(flow.enters), dict(flow.leaves))
        flow.unread = {}
        flow.enters = {}
        for name, tree in flow.trees.items():
            if name != "do_POST" and name not in before[0]:
                continue
            flow.returns = []
            assert isinstance(tree, ast.FunctionDef)
            end = flow.walk(name, tree.body, before[0].get(name, False))
            flow.leaves[name] = all(flow.returns) and end is not False
        if (flow.enters, flow.leaves) == before:
            break
    else:
        raise AssertionError("the body flow did not settle")
    return {name: sorted(found) for name, found in flow.unread.items()}


class RejectedPostDrainTest(unittest.TestCase):
    """A refused POST has its body read before the refusal is written.

    Closing a socket that still holds unread inbound data makes the OS send RST
    rather than FIN, and an RST can discard the reply already written, so the
    client sees ECONNRESET (WSAECONNABORTED on Windows) instead of the 413 it was
    told to expect. That is what failed on the macOS and Windows runners.

    Asserted at the handler rather than through a socket, deliberately. A
    socket-level version of this passes on this machine whether or not the drain
    is there, because the race needs buffer and scheduling conditions a local run
    does not reproduce: it would be a test that cannot fail. Reading the body
    before answering is the behaviour being added, so that is what is pinned.
    """

    # Measures refusal latency against real socket drain deadlines.
    REAL_TIME_TESTS = True

    class _Handler(http_api._RequestHandler):
        def __init__(self, declared: str, available: bytes) -> None:
            # Headers is an email.message.Message on the real handler; a dict
            # answers the only call the drain makes of it.
            self.headers = email.message.Message()
            self.headers["Content-Length"] = declared
            self.rfile = io.BytesIO(available)
            self.sent: list[int] = []
            self.read_at_reply: list[int] = []

        def send_error(
            self, code: int, message: str | None = None, explain: str | None = None
        ) -> None:
            del message, explain
            self.sent.append(code)
            # The drain has to have happened by now, so the position is taken here.
            self.read_at_reply.append(self.rfile.tell())

    def _reject(self, declared: str, available: bytes) -> tuple[list[int], int]:
        handler = self._Handler(declared, available)
        # These pin the drain's bytes. Its 250 ms deadline is not theirs, and a busy runner
        # reached it partway through a megabyte of BytesIO, so the clock stands still here.
        stopped = time.monotonic()
        with mock.patch.object(time, "monotonic", lambda: stopped):
            handler._reject(413)
        self.assertEqual([handler.rfile.tell()], handler.read_at_reply, "answered mid-drain")
        return handler.sent, handler.rfile.tell()

    def test_the_declared_body_is_consumed_before_the_error_is_sent(self) -> None:
        sent, consumed = self._reject("2048", b"a" * 2048)
        self.assertEqual([413], sent)
        self.assertEqual(2048, consumed, "the body must be read, or the close sends RST")

    def test_an_oversized_declared_length_is_drained_only_to_the_bound(self) -> None:
        """Bounded: a refusal must not become an unbounded read."""
        cap = http_api._RequestHandler.REJECT_DRAIN_CAP_BYTES
        sent, consumed = self._reject(str(cap * 4), b"b" * (cap + 100))
        self.assertEqual([413], sent)
        self.assertEqual(cap, consumed, "never more than the bound, whatever is declared")

    def test_a_body_shorter_than_declared_does_not_hang(self) -> None:
        """A peer that declares more than it sends must not block the handler.

        BytesIO reports end of stream immediately; a real socket blocks instead,
        which is why the drain is also bounded by a deadline. The socket case is
        covered by test_a_declared_body_never_sent_does_not_stall below.
        """
        sent, consumed = self._reject("100000", b"c" * 10)
        self.assertEqual([413], sent)
        self.assertEqual(10, consumed)

    def test_a_missing_or_unparseable_length_reads_nothing(self) -> None:
        for declared in ("", "not-a-number"):
            with self.subTest(declared=declared):
                sent, consumed = self._reject(declared, b"d" * 50)
                self.assertEqual([413], sent)
                self.assertEqual(0, consumed)

    def test_a_declared_body_never_sent_does_not_stall(self) -> None:
        """The bug my first fix introduced, over a real socket.

        A peer that declares a length and sends nothing made the drain block on
        read1 until the connection timeout, which turned a refusal into a
        five-second hang. A request-limit test sends exactly that shape on
        purpose, so this is a real caller and not a hypothetical one.
        """
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            started = time.monotonic()
            # The bound is half the connection timeout, as it was at 3 s of 10 s, scaled up so a
            # loaded runner's round trip fits inside it.
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=HOLD_SEC)
            try:
                # Declare a body, send none: putrequest/endheaders without a send.
                conn.putrequest("POST", "/api/notify")
                # Above notification_body_cap_bytes, so this takes the rejection
                # path. A declared length UNDER the cap is a different case: the
                # accept path reads it and blocks, which is pre-existing
                # behaviour and not what this test is about.
                conn.putheader("Content-Length", "200000")
                conn.putheader("Content-Type", "application/json")
                conn.endheaders()
                response = conn.getresponse()
                self.assertEqual(413, response.status)
                response.read()
            finally:
                conn.close()
            elapsed = time.monotonic() - started
            self.assertLess(
                elapsed,
                HOLD_SEC / 2,
                f"a refusal must not wait out the connection timeout, took {elapsed:.1f}s",
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_a_body_already_read_is_not_drained_a_second_time(self) -> None:
        """The drain is for a peer still mid-write, not for one already read.

        Every validation refusal reads the whole body first and only then decides
        to reject. Re-reading Content-Length bytes that are already gone leaves
        `read1` blocking on a peer with nothing left to send, so the refusal
        waits out REJECT_DRAIN_SECONDS.
        """
        handler = self._Handler("2048", b"a" * 2048)
        self.assertEqual(2048, len(handler._read_body(2048)))
        # The attempt is what matters, not the result. BytesIO answers a read
        # past the end immediately; a socket blocks there until the deadline,
        # which is the whole cost. Counting calls catches it either way.
        reads = 0
        original = handler.rfile.read1

        def counting_read1(size: int = -1) -> bytes:
            nonlocal reads
            reads += 1
            return original(size)

        handler.rfile.read1 = counting_read1  # type: ignore[method-assign]
        handler._reject(400)
        self.assertEqual([400], handler.sent)
        self.assertEqual(0, reads, "the drain went back to a body already consumed")

    def test_a_validation_refusal_answers_without_waiting_out_the_drain(self) -> None:
        """The same thing over a real socket, where the cost was measured.

        A POST whose body is fully sent and fully read, then refused on its
        contents, took the whole 250ms drain deadline on the shipped /api/ask
        route — per request, on the handler thread.
        """
        # The shipped 250 ms drain was also the bound, so a healthy request had to
        # finish its whole loopback round trip inside it, on a Windows runner
        # measured at 0.47 s per loopback request (DRC-4648). A re-drain costs at
        # least the drain, so the drain is stretched to HOLD_SEC and half of it is
        # the bound: a loaded runner's round trip fits, and the defect still lands
        # a whole half-drain past it.
        drain = mock.patch.object(http_api._RequestHandler, "REJECT_DRAIN_SECONDS", HOLD_SEC)
        drain.start()
        self.addCleanup(drain.stop)
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            port = httpd.server_port
            # A non-string question: read in full, then refused as unusable.
            body = json.dumps(
                {"harness": "claude", "session_id": "aaa1", "project": "p", "question": 42}
            ).encode()
            started = time.monotonic()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2 * HOLD_SEC)
            try:
                conn.request("POST", "/api/ask", body=body, headers={"Content-Type": "text/plain"})
                response = conn.getresponse()
                self.assertEqual(400, response.status)
                response.read()
            finally:
                conn.close()
            elapsed = time.monotonic() - started
            self.assertLess(
                elapsed,
                http_api._RequestHandler.REJECT_DRAIN_SECONDS / 2,
                f"the refusal waited out the drain deadline, took {elapsed:.3f}s",
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_a_reader_gets_no_post_answer_written_over_an_unread_body(self) -> None:
        """Every reply a POST can reach is written after the body was read or drained.

        Followed statement by statement through the handler's own methods, so a refusal sent
        through `_send` or `send_response` ahead of the read is found on a route no request
        here provokes. A step reached only through a computed name is not followed.
        """
        self.assertEqual({}, unread_replies(handler_methods()))

    def test_a_reader_is_protected_from_each_shape_of_unread_reply(self) -> None:
        for source, found in (
            ("def do_POST(self):\n self._send(b'', 't', 403)", {"do_POST": ["_send"]}),
            ("def do_POST(self):\n self.send_response(403)", {"do_POST": ["send_response"]}),
            ("def do_POST(self):\n self.wfile.write(b'')", {"do_POST": ["wfile"]}),
            (
                (
                    "def do_POST(self):\n if self.odd:\n  self._drain_body()\n"
                    "  self._send(b'', 't', 403)\n  return\n self._send(b'', 't', 403)"
                ),
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n self._step()\n self._read_body(1)",
                {"_step": ["_send"]},
            ),
            (
                "def do_POST(self):\n route = {'a': self._reads, 'b': self._step}\n route['b']()",
                {"_step": ["_send"]},
            ),
            ("def do_POST(self):\n self.send_error(403)", {"do_POST": ["send_error"]}),
            (
                "def do_POST(self):\n self.send_response_only(403)",
                {"do_POST": ["send_response_only"]},
            ),
            (
                "def do_POST(self):\n drain = self._drain_body\n self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n self._discard(1)\n self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            (
                (
                    "def do_POST(self):\n try:\n  int('1')\n except ValueError:\n"
                    "  self._drain_body()\n else:\n  self._send(b'')"
                ),
                {"do_POST": ["_send"]},
            ),
            (
                (
                    "def do_POST(self):\n try:\n  int('1')\n except ValueError:\n"
                    "  self._drain_body()\n else:\n  self._step()"
                ),
                {"_step": ["_send"]},
            ),
            (
                "def do_POST(self):\n try:\n  int('x')\n except ValueError:\n  self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n try:\n  return\n finally:\n  self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n for x in ():\n  pass\n else:\n  self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            (
                (
                    "def do_POST(self):\n try:\n  if self.odd:\n   self._read_body(1)\n"
                    "  int('x')\n except ValueError:\n  self._send(b'')"
                ),
                {"do_POST": ["_send"]},
            ),
            (
                (
                    "def do_POST(self):\n try:\n  x = self.odd and self._read_body(1)\n"
                    " except ValueError:\n  self._send(b'')"
                ),
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n try:\n  int('1')\n finally:\n  self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            ("def do_POST(self):\n for x in y:\n  self._send(b'')", {"do_POST": ["_send"]}),
            ("def do_POST(self):\n with lock:\n  self._send(b'')", {"do_POST": ["_send"]}),
            (
                "def do_POST(self):\n if self.odd:\n  self._drain_body()\n self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            ("def do_POST(self):\n self._maybe()\n self._send(b'')", {"do_POST": ["_send"]}),
            (
                (
                    "def do_POST(self):\n match self.path:\n  case '/a':\n"
                    "   self._drain_body()\n  case _:\n   self._send(b'')"
                ),
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n match x:\n  case 'a':\n   self._drain_body()\n self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n match x:\n  case _ if self._step():\n   pass",
                {"_step": ["_send"]},
            ),
            (
                "def do_POST(self):\n try:\n  self._send(b'')\n except ValueError:\n  self._drain_body()",
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n x = self.odd and self._drain_body()\n self._send(b'')",
                {"do_POST": ["_send"]},
            ),
            (
                "def do_POST(self):\n self._drain_body() if self.odd else None\n self._send(b'')",
                {"do_POST": ["_send"]},
            ),
        ):
            with self.subTest(source=source):
                methods = {
                    "do_POST": source,
                    "_step": "def _step(self):\n self._send(b'', 't', 409)",
                    "_reads": "def _reads(self):\n self._read_body(1)",
                    "_maybe": "def _maybe(self):\n if self.odd:\n  self._read_body(1)",
                }
                self.assertEqual(found, unread_replies(methods))
        read_first = {
            "do_POST": "def do_POST(self):\n self._read_body(1)\n self._step()",
            "_step": "def _step(self):\n self._send(b'', 't', 409)",
        }
        self.assertEqual({}, unread_replies(read_first))
        # The smallest table takes the most rounds to settle for its size.
        pair = {
            "do_POST": "def do_POST(self):\n self._step()",
            "_step": "def _step(self):\n self._send(b'', 't', 409)",
        }
        self.assertEqual({"_step": ["_send"]}, unread_replies(pair))

    def test_a_reader_is_not_blamed_for_a_post_that_reads_before_it_answers(self) -> None:
        for name, source in (
            (
                "do_POST",
                (
                    "def do_POST(self):\n if body_read:\n  pass\n else:\n"
                    "  self._drain_body()\n self._send(b'')"
                ),
            ),
            ("do_POST", "def do_POST(self):\n self._send(self._read_body(1))"),
            (
                "do_POST",
                (
                    "def do_POST(self):\n self._drain_body() if self.odd else self._read_body(1)\n"
                    " self._send(b'')"
                ),
            ),
            (
                "do_POST",
                (
                    "def do_POST(self):\n try:\n  x = loads(self._read_body(1) or b'')\n"
                    " except ValueError:\n  self._send(b'')"
                ),
            ),
            (
                # Asking how a `try` opens must not record what its steps were entered with.
                "do_POST",
                (
                    "def do_POST(self):\n self._read_body(1)\n try:\n  self._step()\n"
                    " except ValueError:\n  pass"
                ),
            ),
            (
                "_refuse_transfer_coding",
                "def _refuse_transfer_coding(self):\n self._discard(1)\n self.send_error(501)",
            ),
        ):
            with self.subTest(source=source):
                methods = {"do_POST": "def do_POST(self):\n self._refuse_transfer_coding()"}
                methods["_refuse_transfer_coding"] = "def _refuse_transfer_coding(self):\n pass"
                methods[name] = source
                methods["_step"] = "def _step(self):\n self._send(b'')"
                self.assertEqual({}, unread_replies(methods))

    def test_every_post_rejection_path_drains(self) -> None:
        """The whole class of bug, not the one instance that was reported."""
        methods = {
            name: ast.parse(textwrap.dedent(source)) for name, source in handler_methods().items()
        }
        uses = {
            name: {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            # A step reached by name, as `getattr(self, "_step")` would, is a use of it too.
            | {
                node.value
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            }
            for name, tree in methods.items()
        }
        # Every step a POST can reach, in whichever route group's file it lives. The two
        # long-reading GETs answer through `_send` alone and are held to that as well.
        reached: set[str] = set()
        waiting = {"do_POST", "_reading_long_plan", "_reading_long_history"}
        while waiting:
            name = waiting.pop()
            reached.add(name)
            waiting |= (uses[name] & set(methods)) - reached
        self.assertLessEqual({"_dismiss", "_annotate", "_reading_press", "_ask", "_focus"}, reached)
        # `_reject` drains and then answers. `_refuse_transfer_coding` has no length to drain by,
        # so it discards what has arrived and closes.
        self.assertEqual(
            {"_reject", "_refuse_transfer_coding"},
            {name for name in reached if "send_error" in uses[name]},
            "a POST path answering with send_error instead of _reject will strand its peer",
        )
        self.assertEqual([], handler_helpers_naming("send_error"))
        self.assertNotIn(
            "send_error(",
            Path(focused_context.__file__).read_text(encoding="utf-8"),
            "a POST path calls into the focused assembly, which holds no refusal of its own",
        )


class StreamEndpointTest(RuntimeTestCase):
    """The SSE contract: immediate state, then one event per revision.

    Every socket read carries a timeout. A blocking read with no deadline turns
    a Windows CI failure into a hang, which reads as infrastructure trouble
    rather than as the bug it is.
    """

    @staticmethod
    def _open(port: int, headers: dict[str, str] | None = None) -> Any:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        conn.request("GET", "/api/stream", headers=headers or {})
        return conn, conn.getresponse()

    @staticmethod
    def _read_event(response: Any, *, limit: int = 4096) -> str:
        """Read until a blank line terminates one SSE frame, or the peer ends."""
        chunks: list[bytes] = []
        while len(b"".join(chunks)) < limit:
            byte = response.read(1)
            if not byte:
                break
            chunks.append(byte)
            if b"".join(chunks).endswith(b"\n\n"):
                break
        return b"".join(chunks).decode()

    def test_the_stream_opens_as_an_event_stream(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn, response = self._open(httpd.server_port)
            try:
                self.assertEqual(200, response.status)
                self.assertEqual("text/event-stream", response.headers["Content-Type"])
                self.assertEqual("no-store", response.headers["Cache-Control"])
            finally:
                conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_the_current_revision_arrives_immediately(self) -> None:
        """A client must not wait for the next change to learn where it is."""
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            # Publish something first, so there is a current revision to send.
            httpd.application.collect_json(show_all=False)
            conn, response = self._open(httpd.server_port)
            try:
                frame = self._read_event(response)
                self.assertIn("event: revision", frame)
                self.assertRegex(frame, r"data: \d+\.\d+")
            finally:
                conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_a_new_revision_is_delivered_to_an_open_stream(self) -> None:
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            httpd.application.collect_json(show_all=False)
            conn, response = self._open(httpd.server_port)
            try:
                first = self._read_event(response)
                # Force a genuinely new revision, then read the next frame.
                state_of().snapshot.clear()
                httpd.application.collect_json(show_all=False)
                second = self._read_event(response)
                self.assertIn("event: revision", second)
                self.assertNotEqual(first, second)
            finally:
                conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_a_cross_site_request_is_refused_unlike_api_data(self) -> None:
        """A long-lived data stream is not a document navigation.

        do_GET relaxes its origin check so a link to the dashboard works. This
        route must re-check with the strict form, or that relaxation leaks onto
        a stream any site could open.
        """
        httpd = make_server()
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn, response = self._open(
                httpd.server_port,
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            )
            try:
                self.assertEqual(403, response.status)
                response.read()
            finally:
                conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_the_budget_refuses_past_the_cap(self) -> None:
        """A refusal, not a queue: every stream costs a thread and a socket."""
        httpd = make_server()
        httpd.application.config = dataclasses.replace(
            httpd.application.config, stream_max_clients=1
        )
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            first_conn, first = self._open(httpd.server_port)
            try:
                self.assertEqual(200, first.status)
                second_conn, second = self._open(httpd.server_port)
                try:
                    self.assertEqual(503, second.status)
                    second.read()
                finally:
                    second_conn.close()
            finally:
                first_conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)


class StreamShutdownTest(RuntimeTestCase):
    """A stream asleep in wait() has to be woken, or shutdown looks like a hang.

    server.shutdown() stops the accept loop and never touches handler threads,
    and daemon_threads means nothing joins them, so nothing else would tell a
    sleeping stream to stop.
    """

    def test_shutdown_closes_an_open_stream_promptly(self) -> None:
        httpd = make_server()
        # A heartbeat far longer than the assertion window, so a pass cannot be
        # the heartbeat firing rather than the close.
        httpd.application.config = dataclasses.replace(
            httpd.application.config, stream_heartbeat_sec=60.0
        )
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            conn.request("GET", "/api/stream")
            response = conn.getresponse()
            self.assertEqual(200, response.status)
            ended = threading.Event()

            def drain() -> None:
                while response.read(1):
                    pass
                ended.set()

            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
            httpd.application.state.streams.close_all()
            self.assertTrue(
                ended.wait(WAIT_SEC),
                "an open stream must end when the registry closes it",
            )
            conn.close()
            reader.join(timeout=2)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_the_shutdown_endpoint_closes_streams_before_stopping(self) -> None:
        httpd = make_server()
        httpd.application.config = dataclasses.replace(
            httpd.application.config, stream_heartbeat_sec=60.0
        )
        thread = threading.Thread(target=poll_fast(httpd), daemon=True)
        thread.start()
        try:
            stream_conn = http.client.HTTPConnection(
                "127.0.0.1", httpd.server_port, timeout=WAIT_SEC
            )
            stream_conn.request("GET", "/api/stream")
            stream_response = stream_conn.getresponse()
            self.assertEqual(200, stream_response.status)
            ended = threading.Event()

            def drain() -> None:
                while stream_response.read(1):
                    pass
                ended.set()

            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
            stop_conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=WAIT_SEC)
            stop_conn.request("POST", "/api/shutdown", body=b"")
            stop_conn.getresponse().read()
            stop_conn.close()
            self.assertTrue(
                ended.wait(WAIT_SEC),
                "POST /api/shutdown must wake open streams, not leave them asleep",
            )
            stream_conn.close()
            reader.join(timeout=2)
        finally:
            with contextlib.suppress(Exception):
                httpd.server_close()
            thread.join(timeout=2)


class InstalledContractCharacterizationTest(unittest.TestCase):
    """The installed executable contract that extraction must preserve."""

    # Measures memo-lock exclusion over a real 0.2-second blocked-request window.
    REAL_TIME_TESTS = True

    def setUp(self) -> None:
        with state_of().hook_lock:
            state_of().hook_notifications.clear()
            state_of().last_popup.clear()
            state_of().last_popup_message.clear()
            state_of().last_session_state.clear()
            state_of().hook_generation.clear()
        with state_of().collect_memo_lock:
            state_of().snapshot.clear()
        # Route-shape tests exercise successful /api/notify requests, but do
        # not assert native delivery. Execute the notification code while
        # keeping its osascript process off the host.
        short_circuit_native_notifications(self)

    def tearDown(self) -> None:
        with state_of().collect_memo_lock:
            state_of().snapshot.clear()

    @staticmethod
    def _response(
        port: int,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, email.message.Message, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_http_routes_pin_status_content_type_and_response_shapes(self) -> None:
        httpd = make_server()
        thread = serve_until_closed(httpd)
        # Patched on the application, which is what the handler collects through.
        with mock.patch.object(
            aggregate.Application,
            "collect_json",
            # (revision, body): the handler names the revision it served in a
            # header, so the stub has to carry one too.
            return_value=(
                (1.0, 1),
                json.dumps({"generated": 1.0, "sessions": [], "harnesses": []}).encode(),
            ),
        ):
            try:
                cases = (
                    ("GET", "/", None, 200, "text/html; charset=utf-8", None),
                    (
                        "GET",
                        "/api/data",
                        None,
                        200,
                        "application/json",
                        {"generated", "sessions", "harnesses"},
                    ),
                    (
                        "GET",
                        "/api/health",
                        None,
                        200,
                        "application/json",
                        {"ok", "pid", "port", "started", "version"},
                    ),
                    (
                        "POST",
                        "/api/notify",
                        b'{"session_id":"12345678"}',
                        200,
                        "application/json",
                        {"ok"},
                    ),
                    ("GET", "/missing", None, 404, "text/html;charset=utf-8", None),
                    (
                        "GET",
                        "/fonts/space-grotesk-v22-latin.woff2",
                        None,
                        404,
                        "text/html;charset=utf-8",
                        None,
                    ),
                )
                for method, path, body, status, ctype, keys in cases:
                    with self.subTest(path=path):
                        code, headers, received = self._response(
                            httpd.server_port, method, path, body
                        )
                        self.assertEqual(status, code)
                        self.assertEqual(ctype, headers["Content-Type"])
                        if status == 404:
                            self.assertIsNone(headers.get("Cache-Control"))
                        else:
                            self.assertEqual("no-store", headers["Cache-Control"])
                        if path == "/":
                            self.assertEqual(PAGE_BYTES, received)
                        if keys is not None:
                            self.assertEqual(keys, set(json.loads(received)))
                code, headers, received = self._response(
                    httpd.server_port, "POST", "/api/shutdown", b""
                )
                self.assertEqual(200, code)
                self.assertEqual("application/json", headers["Content-Type"])
                self.assertEqual("no-store", headers["Cache-Control"])
                self.assertEqual({"ok", "stopping"}, set(json.loads(received)))
            finally:
                httpd.shutdown()
                thread.join(timeout=5)

    def test_host_origin_dns_rebinding_and_request_limits_are_preserved(self) -> None:
        captured_addresses: list[tuple[str, int]] = []
        captured_pages: list[bytes] = []
        captured_raw_pages: list[bytes] = []

        class StopServingError(Exception):
            pass

        class CapturingServer:
            def __init__(
                self,
                address: tuple[str, int],
                _application: Any,
                page_bytes: bytes,
                _observation: Any = None,
                *,
                interaction_prototype: Any = None,
                injected_page_bytes: bytes | None = None,
                bind_and_activate: bool = True,
            ) -> None:
                # The coordinator and optional page ride along with the address
                # and required page. Accepted and ignored here: this test
                # characterizes the bind address and the required page bytes,
                # and a double that refused either would fail for an unrelated
                # reason.
                del interaction_prototype, bind_and_activate
                captured_addresses.append(address)
                captured_raw_pages.append(page_bytes)
                captured_pages.append(injected_page_bytes or page_bytes)

            def server_bind(self) -> None:
                pass

            def server_activate(self) -> None:
                pass

            def serve_forever(self) -> None:
                raise StopServingError

            def server_close(self) -> None:
                pass

        def serve(*argv: str) -> None:
            with (
                mock.patch.object(sys, "argv", ["server.py", "--no-update-check", *argv]),
                mock.patch.object(http_api, "CompassHTTPServer", CapturingServer),
                mock.patch.object(lifecycle, "write_state"),
                mock.patch.object(lifecycle, "remove_state"),
                # The real one closes this worker's runner for every later test.
                mock.patch.object(runtime_supervise, "kill_all"),
                mock.patch.object(runtime_io, "diag"),
                self.assertRaises(StopServingError),
            ):
                cli.main()

        # The shipped launcher, rather than this test's fixture, owns the
        # required bind address. Capture the constructor call from main() so a
        # regression to 0.0.0.0 cannot pass merely because this test chose 127.
        serve("--port", "4553")
        self.assertEqual([("127.0.0.1", 4553)], captured_addresses)
        # The verified page plus this run's focus capability, which `cli.build_server`
        # injects between `load_frontend_page()` and this constructor. Compared
        # against the loaded page rather than against a pinned byte count, so the
        # subject stays the bind address and the page identity: `react.integrity.json`
        # owns the digest, and a second pin here would red this module on any
        # frontend edit.
        default_page = frontend_page.load_frontend_page()
        self.assertEqual([default_page], captured_raw_pages)
        self.assertEqual(1, len(captured_pages))
        served = captured_pages[0]
        self.assertEqual(default_page, without_focus_meta(served))
        self.assertIn(b'<meta name="compass-focus" content="', served)

        # And the other direction, through the same launcher: `--host` has to
        # reach the bind tuple. Nothing pinned that, so reverting cli.py's
        # `(args.host, args.port)` to the literal left every --host test green —
        # they all construct the server themselves and never go through main().
        captured_addresses.clear()
        captured_pages.clear()
        serve("--port", "4553", "--host", "0.0.0.0")
        self.assertEqual([("0.0.0.0", 4553)], captured_addresses)

        # And with the feature off there is no secret in the served bytes at all,
        # which is the whole of "the control does not render".
        captured_addresses.clear()
        captured_pages.clear()
        serve("--port", "4553", "--no-focus")
        self.assertEqual([default_page], captured_pages)
        captured_addresses.clear()
        captured_pages.clear()
        serve("--port", "4553", "--no-events")
        self.assertEqual([default_page], captured_pages)

        httpd = make_server()
        thread = serve_until_closed(httpd)
        try:
            port = httpd.server_port
            code, _, _ = self._response(
                port, "GET", "/api/health", headers={"Host": "evil.example"}
            )
            self.assertEqual(403, code)
            code, _, _ = self._response(
                port,
                "POST",
                "/api/notify",
                b"{}",
                {"Origin": "https://evil.example", "Content-Type": "application/json"},
            )
            self.assertEqual(403, code)
            code, _, _ = self._response(
                port,
                "POST",
                "/api/notify",
                b"{}",
                {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
            )
            self.assertEqual(200, code)
            code, _, _ = self._response(
                port, "POST", "/api/notify", b"x", {"Content-Length": "65537"}
            )
            self.assertEqual(413, code)
            code, _, _ = self._response(
                port, "POST", "/api/notify", b"x", {"Content-Length": "not-a-number"}
            )
            self.assertEqual(400, code)
            code, _, _ = self._response(
                port,
                "GET",
                "/",
                headers={
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            )
            self.assertEqual(200, code)
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    def test_health_performs_no_harness_store_reads(self) -> None:
        httpd = make_server()
        thread = serve_until_closed(httpd)
        try:
            # These are the store-access primitives used by collectors. Health
            # must remain a pure liveness response even if somebody bypasses
            # collect() and later reaches into a harness store directly.
            with (
                mock.patch.object(aggregate.Application, "collect") as collect,
                mock.patch("builtins.open", side_effect=AssertionError("health read a file")),
                mock.patch.object(
                    os,
                    "scandir",
                    side_effect=AssertionError("health scanned a directory"),
                ),
                mock.patch(
                    "compass_runtime.io.glob.glob",
                    side_effect=AssertionError("health globbed a store"),
                ),
                mock.patch.object(
                    runtime_io.sqlite_module,
                    "connect",
                    side_effect=AssertionError("health opened SQLite"),
                ),
            ):
                code, _, body = self._response(httpd.server_port, "GET", "/api/health")
            self.assertEqual(200, code)
            self.assertTrue(json.loads(body)["ok"])
            collect.assert_not_called()
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    def test_collection_memo_holds_its_lock_across_one_scan(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        second_done = threading.Event()
        bodies: list[bytes] = []

        def scan(*_: Any, **__: Any) -> dict[str, Any]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC), "test did not release the scan")
            return {"generated": 1.0, "sessions": [], "harnesses": []}

        def second_request() -> None:
            bodies.append(collect_json(24, False))
            second_done.set()

        with mock.patch.object(aggregate.Application, "collect", side_effect=scan) as collect:
            first = threading.Thread(target=lambda: bodies.append(collect_json(24, False)))
            second = threading.Thread(target=second_request)
            first.start()
            self.assertTrue(entered.wait(WAIT_SEC), "first scan did not begin")
            second.start()
            self.assertFalse(second_done.wait(timeout=0.2), "second request scanned concurrently")
            release.set()
            first.join(timeout=WAIT_SEC)
            second.join(timeout=WAIT_SEC)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(1, collect.call_count)
        self.assertEqual(2, len(bodies))
        self.assertEqual(bodies[0], bodies[1])

    def test_collection_memo_releases_its_lock_after_failure(self) -> None:
        good = {"generated": 1.0, "sessions": [], "harnesses": []}
        with mock.patch.object(
            aggregate.Application, "collect", side_effect=(RuntimeError("broken store"), good)
        ):
            with self.assertRaisesRegex(RuntimeError, "broken store"):
                collect_json(24, False)
            self.assertEqual(good, json.loads(collect_json(24, False)))


# A commit that is not the pull request's head, so a read launches and settles nothing.
_FOLDER_IDENTITY = runtime_git_status.GitIdentity("b" * 40, "github.com", "acme/widgets")


def _charged(sentence: str) -> str:
    """The published form of a withheld sentence once the check is confirmed charged."""
    return (
        sentence.replace(
            "The check was counted and no new reading was saved.", "No new reading was saved."
        )
        + " This check counted against your daily limit."
    )


class ReadingRouteTest(unittest.TestCase):
    """POST /api/reading over a real socket, and what it refuses to spend.

    Its own class rather than a home in `AnnotateRouteTest`: that one builds
    an annotations-only application with no observer model, so a reading test
    placed there would answer 503 forever and read as a pass.

    Every refusal asserts the status AND that the model was never invoked.
    The second half is the load-bearing one. A gate that answers 503 after
    spending the reader's own capacity has not held, and a status code alone
    cannot tell those apart.
    """

    press_config: runtime_config.RuntimeConfig | None = None

    def test_failed_claude_context_hint_counts_once_and_keeps_safe_input_diagnostics(self) -> None:
        config, state = self._runtime()
        actual_model = runtime_reading.ClaudeReadingModel
        prompts: list[str] = []

        def runner(command: list[str], **kwargs: Any) -> Any:
            prompts.append(kwargs["input"])
            # The shape Claude Code 2.1.333 prints (docs/captures/claude/
            # cli-failure-shapes-2.1.333-macos): stdout, empty stderr, exit 1. The second half
            # stands for words the CLI or a provider may echo, which must never be kept.
            kwargs["stdout"].write(
                b"Prompt is too long \xc2\xb7 the request is ~215000 tokens (limit 200000) but "
                b"this conversation is only ~2524 tokens PRIVATE token-secret\n"
            )
            return subprocess.CompletedProcess(command, 1)

        def model(configuration: Any, **kwargs: Any) -> Any:
            kwargs["runner"] = runner
            return actual_model(
                configuration,
                binary_resolver=lambda _name: "/synthetic/claude",
                **kwargs,
            )

        with (
            self._counting_model(installed=("claude",), harness="claude"),
            mock.patch.object(runtime_reading, "ClaudeReadingModel", model),
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, _ = self._post(port, self._claude_press(provider="claude"))
            self.assertEqual(202, status)
        self.assertEqual(1, len(prompts), "a context rejection must never retry or rebuild")
        self.assertEqual(
            [{"produced": False, "reason": "context-limit", "spent": True}],
            self.outcomes,
        )
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        public = annotation_view.published(entry)
        self.assertIsNone(public["assessment"])
        self.assertEqual(
            _charged(reading_wording.WITHHELD[reading_wording.WITHHELD_CONTEXT_LIMIT]),
            public["reading_withheld"],
        )
        self.assertNotEqual(
            reading_wording.WITHHELD[reading_wording.WITHHELD_CLAUDE_FAILED],
            public["reading_withheld"],
        )
        self.assertEqual(1, public["reading_count"])
        self.assertEqual(1, reading_policy.status(config, now=1_700_000_100.0)["used"])
        measured = public["reading_diagnostic"]
        self.assertEqual("context-limit", measured["input"]["outcome"])
        self.assertEqual(len(prompts[0].encode()), measured["input"]["prompt_bytes"])
        self.assertEqual(1, measured["selection"]["selected_entries"])
        self.assertTrue(measured["input"]["attempt_reserved"])
        self.assertNotIn("PRIVATE", json.dumps(public))
        self.assertNotIn("token-secret", json.dumps(public))

    def test_a_reported_context_limit_sizes_the_next_press_and_keeps_no_cli_word(self) -> None:
        """Owner, 2026-12-01: no automatic trim and retry; the reader's next press reads less."""
        config, state = self._runtime()
        actual_model = runtime_reading.ClaudeReadingModel
        prompts: list[str] = []
        planted = ("PLANTED-CLI-WORD", "token-secret", "/Users/alice", "alice@example.com")
        overflow = (
            "Prompt is too long · the request is ~215000 tokens (limit 200000) but this "
            "conversation is only ~2524 tokens PLANTED-CLI-WORD token-secret\n"
        ).encode()

        def runner(command: list[str], **kwargs: Any) -> Any:
            prompts.append(kwargs["input"])
            kwargs["stdout"].write(overflow)
            kwargs["stderr"].write(b"/Users/alice alice@example.com")
            return subprocess.CompletedProcess(command, 1)

        def model(configuration: Any, **kwargs: Any) -> Any:
            kwargs["runner"] = runner
            return actual_model(
                configuration,
                binary_resolver=lambda _n: "/synthetic/claude",
                **kwargs,
            )

        # Enough of the session that a press sends well over the 16 KiB floor.
        many = tuple(
            {
                **self.FACT,
                "fact_id": f"m{index}",
                "summary": f"step {index} of the parser work " + "detail " * 40,
                "at": 1_700_000_001.0 + index,
                "source_session": {"harness": "claude", "sid": "s1"},
            }
            for index in range(300)
        )
        printed = io.StringIO()
        application = self._app(config, state, "claude")
        with (
            self._counting_model(installed=("claude",), harness="claude", extra_facts=many),
            mock.patch.object(runtime_reading, "ClaudeReadingModel", model),
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(printed),
            self._serving(application) as port,
        ):
            self.assertEqual(202, self._post(port, self._claude_press(provider="claude"))[0])
            first = annotation_view.published(
                annotation_file.find(annotation_file.load(config), "claude", "s1")
            )
            self.assertEqual(202, self._post(port, self._claude_press(provider="claude"))[0])
            _, board = application.collect_json(show_all=True)
        self.assertEqual(2, len(prompts), "each press is one call; nothing retried on its own")
        sent = [len(prompt.encode()) for prompt in prompts]
        self.assertGreater(sent[0], 16_384)
        # The first refusal promises less, keeps the closed copy and no sizing of its own.
        self.assertEqual(
            _charged(reading_wording.WITHHELD[reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED]),
            first["reading_withheld"],
        )
        failure = first["reading_diagnostic"]["cli_failure"]
        self.assertEqual(
            {
                "reason": "context-limit",
                "source": "stdout",
                "returncode": 1,
                "api_status": None,
                "reported_tokens": 215_000,
                "reported_limit": 200_000,
            },
            failure,
        )
        self.assertNotIn("sizing", first["reading_diagnostic"])
        # The next press was sized from that record, and says so in its own.
        sized = sent[0] * 200_000 * 3 // (215_000 * 4)
        self.assertLessEqual(sent[1], sized)
        self.assertLess(sent[1], sent[0])
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        second = annotation_view.published(entry)["reading_diagnostic"]
        self.assertEqual(
            {
                "configured_prompt_bytes": 524_288,
                "sized_prompt_bytes": sized,
                "reported_limit": 200_000,
            },
            second["sizing"],
        )
        self.assertEqual(sized, second["capacity"]["requested_maximum"])
        self.assertEqual(sent[1], second["input"]["prompt_bytes"])
        # No word of the CLI's output reached the store, any state file, the page payload or a log.
        surfaces = [
            json.dumps(annotation_view.published(entry)),
            board.decode(),
            printed.getvalue(),
        ]
        surfaces.extend(
            path.read_bytes().decode("utf-8", "replace")
            for path in Path(config.state_dir).rglob("*")
            if path.is_file()
        )
        for word in planted:
            for surface in surfaces:
                self.assertNotIn(word, surface)

    @contextlib.contextmanager
    def _claude_route_with_two_sessions(self, runner: Any) -> Any:
        config, state = self._runtime()
        annotation_store.annotate(
            config, state, "claude", "s2", goal="ship the other parser", output="", now=10.0
        )
        application = self._app(config, state, "claude")
        first = self._one_session_harness("claude")
        second = self._one_session_harness("claude", sid="s2")
        application.harnesses = (
            dataclasses.replace(
                first, collect=lambda *args: first.collect(*args) + second.collect(*args)
            ),
        )
        facts = tuple(
            {
                **self.FACT,
                "fact_id": f"{sid}-{index}",
                "summary": f"step {index} of the parser work " + "detail " * 60,
                "at": 1_700_000_001.0 + index,
                "source_session": {"harness": "claude", "sid": sid},
            }
            for sid in ("s1", "s2")
            for index in range(300)
        )
        actual_model = runtime_reading.ClaudeReadingModel

        def model(configuration: Any, **kwargs: Any) -> Any:
            kwargs["runner"] = runner
            return actual_model(
                configuration,
                binary_resolver=lambda _name: "/synthetic/claude",
                **kwargs,
            )

        with (
            self._counting_model(
                installed=("claude",), harness="claude", destination="Anthropic", extra_facts=facts
            ),
            mock.patch.object(runtime_reading, "ClaudeReadingModel", model),
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
            self._serving(application) as port,
        ):
            yield config, application, port

    @staticmethod
    def _write_context_overflow(stdout: Any, *, limit: int = 151_000) -> None:
        stdout.write(
            f"Prompt is too long · the request is ~215000 tokens (limit {limit}) "
            "but this conversation is only ~2524 tokens PRIVATE\n".encode()
        )

    def test_a_reader_checks_both_sessions_again_at_the_learned_limit(self) -> None:
        for limit, reserve_budget in ((151_000, 19_674), (128_000, 16_384), (300_000, None)):
            with self.subTest(limit=limit):
                calls: list[int] = []

                def runner(
                    command: list[str],
                    *,
                    calls: list[int] = calls,
                    limit: int = limit,
                    **kwargs: Any,
                ) -> Any:
                    calls.append(len(kwargs["input"].encode()))
                    if len(calls) == 1:
                        self._write_context_overflow(kwargs["stdout"], limit=limit)
                        return subprocess.CompletedProcess(command, 1)
                    kwargs["stdout"].write(b"{}")
                    return subprocess.CompletedProcess(command, 0)

                with self._claude_route_with_two_sessions(runner) as (config, application, port):
                    press = self._claude_press(provider="claude", words_destination="Anthropic")
                    self.assertEqual(202, self._post(port, press)[0])
                    # At 300,000 tokens, the reported limit exceeds the reported count.
                    # The three-quarter margin on the refused prompt caps both sessions.
                    budget = reserve_budget if reserve_budget is not None else calls[0] * 3 // 4
                    for sid in ("s1", "s2"):
                        self.assertEqual(202, self._post(port, {**press, "sid": sid})[0])
                        self.assertEqual({"produced": True, "reason": ""}, self.outcomes[-1])
                        entry = annotation_file.find(annotation_file.load(config), "claude", sid)
                        assert entry is not None
                        details = annotation_view.published(entry)["reading_diagnostic"]
                        self.assertEqual(budget, details["capacity"]["requested_maximum"])
                        if sid == "s2" or limit < 300_000:
                            self.assertEqual(
                                {
                                    "configured_prompt_bytes": 524_288,
                                    "sized_prompt_bytes": budget,
                                    "reported_limit": limit,
                                    "learned_at": 1_700_000_100,
                                },
                                details["sizing"],
                            )
                    self.assertEqual(3, len(calls))
                    self.assertLessEqual(max(calls[1:]), budget)
                    self.assertLess(max(calls[1:]), calls[0])
                    self.assertEqual(
                        3, reading_policy.status(config, now=application.clock())["used"]
                    )

    def test_a_reader_tries_a_larger_check_after_changing_the_setting(self) -> None:
        calls: list[int] = []

        def runner(command: list[str], **kwargs: Any) -> Any:
            calls.append(len(kwargs["input"].encode()))
            if len(calls) == 1:
                self._write_context_overflow(kwargs["stdout"], limit=20_000)
                return subprocess.CompletedProcess(command, 1)
            kwargs["stdout"].write(b"{}")
            return subprocess.CompletedProcess(command, 0)

        with self._claude_route_with_two_sessions(runner) as (config, _, port):
            press = self._claude_press(provider="claude", words_destination="Anthropic")
            self.assertEqual(202, self._post(port, press)[0])
            runtime_settings.save(config, {"analyze_prompt_bytes": 1_048_576})
            route_preview = runtime_reading_route.resolve("claude", config=config)["capacity"]
            self.assertEqual(1_000_000, route_preview["window_tokens"])
            self.assertEqual(
                route_preview, http_settings.published_settings(config)["capacities"]["claude"]
            )
            self.assertEqual(202, self._post(port, press)[0])
            self.assertEqual({"produced": True, "reason": ""}, self.outcomes[-1])
            self.assertEqual(2, len(calls))
            self.assertGreater(calls[1], 60_000)
            entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
            assert entry is not None
            details = annotation_view.published(entry)["reading_diagnostic"]
            self.assertNotIn("sizing", details)
            self.assertEqual(1_048_576, details["capacity"]["requested_maximum"])
            self.assertNotIn(
                "learned_context", runtime_reading_route.resolve("claude", config=config)
            )
            self.assertEqual(202, self._post(port, {**press, "sid": "s2"})[0])
            self.assertGreater(calls[2], 60_000)

    def test_a_reader_whose_retry_proves_no_larger_window_reads_less_again(self) -> None:
        calls: list[int] = []

        def runner(command: list[str], **kwargs: Any) -> Any:
            calls.append(len(kwargs["input"].encode()))
            if len(calls) == 1:
                self._write_context_overflow(kwargs["stdout"])
                return subprocess.CompletedProcess(command, 1)
            kwargs["stdout"].write(b"{}")
            return subprocess.CompletedProcess(command, 0)

        with self._claude_route_with_two_sessions(runner) as (config, _, port):
            press = self._claude_press(provider="claude", words_destination="Anthropic")
            self.assertEqual(202, self._post(port, press)[0])
            runtime_settings.save(config, {"analyze_prompt_bytes": 1_048_576})
            self.assertEqual(202, self._post(port, press)[0])
            self.assertEqual(202, self._post(port, {**press, "sid": "s2"})[0])
            self.assertEqual(3, len(calls))
            self.assertEqual(calls[0], calls[1])
            self.assertLessEqual(calls[2], 19_674)

    def test_a_reader_sees_the_learned_limit_and_date_in_terminal_details(self) -> None:
        def runner(command: list[str], **kwargs: Any) -> Any:
            self._write_context_overflow(kwargs["stdout"])
            return subprocess.CompletedProcess(command, 1)

        with self._claude_route_with_two_sessions(runner) as (config, _, port):
            before = runtime_reading_route.resolve("claude", config=config)
            self.assertEqual(1_000_000, before["capacity"]["window_tokens"])
            press = self._claude_press(provider="claude", words_destination="Anthropic")
            self.assertEqual(202, self._post(port, press)[0])
            after = runtime_reading_route.resolve("claude", config=config)
            self.assertIn(
                "Learned context limit: 151,000 tokens (reported by Claude Code on "
                "2023-11-14 22:15:00 UTC).",
                terminal_drift.allowance_lines(after),
            )
            self.assertEqual(151_000, after["capacity"]["window_tokens"])
            settings_body = http_settings.published_settings(config)
            self.assertEqual(after["capacity"], settings_body["capacities"]["claude"])

    def test_a_reader_who_cancels_does_not_teach_compass_a_limit(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def runner(command: list[str], **kwargs: Any) -> Any:
            entered.set()
            if not release.wait(WAIT_SEC):
                raise TimeoutError
            self._write_context_overflow(kwargs["stdout"])
            return subprocess.CompletedProcess(command, 1)

        with self._claude_route_with_two_sessions(runner) as (config, _, port):
            press = self._claude_press(provider="claude", words_destination="Anthropic")
            try:
                status, body = self._post(port, press, settle=False)
                self.assertEqual(202, status)
                self.assertTrue(entered.wait(WAIT_SEC))
                job = json.loads(body)["job"]["id"]
                self.assertEqual(202, self._cancel(port, job, harness="claude")[0])
            finally:
                release.set()
                self._settle()
            self.assertEqual("cancelled", self.outcomes[-1]["reason"])
            self.assertNotIn(
                "learned_context", runtime_reading_route.resolve("claude", config=config)
            )

    def test_a_reader_can_forget_the_integer_only_store(self) -> None:
        def runner(command: list[str], **kwargs: Any) -> Any:
            self._write_context_overflow(kwargs["stdout"])
            return subprocess.CompletedProcess(command, 1)

        with self._claude_route_with_two_sessions(runner) as (config, _, port):
            press = self._claude_press(provider="claude", words_destination="Anthropic")
            self.assertEqual(202, self._post(port, press)[0])
        path = config.state_dir / "compass-context-windows.json"
        self.assertTrue(path.is_file(), "the learning must survive the dashboard")
        rows = json.loads(path.read_bytes())
        self.assertEqual(1, len(rows))
        self.assertEqual(5, len(rows[0]))
        self.assertTrue(all(type(value) is int for value in rows[0]))
        self.assertEqual([151_000, 1_700_000_100, 524_288], rows[0][1:4])
        self.assertEqual(0, cli._forget(config, 0))
        self.assertFalse(path.exists())

    def test_a_reader_whose_larger_check_succeeds_gets_the_full_estimate_back(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def runner(command: list[str], **kwargs: Any) -> Any:
            if "ship the other parser" in kwargs["input"]:
                entered.set()
                if not release.wait(WAIT_SEC):
                    raise TimeoutError
                kwargs["stdout"].write(b"{}")
                return subprocess.CompletedProcess(command, 0)
            self._write_context_overflow(kwargs["stdout"], limit=20_000)
            return subprocess.CompletedProcess(command, 1)

        with self._claude_route_with_two_sessions(runner) as (config, _, port):
            press = self._claude_press(provider="claude", words_destination="Anthropic")
            try:
                self.assertEqual(202, self._post(port, {**press, "sid": "s2"}, settle=False)[0])
                self.assertTrue(entered.wait(WAIT_SEC))
                self.assertEqual(202, self._post(port, press, settle=False)[0])
                self.assertTrue(self._until(lambda: reading_slot.job(config, "claude:s1") is None))
                route = runtime_reading_route.resolve("claude", config=config)
                self.assertEqual(20_000, route["capacity"]["window_tokens"])
            finally:
                release.set()
                self._settle()
            self.assertEqual({"produced": True, "reason": ""}, self.outcomes[-1])
            entry = annotation_file.find(annotation_file.load(config), "claude", "s2")
            capacity = annotation_view.published(entry)["reading_diagnostic"]["capacity"]
            self.assertGreater(capacity["estimated_input_tokens"], 20_000)
            route = runtime_reading_route.resolve("claude", config=config)
            self.assertEqual(1_000_000, route["capacity"]["window_tokens"])

    def test_a_reader_who_lowers_the_prompt_limit_immediately_sees_the_old_size_go(self) -> None:
        config, state = self._runtime()
        stored = {
            "version": 1,
            "input": {
                "kind": "actual-input",
                "prompt_bytes": 400_000,
                "elapsed_ms": 1,
                "outcome": "context-limit",
                "attempt_reserved": True,
                "model_invoked": True,
            },
            "capacity": None,
            "cli_failure": {
                "reason": "context-limit",
                "source": "stdout",
                "returncode": 1,
                "api_status": None,
                "reported_tokens": 215_000,
                "reported_limit": 200_000,
            },
        }
        application = self._app(config, state, "claude")
        self.assertEqual(
            annotation_words.OUTCOME_STORED,
            annotation_readings.record_withheld(
                config,
                state,
                "claude",
                "s1",
                reason=reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
                spent=True,
                analyze_diagnostic=stored,
                prompt_setting=analyze_diagnostics.PressSetting(524_288, "claude"),
            ),
        )
        sized = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert sized is not None
        self.assertEqual(279_069, (sized.get("prompt_sizing") or {}).get("sized_prompt_bytes"))
        annotation_readings.record_withheld(
            config, state, "claude", "s1", reason=reading_wording.WITHHELD_STOPPING, spent=False
        )
        with (
            self._counting_model(installed=("claude",), harness="claude"),
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
            self._serving(application) as port,
        ):
            status, body = SessionListRouteTest.get(port, "/api/data?all=1")
            self.assertEqual(200, status)
            row = json.loads(body)["sessions"][0]
            self.assertNotIn("annotation_reading_diagnostic", row)
            self.assertEqual(
                {
                    "configured_prompt_bytes": 524_288,
                    "sized_prompt_bytes": 279_069,
                    "reported_limit": 200_000,
                },
                row["annotation_prompt_sizing"],
            )
            status, _ = self._post(
                port, {"values": {"analyze_prompt_bytes": 65_536}}, path="/api/settings"
            )
            self.assertEqual(200, status)
            status, body = SessionListRouteTest.get(port, "/api/data?all=1")
            self.assertEqual(200, status)
            self.assertIsNone(json.loads(body)["sessions"][0]["annotation_prompt_sizing"])
            self.assertEqual(202, self._post(port, self._claude_press(provider="claude"))[0])
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        after = annotation_view.published(entry)["reading_diagnostic"]
        # The reader's lower setting applies as it is, and nothing claims a sizing it did not do.
        self.assertNotIn("sizing", after)
        self.assertEqual(65_536, after["capacity"]["requested_maximum"])

    def test_the_smaller_size_lasts_across_other_outcomes_until_the_setting_changes(self) -> None:
        """Owner, 2026-12-02: after an overflow, presses read less until the setting changes."""
        config, state = self._runtime()
        actual_model = runtime_reading.ClaudeReadingModel
        prompts: list[str] = []
        replies = [
            b"Prompt is too long \xc2\xb7 the request is ~215000 tokens (limit 200000) PRIVATE\n",
            b"API Error: 529 Overloaded PRIVATE",
            b"API Error: 529 Overloaded PRIVATE",
            b"API Error: 529 Overloaded PRIVATE",
        ]

        def runner(command: list[str], **kwargs: Any) -> Any:
            prompts.append(kwargs["input"])
            kwargs["stdout"].write(replies[len(prompts) - 1])
            return subprocess.CompletedProcess(command, 1)

        def model(configuration: Any, **kwargs: Any) -> Any:
            kwargs["runner"] = runner
            return actual_model(
                configuration,
                binary_resolver=lambda _n: "/synthetic/claude",
                **kwargs,
            )

        many = tuple(
            {
                **self.FACT,
                "fact_id": f"m{index}",
                "summary": f"step {index} of the parser work " + "detail " * 40,
                "at": 1_700_000_001.0 + index,
                "source_session": {"harness": "claude", "sid": "s1"},
            }
            for index in range(300)
        )
        records: list[dict[str, Any]] = []

        def last() -> dict[str, Any]:
            entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
            assert entry is not None
            return cast("dict[str, Any]", annotation_view.published(entry)["reading_diagnostic"])

        application = self._app(config, state, "claude")
        with (
            self._counting_model(installed=("claude",), harness="claude", extra_facts=many),
            mock.patch.object(runtime_reading, "ClaudeReadingModel", model),
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
            self._serving(application) as port,
        ):
            for _ in range(3):
                self.assertEqual(202, self._post(port, self._claude_press(provider="claude"))[0])
                records.append(last())
            runtime_settings.save(config, {"analyze_prompt_bytes": 1_048_576})
            self.assertEqual(202, self._post(port, self._claude_press(provider="claude"))[0])
            records.append(last())
        self.assertEqual(4, len(prompts), "each press is one call; nothing retried on its own")
        sent = [len(prompt.encode()) for prompt in prompts]
        sized = sent[0] * 200_000 * 3 // (215_000 * 4)
        expected = {
            "configured_prompt_bytes": 524_288,
            "sized_prompt_bytes": sized,
            "reported_limit": 200_000,
        }
        # The second press failed another way, and the third still read the smaller size.
        self.assertNotIn("sizing", records[0])
        for record in records[1:3]:
            self.assertEqual(expected, record["sizing"])
            self.assertEqual(sized, record["capacity"]["requested_maximum"])
        self.assertEqual(529, records[1]["cli_failure"]["api_status"])
        self.assertLess(sent[2], sent[0])
        # A changed setting reads at the new setting, and the old size is gone.
        self.assertNotIn("sizing", records[3])
        self.assertEqual(1_048_576, records[3]["capacity"]["requested_maximum"])
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        self.assertNotIn("prompt_sizing", entry)

    def test_a_codex_press_is_not_sized_from_a_claude_overflow(self) -> None:
        config, state = self._runtime()
        application = self._app(config, state, "pi")
        overflow = {
            "version": 1,
            "input": {
                "kind": "actual-input",
                "prompt_bytes": 400_000,
                "elapsed_ms": 1,
                "outcome": "context-limit",
                "attempt_reserved": True,
                "model_invoked": True,
            },
            "capacity": None,
            "cli_failure": {
                "reason": "context-limit",
                "source": "stdout",
                "returncode": 1,
                "api_status": None,
                "reported_tokens": 215_000,
                "reported_limit": 200_000,
            },
        }
        self.assertEqual(
            annotation_words.OUTCOME_STORED,
            annotation_readings.record_withheld(
                config,
                state,
                "pi",
                "s1",
                reason=reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
                spent=True,
                analyze_diagnostic=overflow,
                prompt_setting=analyze_diagnostics.PressSetting(524_288, "claude"),
            ),
        )
        with self._counting_model() as calls, self._serving(application) as port:
            self.assertEqual(202, self._post(port, self._press())[0])
        self.assertEqual(1, len(calls))
        entry = annotation_file.find(annotation_file.load(config), "pi", "s1")
        assert entry is not None
        after = annotation_view.published(entry)["reading_diagnostic"]
        self.assertNotIn("sizing", after)
        self.assertEqual(524_288, after["capacity"]["requested_maximum"])
        # Nor does the Codex press clear what Claude Code reported.
        self.assertEqual(279_069, (entry.get("prompt_sizing") or {}).get("sized_prompt_bytes"))

    def test_requested_diagnostics_reopen_for_success_admission_failure_and_early_refusal(
        self,
    ) -> None:
        for case in ("success", "admission", "failed", "early", "source-error"):
            with self.subTest(case=case):
                config, state = self._runtime()
                with (
                    self._counting_model(
                        installed=("claude",),
                        harness="claude",
                        status="failed" if case == "failed" else "ok",
                    ) as calls,
                    mock.patch.object(
                        claude_settings,
                        "resolve",
                        return_value=claude_settings.Controls(
                            deployment="direct",
                            window_limits=(128_000,) if case == "admission" else (),
                        ),
                    ),
                    mock.patch.object(
                        runtime_reading,
                        "record_withheld",
                        return_value=reading_wording.WITHHELD_RECORD_UNREAD
                        if case == "early"
                        else "",
                    ),
                    mock.patch.object(
                        http_press,
                        "_command_counts_of",
                        return_value={},
                        side_effect=RuntimeError("private source sentinel")
                        if case == "source-error"
                        else None,
                    ),
                    self._serving(self._app(config, state, "claude")) as port,
                ):
                    status, _ = self._post(port, self._claude_press(provider="claude"))
                    self.assertEqual(202, status)
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
                    try:
                        conn.request("GET", "/api/annotations")
                        response = conn.getresponse()
                        self.assertEqual(200, response.status)
                        served = json.loads(response.read())["annotations"][0]
                    finally:
                        conn.close()
                entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
                assert entry is not None
                public = annotation_view.published(entry)
                self.assertIn("reading_diagnostic", public)
                measured = public["reading_diagnostic"]
                self.assertEqual(measured, served["reading_diagnostic"])
                if case == "early":
                    self.assertIsNone(measured["prepared"])
                    self.assertIsNone(measured["selection"])
                    self.assertIsNone(measured["input"])
                    self.assertEqual([], calls)
                elif case == "source-error":
                    self.assertGreater(measured["prepared"]["prompt_bytes"], 0)
                    self.assertIsNone(measured["input"])
                    self.assertIsNone(measured["capacity"])
                    self.assertEqual(1, measured["selection"]["selected_entries"])
                    self.assertEqual([], calls)
                else:
                    self.assertGreater(measured["prepared"]["prompt_bytes"], 0)
                    self.assertEqual(1, measured["selection"]["selected_entries"])
                    self.assertIsNone(measured["selection"]["selected_source_characters"])
                    self.assertEqual(case != "admission", measured["input"]["attempt_reserved"])
                    self.assertEqual(case != "admission", measured["input"]["model_invoked"])
                    if calls:
                        self.assertEqual(len(calls[0].encode()), measured["input"]["prompt_bytes"])
                    self.assertFalse(measured["capacity"]["fit_verified"])
                self.assertNotIn("ship the parser", json.dumps(measured))
                self.assertNotIn("sentinel", json.dumps(measured))

    def test_capacity_changed_during_collection_refuses_before_any_charge(self) -> None:
        config, state = self._runtime()
        controls = [claude_settings.Controls(deployment="direct")]

        def collected() -> None:
            controls[0] = claude_settings.Controls(deployment="direct", window_limits=(128_000,))

        with (
            self._counting_model(
                installed=("claude",), harness="claude", on_collect=collected
            ) as calls,
            mock.patch.object(
                claude_settings, "resolve", side_effect=lambda *_a, **_kw: controls[0]
            ),
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, _body = self._post(port, self._claude_press(provider="claude"))
            self.assertEqual(202, status)
        self.assertEqual([], calls)
        self.assertEqual(
            [{"produced": False, "reason": "context-no-room", "spent": False}], self.outcomes
        )
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def test_requested_claude_reading_reopens_after_its_analyze_envelope_changes(self) -> None:
        config, state = self._runtime()
        with (
            self._counting_model(installed=("claude",), harness="claude") as calls,
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, _body = self._post(port, self._claude_press(provider="claude"))
            self.assertEqual(202, status)
        self.assertEqual(1, len(calls))
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        self.assertEqual(entry["assessment"], annotation_view.published(entry)["assessment"])
        self.assertEqual("", annotation_view.published(entry)["reading_withheld"])
        self.assertEqual(1, annotation_view.published(entry)["reading_count"])

    def test_actual_assembled_prompt_is_refused_without_rebuilding_to_fit(self) -> None:
        config, state = self._runtime()
        with (
            self._counting_model(installed=("claude",), harness="claude") as calls,
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(
                    deployment="direct", window_limits=(145_000,)
                ),
            ),
            mock.patch.object(
                reading_prompt, "build_prompt", wraps=reading_prompt.build_prompt
            ) as build,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, _body = self._post(port, self._claude_press(provider="claude"))
            self.assertEqual(202, status)
        self.assertEqual(1, build.call_count)
        self.assertEqual([], calls)
        self.assertEqual(
            [{"produced": False, "reason": "context-small-window", "spent": False}], self.outcomes
        )
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def test_configuration_failure_after_charge_is_recorded_as_a_counted_attempt(self) -> None:
        config, state = self._runtime()
        with (
            self._counting_model(
                installed=("claude",), harness="claude", status="context-config"
            ) as calls,
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, _body = self._post(port, self._claude_press(provider="claude"))
            self.assertEqual(202, status)
        self.assertEqual(1, len(calls))
        self.assertEqual(
            [{"produced": False, "reason": "context-config-after-reserve", "spent": True}],
            self.outcomes,
        )
        self.assertEqual(1, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def _runtime(self, **changes: Any) -> Any:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        # An open runner: a `serve` run earlier in this worker closes it.
        patcher = mock.patch.object(runtime_supervise, "_SHUTDOWN", threading.Event())
        patcher.start()
        self.addCleanup(patcher.stop)
        changes.setdefault("annotations_enabled", True)
        changes.setdefault("observer_model_enabled", True)
        config, state = make_runtime(state_home=home, state_dir=Path(home), **changes)
        reading_policy.set_consent(config, True, now=1_700_000_100.0)
        return config, state

    def test_fresh_press_runs_with_notice_then_off_blocks_until_resume(self) -> None:
        config, state = self._runtime()
        reading_policy.store_path(config).unlink()
        application = self._app(config, state)
        with self._counting_model() as calls, self._serving(application) as port:
            _, board = application.collect_json(show_all=False)
            drawn = json.loads(board)["reading_routes"]["pi"]
            self.assertTrue(drawn["notice_due"])
            status, body = self._post(port, self._press())
            self.assertEqual(202, status, body)
            answer = json.loads(body)
            self.assertEqual("reading", answer["notice"]["kind"])
            self.assertEqual("codex", answer["notice"]["provider"])
            self.assertEqual(answer["notice"], answer["job"]["notice"])
            _, board = application.collect_json(show_all=False)
            refreshed = json.loads(board)["reading_routes"]["pi"]
            self.assertFalse(refreshed["notice_due"])
            self.assertTrue(drawn["consent_token"] == refreshed["consent_token"])
            self.assertEqual(
                answer["notice"], json.loads(board)["reading"]["notices"]["reading"]["codex"]
            )
            status, body = self._post(port, self._press())
            self.assertEqual(202, status, body)
            self.assertNotIn("notice", json.loads(body))
            self._post(port, {"consent": "off", "press": True, "observer_model": 1})
            status, body = self._post(port, self._press())
            self.assertEqual(403, status, body)
            self.assertEqual("model-calls-paused", json.loads(body)["reading"]["reason"])
            self.assertFalse(json.loads(body)["reading"]["consent"])
            self.assertEqual(2, len(calls))
            # An Allow from an older page or a local client lifts nothing: only Resume model
            # calls does, and neither grants the unasked lane (owner, 2026-10-19).
            status, body = self._post(port, self._press(allow=True, words_destination=""))
            self.assertEqual(403, status, body)
            self.assertEqual("model-calls-paused", json.loads(body)["reading"]["reason"])
            self.assertEqual(2, len(calls))
            self.assertEqual(
                {"codex": False, "claude": False},
                reading_policy.status(config, now=1_700_000_100.0)["providers"],
            )
            status, _ = self._post(port, {"consent": "on", "press": True, "observer_model": 1})
            self.assertEqual(200, status)
            status, body = self._post(port, self._press(allow=True, words_destination=""))
            self.assertEqual(202, status, body)
            self.assertIn("notice", json.loads(body))
            self.assertEqual(3, len(calls))
            self.assertEqual(
                {"codex": False, "claude": False},
                reading_policy.status(config, now=1_700_000_100.0)["providers"],
            )

    def test_stored_off_requires_resume_then_checks_without_startup_opt_in(self) -> None:
        config, state = self._runtime(observer_model_enabled=False)
        reading_policy.set_consent(config, False, now=1_700_000_100.0)
        with self._counting_model() as calls, self._serving(self._app(config, state)) as port:
            status, _ = self._post(port, self._press())
            self.assertEqual(403, status)
            self.assertEqual([], calls)
            status, _ = self._post(port, self._press(allow=True, words_destination=""))
            self.assertEqual(403, status)
            self.assertEqual([], calls)
            status, _ = self._post(port, {"consent": "on", "press": True, "observer_model": 1})
            self.assertEqual(200, status)
            status, _ = self._post(port, self._press())
            self.assertEqual(202, status)
            self.assertEqual(1, len(calls))
            status, _ = self._post(port, self._press())
            self.assertEqual(202, status)
            self.assertEqual(2, len(calls))
            status, _ = self._post(port, {"consent": "off", "press": True, "observer_model": 1})
            self.assertEqual(200, status)
            status, _ = self._post(port, self._press())
            self.assertEqual(403, status)
            self.assertEqual(2, len(calls))

    def test_lured_requests_cannot_change_remembered_permission(self) -> None:
        config, state = self._runtime()
        resume = {"consent": "on", "press": True, "observer_model": 1}
        for granted, body in (
            (False, self._press(allow=True, words_destination="")),
            (False, resume),
            (True, {"consent": "off", "press": True, "observer_model": 1}),
        ):
            reading_policy.set_consent(config, granted, now=1_700_000_100.0)
            with self._counting_model() as calls, self._serving(self._app(config, state)) as port:
                for headers in (
                    {"Sec-Fetch-Site": "same-site"},
                    {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
                ):
                    status, _ = self._post(port, body, headers=headers)
                    self.assertEqual(403, status)
                    stored = reading_policy.status(config, now=1_700_000_100.0)
                    self.assertEqual(granted, stored["consent"])
                    self.assertEqual(not granted, stored["off"])
                self.assertEqual([], calls)

    def test_daily_limit_refuses_before_call_and_reports_the_release_time(self) -> None:
        config, state = self._runtime()
        # Two short of the limit, later than the presses, so the release time is the first press's.
        for index in range(reading_policy.DAILY_CAP - 2):
            reading_policy.reserve(config, now=1_700_000_200.0 + index, provider="claude")
        with self._counting_model() as calls, self._serving(self._app(config, state)) as port:
            for _ in range(2):
                status, _ = self._post(port, self._press(allow=True, words_destination=""))
                self.assertEqual(202, status)
            status, body = self._post(port, self._press(allow=True, words_destination=""))
        self.assertEqual(429, status)
        self.assertEqual(2, len(calls))
        self.assertEqual(100, reading_policy.DAILY_CAP)
        self.assertEqual(1_700_086_500.0, json.loads(body)["reading"]["retry_at"])

    @staticmethod
    def _one_session_harness(harness: str = "pi", *, aged: bool = False, **row_over: Any) -> Any:
        """A harness publishing exactly the row the route looks for.

        Without it the application collects nothing, `_send_reading` returns at
        its no-rows arm BEFORE it claims the slot or reaches the model, and
        every "the model was never invoked" assertion in this class passes no
        matter what the gate does. That is how the first version of this class
        certified a safety property it could not observe.
        """

        def collect(
            config: Any, state: Any, now: float, window_hours: float, show_all: bool
        ) -> list[dict[str, Any]]:
            # Positional, because `Application.collect` calls it positionally.
            # A keyword-only signature raises inside the failure boundary,
            # which swallows it and yields no rows -- and no rows is exactly
            # the state that made this class unfalsifiable.
            del config, state, now, window_hours
            # An aged session is outside the normal window, as Claude's
            # collector leaves one out unless the reader asked for all.
            if aged and not show_all:
                return []
            row = runtime_sessions.base_session(harness, "s1", "proj")
            row.update({"state": "working", "active": True, "last_activity": 1_700_000_000.0})
            row.update(row_over)
            return [row]

        return harness_registry.HarnessSpec(
            key=harness, label=harness.title(), discover=lambda *_: True, collect=collect
        )

    def _app(
        self,
        config: Any,
        state: Any,
        harness: str = "pi",
        row: dict[str, Any] | None = None,
        *,
        aged: bool = False,
    ) -> Any:
        """An application over that one session, with an annotation on it."""
        annotation_store.annotate(
            config, state, harness, "s1", goal="ship the parser", output="", now=10.0
        )
        return aggregate.Application(
            config,
            state,
            (self._one_session_harness(harness, aged=aged, **(row or {})),),
            native_notifier=lambda _p: "",
            popup_notifier=lambda _t, _b: None,
            diagnostic_sink=lambda _m: None,
            clock=lambda: 1_700_000_100.0,
        )

    @contextlib.contextmanager
    def _serving(self, application: Any) -> Any:
        """The route over a socket, with every outcome a job writes recorded."""
        self.outcomes: list[dict[str, Any]] = []
        record_reading = annotation_readings.record_reading
        record_withheld = annotation_readings.record_withheld

        def reading_written(*args: Any, **kwargs: Any) -> Any:
            self.outcomes.append({"produced": True, "reason": ""})
            return record_reading(*args, **kwargs)

        def withheld_written(*args: Any, **kwargs: Any) -> Any:
            self.outcomes.append(
                {"produced": False, "reason": kwargs["reason"], "spent": kwargs["spent"]}
            )
            return record_withheld(*args, **kwargs)

        httpd = make_server(application=application)
        thread = serve_until_closed(httpd)
        try:
            with (
                mock.patch.object(self, "press_config", application.config),
                mock.patch.object(annotation_readings, "record_reading", reading_written),
                mock.patch.object(annotation_readings, "record_withheld", withheld_written),
            ):
                yield httpd.server_port
                self._settle()
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    def _post(
        self,
        port: int,
        payload: Any,
        *,
        settle: bool = True,
        headers: dict[str, str] | None = None,
        path: str = "/api/reading",
    ) -> tuple[int, bytes]:
        """One press. A press that started a job is waited out unless told not to.

        The reading runs after the reply now (DRC-4686), so a test asserting
        what the press did must wait for the job, and `self.outcomes` holds
        what each finished job wrote.
        """
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request(
                "POST",
                path,
                body=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", **(headers or {})},
            )
            response = conn.getresponse()
            status, body = response.status, response.read()
        finally:
            conn.close()
        if settle and status == 202:
            self._settle()
        return status, body

    # One entry naming the fixture session, so the ledger is never the reason
    # the model is not reached. Without it `produce` returns `ledger-empty`
    # ahead of the subprocess on EVERY path, and "the model was never invoked"
    # is true whatever the gate does -- the second way this class was
    # unfalsifiable, after the no-rows arm.
    FACT: ClassVar[dict[str, Any]] = {
        "fact_id": "f1",
        "type": "user_message",
        "by": "",
        "summary": "ship the parser please",
        "at": 1_700_000_000.0,
        "evidence": {"source": "root transcript", "confidence": "exact"},
        "source_session": {"harness": "pi", "sid": "s1"},
    }

    @contextlib.contextmanager
    def _counting_model(
        self,
        installed: tuple[str, ...] = ("codex",),
        *,
        status: str = "ok",
        launch_finds: tuple[str, ...] | None = None,
        harness: str = "pi",
        destination: str = "",
        extra_facts: tuple[dict[str, Any], ...] = (),
        tails: dict[str, str] | None = None,
        on_collect: Any = None,
    ) -> Any:
        """A model per provider that records every invocation and runs no subprocess.

        Also supplies the observed record, because a gate is only proven by a
        non-invocation when an invocation was otherwise going to happen, and
        the machine: `installed` is what the route resolver finds on PATH, and
        `launch_finds` what each model finds at launch (the same, by default).
        Every call lands in `calls`; `self.providers` says whose each one was.

        `destination` is what the route names for tool output on this machine,
        "" (cannot be named) unless a test says otherwise, so no real
        environment or managed setting decides a test. `extra_facts` and
        `tails` are the session's checks and what the press reads of them.
        """
        calls: list[str] = []
        self.providers: list[str] = []
        found = installed if launch_finds is None else launch_finds

        def model(provider: str) -> Any:
            class _Model:
                def __init__(self, _config: Any, **_kw: Any) -> None:
                    pass

                def __call__(self, prompt: str, **_kw: Any) -> tuple[str, str]:
                    calls.append(prompt)
                    outer.providers.append(provider)
                    return "{}", status

                def available(self) -> bool:
                    return provider in found

                unavailable_reason = (
                    reading_wording.WITHHELD_CLAUDE_UNAVAILABLE
                    if provider == "claude"
                    else reading_wording.WITHHELD_MODEL_UNAVAILABLE
                )

            return _Model

        outer = self
        with (
            mock.patch.object(runtime_reading, "CodexReadingModel", model("codex")),
            mock.patch.object(runtime_reading, "ClaudeReadingModel", model("claude")),
            mock.patch.object(
                shutil,
                "which",
                lambda name, **_: f"/usr/local/bin/{name}" if name in installed else None,
            ),
            mock.patch.object(
                runtime_project_context,
                "focused_transcript",
                return_value="/recorded/session.jsonl",
            ),
            mock.patch.object(
                runtime_project_context,
                "collect",
                lambda *_a, **_k: (
                    (on_collect() if on_collect else None)
                    or {
                        "semantic": {
                            "facts": [
                                {**self.FACT, "source_session": {"harness": harness, "sid": "s1"}},
                                *extra_facts,
                            ]
                        }
                    }
                ),
            ),
            mock.patch.object(runtime_reading_route, "destination", lambda *_a, **_k: destination),
            mock.patch.object(
                press_checks,
                "press_checks",
                lambda *_a, **_k: tool_entries.PressChecks(dict(tails or {}), frozenset()),
            ),
        ):
            yield calls

    def _press(self, **over: Any) -> dict[str, Any]:
        """Draw under the serving machine's pins. Keep any explicitly drawn token unchanged."""
        body = {
            "harness": "pi",
            "sid": "s1",
            "press": True,
            "observer_model": 1,
            "provider": "codex",
        }
        body.update(over)
        if body["provider"] == "claude":
            body.setdefault("model", model_runners.CLAUDE_READING_MODEL)
        if "mode" not in body and "consent_token" not in body and self.press_config is not None:
            route = runtime_reading_route.resolve(str(body["harness"]), config=self.press_config)
            if "consent_token" in route:
                body["consent_token"] = route["consent_token"]
        return body

    def test_a_reader_pressing_while_the_check_has_not_run_spends_nothing(self) -> None:
        """The condition on enabling, asserted where a curl would try it."""
        config, state = self._runtime()
        with (
            mock.patch.object(annotation_records, "ABSTENTION_CHECK", "not-run"),
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, _ = self._post(port, self._press())
        self.assertEqual(503, status)
        self.assertEqual([], calls, "the model ran behind a closed gate")

    def test_a_press_reads_every_outcome_line_the_reader_typed(self) -> None:
        """DRC-4685: the reading route is the one caller that reads the lines.

        `produce` defaults to the goal alone, which is the unasked lane's guard,
        so the route's own `read_lines=True` is the half that must be bound here.
        """
        config, state = self._runtime()
        application = self._app(config, state)
        annotation_store.annotate(
            config,
            state,
            "pi",
            "s1",
            lines=["the parser rejects bad input", "a regression test covers it"],
            expected_revision=1,
            now=11.0,
        )
        work = {
            **self.FACT,
            "fact_id": "w1",
            "type": "work_result",
            "summary": "wrote the parser",
            "by": "agent",
        }
        with (
            self._counting_model(extra_facts=(work,)) as calls,
            self._serving(application) as port,
        ):
            status, _ = self._post(port, self._press())
        self.assertEqual(202, status)
        self.assertEqual(1, len(calls))
        self.assertIn('<outcome_line n="1">', calls[0])
        self.assertIn('<outcome_line n="2">', calls[0])
        entry = annotation_file.find(annotation_file.load(config), "pi", "s1")
        assert entry is not None
        self.assertEqual({"goal", "line_1", "line_2"}, set(entry["assessment"]["criteria"]))

    def test_the_accepted_case_review_allows_one_explicit_reading(self) -> None:
        self.assertEqual("accepted", annotation_records.ABSTENTION_CHECK)
        config, state = self._runtime()
        with (
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, _ = self._post(port, self._press())
        self.assertEqual(202, status)
        self.assertEqual(1, len(calls))

    def test_every_closed_gate_refuses_before_the_model_is_reached(self) -> None:
        cases: tuple[tuple[str, dict[str, Any], dict[str, Any], int], ...] = (
            ("annotations off", {"annotations_enabled": False}, {}, 503),
            ("model off", {"model_calls_disabled": True}, {}, 503),
            ("no disclosure echo", {}, {"observer_model": 0}, 400),
            ("no press", {}, {"press": False}, 400),
            ("press absent", {}, {"press": None}, 400),
            ("no harness", {}, {"harness": ""}, 400),
            ("no sid", {}, {"sid": ""}, 400),
            ("harness not a string", {}, {"harness": 7}, 400),
        )
        for label, runtime_changes, body_changes, expected in cases:
            with self.subTest(gate=label):
                config, state = self._runtime(**runtime_changes)
                with (
                    mock.patch.object(
                        annotation_records,
                        "ABSTENTION_CHECK",
                        annotation_records.ABSTENTION_CHECK_PASSED,
                    ),
                    self._counting_model() as calls,
                    self._serving(self._app(config, state)) as port,
                ):
                    status, _ = self._post(port, self._press(**body_changes))
                self.assertEqual(expected, status, label)
                self.assertEqual([], calls, f"{label}: the model ran behind a closed gate")

    def test_a_discarded_session_is_refused_by_name_and_not_as_nothing_typed(self) -> None:
        """DRC-4565. Two empty states, and the route answered with the wider one.

        A discard record has no revisions, so `_readable`'s `not revisions`
        arm caught it and the reader was told nothing had ever been typed
        against a session they had typed against and then deleted. The
        distinction is not cosmetic here: it is the only place the route can
        say what became of the words.
        """
        config, state = self._runtime()
        application = self._app(config, state)
        annotation_discard.clear(
            config, state, "pi", "s1", now=1_700_000_050.0, diagnostic_sink=lambda _m: None
        )
        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(application) as port,
        ):
            status, _body = self._post(port, self._press())

        self.assertEqual(202, status)
        answer = self.outcomes[-1]
        self.assertFalse(answer["produced"])
        self.assertEqual(reading_wording.WITHHELD_DISCARDED, answer["reason"])
        self.assertNotEqual(reading_wording.WITHHELD_NOTHING_TYPED, answer["reason"])
        # Refused before the subprocess, like every other gate in this class.
        self.assertEqual([], calls, "the model ran against a discarded session")
        # And nothing was written onto the record: it stays text-free.
        entry = annotation_file.find(annotation_file.load(config), "pi", "s1")
        assert entry is not None
        self.assertNotIn("withheld", entry)
        self.assertNotIn("readings", entry)

    def test_a_session_nobody_typed_against_still_answers_nothing_typed(self) -> None:
        """The other side of the pair, so the mutation binds in both
        directions. Swapping the two sentences would leave the test above
        green on its own."""
        config, state = self._runtime()
        application = self._app(config, state)
        annotation_store.annotate(config, state, "pi", "s1", goal="", output="", now=20.0)
        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(application) as port,
        ):
            _status, _body = self._post(port, self._press())

        self.assertEqual(reading_wording.WITHHELD_NOTHING_TYPED, self.outcomes[-1]["reason"])
        self.assertEqual([], calls)

    def test_a_lured_request_cannot_spend_a_readers_capacity(self) -> None:
        """Each shape this route refuses that `_local_ok` alone would admit.

        `do_POST` already refuses `cross-site`, so asserting only that proves
        nothing about this route's own gate: measured, deleting the gate's
        navigation clause left a cross-site-only test green. `same-site` and a
        same-origin document navigation are the two shapes `_local_ok` admits
        and `_loopback_resource_ok` does not, and they are what this asserts.
        """
        cases = (
            ("same-site fetch", {"Sec-Fetch-Site": "same-site"}),
            (
                "same-origin navigation",
                {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
            ),
            ("cross-site navigation", {"Sec-Fetch-Site": "cross-site"}),
        )
        for label, headers in cases:
            with self.subTest(shape=label):
                config, state = self._runtime()
                with (
                    mock.patch.object(
                        annotation_records,
                        "ABSTENTION_CHECK",
                        annotation_records.ABSTENTION_CHECK_PASSED,
                    ),
                    self._counting_model() as calls,
                    self._serving(self._app(config, state)) as port,
                ):
                    status, _ = self._post(port, self._press(), headers=headers)
                self.assertEqual(403, status, label)
                self.assertEqual([], calls, label)

    def test_an_open_gate_really_does_reach_the_model(self) -> None:
        """The positive control, and without it this whole class proves nothing.

        Every other test here asserts the model was NOT invoked. That is only
        evidence if an invocation is observable in the first place. The first
        version of this class had no session and no annotation, so
        `_send_reading` returned at its no-rows arm ahead of the model on every
        path -- and deleting the entire gate left all five assertions green.

        This is the test that makes the other five mean something.
        """
        config, state = self._runtime()
        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press())
        self.assertEqual(202, status)
        self.assertEqual(1, len(calls), "the open gate did not reach the model")
        self.assertIn("ship the parser", calls[0], "the reader's goal was not sent")
        self.assertTrue(json.loads(body)["ok"])

    @contextlib.contextmanager
    def _github(
        self,
        config: Any,
        state: Any,
        *,
        folder: str = "/recorded",
        identity: Any = _FOLDER_IDENTITY,
    ) -> Any:
        """The route over one session whose goal names a pull request, with a stub `gh`.

        `folder` is the working directory the harness is taken to have recorded; empty is a
        harness that records none, which launches nothing. `identity` is what the folder's git
        reads as, and None is a folder whose commit cannot be read, which launches nothing either.

        `gh` resolves to the stub and its calls land in the stub's log, so what the press
        started is read off a file and no real login or network is involved.
        """
        stub = StubGh(self)
        # The floor is the process's, and the clock here never moves, so a read an earlier test made
        # would answer this one.
        runtime_ci_read.FLOOR.clear()
        application = self._app(config, state)
        annotation_store.annotate(
            config, state, "pi", "s1", goal=f"Make CI green on {GOAL_URL}", output="", now=11.0
        )
        which = lambda name, _env: str(stub.bin / "gh") if name == "gh" else None  # noqa: E731
        with (
            mock.patch.object(runtime_git_status, "executable", which),
            mock.patch.object(
                transcript_lookup,
                "resolve_transcript",
                return_value="/recorded/session.jsonl" if folder else "",
            ),
            mock.patch.object(runtime_project_context, "session_folder", return_value=folder),
            mock.patch.object(runtime_ci_read, "probe_session", return_value=identity),
            mock.patch.dict(os.environ, {"CI_STUB_DIR": str(stub.folder)}),
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(application) as port,
        ):
            self.stub, self.model_calls = stub, calls
            yield port

    def _drawn_press(self, port: int) -> dict[str, Any]:
        route = self._data(port)["reading_routes"]["pi"]
        return self._press(consent_token=route["consent_token"])

    def _nothing_started(self, config: Any, port: int, payload: dict[str, Any]) -> tuple[int, Any]:
        with (
            mock.patch.object(
                http_api._RequestHandler, "_reading_permission", return_value={"reason": ""}
            ) as permission,
            mock.patch.object(annotation_store, "adopt", return_value="refused") as adopt,
            mock.patch.object(live_monitor, "start_with_priority") as slot,
            mock.patch.object(lane_permission, "note") as note,
            mock.patch.object(focused_context, "_read_ci") as ci,
        ):
            status, raw = self._post(port, payload)
            for action in (permission, adopt, slot, note, ci):
                action.assert_not_called()
        answer = json.loads(raw)
        self.assertFalse(answer["ok"])
        self.assertFalse(answer["produced"])
        self.assertNotIn("job", answer)
        self.assertNotIn("notice", answer)
        self.assertEqual([], self.model_calls)
        self.assertEqual([], self.stub.calls)
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])
        return status, answer

    def test_a_reader_with_an_old_page_must_reload_before_a_check_can_start(self) -> None:
        config, state = self._runtime()
        with self._github(config, state) as port:
            payload = self._press(adopt="first-prompt")
            payload.pop("consent_token", None)
            invalid: tuple[Any, ...] = (
                None,
                1,
                [],
                "a" * 63,
                "a" * 65,
                "A" * 64,
                "g" * 64,
                "a" * 64 + "\n",
            )
            for fields in [{}, *({"consent_token": value} for value in invalid)]:
                status, answer = self._nothing_started(config, port, {**payload, **fields})
                self.assertEqual((400, "page-outdated"), (status, answer["reason"]))
                self.assertFalse(answer["route"]["provider"])
                self.assertNotIn("consent_token", answer["route"])
                self.assertIn("Reload", answer["route"]["note"])

    def test_a_reader_must_review_changed_ci_or_destination_before_spending_once(self) -> None:
        for before, after, moved in ((True, False, ""), (False, True, ""), (True, True, "gateway")):
            with self.subTest(before=before, after=after, moved=moved):
                config, state = self._runtime()
                self.assertTrue(runtime_ci_read.set_setting(config, on=before))
                with self._github(config, state) as port:
                    drawn = self._drawn_press(port)
                    self.assertTrue(runtime_ci_read.set_setting(config, on=after))
                    with mock.patch.object(
                        runtime_reading_route, "destination", return_value=moved
                    ):
                        status, answer = self._nothing_started(
                            config, port, {**drawn, "adopt": "first-prompt"}
                        )
                        self.assertEqual((409, "send-settings-changed"), (status, answer["reason"]))
                        route = answer["route"]
                        self.assertEqual(moved, route["words_destination"])
                        self.assertEqual(
                            after, runtime_reading_route.CI_READ_PART in route["disclosure"]
                        )
                        self.assertTrue(route["consent_token"] != drawn["consent_token"])
                        refreshed = self._data(port)["reading_routes"]["pi"]
                        self.assertEqual(moved, refreshed["words_destination"])
                        self.assertTrue(refreshed["consent_token"] == route["consent_token"])
                        status, _ = self._post(
                            port, {**drawn, "consent_token": route["consent_token"]}
                        )
                        self.assertEqual(202, status)
                        self.assertEqual(1, len(self.model_calls))
                        self.assertEqual(
                            1, reading_policy.status(config, now=1_700_000_100.0)["used"]
                        )

    def test_a_reader_can_stop_a_pending_ci_read_but_cannot_add_one_to_a_running_check(
        self,
    ) -> None:
        for before, after in ((False, True), (True, False), (True, True)):
            with self.subTest(before=before, after=after):
                self._switch_during_check(before=before, after=after)

    def _switch_during_check(self, *, before: bool, after: bool) -> None:
        config, state = self._runtime()
        self.assertTrue(runtime_ci_read.set_setting(config, on=before))
        ready = threading.Event()
        resume = threading.Event()
        produce = codex_reading.produce

        def paused(*args: Any, **kwargs: Any) -> Any:
            ready.set()
            resume.wait(WAIT_SEC)
            return produce(*args, **kwargs)

        with (
            self._github(config, state) as port,
            mock.patch.object(codex_reading, "produce", paused),
            mock.patch.object(runtime_ci_read, "read", wraps=runtime_ci_read.read) as read,
        ):
            try:
                status, _ = self._post(port, self._drawn_press(port), settle=False)
                self.assertEqual(202, status)
                self.assertTrue(ready.wait(WAIT_SEC))
                self.assertTrue(runtime_ci_read.set_setting(config, on=after))
            finally:
                resume.set()
            self._settle()
            self.assertEqual(int(before and after), read.call_count)
            self.assertEqual(before and after, bool(self.stub.calls))
            if before and after:
                self.assertEqual("acme/widgets", read.call_args.args[0].repository)
                self.assertEqual(12, read.call_args.args[0].number)
            self.assertEqual(1, len(self.model_calls))

    def test_a_press_reads_the_goals_pull_request_and_stores_what_it_read(self) -> None:
        config, state = self._runtime()
        with self._github(config, state) as port:
            status, _ = self._post(port, self._press())
        self.assertEqual(202, status)
        # A view, two listings and a second view of the one pull request, and one model call.
        self.assertEqual(4, len(self.stub.calls))
        self.assertEqual(1, len(self.model_calls))
        self.assertIn("passed on the pull request", self.model_calls[0])
        entry = annotation_file.find(annotation_file.load(config), "pi", "s1")
        assert entry is not None
        stored = entry["assessment"]["ci"]
        self.assertEqual(("acme/widgets", 12), (stored["repository"], stored["number"]))
        # The session's commit is not the pull request's head, so nothing settles.
        self.assertFalse(stored["head_matches"])

    def test_a_folder_whose_commit_cannot_be_read_starts_no_gh_and_says_why(self) -> None:
        config, state = self._runtime()
        with self._github(config, state, identity=None) as port:
            status, _ = self._post(port, self._press())
        self.assertEqual(202, status)
        self.assertEqual([], self.stub.calls)
        self.assertEqual(1, len(self.model_calls))
        entry = annotation_file.find(annotation_file.load(config), "pi", "s1")
        assert entry is not None
        self.assertEqual(runtime_ci_read.ERROR_NO_COMMIT, entry["assessment"]["ci"]["error"])

    def test_a_session_with_no_recorded_folder_starts_no_gh_and_says_why(self) -> None:
        config, state = self._runtime()
        with self._github(config, state, folder="") as port:
            status, _ = self._post(port, self._press())
        self.assertEqual(202, status)
        self.assertEqual([], self.stub.calls)
        # The reading itself still goes ahead, without the checks.
        self.assertEqual(1, len(self.model_calls))
        entry = annotation_file.find(annotation_file.load(config), "pi", "s1")
        assert entry is not None
        self.assertEqual(runtime_ci_read.ERROR_NO_FOLDER, entry["assessment"]["ci"]["error"])

    def test_the_page_switch_turns_the_read_off_and_back_on(self) -> None:
        config, state = self._runtime()
        with self._github(config, state) as port:
            for answer, expected in (("off", "off"), ("on", "on")):
                status, body = self._post(
                    port, {"ci_read": answer, "press": True, "observer_model": 1}
                )
                self.assertEqual((200, expected), (status, json.loads(body)["ci_read"]))
                before = len(self.stub.calls)
                self._post(port, self._press())
                self.assertEqual(expected == "on", len(self.stub.calls) > before, answer)

    def test_the_notice_names_the_read_only_while_it_is_on(self) -> None:
        config, _state = self._runtime()

        # A route names its parts only when a model CLI is found; CI runners have none.
        def found(name: str) -> str:
            return f"/usr/local/bin/{name}"

        on = runtime_reading_route.resolve("pi", config=config, binary_resolver=found)
        self.assertEqual("on", on["ci_read"])
        self.assertIn(runtime_reading_route.CI_READ_PART, on["disclosure_parts"])
        self.assertTrue(runtime_ci_read.set_setting(config, on=False))
        off = runtime_reading_route.resolve("pi", config=config, binary_resolver=found)
        self.assertEqual("off", off["ci_read"])
        self.assertNotIn(runtime_reading_route.CI_READ_PART, off["disclosure_parts"])
        # The unasked lane is never `on`: no network call happens without a press.
        self.assertTrue(runtime_ci_read.set_setting(config, on=True))
        unasked = runtime_reading_route.resolve(
            "pi", config=config, unasked=True, binary_resolver=found
        )
        self.assertNotEqual("on", unasked["ci_read"])

    def test_the_flag_holds_the_read_off_and_the_page_cannot_lift_it(self) -> None:
        config, state = self._runtime(ci_read_enabled=False)
        with self._github(config, state) as port:
            status, body = self._post(port, {"ci_read": "on", "press": True, "observer_model": 1})
            self.assertEqual((200, "flag-off"), (status, json.loads(body)["ci_read"]))
            self._post(port, self._press())
        self.assertEqual([], self.stub.calls)
        self.assertEqual(1, len(self.model_calls))

    def test_a_paused_press_reads_nothing_from_github(self) -> None:
        config, state = self._runtime()
        with self._github(config, state) as port:
            self._post(port, {"consent": "off", "press": True, "observer_model": 1})
            status, _ = self._post(port, self._press())
        self.assertEqual(403, status)
        self.assertEqual([], self.stub.calls)

    def test_no_observer_model_reads_nothing_from_github(self) -> None:
        config, state = self._runtime(model_calls_disabled=True)
        with self._github(config, state) as port:
            status, _ = self._post(port, self._press())
        self.assertEqual(503, status)
        self.assertEqual([], self.stub.calls)

    def test_a_spent_day_reads_nothing_from_github(self) -> None:
        config, state = self._runtime()
        for index in range(reading_policy.DAILY_CAP):
            reading_policy.reserve(config, now=1_700_000_000.0 + index, provider="codex")
        with self._github(config, state) as port:
            status, _ = self._post(port, self._press())
        self.assertEqual(429, status)
        self.assertEqual([], self.stub.calls)

    # DRC-4686: the press starts a job the server owns, and the page learns of
    # it only from the payload, so a reload is indistinguishable from staying.

    @staticmethod
    def _data(port: int) -> dict[str, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", "/api/data")
            return dict(json.loads(conn.getresponse().read()))
        finally:
            conn.close()

    @contextlib.contextmanager
    def _delayed_provider(self, config: Any, state: Any, harness: str) -> Any:
        """A provider that stops at each phase boundary until the test lets it on.

        `prepare` holds the job while it reads the session's record, `spawn`
        before the CLI exists, `reply` before the CLI answers. `published`
        is the job's phase at every revision any stream was sent.
        """
        gates = {name: threading.Event() for name in ("prepare", "spawn", "reply")}
        reached = {name: threading.Event() for name in ("prepare", "model")}
        calls: list[str] = []
        published: list[str | None] = []
        key = f"{harness}:s1"

        class _Delayed:
            unavailable_reason = reading_wording.WITHHELD_MODEL_UNAVAILABLE

            def __init__(self, _config: Any, *, on_spawn: Any = None, **_kw: Any) -> None:
                self.on_spawn = on_spawn

            @staticmethod
            def available() -> bool:
                return True

            def __call__(self, prompt: str, **_kw: Any) -> tuple[str, str]:
                calls.append(prompt)
                reached["model"].set()
                gates["spawn"].wait(HOLD_SEC)
                self.on_spawn(object())
                gates["reply"].wait(HOLD_SEC)
                return "{}", "ok"

        def facts(*_a: Any, **_k: Any) -> dict[str, Any]:
            if threading.current_thread().name.startswith(runtime_reading_jobs.THREAD_PREFIX):
                reached["prepare"].set()
                gates["prepare"].wait(HOLD_SEC)
            return {
                "semantic": {
                    "facts": [{**self.FACT, "source_session": {"harness": harness, "sid": "s1"}}]
                }
            }

        publish = state.streams.publish

        def recorded(revision: Any) -> None:
            job = reading_slot.published_jobs(config).get(key)
            published.append(job["phase"] if job else None)
            publish(revision)

        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._open_claude(),
            mock.patch.object(runtime_reading, "CodexReadingModel", _Delayed),
            mock.patch.object(runtime_reading, "ClaudeReadingModel", _Delayed),
            mock.patch.object(shutil, "which", lambda n, **_: f"/usr/local/bin/{n}"),
            mock.patch.object(
                runtime_project_context,
                "focused_transcript",
                return_value="/recorded/session.jsonl",
            ),
            mock.patch.object(runtime_project_context, "collect", facts),
            mock.patch.object(runtime_reading_route, "destination", lambda *_a, **_k: ""),
            mock.patch.object(state.streams, "publish", recorded),
        ):
            try:
                yield gates, reached, calls, published
            finally:
                for gate in gates.values():
                    gate.set()
                self._settle()

    def test_a_press_answers_at_once_with_its_job_and_a_reload_shows_the_same_job(self) -> None:
        for harness, provider in (("pi", "codex"), ("claude", "claude")):
            with self.subTest(harness=harness):
                config, state = self._runtime()
                reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
                with (
                    self._delayed_provider(config, state, harness) as (gates, reached, calls, _),
                    self._serving(self._app(config, state, harness)) as port,
                ):
                    press = self._press(harness=harness, provider=provider)
                    status, body = self._post(port, press, settle=False)
                    self.assertEqual(202, status, body)
                    job = json.loads(body)["job"]
                    self.assertEqual("preparing", job["phase"])
                    self.assertEqual([], calls, "the press waited on the model")
                    self.assertTrue(reached["prepare"].wait(WAIT_SEC))
                    reload = self._data(port)["reading_jobs"][f"{harness}:s1"]
                    self.assertEqual((job["id"], "preparing"), (reload["id"], reload["phase"]))
                    gates["prepare"].set()
                    self.assertTrue(reached["model"].wait(WAIT_SEC))
                    gates["spawn"].set()
                    self.assertTrue(
                        self._until(lambda c=config, h=harness: self._phase(c, h) == "waiting")
                    )
                    reload = self._data(port)["reading_jobs"][f"{harness}:s1"]
                    self.assertEqual((job["id"], "waiting"), (reload["id"], reload["phase"]))
                    label = "Claude Code" if harness == "claude" else "Codex"
                    self.assertEqual(
                        ["Preparing what is sent", f"Waiting for {label}", "Checking the reply"],
                        [step["text"] for step in reload["steps"]],
                    )
                    self.assertNotIn("group", reload)
                    gates["reply"].set()
                    self._settle()
                    self.assertNotIn(f"{harness}:s1", self._data(port)["reading_jobs"])
                entry = annotation_file.find(annotation_file.load(config), harness, "s1")
                assert entry is not None
                self.assertIn("assessment", entry)

    def test_the_phases_published_are_the_three_real_ones_in_order(self) -> None:
        for harness, provider in (("pi", "codex"), ("claude", "claude")):
            with self.subTest(harness=harness):
                config, state = self._runtime()
                reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
                with (
                    self._delayed_provider(config, state, harness) as (
                        gates,
                        reached,
                        _calls,
                        published,
                    ),
                    self._serving(self._app(config, state, harness)) as port,
                ):
                    press = self._press(harness=harness, provider=provider)
                    self._post(port, press, settle=False)
                    self.assertTrue(reached["prepare"].wait(WAIT_SEC))
                    gates["prepare"].set()
                    self.assertTrue(reached["model"].wait(WAIT_SEC))
                    gates["spawn"].set()
                    self.assertTrue(
                        self._until(lambda c=config, h=harness: self._phase(c, h) == "waiting")
                    )
                    gates["reply"].set()
                    self._settle()
                # Each phase in its own revision, and once: consecutive repeats
                # are other collections of an unchanged state.
                # The press's own collection comes first, before any job existed.
                runs = [p for i, p in enumerate(published) if i == 0 or published[i - 1] != p]
                self.assertEqual(
                    ["preparing", "waiting", "checking", None], runs[runs.index("preparing") :]
                )

    def test_a_second_press_during_an_analysis_starts_no_second_call(self) -> None:
        for harness, provider in (("pi", "codex"), ("claude", "claude")):
            with self.subTest(harness=harness):
                config, state = self._runtime()
                reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
                with (
                    self._delayed_provider(config, state, harness) as (gates, reached, calls, _),
                    self._serving(self._app(config, state, harness)) as port,
                ):
                    press = self._press(harness=harness, provider=provider)
                    _, body = self._post(port, press, settle=False)
                    job = json.loads(body)["job"]
                    self.assertTrue(reached["prepare"].wait(WAIT_SEC))
                    status, again = self._post(port, press, settle=False)
                    self.assertEqual(409, status)
                    self.assertEqual(job["id"], json.loads(again)["job"]["id"])
                    self.assertEqual("in-flight", json.loads(again)["reason"])
                    gates["prepare"].set()
                    self.assertTrue(reached["model"].wait(WAIT_SEC))
                    gates["spawn"].set()
                    self.assertTrue(
                        self._until(lambda c=config, h=harness: self._phase(c, h) == "waiting")
                    )
                    status, again = self._post(port, press, settle=False)
                    self.assertEqual(409, status)
                    answer = json.loads(again)
                    self.assertEqual(
                        (job["id"], "waiting"), (answer["job"]["id"], answer["job"]["phase"])
                    )
                    gates["reply"].set()
                    self._settle()
                self.assertEqual(1, len(calls), "a second press started a second call")

    def test_a_press_while_the_unasked_lane_reads_the_session_invents_no_job(self) -> None:
        config, state = self._runtime()
        self.assertTrue(reading_slot.claim(config, "pi:s1"))
        self.addCleanup(reading_slot.release, config, "pi:s1")
        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press())
            payload = self._data(port)
        self.assertEqual(409, status)
        answer = json.loads(body)
        self.assertEqual("in-flight", answer["reason"])
        self.assertNotIn("job", answer)
        self.assertEqual({}, payload["reading_jobs"])
        self.assertEqual([], calls)

    def test_a_refusal_at_the_model_seam_writes_nothing_and_ends_the_job(self) -> None:
        """Another tab spent the last reading after this press was admitted."""
        config, state = self._runtime()

        def exhaust() -> None:
            for _ in range(reading_policy.DAILY_CAP):
                reading_policy.reserve(config, now=1_700_000_100.0)

        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model(on_collect=exhaust) as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, _ = self._post(port, self._press())
            payload = self._data(port)
        self.assertEqual(202, status)
        self.assertEqual([], calls)
        self.assertEqual([], self.outcomes, "a refused press wrote an outcome")
        self.assertEqual({}, payload["reading_jobs"])
        self.assertEqual("daily-cap", payload["reading"]["reason"])

    def test_a_job_whose_thread_cannot_start_answers_503_and_frees_the_session(self) -> None:
        """Review F8: without this, every later press answered in-flight until a restart."""
        config, state = self._runtime()
        real_start = threading.Thread.start
        failing = [True]

        def start(thread: threading.Thread) -> None:
            if failing[0] and thread.name.startswith(runtime_reading_jobs.THREAD_PREFIX):
                raise RuntimeError("can't start new thread")
            real_start(thread)

        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
            mock.patch.object(threading.Thread, "start", start),
        ):
            status, _ = self._post(port, self._press())
            self.assertEqual(503, status)
            self.assertIsNone(reading_slot.job(config, "pi:s1"))
            failing[0] = False
            status, _ = self._post(port, self._press())
        self.assertEqual(202, status)
        self.assertEqual(1, len(calls))

    def test_a_press_whose_thread_cannot_start_leaves_the_notice_for_the_next(self) -> None:
        config, state = self._runtime()
        reading_policy.store_path(config).unlink()
        real_start = threading.Thread.start
        failing = [True]

        def start(thread: threading.Thread) -> None:
            if failing[0] and thread.name.startswith(runtime_reading_jobs.THREAD_PREFIX):
                raise RuntimeError("can't start new thread")
            real_start(thread)

        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
            mock.patch.object(threading.Thread, "start", start),
        ):
            status, _ = self._post(port, self._press())
            self.assertEqual(503, status)
            self.assertEqual({}, reading_policy.status(config, now=1_700_000_100.0)["notices"])
            failing[0] = False
            status, body = self._post(port, self._press())
        self.assertEqual(202, status, body)
        self.assertEqual("reading", json.loads(body)["notice"]["kind"])
        self.assertEqual(1, len(calls))

    def test_turning_readings_off_is_accepted_where_analyze_is_unavailable(self) -> None:
        # Goal summaries need neither the annotation store nor a qualified
        # reading provider, so their off switch must not depend on them.
        cases: tuple[tuple[str, dict[str, Any], bool], ...] = (
            ("annotations off", {"annotations_enabled": False}, True),
            ("reading gates closed", {}, False),
            ("model calls refused for the run", {"model_calls_disabled": True}, True),
        )
        for label, runtime_changes, any_enabled in cases:
            with self.subTest(gate=label):
                config, state = self._runtime(**runtime_changes)
                with (
                    mock.patch.object(
                        annotation_records, "any_reading_enabled", return_value=any_enabled
                    ),
                    self._serving(self._app(config, state)) as port,
                ):
                    status, body = self._post(
                        port, {"consent": "off", "press": True, "observer_model": 1}
                    )
                    lured, _ = self._post(
                        port,
                        {"consent": "off", "press": True, "observer_model": 1},
                        headers={"Sec-Fetch-Site": "same-site"},
                    )
                self.assertEqual(200, status, body)
                self.assertEqual(403, lured)
                stored = dataclasses.replace(config, model_calls_disabled=False)
                self.assertTrue(reading_policy.status(stored, now=1_700_000_100.0)["off"])

    def test_readings_turned_off_mid_press_and_left_off_send_nothing(self) -> None:
        config, state = self._runtime()

        def turn_off() -> None:
            reading_policy.set_consent(config, False, now=1_700_000_100.0)

        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model(on_collect=turn_off) as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, _ = self._post(port, self._press())
            payload = self._data(port)
        self.assertEqual(202, status)
        self.assertEqual([], calls)
        self.assertEqual(
            [{"produced": False, "reason": "cancelled-unsent", "spent": False}], self.outcomes
        )
        self.assertEqual({}, payload["reading_jobs"])
        self.assertEqual("model-calls-paused", payload["reading"]["reason"])
        self.assertFalse(payload["reading"]["consent"])

    def _phase(self, config: Any, harness: str) -> str | None:
        job = reading_slot.job(config, f"{harness}:s1")
        return job.phase if job else None

    @staticmethod
    def _until(predicate: Any, timeout: float = WAIT_SEC) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return bool(predicate())

    def _settle(self) -> None:
        """Wait out every reading job this test started, and fail if one hangs."""
        prefix = runtime_reading_jobs.THREAD_PREFIX
        for thread in [t for t in threading.enumerate() if t.name.startswith(prefix)]:
            thread.join(timeout=WAIT_SEC)
            self.assertFalse(thread.is_alive(), f"reading job {thread.name} never finished")

    def test_a_session_nobody_annotated_is_not_confirmed_to_exist(self) -> None:
        """200 and never 404: a harness name is public and a session id is not."""
        config, state = self._runtime()
        with (
            mock.patch.object(
                annotation_records, "ABSTENTION_CHECK", annotation_records.ABSTENTION_CHECK_PASSED
            ),
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press(sid="no-such-session"))
        self.assertEqual(200, status)
        answer = json.loads(body)
        self.assertFalse(answer["produced"])
        self.assertEqual([], calls)

    # DRC-4650: which provider reads a session, and what a press may spend.

    def _claude_press(self, **over: Any) -> dict[str, Any]:
        return self._press(harness="claude", **over)

    def _consents(self, config: Any) -> dict[str, bool]:
        return reading_policy.status(config, now=1_700_000_100.0)["providers"]

    def _stamp(self, config: Any, harness: str) -> str:
        entry = annotation_file.find(annotation_file.load(config), harness, "s1")
        assert entry is not None
        return str(entry.get("assessment", {}).get("stamp", ""))

    def test_a_claude_reading_notices_its_wider_content_without_renewing_allow(self) -> None:
        config, state = self._runtime()
        # A Codex Allow an earlier build stored under the narrower, words-only disclosure.
        reading_policy.set_consent(config, False, now=1_700_000_100.0)
        reading_policy.set_consent(
            config,
            True,
            now=1_700_000_100.0,
            provider="codex",
            content=reading_policy.WORDS_CONTENT_VERSION,
        )
        with self._counting_model(harness="pi") as calls:
            with self._serving(self._app(config, state, "pi")) as port:
                status, body = self._post(
                    port,
                    self._press(
                        allow=True,
                        words_destination="",
                        content=999,
                        content_version=999,
                    ),
                )
                self.assertEqual(202, status, body)
            self.assertEqual(1, len(calls))
            route = runtime_reading_route.resolve("pi", config=config)
            self.assertNotIn("the agent's messages", route["disclosure"])
            self.assertNotIn("newest final reply", route["disclosure"])

        _, state = make_runtime(state_home=config.state_home, state_dir=config.state_dir)
        with (
            self._counting_model(harness="claude") as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(port, self._claude_press())
            self.assertEqual(202, status, body)
            answer = json.loads(body)
            self.assertEqual(reading_policy.CONTENT_VERSION, answer["notice"]["content"])
            self.assertEqual(
                reading_policy.CONTENT_CHANGED,
                reading_policy.status(config, now=1_700_000_100.0)["rebind"]["codex"],
            )
            self.assertIn(
                "the agent's messages",
                runtime_reading_route.resolve("claude", config=config)["disclosure"],
            )
            self.assertIn(
                "newest final reply",
                runtime_reading_route.resolve("claude", config=config)["disclosure"],
            )
            self.assertEqual(1, len(calls))
            self.assertEqual(2, reading_policy.status(config, now=1_700_000_100.0)["used"])
            status, body = self._post(
                port,
                self._claude_press(allow=True, words_destination=""),
            )
            self.assertEqual(202, status, body)
            self.assertEqual(2, len(calls))
            status, body = self._post(port, self._claude_press())
            self.assertEqual(202, status, body)
            self.assertEqual(3, len(calls))

    def test_prior_claude_content_versions_run_with_a_notice(self) -> None:
        for version in (2, 3):
            with self.subTest(version=version):
                config, state = self._runtime()
                reading_policy.set_consent(
                    config,
                    True,
                    now=1_700_000_100.0,
                    provider="codex",
                    destination="OpenAI",
                    tool_output="OpenAI",
                )
                assert runtime_io.sqlite_module is not None
                with contextlib.closing(
                    runtime_io.sqlite_module.connect(reading_policy.store_path(config))
                ) as db:
                    db.execute("UPDATE permission_disclosure SET version = ?", (version,))
                    db.commit()
                with (
                    self._counting_model(harness="claude", destination="OpenAI") as calls,
                    self._serving(self._app(config, state, "claude")) as port,
                ):
                    status, body = self._post(port, self._claude_press())
                    self.assertEqual(202, status, body)
                    self.assertEqual(
                        reading_policy.CONTENT_VERSION, json.loads(body)["notice"]["content"]
                    )
                    self.assertEqual(
                        reading_policy.CONTENT_CHANGED,
                        reading_policy.status(
                            config, now=1_700_000_100.0, destinations={"codex": "OpenAI"}
                        )["rebind"]["codex"],
                    )
                    self.assertEqual(1, reading_policy.status(config, now=1_700_000_100.0)["used"])
                    self.assertEqual(1, len(calls))
                    status, body = self._post(
                        port,
                        self._claude_press(
                            allow=True, words_destination="OpenAI", tool_output="OpenAI"
                        ),
                    )
                    self.assertEqual(202, status, body)
                    self.assertEqual(2, len(calls))
                    status, body = self._post(port, self._claude_press())
                    self.assertEqual(202, status, body)
                    self.assertEqual(3, len(calls))

    def test_a_claude_code_session_on_this_build_is_read_by_claude_code_when_it_is_installed(
        self,
    ) -> None:
        """The owner's acceptance of 2026-10-02, with no gate patched: `claude` on PATH."""
        config, state = self._runtime()
        with (
            self._counting_model(("codex", "claude"), harness="claude") as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(
                port, self._claude_press(provider="claude", allow=True, words_destination="")
            )
        self.assertEqual(202, status, body)
        self.assertEqual(1, len(calls))
        self.assertEqual(["claude"], self.providers)
        self.assertIn(model_runners.CLAUDE_READING_MODEL, self._stamp(config, "claude"))

    def test_a_claude_code_session_without_claude_on_path_is_read_by_codex(self) -> None:
        config, state = self._runtime()
        with (
            self._counting_model(("codex",), harness="claude") as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(port, self._claude_press())
        self.assertEqual(202, status, body)
        self.assertEqual(1, len(calls))
        self.assertEqual(["codex"], self.providers)
        self.assertIn(model_runners.OBSERVER_MODEL, self._stamp(config, "claude"))

    def test_a_forged_claude_press_on_a_codex_route_spends_nothing_and_saves_nothing(
        self,
    ) -> None:
        config, state = self._runtime()
        before = self._consents(config)
        with (
            self._counting_model(("codex",), harness="claude") as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(
                port, self._claude_press(provider="claude", allow=True, words_destination="")
            )
        self.assertEqual(409, status)
        answer = json.loads(body)
        self.assertEqual("provider-changed", answer["reason"])
        self.assertFalse(answer["produced"])
        self.assertEqual("codex", answer["route"]["provider"])
        self.assertEqual([], calls)
        self.assertEqual(before, self._consents(config))
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def test_a_press_that_names_no_provider_is_not_taken_as_consent_to_one(self) -> None:
        config, state = self._runtime()
        with (
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            body = self._press()
            del body["provider"]
            status, _ = self._post(port, body)
        self.assertEqual(409, status)
        self.assertEqual([], calls)

    def test_with_no_reader_for_this_harness_a_press_is_refused_before_anything(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(config, False, now=1_700_000_100.0)
        for provider in ("", "codex", "claude"):
            with (
                self.subTest(provider=provider),
                self._closed_claude(),
                self._counting_model(("claude",), harness="claude") as calls,
                self._serving(self._app(config, state, "claude")) as port,
            ):
                status, body = self._post(port, self._claude_press(provider=provider, allow=True))
                self.assertEqual(503, status)
                answer = json.loads(body)
                self.assertEqual(
                    runtime_reading_route.REASON_UNQUALIFIED_OTHER_MISSING, answer["reason"]
                )
                self.assertEqual("", answer["route"]["provider"])
                self.assertEqual([], calls)
                self.assertEqual({"codex": False, "claude": False}, self._consents(config))
                self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])

    # DRC-4679: a session waiting at its prompt, and where typed words start reading work.

    WAITING: ClassVar[dict[str, Any]] = {
        "state": "idle",
        "active": False,
        "finished_at": 1_700_000_050.0,
        "acquisition": "event",
    }

    def test_a_claude_code_reader_pressing_on_a_session_waiting_at_its_prompt_gets_its_last_turn(
        self,
    ) -> None:
        config, state = self._runtime()
        with (
            self._counting_model(("codex",), harness="claude") as calls,
            self._serving(self._app(config, state, "claude", row=self.WAITING)) as port,
        ):
            status, body = self._post(port, self._claude_press())
        self.assertEqual(202, status, body)
        self.assertTrue(self.outcomes[-1]["produced"], body)
        self.assertEqual(1, len(calls))
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        self.assertEqual(reading_wording.SCOPE_LAST_TURN, entry["assessment"]["scope"])

    def test_a_codex_reader_pressing_on_a_session_stopped_at_its_prompt_gets_its_last_turn(
        self,
    ) -> None:
        # Owner, 2026-11-02: Codex is read at a turn stop on a press. A record written after the
        # stop (a later turn's entry) is counted as not read, as it is on Claude Code.
        config, state = self._runtime()
        later = {**self.FACT, "fact_id": "f2", "at": 1_700_000_090.0, "summary": "a newer turn"}
        with (
            self._counting_model(("codex",), harness="codex", extra_facts=(later,)) as calls,
            self._serving(self._app(config, state, "codex", row=self.WAITING)) as port,
        ):
            before = self._published_row(port, "codex")
            status, body = self._post(port, self._press(harness="codex"))
        self.assertEqual(
            {"ok": True, "reason": None, "until": None, "sentence": None},
            before["reading_eligibility"],
        )
        self.assertEqual(202, status, body)
        self.assertTrue(self.outcomes[-1]["produced"], body)
        self.assertEqual(1, len(calls))
        entry = annotation_file.find(annotation_file.load(config), "codex", "s1")
        assert entry is not None
        self.assertEqual(reading_wording.SCOPE_LAST_TURN, entry["assessment"]["scope"])
        self.assertIn("ship the parser please", calls[0])
        self.assertNotIn("a newer turn", calls[0])

    def test_a_codex_rollouts_own_turn_finish_is_enough_for_a_press_with_no_hook(self) -> None:
        config, state = self._runtime()
        recorded = {**self.WAITING, "finished_at": None, "turn_end_at": 1_700_000_050.0}
        with (
            self._counting_model(("codex",), harness="codex") as calls,
            self._serving(self._app(config, state, "codex", row=recorded)) as port,
        ):
            status, body = self._post(port, self._press(harness="codex"))
        self.assertEqual(202, status, body)
        self.assertEqual(1, len(calls))
        entry = annotation_file.find(annotation_file.load(config), "codex", "s1")
        assert entry is not None
        self.assertEqual(reading_wording.SCOPE_LAST_TURN, entry["assessment"]["scope"])
        self.assertEqual(
            reading_wording.SCOPE_TEXT_LAST_TURN_TRANSCRIPT_CODEX,
            entry["assessment"]["scope_text"],
        )

    IDLE_UNKNOWN: ClassVar[dict[str, Any]] = {
        "state": "idle",
        "active": False,
        "acquisition": "event",
    }

    def test_a_saved_claude_goal_with_no_recorded_turn_stop_is_read_up_to_its_last_entry(
        self,
    ) -> None:
        # Owner, 2026-10-20: an idle session whose last turn has no recorded finish is read the
        # way a running one is, at the mid-flight scope, and says it was idle.
        config, state = self._runtime()
        with (
            self._counting_model(("codex",), harness="claude") as calls,
            self._serving(self._app(config, state, "claude", row=self.IDLE_UNKNOWN)) as port,
        ):
            before = self._published_row(port, "claude")
            status, body = self._post(port, self._claude_press())
        self.assertEqual("ship the parser", before["annotation_goal"])
        self.assertEqual(
            {"ok": True, "reason": None, "until": None, "sentence": None},
            before["reading_eligibility"],
        )
        self.assertEqual(202, status, body)
        self.assertTrue(self.outcomes[-1]["produced"], body)
        self.assertEqual(1, len(calls))
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        self.assertEqual(reading_wording.SCOPE_MID_FLIGHT, entry["assessment"]["scope"])
        self.assertEqual(
            reading_wording.SCOPE_TEXT_MID_FLIGHT_IDLE, entry["assessment"]["scope_text"]
        )

    def test_a_press_the_board_says_cannot_read_starts_no_job_and_counts_no_attempt(
        self,
    ) -> None:
        # Pi, a harness outside `TURN_STOP_HARNESSES`: the one an idle row is still refused for.
        config, state = self._runtime()
        # Paused, then resumed: model calls on, and no provider holds an Allow.
        reading_policy.set_consent(config, False, now=1_700_000_100.0)
        reading_policy.resume(config, now=1_700_000_100.0)
        started: list[str] = []
        start_job = reading_slot.start_job

        def counted(*args: Any, **kwargs: Any) -> Any:
            started.append(str(args[1]))
            return start_job(*args, **kwargs)

        with (
            mock.patch.object(reading_slot, "start_job", counted),
            self._counting_model() as calls,
            self._serving(self._app(config, state, "pi", row=self.IDLE_UNKNOWN)) as port,
        ):
            status, body = self._post(port, self._press(allow=True, words_destination=""))
            published = self._published_row(port, "pi")
        self.assertEqual(200, status, body)
        answer = json.loads(body)
        self.assertEqual(reading_wording.WITHHELD_IDLE_UNKNOWN, answer["withheld"])
        self.assertIsNone(answer["until"])
        # The same answer the board published before the press.
        self.assertEqual(
            {
                "ok": False,
                "reason": reading_wording.WITHHELD_IDLE_UNKNOWN,
                "until": None,
                "sentence": answer["sentence"],
            },
            published["reading_eligibility"],
        )
        self.assertEqual([], started, "a reading job was registered")
        self.assertEqual({}, reading_slot.published_jobs(config))
        self.assertEqual([], calls)
        self.assertEqual([], self.outcomes)
        entry = annotation_file.find(annotation_file.load(config), "pi", "s1")
        assert entry is not None
        self.assertEqual(0, entry.get("readings", 0), "an attempt was counted")
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])
        # The legacy Allow the press carried records nothing, narrow or wide.
        self.assertFalse(reading_policy.status(config, now=1_700_000_100.0)["words"]["codex"])
        self.assertFalse(self._consents(config)["codex"], "a press granted the unasked lane")

    def _published_row(self, port: int, harness: str) -> dict[str, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", "/api/data")
            rows = expand(json.loads(conn.getresponse().read()))["sessions"]
        finally:
            conn.close()
        row: dict[str, Any] = next(r for r in rows if r["harness"] == harness)
        return row

    @staticmethod
    def _save(port: int, payload: dict[str, Any]) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request(
                "POST",
                "/api/annotate",
                body=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def _saved_revision(self, config: Any) -> Any:
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        return entry["revisions"][-1]

    def test_typed_words_read_work_from_your_latest_message_before_you_saved(self) -> None:
        config, state = self._runtime()
        later = {
            **self.FACT,
            "fact_id": "f2",
            "at": 1_700_000_040.0,
            "source_session": {"harness": "claude", "sid": "s1"},
        }
        after = {**later, "fact_id": "f3", "at": 1_700_000_200.0}
        with (
            self._counting_model(harness="claude", extra_facts=(later, after)),
            self._serving(self._app(config, state, "claude", row=self.WAITING)) as port,
        ):
            status, body = self._save(
                port,
                {
                    "harness": "claude",
                    "sid": "s1",
                    "goal": "add retry to the webhook",
                    "read_from_now": True,
                },
            )
        self.assertEqual(200, status, body)
        revision = self._saved_revision(config)
        self.assertEqual(1_700_000_100.0, revision["at"])
        self.assertEqual(1_700_000_040.0, revision["window_start"])

    def _two_saves(self, first: dict[str, Any], second: dict[str, Any]) -> Any:
        """Save `first` with one message of the reader's on record, then `second` with two.

        One server for both, so the second save meets the first's revision on a
        clock that does not step back, as it would not in life.
        """
        config, state = self._runtime()
        facts: list[dict[str, Any]] = []

        def message(index: int, moment: float) -> dict[str, Any]:
            return {
                **self.FACT,
                "fact_id": f"f{index}",
                "at": moment,
                "source_session": {"harness": "claude", "sid": "s1"},
            }

        with (
            self._counting_model(harness="claude", extra_facts=cast("Any", facts)),
            self._serving(self._app(config, state, "claude", row=self.WAITING)) as port,
        ):
            facts.append(message(2, 1_700_000_040.0))
            status, body = self._save(port, {"harness": "claude", "sid": "s1", **first})
            self.assertEqual(200, status, body)
            opened = self._saved_revision(config)["window_start"]
            facts.append(message(3, 1_700_000_090.0))
            status, body = self._save(port, {"harness": "claude", "sid": "s1", **second})
            self.assertEqual(200, status, body)
        return opened, self._saved_revision(config)

    def test_editing_the_goal_keeps_the_original_reading_start(self) -> None:
        opened, revision = self._two_saves(
            {"goal": "add retry to the webhook", "read_from_now": True},
            {"goal": "add retry to the webhook and record the ruling"},
        )
        self.assertEqual(1_700_000_040.0, opened)
        self.assertEqual("add retry to the webhook and record the ruling", revision["goal"])
        self.assertEqual(1_700_000_040.0, revision["window_start"])

    def test_read_from_now_moves_the_reading_start_to_the_latest_message(self) -> None:
        _, revision = self._two_saves(
            {"goal": "add retry to the webhook", "read_from_now": True},
            {"goal": "add retry to the webhook and record the ruling", "read_from_now": True},
        )
        self.assertEqual(1_700_000_090.0, revision["window_start"])

    def test_read_from_now_must_be_a_boolean(self) -> None:
        config, state = self._runtime()
        with self._serving(self._app(config, state, "claude", row=self.WAITING)) as port:
            status, _ = self._save(
                port,
                {"harness": "claude", "sid": "s1", "goal": "add retry", "read_from_now": "yes"},
            )
        self.assertEqual(400, status)

    def test_words_typed_from_the_all_sessions_view_read_from_your_latest_message(self) -> None:
        config, state = self._runtime()
        later = {
            **self.FACT,
            "fact_id": "f2",
            "at": 1_700_000_040.0,
            "source_session": {"harness": "claude", "sid": "s1"},
        }
        with (
            self._counting_model(harness="claude", extra_facts=(later,)),
            self._serving(self._app(config, state, "claude", row=self.WAITING, aged=True)) as port,
        ):
            status, body = self._save(
                port,
                {
                    "harness": "claude",
                    "sid": "s1",
                    "goal": "add retry to the webhook",
                    "read_from_now": True,
                },
            )
        self.assertEqual(200, status, body)
        self.assertEqual(1_700_000_040.0, self._saved_revision(config)["window_start"])

    def test_a_readers_typed_save_does_not_collect_every_session_when_the_board_already_holds_the_row(
        self,
    ) -> None:
        """Owner, 2026-10-02: a save took about 900 ms, a full all-sessions collection of it."""
        config, state = self._runtime()
        later = {
            **self.FACT,
            "fact_id": "f2",
            "at": 1_700_000_040.0,
            "source_session": {"harness": "claude", "sid": "s1"},
        }
        application = self._app(config, state, "claude", row=self.WAITING)
        variants: list[bool] = []
        collections: list[bool] = []
        original = application.collect_json
        collect = application.collect

        def counted(*, show_all: bool) -> Any:
            variants.append(show_all)
            return original(show_all=show_all)

        def collected(*, show_all: bool) -> Any:
            collections.append(show_all)
            return collect(show_all=show_all)

        with (
            self._counting_model(harness="claude", extra_facts=(later,)),
            mock.patch.object(application, "collect_json", counted),
            mock.patch.object(application, "collect", collected),
            self._serving(application) as port,
        ):
            self._published_row(port, "claude")
            before, collected_before = len(variants), len(collections)
            status, body = self._save(
                port,
                {
                    "harness": "claude",
                    "sid": "s1",
                    "goal": "add retry to the webhook",
                    "read_from_now": True,
                },
            )
        self.assertEqual(200, status, body)
        self.assertNotIn(True, variants[before:], "the save collected every session")
        # The board's row is warm, so the save itself collects nothing: no clear forces one.
        self.assertEqual([], collections[collected_before:])
        # The row the board already held still opens the window at the latest message.
        self.assertEqual(1_700_000_040.0, self._saved_revision(config)["window_start"])

    def test_a_save_whose_record_cannot_be_read_still_saves_and_reads_from_the_save(
        self,
    ) -> None:
        config, state = self._runtime()

        def broken() -> Any:
            message = "the record could not be read"
            raise OSError(message)

        with (
            self._counting_model(harness="claude", on_collect=broken),
            self._serving(self._app(config, state, "claude", row=self.WAITING)) as port,
        ):
            status, body = self._save(
                port,
                {
                    "harness": "claude",
                    "sid": "s1",
                    "goal": "add retry to the webhook",
                    "read_from_now": True,
                },
            )
        self.assertEqual(200, status, body)
        self.assertEqual("stored", json.loads(body)["outcome"])
        revision = self._saved_revision(config)
        self.assertEqual(1_700_000_100.0, revision["window_start"])

    def _open_claude(self) -> Any:
        return mock.patch.object(
            annotation_records,
            "CLAUDE_ABSTENTION_CHECK",
            annotation_records.ABSTENTION_CHECK_PASSED,
        )

    def _closed_claude(self) -> Any:
        return mock.patch.object(
            annotation_records,
            "CLAUDE_ABSTENTION_CHECK",
            annotation_records.ABSTENTION_CHECK_NOT_RUN,
        )

    def test_claude_readings_need_no_second_provider_allow(self) -> None:
        config, state = self._runtime()
        self.assertEqual({"codex": True, "claude": False}, self._consents(config))
        with (
            self._open_claude(),
            self._counting_model(("codex", "claude"), harness="claude") as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(port, self._claude_press(provider="claude"))
            self.assertEqual(202, status, body)
            self.assertEqual("claude", json.loads(body)["notice"]["provider"])
            self.assertEqual(1, len(calls))
            status, _ = self._post(
                port, self._claude_press(provider="claude", allow=True, words_destination="")
            )
        self.assertEqual(202, status)
        self.assertEqual(["claude", "claude"], self.providers)
        # The legacy `allow` field is a plain press: it records no Claude Code Allow.
        self.assertEqual({"codex": True, "claude": False}, self._consents(config))
        self.assertIn(model_runners.CLAUDE_READING_MODEL, self._stamp(config, "claude"))

    def test_a_claude_code_allow_covers_a_pi_session_that_falls_back_to_it(self) -> None:
        """Per provider, not per harness (owner, 2026-10-02).

        On a machine with `claude` and no `codex`, a Pi session is read by
        Claude Code. An Allow given for Claude Code covers that press with no
        second consent step, and a Codex Allow alone does not.
        """
        config, state = self._runtime()
        with (
            self._open_claude(),
            self._counting_model(("claude",)) as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press(provider="claude"))
            self.assertEqual(202, status, body)
            self.assertEqual("claude", json.loads(body)["notice"]["provider"])
            self.assertEqual(1, len(calls))
            reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
            status, body = self._post(port, self._press(provider="claude"))
        self.assertEqual(202, status, body)
        self.assertEqual(["claude", "claude"], self.providers)

    def test_changed_claude_destination_runs_and_preserves_legacy_coverage(
        self,
    ) -> None:
        """Owner, 2026-10-02: the Allow for the words is bound to their destination.

        A Pi session read by Claude Code, so no tool-output grant is involved
        and the words' own binding is the only thing that can refuse.
        """
        config, state = self._runtime()
        # An Allow an earlier build stored; no press writes one now.
        reading_policy.set_consent(
            config, True, now=1_700_000_100.0, provider="claude", destination="Anthropic"
        )
        with (
            self._open_claude(),
            self._counting_model(("claude",), destination="Anthropic") as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press(provider="claude"))
        self.assertEqual(202, status, body)
        self.assertEqual(1, len(calls))
        for moved in ("gw.corp.example", "Amazon Bedrock"):
            with (
                self.subTest(moved=moved),
                self._open_claude(),
                self._counting_model(("claude",), destination=moved) as calls,
                self._serving(self._app(config, state)) as port,
            ):
                status, body = self._post(port, self._press(provider="claude"))
                self.assertEqual(202, status, body)
                answer = reading_policy.status(
                    config, now=1_700_000_100.0, destinations={"claude": moved}
                )
                self.assertEqual(moved, json.loads(body)["notice"]["destination"])
                self.assertFalse(answer["providers"]["claude"])
                self.assertEqual(reading_policy.DESTINATION_CHANGED, answer["rebind"]["claude"])
                self.assertEqual(1, len(calls))

    def test_a_destination_that_moves_after_the_press_refuses_the_job_unspent(self) -> None:
        """Consent F4 (ui5): the job re-resolves the destination at its
        reservation. A managed drop-in or `remote-settings.json` can change
        while the job collects the record, which takes seconds for a large
        one; the reservation is refused `destination-changed` and nothing is
        spent or sent, and the board then says the Allow no longer covers."""
        config, state = self._runtime()
        # An Allow an earlier build stored; no press writes one now.
        reading_policy.set_consent(
            config, True, now=1_700_000_100.0, provider="claude", destination="Anthropic"
        )
        with (
            self._open_claude(),
            self._counting_model(("claude",), destination="Anthropic") as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press(provider="claude"))
        self.assertEqual(202, status, body)
        self.assertEqual(1, len(calls))
        used = reading_policy.status(config, now=1_700_000_100.0, provider="claude")["used"]
        where = ["Anthropic"]

        def moves() -> None:
            where[0] = "gw.corp.example"

        with (
            self._open_claude(),
            self._counting_model(("claude",), on_collect=moves) as calls,
            mock.patch.object(runtime_reading_route, "destination", lambda *_a, **_k: where[0]),
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press(provider="claude"))
            payload = self._data(port)
        self.assertEqual(202, status, body)
        self.assertEqual([], calls, "the words went to a destination the Allow never named")
        after = reading_policy.status(
            config, now=1_700_000_100.0, provider="claude", destinations={"claude": where[0]}
        )
        self.assertEqual(used, after["used"], "a refused reservation was charged")
        self.assertEqual({}, payload["reading_jobs"])
        self.assertFalse(payload["reading"]["providers"]["claude"])
        self.assertEqual(reading_policy.DESTINATION_CHANGED, payload["reading"]["rebind"]["claude"])

    def test_an_allow_whose_disclosure_named_where_the_words_no_longer_go_records_nothing(
        self,
    ) -> None:
        config, state = self._runtime()
        before = reading_policy.status(config, now=1_700_000_100.0, provider="claude")
        with (
            self._open_claude(),
            self._counting_model(("claude",), destination="gw.corp.example") as calls,
            self._serving(self._app(config, state)) as port,
        ):
            # A body with no `words_destination` at all is an older page's,
            # answered by the test below rather than as this refusal.
            for named in ({"words_destination": "Anthropic"}, {"words_destination": ""}):
                with self.subTest(named=named):
                    status, body = self._post(
                        port, self._press(provider="claude", allow=True, **named)
                    )
                    self.assertEqual(409, status)
                    answer = json.loads(body)
                    self.assertEqual("destination-changed", answer["reason"])
                    self.assertEqual("gw.corp.example", answer["route"]["words_destination"])
        self.assertEqual([], calls)
        self.assertEqual(
            before, reading_policy.status(config, now=1_700_000_100.0, provider="claude")
        )

    def test_an_allow_from_a_page_older_than_the_binding_is_told_to_reload(self) -> None:
        """Regressions major 1 (ui5). A tab left open across the upgrade sends
        an Allow with no `words_destination`, which binds nothing and is
        refused. The 79bcedae page answers a 409 by drawing the consent card
        again with a line about tool output, forever; rendered against the new
        server, the one reply field it shows verbatim is a route with no
        provider, whose `note` it draws in the button's place. So the refusal
        is a 400 whose route says to reload, and nothing is recorded or sent."""
        for where in ("Anthropic", ""):
            for harness in ("pi", "claude"):
                with self.subTest(where=where, harness=harness):
                    config, state = self._runtime()
                    before = reading_policy.status(config, now=1_700_000_100.0, provider="claude")
                    with (
                        self._open_claude(),
                        self._counting_model(("claude",), destination=where) as calls,
                        self._serving(self._app(config, state)) as port,
                    ):
                        status, body = self._post(
                            port,
                            self._press(
                                harness=harness,
                                provider="claude",
                                allow=True,
                                **({"tool_output": where} if harness == "claude" and where else {}),
                            ),
                        )
                    self.assertEqual(400, status)
                    answer = json.loads(body)
                    self.assertEqual("page-outdated", answer["reason"])
                    self.assertEqual("", answer["route"]["provider"])
                    self.assertEqual(http_readings.PAGE_OUTDATED, answer["route"]["note"])
                    self.assertEqual([], answer["route"]["disclosure_parts"])
                    self.assertEqual([], calls)
                    self.assertEqual(
                        before,
                        reading_policy.status(config, now=1_700_000_100.0, provider="claude"),
                    )

    def test_a_reader_who_allowed_only_claude_code_is_charged_against_that_answer(self) -> None:
        """The reservation reads the route's provider, not Codex's answer."""
        config, state = self._runtime()
        reading_policy.set_consent(config, False, now=1_700_000_100.0)
        reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
        with (
            self._open_claude(),
            self._counting_model(("codex", "claude"), harness="claude") as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(port, self._claude_press(provider="claude"))
        self.assertEqual(202, status, body)
        self.assertEqual(1, len(calls))
        self.assertEqual(["claude"], self.providers)
        self.assertEqual({"codex": False, "claude": True}, self._consents(config))

    def test_a_reader_shown_codex_whose_route_became_claude_must_press_again(self) -> None:
        config, state = self._runtime()
        with (
            self._open_claude(),
            # Named, so the route's `To:` item names the vendor (verifier ui4 C1).
            self._counting_model(
                ("codex", "claude"), harness="claude", destination="Anthropic"
            ) as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(port, self._claude_press(provider="codex", allow=True))
        self.assertEqual(409, status)
        answer = json.loads(body)
        self.assertEqual("provider-changed", answer["reason"])
        self.assertEqual("claude", answer["route"]["provider"])
        self.assertIn("Anthropic", answer["route"]["disclosure"])
        self.assertEqual([], calls)
        self.assertEqual({"codex": True, "claude": False}, self._consents(config))

    def test_a_claude_code_cli_gone_at_launch_is_unavailable_and_nothing_else_runs(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
        with (
            self._open_claude(),
            self._counting_model(
                ("codex", "claude"), launch_finds=("codex",), harness="claude"
            ) as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, _body = self._post(port, self._claude_press(provider="claude"))
        self.assertEqual(202, status)
        answer = self.outcomes[-1]
        self.assertFalse(answer["produced"])
        self.assertEqual(reading_wording.WITHHELD_CLAUDE_UNAVAILABLE, answer["reason"])
        self.assertEqual([], calls, "a second provider was asked after the first was missing")
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def test_a_failed_claude_code_reading_is_not_retried_on_codex(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
        with (
            self._open_claude(),
            self._counting_model(("codex", "claude"), status="failed", harness="claude") as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, _body = self._post(port, self._claude_press(provider="claude"))
        self.assertEqual(202, status)
        self.assertEqual(reading_wording.WITHHELD_MODEL_FAILED, self.outcomes[-1]["reason"])
        self.assertEqual(1, len(calls))
        self.assertEqual(["claude"], self.providers)
        self.assertEqual(1, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def test_turning_readings_off_revokes_claude_code_too(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(config, True, now=1_700_000_100.0, provider="claude")
        with (
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, _ = self._post(port, {"consent": "off", "press": True, "observer_model": 1})
        self.assertEqual(200, status)
        self.assertEqual({"codex": False, "claude": False}, self._consents(config))
        self.assertEqual([], calls)

    CHECKS: ClassVar[tuple[dict[str, Any], ...]] = tuple(
        {
            "fact_id": f"check-{index}",
            "type": "tool_report",
            "subject": "check",
            "result": result,
            "result_source": "flag",
            "summary": f"python3 -m pytest tests/test_{name}.py",
            "at": 1_700_000_050.0 + index,
            "evidence": {"source": "Claude Bash call and paired result", "confidence": "exact"},
            "source_session": {"harness": "claude", "sid": "s1"},
            "branch": {"harness": "claude", "sid": "s1", "record_id": f"call-{index}"},
        }
        for index, (name, result) in enumerate((("retry", "failed"), ("parser", "passed")))
    )
    TAILS: ClassVar[dict[str, str]] = {
        "call-0": "FAILED tests/test_retry.py::test_backoff",
        "call-1": "5 passed in 0.2s",
    }

    def _checks_press(
        self,
        config: Any,
        state: Any,
        payload: dict[str, Any],
        installed: tuple[str, ...] = ("codex",),
        **model: Any,
    ) -> Any:
        model.setdefault("destination", "OpenAI")
        # By default Codex reads this Claude Code session, because `claude` is not on PATH.
        with (
            self._counting_model(
                installed,
                harness="claude",
                extra_facts=self.CHECKS,
                tails=self.TAILS,
                **model,
            ) as calls,
            self._serving(self._app(config, state, "claude")) as port,
        ):
            status, body = self._post(port, self._press(**payload))
        return status, json.loads(body), calls

    @staticmethod
    def _checks_sent(prompt: str) -> int:
        return prompt.count("python3 -m pytest tests/test_")

    def test_a_fresh_claude_reading_includes_tool_output_without_a_grant(self) -> None:
        config, state = self._runtime()
        reading_policy.store_path(config).unlink()
        status, answer, calls = self._checks_press(config, state, self._claude_press())
        self.assertEqual(202, status, answer)
        self.assertEqual(2, self._checks_sent(calls[0]))
        self.assertEqual("OpenAI", answer["notice"]["tool_output"])
        self.assertEqual("OpenAI", answer["notice"]["destination"])
        self.assertEqual({}, reading_policy.status(config, now=1_700_000_100.0)["tool_output"])
        self.assertEqual(1, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def test_an_allow_naming_where_the_checks_go_sends_them_and_records_nothing(self) -> None:
        config, state = self._runtime()
        status, answer, calls = self._checks_press(
            config,
            state,
            self._claude_press(allow=True, tool_output="OpenAI", words_destination="OpenAI"),
        )
        self.assertEqual(202, status, answer)
        self.assertEqual(["codex"], self.providers)
        self.assertEqual(2, self._checks_sent(calls[0]))
        self.assertIn(json.dumps(self.TAILS["call-0"]), calls[0])
        # A press writes no Allow, so no grant is recorded; none is needed to send them.
        granted = reading_policy.status(config, now=1_700_000_100.0, provider="codex")
        self.assertFalse(reading_policy.tool_output_allowed(granted, "codex", "OpenAI"))
        status, _answer, calls = self._checks_press(config, state, self._claude_press())
        self.assertEqual(202, status)
        self.assertEqual(2, self._checks_sent(calls[0]))

    def test_an_allow_for_a_destination_that_has_moved_is_refused_before_anything(self) -> None:
        config, state = self._runtime()
        before = reading_policy.status(config, now=1_700_000_100.0, provider="codex")
        status, answer, calls = self._checks_press(
            config,
            state,
            self._claude_press(
                allow=True, tool_output="OpenAI", words_destination="gw.corp.example"
            ),
            destination="gw.corp.example",
        )
        self.assertEqual(409, status)
        self.assertEqual("destination-changed", answer["reason"])
        self.assertEqual("gw.corp.example", answer["route"]["destination"])
        self.assertEqual([], calls)
        self.assertEqual(
            before, reading_policy.status(config, now=1_700_000_100.0, provider="codex")
        )

    def test_a_changed_destination_runs_with_a_new_notice(self) -> None:
        config, state = self._runtime()
        status, answer, calls = self._checks_press(
            config, state, self._claude_press(), destination="OpenAI"
        )
        self.assertEqual(202, status, answer)
        self.assertEqual("OpenAI", answer["notice"]["destination"])
        self.assertEqual(1, len(calls))
        status, answer, calls = self._checks_press(
            config, state, self._claude_press(), destination="gw.corp.example"
        )
        self.assertEqual(202, status, answer)
        self.assertEqual("gw.corp.example", answer["notice"]["destination"])
        self.assertEqual("gw.corp.example", answer["notice"]["tool_output"])
        self.assertEqual(2, self._checks_sent(calls[0]))

    def test_where_the_destination_cannot_be_named_the_codex_prompt_holds_no_check(
        self,
    ) -> None:
        config, state = self._runtime()
        status, answer, calls = self._checks_press(
            config, state, self._claude_press(), destination=""
        )
        self.assertEqual(202, status, answer)
        self.assertEqual(0, self._checks_sent(calls[0]))
        self.assertNotIn("FAILED tests/test_retry.py", calls[0])
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        # Whole, as stored: the store once clipped the cutoff at 240 characters,
        # which cut this clause off after "were not sent".
        self.assertIn(
            "were not sent, because Compass cannot name where Codex would send them.",
            entry["assessment"]["cutoff"],
        )

    def test_turning_readings_back_on_repeats_the_tool_output_notice(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(
            config,
            True,
            now=1_700_000_100.0,
            provider="codex",
            tool_output="OpenAI",
            destination="OpenAI",
        )
        reading_policy.set_consent(config, False, now=1_700_000_100.0)
        reading_policy.set_consent(
            config, True, now=1_700_000_100.0, provider="codex", destination="OpenAI"
        )
        status, answer, calls = self._checks_press(config, state, self._claude_press())
        self.assertEqual(202, status, answer)
        self.assertEqual("OpenAI", answer["notice"]["tool_output"])
        self.assertEqual(2, self._checks_sent(calls[0]))

    def test_a_person_who_pauses_then_resumes_during_preparation_sends_nothing(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(
            config,
            True,
            now=1_700_000_100.0,
            provider="codex",
            tool_output="OpenAI",
            destination="OpenAI",
        )

        def withdraw() -> None:
            # Another tab pauses model calls and allows the words alone again.
            reading_policy.set_consent(config, False, now=1_700_000_100.0)
            reading_policy.set_consent(
                config, True, now=1_700_000_100.0, provider="codex", destination="OpenAI"
            )

        status, answer, calls = self._checks_press(
            config, state, self._claude_press(), on_collect=withdraw
        )
        self.assertEqual(202, status, answer)
        self.assertEqual([], calls)
        entry = annotation_file.find(annotation_file.load(config), "claude", "s1")
        assert entry is not None
        self.assertNotIn("assessment", entry)
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])

    def test_the_press_hands_the_reading_the_passes_a_later_command_may_have_changed(
        self,
    ) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(
            config,
            True,
            now=1_700_000_100.0,
            provider="codex",
            tool_output="OpenAI",
            destination="OpenAI",
        )
        changed = frozenset({("call-1", "python3 -m pytest tests/test_parser.py")})
        seen: list[Any] = []
        real = runtime_reading.produce

        def produce(*args: Any, **kwargs: Any) -> Any:
            seen.append(kwargs.get("tool_output"))
            return real(*args, **kwargs)

        with (
            mock.patch.object(runtime_reading, "produce", produce),
            self._counting_model(("codex",), harness="claude", destination="OpenAI"),
            self._serving(self._app(config, state, "claude")) as port,
            # After `_counting_model`, so this press reads a changed pass.
            mock.patch.object(
                press_checks,
                "press_checks",
                lambda *_a, **_k: tool_entries.PressChecks({}, changed),
            ),
        ):
            status, _body = self._post(port, self._claude_press())
        self.assertEqual(202, status)
        self.assertEqual(changed, seen[0].changed_after)

    def _masked_values_seen_by_produce(
        self, config: Any, state: Any, *, partial: bool = False
    ) -> frozenset[str]:
        return frozenset(
            self._tool_output_seen_by_produce(config, state, partial=partial).masked_values
        )

    def _tool_output_seen_by_produce(
        self, config: Any, state: Any, *, partial: bool = False
    ) -> Any:
        seen: list[Any] = []
        real = runtime_reading.produce

        def produce(*args: Any, **kwargs: Any) -> Any:
            seen.append(kwargs.get("tool_output"))
            return real(*args, **kwargs)

        with (
            mock.patch.object(runtime_reading, "produce", produce),
            self._counting_model(("codex",), harness="claude", destination="OpenAI"),
            self._serving(self._app(config, state, "claude")) as port,
            mock.patch.object(
                press_checks,
                "press_checks",
                lambda *_a, **_k: tool_entries.PressChecks(
                    {},
                    frozenset(),
                    masked_values=frozenset({"FakePass99"}),
                    masked_values_partial=partial,
                ),
            ),
        ):
            status, _body = self._post(port, self._claude_press())
        self.assertEqual(202, status)
        return seen[0]

    def test_the_press_hands_the_reading_the_values_a_command_masked(self) -> None:
        config, state = self._runtime()
        # Without a grant the press still carries them, and so it does with one.
        self.assertEqual(
            frozenset({"FakePass99"}), self._masked_values_seen_by_produce(config, state)
        )
        reading_policy.set_consent(
            config,
            True,
            now=1_700_000_100.0,
            provider="codex",
            tool_output="OpenAI",
            destination="OpenAI",
        )
        self.assertEqual(
            frozenset({"FakePass99"}), self._masked_values_seen_by_produce(config, state)
        )

    def test_the_press_hands_the_reading_that_it_dropped_masked_values(self) -> None:
        config, state = self._runtime()
        # The grantless branch and the granted one each build their own ToolOutput.
        for granted in (False, True):
            if granted:
                reading_policy.set_consent(
                    config,
                    True,
                    now=1_700_000_100.0,
                    provider="codex",
                    tool_output="OpenAI",
                    destination="OpenAI",
                )
            for partial in (False, True):
                with self.subTest(granted=granted, partial=partial):
                    seen = self._tool_output_seen_by_produce(config, state, partial=partial)
                    self.assertIs(partial, seen.masked_values_partial)

    def test_on_the_claude_code_route_the_checks_go_only_after_the_same_allow(self) -> None:
        config, state = self._runtime()
        both = ("codex", "claude")
        status, answer, calls = self._checks_press(
            config,
            state,
            self._claude_press(provider="claude", allow=True, words_destination="Anthropic"),
            both,
            destination="Anthropic",
        )
        self.assertEqual(409, status)
        self.assertEqual("destination-changed", answer["reason"])
        self.assertEqual([], calls)
        status, answer, calls = self._checks_press(
            config,
            state,
            self._claude_press(
                provider="claude",
                allow=True,
                tool_output="Anthropic",
                words_destination="Anthropic",
            ),
            both,
            destination="Anthropic",
        )
        self.assertEqual(202, status, answer)
        self.assertEqual(["claude"], self.providers)
        self.assertEqual(2, self._checks_sent(calls[0]))

    def test_a_session_on_another_harness_is_never_asked_about_tool_output(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(
            config, True, now=1_700_000_100.0, provider="codex", destination="OpenAI"
        )
        with (
            self._counting_model(destination="OpenAI") as calls,
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press())
        self.assertEqual(202, status, body)
        self.assertEqual(1, len(calls))

    def test_an_oversized_body_is_refused_before_it_is_read(self) -> None:
        config, state = self._runtime()
        with (
            self._counting_model() as calls,
            self._serving(self._app(config, state)) as port,
        ):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
            try:
                conn.putrequest("POST", "/api/reading")
                conn.putheader("Content-Length", "999999")
                conn.endheaders()
                status = conn.getresponse().status
            finally:
                conn.close()
        self.assertEqual(413, status)
        self.assertEqual([], calls)

    # DRC-4693: Cancel on a running analysis, over the socket.

    @contextlib.contextmanager
    def _held_model(self, *, at_seam: bool = False) -> Any:
        """A Codex model that holds its call until released, so a job stays running.

        `at_seam` holds it at the availability check instead, which is before
        anything is reserved.
        """
        release, entered = threading.Event(), threading.Event()
        calls: list[str] = []

        class _Held:
            unavailable_reason = reading_wording.WITHHELD_MODEL_UNAVAILABLE

            def __init__(self, _config: Any, **_kw: Any) -> None:
                pass

            def __call__(self, prompt: str, **_kw: Any) -> tuple[str, str]:
                calls.append(prompt)
                entered.set()
                release.wait(HOLD_SEC)
                return "{}", "ok"

            @staticmethod
            def available() -> bool:
                if at_seam:
                    entered.set()
                    release.wait(HOLD_SEC)
                return True

        with (
            self._counting_model(),
            mock.patch.object(runtime_reading, "CodexReadingModel", _Held),
        ):
            try:
                yield release, entered, calls
            finally:
                release.set()

    def _cancel(
        self, port: int, job_id: str, *, headers: dict[str, str] | None = None, **over: Any
    ) -> tuple[int, bytes]:
        return self._post(
            port,
            {
                "harness": "pi",
                "sid": "s1",
                "press": True,
                "observer_model": 1,
                "job": job_id,
                **over,
            },
            settle=False,
            headers=headers,
            path="/api/reading/cancel",
        )

    def _board_job(self, port: int) -> Any:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", "/api/data", headers={"Sec-Fetch-Site": "same-origin"})
            board = json.loads(conn.getresponse().read())
        finally:
            conn.close()
        return (board.get("reading_jobs") or {}).get("pi:s1")

    def test_a_reader_who_cancels_sees_the_board_say_cancelling_until_the_job_ends(
        self,
    ) -> None:
        config, state = self._runtime()
        with (
            self._held_model() as (release, entered, calls),
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press(), settle=False)
            self.assertEqual(202, status, body)
            job_id = json.loads(body)["job"]["id"]
            self.assertTrue(entered.wait(WAIT_SEC))
            self.assertIs(False, self._board_job(port)["cancelling"])
            status, body = self._cancel(port, job_id)
            self.assertEqual(202, status, body)
            self.assertEqual({"ok": True, "cancelling": True}, json.loads(body))
            # A reload while the cancel is finishing draws the same box.
            self.assertIs(True, self._board_job(port)["cancelling"])
            release.set()
            self._settle()
            self.assertIsNone(self._board_job(port))
        self.assertEqual(1, len(calls))
        self.assertEqual(
            [{"produced": False, "reason": reading_wording.WITHHELD_CANCELLED, "spent": True}],
            self.outcomes,
        )

    def test_a_cancel_before_anything_is_reserved_spends_nothing(self) -> None:
        config, state = self._runtime()
        with (
            self._held_model(at_seam=True) as (release, entered, calls),
            self._serving(self._app(config, state)) as port,
        ):
            _status, body = self._post(port, self._press(), settle=False)
            job_id = json.loads(body)["job"]["id"]
            self.assertTrue(entered.wait(WAIT_SEC))
            status, _ = self._cancel(port, job_id)
            self.assertEqual(202, status)
            release.set()
            self._settle()
        self.assertEqual([], calls)
        self.assertEqual(0, reading_policy.status(config, now=1_700_000_100.0)["used"])
        self.assertEqual(
            [
                {
                    "produced": False,
                    "reason": reading_wording.WITHHELD_CANCELLED_UNSENT,
                    "spent": False,
                }
            ],
            self.outcomes,
        )

    def test_a_forged_cross_site_cancel_is_refused_and_the_analysis_keeps_running(
        self,
    ) -> None:
        config, state = self._runtime()
        with (
            self._held_model() as (release, entered, _calls),
            self._serving(self._app(config, state)) as port,
        ):
            _status, body = self._post(port, self._press(), settle=False)
            job_id = json.loads(body)["job"]["id"]
            self.assertTrue(entered.wait(WAIT_SEC))
            for headers in (
                {"Sec-Fetch-Site": "cross-site"},
                {"Sec-Fetch-Site": "same-site"},
                {"Origin": f"http://127.0.0.1:{port + 1}"},
                {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
            ):
                with self.subTest(headers=headers):
                    status, _ = self._cancel(port, job_id, headers=headers)
                    self.assertEqual(403, status)
                    self.assertIs(False, self._board_job(port)["cancelling"])
            release.set()
            self._settle()
        self.assertEqual([{"produced": True, "reason": ""}], self.outcomes)

    def test_a_cancel_naming_another_job_or_no_session_answers_the_same_not_running(
        self,
    ) -> None:
        config, state = self._runtime()
        with (
            self._held_model() as (release, entered, _calls),
            self._serving(self._app(config, state)) as port,
        ):
            idle, idle_body = self._cancel(port, "0123456789abcdef")
            _status, body = self._post(port, self._press(), settle=False)
            job_id = json.loads(body)["job"]["id"]
            self.assertTrue(entered.wait(WAIT_SEC))
            stale, stale_body = self._cancel(port, "0123456789abcdef")
            unknown, unknown_body = self._cancel(port, job_id, sid="no-such-session")
            self.assertIs(False, self._board_job(port)["cancelling"])
            release.set()
            self._settle()
        self.assertEqual([409, 409, 409], [idle, stale, unknown])
        # One body for all three, so a guessed session id learns nothing.
        self.assertEqual({"ok": False, "reason": "not-running"}, json.loads(stale_body))
        self.assertEqual(stale_body, unknown_body)
        self.assertEqual(stale_body, idle_body)
        self.assertEqual([{"produced": True, "reason": ""}], self.outcomes)

    def test_a_cancel_without_the_press_marks_or_a_job_id_is_refused(self) -> None:
        config, state = self._runtime()
        with self._held_model(), self._serving(self._app(config, state)) as port:
            for over in ({"press": False}, {"observer_model": 0}, {"job": 7}, {"sid": ""}):
                with self.subTest(over=over):
                    status, _ = self._cancel(port, "0123456789abcdef", **over)
                    self.assertEqual(400, status)

    def test_an_oversized_cancel_is_refused_before_it_is_read(self) -> None:
        config, state = self._runtime()
        with self._held_model(), self._serving(self._app(config, state)) as port:
            status, _ = self._cancel(
                port, "0123456789abcdef", pad="x" * (config.annotation_body_cap_bytes + 16)
            )
        self.assertEqual(413, status)

    def test_the_board_never_shows_the_job_gone_before_its_outcome_is_counted(self) -> None:
        """The walk's W1: a collection that began before the write must not stand after it.

        A collection holds the collect lock while the job records, ends and
        publishes. Without the fix it read the store before the write and the
        job registry after the end, and its body then stood as the fresh
        snapshot: no box, the previous sentence, the previous count.
        """
        config, state = self._runtime()
        application = self._app(config, state)
        paused, resume = threading.Event(), threading.Event()
        real = application._collect_harnesses
        collector: dict[str, Any] = {}

        def held(*args: Any, **kwargs: Any) -> Any:
            if threading.current_thread() is collector.get("thread"):
                paused.set()
                resume.wait(HOLD_SEC)
            return real(*args, **kwargs)

        def board() -> dict[str, Any]:
            _revision, body = application.collect_json(show_all=False)
            answer: dict[str, Any] = json.loads(body)
            return answer

        with (
            self._held_model() as (release, entered, _calls),
            self._serving(application) as port,
            mock.patch.object(application, "_collect_harnesses", held),
        ):
            _status, body = self._post(port, self._press(), settle=False)
            job_id = json.loads(body)["job"]["id"]
            self.assertTrue(entered.wait(WAIT_SEC))

            def collect() -> None:
                application.state.snapshot.clear()
                collector["body"] = json.loads(application.collect_json(show_all=False)[1])

            collector["thread"] = threading.Thread(target=collect, daemon=True)
            collector["thread"].start()
            self.assertTrue(paused.wait(WAIT_SEC))
            canceller = threading.Thread(
                target=runtime_reading_jobs.cancel,
                args=(application, "pi:s1", job_id),
                daemon=True,
            )
            canceller.start()
            release.set()
            self.assertTrue(
                self._until(lambda: not reading_slot.published_jobs(config)),
                "the job never ended",
            )
            resume.set()
            collector["thread"].join(WAIT_SEC)
            canceller.join(WAIT_SEC)
            self._settle()
            published = board()
        # The collection that straddled the end shows the job or its outcome,
        # never neither: it samples the registry before it reads the store.
        straddled = collector["body"]
        first = next(r for r in straddled["sessions"] if r.get("sid") == "s1")
        self.assertTrue(
            straddled["reading_jobs"] or first["annotation_reading_count"] == 1,
            "a collection published the job gone beside the previous count",
        )
        row = next(r for r in published["sessions"] if r.get("sid") == "s1")
        self.assertEqual({}, published["reading_jobs"])
        self.assertEqual(1, row["annotation_reading_count"])
        self.assertEqual(
            reading_wording.WITHHELD[reading_wording.WITHHELD_CANCELLED],
            row["annotation_reading_withheld"],
        )

    def test_a_cancel_writes_no_consent_and_reserves_nothing(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(config, False, now=1_700_000_100.0)
        with (
            self._held_model(),
            self._serving(self._app(config, state)) as port,
        ):
            status, _ = self._cancel(port, "0123456789abcdef", allow=True)
        self.assertEqual(409, status)
        answer = reading_policy.status(config, now=1_700_000_100.0)
        self.assertFalse(answer["consent"])
        self.assertEqual(0, answer["used"])


class AnnotationBodyBudgetTest(unittest.TestCase):
    def test_widest_annotate_body_fits_the_cap(self) -> None:
        body = json.dumps(
            {
                "harness": "claude",
                "sid": "s" * 64,
                "goal": "\x00" * 1000,
                "lines": ["\x00" * 800] * 6,
                "origins": [None] * 6,
                "expected_revision": 9_007_199_254_740_991,
                "read_from_now": True,
            },
            separators=(",", ":"),
        ).encode()
        self.assertLessEqual(len(body), make_runtime()[0].annotation_body_cap_bytes)


class AnnotateRouteTest(unittest.TestCase):
    """POST /api/annotate over a real socket.

    `test_annotations` covers the store. This covers the wiring, and one thing
    the store cannot: a body field that is not a string. `rows.safe_text`
    does `str(value or "")`, so a dict reaching it publishes its Python repr,
    which is why `/api/ask` type-checks before redacting and this does too.
    """

    def _runtime(self, **changes: Any) -> Any:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        return make_runtime(state_home=home, state_dir=Path(home), **changes)

    @contextlib.contextmanager
    def _serving(self, application: Any) -> Any:
        httpd = make_server(application=application)
        thread = serve_until_closed(httpd)
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    @staticmethod
    def _post(port: int, body: bytes, *, declared: str | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            if declared is None:
                conn.request(
                    "POST", "/api/annotate", body=body, headers={"Content-Type": "text/plain"}
                )
            else:
                conn.putrequest("POST", "/api/annotate")
                conn.putheader("Content-Length", declared)
                conn.endheaders()
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    @staticmethod
    def _get_data(port: int) -> int:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", "/api/data")
            response = conn.getresponse()
            response.read()
            return response.status
        finally:
            conn.close()

    @staticmethod
    def _get_annotations(port: int) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request("GET", "/api/annotations")
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_a_reader_keeps_their_pi_note_when_a_spaced_id_is_saved_or_cleared(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:

            def send(sid: str, **change: Any) -> Any:
                body = {"harness": "pi", "sid": sid, **change}
                reply = terminal_client.post(port, "/api/annotate", body)
                self.assertEqual(200, reply.status)
                return reply.data

            self.assertEqual("stored", send("abc", goal="Mine", group="Work")["outcome"])
            before = path.read_bytes()
            for sid in ("abc ", " abc"):
                for edit in ({"clear": True}, {"group": "Other"}, {"goal": "Other"}):
                    with self.subTest(sid=sid, edit=edit):
                        answer = send(sid, **edit)
                        self.assertEqual("refused", answer["outcome"])
                        self.assertFalse(answer["persisted"])
                        self.assertEqual("unmatchable_session", answer["reason"]["code"])
                        self.assertIn("Keep a copy", answer["reason"]["message"])
                        self.assertNotIn("Codex", answer["reason"]["message"])
                        self.assertIsNone(answer["revision"])
                        self.assertIsNone(answer["removed"])
                        self.assertEqual("untouched", answer["summary"])
                        self.assertEqual(before, path.read_bytes())

    def test_a_reader_needs_the_current_goal_revision_to_group_or_discard_without_an_id(
        self,
    ) -> None:
        config, state = self._runtime(claude_ids=("abcd1234-new",))
        target = {"harness": "claude", "sid": "abcd1234"}
        annotation_store.annotate(config, state, "claude", "abcd1234", goal="Ship", group="Work")
        path = Path(annotation_locks.store_path(config))
        before = path.read_bytes()
        with self._serving(cli.build_application(config, state)) as port:
            for proof in ({}, {"expected_resume_id": ""}):
                for revision in ({}, {"expected_revision": 0}, {"expected_revision": 2}):
                    for edit in (
                        {"group": "Team"},
                        {"group": "Team", "goal": "Ship"},
                        {"group": "Work"},
                        {"group": ""},
                        {"clear": True},
                    ):
                        with self.subTest(proof=proof, revision=revision, edit=edit):
                            path.write_bytes(before)
                            body = {**target, **proof, **revision, **edit}
                            result = terminal_client.post(port, "/api/annotate", body).data
                            self.assertFalse(result["persisted"])
                            self.assertIsNone(result.get("saved_group"))
                            self.assertIsNone(result["removed"])
                            self.assertEqual("untouched", result["summary"])
                            self.assertEqual("unmatchable_session", result["reason"]["code"])
                            self.assertIn("Select the session again", result["reason"]["message"])
                            self.assertEqual(before, path.read_bytes())

    def test_a_reader_cannot_discard_a_replacement_with_the_same_revision(self) -> None:
        config, state = self._runtime(claude_ids=("abcd1234-new",))
        annotation_store.annotate(config, state, "claude", "abcd1234", goal="Ship", group="Work")
        path = Path(annotation_locks.store_path(config))
        before = path.read_bytes()
        body = {"harness": "claude", "sid": "abcd1234", "clear": True, "expected_revision": 1}
        with self._serving(cli.build_application(config, state)) as port:
            stale = dict(body, expected_resume_id="abcd1234-old")
            result = terminal_client.post(port, "/api/annotate", stale).data
            self.assertFalse(result["persisted"])
            self.assertIsNone(result["removed"])
            self.assertEqual("untouched", result["summary"])
            self.assertIn("Select the session again", result["reason"]["message"])
            self.assertEqual(before, path.read_bytes())
            self.assertEqual(1, terminal_client.post(port, "/api/annotate", body).data["removed"])

    def test_a_reader_can_repair_an_overflowing_number_before_a_save(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        path.write_text(
            '{"entries":[{"harness":"pi","sid":"mine","future":1e400,"group":"Work","revisions":[]}]}'
        )
        before = path.read_bytes()
        with self._serving(cli.build_application(config, state)) as port:
            body = {"harness": "pi", "sid": "other", "goal": "Team"}
            result = terminal_client.post(port, "/api/annotate", body).data
            self.assertFalse(result["persisted"])
            self.assertEqual("untrusted", result["outcome"])
            self.assertIn(
                "repair", terminal_client.get(port, "/api/data").data["annotate_unreadable"]
            )
            self.assertEqual([], terminal_client.get(port, "/api/annotations").data["annotations"])
            self.assertEqual(before, path.read_bytes())

    def test_a_reader_leaves_no_goal_fields_after_discard_and_forget(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        live = {
            "harness": "pi",
            "sid": "mine",
            "future_summary": "My goal",
            "revisions": [{"n": 1, "at": 12, "goal": "My goal", "lines": []}],
        }
        annotation_file.save(config, (), raw=[live])
        with self._serving(cli.build_application(config, state)) as port:
            body = {"harness": "pi", "sid": "mine", "clear": True, "expected_revision": 1}
            self.assertEqual(1, terminal_client.post(port, "/api/annotate", body).data["removed"])
        (marker,) = json.loads(path.read_bytes())["entries"]
        self.assertEqual(
            {"harness", "sid", "revisions", "discarded", "discarded_revision"}, set(marker)
        )
        self.assertEqual([], marker["revisions"])
        self.assertEqual("swept", annotation_discard.forget(config))
        self.assertEqual([], json.loads(path.read_bytes())["entries"])

    def test_a_reader_keeps_each_ambiguous_record_intact_on_an_unrelated_save(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        first = {"n": 1, "at": 12, "goal": "Ship", "lines": [], "extra": "first"}
        second = dict(first, extra="second")
        mine = {"harness": "pi", "sid": "mine", "revisions": [first], "future": "one"}
        records = [
            mine,
            dict(mine, future="two"),
            dict(mine, sid="twice", revisions=[first, second]),
        ]
        raw = [json.dumps(row, separators=(",", ":")) for row in records]
        path.write_text('{"entries":[' + ",".join(raw) + "]}")
        with self._serving(cli.build_application(config, state)) as port:
            body = {"harness": "pi", "sid": "other", "group": "Team"}
            self.assertTrue(terminal_client.post(port, "/api/annotate", body).data["persisted"])
            saved = path.read_text()
            for original in raw:
                with self.subTest(original=original):
                    self.assertIn(original, saved)
            for sid in ("mine", "twice"):
                with self.subTest(sid=sid):
                    edit = dict(body, sid=sid)
                    self.assertFalse(
                        terminal_client.post(port, "/api/annotate", edit).data["persisted"]
                    )
                    self.assertEqual(saved, path.read_text())

    def test_a_reader_can_edit_beside_unrelated_empty_and_oversized_rollouts(self) -> None:
        app, root = self._legacy_codex_note(("abc", "xyz"))
        folder = next(root.rglob("rollout-0.jsonl")).parent
        (folder / "rollout-empty.jsonl").write_bytes(b"")
        huge = {
            "type": "session_meta",
            "payload": {"id": "other", "base_instructions": "x" * 200005},
        }
        (folder / "rollout-large.jsonl").write_text(json.dumps(huge))
        with self._serving(app) as port:
            rows = terminal_client.get(port, "/api/data").data["sessions"]
            self.assertEqual(
                "Legacy", next(row for row in rows if row["sid"] == "abc")["annotation_goal"]
            )
            for sid in ("abc", "xyz"):
                body = {"harness": "codex", "sid": sid, "goal": "New goal"}
                self.assertTrue(terminal_client.post(port, "/api/annotate", body).data["persisted"])
                rows = terminal_client.get(port, "/api/data").data["sessions"]
                self.assertEqual(
                    "New goal", next(row for row in rows if row["sid"] == sid)["annotation_goal"]
                )

    def test_a_reader_keeps_both_notes_until_the_only_declaration_disappears(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note(("abc", sid))
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", sid, goal="Mine")
        )
        folder = next(root.rglob("rollout-0.jsonl")).parent
        (folder / f"rollout-{sid}.jsonl").write_bytes(b"")
        with self._serving(app) as port:
            rows = {r["sid"]: r for r in terminal_client.get(port, "/api/data").data["sessions"]}
            self.assertEqual("Mine", rows[sid]["annotation_goal"])
            self.assertEqual("Legacy", rows["abc"]["annotation_goal"])
            (folder / "rollout-1.jsonl").unlink()
            app.snapshot.clear()
            rows = {r["sid"]: r for r in terminal_client.get(port, "/api/data").data["sessions"]}
            self.assertEqual("", rows[sid]["annotation_goal"])
            self.assertEqual(self.DECLARATION_ADVICE, rows[sid]["annotation_binding_why"])
            self.assertEqual("Legacy", rows["abc"]["annotation_goal"])

    def test_a_reader_cannot_save_a_first_note_until_codex_can_identify_it(self) -> None:
        for collision in (True, False):
            with self.subTest(collision=collision):
                self._check_first_codex_save(collision)

    def _check_first_codex_save(self, collision: bool) -> None:
        app, spaced = self._older_spelling()
        annotation_file.save(app.config, ())
        path = Path(annotation_locks.store_path(app.config))
        before = path.read_bytes()
        original = store_coverage.mtime

        def missed(fp: str) -> float | None:
            if not collision and Path(fp) == spaced:
                store_coverage.mark_unread()
                return None
            return original(fp)

        with self._serving(app) as port, mock.patch.object(store_coverage, "mtime", missed):
            for edit in ({"group": "Team"}, {"goal": "Ship"}):
                body = {"harness": "codex", "sid": "abc", **edit}
                reply = terminal_client.post(port, "/api/annotate", body).data
                self.assertFalse(reply["persisted"])
                if collision:
                    self.assertEqual(self.COLLISION_ADVICE, reply["reason"]["message"])
                else:
                    self.assertIn("try again", reply["reason"]["message"].lower())
                self.assertEqual(before, path.read_bytes())

    def test_a_reader_gets_collision_advice_on_the_board_and_in_the_terminal(self) -> None:
        app, _ = self._older_spelling()
        with self._serving(app) as port:
            data = terminal_client.get(port, "/api/session?harness=codex&sid=abc").data
            self.assertEqual("", data["session"]["annotation_goal_why"])
            self.assertIn(self.COLLISION_ADVICE, terminal_goal.render(data, port=port))

    def test_a_reader_loses_the_cached_goal_when_incomplete_show_all_finds_a_conflict(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        spec = next(s for s in app.harnesses if s.key == "codex")

        def race(config: Any, state: Any, now: float, hours: float, show_all: bool) -> Any:
            if show_all:
                codex_fixture.CodexUsageTest()._rollout(
                    root,
                    "rollout-new.jsonl",
                    now - (hours + 1) * 3600,
                    [{"type": "session_meta", "payload": {"id": "abc "}}],
                )
                store_coverage.mark_unread()
            return spec.collect(config, state, now, hours, show_all)

        app.harnesses = tuple(
            dataclasses.replace(s, collect=race) if s is spec else s for s in app.harnesses
        )
        with self._serving(app) as port:
            self.assertEqual(
                "Legacy",
                terminal_client.get(port, "/api/data").data["sessions"][0]["annotation_goal"],
            )
            for url in ("/api/data?all=1", "/api/data"):
                rows = terminal_client.get(port, url).data["sessions"]
                self.assertEqual("", next(r for r in rows if r["sid"] == "abc")["annotation_goal"])

    def test_a_reader_sees_the_new_session_when_a_codex_file_changes_in_place(self) -> None:
        for change in ("inode", "size", "mtime"):
            app, root = self._legacy_codex_note(("abc",))
            path = next(root.rglob("rollout-0.jsonl"))
            with self.subTest(change=change), self._serving(app) as port:
                url = "/api/data?all=1"
                (old,) = terminal_client.get(port, url).data["sessions"]
                self.assertEqual("Legacy", old["annotation_goal"])
                stamp = path.stat().st_mtime_ns
                new_id = "longer" if change == "size" else "xyz"
                target = path.with_suffix(".new") if change == "inode" else path
                target.write_bytes(path.read_bytes().replace(b'"abc"', json.dumps(new_id).encode()))
                if change == "mtime":
                    stamp -= 2_000_000_000
                os.utime(target, ns=(stamp, stamp))
                if target != path:
                    target.replace(path)
                app.snapshot.clear()
                (row,) = terminal_client.get(port, url).data["sessions"]
                self.assertEqual(
                    (new_id, "", None), (row["sid"], row["annotation_goal"], row["group"])
                )
                self.assertEqual(
                    [], terminal_client.get(port, "/api/annotations").data["annotations"]
                )
                save = {"harness": "codex", "sid": new_id, "goal": "New"}
                self.assertTrue(terminal_client.post(port, "/api/annotate", save).data["persisted"])

    def test_a_reader_cannot_edit_or_discard_a_note_from_before_a_codex_replacement(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        notes = Path(annotation_locks.store_path(app.config))
        before = notes.read_bytes()
        with self._serving(app) as port:
            url = "/api/session?harness=codex&sid=abc"
            self.assertEqual(
                "Legacy", terminal_client.get(port, url).data["session"]["annotation_goal"]
            )
            original = path.read_bytes()
            path.write_bytes(original.replace(b'"abc"', b'"different"'))
            for edit in ({"goal": "Late"}, {"clear": True}, {"group": "Late"}):
                body = dict(harness="codex", sid="abc", expected_revision=1, **edit)
                reply = terminal_client.post(port, "/api/annotate", body).data
                self.assertFalse(reply["persisted"])
                self.assertEqual(before, notes.read_bytes())
            self.assertEqual((), annotation_file.fresh(app.config, app.state).entries)
            self.assertEqual(404, terminal_client.get(port, url).status)
            path.write_bytes(original)
            self.assertEqual(
                "Legacy", terminal_client.get(port, url).data["session"]["annotation_goal"]
            )

    def test_a_reader_cannot_discard_or_see_the_old_note_after_a_same_size_codex_rewrite(
        self,
    ) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        notes = Path(annotation_locks.store_path(app.config))
        before = notes.read_bytes()
        url = "/api/session?harness=codex&sid=abc&latest_prompt=1"
        with self._serving(app) as port:
            data = terminal_client.get(port, url).data
            self.assertIn("Goal: Legacy", terminal_goal.render(data, port=port))
            old = path.stat()
            path.write_bytes(path.read_bytes().replace(b'"abc"', b'"xyz"'))
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            new = path.stat()
            self.assertEqual(
                (old.st_ino, old.st_size, old.st_mtime_ns),
                (new.st_ino, new.st_size, new.st_mtime_ns),
            )
            if old.st_ctime_ns == new.st_ctime_ns:
                self.skipTest("The filesystem did not report a change time")

            with self.subTest("late discard before refresh"):
                clear = {"harness": "codex", "sid": "abc", "expected_revision": 1, "clear": True}
                self.assertFalse(
                    terminal_client.post(port, "/api/annotate", clear).data["persisted"]
                )
                self.assertEqual(before, notes.read_bytes())
            self.assertEqual(404, terminal_client.get(port, url).status)
            (row,) = terminal_client.get(port, "/api/data").data["sessions"]
            self.assertEqual(("xyz", "", None), (row["sid"], row["annotation_goal"], row["group"]))
            self.assertEqual([], terminal_client.get(port, "/api/annotations").data["annotations"])

    DECLARATION_ADVICE = (
        "Compass couldn't verify this session from the first record of its Codex file. "
        "Restore the original Codex session file and refresh Compass."
    )

    def test_a_reader_cannot_discard_an_absent_note_for_an_unverified_session(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        notes = Path(annotation_locks.store_path(app.config))
        notes.unlink()
        path = next(root.rglob("rollout-0.jsonl"))
        path = path.rename(path.with_name(f"rollout-{sid}.jsonl"))
        path.write_bytes(b"")
        url = f"/api/session?harness=codex&sid={sid}&latest_prompt=1"
        with self._serving(app) as port:
            for harness, key in (("codex", sid), ("claude", "abcd1234-long")):
                with self.subTest(harness=harness):
                    body = {"harness": harness, "sid": key, "expected_revision": 0}
                    clear = terminal_client.post(port, "/api/annotate", dict(body, clear=True)).data
                    save = terminal_client.post(port, "/api/annotate", dict(body, goal="G")).data
                    self.assertFalse(clear["persisted"])
                    self.assertIsNone(clear["removed"])
                    self.assertEqual("unmatchable_session", clear["reason"]["code"])
                    self.assertEqual(save["reason"], clear["reason"])
                    if harness == "claude":
                        self.assertIn("short ID", clear["reason"]["message"])
                        self.assertIn("original resume ID", clear["reason"]["message"])
                    self.assertFalse(notes.exists())
            (row,) = terminal_client.get(port, "/api/data").data["sessions"]
            self.assertEqual(annotation_records.NO_GOAL_TYPED, row["annotation_goal_why"])
            data = terminal_client.get(port, url).data
            self.assertIn("No saved revision.", terminal_goal.render(data, port=port))

    def test_an_empty_note_key_does_not_suggest_a_claude_resume_id(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state)) as port:
            for harness, sid in (("pi", ""), ("", "abc")):
                save = {"harness": harness, "sid": sid, "goal": "First"}
                reply = terminal_client.post(port, "/api/annotate", save).data
                self.assertEqual({"code": "unmatchable_session"}, reply["reason"])

    def test_a_restored_codex_spelling_protects_the_note_from_a_late_discard(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        other = "2" + sid[1:]
        app, root = self._legacy_codex_note((sid, sid + " "), note_sid=sid)
        notes = Path(annotation_locks.store_path(app.config))
        before = notes.read_bytes()
        path = next(root.rglob("rollout-1.jsonl"))
        original = path.read_bytes()
        old = path.stat()
        stamp = runtime_state.codex_stamp

        def show() -> dict[str, tuple[str, str | None]]:
            app.snapshot.clear()
            rows = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            return {r["sid"]: (r["annotation_goal"], r["group"]) for r in rows}

        def rewrite(content: bytes) -> None:
            path.write_bytes(content)
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            self.assertEqual(runtime_state.codex_stamp(old), runtime_state.codex_stamp(path.stat()))

        with (
            self._serving(app) as port,
            mock.patch.object(runtime_state, "codex_stamp", lambda st: (*stamp(st)[:-1], 0)),
        ):
            hidden = {sid: ("", None), sid + " ": ("", None)}
            self.assertEqual(hidden, show())
            rewrite(original.replace(f'"{sid} "'.encode(), f'"{other}" '.encode()))
            self.assertEqual({sid: ("Legacy", "Work"), other: ("", None)}, show())
            rewrite(original)
            with self.subTest(surface="board"):
                self.assertEqual(hidden, show())
            with self.subTest(surface="terminal"):
                data = terminal_client.get(port, f"/api/session?harness=codex&sid={sid}").data
                self.assertIn(self.COLLISION_ADVICE, terminal_goal.render(data, port=port))
            with self.subTest(surface="history"):
                self.assertEqual(
                    [], terminal_client.get(port, "/api/annotations").data["annotations"]
                )
            body = {"harness": "codex", "sid": sid, "expected_revision": 1, "clear": True}
            reply = terminal_client.post(port, "/api/annotate", body).data
            self.assertFalse(reply["persisted"])
            self.assertIsNone(reply["removed"])
            self.assertEqual(self.COLLISION_ADVICE, reply["reason"]["message"])
            self.assertEqual(before, notes.read_bytes())

    def test_a_reader_recovers_a_goal_when_a_cached_padded_id_changes(self) -> None:
        app, root = self._legacy_codex_note(("abc", "abc "))
        notes = Path(annotation_locks.store_path(app.config))
        saved = notes.read_bytes()
        notes.unlink()
        path = next(root.rglob("rollout-1.jsonl"))
        stamp = runtime_state.codex_stamp
        with (
            self._serving(app) as port,
            mock.patch.object(runtime_state, "codex_stamp", lambda st: (*stamp(st)[:-1], 0)),
        ):
            terminal_client.get(port, "/api/data?all=1")
            notes.write_bytes(saved)
            old = path.stat()
            path.write_bytes(path.read_bytes().replace(b'"abc "', b'"xyz "'))
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            app.snapshot.clear()
            rows = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            plain = next(row for row in rows if row["sid"] == "abc")
            self.assertEqual(("Legacy", "Work"), (plain["annotation_goal"], plain["group"]))

    def test_a_padded_reply_id_cannot_authorize_a_discard(self) -> None:
        app, root = self._legacy_codex_note(("abc ",))
        path = next(root.rglob("rollout-0.jsonl"))
        path.write_text('{"type":"event_msg","payload":{"id":"abc "}}\n')
        with self._serving(app) as port:
            body = {"harness": "codex", "sid": "abc", "clear": True, "expected_revision": 1}
            reply = terminal_client.post(port, "/api/annotate", body).data
            self.assertFalse(reply["persisted"])
            self.assertEqual(self.DECLARATION_ADVICE, reply["reason"]["message"])

    def test_an_unrelated_numeric_reply_id_leaves_goal_history_visible(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl")).with_name("rollout-other.jsonl")
        path.write_text('{"type":"event_msg","payload":{"id":23}}\n')
        with self._serving(app) as port:
            for _ in range(2):
                history = terminal_client.get(port, "/api/annotations").data["annotations"]
                self.assertEqual(["Legacy"], [entry["goal"] for entry in history])

    def test_a_reader_discarding_an_evicted_pi_note_sees_no_revision(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state)) as port:
            key = {"harness": "pi", "sid": "old"}
            saved = terminal_client.post(port, "/api/annotate", dict(key, goal="Old")).data
            self.assertEqual(1, saved["revision"])
            self.assertTrue(annotation_file.save(config, ()))
            reply = terminal_client.post(port, "/api/annotate", dict(key, clear=True)).data
            self.assertEqual(
                (0, None, 0), (reply["removed"], reply["revision"], reply["revision_count"])
            )

    def test_two_denied_namesakes_withhold_both_verified_goals(self) -> None:
        ids = ("12345678-1234-1234-1234-123456789012", "22345678-1234-1234-1234-123456789012")
        app, root = self._legacy_codex_note(ids, note_sid=ids[0])
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", ids[1], goal="Mine")
        )
        folder = next(root.rglob("rollout-0.jsonl")).parent
        denied = {folder / f"rollout-{sid}.jsonl" for sid in ids}
        for path in denied:
            path.touch()
        original = runtime_io.open_harness

        def opened(filename: str, **kwargs: Any) -> int:
            if Path(filename) in denied:
                raise PermissionError
            return original(filename, **kwargs)

        with self._serving(app) as port, mock.patch.object(runtime_io, "open_harness", opened):
            rows = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            self.assertEqual(
                dict.fromkeys(ids, ("", annotation_words.CODEX_SCAN_INCOMPLETE)),
                {
                    row["sid"]: (row["annotation_goal"], row["annotation_binding_why"])
                    for row in rows
                },
            )

    def _record_quotation(self, config: Any, harness: str, sid: str) -> None:
        departures.record(
            config,
            [
                {
                    "harness": harness,
                    "sid": sid,
                    "at": 1_000.0,
                    "constraint": "TYPED GOAL",
                    "clause": "never touch production credentials in this run",
                    "reading": "It reached for the deploy key.",
                    "evidence": "turn transcript",
                    "revision": 1,
                    "cutoff": 1_000.0,
                    "cutoff_text": "Read 4 of the 4 entries after your words.",
                    "withdrawn": False,
                }
            ],
        )

    def test_a_reader_discarding_nothing_leaves_no_notes_file(self) -> None:
        app, _ = self._legacy_codex_note(("abc",))
        notes = Path(annotation_locks.store_path(app.config))
        notes.unlink()
        self._record_quotation(app.config, "codex", "abc")
        with self._serving(app) as port:
            body = {"harness": "codex", "sid": "abc", "clear": True}
            reply = terminal_client.post(port, "/api/annotate", body).data
            self.assertEqual(
                ("stored", 0, None), (reply["outcome"], reply["removed"], reply["discarded"])
            )
            (row,) = terminal_client.get(port, "/api/data").data["sessions"]
            self.assertEqual(annotation_records.NO_GOAL_TYPED, row["annotation_goal_why"])
            data = terminal_client.get(port, "/api/session?harness=codex&sid=abc").data
            self.assertIn("No saved revision.", terminal_goal.render(data, port=port))
            self.assertFalse(notes.exists())

            saved = terminal_client.post(
                port, "/api/annotate", {"harness": "codex", "sid": "abc", "goal": "New"}
            ).data
            self.assertTrue(saved["persisted"])
            history = terminal_client.get(port, "/api/annotations").data["annotations"]
            self.assertEqual(["New"], [entry["goal"] for entry in history])
            self.assertEqual([], history[0]["departures"])
            self.assertNotIn("production credentials", str(history))
            (retained,) = departures.load(app.config)
            self.assertTrue(retained["withdrawn"])
            self.assertEqual(("", ""), (retained["clause"], retained["reading"]))

    def test_a_reader_loses_the_old_goal_when_a_rewrite_leaves_both_clocks_still(self) -> None:
        for first in ("discard", "terminal", "board", "busy"):
            with self.subTest(first=first):
                self._check_still_clocks(first)

    def _check_still_clocks(self, first: str) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        notes = Path(annotation_locks.store_path(app.config))
        before = notes.read_bytes()
        url = "/api/session?harness=codex&sid=abc&latest_prompt=1"
        stamp = runtime_state.codex_stamp

        def coarse(info: os.stat_result) -> Any:
            return (*stamp(info)[:-1], 0)

        with self._serving(app) as port, mock.patch.object(runtime_state, "codex_stamp", coarse):
            data = terminal_client.get(port, url).data
            self.assertIn("Goal: Legacy", terminal_goal.render(data, port=port))
            old = path.stat()
            original = path.read_bytes()
            path.write_bytes(original.replace(b'"abc"', b'"xyz"'))
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            self.assertEqual(coarse(old), coarse(path.stat()))
            if first == "discard":
                body = {"harness": "codex", "sid": "abc", "clear": True, "expected_revision": 1}
                self.assertFalse(
                    terminal_client.post(port, "/api/annotate", body).data["persisted"]
                )
            elif first in ("board", "busy"):
                app.snapshot.clear()
                with contextlib.ExitStack() as stack:
                    if first == "busy":
                        stack.enter_context(
                            mock.patch.object(
                                annotation_locks,
                                "_store_locks",
                                return_value=contextlib.nullcontext(runtime_io.LOCK_BUSY),
                            )
                        )
                    (row,) = terminal_client.get(port, "/api/data").data["sessions"]
                self.assertEqual(
                    ("xyz", "", None), (row["sid"], row["annotation_goal"], row["group"])
                )
            self.assertEqual(404, terminal_client.get(port, url).status)
            self.assertEqual([], terminal_client.get(port, "/api/annotations").data["annotations"])
            self.assertEqual(before, notes.read_bytes())
            path.write_bytes(original)
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            restored = terminal_client.get(port, url)
            self.assertEqual(200, restored.status)
            self.assertEqual("Legacy", restored.data["session"]["annotation_goal"])
            self.assertIn("Goal: Legacy", terminal_goal.render(restored.data, port=port))

    def test_a_replaced_codex_session_cannot_take_a_first_save_or_withdraw_a_quotation(
        self,
    ) -> None:
        for first in ({"clear": True}, {"goal": "First"}):
            with self.subTest(first=first):
                self._check_replaced_target(first)

    def _check_replaced_target(self, first: dict[str, Any]) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        other = "2" + sid[1:]
        app, root = self._legacy_codex_note((sid,))
        notes = Path(annotation_locks.store_path(app.config))
        notes.unlink()
        path = next(root.rglob("rollout-0.jsonl"))
        path = path.rename(path.with_name(f"rollout-{sid}.jsonl"))
        original = path.read_bytes()
        self._record_quotation(app.config, "codex", sid)
        stamp = runtime_state.codex_stamp
        with (
            self._serving(app) as port,
            mock.patch.object(runtime_state, "codex_stamp", lambda st: (*stamp(st)[:-1], 0)),
        ):
            (row,) = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            self.assertEqual(sid, row["sid"])
            old = path.stat()
            path.write_bytes(original.replace(sid.encode(), other.encode()))
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            key = {"harness": "codex", "sid": sid, "expected_revision": 0}
            for edit in (first, {"goal": "Retry"}):
                with self.subTest(edit=edit):
                    reply = terminal_client.post(port, "/api/annotate", {**key, **edit}).data
                    self.assertFalse(reply["persisted"])
                    self.assertEqual(self.DECLARATION_ADVICE, reply["reason"]["message"])
                    self.assertFalse(notes.exists())
                    (retained,) = departures.load(app.config)
                    self.assertFalse(retained["withdrawn"])
                    self.assertIn("production credentials", retained["clause"])
            app.snapshot.clear()
            (row,) = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            self.assertEqual(other, row["sid"])
            if first.get("clear"):
                path.write_bytes(original)
                os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            else:
                path.with_name("rollout-resumed.jsonl").write_bytes(original)
            saved = terminal_client.post(port, "/api/annotate", dict(key, goal="First")).data
            self.assertTrue(saved["persisted"])

    def test_only_a_verified_codex_root_can_disprove_a_first_edit(self) -> None:
        for kind in ("reply", "child", "unrelated", "missing"):
            with self.subTest(kind=kind):
                app, root = self._legacy_codex_note(("abc",))
                Path(annotation_locks.store_path(app.config)).unlink()
                path = next(root.rglob("rollout-0.jsonl"))
                head: dict[str, Any] = {"type": "session_meta", "payload": {"id": "abc"}}
                if kind == "reply":
                    head["type"] = "event_msg"
                elif kind == "child":
                    head["payload"] = {
                        "id": "child",
                        "session_id": "abc",
                        "thread_source": "subagent",
                    }
                elif kind == "unrelated":
                    head["payload"] = {"id": "other"}
                path.write_text(json.dumps(head) + "\n")
                with self._serving(app) as port:
                    terminal_client.get(port, "/api/data?all=1")
                    if kind == "missing":
                        path.unlink()
                    else:
                        path.write_text('{"type":"session_meta","payload":{"id":"new"}}\n')
                    clear = {"harness": "codex", "sid": "abc", "clear": True}
                    self.assertTrue(
                        terminal_client.post(port, "/api/annotate", clear).data["persisted"]
                    )
                    if kind == "missing":
                        path.write_text('{"type":"session_meta","payload":{"id":"new"}}\n')
                        self.assertTrue(
                            terminal_client.post(port, "/api/annotate", clear).data["persisted"]
                        )

    def test_a_reader_checking_a_first_discard_rechecks_a_cached_codex_declaration(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        notes = Path(annotation_locks.store_path(app.config))
        notes.unlink()
        path = next(root.rglob("rollout-0.jsonl"))
        path = path.rename(path.with_name(f"rollout-{sid}.jsonl"))
        with (
            self._serving(app) as port,
            mock.patch.object(
                runtime_state, "codex_stamp", return_value=runtime_state.codex_stamp(path.stat())
            ),
        ):
            (row,) = terminal_client.get(port, "/api/data").data["sessions"]
            self.assertEqual(sid, row["sid"])
            path.write_bytes(path.read_bytes().replace(b"session_meta", b"response_msg"))
            body = {"harness": "codex", "sid": sid, "clear": True}
            reply = terminal_client.post(port, "/api/annotate", body).data
            self.assertFalse(reply["persisted"])
            self.assertEqual(self.DECLARATION_ADVICE, reply["reason"]["message"])
            self.assertFalse(notes.exists())

    def test_a_reader_keeps_a_verified_goal_beside_an_unreadable_namesake(self) -> None:
        for mode in ("empty", "partial", "denied"):
            with self.subTest(mode=mode):
                self._check_unreadable_namesake(mode)

    def _check_unreadable_namesake(self, mode: str) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", sid, goal="Mine")
        )
        path = next(root.rglob("rollout-0.jsonl"))
        sibling = path.with_name(f"rollout-{sid}.jsonl")
        sibling.write_bytes(b'{"type":' if mode == "partial" else b"")
        open_file = runtime_io.open_harness

        def opened(filename: str, **kwargs: Any) -> int:
            if mode == "denied" and filename == str(sibling):
                raise PermissionError
            return open_file(filename, **kwargs)

        with self._serving(app) as port, mock.patch.object(runtime_io, "open_harness", opened):
            for order in ((path, sibling), (sibling, path)):
                with (
                    self.subTest(first=order[0].name),
                    mock.patch.object(
                        store_coverage, "glob_stores", return_value=list(map(str, order))
                    ),
                ):
                    app.snapshot.clear()
                    (row,) = terminal_client.get(port, "/api/data").data["sessions"]
                    data = terminal_client.get(
                        port, f"/api/session?harness=codex&sid={sid}&latest_prompt=1"
                    ).data
                    with self.subTest(surface="terminal"):
                        self.assertIn("Goal: Mine", terminal_goal.render(data, port=port))
                    self.assertEqual(
                        ("Mine", ""), (row["annotation_goal"], row["annotation_binding_why"])
                    )
                    history = terminal_client.get(port, "/api/annotations").data["annotations"]
                    self.assertIn("Mine", [entry["goal"] for entry in history])

    def test_a_reader_still_needs_a_complete_check_for_other_notes_beside_a_denied_file(
        self,
    ) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note(("abc", sid))
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", sid, goal="Mine")
        )
        sibling = next(root.rglob("rollout-0.jsonl")).with_name(f"rollout-{sid}.jsonl")
        sibling.touch()
        original = runtime_io.read_first_json
        mtime = store_coverage.mtime

        denied = {str(sibling)}

        def read(config: Any, filename: str) -> Any:
            return (
                runtime_io.FirstRecord(None) if filename in denied else original(config, filename)
            )

        def missed(filename: str) -> Any:
            if filename.endswith("rollout-0.jsonl"):
                store_coverage.mark_unread()
                return None
            return mtime(filename)

        with self._serving(app) as port, mock.patch.object(runtime_io, "read_first_json", read):
            rows = terminal_client.get(port, "/api/data").data["sessions"]
            self.assertEqual(
                {"abc": "", sid: "Mine"}, {r["sid"]: r["annotation_goal"] for r in rows}
            )
            with mock.patch.object(store_coverage, "mtime", missed):
                app.snapshot.clear()
                (row,) = terminal_client.get(port, "/api/data").data["sessions"]
                self.assertEqual("", row["annotation_goal"])
                data = terminal_client.get(port, f"/api/session?harness=codex&sid={sid}").data
                self.assertIn(
                    annotation_words.CODEX_SCAN_INCOMPLETE, terminal_goal.render(data, port=port)
                )

            scan = codex.RolloutScan()
            annotation_file.refresh(app.config, app.state, codex_scan=scan)
            with store_coverage.capture(enabled=True) as coverage:
                scan.for_collection(app.config, app.state)
            self.assertTrue(coverage.incomplete)
            sibling.unlink()
            annotation_file.refresh(app.config, app.state)
            recovered = app.collect(show_all=True, codex_scan=scan)["sessions"]
            self.assertEqual(
                {"abc": "Legacy", sid: "Mine"}, {r["sid"]: r["annotation_goal"] for r in recovered}
            )
            sibling.touch()

            other = sibling.with_name("rollout-unrelated.jsonl")
            other.touch()
            denied.add(str(other))
            self.assertEqual([], terminal_client.get(port, "/api/annotations").data["annotations"])
            other.unlink()
            sibling.with_name("rollout-1.jsonl").unlink()
            data = terminal_client.get(port, f"/api/session?harness=codex&sid={sid}").data
            self.assertIn(
                annotation_words.CODEX_SCAN_INCOMPLETE, terminal_goal.render(data, port=port)
            )

    def test_a_reader_sees_no_saved_goal_before_a_codex_file_declares_its_session(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        declaration = json.dumps({"type": "session_meta", "payload": {"id": sid}}) + "\n"
        reply = '{"type":"response_item","payload":{"role":"assistant"}}\n'
        heads = ("", declaration[:32], json.dumps({"id": sid}), reply, reply + declaration)
        for unrelated in (False, True):
            for head in heads:
                with self.subTest(unrelated=unrelated, head=head):
                    self._check_undeclared_codex_goal(sid, head, declaration, unrelated=unrelated)

    def _check_undeclared_codex_goal(
        self, sid: str, head: str, declaration: str, *, unrelated: bool
    ) -> None:
        app, root = self._legacy_codex_note((sid,))
        notes = Path(annotation_locks.store_path(app.config))
        if unrelated:
            # Neither a readable nor a held note from another harness owns this UUID.
            other = {"n": 1, "at": app.clock(), "goal": "Other", "lines": []}
            raw = [
                {"harness": "pi", "sid": sid, "revisions": [other]},
                {"harness": "gemini", "sid": sid, "revisions": [{**other, "n": -1}]},
            ]
            self.assertTrue(
                annotation_file.save(app.config, annotation_file.load(app.config), raw=raw)
            )
        else:
            notes.unlink()
        before = notes.read_bytes() if unrelated else None
        path = next(root.rglob("rollout-0.jsonl"))
        path = path.rename(path.with_name(f"rollout-{sid}.jsonl"))
        path.write_text(head)
        url = f"/api/session?harness=codex&sid={sid}&latest_prompt=1"
        save = {"harness": "codex", "sid": sid, "goal": "New", "expected_revision": 0}
        with self._serving(app) as port:
            for stage in ("initial", "refused", "declared"):
                if stage == "declared":
                    path.write_text(declaration)
                app.snapshot.clear()
                (row,) = terminal_client.get(port, "/api/data").data["sessions"]
                self.assertFalse(row["annotation_goal_unreadable"])
                self.assertEqual(annotation_records.NO_GOAL_TYPED, row["annotation_goal_why"])
                self.assertIsNone(row["annotation_revision"])
                data = terminal_client.get(port, url).data
                self.assertEqual(
                    ["Goal: No goal offered.", "No saved revision."],
                    terminal_goal.render(data, port=port)[:2],
                )
                if stage == "initial":
                    result = terminal_client.post(port, "/api/annotate", save).data
                    self.assertFalse(result["persisted"])
                    self.assertEqual("unmatchable_session", result["reason"]["code"])
                    self.assertEqual(before, notes.read_bytes() if notes.exists() else None)
                    self.assertEqual(self.DECLARATION_ADVICE, result["reason"]["message"])
            self.assertTrue(terminal_client.post(port, "/api/annotate", save).data["persisted"])

    def test_a_reader_gets_declaration_advice_for_a_codex_note_held_raw(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        raw = {"harness": "codex", "sid": sid, "revisions": [{"n": -1, "goal": "Mine"}]}
        self.assertTrue(annotation_file.save(app.config, (), raw=[raw]))
        path = next(root.rglob("rollout-0.jsonl"))
        path = path.rename(path.with_name(f"rollout-{sid}.jsonl"))
        path.write_text('{"type":"response_item","payload":{"role":"assistant"}}\n')
        (row,) = app.collect(show_all=False)["sessions"]
        self.assertIn(("codex", sid), app.state.annotations_held)
        self.assertTrue(row["annotation_goal_unreadable"])
        self.assertEqual("", row["annotation_goal_why"])
        self.assertEqual(self.DECLARATION_ADVICE, row["annotation_binding_why"])

    def test_a_reader_needs_a_declaration_to_recover_a_displaced_codex_note(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                app.config, app.state, "codex", sid, goal="Mine", group="Work"
            ),
        )
        notes = Path(annotation_locks.store_path(app.config))
        before = notes.read_bytes()
        path = next(root.rglob("rollout-0.jsonl"))
        original = path.read_bytes()
        path.write_bytes(original.replace(sid.encode(), b"other"))
        sibling = path.with_name(f"rollout-{sid}.jsonl")
        url = f"/api/session?harness=codex&sid={sid}&latest_prompt=1"
        with self._serving(app) as port:
            self.assertEqual(404, terminal_client.get(port, url).status)
            reply = {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "phase": "final_answer",
                    "content": [{"type": "output_text", "text": "Unrelated reply"}],
                },
            }
            sibling.write_text(json.dumps(reply) + "\n")
            app.snapshot.clear()
            data = terminal_client.get(port, url).data
            with self.subTest("terminal"):
                self.assertIn(self.DECLARATION_ADVICE, terminal_goal.render(data, port=port))
            with self.subTest("board"):
                rows = terminal_client.get(port, "/api/data").data["sessions"]
                row = next(row for row in rows if row["sid"] == sid)
                self.assertEqual(self.DECLARATION_ADVICE, row["annotation_binding_why"])
                self.assertTrue(row["annotation_goal_unreadable"])
                self.assertEqual("", row["annotation_goal_why"])
                self.assertEqual(
                    ("", None, None),
                    (row["annotation_goal"], row["group"], row["annotation_revision"]),
                )
            with self.subTest("late discard"):
                clear = {"harness": "codex", "sid": sid, "expected_revision": 1, "clear": True}
                result = terminal_client.post(port, "/api/annotate", clear).data
                self.assertFalse(result["persisted"])
                self.assertEqual(self.DECLARATION_ADVICE, result["reason"]["message"])
                self.assertEqual(before, notes.read_bytes())
            sibling.unlink()
            history = terminal_client.get(port, "/api/annotations").data["annotations"]
            self.assertEqual(["abc"], [entry["sid"] for entry in history])
            sibling.write_bytes(original)
            data = terminal_client.get(port, url).data
            self.assertIn("Goal: Mine", terminal_goal.render(data, port=port))
            self.assertTrue(terminal_client.post(port, "/api/annotate", clear).data["persisted"])

    def test_a_reader_cannot_see_a_cached_note_on_a_filename_match_while_a_save_waits(
        self,
    ) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", sid, goal="Mine")
        )
        path = next(root.rglob("rollout-0.jsonl"))
        sibling = path.rename(path.with_name(f"rollout-{sid}.jsonl"))
        sibling.write_text('{"type":"response_item","payload":{"role":"assistant"}}\n')
        with mock.patch.object(
            annotation_locks,
            "_store_locks",
            return_value=contextlib.nullcontext(runtime_io.LOCK_BUSY),
        ):
            (row,) = app.collect(show_all=True)["sessions"]
            self.assertEqual("", row["annotation_goal"])
            self.assertEqual(self.DECLARATION_ADVICE, row["annotation_binding_why"])

    def test_a_reader_gets_new_advice_when_a_codex_scan_finishes_without_a_declaration(
        self,
    ) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        path.write_text('{"type":"response_item","payload":{"id":"abc"}}\n')
        scan = codex.RolloutScan(generation=app.state.codex_scan_generation)
        scan.read(app.config, app.state)
        scan.incomplete = True
        (row,) = app.collect(show_all=True, codex_scan=scan)["sessions"]
        self.assertEqual(annotation_words.CODEX_SCAN_INCOMPLETE, row["annotation_binding_why"])
        generation = app.snapshot.generation()
        self.assertEqual((), annotation_file.fresh(app.config, app.state).entries)
        self.assertGreater(app.snapshot.generation(), generation)
        (row,) = app.collect(show_all=True)["sessions"]
        self.assertEqual(self.DECLARATION_ADVICE, row["annotation_binding_why"])

    def test_a_hidden_codex_note_cannot_change_intent_revision_while_a_save_waits(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        baseline = app.intent_revision(annotation_file.load(app.config), (), now=app.clock())
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", sid, goal="Mine")
        )
        path = next(root.rglob("rollout-0.jsonl"))
        sibling = path.rename(path.with_name(f"rollout-{sid}.jsonl"))
        sibling.write_text('{"type":"response_item","payload":{"role":"assistant"}}\n')
        old = app.clock() - (app.config.window_hours + 1) * 3600
        os.utime(sibling, (old, old))
        with mock.patch.object(
            annotation_locks,
            "_store_locks",
            return_value=contextlib.nullcontext(runtime_io.LOCK_BUSY),
        ):
            payload = app.collect(show_all=False)
        self.assertEqual([], payload["sessions"])
        self.assertEqual(baseline, payload["intent_revision"])

    def test_a_reader_keeps_the_codex_refusal_until_the_next_collection_after_recovery(
        self,
    ) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        original = path.read_bytes()
        path.write_text('{"type":"response_item","payload":{"id":"abc"}}\n')
        cached = annotation_file.refresh(app.config, app.state)
        path.write_bytes(original)
        overlays = app._apply_overlays

        def recover(rows: Any, *, now: float) -> Any:
            self.assertTrue(annotation_file.fresh(app.config, app.state).entries)
            return overlays(rows, now=now)

        with (
            mock.patch.object(annotation_file, "refresh", return_value=cached),
            mock.patch.object(app, "_apply_overlays", recover),
        ):
            (row,) = app.collect(show_all=True)["sessions"]
        self.assertEqual("", row["annotation_goal"])
        self.assertEqual(self.DECLARATION_ADVICE, row["annotation_binding_why"])
        (restored,) = app.collect(show_all=True)["sessions"]
        self.assertEqual("Legacy", restored["annotation_goal"])

    def test_a_reader_loses_a_goal_when_a_newer_check_displaces_it_during_collection(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        overlays = app._apply_overlays

        def replace(rows: Any, *, now: float) -> Any:
            path.write_bytes(path.read_bytes().replace(b'"abc"', b'"another"'))
            self.assertEqual((), annotation_file.fresh(app.config, app.state).entries)
            return overlays(rows, now=now)

        with mock.patch.object(app, "_apply_overlays", replace):
            (row,) = app.collect(show_all=True)["sessions"]
        self.assertEqual(("", None), (row["annotation_goal"], row["group"]))
        self.assertEqual(self.DECLARATION_ADVICE, row["annotation_binding_why"])

    def test_a_reader_keeps_the_declared_session_when_a_reply_repeats_its_id(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        other = path.with_name("rollout-reply.jsonl")
        fixtures._jsonl(other, [{"type": "event_msg", "payload": {"id": "abc"}}], app.clock() + 1)
        for ordered in ((path, other), (other, path)):
            with (
                self.subTest(first=ordered[0].name),
                mock.patch.object(
                    store_coverage, "glob_stores", return_value=[str(p) for p in ordered]
                ),
            ):
                scan = codex.RolloutScan(generation=app.state.codex_scan_generation)
                scan.read(app.config, app.state)
            (row,) = app.collect(show_all=True, codex_scan=scan)["sessions"]
            with self.subTest(board=ordered[0].name):
                self.assertEqual(
                    ("Legacy", root.name), (row["annotation_goal"], Path(row["project"]).name)
                )
        self.assertEqual(
            str(path), transcript_lookup.resolve_transcript(app.config, app.state, "codex", "abc")
        )

    def test_a_reader_refreshing_a_large_codex_store_rereads_only_changes_and_note_roots(
        self,
    ) -> None:
        ids = ("abc", "two", "three", "four", "five")
        app, root = self._legacy_codex_note(ids)
        app.config = dataclasses.replace(app.config, max_cache_entries=3)
        noted = next(root.rglob("rollout-0.jsonl"))
        fixtures._jsonl(
            noted.with_name("rollout-child.jsonl"),
            [
                {
                    "type": "session_meta",
                    "payload": {"id": "child", "session_id": "abc", "thread_source": "subagent"},
                }
            ],
            app.clock(),
        )
        old = app.clock() - (app.config.window_hours + 1) * 3600
        for path in root.rglob("rollout-*.jsonl"):
            os.utime(path, (old, old))
        with self._serving(app) as port:
            url = "/api/data?all=1"
            self.assertCountEqual(
                ids, [row["sid"] for row in terminal_client.get(port, url).data["sessions"]]
            )
            changed = next(root.rglob("rollout-2.jsonl"))
            changed.write_bytes(changed.read_bytes().replace(b'"three"', b'"third"'))
            app.snapshot.clear()
            with mock.patch.object(
                runtime_io, "read_first_json", wraps=runtime_io.read_first_json
            ) as read:
                rows = terminal_client.get(port, url).data["sessions"]
            self.assertCountEqual(
                [str(changed), str(noted)], [call.args[1] for call in read.call_args_list]
            )
            self.assertCountEqual(("abc", "two", "third", "four", "five"), [r["sid"] for r in rows])
            self.assertEqual(
                "Legacy", next(r for r in rows if r["sid"] == "abc")["annotation_goal"]
            )

    def test_a_reader_keeps_a_conflict_when_show_all_cannot_list_a_day_without_work_map(
        self,
    ) -> None:
        app, spaced = self._older_spelling()
        app.config = dataclasses.replace(app.config, plan_enabled=False)
        day = spaced.parent.with_name("05")
        day.mkdir()
        spaced.rename(day / spaced.name)
        # A wrapped collector walks independently of the identity check.
        app.harnesses = tuple(
            dataclasses.replace(spec, collect=mock.Mock(wraps=codex.collect))
            if spec.key == "codex"
            else spec
            for spec in app.harnesses
        )
        scandir = os.scandir
        visits = 0

        def listing(path: Any) -> Any:
            nonlocal visits
            if path == str(day):
                visits += 1
                if visits > 1:
                    raise PermissionError
            return scandir(path)

        with self._serving(app) as port, mock.patch.object(os, "scandir", listing):
            (row,) = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            self.assertEqual(self.COLLISION_ADVICE, row["annotation_binding_why"])
            self.assertEqual("", row["annotation_goal"])

    def test_a_reader_keeps_a_newer_conflict_when_an_earlier_show_all_finishes_late(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        finish = app._codex_collisions

        def intervening_check(*args: Any, **kwargs: Any) -> Any:
            codex_fixture.CodexUsageTest()._rollout(
                root,
                "rollout-new.jsonl",
                app.clock(),
                [{"type": "session_meta", "payload": {"id": "abc "}}],
            )
            annotation_file.refresh(app.config, app.state)
            return finish(*args, **kwargs)

        with (
            self._serving(app) as port,
            mock.patch.object(app, "_codex_collisions", intervening_check),
        ):
            (row,) = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            self.assertEqual("", row["annotation_goal"])
            self.assertEqual(self.COLLISION_ADVICE, row["annotation_binding_why"])

    def test_codex_append_during_read_keeps_uuid_goal_and_locked_save(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", sid, goal="Mine")
        )
        old = next(root.rglob("rollout-0.jsonl"))
        path = old.rename(old.with_name(f"rollout-{sid}.jsonl"))
        read = runtime_io.read_first_json
        check = annotation_file._check_codex
        raced: list[str] = []

        def append(config: Any, filename: str) -> Any:
            result = read(config, filename)
            if not raced:
                with path.open("ab") as stream:
                    stream.write(b"{}\n")
                raced.append(filename)
            return result

        def locked(
            config: Any, state: Any, store: Any, target: Any = None, scan: Any = None
        ) -> Any:
            if target == ("codex", sid):
                with path.open("ab") as stream:
                    stream.write(b"{}\n")
                with mock.patch.object(runtime_io, "read_first_json", append):
                    return check(config, state, store, target, scan)
            return check(config, state, store, target, scan)

        with self._serving(app) as port:
            with mock.patch.object(runtime_io, "read_first_json", append):
                (row,) = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            with self.subTest("row"):
                self.assertEqual(
                    ("Mine", root.name), (row["annotation_goal"], Path(row["project"]).name)
                )
            raced.clear()
            with mock.patch.object(annotation_file, "_check_codex", locked):
                reply = terminal_client.post(
                    port,
                    "/api/annotate",
                    {"harness": "codex", "sid": sid, "goal": "Next", "expected_revision": 1},
                ).data
            self.assertEqual([str(path)], raced)
            self.assertTrue(reply["persisted"])

    def test_codex_head_matches_open_descriptor_and_retries_replacement(self) -> None:
        app, root = self._legacy_codex_note(("abc", "xyz"))
        path, foreign = sorted(root.rglob("rollout-*.jsonl"))
        opened = runtime_io.open_harness
        with mock.patch.object(
            runtime_io, "open_harness", side_effect=[opened(str(foreign)), opened(str(path))]
        ):
            self.assertEqual(
                "abc", codex_transcripts.codex_meta(app.config, app.state, str(path))["session_id"]
            )
        app.state.codex_heads.clear()
        read = runtime_io.read_first_json

        def replace(config: Any, filename: str) -> Any:
            result = read(config, filename)
            if foreign.exists():
                foreign.replace(path)
            return result

        with mock.patch.object(runtime_io, "read_first_json", replace):
            self.assertEqual(
                "xyz", codex_transcripts.codex_meta(app.config, app.state, str(path))["session_id"]
            )

    def test_a_rollout_that_grows_mid_read_cannot_retire_other_conflict(self) -> None:
        self._check_incomplete_walk("append")

    def test_a_rollout_that_cannot_be_statted_cannot_retire_other_conflict(self) -> None:
        self._check_incomplete_walk("stat")

    def _check_incomplete_walk(self, mode: str) -> None:
        app, spaced = self._older_spelling()
        app.config = dataclasses.replace(app.config, plan_enabled=False)
        with self._serving(app) as port:
            url = "/api/data?all=1"
            terminal_client.get(port, url)
            extra = spaced.with_name("rollout-extra.jsonl")
            spaced.rename(extra)
            extra.write_bytes(extra.read_bytes().replace(b'"abc "', b'"other"'))
            app.snapshot.clear()
            read = runtime_io.read_first_json
            stamp = codex_transcripts._codex_stamp

            def race(config: Any, filename: str) -> Any:
                result = read(config, filename)
                if filename == str(extra):
                    with extra.open("ab") as out:
                        out.write(b"{}\n")
                return result

            def fail(filename: str) -> Any:
                if filename == str(extra):
                    raise OSError
                return stamp(filename)

            injected = (
                mock.patch.object(runtime_io, "read_first_json", race)
                if mode == "append"
                else mock.patch.object(codex_transcripts, "_codex_stamp", fail)
            )
            with injected:
                rows = terminal_client.get(port, url).data["sessions"]
                self.assertEqual(
                    "", next(row for row in rows if row["sid"] == "abc")["annotation_goal"]
                )
                self.assertIn("abc", app.state.codex_collisions)
                scan = codex.RolloutScan()
                scan.read(app.config, app.state)
                self.assertTrue(scan.incomplete)
                self.assertIn("abc", app.state.codex_unverified)

    @staticmethod
    def _codex_words(sid: str, word: str) -> list[dict[str, Any]]:
        return [
            {"type": "session_meta", "payload": {"id": sid}},
            {
                "type": "event_msg",
                "payload": {
                    "type": "thread_goal_updated",
                    "goal": {"createdAt": 1700000000, "objective": word + " goal"},
                },
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "phase": "final_answer",
                    "content": [{"type": "output_text", "text": word + " reply"}],
                },
            },
        ]

    def test_codex_adopts_only_current_rollout(self) -> None:
        for atomic in (False, True):
            app, root = self._legacy_codex_note(("abc",))
            path = next(root.rglob("rollout-0.jsonl"))
            fixtures._jsonl(path, self._codex_words("abc", "Old"), app.clock())
            with self.subTest(atomic=atomic), self._serving(app) as port:
                url = "/api/data?all=1"
                terminal_client.get(port, url)
                if atomic:
                    new = path.with_suffix(".new")
                    fixtures._jsonl(new, self._codex_words("xyz", "New"), app.clock())
                    new.replace(path)
                else:
                    fixtures._jsonl(path, [*self._codex_words("xyz", "New"), {}], app.clock())
                app.snapshot.clear()
                (row,) = terminal_client.get(port, url).data["sessions"]
                self.assertEqual(("xyz", "New reply"), (row["sid"], row["last_output"]))
                save = {
                    "harness": "codex",
                    "sid": "xyz",
                    "adopt": reading_records.SESSION_GOAL,
                    "expected_revision": 0,
                    "expected_prompt": row["session_goal"]["text"],
                    "expected_prompt_at": 1700000000,
                }
                self.assertTrue(terminal_client.post(port, "/api/annotate", save).data["persisted"])
                (saved,) = terminal_client.get(port, url).data["sessions"]
                self.assertEqual(
                    ("New goal", 1), (saved["annotation_goal"], saved["annotation_revision"])
                )

    def test_codex_replacement_before_adoption_refuses_old_words(self) -> None:
        for resumed in (False, True):
            with self.subTest(resumed=resumed):
                self._check_adoption_replacement(resumed)

    def _check_adoption_replacement(self, resumed: bool) -> None:
        app, root = self._legacy_codex_note(("xyz",))
        path = next(root.rglob("rollout-0.jsonl"))
        fixtures._jsonl(path, self._codex_words("xyz", "Old"), app.clock())
        adopt = annotation_store.adopt

        def replace(*args: Any, **kwargs: Any) -> Any:
            new = path.with_name("rollout-new.jsonl")
            fixtures._jsonl(new, self._codex_words("xyz", "New"), app.clock() + 1)
            if not resumed:
                new.replace(path)
            return adopt(*args, **kwargs)

        with self._serving(app) as port, mock.patch.object(annotation_store, "adopt", replace):
            save = {
                "harness": "codex",
                "sid": "xyz",
                "adopt": reading_records.SESSION_GOAL,
                "expected_revision": 0,
                "expected_prompt": "Old goal",
                "expected_prompt_at": 1700000000,
            }
            self.assertFalse(terminal_client.post(port, "/api/annotate", save).data["persisted"])

    def test_codex_row_rechecks_the_head_after_reading_the_goal(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        fixtures._jsonl(path, self._codex_words("abc", "Old"), app.clock())
        read = session_goals.codex_session_goal

        def replace(*args: Any) -> Any:
            fixtures._jsonl(path, [*self._codex_words("xyz", "New"), {}], app.clock())
            return read(*args)

        with mock.patch.object(session_goals, "codex_session_goal", replace):
            self.assertEqual([], app.collect(show_all=True)["sessions"])
        (fresh,) = app.collect(show_all=True)["sessions"]
        self.assertEqual(("xyz", "New goal"), (fresh["sid"], fresh["session_goal"]["text"]))

    def test_codex_turn_and_goal_cursors_follow_the_thread(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        for thread, word, when in (("first", "Old", 10), ("second", "New", 20)):
            rows = self._codex_words(thread, word)
            rows[0]["payload"]["session_id"] = "abc"
            rows[0]["timestamp"] = fixtures._iso(app.clock() - when)
            fixtures._jsonl(path, rows, app.clock())
            (row,) = app.collect(show_all=True)["sessions"]
            self.assertEqual(word + " goal", row["session_goal"]["text"])
            self.assertAlmostEqual(app.clock() - when, row["started_at"], delta=1)

    def test_codex_race_exhaustion_refuses_a_locked_save(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        read = runtime_io.read_first_json

        def append(config: Any, filename: str) -> Any:
            head = read(config, filename)
            with path.open("ab") as stream:
                stream.write(b"{}\n")
            return head

        with mock.patch.object(runtime_io, "read_first_json", side_effect=append) as calls:
            outcome = annotation_store.annotate(app.config, app.state, "codex", "abc", goal="Next")
        self.assertEqual("refused", outcome)
        self.assertEqual(3, calls.call_count)
        self.assertNotIn(str(path), app.state.codex_heads)

    def test_codex_device_and_direct_cache_limit(self) -> None:
        app, root = self._legacy_codex_note(("abc", "two", "three"))
        config = dataclasses.replace(app.config, max_cache_entries=2)
        paths = sorted(str(p) for p in root.rglob("rollout-*.jsonl"))
        state = app.state
        codex_transcripts.codex_meta(config, state, paths[0])
        info = os.stat(paths[0])
        device = SimpleNamespace(
            st_dev=info.st_dev + 1,
            st_ino=info.st_ino,
            st_size=info.st_size,
            st_mtime_ns=info.st_mtime_ns,
            st_ctime_ns=info.st_ctime_ns,
        )
        with (
            mock.patch.object(codex_transcripts, "os", stat=mock.Mock(return_value=device)),
            mock.patch.object(
                runtime_io,
                "read_first_json",
                return_value=runtime_io.FirstRecord(
                    cast("os.stat_result", device), {"payload": {"id": "abc"}}
                ),
            ) as changed,
        ):
            codex_transcripts.codex_meta(config, state, paths[0])
            changed.assert_called_once()
        with mock.patch.object(
            runtime_io, "read_first_json", wraps=runtime_io.read_first_json
        ) as read:
            for path in paths:
                codex_transcripts.codex_meta(config, state, path)
        self.assertEqual(3, read.call_count)
        self.assertEqual(2, len(state.codex_heads))

    def test_codex_inventory_shrinks_after_rotation(self) -> None:
        app, root = self._legacy_codex_note(("abc", "two", "three", "four"))
        config = dataclasses.replace(app.config, max_cache_entries=2)
        for index in range(2):
            codex.RolloutScan().read(config, app.state)
            self.assertEqual(4, len(app.state.codex_heads))
            for path in sorted(root.rglob("rollout-*.jsonl"))[1:]:
                if index:
                    path.unlink()
                else:
                    path.rename(path.with_suffix(".new.jsonl"))
        codex.RolloutScan().read(config, app.state)
        self.assertEqual([str(next(root.rglob("rollout-*.jsonl")))], list(app.state.codex_heads))

    def test_a_reader_does_not_get_an_old_goal_if_a_rollout_changes_during_the_head_read(
        self,
    ) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        read = runtime_io.read_first_json

        def replace(config: Any, filename: str) -> Any:
            result = read(config, filename)
            if Path(filename) == path:
                path.write_bytes(path.read_bytes().replace(b'"abc"', b'"other"'))
            return result

        with self._serving(app) as port:
            with mock.patch.object(runtime_io, "read_first_json", replace):
                rows = terminal_client.get(port, "/api/data?all=1").data["sessions"]
                self.assertFalse(any(row["annotation_goal"] for row in rows))
            app.snapshot.clear()
            (row,) = terminal_client.get(port, "/api/data?all=1").data["sessions"]
            self.assertEqual("other", row["sid"])

    def test_a_reader_opening_a_session_does_not_reuse_a_scan_superseded_by_a_replacement(
        self,
    ) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        collect = app.collect_json

        def replaced(**kwargs: Any) -> Any:
            if not kwargs["show_all"]:
                path.write_bytes(path.read_bytes().replace(b'"abc"', b'"different"'))
                annotation_file.refresh(app.config, app.state)
            return collect(**kwargs)

        with self._serving(app) as port, mock.patch.object(app, "collect_json", replaced):
            self.assertEqual(
                404, terminal_client.get(port, "/api/session?harness=codex&sid=abc").status
            )

    def test_a_reader_can_still_find_a_departed_note_and_a_resumed_codex_session(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        with self._serving(app) as port:
            url = "/api/data?all=1"
            terminal_client.get(port, url)
            original = path.read_bytes()
            path.unlink()
            history = terminal_client.get(port, "/api/annotations").data["annotations"]
            self.assertEqual(["abc"], [row["sid"] for row in history])
            path.write_bytes(original.replace(b'"abc"', b'"different"'))
            path.with_name("rollout-resumed.jsonl").write_bytes(original)
            app.snapshot.clear()
            rows = terminal_client.get(port, url).data["sessions"]
            self.assertEqual(
                {"abc": "Legacy", "different": ""}, {r["sid"]: r["annotation_goal"] for r in rows}
            )

    def test_a_reader_does_not_lose_replacement_proof_to_an_empty_filename_match(self) -> None:
        sid = "12345678-1234-1234-1234-123456789012"
        app, root = self._legacy_codex_note((sid,))
        self.assertEqual(
            "stored", annotation_store.annotate(app.config, app.state, "codex", sid, goal="Mine")
        )
        path = next(root.rglob("rollout-0.jsonl"))
        with self._serving(app) as port:
            path.write_bytes(path.read_bytes().replace(sid.encode(), b"other"))
            empty = path.with_name(f"rollout-{sid}.jsonl")
            empty.touch()
            for stage in ("empty", "gone"):
                if stage == "gone":
                    empty.unlink()
                history = terminal_client.get(port, "/api/annotations").data["annotations"]
                self.assertEqual(["abc"], [entry["sid"] for entry in history])

    def test_a_reader_keeps_the_board_after_an_ordinary_codex_append(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = next(root.rglob("rollout-0.jsonl"))
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data")
            with path.open("ab") as output:
                output.write(b"{}\n")
            with mock.patch.object(app, "collect", wraps=app.collect) as collect:
                row = terminal_client.get(port, "/api/session?harness=codex&sid=abc").data[
                    "session"
                ]
                self.assertEqual("Legacy", row["annotation_goal"])
                collect.assert_not_called()

    def test_a_reader_needs_one_rollout_walk_per_board_or_session_read(self) -> None:
        app, _ = self._legacy_codex_note(("abc",))
        with (
            self._serving(app) as port,
            mock.patch.object(codex, "_rollouts", wraps=codex._rollouts) as scan,
        ):
            for url in ("/api/data", "/api/session?harness=codex&sid=abc"):
                with self.subTest(url=url):
                    app.snapshot.clear()
                    scan.reset_mock()
                    data = terminal_client.get(port, url).data
                    row = data["session"] if "session" in data else data["sessions"][0]
                    self.assertEqual("Legacy", row["annotation_goal"])
                    self.assertEqual(1, scan.call_count)

    def test_a_reader_gets_retry_advice_for_a_partial_first_scan_without_a_conflict(self) -> None:
        app, root = self._legacy_codex_note(("abc", "other"))
        other = next(root.rglob("rollout-1.jsonl"))
        original = store_coverage.mtime

        def miss(path: str) -> float | None:
            if Path(path) == other:
                store_coverage.mark_unread()
                return None
            return original(path)

        with self._serving(app) as port, mock.patch.object(store_coverage, "mtime", miss):
            board = terminal_client.get(port, "/api/data").data["sessions"][0]
            session = terminal_client.get(port, "/api/session?harness=codex&sid=abc").data[
                "session"
            ]
            for row in (board, session):
                self.assertEqual("", row["annotation_goal"])
                self.assertIsNone(row["group"])
                self.assertTrue(row["annotation_goal_unreadable"])
                self.assertIn("Try again", row["annotation_binding_why"])
            self.assertEqual([], terminal_client.get(port, "/api/annotations").data["annotations"])

    def test_a_reader_keeps_a_conflict_when_show_all_reports_an_error_or_an_unverified_id(
        self,
    ) -> None:
        for error in (True, False):
            with self.subTest(error=error):
                self._check_incomplete_show_all(error)

    def _check_incomplete_show_all(self, error: bool) -> None:
        app, spaced = self._older_spelling()
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            spaced.unlink()
            app.snapshot.clear()
            collecting = store_coverage.collecting
            walk = codex._rollouts

            @contextlib.contextmanager
            def report_for(harness: str) -> Any:
                with collecting(harness) as report:
                    if error and harness == "codex":
                        report.error = "Could not finish"
                    yield report

            def scan(config: Any, state: Any, **kwargs: Any) -> Any:
                found, rollouts, metadata = walk(config, state, **kwargs)
                if not error:
                    rollouts.append(("abc", app.clock(), str(spaced), {}))
                return found, rollouts, metadata

            with (
                mock.patch.object(store_coverage, "collecting", report_for),
                mock.patch.object(codex, "_rollouts", scan),
            ):
                row = terminal_client.get(port, "/api/data?all=1").data["sessions"][0]
                self.assertEqual(self.COLLISION_ADVICE, row["annotation_binding_why"])
            app.snapshot.clear()
            row = terminal_client.get(port, "/api/data").data["sessions"][0]
            self.assertEqual("", row["annotation_goal"])
            self.assertEqual(self.COLLISION_ADVICE, row["annotation_binding_why"])

    def test_a_reader_keeps_a_readable_file_when_extensions_leave_no_room_for_a_group(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        live = {
            "harness": "pi",
            "sid": "mine",
            "future": "x" * 500,
            "revisions": [{"n": 1, "at": 12, "goal": "Ship", "lines": []}],
        }
        annotation_file.save(config, (), raw=[live])
        before = path.read_bytes()
        config = dataclasses.replace(config, annotation_read_cap_bytes=len(before) + 10)
        with self._serving(cli.build_application(config, state)) as port:
            for sid in ("mine", "other"):
                with self.subTest(sid=sid):
                    body = {"harness": "pi", "sid": sid, "group": "Team"}
                    reply = terminal_client.post(port, "/api/annotate", body).data
                    self.assertFalse(reply["persisted"])
                    self.assertEqual("unwritable", reply["outcome"])
                    self.assertEqual(before, path.read_bytes())
                    self.assertEqual(
                        "Ship",
                        terminal_client.get(port, "/api/annotations").data["annotations"][0][
                            "goal"
                        ],
                    )

    def test_a_reader_cannot_use_true_as_revision_one_for_a_group_or_discard(self) -> None:
        config, state = self._runtime(claude_ids=("abcd1234-new",))
        annotation_store.annotate(config, state, "claude", "abcd1234", goal="Ship")
        path = Path(annotation_locks.store_path(config))
        before = path.read_bytes()
        with self._serving(cli.build_application(config, state)) as port:
            for edit in ({"group": "Work"}, {"clear": True}):
                body = dict(harness="claude", sid="abcd1234", expected_revision=True, **edit)
                self.assertEqual(400, self._post(port, json.dumps(body).encode())[0])
        self.assertEqual(
            "refused",
            annotation_store.set_group(
                config,
                state,
                "claude",
                "abcd1234",
                group="Work",
                expected_resume_id="",
                expected_revision=True,
            ),
        )
        self.assertEqual(
            "refused",
            annotation_discard.clear(
                config, state, "claude", "abcd1234", expected_resume_id="", expected_revision=True
            ),
        )
        self.assertEqual(before, path.read_bytes())

    def test_a_reader_keeps_extra_fields_on_saved_words_and_discard_markers(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        extra = {"future": {"items": [None, 1, True]}}
        marker = dict(
            extra, harness="pi", sid="gone", revisions=[], discarded=123, discarded_revision=1
        )
        live = dict(
            extra,
            harness="pi",
            sid="live",
            revisions=[
                {
                    "n": 1,
                    "at": 12,
                    "goal": "Ship",
                    "lines": [
                        {"source": "typed", "text": " ", "extension": 7},
                        {"source": "typed", "text": "Test", "extension": 42},
                    ],
                    "future": "old",
                }
            ],
        )
        annotation_file.save(config, (), raw=[marker, live])
        with self._serving(cli.build_application(config, state)) as port:
            for sid in ("other", "gone", "live"):
                with self.subTest(sid=sid):
                    edit = {"harness": "pi", "sid": sid, "group": "Now"}
                    self.assertTrue(
                        terminal_client.post(port, "/api/annotate", edit).data["persisted"]
                    )
                    rows = {r["sid"]: r for r in json.loads(path.read_bytes())["entries"]}
                    for key in ("gone", "live"):
                        self.assertEqual(extra["future"], rows[key].get("future"))
                    self.assertEqual("old", rows["live"]["revisions"][0].get("future"))
                    self.assertEqual(42, rows["live"]["revisions"][0]["lines"][0].get("extension"))
                    self.assertNotIn(
                        "future", json.dumps(terminal_client.get(port, "/api/annotations").data)
                    )

    def test_a_reader_gets_repair_advice_for_nonstandard_numbers_before_any_save(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        with self._serving(cli.build_application(config, state)) as port:
            for token in ("Infinity", "-Infinity", "NaN"):
                with self.subTest(token=token):
                    path.write_text(
                        '{"entries":[{"harness":"pi","sid":"gone","revisions":[],"discarded":'
                        + token
                        + "}]}"
                    )
                    before = path.read_bytes()
                    body = {"harness": "pi", "sid": "other", "goal": "Team"}
                    result = terminal_client.post(port, "/api/annotate", body).data
                    self.assertEqual("untrusted", result["outcome"])
                    self.assertIn(
                        "repair", terminal_client.get(port, "/api/data").data["annotate_unreadable"]
                    )
                    self.assertEqual(before, path.read_bytes())

    def test_codex_unreadable_conflict_witness_holds_discard(self) -> None:
        for mode in ("empty", "partial", "oversize", "other"):
            app, spaced = self._older_spelling()
            app.config = dataclasses.replace(app.config, plan_enabled=False)
            store = Path(annotation_locks.store_path(app.config))
            before = store.read_bytes()
            with self.subTest(mode=mode), self._serving(app) as port:
                url = "/api/data?all=1"
                terminal_client.get(port, url)
                if mode == "oversize":
                    fixtures._jsonl(
                        spaced,
                        [
                            {
                                "type": "session_meta",
                                "payload": {
                                    "id": "abc ",
                                    "padding": "x" * app.config.first_line_json_cap_bytes,
                                },
                            }
                        ],
                        app.clock(),
                    )
                else:
                    spaced.write_text(
                        {"empty": "", "partial": '{"type":', "other": '{"type":"event_msg"}\n'}[
                            mode
                        ]
                    )
                for _ in range(2):
                    app.snapshot.clear()
                    rows = terminal_client.get(port, url).data["sessions"]
                    self.assertEqual(
                        "", next(row for row in rows if row["sid"] == "abc")["annotation_goal"]
                    )
                self.assertEqual(
                    [], terminal_client.get(port, "/api/annotations").data["annotations"]
                )
                self.assertFalse(
                    terminal_client.post(
                        port,
                        "/api/annotate",
                        {"harness": "codex", "sid": "abc", "clear": True, "expected_revision": 1},
                    ).data["persisted"]
                )
                self.assertEqual(before, store.read_bytes())
                spaced.unlink()
                app.snapshot.clear()
                self.assertEqual(
                    "Legacy", terminal_client.get(port, url).data["sessions"][0]["annotation_goal"]
                )

    def test_codex_conflict_needs_verified_survivor_and_all_paths(self) -> None:
        app, root = self._legacy_codex_note(("abc", "abc ", "abc "))
        plain, first, second = sorted(root.rglob("rollout-*.jsonl"))

        def check(held: bool) -> None:
            app.collect(show_all=True)
            self.assertEqual(held, "abc" in app.state.codex_collisions)

        check(True)
        first.unlink()
        second.write_text("")
        check(True)
        plain.unlink()
        second.unlink()
        fallback = second.with_name("rollout-abc.jsonl")
        fallback.write_text('{"type":"event_msg","payload":{"id":"abc"}}\n')
        check(True)
        fixtures._jsonl(plain, [{"type": "session_meta", "payload": {"id": "abc"}}], app.clock())
        fixtures._jsonl(
            second, [{"type": "session_meta", "payload": {"id": "another"}}], app.clock()
        )
        check(False)

    def test_codex_conflict_retires_without_note_keys(self) -> None:
        app, spaced = self._older_spelling()
        app.collect(show_all=True)
        self.assertTrue(annotation_file.save(app.config, ()))
        self.assertGreater(app.state.codex_scan_generation, 0)
        spaced.unlink()
        app.collect(show_all=True)
        self.assertFalse(app.state.codex_collisions)

    def test_codex_failed_scan_retries_after_newer_check(self) -> None:
        app, _ = self._legacy_codex_note(("abc",))
        scan = codex.RolloutScan()
        with mock.patch.object(codex, "_rollouts", side_effect=OSError):
            annotation_file.refresh(app.config, app.state, codex_scan=scan)
        self.assertIsInstance(scan.error, OSError)
        annotation_file.refresh(app.config, app.state)
        annotation_file.refresh(app.config, app.state, codex_scan=scan)
        self.assertIsNotNone(scan.result)
        self.assertFalse(app.state.codex_unverified)

    def test_codex_witnesses_survive_an_incomplete_listing_only_until_confirmed_gone(self) -> None:
        app, root = self._legacy_codex_note(("abc", "abc ", "unrelated"))
        spaced = next(root.rglob("rollout-1.jsonl"))
        annotation_file.refresh(app.config, app.state)
        original = store_coverage.mtime

        def missed(filename: str) -> Any:
            if filename == str(spaced):
                store_coverage.mark_unread()
                return None
            return original(filename)

        with mock.patch.object(store_coverage, "mtime", missed):
            annotation_file.refresh(app.config, app.state)
        self.assertIn(("abc", str(spaced)), app.state.codex_note_witnesses)
        spaced.unlink()
        annotation_file.refresh(app.config, app.state)
        plain = next(root.rglob("rollout-0.jsonl"))
        self.assertEqual({("abc", str(plain))}, app.state.codex_note_witnesses)
        self.assertTrue(annotation_file.save(app.config, ()))
        annotation_file.refresh(app.config, app.state)
        self.assertFalse(app.state.codex_note_witnesses)
        self.assertEqual(
            "stored",
            annotation_store.annotate(app.config, app.state, "codex", "unrelated", goal="New"),
        )
        self.assertTrue(app.state.codex_note_witnesses)
        Path(annotation_locks.store_path(app.config)).unlink()
        annotation_file.refresh(app.config, app.state)
        self.assertFalse(app.state.codex_note_witnesses)

    def test_codex_note_paths_shrink(self) -> None:
        app, root = self._legacy_codex_note(("abc", "xyz", "abc "))
        annotation_store.annotate(app.config, app.state, "codex", "xyz", goal="Second")
        self.assertEqual({"abc", "xyz"}, set(app.state.codex_note_paths))
        entry = annotation_file.find(annotation_file.refresh(app.config, app.state), "codex", "xyz")
        assert entry
        self.assertTrue(annotation_file.save(app.config, (entry,)))
        with mock.patch.object(
            runtime_io, "read_first_json", wraps=runtime_io.read_first_json
        ) as read:
            annotation_file.refresh(app.config, app.state)
        self.assertEqual(
            [str(next(root.rglob("rollout-1.jsonl")))],
            [call.args[1] for call in read.call_args_list],
        )
        self.assertEqual({"xyz"}, set(app.state.codex_note_paths))
        self.assertEqual({"xyz"}, {sid for sid, _ in app.state.codex_note_witnesses})

    def _older_spelling(self) -> Any:
        app, root = self._legacy_codex_note(("abc", "abc "))
        old = app.clock() - (app.config.window_hours + 1) * 3600
        spaced = next(root.rglob("rollout-1.jsonl"))
        os.utime(spaced, (old, old))
        return app, spaced

    def test_a_reader_opening_a_session_first_cannot_see_an_older_codex_note(self) -> None:
        app, _ = self._older_spelling()
        with self._serving(app) as port:
            row = terminal_client.get(
                port, "/api/session?harness=codex&sid=abc&latest_prompt=1"
            ).data["session"]
            self.assertEqual("", row["annotation_goal"])
            self.assertTrue(row["annotation_goal_unreadable"])
            self.assertIsNone(row["group"])

    def test_a_reader_saving_elsewhere_first_cannot_evict_an_ambiguous_note(self) -> None:
        app, _ = self._older_spelling()
        path = Path(annotation_locks.store_path(app.config))
        legacy = json.loads(path.read_bytes())["entries"][0]
        notes = [
            {"harness": "pi", "sid": str(i), "revisions": legacy["revisions"]}
            for i in range(app.config.annotation_max_sessions - 1)
        ]
        annotation_file.save(app.config, (), raw=[legacy, *notes])
        result = annotation_store.annotate(app.config, app.state, "pi", "other", goal="Ship")
        self.assertEqual("stored", result)
        self.assertIn(legacy, json.loads(path.read_bytes())["entries"])

    def test_a_reader_waits_for_show_all_to_confirm_one_spelling_after_a_write_or_expiry(
        self,
    ) -> None:
        app, spaced = self._older_spelling()
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            spaced.unlink()
            now = app.clock()
            app.clock = lambda: now + app.config.collect_memo_sec + 1
            for stage in ("expiry", "save", "empty"):
                if stage == "save":
                    body = {"harness": "pi", "sid": "other", "group": "Work"}
                    self.assertTrue(
                        terminal_client.post(port, "/api/annotate", body).data["persisted"]
                    )
                if stage == "empty":
                    plain = next(spaced.parent.glob("rollout-0.jsonl"))
                    hidden = plain.with_suffix(".away")
                    plain.rename(hidden)
                    terminal_client.get(port, "/api/data?all=1")
                    hidden.rename(plain)
                    app.snapshot.clear()
                with self.subTest(stage=stage):
                    row = terminal_client.get(port, "/api/data").data["sessions"][0]
                    self.assertEqual("", row["annotation_goal"])
            row = terminal_client.get(port, "/api/data?all=1").data["sessions"][0]
            self.assertEqual("Legacy", row["annotation_goal"])

    def test_a_reader_waits_for_a_complete_scan_when_one_rollout_cannot_be_read(self) -> None:
        app, spaced = self._older_spelling()
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            spaced.unlink()
            app.snapshot.clear()
            original = store_coverage.mtime

            def incomplete(path: str) -> float | None:
                store_coverage.mark_unread()
                return original(path)

            with mock.patch.object(store_coverage, "mtime", incomplete):
                row = terminal_client.get(port, "/api/data?all=1").data["sessions"][0]
                self.assertEqual("", row["annotation_goal"])
            app.snapshot.clear()
            self.assertEqual(
                "", terminal_client.get(port, "/api/data").data["sessions"][0]["annotation_goal"]
            )

    def test_a_reader_opening_a_cached_session_sees_a_new_conflict(self) -> None:
        app, root = self._legacy_codex_note(("abc",))
        with self._serving(app) as port:
            url = "/api/session?harness=codex&sid=abc"
            self.assertEqual(
                "Legacy", terminal_client.get(port, url).data["session"]["annotation_goal"]
            )
            codex_fixture.CodexUsageTest()._rollout(
                root,
                "rollout-new.jsonl",
                app.clock(),
                [{"type": "session_meta", "payload": {"id": "abc "}}],
            )
            self.assertEqual("", terminal_client.get(port, url).data["session"]["annotation_goal"])

    def test_a_reader_cannot_discard_when_the_first_codex_scan_fails(self) -> None:
        app, _ = self._older_spelling()
        path = Path(annotation_locks.store_path(app.config))
        before = path.read_bytes()
        with (
            self._serving(app) as port,
            mock.patch(
                "compass_runtime.collectors.codex._rollouts", side_effect=OSError("read failed")
            ),
        ):
            reply = terminal_client.post(
                port, "/api/annotate", {"harness": "codex", "sid": "abc", "clear": True}
            )
            self.assertFalse(reply.data["persisted"])
            self.assertEqual(
                annotation_words.CODEX_SCAN_INCOMPLETE, reply.data["reason"]["message"]
            )
            self.assertEqual(before, path.read_bytes())

    def test_a_reader_cannot_discard_while_two_padded_spellings_remain(self) -> None:
        app, root = self._legacy_codex_note(("abc", "abc ", " abc"))
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            next(root.rglob("rollout-0.jsonl")).unlink()
            app.snapshot.clear()
            self.assertEqual([], terminal_client.get(port, "/api/annotations").data["annotations"])
            body = {"harness": "codex", "sid": "abc", "clear": True}
            reply = terminal_client.post(port, "/api/annotate", body)
            self.assertFalse(reply.data["persisted"])
            self.assertEqual(self.COLLISION_ADVICE, reply.data["reason"]["message"])

    def test_a_reader_keeps_a_conflict_if_show_all_misses_a_file_after_the_identity_check(
        self,
    ) -> None:
        app, spaced = self._older_spelling()
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            original = store_coverage.mtime
            seen = 0

            def missed(path: str) -> float | None:
                nonlocal seen
                if Path(path) == spaced:
                    seen += 1
                if Path(path) == spaced and seen > 1:
                    store_coverage.mark_unread()
                    return None
                return original(path)

            app.snapshot.clear()
            with mock.patch.object(store_coverage, "mtime", missed):
                row = terminal_client.get(port, "/api/data?all=1").data["sessions"][0]
                self.assertEqual("", row["annotation_goal"])

    def test_a_reader_cannot_discard_after_a_failed_codex_scan(self) -> None:
        app, _ = self._older_spelling()
        path = Path(annotation_locks.store_path(app.config))
        before = path.read_bytes()
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            app.snapshot.clear()
            with mock.patch(
                "compass_runtime.collectors.codex._rollouts", side_effect=OSError("read failed")
            ):
                history = terminal_client.get(port, "/api/annotations").data
                reply = terminal_client.post(
                    port, "/api/annotate", {"harness": "codex", "sid": "abc", "clear": True}
                )
                self.assertEqual([], history["annotations"])
                self.assertFalse(reply.data["persisted"])
                self.assertEqual(before, path.read_bytes())

    def test_a_reader_cannot_discard_using_a_cached_board_after_a_second_spelling_arrives(
        self,
    ) -> None:
        app, root = self._legacy_codex_note(("abc",))
        path = Path(annotation_locks.store_path(app.config))
        before = path.read_bytes()
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            codex_fixture.CodexUsageTest()._rollout(
                root,
                "rollout-new.jsonl",
                app.clock(),
                [{"type": "session_meta", "payload": {"id": "abc "}}],
            )
            reply = terminal_client.post(
                port, "/api/annotate", {"harness": "codex", "sid": "abc", "clear": True}
            )
            self.assertFalse(reply.data["persisted"])
            self.assertEqual(before, path.read_bytes())
            self.assertEqual(
                "",
                terminal_client.get(port, "/api/data?all=1").data["sessions"][0]["annotation_goal"],
            )

    def test_a_reader_cannot_send_an_ambiguous_note_to_analyze_or_replace_it_by_adoption(
        self,
    ) -> None:
        for adopt in (False, True):
            app, _ = self._older_spelling()
            path = Path(annotation_locks.store_path(app.config))
            before = path.read_bytes()
            reader = ReadingRouteTest()
            reader.press_config = app.config
            fact = dict(
                reader.FACT,
                source_session={"harness": "codex", "sid": "abc"},
                at=app.clock(),
                fact_id="f2",
            )
            with (
                self.subTest(adopt=adopt),
                self._serving(app) as port,
                reader._counting_model(
                    harness="codex", destination="codex-cli", extra_facts=(fact,)
                ) as calls,
            ):
                body = reader._press(harness="codex", sid="abc")
                if adopt:
                    terminal_client.get(port, "/api/data?all=1")
                    body.update(
                        adopt="first-prompt", expected_prompt="Ship", expected_prompt_at=app.clock()
                    )
                else:
                    body.update(expected_revision=1)
                result = terminal_client.post(port, "/api/reading", body)
                reader._settle()
                self.assertFalse(calls)
                self.assertFalse(result.data.get("ok"))
                self.assertEqual(before, path.read_bytes())
                self.assertEqual(
                    "",
                    terminal_client.get(port, "/api/data").data["sessions"][0]["annotation_goal"],
                )

    def test_a_reader_on_an_older_client_can_change_a_group_at_the_current_revision(self) -> None:
        config, state = self._runtime(claude_ids=("abcd1234-new",))
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                config,
                state,
                "claude",
                "abcd1234",
                goal="Ship",
                group="Work",
                expected_resume_id="abcd1234-new",
            ),
        )
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for label, proof in (("First", {}), ("Second", {"expected_resume_id": ""})):
                with self.subTest(proof=proof):
                    body = {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "group": label,
                        "expected_revision": 1,
                        **proof,
                    }
                    reply = terminal_client.post(port, "/api/annotate", body)
                    self.assertEqual(200, reply.status)
                    self.assertEqual("stored", reply.data["outcome"])
                    self.assertTrue(reply.data["persisted"])
                    self.assertEqual(label, reply.data["saved_group"])
                    self.assertEqual(1, reply.data["revision"])
                    entry = annotation_file.find(annotation_file.load(config), "claude", "abcd1234")
                    assert entry is not None
                    self.assertEqual(label, entry["group"])

    def test_a_reader_cannot_group_a_replacement_or_confirm_its_label(self) -> None:
        config, state = self._runtime(claude_ids=("abcd1234-new",))
        self.assertEqual(
            "stored", annotation_store.annotate(config, state, "pi", "other", goal="Mine")
        )
        path = Path(annotation_locks.store_path(config))
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:

            def send(group: str, **proof: str) -> Any:
                body = {"harness": "claude", "sid": "abcd1234", "group": group, **proof}
                reply = terminal_client.post(port, "/api/annotate", body)
                self.assertEqual(200, reply.status)
                return reply.data

            for existing in (False, True):
                if existing:
                    saved = send("Work", expected_resume_id="abcd1234-new")
                    self.assertEqual(("stored", "Work"), (saved["outcome"], saved["saved_group"]))
                before = path.read_bytes()
                for proof in ({"expected_resume_id": "abcd1234-old"}, {}):
                    for group in ("Work", ""):
                        with self.subTest(existing=existing, proof=proof, group=group):
                            answer = send(group, **proof)
                            self.assertEqual("refused", answer["outcome"])
                            self.assertFalse(answer["persisted"])
                            self.assertIsNone(answer["saved_group"])
                            self.assertEqual("unmatchable_session", answer["reason"]["code"])
                            self.assertEqual(before, path.read_bytes())
                            self.assertIn("group", answer["reason"]["message"])
                            self.assertIn("Select the session again", answer["reason"]["message"])
                            self.assertNotIn("goal", answer["reason"]["message"])

    def test_a_reader_cannot_share_or_clear_a_note_through_a_lossy_codex_id(self) -> None:
        config, state = self._runtime()
        path = Path(annotation_locks.store_path(config))
        stem = "token=1234567 " + "a" * 47
        unsafe = ("mine ", "token=1234567", "token=7654321", stem + " x", stem + " y")
        for run in range(2):
            state = build_runtime_state(config, started=time.time())
            with self._serving(cli.build_application(config, state, clock=time.time)) as port:

                def send(sid: str, **change: Any) -> Any:
                    body = {"harness": "codex", "sid": sid, **change}
                    reply = terminal_client.post(port, "/api/annotate", body)
                    self.assertEqual(200, reply.status)
                    return reply.data

                if not run:
                    self.assertEqual("stored", send("mine", goal="Mine", group="Work")["outcome"])
                before = path.read_bytes()
                for sid in unsafe:
                    for edit in ({"goal": "Other"}, {"group": "Other"}, {"clear": True}):
                        with self.subTest(run=run, sid=sid, edit=edit):
                            reply = send(sid, **edit)
                            self.assertEqual("refused", reply["outcome"])
                            self.assertEqual("unmatchable_session", reply["reason"]["code"])
                            self.assertFalse(reply["persisted"])
                            self.assertIsNone(reply["revision"])
                            self.assertEqual(before, path.read_bytes())
                history = terminal_client.get(port, "/api/annotations").data["annotations"]
                self.assertEqual([("mine", "Mine")], [(r["sid"], r["goal"]) for r in history])

    def test_a_reader_keeps_their_group_when_masking_would_clip_a_suffix(self) -> None:
        config, state = self._runtime()
        key = {"harness": "pi", "sid": "mine"}
        path = Path(annotation_locks.store_path(config))
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            saved = terminal_client.post(port, "/api/annotate", {**key, "group": "Prior"})
            self.assertEqual("Prior", saved.data["saved_group"])
            before = path.read_bytes()
            label = "x" * 23 + " token=1234567 y"
            reply = terminal_client.post(port, "/api/annotate", {**key, "group": label})
            self.assertEqual(400, reply.status)
            self.assertNotIn("saved_group", reply.data or {})
            self.assertEqual(before, path.read_bytes())

    def test_a_reader_can_reload_every_group_the_save_accepts_after_masking(self) -> None:
        config, state = self._runtime()
        key = {"harness": "pi", "sid": "mine"}
        path = Path(annotation_locks.store_path(config))
        for run, outcome in enumerate(("stored", "unchanged")):
            state = build_runtime_state(config, started=time.time())
            with self._serving(cli.build_application(config, state, clock=time.time)) as port:
                for size in (37, 38, 39):
                    with self.subTest(run=run, size=size):
                        label = "x" * (size - 14) + " token=1234567"
                        body = {**key, "sid": str(size), "group": label}
                        before = path.read_bytes() if path.exists() else None
                        reply = terminal_client.post(port, "/api/annotate", body)
                        if size == 39:
                            self.assertEqual(400, reply.status)
                            self.assertEqual(before, path.read_bytes())
                        else:
                            self.assertEqual(200, reply.status)
                            self.assertEqual(outcome, reply.data["outcome"])
                            self.assertTrue(reply.data["persisted"])
                            self.assertEqual(size + 2, len(reply.data["saved_group"]))
                            entry = annotation_file.find(
                                annotation_file.load(config), "pi", str(size)
                            )
                            assert entry is not None
                            self.assertEqual(reply.data["saved_group"], entry["group"])

    def test_a_reader_can_clear_an_absent_group_only_on_a_unique_claude_session(self) -> None:
        config, state = self._runtime(
            claude_ids=("abcd1234-first", "abcd1234-second", "12345678-only")
        )
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            for sid, outcome in (("abcd1234", "refused"), ("12345678", "unchanged")):
                body = {
                    "harness": "claude",
                    "sid": sid,
                    "group": "",
                    "expected_resume_id": sid + ("-only" if sid == "12345678" else "-first"),
                }
                reply = terminal_client.post(port, "/api/annotate", body)
                self.assertEqual(200, reply.status)
                self.assertEqual(outcome, reply.data["outcome"])
                self.assertIs(reply.data["persisted"], outcome == "unchanged")
                if outcome == "refused":
                    self.assertEqual("unmatchable_session", reply.data["reason"]["code"])
                else:
                    self.assertIsNone(reply.data["reason"])
                self.assertIsNone(reply.data["saved_revision"])
                self.assertIsNone(reply.data["saved_group"])
                self.assertEqual((), annotation_file.active(config, state))
                self.assertFalse(Path(annotation_locks.store_path(config)).exists())

    def test_a_reader_gets_a_group_label_only_when_the_group_persists(self) -> None:
        config, state = self._runtime(claude_ids=("abcd1234-first", "abcd1234-second"))
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:

            def send(**changes: Any) -> Any:
                body = {"harness": "pi", "sid": "session", **changes}
                reply = terminal_client.post(port, "/api/annotate", body)
                self.assertEqual(200, reply.status)
                return reply.data

            for outcome in ("stored", "unchanged"):
                result = send(group="  Work  ")
                self.assertEqual(outcome, result["outcome"])
                self.assertTrue(result["persisted"])
                self.assertEqual("Work", result["saved_group"])
                self.assertIsNone(result["saved_revision"])
            goal = send(goal="Mine")
            self.assertNotIn("saved_group", goal)
            self.assertEqual(1, goal["saved_revision"])
            collision = send(harness="claude", sid="abcd1234", group="New")
            self.assertEqual("unmatchable_session", collision["reason"]["code"])
            stale = send(goal="Other", expected_revision=0, group="New")
            with mock.patch.object(annotation_file, "save", return_value=False):
                failed = send(group="New")
            for result, outcome in (
                (collision, "refused"),
                (stale, "refused"),
                (failed, "unwritable"),
            ):
                with self.subTest(outcome=outcome):
                    self.assertEqual(outcome, result["outcome"])
                    self.assertFalse(result["persisted"])
                    self.assertIsNone(result["saved_revision"])
                    self.assertIsNone(result["saved_group"])
            cleared = send(group="")
            self.assertEqual("stored", cleared["outcome"])
            self.assertTrue(cleared["persisted"])
            self.assertIsNone(cleared["saved_group"])

    def _legacy_codex_note(self, ids: tuple[str, ...], *, note_sid: str = "abc") -> Any:
        config, state = self._runtime()
        root = Path(config.state_home) / "rollouts"
        config = dataclasses.replace(
            config, store_roots={**config.store_roots, "codex.sessions": (str(root),)}
        )
        now = time.time()
        for index, sid in enumerate(ids):
            codex_fixture.CodexUsageTest()._rollout(
                root,
                f"rollout-{index}.jsonl",
                now,
                [{"type": "session_meta", "payload": {"id": sid, "cwd": str(root)}}],
            )
        legacy = {
            "harness": "codex",
            "sid": note_sid,
            "legacy_field": "preserve",
            "group": "Work",
            "revisions": [{"n": 1, "at": now, "goal": "Legacy", "lines": []}],
        }
        self.assertTrue(annotation_file.save(config, (), raw=[legacy]))
        return cli.build_application(config, state, clock=lambda: now), root

    def test_a_reader_cannot_clear_a_rejected_discard_with_a_stale_revision(self) -> None:
        config, state = self._runtime()
        target = {"harness": "pi", "sid": "bad"}
        record = dict(target, discarded=10**400, discarded_revision=7, revisions=[])
        self.assertTrue(annotation_file.save(config, (), raw=[record]))
        path = Path(annotation_locks.store_path(config))
        before = path.read_bytes()
        with self._serving(cli.build_application(config, state)) as port:
            save = dict(target, goal="New", expected_revision=0)
            terminal_client.post(port, "/api/annotate", save)
            clear = dict(target, clear=True, expected_revision=1)
            result = terminal_client.post(port, "/api/annotate", clear).data
            self.assertIsNone(result["removed"])
            self.assertFalse(result["persisted"])
            self.assertEqual(before, path.read_bytes())

    def test_a_reader_saving_a_first_codex_note_skips_show_all(self) -> None:
        app, _ = self._legacy_codex_note(("abc", "other"))
        with (
            self._serving(app) as port,
            mock.patch.object(app, "collect", wraps=app.collect) as collect,
        ):
            body = {"harness": "codex", "sid": "other", "group": "Team"}
            reply = terminal_client.post(port, "/api/annotate", body)
            self.assertTrue(reply.data["persisted"])
            self.assertFalse(any(call.kwargs.get("show_all") for call in collect.call_args_list))

    def test_a_reader_with_only_pi_notes_skips_show_all_even_with_two_codex_spellings(self) -> None:
        app, _ = self._legacy_codex_note(("abc", "abc "))
        self.assertTrue(annotation_file.save(app.config, ()))
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data")
            body = {"harness": "pi", "sid": "abc", "goal": "Pi"}
            self.assertTrue(terminal_client.post(port, "/api/annotate", body).data["persisted"])
            with mock.patch.object(app, "collect", wraps=app.collect) as collect:
                history = terminal_client.get(port, "/api/annotations")
                self.assertEqual(["pi"], [r["harness"] for r in history.data["annotations"]])
                collect.assert_not_called()

    def test_a_reader_checking_history_and_editing_a_note_reuses_show_all(self) -> None:
        app, _ = self._legacy_codex_note(("abc",))
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            with mock.patch.object(app, "collect", wraps=app.collect) as collect:
                history = terminal_client.get(port, "/api/annotations")
                self.assertEqual(["abc"], [r["sid"] for r in history.data["annotations"]])
                body = {"harness": "codex", "sid": "abc", "group": "Team"}
                self.assertTrue(terminal_client.post(port, "/api/annotate", body).data["persisted"])
                collect.assert_not_called()

    def test_a_reader_grouping_a_session_at_the_note_limit_is_told_it_cannot_fit(self) -> None:
        app, _ = self._legacy_codex_note(("abc", "abc ", "new"))
        path = Path(annotation_locks.store_path(app.config))
        legacy = json.loads(path.read_bytes())["entries"][0]
        limit = app.config.annotation_max_sessions
        notes = [
            {"harness": "pi", "sid": str(i), "revisions": legacy["revisions"]}
            for i in range(limit - 1)
        ]
        self.assertTrue(annotation_file.save(app.config, (), raw=[legacy, *notes]))
        before = path.read_bytes()
        with self._serving(app) as port:
            terminal_client.get(port, "/api/data?all=1")
            target = {"harness": "codex", "sid": "new"}
            group = terminal_client.post(port, "/api/annotate", dict(target, group="Team"))
            self.assertEqual("unwritable", group.data["outcome"])
            self.assertFalse(group.data["persisted"])
            self.assertIsNone(group.data["saved_group"])
            self.assertEqual(before, path.read_bytes())
            goal = terminal_client.post(port, "/api/annotate", dict(target, goal="New"))
            self.assertTrue(goal.data["persisted"])
            rows = json.loads(path.read_bytes())["entries"]
            self.assertEqual(limit, len(rows))
            self.assertIn(legacy, rows)
            self.assertIn("new", [row["sid"] for row in rows])

    COLLISION_ADVICE = (
        "Two Codex sessions have IDs that differ only by surrounding spaces. "
        "Open Show all again when only one spelling remains."
    )

    def test_a_reader_sees_no_legacy_codex_note_until_one_spelling_remains(self) -> None:
        for ids in (("abc", "abc "), (" abc", "abc")):
            app, root = self._legacy_codex_note(ids)
            with self.subTest(ids=ids), self._serving(app) as port:
                history = terminal_client.get(port, "/api/annotations")
                self.assertEqual([], history.data["annotations"])
                self.assertEqual((), annotation_file.fresh(app.config, app.state).entries)
                board = terminal_client.get(port, "/api/data").data["sessions"]
                self.assertCountEqual(ids, [row["sid"] for row in board])
                for row in board:
                    url = "/api/session?harness=codex&sid=" + row["sid"].replace(" ", "%20")
                    for view in (row, terminal_client.get(port, url).data["session"]):
                        self.assertEqual("", view["annotation_goal"])
                        self.assertIsNone(view["group"])
                        self.assertIsNone(view["annotation_revision"])
                        self.assertTrue(view["annotation_goal_unreadable"])
                        self.assertEqual(self.COLLISION_ADVICE, view["annotation_binding_why"])
                other = {"harness": "codex", "sid": "abcd", "goal": "Other"}
                self.assertTrue(
                    terminal_client.post(port, "/api/annotate", other).data["persisted"]
                )
                history = terminal_client.get(port, "/api/annotations")
                self.assertEqual(["abcd"], [r["sid"] for r in history.data["annotations"]])
                self.assertIn(
                    b"legacy_field", Path(annotation_locks.store_path(app.config)).read_bytes()
                )
                next(root.rglob(f"rollout-{1 - ids.index('abc')}.jsonl")).unlink()
                app.snapshot.clear()
                (hidden,) = terminal_client.get(port, "/api/data").data["sessions"]
                self.assertEqual("", hidden["annotation_goal"])
                (plain,) = terminal_client.get(port, "/api/data?all=1").data["sessions"]
                self.assertEqual(("Legacy", "Work"), (plain["annotation_goal"], plain["group"]))

                history = terminal_client.get(port, "/api/annotations").data["annotations"]
                self.assertCountEqual(["abc", "abcd"], [row["sid"] for row in history])
                change = {"harness": "codex", "sid": "abc", "group": "Team"}
                reply = terminal_client.post(port, "/api/annotate", change)
                self.assertEqual("stored", reply.data["outcome"])
                self.assertEqual("Team", reply.data["saved_group"])
                entry = annotation_file.find(annotation_file.load(app.config), "codex", "abc")
                self.assertEqual("Team", entry and entry.get("group"))

    def test_a_reader_opening_history_or_clearing_first_is_protected_from_an_older_spelling(
        self,
    ) -> None:
        for action in ("history", "clear"):
            app, root = self._legacy_codex_note(("abc", "abc "))
            old = app.clock() - (app.config.window_hours + 1) * 3600
            spaced = next(root.rglob("rollout-1.jsonl"))
            os.utime(spaced, (old, old))
            with (
                self.subTest(action=action),
                self._serving(app) as port,
                mock.patch.object(
                    app.state.streams, "publish", wraps=app.state.streams.publish
                ) as published,
            ):
                if action == "history":
                    self.assertEqual(
                        [], terminal_client.get(port, "/api/annotations").data["annotations"]
                    )
                else:
                    body = {"harness": " codex ", "sid": "abc", "clear": True}
                    reply = terminal_client.post(port, "/api/annotate", body).data
                    self.assertFalse(reply["persisted"])
                    self.assertEqual(self.COLLISION_ADVICE, reply["reason"]["message"])
                published.assert_not_called()
                spaced.unlink()
                app.snapshot.clear()
                history = terminal_client.get(port, "/api/annotations").data["annotations"]
                self.assertEqual(["abc"], [row["sid"] for row in history])

    def test_a_reader_sees_a_pi_note_and_can_group_it_during_a_codex_collision(self) -> None:
        app, _ = self._legacy_codex_note(("abc", "abc "))
        app.harnesses = (
            *[spec for spec in app.harnesses if spec.key != "pi"],
            ReadingRouteTest._one_session_harness(sid="abc"),
        )
        path = Path(annotation_locks.store_path(app.config))
        legacy = json.loads(path.read_bytes())["entries"][0]
        pi = dict(legacy, harness="pi", group="Before")
        self.assertTrue(annotation_file.save(app.config, (), raw=[legacy, pi]))
        with self._serving(app) as port:
            board = terminal_client.get(port, "/api/data").data["sessions"]
            row = next(row for row in board if row["harness"] == "pi")
            self.assertEqual("Before", row["group"])
            self.assertFalse(row["annotation_goal_unreadable"])
            edit = {"harness": "pi", "sid": "abc", "group": "After"}
            self.assertEqual(
                "stored", terminal_client.post(port, "/api/annotate", edit).data["outcome"]
            )
            history = terminal_client.get(port, "/api/annotations").data["annotations"]
            self.assertEqual([("pi", "abc")], [(r["harness"], r["sid"]) for r in history])
            self.assertIn(legacy, json.loads(path.read_bytes())["entries"])

    def test_a_reader_needs_both_codex_spellings_for_a_note_to_be_withheld(self) -> None:
        for sid in ("abc ", "abc"):
            app, _ = self._legacy_codex_note((sid,))
            app.harnesses = (
                *[spec for spec in app.harnesses if spec.key != "pi"],
                ReadingRouteTest._one_session_harness(sid="abc " if sid == "abc" else "abc"),
            )
            with self.subTest(sid=sid), self._serving(app) as port:
                rows = terminal_client.get(port, "/api/data").data["sessions"]
                self.assertCountEqual(["pi", "codex"], [row["harness"] for row in rows])
                history = terminal_client.get(port, "/api/annotations").data["annotations"]
                self.assertEqual(["abc"], [row["sid"] for row in history])

    def test_a_reader_switching_back_from_show_all_sees_the_resolved_note(self) -> None:
        app, root = self._legacy_codex_note(("abc", "abc "))
        now = app.clock()
        step = app.config.collect_memo_sec * 0.75
        with self._serving(app) as port:

            def goal(query: str) -> str:
                rows = terminal_client.get(port, "/api/data" + query).data["sessions"]
                return str(next(row for row in rows if row["sid"] == "abc")["annotation_goal"])

            self.assertEqual("", goal("?all=1"))
            app.clock = lambda: now + step
            self.assertEqual("", goal(""))
            next(root.rglob("rollout-1.jsonl")).unlink()
            app.clock = lambda: now + 2 * step
            self.assertEqual("Legacy", goal("?all=1"))
            self.assertEqual("Legacy", goal(""))

    def test_a_reader_switching_views_cannot_clear_a_legacy_codex_note_seen_in_show_all(
        self,
    ) -> None:
        app, root = self._legacy_codex_note(("abc", "abc "))
        old = app.clock() - (app.config.window_hours + 1) * 3600
        os.utime(next(root.rglob("rollout-1.jsonl")), (old, old))
        with self._serving(app) as port:
            for query in ("", "?all=1", "", "?all=1"):
                rows = terminal_client.get(port, "/api/data" + query).data["sessions"]
                plain = next(row for row in rows if row["sid"] == "abc")
                self.assertEqual("", plain["annotation_goal"])
            body = {"harness": "codex", "sid": "abc", "clear": True}
            self.assertEqual(
                "refused", terminal_client.post(port, "/api/annotate", body).data["outcome"]
            )

    def test_a_reader_cannot_change_a_legacy_codex_note_from_either_spelling(self) -> None:
        ids = ("abc", "abc ")
        app, _ = self._legacy_codex_note(ids)
        path = Path(annotation_locks.store_path(app.config))
        before = path.read_bytes()
        with self._serving(app) as port:
            with mock.patch.object(
                annotation_discard, "clear", wraps=annotation_discard.clear
            ) as clear:
                body = {"harness": "codex", "sid": "abc", "clear": True}
                reply = terminal_client.post(port, "/api/annotate", body)
                self.assertEqual("refused", reply.data["outcome"])
                clear.assert_not_called()
            for sid in ids:
                for change in (
                    {"clear": True},
                    {"group": "Work"},
                    {"goal": "New"},
                    {"lines": ["Done"]},
                ):
                    body = {"harness": "codex", "sid": sid, **change}
                    reply = terminal_client.post(port, "/api/annotate", body)
                    self.assertEqual(200, reply.status)
                    self.assertEqual("refused", reply.data["outcome"])
                    self.assertFalse(reply.data["persisted"])
                    self.assertEqual("unmatchable_session", reply.data["reason"]["code"])
                    self.assertEqual(self.COLLISION_ADVICE, reply.data["reason"]["message"])
                    if "group" in change:
                        self.assertIsNone(reply.data["saved_group"])
                    self.assertEqual(before, path.read_bytes())
            reason: dict[str, str | int] = {}
            self.assertEqual(
                "refused",
                annotation_discard.clear(app.config, app.state, "codex", "abc", reason=reason),
            )
            self.assertEqual(self.COLLISION_ADVICE, reason["message"])
            self.assertEqual(before, path.read_bytes())

    def test_a_reader_retrying_an_expanded_codex_key_cannot_evict_another_goal(self) -> None:
        config, state = self._runtime(claude_ids=("12345678-full",))
        root = Path(config.state_home) / "rollouts"
        config = dataclasses.replace(
            config,
            annotation_read_cap_bytes=2000,
            store_roots={**config.store_roots, "codex.sessions": (str(root),)},
        )
        now = time.time()
        stem = "token=1234567 " + "a" * 47
        ids = (stem + "1", "x" * 46 + " password=abcdefg", stem + " ", stem + " x", stem + " y")
        for index, sid in enumerate(ids):
            codex_fixture.CodexUsageTest()._rollout(
                root,
                f"rollout-{index}.jsonl",
                now,
                [{"type": "session_meta", "payload": {"id": sid, "cwd": str(root)}}],
            )
        with self._serving(cli.build_application(config, state, clock=lambda: now)) as port:
            self.assertEqual(
                "stored",
                annotation_store.annotate(config, state, "claude", "12345678", goal="Mine"),
            )
            path = Path(annotation_locks.store_path(config))
            before = path.read_bytes()
            for sid in ids:
                with self.subTest(length=len(sid)):
                    for attempt in range(10):
                        body = {"harness": "codex", "sid": sid, "goal": f"Retry {attempt}"}
                        reply = terminal_client.post(port, "/api/annotate", body).data
                        self.assertEqual("refused", reply["outcome"])
                        self.assertIs(False, reply["persisted"])
                        self.assertEqual("unmatchable_session", reply["reason"]["code"])
                    rows = terminal_client.get(port, "/api/data").data["sessions"]
                    row = next(row for row in rows if row["sid"] == sid)
                    self.assertTrue(row["annotation_goal_unreadable"])
                    self.assertIn("Keep a copy", row["annotation_binding_why"])
                    self.assertEqual(before, path.read_bytes())

    def test_a_reader_can_only_see_and_change_the_short_codex_goal_alone_or_among_neighbours(
        self,
    ) -> None:
        ids = tuple("a" * size for size in (63, 64, 65, 70))
        now = time.time()
        for visible in [(sid,) for sid in ids] + [ids]:
            with self.subTest(lengths=[len(sid) for sid in visible]):
                config, state = self._runtime()
                root = Path(config.state_home) / "rollouts"
                config = dataclasses.replace(
                    config, store_roots={**config.store_roots, "codex.sessions": (str(root),)}
                )
                for sid in visible:
                    codex_fixture.CodexUsageTest()._rollout(
                        root,
                        f"rollout-{sid}.jsonl",
                        now,
                        [{"type": "session_meta", "payload": {"id": sid, "cwd": str(root)}}],
                    )
                legacy = {
                    "harness": "codex",
                    "sid": ids[1],
                    "revisions": [{"n": 1, "at": now, "goal": "Other goal", "lines": []}],
                }
                self.assertTrue(annotation_file.save(config, (), raw=[legacy]))
                app = cli.build_application(config, state, clock=lambda: now)
                with self._serving(app) as port:
                    if ids[0] in visible:
                        self._check_codex_save(port, ids[0])
                    board = terminal_client.get(port, "/api/data").data
                    rows = {row["sid"]: row for row in board["sessions"]}
                    self.assertCountEqual(visible, rows)
                    for sid in visible:
                        detail = terminal_client.get(port, "/api/session?harness=codex&sid=" + sid)
                        self.assertEqual(200, detail.status)
                        for row in (rows[sid], detail.data["session"]):
                            self.assertEqual(sid, row["sid"])
                            self.assertEqual(
                                "Mine" if sid == ids[0] else "", row["annotation_goal"]
                            )
                            self.assertEqual(sid != ids[0], row["annotation_goal_unreadable"])
                            if sid != ids[0]:
                                self.assertEqual("", row["annotation_goal_why"])
                                self.assertEqual("", row["annotation_lines_why"])
                                self.assertIsNone(row["annotation_revision"])
                                self.assertIn("Keep a copy", row["annotation_binding_why"])
                    history = terminal_client.get(port, "/api/annotations").data["annotations"]
                    self.assertEqual(
                        [sid for sid in visible if sid == ids[0]], [r["sid"] for r in history]
                    )
                    for sid in visible:
                        if sid != ids[0]:
                            self._check_codex_save(port, sid)
                    stored = json.loads(Path(annotation_locks.store_path(config)).read_bytes())
                    self.assertIn(legacy, stored["entries"])

    def _check_codex_save(self, port: int, sid: str) -> None:
        key = {"harness": "codex", "sid": sid}
        reply = terminal_client.post(port, "/api/annotate", {**key, "goal": "Mine"})
        self.assertEqual(200, reply.status)
        if len(sid) == 63:
            self.assertTrue(reply.data["persisted"])
            self.assertEqual(1, reply.data["saved_revision"])
            return
        for answer in (
            reply.data,
            terminal_client.post(port, "/api/annotate", {**key, "clear": True}).data,
            terminal_client.post(
                port, "/api/annotate", {**key, "harness": " codex ", "group": "New"}
            ).data,
        ):
            self.assertEqual("refused", answer["outcome"])
            self.assertFalse(answer["persisted"])
            self.assertIsNone(answer["revision"])
            self.assertIsNone(answer["saved_revision"])
            self.assertEqual("unmatchable_session", answer["reason"]["code"])
            self.assertIn("Keep a copy", answer["reason"]["message"])

    def test_settling_a_later_direction_is_a_third_arm_on_this_route(self) -> None:
        """DRC-4508's baseline-conflict block writes its answer here.

        A third arm rather than a route of its own: the subject is the same
        session's annotation and the reply shape is the same, so the POST
        inventory's width is unchanged.
        """
        config, state = self._runtime(claude_ids=("abcd1234-full",))
        application = cli.build_application(config, state, clock=time.time)
        with self._serving(application) as port:
            typed, _ = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "goal": "Ship the cockpit",
                        "expected_resume_id": "abcd1234-full",
                    }
                ).encode(),
            )
            settled, body = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "settle_through": 1.0,
                        "expected_revision": 1,
                        "reviewed": [["m", 1.0]],
                    }
                ).encode(),
            )

        self.assertEqual((200, 200), (typed, settled))
        self.assertIs(True, json.loads(body)["persisted"])
        entry = annotation_file.find(annotation_file.load(config), "claude", "abcd1234")
        assert entry is not None
        mark = entry.get("settled")
        assert mark is not None
        self.assertEqual(1.0, mark["through"])
        self.assertEqual(1, mark["revision"])

    def test_settling_a_session_nobody_annotated_answers_persisted_false(self) -> None:
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=time.time)
        with self._serving(application) as port:
            status, body = self._post(
                port,
                json.dumps(
                    {"harness": "claude", "sid": "abcd1234", "settle_through": 1.0}
                ).encode(),
            )

        self.assertEqual(200, status)
        # There is no baseline to answer about, so nothing is written and the
        # reply says so rather than minting an empty annotation to hang a mark on.
        self.assertIs(False, json.loads(body)["persisted"])
        self.assertEqual((), annotation_file.load(config))

    def test_an_unwritable_store_answers_ok_with_persisted_false(self) -> None:
        """DRC-4533: the reply the page's `unpersisted` cue is written against.

        Both existing assertions on this key are `True`. The endpoint answers
        `persisted` honestly and the page treats a false as "held for this run
        and about to go", so the false arm is the one carrying a promise to a
        reader, and it was the untested one.
        """
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        # The server keeps a usable state_dir; only the annotation store's home
        # is a file, so `save()`'s makedirs fails while everything else serves.
        blocked = Path(home) / "annotation-home"
        blocked.write_text("not a directory", encoding="utf-8")
        config, state = make_runtime(
            claude_ids=("abcd1234-full",), state_home=str(blocked), state_dir=Path(home)
        )
        application = cli.build_application(config, state, clock=time.time)
        with self._serving(application) as port:
            status, body = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "goal": "Ship the cockpit",
                        "expected_resume_id": "abcd1234-full",
                    }
                ).encode(),
            )

        self.assertEqual(200, status)
        answer = json.loads(body)
        # `ok` is not a claim the write landed, and the page reads them apart.
        self.assertIs(True, answer["ok"])
        self.assertIs(False, answer["persisted"])
        # The revision is still minted and served, because this process holds it.
        self.assertEqual(1, answer["revision"])
        # And nothing reached disk, which is what makes the cue's wording true.
        self.assertEqual((), annotation_file.load(config))

    def test_the_reply_names_the_outcome_beside_persisted(self) -> None:
        """DRC-4543: `persisted` is one bit and the page has four sentences.

        `persisted` keeps its meaning (true whenever the words are on disk,
        which an unchanged save's are), and `outcome` says which branch the
        store took, so the page can tell a refusal from a failed write and a
        minted revision from a repeat of the last one.
        """
        config, state = self._runtime(claude_ids=("abcd1234-full",))
        application = cli.build_application(config, state, clock=time.time)
        with self._serving(application) as port:
            _, stored = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "goal": "Ship the cockpit",
                        "expected_resume_id": "abcd1234-full",
                    }
                ).encode(),
            )
            _, unchanged = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "goal": "Ship the cockpit",
                        "expected_resume_id": "abcd1234-full",
                    }
                ).encode(),
            )
            _, refused = self._post(
                port,
                json.dumps({"harness": "claude", "sid": "nobody", "settle_through": 1.0}).encode(),
            )

        blocked = Path(tempfile.mkdtemp()) / "annotation-home"
        self.addCleanup(shutil.rmtree, blocked.parent, True)
        blocked.write_text("not a directory", encoding="utf-8")
        config, state = make_runtime(
            claude_ids=("abcd1234-full",), state_home=str(blocked), state_dir=blocked.parent
        )
        application = cli.build_application(config, state, clock=time.time)
        with self._serving(application) as port:
            _, unwritable = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "goal": "Ship the cockpit",
                        "expected_resume_id": "abcd1234-full",
                    }
                ).encode(),
            )

        answers = {
            name: json.loads(body)
            for name, body in (
                ("stored", stored),
                ("unchanged", unchanged),
                ("refused", refused),
                ("unwritable", unwritable),
            )
        }
        self.assertEqual(
            {
                "stored": (True, "stored"),
                "unchanged": (True, "unchanged"),
                "refused": (False, "refused"),
                "unwritable": (False, "unwritable"),
            },
            {name: (a["persisted"], a.get("outcome")) for name, a in answers.items()},
        )
        # The unchanged save minted nothing, and the reply itself says so.
        self.assertEqual(1, answers["stored"]["revision_count"])
        self.assertEqual(1, answers["unchanged"]["revision_count"])
        for change in ({"clear": True}, {"group": "Review"}, {"settle_through": time.time()}):
            with self.subTest(change=change):
                config, state = self._runtime(claude_ids=("abcd1234-full",))
                self.assertEqual(
                    "stored",
                    annotation_store.annotate(config, state, "claude", "abcd1234", goal="Original"),
                )
                path = Path(annotation_locks.store_path(config))
                before = path.read_bytes()
                original = (
                    Path(config.store_roots["claude.projects"][0]) / "fixture/abcd1234-full.jsonl"
                )

                def replace_after_read(
                    cfg: Any, original: Path = original, read: Any = annotation_file._read_store
                ) -> Any:
                    store = read(cfg)
                    if original.exists():
                        original.rename(original.with_name("abcd1234-new.jsonl"))
                    return store

                with (
                    self._serving(cli.build_application(config, state, clock=time.time)) as port,
                    mock.patch.object(
                        annotation_file, "_read_store", side_effect=replace_after_read
                    ),
                ):
                    reply = terminal_client.post(
                        port, "/api/annotate", {"harness": "claude", "sid": "abcd1234", **change}
                    ).data
                    self.assertFalse(reply["persisted"])
                    self.assertEqual(
                        {
                            "code": "unmatchable_session",
                            "message": (
                                annotation_words.CLAUDE_GROUP_UNPROVEN
                                if "group" in change
                                else annotation_words.CLAUDE_DISCARD_UNPROVEN
                                if "clear" in change
                                else annotation_words.CLAUDE_ID_UNPROVEN
                            ),
                        },
                        reply["reason"],
                    )
                    self.assertEqual(before, path.read_bytes())

    def test_a_typed_goal_reaches_the_store_and_drops_the_published_body(self) -> None:
        config, state = self._runtime(claude_ids=("abcd1234-full",))
        application = cli.build_application(config, state, clock=time.time)
        with self._serving(application) as port:
            # Warm the published body: without `snapshot.clear()` in the handler
            # this is the response the next GET would reuse.
            first = self._get_data(port)
            status, body = self._post(
                port,
                json.dumps(
                    {
                        "harness": "claude",
                        "sid": "abcd1234",
                        "goal": "Ship the cockpit",
                        "expected_resume_id": "abcd1234-full",
                    }
                ).encode(),
            )
        self.assertEqual((200, 200), (first, status))
        answer = json.loads(body)
        self.assertIs(True, answer["persisted"])
        self.assertEqual(1, answer["revision"])
        entry = annotation_file.find(annotation_file.load(config), "claude", "abcd1234")
        assert entry is not None
        self.assertEqual("Ship the cockpit", entry["revisions"][-1]["goal"])
        self.assertIsNone(
            state.snapshot.current((config.window_hours, False)),
            "the published body survived the save and would be served again",
        )

    def test_a_field_that_is_not_a_string_is_refused_rather_than_stringified(self) -> None:
        """`safe_text` would publish a dict's repr. 400 rather than a quiet 200.

        The same hazard `/api/ask` type-checks for, and the reason it checks
        before redacting rather than after.
        """
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _ = self._post(
                port,
                json.dumps(
                    {"harness": "claude", "sid": "s", "goal": {"k": "AKIAQQQQQQQQQQQQQQQQ"}}
                ).encode(),
            )
        self.assertEqual(400, status)
        self.assertEqual((), annotation_file.load(config))

    def test_a_non_string_identity_is_refused_too(self) -> None:
        """`harness` and `sid` reach `safe_text` by the same path the text does.

        An earlier version checked only the two text fields, which let a dict
        harness land a store entry keyed on its Python repr.
        """
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _ = self._post(
                port, json.dumps({"harness": {"k": "v"}, "sid": ["a"], "goal": "x"}).encode()
            )
        self.assertEqual(400, status)
        self.assertEqual((), annotation_file.load(config))

    def test_clearing_removes_what_was_typed(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "goal": "G"}).encode())
            status, body = self._post(
                port, json.dumps({"harness": "pi", "sid": "s", "clear": True}).encode()
            )
        self.assertEqual(200, status)
        self.assertIsNone(json.loads(body)["revision"])
        # What was typed is gone; what stands in its place is a record with no
        # revisions and no text (DRC-4565).
        stored = annotation_file.load(config)
        self.assertEqual(1, len(stored))
        self.assertEqual((), stored[0]["revisions"])
        self.assertNotIn("G", json.dumps(stored[0]))

    def test_the_reply_says_a_discard_landed_only_where_one_did(self) -> None:
        """DRC-4565. Discarding nothing answered exactly like discarding words.

        Measured on the walk: a clear against a session that never existed and
        a clear against one holding two revisions came back byte-identical.
        The reply now carries the record's own moment, which is None where no
        record was made, so the wire says which of the two happened.
        """
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "goal": "G"}).encode())
            _s, real = self._post(
                port, json.dumps({"harness": "pi", "sid": "s", "clear": True}).encode()
            )
            _s2, empty = self._post(
                port, json.dumps({"harness": "pi", "sid": "never", "clear": True}).encode()
            )

        landed, nothing = json.loads(real), json.loads(empty)
        self.assertNotEqual(nothing, landed)
        self.assertIsNotNone(landed["discarded"])
        self.assertIsNone(nothing["discarded"])

    def test_a_save_over_a_discard_reports_the_entry_live_and_the_record_gone(self) -> None:
        """The reborn entry does not describe itself as the first thing ever
        typed here: two revisions went, so the next is 3."""
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "goal": "one"}).encode())
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "goal": "two"}).encode())
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "clear": True}).encode())
            _status, body = self._post(
                port, json.dumps({"harness": "pi", "sid": "s", "goal": "three"}).encode()
            )

        answer = json.loads(body)
        self.assertEqual(annotation_words.OUTCOME_STORED, answer["outcome"])
        self.assertEqual(3, answer["revision"])
        self.assertEqual(1, answer["revision_count"])
        self.assertIsNone(answer["discarded"])

    def test_clearing_withdraws_what_was_raised_against_the_cleared_words(self) -> None:
        """DRC-4514. `SECURITY.md` says a clear takes the words off this route.

        `annotation_discard.clear` deletes every revision and reaches no other store,
        and `/api/annotations` began serving the departure store on the same
        branch, so the invariant went false: measured end to end, a goal cleared
        and replaced served the withdrawn clause verbatim under a model's
        sentence about it. The ROW survives, because it is what bounds the
        lane's spend, and only its quotations go.
        """
        config, state = self._runtime()
        self._record_quotation(config, "pi", "s")
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            self._post(
                port,
                json.dumps(
                    {
                        "harness": "pi",
                        "sid": "s",
                        "goal": "never touch production credentials in this run",
                    }
                ).encode(),
            )
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "clear": True}).encode())
            self._post(
                port,
                json.dumps({"harness": "pi", "sid": "s", "goal": "ship the cockpit"}).encode(),
            )
            status, body = self._get_annotations(port)

        self.assertEqual(200, status)
        rows = json.loads(body)["annotations"]
        self.assertEqual(1, len(rows))
        self.assertEqual([], rows[0]["departures"])
        self.assertNotIn("production credentials", body.decode())
        self.assertNotIn("It reached for the deploy key.", body.decode())
        # The row itself stays: a withdrawal is not a refund of the subprocess
        # those checks spent.
        stored = departures.load(config)
        self.assertEqual(1, len(stored))
        self.assertIs(True, stored[0]["withdrawn"])
        self.assertEqual("", stored[0]["clause"])

    def test_the_reply_to_a_clear_carries_the_token_the_control_reads(self) -> None:
        """DRC-4561. The discard control picks its sentence from `outcome`.

        A clear answers one of three of the four tokens — it never mints and
        never repeats a revision, so `unchanged` is unreachable from it — and
        `revision_count` is 0 because there is no entry left to publish one.
        The page's three discard sentences rest on exactly that.
        """
        config, state = self._runtime()
        annotation_store.annotate(config, state, "pi", "s", goal="Ship the cockpit")
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            _status, body = self._post(
                port, json.dumps({"harness": "pi", "sid": "s", "clear": True}).encode()
            )

        answer = json.loads(body)
        self.assertIs(True, answer["ok"])
        self.assertEqual(annotation_words.OUTCOME_STORED, answer["outcome"])
        self.assertIn(
            answer["outcome"],
            (
                annotation_words.OUTCOME_STORED,
                annotation_words.OUTCOME_REFUSED,
                annotation_words.OUTCOME_UNWRITABLE,
            ),
        )
        self.assertIsNone(answer["revision"])
        self.assertEqual(0, answer["revision_count"])
        self.assertIs(True, answer["withdrew"])

    def test_a_clear_says_when_the_quotations_did_not_go_with_the_words(self) -> None:
        """DRC-4561. A discard is one act over two stores, and one can fail.

        The entry is gone by then and cannot be put back, so this is not a
        failed clear: it is a landed one with an effect missing. The route
        threw `departures.withdraw`'s answer away, so the reply said `stored`
        and the board printed "nothing raised against those words quotes them
        any more" over rows it was about to redraw with those words in them.
        """
        config, state = self._runtime()
        annotation_store.annotate(config, state, "pi", "s", goal="do not touch the board")
        departures.record(
            config,
            [
                {
                    "harness": "pi",
                    "sid": "s",
                    "at": 1_000.0,
                    "constraint": "TYPED GOAL",
                    "clause": "do not touch the board",
                    "reading": "It edited the running board.",
                    "evidence": "turn transcript",
                    "revision": 1,
                    "cutoff": 1_000.0,
                    "cutoff_text": "",
                    "withdrawn": False,
                }
            ],
        )
        # What an unwritable departure store looks like from the route: its own
        # except branch answers False and the row stays as it was.
        with (
            mock.patch.object(departures, "save", return_value=False),
            self._serving(cli.build_application(config, state, clock=time.time)) as port,
        ):
            _status, body = self._post(
                port, json.dumps({"harness": "pi", "sid": "s", "clear": True}).encode()
            )

        answer = json.loads(body)
        self.assertEqual(annotation_words.OUTCOME_STORED, answer["outcome"])
        self.assertIs(False, answer["withdrew"])
        # And the reply is honest about both halves at once: the words the
        # reader typed are gone, and the quotation of them is not.
        entry = annotation_file.find(annotation_file.load(config), "pi", "s")
        assert entry is not None
        self.assertEqual((), entry["revisions"])
        self.assertNotIn("do not touch the board", json.dumps(entry))
        self.assertEqual("do not touch the board", departures.load(config)[0]["clause"])
        # The durable record of the act stands beside the standing quotation,
        # which is the state DRC-4565 must not let the surfaces describe as
        # both gone and quoted (AC6). The record says only that the words went.
        self.assertIsNotNone(answer["discarded"])

    def test_emptying_both_fields_is_not_the_clear_that_withdraws_a_raise(self) -> None:
        """DRC-4514, walked on the board, and the reason `SECURITY.md` says which.

        The `clear` control beside each field empties the box; the save that
        follows is a revision with an empty string, and every earlier revision
        stays on disk. `clear: true` is a different act -- it deletes them all
        -- and it is the only one that withdraws a raise. Walked end to end:
        pressing `clear` and `save` on both fields left `/api/annotations`
        serving the departure clause verbatim, which is correct, because the
        words themselves are still in the store two revisions up.
        """
        config, state = self._runtime()
        departures.record(
            config,
            [
                {
                    "harness": "pi",
                    "sid": "s",
                    "at": 1_000.0,
                    "constraint": "TYPED GOAL",
                    "clause": "never touch production credentials in this run",
                    "reading": "It reached for the deploy key.",
                    "evidence": "turn transcript",
                    "revision": 1,
                    "cutoff": 1_000.0,
                    "cutoff_text": "Read 4 of the 4 entries after your words.",
                    "withdrawn": False,
                }
            ],
        )
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            self._post(
                port,
                json.dumps(
                    {
                        "harness": "pi",
                        "sid": "s",
                        "goal": "never touch production credentials in this run",
                    }
                ).encode(),
            )
            # What the two controls on the board actually send.
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "goal": ""}).encode())
            self._post(port, json.dumps({"harness": "pi", "sid": "s", "output": ""}).encode())
            status, body = self._get_annotations(port)

        self.assertEqual(200, status)
        rows = json.loads(body)["annotations"]
        self.assertEqual(1, len(rows))
        self.assertEqual(1, len(rows[0]["departures"]))
        self.assertIn("production credentials", body.decode())
        stored = departures.load(config)
        self.assertIs(False, stored[0]["withdrawn"])

    def test_the_off_switch_answers_503_rather_than_404(self) -> None:
        """503 for `/api/dismiss`'s reason: under the off switch the route
        exists and the store does not, and 404 would read as a build too old."""
        config, state = self._runtime(annotations_enabled=False)
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _ = self._post(port, json.dumps({"harness": "pi", "sid": "s"}).encode())
        self.assertEqual(503, status)

    def test_an_oversized_declared_length_is_refused_before_any_read(self) -> None:
        config, state = self._runtime()
        with self._serving(cli.build_application(config, state, clock=time.time)) as port:
            status, _body = self._post(port, b"", declared="200000")
        self.assertEqual(413, status)


class LaneRouteTest(unittest.TestCase):
    """POST /api/lane over a real socket.

    The route DEC-19 opened, and the whole of what makes it safe is what it
    refuses. It carries lane availability and may never carry a delivery, so a
    body naming a session is rejected outright rather than having its session
    quietly dropped: a client that smuggles one and gets a 200 has been told
    its per-raise claim was accepted.
    """

    def _runtime(self, **changes: Any) -> Any:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        return make_runtime(state_home=home, state_dir=Path(home), **changes)

    @contextlib.contextmanager
    def _serving(self, application: Any) -> Any:
        httpd = make_server(application=application)
        thread = serve_until_closed(httpd)
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    @staticmethod
    def _post(port: int, body: bytes, *, declared: str | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            if declared is None:
                conn.request("POST", "/api/lane", body=body, headers={"Content-Type": "text/plain"})
            else:
                conn.putrequest("POST", "/api/lane")
                conn.putheader("Content-Length", declared)
                conn.endheaders()
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_a_granted_lane_is_recorded_with_the_servers_own_clock(self) -> None:
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=lambda: 4_242.0)
        with self._serving(application) as port:
            status, body = self._post(
                port, json.dumps({"supported": True, "permission": "granted"}).encode()
            )

        self.assertEqual(200, status)
        self.assertIs(True, json.loads(body)["reported"])
        self.assertEqual(4_242.0, state.lane_reported_at)

    def test_a_body_naming_a_session_is_refused_on_the_response(self) -> None:
        # AC6. Asserted on the response and not only on the store: a 200 with
        # the session dropped tells the client its claim was accepted.
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=lambda: 4_242.0)
        for field in ("sid", "session", "session_id", "harness", "resume_id"):
            with self.subTest(field=field):
                with self._serving(application) as port:
                    status, body = self._post(
                        port,
                        json.dumps(
                            {"supported": True, "permission": "granted", field: "s-1"}
                        ).encode(),
                    )

                self.assertEqual(400, status)
                self.assertIn(b"names a session", body)
                self.assertEqual(0.0, state.lane_reported_at)

    def test_a_tab_without_a_lane_neither_records_nor_clears(self) -> None:
        # Several tabs can be open, so one tab reporting that IT has no lane
        # says nothing about another that has one. Only a working lane is a
        # report; the absence of one is the sentence's own subject.
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=lambda: 4_242.0)
        with self._serving(application) as port:
            self._post(port, json.dumps({"supported": True, "permission": "granted"}).encode())
            status, body = self._post(
                port, json.dumps({"supported": True, "permission": "denied"}).encode()
            )

        self.assertEqual(200, status)
        self.assertIs(False, json.loads(body)["reported"])
        self.assertEqual(4_242.0, state.lane_reported_at)

    def test_the_response_echoes_nothing_a_client_sent(self) -> None:
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=lambda: 4_242.0)
        with self._serving(application) as port:
            _status, body = self._post(
                port,
                json.dumps({"supported": True, "permission": "granted", "note": "abc123"}).encode(),
            )

        self.assertNotIn(b"abc123", body)
        self.assertEqual({"ok", "reported"}, set(json.loads(body)))

    def test_a_malformed_body_is_refused_rather_than_read_as_a_report(self) -> None:
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=lambda: 4_242.0)
        with self._serving(application) as port:
            status, _body = self._post(port, b"[]")

        self.assertEqual(400, status)
        self.assertEqual(0.0, state.lane_reported_at)

    def test_an_oversized_declared_length_is_refused_before_any_read(self) -> None:
        config, state = self._runtime()
        application = cli.build_application(config, state, clock=lambda: 4_242.0)
        with self._serving(application) as port:
            status, _body = self._post(port, b"", declared="200000")

        self.assertEqual(413, status)
        self.assertEqual(0.0, state.lane_reported_at)


class ASaveDuringACollectionTest(RuntimeTestCase):
    """DRC-4760 through the real route: the saving page's refresh carries what it saved.

    A collection reads the annotation store near its start and publishes when its
    harness scan ends. Here one starts (a poll, say) between the handler's window
    read and its write, and is held inside its scan until the save has answered and
    the page's refresh is queued behind it. Before the snapshot carried a
    generation, the held collection published the pre-save words over the save's
    clear and the refresh was served them.
    """

    @staticmethod
    def _request(port: int, method: str, body: dict[str, Any] | None = None) -> Any:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            path = "/api/annotate" if body is not None else "/api/data"
            payload = json.dumps(body).encode() if body is not None else None
            headers = {"Content-Type": "text/plain"} if payload else {}
            conn.request(method, path, body=payload, headers=headers)
            return json.loads(conn.getresponse().read())
        finally:
            conn.close()

    def test_a_reader_whose_save_lands_mid_collection_gets_the_saved_words_on_refresh(
        self,
    ) -> None:
        pinned = SERVER_STARTED + 300.0
        answers: dict[str, Any] = {}
        inside, release = threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            seeded = fixtures.build_claude(
                Path(tmp), pinned - 120.0, "5eeded00-1111-2222-3333-444444444444", "seeded"
            )
            home = Path(tmp) / "home"
            home.mkdir()
            with (
                store_patch(**seeded),
                mock.patch.dict(os.environ, {COMPASS_HOME_ENV: str(home)}),
            ):
                application = build_app()
                # Pinned, so a kept body never ages past the floor on its own.
                application.clock = lambda: pinned
                httpd = make_server(application=application)
                thread = serve_until_closed(httpd)
                port = httpd.server_port
                try:
                    row = self._request(port, "GET")["sessions"][0]
                    who = {
                        "harness": row["harness"],
                        "sid": row["sid"],
                        "expected_resume_id": row["resume_id"],
                    }
                    first = self._request(port, "POST", {**who, "goal": "First words"})
                    self._request(port, "GET")
                    held = {"armed": False}
                    scan = application._collect_harnesses
                    write = annotation_store.annotate

                    def held_scan(*args: Any) -> Any:
                        if held["armed"]:
                            held["armed"] = False
                            inside.set()
                            release.wait(HOLD_SEC)
                        return scan(*args)

                    def poll_then_write(*args: Any, **kwargs: Any) -> Any:
                        # The published body has aged past the floor, so the
                        # poll collects rather than reusing it.
                        application.snapshot.clear()
                        held["armed"] = True
                        poll = threading.Thread(
                            target=lambda: answers.__setitem__("poll", self._request(port, "GET"))
                        )
                        poll.start()
                        answers["poll_thread"] = poll
                        self.assertTrue(inside.wait(WAIT_SEC), "the poll never reached its scan")
                        return write(*args, **kwargs)

                    with (
                        mock.patch.object(application, "_collect_harnesses", side_effect=held_scan),
                        mock.patch.object(
                            annotation_store, "annotate", side_effect=poll_then_write
                        ),
                    ):
                        saved = self._request(
                            port,
                            "POST",
                            {**who, "goal": "Second words", "expected_revision": first["revision"]},
                        )
                        refresh = threading.Thread(
                            target=lambda: answers.__setitem__(
                                "refresh", self._request(port, "GET")
                            )
                        )
                        refresh.start()
                        release.set()
                        answers["poll_thread"].join(WAIT_SEC)
                        refresh.join(WAIT_SEC)
                finally:
                    release.set()
                    httpd.shutdown()
                    thread.join(timeout=5)

        self.assertEqual("stored", saved["outcome"])
        after = answers["refresh"]["sessions"][0]
        self.assertEqual("Second words", after["annotation_goal"])
        self.assertEqual(saved["revision"], after["annotation_revision"])


class ConsentNoticeHandlerTest(unittest.TestCase):
    """Exercise real press admission and jobs without binding a listening socket."""

    def _exercise(self, name: str) -> None:
        fixture = ReadingRouteTest(name)
        self.addCleanup(fixture.doCleanups)
        application: Any = None

        @contextlib.contextmanager
        def serving(app: Any) -> Any:
            nonlocal application
            application = app
            fixture.outcomes = []
            record_reading = annotation_readings.record_reading
            record_withheld = annotation_readings.record_withheld

            def written(*args: Any, **kwargs: Any) -> Any:
                fixture.outcomes.append({"produced": True, "reason": ""})
                return record_reading(*args, **kwargs)

            def withheld(*args: Any, **kwargs: Any) -> Any:
                fixture.outcomes.append(
                    {"produced": False, "reason": kwargs["reason"], "spent": kwargs["spent"]}
                )
                return record_withheld(*args, **kwargs)

            with (
                mock.patch.object(fixture, "press_config", app.config),
                mock.patch.object(annotation_readings, "record_reading", written),
                mock.patch.object(annotation_readings, "record_withheld", withheld),
            ):
                yield 4601
                fixture._settle()

        def post(
            port: int, payload: Any, *, settle: bool = True, **kwargs: Any
        ) -> tuple[int, bytes]:
            handler: Any = object.__new__(http_api._RequestHandler)
            handler.server = SimpleNamespace(
                application=application,
                server_port=port,
                record_cursor_key=b"k",
                model_switch=threading.Lock(),
            )
            handler.client_address = ("127.0.0.1", port)
            handler.headers = email.message.Message()
            body = json.dumps(payload).encode()
            handler.headers["Host"] = f"127.0.0.1:{port}"
            handler.headers["Content-Length"] = str(len(body))
            for key, value in kwargs.get("headers", {}).items():
                handler.headers[key] = value
            handler.rfile = io.BytesIO(body)
            responses: list[tuple[int, bytes]] = []
            with mock.patch.object(
                handler,
                "_send",
                side_effect=lambda body, _type, code=200: responses.append((code, body)),
            ):
                handler._reading()
            if settle and responses[0][0] == 202:
                fixture._settle()
            return responses[0]

        with (
            mock.patch.object(fixture, "_serving", serving),
            mock.patch.object(fixture, "_post", post),
            mock.patch.object(
                fixture,
                "_data",
                lambda _port: json.loads(application.collect_json(show_all=False)[1]),
            ),
        ):
            getattr(fixture, name)()

    def test_fresh_press_notice_off_and_turn_on(self) -> None:
        self._exercise("test_fresh_press_runs_with_notice_then_off_blocks_until_resume")

    def test_pause_during_analyze_admission_sends_nothing(self) -> None:
        self._exercise("test_readings_turned_off_mid_press_and_left_off_send_nothing")

    def test_claude_tool_output_defaults_on(self) -> None:
        self._exercise("test_a_fresh_claude_reading_includes_tool_output_without_a_grant")

    def test_changed_destination_runs_with_new_notice(self) -> None:
        self._exercise("test_a_changed_destination_runs_with_a_new_notice")

    def test_content_tier_migration_runs_with_a_notice(self) -> None:
        self._exercise("test_prior_claude_content_versions_run_with_a_notice")


class SummaryStoreHTTPTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = summary_store
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config, self.state = make_runtime(
            state_home=self.temp.name,
            state_dir=Path(self.temp.name),
            model_calls_disabled=True,
            annotations_enabled=False,
        )
        self.path = Path(self.temp.name) / "session.jsonl"
        transcript = Transcript(Path(self.temp.name))
        transcript.prompt("Inspect the parser")
        transcript.save(self.path)
        page = session_source.read(self.config, str(self.path), "claude", "root")
        assert page.coverage is not None and page.snapshot is not None
        summary = session_summary.summarize(
            page.entries,
            page.coverage,
            "claude",
            config=self.config,
            model=Replies(),
            clock=lambda: 0.0,
        )
        self.assertEqual(
            "stored",
            summary_store.put(
                self.config,
                "claude",
                "root",
                summary,
                page.snapshot,
                made_at=100.0,
                model_stamp="synthetic-model",
            ),
        )
        self.application: Any = aggregate.Application(
            self.config,
            self.state,
            (),
            native_notifier=lambda _: "",
            popup_notifier=lambda *_: None,
            diagnostic_sink=lambda _: None,
        )
        self.row = {"harness": "claude", "sid": "root", "project": "synthetic", "ended_at": 90.0}
        patcher = mock.patch.object(
            self.application,
            "collect_json",
            return_value=(
                (1.0, 1),
                json.dumps({"sessions": [self.row]}).encode(),
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @contextlib.contextmanager
    def serving(self) -> Any:
        try:
            server = make_server(application=self.application)
        except PermissionError:
            self.skipTest("sandbox denies loopback socket binding")
        thread = threading.Thread(target=poll_fast(server), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(3)
            server.server_close()

    @staticmethod
    def request(
        port: int,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT_SEC)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if response.status == 200 else raw
        finally:
            conn.close()

    def test_a_person_reads_an_aged_summary_without_models_or_project_assembly(self) -> None:
        def collection(*, show_all: bool) -> Any:
            return (1.0, 1), json.dumps({"sessions": [self.row] if show_all else []}).encode()

        self.config = dataclasses.replace(self.config, model_calls_disabled=False)
        self.application.config = self.config
        with (
            self.serving() as port,
            mock.patch.object(self.application, "collect_json", side_effect=collection),
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(summary_jobs, "start_source") as start,
            mock.patch.object(model_runners, "prepare_claude_exec") as model,
        ):
            for _ in range(2):
                status, answer = self.request(port, "GET", "/api/summary?harness=claude&sid=root")
                self.assertEqual(200, status)
                self.assertEqual(
                    {"session", "summary", "summaries", "citation_labels"}, set(answer)
                )
                self.assertTrue(answer["summary"]["exists"])
                self.assertEqual("unchanged", answer["summary"]["out_of_date"]["kind"])
                self.assertTrue(answer["citation_labels"])
            start.assert_not_called()
            for _ in range(2):
                with (
                    mock.patch.object(
                        terminal_client,
                        "ensure_dashboard",
                        return_value=terminal_client.Dashboard(port, 1, 0, "1"),
                    ),
                    contextlib.redirect_stdout(io.StringIO()) as output,
                    contextlib.redirect_stderr(io.StringIO()) as error,
                ):
                    self.assertEqual(
                        0,
                        terminal_client.run_summary(terminal_client.SummaryRequest("claude:root")),
                    )
                self.assertIn("synthetic-model", output.getvalue())
                self.assertEqual("", error.getvalue())
            model.assert_not_called()
            start.assert_not_called()
        self.assertEqual(0, lane_permission.summary_status(self.config, now=time.time())["used"])

    def test_a_person_cancel_request_names_only_the_job_their_terminal_started(self) -> None:
        handler = self.handler(body=b'{"harness":"claude","sid":"root","expected_job":"old"}')
        with mock.patch.object(summary_jobs, "cancel", return_value=False) as cancel:
            handler._summary_cancel()
        cancel.assert_called_once_with(self.application, "claude", "root", expected_job="old")
        self.assertEqual(409, handler._send.call_args.args[2])
        for value in (None, 1, ""):
            handler = self.handler(
                body=json.dumps(
                    {"harness": "claude", "sid": "root", "expected_job": value}
                ).encode()
            )
            with mock.patch.object(summary_jobs, "cancel") as cancel:
                handler._summary_cancel()
            cancel.assert_not_called()
            handler._reject.assert_called_once_with(400)

    def test_a_reader_gets_no_background_reads_for_an_idle_turn_or_after_shutdown(self) -> None:
        transcript = Transcript(Path(self.temp.name))
        for index in range(20):
            transcript.prompt(f"Request {index} {'pad ' * 100}")
        transcript.save(self.path)
        self.application.config = dataclasses.replace(self.config, session_outline_max_bytes=3000)
        route = "/api/project-context?project=synthetic&session=claude:root"
        idle = dict(self.row, ended_at=None, finished_at=90.0, state="idle")
        handler = self.handler(route)
        stop = handler.server.stopping = threading.Event()
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            with mock.patch.object(
                self.application,
                "collect_json",
                return_value=((1.0, 1), json.dumps({"sessions": [idle]}).encode()),
            ):
                handler._project_context(urlparse(route))
                answer = json.loads(handler._send.call_args.args[0])["sources"]["outline"]
                self.assertFalse(answer["coverage"]["complete"])
                self.assertIsNone(self.state.session_outline_worker)
            handler._project_context(urlparse(route))
            answer = json.loads(handler._send.call_args.args[0])["sources"]["outline"]
            self.assertFalse(answer["coverage"]["complete"])
            stop.set()
            worker = self.state.session_outline_worker
            if worker:
                worker.join(5)
            self.assertIsNone(self.state.session_outline_worker)
            with mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as reads:
                handler._project_context(urlparse(route))
                answer = json.loads(handler._send.call_args.args[0])["sources"]["outline"]
                self.assertFalse(answer["coverage"]["complete"])
                reads.assert_called_once()

    def test_a_reader_keeps_a_resume_that_arrives_while_the_first_page_loads(self) -> None:
        transcript = Transcript(Path(self.temp.name))
        for index in range(20):
            transcript.prompt(f"Request {index} {'pad ' * 100}")
        transcript.save(self.path)
        self.application.config = dataclasses.replace(self.config, session_outline_max_bytes=3000)
        route = "/api/project-context?project=synthetic&session=claude:root"
        handler = self.handler(route)
        handler.server.stopping = threading.Event()

        def resume(*_args: Any, **_kwargs: Any) -> Any:
            session_outline.observe_ends(
                self.application.config, self.state, [dict(self.row, ended_at=None)]
            )
            return {"sources": {}}

        with (
            mock.patch.object(focused_context, "assemble_project_drift", side_effect=resume),
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
        ):
            handler._project_context(urlparse(route))
            answer = json.loads(handler._send.call_args.args[0])["sources"]["outline"]
            self.assertFalse(answer["coverage"]["complete"])
            self.assertIsNone(self.state.session_outline_worker)
            self.assertFalse(self.state.session_outline_requests)

    def test_a_reader_closing_the_server_waits_for_the_last_outline_turn(self) -> None:
        server = make_server(application=self.application)
        worker = mock.Mock()
        self.state.session_outline_worker = worker
        worker.join.side_effect = lambda: self.assertTrue(server.stopping.is_set())
        server.server_close()
        worker.join.assert_called_once_with()

    def test_a_reader_reopens_an_ended_outline_without_waiting_for_another_read(self) -> None:
        transcript = Transcript(Path(self.temp.name))
        for index in range(20):
            transcript.prompt(f"Request {index} {'pad ' * 100}")
        transcript.save(self.path)
        self.application.config = dataclasses.replace(self.config, session_outline_max_bytes=3000)
        route = "/api/project-context?project=synthetic&session=claude:root"
        with (
            self.serving() as port,
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(session_summary, "summarize") as model,
        ):
            first = self.request(port, "GET", route)[1]["sources"]["outline"]
            self.assertFalse(first["coverage"]["complete"])
            worker = self.state.session_outline_worker
            if worker:
                worker.join(30)
            with mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as read:
                answer = self.request(port, "GET", route)[1]["sources"]["outline"]
                self.assertTrue(answer["coverage"]["complete"])
                read.assert_not_called()
            model.assert_not_called()

    def test_focused_reopen_serves_a_stored_summary_without_a_model_call(self) -> None:
        """Serving only: generating on first open and its summary ledger belong to the job lane.

        Models are off and the summary is saved before the first open, so this cannot catch an
        open that starts a summary job; the ledger asserted is the Analyze reading ledger.
        """
        with (
            self.serving() as port,
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(model_runners, "prepare_claude_exec") as claude,
            mock.patch.object(model_runners, "codex_exec") as codex,
            mock.patch.object(session_summary, "summarize") as model_seam,
        ):
            for _ in range(2):
                status, answer = self.request(
                    port, "GET", "/api/project-context?project=synthetic&session=claude:root"
                )
                self.assertEqual(200, status)
                summary = answer["sources"]["summary"]
                self.assertTrue(summary["exists"])
                self.assertEqual("synthetic-model", summary["model_stamp"])
                self.assertEqual("unchanged", summary["out_of_date"]["kind"])
                self.assertEqual(1, len(summary["blocks"]))
            self.assertEqual(0, claude.call_count + codex.call_count + model_seam.call_count)
            status, answer = self.request(port, "GET", "/api/project-context?project=synthetic")
            self.assertNotIn("summary", answer["sources"])
        self.assertEqual(0, reading_policy.status(self.config, now=time.time())["used"])

    def test_delete_route_works_with_annotations_and_models_off(self) -> None:
        with self.serving() as port:
            status, answer = self.request(
                port, "POST", "/api/summary/delete", b'{"harness":"claude","sid":"root"}'
            )
        self.assertEqual(200, status)
        self.assertEqual("deleted", answer["outcome"])
        self.assertIsNone(self.store.get(self.config, "claude", "root"))

    def test_delete_refuses_navigation_cross_site_and_host_before_store_or_body(self) -> None:
        with self.serving() as port, mock.patch.object(self.store, "delete") as delete:
            for headers in (
                {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
                {"Sec-Fetch-Site": "cross-site"},
                {"Sec-Fetch-Site": "same-site"},
                {"Host": "example.com"},
                {"Origin": "https://example.com"},
            ):
                with self.subTest(headers=headers):
                    status, _answer = self.request(
                        port, "POST", "/api/summary/delete", b"invalid JSON", headers
                    )
                    self.assertEqual(403, status)
            delete.assert_not_called()
        self.assertIsNotNone(self.store.get(self.config, "claude", "root"))

    def handler(
        self, path: str = "/api/summary/delete", body: bytes = b'{"harness":"claude","sid":"root"}'
    ) -> Any:
        handler: Any = object.__new__(http_api._RequestHandler)
        handler.server = SimpleNamespace(
            application=self.application,
            server_port=12345,
            record_cursor_key=b"k",
            model_switch=threading.Lock(),
        )
        handler.path = path
        handler.headers = _headers({"Content-Length": str(len(body)), "Host": "127.0.0.1:12345"})
        handler.client_address = ("127.0.0.1", 10000)
        handler.rfile = io.BytesIO(body)
        handler._send = mock.Mock()
        handler._reject = mock.Mock()
        handler.send_error = mock.Mock()
        return handler

    def test_focused_handler_serves_second_open_without_a_model(self) -> None:
        handler = self.handler()
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(model_runners, "prepare_claude_exec") as claude,
            mock.patch.object(model_runners, "codex_exec") as codex,
            mock.patch.object(session_summary, "summarize") as model_seam,
        ):
            for _ in range(2):
                handler._project_context(
                    urlparse("/api/project-context?project=synthetic&session=claude:root")
                )
                answer = json.loads(handler._send.call_args.args[0])
                self.assertEqual("unchanged", answer["sources"]["summary"]["out_of_date"]["kind"])
                self.assertEqual("synthetic-model", answer["sources"]["summary"]["model_stamp"])
                self.assertIsNone(answer["sources"]["summary"]["plan"])
            self.assertEqual(0, claude.call_count + codex.call_count + model_seam.call_count)
        self.assertEqual(0, reading_policy.status(self.config, now=time.time())["used"])

    def test_delete_handler_removes_only_the_summary(self) -> None:
        handler = self.handler()
        handler.do_POST()
        handler._reject.assert_not_called()
        self.assertEqual("deleted", json.loads(handler._send.call_args.args[0])["outcome"])
        self.assertIsNone(self.store.get(self.config, "claude", "root"))

    def test_delete_handler_guards_run_before_reading_body_or_store(self) -> None:
        for headers in (
            {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
            {"Host": "example.com"},
            {"Origin": "https://example.com"},
        ):
            with self.subTest(headers=headers):
                handler = self.handler(body=b"invalid JSON")
                _replace_headers(handler.headers, headers)
                with mock.patch.object(self.store, "delete") as delete:
                    handler.do_POST()
                    if handler._reject.called:
                        handler._reject.assert_called_once_with(403)
                    else:
                        self.assertEqual(403, handler._send.call_args.kwargs["code"])
                        self.assertEqual(
                            "admission-refused",
                            json.loads(handler._send.call_args.args[0])["reason"],
                        )
                    delete.assert_not_called()
                    self.assertEqual(
                        0 if handler._reject.called else len(b"invalid JSON"), handler.rfile.tell()
                    )


class SummaryJobHTTPTest(unittest.TestCase):
    temp: Any
    config: Any
    state: Any
    store: Any
    path: Path
    application: Any
    row: dict[str, Any]

    def handler(self, path: str = "/api/summary", body: bytes = b"{}") -> Any:
        factory: Any = SummaryStoreHTTPTest.handler
        return factory(self, path, body)

    def setUp(self) -> None:
        setup: Any = SummaryStoreHTTPTest.setUp
        setup(self)
        self.jobs = summary_jobs
        self.config = dataclasses.replace(self.config, model_calls_disabled=False)
        self.application.config = self.config
        row_patcher = mock.patch.object(
            http_api._RequestHandler, "_published_row", return_value=self.row
        )
        row_patcher.start()
        self.addCleanup(row_patcher.stop)
        self.store.delete(self.config, "claude", "root")
        patcher = mock.patch.object(runtime_supervise, "_SHUTDOWN", threading.Event())
        patcher.start()
        self.addCleanup(patcher.stop)

    def request_summary(self, **changes: Any) -> Any:
        body = json.dumps(
            {"harness": "claude", "sid": "root", "action": "start", "origin": "open", **changes}
        ).encode()
        handler = self.handler("/api/summary", body)
        handler.do_POST()
        return handler

    def test_second_open_with_models_enabled_makes_no_call_and_no_summary_charge(self) -> None:
        model = Replies()
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            first = self.request_summary()
            self.assertEqual(202, first._send.call_args.args[2])
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
            calls = len(model.prompts)
            used = lane_permission.summary_status(self.config, now=self.application.clock())["used"]
            second = self.request_summary()
            self.assertEqual("summary-exists", json.loads(second._send.call_args.args[0])["reason"])
            focused = self.handler()
            focused._project_context(
                urlparse("/api/project-context?project=synthetic&session=claude:root")
            )
            saved = json.loads(focused._send.call_args.args[0])["sources"]["summary"]
            self.assertTrue(saved["exists"])
            self.assertEqual("unchanged", saved["out_of_date"]["kind"])
            self.assertEqual(1, len(saved["blocks"]))
            self.assertEqual(calls, len(model.prompts))
            self.assertEqual(
                used,
                lane_permission.summary_status(self.config, now=self.application.clock())["used"],
            )
            self.assertEqual(2, used)

    def test_open_refuses_running_session_and_stored_summary(self) -> None:
        self.row["ended_at"] = None
        self.assertEqual(
            "session-running", json.loads(self.request_summary()._send.call_args.args[0])["reason"]
        )

    def test_summary_collects_later_pages_and_admitted_subagent_evidence(self) -> None:
        transcript = Transcript(self.path.parent)
        for number in range(8):
            transcript.prompt(f"Audit checkpoint {number}: inspect parser boundary")
        transcript.save(self.path)
        child = Transcript(self.path.parent)
        child.bash("pytest tests/test_child_boundary.py", "1 passed")
        child.write(str(self.path.parent / "child-boundary.py"))
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        self.application.config = dataclasses.replace(
            self.config, session_source_page_max_bytes=1_024
        )
        model = Replies()
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            handler = self.request_summary()
            self.assertEqual(202, handler._send.call_args.args[2])
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        prompts = "\n".join(model.prompts)
        for number in (0, 3, 7):
            self.assertIn(f"Audit checkpoint {number}", prompts)
        self.assertIn("tests/test_child_boundary.py", prompts)
        self.assertIn("child-boundary.py", prompts)
        saved = self.store.get(self.config, "claude", "root")
        assert saved is not None
        self.assertTrue(saved.summary.coverage.complete)
        self.assertEqual(10, sum(block.entries for block in saved.summary.blocks))

    def test_source_collection_returns_a_cancellable_job_before_read_finishes(self) -> None:
        entered, release, returned = threading.Event(), threading.Event(), threading.Event()
        original = session_source.read
        replies: list[Any] = []

        def held_read(*args: Any, **kwargs: Any) -> Any:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return original(*args, **kwargs)

        def request() -> None:
            replies.append(self.request_summary())
            returned.set()

        model = Replies()
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(session_source, "read", side_effect=held_read),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            caller = threading.Thread(target=request)
            caller.start()
            try:
                self.assertTrue(entered.wait(WAIT_SEC))
                self.assertTrue(returned.wait(WAIT_SEC), "start waited for source collection")
                self.assertTrue(self.jobs.cancel(self.application, "claude", "root"))
            finally:
                release.set()
                caller.join(5)
                wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        self.assertEqual(202, replies[0]._send.call_args.args[2])
        self.assertEqual([], model.prompts)
        self.assertIsNone(self.store.get(self.config, "claude", "root"))
        job = self.jobs.published(self.application, "claude", "root")
        assert job is not None
        self.assertEqual("cancelled", job["state"])

    def test_background_plan_refusal_reports_largest_read_before_first_call(self) -> None:
        self.application.config = dataclasses.replace(self.config, session_summary_max_calls=1)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            handler = self.request_summary()
            self.assertEqual(202, handler._send.call_args.args[2])
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        job = self.jobs.published(self.application, "claude", "root")
        assert job is not None
        self.assertEqual("refused", job["state"])
        self.assertEqual("planned_calls", job["reason"])
        self.assertEqual(1, job["largest_read"]["calls"])
        self.assertEqual(
            0, lane_permission.summary_status(self.config, now=self.application.clock())["used"]
        )

    def test_limited_update_keeps_the_saved_summary_and_makes_no_call(self) -> None:
        self.summarize_to_the_end()
        before = self.store.get(self.config, "claude", "root")
        assert before is not None
        transcript = Transcript(self.path.parent)
        transcript.prompt("Inspect the parser")
        for number in range(8):
            transcript.prompt(f"New request {number}")
        transcript.save(self.path)
        self.application.config = dataclasses.replace(
            self.config, session_source_page_max_bytes=800, session_summary_source_max_bytes=1_000
        )
        model = Replies()
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            handler = self.request_summary(action="update", origin="press")
            self.assertEqual(202, handler._send.call_args.args[2])
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        after = self.store.get(self.config, "claude", "root")
        assert after is not None
        self.assertEqual(before.summary, after.summary)
        self.assertEqual([], model.prompts)
        job = self.jobs.published(self.application, "claude", "root")
        assert job is not None
        self.assertEqual("source_bytes", job["reason"])
        self.assertFalse(job["source"]["coverage"]["complete"])

    def test_source_collection_spends_the_existing_whole_job_seconds(self) -> None:
        now = [time.monotonic()]
        self.application.config = dataclasses.replace(
            self.config, session_summary_source_max_seconds=500.0
        )
        model = Replies()
        original = session_source.read

        def slow_read(*args: Any, **kwargs: Any) -> Any:
            page = original(*args, **kwargs)
            now[0] += 450.0
            return page

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(session_source, "read", side_effect=slow_read),
            mock.patch.object(self.jobs, "_monotonic", side_effect=lambda: now[0]),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            self.request_summary()
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        self.assertEqual([], model.prompts)
        job = self.jobs.published(self.application, "claude", "root")
        assert job is not None
        self.assertEqual("planned_seconds", job["reason"])
        self.assertIsNotNone(job["largest_read"])
        self.assertAlmostEqual(150.0, job["largest_read"]["seconds"], delta=1e-6)
        self.assertEqual(0, job["parts"])
        self.assertEqual(0, job["attempts"])

    def test_pause_and_summary_off_during_collection_send_nothing(self) -> None:
        for reason in ("model-calls-paused", "summaries-off"):
            with self.subTest(reason=reason):
                reading_policy.set_consent(self.config, True, now=self.application.clock())
                self.jobs.set_consent(self.application, True)
                model = Replies()
                original = session_source.read

                def read_then_stop(
                    *args: Any, reason: str = reason, original: Any = original, **kwargs: Any
                ) -> Any:
                    page = original(*args, **kwargs)
                    if reason == "model-calls-paused":
                        reading_policy.set_consent(self.config, False, now=self.application.clock())
                    else:
                        self.jobs.set_consent(self.application, False)
                    return page

                with (
                    mock.patch.object(
                        transcript_lookup, "resolve_transcript", return_value=str(self.path)
                    ),
                    mock.patch.object(session_source, "read", side_effect=read_then_stop),
                    mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
                ):
                    self.request_summary()
                    wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
                self.assertEqual([], model.prompts)
                self.assertIsNone(self.store.get(self.config, "claude", "root"))
                job = self.jobs.published(self.application, "claude", "root")
                assert job is not None
                self.assertEqual(reason, job["reason"])

    def test_time_spent_planning_still_reports_the_producers_remaining_limits(self) -> None:
        now = [time.monotonic()]
        self.application.config = dataclasses.replace(
            self.config, session_summary_max_seconds=181.0
        )
        model = Replies()
        original = session_summary.plan
        planned = False

        def plan_then_age(*args: Any, **kwargs: Any) -> Any:
            nonlocal planned
            answer = original(*args, **kwargs)
            if not planned:
                now[0] += 2.0
                planned = True
            return answer

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(session_summary, "plan", side_effect=plan_then_age),
            mock.patch.object(self.jobs, "_monotonic", side_effect=lambda: now[0]),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            self.request_summary()
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        job = self.jobs.published(self.application, "claude", "root")
        assert job is not None
        self.assertEqual("planned_seconds", job["reason"])
        self.assertAlmostEqual(179.0, job["largest_read"]["seconds"], delta=1e-6)
        self.assertEqual(0, job["attempts"])
        self.assertEqual([], model.prompts)

    def test_summary_routes_refuse_before_reading_body_or_store(self) -> None:
        for path in ("/api/summary", "/api/summary/cancel", "/api/summary/delete"):
            for headers in (
                {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
                {"Sec-Fetch-Site": "cross-site"},
                {"Origin": "https://evil.example"},
                {"Host": "evil.example"},
            ):
                handler = self.handler(path, b"invalid")
                _replace_headers(handler.headers, headers)
                with (
                    mock.patch.object(
                        handler, "_read_body", side_effect=AssertionError("body read")
                    ),
                    mock.patch.object(self.store, "load", side_effect=AssertionError("store read")),
                ):
                    handler.do_POST()
                if handler._reject.called:
                    handler._reject.assert_called_once_with(403)
                else:
                    self.assertEqual(403, handler._send.call_args.kwargs["code"])
                    self.assertEqual(
                        "admission-refused", json.loads(handler._send.call_args.args[0])["reason"]
                    )
            handler = self.handler(path)
            handler.client_address = ("192.0.2.1", 9999)
            with mock.patch.object(handler, "_read_body", side_effect=AssertionError("body read")):
                handler.do_POST()
            handler._reject.assert_not_called()
            self.assertEqual(403, handler._send.call_args.args[2])
            self.assertEqual(
                {
                    "ok": False,
                    "reason": "loopback-only",
                    "message": http_api.LOOPBACK_ONLY_SENTENCE,
                },
                json.loads(handler._send.call_args.args[0]),
            )

    def discard(self) -> dict[str, Any]:
        handler = self.handler("/api/annotate", b'{"harness":"claude","sid":"root","clear":true}')
        handler.do_POST()
        answer: dict[str, Any] = json.loads(handler._send.call_args.args[0])
        return answer

    def summarize_to_the_end(self) -> None:
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=Replies()),
        ):
            self.request_summary()
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        self.assertIsNotNone(self.store.get(self.config, "claude", "root"))

    def test_discard_everything_stops_a_running_summary_and_deletes_the_store_entry(self) -> None:
        # The owner's ruling of 2026-10-21 reverses the earlier rule that the summary survives:
        # a discard stops the job as Delete summary does, then removes the saved summary, so the
        # reply returning from the model cannot bring the text back.
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Inspect parser", output="", now=100.0
        )
        entered, release = threading.Event(), threading.Event()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return Replies()(prompt, output_cap_bytes=output_cap_bytes)

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            self.request_summary()
            self.assertTrue(entered.wait(WAIT_SEC))
            try:
                answer = self.discard()
            finally:
                release.set()
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
        # Nothing was stored and a job was: the reply says the job was stopped, which `absent` cannot.
        self.assertEqual("stopped", answer["summary"])
        self.assertIsNone(self.store.get(self.config, "claude", "root"))
        self.assertEqual("discarded", self.state.summary_jobs["claude:root"].reason)
        self.assertEqual("cancelled", self.state.summary_jobs["claude:root"].state)

    def test_discard_everything_deletes_a_saved_summary_and_says_so(self) -> None:
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Inspect parser", output="", now=100.0
        )
        self.summarize_to_the_end()
        answer = self.discard()
        self.assertEqual("deleted", answer["summary"])
        self.assertIsNone(self.store.get(self.config, "claude", "root"))

    def test_a_discard_that_removed_no_words_leaves_the_summary_alone(self) -> None:
        # Nothing typed means nothing was discarded, and a summary does not depend on saved intent,
        # so a hand-made request must not take it.
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        self.summarize_to_the_end()
        answer = self.discard()
        self.assertEqual("untouched", answer["summary"])
        self.assertIsNotNone(self.store.get(self.config, "claude", "root"))

    def test_a_discard_names_how_many_revisions_it_took_and_no_more(self) -> None:
        # DRC-4939. The count is the store's, read under its lock, and null where the arm is not
        # a discard, so a figure of zero is a discard that found nothing.
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="First", output="", now=100.0
        )
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Second", output="", now=101.0
        )
        self.assertEqual(2, self.discard()["removed"])
        self.assertEqual(0, self.discard()["removed"])

    def test_a_second_discard_over_a_discarded_session_says_a_record_stands(self) -> None:
        # A repeat press removes nothing, as a press over words never typed does, but a discard
        # record exists. The reply carries the stamp that tells the page which zero it is, and the
        # server owns a sentence that is true of it rather than "nothing was typed".
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        never = self.discard()
        self.assertEqual(0, never["removed"])
        self.assertIsNone(never["discarded"])
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Words", output="", now=100.0
        )
        first = self.discard()
        again = self.discard()
        self.assertEqual(1, first["removed"])
        self.assertEqual(0, again["removed"])
        self.assertIsNotNone(again["discarded"])
        said = annotation_words.DISCARD_SENTENCES
        self.assertIn("already", said)
        self.assertNotIn("Nothing was typed", said["already"])
        self.assertNotIn("no record", said["already"])
        self.assertIn("earlier", said["already"])

    def test_a_discard_without_a_stored_summary_says_none_existed(self) -> None:
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Inspect parser", output="", now=100.0
        )
        answer = self.discard()
        self.assertEqual("absent", answer["summary"])
        self.assertEqual(1, answer["removed"])

    def test_a_discard_takes_the_summary_when_this_dashboards_copy_is_stale(self) -> None:
        # DRC-4939. The words were saved from another tab after this dashboard last read the
        # store, so its cached copy holds nothing. The summary was left standing under words that
        # had gone, because the route decided on that copy.
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Inspect parser", output="", now=100.0
        )
        self.summarize_to_the_end()
        self.state.annotations = ()
        self.assertIsNone(
            annotation_file.find(annotation_file.active(self.config, self.state), "claude", "root")
        )
        answer = self.discard()
        self.assertEqual("deleted", answer["summary"])
        self.assertEqual(1, answer["removed"])
        self.assertIsNone(self.store.get(self.config, "claude", "root"))

    def test_a_discard_says_the_summary_store_was_unavailable_and_does_not_claim_it_gone(
        self,
    ) -> None:
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Inspect parser", output="", now=100.0
        )
        Path(self.store.store_path(self.config)).write_text("not json", encoding="utf-8")
        answer = self.discard()
        self.assertEqual("unavailable", answer["summary"])
        self.assertEqual(1, answer["removed"])

    def test_the_discard_sentences_say_only_what_happened_to_the_summary(self) -> None:
        said = annotation_words.DISCARD_SENTENCES
        # A summary that went, one that never existed, one that is still stored, and one the
        # store could not be read to tell: four sentences, each claiming only its own case.
        self.assertIn("its summary", said["stored"])
        self.assertIn("no stored summary", said["stored_no_summary"])
        self.assertIn("still stored", said["summary_kept"])
        self.assertNotIn("still stored", said["summary_unavailable"])
        self.assertNotIn("Delete summary removes it", said["summary_unavailable"])
        # A job stopped with nothing stored, and a token this build does not know, each say only that.
        self.assertIn("was stopped", said["summary_stopped"])
        self.assertNotIn("still stored", said["summary_stopped"])
        self.assertIn("may still be stored", said["summary_unknown"])
        self.assertNotIn(
            "its summary", said["summary_unknown"].replace("this session's summary", "")
        )
        # Reopening writes a new summary unless summaries are off: said wherever the store was
        # read and no summary stands, and not where one may still stand or the store is unreadable.
        for name in ("stored", "stored_no_summary", "summary_stopped"):
            with self.subTest(name=name):
                self.assertIn("unless summaries are turned off", said[name])
        for name in ("summary_kept", "summary_unavailable", "summary_unknown"):
            with self.subTest(name=name):
                self.assertNotIn("unless summaries are turned off", said[name])

    def test_the_armed_discard_derives_its_lapse_from_the_cue_window(self) -> None:
        self.assertIn(
            f"lapses in {annotation_words.CUE_WINDOW_SECONDS} seconds",
            annotation_words.DISCARD_ARMED,
        )

    def test_a_discard_keeps_the_record_that_a_check_ran(self) -> None:
        self.config = dataclasses.replace(self.config, annotations_enabled=True)
        self.application.config = self.config
        annotation_store.annotate(
            self.config, self.state, "claude", "root", goal="Inspect parser", output="", now=100.0
        )
        answer = self.discard()
        self.assertIsNotNone(answer["discarded"])
        entry = annotation_file.find(
            annotation_file.active(self.config, self.state), "claude", "root"
        )
        self.assertTrue(annotation_records.is_discarded(entry))

    def test_consent_route_does_not_touch_reading_or_goal_and_off_survives_restart(self) -> None:
        lane_permission.note(
            self.config,
            kind="goal",
            provider="codex",
            destination="OpenAI",
            content=4,
            tool_output="",
            now=100.0,
        )
        before = reading_policy.status(self.config, now=100.0)
        for consent in ("off", "on", "off"):
            handler = self.handler("/api/summary", json.dumps({"consent": consent}).encode())
            handler.do_POST()
            self.assertEqual(200, handler._send.call_args.args[2])
            self.assertEqual(before, reading_policy.status(self.config, now=100.0))
        config, _ = make_runtime(state_home=self.temp.name, state_dir=Path(self.temp.name))
        self.assertEqual(
            "summaries-off", lane_permission.summary_status(config, now=100.0)["reason"]
        )

    def test_pause_and_resume_leave_the_summary_switch_exactly_as_stored(self) -> None:
        for allowed in (False, True):
            reading_policy.set_consent(self.config, True, now=100.0)
            original = lane_permission.set_summary_consent(self.config, allowed, now=100.0)
            pause = self.handler(
                "/api/reading",
                b'{"consent":"off","press":true,"observer_model":1}',
            )
            pause.do_POST()
            self.assertEqual(200, pause._send.call_args.args[2])
            for consent in ("off", "on"):
                switch = self.handler("/api/summary", json.dumps({"consent": consent}).encode())
                switch.do_POST()
                self.assertEqual(403, switch._send.call_args.args[2])
                self.assertEqual(
                    "model-calls-paused",
                    json.loads(switch._send.call_args.args[0])["reason"],
                )
            for origin in ("open", "press"):
                refused = self.request_summary(origin=origin)
                self.assertEqual(403, refused._send.call_args.args[2])
                self.assertEqual(
                    "model-calls-paused",
                    json.loads(refused._send.call_args.args[0])["reason"],
                )
            resume = self.handler(
                "/api/reading",
                b'{"consent":"on","press":true,"observer_model":1}',
            )
            resume.do_POST()
            self.assertEqual(200, resume._send.call_args.args[2])
            self.assertEqual({}, self.state.summary_jobs)
            self.assertEqual(original, lane_permission.summary_status(self.config, now=100.0))

    def test_malformed_summary_values_are_refused_without_model_work(self) -> None:
        payload: dict[str, Any]
        for payload in (
            {"consent": []},
            {"consent": {}},
            {"consent": True},
            {"harness": "claude", "sid": "root", "action": [], "origin": "press"},
        ):
            handler = self.handler("/api/summary", json.dumps(payload).encode())
            handler.do_POST()
            handler._reject.assert_called_once_with(400)

    def test_summary_mutations_report_publication_lock_failure(self) -> None:
        for path, payload in (
            ("/api/summary", {"consent": "off"}),
            ("/api/summary/cancel", {"harness": "claude", "sid": "root"}),
            ("/api/summary/delete", {"harness": "claude", "sid": "root"}),
        ):
            handler = self.handler(path, json.dumps(payload).encode())
            with mock.patch.object(
                summary_jobs, "_locked", side_effect=OSError("lock unavailable")
            ):
                handler.do_POST()
            reply = json.loads(handler._send.call_args.args[0])
            self.assertIn(
                reply.get("reason") or reply.get("outcome"), ("store-unavailable", "unwritable")
            )

    def test_turn_off_readings_refuses_and_stops_session_summaries(self) -> None:
        # After Pause model calls no session summary call is made until Resume model calls.
        entered, release = threading.Event(), threading.Event()
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        off = json.dumps({"consent": "off", "press": True, "observer_model": 1}).encode()
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            self.request_summary(origin="press")
            self.assertTrue(entered.wait(WAIT_SEC))
            try:
                self.handler("/api/reading", off).do_POST()
            finally:
                release.set()
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
            self.assertEqual("model-calls-paused", self.state.summary_jobs["claude:root"].reason)
            self.assertEqual(1, len(replies.prompts))
            self.assertIsNone(self.store.get(self.config, "claude", "root"))
            refused = self.request_summary(origin="press")
            self.assertEqual(403, refused._send.call_args.args[2])
            answer = json.loads(refused._send.call_args.args[0])
            self.assertEqual("model-calls-paused", answer["reason"])
            self.assertFalse(answer["summaries"]["consent"])
            self.assertEqual(1, len(replies.prompts))

    def test_a_person_pausing_from_a_shell_stops_the_running_summary(self) -> None:
        # After Pause model calls no session summary call is made until Resume model calls.
        entered, release = threading.Event(), threading.Event()
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
        ):
            self.request_summary(origin="press")
            self.assertTrue(entered.wait(WAIT_SEC))
            try:
                httpd = make_server(application=self.application)
                thread = serve_until_closed(httpd)
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0, terminal_client.run_pause_model_calls(port=httpd.server_port)
                        )
                finally:
                    httpd.shutdown()
                    thread.join(timeout=30)
            finally:
                release.set()
            wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
            self.assertEqual("model-calls-paused", self.state.summary_jobs["claude:root"].reason)
            self.assertEqual(1, len(replies.prompts))
            self.assertIsNone(self.store.get(self.config, "claude", "root"))
            refused = self.request_summary(origin="press")
            self.assertEqual(403, refused._send.call_args.args[2])
            answer = json.loads(refused._send.call_args.args[0])
            self.assertEqual("model-calls-paused", answer["reason"])
            self.assertFalse(answer["summaries"]["consent"])
            self.assertEqual(1, len(replies.prompts))


class ProjectSelectorTest(unittest.TestCase):
    def test_reader_using_an_old_label_cannot_save_it_as_a_project_key(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            config = make_config(state_home=root, state_dir=Path(root), home=root)
            old = "team/" + "gh" + "p_" + "Q" * 36
            label = runtime_sessions.project_from_cwd(config, "/" + old)
            row = runtime_sessions.base_session("claude", "sid", label)
            row.update(active=True, state="working", last_activity=5000, own_activity=5000)
            app = test_history.stub_application(config, [row], [], lane=False)
            server = make_server(application=app)
            thread = serve_until_closed(server)
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            with mock.patch.object(runtime_io, "atomic_write_owner_only") as write:
                for project in (old, label):
                    query = urlencode({"project": project, "session": "claude:sid"})
                    reply = terminal_client.get(server.server_port, "/api/project-context?" + query)
                    self.assertEqual(200, reply.status)
                    if project == label:
                        self.assertTrue(
                            reply.data["sources"]["summary"].get("reason") != "session_not_matched"
                        )
                keys = [
                    json.loads(call.args[1])["projects"]
                    for call in write.call_args_list
                    if str(call.args[0]) == semantic_history.store_path(config)
                ]
                self.assertTrue(any(label in item for item in keys))
                self.assertTrue(all(old not in item for item in keys))
