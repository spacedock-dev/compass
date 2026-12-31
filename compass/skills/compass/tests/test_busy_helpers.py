"""A session whose helper still has a command open is not idle, however its own turn ended."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from compass_runtime import (
    aggregate,
    claude_data,
    observation,
    terminal_project,
    terminal_sessions,
)
from compass_runtime.collectors import claude as claude_collector

from .support import runtime, store_patch
from .test_claude import TURN_SID, ClaudeActivityCase, _turn_records

STOP = 3.0
SESSION = TURN_SID[:8]
MATE = "eeeeeeee-0000-4000-8000-000000000005"


class BusyHelperTest(ClaudeActivityCase):
    def iso(self, at: float) -> str:
        return datetime.fromtimestamp(self.START + at, UTC).isoformat()

    def helper(self, name: str, *lines: dict[str, Any], folder: str = TURN_SID) -> None:
        """A helper's log: each line at its own time, the file last written with the newest."""
        path = self.project / folder / "subagents" / f"agent-{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "".join(json.dumps({**x, "timestamp": self.iso(x["timestamp"])}) + "\n" for x in lines)
        )
        newest = self.START + max(x["timestamp"] for x in lines)
        os.utime(path, (newest, newest))

    def teammate(self, *lines: dict[str, Any]) -> None:
        """A teammate's log, which sits beside the session's own."""
        path = self.project / f"{MATE}.jsonl"
        named = {
            "type": "user",
            "sessionId": MATE,
            "agentName": "reviewer",
            "teamName": f"session-{SESSION}",
            "timestamp": 1,
            "message": {"role": "user", "content": "Review it."},
        }
        rows = [named, *({**x, "sessionId": MATE} for x in lines)]
        path.write_text(
            "".join(json.dumps({**x, "timestamp": self.iso(x["timestamp"])}) + "\n" for x in rows)
        )
        newest = self.START + max(x["timestamp"] for x in rows)
        os.utime(path, (newest, newest))

    def running(self, at: float = 2) -> dict[str, Any]:
        return {**self.call(name="Bash"), "timestamp": at}

    def finished(self, at: float) -> tuple[dict[str, Any], ...]:
        return (
            {**self.result(), "timestamp": at},
            {
                "type": "assistant",
                "timestamp": at,
                "message": {
                    "id": "last",
                    "role": "assistant",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Done."}],
                },
            },
        )

    def stopped(self, *, age: float = 200, entrypoint: str = "cli") -> dict[str, Any]:
        """The session after its own turn stopped, as the collector reads it."""
        return self.row(_turn_records(self.START + STOP), age=age, entrypoint=entrypoint)

    def every_way(self, *, age: float = 200) -> dict[str, dict[str, Any]]:
        """The published row with no hook, with a live stop hook and with a remembered one."""
        return {
            "no hook": self.stopped(age=age),
            "stop hook": self.overlay_row(self.stopped(age=age), age=age, stop_at=STOP),
            "remembered stop": self.overlay_row(
                self.stopped(age=age), age=age, stop_at=STOP, remembered=True
            ),
        }

    def assert_working(self, *, age: float = 200, detail: str = "running 1 subagent") -> None:
        for way, row in self.every_way(age=age).items():
            with self.subTest(way=way, age=age):
                self.assertEqual(("working", detail), (row["state"], row["state_detail"]))
                self.assertIsNone(row["turn_end_at"])
                self.assertIsNone(row["finished_at"])
                self.assertTrue(row["active"])

    def assert_idle(self, *, age: float = 200) -> None:
        for way, row in self.every_way(age=age).items():
            with self.subTest(way=way, age=age):
                self.assertEqual("idle", row["state"])

    def test_a_stopped_session_is_not_idle_while_its_helper_runs_a_command(self) -> None:
        # Before the stop, inside the ten seconds after it, and past them.
        for wrote in (2, STOP + 7, STOP + 11):
            with self.subTest(wrote=wrote):
                self.helper("a", self.running(wrote))
                self.assert_working()

    def test_a_session_reads_idle_again_once_its_last_helper_finishes(self) -> None:
        self.helper("a", self.running(1), *self.finished(8))
        self.helper("b", self.running(2))
        self.assert_working()
        self.helper("b", self.running(2), *self.finished(9))
        self.assert_idle()
        for row in self.every_way().values():
            self.assertIsNone(row["work_in_flight_until"])
        self.assertEqual(self.START + STOP, self.stopped()["turn_end_at"])
        self.assertEqual(
            self.START + STOP, self.overlay_row(self.stopped(), stop_at=STOP)["finished_at"]
        )

    def test_a_helper_that_died_in_a_command_stops_counting_at_the_call_limit(self) -> None:
        self.helper("a", self.running(2))
        self.assert_working(age=902)
        self.assert_idle(age=902.01)

    def test_a_command_dated_just_ahead_of_this_clock_still_keeps_the_session_busy(self) -> None:
        self.helper("a", self.running(201))
        self.assert_working()

    def test_a_helper_that_reported_its_stop_does_not_keep_the_session_busy(self) -> None:
        self.helper("a", self.running(2))
        self.report_stop("a", 4)
        self.assert_idle()
        self.assertEqual("quiet", self.stopped()["subagents"][0]["state"])
        # Work it is seen doing since, as when a hook refused the stop.
        self.helper("a", self.running(5))
        self.assert_working()

    def test_a_stop_from_one_helper_leaves_another_ones_command_counting(self) -> None:
        self.helper("a", self.running(2))
        self.helper("b", self.running(2))
        self.report_stop("a", 4)
        self.assert_working()

    def test_an_older_stop_delivered_late_does_not_undo_the_newest(self) -> None:
        self.helper("a", self.running(5))
        self.report_stop("a", 6)
        self.report_stop("a", 4)
        self.assert_idle()

    def test_a_teammates_helper_that_reported_its_stop_does_not_count_either(self) -> None:
        self.teammate(self.running(2), *self.finished(4))
        self.helper("b", self.running(5), folder=MATE)
        self.report_stop("b", 6, session=MATE)
        self.assert_idle()

    def test_a_helpers_stop_that_arrives_after_its_log_was_read_still_counts(self) -> None:
        self.helper("a", self.running(2))
        row = self.stopped()
        self.assertEqual("working", row["state"])
        self.report_stop("a", 4)
        self.assertEqual("idle", self.overlay_row(row, age=200, stop_at=STOP)["state"])
        self.assertIsNone(row["work_in_flight_until"])

    def report_stop(self, helper: str, at: float, *, session: str = TURN_SID) -> None:
        """The helper's own stop hook, delivered to the board that then collects."""
        config, state = runtime()
        app = aggregate.Application(
            config,
            state,
            (),
            native_notifier=lambda _config: "",
            popup_notifier=lambda _title, _body: None,
            diagnostic_sink=lambda _line: None,
        )
        coordinator = observation.Observation(
            app, clock=lambda: self.START + at, diagnostic_sink=lambda _line: None
        )
        payload = {
            "v": 1,
            "event": "subagent_stopped",
            "session_id": session,
            "subagent_id": helper,
        }
        self.assertEqual("accepted", coordinator.submit("claude", payload))

    def test_a_helper_waiting_for_an_answer_is_not_running_a_command(self) -> None:
        for name in sorted(claude_data.INPUT_TOOLS):
            with self.subTest(name):
                asking = {**self.call(name=name, call_id="ask", message_id="m"), "timestamp": 2}
                self.helper("a", asking)
                self.assert_idle()
                self.assertEqual("tool", self.stopped()["subagents"][0]["state"])
                # A command beside the question is still running.
                beside = {**self.call(name="Bash", message_id="m"), "timestamp": 2}
                self.helper("a", asking, beside)
                self.assert_working()

    def test_a_background_task_outlasts_an_older_helpers_command(self) -> None:
        # Its launch is newer than the helper's call, so its own limit is the later one.
        self.helper("a", self.running(-100))
        row = self.row(self.background(), age=200)
        self.assertEqual(self.START + 900, row["work_in_flight_until"])

    def test_the_newest_open_command_of_several_helpers_is_the_one_that_counts(self) -> None:
        self.helper("a", self.running(2))
        self.helper("b", self.running(300))
        self.assertEqual(self.START + 1200, self.stopped(age=500)["work_in_flight_until"])
        self.assert_working(age=500, detail="running 2 subagents")
        self.assert_working(age=1000)

    def test_a_session_waiting_on_the_person_still_says_so_over_a_busy_helper(self) -> None:
        self.helper("a", self.running(2))
        asked = self.row([self.call(name="AskUserQuestion")], age=200, entrypoint="cli")
        self.assertEqual("needs_input", asked["state"])
        self.assertEqual(
            "needs_input", self.overlay_row(self.stopped(), age=200, prompt=True)["state"]
        )

    def test_a_permission_prompt_outranks_a_busy_helper_without_its_own_event(self) -> None:
        self.helper("a", self.running(2))
        self.stopped()
        config, state = runtime()
        for kind, expected in (("permission_prompt", "needs_input"), ("new_kind", "working")):
            with self.subTest(kind=kind):
                state.hook_notifications[SESSION] = {
                    "ts": self.START + 150,
                    "message": "Allow Bash?",
                    "kind": kind,
                }
                row = claude_collector.collect(config, state, self.START + 200, 24, False)[0]
                self.assertEqual(expected, row["state"])

    def test_an_ended_session_is_idle_whatever_its_helper_left_open(self) -> None:
        self.helper("a", self.running(2))
        row = self.overlay_row(self.stopped(), age=200, end=True, stop_at=STOP)
        self.assertEqual("idle", row["state"])
        self.assertIsNone(row["work_in_flight_until"])

    def test_the_terminal_lists_say_working_as_the_board_does(self) -> None:
        self.helper("a", self.running(2))
        for way, row in self.every_way().items():
            with self.subTest(way=way):
                self.assertEqual("Working", terminal_sessions.row_state(row, question=False))
                self.assertFalse(terminal_sessions.observed_quiet(row))
                self.assertTrue(terminal_project.working(row))

    def test_a_teammate_and_its_own_helper_keep_the_session_busy_too(self) -> None:
        self.teammate(self.running(2))
        self.assert_working()
        self.teammate(self.running(2), *self.finished(4))
        self.assert_idle()
        self.helper("b", self.running(5), folder=MATE)
        self.assert_working()

    def test_a_teammate_its_team_marks_inactive_does_not_keep_the_session_busy(self) -> None:
        self.teammate(self.running(2))
        teams = Path(self.tmp.name) / "teams"
        folder = teams / f"session-{SESSION}"
        folder.mkdir(parents=True)
        member = {
            "name": "reviewer",
            "agentId": f"reviewer@session-{SESSION}",
            "joinedAt": self.START * 1000,
            "isActive": False,
        }
        (folder / "config.json").write_text(
            json.dumps({"name": f"session-{SESSION}", "members": [member]})
        )
        with store_patch(TEAMS_DIR=str(teams)):
            self.assert_idle()
