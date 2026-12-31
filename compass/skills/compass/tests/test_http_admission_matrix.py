"""All dispatch routes meet the same admission classes over the shared socket harness."""

from __future__ import annotations

import ast
import dataclasses
import http.client
import itertools
import json
import os
import random
import socket
import string
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock
from urllib.parse import urlencode

from compass_runtime import (
    annotation_records,
    events,
    http_api,
    http_intent,
    interaction_prototype,
    observation,
    project_context,
    reading_policy,
    transcript_lookup,
)
from compass_runtime import annotations as annotation_store
from compass_runtime.plan.tracker_refresh import TrackerRefresh
from compass_runtime.redaction import patterns, rows

from .support import (
    RuntimeTestCase,
    build_app,
    handler_bodies,
    handler_classes,
    make_server,
    poll_fast,
    saturated_server,
)
from .test_interaction_prototype import FakeTmuxAdapter

GET = {
    "/",
    "/assets/xterm.js",
    "/assets/xterm.css",
    "/api/data",
    "/api/plan",
    "/api/session",
    "/api/live-monitor",
    "/api/auto-steer",
    "/api/summary",
    "/api/sessions",
    "/api/observe",
    "/api/project-context",
    "/api/session-record",
    "/api/reading-long-plan",
    "/api/paseo/session",
    "/api/paseo/checks",
    "/api/reading-long-history",
    "/api/overlays",
    "/api/cleared",
    "/api/annotations",
    "/api/settings",
    "/api/stream",
    "/api/health",
    "/api/ask/MATRIX",
    "/api/interaction/origin",
    "/api/interaction/state",
    "/api/interaction/view",
    "/api/interaction/stream",
}
POST = {
    "/api/shutdown",
    "/api/usage",
    "/api/usage/claude",
    "/api/dismiss",
    "/api/tripwire",
    "/api/annotate",
    "/api/direction",
    "/api/correction",
    "/api/correction/copied",
    "/api/reading",
    "/api/reading/cancel",
    "/api/reading-long-discard",
    "/api/goal/find",
    "/api/live-monitor",
    "/api/auto-steer",
    "/api/auto-steer/offer",
    "/api/auto-steer/claim",
    "/api/auto-steer/confirm",
    "/api/summary",
    "/api/summary/cancel",
    "/api/summary/delete",
    "/api/focus",
    "/api/ask",
    "/api/ask/withdraw",
    "/api/answer",
    "/api/notify",
    "/api/lane",
    "/api/settings",
    *{
        f"/api/interaction/{operation}"
        for operation in (
            "register",
            "renew",
            "probe-unregistered",
            "probe-spoofed",
            "control",
            "input",
            "expire",
            "disconnect",
            "reconnect",
            "reset",
        )
    },
    *{
        f"/api/events/{harness}"
        for harness in (
            "claude",
            "codex",
            "antigravity",
            "gemini",
            "opencode",
            "pi",
            "omp",
            "droid",
            "qwen",
        )
    },
}
ROWS = [
    (method, path) for method, paths in (("GET", GET), ("POST", POST)) for path in sorted(paths)
]
# Only these document reads deliberately inherit do_GET's navigation relaxation.
NAVIGATION_READS = {"/", "/api/data", "/api/health"}
# The operator explicitly exposes these board reads with --host/--allow-host.
REMOTE_READS = {
    "/",
    "/api/data",
    "/api/health",
    "/api/overlays",
    "/api/cleared",
    "/api/annotations",
    "/api/settings",
    "/api/project-context",
    "/api/session-record",
    "/api/stream",
}

REMOTE_RESULTS = {
    ("GET", "/api/ask/MATRIX"): 404,  # No question with this id, not an admission failure.
    ("POST", "/api/annotate"): 400,
    ("POST", "/api/answer"): 200,
    ("POST", "/api/ask"): 400,
    ("POST", "/api/ask/withdraw"): 200,
    ("POST", "/api/dismiss"): 200,
    ("POST", "/api/focus"): 403,  # Capability remains required on a remote board.
    ("POST", "/api/lane"): 400,
    ("POST", "/api/notify"): 200,
    ("POST", "/api/shutdown"): 200,
    ("POST", "/api/tripwire"): 400,
    ("POST", "/api/usage"): 200,
    # Loopback only: the status line that forwards Claude's quota always runs on this machine.
    ("POST", "/api/usage/claude"): 403,
    **{("POST", f"/api/events/{harness}"): 403 for harness in events.IDENTITY_NORMALIZERS},
}
VALID_DISCARD = {
    "harness": "claude",
    "sid": "11111111-2222-3333-4444-555555555555",
    "job": "a" * 32,
    "press": True,
    "observer_model": 1,
}


def interaction_suffixes(operation: ast.FunctionDef) -> set[str]:
    suffixes: set[str] = set()
    for item in ast.walk(operation):
        if isinstance(item, ast.Dict):
            suffixes.update(
                key.value
                for key in item.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            )
        if isinstance(item, ast.Compare):
            suffixes.update(
                value.value
                for value in ast.walk(item)
                if isinstance(value, ast.Constant) and isinstance(value.value, str)
            )
    return suffixes


def dispatched_routes(source: str) -> set[tuple[str, str]]:
    tree = ast.parse(source)
    methods = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    routes: set[tuple[str, str]] = set()
    for name, verb in (("do_GET", "GET"), ("_get_api", "GET"), ("do_POST", "POST")):
        for node in ast.walk(methods[name]):
            if isinstance(node, ast.Dict):
                routes.update(
                    (verb, key.value)
                    for key in node.keys
                    if isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and key.value.startswith("/")
                )
            if isinstance(node, ast.Compare):
                routes.update(
                    (verb, value.value)
                    for value in ast.walk(node)
                    if isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and value.value.startswith("/")
                )
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "startswith"
            ):
                prefix = ast.literal_eval(node.args[0])
                if prefix == "/assets/":
                    asset = methods["_interaction_asset"]
                    routes.update(
                        (verb, key.value)
                        for item in ast.walk(asset)
                        if isinstance(item, ast.Dict)
                        for key in item.keys
                        if isinstance(key, ast.Constant) and isinstance(key.value, str)
                    )
                elif prefix == "/api/events/":
                    routes.update(
                        (verb, prefix + harness) for harness in events.IDENTITY_NORMALIZERS
                    )
                elif prefix == "/api/interaction/":
                    operation = methods[
                        "_interaction_get" if verb == "GET" else "_interaction_post"
                    ]
                    routes.update(
                        (verb, prefix + suffix) for suffix in interaction_suffixes(operation)
                    )
                else:
                    routes.add((verb, prefix + "MATRIX"))
    return routes


def defined_names(body: ast.ClassDef | ast.If) -> set[str]:
    """Every name a class body, or the type-checking block inside one, defines or declares."""
    names: set[str] = set()
    for node in body.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {
                found.id
                for target in targets
                for found in ast.walk(target)
                if isinstance(found, ast.Name)
            }
    return names


def owned_names(cls: type) -> set[str]:
    """Every name a class holds at run time, however its body bound it."""

    class Plain:
        """What Python itself puts in any class like these."""

        kept: int
        if TYPE_CHECKING:
            declared: int

    return set(vars(cls)) - set(vars(Plain))


class AdmissionInventoryTest(unittest.TestCase):
    def test_membership_and_reversed_route_additions_require_matrix_rows(self) -> None:
        source = Path(http_api.__file__).read_text()
        for condition in (
            'url.path in ("/api/new-a", "/api/new-b")',
            'url.path in {"/api/new-a", "/api/new-b"}',
            '"/api/new-a" == url.path',
        ):
            with self.subTest(condition=condition):
                mutated = source.replace(
                    'if url.path.startswith("/api/ask/"):',
                    f"if {condition}:\n            self._health()\n            return True\n"
                    '        if url.path.startswith("/api/ask/"):',
                    1,
                )
                additions = dispatched_routes(mutated) - set(ROWS)
                expected = {("GET", "/api/new-a")}
                if " in " in condition:
                    expected.add(("GET", "/api/new-b"))
                self.assertEqual(expected, additions)
        for condition in (
            'route in ("new-a", "new-b")',
            'route in {"new-a", "new-b"}',
            '"new-a" == route',
        ):
            with self.subTest(condition=condition):
                mutated = source.replace('route == "origin"', condition, 1)
                additions = dispatched_routes(mutated) - set(ROWS)
                self.assertIn(("GET", "/api/interaction/new-a"), additions)
                if " in " in condition:
                    self.assertIn(("GET", "/api/interaction/new-b"), additions)

    def test_every_dispatch_arm_has_a_matrix_row(self) -> None:
        self.assertEqual(set(ROWS), dispatched_routes(Path(http_api.__file__).read_text()))

    def test_a_route_group_cannot_answer_for_admission_or_dispatch(self) -> None:
        core = http_api._RequestHandler
        self.assertGreater(len(handler_classes()), 2)
        # What decides whether a request is admitted, and where it goes, stays in one file.
        self.assertLessEqual(
            {
                "parse_request",
                "handle",
                "do_GET",
                "do_POST",
                "_get_api",
                "_interaction_get",
                "_interaction_post",
                "_interaction_asset",
                "_focus",
                "_events",
                "_local_ok",
                "_host_admitted",
                "_loopback_resource_ok",
                "_reader_resource_ok",
                "_loopback_read_ok",
                "_resource_admitted",
                "_refuse_resource",
                "_post_admission_refusal",
                "_read_body",
                "_reject",
                "_send",
                "_single_admission_headers",
                "_direct_loopback",
                "_proxied",
                "_signed_in_reader",
                "_name_allowed",
                "_allowed_origin_ok",
                "_address_origin_ok",
                "_request_target_ok",
                "_is_document_navigation",
                "_is_frame_navigation",
                "_tunnel_port_mismatch",
                "_framed_request",
                "_drain_body",
                "_refuse_transfer_coding",
            },
            owned_names(core),
        )
        library = set(dir(BaseHTTPRequestHandler))
        owner: dict[str, str] = {}
        for cls in handler_classes():
            for name in owned_names(cls):
                with self.subTest(group=cls.__name__, name=name):
                    # Inheritance picks one of two definitions without a word.
                    self.assertNotIn(name, owner)
                    owner[name] = cls.__name__
                    if cls is not core:
                        # A group with its own `do_PUT` would answer a verb nothing here reads.
                        self.assertFalse(name.startswith("do_"))
                        self.assertNotIn(name, library)

    def test_every_step_a_route_group_may_call_exists_on_the_handler(self) -> None:
        declared = {
            name
            for node in handler_bodies()["RouteBase"].body
            if isinstance(node, ast.If)
            for name in defined_names(node)
        }
        self.assertLessEqual({"_local_ok", "_send", "_reject"}, declared)
        self.assertEqual(
            [], sorted(name for name in declared if not hasattr(http_api._RequestHandler, name))
        )

    def test_a_new_route_or_prefix_operation_requires_a_row(self) -> None:
        source = Path(http_api.__file__).read_text()
        for old, new, route in (
            ('"/api/data": self._data', '"/api/forgotten": self._data', ("GET", "/api/forgotten")),
            ('startswith("/api/ask/")', 'startswith("/api/new/")', ("GET", "/api/new/MATRIX")),
            (
                '"register": self._interaction_register',
                '"forgotten": self._interaction_register',
                ("POST", "/api/interaction/forgotten"),
            ),
            ('route == "origin"', 'route == "forgotten"', ("GET", "/api/interaction/forgotten")),
        ):
            with self.subTest(route=route):
                self.assertIn(route, dispatched_routes(source.replace(old, new)))


class HttpAdmissionMatrixTest(RuntimeTestCase):
    def setUp(self) -> None:
        super().setUp()
        app = build_app()
        app.config = dataclasses.replace(
            app.config,
            allowed_hosts=("board.example",),
            login_proxy="exe.dev",
            allowed_users=("reader@example.com",),
        )
        self.coordinator = observation.Observation(app)
        self.httpd = make_server(application=app, observation=self.coordinator)
        self.httpd.bound_host = "0.0.0.0"
        self.httpd.interaction_prototype = interaction_prototype.InteractionPrototype(
            FakeTmuxAdapter()
        )
        self.thread = threading.Thread(target=poll_fast(self.httpd), daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self) -> None:
        self.httpd.application.state.streams.close_all()
        self.coordinator.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(2)

    @staticmethod
    def tunnel_headers(port: int, kind: str) -> list[tuple[str, str]]:
        local_port = 1 if port == 65535 else port + 1
        origin = f"http://127.0.0.1:{local_port}"
        extra = {
            "tunnel-proxy": [("Forwarded", "for=192.0.2.10")],
            "tunnel-duplicate": [("Origin", origin)],
        }.get(kind, [])
        return [("Host", f"127.0.0.1:{local_port}"), ("Origin", origin), *extra]

    def request(
        self, method: str, path: str, kind: str, payload: Any = None, *, after_health: bool = False
    ) -> int:
        port = self.httpd.server_port
        headers = [("Host", f"127.0.0.1:{port}")]
        extra = {
            "local-navigation": [
                ("Sec-Fetch-Site", "same-origin"),
                ("Sec-Fetch-Mode", "navigate"),
                ("Sec-Fetch-Dest", "document"),
            ],
            "navigation": [
                ("Sec-Fetch-Site", "cross-site"),
                ("Sec-Fetch-Mode", "navigate"),
                ("Sec-Fetch-Dest", "document"),
            ],
            "cross-port": [
                ("Sec-Fetch-Site", "same-site"),
                ("Sec-Fetch-Mode", "no-cors" if method == "GET" else "cors"),
                ("Sec-Fetch-Dest", "empty"),
            ],
            "cross-port-cors": [
                ("Sec-Fetch-Site", "same-site"),
                ("Sec-Fetch-Mode", "cors"),
                ("Sec-Fetch-Dest", "empty"),
            ],
            "duplicate": [("Host", f"127.0.0.1:{port}")],
            "proxy": [("Forwarded", "for=192.0.2.10")],
            "transfer": [("Transfer-Encoding", "chunked")],
            "malformed": [("Bad ", "value")],
            # Another local port's frame is the same site and sends no Origin.
            "iframe": [("Sec-Fetch-Site", "same-site"), ("Sec-Fetch-Dest", "iframe")],
            "frame": [("Sec-Fetch-Site", "same-site"), ("Sec-Fetch-Dest", "frame")],
            "stale-capability": [("X-Compass-Capability", "old-process-capability")],
        }
        headers += extra.get(kind, [])
        if kind.startswith("duplicate-"):
            name = kind.removeprefix("duplicate-")
            value = {
                "Origin": f"http://127.0.0.1:{port}",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
            }[name]
            headers += [(name, value), (name, value)]
        if kind == "cross-port-cors" or (kind == "cross-port" and method == "POST"):
            # CORS requests carry Origin; no-cors script/image GETs need not.
            headers += [("Origin", f"http://127.0.0.1:{1 if port == 65535 else port + 1}")]
        if kind.startswith("tunnel"):
            headers = self.tunnel_headers(port, kind)
        named = [("Host", "board.example"), ("Origin", "https://board.example")]
        # What a hosted login proxy forwards: the allowed name, its HTTPS origin and the
        # X-Forwarded-* trio, from a loopback peer.
        forwarded = [
            ("X-Forwarded-For", "192.0.2.10"),
            ("X-Forwarded-Proto", "https"),
            ("X-Forwarded-Host", "board.example"),
        ]
        # The board's own fetch sends same-origin fetch metadata, which a signed-in reader needs.
        board_fetch = [("Sec-Fetch-Site", "same-origin")]
        signed_in = [*board_fetch, ("X-ExeDev-Email", "reader@example.com")]
        headers = {
            "foreign": [("Host", "evil.example")],
            "lan": named,
            "allowed-name": named + board_fetch,
            "login-proxy": named + forwarded,
            "signed-in": named + forwarded + signed_in,
            "signed-in-remote": named + signed_in,
            "signed-in-unlisted": (
                named + forwarded + board_fetch + [("X-ExeDev-Email", "other@example.com")]
            ),
            "signed-in-no-fetch-metadata": (
                named + forwarded + [("X-ExeDev-Email", "reader@example.com")]
            ),
        }.get(kind, headers)
        if path == "/api/interaction/stream":
            headers += [
                ("Upgrade", "websocket"),
                ("Connection", "Upgrade"),
                ("Sec-WebSocket-Key", "dGhlIHNhbXBsZSBub25jZQ=="),
                ("Sec-WebSocket-Version", "13"),
            ]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        original = http_api._RequestHandler.__init__

        def handler(instance: Any, request: Any, address: Any, server: Any) -> None:
            original(
                instance,
                request,
                ("192.0.2.10", address[1]) if kind in {"lan", "signed-in-remote"} else address,
                server,
            )

        body = json.dumps(VALID_DISCARD).encode() if path == "/api/reading-long-discard" else b"[]"
        if payload is not None:
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        length = ("Content-Length", str(len(body)) if method == "POST" else "0")
        headers += {"missing-length": [], "repeated-length": [length, length]}.get(kind, [length])
        # Peer injection changes only the address the real socket handler sees; binding stays
        # loopback; the request still crosses the real parser and dispatch gates.
        try:
            with (
                mock.patch.object(http_api._RequestHandler, "__init__", handler),
                mock.patch.object(self.httpd, "shutdown"),
            ):
                if after_health:
                    plugin = {"X-Compass-Client": "paseo", "Connection": "keep-alive"}
                    conn.request("GET", "/api/health", headers=plugin)
                    health = conn.getresponse()
                    self.assertTrue(json.loads(health.read())["ok"])
                    self.assertIsNotNone(conn.sock)
                    conn.auto_open = 0
                    headers.extend(plugin.items())
                conn.putrequest(method, path, skip_host=True)
                for name, value in headers:
                    conn.putheader(name, value)
                conn.endheaders(body if method == "POST" else None)
                response = conn.getresponse()
                if path != "/api/stream":
                    self.last_body = response.read()
                return response.status
        finally:
            conn.close()

    def check_class(self, kind: str) -> None:
        differences = []
        for method, path in ROWS:
            expected = 403
            if kind == "navigation" and method == "GET" and path in NAVIGATION_READS:
                expected = 200
            if kind in {"lan", "cross-port"} and method == "GET" and path in REMOTE_READS:
                expected = {
                    "/api/overlays": 200,
                    "/api/project-context": 400,
                    "/api/session-record": 400,
                }.get(path, 200)
            if kind == "cross-port" and (method, path) == ("GET", "/api/ask/MATRIX"):
                expected = 404
            if kind == "lan":
                # SECURITY.md explicitly accepts remote board writes under an operator's
                # nondefault bind. Empty invalid bodies prove admission without changing data.
                expected = REMOTE_RESULTS.get((method, path), expected)
            status = self.request(method, path, kind)
            if status != expected:
                differences.append(f"{kind} {method} {path}: expected {expected}, got {status}")
        self.assertEqual([], differences, "\n".join(differences))

    def test_a_reader_gets_a_masked_project_selector_on_every_admitted_read(self) -> None:
        body = "Q" * 20
        value = "sk_" + "test_" + body
        for kind, expected in (
            ("direct", 200),
            ("cross-port", 200),
            ("lan", 200),
            ("navigation", 403),
        ):
            for index, selector in enumerate(
                (
                    value,
                    "team/" + value,
                    "team-" + value,
                    "team%2D" + value,
                    "team&#45;" + value,
                    "team-\u200b" + value,
                    'team "' + value + '". Next sentence.',
                    value + "\r\nNext sentence.",
                )
            ):
                with self.subTest(kind=kind, variant=index):
                    path = "/api/project-context?" + urlencode({"project": selector})
                    self.assertEqual(expected, self.request("GET", path, kind))
                    self.assertFalse(body.encode() in self.last_body)
                    if expected == 200:
                        shown = json.loads(self.last_body)["project"]
                        self.assertTrue("REDACTED" in shown)
                        if selector.endswith("Next sentence."):
                            self.assertTrue(shown.endswith("Next sentence."))
        path = "/api/project-context?project=team-repo"
        self.assertEqual(200, self.request("GET", path, "direct"))
        self.assertEqual("team-repo", json.loads(self.last_body)["project"])

    def test_a_reader_gets_an_unavailable_record_without_echoing_a_private_selector(self) -> None:
        body = "Q" * 20
        for kind, expected in (
            ("direct", 200),
            ("cross-port", 200),
            ("lan", 200),
            ("navigation", 403),
        ):
            for i, selector in enumerate(
                (
                    "Cookie: id=" + body,
                    "team-X-API-Key: " + body,
                    "Authorization: Bearer " + body,
                    "claude:password=" + body,
                    "claude:team-Cookie: id=" + body,
                    "claude:team%2DAuthorization%3A+Bearer+" + body,
                    "claude:team-sk<b>_test_" + body,
                    "claude:team-sk\u200b_test_" + body,
                    "claude:--token " + body,
                    "claude:https://u:" + body + "@h/x",
                    "gh" + "p_" + "Q" * 36 + ":sid",
                    'claude:prefix "Bearer ' + body + '"\r\nNext sentence.',
                )
            ):
                with self.subTest(kind=kind, shape=i):
                    path = "/api/session-record?" + urlencode(
                        {"project": "team", "session": selector}
                    )
                    self.assertEqual(expected, self.request("GET", path, kind))
                    self.assertFalse(body.encode() in self.last_body)
                    if expected == 200:
                        page = json.loads(self.last_body)
                        self.assertEqual("unavailable", page["state"])
                        self.assertTrue("REDACTED" in str(page["session"]))
                        if selector.endswith("Next sentence."):
                            self.assertTrue(page["session"]["sid"].endswith("Next sentence."))
        path = "/api/session-record?project=team&session=codex:a:b"
        self.assertEqual(200, self.request("GET", path, "direct"))
        self.assertEqual("a:b", json.loads(self.last_body)["session"]["sid"])

    def selector_answers(self, selector: str) -> list[tuple[str, str]]:
        """Both routes' copies of one selector, each checked to be the only one."""
        answers = []
        for route, field in (
            ("/api/session-record?", "session"),
            ("/api/project-context?", "focus"),
        ):
            path = route + urlencode({"project": "team", "session": selector})
            self.assertEqual(200, self.request("GET", path, "direct"))
            shown = json.loads(self.last_body)[field]
            answers.append((shown["harness"], shown["sid"]))
        return answers

    def test_a_reader_never_gets_a_cookie_back_from_an_unmatched_selector(self) -> None:
        body = "violet" + str(742815) + "Kappa"
        joins = (
            ":",
            ": ",
            " : ",
            "%3A",
            "&#58;",
            "%253A%20",
            ':"',
            ": '",
            "\u200b:",
            "\uff1a",
            ":\r\n",
            ":\r\n ",
            ":\n\t",
            ":\u2028 ",
            "%3A%0D%0A%20",
            ":\r\n\r\n ",
            ": id=\r\n ",
            ":\r\n id=",
            ":\r\n a=1; id=",
            ": a=1;\r\n id=",
            ": a=1\r\n id=",
            ": a=1;\r\nid=",
            ": id=\r\n",
            ", ",
            ":a%20",
            "=",
        )
        cues = [
            (cue, join)
            for cue in ("Cookie", "claude:Cookie", "claude:x\r\nset-cookie")
            for join in joins
            # A selector needs its own colon.
            if ":" in cue + join
        ]
        cues += [
            (cue, ":")
            for cue in (
                "a Cookie",
                "team_cookie",
                "claude:team-Cookie",
                "claude:Coo<b>kie",
                "claude:myCookie",
            )
        ]
        cues += [("claude:Coo<!--note-->kie", ":\r\n "), ('claude:{"cookie"', ':"')]
        for cue, join in cues:
            for tail in ("", ". Next sentence.", "\r\nNext sentence."):
                selector = cue + join + body + tail
                for route, shown in enumerate(self.selector_answers(selector)):
                    with self.subTest(cue=cue, join=join, tail=tail, route=route):
                        self.assertFalse(body in ":".join(shown))
                        self.assertFalse(body.encode() in self.last_body)
                        self.assertTrue("REDACTED" in ":".join(shown))
                        # An escaped space can belong to the value. A cookie that
                        # starts in the first half already hid the whole second half.
                        if join != ":a%20" and cue != "Cookie":
                            self.assertTrue(shown[1].endswith(tail.lstrip(".")))

    def test_a_reader_never_gets_a_random_cookie_back_from_an_unmatched_selector(self) -> None:
        pick = random.Random(1936)
        for size, letters in itertools.product(
            (7, 8, 11, 12, 16, 23, 24),
            (
                string.ascii_letters + string.digits,
                string.ascii_lowercase + string.digits,
                string.hexdigits.lower(),
                string.ascii_letters,
            ),
        ):
            # The last two characters rule out a value that is one plain word.
            body = "".join(pick.choices(letters, k=size - 2)) + ("7q" if "7" in letters else "Qz")
            for cue in (
                "Cookie:",
                "Cookie: ",
                "Cookies:",
                "Set-Cookie:",
                "Set-Cookie2: ",
                "Cookie:\r\n ",
                "Cookie=",
                "Cookie%3A",
                "Cookie:<br>\r\n",
                "Cookie:<br />\r\n",
                "Cookie: id=<br/>\r\n",
                "Cookie:<p>\r\n",
                "Cookie:&lt;br&gt;\r\n",
            ):
                pad = "==" * (size % 2)
                selector = "claude:" + cue + body + pad + "\r\nNext sentence."
                for shown in self.selector_answers(selector):
                    with self.subTest(size=size, letters=letters[:12], cue=cue):
                        self.assertFalse(body in shown[1])
                        self.assertTrue(shown[1].endswith("\r\nNext sentence."))

    def test_a_reader_never_gets_a_lone_capitalised_word_back_as_a_cookie(self) -> None:
        for shown in self.selector_answers("claude:Cookie:Marigold"):
            self.assertFalse("Marigold" in shown[1])
        for shown in self.selector_answers("claude:Cookie: Notes and docs"):
            self.assertEqual("Cookie: Notes and docs", shown[1])

    def test_a_reader_gets_neither_half_of_a_value_back_when_the_colon_joins_them(self) -> None:
        body = "violet" + str(742815)
        code = "Zq7w" + "R4x"
        word = "correcthorse" + "battery"
        for selector in (
            ">" + body + ",Authorization:\r\n" + code + ":" + word,
            ">" + body + "&Authorization:\r\n " + code + ":" + word,
            "->" + body + ",Authorization:\r\n" + code + ":" + word,
            "Cookie%3A" + body + " Authorization:" + word,
            "Cookie=" + body + " api_key:" + word,
        ):
            # The first colon splits a selector, so ask for the two halves themselves.
            harness, _, sid = selector.rpartition(":")
            shown = project_context.masked_focus((harness, sid))
            self.assertFalse(any(part in ":".join(shown) for part in (body, code, word)))
            self.assertEqual(patterns.SECRET_MARKER, shown[1])
        # Here only the reading without the masks for a clipped label tells them apart.
        focus = ("; " + body + "\r\nindigo-token=:", ">\nAuthorization:\r\n\n" + "hunter" + "2x")
        self.assertEqual(patterns.SECRET_MARKER, project_context.masked_focus(focus)[1])

    def test_a_reader_never_gets_a_cookie_value_that_the_selector_colon_splits(self) -> None:
        body = "violet" + str(742815)
        for selector in ("Cookie%3A" + body + ":x", "Cookie%3A" + body + ":" + body):
            for shown in self.selector_answers(selector):
                self.assertFalse(body in ":".join(shown))

    def test_a_reader_keeps_the_text_around_a_masked_selector_cookie(self) -> None:
        body = "violet" + str(742815) + "Kappa"
        mark = patterns.SECRET_MARKER
        for sid, expected in (
            ("Cookie:" + body + ". Next sentence.", "Cookie:" + mark + ". Next sentence."),
            ("Cookie:\r\n id=" + body, "Cookie:\r\n id=" + mark),
            ("Cookie: notes; " + body + "; docs", "Cookie: notes; " + mark + "; docs"),
            ("Cookie: theme=dark; ga4=" + body, "Cookie: theme=" + mark + "; ga4=" + mark),
            # The name of a pair can be part of the value, and so can an escape.
            ("Cookie:" + body + "=" + body, "Cookie:" + mark),
            ("Cookie:indigo%20" + body, "Cookie:" + mark),
        ):
            for shown in self.selector_answers("claude:" + sid):
                with self.subTest(expected=expected):
                    self.assertTrue(shown == ("claude", expected))
        for shown in self.selector_answers("Cookie%3Ahunter:" + body):
            self.assertTrue(shown[0] == "Cookie%3A" + mark and body not in shown[1])

    def test_a_reader_never_gets_a_wrapped_cookie_pair_made_of_words(self) -> None:
        for wrap in (
            ":\r\n id=",
            ": id=\r\n ",
            ": id=\r\n",
            ":\r\n a=1;\r\n id=",
            ":\r\n a=1;\r\nid=",
        ):
            for cue in ("claude:Cookie", "claude:Set-Cookie2"):
                selector = cue + wrap + "hunter\r\nNext sentence."
                for shown in self.selector_answers(selector):
                    self.assertFalse("hunter" in shown[1])
                    self.assertTrue(shown[1].endswith("\r\nNext sentence."))

    def test_a_reader_still_reads_an_ordinary_unmatched_selector(self) -> None:
        for sid in (
            "Cookie: notes",
            "Cookie:recipe-guide",
            "cookie=roles",
            "Cookie: notes\r\nbuild a1b2c3d4e5f6",
            "Cookie: notes for k8s and v1.2.3",
            "Cookie: 東京",
            "cookies: size=large",
            "Cookie: a; theme=dark",
            "myCookie: id=notes",
            "Set-Cookie: notes; docs guide",
            "cookiecutter: a1b2c3d4e5f6",
        ):
            for shown in self.selector_answers("claude:" + sid):
                with self.subTest(sid=sid):
                    self.assertEqual(("claude", sid), shown)

    def test_a_reader_opens_a_session_whose_id_reads_like_a_cookie(self) -> None:
        sid = "Cookie:" + "violet" + str(742815)
        row = {"harness": "claude", "sid": sid, "project": "team"}
        board = json.dumps({"sessions": [row]}).encode()
        path = "/api/session-record?" + urlencode({"project": "team", "session": "claude:" + sid})
        with (
            mock.patch.object(
                type(self.httpd.application), "collect_json", return_value=(1, board)
            ),
            mock.patch.object(
                transcript_lookup, "resolve_transcript", return_value=None
            ) as resolve,
        ):
            self.assertEqual(200, self.request("GET", path, "direct"))
        self.assertTrue(resolve.called)
        self.assertTrue(json.loads(self.last_body)["session"]["sid"] == sid)

    def test_a_reader_gets_no_private_selector_when_two_sessions_share_it(self) -> None:
        body = "Q" * 20
        row = {"harness": "claude", "sid": "team-X-API-Key: " + body, "project": "team"}
        board = json.dumps({"sessions": [row, row]}).encode()
        path = "/api/session-record?" + urlencode(
            {"project": "team", "session": "claude:" + row["sid"]}
        )
        with mock.patch.object(
            type(self.httpd.application), "collect_json", return_value=(1, board)
        ):
            self.assertEqual(200, self.request("GET", path, "direct"))
        page = json.loads(self.last_body)
        self.assertEqual("unavailable", page["state"])
        self.assertTrue(
            body.encode() not in self.last_body and "REDACTED" in page["session"]["sid"]
        )

    def test_a_reader_opens_a_matched_record_under_its_own_id(self) -> None:
        raw = "sk_" + "test_" + "Q" * 20
        masked = rows.redact_project_label(raw)
        for published, asked, opened in (
            (raw, raw, True),
            (masked, masked, True),
            (masked, raw, False),
        ):
            row = {"harness": "claude", "sid": published, "project": "team"}
            board = json.dumps({"sessions": [row]}).encode()
            path = "/api/session-record?" + urlencode(
                {"project": "team", "session": "claude:" + asked}
            )
            with (
                self.subTest(opened=opened, masked=published == masked),
                mock.patch.object(
                    type(self.httpd.application), "collect_json", return_value=(1, board)
                ),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=None
                ) as resolve,
            ):
                self.assertEqual(200, self.request("GET", path, "direct"))
                self.assertEqual(opened, resolve.called)
                sid = json.loads(self.last_body)["session"]["sid"]
                self.assertTrue(sid == published)

    def test_a_reader_gets_only_masked_copies_of_an_unmatched_focus(self) -> None:
        body = "Q" * 20
        value = "sk_" + "test_" + body
        for kind, expected in (
            ("direct", 200),
            ("cross-port", 200),
            ("lan", 200),
            ("navigation", 403),
        ):
            for i, (cue, prefix, tail) in enumerate(
                (
                    ("Cookie", " id=", ""),
                    ("team-Cookie", " id=", ""),
                    ("X-API-Key", " ", ""),
                    ("team-X-API-Key", " ", ""),
                    ("Authorization", " ", ""),
                    ("Authorization", " Bearer ", ""),
                    ("password", "", ""),
                    ("api_key", "", ""),
                    ("token", "", ""),
                    ("https", "//user:", "@host/x"),
                )
            ):
                with self.subTest(kind=kind, join=i):
                    session = cue + ":" + prefix + body + tail
                    path = "/api/project-context?" + urlencode(
                        {"project": "team", "session": session}
                    )
                    self.assertEqual(expected, self.request("GET", path, kind))
                    self.assertFalse(body.encode() in self.last_body)
                    if expected == 200:
                        focus = json.loads(self.last_body)["focus"]
                        self.assertTrue("REDACTED" in focus["sid"])
                        self.assertFalse(focus["observed"])
            for i, value_part in enumerate(
                (
                    value,
                    "team-" + value,
                    "repo%2Dsk<b>_test_" + body,
                    "repo&#45;sk\u200b_test_" + body,
                    value + "\r\nNext sentence.",
                    'prefix "' + value + '". Next sentence.',
                )
            ):
                for part, session in (
                    ("harness", value_part + ":example"),
                    ("sid", "claude:" + value_part),
                ):
                    with self.subTest(kind=kind, variant=i, field=part):
                        path = "/api/project-context?" + urlencode(
                            {"project": "team", "session": session}
                        )
                        self.assertEqual(expected, self.request("GET", path, kind))
                        self.assertFalse(body.encode() in self.last_body)
                        if expected == 200:
                            result = json.loads(self.last_body)
                            shown = result["focus"][part]
                            self.assertTrue("REDACTED" in shown)
                            if value_part.endswith("Next sentence."):
                                self.assertTrue(shown.endswith("Next sentence."))
                            self.assertFalse(result["focus"]["observed"])
                            self.assertEqual(
                                "session_not_matched", result["sources"]["outline"]["reason"]
                            )
        path = "/api/project-context?project=team&session=claude:ordinary-id"
        self.assertEqual(200, self.request("GET", path, "direct"))
        self.assertEqual("ordinary-id", json.loads(self.last_body)["focus"]["sid"])

    def test_a_reader_must_pass_admission_again_on_the_verified_connection(self) -> None:
        for method, path in (("GET", "/api/paseo/checks"), ("POST", "/api/reading")):
            for kind, status in (
                ("duplicate", 403),
                ("cross-port-cors", 403),
                ("proxy", 403),
                ("local-navigation", 403),
                ("malformed", 400),
            ):
                with self.subTest(path=path, kind=kind):
                    self.assertEqual(status, self.request(method, path, kind, after_health=True))

    def test_a_reader_addressing_another_host_gets_a_refusal_and_a_closed_socket(self) -> None:
        port = self.httpd.server_port
        headers = (
            f"Host: 127.0.0.1:{port}\r\nX-Compass-Client: paseo\r\nConnection: keep-alive\r\n"
        ).encode()
        for after_health in (False, True):
            with (
                self.subTest(after_health=after_health),
                socket.create_connection(("127.0.0.1", port), timeout=2) as client,
            ):
                if after_health:
                    client.sendall(b"GET /api/health HTTP/1.1\r\n" + headers + b"\r\n")
                    with http.client.HTTPResponse(client) as health:
                        health.begin()
                        self.assertFalse(health.will_close)
                        self.assertTrue(json.loads(health.read())["ok"])
                client.sendall(
                    b"POST http://other.example/api/reading HTTP/1.1\r\n"
                    + headers
                    + b"Content-Length: 0\r\n\r\n"
                )
                with http.client.HTTPResponse(client) as response:
                    response.begin()
                    self.assertEqual(403, response.status)
                    self.assertEqual("admission-refused", json.loads(response.read())["reason"])
                    self.assertTrue(response.will_close)
                self.assertEqual(b"", client.recv(1))

    def test_a_reader_is_refused_a_foreign_address_on_every_method_the_board_answers(self) -> None:
        answered = {
            name.removeprefix("do_")
            for name in dir(http_api._RequestHandler)
            if name.startswith("do_")
        }
        for method in sorted(answered):
            for path in sorted(GET | POST):
                with self.subTest(method=method, path=path):
                    self.assertEqual(403, self.request(method, path, "foreign"))
        # A new method needs its own rows, so every admission class above reaches it too.
        self.assertEqual({method for method, _path in ROWS}, answered)

    def test_a_reader_cannot_open_a_private_read_as_a_page_of_its_own(self) -> None:
        # Typed or clicked from the board, so no cross-site rule applies to it.
        for path in (
            "/api/sessions",
            "/api/live-monitor",
            "/api/auto-steer",
            "/api/session",
            "/api/summary",
            "/api/reading-long-plan",
            "/api/reading-long-history",
        ):
            with self.subTest(path=path):
                self.assertNotEqual(403, self.request("GET", path, "direct"))
                self.assertEqual(403, self.request("GET", path, "local-navigation"))

    def test_a_status_line_receipt_is_refused_when_a_page_submits_it(self) -> None:
        self.assertEqual(200, self.request("POST", "/api/usage/claude", "local", {}))
        self.assertEqual(403, self.request("POST", "/api/usage/claude", "local-navigation", {}))

    def test_a_reader_cannot_hold_a_long_lived_read_open_from_a_frame(self) -> None:
        for path in ("/api/stream", "/api/ask/MATRIX"):
            for kind in ("iframe", "frame"):
                with self.subTest(path=path, kind=kind):
                    self.assertEqual(403, self.request("GET", path, kind))

    def test_a_reader_cannot_start_a_usage_read_by_opening_the_data_as_a_page(self) -> None:
        with mock.patch.object(self.httpd.application, "request_usage_fetch") as fetch:
            for kind in ("navigation", "local-navigation"):
                with self.subTest(kind=kind):
                    self.assertEqual(200, self.request("GET", "/api/data?usage=1", kind))
                    fetch.assert_not_called()
            self.assertEqual(200, self.request("GET", "/api/data?usage=1", "local"))
            fetch.assert_called_once_with()

    def test_a_reader_elsewhere_cannot_spend_a_goal_call_by_reading_a_project(self) -> None:
        app = self.httpd.application
        config = dataclasses.replace(
            app.config, observer_model_enabled=True, model_calls_disabled=False
        )
        path = "/api/project-context?" + urlencode(
            {"project": "team", "session": "claude:x", "refresh": "1", "observer_model": "1"}
        )
        # The stop is raised before any model is reached, so no kind here can start one.
        with (
            mock.patch.object(app, "config", config),
            mock.patch.object(
                reading_policy,
                "goal_call",
                side_effect=reading_policy.GoalStoppedError("store-unavailable"),
            ) as goal_call,
        ):
            for kind in ("lan", "cross-port", "login-proxy", "local-navigation"):
                with self.subTest(kind=kind):
                    self.assertEqual(200, self.request("GET", path, kind))
                    goal_call.assert_not_called()
            self.request("GET", path, "direct")
            goal_call.assert_called_once()

    def test_a_reader_cannot_navigate_to_a_panel_or_badge_even_from_the_board(self) -> None:
        for path in ("/api/paseo/session", "/api/paseo/checks"):
            with self.subTest(path):
                self.assertEqual(403, self.request("GET", path, "local-navigation"))

    def test_cross_site_top_level_navigation(self) -> None:
        self.check_class("navigation")

    def test_same_site_cross_port_no_cors_get_and_cors_post(self) -> None:
        self.check_class("cross-port")

    def test_cross_port_cors_get_rejects_origin(self) -> None:
        for path in sorted(GET):
            with self.subTest(path=path):
                self.assertEqual(403, self.request("GET", path, "cross-port-cors"))

    def test_unadmitted_reading_posts_reveal_neither_body_validity_nor_availability(self) -> None:
        paths = (
            "/api/reading",
            "/api/reading/cancel",
            "/api/reading-long-discard",
            "/api/goal/find",
        )
        config = self.httpd.application.config
        for available in (True, False):
            self.httpd.application.config = dataclasses.replace(
                config, annotations_enabled=available, annotation_body_cap_bytes=512
            )
            with mock.patch.object(
                annotation_records, "any_reading_enabled", return_value=available
            ):
                for path in paths:
                    for kind in ("lan", "proxy", "navigation"):
                        for body in (
                            b"{",
                            b"[]",
                            b"{}",
                            b"x" * 513,
                            VALID_DISCARD,
                            {"mode": "long"},
                            {"plan_binding": "bad"},
                            {"typed_action": "summary"},
                        ):
                            with self.subTest(path=path, kind=kind, body=body, available=available):
                                self.assertEqual(403, self.request("POST", path, kind, body))

    def test_an_observation_without_origin_or_fetch_metadata_is_refused(self) -> None:
        self.assertEqual(403, self.request("GET", "/api/observe", "local"))

    def test_a_different_port_tunnel_explains_why_every_action_is_refused(self) -> None:
        sentence = "For an ssh -L tunnel, the local port must match the Compass server's port."
        for path in sorted(POST):
            with self.subTest(path=path):
                self.assertEqual(403, self.request("POST", path, "tunnel"))
                self.assertIn(sentence.encode(), self.last_body)
                self.assertEqual(
                    {"ok": False, "reason": "tunnel-port-mismatch", "message": sentence},
                    json.loads(self.last_body),
                )
        for kind in ("tunnel-proxy", "tunnel-duplicate", "cross-port", "lan"):
            with self.subTest(kind=kind):
                # A different local service or a forwarding proxy earns no tunnel diagnosis.
                self.assertEqual(403, self.request("POST", "/api/reading", kind))
                self.assertNotIn(b"tunnel-port-mismatch", self.last_body)

    def test_a_remote_reader_is_told_which_actions_need_this_computer(self) -> None:
        # A remote reader passes admission and sees these buttons, so a bare 403 surfaced as a
        # failed summary or an unreadable message. Every other route keeps its own answer.
        explained = {
            "/api/auto-steer",
            "/api/correction",
            "/api/correction/copied",
            "/api/direction",
            "/api/goal/find",
            "/api/live-monitor",
            "/api/reading",
            "/api/reading-long-discard",
            "/api/reading/cancel",
            "/api/settings",
            "/api/summary",
            "/api/summary/cancel",
            "/api/summary/delete",
            "/api/usage/claude",
        }
        expected = {
            "ok": False,
            "reason": "loopback-only",
            "message": http_api.LOOPBACK_ONLY_SENTENCE,
        }
        for kind in ("login-proxy", "lan", "proxy"):
            answered = set()
            for path in sorted(POST):
                with self.subTest(kind=kind, path=path):
                    status = self.request("POST", path, kind)
                    if b"loopback-only" in self.last_body:
                        self.assertEqual(403, status)
                        self.assertEqual(expected, json.loads(self.last_body))
                        answered.add(path)
            self.assertEqual(explained, answered, kind)
        for kind in ("local", "navigation", "cross-port", "tunnel"):
            with self.subTest(kind=kind):
                self.request("POST", "/api/summary", kind)
                self.assertNotIn(b"loopback-only", self.last_body)

    def test_a_signed_in_reader_reaches_the_board_actions_and_nothing_else(self) -> None:
        # The header admits exactly the routes behind the board's own buttons. Every other route,
        # the desktop raise, the terminal, the status line's receipt and the terminal-only
        # reads among them, answers exactly as it does for the same proxy without a reader.
        reader = {
            ("POST", path)
            for path in (
                "/api/auto-steer",
                "/api/correction",
                "/api/correction/copied",
                "/api/direction",
                "/api/goal/find",
                "/api/live-monitor",
                "/api/reading",
                "/api/reading-long-discard",
                "/api/reading/cancel",
                "/api/settings",
                "/api/summary",
                "/api/summary/cancel",
                "/api/summary/delete",
            )
        } | {
            ("GET", path)
            for path in (
                "/api/auto-steer",
                "/api/live-monitor",
                "/api/reading-long-history",
                "/api/reading-long-plan",
                "/api/paseo/session",
                "/api/paseo/checks",
                "/api/summary",
            )
        }
        differences: list[str] = []
        # exe.dev's proxy reaches the default loopback bind; a proxy elsewhere needs 0.0.0.0.
        for bound in ("127.0.0.1", "0.0.0.0"):
            self.httpd.bound_host = bound
            for method, path in ROWS:
                if path == "/api/stream":
                    continue  # A stream answers 200 either way and never ends on its own.
                without = self.request(method, path, "login-proxy")
                with_reader = self.request(method, path, "signed-in")
                differences.extend(
                    f"{bound} {kind} {method} {path} differs from no reader"
                    for kind in (
                        "signed-in-remote",
                        "signed-in-unlisted",
                        "signed-in-no-fetch-metadata",
                    )
                    if self.request(method, path, kind) != without
                )
                if (method, path) in reader:
                    if without != 403 or with_reader == 403:
                        differences.append(f"{bound} {method} {path}: {without} -> {with_reader}")
                elif with_reader != without:
                    differences.append(
                        f"{bound} {method} {path} changed: {without} -> {with_reader}"
                    )
        self.assertEqual([], differences, "\n".join(differences))

    def test_a_refused_board_action_names_admission_instead_of_a_restart(self) -> None:
        for kind in ("duplicate", "cross-port", "lan", "proxy"):
            with self.subTest(kind=kind):
                self.assertEqual(403, self.request("POST", "/api/focus", kind))
                self.assertIn(b"admission-refused", self.last_body)
                body = json.loads(self.last_body)
                self.assertEqual("admission-refused", body["reason"])
                self.assertIn("direct loopback", body["message"])

    def test_an_old_focus_capability_asks_the_reader_to_reload(self) -> None:
        self.assertEqual(403, self.request("POST", "/api/focus", "stale-capability"))
        self.assertIn(b"stale-capability", self.last_body)
        body = json.loads(self.last_body)
        self.assertEqual("stale-capability", body["reason"])
        self.assertIn("Reload", body["message"])

    def test_valid_discard_rejects_lan_and_forwarding(self) -> None:
        self.assertTrue(http_api._RequestHandler._valid_long_discard(VALID_DISCARD))
        with mock.patch.object(
            http_api._RequestHandler, "_discard_long_marker", return_value=(200, True, "")
        ) as discard:
            # Positive control proves the same input can reach the eventual mutation.
            self.assertEqual(200, self.request("POST", "/api/reading-long-discard", "local"))
            discard.assert_called_once_with(VALID_DISCARD)
            discard.reset_mock()
            for kind in ("lan", "proxy"):
                with self.subTest(kind=kind):
                    self.assertEqual(403, self.request("POST", "/api/reading-long-discard", kind))
                    discard.assert_not_called()

    # A duplicate admission header is refused by the admission gate (403, as SECURITY.md says),
    # not by the header parser; only a defective header block is a 400.
    def test_group_write_uses_the_existing_annotation_admission_matrix(self) -> None:
        body = {"harness": "claude", "sid": "aaaaaaaa", "group": "Local team"}
        with mock.patch.object(annotation_store, "annotate", return_value="stored") as save:
            for kind in ("local", "lan", "navigation", "cross-port", "duplicate"):
                with self.subTest(kind=kind):
                    expected = 200 if kind in {"local", "lan"} else 403
                    self.assertEqual(expected, self.request("POST", "/api/annotate", kind, body))
                    if expected == 200:
                        self.assertEqual("Local team", save.call_args.kwargs["group"])
                    else:
                        save.assert_not_called()
                    save.reset_mock()

    def test_a_group_write_cannot_accompany_an_intent_control_action(self) -> None:
        for control in (
            {"clear": True},
            {"adopt": "latest-prompt"},
            {"add_direction": "f1"},
            {"not_accurate": True, "read_at": 100.0},
            {"settle_through": 100.0},
        ):
            with (
                self.subTest(control=control),
                mock.patch.object(annotation_store, "annotate") as save,
            ):
                self.assertFalse(http_intent._annotation_body_refused(control))
                body = {"harness": "claude", "sid": "aaaaaaaa", "group": "Local team", **control}
                self.assertEqual(400, self.request("POST", "/api/annotate", "local", body))
                save.assert_not_called()

    def test_plan_a_direct_fetch_is_admitted_and_named_or_forwarded_reads_are_refused(self) -> None:
        self.assertEqual(200, self.request("GET", "/api/plan", "direct"))
        self.assertEqual({"state": "not-configured"}, json.loads(self.last_body))
        for kind in ("lan", "allowed-name", "proxy", "signed-in"):
            with self.subTest(kind=kind):
                self.assertEqual(403, self.request("GET", "/api/plan", kind))

    @unittest.skipIf(os.name == "nt", "Plan settings require POSIX directory descriptors")
    def test_plan_tracker_scheduling_follows_direct_admission_and_run_switches(self) -> None:
        app = self.httpd.application
        with tempfile.TemporaryDirectory(dir="/tmp") as home:
            Path(home, "compass-plan.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "trackers": [
                            {
                                "provider": "github",
                                "kind": "milestone",
                                "repo": "owner/repo",
                                "number": 7,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            config = dataclasses.replace(app.config, state_home=str(Path(home).resolve()))
            # Exercise the real observation contract without finding a tracker CLI on the host.
            trackers = TrackerRefresh(environ={"PATH": config.state_home})
            with (
                mock.patch.object(app, "config", config),
                mock.patch.object(app.state, "plan_trackers", trackers),
                mock.patch.object(trackers, "observe", wraps=trackers.observe) as observe,
            ):
                for kind in (
                    "lan",
                    "allowed-name",
                    "proxy",
                    "signed-in",
                    "navigation",
                    "duplicate",
                ):
                    with self.subTest(kind=kind):
                        self.assertEqual(403, self.request("GET", "/api/plan", kind))
                observe.assert_not_called()
                self.assertEqual(200, self.request("GET", "/api/plan", "direct"))
                observe.assert_called_once()
                self.assertTrue(observe.call_args.kwargs["enabled"])
                self.assertEqual(1, len(observe.call_args.args[1]))
                self.assertEqual("refreshing", json.loads(self.last_body)["sources"][0]["reason"])
                observe.reset_mock()
                app.config = dataclasses.replace(config, plan_trackers_enabled=False)
                self.assertEqual(200, self.request("GET", "/api/plan", "direct"))
                observe.assert_called_once()
                self.assertFalse(observe.call_args.kwargs["enabled"])
                self.assertEqual("disabled", json.loads(self.last_body)["sources"][0]["reason"])
                observe.reset_mock()
                app.config = dataclasses.replace(config, plan_enabled=False)
                self.assertEqual(404, self.request("GET", "/api/plan", "direct"))
                observe.assert_not_called()

    def test_duplicate_host_is_refused_on_every_route(self) -> None:
        self.check_class("duplicate")

    def test_lan_peer_under_explicit_host_allowlist(self) -> None:
        self.check_class("lan")

    def test_other_duplicate_admission_headers_also_refuse_every_route(self) -> None:
        for header in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"):
            for method, path in ROWS:
                with self.subTest(header=header, method=method, path=path):
                    self.assertEqual(403, self.request(method, path, "duplicate-" + header))

    def test_malformed_header_blocks_are_bad_requests_on_every_route(self) -> None:
        for method, path in ROWS:
            with self.subTest(method=method, path=path):
                self.assertEqual(400, self.request(method, path, "malformed"))

    def test_forwarding_headers_cannot_reach_loopback_only_routes(self) -> None:
        protected = [("GET", path) for path in GET - REMOTE_READS - {"/api/ask/MATRIX"}]
        for method, path in protected:
            with self.subTest(method=method, path=path):
                self.assertEqual(403, self.request(method, path, "proxy"))

    def test_every_loopback_post_rejects_forwarding(self) -> None:
        remote_posts = {
            path
            for (method, path), status in REMOTE_RESULTS.items()
            if method == "POST" and status != 403
        }
        for path in sorted(POST - remote_posts):
            with self.subTest(path=path):
                self.assertEqual(403, self.request("POST", path, "proxy"))

    def test_a_reader_must_send_one_length_on_every_post_route(self) -> None:
        for kind in ("missing-length", "repeated-length"):
            for path in sorted(POST):
                with self.subTest(kind=kind, path=path):
                    self.assertEqual(400, self.request("POST", path, kind))

    def test_transfer_encoding_is_refused_before_every_post_route(self) -> None:
        # Each refusal drains the unframed body for REJECT_DRAIN_SECONDS before closing, and at
        # the shipped 0.25 s the forty routes spent 10 s waiting on a drain this test does not
        # measure. The body is already in the loopback buffer, so a shorter drain still reads it.
        with mock.patch.object(http_api._RequestHandler, "REJECT_DRAIN_SECONDS", 0.02):
            for path in sorted(POST):
                with self.subTest(path=path):
                    self.assertEqual(501, self.request("POST", path, "transfer"))

    def test_connection_cap_is_64_and_overflow_carries_retry_after(self) -> None:
        self.assertEqual(64, http_api.CompassHTTPServer.CONNECTION_LIMIT)
        with saturated_server() as (httpd, _release):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
            try:
                conn.request("GET", "/api/health")
                response = conn.getresponse()
                self.assertEqual(503, response.status)
                self.assertEqual("1", response.getheader("Retry-After"))
                self.assertEqual("close", response.getheader("Connection"))
            finally:
                conn.close()
