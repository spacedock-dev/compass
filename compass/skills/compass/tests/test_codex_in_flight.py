"""Quiet shell-capable calls remain working only while their bounded evidence stands."""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import (
    aggregate,
    codex_transcripts,
    ends,
    harness_registry,
)
from compass_runtime.collectors import codex

from .support import RuntimeTestCase, runtime, store_patch
from .test_codex_turn_stop import SID, _aborted, _command_done, _complete, _record, _started


class CodexInFlightTest(RuntimeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "2026" / "11" / "15" / f"rollout-{SID}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.now = time.time()
        self.call_at = self.now - 300

    def _call(
        self,
        call_id: Any = "shell-1",
        *,
        name: str = "exec",
        at: float | None = None,
    ) -> dict[str, Any]:
        custom = name == "exec"
        return _record(
            self.call_at if at is None else at,
            "response_item",
            {
                "type": "custom_tool_call" if custom else "function_call",
                "call_id": call_id,
                "name": name,
                "input" if custom else "arguments": "await tools.exec_command(...)"
                if custom
                else json.dumps(
                    {"session_id": 123}
                    if name == "write_stdin"
                    else {"command" if name == "shell_command" else "cmd": "sleep 300"}
                ),
            },
        )

    def _output(self, call_id: Any = "shell-1", *, custom: bool = True) -> dict[str, Any]:
        return _record(
            self.call_at + 1,
            "response_item",
            {
                "type": "custom_tool_call_output" if custom else "function_call_output",
                "call_id": call_id,
                "output": [] if custom else "Process exited with code 0",
            },
        )

    def _collect(
        self,
        tail: list[dict[str, Any]],
        *,
        started: bool = True,
        fresh_mtime: bool = False,
        cap: float | None = None,
    ) -> dict[str, Any]:
        rows = [
            {"type": "session_meta", "payload": {"id": SID, "source": "exec"}},
            *([_started(self.call_at - 1)] if started else []),
            *tail,
        ]
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        at = self.now if fresh_mtime else self.call_at
        os.utime(self.path, (at, at))
        with store_patch(CODEX_SESSIONS_DIR=self.tmp.name):
            config, state = runtime()
            if cap is not None:
                config = replace(config, codex_tool_in_flight_max_sec=cap)
            (row,) = codex.collect(config, state, self.now, 24, False)
        return row

    def test_a_working_row_names_the_running_tool_or_else_the_plan_step(self) -> None:
        old_plan = _record(
            self.call_at - 1,
            "response_item",
            {
                "type": "function_call",
                "name": "update_plan",
                "arguments": json.dumps(
                    {"plan": [{"step": "Prepare the build", "status": "in_progress"}]}
                ),
            },
        )
        fresh = {"fresh_mtime": True}
        rows: tuple[tuple[str, list[dict[str, Any]], dict[str, Any], str], ...] = (
            *(
                ("shell-capable", [self._call(name=name)], {}, f"running {name}")
                for name in ("exec", "exec_command", "shell_command", "write_stdin")
            ),
            *(
                (
                    "returned",
                    [*plan, self._call(name=name), self._output(custom=name == "exec")],
                    fresh,
                    detail,
                )
                for name in ("exec", "exec_command")
                for plan, detail in (([], "generating…"), ([self._plan()], "Build project…"))
            ),
            ("expired-fresh", [self._call()], {**fresh, "cap": 200}, "generating…"),
            ("zero-cap", [self._plan(), self._call(at=self.now)], {"cap": 0}, "Build project…"),
            ("pending-over-plan", [old_plan, self._call()], {}, "running exec"),
        )
        for index, (label, tail, options, detail) in enumerate(rows):
            with self.subTest(label, row=index):
                RuntimeTestCase.setUp(self)  # no row reads what the last one cached
                row = self._collect(tail, **options)
                self.assertEqual(("working", detail), (row["state"], row["state_detail"]))

    def test_missing_or_invalid_bodies_cannot_extend_work(self) -> None:
        for name in ("exec", "exec_command", "shell_command", "write_stdin"):
            invalid: list[Any] = [None, {}, "", "  "]
            if name != "exec":
                invalid += ["{oops", "[]", "null", "{}"]
                field = {
                    "exec_command": "cmd",
                    "shell_command": "command",
                    "write_stdin": "session_id",
                }[name]
                values = [None, "", " ", 42] if name != "write_stdin" else [None, True, "123", 1.5]
                invalid += [json.dumps({field: value}) for value in values]
            for body in invalid:
                with self.subTest(name=name, body=body):
                    call = self._call(name=name)
                    key = "input" if name == "exec" else "arguments"
                    if body is None:
                        call["payload"].pop(key)
                    else:
                        call["payload"][key] = body
                    self.assertEqual("idle", self._collect([call])["state"])

    def test_a_call_stays_working_until_its_own_output_arrives(self) -> None:
        call, output = self._call, self._output
        unkeyed, untimed = self._output([]), self._output()
        unkeyed.pop("timestamp")
        untimed.pop("timestamp")
        bodies = []
        for body in ("doSomething()", "{}", "[]"):
            bodies.append(call())
            bodies[-1]["payload"]["input"] = body
        for arguments in ({"session_id": 123}, {"session_id": 123, "chars": ""}):
            bodies.append(call(name="write_stdin"))
            bodies[-1]["payload"]["arguments"] = json.dumps(arguments)
        exec_command = call(name="exec_command")
        rows = (
            *(("loose-bodies", [body], "working") for body in bodies),
            ("own-output", [call(), output("other")], "working"),
            ("own-output", [call(), output()], "idle"),
            ("own-output", [exec_command, output("other", custom=False)], "working"),
            ("own-output", [exec_command, output(custom=False)], "idle"),
            ("other-protocol", [call(), output(custom=False)], "working"),
            ("parallel", [call(), call("shell-2"), output()], "working"),
            ("parallel", [call(), call("shell-2"), output(), output("shell-2")], "idle"),
            ("command-item", [call(), _command_done(self.call_at + 1, "t1")], "working"),
            ("commentary", [call(), self._message("Still waiting", role="assistant")], "working"),
            (
                "injected",
                [
                    call(),
                    self._message(
                        '<codex_internal_context source="user_goal">context</codex_internal_context>'
                    ),
                ],
                "working",
            ),
            (
                "injected",
                [call(), self._message("<subagent_notification>done</subagent_notification>")],
                "working",
            ),
            ("expired-beside-new", [call("old", at=self.now - 901), call()], "working"),
            ("inside-ceiling", [call(at=self.now - 899)], "working"),
            ("unkeyed-output", [call(), unkeyed], "working"),
            ("unkeyed-output", [call(), untimed], "idle"),
        )
        for label, tail, state in rows:
            with self.subTest(label, tail=[item["payload"].get("type") for item in tail]):
                RuntimeTestCase.setUp(self)  # no row reads what the last one cached
                self.assertEqual(state, self._collect(tail)["state"])

    def _plan(self) -> dict[str, Any]:
        return _record(
            self.call_at - 1,
            "response_item",
            {
                "type": "function_call",
                "name": "update_plan",
                "arguments": json.dumps(
                    {"plan": [{"step": "Build project", "status": "in_progress"}]}
                ),
            },
        )

    def test_call_ceiling_is_900_seconds_and_unrelated_events_do_not_renew_it(self) -> None:
        self.call_at = self.now - 901
        call, plan = self._call(), self._plan()
        tokens = []
        for delta in (0, 100, 900):
            self.now += delta
            tokens.append(_record(self.now, "event_msg", {"type": "thread_settings_applied"}))
            row = self._collect([plan, call, *tokens], cap=900)
            self.assertEqual(("working", "Build project…"), (row["state"], row["state_detail"]))
        self.assertEqual("idle", self._collect([call], cap=900)["state"])

    def test_parallel_distinct_tools_select_newest_and_retire_independently(self) -> None:
        first = self._call(name="exec_command", at=self.call_at - 10)
        last = self._call("shell-2", name="write_stdin")
        row = self._collect([first, last])
        self.assertEqual("running write_stdin", row["state_detail"])
        row = self._collect([first, last, self._output("shell-2", custom=False)])
        self.assertEqual("running exec_command", row["state_detail"])
        row = self._collect(
            [first, last, self._output("shell-2", custom=False), self._output(custom=False)]
        )
        self.assertEqual("idle", row["state"])

    def test_a_call_that_cannot_still_be_running_claims_no_work(self) -> None:
        call = self._call
        mispaired = []
        for kind, name, envelope in (
            ("function_call", "exec", "response_item"),
            ("custom_tool_call", "exec_command", "response_item"),
            ("custom_tool_call", "exec", "event_msg"),
        ):
            item = call(name=name)
            item["type"] = envelope
            item["payload"].update(
                type=kind, input="doSomething()", arguments=json.dumps({"cmd": "sleep 1"})
            )
            mispaired.append(item)
        untimed = call()
        untimed.pop("timestamp")
        prompt = _record(
            self.call_at + 1, "response_item", {"type": "message", "role": "user", "content": []}
        )
        unusable: tuple[Any, ...] = (None, "", [], {}, True)
        rows: tuple[tuple[str, list[dict[str, Any]], dict[str, Any]], ...] = (
            ("no-turn", [call()], {"started": False}),
            ("past-ceiling", [call(at=self.now - 901)], {}),
            ("future", [call(at=self.now + 3600)], {}),
            *(("unusable", [call(key)], {}) for key in unusable),
            ("unusable", [untimed], {}),
            *(
                ("non-shell", [call(name=name)], {})
                for name in ("sleep", "request_user_input_async", "update_plan", "future_shell")
            ),
            *(("mispaired", [item], {}) for item in mispaired),
            ("new-turn", [call(), _started(self.call_at + 1, "t2")], {}),
            ("new-message", [call(), prompt], {}),
            *(
                ("genuine-prompt", [call(), self._message(body)], {})
                for body in (
                    "Please do this next",
                    "<turn_aborted>",
                    "[Request interrupted by user]",
                )
            ),
            ("ceiling-config", [call()], {"cap": 200}),
            ("ceiling-config", [call()], {"cap": 0}),
        )
        for index, (label, tail, options) in enumerate(rows):
            with self.subTest(label, row=index):
                RuntimeTestCase.setUp(self)  # no row reads what the last one cached
                self.assertEqual("idle", self._collect(tail, **options)["state"])

    def test_a_finished_or_aborted_turn_retires_its_pending_call(self) -> None:
        for end, detail in ((_complete, "run finished"), (_aborted, "awaiting your message")):
            with self.subTest(end=end.__name__):
                RuntimeTestCase.setUp(self)  # no row reads what the last one cached
                row = self._collect([self._call(), end(self.call_at + 1)], fresh_mtime=True)
                self.assertEqual(("idle", detail), (row["state"], row["state_detail"]))
                config, _ = runtime()
                info = codex_transcripts.analyze_codex_transcript(config, str(self.path))
                self.assertEqual([], info["pending_shell_calls"])

    def _message(self, body: str, role: str = "user") -> dict[str, Any]:
        return _record(
            self.call_at + 1,
            "response_item",
            {"type": "message", "role": role, "content": [{"type": "input_text", "text": body}]},
        )

    def _aggregate(
        self, *, stop: float = 0, end: float = 0, restored: bool = False
    ) -> dict[str, Any]:
        config, state = runtime()
        source = mock.Mock()
        source.overlays_for.return_value = []
        source.finished_at.return_value = stop
        source.ended_at.return_value = 0 if restored else end
        source.git_for.return_value = None
        source.focusable.return_value = False
        source.command_reports.return_value = []
        source.parent_declarations.return_value = {}
        if restored:
            self.assertTrue(
                ends.record(
                    config, harness="codex", sid=SID, at=end, diagnostic_sink=lambda _: None
                )
            )
        app = aggregate.Application(
            config,
            state,
            (harness_registry.HarnessSpec("codex", "Codex", codex.discover, codex.collect),),
            overlays=source,
            clock=lambda: self.now,
            native_notifier=lambda _: "",
            popup_notifier=lambda _title, _body: None,
            diagnostic_sink=lambda _: None,
        )
        return app.collect(show_all=False)

    def test_observed_end_and_remembered_stop_settle_pending(self) -> None:
        for kind in ("stop", "end", "restored"):
            for age in (30, 300):
                with self.subTest(kind=kind, age=age):
                    self.call_at = self.now - age
                    self.assertEqual("working", self._collect([self._call()])["state"])
                    at = self.call_at + 10
                    with store_patch(CODEX_SESSIONS_DIR=self.tmp.name):
                        payload = self._aggregate(
                            stop=at if kind == "stop" else 0,
                            end=at if kind != "stop" else 0,
                            restored=kind == "restored",
                        )
                    (row,) = payload["sessions"]
                    self.assertEqual("idle", row["state"])
                    self.assertIs(row["active"], False)
                    self.assertEqual(0, payload["summary"]["working"])

    def test_settlement_keeps_an_already_idle_run_finished_detail(self) -> None:
        self._collect([self._call(), _complete(self.call_at + 1)])
        for kind in ("stop", "end"):
            with self.subTest(kind=kind), store_patch(CODEX_SESSIONS_DIR=self.tmp.name):
                payload = self._aggregate(
                    stop=self.call_at + 10 if kind == "stop" else 0,
                    end=self.call_at + 10 if kind == "end" else 0,
                )
                (row,) = payload["sessions"]
                self.assertEqual(("idle", "run finished"), (row["state"], row["state_detail"]))
                self.assertIs(row["active"], False)
                self.assertEqual(0, payload["summary"]["working"])

    def test_a_resumed_turn_can_wait_on_a_new_call(self) -> None:
        row = self._collect(
            [_complete(self.call_at - 2), _started(self.call_at - 1, "t2"), self._call()]
        )
        self.assertEqual("working", row["state"])
        self.assertIsNone(row["turn_end_at"])
