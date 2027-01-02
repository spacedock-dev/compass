"""Questions and finished turns a Qwen Code session reports through its hooks."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar
from unittest import mock

import event_hook
import notify_hook
from compass_runtime import events, process_facts, reading_wording
from compass_runtime.collectors import qwen

from .fixtures import _iso, _jsonl
from .qwen_hooks_fixture import (
    COMMAND,
    PLANTED,
    QUESTION,
    SHAPES,
    QwenBoardTest,
    asked,
    asks_for,
    at_the_prompt,
    payload,
    records,
    replayed,
    tool_ended,
)
from .qwen_records import SID, said
from .test_qwen import NOW, OTHER

if TYPE_CHECKING:
    from collections.abc import Callable

SKILL = Path(__file__).parents[1]
UNSEEN = "no turn end can be observed"
PROCESS_EXISTS = process_facts.process_exists


def arm(name: str) -> list[dict[str, Any]]:
    """A captured run's steps, whichever file and field holds them."""
    for record in (*records("hook-waits"), *records("hook-timing-and-rewind")):
        if record.get("arm") == name:
            for key in ("ms_from_action", "ms_from_first_answer", "ms_from_submit"):
                if isinstance(record.get(key), list):
                    return list(record[key])
    raise LookupError(name)


class QwenQuestionTest(QwenBoardTest):
    def replay(self, name: str) -> list[tuple[str, bool]]:
        """Whether the row was waiting after each captured hook, in order."""
        seen = []
        for at, hook in replayed(arm(name), NOW):
            self.fire(hook, arrives=at + 0.16)
            step = hook.get("tool_name") or hook.get("notification_type") or ""
            seen.append((f"{hook['hook_event_name']} {step}".strip(), self.waiting()))
        return seen

    def test_a_qwen_code_question_shows_as_waiting_on_the_reader(self) -> None:
        self.fire(payload("UserPromptSubmit", NOW - 40), arrives=NOW - 40)
        self.assertFalse(self.waiting())
        self.fire(asked(NOW - 20), arrives=NOW)
        row = self.shown()
        self.assertEqual(("needs_input", NOW - 20), (row["state"], row["blocked_since"]))
        self.assertEqual("Waiting for input · 20s", row["state_detail"])
        self.assertEqual([], row["source_gaps"])
        self.assertIn("Waiting on you", self.terminal())

    def test_answering_a_qwen_code_question_clears_it(self) -> None:
        seen = self.replay("question")
        self.assertIn(("Notification permission_prompt", True), seen)
        self.assertEqual([(f"PostToolUse {QUESTION}", False), ("Stop", False)], seen[3:5])

    def test_refusing_or_interrupting_a_question_clears_it_and_does_not_say_the_turn_finished(
        self,
    ) -> None:
        for name in ("question_refused_with_escape", "question_interrupted_with_ctrl_c"):
            with self.subTest(name):
                self.start_board()
                seen = self.replay(name)
                self.assertEqual(
                    [("Notification permission_prompt", True), ("Notification idle_prompt", False)],
                    seen[-2:],
                )
                self.assertIsNone(self.shown()["finished_at"])

    def test_a_new_prompt_a_stop_or_the_session_opening_or_ending_clears_an_old_question(
        self,
    ) -> None:
        cases: tuple[tuple[str, dict[str, str]], ...] = (
            ("UserPromptSubmit", {}),
            ("Stop", {}),
            ("SessionStart", {"source": "resume"}),
            ("SessionStart", {"source": "startup"}),
            ("SessionEnd", {}),
        )
        for name, fields in cases:
            with self.subTest(name, **fields):
                self.start_board()
                self.fire(asked(NOW), arrives=NOW)
                self.assertTrue(self.waiting())
                self.fire(payload(name, NOW + 60, **fields), arrives=NOW + 60)
                self.assertFalse(self.waiting())

    def test_qwen_shortening_its_own_history_does_not_clear_a_question(self) -> None:
        self.fire(asked(NOW), arrives=NOW)
        self.fire(payload("SessionStart", NOW + 1, source="compact"), arrives=NOW + 1)
        self.assertTrue(self.waiting())
        # Nor may it make a question that arrives after it look older than the session.
        self.fire(at_the_prompt(NOW + 2), arrives=NOW + 2)
        self.fire(payload("SessionStart", NOW + 4, source="compact"), arrives=NOW + 4)
        self.fire(asked(NOW + 3), arrives=NOW + 5)
        self.assertTrue(self.waiting())

    def test_a_question_beside_a_command_clears_when_the_capture_says_it_can(self) -> None:
        opened = ("Notification permission_prompt", True)
        for name, last_open in (
            # The question first in the reply: at the command's answer, 9 s before it ends.
            ("command_of_9_s_beside_an_answered_question", f"PostToolUse {QUESTION}"),
            # The command first: only once the command has ended.
            ("command_of_7_s_first_then_answered_question", f"PostToolUse {QUESTION}"),
            # Refused: no event of its own, so at the end of the turn.
            ("command_of_4_s_beside_a_refused_question", "Stop"),
        ):
            with self.subTest(name):
                self.start_board()
                seen = self.replay(name)
                first = seen.index(opened)
                closed = seen.index((last_open, False))
                self.assertTrue(all(waiting for _, waiting in seen[first:closed]))
                self.assertFalse(any(waiting for _, waiting in seen[closed:]))

    def test_two_questions_in_one_reply_stay_open_until_they_are_answered(self) -> None:
        # The shape of three captured commands in one reply: each asked at once, and every tool
        # ended only after the last answer.
        for order in ((1.0, 1.1), (1.1, 1.0)):
            with self.subTest(order=order):
                self.start_board()
                for number, fired in enumerate(order):
                    self.fire(asked(NOW + fired), arrives=NOW + 2 + number)
                    self.assertTrue(self.waiting())
                self.fire(tool_ended(NOW + 20), arrives=NOW + 20)
                self.fire(tool_ended(NOW + 20.1), arrives=NOW + 20.1)
                self.assertFalse(self.waiting())

    def test_a_record_written_beside_an_open_question_does_not_clear_it(self) -> None:
        self.fire(asked(NOW - 20), arrives=NOW)
        self.append(said("c", "b", NOW - 1, "ignored", provenance="system"))
        self.assertTrue(self.waiting())

    def test_a_later_prompt_clears_a_question_when_its_own_hook_was_lost(self) -> None:
        self.fire(asked(NOW - 20), arrives=NOW)
        self.append(said("c", "b", NOW, "Never mind"))
        self.assertFalse(self.waiting())

    def test_a_session_with_no_row_yet_shows_its_question_once_it_has_one(self) -> None:
        self.path.unlink()
        self.fire(asked(NOW), arrives=NOW)
        self.assertEqual([], self.published()["sessions"])
        self.write(said("a", None, NOW - 40, "Fix the menu"))
        self.now = NOW + 5
        self.assertTrue(self.waiting())


class QwenPermissionTest(QwenBoardTest):
    def test_an_approved_command_that_runs_for_a_minute_never_shows_as_waiting(self) -> None:
        for at, hook in replayed(arm("approve_command_that_ran_9_s"), NOW):
            # The capture's command ran 9 s. The rest of the minute is added after its approval.
            late = at + (51 if at > NOW + 1 else 0)
            while self.now + 10 < late:
                self.now += 10
                self.assertFalse(self.waiting())
            self.fire({**hook, "timestamp": _iso(late)}, arrives=late)
            self.assertFalse(self.waiting(), hook["hook_event_name"])
        self.assertGreater(self.now, NOW + 60)

    def test_no_other_notification_is_shown_as_waiting(self) -> None:
        exact = asks_for(QUESTION)
        others: dict[str, dict[str, Any]] = {
            "a command": {"message": asks_for(COMMAND)},
            "words added": {"message": exact + " and more"},
            "another case": {"message": exact.upper()},
            "not text": {"message": [exact]},
            "no message": {"message": None},
            "another kind": {"notification_type": "auth_success"},
            "a kind that is not text": {"notification_type": ["permission_prompt"]},
        }
        for name, fields in others.items():
            with self.subTest(name):
                self.assertIsNone(self.fire(asked(NOW, **fields)))
                self.assertFalse(self.waiting())

    def test_a_prompt_inside_a_helper_is_not_shown_on_the_main_session(self) -> None:
        for hook in (asked(NOW), at_the_prompt(NOW), tool_ended(NOW), payload("Stop", NOW)):
            with self.subTest(hook["hook_event_name"]):
                self.assertIsNone(self.fire({**hook, "agent_id": "helper-1"}))
                self.assertIsNone(self.fire({**hook, "agent_id": 7}))
        self.assertFalse(self.waiting())
        self.fire(asked(NOW), arrives=NOW)
        self.fire({**at_the_prompt(NOW + 5), "agent_id": "helper-1"}, arrives=NOW + 5)
        self.assertTrue(self.waiting(), "a helper's event closed the session's own question")

    def test_nothing_but_a_question_ending_clears_a_question(self) -> None:
        self.fire(asked(NOW), arrives=NOW)
        for hook in (tool_ended(NOW + 1, COMMAND), payload("PreToolUse", NOW + 2)):
            self.assertIsNone(self.fire(hook, arrives=NOW + 3))
        self.assertTrue(self.waiting())


class QwenOrderTest(QwenBoardTest):
    """Qwen does not wait for `Notification`, so two hooks can arrive in the other order."""

    def test_a_question_dismissed_at_once_is_not_shown_when_its_opening_arrives_last(self) -> None:
        # Fired 57 to 70 ms apart in the capture, and swapped here.
        self.fire(at_the_prompt(NOW + 0.07), arrives=NOW + 0.3)
        self.assertEqual("late", self.fire(asked(NOW), arrives=NOW + 0.4))
        self.assertFalse(self.waiting())

    def test_a_question_still_shows_after_an_older_return_to_the_prompt_arrives(self) -> None:
        self.fire(asked(NOW + 5), arrives=NOW + 5.1)
        self.assertEqual("late", self.fire(at_the_prompt(NOW), arrives=NOW + 5.2))
        self.assertTrue(self.waiting())

    def test_an_opening_is_compared_with_the_newest_event_and_not_the_last_to_arrive(self) -> None:
        self.fire(at_the_prompt(NOW + 2), arrives=NOW + 2.1)
        self.fire(tool_ended(NOW + 1), arrives=NOW + 2.2)
        self.fire(asked(NOW + 1.5), arrives=NOW + 2.3)
        self.assertFalse(self.waiting())

    def test_an_opening_that_arrives_after_the_session_ended_does_not_reopen_it(self) -> None:
        self.fire(payload("SessionEnd", NOW + 1), arrives=NOW + 1)
        self.fire(asked(NOW), arrives=NOW + 1.2)
        self.assertEqual(NOW + 1, self.shown()["ended_at"])

    def after(self, *hooks: tuple[str, float, float], look: float = 5) -> str:
        """The row once each hook (what, fired, arrived) has reached a new board."""
        made: dict[str, Callable[[float], dict[str, Any]]] = {
            "start": lambda at: payload("SessionStart", at, source="startup"),
            "prompt": lambda at: payload("UserPromptSubmit", at),
            "question": asked,
            "answer": tool_ended,
            "at the prompt": at_the_prompt,
            "stop": lambda at: payload("Stop", at),
            "end": lambda at: payload("SessionEnd", at),
        }
        self.start_board()
        for what, fired, arrived in hooks:
            self.fire(made[what](NOW + fired), arrives=NOW + arrived)
        self.now += look  # A stop shows once it has stood for a moment.
        row = self.shown()
        if row["ended_at"]:
            return "ended"
        return "finished" if row["finished_at"] else str(row["state"])

    def test_a_hook_held_up_by_a_pause_does_not_undo_what_happened_after_it(self) -> None:
        for name, want, *hooks in (
            (
                "the first question's answer, after the second question",
                "needs_input",
                ("prompt", 0, 0),
                ("question", 2, 2),
                ("question", 6, 7),
                ("answer", 5, 7.1),
            ),
            (
                "a turn's own prompt, after its question",
                "needs_input",
                ("question", 3, 4),
                ("prompt", 0, 4.1),
            ),
            (
                "the last turn's stop, after a question",
                "needs_input",
                ("prompt", 1, 1),
                ("question", 5, 6),
                ("stop", 0, 6.1),
            ),
            (
                "the last turn's stop, after a queued message",
                "working",
                ("prompt", 0, 0),
                ("prompt", 5.1, 6),
                ("stop", 5, 6.1),
            ),
            (
                "a prompt, after its own turn stopped",
                "finished",
                ("stop", 2, 3),
                ("prompt", 0, 3.1),
            ),
            (
                "a stop, after the session ended",
                "ended",
                ("prompt", 0, 0),
                ("end", 5.1, 6),
                ("stop", 5, 6),
            ),
            (
                "an answer, after its own turn stopped",
                "finished",
                ("prompt", 0, 0),
                ("question", 2, 2),
                ("stop", 6, 7),
                ("answer", 5, 7.1),
            ),
            (
                "an answer, after the session ended",
                "ended",
                ("prompt", 0, 0),
                ("question", 2, 2),
                ("end", 6, 7),
                ("answer", 5, 7.1),
            ),
            (
                "a prompt, after the session ended",
                "ended",
                ("end", 5, 6),
                ("prompt", 3, 6.1),
            ),
            (
                "the last turn's stop, after two prompts that also swapped",
                "working",
                ("prompt", 3, 4),
                ("prompt", 1, 4.1),
                ("stop", 2, 4.2),
            ),
        ):
            with self.subTest(name):
                self.assertEqual(want, self.after(*hooks))

    def test_hooks_that_arrive_in_order_or_close_together_still_count(self) -> None:
        for name, want, *hooks in (
            ("an answer", "working", ("question", 3, 3), ("answer", 3.1, 3.2)),
            ("a queued message", "working", ("stop", 5, 6), ("prompt", 5.1, 6.1)),
            (
                "two questions in one reply, both answered",
                "working",
                ("prompt", 0, 0),
                ("question", 2, 2.1),
                ("question", 2.01, 2.2),
                ("answer", 9, 9),
                ("answer", 9.01, 9.1),
            ),
            (
                "a stop, after the return to the prompt that followed it",
                "finished",
                ("prompt", 0, 0),
                ("at the prompt", 5.02, 5.3),
                ("stop", 5, 5.4),
            ),
            ("an answer in the same moment", "working", ("question", 3, 3), ("answer", 3, 3.1)),
            (
                "an answer over ten seconds older",
                "working",
                ("question", 13, 13),
                ("answer", 2.9, 13.1),
            ),
        ):
            with self.subTest(name):
                self.assertEqual(want, self.after(*hooks))

    def test_a_session_start_or_end_always_counts_however_late_it_arrives(self) -> None:
        # The documented limit: only these two say that a session opened, and where, or is over.
        for name, want, *hooks in (
            ("a start", "working", ("question", 3, 4), ("start", 0, 4.1)),
            ("an end", "ended", ("prompt", 3, 4), ("end", 0, 4.1)),
        ):
            with self.subTest(name):
                self.assertEqual(want, self.after(*hooks))

    def test_a_clock_set_back_five_seconds_neither_keeps_a_question_nor_loses_a_turns_end(
        self,
    ) -> None:
        asking = (("prompt", 0, 0), ("question", 3, 3))
        for name, want, *hooks in (
            ("answered", "working", *asking, ("answer", 1, 6)),
            ("answered and stopped", "finished", *asking, ("answer", 1, 6), ("stop", 2, 7)),
            ("refused", "finished", *asking, ("stop", 1, 6)),
            ("no question", "finished", ("prompt", 0, 0), ("stop", -1, 4)),
            ("ended", "ended", ("start", 0, 0), ("prompt", 1, 1), ("end", -1, 4)),
            (
                "a hook held up after the change",
                "working",
                ("prompt", 5, 5),
                ("prompt", 4, 9),
                ("stop", 3, 9.1),
            ),
        ):
            with self.subTest(name):
                self.assertEqual(want, self.after(*hooks))

    def test_the_boards_own_clock_going_back_too_does_not_make_an_answer_late(self) -> None:
        # One computer has one wall clock, so the board's goes back with Qwen's.
        for back, waits in ((5.0, False), (0.0, True)):
            with self.subTest(back=back):
                self.start_board()
                elapsed = [0.0]
                with mock.patch.object(self.board, "monotonic", lambda: elapsed[0]):  # noqa: B023
                    self.fire(asked(NOW), arrives=NOW)
                    elapsed[0] = 3.0 if back else 0.1
                    self.fire(tool_ended(NOW - 2), arrives=NOW + 3 - back)
                    self.assertEqual(waits, self.waiting())

    def test_a_missing_time_on_an_answer_or_a_question_never_makes_the_answer_late(self) -> None:
        for first, then in ((None, _iso(NOW)), (_iso(NOW + 1), None)):
            with self.subTest(first=first):
                self.start_board()
                self.fire({**asked(NOW), "timestamp": first}, arrives=NOW + 1)
                self.fire({**tool_ended(NOW), "timestamp": then}, arrives=NOW + 1.1)
                self.assertFalse(self.waiting())

    def test_a_time_that_cannot_be_compared_never_hides_a_question(self) -> None:
        for name, first, then in (
            ("the opening has none", _iso(NOW + 1), None),
            ("the opening's is not a time", _iso(NOW + 1), "soon"),
            ("the event before has none", None, _iso(NOW)),
            ("the event before is in the future", _iso(NOW + 9000), _iso(NOW)),
            ("the clock went back a minute", _iso(NOW + 60), _iso(NOW)),
            ("more than ten seconds apart", _iso(NOW + 10.5), _iso(NOW)),
            ("the same moment", _iso(NOW), _iso(NOW)),
        ):
            with self.subTest(name):
                self.start_board()
                self.fire({**at_the_prompt(NOW), "timestamp": first}, arrives=NOW + 1)
                self.fire({**asked(NOW), "timestamp": then}, arrives=NOW + 1.1)
                self.assertTrue(self.waiting())

    def test_questions_after_the_clock_went_back_keep_showing_until_they_are_closed(self) -> None:
        self.append(said("c", "b", NOW, "Now the footer"))
        self.fire(payload("UserPromptSubmit", NOW), arrives=NOW)
        for ahead in range(-58, 12, 7):
            with self.subTest(ahead=ahead):
                at = NOW + ahead
                self.fire(asked(at), arrives=at + 0.2)
                self.assertTrue(self.waiting())
                self.fire(tool_ended(at + 3), arrives=at + 3.2)
                self.assertFalse(self.waiting())

    def test_a_question_after_the_clock_went_back_stays_beside_a_prompt_written_later(self) -> None:
        # Qwen writes the prompt's record a moment after its hook.
        self.append(said("c", "b", NOW + 0.3, "Now the footer"))
        self.fire(payload("UserPromptSubmit", NOW), arrives=NOW)
        self.fire(asked(NOW - 58), arrives=NOW + 2)
        self.assertTrue(self.waiting())

    def test_a_missing_time_is_read_as_the_moment_the_event_arrived(self) -> None:
        self.fire({**asked(NOW), "timestamp": None}, arrives=NOW + 3)
        self.assertEqual(NOW + 3, self.shown()["blocked_since"])


class QwenAbandonedQuestionTest(QwenBoardTest):
    """A killed process sends nothing, and a second terminal's process says nothing of the first."""

    FIRST = 4242
    SECOND = 4343

    def setUp(self) -> None:
        super().setUp()
        self.alive: dict[int, float] = {self.FIRST: NOW - 600}
        for patch in (
            mock.patch.object(process_facts, "process_exists", lambda pid: pid in self.alive),
            mock.patch.object(
                process_facts,
                "running",
                lambda pid: ("node", self.alive[pid]) if pid in self.alive else None,
            ),
            mock.patch.object(qwen, "_pid_namespace", return_value=None),
        ):
            self.enterContext(patch)
        self.names(self.FIRST)

    def names(self, pid: int) -> None:
        shape = {
            "schema_version": 1,
            "pid": pid,
            "proc_start": None,
            "pid_ns": None,
            "session_id": SID,
            "work_dir": "/work/app",
            "hostname": socket.gethostname(),
            "started_at": self.alive[pid],
            "qwen_version": "0.35.1",
        }
        _jsonl(self.path.with_suffix(".runtime.json"), [shape], NOW)

    def test_a_question_left_by_a_killed_qwen_code_process_stops_showing(self) -> None:
        for at, hook in replayed(arm("question_open_when_killed"), NOW):
            self.fire(hook, arrives=at)
        self.assertTrue(self.waiting())
        self.now = NOW + 3600
        self.assertTrue(self.waiting(), "a long wait is not an abandoned one")
        del self.alive[self.FIRST]
        self.assertFalse(self.waiting())
        # For good: a program that takes the number later must not bring it back.
        self.alive[self.FIRST] = NOW - 600
        self.assertFalse(self.waiting())
        kinds = [row["kind"] for row in self.board.ledger_report()["overlays"]]
        self.assertNotIn(events.OVERLAY_NEEDS_INPUT, kinds)

    @unittest.skipIf(os.name == "nt", "Windows asks for a handle and sends no signal")
    def test_a_question_stays_when_its_process_may_not_be_signalled(self) -> None:
        self.fire(asked(NOW), arrives=NOW)
        self.assertTrue(self.waiting())
        for code, waits in ((errno.EPERM, True), (errno.EINVAL, True), (errno.ESRCH, False)):
            with (
                self.subTest(errno.errorcode[code]),
                mock.patch.object(process_facts, "process_exists", PROCESS_EXISTS),
                mock.patch.object(os, "kill", side_effect=OSError(code, "refused")),
            ):
                self.assertEqual(waits, self.waiting())
        self.assertIs(True, self.signalled(errno.EPERM), "alive, and not merely unknown")

    def signalled(self, code: int) -> bool | None:
        with mock.patch.object(os, "kill", side_effect=OSError(code, "refused")):
            return PROCESS_EXISTS(self.FIRST)

    def test_a_long_question_missed_by_one_read_does_not_forget_that_the_hooks_are_there(
        self,
    ) -> None:
        self.fire(asked(NOW), arrives=NOW)
        self.assertTrue(self.waiting())
        self.now = NOW + 3600
        aside = self.path.with_suffix(".aside")
        self.path.rename(aside)
        self.assertEqual([], self.published()["sessions"])
        aside.rename(self.path)
        self.assertTrue(self.waiting())
        del self.alive[self.FIRST]
        self.assertFalse(self.waiting())
        self.assertNotIn(UNSEEN, self.terminal())

    @unittest.skipIf(os.name == "nt", "needs POSIX links")
    def test_a_linked_process_file_says_nothing_about_a_question(self) -> None:
        beside = self.path.with_suffix(".runtime.json")
        elsewhere = self.root.parent / "elsewhere.json"
        beside.rename(elsewhere)
        beside.symlink_to(elsewhere)
        self.fire(asked(NOW), arrives=NOW)
        self.assertTrue(self.waiting())
        del self.alive[self.FIRST]
        self.assertTrue(self.waiting())

    def test_a_question_asked_after_a_second_terminal_has_quit_stays(self) -> None:
        self.alive[self.SECOND] = NOW - 100
        self.names(self.SECOND)
        self.fire(payload("SessionStart", NOW - 100, source="resume"), arrives=NOW - 100)
        self.fire(payload("SessionEnd", NOW - 50), arrives=NOW - 50)
        del self.alive[self.SECOND]
        self.fire(asked(NOW), arrives=NOW)
        for later in (0, 5, 3600):
            self.now = NOW + later
            self.assertTrue(self.waiting())

    def test_only_a_question_open_at_that_moment_is_missed_with_a_second_terminal(self) -> None:
        # The captured run: asked in the first terminal, resumed in a second, answered in the first.
        self.fire(asked(NOW), arrives=NOW)
        self.fire(payload("SessionStart", NOW + 2, source="resume"), arrives=NOW + 2)
        self.assertFalse(self.waiting(), "the accepted miss")
        self.fire(asked(NOW + 20), arrives=NOW + 20)
        self.assertTrue(self.waiting())

    def test_a_question_asked_while_an_old_one_is_being_cleared_stays(self) -> None:
        self.fire(asked(NOW), arrives=NOW)
        (old,) = self.board.overlays_for("qwen", SID)
        self.fire(asked(NOW + 5), arrives=NOW + 5)
        self.board.close_question("qwen", SID, old.arrival_seq)
        self.assertTrue(self.waiting())

    def test_an_open_question_is_the_only_one_that_costs_a_process_lookup(self) -> None:
        with mock.patch.object(process_facts, "process_exists", return_value=True) as looked:
            self.shown()
            self.fire(payload("UserPromptSubmit", NOW), arrives=NOW)
            self.shown()
            looked.assert_not_called()
            self.fire(asked(NOW), arrives=NOW)
            self.app.overlays = None  # what `--no-events` leaves the board with
            self.shown()
            looked.assert_not_called()


class QwenTurnTest(QwenBoardTest):
    def test_a_finished_qwen_code_turn_is_shown_as_finished(self) -> None:
        self.fire(payload("UserPromptSubmit", NOW - 40), arrives=NOW - 40)
        self.fire(payload("Stop", NOW - 29), arrives=NOW)
        row = self.shown()
        self.assertEqual(("idle", NOW - 29), (row["state"], row["finished_at"]))
        self.assertIsNone(row["turn_end_at"])
        text = self.terminal()
        self.assertIn("Quiet", text)
        self.assertNotIn(UNSEEN, text)

    def test_a_reader_without_the_hooks_is_told_no_turn_end_can_be_observed(self) -> None:
        for name, at in (("working", NOW), ("quiet", NOW + 900)):
            with self.subTest(name):
                self.now = at
                row = self.shown()
                self.assertEqual("scan-only", row["acquisition"])
                self.assertEqual(["block state"], row["source_gaps"])
                self.assertIn(UNSEEN, self.terminal())

    def test_a_reader_with_the_hooks_is_never_told_that(self) -> None:
        for name, hook in {
            "opened": payload("SessionStart", NOW, source="startup"),
            "working": payload("UserPromptSubmit", NOW),
            "asked": asked(NOW),
            "back at the prompt": at_the_prompt(NOW),
            "finished": payload("Stop", NOW),
            "ended": payload("SessionEnd", NOW),
        }.items():
            for later in (1, 900):
                with self.subTest(name, later=later):
                    self.start_board()
                    self.fire(hook, arrives=NOW)
                    self.now = NOW + later
                    self.assertNotIn(UNSEEN, self.terminal())
                    self.assertEqual([], self.shown()["source_gaps"])

    def test_one_sessions_hooks_say_nothing_about_another_session(self) -> None:
        other = self.path.with_name(f"{OTHER}.jsonl")
        _jsonl(other, [{**said("a", None, NOW, "Other"), "sessionId": OTHER}], NOW)
        self.fire(payload("UserPromptSubmit", NOW), arrives=NOW)
        rows = {row["sid"]: row["acquisition"] for row in self.published()["sessions"]}
        self.assertEqual({SID: "event", OTHER: "scan-only"}, rows)

    def test_an_end_an_earlier_board_saw_is_not_contradicted_after_a_restart(self) -> None:
        self.fire(payload("SessionEnd", NOW), arrives=NOW)
        self.assertEqual(NOW, self.shown()["ended_at"])
        self.start_board()
        self.assertEqual(NOW, self.shown()["ended_at"])
        self.assertNotIn(UNSEEN, self.terminal())

    def test_a_board_that_ignores_events_says_no_turn_end_can_be_observed(self) -> None:
        self.app.overlays = None
        self.assertIn(UNSEEN, self.terminal())

    def test_check_progress_gives_the_same_reason_in_every_state(self) -> None:
        reason = reading_wording.WITHHELD_NO_RECORD_READER
        for name, hook in {
            "without hooks": None,
            "working": payload("UserPromptSubmit", NOW),
            "waiting": asked(NOW),
            "finished": payload("Stop", NOW),
            "ended": payload("SessionEnd", NOW),
        }.items():
            with self.subTest(name):
                self.start_board()
                if hook:
                    self.fire(hook, arrives=NOW)
                self.now = NOW + 5
                row = self.shown()
                self.assertEqual(
                    (False, reason),
                    (row["reading_eligibility"]["ok"], row["reading_eligibility"]["reason"]),
                )

    def test_the_seen_sessions_are_forgotten_with_their_rows(self) -> None:
        self.fire(at_the_prompt(NOW), arrives=NOW)
        self.shown()
        self.assertIsNotNone(self.board.heard("qwen", SID))
        self.path.unlink()
        self.assertEqual([], self.published()["sessions"])
        self.assertIsNotNone(self.board.heard("qwen", SID), "its file may not be there yet")
        self.now = NOW + 2 * self.config.event_pending_ttl_sec
        self.assertEqual([], self.published()["sessions"])
        self.assertIsNone(self.board.heard("qwen", SID))

    def test_other_tools_events_still_apply_in_the_order_they_arrive(self) -> None:
        for name, at in (("turn_stopped", NOW + 1), ("input_requested", NOW)):
            self.board.submit(
                "omp", {"v": 1, "event": name, "session_id": SID, "timestamp": _iso(at)}
            )
        kinds = [overlay.kind for overlay in self.board.overlays_for("omp", SID)]
        self.assertEqual([events.OVERLAY_IDLE, events.OVERLAY_NEEDS_INPUT], kinds)
        self.assertIsNone(self.board.heard("omp", SID))
        self.board.submit("omp", {"v": 1, "event": "session_started", "session_id": SID})
        self.board.submit("omp", {"v": 1, "event": "input_closed", "session_id": SID})
        self.assertEqual(2, len(self.board.overlays_for("omp", SID)))


def every_payload() -> list[dict[str, Any]]:
    out = [payload(name, NOW) for name in SHAPES]
    out += [asked(NOW), asked(NOW, COMMAND), at_the_prompt(NOW), tool_ended(NOW)]
    out += [payload("SessionStart", NOW, source="compact"), {**asked(NOW), "agent_id": PLANTED}]
    out += [
        {**asked(NOW), "timestamp": PLANTED},
        asked(NOW, message=f"{asks_for(QUESTION)} {PLANTED}"),
    ]
    return out


class QwenDisclosureTest(unittest.TestCase):
    """What the hooks send, against what a reader is told before adding them."""

    EVERY = "Each hook sends"
    START = "A session's start also sends"
    # `v` is the envelope's own version and says nothing about the session.
    NAMED: ClassVar[dict[str, tuple[str, str]]] = {
        "event": (EVERY, "the event's name and time"),
        "timestamp": (EVERY, "the event's name and time"),
        "session_id": (EVERY, "the session id"),
        "cwd": (EVERY, "its folder"),
        "transcript_path": (EVERY, "its transcript's path"),
        "tmux_socket": (START, "its tmux socket name, pane and server number"),
        "tmux_pane": (START, "its tmux socket name, pane and server number"),
        "tmux_server": (START, "its tmux socket name, pane and server number"),
        "declared_parent": (START, "a declared parent session"),
    }

    @unittest.skipIf(os.name == "nt", "The guide covers macOS and Linux only")
    def test_the_guide_names_everything_the_hooks_send(self) -> None:
        environ = {
            "TMUX": f"/tmp/tmux-{os.getuid()}/default,42,0",
            "TMUX_PANE": "%3",
            "COMPASS_PARENT_SESSION": f"qwen:{OTHER}",
        }
        sent: dict[str, set[str]] = {self.EVERY: set(), self.START: set()}
        with mock.patch.dict(os.environ, environ):
            os.environ.pop("TMUX_TMPDIR", None)
            for hook in every_payload():
                body = event_hook.read_event(json.dumps(hook).encode(), "qwen") or {}
                started = body.get("event") == "session_started"
                sent[self.START if started else self.EVERY] |= set(body) - {"v"}
        by_every = {field for field, (when, _) in self.NAMED.items() if when == self.EVERY}
        self.assertEqual(by_every, sent[self.EVERY])
        self.assertEqual(set(self.NAMED), sent[self.START])
        for page in (
            "docs/how-to/29-qwen-code.md",
            "compass/skills/compass/reference/notifications.md",
        ):
            text = " ".join((SKILL.parents[2] / page).read_text(encoding="utf-8").split())
            if page.endswith("notifications.md"):
                text = text.split("### Qwen Code", 1)[1].replace("The hook sends", self.EVERY)
            for field, (when, words) in self.NAMED.items():
                with self.subTest(page=page, field=field):
                    self.assertIn(words, text.split(when, 1)[1].split(". ", 1)[0])


class _QwenHookCase(unittest.TestCase):
    """A stand-in dashboard and the hook as Qwen runs it."""

    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.received: list[bytes] = []

    def serve(self, answer: bytes | None, *, after: float = 0.0) -> int:
        """A stand-in dashboard: it keeps what it is sent, and replies `answer` or never."""
        listener = socket.create_server(("127.0.0.1", 0))
        listener.settimeout(0.05)  # macOS does not wake a blocked accept when it is closed.
        stop = threading.Event()

        def run() -> None:
            held = []
            while not stop.is_set():
                try:
                    peer, _ = listener.accept()
                except TimeoutError:
                    continue
                held.append(peer)
                peer.settimeout(2)
                data = b""
                with contextlib.suppress(OSError):
                    while b"\r\n\r\n" not in data or not data.endswith(b"}"):
                        chunk = peer.recv(65_536)
                        if not chunk:
                            break
                        data += chunk
                    self.received.append(data)
                    if answer is not None:
                        stop.wait(after)
                        peer.sendall(answer)
            for peer in held:
                peer.close()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()

        def close() -> None:
            stop.set()
            thread.join(5)
            listener.close()

        self.addCleanup(close)
        port = int(listener.getsockname()[1])
        self.publish(port)
        return port

    def publish(self, port: int) -> None:
        state = {"capabilities": dict.fromkeys(event_hook.EVENTS_BY_HARNESS, "a-token")}
        path = self.home / f"compass-{port}.json"
        path.write_text(json.dumps(state), encoding="utf-8")
        path.chmod(0o600)

    def run_hook(self, stdin: bytes, port: int, harness: str = "qwen") -> float:
        started = time.monotonic()
        done = subprocess.run(
            [
                sys.executable,
                str(SKILL / "launch.py"),
                str(SKILL / "event_hook.py"),
                harness,
                str(port),
            ],
            input=stdin,
            capture_output=True,
            timeout=30,
            check=False,
            env={
                "PATH": os.environ["PATH"],
                "COMPASS_HOME": str(self.home),
                "HOME": str(self.home),
            },
        )
        took = time.monotonic() - started
        self.assertEqual((0, b"", b""), (done.returncode, done.stdout, done.stderr))
        return took


class QwenHookProcessTest(_QwenHookCase):
    """The hook as Qwen runs it. It prints nothing, exits 0 and sends no words."""

    @unittest.skipIf(os.name == "nt", "The guide covers macOS and Linux only")
    def test_the_guides_hooks_reach_the_board_and_never_stop_a_prompt(self) -> None:
        guide = (SKILL.parents[2] / "docs/how-to/29-qwen-code.md").read_text(encoding="utf-8")
        block = textwrap.dedent(guide.split("<<'EOF'\n", 1)[1].split("EOF\n", 1)[0])
        port = self.serve(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
        env = {
            "PATH": os.environ["PATH"],
            "COMPASS_HOME": str(self.home),
            "HOME": str(self.home),
        }

        def hooks(skill: Path) -> dict[str, Any]:
            argv = [sys.executable, "-", str(skill), str(port)]
            done = subprocess.run(argv, input=block, capture_output=True, text=True, check=True)
            printed: dict[str, Any] = json.loads(done.stdout)["hooks"]
            return printed

        def run(command: str, stdin: bytes) -> None:
            done = subprocess.run(
                ["/bin/sh", "-c", command], input=stdin, capture_output=True, env=env, check=False
            )
            self.assertEqual((0, b"", b""), (done.returncode, done.stdout, done.stderr))

        spaced = self.home / "a skill's folder"
        spaced.symlink_to(SKILL)
        printed = hooks(spaced)
        self.assertEqual(set(event_hook.QWEN_EVENTS), set(printed))
        self.assertNotIn("onFailure", json.dumps(printed))
        self.assertEqual("permission_prompt|idle_prompt", printed["Notification"][0]["matcher"])
        self.assertEqual(f"^{QUESTION}$", printed["PostToolUse"][0]["matcher"])
        for name, extra in (
            ("SessionStart", {"source": "startup"}),
            ("UserPromptSubmit", {}),
            (
                "Notification",
                {"message": asks_for(QUESTION), "notification_type": "permission_prompt"},
            ),
            ("PostToolUse", {"tool_name": QUESTION}),
            ("Stop", {}),
            ("SessionEnd", {}),
        ):
            [entry] = printed[name]
            [hook] = entry["hooks"]
            self.assertEqual(("command", 2), (hook["type"], hook["timeout"]))
            with self.subTest(event=name):
                before = len(self.received)
                run(hook["command"], json.dumps(payload(name, NOW, **extra)).encode())
                self.assertEqual(before + 1, len(self.received))
        # A folder that a later update moved: exit 2 from Python would stop every prompt.
        run(hooks(self.home / "gone")["UserPromptSubmit"][0]["hooks"][0]["command"], b"{}")

    def test_no_question_answer_or_message_leaves_the_hook(self) -> None:
        port = self.serve(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
        for hook in every_payload():
            self.run_hook(json.dumps(hook).encode(), port)
        sent = b"\n".join(self.received)
        self.assertNotIn(PLANTED.encode(), sent)
        self.assertNotIn(b"permission to use", sent)
        bodies = [json.loads(one.split(b"\r\n\r\n", 1)[1]) for one in self.received]
        self.assertEqual(
            {
                "session_started",
                "session_ended",
                "turn_started",
                "turn_stopped",
                "input_requested",
                "input_closed",
                "input_resolved",
            },
            {body["event"] for body in bodies},
        )
        for body in bodies:
            self.assertLessEqual(
                set(body), {"v", "event", "session_id", "timestamp", "cwd", "transcript_path"}
            )

    def test_a_failing_hook_prints_nothing_and_exits_0(self) -> None:
        hook = json.dumps(asked(NOW, message=PLANTED)).encode()
        opening = json.dumps(asked(NOW)).encode()
        for answer in (
            b"HTTP/1.1 500 " + PLANTED.encode() + b"\r\nContent-Length: 0\r\n\r\n",
            b"\xff" * 40,
            b"",
        ):
            with self.subTest(answer=answer[:20]):
                port = self.serve(answer)
                self.run_hook(opening, port)
        closed = self.serve(b"")
        for stdin in (b"", b"{", b"[1]", b"\xff" + hook, b"[" * 200_000, hook[:-9], b"3", b"null"):
            with self.subTest(stdin=stdin[:9]):
                self.run_hook(stdin, closed)
        for name, text in (("not JSON", PLANTED), ("no token", "{}"), ("a list", f'["{PLANTED}"]')):
            with self.subTest(state=name):
                (self.home / "compass-9.json").write_text(text, encoding="utf-8")
                self.run_hook(opening, 9)

    def test_an_error_inside_the_hook_is_kept_from_qwen(self) -> None:
        broken = SimpleNamespace(
            forward=mock.Mock(side_effect=RuntimeError(PLANTED)), TIMEOUT_SEC=2.0
        )
        stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(asked(NOW)).encode()))
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(event_hook, "capability", return_value="a-token"),
            mock.patch.object(event_hook, "_shared", return_value=broken),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(0, event_hook.main(["event_hook.py", "qwen"]))
        broken.forward.assert_called_once()
        self.assertEqual(("", ""), (out.getvalue(), err.getvalue()))

    def test_only_qwen_code_waits_less_for_a_dashboard(self) -> None:
        waits = {}
        for harness in event_hook.EVENTS_BY_HARNESS:
            sender = SimpleNamespace(forward=mock.Mock(return_value=True))
            native = next(iter(event_hook.EVENTS_BY_HARNESS[harness]))
            hook = {"hook_event_name": native, "session_id": SID}
            stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(hook).encode()))
            with (
                mock.patch.object(sys, "stdin", stdin),
                mock.patch.object(event_hook, "capability", return_value="a-token"),
                mock.patch.object(event_hook, "_shared", return_value=sender),
            ):
                event_hook.main(["event_hook.py", harness])
            waits[harness] = sender.forward.call_args.kwargs.get("timeout")
        self.assertEqual(0.25, waits.pop("qwen"))
        self.assertEqual({None}, set(waits.values()))
        self.assertEqual(2.0, notify_hook.TIMEOUT_SEC)
        # A caller naming no wait gets the default, whatever it is: the transport is handed a
        # deadline that far from a clock that stands still. 7.5 s is no value the hook ships.
        with (
            mock.patch.object(notify_hook, "TIMEOUT_SEC", 7.5),
            mock.patch.object(notify_hook, "time", SimpleNamespace(monotonic=lambda: 1000.0)),
            mock.patch.object(notify_hook, "_Socket", side_effect=OSError) as transport,
        ):
            self.assertFalse(notify_hook.forward("http://127.0.0.1:9/api/events/omp", b"{}"))
        transport.assert_called_once_with(1007.5)


class QwenHookTimingTest(_QwenHookCase):
    REAL_TIME_TESTS = True  # measures how long Qwen is held up by a dashboard that is silent

    def test_a_silent_dashboard_holds_a_qwen_code_turn_for_less_than_half_a_second(self) -> None:
        silent = self.serve(None)
        for name in ("UserPromptSubmit", "Stop"):
            stdin = json.dumps(payload(name, NOW)).encode()
            for case, port in (("silent", silent), ("no dashboard", 9)):
                with self.subTest(name, case=case):
                    # One of three: a busy machine is not the hook being slow.
                    took: list[float] = []
                    while len(took) < 3 and (not took or took[-1] >= 0.5):
                        took.append(self.run_hook(stdin, port))
                    self.assertLess(took[-1], 0.5, took)
        # The dashboard still has the event that Qwen did not wait for.
        self.assertIn(b'"turn_stopped"', self.received[-1])


class QwenBoundTest(QwenBoardTest):
    def test_the_sessions_remembered_have_a_limit(self) -> None:
        self.config = dataclasses.replace(self.config, event_overlay_max_sessions=1)
        self.start_board()
        self.fire(at_the_prompt(NOW))
        self.fire({**at_the_prompt(NOW), "session_id": OTHER})
        self.assertIsNotNone(self.board.heard("qwen", SID))
        self.assertIsNone(self.board.heard("qwen", OTHER))


if __name__ == "__main__":
    unittest.main()
