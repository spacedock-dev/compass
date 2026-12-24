"""`--drift`: a person reads a session against their goal from a shell, and spends only when asked.

The board here is a fake with the dashboard's routes and nothing else: it holds one `/api/data`
payload and one focused context, counts every request, and plays a reading job forward as the
fake clock passes. The drift view it serves is written to the shape layer B publishes on
`sources.work.drift_views`; `terminal_reading.adapt` is the one place that shape is read.
"""

from __future__ import annotations

import copy
import io
import json
import os
import re
import shlex
import signal
import time
import unittest
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import (
    drift_steps,
    reading_ledger,
    terminal_client,
    terminal_drift,
    terminal_intent,
    terminal_reading,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

from .support import SERVER_PATH

RECORDED_CONTEXT = (
    SERVER_PATH.parents[3]
    / "frontend"
    / "test"
    / "fixtures"
    / "client-contract"
    / "context-focused-drift.json"
)

ROOT = SERVER_PATH.parents[3]
ALLOWANCE = ROOT / "frontend" / "test" / "fixtures" / "prompt-allowance.json"
CODEX_READY = ROOT / "frontend" / "test" / "fixtures" / "terminal-codex-correction.json"

NOW = 1_800_000_000.0
KEY = "claude:abc"
PORT = 4553
PAGE = f"http://127.0.0.1:{PORT}/#n=session:compass:claude:abc"
CAPACITY = {
    "kind": "capacity-preview",
    "policy": "analyze-context-v1",
    "maximum_prompt_bytes": 524288,
    "window_tokens": 200000,
    "window_source": "documented",
    "generation_reserve_tokens": 32000,
    "cli_reserve_tokens": 8000,
    "estimated_system_tokens": 4000,
    "estimate_method": "utf8-bytes-div-3",
    "fit_verified": False,
    "policy_verified": False,
    "configuration_reason": "",
    "reason": "estimated",
    "can_lower_prompt_setting": False,
}
ROUTE = {
    "consent_token": "a" * 64,
    "disclosure": "Words to Claude. GitHub or GitLab with your gh or glab login.",
    "ci_read": "on",
    "provider": "claude",
    "model": "claude-sonnet-5-5",
    "note": "",
    "capacity": CAPACITY,
}
ASSESSMENT = {"read_at": NOW - 600, "revision_read": 3, "criteria": {}}


def a_row(**fields: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "harness": "claude",
        "sid": "abc",
        "project": "compass",
        "title": "Fix the parser",
        "annotation_goal": "Make the parser accept tabs",
        "annotation_goal_saved_at": NOW - 3600,
        "annotation_revision": 3,
        "annotation_line_1": "The tests pass",
        "annotation_line_1_source": "typed",
        "annotation_line_2": "",
        "annotation_assessment": None,
        "annotation_reading_withheld": "",
        "annotation_reading_withheld_at": None,
        "reading_eligibility": {"ok": True, "reason": None, "until": None},
    }
    row.update(fields)
    return row


def a_payload(row: dict[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "annotate": True,
        "generated": NOW,
        "sessions": [a_row() if row is None else row],
        "reading_routes": {"claude": copy.deepcopy(ROUTE)},
        "reading": {"consent": True, "reason": None},
        "reading_check": "passed",
        "reading_jobs": {},
    }
    payload.update(fields)
    return payload


def a_view(**fields: Any) -> dict[str, Any]:
    """A `drift_views` row, as the DRC-5102 analysis specifies it."""
    view: dict[str, Any] = {
        "harness": "claude",
        "sid": "abc",
        "revision": 3,
        "live_on": False,
        "unsettled": False,
        "drafted": False,
        "malformed": "",
        "pill": {"level": "medium", "source": "analysis", "so_far": True},
        "analysis": {"level": "medium", "reasons": ["departure"], "withheld": False},
        "estimate": None,
        "lines": [
            {
                "key": "goal",
                "state": "departs",
                "result": "departure",
                "why": "",
                "rests_on": "tool",
                "cites": ["fact:a", "fact:b"],
                "numbers": ["41", "41.2"],
                "clause": "Make the parser accept tabs",
                "detail": "The agent rewrote the lexer to reject tabs.",
                "partial": False,
            },
            {
                "key": "line_1",
                "state": "consistent",
                "result": "consistent",
                "why": "",
                "rests_on": "tool",
                "cites": ["fact:c"],
                "numbers": ["44"],
                "clause": "The tests pass",
                "detail": "",
                "partial": False,
            },
        ],
        "departures": ["goal"],
        "priors": [],
        "stale": None,
    }
    view.update(fields)
    return view


class FakeBoard:
    """The dashboard's drift routes, with a reading job that finishes after `job_polls` polls."""

    def __init__(
        self,
        payload: dict[str, Any] | None = None,
        view: dict[str, Any] | None = None,
        *,
        reply: tuple[int, Any] | None = None,
        job_polls: int = 2,
        finished_view: dict[str, Any] | None = None,
        correction: tuple[int, Any] | None = None,
        cancel: tuple[int, Any] = (202, {"ok": True, "cancelling": True}),
        publishes_views: bool = True,
    ) -> None:
        self.payload = a_payload() if payload is None else payload
        self.view = view
        self.reply = reply
        self.job_polls = job_polls
        self.finished_view = a_view() if finished_view is None else finished_view
        self.correction = correction or (
            200,
            {"ok": True, "parts": ["Steer back: keep tabs.", {"entry": "fact:a"}, "\nThanks."]},
        )
        self.cancel = cancel
        self.publishes_views = publishes_views
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.gets: list[str] = []
        self.model_calls = 0
        self.key = KEY
        self._polls_left: int | None = None

    def data(self) -> Any:
        self.gets.append("/api/data")
        jobs = self.payload.get("reading_jobs") or {}
        if self.key in jobs and self._polls_left is not None:
            if self._polls_left <= 0:
                self._finish()
            else:
                self._polls_left -= 1
        return copy.deepcopy(self.payload)

    def context(self, project: str, session: str) -> Any:
        self.gets.append(f"/api/project-context?project={project}&session={session}")
        work: dict[str, Any] = {}
        if self.publishes_views:
            work["drift_views"] = [] if self.view is None else [copy.deepcopy(self.view)]
        return {"sources": {"work": work}}

    def post(self, path: str, body: Mapping[str, Any]) -> tuple[int, Any]:
        self.posts.append((path, copy.deepcopy(dict(body))))
        if path == "/api/reading":
            if self.reply is not None:
                return self.reply
            return self._start(body)
        if path == "/api/reading/cancel":
            return self.cancel
        if path == "/api/correction":
            return self.correction
        return 404, None

    def readings_started(self) -> int:
        return sum(1 for path, _ in self.posts if path == "/api/reading")

    def _start(self, body: Mapping[str, Any]) -> tuple[int, Any]:
        self.model_calls += 1
        job = {
            "id": "job-1",
            "phase": "preparing",
            "phase_at": NOW,
            "started_at": NOW,
            "provider": self.key.split(":")[0],
            "cancelling": False,
            "steps": [
                {"phase": "preparing", "text": "Preparing what is sent"},
                {"phase": "waiting", "text": "Waiting for Claude Code"},
                {"phase": "checking", "text": "Checking the reply"},
            ],
        }
        self.payload["reading_jobs"] = {self.key: job}
        self._polls_left = self.job_polls
        self._adopt = body.get("adopt")
        return 202, {"ok": True, "job": job}

    def _finish(self) -> None:
        self.payload["reading_jobs"] = {}
        self._polls_left = None
        row = self.payload["sessions"][0]
        row["annotation_assessment"] = {**ASSESSMENT, "read_at": NOW + 1}
        if getattr(self, "_adopt", None):
            row["annotation_goal"] = row.get("first_prompt") or row.get("annotation_goal")
            row["annotation_goal_source"] = self._adopt
        self.view = copy.deepcopy(self.finished_view)


class Clock:
    """A fake clock that a fake sleep advances, so a long reading costs no wall time."""

    def __init__(self, at: float = NOW) -> None:
        self.at = at
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.at

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.at += seconds


def drift(  # noqa: PLR0913 - each is a seam of `terminal_drift.run`
    board: FakeBoard,
    *,
    again: bool = False,
    at_shell: bool = True,
    in_session: bool = False,
    harness: str = "claude",
    clock: Clock | None = None,
    sleep: Any = None,
    began: float | None = None,
    note: str = "",
) -> tuple[int, str, str]:
    """`in_session` is the skill's own run: named by the environment, read through a pipe."""
    out, err = io.StringIO(), io.StringIO()
    ticking = clock or Clock()
    code = terminal_drift.run(
        harness,
        "abc",
        again=again,
        at_shell=at_shell,
        in_session=in_session,
        board=board,
        port=PORT,
        out=out,
        err=err,
        clock=ticking,
        sleep=sleep or ticking.sleep,
        began=began,
        note=note,
    )
    return code, out.getvalue(), err.getvalue()


def stored(**row_fields: Any) -> FakeBoard:
    """A board holding a current stored reading of the session."""
    return FakeBoard(
        a_payload(a_row(annotation_assessment=dict(ASSESSMENT), **row_fields)), view=a_view()
    )


class AllowanceTest(unittest.TestCase):
    def test_a_person_reads_the_same_allowance_the_page_draws_for_every_preview(self) -> None:
        cases = json.loads(ALLOWANCE.read_text(encoding="utf-8"))["cases"]
        self.assertGreater(len(cases), 20)
        for case in cases:
            with self.subTest(case["name"]):
                route = {"capacity": case["capacity"]}
                self.assertEqual(case["lines"], terminal_drift.allowance_lines(route))

    def test_a_person_reads_the_managed_mcp_blocker_before_spending(self) -> None:
        cases = json.loads(ALLOWANCE.read_text(encoding="utf-8"))["cases"]
        case = next(
            case for case in cases if case["name"] == "managed MCP refuses strict configuration"
        )
        self.assertIsNotNone(terminal_drift.capacity_preview(case["capacity"]))
        self.assertIn(
            "managed-mcp.json", terminal_drift.allowance_lines({"capacity": case["capacity"]})[0]
        )

    def test_a_person_with_no_route_is_told_the_allowance_is_unknown(self) -> None:
        self.assertEqual(
            [
                (
                    "Next Analyze prompt: Allowance unknown. "
                    "This server did not provide a usable estimate."
                )
            ],
            terminal_drift.allowance_lines(None),
        )


# The page fixture has no command for editing a goal or answering a later message (#1482).
GOAL_STEP = (
    'In your own terminal, run `spacedock-compass --goal "..." --session HARNESS:ID` '
    "with the result you expect in place of the dots, then check progress again."
)
TERMINAL_ACTIONS = {
    "addLine": GOAL_STEP,
    "rewriteGoal": GOAL_STEP,
    "settleDirection": (
        "Review each later message on the session page and decide whether it changes your goal, "
        "then check progress again."
    ),
}


class APersonReadsPageWordingTest(unittest.TestCase):
    def test_a_person_reads_the_pages_press_levels_and_reason_words(self) -> None:
        expected = json.loads((ROOT / "frontend/test/fixtures/terminal-wording.json").read_text())[
            "drift"
        ]
        printed_with_a_reading = ("RECORD_CHANGED", "LATER_DIRECTION_HELD")
        for name, sentence in expected["reasons"].items():
            holder = terminal_reading if name in printed_with_a_reading else terminal_drift
            self.assertEqual(sentence, getattr(holder, name), name)
        self.assertEqual(expected["press"], terminal_drift.PRESS_LINES)
        self.assertEqual(
            expected["controls"][0] + " opens while this session runs or once it ends.",
            terminal_drift._press_line({"acquisition": "event"}, {"reason": "idle-unknown"}),
        )
        code, out, err = drift(stored())
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            f"{expected['heading']} · claude:abc · Fix the parser", out.splitlines()[0]
        )
        self.assertEqual(expected["pressEvents"], terminal_drift.PRESS_EVENTS)
        self.assertEqual(expected["levels"], terminal_reading.LEVEL_NAMES)
        self.assertEqual(expected["earlierLevel"], terminal_reading.EARLIER_LEVEL)
        self.assertEqual(expected["why"], terminal_reading.WHY_WORDS)
        self.assertEqual(expected["lean"], terminal_reading.LEAN_WORDS)
        steps = expected["nextSteps"]
        self.assertEqual(steps["steps"].keys(), terminal_reading.NEXT_STEP_WORDS.keys())
        self.assertEqual(steps["steps"] | TERMINAL_ACTIONS, terminal_reading.NEXT_STEP_WORDS)
        self.assertEqual(steps["board"], drift_steps.STEPS)
        for action in steps["panel"].values():
            self.assertNotRegex(
                action["sentence"], r"this page|the page|below|in Settings(?! on the board)"
            )
        self.assertEqual(
            steps["panel"],
            {
                name: drift_steps.panel_step(name, press=True, paused=True)
                for name in drift_steps.STEPS
            },
        )
        self.assertEqual(steps["absence"], drift_steps.ABSENCE)
        self.assertEqual(steps["line"], drift_steps.LINE)
        self.assertEqual(steps["withheld"], drift_steps.WITHHELD)
        self.assertEqual(steps["withheldPaused"], drift_steps.WITHHELD_PAUSED)
        self.assertEqual(steps["level"], drift_steps.LEVEL)
        self.assertEqual(steps["fallback"], drift_steps.withheld("", paused=False))
        self.assertEqual(expected["clause"], terminal_reading.CLAUSE_UNRETAINED)
        self.assertEqual(expected["unverifiable"], terminal_reading.UNVERIFIABLE)


class ALeanUnderItsLineTest(unittest.TestCase):
    """`--drift` prints a lean on the "Can't tell" line it qualifies, in the page's words and the
    page's order (the line, its lean, its reason, its next step), and never as a level (owner
    ruling, 2026-12-01)."""

    def out(self, *leans: tuple[str, str], why: str = "") -> list[str]:
        view = a_view(departures=[], analysis={"level": "not_enough", "withheld": True})
        view["lines"] = [
            {**view["lines"][0], "key": key, "state": "cant-tell", "why": why, "lean": lean}
            for key, lean in leans
        ]
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        code, out, err = drift(board)
        self.assertEqual((0, ""), (code, err))
        return out.splitlines()

    def test_each_line_says_its_own_lean_before_its_reason_and_next_step(self) -> None:
        why = next(iter(terminal_reading.WHY_WORDS))
        lines = self.out(("goal", "consistent"), ("line_1", "departure"), ("line_2", ""), why=why)
        for label, words in (
            ("- Can't tell · Goal", "Leaning: in line with your goal · low confidence"),
            ("- Can't tell · Line 1", "Leaning: away from your goal · low confidence"),
        ):
            with self.subTest(label=label):
                line = next(line for line in lines if line.startswith(label))
                reason, step = terminal_reading.WHY_WORDS[why], "Next step: "
                self.assertLess(line.index(words), line.index(reason))
                self.assertLess(line.index(reason), line.index(step))
        second = next(line for line in lines if line.startswith("- Can't tell · Line 2"))
        self.assertNotIn("Leaning", second)
        self.assertFalse(any(line.lstrip().startswith("Leaning") for line in lines))

    def test_a_lean_changes_nothing_else_the_terminal_prints(self) -> None:
        for lean, words in terminal_reading.LEAN_WORDS.items():
            with self.subTest(lean=lean):
                leaning = self.out(("goal", lean))
                self.assertEqual(1, sum(words in line for line in leaning))
                self.assertEqual(
                    self.out(("goal", "")), [line.replace(f"{words}. ", "") for line in leaning]
                )


class ANextStepUnderEveryReasonTest(unittest.TestCase):
    """Each reason the terminal shows says its one plain next step, in the page's words with no control
    to press (the owner's 2026-12-01 ruling): `nextStep.ts` is the page's owner, held by the wording
    fixture, and a reason the page can say has one here."""

    @staticmethod
    def words() -> dict[str, Any]:
        path = ROOT / "frontend/test/fixtures/terminal-wording.json"
        words: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))["drift"]["nextSteps"]
        words["steps"].update(TERMINAL_ACTIONS)
        return words

    def step(self, name: str) -> str:
        step: str = self.words()["steps"][name]
        return step

    def test_a_person_whose_line_cannot_be_told_reads_the_step_for_its_reason(self) -> None:
        for why, name in self.words()["line"].items():
            with self.subTest(why=why):
                view = a_view(departures=[], analysis={"level": "not_enough", "withheld": True})
                view["check_step"] = "runCheckLine"
                view["lines"][0].update(state="cant-tell", why=why)
                board = FakeBoard(
                    a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view
                )
                _code, out, _err = drift(board)
                (said,) = [line for line in out.splitlines() if line.startswith("- Can't tell")]
                self.assertTrue(said.endswith(f" Next step: {self.step(name)}"), said)

    def test_a_person_under_a_harness_that_records_no_checks_reads_that_nothing_helps(self) -> None:
        view = a_view(departures=[], analysis={"level": "not_enough", "withheld": True})
        view["lines"][0].update(state="cant-tell", why="", limit="route")
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        _code, out, _err = drift(board)
        (said,) = [line for line in out.splitlines() if line.startswith("- Can't tell")]
        self.assertIn("Nothing on this page changes it", said)
        self.assertIn("gives Compass no checks to read", said)

    def test_a_reader_gets_advice_for_the_checks_compass_saw(self) -> None:
        for token in ("runCheckLine", "checkAgain", "raisePrompt", "excerptGoal"):
            with self.subTest(token=token):
                view = a_view(departures=[], check_step=token)
                view["lines"][0].update(state="cant-tell", why="")
                board = FakeBoard(
                    a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view
                )
                self.assertIn(self.step(token), drift(board)[1])

    def test_a_reader_without_a_known_check_can_name_a_recorded_result(self) -> None:
        view = a_view(
            departures=[],
            check_step="nameResult",
            analysis={"level": "not_enough", "withheld": True},
        )
        view["lines"][0].update(state="cant-tell", why="")
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        _code, out, _err = drift(board)
        (said,) = [line for line in out.splitlines() if line.startswith("- Can't tell")]
        self.assertTrue(said.endswith(f" Next step: {self.step('nameResult')}"), said)

    def test_a_reader_with_a_vague_goal_can_save_a_clear_outcome_from_their_terminal(self) -> None:
        for harness, skill in (("claude", False), ("claude", True), ("codex", True)):
            with self.subTest(harness=harness, skill=skill):
                board = stored(harness=harness)
                board.view = a_view(harness=harness, departures=[])
                board.view["lines"][0].update(
                    state="cant-tell", result="goal too vague to analyze against"
                )
                code, out, err = drift(board, harness=harness, in_session=skill, at_shell=not skill)
                self.assertEqual((0, ""), (code, err))
                self.assertIn('spacedock-compass --goal "..." --session HARNESS:ID', out)
                self.assertIn("your own terminal", out)
                self.assertNotIn("Add a line", out)

    def test_a_reader_rewriting_a_vague_goal_resumes_an_ended_session_first(self) -> None:
        retry = reading_ledger.press_eligibility(
            {"harness": "claude", "ended_at": NOW - 100},
            [{"at": NOW, "goal_source": "typed"}],
            now=NOW,
            settle_sec=5,
        )
        self.assertEqual("revision-after-end", retry["reason"])
        for harness, skill in (("claude", False), ("claude", True), ("codex", True)):
            for end, reason, resume in (
                (NOW - 100, None, True),
                (NOW - 1, "settling", True),
                (None, retry["reason"], True),
                (None, "turn-stop", False),
                (0, None, False),
            ):
                with self.subTest(harness=harness, skill=skill, end=end, reason=reason):
                    board = stored(
                        harness=harness,
                        ended_at=end,
                        reading_eligibility={"ok": reason is None, "reason": reason},
                    )
                    board.view = a_view(harness=harness, departures=[])
                    board.view["lines"][0].update(
                        state="cant-tell", result="goal too vague to analyze against"
                    )
                    code, out, err = drift(
                        board, harness=harness, in_session=skill, at_shell=not skill
                    )
                    self.assertEqual((0, ""), (code, err))
                    expected = (
                        GOAL_STEP.split(", then", maxsplit=1)[0]
                        + ". Resume work in this session before you check progress again."
                        if resume
                        else GOAL_STEP
                    )
                    self.assertEqual(expected, out.split("Next step: ")[-1].splitlines()[0])
                    self.assertEqual([], board.posts)

    def test_a_reader_reviews_a_later_message_on_the_session_page_before_checking_again(
        self,
    ) -> None:
        for harness, skill in (("claude", False), ("claude", True), ("codex", True)):
            with self.subTest(harness=harness, skill=skill):
                board = stored(harness=harness)
                board.view = a_view(
                    harness=harness, departures=[], unsettled=True, unsettled_count=1
                )
                board.view["lines"][0].update(state="cant-tell", why="baseline-open")
                code, out, err = drift(board, harness=harness, in_session=skill, at_shell=not skill)
                self.assertEqual((0, ""), (code, err))
                self.assertIn("Review each later message on the session page", out)
                self.assertNotIn("Settle the direction", out)
                self.assertIn("Review that message on the session page.", out)

    def test_a_reader_can_check_again_when_the_direction_disappears(self) -> None:
        board = stored()
        board.view = a_view(
            pill=None,
            analysis={"level": "not_enough", "reasons": ["later-direction"], "withheld": False},
        )
        _code, out, _err = drift(board)
        (said,) = [
            line for line in out.splitlines() if terminal_reading.LATER_DIRECTION_HELD in line
        ]
        self.assertIn(f"Next step: {self.step('directionUnavailable')}", said)

    def test_a_person_whose_check_was_withheld_reads_the_step_for_its_reason(self) -> None:
        for token, name in self.words()["withheld"].items():
            with self.subTest(token=token):
                board = FakeBoard()
                original = board._finish

                def withheld(
                    board: FakeBoard = board, original: Any = original, token: str = token
                ) -> None:
                    original()
                    row = board.payload["sessions"][0]
                    row["annotation_assessment"] = None
                    row["annotation_reading_withheld"] = "The check was withheld."
                    row["annotation_reading_withheld_reason"] = token
                    row["annotation_reading_withheld_at"] = NOW + 5

                board._finish = withheld  # type: ignore[method-assign]
                code, _out, err = drift(board)
                self.assertEqual(1, code)
                self.assertEqual(
                    f"The check was withheld. Next step: {self.step(name)}",
                    err.strip().splitlines()[-1],
                )

    def test_a_person_whose_long_check_stopped_while_ai_use_was_paused_reads_to_resume(
        self,
    ) -> None:
        for token in ("long-permission-changed", "claude-failed", "a-reason-never-heard-of"):
            with self.subTest(token=token):
                board = FakeBoard()
                original = board._finish

                def withheld(
                    board: FakeBoard = board, original: Any = original, token: str = token
                ) -> None:
                    original()
                    board.payload["reading"] = {**board.payload["reading"], "off": True}
                    row = board.payload["sessions"][0]
                    row["annotation_assessment"] = None
                    row["annotation_reading_withheld"] = "The check was withheld."
                    row["annotation_reading_withheld_reason"] = token
                    row["annotation_reading_withheld_at"] = NOW + 5

                board._finish = withheld  # type: ignore[method-assign]
                _code, _out, err = drift(board)
                self.assertEqual(
                    f"The check was withheld. Next step: {self.step('resumeAi')}",
                    err.strip().splitlines()[-1],
                )

    def test_a_person_whose_check_was_withheld_for_a_reason_unknown_reads_to_try_again(
        self,
    ) -> None:
        fallback = self.step(self.words()["fallback"])
        for reason in ("", "a-reason-this-build-never-heard-of"):
            with self.subTest(reason=reason):
                board = FakeBoard()
                original = board._finish

                def withheld(
                    board: FakeBoard = board, original: Any = original, reason: str = reason
                ) -> None:
                    original()
                    row = board.payload["sessions"][0]
                    row["annotation_assessment"] = None
                    row["annotation_reading_withheld"] = "The check was withheld."
                    row["annotation_reading_withheld_reason"] = reason
                    row["annotation_reading_withheld_at"] = NOW + 5

                board._finish = withheld  # type: ignore[method-assign]
                _code, _out, err = drift(board)
                self.assertEqual(
                    f"The check was withheld. Next step: {fallback}",
                    err.strip().splitlines()[-1],
                )


class NativeSessionIdTest(unittest.TestCase):
    """Claude Code gives the command its full session UUID; the board keys the row by its first
    eight characters and carries the full id as `resume_id` (measured on a real board,
    2026-11-06), so the skill's own run must find its row by the same rule `--sessions` uses."""

    FULL = "734243e7-d73d-47ec-b97b-0e3bb1a02f09"

    def board(self) -> FakeBoard:
        row = a_row(sid="734243e7", resume_id=self.FULL, annotation_assessment=dict(ASSESSMENT))
        return FakeBoard(a_payload(row), view=a_view(sid="734243e7"))

    def run_with(self, board: FakeBoard, sid: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        ticking = Clock()
        code = terminal_drift.run(
            "claude",
            sid,
            again=False,
            at_shell=False,
            in_session=True,
            board=board,
            port=PORT,
            out=out,
            err=err,
            clock=ticking,
            sleep=ticking.sleep,
            began=None,
            note="",
        )
        return code, out.getvalue(), err.getvalue()

    def test_a_person_in_a_session_reads_the_reading_the_board_keeps_under_the_short_id(
        self,
    ) -> None:
        code, out, err = self.run_with(self.board(), self.FULL)

        self.assertEqual(0, code, err)
        self.assertIn(terminal_reading.PROVENANCE, out)
        self.assertNotIn("on the board, so nothing was read", err)
        self.assertIn("claude:734243e7", out)

    def test_a_person_naming_the_short_id_still_reads_the_same_session(self) -> None:
        code, out, err = self.run_with(self.board(), "734243e7")

        self.assertEqual(0, code, err)
        self.assertIn(terminal_reading.PROVENANCE, out)

    def test_another_session_sharing_the_prefix_is_not_read_as_this_one(self) -> None:
        other = "734243e7-0000-4000-8000-000000000000"
        code, _, err = self.run_with(self.board(), other)

        self.assertEqual(1, code)
        self.assertIn("on the board, so nothing was read", err)


class OutcomeLineSourceTest(unittest.TestCase):
    def test_a_person_reads_the_entry_and_reason_an_outcome_line_rests_on(self) -> None:
        """The page draws an outcome line with the entry it cites and the model's reason (measured on
        a real reading, 2026-11-06: "Not reached at this stop", entry [2], and the reason)."""
        line = {
            "key": "goal",
            "state": "not-reached",
            "result": "not reached at this stop",
            "why": "",
            "numbers": ["2"],
            "clause": "Create hello.py",
            "detail": "hello.py was written, but the python3 run never happened.",
        }
        board = FakeBoard(
            a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=a_view(lines=[line])
        )

        code, out, err = drift(board)

        self.assertEqual(0, code, err)
        outcome = next(text for text in out.splitlines() if "Create hello.py" in text)
        self.assertIn("#2", outcome)
        self.assertIn("hello.py was written, but the python3 run never happened.", outcome)

    def test_a_person_reads_no_model_reason_under_a_consistent_line_as_on_the_page(self) -> None:
        line = {
            "key": "goal",
            "state": "consistent",
            "result": "consistent",
            "why": "",
            "numbers": ["7"],
            "clause": "Ship the parser",
            "detail": "A model-written reason the page does not draw for this state.",
        }
        board = FakeBoard(
            a_payload(a_row(annotation_assessment=dict(ASSESSMENT))),
            view=a_view(lines=[line], departures=[]),
        )

        code, out, err = drift(board)

        self.assertEqual(0, code, err)
        outcome = next(text for text in out.splitlines() if "Ship the parser" in text)
        self.assertIn("#7", outcome)
        self.assertNotIn("model-written reason", out)


class FreeReadTest(unittest.TestCase):
    def test_a_person_with_a_current_reading_reads_it_and_spends_nothing(self) -> None:
        board = stored()
        code, out, _err = drift(board)
        self.assertEqual(0, code)
        self.assertEqual(0, board.readings_started())
        self.assertIn("Level: Slightly off course", out)
        self.assertNotIn("Next Analyze prompt", out)
        read_clock = time.strftime("%H:%M", time.localtime(NOW - 600))
        self.assertIn(f"Read at {read_clock}, 10m ago", out)

    def test_a_person_who_runs_it_twice_with_nothing_new_spends_only_the_first_time(self) -> None:
        board = FakeBoard()
        first, _out, _err = drift(board)
        self.assertEqual(0, first)
        self.assertEqual(1, board.model_calls)
        second, out, _err = drift(board)
        self.assertEqual(0, second)
        self.assertEqual(1, board.model_calls)
        self.assertEqual(1, board.readings_started())
        self.assertIn("Level: Slightly off course", out)

    def test_a_person_who_asks_again_spends_even_over_a_current_reading(self) -> None:
        board = stored()
        code, _out, _err = drift(board, again=True)
        self.assertEqual(0, code)
        self.assertEqual(1, board.model_calls)

    def test_a_person_reads_the_goal_with_where_it_came_from(self) -> None:
        clock = time.strftime("%H:%M", time.localtime(NOW - 3600))
        _code, out, _err = drift(stored())
        self.assertIn(f"Goal (You typed this · saved at {clock}): Make the parser accept tabs", out)

    def test_a_person_reads_each_outcome_line_with_its_state_and_source(self) -> None:
        _code, out, _err = drift(stored())
        self.assertIn("- Departs · Goal: Make the parser accept tabs", out)
        self.assertIn("- Consistent · Line 1 (typed): The tests pass", out)

    def test_a_person_reads_each_departure_with_their_words_entries_and_reason(self) -> None:
        _code, out, _err = drift(stored())
        self.assertIn(
            '- Goal: "Make the parser accept tabs" · entries #41, #41.2 · '
            "The agent rewrote the lexer to reject tabs.",
            out,
        )

    def test_a_person_reads_that_the_reading_is_a_model_s_and_is_data(self) -> None:
        _code, out, _err = drift(stored())
        self.assertIn(terminal_reading.PROVENANCE, out)
        self.assertLess(out.index(terminal_reading.PROVENANCE), out.index("Level:"))

    def test_a_person_reads_a_departure_demoted_by_a_later_message_as_not_verifiable(self) -> None:
        view = a_view(departures=[], analysis={"level": "not_enough", "withheld": True}, pill=None)
        view["lines"][0].update(state="cant-tell", why="baseline-open")
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        _code, out, _err = drift(board)
        self.assertIn(
            "- Can't tell · Goal: Make the parser accept tabs — You have given a later direction "
            "that is still unsettled",
            out,
        )
        self.assertNotIn("Level:", out)
        self.assertNotIn("Departures:", out)

    def test_a_person_whose_reading_found_not_enough_reads_no_level_as_the_page_draws_none(
        self,
    ) -> None:
        # The page draws no level for a stored reading held at not_enough: no bar stands in for
        # the verdict sentence, so the terminal prints none either.
        view = a_view(departures=[], pill=None)
        view["analysis"] = {
            "level": "not_enough",
            "reasons": ["later-direction"],
            "withheld": False,
        }
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        _code, out, _err = drift(board)
        self.assertNotIn("Level:", out)
        self.assertNotIn("Too early to tell", out)

    def test_a_person_whose_in_progress_outcome_was_not_reached_reads_too_early(self) -> None:
        view = a_view(
            departures=[],
            pill=None,
            so_far=True,
            analysis={"level": "not_enough", "reasons": ["outcome-not-reached"], "withheld": False},
        )
        view["lines"][0].update(state="not-reached")
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        code, out, err = drift(board)
        self.assertEqual((0, ""), (code, err))
        self.assertIn("Level: Too early to tell", out.splitlines())

    def test_only_an_unwithheld_current_in_progress_reading_can_say_too_early(self) -> None:
        for changes in (
            {"stale": {"kind": "work", "before": None}},
            {"so_far": False},
            {"unsettled": True, "unsettled_count": 1},
            {
                "analysis": {
                    "level": "not_enough",
                    "reasons": ["outcome-not-reached"],
                    "withheld": True,
                }
            },
        ):
            with self.subTest(changes=changes):
                fields: dict[str, Any] = {
                    "departures": [],
                    "pill": None,
                    "so_far": True,
                    "analysis": {
                        "level": "not_enough",
                        "reasons": ["outcome-not-reached"],
                        "withheld": False,
                    },
                }
                view = a_view(**(fields | changes))
                view["lines"][0].update(state="not-reached")
                board = FakeBoard(
                    a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view
                )
                code, out, err = drift(board)
                self.assertEqual((0, ""), (code, err))
                self.assertNotIn("Too early to tell", out)
                if changes.get("stale"):
                    self.assertNotIn(terminal_reading.SO_FAR_LINE, out)
                if changes.get("unsettled"):
                    self.assertIn("1 message you sent after your goal was left unsettled", out)

    def test_the_recorded_completed_reading_stays_current_over_its_own_final_answer(self) -> None:
        # The final answer ended the turn the check read, so it is no work after the check.
        fixtures = ROOT / "frontend/test/fixtures/client-contract"

        def recorded(prefix: str) -> dict[str, Any]:
            body: dict[str, Any] = json.loads(
                (fixtures / f"{prefix}-focused-drift-completed.json").read_text(encoding="utf-8")
            )["response"]["body"]
            return body

        payload = recorded("data")
        view = recorded("context")["sources"]["work"]["drift_views"][0]
        board = FakeBoard(payload, view=view)
        clock = Clock(payload["generated"])
        out, err = io.StringIO(), io.StringIO()
        code = terminal_drift.run(
            view["harness"],
            view["sid"],
            again=False,
            at_shell=True,
            in_session=False,
            board=board,
            port=PORT,
            out=out,
            err=err,
            clock=clock,
            sleep=clock.sleep,
        )
        self.assertEqual((0, ""), (code, err.getvalue()))
        lines = out.getvalue().splitlines()
        words = json.loads((fixtures.parent / "terminal-wording.json").read_text(encoding="utf-8"))[
            "drift"
        ]
        self.assertEqual(
            ["Level: " + terminal_reading.LEVEL_NAMES["medium"]],
            [
                line
                for line in lines
                if line == words["outOfDate"] or line.startswith(("Level:", "Earlier level:"))
            ],
        )

    def test_a_person_over_a_drafted_goal_reads_no_level_as_the_page_draws_none(self) -> None:
        board = FakeBoard(
            a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=a_view(drafted=True)
        )
        _code, out, _err = drift(board)
        self.assertNotIn("Level:", out)

    def test_a_person_whose_agent_claimed_nothing_reads_no_claims_row(self) -> None:
        # Measured on a real session: the claims row arrives unverifiable with no clause, and the
        # page draws no row for it (`claimsDrawn`).
        view = a_view()
        view["lines"].append(
            {
                "key": "claims",
                "state": "cant-tell",
                "result": "not verifiable from available evidence",
                "why": "",
                "clause": "",
                "detail": "",
                "numbers": [],
            }
        )
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        _code, out, _err = drift(board)
        self.assertNotIn("What the agent claimed", out)
        self.assertIn("- Consistent · Line 1 (typed): The tests pass", out)

    def test_a_person_reads_a_claim_the_record_does_not_show_without_an_empty_clause(
        self,
    ) -> None:
        view = a_view()
        view["lines"].append(
            {
                "key": "claims",
                "state": "unshown",
                "result": "not shown by the record",
                "why": "",
                "clause": "",
                "detail": "",
                "numbers": [],
            }
        )
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        _code, out, _err = drift(board)
        self.assertIn("\n- Not shown · What the agent claimed\n", out)

    def test_a_person_whose_words_were_not_retained_reads_that_instead_of_a_blank(self) -> None:
        view = a_view()
        view["lines"][1]["clause"] = ""
        view["lines"][0]["clause"] = ""
        board = FakeBoard(a_payload(a_row(annotation_assessment=dict(ASSESSMENT))), view=view)
        _code, out, _err = drift(board)
        unretained = "the words of the revision this reading read are not retained"
        self.assertIn(f"- Consistent · Line 1 (typed): {unretained}", out)
        self.assertIn(f"- Goal: {unretained} · entries #41, #41.2", out)
        self.assertNotRegex(out, r"(?m)^- .*: *$")

    def test_a_person_reads_how_many_later_messages_were_left_unsettled(self) -> None:
        board = stored()
        board.view = a_view(unsettled=True, unsettled_count=2)
        _code, out, _err = drift(board)
        self.assertIn(
            "2 messages you sent after your goal were left unsettled, so a departure they could "
            "change reads as not verifiable. Review those messages on the session page.",
            out,
        )

    def test_a_person_reads_earlier_departures_still_in_view(self) -> None:
        board = stored()
        board.view = a_view(
            priors=[
                {
                    "key": "line_1",
                    "read_at": NOW - 7200,
                    "answer": "said",
                    "cites": ["fact:z"],
                    "numbers": ["12"],
                    "clause": "The tests pass",
                    "detail": "A test was skipped.",
                }
            ]
        )
        _code, out, _err = drift(board)
        clock = time.strftime("%H:%M", time.localtime(NOW - 7200))
        self.assertIn("Earlier departures:", out)
        self.assertIn(
            f'- Line 1: "The tests pass" · read at {clock} · entries #12 · A test was skipped.', out
        )

    def test_a_person_reads_why_a_reading_is_stale_and_how_to_check_again(self) -> None:
        board = stored()
        board.view = a_view(stale={"kind": "work", "before": NOW - 300})
        _code, out, _err = drift(board)
        clock = time.strftime("%H:%M", time.localtime(NOW - 300))
        self.assertIn(f"Read before your message at {clock}. New work since this analysis.", out)
        self.assertIn("--drift again", out)

    def test_a_person_told_how_to_ask_over_a_stale_reading_is_told_that_it_spends(self) -> None:
        for at_shell in (True, False):
            with self.subTest(at_shell=at_shell):
                board = stored()
                board.view = a_view(stale={"kind": "work", "before": NOW - 300})
                _code, out, _err = drift(board, at_shell=at_shell)
                asked = [line for line in out.splitlines() if "drift again" in line]
                self.assertTrue(asked)
                for line in asked:
                    self.assertIn("spends", line)
                    self.assertNotIn("check again", line)

    def test_a_person_over_an_out_of_date_reading_reads_no_level_at_all(self) -> None:
        # The page draws no level over a stale reading, so the terminal prints none either, under
        # any label, even from a dashboard old enough to still publish the pill.
        for kind in ("work", "intent"):
            for pill in (None, {"level": "medium", "source": "analysis", "so_far": False}):
                with self.subTest(kind=kind, pill=pill):
                    board = stored()
                    board.view = a_view(stale={"kind": kind, "before": None}, pill=pill)
                    _code, out, _err = drift(board)
                    self.assertIn("Out of date", out.splitlines())
                    self.assertNotIn("Level:", out)
                    self.assertNotIn("Earlier level", out)

    def test_a_person_over_a_check_new_work_made_out_of_date_reads_its_earlier_level(
        self,
    ) -> None:
        board = stored()
        board.view = a_view(
            stale={"kind": "work", "before": None},
            pill=None,
            earlier_level={"level": "medium", "read_at": NOW - 600},
        )
        _code, out, _err = drift(board)
        lines = out.splitlines()
        clock = time.strftime("%H:%M", time.localtime(NOW - 600))
        under = lines[lines.index("Out of date") + 1]
        self.assertEqual(f"Earlier level: Slightly off course (read {clock})", under)
        self.assertNotIn("Level:", out)

    def test_a_person_reads_the_day_an_earlier_level_was_read_when_it_was_not_today(
        self,
    ) -> None:
        # The page's `datedClock` rule: an old reading never reads as today's.
        board = stored()
        read_at = NOW - 3 * 86400
        board.view = a_view(
            stale={"kind": "work", "before": None},
            pill=None,
            earlier_level={"level": "medium", "read_at": read_at},
        )
        _code, out, _err = drift(board)
        lines = out.splitlines()
        dated = time.strftime("%Y-%m-%d %H:%M", time.localtime(read_at))
        under = lines[lines.index("Out of date") + 1]
        self.assertEqual(f"Earlier level: Slightly off course (read {dated})", under)

    def test_a_person_reads_no_earlier_level_unless_only_new_work_made_the_check_out_of_date(
        self,
    ) -> None:
        # The server publishes it behind the same gates; the terminal still prints it only under a
        # work-only Out of date, for a level the page has a word for, on a harness that gets one.
        earlier = {"level": "high", "read_at": NOW - 600}
        for harness, stale, published in (
            ("claude", {"kind": "intent", "before": None}, earlier),
            ("claude", {"kind": "withdrawn", "before": None}, earlier),
            ("claude", None, earlier),
            ("claude", {"kind": "work", "before": None}, {"level": "not_enough", "read_at": 1.0}),
            ("claude", {"kind": "work", "before": None}, {"level": "high", "read_at": None}),
            ("codex", {"kind": "work", "before": None}, earlier),
        ):
            with self.subTest(harness=harness, stale=stale, published=published):
                row = a_row(harness=harness, annotation_assessment=dict(ASSESSMENT))
                board = FakeBoard(
                    a_payload(row),
                    view=a_view(harness=harness, stale=stale, pill=None, earlier_level=published),
                )
                _code, out, _err = drift(board, harness=harness)
                self.assertNotIn("Earlier level", out)

    def test_a_person_whose_latest_check_was_withheld_reads_no_level(self) -> None:
        board = stored()
        board.view = a_view(pill=None, latest_check_withheld=True)
        _code, out, _err = drift(board)
        self.assertNotIn("Level:", out)
        view = a_view(
            departures=[],
            pill=None,
            so_far=True,
            latest_check_withheld=True,
            analysis={"level": "not_enough", "reasons": ["outcome-not-reached"], "withheld": False},
        )
        self.assertIsNone(terminal_reading.adapt(view).level)

    def test_a_person_whose_record_changed_reads_no_level(self) -> None:
        board = stored()
        board.view = a_view(
            pill=None,
            analysis={"level": "not_enough", "reasons": ["record-changed"], "withheld": False},
        )
        _code, out, _err = drift(board)
        self.assertNotIn("Level:", out)
        (said,) = [line for line in out.splitlines() if "has changed since" in line]
        self.assertTrue(said.startswith(terminal_reading.RECORD_CHANGED), said)
        self.assertIn("--drift again", said)

    def test_a_person_whose_aged_out_direction_holds_the_level_reads_why(self) -> None:
        board = stored()
        board.view = a_view(
            pill=None,
            analysis={"level": "not_enough", "reasons": ["later-direction"], "withheld": False},
        )
        _code, out, _err = drift(board)
        self.assertNotIn("Level:", out)
        self.assertIn(terminal_reading.LATER_DIRECTION_HELD, out)
        # Over a direction the view can still list, the unsettled line says it instead.
        board.view = a_view(
            pill=None,
            unsettled=True,
            unsettled_count=1,
            analysis={"level": "not_enough", "reasons": ["later-direction"], "withheld": False},
        )
        _code, out, _err = drift(board)
        self.assertNotIn(terminal_reading.LATER_DIRECTION_HELD, out)

    def test_a_person_whose_words_changed_reads_that_their_intent_changed(self) -> None:
        board = stored()
        board.view = a_view(stale={"kind": "intent", "before": None})
        _code, out, _err = drift(board)
        self.assertIn("Your intent changed after this analysis.", out)

    def test_a_person_in_a_shell_reads_the_correction_to_copy(self) -> None:
        board = stored()
        _code, out, _err = drift(board, at_shell=True)
        self.assertIn("Correction to copy:", out)
        self.assertIn("Steer back: keep tabs.\nThanks.", out)
        self.assertIn(("/api/correction"), [path for path, _ in board.posts])

    def test_a_person_in_a_session_reads_only_that_a_correction_is_ready(self) -> None:
        board = stored()
        _code, out, _err = drift(board, at_shell=False)
        self.assertNotIn("Steer back: keep tabs.", out)
        self.assertIn(
            "A correction is ready to copy on the session page. `spacedock-compass --drift "
            "--session claude:abc` prints it only when you run it in your own terminal.",
            out,
        )

    def test_a_person_with_no_departure_is_shown_no_correction(self) -> None:
        board = stored()
        board.view = a_view(departures=[])
        _code, out, _err = drift(board)
        self.assertNotIn("orrection", out)
        self.assertNotIn("/api/correction", [path for path, _ in board.posts])

    def test_a_person_whose_correction_is_too_long_reads_why(self) -> None:
        board = stored()
        board.correction = (200, {"ok": False, "reason": "too-long", "why": "Too long to send."})
        code, out, _err = drift(board)
        self.assertEqual(0, code)
        self.assertIn("Too long to send.", out)

    def test_a_person_reads_the_session_page_last(self) -> None:
        _code, out, _err = drift(stored())
        self.assertEqual(f"Session page: {PAGE}", out.rstrip("\n").splitlines()[-1])

    def test_a_person_is_never_steered_by_control_characters_in_a_reason(self) -> None:
        board = stored()
        view = a_view()
        view["lines"][0]["detail"] = "evil\x1b]52;c;cGF5bG9hZA==\x07 text\nsecond line"
        board.view = view
        _code, out, _err = drift(board)
        self.assertNotIn("\x1b", out)
        self.assertIn("evil text second line", out)

    def test_a_person_reads_a_reading_this_build_cannot_read_as_one_sentence(self) -> None:
        board = stored()
        board.view = a_view(malformed="unknown-key")
        code, _out, err = drift(board)
        self.assertEqual(1, code)
        self.assertEqual(1, len(err.strip().splitlines()))
        self.assertIn(PAGE, err)


class SpendTest(unittest.TestCase):
    def test_a_person_whose_reading_finishes_but_whose_view_cannot_be_built_is_told_so(
        self,
    ) -> None:
        failure = f"Compass couldn't show the progress check. Open the session page. Once it loads, look for the last saved check before trying again. {PAGE}"
        for reason, sentence in (
            ("derivation-failed", failure),
            ("unknown", failure),
            (
                "identity-not-unique",
                "Compass couldn't tell which session you meant. Open the board and choose the session.",
            ),
        ):
            with self.subTest(reason=reason):
                board = FakeBoard(
                    view=a_view(),
                    job_polls=0,
                    finished_view={
                        "harness": "claude",
                        "sid": "abc",
                        "state": "unavailable",
                        "reason": reason,
                    },
                )
                code, out, err = drift(board)
                self.assertEqual(sentence + "\n", err)
                self.assertEqual(1, code)
                self.assertNotIn("Progress check ·", out)
                self.assertNotIn("Outcome lines:", out)
                self.assertNotIn("written by a model", out)
                self.assertEqual(1, board.readings_started())

    def test_a_reader_sees_the_safe_disclosure_before_the_post_and_notice_after(self) -> None:
        board = FakeBoard()
        route = board.payload["reading_routes"]["claude"]
        route["disclosure"] = (
            "\x1b[31mWords to Claude.\nGitHub or GitLab with your gh or glab login."
        )

        class Display(io.StringIO):
            visible = ""

            def flush(self) -> None:
                super().flush()
                self.visible = self.getvalue()

        out = Display()
        post = board.post

        def check(path: str, body: Mapping[str, Any]) -> tuple[int, Any]:
            if path != "/api/reading":
                return post(path, body)
            self.assertIn(
                "Words to Claude. GitHub or GitLab with your gh or glab login.", out.visible
            )
            self.assertNotIn("\x1b", out.visible)
            self.assertNotIn("Notice:", out.visible)
            status, answer = post(path, body)
            answer["notice"] = {"provider": "claude", "destination": "gateway"}
            return status, answer

        with mock.patch.object(board, "post", check):
            clock = Clock()
            terminal_drift.run(
                "claude",
                "abc",
                again=False,
                at_shell=True,
                in_session=False,
                board=board,
                port=PORT,
                out=out,
                err=io.StringIO(),
                clock=clock,
                sleep=clock.sleep,
                began=None,
                note="",
            )
        self.assertIn("Notice:", out.getvalue())

    def test_a_reader_with_an_incomplete_route_can_read_for_free_but_cannot_spend(self) -> None:
        for key, value in (
            ("consent_token", None),
            ("consent_token", "Z" * 64),
            ("consent_token", 1),
            ("consent_token", "A" * 64),
            ("consent_token", "a" * 63),
            ("consent_token", "a" * 65),
            ("consent_token", "a" * 64 + "\n"),
            ("disclosure", ""),
            ("ci_read", "unknown"),
        ):
            with self.subTest(key=key):
                board = stored()
                route = board.payload["reading_routes"]["claude"]
                route["ci_read"] = "off"
                if value is None:
                    del route[key]
                else:
                    route[key] = value
                self.assertEqual(0, drift(board)[0])
                code, _, err = drift(board, again=True)
                self.assertEqual(1, code)
                self.assertIn("Update", err)
                self.assertEqual(0, board.readings_started())

    def test_a_reader_reviews_changed_settings_on_the_session_page_without_another_post(
        self,
    ) -> None:
        board = FakeBoard(reply=(409, {"reason": "send-settings-changed", "route": ROUTE}))
        code, _, err = drift(board, in_session=True, at_shell=False)
        self.assertEqual(1, code)
        self.assertIn("No check started", err)
        self.assertIn("What is sent", err)
        self.assertIn(PAGE, err)
        self.assertEqual(1, board.readings_started())

    def test_a_reader_can_find_the_last_check_before_a_press_or_after_joining_one(self) -> None:
        view = {
            "harness": "claude",
            "sid": "abc",
            "state": "unavailable",
            "reason": "derivation-failed",
        }
        for join in (False, True):
            with self.subTest(join=join):
                board = FakeBoard(view=view, finished_view=view, job_polls=1)
                if join:
                    board._start({})
                code, _, err = drift(board)
                self.assertEqual(1, code)
                self.assertEqual(
                    f"Compass couldn't show the progress check. Open the session page. Once it loads, look for the last saved check before trying again. {PAGE}\n",
                    err,
                )
                self.assertEqual(0, board.readings_started())

    def test_a_reader_joining_a_check_gets_the_page_when_the_result_is_missing_or_malformed(
        self,
    ) -> None:
        for problem in ("lost", "unsupported", "missing", "malformed"):
            with self.subTest(problem=problem):
                view = a_view()
                view["lines"][0]["state"] = "unknown"
                board = FakeBoard(
                    job_polls=1, finished_view=view, publishes_views=problem != "unsupported"
                )
                if problem == "lost":

                    def lost(_project: str, _session: str) -> Any:
                        raise terminal_drift.Lost("/api/project-context")

                    board.context = lost  # type: ignore[method-assign,assignment]
                if problem == "missing":
                    board.finished_view = {"sid": "other"}
                board._start({})
                code, _, err = drift(board)
                self.assertEqual(1, code)
                self.assertEqual(
                    f"Compass couldn't show the progress check. Open the session page. Once it loads, look for the last saved check before trying again. {PAGE}\n",
                    err,
                )
                self.assertEqual([], board.posts)

    def test_a_person_reads_the_allowance_before_the_reading_is_sent(self) -> None:
        board = FakeBoard()
        _code, out, _err = drift(board)
        self.assertIn("Next Analyze prompt: Estimated allowance: 512 KB.", out)
        self.assertLess(out.index("Next Analyze prompt"), out.index("Level:"))

    def test_a_person_s_press_is_the_page_s_and_settles_nothing(self) -> None:
        board = FakeBoard()
        drift(board)
        path, body = board.posts[0]
        self.assertEqual("/api/reading", path)
        self.assertEqual(
            {
                "harness": "claude",
                "sid": "abc",
                "provider": "claude",
                "press": True,
                "observer_model": 1,
                "consent_token": "a" * 64,
                "expected_revision": 3,
                "model": "claude-sonnet-5-5",
            },
            body,
        )
        self.assertNotIn("/api/annotate", [p for p, _ in board.posts])
        self.assertNotIn("/api/direction", [p for p, _ in board.posts])

    def test_a_person_with_no_saved_goal_adopts_the_draft_and_is_told_it_was_saved(self) -> None:
        row = a_row(
            annotation_goal="",
            annotation_revision=None,
            annotation_goal_saved_at=None,
            annotation_line_1="",
            first_prompt="Teach the parser about tabs",
            first_prompt_at=NOW - 4000,
        )
        board = FakeBoard(a_payload(row))
        code, out, _err = drift(board)
        self.assertEqual(0, code)
        body = board.posts[0][1]
        self.assertEqual("first-prompt", body["adopt"])
        self.assertEqual("Teach the parser about tabs", body["expected_prompt"])
        self.assertEqual(NOW - 4000, body["expected_prompt_at"])
        self.assertIn(
            "Saved the goal drafted from your first prompt, so this reading reads against it.",
            out,
        )
        self.assertIn("Goal (From your first prompt · saved): Teach the parser about tabs", out)

    def test_a_person_sees_the_one_time_notice_when_the_server_says_it_is_due(self) -> None:
        board = FakeBoard()
        original = board._start

        def with_notice(body: Mapping[str, Any]) -> tuple[int, Any]:
            status, answer = original(body)
            answer["notice"] = {
                "kind": "reading",
                "provider": "claude",
                "destination": "Anthropic, through your Claude Code",
                "tool_output": "",
                "at": NOW,
            }
            return status, answer

        board._start = with_notice  # type: ignore[method-assign]
        _code, out, _err = drift(board)
        self.assertIn(
            "Notice: this request sends to Claude Code. "
            "Words go to: Anthropic, through your Claude Code.",
            out,
        )

    def test_a_person_sees_no_notice_when_none_is_due(self) -> None:
        _code, out, _err = drift(FakeBoard())
        self.assertNotIn("Notice:", out)

    def test_a_person_sees_progress_while_the_reading_runs(self) -> None:
        _code, _out, err = drift(FakeBoard())
        self.assertIn("Preparing what is sent", err)

    def test_a_person_still_gets_a_reading_that_takes_longer_than_ten_minutes(self) -> None:
        clock = Clock()
        board = FakeBoard(job_polls=200)
        code, out, _err = drift(board, clock=clock)
        self.assertEqual(0, code)
        self.assertGreater(clock.at - NOW, 600)
        self.assertIn("Level: Slightly off course", out)

    def test_a_person_who_interrupts_a_reading_they_started_cancels_exactly_it(self) -> None:
        board = FakeBoard(job_polls=50)
        calls = {"n": 0}

        def interrupted(_seconds: float) -> None:
            calls["n"] += 1
            if calls["n"] == 2:
                raise KeyboardInterrupt

        code, out, _err = drift(board, sleep=interrupted)
        self.assertEqual(130, code)
        cancels = [body for path, body in board.posts if path == "/api/reading/cancel"]
        self.assertEqual(
            [
                {
                    "harness": "claude",
                    "sid": "abc",
                    "job": "job-1",
                    "press": True,
                    "observer_model": 1,
                }
            ],
            cancels,
        )
        self.assertIn("Cancelled. Nothing more will be read.", out)

    def test_a_person_who_interrupts_a_reading_they_found_running_leaves_it_running(
        self,
    ) -> None:
        board = FakeBoard()
        board.payload["reading_jobs"] = {
            KEY: {"id": "job-9", "phase": "waiting", "started_at": NOW, "steps": []}
        }
        board._polls_left = 50

        def interrupted(_seconds: float) -> None:
            raise KeyboardInterrupt

        code, out, err = drift(board, sleep=interrupted)
        self.assertEqual(130, code)
        self.assertEqual([], [path for path, _ in board.posts])
        said = (out + err).strip().splitlines()
        self.assertEqual(1, len(said))
        self.assertIn("keeps running", said[0])
        self.assertIn(PAGE, said[0])
        self.assertNotIn("Cancelled", out + err)

    def test_a_person_told_a_reading_is_in_flight_does_not_cancel_it_on_interrupt(self) -> None:
        # Another tab's press landed first: the board answers with that job, which this run
        # waits on but did not start.
        board = FakeBoard(
            reply=(409, {"ok": False, "produced": False, "reason": "in-flight", "job": {"id": "j"}})
        )
        board._polls_left = 50
        real_post = board.post

        def press_then_publish(path: str, body: Mapping[str, Any]) -> tuple[int, Any]:
            answer = real_post(path, body)
            if path == "/api/reading":
                board.payload["reading_jobs"] = {KEY: {"id": "j", "phase": "waiting"}}
            return answer

        def interrupted(_seconds: float) -> None:
            raise KeyboardInterrupt

        board.post = press_then_publish  # type: ignore[method-assign]
        code, _out, _err = drift(board, sleep=interrupted)
        self.assertEqual(130, code)
        self.assertNotIn("/api/reading/cancel", [path for path, _ in board.posts])

    def test_a_person_who_interrupts_before_a_job_is_known_is_told_where_to_look(self) -> None:
        board = FakeBoard()

        def interrupted(path: str, body: Mapping[str, Any]) -> tuple[int, Any]:
            board.posts.append((path, dict(body)))
            raise KeyboardInterrupt

        board.post = interrupted  # type: ignore[method-assign]
        code, _out, err = drift(board)
        self.assertEqual(130, code)
        self.assertIn("no reading is running now", err)
        self.assertEqual(2, board.gets.count("/api/data"))

    def test_a_person_interrupting_an_uncertain_post_reads_the_board_once_and_cancels_nothing(
        self,
    ) -> None:
        for observed in ("running", "absent", "unknown"):
            with self.subTest(observed=observed):
                self._uncertain_post(observed)

    def _uncertain_post(self, observed: str) -> None:
        board = FakeBoard(job_polls=500)
        read = board.data
        reads = 0

        def data() -> Any:
            nonlocal reads
            reads += 1
            if reads == 2 and observed == "unknown":
                raise terminal_drift.Lost("follow-up failed")
            return read()

        def post(path: str, body: Mapping[str, Any]) -> tuple[int, Any]:
            board.posts.append((path, dict(body)))
            if observed == "running":
                board._start(body)
            raise KeyboardInterrupt

        board.data = data  # type: ignore[method-assign]
        board.post = post  # type: ignore[method-assign]
        code, out, err = drift(board)
        self.assertEqual(130, code)
        self.assertEqual(2, reads)
        expected = {
            "running": "A reading is running now; this run could not confirm it started that job",
            "absent": "no reading is running now",
            "unknown": "could not confirm whether a reading is running",
        }[observed]
        self.assertIn(expected, out + err)
        self.assertNotIn("/api/reading/cancel", [path for path, _ in board.posts])

    def test_a_person_interrupting_after_a_completed_job_is_told_it_ended(self) -> None:
        board = FakeBoard(job_polls=0)
        with mock.patch.object(terminal_drift._Run, "ended", side_effect=KeyboardInterrupt):
            code, out, err = drift(board)
        self.assertEqual(130, code)
        self.assertIn("Interrupted after the reading ended", out + err)
        self.assertNotIn("before Compass said", out + err)
        self.assertNotIn("its result is on", out + err)
        self.assertNotIn("/api/reading/cancel", [path for path, _ in board.posts])

    def test_a_person_interrupting_after_an_owned_post_can_cancel_its_identified_job(self) -> None:
        board = FakeBoard(job_polls=500)
        with mock.patch.object(terminal_drift._Run, "wait", side_effect=KeyboardInterrupt):
            code, out, err = drift(board)
        self.assertEqual(130, code)
        self.assertIn("Cancelled", out + err)
        self.assertEqual(
            ["job-1"], [body["job"] for path, body in board.posts if path == "/api/reading/cancel"]
        )

    def test_a_person_interrupting_after_a_foreign_post_reply_leaves_its_job_running(self) -> None:
        job = {"id": "foreign", "started_at": NOW}
        board = FakeBoard(reply=(409, {"job": job}))
        board.payload["reading_jobs"] = {}
        with mock.patch.object(terminal_drift._Run, "wait", side_effect=KeyboardInterrupt):
            code, out, err = drift(board)
        self.assertEqual(130, code)
        self.assertNotIn("before Compass said", out + err)
        self.assertNotIn("/api/reading/cancel", [path for path, _ in board.posts])

    def test_a_person_in_a_session_is_told_to_ask_again_when_the_reading_runs_long(self) -> None:
        board = FakeBoard(job_polls=500)
        code, out, _err = drift(board, at_shell=False)
        self.assertEqual(0, code)
        self.assertIn("Still reading", out)
        self.assertNotIn("/api/reading/cancel", [path for path, _ in board.posts])
        # Asking again attaches to the job that is still running and starts no second one.
        board._polls_left = 1
        code, out, _err = drift(board, at_shell=False)
        self.assertEqual(0, code)
        self.assertEqual(1, board.readings_started())
        self.assertIn("Level: Slightly off course", out)

    def test_a_person_in_a_session_who_follows_the_still_reading_line_spends_nothing_more(
        self,
    ) -> None:
        board = FakeBoard(job_polls=500)
        _code, out, _err = drift(board, at_shell=False)
        line = next(line for line in out.splitlines() if line.startswith("Still reading"))
        self.assertNotIn("nothing more", line)
        command = re.search(r"`spacedock-compass ([^`]*)`", line)
        self.assertIsNotNone(command, line)
        assert command is not None
        claimed, again, session = terminal_client.parse_drift_args(shlex.split(command.group(1)))
        self.assertEqual((True, KEY), (claimed, session))
        # The reading ends between the two runs, and the person follows the line as printed.
        board._finish()
        code, out, _err = drift(board, again=again, at_shell=False)
        self.assertEqual(0, code)
        self.assertEqual(1, board.readings_started())
        self.assertIn("Level: Slightly off course", out)

    def test_a_person_in_a_session_hears_still_reading_within_the_wait_counted_from_the_start(
        self,
    ) -> None:
        # A dashboard started, and a slow board read, before the wait both come out of the same
        # budget: the tool's timeout counts from the command's start, not from the press.
        clock = Clock()
        began = NOW - 60
        board = FakeBoard(job_polls=500)
        code, out, _err = drift(board, at_shell=False, clock=clock, began=began)
        self.assertEqual(0, code)
        self.assertIn("Still reading", out)
        self.assertLessEqual(clock.at - began, terminal_drift.IN_SESSION_WAIT_SEC)
        self.assertNotIn("/api/reading/cancel", [path for path, _ in board.posts])

    def test_a_person_in_a_session_is_not_charged_a_reading_there_is_no_time_left_to_hear(
        self,
    ) -> None:
        clock = Clock()
        board = FakeBoard()
        code, out, err = drift(board, at_shell=False, clock=clock, began=NOW - 80)
        self.assertEqual((1, ""), (code, out))
        self.assertEqual(terminal_drift.NO_TIME, err.strip())
        self.assertEqual(0, board.readings_started())

    def test_a_person_at_a_shell_is_never_cut_short_by_the_in_session_wait(self) -> None:
        clock = Clock()
        board = FakeBoard(job_polls=50)
        code, out, _err = drift(board, at_shell=True, clock=clock, began=NOW - 99)
        self.assertEqual(0, code)
        self.assertEqual(1, board.readings_started())
        self.assertIn("Level: Slightly off course", out)

    def test_a_person_in_a_session_whose_last_read_ran_out_of_time_hears_it_keeps_running(
        self,
    ) -> None:
        clock = Clock()
        board = FakeBoard(job_polls=500)
        real_data = board.data
        reads = {"n": 0}

        def slow(*_args: Any) -> Any:
            reads["n"] += 1
            if reads["n"] == 3:
                # The loopback read was cut at what was left of the wait.
                clock.at = NOW + terminal_drift.IN_SESSION_WAIT_SEC - 1
                raise terminal_drift.Lost("/api/data")
            return real_data()

        board.data = slow  # type: ignore[method-assign]
        code, out, err = drift(board, at_shell=False, clock=clock)
        self.assertEqual(0, code)
        self.assertIn("Still reading", out)
        self.assertNotIn(terminal_drift.LOST, out + err)

    def test_a_person_in_a_session_whose_tool_ends_the_wait_hears_the_reading_keeps_running(
        self,
    ) -> None:
        board = FakeBoard(job_polls=500)
        calls = {"n": 0}

        def terminated(_seconds: float) -> None:
            calls["n"] += 1
            if calls["n"] == 2:
                os.kill(os.getpid(), signal.SIGTERM)

        before = signal.getsignal(signal.SIGTERM)
        code, out, _err = drift(board, at_shell=False, sleep=terminated)
        self.assertEqual(0, code)
        self.assertIn("Still reading", out)
        self.assertNotIn("/api/reading/cancel", [path for path, _ in board.posts])
        self.assertEqual(before, signal.getsignal(signal.SIGTERM))

    def test_a_person_in_a_session_is_told_to_type_the_skill_s_command_not_the_cli(self) -> None:
        board = FakeBoard(job_polls=500)
        _code, out, _err = drift(board, at_shell=False, in_session=True)
        line = next(line for line in out.splitlines() if line.startswith("Still reading"))
        self.assertIn("type `/compass:compass drift`", line)
        self.assertNotIn("spacedock-compass", out)

    def test_a_person_in_a_session_reads_a_correction_is_ready_without_a_command_to_run(
        self,
    ) -> None:
        _code, out, _err = drift(stored(), at_shell=False, in_session=True)
        ready = next(line for line in out.splitlines() if "correction is ready" in line)
        self.assertNotIn("spacedock-compass", ready)
        self.assertNotIn("Steer back: keep tabs.", out)
        self.assertIn("This output shows only that it is ready.", ready)

    def test_a_person_in_a_session_is_told_to_type_drift_again_over_a_stale_reading(self) -> None:
        board = stored()
        board.view = a_view(stale={"kind": "work", "before": NOW - 300})
        _code, out, _err = drift(board, at_shell=False, in_session=True)
        self.assertIn(
            "Type `/compass:compass drift again` for a new reading; that spends one.", out
        )
        self.assertNotIn("spacedock-compass", out)

    def test_a_person_in_a_session_told_the_dashboard_is_outdated_is_not_named_the_cli(
        self,
    ) -> None:
        board = FakeBoard(reply=(400, {"ok": False, "reason": "page-outdated"}))
        code, _out, err = drift(board, at_shell=False, in_session=True)
        self.assertEqual(1, code)
        self.assertNotIn("spacedock-compass", err)
        self.assertIn("/compass:compass", err)
        self.assertIn("No check started", err)

    def test_a_person_in_a_session_reads_that_compass_was_started_first(self) -> None:
        _code, out, _err = drift(stored(), at_shell=False, in_session=True, note="Started.")
        self.assertEqual("Started.", out.splitlines()[0])
        board = FakeBoard(a_payload(a_row(sid="other")))
        code, out, err = drift(board, at_shell=False, in_session=True, note="Started.")
        self.assertEqual(1, code)
        self.assertEqual("Started.", err.splitlines()[0])

    def test_a_person_who_asks_while_a_reading_runs_attaches_and_starts_none(self) -> None:
        board = FakeBoard()
        board.payload["reading_jobs"] = {
            KEY: {"id": "job-9", "phase": "waiting", "started_at": NOW, "steps": []}
        }
        board._polls_left = 1
        code, out, _err = drift(board, again=True)
        self.assertEqual(0, code)
        self.assertEqual(0, board.readings_started())
        self.assertIn("Level: Slightly off course", out)

    def test_a_person_told_in_flight_with_the_job_waits_for_that_job(self) -> None:
        board = FakeBoard(
            reply=(409, {"ok": False, "produced": False, "reason": "in-flight", "job": {"id": "j"}})
        )
        board.payload["reading_jobs"] = {}

        def finished_already(_seconds: float) -> None:
            return

        code, out, _err = drift(board, sleep=finished_already)
        self.assertEqual(1, code)
        self.assertIn("No new reading was produced.", out + _err)

    def test_a_person_whose_reading_was_withheld_reads_the_server_s_sentence(self) -> None:
        board = FakeBoard()
        original = board._finish

        def withheld() -> None:
            original()
            row = board.payload["sessions"][0]
            row["annotation_assessment"] = None
            row["annotation_reading_withheld"] = "The model did not answer."
            row["annotation_reading_withheld_at"] = NOW + 5

        board._finish = withheld  # type: ignore[method-assign]
        code, _out, err = drift(board)
        self.assertEqual(1, code)
        self.assertIn("The model did not answer.", err)


DYNAMIC_POLICY = (
    "Nothing was sent to the model, and no progress check was counted. "
    "This route uses managed policy that can change at launch. "
    "Use a route whose context and model-switching controls Compass can check locally."
)


class TypedCommandTest(unittest.TestCase):
    """A press from inside a session names the action, and the dashboard checks it was typed."""

    def test_a_person_s_typed_drift_press_names_its_action(self) -> None:
        for again, action in ((False, "drift"), (True, "drift again")):
            with self.subTest(action=action):
                board = FakeBoard()
                drift(board, again=again, at_shell=False, in_session=True)
                self.assertEqual(action, board.posts[0][1]["typed_action"])

    def test_a_press_from_a_shell_or_through_a_pipe_names_no_typed_action(self) -> None:
        for at_shell in (True, False):
            with self.subTest(at_shell=at_shell):
                board = FakeBoard()
                drift(board, at_shell=at_shell)
                self.assertNotIn("typed_action", board.posts[0][1])

    def test_a_person_whose_agent_asked_on_its_own_reads_that_nothing_was_spent(self) -> None:
        board = FakeBoard(
            reply=(409, {"ok": False, "produced": False, "reason": "typed-command-required"})
        )
        code, _out, err = drift(board, at_shell=False, in_session=True)
        self.assertEqual(1, code)
        self.assertEqual(terminal_drift.TYPED_REQUIRED, err.strip())
        self.assertEqual(0, board.model_calls)
        self.assertIn("/compass:compass drift again", terminal_drift.TYPED_REQUIRED)
        self.assertIn("nothing was read or spent", terminal_drift.TYPED_REQUIRED)

    def test_a_person_whose_typed_command_could_not_be_confirmed_reads_so(self) -> None:
        board = FakeBoard(
            reply=(409, {"ok": False, "produced": False, "reason": "typed-command-unconfirmed"})
        )
        code, _out, err = drift(board, at_shell=False, in_session=True)
        self.assertEqual(1, code)
        self.assertEqual(terminal_drift.TYPED_UNCONFIRMED, err.strip())

    def test_a_person_s_plain_drift_over_a_stored_reading_never_asks_the_check(self) -> None:
        board = stored()
        code, out, _err = drift(board, at_shell=False, in_session=True)
        self.assertEqual(0, code)
        self.assertNotIn("/api/reading", [path for path, _ in board.posts])
        self.assertIn("Level: Slightly off course", out)


class ManagedPolicyTest(unittest.TestCase):
    """Measured on a real Claude Code session: a route under managed policy that can change at
    launch publishes a `context-dynamic` allowance, the press starts a job, and the job ends
    withheld before any model call. The press's adoption still saved the drafted goal."""

    def board(self) -> FakeBoard:
        row = a_row(
            annotation_goal="",
            annotation_revision=None,
            annotation_goal_saved_at=None,
            annotation_line_1="",
            first_prompt="Teach the parser about tabs",
            first_prompt_at=NOW - 4000,
        )
        payload = a_payload(row)
        payload["reading_routes"]["claude"]["capacity"] = {
            **CAPACITY,
            "maximum_prompt_bytes": 0,
            "reason": "context-dynamic",
            "configuration_reason": "dynamic-policy",
        }
        board = FakeBoard(payload)
        original = board._finish

        def withheld() -> None:
            original()
            row = board.payload["sessions"][0]
            row["annotation_assessment"] = None
            row["annotation_reading_withheld"] = DYNAMIC_POLICY
            row["annotation_reading_withheld_reason"] = "context-dynamic"
            row["annotation_reading_withheld_at"] = NOW + 2

        board._finish = withheld  # type: ignore[method-assign]
        return board

    def test_a_person_reads_the_server_s_one_sentence_that_nothing_was_spent(self) -> None:
        code, _out, err = drift(self.board())
        self.assertEqual(1, code)
        # Progress lines come first on stderr; the refusal is the one sentence that ends it.
        self.assertEqual(
            f"{DYNAMIC_POLICY} Next step: {terminal_reading.NEXT_STEP_WORDS['adminSettings']}",
            err.strip().splitlines()[-1],
        )
        self.assertEqual(1, err.count("Nothing was sent"))

    def test_a_person_reads_why_before_the_press_in_the_allowance(self) -> None:
        _code, out, _err = drift(self.board())
        self.assertEqual(
            "Next Analyze prompt: This route\u2019s policy can change when it starts, so its "
            "allowance cannot be established. Check its managed settings or choose another route.",
            out.splitlines()[0],
        )

    def test_a_person_reads_that_the_drafted_goal_was_saved_though_nothing_was_read(
        self,
    ) -> None:
        _code, out, _err = drift(self.board())
        self.assertIn("Goal (From your first prompt · saved): Teach the parser about tabs", out)
        self.assertNotIn("reads against it", out)
        self.assertNotIn("Level:", out)

    def test_a_person_is_not_told_a_goal_was_saved_when_the_board_shows_it_was_not(
        self,
    ) -> None:
        board = self.board()
        finish = board._finish

        def unsaved() -> None:
            finish()
            row = board.payload["sessions"][0]
            row["annotation_goal"] = ""
            row["annotation_goal_source"] = None

        board._finish = unsaved  # type: ignore[method-assign]
        _code, out, _err = drift(board)
        self.assertNotIn("· saved", out)
        self.assertIn("Goal (Drafted from your first prompt · not saved)", out)


class SessionLinkTest(unittest.TestCase):
    def test_a_person_opens_the_session_page_by_its_project_label_not_its_identity_key(
        self,
    ) -> None:
        # Measured on a real board: the page routes by the project label, and a link built from
        # `project_key` opened to "This session is not in the current payload."
        row = a_row(
            annotation_assessment=dict(ASSESSMENT),
            project="recce/compass",
            project_key="git:0845df6280c14f16ae3019bc",
        )
        board = FakeBoard(a_payload(row), view=a_view())
        _code, out, _err = drift(board)
        self.assertEqual(
            f"Session page: http://127.0.0.1:{PORT}/#n=session:recce%2Fcompass:claude:abc",
            out.rstrip("\n").splitlines()[-1],
        )
        # The context read keeps the identity key, which the server matches first.
        self.assertIn(
            f"/api/project-context?project=git:0845df6280c14f16ae3019bc&session={KEY}", board.gets
        )


class OtherHarnessTest(unittest.TestCase):
    def test_a_person_on_a_harness_with_no_terminal_reading_is_sent_to_the_session_page(
        self,
    ) -> None:
        row = a_row(harness="pi")
        board = FakeBoard(a_payload(row))
        code, out, err = drift(board, harness="pi")
        self.assertEqual(0, code)
        text = out + err
        self.assertEqual(1, len(text.strip().splitlines()))
        self.assertIn("http://127.0.0.1:4553/#n=session:compass:pi:abc", text)
        self.assertNotIn("cannot", text.lower())
        self.assertEqual([], board.posts)


CODEX_KEY = "codex:abc"
CODEX_ROUTE = {
    "consent_token": "b" * 64,
    "disclosure": "Words to Codex.",
    "ci_read": "off",
    "provider": "codex",
    "model": "",
    "note": "",
    "capacity": CAPACITY,
}


def a_codex_view(**fields: Any) -> dict[str, Any]:
    """What the server publishes for a Codex reading: line states and departures, no level."""
    return a_view(
        **{"harness": "codex", "pill": None, "analysis": None, **fields},
    )


def a_codex_board(*, assessed: bool = True, view: dict[str, Any] | None = None, **top: Any) -> Any:
    row = a_row(harness="codex")
    if assessed:
        row["annotation_assessment"] = dict(ASSESSMENT)
    top.setdefault("reading_routes", {"codex": dict(CODEX_ROUTE)})
    payload = a_payload(row, **top)
    board = FakeBoard(
        payload, view=a_codex_view() if view is None else view, finished_view=a_codex_view()
    )
    board.key = CODEX_KEY
    return board


class ACodexReadingTest(unittest.TestCase):
    """A Codex reading prints what the session page shows, including a correction for a departure."""

    def test_a_person_reads_a_stored_codex_reading_as_the_page_shows_it(self) -> None:
        board = a_codex_board()
        code, out, err = drift(board, harness="codex")
        self.assertEqual((0, ""), (code, err))
        self.assertIn("Departs · Goal: Make the parser accept tabs", out)
        self.assertIn("Consistent · Line 1 (typed): The tests pass", out)
        self.assertIn("Departures:", out)
        self.assertNotIn("Read this session's drift on its page", out)
        self.assertEqual(0, board.readings_started())

    def test_a_person_reading_codex_gets_a_correction_but_no_level_even_if_the_view_carried_one(
        self,
    ) -> None:
        carried = a_codex_view(
            analysis={"level": "high", "reasons": [], "withheld": False},
            pill={"level": "high", "source": "analysis", "so_far": False},
        )
        self.assertEqual("high", terminal_reading.adapt(carried).level)
        board = a_codex_board(view=carried)
        code, out, err = drift(board, harness="codex")
        self.assertEqual((0, ""), (code, err))
        self.assertNotIn("Level:", out)
        self.assertIn("Correction to copy:\nSteer back: keep tabs.", out)
        self.assertIn("/api/correction", [path for path, _ in board.posts])

    def test_the_manual_describes_both_codex_correction_outputs(self) -> None:
        manual = (ROOT / "MANUAL.md").read_text(encoding="utf-8")
        option = next(
            line for line in manual.splitlines() if line.startswith("| `--drift [again]`")
        )
        self.assertIn("composed correction to copy for Claude Code and Codex", option)
        self.assertIn("a correction is ready on the session page", option)
        self.assertIn("the page shows, with no level.", option)

    def test_ready_line_names_the_invoked_codex_action_and_preserves_claude_wording(self) -> None:
        codex = json.loads(CODEX_READY.read_text(encoding="utf-8"))
        for harness, make_board in (("codex", a_codex_board), ("claude", stored)):
            for again in (False, True):
                with self.subTest(harness=harness, again=again):
                    board = make_board()
                    code, out, _err = drift(
                        board,
                        harness=harness,
                        at_shell=False,
                        in_session=True,
                        again=again,
                    )
                    self.assertEqual(0, code)
                    ready = next(line for line in out.splitlines() if "correction is ready" in line)
                    action = "drift again" if again else "drift"
                    expected = (
                        codex[action]
                        if harness == "codex"
                        else "A correction is ready to copy on the session page. "
                        "This output shows only that it is ready."
                    )
                    self.assertEqual(expected, ready)
                    self.assertNotIn("Steer back: keep tabs.", out)
                    self.assertEqual(int(again), board.model_calls)

    def test_a_person_sees_a_codex_earlier_departure_the_page_keeps_in_view(self) -> None:
        prior = {
            "key": "goal",
            "read_at": NOW - 900,
            "numbers": ["12"],
            "clause": "Make the parser accept tabs",
            "detail": "The lexer rejected tabs.",
        }
        board = a_codex_board(view=a_codex_view(departures=[], priors=[prior]))
        _code, out, _err = drift(board, harness="codex")
        self.assertIn("Earlier departures:", out)
        self.assertIn("The lexer rejected tabs.", out)

    def test_a_person_asking_for_a_codex_reading_spends_one_with_no_model_named(self) -> None:
        board = a_codex_board(assessed=False)
        code, out, _err = drift(board, harness="codex")
        self.assertEqual(0, code)
        self.assertEqual(1, board.model_calls)
        body = board.posts[0][1]
        self.assertEqual(
            {
                "harness": "codex",
                "sid": "abc",
                "provider": "codex",
                "press": True,
                "observer_model": 1,
                "expected_revision": 3,
                "consent_token": "b" * 64,
            },
            body,
        )
        self.assertIn("Words to Codex.", out)
        self.assertIn("Pull request checks are off", out)
        self.assertNotIn("model", body)
        self.assertNotIn("Level:", out)

    def test_a_person_who_has_not_allowed_codex_readings_spends_nothing(self) -> None:
        for check in ("", "blocked", None):
            with self.subTest(check=check):
                board = a_codex_board(assessed=False, reading_check=check)
                code, out, err = drift(board, harness="codex")
                self.assertEqual((1, ""), (code, out))
                self.assertEqual(terminal_drift.UNAUTHORIZED, err.strip())
                self.assertEqual((0, 0), (board.model_calls, board.readings_started()))

    def test_a_person_with_no_codex_route_spends_nothing(self) -> None:
        board = a_codex_board(assessed=False, reading_routes={})
        code, _out, err = drift(board, harness="codex")
        self.assertEqual(1, code)
        self.assertEqual(terminal_drift.ROUTE_UNREAD, err.strip())
        self.assertEqual(0, board.model_calls)

    def test_a_person_in_codex_names_the_typed_action_and_is_told_to_type_the_codex_command(
        self,
    ) -> None:
        board = a_codex_board(assessed=False)
        drift(board, harness="codex", at_shell=False, in_session=True)
        self.assertEqual("drift", board.posts[0][1]["typed_action"])
        refused = a_codex_board(assessed=False)
        refused.reply = (409, {"ok": False, "produced": False, "reason": "typed-command-required"})
        code, _out, err = drift(refused, harness="codex", at_shell=False, in_session=True)
        self.assertEqual(1, code)
        self.assertIn("$compass drift again", err)
        self.assertNotIn("/compass:compass", err)
        self.assertEqual(0, refused.model_calls)


class GoalRefusalIdentityTest(unittest.TestCase):
    def refused(self, row: dict[str, Any], *, in_session: bool = True) -> str:
        payload = a_payload(row)
        payload["sessions"].append(
            a_row(
                sid="private-other-id",
                title="private other title",
                annotation_goal="private other goal",
                first_prompt="private other prompt",
            )
        )
        board = FakeBoard(payload)
        code, out, err = drift(board, in_session=in_session, at_shell=not in_session)
        self.assertEqual(1, code)
        self.assertEqual("", out)
        self.assertEqual([], board.posts)
        self.assertEqual(0, board.model_calls)
        self.assertEqual(1, len(err.splitlines()))
        self.assertTrue(err.startswith(f"{KEY} · {PAGE} · "), err)
        self.assertNotIn("private other", err)
        self.assertNotIn("private-other-id", err)
        if in_session:
            self.assertIn("Drift reads only the session it was typed in.", err)
            self.assertIn("Another session's reading is on that session's page.", err)
        return err

    def test_local_command_with_later_work_uses_the_pages_reason(self) -> None:
        fixture = json.loads(
            (ROOT / "frontend" / "test" / "fixtures" / "no-draft-why.json").read_text(
                encoding="utf-8"
            )
        )
        for case in fixture["cases"]:
            with self.subTest(prompt=case["session"]["first_prompt"]):
                err = self.refused(a_row(annotation_line_1="", **case["session"]))
                self.assertIn(case["reason"], err)
                self.assertNotIn("Nothing has been typed", err)
                self.assertNotIn("secret command argument", err)
                self.assertIn(terminal_drift.SAVE_STEP, err)

    def test_compass_only_session_names_the_checked_session(self) -> None:
        # The collector excludes the skill command from prompt candidates.
        err = self.refused(a_row(annotation_goal="", annotation_line_1=""))
        self.assertIn(terminal_drift.NO_WORDS, err)

    def test_discarded_goal_without_prompt_names_the_checked_session(self) -> None:
        err = self.refused(
            a_row(annotation_goal="", annotation_line_1="", annotation_discarded_at=NOW - 10)
        )
        self.assertIn(terminal_drift.SAVE_STEP, err)

    def test_shell_refusal_links_to_the_selected_session(self) -> None:
        err = self.refused(a_row(annotation_goal="", annotation_line_1=""), in_session=False)
        self.assertIn(terminal_drift.NO_WORDS, err)
        self.assertNotIn("typed in", err)

    def test_unpublished_prompt_time_also_explains_in_session_scope(self) -> None:
        err = self.refused(
            a_row(
                annotation_goal="",
                annotation_line_1="",
                instruction={"label": "asked", "text": "Do the thing", "at": None},
            )
        )
        self.assertIn(terminal_drift.PROMPT_TIME_UNPUBLISHED, err)

    def test_control_values_cannot_hide_the_refusal_or_add_stderr_lines(self) -> None:
        string_starters = (
            "\x1b]",
            "\x1bP",
            "\x1bX",
            "\x1b^",
            "\x1b_",
            "\x9d",
            "\x90",
            "\x98",
            "\x9e",
            "\x9f",
        )
        cases = (
            [("abc", "/clear" + starter + "window title") for starter in string_starters]
            + [("abc" + starter + "evil", "/clear") for starter in string_starters]
            + [
                ("abc", "/clear\x1b]0;window title\x07"),
                ("abc", "\x1b]52;c;hello world\x07 /clear"),
                ("abc", "\x1b[31m /clear"),
                ("abc\nInjected line", "/clear"),
                ("abc\r\nInjected line", "/clear"),
                ("abc\tdef", "/clear"),
            ]
        )
        for sid, prompt in cases:
            with self.subTest(sid=sid, prompt=prompt):
                row = a_row(
                    sid=sid,
                    annotation_goal="",
                    annotation_line_1="",
                    first_prompt=prompt,
                    first_prompt_control=True,
                )
                board = FakeBoard(a_payload(row))
                out, err = io.StringIO(), io.StringIO()
                code = terminal_drift.run(
                    "claude",
                    sid,
                    again=False,
                    at_shell=False,
                    in_session=True,
                    board=board,
                    port=PORT,
                    out=out,
                    err=err,
                )
                message = err.getvalue()
                self.assertEqual((1, ""), (code, out.getvalue()))
                self.assertEqual(1, len(message.splitlines()))
                self.assertIn(terminal_drift.SAVE_STEP, message)
                self.assertIn(terminal_drift.session_url(PORT, "compass", "claude", sid), message)
                self.assertIn("opened with /clear,", message)
                self.assertNotIn("\x1b", message)
                self.assertEqual([], board.posts)
                self.assertEqual(0, board.model_calls)

    def test_discard_reason_is_cleaned_before_adding_the_save_instruction(self) -> None:
        for reason in ("Store unreadable\x1b]window title", "Store\nunreadable"):
            with self.subTest(reason=reason):
                payload = a_payload(
                    a_row(
                        annotation_goal="",
                        annotation_line_1="",
                        annotation_discarded_at=NOW - 10,
                    )
                )
                payload["annotate_discard"] = {"unreadable": reason}
                board = FakeBoard(payload)
                code, out, err = drift(board, in_session=True, at_shell=False)
                self.assertEqual((1, ""), (code, out))
                self.assertEqual(1, len(err.splitlines()))
                self.assertIn(f"{KEY} · {PAGE} · Store", err)
                self.assertIn(terminal_drift.SAVE_STEP, err)
                self.assertNotIn("\x1b", err)
                self.assertEqual([], board.posts)

    def test_local_command_reason_still_strips_terminal_escapes(self) -> None:
        err = self.refused(
            a_row(
                annotation_goal="",
                annotation_line_1="",
                first_prompt="/clear\x1b[31m",
                first_prompt_control=True,
            )
        )
        self.assertIn("opened with /clear,", err)
        self.assertNotIn("\x1b", err)


class RefusalTest(unittest.TestCase):
    """Every refusal the page can show is one line on stderr, and nothing is spent."""

    def refuse(self, board: FakeBoard, sentence: str, *, again: bool = False) -> None:
        code, out, err = drift(board, again=again)
        self.assertEqual(1, code)
        self.assertEqual("", out)
        self.assertEqual(sentence, err.strip())
        self.assertEqual(0, board.readings_started())

    def press_refused(self, reply: tuple[int, Any], sentence: str) -> None:
        board = FakeBoard(reply=reply)
        code, _out, err = drift(board)
        self.assertEqual(1, code)
        self.assertEqual(sentence, err.strip())
        self.assertEqual(1, board.readings_started())
        self.assertEqual(0, board.model_calls)

    def test_a_session_not_on_the_board(self) -> None:
        board = FakeBoard(a_payload(a_row(sid="other")))
        self.refuse(board, "Compass has no session claude:abc on the board, so nothing was read.")

    def test_annotations_off(self) -> None:
        self.refuse(FakeBoard(a_payload(annotate=False)), terminal_drift.ANNOTATIONS_OFF)

    def test_a_route_that_is_not_published(self) -> None:
        self.refuse(FakeBoard(a_payload(reading_routes={})), terminal_drift.ROUTE_UNREAD)

    def test_a_route_with_no_provider(self) -> None:
        note = "Claude Code is not installed, so no analysis can run for this session."
        routes = {"claude": {**ROUTE, "provider": "", "note": note}}
        self.refuse(FakeBoard(a_payload(reading_routes=routes)), note)

    def test_a_press_the_board_withholds(self) -> None:
        row = a_row(reading_eligibility={"ok": False, "reason": "turn-stop", "until": None})
        self.refuse(
            FakeBoard(a_payload(row)),
            "Check progress opens while a turn runs or once the session ends.",
        )

    def test_a_repeat_press_the_board_withholds_names_the_repeat_control(self) -> None:
        row = a_row(
            annotation_assessment=dict(ASSESSMENT),
            reading_eligibility={"ok": False, "reason": "turn-stop", "until": None},
        )
        self.refuse(
            FakeBoard(a_payload(row)),
            "Check progress again opens while a turn runs or once the session ends.",
            again=True,
        )

    def test_a_press_withheld_for_a_reason_with_only_the_server_s_sentence(self) -> None:
        row = a_row(
            reading_eligibility={
                "ok": False,
                "reason": "later",
                "sentence": "Not yet.",
                "until": None,
            }
        )
        self.refuse(FakeBoard(a_payload(row)), "Not yet.")

    def test_a_prompt_whose_time_was_not_published(self) -> None:
        row = a_row(
            annotation_goal="",
            annotation_line_1="",
            instruction={"label": "asked", "text": "Do the thing", "at": None},
        )
        self.refuse(
            FakeBoard(a_payload(row)), f"{KEY} · {PAGE} · {terminal_drift.PROMPT_TIME_UNPUBLISHED}"
        )

    def test_a_reader_sees_why_the_saved_goal_cannot_be_checked_instead_of_a_prompt(self) -> None:
        why = "Compass found a saved goal record for this session but can't read it. Open the session in the version of Compass that saved it."
        row = a_row(
            annotation_goal="",
            annotation_goal_unreadable=True,
            annotation_goal_why=why,
            annotation_binding_why="Prefix",
            first_prompt="Draft",
            first_prompt_at=NOW,
        )
        board = FakeBoard(a_payload(row))
        self.assertEqual((1, "", why + "\n"), drift(board))
        self.assertEqual([], board.posts)

    def test_a_reader_checks_a_withheld_goal_without_adopting_a_prompt(self) -> None:
        reason = "Compass cannot match this goal safely. Keep a copy outside Compass."
        for prompt in ("", "Ship it"):
            with self.subTest(prompt=prompt):
                row = a_row(
                    harness="codex",
                    annotation_goal="",
                    annotation_line_1="",
                    annotation_goal_unreadable=True,
                    annotation_binding_why=reason,
                    first_prompt=prompt,
                    first_prompt_at=NOW,
                )
                payload = a_payload(row, reading_routes={"codex": CODEX_ROUTE})
                board = FakeBoard(payload, view=a_codex_view())
                board.key = CODEX_KEY
                code, out, err = drift(board, harness="codex")
                self.assertEqual((1, "", reason), (code, out, err.strip()))
                self.assertEqual([], board.posts)
                self.assertIsNone(terminal_intent.draft(row, payload))

    def test_nothing_typed_and_no_prompt_to_draft(self) -> None:
        row = a_row(annotation_goal="", annotation_line_1="")
        self.refuse(FakeBoard(a_payload(row)), f"{KEY} · {PAGE} · {terminal_drift.NO_WORDS}")

    def test_words_the_reader_discarded(self) -> None:
        row = a_row(annotation_goal="", annotation_line_1="", annotation_discarded_at=NOW - 10)
        self.refuse(FakeBoard(a_payload(row)), f"{KEY} · {PAGE} · {terminal_drift.SAVE_STEP}")

    def test_a_store_that_cannot_be_read(self) -> None:
        payload = a_payload(annotate_unreadable="The intent store could not be read.")
        self.refuse(FakeBoard(payload), "The intent store could not be read.")

    def test_model_calls_off_for_this_run(self) -> None:
        payload = a_payload(reading={"reason": "run-disabled"})
        self.refuse(FakeBoard(payload), terminal_drift.MODEL_OFF)

    def test_reading_permission_that_cannot_be_read(self) -> None:
        payload = a_payload(reading={"reason": "store-unavailable"})
        self.refuse(FakeBoard(payload), terminal_drift.POLICY_UNREADABLE)

    def test_a_reader_sees_the_terminal_warn_while_pause_checks_for_writes(self) -> None:
        payload = a_payload(reading={"off": True, "pause_pending": "sweep"})
        self.refuse(
            FakeBoard(payload),
            "AI use is paused. Compass cannot yet confirm that a model call has stopped. Wait for the warning on the board to clear before you resume. If the warning stays, leave AI use paused. On the computer running Compass, check whether the command is still running. If you can't tell, ask the person who runs Compass to check before you resume.",
        )

    def test_a_reader_sees_the_same_pending_pause_at_the_terminal(self) -> None:
        payload = a_payload(reading={"off": True, "pause_pending": "check"})
        self.refuse(
            FakeBoard(payload),
            "AI use is paused. Compass cannot yet confirm that a progress check has stopped. Wait for the warning on the board to clear before you resume. If the warning stays, leave AI use paused. On the computer running Compass, check whether the command is still running. If you can't tell, ask the person who runs Compass to check before you resume.",
        )

    def test_model_calls_paused(self) -> None:
        payload = a_payload(reading={"reason": "model-calls-paused", "off": True})
        self.refuse(FakeBoard(payload), "AI use is paused. Nothing is sent until you resume.")

    def test_reading_availability_not_published(self) -> None:
        self.refuse(FakeBoard(a_payload(reading=None)), terminal_drift.MODEL_UNREAD)

    def test_the_daily_limit(self) -> None:
        at = NOW + 3600
        payload = a_payload(reading={"reason": "daily-cap", "retry_at": at})
        clock = time.strftime("%H:%M", time.localtime(at))
        self.refuse(
            FakeBoard(payload), f"Analysis limit reached. You can analyze again at {clock}."
        )

    def test_a_build_where_analysis_is_not_enabled(self) -> None:
        self.refuse(FakeBoard(a_payload(reading_check="pending")), terminal_drift.UNAUTHORIZED)

    def test_a_dashboard_that_does_not_publish_the_drift_view(self) -> None:
        board = FakeBoard(publishes_views=False)
        code, _out, err = drift(board)
        self.assertEqual(1, code)
        self.assertIn(PAGE, err)
        self.assertEqual([], board.posts)

    def test_a_session_context_that_could_not_be_read(self) -> None:
        board = FakeBoard()

        def lost(_project: str, _session: str) -> Any:
            raise terminal_drift.Lost("/api/project-context")

        board.context = lost  # type: ignore[method-assign,assignment]
        code, _out, err = drift(board)
        self.assertEqual(1, code)
        self.assertEqual(f"{terminal_drift.CONTEXT_UNREAD} {PAGE}", err.strip())
        self.assertEqual([], board.posts)

    def test_a_store_busy_when_pressed(self) -> None:
        self.press_refused(
            (503, {"ok": False, "reason": "annotation-store-busy"}), terminal_drift.STORE_BUSY
        )

    def test_a_store_unusable_when_pressed(self) -> None:
        self.press_refused(
            (503, {"ok": False, "reason": "annotation-store-unavailable"}),
            terminal_drift.STORE_UNUSABLE,
        )

    def test_the_reader_reviews_who_receives_the_check_after_a_provider_change(self) -> None:
        self.press_refused(
            (409, {"ok": False, "reason": "provider-changed"}),
            "The reader for this session changed while this was sending, so nothing was sent. "
            f"Review What is sent on the session page to see who will receive the check. {PAGE}",
        )

    def test_the_reader_reviews_who_receives_the_check_after_a_destination_change(self) -> None:
        self.press_refused(
            (409, {"ok": False, "reason": "destination-changed"}),
            "Where this session would be sent changed while this was sending, so nothing was sent. "
            f"Review What is sent on the session page to see who will receive the check. {PAGE}",
        )

    def test_words_that_changed_while_sending(self) -> None:
        self.press_refused(
            (409, {"ok": False, "reason": "revision-changed"}), terminal_drift.REVISION_CHANGED
        )

    def test_a_request_the_dashboard_calls_outdated(self) -> None:
        self.press_refused(
            (400, {"ok": False, "reason": "page-outdated"}), terminal_drift.CLIENT_OUTDATED
        )

    def test_a_reading_in_flight_with_no_job_published(self) -> None:
        self.press_refused((409, {"ok": False, "reason": "in-flight"}), terminal_drift.IN_FLIGHT)

    def test_a_route_with_no_provider_in_the_reply(self) -> None:
        self.press_refused(
            (503, {"ok": False, "route": {"provider": "", "note": "No reader is installed."}}),
            "No reader is installed.",
        )

    def test_a_press_withheld_by_the_server(self) -> None:
        self.press_refused(
            (
                200,
                {
                    "ok": False,
                    "reason": "withheld",
                    "withheld": "settling",
                    "sentence": "The session is settling.",
                },
            ),
            "Ready in a few seconds.",
        )

    def test_an_adoption_the_server_refused(self) -> None:
        self.press_refused(
            (422, {"ok": False, "adoption_refused": True}), terminal_drift.ADOPTION_REFUSED
        )

    def test_a_policy_refusal_in_the_reply(self) -> None:
        self.press_refused(
            (403, {"ok": False, "reading": {"reason": "model-calls-paused", "off": True}}),
            terminal_drift.READINGS_OFF,
        )

    def test_no_annotated_session_by_that_name(self) -> None:
        self.press_refused(
            (200, {"ok": True, "produced": False, "reason": "no annotated session by that name"}),
            terminal_drift.NOTHING_PRODUCED,
        )

    def test_a_lost_reply(self) -> None:
        board = FakeBoard()

        def lost(path: str, body: Mapping[str, Any]) -> tuple[int, Any]:
            board.posts.append((path, dict(body)))
            raise terminal_drift.Lost(path)

        board.post = lost  # type: ignore[method-assign]
        code, _out, err = drift(board)
        self.assertEqual(1, code)
        self.assertEqual(terminal_drift.LOST, err.strip())

    def test_a_reply_that_is_not_the_server_s(self) -> None:
        self.press_refused((503, {"ok": False, "reason": "no-thread"}), terminal_drift.LOST)


class DraftTest(unittest.TestCase):
    """The goal a goal-less session arrives with, ported from the page with no reader state held."""

    def label(self, **fields: Any) -> str:
        return terminal_intent.goal_source_line(a_row(**fields), a_payload())

    def test_a_drafted_first_prompt_reads_as_not_saved(self) -> None:
        self.assertEqual(
            "Drafted from your first prompt · not saved",
            self.label(annotation_goal="", first_prompt="Do it", first_prompt_at=NOW),
        )

    def test_a_clipped_draft_says_analyze_reads_the_whole_prompt(self) -> None:
        self.assertEqual(
            "Drafted from your first prompt · not saved · Shortened here; Analyze reads the "
            "whole prompt",
            self.label(annotation_goal="", first_prompt="Do it…", first_prompt_at=NOW),
        )

    def test_a_goal_set_with_slash_goal_reads_as_from_your_goal(self) -> None:
        clock = time.strftime("%H:%M", time.localtime(NOW))
        self.assertEqual(
            f"From your /goal at {clock} · not saved",
            self.label(annotation_goal="", session_goal={"text": "Ship it", "at": NOW}),
        )

    def test_a_saved_adoption_reads_as_saved_from_its_prompt(self) -> None:
        self.assertEqual(
            "From your latest prompt · saved",
            self.label(annotation_goal_source="latest-prompt"),
        )

    def test_a_typed_goal_with_no_saved_time_reads_as_saved(self) -> None:
        self.assertEqual(
            "You typed this · saved",
            self.label(annotation_goal_saved_at=None),
        )

    def test_a_copied_first_prompt_is_never_drafted(self) -> None:
        row = a_row(
            annotation_goal="",
            first_prompt="Steer back",
            first_prompt_at=NOW,
            copied_prompts=[{"fact_id": "x", "quoted_as": ["first_prompt"]}],
        )
        self.assertIsNone(terminal_intent.draft(row, a_payload()))

    def test_a_session_opened_with_a_control_drafts_nothing(self) -> None:
        row = a_row(
            annotation_goal="",
            first_prompt="/clear",
            first_prompt_at=NOW,
            first_prompt_control=True,
        )
        self.assertIsNone(terminal_intent.draft(row, a_payload()))


class AdapterTest(unittest.TestCase):
    def test_the_view_for_another_session_is_not_read(self) -> None:
        context = {"sources": {"work": {"drift_views": [a_view(sid="zzz")]}}}
        self.assertIsNone(terminal_drift.view_of(context, "claude", "abc"))

    def test_a_state_this_build_does_not_know_makes_the_view_unreadable(self) -> None:
        view = a_view()
        view["lines"][0]["state"] = "maybe"
        self.assertTrue(terminal_reading.adapt(view).malformed)

    def test_a_mid_flight_reading_with_no_drawn_level_reads_so_far(self) -> None:
        # Measured on a live board: a not_enough reading draws no level pill, so `pill` is null, yet
        # the page still leads its answer with "So far:" from the reading's own scope.
        view = a_view()
        view["pill"] = None
        view["so_far"] = True
        view["analysis"] = {"level": "not_enough", "reasons": [], "withheld": False}
        adapted = terminal_reading.adapt(view)
        self.assertTrue(adapted.so_far)
        self.assertFalse(adapted.level_so_far)
        row = {"harness": "claude", "sid": "abc"}
        out = "\n".join(terminal_reading.render(row, {}, adapted, adopted=None, again_hint=""))
        self.assertIn(terminal_reading.SO_FAR_LINE, out)
        self.assertNotIn("Level:", out)

    def test_a_finished_reading_says_nothing_of_so_far_and_the_pill_keeps_its_own(self) -> None:
        view = a_view()
        view["pill"] = {"level": "medium", "source": "analysis", "so_far": True}
        view["so_far"] = False
        adapted = terminal_reading.adapt(view)
        self.assertFalse(adapted.so_far)
        self.assertTrue(adapted.level_so_far)
        row = {"harness": "claude", "sid": "abc"}
        out = "\n".join(terminal_reading.render(row, {}, adapted, adopted=None, again_hint=""))
        self.assertNotIn("So far:", out)
        self.assertIn("Level: Slightly off course so far", out)

    def test_a_person_reads_a_supported_medium_from_the_recorded_server_in_the_terminal(
        self,
    ) -> None:
        path = RECORDED_CONTEXT.with_name("context-focused-drift-medium.json")
        self.assertTrue(path.is_file(), "the second server recording must exist")
        recorded = json.loads(path.read_text(encoding="utf-8"))["response"]["body"]
        found = terminal_drift.view_of(recorded, "claude", "a1b2c3d4")
        self.assertIsNotNone(found)
        assert found is not None
        expected = json.loads((ROOT / "frontend/test/fixtures/terminal-wording.json").read_text())
        self.assertEqual(expected["mediumView"], found)
        self.assertEqual({"level": "medium", "source": "analysis", "so_far": True}, found["pill"])
        self.assertFalse(found["analysis"]["withheld"])
        adapted = terminal_reading.adapt(found)
        out = "\n".join(
            terminal_reading.render(
                {"harness": "claude", "sid": "a1b2c3d4"}, {}, adapted, adopted=None, again_hint=""
            )
        )
        self.assertIn("Level: Slightly off course", out)

    def test_the_recorded_server_row_reads_through_adapt_and_render(self) -> None:
        # The fixture is layer B's own recorded response, so this stays bound to what is published.
        recorded = json.loads(RECORDED_CONTEXT.read_text(encoding="utf-8"))["response"]["body"]
        found = terminal_drift.view_of(recorded, "claude", "a1b2c3d4")
        self.assertIsNotNone(found)
        assert found is not None
        self.assertIn("so_far", found)
        adapted = terminal_reading.adapt(found)
        self.assertEqual("", adapted.malformed)
        self.assertEqual(found["so_far"] is True, adapted.so_far)
        row = {"harness": "claude", "sid": "a1b2c3d4"}
        out = "\n".join(terminal_reading.render(row, {}, adapted, adopted=None, again_hint=""))
        self.assertIn("Outcome lines:", out)
        self.assertEqual(adapted.so_far, terminal_reading.SO_FAR_LINE in out)
        # The recorded reading is held at not_enough, which the page draws no level for.
        self.assertEqual("not_enough", found["analysis"]["level"])
        self.assertNotIn("Level:", out)


if __name__ == "__main__":
    unittest.main()
