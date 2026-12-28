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

    def test_a_reader_is_not_told_of_four_failures_that_were_one_attempt(self) -> None:
        for interleaved in (False, True):
            with self.subTest(interleaved=interleaved):
                self.setUp()
                self.together(False)
                self.together(True, True, True, True, interleaved=interleaved)
                self.assertIsNone(self.signal())

    def test_a_reader_is_told_calls_that_all_failed_together_were_one_attempt(self) -> None:
        self.together(True, True, True, True)
        signal = self.signal()
        assert signal is not None
        self.assertEqual((1, 4, True), (signal["errors"], signal["failures"], signal["together"]))

    def test_a_reader_still_sees_four_failures_sent_one_after_another(self) -> None:
        for _ in range(4):
            self.together(True)
        signal = self.signal()
        assert signal is not None
        self.assertEqual(4, signal["errors"])
        self.assertNotIn("together", signal)
        self.assertNotIn("recovered", signal)

    def test_a_reader_is_told_later_calls_worked(self) -> None:
        for _ in range(4):
            self.together(True)
        self.together(False)
        signal = self.signal()
        assert signal is not None
        self.assertEqual((4, True), (signal["errors"], signal["recovered"]))

    def test_a_reader_is_not_told_of_recovery_once_calls_fail_again(self) -> None:
        for _ in range(4):
            self.together(True)
        self.together(False)
        self.together(True)
        signal = self.signal()
        assert signal is not None
        self.assertNotIn("recovered", signal)

    def test_an_attempt_that_partly_worked_does_not_extend_the_run(self) -> None:
        for outcomes in ((True, False), (False, True), (True, False, True)):
            for interleaved in (False, True):
                with self.subTest(outcomes=outcomes, interleaved=interleaved):
                    self.setUp()
                    for _ in range(8):
                        self.together(False)
                    for _ in range(3):
                        self.together(True)
                    self.together(*outcomes, interleaved=interleaved)
                    self.together(True)
                    self.assertIsNone(self.signal())

    def test_an_attempt_that_worked_before_its_sibling_failed_is_not_counted(self) -> None:
        for _ in range(8):
            self.together(False)
        self.together(False, True)
        for _ in range(3):
            self.together(True)
        self.assertIsNone(self.signal())

    def test_a_result_of_an_older_call_is_its_own_attempt(self) -> None:
        self.together(False)
        for _ in range(4):
            self._result("toolu_earlier", True)
        signal = self.signal()
        assert signal is not None
        self.assertEqual(4, signal["errors"])
        self.assertNotIn("together", signal)

    def test_an_attempt_that_all_failed_extends_the_run_by_one(self) -> None:
        for _ in range(3):
            self.together(True)
        self.together(True, True)
        signal = self.signal()
        assert signal is not None
        self.assertEqual(4, signal["errors"])

    def test_a_reader_still_hears_of_a_turn_that_mostly_failed_in_mixed_attempts(self) -> None:
        for _ in range(3):
            self.together(True, True, False)
        self.together(True, False)
        signal = self.signal()
        assert signal is not None
        self.assertEqual((1, 7, True), (signal["errors"], signal["failures"], signal["recovered"]))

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

    def test_a_long_quiet_sibling_does_not_bring_back_a_cleared_run(self) -> None:
        for _ in range(4):
            self.together(True)
        self.messages += 1
        self._use("toolu_slow")
        self._use("toolu_fail")
        self._result("toolu_fail", True)
        self.second += 1200
        self._result("toolu_slow", False)
        self.assertIsNone(self.signal())

    def test_a_quiet_gap_alone_is_not_recovery(self) -> None:
        self.together(False)
        for _ in range(7):
            self.together(True)
        self.second += 1200
        self._append("assistant", [{"type": "text", "text": "waiting"}])
        signal = self.signal()
        assert signal is not None
        self.assertNotIn("recovered", signal)

    def test_a_new_request_forgets_the_last_one(self) -> None:
        self.together(True, True)
        self.together(False)
        self._append("user", [{"type": "text", "text": "again"}])
        for _ in range(4):
            self.together(True)
        signal = self.signal()
        assert signal is not None
        self.assertNotIn("recovered", signal)
        self.assertNotIn("together", signal)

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

    def test_a_late_success_of_an_older_call_is_not_recovery(self) -> None:
        self._use("toolu_old")
        for _ in range(4):
            self.together(True)
        self._result("toolu_old", False)
        self.assert_recovered(False)

    def test_a_late_failure_of_an_older_call_does_not_take_recovery_back(self) -> None:
        self.together(False)
        self._use("toolu_old")
        for _ in range(4):
            self.together(True)
        self.together(False)
        self._result("toolu_old", True)
        self.assert_recovered(True)

    def test_a_subagent_call_that_worked_is_not_recovery(self) -> None:
        for _ in range(4):
            self.together(True)
        self._helper("toolu_child", False)
        self.assert_recovered(False)

    def test_a_subagent_call_between_siblings_does_not_hide_that_one_worked(self) -> None:
        for _ in range(4):
            self.together(True)
        self.messages += 1
        self._use("toolu_mine")
        self._helper("toolu_child", True)
        self._result("toolu_mine", False)
        self.assert_recovered(True)

    def test_a_call_still_waiting_for_its_result_is_not_recovery(self) -> None:
        for _ in range(4):
            self.together(True)
        self.together(False)
        self.messages += 1
        self._use("toolu_waiting")
        self.assert_recovered(False)

    def test_an_attempt_with_a_call_that_worked_stays_recovered_as_it_grows(self) -> None:
        for _ in range(4):
            self.together(True)
        self.together(False, True, interleaved=True)
        self.assert_recovered(True)

    def test_a_partly_worked_attempt_keeps_the_run_that_other_failures_made(self) -> None:
        for _ in range(7):
            self.together(False)
        self._use("toolu_old")
        for _ in range(3):
            self.together(True)
        self.messages += 1
        self._use("toolu_fails")
        self._use("toolu_works")
        self._result("toolu_fails", True)
        self._result("toolu_old", True)
        self._result("toolu_works", False)
        signal = self.signal()
        assert signal is not None
        self.assertEqual((4, 5), (signal["errors"], signal["failures"]))

    def test_a_success_between_siblings_still_ends_the_run_they_are_taken_out_of(self) -> None:
        for _ in range(12):
            self.together(False)
        for call_id in ("toolu_a", "toolu_b", "toolu_c"):
            self._use(call_id, f"msg_{call_id}")
        for _ in range(3):
            self.together(True)
        self.messages += 1
        self._use("toolu_fails")
        self._use("toolu_works")
        self._result("toolu_fails", True)
        self._result("toolu_a", False)
        self._result("toolu_b", True)
        self._result("toolu_c", True)
        self._result("toolu_works", False)
        self.assertIsNone(self.signal())

    def test_a_reader_is_told_tries_were_grouped_once_a_sibling_worked(self) -> None:
        self.together(True, False)
        for _ in range(4):
            self.together(True)
        signal = self.signal()
        assert signal is not None
        self.assertIs(True, signal.get("together"))

    def test_messages_with_an_empty_id_are_separate_attempts(self) -> None:
        self.together(False)
        for index in range(4):
            self._use(f"toolu_{index}", "")
            self._result(f"toolu_{index}", True)
        signal = self.signal()
        assert signal is not None
        self.assertEqual(4, signal["errors"])
        self.assertNotIn("together", signal)

    def test_a_new_request_alone_forgets_that_calls_had_worked(self) -> None:
        self.together(False)
        self._append("user", [{"type": "text", "text": "again"}])
        for _ in range(4):
            self._result("toolu_earlier", True)
        self.assert_recovered(False)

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

    def test_a_waiting_call_with_no_message_id_is_not_recovery(self) -> None:
        for _ in range(4):
            self.together(True)
        self._use("toolu_worked", "")
        self._result("toolu_worked", False)
        self._use("toolu_waiting", "")
        self.assert_recovered(False)

    def test_a_first_sibling_that_worked_after_the_others_were_sent_is_recovery(self) -> None:
        for _ in range(4):
            self.together(True)
        self.together(False, True)
        self.assert_recovered(True)
