"""What a person gets from letting Compass speak into one Claude Code session."""

from __future__ import annotations

import io
import json
import os
import stat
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
    auto_steer_rule,
    auto_steer_store,
    claude_data,
    reading_policy,
    records,
    terminal_auto_steer,
    terminal_client,
    transcript_lookup,
    typed_press,
)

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
        text = auto_steer_rule.note("g" * 9_000, ["line " * 200] * 6)
        self.assertLessEqual(len(text), auto_steer_rule.NOTE_CAP_CHARS)
        self.assertIn(MARK, text)


class AutoSteerCase(LeaseRoute):
    """A session with a saved goal, a long stretch of work and a board over a real socket."""

    def setUp(self) -> None:
        super().setUp()
        for n in range(auto_steer_rule.MIN_CALLS):
            self.session.write(f"{self.session.cwd}/src/f{n}.py")
        self.session.save(self.path)

    def board(self, **row: Any) -> Any:
        return self.serving(self.app(resume_id=SID, **row))

    def switch(self, port: int, *, on: bool = True, **extra: Any) -> Any:
        body = {"harness": "claude", "sid": SHORT, "on": on, **extra}
        status, answer = self.call(port, "POST", "/api/auto-steer", body)
        self.assertEqual(200, status)
        return answer

    def speak(self) -> tuple[str, str]:
        return auto_steer.speak(self.application, SID)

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
            self.assertEqual(("", "already-sent"), self.speak())
            _, answer = self.call(port, "GET", f"/api/auto-steer?harness=claude&sid={SHORT}")
        self.assertEqual([text], [sent["text"] for sent in answer["state"]["notes"]])
        store = auto_steer_store.Store(self.config.state_home, SID)
        self.assertEqual(0o600, stat.S_IMODE(store.path.stat().st_mode))

    def test_a_person_who_keeps_changing_the_goal_gets_three_notes_and_no_more(self) -> None:
        with self.board() as port:
            self.switch(port)
            for n in range(auto_steer_rule.MAX_NOTES):
                self.save_goal(f"Goal number {n}")
                self.assertIn(f"Goal number {n}", self.speak()[0])
            self.save_goal("One more goal")
            self.assertEqual(("", "limit"), self.speak())
            self.switch(port, on=False)
            self.switch(port)
            self.assertEqual(("", "limit"), self.speak())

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
                self.assertEqual(("", "off"), self.speak())

    def test_a_person_s_later_message_keeps_compass_quiet(self) -> None:
        with self.board() as port:
            self.switch(port)
            self.session.prompt("Actually, leave the parser alone and fix the docs instead.")
            for n in range(auto_steer_rule.MIN_CALLS):
                self.session.write(f"{self.session.cwd}/docs/f{n}.md")
            self.session.save(self.path)
            self.assertEqual(("", "later-message"), self.speak())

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
                port, "POST", "/api/auto-steer", {"harness": "claude", "sid": other, "on": True}
            )[1]
            self.assertEqual("unavailable", answer["reason"])
            self.switch(port)
            self.assertEqual(("", "off"), auto_steer.speak(self.application, other))

    def test_a_transcript_that_is_not_this_session_s_is_not_judged(self) -> None:
        with self.board() as port:
            self.switch(port)
            other = str(self.path.with_name(SHORT + SID[8:-1] + "9.jsonl"))
            with mock.patch.object(transcript_lookup, "resolve_transcript") as found:
                found.return_value = other
                self.assertEqual(("", "unavailable"), self.speak())

    def test_a_note_the_agent_stopped_waiting_for_is_not_listed_as_sent(self) -> None:
        self.assertLess(auto_steer.ANSWER_WITHIN_SEC, auto_steer_hook.ANSWER_SEC)
        with self.board() as port:
            self.switch(port)
            with mock.patch.object(auto_steer, "ANSWER_WITHIN_SEC", -1.0):
                self.assertEqual(("", "too-late"), self.speak())
            self.assertTrue(self.speak()[0])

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

    def test_the_note_route_answers_only_the_hook_s_own_token(self) -> None:
        with self.board() as port:
            self.switch(port)
            for headers in ({}, {"X-Compass-Capability": "wrong"}):
                status, _ = self.call(
                    port, "POST", "/api/auto-steer/note", {"session_id": SID}, headers
                )
                self.assertEqual(403, status)
            store = auto_steer_store.Store(self.config.state_home, SID)
            self.assertEqual([], store.read()["notes"])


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
            self.assertIn("A second goal", self.speak()[0])

    def test_the_same_words_typed_by_a_person_would_be_seen(self) -> None:
        # The control: without it, a context that publishes no messages would pass the test above.
        with self.board() as port:
            self.session.prompt(f"This is {MARK}, please also write the changelog.")
            self.session.save(self.path)
            self.assertIn(MARK, json.dumps(self.focused(port)))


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
            self.assertEqual("", self.run_hook())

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

    def test_the_agent_stops_as_usual_when_the_board_is_down(self) -> None:
        with self.board() as port:
            self.switch(port)
        self.assertEqual("", self.run_hook())
        self.assertEqual("", self.run_hook(session_id="../../etc/passwd"))


class TheTerminal(AutoSteerCase):
    def terminal(
        self, env: dict[str, str] | None = None, *, off: bool = False, session: str | None = None
    ) -> Any:
        out, err = io.StringIO(), io.StringIO()
        found = terminal_client.Dashboard(self.port, 1, 0.0, None)
        with (
            mock.patch.object(terminal_client, "ensure_dashboard", return_value=found),
            redirect_stdout(out),
            redirect_stderr(err),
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
