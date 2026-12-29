"""What a Claude Code helper's own log says it is doing."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from compass_runtime import helper_states
from compass_runtime import sessions as runtime_sessions

from .support import make_runtime

NOW = 1_700_000_000.0


def stamp(age: float) -> str:
    return datetime.fromtimestamp(NOW - age, UTC).isoformat()


def said(
    age: float, *blocks: dict[str, Any], stop: str | None = "end_turn", **extra: Any
) -> dict[str, Any]:
    message = {"id": f"msg-{age}", "content": list(blocks), "stop_reason": stop}
    return {"type": "assistant", "timestamp": stamp(age), "message": message, **extra}


def text(words: str = "Done.") -> dict[str, Any]:
    return {"type": "text", "text": words}


def call(call_id: str, name: str = "Bash", **asked: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": call_id, "name": name, "input": asked}


def calling(
    age: float, call_id: str, name: str = "Bash", *, stop: str = "tool_use", **asked: Any
) -> dict[str, Any]:
    return said(age, call(call_id, name, **asked), stop=stop)


def result(
    age: float, call_id: str, words: str = "ok", *, error: bool = False, **structured: Any
) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": call_id, "content": words, "is_error": error}
    record = {"type": "user", "timestamp": stamp(age), "message": {"content": [block]}}
    return {**record, "toolUseResult": structured} if structured else record


def told(age: float, words: str = "Now check the docs", **extra: Any) -> dict[str, Any]:
    return {"type": "user", "timestamp": stamp(age), "message": {"content": words}, **extra}


def notice(task: str, status: str | None = "completed") -> str:
    ending = f"<status>{status}</status>" if status else ""
    return f"<task-notification><task-id>{task}</task-id>{ending}</task-notification>"


class HelperStateTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "agent-one.jsonl"
        self.config, self.state = make_runtime()

    def append(self, *lines: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as out:
            out.writelines(json.dumps(line) + "\n" for line in lines)

    def read(self, **asked: Any) -> tuple[str | None, float | None]:
        log = helper_states.read_log(self.config, self.state, str(self.path))
        return helper_states.helper_state(self.config, log, NOW, **{"active": False, **asked})

    def test_a_long_command_and_a_finish_are_told_apart(self) -> None:
        # The defect: 170 seconds into a command, `active` is False, as it is after a finish.
        self.append(told(400), calling(170, "a"))
        self.assertEqual((helper_states.TOOL, NOW - 170), self.read())
        self.append(result(100, "a"), said(95, text()))
        self.assertEqual((helper_states.FINISHED, NOW - 95), self.read())

    def test_the_oldest_of_several_open_calls_dates_the_state(self) -> None:
        first = said(200, call("a"), stop="tool_use")
        second = said(150, call("b"), stop="tool_use")
        second["message"]["id"] = first["message"]["id"]
        self.append(first, second)
        self.assertEqual((helper_states.TOOL, NOW - 200), self.read())
        self.append(result(140, "a"))
        self.assertEqual((helper_states.TOOL, NOW - 150), self.read())

    def test_an_unanswered_call_stops_counting_at_the_cap(self) -> None:
        cap = self.config.claude_tool_in_flight_max_sec
        self.append(calling(cap + 1, "a"))
        self.assertEqual((helper_states.QUIET, NOW - cap - 1), self.read())

    def test_a_tool_call_recorded_as_an_end_of_turn_is_not_a_finish(self) -> None:
        self.append(calling(60, "a", stop="end_turn"))
        self.assertEqual(helper_states.TOOL, self.read()[0])
        self.append(said(50, text("Running it"), call("b")))
        self.assertEqual((helper_states.TOOL, NOW - 50), self.read())

    def test_only_a_real_final_message_is_a_finish(self) -> None:
        for name, record in (
            ("thinking alone", said(100, {"type": "thinking", "thinking": ""})),
            ("cut off", said(100, text(), stop="max_tokens")),
            ("no stop reason", said(100, text(), stop=None)),
            ("an API error", said(100, text("API Error"), isApiErrorMessage=True)),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(record)
                self.assertEqual((helper_states.QUIET, NOW - 100), self.read())
                self.assertEqual(helper_states.WORKING, self.read(active=True)[0])

    def test_a_result_handed_back_through_a_tool_is_a_finish(self) -> None:
        for name in ("SubagentHandback", "StructuredOutput"):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(calling(120, "a", name))
                self.assertEqual(helper_states.TOOL, self.read()[0])
                self.append(result(119, "a", error=True))
                self.assertEqual(helper_states.QUIET, self.read()[0])
                self.append(calling(110, "b", name), result(109, "b"))
                self.assertEqual((helper_states.FINISHED, NOW - 109), self.read())

    def test_a_finished_helper_sent_more_work_is_working_again(self) -> None:
        for name, more in (
            ("a prompt", told(20, isMeta=True)),
            (
                "a queued message",
                {
                    "type": "attachment",
                    "timestamp": stamp(20),
                    "attachment": {"type": "queued_command", "prompt": "More"},
                },
            ),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(told(400), said(300, text()))
                self.assertEqual(helper_states.FINISHED, self.read()[0])
                self.append(more)
                self.assertEqual((helper_states.WORKING, NOW - 20), self.read(active=True))
                self.assertEqual((helper_states.QUIET, NOW - 20), self.read())
                self.append(said(5, text()))
                self.assertEqual((helper_states.FINISHED, NOW - 5), self.read(active=True))

    def test_bookkeeping_after_a_finish_leaves_it_standing(self) -> None:
        self.append(
            said(300, text()),
            {"type": "attachment", "timestamp": stamp(1), "attachment": {"type": "snapshot"}},
            {"type": "cost-state", "timestamp": stamp(1)},
        )
        self.assertEqual((helper_states.FINISHED, NOW - 300), self.read(active=True))

    def test_a_turn_ended_over_background_work_is_not_a_finish(self) -> None:
        launches = {
            "structured": result(200, "a", backgroundTaskId="task-1"),
            "words": result(200, "a", "Command running in background with ID: task-1. Output"),
            "helper": result(200, "a", isAsync=True, agentId="task-1"),
        }
        for name, launched in launches.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(calling(201, "a"), launched, said(190, text("Waiting for it")))
                self.assertEqual((helper_states.QUIET, NOW - 190), self.read())
                # A notice with no status is progress, and the work goes on.
                progress = told(60, notice("task-1", None), origin={"kind": "task-notification"})
                self.append(progress, said(55, text()))
                self.assertEqual(helper_states.QUIET, self.read()[0])
                self.append(
                    told(50, notice("task-1"), origin={"kind": "task-notification"}),
                    said(40, text()),
                )
                self.assertEqual((helper_states.FINISHED, NOW - 40), self.read())

    def test_background_work_can_be_settled_by_a_queued_notice_or_a_stop(self) -> None:
        queued = {
            "type": "attachment",
            "timestamp": stamp(100),
            "attachment": {
                "type": "queued_command",
                "commandMode": "task-notification",
                "prompt": notice("task-1", "failed"),
            },
        }
        for name, ending in (
            ("notice", [queued]),
            ("stop", [calling(100, "s", "TaskStop", task_id="task-1"), result(99, "s")]),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(calling(201, "a"), result(200, "a", backgroundTaskId="task-1"))
                self.append(*ending, said(40, text()))
                self.assertEqual(helper_states.FINISHED, self.read()[0])

    def test_a_refused_stop_and_a_quoted_notice_settle_nothing(self) -> None:
        self.append(
            calling(201, "a"),
            result(200, "a", backgroundTaskId="task-1"),
            calling(100, "s", "TaskStop", task_id="task-1"),
            result(99, "s", error=True),
            calling(98, "r", "Read"),
            result(97, "r", notice("task-1")),
            said(40, text()),
        )
        self.assertEqual(helper_states.QUIET, self.read()[0])

    def test_a_task_list_id_is_not_background_work_and_a_watch_is(self) -> None:
        for name, expected in (
            ("TaskUpdate", helper_states.FINISHED),
            ("Monitor", helper_states.QUIET),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(calling(201, "a", name), result(200, "a", taskId="7"))
                self.append(said(40, text()))
                self.assertEqual(expected, self.read()[0])

    def test_a_teammates_final_message_ends_its_turn_and_no_more(self) -> None:
        self.append(calling(201, "a"), result(200, "a", backgroundTaskId="task-1"))
        self.append(said(100, text()))
        self.assertEqual((helper_states.TURN_ENDED, NOW - 100), self.read(teammate=True))
        self.append(told(30, "<teammate-message>"))
        self.assertEqual(helper_states.WORKING, self.read(teammate=True, active=True)[0])

    def test_a_teammate_asked_to_stop_after_its_turn_has_still_ended_it(self) -> None:
        stop = '<teammate-message teammate_id="lead">\n{"type":"shutdown_request","requestId":"1"}'
        ended = (helper_states.TURN_ENDED, NOW - 300)
        self.append(told(400), said(300, text()), told(280, stop))
        self.assertEqual(ended, self.read(teammate=True))
        # It loads the tool to agree with, and the process exits before its reply is logged.
        self.append(calling(270, "a", "ToolSearch"), result(269, "a"))
        self.append(calling(268, "b", "SendMessage"))
        self.assertEqual(ended, self.read(teammate=True))
        self.assertEqual(helper_states.TOOL, self.read(teammate=True, active=True)[0])
        # Declining and going on is work, and so is any other message.
        self.append(result(267, "b"), calling(200, "c", "Bash"), result(199, "c"))
        self.assertEqual((helper_states.QUIET, NOW - 199), self.read(teammate=True))
        self.append(said(150, text()), told(140, stop), told(130, "One more thing"))
        self.assertEqual((helper_states.QUIET, NOW - 130), self.read(teammate=True))

    def test_a_teammate_asked_to_stop_in_the_middle_of_its_work_did_not_finish(self) -> None:
        stop = '<teammate-message teammate_id="lead">\n{"type":"shutdown_request","requestId":"1"}'
        self.append(calling(300, "a"), result(299, "a"), told(280, stop))
        self.assertEqual((helper_states.QUIET, NOW - 280), self.read(teammate=True))

    def test_a_teammate_its_team_marks_inactive_is_in_no_tool_call(self) -> None:
        self.append(calling(100, "a"))
        self.assertEqual(helper_states.TOOL, self.read(teammate=True)[0])
        self.assertEqual(helper_states.QUIET, self.read(teammate=True, left=True)[0])

    def test_no_evidence_is_no_state(self) -> None:
        self.assertEqual((None, None), self.read(active=True))
        self.append({"type": "permission-mode"})
        self.assertEqual((None, None), self.read(active=True))

    def test_hostile_records_are_skipped(self) -> None:
        self.path.write_bytes(b'\xff\xfe\n[1]\n{"type": ["user"]}\nnot json\n')
        self.append(
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": []}]}},
            {
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "id": "x", "name": []}]},
            },
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": {}}]}},
            {"type": "attachment", "attachment": "x"},
            said(10, text()),
        )
        self.assertEqual((helper_states.FINISHED, NOW - 10), self.read())

    def test_a_log_is_read_once_and_then_only_where_it_grew(self) -> None:
        self.append(told(400), said(300, text()))
        first = helper_states.read_log(self.config, self.state, str(self.path))
        self.assertIs(first, helper_states.read_log(self.config, self.state, str(self.path)))
        # The start is overwritten in place, so only a reader that goes on from the end is right.
        with self.path.open("r+b") as out:
            out.write(b"#" * 20)
        self.append(calling(50, "a"))
        self.assertEqual((helper_states.TOOL, NOW - 50), self.read())
        self.assertTrue(first and first.final_message, "a held reading must not change")
        calling_log = helper_states.read_log(self.config, self.state, str(self.path))
        self.append(result(40, "a"))
        self.assertEqual(helper_states.QUIET, self.read()[0])
        self.assertTrue(calling_log and calling_log.calls, "a held reading must not change")

    def test_a_half_written_line_waits_and_a_replaced_log_starts_again(self) -> None:
        self.append(calling(60, "a"))
        whole = json.dumps(result(50, "a")).encode() + b"\n"
        with self.path.open("ab") as out:
            out.write(whole[:30])
        self.assertEqual(helper_states.TOOL, self.read()[0])
        with self.path.open("ab") as out:
            out.write(whole[30:])
        self.assertEqual((helper_states.QUIET, NOW - 50), self.read())
        fresh = self.path.with_suffix(".new")
        fresh.write_text(json.dumps(said(5, text())) + "\n" * 2000)
        os.replace(fresh, self.path)
        self.assertEqual((helper_states.FINISHED, NOW - 5), self.read())


class RosterCapTest(unittest.TestCase):
    def test_a_helper_in_a_long_tool_call_outranks_finished_ones(self) -> None:
        roster = [{"name": "old", "active": False, "state": "tool", "started_at": 1.0}]
        roster += [
            {"name": "done", "active": False, "state": "finished", "started_at": 9.0}
            for _ in range(3)
        ]
        kept, omitted = runtime_sessions.cap_subagents_roster(roster, cap=2)
        self.assertEqual((["old", "done"], 2), ([row["name"] for row in kept], omitted))
