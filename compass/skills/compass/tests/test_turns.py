from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from compass_runtime import records
from compass_runtime import turns as runtime_turns

from .support import make_runtime


class TurnStartTest(unittest.TestCase):
    @staticmethod
    def _record(second: int, *, payload: str = "x") -> dict[str, Any]:
        return {
            "type": "assistant",
            "timestamp": f"2026-01-01T00:00:{second:02d}Z",
            "message": {"content": payload},
        }

    @staticmethod
    def _write(path: Path, records_to_write: list[dict[str, Any]]) -> None:
        path.write_text(
            "".join(json.dumps(record) + "\n" for record in records_to_write),
            encoding="utf-8",
        )

    @staticmethod
    def _prompt(second: int) -> dict[str, Any]:
        return {
            "type": "user",
            "timestamp": f"2026-01-01T00:00:{second:02d}Z",
            "message": {"content": "go"},
        }

    @staticmethod
    def _usage(second: int, output_tokens: int) -> dict[str, Any]:
        return {
            "type": "assistant",
            "timestamp": f"2026-01-01T00:00:{second:02d}Z",
            "message": {
                "content": "done",
                "usage": {"output_tokens": output_tokens},
            },
        }

    def test_a_zero_based_scan_records_the_first_timestamp(self) -> None:
        first = "2026-01-01T00:00:00Z"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.jsonl"
            self._write(path, [self._record(0), self._record(1)])
            config, state = make_runtime()
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert scan is not None
        self.assertTrue({"first_ts", "scanned_from_zero"}.issubset(runtime_turns._RESULT_FIELDS))
        self.assertEqual(records.parse_ts(first), scan["first_ts"])
        self.assertTrue(scan["scanned_from_zero"])
        self.assertEqual(records.parse_ts(first), runtime_turns.started_at(scan))

    def test_first_sight_of_an_oversized_file_withholds_the_tail_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oversized.jsonl"
            self._write(path, [self._record(second, payload="x" * 80) for second in range(10)])
            config, state = make_runtime(turn_scan_max_bytes=240)
            self.assertGreater(path.stat().st_size, config.turn_scan_max_bytes)
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert scan is not None
        self.assertFalse(scan["scanned_from_zero"])
        self.assertIsNotNone(scan["first_ts"], "the tail still has a first parsed record")
        self.assertIsNone(runtime_turns.started_at(scan))

    def test_incremental_growth_past_the_bound_keeps_the_measured_start(self) -> None:
        first = "2026-01-01T00:00:00Z"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "growing.jsonl"
            self._write(path, [self._record(0)])
            config, state = make_runtime(turn_scan_max_bytes=240)
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")
            for second in range(1, 10):
                with path.open("a", encoding="utf-8") as output:
                    output.write(json.dumps(self._record(second)) + "\n")
                scan = runtime_turns.scan_turns(config, state, str(path), "claude")

            self.assertGreater(path.stat().st_size, config.turn_scan_max_bytes)

        assert scan is not None
        self.assertTrue(scan["scanned_from_zero"])
        self.assertEqual(records.parse_ts(first), scan["first_ts"])
        self.assertEqual(records.parse_ts(first), runtime_turns.started_at(scan))

    def test_an_oversized_unscanned_delta_withholds_the_original_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jump.jsonl"
            self._write(path, [self._record(0)])
            config, state = make_runtime(turn_scan_max_bytes=240)
            first = runtime_turns.scan_turns(config, state, str(path), "claude")
            with path.open("a", encoding="utf-8") as output:
                for second in range(1, 10):
                    output.write(json.dumps(self._record(second, payload="x" * 80)) + "\n")
            after = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert first is not None
        assert after is not None
        self.assertIsNotNone(runtime_turns.started_at(first))
        self.assertFalse(after["scanned_from_zero"])
        self.assertIsNone(runtime_turns.started_at(after))

    def test_an_evicted_entry_withholds_rather_than_regressing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "evicted.jsonl"
            self._write(path, [self._record(0)])
            config, state = make_runtime(turn_scan_max_bytes=240)
            before = runtime_turns.scan_turns(config, state, str(path), "claude")
            for second in range(1, 10):
                with path.open("a", encoding="utf-8") as output:
                    output.write(json.dumps(self._record(second)) + "\n")
                before = runtime_turns.scan_turns(config, state, str(path), "claude")
            state.turn_scan.pop(str(path))
            rebuilt = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert before is not None
        assert rebuilt is not None
        self.assertIsNotNone(runtime_turns.started_at(before))
        self.assertFalse(rebuilt["scanned_from_zero"])
        self.assertIsNone(runtime_turns.started_at(rebuilt))

    def test_a_full_scan_counts_the_session_and_resets_the_current_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tokens.jsonl"
            self._write(
                path,
                [
                    self._prompt(0),
                    self._usage(1, 10),
                    self._usage(2, 5),
                    self._prompt(3),
                    self._usage(4, 4),
                ],
            )
            config, state = make_runtime()
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert scan is not None
        self.assertTrue(
            {"session_output_tokens", "turn_output_tokens"}.issubset(runtime_turns._RESULT_FIELDS)
        )
        self.assertEqual(19, scan["session_output_tokens"])
        self.assertEqual(4, scan["turn_output_tokens"])

    def test_an_unmeasured_harness_publishes_none_never_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrong-harness.jsonl"
            self._write(path, [self._prompt(0), self._usage(1, 10)])
            config, state = make_runtime()
            scan = runtime_turns.scan_turns(config, state, str(path), "codex")

        assert scan is not None
        self.assertIsNone(scan["session_output_tokens"])
        self.assertIsNone(scan["turn_output_tokens"])

    def test_an_oversized_tail_without_its_turn_boundary_withholds_both_totals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mid-turn.jsonl"
            records_to_write = [self._prompt(0)]
            records_to_write.extend(self._record(second, payload="x" * 120) for second in range(8))
            records_to_write.append(self._usage(8, 7))
            self._write(path, records_to_write)
            config, state = make_runtime(turn_scan_max_bytes=260)
            self.assertGreater(path.stat().st_size, config.turn_scan_max_bytes)
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert scan is not None
        self.assertFalse(scan["scanned_from_zero"])
        self.assertIsNone(scan["session_output_tokens"])
        self.assertIsNone(scan["turn_output_tokens"])

    def test_a_boundary_inside_an_oversized_delta_makes_only_the_turn_total_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jump.jsonl"
            self._write(path, [self._prompt(0), self._usage(1, 10)])
            config, state = make_runtime(turn_scan_max_bytes=420)
            first = runtime_turns.scan_turns(config, state, str(path), "claude")
            with path.open("a", encoding="utf-8") as output:
                for second in range(2, 8):
                    output.write(json.dumps(self._record(second, payload="x" * 120)) + "\n")
                output.write(json.dumps(self._prompt(8)) + "\n")
                output.write(json.dumps(self._usage(9, 7)) + "\n")
            after = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert first is not None
        assert after is not None
        self.assertEqual(10, first["session_output_tokens"])
        self.assertFalse(after["scanned_from_zero"])
        self.assertIsNone(after["session_output_tokens"])
        self.assertEqual(7, after["turn_output_tokens"])

    def test_the_session_total_never_shrinks_between_polls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "evicted-tokens.jsonl"
            self._write(path, [self._prompt(0), self._usage(1, 10)])
            config, state = make_runtime(turn_scan_max_bytes=420)
            before = runtime_turns.scan_turns(config, state, str(path), "claude")
            for second in range(2, 8):
                with path.open("a", encoding="utf-8") as output:
                    output.write(json.dumps(self._record(second, payload="x" * 120)) + "\n")
                before = runtime_turns.scan_turns(config, state, str(path), "claude")
            state.turn_scan.pop(str(path))
            rebuilt = runtime_turns.scan_turns(config, state, str(path), "claude")

        assert before is not None
        assert rebuilt is not None
        self.assertEqual(10, before["session_output_tokens"])
        self.assertIsNone(rebuilt["session_output_tokens"])


class ClaudeTurnEndTest(unittest.TestCase):
    """A Claude Code turn ends on the main thread's `system/turn_duration`."""

    @staticmethod
    def _stamp(second: int) -> str:
        return f"2026-01-01T00:{second // 60:02d}:{second % 60:02d}Z"

    def _prompt(self, second: int) -> dict[str, Any]:
        return {"type": "user", "timestamp": self._stamp(second), "message": {"content": "go"}}

    def _reply(self, second: int) -> dict[str, Any]:
        return {"type": "assistant", "timestamp": self._stamp(second), "message": {"content": "ok"}}

    def _duration(self, second: int, *, sidechain: bool = False) -> dict[str, Any]:
        return {
            "type": "system",
            "subtype": "turn_duration",
            "isSidechain": sidechain,
            "isMeta": False,
            "timestamp": self._stamp(second),
            "durationMs": 1000,
            "messageCount": 2,
        }

    @staticmethod
    def _scan(lines: list[str], **overrides: Any) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.jsonl"
            path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
            config, state = make_runtime(**overrides)
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")
        assert scan is not None
        return scan

    def test_a_finished_turn_is_not_carried_past_its_turn_duration(self) -> None:
        lines = [json.dumps(r) for r in (self._prompt(0), self._reply(5), self._duration(6))]
        scan = self._scan(lines)
        self.assertIsNone(scan["turn_start"])
        # Nothing running means nothing to publish, however old the prompt is.
        config, _ = make_runtime()
        self.assertIsNone(runtime_turns.turn_progress(scan, "working", 1e10, config))

    def test_a_subagents_turn_duration_does_not_end_the_main_turn(self) -> None:
        lines = [
            json.dumps(r)
            for r in (self._prompt(0), self._reply(5), self._duration(6, sidechain=True))
        ]
        scan = self._scan(lines)
        self.assertEqual(records.parse_ts(self._stamp(0)), scan["turn_start"])

    def test_a_prompt_after_a_turn_duration_starts_a_new_turn(self) -> None:
        lines = [
            json.dumps(r)
            for r in (self._prompt(0), self._duration(6), self._prompt(30), self._reply(31))
        ]
        scan = self._scan(lines)
        self.assertEqual(records.parse_ts(self._stamp(30)), scan["turn_start"])

    def test_an_oversized_file_whose_turn_ended_before_the_tail_has_no_open_turn(self) -> None:
        # The end sits in the skipped prefix, so only the backward pass sees it.
        filler = {**self._reply(8), "message": {"content": "x" * 200}}
        records_ = (self._prompt(0), self._reply(5), self._duration(6), filler, filler, filler)
        scan = self._scan([json.dumps(r) for r in records_], turn_scan_max_bytes=300)
        self.assertFalse(scan["scanned_from_zero"])
        self.assertIsNone(scan["turn_start"])

    def test_an_oversized_file_still_finds_a_turn_that_has_no_end(self) -> None:
        filler = {**self._reply(1), "message": {"content": "x" * 200}}
        lines = [json.dumps(r) for r in (self._prompt(0), filler, filler, filler, self._reply(5))]
        scan = self._scan(lines, turn_scan_max_bytes=300)
        self.assertFalse(scan["scanned_from_zero"])
        self.assertEqual(records.parse_ts(self._stamp(0)), scan["turn_start"])


class ClaudeIdleTailTest(unittest.TestCase):
    """`idle_tail`: nothing after the last timestamped record but idle bookkeeping."""

    STAMPED = json.dumps(
        {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "x"}}
    )

    def _tail(self, appended: str) -> bool:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.jsonl"
            path.write_text(self.STAMPED + "\n" + appended, encoding="utf-8")
            config, state = make_runtime()
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")
        assert scan is not None
        return bool(scan["idle_tail"])

    @staticmethod
    def _lines(*types: str) -> str:
        return "".join(json.dumps({"type": t, "sessionId": "s"}) + "\n" for t in types)

    def test_the_five_idle_bookkeeping_types_leave_an_idle_tail(self) -> None:
        for kind in ("mode", "permission-mode", "atis-latch", "ai-title", "last-prompt"):
            with self.subTest(kind=kind):
                self.assertTrue(self._tail(self._lines(kind)))

    def test_a_timestamped_last_record_is_not_an_idle_tail(self) -> None:
        self.assertFalse(self._tail(""))

    def test_request_records_are_activity_not_bookkeeping(self) -> None:
        for kind in ("api-request-blob", "api-request-route"):
            with self.subTest(kind=kind):
                self.assertFalse(self._tail(self._lines("mode", kind)))
                self.assertFalse(self._tail(self._lines(kind, "mode")))

    def test_an_unknown_untimestamped_type_is_activity(self) -> None:
        self.assertFalse(self._tail(self._lines("mode", "brand-new-record")))

    def test_a_record_with_a_non_string_type_is_activity_not_a_crash(self) -> None:
        line = json.dumps({"type": ["mode"], "sessionId": "s"}) + "\n"
        self.assertFalse(self._tail(line))

    def test_an_unterminated_last_line_is_a_write_in_flight(self) -> None:
        self.assertFalse(self._tail(self._lines("mode") + '{"type": "ai-ti'))

    def test_an_unreadable_complete_line_is_not_bookkeeping(self) -> None:
        self.assertFalse(self._tail(self._lines("mode") + "{not json}\n"))

    def test_a_later_timestamped_record_ends_the_idle_tail(self) -> None:
        later = json.dumps(
            {"type": "assistant", "timestamp": "2026-01-01T00:01:00Z", "message": {"content": "y"}}
        )
        self.assertFalse(self._tail(self._lines("mode") + later + "\n"))


if __name__ == "__main__":
    unittest.main()


class FailedAttemptsTest(unittest.TestCase):
    """What Needs you is told about failed tool calls.

    Claude Code writes one record per call, and calls sent together share a message id.
    """

    def setUp(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.second = 0
        self.messages = 0
        self._append("user", [{"type": "text", "text": "go"}])

    def _append(self, kind: str, content: list[dict[str, Any]], **message: Any) -> None:
        self.second += 1
        self.rows.append(
            {
                "type": kind,
                "timestamp": f"2026-01-01T00:{self.second // 60:02d}:{self.second % 60:02d}Z",
                "message": {"role": kind, "content": content, **message},
            }
        )

    def _use(self, call_id: str, message_id: str | None = None) -> None:
        self._append(
            "assistant",
            [{"type": "tool_use", "id": call_id, "name": "Bash", "input": {}}],
            id=f"msg_{self.messages}" if message_id is None else message_id,
        )

    def _result(self, call_id: str, failed: bool) -> None:
        self._append("user", [{"type": "tool_result", "tool_use_id": call_id, "is_error": failed}])

    def _helper(self, call_id: str, failed: bool) -> None:
        """A call and its result in a subagent's records inside the parent transcript."""
        self._use(call_id, f"msg_{call_id}")
        self.rows[-1]["isSidechain"] = True
        self._result(call_id, failed)
        self.rows[-1]["isSidechain"] = True

    def together(self, *outcomes: bool, interleaved: bool = False) -> None:
        """One message's calls, each outcome True where the call failed."""
        self.messages += 1
        ids = [f"toolu_{self.messages}_{index}" for index in range(len(outcomes))]
        if interleaved:
            for call_id, failed in zip(ids, outcomes, strict=True):
                self._use(call_id)
                self._result(call_id, failed)
            return
        for call_id in ids:
            self._use(call_id)
        for call_id, failed in zip(ids, outcomes, strict=True):
            self._result(call_id, failed)

    def play(self, script: str) -> None:
        """Write the calls a row describes.

        A run of `F` (failed) and `.` (worked) is one message's calls, `~` first where each
        result follows its call. The words add one record, or move the clock or the message on.
        """
        for word in script.split():
            kind, _, rest = word.partition(":")
            if kind == "use":
                call_id, sep, message = rest.partition(":")
                self._use(call_id, message if sep else None)
            elif kind in {"result", "helper"}:
                call_id, _, mark = rest.partition(":")
                (self._result if kind == "result" else self._helper)(call_id, mark == "F")
            elif kind == "msg":
                self.messages += 1
            elif kind == "gap":
                self.second += 1200
            elif kind == "say":
                self._append("assistant", [{"type": "text", "text": "waiting"}])
            elif kind == "new":
                self._append("user", [{"type": "text", "text": "again"}])
            else:
                outcomes = [mark == "F" for mark in word.lstrip("~")]
                self.together(*outcomes, interleaved=word.startswith("~"))

    def signal(self, *, split: int | None = None, **overrides: Any) -> dict[str, Any] | None:
        config, state = make_runtime(**overrides)
        lines = [json.dumps(row) + "\n" for row in self.rows]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.jsonl"
            if split is not None:
                path.write_text("".join(lines[:split]), encoding="utf-8")
                runtime_turns.scan_turns(config, state, str(path), "claude")
            path.write_text("".join(lines), encoding="utf-8")
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")
        return runtime_turns.loop_signal(scan, config)

    def test_failures_from_one_attempt_or_a_broken_run_raise_nothing(self) -> None:
        rows = (
            ("one-attempt", ". FFFF"),
            ("one-attempt", ". ~FFFF"),
            *(
                ("partly-worked", f"{'. ' * 8}F F F {mark}{attempt} F")
                for attempt in ("F.", ".F", "F.F")
                for mark in ("", "~")
            ),
            ("worked-before-sibling", f"{'. ' * 8}.F F F F"),
            ("quiet-sibling", "F F F F msg use:slow use:fail result:fail:F gap result:slow:."),
            (
                "success-between",
                (
                    f"{'. ' * 12}use:a:msg_a use:b:msg_b use:c:msg_c F F F msg use:fails use:works "
                    "result:fails:F result:a:. result:b:F result:c:F result:works:."
                ),
            ),
        )
        for index, (label, script) in enumerate(rows):
            with self.subTest(label, row=index):
                self.setUp()
                self.play(script)
                self.assertIsNone(self.signal())

    def test_a_reader_is_told_how_many_attempts_failed_and_whether_calls_worked_since(self) -> None:
        four = "F F F F"
        # label, the calls (see `play`), what the signal says; None is a key it does not carry
        rows: tuple[tuple[str, str, dict[str, Any]], ...] = (
            ("all-together", "FFFF", {"errors": 1, "failures": 4, "together": True}),
            ("one-after-another", four, {"errors": 4, "together": None, "recovered": None}),
            ("later-worked", f"{four} .", {"errors": 4, "recovered": True}),
            ("failed-again", f"{four} . F", {"recovered": None}),
            ("older-result", ". " + "result:earlier:F " * 4, {"errors": 4, "together": None}),
            ("all-failed-run", "F F F FF", {"errors": 4}),
            ("mostly-failed", "FF. FF. FF. F.", {"errors": 1, "failures": 7, "recovered": True}),
            ("quiet-gap", ". F F F F F F F gap say", {"recovered": None}),
            ("new-request", f"FF . new {four}", {"recovered": None, "together": None}),
            (
                "partly-keeps-run",
                (
                    f"{'. ' * 7}use:old F F F msg use:fails use:works result:fails:F result:old:F "
                    "result:works:."
                ),
                {"errors": 4, "failures": 5},
            ),
            ("grouped", f"F. {four}", {"together": True}),
            (
                "empty-id",
                ". " + " ".join(f"use:{n}: result:{n}:F" for n in "abcd"),
                {"errors": 4, "together": None},
            ),
            ("late-success", f"use:old {four} result:old:.", {"recovered": None}),
            ("late-failure", f". use:old {four} . result:old:F", {"recovered": True}),
            ("subagent-worked", f"{four} helper:child:.", {"recovered": None}),
            (
                "subagent-between",
                f"{four} msg use:mine helper:child:F result:mine:.",
                {"recovered": True},
            ),
            ("waiting", f"{four} . msg use:waiting", {"recovered": None}),
            ("grows", f"{four} ~.F", {"recovered": True}),
            ("request-forgets-worked", ". new " + "result:earlier:F " * 4, {"recovered": None}),
            (
                "waiting-no-id",
                f"{four} use:worked: result:worked:. use:waiting:",
                {"recovered": None},
            ),
            ("first-sibling", f"{four} .F", {"recovered": True}),
        )
        for label, script, want in rows:
            with self.subTest(label):
                self.setUp()
                self.play(script)
                signal = self.signal()
                assert signal is not None
                self.assertEqual(want, {key: signal.get(key) for key in want})

    def test_a_scan_split_anywhere_says_the_same(self) -> None:
        for _ in range(3):
            self.together(True)
        self.together(True, True, False, interleaved=True)
        self.together(False, True, True)
        for _ in range(3):
            self.together(True)
        self.together(True, True, True)
        whole = self.signal()
        assert whole is not None
        for split in range(1, len(self.rows)):
            with self.subTest(split=split):
                self.assertEqual(whole, self.signal(split=split))

    def test_recovery_read_before_skipped_bytes_is_not_carried_over(self) -> None:
        for _ in range(4):
            self.together(True)
        self.together(False)
        config, state = make_runtime(turn_scan_max_bytes=600)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.jsonl"
            body = "".join(json.dumps(row) + "\n" for row in self.rows)
            path.write_text(body, encoding="utf-8")
            config_all, _ = make_runtime()
            runtime_turns.scan_turns(config_all, state, str(path), "claude")
            filler = json.dumps({"type": "x", "pad": "p" * 700}) + "\n"
            path.write_text(body + filler + filler, encoding="utf-8")
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")
        signal = runtime_turns.loop_signal(scan, config)
        assert signal is not None
        self.assertNotIn("recovered", signal)

    def assert_recovered(self, expected: bool) -> dict[str, Any]:
        signal = self.signal()
        assert signal is not None
        self.assertEqual(expected, signal.get("recovered", False))
        return signal

    def test_a_call_read_before_skipped_bytes_cannot_recover_the_session(self) -> None:
        for _ in range(4):
            self.together(True)
        self._use("toolu_waiting", "msg_waiting")
        config_all, state = make_runtime()
        config, _ = make_runtime(turn_scan_max_bytes=600)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.jsonl"
            body = "".join(json.dumps(row) + "\n" for row in self.rows)
            path.write_text(body, encoding="utf-8")
            runtime_turns.scan_turns(config_all, state, str(path), "claude")
            self.rows.clear()
            self._result("toolu_waiting", False)
            filler = json.dumps({"type": "x", "pad": "p" * 700}) + "\n"
            tail = json.dumps(self.rows[0]) + "\n"
            path.write_text(body + filler + tail, encoding="utf-8")
            scan = runtime_turns.scan_turns(config, state, str(path), "claude")
        signal = runtime_turns.loop_signal(scan, config)
        assert signal is not None
        self.assertNotIn("recovered", signal)
