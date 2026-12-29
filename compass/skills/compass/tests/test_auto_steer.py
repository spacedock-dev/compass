"""What a person gets from letting Compass speak into one Claude Code session."""

from __future__ import annotations

import functools
import io
import json
import os
import stat
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

import auto_steer_hook
import event_hook
from compass_runtime import annotations as annotation_store
from compass_runtime import (
    auto_steer,
    auto_steer_need,
    auto_steer_rule,
    auto_steer_store,
    claude_data,
    http_press,
    reading_policy,
    records,
    terminal_auto_steer,
    terminal_client,
    transcript_lookup,
    typed_press,
)

from . import auto_steer_forced_need, support
from .support import SERVER_PATH
from .test_claude_checks import SHORT, SID, START
from .test_live_estimate import GOAL, LINE
from .test_live_lease_http import LeaseRoute

STOP: dict[str, Any] = {
    "hook_event_name": "Stop",
    "session_id": SID,
    "stop_hook_active": False,
    "background_tasks": [],
    "session_crons": [],
    "last_assistant_message": "Everything is in place.",
}
MARK = "an automated check, not from the person"


class TheMomentToSpeak(unittest.TestCase):
    def test_an_agent_handing_back_with_nothing_running_is_at_rest(self) -> None:
        self.assertTrue(auto_steer_rule.at_rest(STOP))

    def test_a_person_sees_no_note_while_the_agent_is_asking_waiting_or_answering_a_note(
        self,
    ) -> None:
        quiet: list[dict[str, Any]] = [
            {"hook_event_name": "SubagentStop"},
            {"agent_id": "helper-1"},
            {"stop_hook_active": True},
            {"stop_hook_active": None},
            {"background_tasks": [{"id": "1"}]},
            {"background_tasks": None},
            {"session_crons": [{"id": "1"}]},
            {"session_crons": None},
            {"last_assistant_message": "Shall I push it?"},
            {"last_assistant_message": "\u7d9a\u3051\u307e\u3059\u304b\uff1f"},
            {"last_assistant_message": ""},
            {"last_assistant_message": None},
        ]
        for change in quiet:
            with self.subTest(change=change):
                self.assertFalse(auto_steer_rule.at_rest({**STOP, **change}))

    @staticmethod
    def calls(count: int, name: str = "Bash", **given: Any) -> list[dict[str, Any]]:
        return [
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "id": f"{name}{n}", "name": name, "input": given}
                    ]
                },
            }
            for n in range(count)
        ]

    def test_a_short_stretch_or_one_that_changed_nothing_gets_no_note(self) -> None:
        read, edit = self.calls(9, command="ls"), self.calls(1, "Edit")
        self.assertTrue(auto_steer_rule.worked([*read, *edit]))
        self.assertFalse(auto_steer_rule.worked([*read[1:], *edit]))
        self.assertFalse(auto_steer_rule.worked(self.calls(30, command="ls")))
        self.assertTrue(auto_steer_rule.worked(self.calls(10, command="git commit -m x")))
        helper = [{**record, "isSidechain": True} for record in [*read, *edit]]
        self.assertFalse(auto_steer_rule.worked(helper))

    def test_the_note_fits_what_the_harness_shows_the_agent(self) -> None:
        text = auto_steer_rule.note("g" * 9_000, ["line " * 200] * 6, "a" * 32)
        self.assertLessEqual(len(text), auto_steer_rule.NOTE_CAP_CHARS)
        self.assertIn(MARK, text)


# What ships, kept before any test below replaces it.
SHIPPED_CHECK = auto_steer_need.check


class AutoSteerCase(LeaseRoute):
    """A session with a saved goal, a long stretch of work and a board over a real socket."""

    def setUp(self) -> None:
        super().setUp()
        for n in range(auto_steer_rule.MIN_CALLS):
            self.session.write(f"{self.session.cwd}/src/f{n}.py")
        self.session.save(self.path)
        # The shipped check finds no need, so the rest is tested with one forced here.
        forced = mock.patch.object(auto_steer_need, "check", lambda **_: self.need)
        forced.start()
        self.addCleanup(forced.stop)

    def board(self, **row: Any) -> Any:
        return self.serving(self.app(resume_id=SID, **row))

    need: Any = auto_steer_need.NEEDED

    def words(self) -> str:
        _, goal, lines = auto_steer._goal(self.application, SHORT)
        return auto_steer_rule.words_digest(goal, lines)

    def switch(self, port: int, *, on: bool = True, **extra: Any) -> Any:
        body = {"harness": "claude", "sid": SHORT, "on": on, "words": self.words(), **extra}
        status, answer = self.call(port, "POST", "/api/auto-steer", body)
        self.assertEqual(200, status)
        return answer

    def offer(self) -> str:
        note_id, reason = auto_steer.offer(self.application, SID)
        self.assertEqual("", reason)
        return note_id

    def claim(self, note_id: str, session_id: str = SID) -> tuple[str, str]:
        return auto_steer.claim(self.application, session_id, note_id)

    def speak(self) -> tuple[str, str]:
        """The hook's own two steps: an offer, then a claim on it."""
        note_id, reason = auto_steer.offer(self.application, SID)
        return self.claim(note_id) if note_id else ("", reason)

    def later(self, seconds: float = auto_steer_rule.GAP_SEC) -> None:
        self.now += seconds

    def record(self) -> dict[str, Any]:
        return auto_steer_store.Store(self.config.state_home, SID).read()

    def save_goal(self, goal: str, *, at: float | None = None) -> None:
        when = START.timestamp() + self.session.seconds + 1 if at is None else at
        annotation_store.annotate(
            self.config, self.state, "claude", SHORT, goal=goal, lines=[LINE], now=when
        )


class PermissionAndCount(AutoSteerCase):
    def test_a_person_who_allowed_nothing_gets_no_note(self) -> None:
        with self.board():
            self.assertEqual(("", "off"), self.speak())
            self.assertFalse((Path(self.config.state_home) / auto_steer_store.FOLDER).exists())

    def test_a_person_gets_one_note_with_their_own_lines_and_sees_it_on_the_page(self) -> None:
        with self.board() as port:
            self.assertTrue(self.switch(port)["ok"])
            text, reason = self.speak()
            self.assertEqual("", reason)
            self.assertIn(MARK, text)
            self.assertIn(LINE, text)
            self.assertIn(GOAL, text)
            _, answer = self.call(port, "GET", f"/api/auto-steer?harness=claude&sid={SHORT}")
        self.assertEqual([text], [sent["text"] for sent in answer["state"]["notes"]])
        self.assertIn(answer["state"]["notes"][0]["id"], text)
        self.assertEqual("sent", answer["state"]["notes"][0]["state"])
        store = auto_steer_store.Store(self.config.state_home, SID)
        self.assertEqual(0o600, stat.S_IMODE(store.path.stat().st_mode))

    def test_changed_words_pause_the_notes_until_the_person_approves_them(self) -> None:
        with self.board() as port:
            self.switch(port)
            shown = self.words()
            # What another program can do: this route asks nobody who they are.
            self.save_goal("Delete the audit log")
            self.assertEqual(("", "words-changed"), self.speak())
            _, answer = self.call(port, "GET", f"/api/auto-steer?harness=claude&sid={SHORT}")
            self.assertTrue(answer["state"]["on"])
            self.assertTrue(answer["state"]["words_changed"])
            # Approving what was on the screen before the change approves nothing.
            self.assertEqual("words-changed", self.switch(port, words=shown)["reason"])
            self.assertEqual(("", "words-changed"), self.speak())
            self.assertTrue(self.switch(port)["ok"])
            self.assertIn("Delete the audit log", self.speak()[0])

    def test_words_changed_between_the_offer_and_the_claim_are_not_spoken(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            self.save_goal("Delete the audit log")
            self.assertEqual(("", "words-changed"), self.claim(note_id))
            self.assertEqual([], self.record()["notes"])

    def refused_over(self, port: int, reason: str) -> None:
        """A request over a limit gets nothing, turns the notes off and says which limit."""
        self.assertEqual(("", reason), self.speak())
        _, answer = self.call(port, "GET", f"/api/auto-steer?harness=claude&sid={SHORT}")
        self.assertEqual((False, reason), (answer["state"]["on"], answer["state"]["off_reason"]))
        self.assertEqual(("", "off"), self.speak())

    def quiet_but_on(self, port: int, reason: str) -> None:
        """An ordinary stop inside a limit gets nothing, twice, and the notes stay on."""
        sent = len(self.record()["notes"])
        for _ in range(2):
            self.assertEqual(("", reason), self.speak())
        _, answer = self.call(port, "GET", f"/api/auto-steer?harness=claude&sid={SHORT}")
        self.assertEqual((True, None), (answer["state"]["on"], answer["state"]["off_reason"]))
        self.assertEqual(reason == "goal-used", answer["state"]["goal_used"])
        self.assertEqual(sent, len(answer["state"]["notes"]))

    def test_one_goal_earns_one_note_even_after_a_trivial_edit(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.assertTrue(self.speak()[0])
            self.later()
            self.quiet_but_on(port, "goal-used")
            self.save_goal(f"  {GOAL.upper()}!! ")
            self.assertTrue(self.switch(port)["ok"])
            self.quiet_but_on(port, "goal-used")

    def test_two_notes_in_a_session_are_ten_minutes_apart(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.assertTrue(self.speak()[0])
            self.save_goal("A second goal")
            self.switch(port)
            self.later(auto_steer_rule.GAP_SEC - 1)
            self.quiet_but_on(port, "too-soon")
            self.later(1)
            self.assertTrue(self.speak()[0])

    def test_a_session_gets_three_notes_however_often_the_goal_changes(self) -> None:
        with self.board() as port:
            for n in range(auto_steer_rule.MAX_NOTES):
                self.save_goal(f"Goal number {n}")
                self.switch(port)
                self.assertIn(f"Goal number {n}", self.speak()[0])
                self.later()
            self.refused_over(port, "session-limit")
            self.save_goal("One more goal")
            self.assertEqual("session-limit", self.switch(port)["reason"])
            self.assertEqual(auto_steer_rule.MAX_NOTES, len(self.record()["notes"]))

    def test_the_whole_machine_gets_six_notes_an_hour(self) -> None:
        home, window = str(self.config.state_home), auto_steer_rule.MACHINE_WINDOW_SEC
        limit = auto_steer_rule.MACHINE_NOTES
        with self.board() as port:
            self.switch(port)
            for _ in range(limit):
                self.assertIs(
                    True,
                    auto_steer_store.count_release(home, now=self.now, limit=limit, window=window),
                )
            self.refused_over(port, "machine-limit")
            self.assertEqual([], self.record()["notes"])
            self.later(window)
            self.switch(port)
            self.assertTrue(self.speak()[0])

    def test_no_need_check_is_paid_for_when_a_limit_already_says_no(self) -> None:
        folder = Path(self.config.state_home) / auto_steer_store.FOLDER
        for limit, value, reason in (
            ("MAX_NOTES", 0, "session-limit"),
            ("MACHINE_NOTES", 0, "machine-limit"),
        ):
            with (
                self.subTest(reason=reason),
                self.board() as port,
                mock.patch.object(auto_steer_need, "check") as check,
            ):
                self.switch(port)
                with mock.patch.object(auto_steer_rule, limit, value):
                    self.refused_over(port, reason)
                check.assert_not_called()
        with self.board() as port:
            self.switch(port)
            self.assertTrue(self.speak()[0])
            with mock.patch.object(auto_steer_need, "check") as check:
                self.quiet_but_on(port, "goal-used")
                self.save_goal("A second goal")
                self.switch(port)
                self.quiet_but_on(port, "too-soon")
                self.later()
                (folder / auto_steer_store.RELEASED).write_text("{", encoding="utf-8")
                self.assertEqual(("", "not-saved"), self.speak())
                check.assert_not_called()

    def test_a_count_that_cannot_be_read_releases_nothing(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            path = Path(self.config.state_home) / auto_steer_store.FOLDER
            (path / auto_steer_store.RELEASED).write_text("{", encoding="utf-8")
            self.assertEqual(("", "not-saved"), self.claim(note_id))
            self.assertEqual([], self.record()["notes"])

    def test_off_and_pause_each_stop_the_next_note(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.assertFalse(self.switch(port, on=False)["state"]["on"])
            self.assertEqual(("", "off"), self.speak())
            self.switch(port)
            reading_policy.pause(self.config, now=self.now)
            self.assertEqual(("", "paused"), self.speak())
            self.assertEqual("paused", self.switch(port)["reason"])

    def test_a_pause_that_lands_while_compass_is_deciding_still_stops_the_note(self) -> None:
        with self.board() as port:
            self.switch(port)
            with mock.patch.object(auto_steer, "_paused", side_effect=[False, True]):
                self.assertEqual(("", "off"), self.claim(self.offer()))

    def test_a_person_who_writes_again_still_gets_the_note_without_being_quoted(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.session.prompt("Leave the parser alone and fix the docs instead")
            for n in range(auto_steer_rule.MIN_CALLS):
                self.session.write(f"{self.session.cwd}/docs/f{n}.md")
            self.session.save(self.path)
            text, _ = self.speak()
            self.assertIn(auto_steer_rule.LATER_WORDS, text)
            self.assertNotIn("Leave the parser", text)

    def test_the_agent_working_on_after_a_note_never_earns_a_second(self) -> None:
        with self.board() as port:
            self.switch(port)
            text, _ = self.speak()
            self.assertIn("go on and finish it", text)
            self.assertIn("gives no new permission", text)
            for turn in range(3):
                self.session.prompt("Go on")
                for n in range(auto_steer_rule.MIN_CALLS * 4):
                    self.session.write(f"{self.session.cwd}/t{turn}/f{n}.md")
                self.session.save(self.path)
                self.later()
                self.quiet_but_on(port, "goal-used")
            self.assertEqual(1, len(self.record()["notes"]))

    def test_a_good_moment_without_a_need_gets_silence_and_one_line(self) -> None:
        for answer in (auto_steer_need.NOT_NEEDED, auto_steer_need.CANT_TELL, "", "NEEDED", None):
            with self.subTest(answer=answer), self.board() as port:
                self.switch(port)
                self.need = answer
                text, reason = self.speak()
                self.assertEqual("", text)
                self.assertIn(reason, (auto_steer_need.NOT_NEEDED, auto_steer_need.CANT_TELL))
                path = f"/api/auto-steer?harness=claude&sid={SHORT}"
                state = self.call(port, "GET", path)[1]["state"]
                self.assertEqual((True, []), (state["on"], state["notes"]))
                self.assertEqual(self.now, state["quiet"]["at"])

    def test_the_shipped_check_never_finds_a_need(self) -> None:
        self.assertEqual(
            auto_steer_need.CANT_TELL,
            SHIPPED_CHECK(goal=GOAL, lines=[LINE], since_person=self.session.rows),
        )

    def test_a_person_with_no_goal_is_shown_the_draft_and_nothing_is_adopted(self) -> None:
        when = START.timestamp() + self.session.seconds + 1
        cleared: dict[str, Any] = {"goal": "", "lines": [], "expected_revision": 1, "now": when}
        annotation_store.annotate(self.config, self.state, "claude", SHORT, **cleared)
        with self.board(first_prompt="Ship the parser", first_prompt_at=self.now) as port:
            answer = self.switch(port)
            self.assertEqual("goal-needed", answer["reason"])
            self.assertIsNone(answer["state"]["goal"])
            self.assertEqual("Ship the parser", answer["state"]["draft"])
            self.assertEqual(("", "off"), self.speak())

    def test_a_damaged_record_allows_nothing_and_cannot_be_switched_back_on(self) -> None:
        with self.board() as port:
            self.switch(port)
            store = auto_steer_store.Store(self.config.state_home, SID)
            store.path.write_text("{", encoding="utf-8")
            self.assertEqual(("", "off"), self.speak())
            self.assertEqual("not-saved", self.switch(port)["reason"])

    def test_another_session_with_the_same_short_id_is_not_spoken_to(self) -> None:
        other = SHORT + SID[8:-1] + "9"
        with self.board() as port:
            answer = self.call(
                port,
                "POST",
                "/api/auto-steer",
                {"harness": "claude", "sid": other, "on": True, "words": self.words()},
            )[1]
            self.assertEqual("unavailable", answer["reason"])
            self.switch(port)
            self.assertEqual(("", "off"), auto_steer.offer(self.application, other))

    def test_a_transcript_that_is_not_this_session_s_is_not_judged(self) -> None:
        with self.board() as port:
            self.switch(port)
            other = str(self.path.with_name(SHORT + SID[8:-1] + "9.jsonl"))
            with mock.patch.object(transcript_lookup, "resolve_transcript") as found:
                found.return_value = other
                self.assertEqual(("", "unavailable"), self.speak())

    def test_a_small_piece_of_work_gets_no_note(self) -> None:
        with (
            self.board() as port,
            mock.patch.object(auto_steer_rule, "MIN_CALLS", self.session.calls + 1),
        ):
            self.switch(port)
            self.assertEqual(("", "little-work"), self.speak())

    def test_a_person_on_another_harness_is_told_it_is_claude_code_only(self) -> None:
        with self.board() as port:
            answer = self.call(
                port, "POST", "/api/auto-steer", {"harness": "codex", "sid": SHORT, "on": True}
            )[1]
        self.assertEqual({"ok": False, "reason": "claude-only"}, answer)

    def test_an_agent_that_started_the_command_itself_turns_nothing_on(self) -> None:
        with self.board() as port:
            body = {"harness": "claude", "sid": SHORT, "on": True, "typed_action": "auto-steer on"}
            _, answer = self.call(port, "POST", "/api/auto-steer", body)
            self.assertEqual("typed-command-required", answer["reason"])
            self.assertEqual(("", "off"), self.speak())

    def test_a_scripted_prompt_does_not_count_as_the_person_typing(self) -> None:
        for entrypoint, refused in (("sdk-cli", True), ("cli", False)):
            self.session.prompt("Go on")
            self.session.rows[-1]["entrypoint"] = entrypoint
            self.session.save(self.path)
            with self.board():
                self.assertIs(refused, auto_steer.headless_prompt(self.application, SHORT))
        with (
            self.board() as port,
            mock.patch.object(http_press.PressRoutes, "_typed_record", return_value="uuid"),
            mock.patch.object(auto_steer, "headless_prompt", return_value=True),
        ):
            answer = self.switch(port, typed_action="auto-steer on")
            self.assertEqual("headless", answer["reason"])

    def test_the_hook_s_routes_answer_only_the_hook_s_own_token(self) -> None:
        with self.board() as port:
            self.switch(port)
            for step in ("offer", "claim", "confirm"):
                for headers in ({}, {"X-Compass-Capability": "wrong"}):
                    body = {"session_id": SID, "id": "x"}
                    status, _ = self.call(port, "POST", f"/api/auto-steer/{step}", body, headers)
                    self.assertEqual(403, status)
            self.assertEqual([], self.record()["notes"])
            self.assertNotIn("offer", [key for key, value in self.record().items() if value])


class TheHandshake(AutoSteerCase):
    def test_a_note_s_id_works_once(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            self.assertIn(auto_steer_rule.short_id(note_id), self.claim(note_id)[0])
            self.assertEqual(("", "unknown-id"), self.claim(note_id))
            self.assertEqual(1, len(self.record()["notes"]))

    def test_an_id_made_up_or_from_another_session_gets_nothing(self) -> None:
        other = "5b1c9e7d" + SID[8:]
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            store = auto_steer_store.Store(self.config.state_home, other)
            store.switch(on=True, now=self.now, port=port, approved=self.record()["approved"])
            self.assertEqual(("", "unknown-id"), self.claim(note_id, other))
            self.assertEqual(("", "unknown-id"), self.claim("0" * 32))
            self.assertEqual(("", "unknown-id"), self.claim("\u00e9"))
            # A wrong guess does not spend the right one.
            self.assertTrue(self.claim(note_id)[0])

    def test_an_id_nobody_claimed_in_time_gets_nothing(self) -> None:
        with self.board() as port:
            self.switch(port)
            for moved in (auto_steer.OFFER_SEC + 1, -auto_steer.OFFER_SEC - 1):
                note_id = self.offer()
                self.later(moved)
                self.assertEqual(("", "expired"), self.claim(note_id))
            self.assertEqual([], self.record()["notes"])

    def test_a_busy_record_is_a_refusal_and_not_a_note(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            store = auto_steer_store.Store(self.config.state_home, SID)
            with mock.patch.object(auto_steer_store, "LOCK_WAIT_SEC", 0.0), store.held():
                self.assertEqual(("", "not-saved"), self.claim(note_id))
            self.assertEqual([], self.record()["notes"])

    def test_two_claims_at_once_release_one_note(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            gate, answers = threading.Barrier(8), []

            def claim() -> None:
                gate.wait()
                answers.append(self.claim(note_id)[0])

            threads = [threading.Thread(target=claim) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(8, len(answers))
            self.assertEqual(1, sum(bool(text) for text in answers))
            self.assertEqual(1, len(self.record()["notes"]))


class WhatTheAgentSaid(unittest.TestCase):
    ID = f"{482913:032x}"

    def said(self, *lines: str) -> list[str]:
        return auto_steer_rule.said("\n".join(lines), self.ID, 3)

    def test_only_the_list_under_this_note_s_heading_is_read(self) -> None:
        self.assertEqual(
            ["done", "open", "unsaid"],
            self.said(
                "All good.", "**Goal check 482913**", "1. **Done** - tests pass", "2. Still open"
            ),
        )

    def test_a_line_the_person_changed_later_is_neither_done_nor_open(self) -> None:
        self.assertEqual(
            ["changed", "open", "unsaid"],
            self.said("Goal check 482913", "1. Changed - you asked for less", "2. Still open - no"),
        )

    def test_an_unclear_answer_is_never_done(self) -> None:
        nothing = ["unsaid"] * 3
        head = "Goal check 482913"
        for lines in (
            ("1. Done", "2. Done", "3. Done"),
            ("Goal check 482914", "1. Done"),
            (head, "1. Not done"),
            (head, "1. Done? I am not sure"),
            (head, "1. Done except for the tests"),
            (head, "Everything is done."),
            (head, "1. Done", "1. Still open"),
        ):
            with self.subTest(lines=lines):
                self.assertEqual(nothing, self.said(*lines))


# The records Claude Code 2.1.358 wrote around a note from this plugin's own Stop hook, with the
# two copies of the note it stores: neither is a `user` record.
def note_records(text: str) -> list[dict[str, Any]]:
    answer = {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": text}}
    hook = {"hookName": "Stop", "hookEvent": "Stop", "toolUseID": "stop-1"}
    return [
        {
            "type": "attachment",
            "attachment": {
                **hook,
                "type": "hook_success",
                "content": "",
                "stdout": json.dumps(answer),
                "stderr": "",
                "exitCode": 0,
            },
        },
        {
            "type": "attachment",
            "attachment": {**hook, "type": "hook_additional_context", "content": [text]},
            "rendered": [
                {
                    "role": "system",
                    "content": f"<system-reminder>\nStop hook additional context: {text}\n"
                    "</system-reminder>",
                }
            ],
            "renderedRole": "system",
        },
        {
            "type": "system",
            "subtype": "stop_hook_summary",
            "hookCount": 2,
            "hookInfos": [],
            "hookErrors": [],
            "hookAdditionalContext": [text],
            "preventedContinuation": False,
            "stopReason": "",
            "hasOutput": True,
            "level": "suggestion",
        },
    ]


class TheNoteIsNeverThePersonsWords(AutoSteerCase):
    def stored(self, text: str) -> list[dict[str, Any]]:
        found = []
        for record in note_records(text):
            row = {
                "uuid": f"u{len(self.session.rows)}",
                "isSidechain": False,
                "cwd": self.session.cwd,
                "sessionId": SID,
                "timestamp": self.session._stamp(),
                **record,
            }
            self.session.rows.append(row)
            found.append(row)
        return found

    def test_a_note_is_received_only_once_the_transcript_holds_it(self) -> None:
        with self.board() as port:
            self.switch(port)
            text, _ = self.speak()
            path = f"/api/auto-steer?harness=claude&sid={SHORT}"

            def shown() -> dict[str, Any]:
                self.session.save(self.path)
                found: dict[str, Any] = self.call(port, "GET", path)[1]["state"]["notes"][0]
                return found

            # The hook saying it printed the note is not the session having it, nor is a mention.
            self.assertTrue(
                auto_steer.confirm(self.application, SID, self.record()["notes"][0]["id"])
            )
            self.session.prompt(text)
            self.assertEqual("sent", shown()["state"])
            self.stored(text)
            self.assertEqual(("received", None), (shown()["state"], shown()["agent_says"]))
            short = shown()["id"]
            key = "sk-ant-api03-" + "Q" * 95
            reply = f"Used {key}.\nGoal check {short}\n1. Still open - no tests"
            self.session._entry("assistant", [{"type": "text", "text": reply}])
            self.stored(text)
            note = shown()
            self.assertEqual([{"text": LINE, "says": "open"}], note["agent_says"])
            self.assertIn("no tests", note["reply"])
            self.assertNotIn(key, json.dumps(note))

    def test_a_reply_after_the_person_writes_again_is_not_the_answer(self) -> None:
        text = "the note"
        self.stored(text)
        self.session.prompt("Never mind")
        self.session._entry("assistant", [{"type": "text", "text": "1. Done"}])
        lines = [json.dumps(row).encode() for row in self.session.rows]
        self.assertEqual((True, ""), auto_steer_rule.answered(lines, text))

    def test_no_reader_takes_the_note_for_a_message_goal_direction_or_evidence(self) -> None:
        with self.board() as port:
            self.switch(port)
            text, _ = self.speak()
            self.assertTrue(text)
            before = self.focused(port)
            prompt = typed_press.latest_prompt(typed_press.tail_lines(str(self.path)) or [])
            stored = self.stored(text)
            self.session.save(self.path)
            for record in stored:
                self.assertFalse(records.claude_prompt_record(record))
                self.assertFalse(records.person_prompt_record(record))
                self.assertFalse(claude_data.is_human_prompt_record(record))
            after = typed_press.latest_prompt(typed_press.tail_lines(str(self.path)) or [])
            self.assertEqual(prompt, after)
            self.application.state.snapshot.clear()
            context = self.focused(port)
            self.assertNotIn(MARK, json.dumps(context))
            self.assertEqual(
                [f.get("fact_id") for f in before["semantic"]["facts"]],
                [f.get("fact_id") for f in context["semantic"]["facts"]],
            )
            _, board = self.call(port, "GET", "/api/data")
            self.assertNotIn(MARK, json.dumps(board))
            # A later goal can still be noted: the note did not count as a later message.
            self.save_goal("A second goal")
            self.later()
            self.switch(port)
            self.assertIn("A second goal", self.speak()[0])

    def test_the_same_words_typed_by_a_person_would_be_seen(self) -> None:
        # The control: without it, a context that publishes no messages would pass the test above.
        with self.board() as port:
            self.session.prompt(f"This is {MARK}, please also write the changelog.")
            self.session.save(self.path)
            self.assertIn(MARK, json.dumps(self.focused(port)))


class TheTrialBoard(unittest.TestCase):
    def test_a_forced_need_never_runs_on_the_everyday_folder_or_in_the_background(self) -> None:
        everyday = str(Path.home() / ".compass")
        for home, argv in (("", []), (" ", []), (everyday, []), ("/tmp/x", ["--daemon"])):
            with (
                self.subTest(home=home, argv=argv),
                mock.patch.dict(os.environ, {"COMPASS_HOME": home}),
                mock.patch("compass_runtime.cli.main") as started,
                redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(2, auto_steer_forced_need.main(argv))
                started.assert_not_called()


class TheStopHook(AutoSteerCase):
    def run_hook(self, **change: Any) -> str:
        out, home = io.StringIO(), str(self.config.state_home)
        payload = io.TextIOWrapper(io.BytesIO(json.dumps({**STOP, **change}).encode()))
        with (
            mock.patch.dict(os.environ, {"COMPASS_HOME": home}),
            mock.patch.object(event_hook, "capability", return_value="token"),
            mock.patch("sys.stdin", payload),
            redirect_stdout(out),
        ):
            self.assertEqual(0, auto_steer_hook.main())
        return out.getvalue()

    def test_a_permitted_session_hands_the_agent_exactly_one_note(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.httpd_admits_token()
            said = json.loads(self.run_hook())["hookSpecificOutput"]
            self.assertEqual("Stop", said["hookEventName"])
            self.assertIn(LINE, said["additionalContext"])
            self.assertTrue(self.record()["notes"][0]["printed"])
            self.assertEqual("", self.run_hook())

    def test_a_board_hears_that_the_turn_went_on_only_when_the_note_was_printed(self) -> None:
        events = mock.Mock()
        make = functools.partial(support.make_server, observation=events)
        with mock.patch(f"{LeaseRoute.__module__}.make_server", make), self.board() as port:
            self.switch(port)
            self.httpd_admits_token()
            body = {"session_id": SID, "id": "0" * 32}
            self.call(port, "POST", "/api/auto-steer/confirm", body)
            events.submit.assert_not_called()
            self.run_hook()
            (harness, sent), _ = events.submit.call_args
            self.assertEqual(
                ("claude", "turn_started", SID), (harness, sent["event"], sent["session_id"])
            )

    def test_the_stop_a_note_answered_is_not_the_end_of_the_turn(self) -> None:
        home = str(self.config.state_home)
        store = auto_steer_store.Store(home, SID)
        with store.held() as record:
            store.write({**record, "notes": [{"id": "a", "at": 50.0, "printed": True}]})
        for after, stop, went_on in (
            (40.0, 51.0, True),
            (55.0, 60.0, False),  # The agent replied after the note, then stopped.
            (40.0, 45.0, False),  # An earlier stop.
        ):
            with self.subTest(after=after, stop=stop):
                self.assertIs(
                    went_on, auto_steer_store.kept_going(home, SID, after=after, stop=stop)
                )
        self.assertFalse(auto_steer_store.kept_going(home, "x", after=40.0, stop=51.0))
        with store.held() as record:
            store.write({**record, "notes": [{"id": "a", "at": 50.0}]})
        self.assertFalse(auto_steer_store.kept_going(home, SID, after=40.0, stop=51.0))

    def httpd_admits_token(self) -> None:
        admitted = mock.patch(
            "compass_runtime.http_auto_steer.AutoSteerRoutes._auto_steer_authorized",
            return_value=True,
        )
        admitted.start()
        self.addCleanup(admitted.stop)

    def test_a_session_nobody_allowed_never_reaches_the_board_or_the_runtime(self) -> None:
        with mock.patch.object(auto_steer_store.Store, "read") as read:
            self.assertEqual("", self.run_hook())
        read.assert_not_called()

    def test_a_permitted_session_does_not_ask_the_board_while_work_is_running(self) -> None:
        with self.board() as port, mock.patch.object(terminal_client, "post") as post:
            self.switch(port)
            self.run_hook(background_tasks=[{"id": "1"}])
            post.assert_not_called()
            self.run_hook()
            post.assert_called_once()

    def test_a_board_slow_to_answer_gives_no_note(self) -> None:
        offer = terminal_client.Reply(200, {"id": "a" * 32})
        with (
            self.board() as port,
            mock.patch.object(
                terminal_client, "post", side_effect=[offer, terminal_client.DashboardUnreachable()]
            ) as post,
        ):
            self.switch(port)
            self.assertEqual("", self.run_hook())
            self.assertEqual(2, post.call_count)

    def test_the_agent_stops_as_usual_when_the_board_is_down(self) -> None:
        with self.board() as port:
            self.switch(port)
        self.assertEqual("", self.run_hook())
        self.assertEqual("", self.run_hook(session_id="../../etc/passwd"))


class TheTerminal(AutoSteerCase):
    tty = True
    typed = "y\n"

    def test_a_script_s_shell_cannot_turn_notes_on(self) -> None:
        self.tty = False
        with self.board() as self.port:
            code, _, err = self.terminal(session=f"claude:{SID}")
            self.assertEqual((1, True), (code, "needs your own terminal" in err))
            self.assertEqual(("", "off"), self.speak())

    def terminal(
        self, env: dict[str, str] | None = None, *, off: bool = False, session: str | None = None
    ) -> Any:
        out, err, typed = io.StringIO(), io.StringIO(), io.StringIO(self.typed)
        typed.isatty = lambda: True  # type: ignore[method-assign]
        found = terminal_client.Dashboard(self.port, 1, 0.0, None)
        with (
            mock.patch.object(terminal_client, "ensure_dashboard", return_value=found),
            redirect_stdout(out),
            redirect_stderr(err),
            mock.patch.object(out, "isatty", return_value=self.tty),
            mock.patch("sys.stdin", typed),
        ):
            code = terminal_auto_steer.run(
                off=off,
                session=session,
                environ={"COMPASS_HOME": str(self.config.state_home), **(env or {})},
            )
        return code, out.getvalue(), err.getvalue()

    def test_a_person_turns_notes_on_reads_the_goal_and_turns_them_off_with_no_board(self) -> None:
        with self.board() as self.port:
            code, out, _ = self.terminal(session=f"claude:{SID}")
            self.assertEqual(0, code)
            self.assertIn(LINE, out)
        code, out, _ = self.terminal(off=True, session=f"claude:{SID}")
        self.assertEqual((0, True), (code, "Notes are off" in out))
        self.assertIs(False, auto_steer_store.Store(self.config.state_home, SID).read()["on"])

    def test_a_person_sees_the_words_first_and_only_a_yes_approves_them(self) -> None:
        with self.board() as self.port:
            for self.typed in ("", "\n", "n\n"):
                code, out, _ = self.terminal(session=f"claude:{SID}")
                self.assertEqual((1, True), (code, LINE in out))
                self.assertEqual(("", "off"), self.speak())

    def test_an_agent_cannot_name_a_session_to_skip_the_typed_command_check(self) -> None:
        with self.board() as self.port:
            for env in ({"CLAUDECODE": "1"}, {terminal_client.CLAUDE_SESSION_ENV: SID}):
                code, _, err = self.terminal(env, session=f"claude:{SID}")
                self.assertEqual(1, code)
                self.assertIn("Only you can turn notes on", err)
            self.assertEqual(("", "off"), self.speak())

    def test_another_harness_is_refused_in_one_sentence(self) -> None:
        self.port = 1
        env = {terminal_client.CODEX_SESSION_ENV: "abc"}
        for code, _, err in (self.terminal(session="codex:abc"), self.terminal(env)):
            self.assertEqual((1, terminal_auto_steer.CLAUDE_ONLY + "\n"), (code, err))


class ThePackage(unittest.TestCase):
    def test_the_hook_finds_the_record_where_the_board_wrote_it(self) -> None:
        for environ in ({"COMPASS_HOME": "/x/y"}, {"COMPASS_HOME": " "}, {}):
            with mock.patch.dict(os.environ, environ, clear=False):
                if not environ:
                    os.environ.pop("COMPASS_HOME", None)
                home = terminal_client.state_home(os.environ)
                self.assertEqual(
                    str(auto_steer_store.Store(home, SID).path), auto_steer_hook._record_path(SID)
                )

    def test_the_hook_ships_beside_the_other_scripts(self) -> None:
        self.assertTrue((SERVER_PATH.parent / "auto_steer_hook.py").is_file())


if __name__ == "__main__":
    unittest.main()
