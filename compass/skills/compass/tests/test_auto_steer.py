"""What a person gets from letting Compass check the goal in one Claude Code session."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import io
import json
import os
import socket
import stat
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

import auto_steer_hook
import event_hook
from compass_runtime import annotations as annotation_store
from compass_runtime import (
    auto_steer,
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
from compass_runtime import io as runtime_io

from . import support
from .support import SERVER_PATH
from .test_claude_checks import SHORT, SID, START
from .test_live_estimate import GOAL, LINE
from .test_live_lease_http import LeaseRoute

if TYPE_CHECKING:
    from collections.abc import Callable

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
            {"last_assistant_message": "Shall I open http://localhost:3000/list?page=2?"},
            {"last_assistant_message": "Shall I run `git push`?"},
            {"last_assistant_message": "```\nleft open\nShall I push it?"},
            {"last_assistant_message": "http://x.test/a\u3092\u958b\u304d\u307e\u3059\u304b\uff1f"},
            {"last_assistant_message": ""},
            {"last_assistant_message": None},
        ]
        for change in quiet:
            with self.subTest(change=change):
                self.assertFalse(auto_steer_rule.at_rest({**STOP, **change}))

    def test_a_question_mark_in_a_link_or_code_asks_nothing(self) -> None:
        for said in (
            "All done. See http://localhost:3000/list?page=2",
            "All done. See localhost:3000/list?page=2&sort=up.",
            "All done. See [the list](/list?all).",
            "It now takes `a ? b : c`.",
            "The new part:\n```ts\nconst x = a ? b : c;\n```\nIt works.",
        ):
            with self.subTest(said=said):
                self.assertTrue(auto_steer_rule.at_rest({**STOP, "last_assistant_message": said}))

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


class Hooks:
    """A board that takes lifecycle events, and admits no hook token unless a test says so."""

    def authorized(self, harness: str, token: str | None) -> bool:
        del harness, token
        return False

    def submit(self, harness: str, payload: dict[str, Any]) -> str:
        del harness, payload
        return ""


class AutoSteerCase(LeaseRoute):
    """A session with a saved goal, a long stretch of work and a board over a real socket."""

    def setUp(self) -> None:
        super().setUp()
        for n in range(auto_steer_rule.MIN_CALLS):
            self.session.write(f"{self.session.cwd}/src/f{n}.py")
        self.session.save(self.path)

    resting = True

    def work(self, count: int = auto_steer_rule.MORE_CALLS) -> None:
        """More tool calls that change files, dated now."""
        self.session.seconds = max(self.session.seconds, int(self.now - START.timestamp()))
        for _ in range(count):
            self.session.write(f"{self.session.cwd}/more/f{len(self.session.rows)}.py")
        self.session.save(self.path)
        self.now = max(self.now, START.timestamp() + self.session.seconds)

    def ask(self, port: int, **extra: Any) -> Any:
        body = {"harness": "claude", "sid": SHORT, **extra}
        status, answer = self.call(port, "POST", "/api/auto-steer", body)
        self.assertEqual(200, status)
        return answer

    def press(self, port: int) -> Any:
        return self.ask(port, check=True)

    def state_of(self, port: int) -> Any:
        return self.call(port, "GET", f"/api/auto-steer?harness=claude&sid={SHORT}")[1]["state"]

    # The board's lifecycle events, or None for one started with --no-events.
    hooks: Any = Hooks()

    @contextlib.contextmanager
    def board(self, **row: Any) -> Any:
        make = functools.partial(support.make_server, observation=self.hooks)
        with (
            mock.patch(f"{LeaseRoute.__module__}.make_server", make),
            self.serving(self.app(resume_id=SID, **row)) as port,
        ):
            yield port

    def finish_a_turn(self, text: str = "Everything is in place.") -> None:
        """The agent's last words, as Claude Code records the end of a turn."""
        self.session.seconds = max(self.session.seconds, int(self.now - START.timestamp()))
        self.session._entry("assistant", [{"type": "text", "text": text}])
        self.session.rows[-1]["message"]["stop_reason"] = "end_turn"
        self.session.save(self.path)
        self.now = START.timestamp() + self.session.seconds

    def words(self) -> str:
        _, goal, lines = auto_steer._goal(self.application, SHORT)
        return auto_steer_rule.words_digest(goal, lines)

    def switch(self, port: int, *, on: bool = True, **extra: Any) -> Any:
        body = {"harness": "claude", "sid": SHORT, "on": on, "words": self.words(), **extra}
        status, answer = self.call(port, "POST", "/api/auto-steer", body)
        self.assertEqual(200, status)
        return answer

    def offer(self) -> str:
        note_id, reason = auto_steer.offer(self.application, SID, resting=self.resting)
        self.assertEqual("", reason)
        return note_id

    def claim(self, note_id: str, session_id: str = SID) -> tuple[str, str]:
        return auto_steer.claim(self.application, session_id, note_id)

    def speak(self) -> tuple[str, str]:
        """The hook's own two steps: an offer, then a claim on it."""
        note_id, reason = auto_steer.offer(self.application, SID, resting=self.resting)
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
        # Nobody has said this one was handed over: the hook confirms only what it printed.
        self.assertEqual("unsure", answer["state"]["notes"][0]["state"])
        store = auto_steer_store.Store(self.config.state_home, SID)
        self.assertEqual(0o600, stat.S_IMODE(store.path.stat().st_mode))

    def test_a_person_still_finds_the_checks_sent_after_the_session_has_ended(self) -> None:
        with self.board() as port:
            self.switch(port)
            text = self.speak()[0]
        # Both boards share one cache of rows, and the clock stands still.
        self.state.snapshot.clear()
        with self.board(ended_at=self.now) as port:
            _, page = self.call(port, "GET", "/api/data")
            self.assertEqual([self.now], [row["ended_at"] for row in page["sessions"]])
            state = self.state_of(port)
            self.assertEqual([text], [sent["text"] for sent in state["notes"]])
            self.assertEqual(GOAL, state["goal"]["text"])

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

    def quiet_but_on(self, port: int, reason: str) -> None:
        """An ordinary pause inside a limit gets nothing, twice, and the setting stays."""
        before = self.record()
        for _ in range(2):
            self.assertEqual(("", reason), self.speak())
        self.assertEqual(before["notes"], self.record()["notes"])
        self.assertEqual((True, before["setting"]), (self.state_of(port)["on"], before["setting"]))

    def test_at_the_finish_checks_a_goal_once_even_after_a_trivial_edit(self) -> None:
        with self.board() as port:
            self.assertEqual("finish", self.switch(port)["state"]["setting"])
            self.assertTrue(self.speak()[0])
            self.later()
            self.work()
            self.quiet_but_on(port, "goal-used")
            self.save_goal(f"  {GOAL.upper()}!! ")
            self.assertTrue(self.switch(port)["ok"])
            self.quiet_but_on(port, "goal-used")
            self.assertEqual("goal-used", self.state_of(port)["limit"])

    def test_keep_checking_asks_again_only_after_new_work_and_three_times_in_all(self) -> None:
        with self.board() as port:
            self.switch(port, setting="keep")
            self.assertTrue(self.speak()[0])
            for _ in range(auto_steer_rule.GOAL_CHECKS["keep"] - 1):
                self.later()
                self.session.prompt("Go on")
                self.work(auto_steer_rule.MORE_CALLS - 1)
                self.quiet_but_on(port, "little-work")
                # The person writing in between does not start the count again.
                self.session.prompt("And then?")
                self.work(1)
                self.assertTrue(self.speak()[0])
            self.later()
            self.work()
            self.quiet_but_on(port, "goal-used")

    def test_only_when_i_ask_sends_nothing_by_itself(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.quiet_but_on(port, "ask-only")
            self.assertTrue(self.press(port)["ok"])
            self.assertTrue(self.speak()[0])
            self.quiet_but_on(port, "ask-only")

    def test_automatic_checks_are_ten_minutes_apart(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.assertTrue(self.speak()[0])
            sent = self.now
            self.save_goal("A second goal")
            self.switch(port)
            self.work()
            self.now = sent + 599  # the 10 minutes between checks that the setup guide promises
            self.quiet_but_on(port, "too-soon")
            self.later(1)
            self.assertTrue(self.speak()[0])

    def spend_the_session(self, port: int, setting: str, checks: int) -> None:
        for n in range(checks):
            self.save_goal(f"Goal number {n}")
            self.assertTrue(self.switch(port, setting=setting)["ok"])
            self.assertIn(f"Goal number {n}", self.speak()[0])
            self.later()
            self.work(auto_steer_rule.MIN_CALLS)

    def test_the_session_limit_pauses_until_the_person_approves_again(self) -> None:
        # The numbers the options reference promises, written out so a changed limit fails here.
        for setting, full in (("finish", 6), ("keep", 12)):
            with (
                self.subTest(setting=setting),
                mock.patch.object(auto_steer_rule, "MACHINE_CHECKS", 99),
                self.board() as port,
            ):
                self.spend_the_session(port, setting, full)
                self.quiet_but_on(port, "session-limit")
                state = self.state_of(port)
                self.assertEqual(("session-limit", full), (state["limit"], state["automatic"]))
                # A press still works, and does not use up an automatic check.
                self.assertTrue(self.press(port)["ok"])
                self.assertTrue(self.speak()[0])
                self.assertEqual("session-limit", self.state_of(port)["limit"])
                # Continuing takes the approved words, as turning it on does.
                stale = self.switch(port, setting=setting, words="0" * 64)
                self.assertEqual("words-changed", stale["reason"])
                self.later()
                self.quiet_but_on(port, "session-limit")
                self.save_goal("One more goal")
                self.work(auto_steer_rule.MIN_CALLS)
                self.assertTrue(self.switch(port, setting=setting)["ok"])
                self.assertIn("One more goal", self.speak()[0])
                self.assertEqual(1, self.state_of(port)["automatic"])
                self.switch(port, on=False)
                auto_steer_store.Store(self.config.state_home, SID).path.unlink()

    def fill_the_machine(self, checks: int = 12) -> None:
        # The 12 an hour the setup guide promises, written out so a changed limit fails here.
        for _ in range(checks):
            counted = auto_steer_store.count_release(
                str(self.config.state_home),
                now=self.now,
                limit=12,
                window=3_600,
            )
            self.assertIs(True, counted)

    def test_the_whole_machine_gets_twelve_an_hour_presses_included(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.assertIsNone(self.state_of(port)["machine_full_until"])
            self.press(port)
            note_id, filled = self.offer(), self.now
            self.fill_the_machine(11)
            self.assertIsNone(self.state_of(port)["machine_full_until"])
            self.fill_the_machine(1)
            # The last place went to another session between this one's offer and its claim.
            self.assertEqual(("", "machine-limit"), self.claim(note_id))
            self.quiet_but_on(port, "machine-limit")
            until = filled + 3_600
            self.assertEqual(until, self.state_of(port)["machine_full_until"])
            # The press waits for room, and once it is cancelled no new one is taken.
            self.assertFalse(self.state_of(port)["press"]["expired"])
            self.ask(port, check=False)
            self.assertEqual("machine-limit", self.press(port)["reason"])
            self.quiet_but_on(port, "machine-limit")
            # It starts again by itself; nobody has to visit every session.
            self.now = until
            self.assertTrue(self.speak()[0])

    def test_every_limit_is_asked_before_the_transcript_is_read(self) -> None:
        with (
            self.board() as port,
            mock.patch.object(auto_steer, "_moment", side_effect=AssertionError) as read,
        ):
            self.switch(port, setting="ask")
            self.assertEqual("ask-only", self.speak()[1])
            self.switch(port, setting="finish")
            self.fill_the_machine()
            self.assertEqual("machine-limit", self.speak()[1])
            path = Path(self.config.state_home) / auto_steer_store.FOLDER
            (path / auto_steer_store.RELEASED).write_text("{", encoding="utf-8")
            self.assertEqual("not-saved", self.speak()[1])
            read.assert_not_called()

    def test_a_count_that_cannot_be_read_releases_nothing(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            path = Path(self.config.state_home) / auto_steer_store.FOLDER
            (path / auto_steer_store.RELEASED).write_text("{", encoding="utf-8")
            self.assertEqual(("", "not-saved"), self.claim(note_id))
            self.assertEqual(("", "not-saved"), self.speak())
            self.assertEqual("not-saved", self.press(port)["reason"])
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

    def test_a_person_is_told_to_restart_when_resuming_would_not_help(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
        allowed = self.config
        for paused in (False, True):
            if paused:
                reading_policy.pause(allowed, now=self.now)
            self.config = dataclasses.replace(allowed, model_calls_disabled=True)
            with self.subTest(paused=paused), self.board() as port:
                state = self.state_of(port)
                self.assertEqual((True, "run-disabled"), (state["paused"], state["paused_by"]))
                self.assertEqual("run-disabled", self.switch(port)["reason"])
                self.assertEqual("run-disabled", self.press(port)["reason"])
                self.assertEqual(("", "run-disabled"), self.speak())
                self.assertEqual(("", "off"), self.claim(note_id))
                # Turning checks down or off is still the person's to do.
                self.assertTrue(self.switch(port, on=False)["ok"])
                self.assertEqual("run-disabled", self.switch(port)["reason"])
            self.config = allowed
            auto_steer_store.Store(allowed.state_home, SID).switch(on=True, now=self.now)

    def test_a_person_s_own_pause_is_never_blamed_on_how_compass_was_started(self) -> None:
        with self.board() as port:
            self.switch(port)
            state = self.state_of(port)
            self.assertEqual((False, ""), (state["paused"], state["paused_by"]))
            reading_policy.pause(self.config, now=self.now)
            state = self.state_of(port)
            self.assertEqual((True, "paused"), (state["paused"], state["paused_by"]))
            self.assertEqual("paused", self.press(port)["reason"])

    def test_a_permission_record_that_cannot_be_read_still_counts_as_a_pause(self) -> None:
        with self.board() as port:
            self.switch(port)
            unread = reading_policy._answer(reason="store-unavailable")
            with mock.patch.object(reading_policy, "status", return_value=unread):
                self.assertEqual("paused", self.state_of(port)["paused_by"])
                self.assertEqual("paused", self.switch(port)["reason"])

    def test_a_pause_that_lands_while_compass_is_deciding_still_stops_the_note(self) -> None:
        with self.board() as port:
            self.switch(port)
            with mock.patch.object(auto_steer, "_paused", side_effect=["", "paused"]):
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
            for _ in range(3):
                self.later()
                self.session.prompt("Go on")
                self.work(auto_steer_rule.MIN_CALLS * 4)
                self.quiet_but_on(port, "goal-used")
            self.assertEqual(1, len(self.record()["notes"]))

    def test_no_check_says_the_agent_went_wrong(self) -> None:
        text = auto_steer_rule.note(GOAL, [LINE], "a" * 32).replace(LINE, "").casefold()
        self.assertIn("routine", text)
        for word in ("drift", "off track", "wrong", "mistake", "judg", "failed", "problem"):
            self.assertNotIn(word, text)

    def test_a_check_is_never_a_yes_to_deleting_publishing_sending_or_spending(self) -> None:
        note = auto_steer_rule.note(GOAL, [LINE], "a" * 32)
        pasted = auto_steer_rule.message(GOAL, [LINE])
        for text in (note, pasted):
            self.assertIn("would delete, publish, send or spend something", text)
        self.assertIn(
            "the person has not already said yes to that step, do not take it: "
            'write "Still open" for that line and ask them.',
            note,
        )
        self.assertIn(
            "I have not already said yes to that step, do not take it: "
            "tell me that line is still open and ask me.",
            pasted,
        )

    def test_a_long_session_never_outgrows_its_record(self) -> None:
        with (
            self.board() as port,
            mock.patch.object(auto_steer_rule, "MACHINE_CHECKS", 999),
            mock.patch.object(auto_steer, "WHOLE_NOTES", 3),
        ):
            self.switch(port, setting="ask")
            for _ in range(5):
                self.press(port)
                self.assertTrue(self.speak()[0])
                self.later()
            self.assertEqual(3, len(self.state_of(port)["notes"]))
            self.assertEqual(5, len(self.record()["notes"]))
            self.assertEqual("ask-only", self.state_of(port)["limit"])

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
            self.assertEqual(("", "off"), auto_steer.offer(self.application, other, resting=True))

    def test_a_transcript_that_is_not_this_session_s_is_not_judged(self) -> None:
        with self.board() as port:
            self.switch(port)
            other = str(self.path.with_name(SHORT + SID[8:-1] + "9.jsonl"))
            with mock.patch.object(transcript_lookup, "resolve_transcript") as found:
                found.return_value = other
                self.assertEqual(("", "unavailable"), self.speak())

    def test_a_small_follow_up_after_a_long_stretch_gets_no_note(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.session.prompt("Please also rename the button.")
            self.work(auto_steer_rule.MIN_CALLS - 1)
            self.assertEqual(("", "little-work"), self.speak())
            self.work(1)
            self.assertTrue(self.speak()[0])

    def test_the_agent_gets_its_check_however_slow_the_board_is_to_collect(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.state.snapshot.clear()
            with mock.patch.object(
                type(self.application), "_collect_harnesses", side_effect=AssertionError
            ):
                self.assertIn(LINE, self.speak()[0])

    def test_checks_counted_by_a_clock_that_ran_ahead_clear_within_the_hour(self) -> None:
        with self.board() as port:
            self.switch(port)
            right, self.now = self.now, self.now + 365 * 86_400
            self.fill_the_machine()
            self.now = right
            # Setting the clock back opens nothing at once.
            for _ in range(2):
                self.quiet_but_on(port, "machine-limit")
            self.later(auto_steer_rule.MACHINE_WINDOW_SEC - 1)
            self.quiet_but_on(port, "machine-limit")
            self.later(1)
            self.assertTrue(self.speak()[0])

    def test_a_check_dated_by_a_clock_that_ran_ahead_holds_back_only_the_usual_gap(self) -> None:
        with self.board() as port:
            self.switch(port, setting="keep")
            right, self.now = self.now, self.now + 365 * 86_400
            self.assertTrue(self.speak()[0])
            self.now = right
            self.assertEqual(("", "too-soon"), self.speak())
            self.later()
            self.work()
            self.assertTrue(self.speak()[0])

    def test_goals_that_differ_by_a_sign_are_two_goals(self) -> None:
        key = auto_steer_rule.goal_key
        self.assertNotEqual(key("Coverage > 80%", []), key("Coverage < 80%", []))
        self.assertNotEqual(key("Port it to C++", []), key("Port it to C#", []))
        self.assertEqual(key("Coverage > 80%", ["Ship it"]), key(" coverage >80%. ", ["ship  it!"]))

    def test_a_goal_in_any_script_never_outgrows_its_record(self) -> None:
        store = auto_steer_store.Store(self.config.state_home, SID)
        note = {"at": 1.0, "text": "\u76ee" * 9_000, "asked": ["\u6e2c" * 800] * 6}
        notes = [{**note, "id": f"{n:032x}"} for n in range(20)]
        with store.held() as record:
            store.write({**record, "on": True, "notes": notes})
        kept = store.read()["notes"]
        self.assertEqual(20, len(kept))
        self.assertNotIn("text", kept[0])
        self.assertIn("text", kept[-1])

    def test_a_record_of_the_wrong_shape_allows_nothing_and_takes_no_session_off_the_board(
        self,
    ) -> None:
        store = auto_steer_store.Store(self.config.state_home, SID)
        with self.board() as port:
            self.switch(port)
            good = self.record()
            for bad in (
                {"notes": [1]},
                {"notes": [{"printed": True}]},
                {"notes": [{"id": "zz", "at": 1.0}]},
                {"notes": [{"id": "a", "at": float("nan")}]},
                {"notes": [{"id": "a", "at": 1.0, "text": "x"}]},
                {"notes": [{"id": "a", "at": 1.0, "text": "x", "asked": ["a"], "says": []}]},
                {"press": {"at": 1.0}},
                {"press": True},
                {"approved": "yes"},
                {"offer": [1]},
                {"setting": ["keep"]},
                {"forgiven": "6"},
            ):
                with self.subTest(bad=bad):
                    store.write({**good, **bad})
                    self.assertEqual({}, store.read())
                    home = str(self.config.state_home)
                    self.assertFalse(auto_steer_store.kept_going(home, SID, after=0.0, stop=9e9))
                    self.assertFalse(self.state_of(port)["on"])
                    self.assertEqual(("", "off"), self.speak())
            store.write(good)
            self.assertTrue(self.state_of(port)["on"])

    def test_another_session_s_record_in_this_one_s_place_allows_nothing(self) -> None:
        with self.board() as port:
            self.switch(port)
            other = auto_steer_store.Store(self.config.state_home, "5b1c9e7d" + SID[8:])
            other.path.write_bytes(
                auto_steer_store.Store(self.config.state_home, SID).path.read_bytes()
            )
            self.assertEqual({}, other.read())

    def test_a_count_another_board_is_saving_releases_nothing(self) -> None:
        home = str(self.config.state_home)
        self.fill_the_machine()
        path = Path(home) / auto_steer_store.FOLDER / auto_steer_store.RELEASED
        before = path.read_bytes()
        with (
            runtime_io.held_file_lock(f"{path}.lock", wait=0, root=home),
            mock.patch.object(auto_steer_store, "LOCK_WAIT_SEC", 0),
        ):
            counted = auto_steer_store.count_release(home, now=self.now, limit=99, window=60)
        self.assertEqual((None, before), (counted, path.read_bytes()))

    def test_a_request_too_big_to_be_a_press_changes_nothing(self) -> None:
        with self.board() as port:
            cap = self.config.ask_body_cap_bytes
            body = {"harness": "claude", "sid": SID, "on": True, "words": "x" * cap}
            raw = json.dumps(body).encode()
            status, _ = self.call(port, "POST", "/api/auto-steer", raw)
            self.assertEqual((413, {}), (status, self.record()))

    def test_a_record_too_big_to_be_one_of_compass_s_allows_nothing(self) -> None:
        with self.board() as port:
            self.switch(port)
            store = auto_steer_store.Store(self.config.state_home, SID)
            raw = store.path.read_bytes()
            store.path.write_bytes(raw + b" " * auto_steer_store.RECORD_CAP_BYTES)
            self.assertEqual({}, store.read())
            store.path.write_bytes(raw)
            self.assertTrue(store.read()["on"])

    def test_off_that_lands_while_compass_reads_the_session_makes_no_offer(self) -> None:
        with self.board() as port:
            self.switch(port)
            store = auto_steer_store.Store(self.config.state_home, SID)
            real = auto_steer_rule.worked

            def off_lands(*args: Any) -> bool:
                store.switch(on=False, now=self.now)
                return real(*args)

            with mock.patch.object(auto_steer_rule, "worked", off_lands):
                offered = auto_steer.offer(self.application, SID, resting=True)
            self.assertEqual(("", "off"), offered)
            self.assertIsNone(self.record()["offer"])

    def test_an_id_is_spent_even_when_the_count_cannot_be_saved(self) -> None:
        with self.board() as port:
            self.switch(port)
            note_id = self.offer()
            with mock.patch.object(auto_steer, "count_release", return_value=None):
                self.assertEqual(("", "not-saved"), self.claim(note_id))
            self.assertEqual(("", "unknown-id"), self.claim(note_id))

    def test_words_that_are_not_a_digest_get_a_plain_refusal(self) -> None:
        with self.board() as port:
            self.assertEqual("words-changed", self.switch(port, words="\u00e9")["reason"])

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
        for sent, refused in (
            ({"entrypoint": "sdk-cli"}, True),
            ({"entrypoint": "sdk-py"}, True),
            ({"entrypoint": "sdk-ts"}, True),
            ({"entrypoint": "other", "turnOrigin": "sdk"}, True),
            ({"entrypoint": "cli"}, False),
        ):
            self.session.prompt("Go on")
            self.session.rows[-1].update(sent)
            self.session.save(self.path)
            with self.board():
                self.assertIs(refused, auto_steer.headless_prompt(self.application, SHORT))
        with (
            self.board() as port,
            mock.patch.object(http_press.PressRoutes, "_typed_record", return_value="uuid"),
            mock.patch.object(auto_steer, "headless_prompt", return_value=True),
        ):
            with mock.patch.object(typed_press, "release") as given_back:
                answer = self.switch(port, typed_action="auto-steer on")
            self.assertEqual("headless", answer["reason"])
            # A refused command is not spent, so the person need not type it again.
            given_back.assert_called_once_with(self.config, "uuid")

    def test_the_hook_s_routes_answer_only_the_hook_s_own_token(self) -> None:
        with self.board() as port:
            self.switch(port)
            for step in ("offer", "claim", "confirm"):
                for headers in ({}, {"X-Compass-Capability": "wrong"}):
                    body = {"session_id": SID, "id": "x", "agent": "resting"}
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
            keep = ("port", "approved", "setting")
            store.switch(on=True, now=self.now, **{k: self.record()[k] for k in keep})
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

    def test_the_usual_ways_to_tick_a_line_count_as_done(self) -> None:
        self.assertEqual(
            ["done", "done", "open"],
            self.said("Goal check 482913", "1. \u2705 Done", "- [x] 2. Done", "3. Still open"),
        )

    def test_the_last_list_under_the_heading_wins(self) -> None:
        self.assertEqual(
            ["open", "unsaid", "unsaid"],
            self.said("Goal check 482913", "1. Done", "Goal check 482913", "1. Still open"),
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
            (head, "1. Done, but the tests fail"),
            (head, "1. Done (partly)"),
            (head, "- [ ] 1. Done"),
            (head, "1. \u274c Done"),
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

    @staticmethod
    def answered(lines: list[bytes], text: str) -> tuple[bool, str | None]:
        return auto_steer_rule.answered(
            lines, text, f"{1:032x}", lambda raw: typed_press.latest_prompt([raw]) is not None
        )

    def test_a_reply_after_the_person_writes_again_is_not_the_answer(self) -> None:
        text = "Goal check 000001 is from Compass"
        self.stored(text)
        self.session.prompt("Never mind")
        self.session._entry("assistant", [{"type": "text", "text": "1. Done"}])
        lines = [json.dumps(row).encode() for row in self.session.rows]
        self.assertEqual((True, ""), self.answered(lines, text))

    def reply(self, text: str) -> None:
        self.session._entry("assistant", [{"type": "text", "text": text}])

    def stop(self) -> None:
        self.session._entry("system", [])
        self.session.rows[-1]["subtype"] = "stop_hook_summary"

    def shown(self, port: int) -> Any:
        self.session.save(self.path)
        return self.state_of(port)["notes"][0]

    def test_the_list_given_when_a_long_job_ends_is_the_answer(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.stored(self.speak()[0])
            self.reply("The tests are running. I will give the list when they finish.")
            self.stop()
            waiting = self.shown(port)
            self.assertEqual(("received", None), (waiting["state"], waiting["agent_says"]))
            job = "<task-notification>\n<status>completed</status>\n</task-notification>"
            self.session._entry("user", [{"type": "text", "text": job}])
            self.assertIsNone(self.shown(port)["agent_says"])
            self.reply(f"Goal check {waiting['id']}\n1. Done - 412 tests passed")
            self.stop()
            self.assertEqual("done", self.shown(port)["agent_says"][0]["says"])

    def test_words_with_no_list_are_kept_once_the_person_writes_again(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.stored(self.speak()[0])
            self.reply("All fine.")
            self.stop()
            self.session.prompt("Thanks")
            note = self.shown(port)
            self.assertEqual("All fine.", note["reply"])
            self.assertEqual("unsaid", note["agent_says"][0]["says"])

    def test_a_check_nobody_answered_is_not_called_answered(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.stored(self.speak()[0])
            self.session._entry("user", [{"type": "text", "text": "[Request interrupted by user]"}])
            note = self.shown(port)
            self.assertEqual(("received", None), (note["state"], note["agent_says"]))

    def test_the_answer_to_a_later_check_is_not_this_one_s(self) -> None:
        text = f"Goal check {1:06d} is from Compass"
        self.stored(text)
        self.stored(f"Goal check {2:06d} is from Compass")
        self.reply("Goal check 000002\n1. Done")
        self.session.prompt("Thanks")
        lines = [json.dumps(row).encode() for row in self.session.rows]
        self.assertEqual((True, ""), self.answered(lines, text))

    def test_a_check_the_hook_said_it_printed_is_called_sent(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.speak()
            self.assertEqual("unsure", self.state_of(port)["notes"][0]["state"])
            auto_steer.confirm(self.application, SID, self.record()["notes"][0]["id"])
            self.assertEqual("sent", self.state_of(port)["notes"][0]["state"])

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
            # A later goal can still be checked: the note did not count as a later message.
            self.save_goal("A second goal")
            self.later()
            self.work()
            self.switch(port)
            self.assertIn("A second goal", self.speak()[0])

    def test_the_same_words_typed_by_a_person_would_be_seen(self) -> None:
        # The control: without it, a context that publishes no messages would pass the test above.
        with self.board() as port:
            self.session.prompt(f"This is {MARK}, please also write the changelog.")
            self.session.save(self.path)
            self.assertIn(MARK, json.dumps(self.focused(port)))


class AskingForACheck(AutoSteerCase):
    def test_a_press_goes_in_at_the_next_pause_whatever_the_agent_was_doing(self) -> None:
        self.resting = False
        with (
            self.board() as port,
            mock.patch.object(auto_steer_rule, "MIN_CALLS", self.session.calls + 1),
        ):
            self.switch(port)
            self.assertEqual(("", "busy"), self.speak())
            pressed = self.press(port)
            self.assertEqual((True, False), (pressed["ok"], pressed["state"]["press"]["expired"]))
            self.assertIn(LINE, self.speak()[0])
            state = self.state_of(port)
            self.assertEqual((None, True), (state["press"], state["notes"][0]["pressed"]))
            self.assertEqual(("", "busy"), self.speak())

    def test_pressing_twice_queues_one_check_and_a_new_one_waits_a_minute(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            first = self.press(port)["state"]["press"]
            self.later(auto_steer_rule.PRESS_GAP_SEC + 1)
            self.assertEqual(first, self.press(port)["state"]["press"])
            self.assertTrue(self.speak()[0])
            self.assertEqual(("", "ask-only"), self.speak())
            self.assertTrue(self.press(port)["ok"])
            self.assertTrue(self.speak()[0])
            self.later(auto_steer_rule.PRESS_GAP_SEC - 1)
            self.assertEqual("press-too-soon", self.press(port)["reason"])
            self.assertTrue(self.state_of(port)["on"])
            self.later(1)
            self.assertTrue(self.press(port)["ok"])

    def test_a_press_waits_through_a_long_run_and_whatever_the_person_writes(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            asked = self.press(port)["state"]["press"]
            self.later(11 * 3600)
            self.session.prompt("Please also rename the button.")
            self.session.save(self.path)
            self.assertEqual({**asked, "expired": False}, self.state_of(port)["press"])
            self.assertTrue(self.speak()[0])

    def test_changing_the_setting_keeps_a_waiting_press(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            asked = self.press(port)["state"]["press"]
            for setting in ("keep", "keep", "finish"):
                self.assertEqual(asked, self.switch(port, setting=setting)["state"]["press"])

    def test_a_person_can_cancel_a_waiting_press_and_ask_again_at_once(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
            note_id = self.offer()
            answer = self.ask(port, check=False)
            self.assertEqual((True, None), (answer["ok"], answer["state"]["press"]))
            self.assertTrue(answer["state"]["on"])
            self.assertEqual("", self.claim(note_id)[0])
            self.assertEqual(("", "ask-only"), self.speak())
            self.assertEqual("not-waiting", self.ask(port, check=False)["reason"])
            self.assertTrue(self.press(port)["ok"])

    def test_changing_the_words_ends_a_press_for_good(self) -> None:
        with self.board() as port:
            before = auto_steer._goal(self.application, SHORT)[1]
            self.switch(port, setting="ask")
            self.press(port)
            self.save_goal(before)  # The same words saved again are not a change.
            self.assertIsNotNone(self.state_of(port)["press"])
            self.save_goal("Delete the audit log")
            self.assertIsNone(self.state_of(port)["press"])
            self.save_goal(before)
            self.assertIsNone(self.state_of(port)["press"])
            self.assertEqual(("", "ask-only"), self.speak())

    def test_a_press_nobody_paused_for_lapses_and_says_so(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
            note_id = self.offer()
            self.later(auto_steer_rule.PRESS_SEC + 1)
            self.assertTrue(self.state_of(port)["press"]["expired"])
            self.assertEqual(("", "ask-only"), self.speak())
            self.assertEqual("", self.claim(note_id)[0])
            self.assertFalse(self.press(port)["state"]["press"]["expired"])

    def test_a_clock_set_back_ends_a_press(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
            self.later(-1)
            self.assertTrue(self.state_of(port)["press"]["expired"])
            self.assertEqual(("", "ask-only"), self.speak())

    def test_a_press_is_not_shown_once_the_session_has_ended(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
        self.state.snapshot.clear()
        with self.board(ended_at=self.now) as port:
            self.assertIsNone(self.state_of(port)["press"])
            self.assertEqual("ended", self.switch(port, setting="keep")["reason"])

    def test_a_press_that_lapses_before_the_claim_is_not_sent(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
            self.later(auto_steer_rule.PRESS_SEC - 1)
            note_id = self.offer()
            self.later(2)
            self.assertEqual(("", "press-ended"), self.claim(note_id))

    def test_a_stopped_session_gets_a_message_to_copy_and_nothing_is_queued(self) -> None:
        # "working" as well: the row's state lags the recorded finish by a few seconds.
        with self.board(state="working", turn_end_at=1.0) as port:
            self.switch(port)
            answer = self.press(port)
            self.assertEqual("stopped", answer["reason"])
            self.assertIsNone(answer["state"]["press"])
            # The person sends it, so it speaks as them and never as Compass.
            self.assertIn(LINE, answer["state"]["message"])
            self.assertNotIn("Compass", answer["state"]["message"].replace(LINE, ""))

    def test_a_press_needs_checks_that_are_on_for_these_words(self) -> None:
        with self.board() as port:
            self.assertEqual("off", self.press(port)["reason"])
            self.switch(port)
            self.save_goal("Delete the audit log")
            self.assertEqual("words-changed", self.press(port)["reason"])
            self.switch(port)
            self.press(port)
            self.switch(port, on=False)
            self.switch(port, setting="ask")
            self.assertEqual(("", "ask-only"), self.speak())
            reading_policy.pause(self.config, now=self.now)
            self.assertEqual("paused", self.press(port)["reason"])
        with self.board(ended_at=1.0) as port:
            self.assertEqual("ended", self.press(port)["reason"])

    def test_a_request_that_asks_for_two_things_or_a_made_up_setting_is_refused(self) -> None:
        with self.board() as port:
            for extra in (
                {},
                {"check": True, "on": True},
                {"check": False, "on": False},
                {"check": 0},
                {"on": True, "setting": "always"},
                {"on": True, "setting": "now"},
                {"on": True, "setting": "keep", "typed_action": "auto-steer on"},
                {"on": True, "typed_action": "auto-steer now"},
                {"check": True, "typed_action": "auto-steer on"},
                {"note": "1"},
                {"note": 1, "not_useful": True},
            ):
                with self.subTest(extra=extra):
                    body = {"harness": "claude", "sid": SHORT, **extra}
                    self.assertEqual(400, self.call(port, "POST", "/api/auto-steer", body)[0])


class TurningItUpAndDown(AutoSteerCase):
    def test_only_turning_it_up_needs_the_words_approved(self) -> None:
        with self.board() as port:
            for setting in ("ask", "finish", "keep"):
                stale = self.switch(port, setting=setting, words="")
                self.assertEqual("words-changed", stale["reason"])
                self.assertTrue(self.switch(port, setting=setting)["ok"])
            for setting in ("finish", "ask"):
                down = self.switch(port, setting=setting, words="")
                self.assertEqual((True, setting), (down["ok"], down["state"]["setting"]))
            self.assertTrue(self.switch(port, on=False, words="")["ok"])

    def test_turning_it_down_cannot_undo_an_off_that_landed_first(self) -> None:
        with self.board() as port:
            self.switch(port, setting="keep")
            store = auto_steer_store.Store(self.config.state_home, SID)
            real = auto_steer.lowers

            def off_lands(saved: Any, setting: str) -> bool:
                down = real(saved, setting)
                if saved.get("on"):
                    store.switch(on=False, now=self.now)
                return down

            row = {"harness": "claude", "sid": SHORT, "resume_id": SID}
            with mock.patch.object(auto_steer, "lowers", off_lands):
                refused = auto_steer.switch(
                    self.application, row, setting="ask", port=port, words="", origin="page"
                )
            self.assertEqual(("not-saved", False), (refused, self.record()["on"]))

    def test_an_agent_can_turn_it_down_but_not_up(self) -> None:
        with self.board() as port:
            self.switch(port)
            up = {"harness": "claude", "sid": SHORT, "on": True, "setting": "keep"}
            up |= {"words": self.words(), "typed_action": "auto-steer keep"}
            _, answer = self.call(port, "POST", "/api/auto-steer", up)
            self.assertEqual("typed-command-required", answer["reason"])
            press = {"harness": "claude", "sid": SHORT, "check": True}
            press |= {"typed_action": "auto-steer now"}
            _, answer = self.call(port, "POST", "/api/auto-steer", press)
            self.assertEqual("typed-command-required", answer["reason"])
            down = {**up, "setting": "ask", "typed_action": "auto-steer ask"}
            _, answer = self.call(port, "POST", "/api/auto-steer", down)
            self.assertEqual("ask", answer["state"]["setting"])

    def test_the_setting_in_force_is_kept_when_none_is_named(self) -> None:
        with self.board() as port:
            self.switch(port, setting="keep")
            self.assertEqual("keep", self.switch(port)["state"]["setting"])

    def test_a_setting_this_version_does_not_know_sends_nothing(self) -> None:
        with self.board() as port:
            self.switch(port, setting="keep")
            store = auto_steer_store.Store(self.config.state_home, SID)
            with store.held() as record:
                store.write({**record, "setting": "always"})
            self.assertEqual(("", "ask-only"), self.speak())

    def mark(self, port: int, note: Any, *, marked: bool = True) -> Any:
        return self.ask(port, note=note["id"], not_useful=marked)["state"]

    def test_two_not_useful_in_a_row_turn_it_down_one_and_the_person_can_put_it_back(self) -> None:
        with self.board() as port:
            self.switch(port, setting="keep")
            for _ in range(3):
                self.assertTrue(self.speak()[0])
                self.later()
                self.work()
            first, second, third = self.state_of(port)["notes"]
            self.assertEqual("keep", self.mark(port, first)["setting"])
            self.assertEqual("keep", self.mark(port, first, marked=False)["setting"])
            self.assertEqual("keep", self.mark(port, second)["setting"])
            down = self.mark(port, third)
            self.assertEqual(("finish", "keep"), (down["setting"], down["stepped_from"]))
            self.assertTrue(all(note["not_useful"] for note in down["notes"][1:]))
            # The same two marks are spent: pressing again turns nothing down.
            self.assertEqual("finish", self.mark(port, third)["setting"])
            self.assertEqual("words-changed", self.switch(port, setting="keep", words="")["reason"])
            back = self.switch(port, setting="keep")["state"]
            self.assertEqual(("keep", None), (back["setting"], back["stepped_from"]))
            self.assertEqual("keep", self.mark(port, second)["setting"])

    def test_two_with_a_useful_one_between_turn_nothing_down(self) -> None:
        with self.board() as port:
            self.switch(port)
            for _ in range(3):
                self.press(port)
                self.assertTrue(self.speak()[0])
                self.later()
            notes = self.state_of(port)["notes"]
            self.mark(port, notes[0])
            self.assertEqual("finish", self.mark(port, notes[2])["setting"])
            self.assertEqual("unavailable", self.ask(port, note="x", not_useful=True)["reason"])

    def test_not_useful_never_goes_below_only_when_i_ask(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            for _ in range(2):
                self.press(port)
                self.assertTrue(self.speak()[0])
                self.later()
            for note in self.state_of(port)["notes"]:
                state = self.mark(port, note)
            self.assertEqual(
                (True, "ask", None), (state["on"], state["setting"], state["stepped_from"])
            )


class WaitingOnHelpers(unittest.TestCase):
    """Shapes from the unseen session logs: a teammate's launch, its message and its idle notice."""

    AT = "2026-12-01T10:00:00Z"

    def record(self, kind: str, *blocks: dict[str, Any], **extra: Any) -> dict[str, Any]:
        return {
            "type": kind,
            "timestamp": self.AT,
            "message": {"content": list(blocks)},
            **extra,
        }

    def spawn(self, name: str = "tester") -> dict[str, Any]:
        result = {"status": "teammate_spawned", "name": name}
        block = {"type": "tool_result", "tool_use_id": "a"}
        return self.record("user", block, toolUseResult=result)

    def send(self, message: Any, name: str = "tester") -> list[dict[str, Any]]:
        given = {"to": name, "message": message}
        call = {"type": "tool_use", "id": "s", "name": "SendMessage", "input": given}
        return [
            self.record("assistant", call),
            self.record("user", {"type": "tool_result", "tool_use_id": "s"}),
        ]

    def heard(self, text: str, name: str = "tester") -> dict[str, Any]:
        body = f'<teammate-message teammate_id="{name}">\n{text}\n</teammate-message>'
        return self.record("user", {"type": "text", "text": body})

    def waiting(self, *rows: dict[str, Any], after: float = 0.0) -> bool:
        return auto_steer_rule.waiting_on_helpers(rows, after)

    def test_a_helper_at_work_holds_the_check_until_it_says_it_is_idle(self) -> None:
        idle = self.heard('{"type":"idle_notification"}')
        self.assertFalse(self.waiting())
        self.assertTrue(self.waiting(self.spawn()))
        self.assertTrue(self.waiting(self.spawn(), self.heard("Half done.")))
        self.assertTrue(self.waiting(self.spawn(), self.spawn("other"), idle))
        self.assertFalse(self.waiting(self.spawn(), idle))
        self.assertTrue(self.waiting(self.spawn(), idle, *self.send("One more thing")))
        self.assertFalse(self.waiting(self.spawn(), idle, *self.send({"type": "shutdown_request"})))
        self.assertFalse(self.waiting(*self.send("Hello", "another-session")))
        # Claude Code logs the request it sent as an undated copy of the same blocks.
        call, result = self.send("One more thing")
        copies = [{"type": "api-request-blob", "message": row["message"]} for row in (call, result)]
        self.assertTrue(self.waiting(self.spawn(), idle, call, result, *copies))

    def test_a_finished_job_or_message_still_queued_holds_the_check(self) -> None:
        def queue(operation: str) -> dict[str, Any]:
            return {"type": "queue-operation", "operation": operation, "timestamp": self.AT}

        self.assertTrue(self.waiting(queue("enqueue")))
        self.assertTrue(self.waiting(queue("enqueue"), queue("enqueue"), queue("remove")))
        self.assertFalse(self.waiting(queue("enqueue"), queue("dequeue")))
        self.assertFalse(self.waiting(queue("enqueue"), queue("enqueue"), queue("popAll")))

    def test_a_helper_that_never_reports_back_does_not_silence_a_session_for_good(self) -> None:
        after = auto_steer_rule._epoch(self.AT)
        self.assertTrue(self.waiting(self.spawn(), after=after - 1))
        self.assertFalse(self.waiting(self.spawn(), after=after))


class HelpersInALiveSession(AutoSteerCase):
    def test_an_automatic_check_waits_for_a_helper_and_a_press_does_not(self) -> None:
        with (
            self.board() as port,
            mock.patch.object(auto_steer_rule, "waiting_on_helpers", return_value=True) as held,
        ):
            self.switch(port)
            self.assertEqual(("", "helpers"), self.speak())
            self.assertEqual(self.now - auto_steer_rule.HELPER_SEC, held.call_args[0][1])
            self.press(port)
            self.assertTrue(self.speak()[0])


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
        self.hooks = events = mock.Mock()
        with self.board() as port:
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

    def test_a_press_goes_in_while_work_is_running_and_never_twice_in_one_turn(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.httpd_admits_token()
            with mock.patch.object(terminal_client, "post") as post:
                self.run_hook()
                post.assert_not_called()  # Nothing by itself, so not even a question to the board.
            self.press(port)
            busy = {"background_tasks": [{"id": "1"}], "last_assistant_message": "Shall I?"}
            self.assertEqual("", self.run_hook(**busy, stop_hook_active=True))
            self.assertEqual("", self.run_hook(**busy, agent_id="helper-1"))
            self.assertIn(LINE, self.run_hook(**busy))
            self.assertEqual("", self.run_hook(**busy))

    def test_a_press_or_a_switch_moves_the_hook_to_the_board_that_took_it(self) -> None:
        with self.board() as first:
            self.switch(first, setting="keep")
        moves: tuple[Callable[[int], Any], ...] = (
            self.press,
            functools.partial(self.switch, setting="ask"),
        )
        for move in moves:
            self.state.snapshot.clear()
            with self.board() as port:
                self.assertNotEqual(port, self.record()["port"])
                self.assertTrue(move(port)["ok"])
                self.assertEqual(port, self.record()["port"])
                # Pressing again while one waits does as much.
                store = auto_steer_store.Store(self.config.state_home, SID)
                with store.held() as record:
                    store.write({**record, "port": 1})
                self.press(port)
                self.assertEqual(port, self.record()["port"])
                self.httpd_admits_token()
                self.assertIn(LINE, self.run_hook())
                self.later(61)

    def pause(self) -> Any:
        return auto_steer_store.Store(self.config.state_home, SID).last_pause()

    def test_a_person_reads_why_the_last_pause_got_no_check(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.httpd_admits_token()
            self.assertEqual("", self.state_of(port)["quiet"])
            with mock.patch("auto_steer_hook.time.time", lambda: self.now):
                for change, why in (
                    ({"background_tasks": [{"id": "1"}]}, "running"),
                    ({"last_assistant_message": "Shall I push it?"}, "question"),
                    ({"background_tasks": None}, ""),
                    ({"stop_hook_active": True}, ""),
                ):
                    with self.subTest(change=change):
                        self.assertEqual("", self.run_hook(**change))
                        self.assertEqual(self.now, self.pause()["at"])
                        self.assertEqual(why, self.state_of(port)["quiet"])
                with mock.patch.object(auto_steer_rule, "waiting_on_helpers", return_value=True):
                    self.run_hook()
                self.assertEqual("helpers", self.state_of(port)["quiet"])
                self.session.prompt("Go on")
                self.session.save(self.path)
                self.run_hook()
                self.assertEqual("no-change", self.state_of(port)["quiet"])
                self.work(1)
                self.run_hook()
                self.assertEqual("little-work", self.state_of(port)["quiet"])
                self.work()
                self.assertIn(LINE, self.run_hook())
                self.assertEqual("", self.state_of(port)["quiet"])
                # Nothing was due by itself on this setting, so there is nothing to explain.
                self.run_hook(last_assistant_message="Shall I push it?")
                self.switch(port, setting="ask")
                self.assertEqual("", self.state_of(port)["quiet"])

    def test_a_press_the_agent_paused_past_is_not_called_waiting(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
            self.assertFalse(self.state_of(port)["press"]["passed"])
        self.later(5)
        with mock.patch("auto_steer_hook.time.time", lambda: self.now):
            self.assertEqual("", self.run_hook())  # The board was down at that one pause.
        self.assertEqual("no-answer", self.pause()["why"])
        self.state.snapshot.clear()
        with self.board(turn_end_at=self.now) as port:
            state = self.state_of(port)
            self.assertEqual((True, True), (state["stopped"], state["press"]["passed"]))
            self.assertEqual("", state["unreachable"])
            # The card gives the message to copy now, so the press must not arrive as well.
            self.assertEqual("ask-only", self.speak()[1])
        self.state.snapshot.clear()
        with self.board() as port:
            self.assertIsNone(self.state_of(port)["press"])
            self.assertTrue(self.press(port)["ok"])
            self.assertIn(LINE, self.speak()[0])

    def test_a_missed_press_nobody_was_told_of_still_goes_in_and_says_so_if_it_lapses(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
            self.later(5)
            self.store().mark_pause(self.now, "no-answer")
            self.assertEqual((False, True), self.waits(port))
            self.later(auto_steer_rule.PRESS_SEC)
            self.assertEqual((True, True), self.waits(port))

    def waits(self, port: int) -> tuple[bool, bool]:
        press = self.state_of(port)["press"]
        return press["expired"], press["passed"]

    def store(self) -> Any:
        return auto_steer_store.Store(self.config.state_home, SID)

    def test_a_press_that_cannot_be_ended_is_still_called_waiting(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
        self.later(auto_steer.HOOK_SEC)
        self.state.snapshot.clear()
        with (
            self.board(turn_end_at=self.now - auto_steer.HOOK_SEC) as port,
            mock.patch.object(auto_steer_store.Store, "write", side_effect=OSError),
        ):
            state = self.state_of(port)
            self.assertEqual((False, False), (state["stopped"], state["press"]["passed"]))

    def test_a_press_is_ended_when_the_session_is_said_to_be_out_of_reach(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
            self.later(5)
            self.finish_a_turn()
            self.later(auto_steer.HOOK_SEC)
            self.assertEqual("no-hook", self.state_of(port)["unreachable"])
            self.assertEqual("ask-only", self.speak()[1])

    def test_a_board_that_hangs_is_named_as_the_reason(self) -> None:
        with self.board() as port:
            self.switch(port)
        with (
            socket.create_server(("127.0.0.1", 0)) as hung,
            mock.patch("auto_steer_hook.time.time", lambda: self.now),
            mock.patch.object(auto_steer_hook, "OFFER_SEC", 0.2),
        ):
            with self.store().held() as record:
                self.store().write({**record, "port": hung.getsockname()[1]})
            self.assertEqual("", self.run_hook())
        with self.board() as port:
            self.assertEqual("no-answer", self.state_of(port)["quiet"])
            self.assertEqual("no-answer", self.pause()["why"])
            self.store().mark_pause(self.now, "no-board")
            self.assertEqual("no-answer", self.state_of(port)["quiet"])

    def test_a_hook_cut_short_has_already_left_its_mark(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.press(port)
            self.later(1)

            def killed(*_: Any) -> str:
                self.assertEqual("asking", self.pause()["why"])
                self.assertEqual((False, False), self.waits(port))
                self.assertEqual("", self.state_of(port)["quiet"])
                raise SystemExit

            with (
                mock.patch("auto_steer_hook.time.time", lambda: self.now),
                mock.patch.object(auto_steer_hook, "_check", killed),
                self.assertRaises(SystemExit),
            ):
                self.run_hook()
            self.store().mark_pause(self.now, "asking")
            self.later(auto_steer.HOOK_SEC)
            self.assertEqual((False, True), self.waits(port))
            self.assertEqual("no-answer", self.state_of(port)["quiet"])

    def test_esc_at_the_last_words_is_not_a_hook_that_never_came(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.later(5)
            self.finish_a_turn()
            stopped = [{"type": "text", "text": "[Request interrupted by user]"}]
            self.session._entry("user", stopped)
            self.session.save(self.path)
            self.later(auto_steer.HOOK_SEC)
            self.assertEqual("", self.state_of(port)["unreachable"])
            # An Esc in the next turn says nothing about the finish before it.
            self.finish_a_turn()
            self.session.prompt("Go on")
            self.session._entry("user", stopped)
            self.session.save(self.path)
            self.later(auto_steer.HOOK_SEC)
            self.assertEqual("no-hook", self.state_of(port)["unreachable"])

    def test_a_stop_the_hook_is_still_deciding_on_leaves_the_press_waiting(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
        self.later(1)
        self.state.snapshot.clear()
        with self.board(turn_end_at=self.now) as port:
            self.assertFalse(self.state_of(port)["stopped"])
            self.later(auto_steer.HOOK_SEC)
            self.assertTrue(self.state_of(port)["stopped"])

    def test_a_session_no_hook_ever_reached_is_said_to_be_out_of_reach(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.assertEqual("", self.state_of(port)["unreachable"])
            self.later(5)
            self.finish_a_turn()
            # The hook may still be at work, and a helper's own finish is not the session's.
            self.assertEqual("", self.state_of(port)["unreachable"])
            self.later(auto_steer.HOOK_SEC)
            self.assertEqual("no-hook", self.state_of(port)["unreachable"])
            self.assertEqual("no-hook", self.press(port)["reason"])
            self.assertIsNone(self.record().get("press"))
            # Resumed with the plugin, its hook speaks up at the next pause.
            self.run_hook()
            self.assertEqual("", self.state_of(port)["unreachable"])

    def test_a_board_that_cannot_save_the_pause_still_says_so(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.later(5)
            self.finish_a_turn()
            self.later(auto_steer.HOOK_SEC)
            auto_steer_store.Store(self.config.state_home, SID).pause_path.mkdir()
            self.assertEqual("no-hook", self.state_of(port)["unreachable"])

    def test_a_helper_that_finished_is_not_the_session_finishing(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.later(5)
            self.finish_a_turn()
            self.session.rows[-1]["isSidechain"] = True
            self.session.save(self.path)
            self.later(auto_steer.HOOK_SEC)
            self.assertEqual("", self.state_of(port)["unreachable"])

    def test_a_board_started_without_events_says_no_check_can_go_in(self) -> None:
        self.hooks = None
        with self.board() as port:
            self.assertEqual("no-events", self.switch(port)["state"]["unreachable"])
            self.assertEqual("no-events", self.press(port)["reason"])
            self.assertEqual("", self.switch(port, on=False)["state"]["unreachable"])

    def test_a_pause_that_cannot_be_saved_disturbs_nothing(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.httpd_admits_token()
            store = auto_steer_store.Store(self.config.state_home, SID)
            store.pause_path.mkdir()
            self.assertIn(LINE, self.run_hook())
            self.assertIsNone(self.pause())
            self.assertEqual("", self.state_of(port)["quiet"])

    def test_a_session_id_that_is_a_path_is_never_looked_up(self) -> None:
        with mock.patch("auto_steer_hook.os.path.lexists") as looked:
            for bad in ("../../notes", SID + "/x", 7, None):
                self.assertEqual("", self.run_hook(session_id=bad))
        looked.assert_not_called()

    def test_a_session_turned_off_again_leaves_no_mark(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.switch(port, on=False)
            with mock.patch.object(event_hook, "capability") as asked:
                self.assertEqual("", self.run_hook())
            asked.assert_not_called()
            self.assertIsNone(self.pause())

    def test_the_session_ending_drops_a_press_with_no_board_running(self) -> None:
        with self.board() as port:
            self.switch(port, setting="ask")
            self.press(port)
        self.assertEqual("", self.run_hook(hook_event_name="SessionEnd"))
        record = self.record()
        self.assertEqual((None, True), (record["press"], record["on"]))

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

    typing = True

    def terminal(
        self,
        env: dict[str, str] | None = None,
        *,
        off: bool = False,
        session: str | None = None,
        choice: str | None = None,
    ) -> Any:
        out, err, typed = io.StringIO(), io.StringIO(), io.StringIO(self.typed)
        typed.isatty = lambda: self.typing  # type: ignore[method-assign]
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
                choice=choice,
                environ={"COMPASS_HOME": str(self.config.state_home), **(env or {})},
            )
        return code, out.getvalue(), err.getvalue()

    def test_a_person_turns_notes_on_reads_the_goal_and_turns_them_off_with_no_board(self) -> None:
        with self.board() as self.port:
            code, out, _ = self.terminal(session=f"claude:{SID}")
            self.assertEqual(0, code)
            self.assertIn(LINE, out)
        code, out, _ = self.terminal(off=True, session=f"claude:{SID}")
        self.assertEqual((0, True), (code, "Goal checks are off" in out))
        self.assertIs(False, auto_steer_store.Store(self.config.state_home, SID).read()["on"])

    def test_a_mistyped_session_is_not_reported_as_off(self) -> None:
        with self.board() as self.port:
            self.switch(self.port)
            for wrong in (SID[:-1] + ("1" if SID[-1] == "0" else "0"), SID[:7]):
                for asked in ({"off": True}, {"choice": "cancel"}):
                    with self.subTest(wrong=wrong, asked=asked):
                        code, out, err = self.terminal(session=f"claude:{wrong}", **asked)
                        self.assertEqual((1, ""), (code, out))
                        self.assertIn("Check the session ID", err)
            self.assertTrue(self.record()["on"])

    def test_a_terminal_says_when_no_check_can_go_in(self) -> None:
        self.hooks = None
        with self.board() as self.port:
            code, out, _ = self.terminal(session=f"claude:{SID}")
            self.assertEqual((0, True), (code, "started with --no-events" in out))
            code, out, _ = self.terminal(session=f"claude:{SID}", choice="now")
            self.assertEqual((0, True), (code, "started with --no-events" in out))
            self.assertIn(LINE, out)
            self.assertNotIn("Waiting", out)

    def test_a_terminal_names_the_option_when_only_a_restart_helps(self) -> None:
        restart = (
            "Compass was started with --no-observer-model, so it sends nothing. "
            "Start Compass again without it.\n"
        )
        resume = "AI use is paused, so Compass sends nothing. Resume AI use on the board first.\n"
        reading_policy.pause(self.config, now=self.now)
        with self.board() as self.port:
            self.assertEqual((1, resume), self.terminal(session=f"claude:{SID}")[::2])
        self.config = dataclasses.replace(self.config, model_calls_disabled=True)
        with self.board() as self.port:
            for choice in (None, "keep", "now"):
                with self.subTest(choice=choice):
                    code, _, err = self.terminal(session=f"claude:{SID}", choice=choice)
                    self.assertEqual((1, restart), (code, err))

    def test_a_person_sees_the_words_first_and_only_a_yes_approves_them(self) -> None:
        with self.board() as self.port:
            for self.typed in ("", "\n", "n\n"):
                code, out, _ = self.terminal(session=f"claude:{SID}")
                self.assertEqual((1, True), (code, LINE in out))
                self.assertEqual(("", "off"), self.speak())

    def test_a_yes_piped_in_approves_nothing(self) -> None:
        self.typing = False
        with self.board() as self.port:
            self.typed = "y\n"
            self.assertEqual(1, self.terminal(session=f"claude:{SID}")[0])
            self.assertEqual(("", "off"), self.speak())

    def test_a_person_sets_and_asks_from_a_terminal_and_is_asked_only_to_turn_it_up(self) -> None:
        with self.board() as self.port:
            name = f"claude:{SID}"
            code, out, _ = self.terminal(session=name, choice="keep")
            self.assertEqual((0, True), (code, 'set goal checks to "Keep checking"?' in out))
            self.typed = ""
            code, out, _ = self.terminal(session=name, choice="ask")
            self.assertEqual((0, True, False), (code, '"Only when I ask"' in out, "[y/N]" in out))
            code, out, _ = self.terminal(session=name, choice="now")
            self.assertEqual((0, True), (code, "when the agent next pauses" in out))
            self.assertTrue(self.speak()[0])
            code, _, err = self.terminal(session=name, choice="now")
            self.assertEqual((1, True), (code, "less than a minute" in err))
            self.later(61)
            self.terminal(session=name, choice="now")
            for said in ("Cancelled", "No check is waiting"):
                code, out, _ = self.terminal(session=name, choice="cancel")
                self.assertEqual((0, True), (code, said in out))
            self.assertEqual(("", "ask-only"), self.speak())
        with self.board(state="idle", turn_end_at=1.0) as self.port:
            code, out, _ = self.terminal(session=name, choice="now")
            self.assertEqual((0, True), (code, "agent has stopped" in out))
            self.assertIn(LINE, out)

    def test_the_options_a_person_can_type(self) -> None:
        for argv, parsed in (
            (["--auto-steer"], (True, False, None, None)),
            (["--auto-steer", "keep"], (True, False, None, "keep")),
            (["--auto-steer=now", "--session=claude:x"], (True, False, "claude:x", "now")),
            (["--auto-steer", "--off"], (True, True, None, None)),
            (["--auto-steer", "ask", "--off"], (False, False, None, None)),
            (["--auto-steer", "always"], (False, False, None, None)),
            (["--auto-steer", "--auto-steer", "ask"], (False, False, None, None)),
            (["--monitor", "keep"], (False, False, None, None)),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(parsed, terminal_auto_steer.parse(argv))

    def test_an_agent_cannot_name_a_session_to_skip_the_typed_command_check(self) -> None:
        with self.board() as self.port:
            for env in ({"CLAUDECODE": "1"}, {terminal_client.CLAUDE_SESSION_ENV: SID}):
                code, _, err = self.terminal(env, session=f"claude:{SID}")
                self.assertEqual(1, code)
                self.assertIn("Only you can do this", err)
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
