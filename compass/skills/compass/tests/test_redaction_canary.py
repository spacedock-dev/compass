"""Publication canary independent of the runtime's field and writer inventories."""

from __future__ import annotations

import contextlib
import copy
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import unquote, urlencode

from compass_runtime import (
    aggregate,
    claude_settings,
    cli,
    config,
    harness_registry,
    http_api,
    interaction_prototype,
    lifecycle,
    notifications,
    observation,
    project_context,
    reading,
    reading_policy,
    reading_route,
    reading_wording,
    state,
    summary_jobs,
    supervise,
    terminal_dispatch,
    terminal_drift,
    terminal_monitor,
    transcript_lookup,
)
from compass_runtime import io as runtime_io
from compass_runtime import terminal_client as client
from compass_runtime.redaction import rows

from . import (
    fixtures,
    support,
    test_history,
    test_http_api,
    test_session_summary,
    test_summary_jobs,
)
from . import redaction_fixtures as fixture
from . import test_http_admission_matrix as matrix
from . import test_interaction_prototype as interaction

# Exact surface, field path and count. A stale exception must fail too.
EXPECTED: dict[str, int] = {}
NEEDLE = fixture.BODY[:8].lower()


class RedactionCanaryTest(unittest.TestCase):
    ask_id = ""
    note_id = ""
    direction = ""
    status: dict[tuple[str, str], int]

    def scan(self, where: str, value: Any) -> None:
        if isinstance(value, dict):
            for key, part in value.items():
                self.scan(where + ".<key>", key)
                self.scan(where + "." + self.safe(key), part)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                self.scan(f"{where}[{index}]", item)
        elif isinstance(value, str):
            text = unquote(value)
            self.assertTrue(fixture.SLOT not in text, where)
            if NEEDLE in text.casefold():
                self.found[where] += text.casefold().count(NEEDLE)

    @staticmethod
    def safe(name: str) -> str:
        return "<masked>" if NEEDLE in unquote(name).casefold() or fixture.SLOT in name else name

    def inspect_bytes(self, where: str, raw: bytes) -> Any:
        # Decoding finds escaped JSON. Scan the bytes as well, including
        # duplicate keys a JSON decoder would silently discard.
        if NEEDLE.encode() in raw.lower():
            self.found[where + " raw"] += raw.lower().count(NEEDLE.encode())
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            value = raw.decode("utf-8", "replace")
        self.scan(where, value)
        return value

    def watch_writes(self, stack: contextlib.ExitStack) -> None:
        # A handler can remove or replace its output before a directory walk.
        write = runtime_io.atomic_write_owner_only
        unlink = os.unlink

        def writing(target: str, content: bytes | str, **kwargs: Any) -> None:
            name = self.safe(Path(target).name)
            self.inspect_bytes(
                "write " + name, content.encode() if isinstance(content, str) else content
            )
            write(target, content, **kwargs)

        def deleting(target: Any, **kwargs: Any) -> None:
            path = Path(os.fsdecode(target))
            if kwargs.get("dir_fd") is None and path.is_relative_to(self.home) and path.is_file():
                self.assertFalse(path.is_symlink())
                relative = str(path.relative_to(self.home))
                self.scan("removed file name", relative)
                self.inspect_bytes("removed " + self.safe(relative), path.read_bytes())
            unlink(target, **kwargs)

        stack.enter_context(mock.patch.object(runtime_io, "atomic_write_owner_only", writing))
        stack.enter_context(mock.patch.object(os, "unlink", deleting))
        stack.enter_context(mock.patch.object(os, "remove", deleting))

    def files(self) -> None:
        def unreadable(_: OSError) -> None:
            self.fail("Unreadable Compass state directory")

        for folder, dirs, names in os.walk(self.home, onerror=unreadable):
            for name in dirs + names:
                path = Path(folder) / name
                relative = str(path.relative_to(self.home))
                self.scan("file name", relative)
                self.assertFalse(path.is_symlink())
                if name in names:
                    self.assertTrue(path.is_file(), self.safe(relative))
                    self.inspect_bytes("file " + self.safe(relative), path.read_bytes())

    def check_collection(self, data: dict[str, Any]) -> None:
        self.scan("collection", data)
        expected = {spec.key for spec in harness_registry.default_harnesses()}
        self.assertTrue(all(not h["error"] for h in data["harnesses"]))
        self.assertEqual(len(expected), len(data["sessions"]))
        self.assertEqual(len(expected), len(data["history"]))
        self.rows = {row["harness"]: row for row in data["sessions"]}
        self.assertTrue(expected == set(self.rows))
        for key, row in self.rows.items():
            fields = ["project", "title"]
            if key != "cursor":
                fields.append("first_prompt" if key == "claude" else "last_prompt")
            if key not in {"droid", "goose", "gemini"}:
                fields.append("model")
            if key in {"claude", "codex"}:
                self.assertTrue("REDACTED" in row["tasks"][0]["subject"], key + ".tasks.subject")
            if key == "claude":
                self.assertTrue("REDACTED" in str(row.get("worktree")), "claude.worktree")
                self.assertTrue(
                    any("REDACTED" in str(agent["parent"]) for agent in row["subagents"])
                )
                self.assertTrue("REDACTED" in row["tasks"][0]["activeForm"])
            if key not in {"pi", "gemini", "droid"}:
                child = row["subagents"][0]
                self.assertTrue("REDACTED" in child["name"], key)
                if key != "goose":
                    self.assertTrue("REDACTED" in str(child["model"]), key)
            for name in fields:
                self.assertTrue("REDACTED" in str(row[name]), key + "." + name)

    def request(self, method: str, path: str, params: dict[str, Any], label: str) -> Any:
        headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/json",
        }
        if path.startswith("/api/auto-steer/"):
            headers["X-Compass-Capability"] = self.coordinator.capability("claude")
        if path.startswith("/api/events/"):
            headers["X-Compass-Capability"] = self.coordinator.capability(
                path.rsplit("/", maxsplit=1)[-1]
            )
        if path == "/api/focus":
            headers["X-Compass-Capability"] = self.coordinator.focus_capability()
        url = path.replace("MATRIX", self.ask_id)
        if method == "GET" and params:
            url += "?" + urlencode(params)
        body = json.dumps(params).encode() if method == "POST" else None
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            connection.request(method, url, body, headers)
            with connection.getresponse() as response:
                self.scan(label + " headers", str(response.getheaders()))
                if path == "/api/stream":
                    raw = b"".join(response.readline(4096) for _ in range(4))
                    self.server.application.state.streams.publish((time.time(), 2))
                    raw += b"".join(response.readline(4096) for _ in range(4))
                    self.inspect_bytes(label + " stream", raw)
                    self.assertEqual(2, raw.count(b"event: revision"))
                else:
                    raw = response.read()
                answer = self.inspect_bytes(label, raw)
                self.assertEqual(self.status.get((method, path), 200), response.status, label)
                self.assertTrue(bool(raw), label)
                if response.status == 409:
                    self.assertTrue(
                        answer.get("reason")
                        == ("marker-unavailable" if path.endswith("discard") else "not-running"),
                        label,
                    )
                return answer
        finally:
            connection.close()

    def reads(self, path: str) -> None:
        if path == "/api/interaction/stream":
            reader = interaction.InteractionPrototypeHTTPTest()
            reader.httpd = self.server
            with contextlib.closing(reader._open_stream()) as sock:
                opcode, frame = reader._read_stream_frame(sock)
                self.assertEqual(1, opcode)
                answer = self.inspect_bytes("GET " + path, frame)
                self.assertTrue(answer["state"] == "streamed")
            return
        for key in self.targets(path):
            row = self.rows[key]
            identity = {"harness": key, "sid": row["sid"]}
            session = key + ":" + row["sid"]
            if path in {"/api/project-context", "/api/session-record"}:
                params = {"project": row["project"], "session": session}
                if path == "/api/project-context":
                    params["prompts"] = "1"
            elif path == "/api/paseo/checks":
                params = {"session": session}
            elif path in {
                "/api/session",
                "/api/summary",
                "/api/observe",
                "/api/live-monitor",
                "/api/auto-steer",
                "/api/paseo/session",
                "/api/reading-long-plan",
                "/api/reading-long-history",
                "/api/interaction/origin",
            }:
                params = identity
            else:
                params = {}
            label = "GET " + path + " " + key
            answer = self.request("GET", path, params, label)
            self.check_read(path, key, answer, label)

    def check_read(self, path: str, key: str, answer: Any, label: str) -> None:
        row = self.rows[key]
        if path in {"/api/session", "/api/summary"}:
            self.assertTrue(answer["session"]["sid"] == row["sid"], label)
        if path == "/api/project-context":
            self.assertTrue(answer.get("project") == row["project"] and answer.get("focus"), label)
            self.assertTrue(
                answer["focus"]["sid"] == row["sid"] and answer["focus"]["harness"] == key, label
            )
            self.assertTrue(
                answer["sources"]["summary"].get("reason") != "session_not_matched", label
            )
            # Active neighbours are also analyzed, so a lost focus can still
            # produce a populated response. Check the focused selection itself.
            selected, *_ = project_context._context_sessions(
                list(self.rows.values()), row["project"], (key, row["sid"])
            )
            self.assertTrue(len(selected) == 1 and selected[0] is row, label)
            if key == "claude":
                self.direction = answer["prompt_choices"][0]["fact_id"]
        if path == "/api/auto-steer":
            (check,) = answer["state"]["notes"]
            for words in (answer["state"]["goal"]["text"], check["text"], check["reply"]):
                self.assertTrue("REDACTED" in words, label)
            self.assertEqual(["done"], [line["says"] for line in check["agent_says"]], label)
        if path in {"/api/data", "/api/sessions"}:
            self.assertEqual(len(self.rows), len(answer["sessions"]), label)

    def goal_check(self, row: dict[str, Any]) -> None:
        """One goal check asked for, handed over and answered, with a secret in the answer too."""
        identity = {"harness": "claude", "sid": row["sid"]}
        label = "POST /api/auto-steer"
        state = self.request("GET", "/api/auto-steer", identity, "GET /api/auto-steer")["state"]
        on = {"on": True, "setting": "keep", "words": state["goal"]["words"]}
        for change in (on, {"check": True}):
            answer = self.request("POST", "/api/auto-steer", {**identity, **change}, label)
            self.assertEqual((True, ""), (answer["ok"], answer["reason"]))

    def goal_check_step(self, path: str, row: dict[str, Any], answer: dict[str, Any]) -> None:
        if path == "/api/auto-steer/offer":
            self.assertTrue(answer["id"], answer["reason"])
            self.note_id = answer["id"]
        if path == "/api/auto-steer/claim":
            self.assertTrue("REDACTED" in answer["note"], answer["reason"])
            self.answered(row, answer["note"])
        if path == "/api/auto-steer/confirm":
            self.assertTrue(answer["ok"])

    def answered(self, row: dict[str, Any], text: str) -> None:
        """The check in the session's transcript, as the Stop hook leaves it, and the reply."""
        path = transcript_lookup.resolve_transcript(
            self.server.application.config, self.server.application.state, "claude", row["sid"]
        )
        assert path is not None
        base = {"sessionId": row["resume_id"], "timestamp": fixtures._iso(time.time())}
        attachment = {
            "type": "hook_additional_context",
            "hookName": "Stop",
            "hookEvent": "Stop",
            "content": [text],
        }
        number = int(self.note_id, 16) % 1_000_000
        said = f"Goal check {number:06d}\n1. Done - set {fixture.MARKER}"
        with Path(path).open("a", encoding="utf-8") as stream:
            stream.writelines(
                json.dumps(entry) + "\n"
                for entry in (
                    {**base, "type": "attachment", "uuid": "note", "attachment": attachment},
                    {
                        **base,
                        "type": "assistant",
                        "uuid": "answer",
                        "message": {
                            "role": "assistant",
                            "content": [{"type": "text", "text": said}],
                        },
                    },
                    {**base, "type": "system", "subtype": "stop_hook_summary", "uuid": "stop"},
                )
            )

    def targets(self, path: str) -> list[str]:
        if path in {
            "/api/project-context",
            "/api/session-record",
            "/api/session",
            "/api/summary",
            "/api/reading-long-plan",
            "/api/reading-long-history",
        }:
            return list(self.rows)
        if path.startswith("/api/paseo/") or path == "/api/observe":
            return ["claude", "codex"]
        return ["claude"]

    def posts(self, path: str) -> None:
        row = self.rows["claude"]
        identity = {"harness": "claude", "sid": row["sid"]}
        press = {
            **identity,
            "press": True,
            "observer_model": 1,
            "provider": "claude",
            "model": self.route["model"],
            "consent_token": self.route["consent_token"],
        }
        value = "check " + fixture.MARKER
        params: dict[str, dict[str, Any]] = {
            "/api/annotate": {
                **identity,
                "expected_resume_id": row["resume_id"],
                "expected_revision": 0,
                "goal": value,
                "output": value,
            },
            "/api/ask": {
                "harness": "claude",
                "session_id": row["sid"],
                "question": value,
                "options": ["yes", "no"],
                "project": "team/" + fixture.MARKER,
            },
            "/api/answer": {"id": self.ask_id, "index": 0},
            "/api/ask/withdraw": {"id": self.ask_id},
            "/api/notify": {"session_id": row["sid"], "message": value},
            "/api/reading": press,
            "/api/reading/cancel": {**press, "job": "a" * 32},
            "/api/reading-long-discard": matrix.VALID_DISCARD,
            "/api/goal/find": press,
            "/api/direction": {**identity, "fact_id": self.direction},
            "/api/correction": identity,
            "/api/correction/copied": {**identity, "text": value},
            "/api/live-monitor": {**identity, "tab_id": "canary", "action": "stop"},
            "/api/summary": {**identity, "action": "start", "origin": "press"},
            "/api/summary/delete": identity,
            "/api/summary/cancel": identity,
            "/api/settings": {"values": {}},
            "/api/tripwire": {
                "action": "remove",
                "id": "b" * 64,
                "stage": "started",
                "expected_revision": "",
            },
            "/api/focus": identity,
            "/api/dismiss": identity,
            "/api/auto-steer": {**identity, "check": True},
            "/api/auto-steer/offer": {"session_id": row["resume_id"], "agent": "busy"},
            "/api/auto-steer/claim": {"session_id": row["resume_id"], "id": self.note_id},
            "/api/auto-steer/confirm": {"session_id": row["resume_id"], "id": self.note_id},
            "/api/interaction/register": {
                "registration_token": "",
                "compass_session_id": "session",
                "origin": {},
            },
            "/api/interaction/renew": {"origin_id": "synthetic", "lease_token": ""},
        }
        if path.startswith("/api/events/"):
            harness = path.rsplit("/", 1)[-1]
            sid = "ses_" + "x" * 26 if harness == "opencode" else self.rows[harness]["sid"]
            params[path] = {
                "v": 1,
                "event": "turn_started",
                "session_id": sid,
                "cwd": "/team/" + fixture.MARKER,
            }
        # The direction must come after the saved goal.
        with contextlib.ExitStack() as stack:
            if path == "/api/annotate":
                stack.enter_context(
                    mock.patch.object(
                        self.server.application, "clock", return_value=time.time() - 30
                    )
                )
            answer = self.request("POST", path, params.get(path, {}), "POST " + path)
        if path.startswith("/api/events/"):
            self.assertTrue(
                fixture.MARKER in params[path]["cwd"] and answer.get("outcome") == "accepted", path
            )
        self.goal_check_step(path, row, answer)
        if path == "/api/direction":
            self.assertTrue(answer["ok"] and "REDACTED" in answer["text"])
        if path == "/api/annotate":
            self.assertTrue(answer["persisted"])
        if path == "/api/reading":
            test_http_api.ReadingRouteTest()._settle()
        if path == "/api/summary":
            test_summary_jobs.wait_job(self.server.application, "claude", row["sid"], timeout=6)
        if path == "/api/ask":
            self.ask_id = answer["id"]
            self.assertTrue("REDACTED" in answer["question"])
            pending = self.request("GET", "/api/data", {}, "GET /api/data pending ask")
            cards = [card for card in pending["asks"] if card["id"] == self.ask_id]
            self.assertTrue(len(cards) == 1 and "REDACTED" in cards[0]["project"])

    def waiting_popup(self, app: aggregate.Application) -> None:
        waiting = {**self.rows["claude"], "active": True, "state": "needs_input"}
        with (
            mock.patch.object(notifications, "is_quiet_hours", return_value=False),
            mock.patch.object(notifications, "record_outcome"),
        ):
            app._notify_waits([waiting], {})
        self.assertTrue(any("REDACTED" in detail for _, detail in self.popups))

    def terminal(self) -> None:
        session = "claude:" + self.rows["claude"]["sid"]
        cases = [
            ["--version"],
            ["--sessions"],
            ["--sessions", "waiting"],
            ["--project"],
            ["--goal"],
            ["--goal", "review"],
            ["--goal", "--clear"],
            ["--goal", "--adopt"],
            ["--monitor"],
            ["--monitor", "--off"],
            ["--footer"],
            ["--forward-usage"],
            ["--summary"],
            ["--summary", "--again"],
            ["--summary", "--update"],
            ["--drift"],
            ["--drift", "again"],
            ["--set-group", "team"],
            ["--summaries", "off"],
            ["--auto-steer"],
            ["--auto-steer", "ask"],
            ["--auto-steer", "finish"],
            ["--auto-steer", "keep"],
            ["--auto-steer", "now"],
            ["--auto-steer", "cancel"],
            ["--auto-steer", "--off"],
            ["--pause-model-calls"],
        ]
        self.assertEqual(
            {op.flag for op in terminal_dispatch.OPERATIONS}, {args[0] for args in cases}
        )
        self.assertEqual(
            {op.flag for op in terminal_dispatch.SWITCHES},
            {args[1] for args in cases if len(args) > 1 and args[1].startswith("--")},
        )
        for op in terminal_dispatch.OPERATIONS:
            for choice in op.choices:
                self.assertIn([op.flag, choice], cases)
        status = json.dumps(
            {
                "session_id": self.rows["claude"]["sid"],
                "rate_limits": {
                    "five_hour": {"used_percentage": 10, "resets_at": int(time.time()) + 3600}
                },
                "model": {"display_name": fixture.MARKER},
            }
        )
        board = client.Dashboard(self.port, os.getpid(), time.time(), client.release_version())
        with (
            mock.patch.object(terminal_drift, "POLL_SEC", 0.02),
            mock.patch.object(client, "_is_terminal", return_value=True),
            mock.patch.object(client, "candidate_ports", return_value=(self.port,)),
            mock.patch.object(client, "find_dashboard", return_value=board),
            mock.patch.object(client, "start_daemon", side_effect=AssertionError),
            mock.patch.object(terminal_monitor, "_await_start", return_value=0),
        ):
            for args in cases:
                label = " ".join(args)
                with self.subTest(operation=label):
                    if args[0] in {
                        "--summary",
                        "--monitor",
                        "--goal",
                        "--project",
                        "--drift",
                        "--set-group",
                        "--footer",
                        "--auto-steer",
                    }:
                        args.extend(["--session", session])
                    self.assertTrue(terminal_dispatch.handles(args))
                    out, err = io.StringIO(), io.StringIO()
                    typed = io.StringIO("y\n" if args[0] == "--auto-steer" else status)
                    # Goal checks take a person's yes, so both ends must be a terminal, and a
                    # second check waits a minute after the one above.
                    app = self.server.application
                    if args[0] == "--auto-steer":
                        stack = [
                            mock.patch.object(out, "isatty", return_value=True),
                            mock.patch.object(typed, "isatty", return_value=True),
                            mock.patch.object(app, "clock", return_value=time.time() + 120),
                        ]
                    else:
                        stack = []
                    with (
                        contextlib.redirect_stdout(out),
                        contextlib.redirect_stderr(err),
                        mock.patch.object(sys, "stdin", typed),
                        contextlib.ExitStack() as person,
                    ):
                        for patch in stack:
                            person.enter_context(patch)
                        code = terminal_dispatch.run(args)
                    self.scan(label + " stdout", out.getvalue())
                    self.scan(label + " stderr", err.getvalue())
                    self.assertEqual(0, code, label)
                    if label in {"--auto-steer", "--auto-steer keep"}:
                        self.assertTrue("REDACTED" in out.getvalue())
                    if label == "--sessions":
                        self.assertTrue("REDACTED" in out.getvalue())

    def exercise(self) -> None:
        routes = matrix.dispatched_routes(Path(http_api.__file__).read_text(encoding="utf-8"))
        self.assertEqual(set(matrix.ROWS), routes)
        completed = set()
        self.status = {
            ("POST", "/api/summary/cancel"): 409,
            ("POST", "/api/reading/cancel"): 409,
            ("POST", "/api/reading-long-discard"): 409,
            ("POST", "/api/reading"): 202,
            ("POST", "/api/summary"): 202,
        }
        self.ask_id = ""
        order = {
            ("POST", "/api/ask"): -4,
            ("POST", "/api/answer"): -3,
            ("POST", "/api/annotate"): -2,
            # The page reads the checks once one is asked for, handed over and answered.
            ("POST", "/api/auto-steer"): -1.9,
            ("POST", "/api/auto-steer/offer"): -1.8,
            ("POST", "/api/auto-steer/claim"): -1.7,
            ("POST", "/api/auto-steer/confirm"): -1.6,
            ("GET", "/api/data"): -1,
            ("POST", "/api/summary/delete"): 1,
            ("POST", "/api/dismiss"): 2,
            ("POST", "/api/shutdown"): 3,
        }
        # Scan before any destructive actions, then once more after shutdown.
        ran_terminal = False
        for method, path in sorted(routes, key=lambda pair: (order.get(pair, 0), pair)):
            if order.get((method, path), 0) > 0 and not ran_terminal:
                self.terminal()
                self.files()
                ran_terminal = True
            with self.subTest(route=path, method=method):
                if (method, path) == ("POST", "/api/auto-steer"):
                    self.goal_check(self.rows["claude"])
                if method == "GET":
                    self.reads(path)
                else:
                    self.posts(path)
                completed.add((method, path))
        self.assertTrue(ran_terminal)
        self.assertEqual(routes, completed)

    def application(self, stack: contextlib.ExitStack, root: Path) -> aggregate.Application:
        paths = fixture.stores(root, time.time())
        settings = config.build_runtime_config(
            environ=os.environ,
            platform_name=sys.platform,
            os_name=os.name,
            launcher_path=support.SERVER_PATH,
            usage_fetch_enabled=False,
            spacedock_enabled=False,
            update_check_disabled=True,
            store_root_overrides={support.STORE_KEYS[key]: path for key, path in paths.items()},
        )
        stack.enter_context(mock.patch.object(supervise, "_SHUTDOWN", threading.Event()))
        stack.enter_context(
            mock.patch.object(
                shutil,
                "which",
                lambda name, **_: "/synthetic/claude" if name == "claude" else None,
            )
        )
        stack.enter_context(mock.patch.object(reading_route, "destination", return_value=""))
        stack.enter_context(
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            )
        )
        model = mock.Mock(
            return_value=(json.dumps({"goal": {"result": "unverifiable", "cites": []}}), "ok")
        )
        model.available.return_value = True
        model.unavailable_reason = reading_wording.WITHHELD_CLAUDE_UNAVAILABLE
        stack.enter_context(mock.patch.object(reading, "ClaudeReadingModel", return_value=model))
        stack.enter_context(mock.patch.object(reading, "CodexReadingModel", return_value=model))
        stack.enter_context(
            mock.patch.object(
                summary_jobs, "ClaudeSummaryModel", return_value=test_session_summary.Replies()
            )
        )
        return cli.build_application(
            settings, state.build_runtime_state(settings, started=time.time())
        )

    def exercise_collections(
        self, app: aggregate.Application, decoded_tools: set[tuple[str, str]]
    ) -> None:
        # Recollect the default view and collect the all-sessions variant.
        # Subsequent handler refreshes can reuse the raw rows for that view.
        collect = app._collect_harnesses
        cache: dict[bool, Any] = {}
        passes: list[bool] = []

        def sample(*args: Any) -> Any:
            show_all = args[2]
            if len(passes) < 3:
                cache[show_all] = collect(*args)
                passes.append(show_all)
            return copy.deepcopy(cache[show_all])

        with mock.patch.object(app, "_collect_harnesses", sample):
            self.check_collection(json.loads(app.collect_json(show_all=False)[1]))
            app.state.snapshot.clear()
            self.check_collection(self.request("GET", "/api/data", {}, "GET /api/data fresh"))
            self.check_collection(self.request("GET", "/api/data", {"all": 1}, "GET /api/data all"))
            self.assertEqual([False, False, True], passes)
            self.waiting_popup(app)
            self.exercise()
            self.assertEqual(
                decoded_tools,
                {("claude", "title"), ("opencode", "tool"), ("droid", "encoded")}
                | {(key, field) for key in fixture.TRANSCRIPTS for field in ("input", "output")},
            )

    def test_reader_sees_no_planted_text_on_any_route_in_terminal_output_or_in_local_files(
        self,
    ) -> None:
        self.status = {}
        self.found: Counter[str] = Counter()
        # A failed coverage witness must not hide an already detected leak.
        self.addCleanup(self.assertEqual, EXPECTED, self.found)
        self.assertTrue(NEEDLE not in rows.redact_secrets(fixture.MARKER).casefold())
        with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
            self.home = Path(temp) / "state"
            self.home.mkdir(mode=0o700)
            stack.enter_context(mock.patch.object(interaction, "socket_root", return_value=temp))
            stack.enter_context(
                mock.patch.dict(
                    os.environ, test_history.isolated_environment(str(self.home), temp), clear=True
                )
            )
            self.watch_writes(stack)
            app = self.application(stack, Path(temp))
            reading_policy.set_consent(app.config, True, now=time.time(), provider="claude")
            app.long_recovery_probes = (lambda _pid: False, lambda _pid: False)
            self.route = reading_route.resolve("claude", config=app.config)
            app.native_notifier = lambda _: ""
            self.popups: list[tuple[str, str]] = []

            def deliver(title: str, detail: str) -> None:
                self.popups.append((title, detail))
                self.scan("popup title", title)
                self.scan("popup detail", detail)

            app.popup_notifier = deliver
            self.coordinator = observation.Observation(app)
            self.server = support.make_server(application=app, observation=self.coordinator)
            self.port = self.server.server_port
            log = Path(lifecycle.log_path(app.config, self.port))
            with (
                log.open("w", encoding="utf-8") as stream,
                contextlib.redirect_stdout(stream),
                contextlib.redirect_stderr(stream),
                fixture.planted() as decoded_tools,
            ):
                # Server diagnostics and handler errors share the configured daemon log.
                # Keep the suite's descriptors intact while the loopback server runs.
                app.diagnostic_sink = print
                app.diagnostic_sink("canary dashboard")
                self.server.interaction_prototype = interaction_prototype.InteractionPrototype(
                    interaction.FakeTmuxAdapter()
                )
                thread = support.serve_until_closed(self.server)
                try:
                    self.exercise_collections(app, decoded_tools)
                finally:
                    app.state.streams.close_all()
                    self.coordinator.stop()
                    self.server.interaction_prototype.stop()
                    self.server.shutdown()
                    thread.join(3)
                    self.assertFalse(thread.is_alive())
            self.assertTrue(b"canary dashboard" in log.read_bytes())
            self.assertTrue((self.home / "compass-history.json").is_file())
            self.files()
