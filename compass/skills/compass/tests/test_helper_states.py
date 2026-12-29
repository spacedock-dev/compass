"""What a Claude Code helper's own log says it is doing."""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import helper_states
from compass_runtime import io as runtime_io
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


def notice(task: str, status: str | None = "completed", *, call_id: str = "") -> str:
    ending = f"<status>{status}</status>" if status else ""
    asked = f"<tool-use-id>{call_id}</tool-use-id>" if call_id else ""
    return f"<task-notification><task-id>{task}</task-id>{asked}{ending}</task-notification>"


def delivered(age: float, prompt: str, **extra: Any) -> dict[str, Any]:
    attachment = {"type": "queued_command", "prompt": prompt, **extra}
    return {"type": "attachment", "timestamp": stamp(age), "attachment": attachment}


NOTICE = {"origin": {"kind": "task-notification"}}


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

    # Finished needs nothing outstanding.

    def test_a_handed_back_result_is_no_finish_while_a_call_beside_it_is_open(self) -> None:
        self.append(said(100, call("a", "StructuredOutput"), call("b"), stop="tool_use"))
        self.append(result(99, "a"))
        self.assertEqual((helper_states.TOOL, NOW - 100), self.read())
        self.append(result(50, "b"))
        self.assertEqual(helper_states.QUIET, self.read()[0])

    def test_a_handed_back_result_is_no_finish_while_its_background_work_runs(self) -> None:
        self.append(calling(120, "a", "Agent"), result(119, "a", isAsync=True, agentId="nested"))
        self.append(calling(100, "b", "SubagentHandback"), result(99, "b"))
        self.assertEqual((helper_states.QUIET, NOW - 99), self.read())

    def test_every_wording_of_a_background_start_holds_the_finish_back(self) -> None:
        moved = "Command did not complete within its 120s timeout and was moved to the background"
        starts = {
            "asked for": ("Bash", "Command running in background with ID: b1. Output is"),
            "timed out": ("Bash", f"{moved} (ID: b1). Output is"),
            "timed out, older words": ("Bash", f"{moved} with ID: b1. Output is"),
            "timed out, no id": ("Bash", moved),
            "after a while": ("Bash", "Command was moved to the background (ID: b1) after running"),
            "for a message": ("Bash", "Command was moved to the background (ID: b1) so that a"),
            "by a person": ("Bash", "Command was manually backgrounded by user with ID: b1. "),
            "watch": ("Monitor", "Monitor started (task b1, timeout 300000ms). You will be"),
            "helper": (
                "Agent",
                "Async agent launched successfully.\nagentId: b1 (internal ID - do",
            ),
        }
        for name, (tool, words) in starts.items():
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(calling(201, "a", tool), result(200, "a", words), said(190, text()))
                self.assertEqual((helper_states.QUIET, NOW - 190), self.read())
                self.append(told(50, notice("b1", call_id="a"), **NOTICE), said(40, text()))
                self.assertEqual((helper_states.FINISHED, NOW - 40), self.read())

    def test_a_start_that_names_no_task_is_settled_by_its_call_or_its_structured_id(self) -> None:
        moved = "Command did not complete within its 120s timeout and was moved to the background"
        self.append(calling(201, "a"), result(200, "a", f"{moved}\nBuild ID: 77"))
        self.append(told(150, notice("b1", call_id="other"), **NOTICE), said(140, text()))
        self.assertEqual(helper_states.QUIET, self.read()[0])
        self.append(told(50, notice("b1", call_id="a"), **NOTICE), said(40, text()))
        self.assertEqual(helper_states.FINISHED, self.read()[0])
        # Two at once are two tasks.
        self.append(calling(39, "x"), result(38, "x", moved), calling(37, "y"))
        self.append(result(36, "y", moved), told(35, notice("b9", call_id="y"), **NOTICE))
        self.append(said(34, text()))
        self.assertEqual(helper_states.QUIET, self.read()[0])
        self.append(told(33, notice("b8", call_id="x"), **NOTICE), said(32, text()))
        self.assertEqual(helper_states.FINISHED, self.read()[0])
        self.append(calling(30, "b"), result(29, "b", moved, backgroundTaskId="b2"))
        self.append(calling(20, "s", "TaskStop", task_id="b2"), result(19, "s"), said(10, text()))
        self.assertEqual(helper_states.FINISHED, self.read()[0])

    def test_a_helper_that_ran_in_the_foreground_leaves_nothing_running(self) -> None:
        self.append(calling(201, "a", "Agent"), result(200, "a", "Found it", agentId="nested"))
        self.append(said(190, text()))
        self.assertEqual(helper_states.FINISHED, self.read()[0])

    # Each completion settles its own task.

    def test_a_batch_settles_only_the_tasks_that_ended(self) -> None:
        batch = notice("task-1") + "\n" + notice("task-2", None)
        for name, record in (
            ("queued", delivered(100, batch, commandMode="task-notification")),
            ("turn", told(100, batch, **NOTICE)),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(calling(210, "a"), result(209, "a", backgroundTaskId="task-1"))
                self.append(calling(208, "b"), result(207, "b", backgroundTaskId="task-2"))
                self.append(record, said(90, text()))
                self.assertEqual((helper_states.QUIET, NOW - 90), self.read())
                self.append(told(80, notice("task-2", "killed"), **NOTICE), said(70, text()))
                self.assertEqual(helper_states.FINISHED, self.read()[0])

    def test_only_a_status_that_ends_a_task_settles_it(self) -> None:
        self.append(calling(210, "a"), result(209, "a", backgroundTaskId="task-1"))
        self.append(told(100, notice("task-1", "running"), **NOTICE), said(90, text()))
        self.assertEqual(helper_states.QUIET, self.read()[0])

    def test_a_long_batch_is_read_past_the_usual_text_bound(self) -> None:
        self.append(calling(210, "a"), result(209, "a", backgroundTaskId="task-1"))
        batch = notice("other" + "x" * 60_000) + notice("task-1")
        self.append(told(100, batch, **NOTICE), said(90, text()))
        self.assertEqual(helper_states.FINISHED, self.read()[0])

    def test_a_notice_someone_quotes_settles_nothing_and_an_older_bare_one_does(self) -> None:
        for name, record, expected in (
            ("a person's", told(100, f"It said {notice('task-1')}"), helper_states.QUIET),
            (
                "another agent's",
                told(100, notice("task-1"), origin={"kind": "coordinator"}),
                helper_states.QUIET,
            ),
            ("with words after it", told(100, notice("task-1") + " Why?"), helper_states.QUIET),
            # Claude Code recorded no origin on these before it had the field.
            ("bare", told(100, notice("task-1")), helper_states.FINISHED),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(calling(210, "a"), result(209, "a", backgroundTaskId="task-1"))
                self.append(record, said(90, text()))
                self.assertEqual(expected, self.read()[0])

    # Work after a finish, and the stretch it starts.

    def test_a_message_the_queue_delivered_ends_a_finish_and_a_waiting_one_does_not(self) -> None:
        def queued(operation: str, **extra: Any) -> dict[str, Any]:
            return {
                "type": "queue-operation",
                "timestamp": stamp(20),
                "operation": operation,
                **extra,
            }

        for name, record, expected in (
            ("delivered", queued("remove", reason="delivered_to_agent"), helper_states.WORKING),
            ("absorbed", queued("remove", reason="absorbed_mid_turn"), helper_states.WORKING),
            ("waiting", queued("enqueue", content="More"), helper_states.FINISHED),
            ("withdrawn", queued("remove"), helper_states.FINISHED),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(told(400), said(300, text()), record)
                at = NOW - (20 if expected == helper_states.WORKING else 300)
                self.assertEqual((expected, at), self.read(active=True))

    def test_working_dates_from_the_message_that_started_this_stretch(self) -> None:
        self.append(told(7200), calling(7100, "a"), result(7090, "a"))
        self.assertEqual((helper_states.WORKING, NOW - 7200), self.read(active=True))
        # A message that arrives in the middle of the work does not restart it.
        self.append(delivered(7050, "Also this"), told(7049, "<system-reminder>", isMeta=True))
        self.assertEqual((helper_states.WORKING, NOW - 7200), self.read(active=True))
        self.append(said(7000, text()), told(60), calling(50, "b"), result(40, "b"))
        self.assertEqual((helper_states.WORKING, NOW - 60), self.read(active=True))

    def test_every_way_a_turn_stops_lets_the_next_message_start_a_stretch(self) -> None:
        interrupted = [{"type": "text", "text": "[Request interrupted by user for tool use]"}]
        for name, stopped in (
            ("an API error", [said(3000, text("API Error"), isApiErrorMessage=True)]),
            ("cut off", [said(3000, text(), stop="max_tokens")]),
            (
                "interrupted",
                [calling(3001, "a"), told(3000) | {"message": {"content": interrupted}}],
            ),
            ("handed back", [calling(3001, "a", "StructuredOutput"), result(3000, "a")]),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(told(7200), *stopped, told(60), calling(50, "b"), result(40, "b"))
                self.assertEqual((helper_states.WORKING, NOW - 60), self.read(active=True))

    def test_a_new_message_abandons_an_open_call(self) -> None:
        self.append(told(200), calling(100, "a"), told(50, "[Request interrupted by user]"))
        self.assertEqual((helper_states.QUIET, NOW - 50), self.read())

    def test_a_compaction_leaves_no_open_call_and_no_finish(self) -> None:
        boundary = {"type": "system", "subtype": "compact_boundary", "timestamp": stamp(6)}
        self.append(told(300), calling(100, "a"), boundary)
        self.assertEqual((helper_states.WORKING, NOW - 300), self.read(active=True))
        self.assertEqual((helper_states.QUIET, NOW - 6), self.read())
        self.append(said(5, text()), boundary | {"timestamp": stamp(4)})
        self.assertEqual((helper_states.QUIET, NOW - 4), self.read())
        # Any other system record is bookkeeping.
        self.append(calling(3, "b"), {"type": "system", "subtype": "turn_duration"})
        self.assertEqual(helper_states.TOOL, self.read()[0])

    # Times.

    def test_a_finish_with_no_time_of_its_own_borrows_none(self) -> None:
        for name, bad in (("missing", {}), ("unreadable", {"timestamp": "yesterday"})):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                undated = {k: v for k, v in said(5, text()).items() if k != "timestamp"} | bad
                self.append(told(300), undated)
                self.assertEqual((helper_states.FINISHED, None), self.read())
                self.assertEqual((helper_states.TURN_ENDED, None), self.read(teammate=True))
        self.path.unlink()
        self.append(undated)
        self.assertEqual((helper_states.FINISHED, None), self.read())

    def test_a_time_still_to_come_is_not_published(self) -> None:
        self.append(said(-3600, text()))
        self.assertEqual((helper_states.FINISHED, None), self.read())
        self.append(told(-3700))
        self.assertEqual((helper_states.WORKING, None), self.read(active=True))
        self.append(calling(-3800, "a"))
        self.assertEqual((helper_states.QUIET, None), self.read())

    def test_an_older_reply_written_late_does_not_answer_newer_work(self) -> None:
        self.append(told(400), said(190, text()), told(80), said(180, text("Late block")))
        self.assertEqual((helper_states.QUIET, NOW - 80), self.read())
        self.append(said(70, text()))
        self.assertEqual((helper_states.FINISHED, NOW - 70), self.read())

    # Reading.

    def counted(self) -> tuple[int, helper_states.HelperLog | None]:
        """One read of the log, and the bytes it took from the file."""
        budget = runtime_io.ReadBudget(helper_states.COLLECTION_READ_BYTES)
        log = helper_states.read_log(self.config, self.state, str(self.path), budget)
        return budget.spent, log

    def test_a_log_is_read_once_and_then_only_where_it_grew(self) -> None:
        self.append(told(400, "x" * 50_000), said(300, text()))
        spent, first = self.counted()
        self.assertGreaterEqual(spent, self.path.stat().st_size)
        self.assertEqual((0, first), self.counted())
        self.append(calling(50, "a"))
        spent, log = self.counted()
        self.assertLess(spent, 5_000)
        self.assertEqual((helper_states.TOOL, NOW - 50), self.read())
        self.assertTrue(first and first.final_message, "a held reading must not change")
        self.append(result(40, "a", backgroundTaskId="task-1"))
        self.assertEqual(helper_states.QUIET, self.read()[0])
        self.assertTrue(log and log.calls, "a held reading must not change")
        self.assertFalse(log and log.background, "a held reading must not change")

    def test_a_log_rewritten_in_place_is_read_again(self) -> None:
        old = [told(300), said(150, text())]
        length = len("".join(json.dumps(line) + "\n" for line in old))
        for name, size in (("shorter", length - 40), ("same size", length), ("longer", 9_000)):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.append(*old)
                os.utime(self.path, (NOW - 150, NOW - 150))
                before = self.path.stat()
                self.assertEqual(helper_states.FINISHED, self.read()[0])
                line = json.dumps(told(2)) + "\n"
                with self.path.open("r+", encoding="utf-8") as out:
                    out.truncate(0)
                    out.write(line + "\n" * (size - len(line)))
                self.assertEqual(
                    (before.st_ino, size), (self.path.stat().st_ino, self.path.stat().st_size)
                )
                self.assertEqual((helper_states.QUIET, NOW - 2), self.read())

    def test_a_change_of_the_same_length_far_from_the_end_is_read(self) -> None:
        self.append(told(300), said(150, text()), {"type": "snapshot", "data": "x" * 5_000})
        self.assertEqual(helper_states.FINISHED, self.read()[0])
        whole = self.path.read_bytes()
        os.utime(self.path, (NOW - 150, NOW - 150))
        self.read()
        with self.path.open("r+b") as out:
            out.write(whole.replace(b"end_turn", b"pause_it"))
        self.assertEqual(len(whole), self.path.stat().st_size)
        self.assertEqual((helper_states.QUIET, NOW - 150), self.read())

    def test_an_unfinished_line_is_not_read_again_until_it_ends(self) -> None:
        self.append(calling(60, "a"))
        whole = json.dumps(result(50, "a", "x" * 400_000)).encode() + b"\n"
        with self.path.open("ab") as out:
            out.write(whole[:300_000])
        self.assertGreater(self.counted()[0], 300_000)
        self.assertEqual(0, self.counted()[0])
        with self.path.open("ab") as out:
            out.write(whole[300_000:300_100])
        self.assertLess(self.counted()[0], 5_000)
        self.assertEqual(helper_states.TOOL, self.read()[0])
        with self.path.open("ab") as out:
            out.write(whole[300_100:])
        self.assertEqual((helper_states.QUIET, NOW - 50), self.read())

    def test_a_ceiling_leaves_a_helper_unread_and_the_next_collection_goes_on(self) -> None:
        self.append(told(400), *[calling(300, f"c{n}", note="x" * 900) for n in range(20)])
        self.append(said(200, text()))
        states = []
        with mock.patch.object(helper_states, "COLLECTION_READ_BYTES", 8_000):
            for _ in range(8):
                spent, log = self.counted()
                self.assertLessEqual(spent, 8_000 + 2 * helper_states.CHECKPOINT_BYTES)
                states.append(helper_states.helper_state(self.config, log, NOW, active=False)[0])
        self.assertEqual({None, helper_states.FINISHED}, set(states))
        self.assertEqual(sorted(states, key=bool), states, "once read it stays read")

    def test_a_spent_ceiling_opens_nothing(self) -> None:
        self.append(said(200, text()))
        with mock.patch.object(runtime_io, "open_harness") as opened:
            spent = runtime_io.ReadBudget(10, 10)
            self.assertIsNone(
                helper_states.read_log(self.config, self.state, str(self.path), spent)
            )
        opened.assert_not_called()

    def test_a_line_too_long_to_read_leaves_no_state_and_is_not_tried_again(self) -> None:
        self.append(said(200, text("x" * 5_000)), said(100, text()))
        with mock.patch.object(helper_states, "LINE_MAX_BYTES", 2_000):
            spent, log = self.counted()
            self.assertIsNone(log)
            self.assertLess(spent, 5_000)
            self.assertEqual((0, None), self.counted())
            self.append(said(50, text()))
            self.assertEqual((0, None), self.counted())
            self.path.write_text(json.dumps(said(40, text())) + "\n")
            self.assertEqual((helper_states.FINISHED, NOW - 40), self.read())

    def test_an_unfinished_line_that_grows_too_long_leaves_no_state(self) -> None:
        self.append(said(200, text()))
        with (
            mock.patch.object(helper_states, "LINE_MAX_BYTES", 2_000),
            self.path.open("ab", buffering=0) as out,
        ):
            out.write(b"x" * 1_500)
            self.assertIsNotNone(self.counted()[1])
            out.write(b"x" * 1_000)
            self.assertIsNone(self.counted()[1])

    def test_interrupted_stops_do_not_pile_up(self) -> None:
        for n in range(20):
            self.append(calling(100, f"s{n}", "TaskStop", task_id=f"t{n}"), told(90))
        log = helper_states.read_log(self.config, self.state, str(self.path))
        self.assertEqual({}, log and log.calls)
        # Its result arrives after all: the stop was let go of, so it settles nothing.
        self.append(calling(80, "a"), result(79, "a", backgroundTaskId="t1"), result(78, "s1"))
        self.append(said(70, text()))
        self.assertEqual(helper_states.QUIET, self.read()[0])

    def test_the_cache_keeps_a_bounded_number_of_logs(self) -> None:
        self.config = dataclasses.replace(self.config, max_cache_entries=3)
        for n in range(6):
            self.path = self.path.with_name(f"agent-{n}.jsonl")
            self.append(said(10, text()))
            self.read()
        self.assertEqual(3, len(self.state.helper_log_cache))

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
