"""The panel and badge contracts across the real loopback boundary."""

from __future__ import annotations

import dataclasses
import http.client
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast
from unittest import mock

from compass_runtime import (
    aggregate,
    analyze_capacity,
    annotation_discard,
    annotation_file,
    annotation_locks,
    annotation_prompts,
    annotation_readings,
    annotation_records,
    annotation_words,
    board_rows,
    codex_holds,
    drift_evidence,
    drift_steps,
    drift_view,
    events,
    focused_context,
    focused_reading,
    guarded_model,
    harness_registry,
    lane_permission,
    levels,
    live_lease,
    message_events,
    model_runners,
    observation,
    paseo,
    project_context,
    reading,
    reading_evidence,
    reading_ledger,
    reading_policy,
    reading_records,
    reading_route,
    reading_slot,
    reading_wording,
    record_pages,
    row_progress,
    semantic_history,
    sessions,
    terminal_drift,
    terminal_reading,
    tool_entries,
    transcript_lookup,
    transcript_words,
    transcripts,
    turns,
    unasked,
)
from compass_runtime import (
    annotations as annotation_store,
)
from compass_runtime.collectors import claude, codex
from compass_runtime.config import build_runtime_config
from compass_runtime.state import build_runtime_state

from . import test_codex as codex_fixture
from . import test_drift_view as drift_fixture
from . import test_terminal_drift as terminal_fixture
from . import test_unasked_spend_caps as caps
from .reading_pins import cli_on_path, named_machine
from .support import RuntimeTestCase, make_server, serve_until_closed
from .test_analysis_result import _reading, _RowProgress, _unverifiable
from .test_analyze_diagnostics import diagnostic
from .test_claude_checks import SID, START
from .test_codex_checks import Rollout
from .test_drift_views_published import _context, _payload, _row
from .test_live_estimate import GOAL
from .test_live_lease_http import LeaseRoute, _EndedSource
from .test_slash_command_direction import prompt_command

if TYPE_CHECKING:
    from collections.abc import Callable

FIXTURE = Path(__file__).parent / "fixtures" / "paseo-session-v1.json"
FULL = "abcde123-1234-4234-abcd-0123456789ab"


def card_words(words: dict[str, Any], name: str, harness: str = "claude") -> dict[str, Any]:
    """The panel card's step: the panel's words, and the level note where no check shows the
    work done on a harness that gets a level."""
    step = dict(words["panel"][name])
    if name == "moreWork":
        step["kind"] = "wait"
    if name == "excerptGoal":
        step["kind"] = "edit-goal"
    if name == "resumeAi":
        step["kind"] = "resume-ai"
    if name == "checkFirst":
        step["kind"] = "check-progress"
    note = words["panelLevelNote"]
    if harness != "codex" and name in note["steps"]:
        step["sentence"] = f"{step['sentence']} {note['sentence']}"
    return step


STEPS_PANEL_RUN_LINE = (
    "Run a check that shows this line is done (a test, lint or build), then check progress again."
)

# The paseo-steps.json cases whose panel step departs from the board card's. The board offers
# a separate done line; the panel saves none, so its goal is the one line and the reading's
# reason chooses the step. The goal row then repeats the card and says nothing.
PANEL_DEPARTURES: dict[str, dict[str, Any]] = {
    name: {"step": "runCheck", "control": "check-progress", "lines": {}}
    for name in ("no-lines", "retried-no-lines")
}

CONTINUE_STEP = {
    "kind": "continue-session",
    "sentence": "Ask the agent to continue in the Paseo composer.",
    "control": None,
}

SHORT = FULL[:8]
PANEL = "/api/paseo/session?harness=claude&sid="
BATCH = "/api/paseo/checks?session="
KEY = f"claude:{SHORT}"


def board() -> dict[str, Any]:
    data = _payload(
        _row(
            "claude",
            SHORT,
            resume_id=FULL,
            state="working",
            state_detail="Checking",
            annotation_goal_source="typed",
            annotation_binding_why="why:prefix",
            reading_eligibility={"sentence": "why:wait"},
            title="unrelated text",
        ),
        _row("codex", FULL, resume_id=FULL, state="idle", annotation_goal_source="typed"),
    )
    data["explanations"] = {"why:prefix": "Goals share a prefix.", "why:wait": "Ready soon."}
    data["reading_check"] = "passed"
    data["reading"] = {"limit": 100, "used": 2, "reason": ""}
    data["reading_routes"]["claude"].update(
        model="test",
        disclosure="Sent to Claude.",
        disclosure_parts=["Sent to Claude."],
        words_destination="example",
        destination="example",
        notice_due=False,
        reason="",
    )
    data["reading_routes"]["codex"].update(
        model="test",
        disclosure="Sent to Claude.",
        disclosure_parts=["Sent to Claude."],
        words_destination="example",
        destination="example",
        notice_due=True,
        reason="fallback",
    )
    data["reading_jobs"] = {
        KEY: {
            "id": "job",
            "phase": "reading",
            "phase_at": 150,
            "started_at": 120,
            "cancelling": False,
            "steps": [{"phase": "reading", "text": "Checking"}],
            "notice": {"provider": "claude", "at": 120},
        }
    }
    capacity = analyze_capacity.Admission("codex", "unknown", "", requested_maximum=524288)
    capacity("0123456789")
    data["sessions"][1]["annotation_reading_diagnostic"] = {
        **diagnostic(),
        "capacity": capacity.measurement,
    }
    return data


def entry(harness: str, sid: str) -> dict[str, Any]:
    return {
        "harness": harness,
        "sid": sid,
        "revisions": [
            {
                "goal": "Plan",
                "n": 1,
                "at": 10,
                "lines": [],
                "goal_source": "first-prompt",
                "goal_source_at": 5,
            },
            {
                "goal": "Plan",
                "n": 2,
                "at": 20,
                "lines": [],
                "goal_source": "first-prompt",
                "goal_source_at": 5,
            },
            {"goal": "Ship the queue", "n": 3, "at": 100, "lines": []},
        ],
    }


class PaseoTest(RuntimeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.server = make_server()
        self.app = self.server.application
        self.app.clock = lambda: 1000
        self.data = board()
        self.entries = (entry("claude", SHORT), entry("codex", FULL))
        self.enterContext(mock.patch.object(annotation_file, "active", return_value=self.entries))
        self.collect = self.enterContext(
            mock.patch.object(
                self.app,
                "collect_json",
                side_effect=lambda **_: ((1, 1), json.dumps(self.data).encode()),
            )
        )
        self.context = self.enterContext(
            mock.patch.object(
                project_context, "collect", side_effect=lambda *_, focus, **__: _context(*focus)
            )
        )
        self.record = self.enterContext(
            mock.patch.object(focused_context, "_record_page", side_effect=self.page)
        )
        self.enterContext(
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=None)
        )
        self.enterContext(
            mock.patch.object(focused_context, "_live_leases")
        ).return_value.state.return_value = {"on": True}
        self.stored_work = self.enterContext(
            mock.patch.object(
                focused_reading,
                "stored_work",
                return_value={
                    "analysis_levels": [
                        {
                            "harness": "claude",
                            "sid": SHORT,
                            "read_at": 200,
                            "revision_read": 3,
                            "level": "high",
                            "reasons": ["departure"],
                        }
                    ]
                },
            )
        )
        thread = serve_until_closed(self.server)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    @staticmethod
    def page(_app: Any, _rows: Any, harness: str, sid: str, **_kwargs: Any) -> dict[str, Any]:
        fact = _context(harness, sid)["semantic"]["facts"][0]
        return {
            "state": "ok",
            "entries": [
                {
                    **fact,
                    "ordinal": 41,
                    "subject": "Checking storage",
                    "result": "failed",
                    "agent_words": "private",
                },
                {**fact, "fact_id": "other", "subject": "uncited"},
            ],
        }

    def get(self, path: str) -> tuple[int, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if raw.startswith(b"{") else raw[:80]
        finally:
            conn.close()

    def publish(self, *, all_rows: bool = False, age: int = 0) -> None:
        self.app.snapshot.publish(
            (self.app.config.window_hours, all_rows),
            json.dumps(self.data).encode(),
            now=self.app.clock() - age,
        )

    @staticmethod
    def readings() -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]]:
        """The records mounted by paseoSteps.test.tsx, including the work rows behind the card."""
        matrix = json.loads(
            (terminal_fixture.ROOT / "frontend/test/fixtures/paseo-steps.json").read_text()
        )
        base = matrix["base"]
        cases = []
        for case in matrix["cases"]:
            data = base | case
            row = base["row"] | case.get("row", {})
            row["annotation_assessment"] = (
                None if case.get("unchecked") else base["assessment"] | case.get("assessment", {})
            )
            board = {
                "sessions": [row],
                "annotate": True,
                "generated": 1000,
                "reading_routes": data["routes"],
                "reading": data["reading"],
                "reading_check": "accepted",
            }
            context = {
                "semantic": {"facts": data["facts"]},
                "sources": {"work": dict(data["work"])},
            }
            view = drift_view.derive(*row_progress.derive_inputs(row, board), context, [])
            context["sources"]["work"]["drift_views"] = [view]
            cases.append((case, row, board, context))
        return cases

    def test_a_reader_gets_a_step_for_the_level_the_panel_shows(self) -> None:
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()["panel"]
        for reason, level, step in (
            ("claim-contradicted", "medium", "askToShow"),
            ("failed-check", "high", "fixCheck"),
            ("pass-then-write", "medium", "rerunCheck"),
            ("departure", "medium", "steerBack"),
            ("floor-met", "none_or_low", None),
        ):
            with self.subTest(reason=reason):
                view = {
                    "pill": {"source": "analysis", "level": level},
                    "analysis": {"level": level, "reasons": [reason]},
                    "lines": [],
                }
                body = paseo.panel(
                    self.app,
                    self.data,
                    self.data["sessions"][0],
                    {"sources": {"work": {"drift_views": [view]}}},
                    {"entries": []},
                    None,
                )
                self.assertEqual(words[step] if step else None, body["next_step"])

    def test_a_reader_can_look_up_every_level_reason_in_the_panel_contract(self) -> None:
        contract = (terminal_fixture.ROOT / "docs/design-paseo-plugin.md").read_text()
        tokens = contract.partition("### Panel reason tokens\n")[2].lstrip().partition("\n\n")[0]
        self.assertCountEqual(levels.REASONS, tokens.split("`")[1::2])

    def test_a_reader_can_check_work_without_a_passing_test(self) -> None:
        self.data["sessions"][0]["annotation_assessment"] = None
        self.data.update(reading_jobs={}, reading_check="accepted")
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()["panel"]
        for level, reasons, step in (
            ("not_enough", None, "moreWork"),
            ("not_enough", ["no-passing-check"], "checkFirst"),
            ("not_enough", ["intent-names-no-folder", "no-passing-check"], "checkFirst"),
            ("not_enough", ["scan-incomplete", "no-passing-check"], "moreWork"),
            ("not_enough", ["intent-names-no-folder"], "moreWork"),
            ("not_enough", ["no-passing-check", "unknown"], "moreWork"),
            ("medium", ["pass-then-write"], "rerunCheck"),
        ):
            with self.subTest(reasons=reasons):
                live = {
                    "harness": "claude",
                    "sid": SHORT,
                    "revision": 3,
                    "level": level,
                    "reasons": reasons,
                }
                context = _context("claude", SHORT)
                context["sources"]["work"]["live_levels"] = [live]
                self.context.side_effect = None
                self.context.return_value = context
                self.app.state.drift_view_cache.clear()
                status, body = self.get(PANEL + SHORT)
                self.assertEqual(200, status)
                expected = dict(words[step])
                if step == "checkFirst":
                    expected["kind"] = "check-progress"
                elif step == "moreWork":
                    expected["kind"] = "wait"
                self.assertEqual(expected, body["next_step"])
                self.assertEqual(reasons, body["drift_view"]["estimate"]["reasons"])
                self.assertEqual(
                    levels.LIVE_SOURCE_LINE, body["drift_view"]["estimate"]["source_line"]
                )

    def test_a_reader_gets_the_monitors_own_step_unless_the_estimate_raised_its_level(self) -> None:
        self.data["sessions"][0]["annotation_assessment"] = None
        self.data.update(reading_jobs={}, reading_check="accepted")
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()["panel"]
        for raised, step in ((True, "fixCheck"), (False, "checkFirst")):
            monitor = {
                "level": "high",
                "floor_applied": raised,
                "fallback": "high",
                "fallback_reasons": ["failed-check"],
            }
            with mock.patch.object(focused_context, "_live_leases") as leases:
                leases.return_value.state.return_value = {"on": True, "level": monitor}
                self.app.state.drift_view_cache.clear()
                body = self.get(PANEL + SHORT)[1]
                expected = dict(words[step])
                if not raised:
                    expected["kind"] = "check-progress"
                self.assertEqual(expected, body["next_step"])
                self.assertNotIn("source_line", body["drift_view"]["estimate"])

    def test_a_reader_sees_the_first_check_refusal_with_or_without_a_monitor_level(self) -> None:
        row = self.data["sessions"][0]
        row["annotation_assessment"] = None
        self.data.update(reading_jobs={}, reading_check="passed")
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()["panel"]
        ready = {"ok": True, "reason": None, "until": None, "sentence": None}
        held = {"ok": False, "reason": "settling", "until": 1001, "sentence": "Still settling."}
        unobservable = {
            "ok": False,
            "reason": "unobservable",
            "until": None,
            "sentence": "No events.",
        }
        paused = {"reason": "model-calls-paused"}
        capped = {"reason": "daily-cap", "retry_at": 2000}
        for monitor in (None, {"level": "high", "floor_applied": False}):
            with mock.patch.object(focused_context, "_live_leases") as leases:
                leases.return_value.state.return_value = {"on": bool(monitor), "level": monitor}
                for provider, policy, eligibility, kind, sentence in (
                    (None, paused, held, None, words["noReader"]["sentence"]),
                    (None, paused, ready, None, words["noReader"]["sentence"]),
                    ("claude", paused, ready, "resume-ai", "Resume AI use on the Compass board."),
                    (
                        "claude",
                        {"reason": "run-disabled"},
                        ready,
                        "restart-model-calls",
                        terminal_drift.MODEL_OFF,
                    ),
                    ("claude", capped, ready, "wait", "Daily check limit reached."),
                    ("claude", {}, held, "wait", "Ready in a few seconds."),
                    (
                        "claude",
                        {},
                        unobservable,
                        "wait",
                        "This agent sends no events, so Check progress opens only while it runs.",
                    ),
                    ("claude", capped, held, "wait", "Ready in a few seconds."),
                    ("claude", {}, ready, "check-progress", words["checkFirst"]["sentence"]),
                ):
                    with self.subTest(monitor=monitor, provider=provider, policy=policy, kind=kind):
                        self.data["reading_routes"]["claude"]["provider"] = provider
                        self.data["reading"] = policy
                        row["reading_eligibility"] = eligibility
                        self.app.state.drift_view_cache.clear()
                        body = self.get(PANEL + SHORT)[1]
                        expected = {"sentence": sentence, "control": None}
                        if kind:
                            expected["kind"] = kind
                        self.assertEqual(expected, body["next_step"])
                        self.assertEqual(policy.get("retry_at"), body.get("retry_at"))
                        expected_eligibility = eligibility
                        if eligibility["ok"] and kind != "check-progress":
                            expected_eligibility = {**ready, "ok": False, "sentence": sentence}
                        self.assertEqual(
                            expected_eligibility, body["session"]["reading_eligibility"]
                        )

    def test_a_reader_can_check_at_the_end_of_settling_only_if_the_other_gates_pass(self) -> None:
        row = self.data["sessions"][0]
        row["annotation_assessment"] = None
        self.data["reading_jobs"] = {}
        context: dict[str, Any] = {"sources": {"work": {"drift_views": [{"lines": []}]}}}
        build_refusal = (
            "Progress checks are unavailable in this build because the required accuracy "
            "check has not been recorded. It waits on a later release. Nothing in this "
            "panel lifts it."
        )
        check = "Check progress to read the record against your goal."
        resume = "Resume AI use on the Compass board."
        for until, policy, gate, kind, sentence in (
            (1001, {}, "passed", "wait", "Ready in a few seconds."),
            (None, {}, "passed", "wait", "Ready in a few seconds."),
            (1000, {}, "accepted", "check-progress", check),
            (999, {}, "passed", "check-progress", check),
            (999, {"reason": "model-calls-paused"}, "passed", "resume-ai", resume),
            (999, {"reason": "daily-cap"}, "passed", "wait", "Daily check limit reached."),
            (999, {}, "not-run", "wait", build_refusal),
            (999, None, "not-run", "wait", terminal_drift.MODEL_UNREAD),
            (999, {}, None, "wait", build_refusal),
        ):
            with self.subTest(until=until, policy=policy, gate=gate):
                self.data["reading"] = policy
                if gate is None:
                    self.data.pop("reading_check", None)
                else:
                    self.data["reading_check"] = gate
                held = {
                    "ok": False,
                    "reason": "settling",
                    "until": until,
                    "sentence": "Still settling.",
                }
                row["reading_eligibility"] = held.copy()
                self.app.clock = mock.Mock(side_effect=[1000, 1001])
                body = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)
                self.assertEqual(
                    {"kind": kind, "sentence": sentence, "control": None}, body["next_step"]
                )
                expected = held
                if until is not None and until <= 1000:
                    allowed = kind == "check-progress"
                    expected = {
                        "ok": allowed,
                        "reason": None,
                        "until": None,
                        "sentence": None if allowed else sentence,
                    }
                self.assertEqual(expected, body["session"]["reading_eligibility"])
                self.assertEqual(held, row["reading_eligibility"])
                self.app.clock.assert_called_once_with()

    def test_a_reader_can_check_each_card_as_soon_as_settling_ends(self) -> None:
        self.stored_work.return_value["analysis_levels"][0]["reasons"] = ["reading-malformed"]
        ready = {"ok": True, "reason": None, "until": None, "sentence": None}
        for card in ("low", "stored", "fallback"):
            monitor = {
                "level": "none_or_low" if card == "low" else "high",
                "floor_applied": card == "fallback",
                "fallback_reasons": ["reading-malformed"],
            }
            with mock.patch.object(focused_context, "_live_leases") as leases:
                leases.return_value.state.return_value = {"on": card != "stored", "level": monitor}
                for until, gate in (
                    (999, "passed"),
                    (1000, "accepted"),
                    (1001, "passed"),
                    (None, "passed"),
                ):
                    with self.subTest(card=card, until=until):
                        self.data = board()
                        self.data.update(reading_jobs={}, reading_check=gate)
                        row = self.data["sessions"][0]
                        if card != "stored":
                            row["annotation_assessment"] = None
                        held = {
                            "ok": False,
                            "reason": "settling",
                            "until": until,
                            "sentence": "Still settling.",
                        }
                        row["reading_eligibility"] = held.copy()
                        self.app.state.drift_view_cache.clear()
                        body = self.get(PANEL + SHORT)[1]
                        allowed = until is not None and until <= 1000
                        self.assertEqual(
                            ready if allowed else held, body["session"]["reading_eligibility"]
                        )
                        self.assertEqual(held, row["reading_eligibility"])
                        if card == "low":
                            self.assertIsNone(body["next_step"])
                        else:
                            self.assertEqual(
                                "check-progress" if allowed else None, body["next_step"]["control"]
                            )

    def test_a_reader_sees_why_a_check_is_blocked_even_without_a_next_step(self) -> None:
        self.data["reading_jobs"] = {}
        row = self.data["sessions"][0]
        build = (
            "Progress checks are unavailable in this build because the required accuracy "
            "check has not been recorded. It waits on a later release. Nothing in this "
            "panel lifts it."
        )
        for source, level in (
            ("monitor", "none_or_low"),
            ("analysis", "high"),
            ("monitor", "high"),
        ):
            view = {
                "lines": [],
                "pill": {"source": source, "level": level},
                "analysis": {"reasons": ["reading-malformed"]},
                "estimate": {"reasons": ["reading-malformed"]},
            }
            context = {"sources": {"work": {"drift_views": [view]}}}
            for policy, gate, sentence in (
                ({}, "not-run", build),
                (None, "passed", terminal_drift.MODEL_UNREAD),
                (None, "not-run", terminal_drift.MODEL_UNREAD),
                ({"reason": "daily-cap", "retry_at": 2000}, "passed", "Daily check limit reached."),
            ):
                with self.subTest(source=source, level=level, policy=policy, gate=gate):
                    self.data.update(reading=policy, reading_check=gate)
                    row["reading_eligibility"] = {
                        "ok": True,
                        "reason": None,
                        "until": None,
                        "sentence": None,
                    }
                    self.app.clock = mock.Mock(side_effect=[1000, 1001])
                    body = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)
                    self.app.clock.assert_called_once_with()
                    self.assertEqual((policy or {}).get("retry_at"), body.get("retry_at"))
                    if level == "high":
                        self.assertEqual(
                            {"kind": "wait", "sentence": sentence, "control": None},
                            body["next_step"],
                        )
                    else:
                        self.assertIsNone(body["next_step"])
                    self.assertEqual(
                        {"ok": False, "reason": None, "until": None, "sentence": sentence},
                        body["session"]["reading_eligibility"],
                    )

    def test_a_reader_keeps_edit_goal_but_sees_no_blocked_retry_on_the_card_or_lines(self) -> None:
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()
        for case, row, board, context in self.readings():
            name = case["name"]
            if name not in ("zero-span", "held", "changed", "vague"):
                continue
            if name == "zero-span":
                # Without a scan count neither the goal nor the saved line can suggest a test.
                semantic = context["semantic"]
                semantic["facts"] = [f for f in semantic["facts"] if f["type"] != "tool_report"]
                work = context["sources"]["work"]
                work["tool_reports"] = []
                work["drift_views"] = [
                    drift_view.derive(*row_progress.derive_inputs(row, board), context, [])
                ]
            for policy, kind, sentence in (
                ({"reason": "daily-cap", "retry_at": 2000}, "wait", "Daily check limit reached."),
                ({"reason": "run-disabled"}, "restart-model-calls", terminal_drift.MODEL_OFF),
            ):
                with self.subTest(card=name, policy=policy):
                    board["reading"] = policy
                    body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                    self.assertEqual(policy.get("retry_at"), body.get("retry_at"))
                    self.assertEqual(
                        {"ok": False, "reason": None, "until": None, "sentence": sentence},
                        body["session"]["reading_eligibility"],
                    )
                    expected = (
                        card_words(words, "rewriteGoal")
                        if name == "vague"
                        else {"kind": kind, "sentence": sentence, "control": None}
                    )
                    self.assertEqual(expected, body["next_step"])
                    if name == "zero-span":
                        self.assertEqual({}, body["line_steps"])
                        self.assertNotIn("Check progress again", json.dumps(body))
                    if name == "held":
                        self.assertEqual("model-failed", row["annotation_reading_withheld_reason"])
                        self.assertTrue(body["drift_view"]["latest_check_withheld"])
                        self.assertIn("line_1", body["line_steps"])
                        self.assertIn("Run a check", body["line_steps"]["line_1"]["sentence"])

    def test_a_reader_knows_why_an_unpublished_route_blocks_checks_and_keeps_other_advice(
        self,
    ) -> None:
        for case, row, board, context in self.readings():
            if case["name"] not in ("no-route", "changed"):
                continue
            with self.subTest(card=case["name"]):
                board["reading_routes"] = {}
                body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                self.assertEqual(
                    {
                        "ok": False,
                        "reason": None,
                        "until": None,
                        "sentence": terminal_drift.ROUTE_UNREAD,
                    },
                    body["session"]["reading_eligibility"],
                )
                if case["name"] == "changed":
                    self.assertEqual(
                        {"kind": "wait", "sentence": terminal_drift.ROUTE_UNREAD, "control": None},
                        body["next_step"],
                    )
                else:
                    self.assertIn("Fix the failing check", body["next_step"]["sentence"])

    def test_a_reader_can_edit_an_empty_goal_before_or_after_a_check(self) -> None:
        row = self.data["sessions"][0]
        row["annotation_goal"] = ""
        self.data["reading_jobs"] = {}
        for saved in (True, False):
            with self.subTest(saved=saved):
                view: dict[str, Any] = {"lines": [], "reading": saved}
                if saved:
                    view["stale"] = {"kind": "intent"}
                else:
                    row["annotation_assessment"] = None
                context = {"sources": {"work": {"drift_views": [view]}}}
                body = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)
                eligibility = body["session"]["reading_eligibility"]
                self.assertFalse(eligibility["ok"])
                self.assertIn("Edit goal", eligibility["sentence"])
                self.assertEqual("goal-editor", body["next_step"]["control"])

    def test_a_reader_sees_annotations_off_even_without_a_reader_installed(self) -> None:
        self.data["annotate"] = False
        row = self.data["sessions"][0]
        for provider in ("claude", None):
            with self.subTest(provider=provider):
                self.data["reading_routes"]["claude"]["provider"] = provider
                body = paseo.panel(
                    self.app,
                    self.data,
                    row,
                    {"sources": {"work": {"drift_views": [{"lines": []}]}}},
                    {"entries": []},
                    None,
                )
                self.assertEqual(
                    "Annotations are off for this run. Start without --no-annotations to type a goal and an expected output here.",
                    body["session"]["reading_eligibility"]["sentence"],
                )

    def test_a_withheld_check_offers_resume_only_while_paused(self) -> None:
        self.data["reading_jobs"] = {}
        self.data["sessions"][0].update(
            annotation_reading_withheld="Check stopped.",
            annotation_reading_withheld_at=990,
            annotation_reading_withheld_reason="model-failed",
        )
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()
        for paused, name in ((False, "tryAgain"), (True, "resumeAi")):
            with self.subTest(paused=paused):
                self.data["reading"]["off"] = paused
                body = self.get(PANEL + SHORT)[1]
                self.assertTrue(body["drift_view"]["latest_check_withheld"])
                self.assertEqual(card_words(words, name), body["next_step"])

    def test_a_reader_sees_when_the_rolling_limit_lifts(self) -> None:
        self.data["reading"].update(reason="daily-cap", used=100, retry_at=87400.5)
        self.assertEqual(87400.5, self.get(PANEL + SHORT)[1]["retry_at"])
        self.data["reading"]["reason"] = "model-calls-paused"
        self.assertNotIn("retry_at", self.get(PANEL + SHORT)[1])
        # An unknown lift time publishes no time rather than a null one.
        self.data["reading"].update(reason="daily-cap", retry_at=None)
        self.assertNotIn("retry_at", self.get(PANEL + SHORT)[1])

    def test_a_reader_can_distinguish_disabled_goals_from_an_unreadable_store(self) -> None:
        self.data["annotate"] = False
        body = self.get(PANEL + SHORT)[1]
        self.assertIs(body["goals_off"], True)
        self.assertEqual("", body["annotate_unreadable"])
        self.data.update(annotate=True, annotate_unreadable=annotation_words.STORE_UNREADABLE)
        body = self.get(PANEL + SHORT)[1]
        self.assertFalse(body.get("goals_off"))
        self.assertEqual(annotation_words.STORE_UNREADABLE, body["annotate_unreadable"])
        # A board that never said goals are off has not turned them off.
        self.data.pop("annotate")
        self.assertFalse(self.get(PANEL + SHORT)[1].get("goals_off"))

    def test_a_reader_retries_a_withheld_check_on_an_idle_turn(self) -> None:
        row, board, context = next(
            (r, b, c) for case, r, b, c in self.readings() if case["name"] == "mixed"
        )
        row["annotation_assessment"]["scope"] = "last-turn"
        row.update(state="idle", ended_at=None)
        work = context["sources"]["work"]
        view = work["drift_views"][0]
        work["analysis_levels"][0]["reasons"] = ["outcome-not-reached"]
        view["analysis"]["reasons"] = ["outcome-not-reached"]
        view["lines"] = []
        page: dict[str, Any] = {"entries": []}
        args = (self.app, board, row, context, page, None)
        self.assertEqual("continue-session", paseo.panel(*args)["next_step"]["kind"])
        row.update(
            annotation_reading_withheld="Failed",
            annotation_reading_withheld_at=1001,
            annotation_reading_withheld_reason="model-failed",
        )
        view["latest_check_withheld"] = True
        body = paseo.panel(*args)
        self.assertEqual("Check progress again to try once more.", body["next_step"]["sentence"])
        self.assertEqual("check-progress", body["next_step"]["control"])
        self.assertEqual({}, body["line_steps"])

    def test_a_reader_gets_no_actions_when_the_goal_store_is_unreadable(self) -> None:
        row, board, context = next(
            (r, b, c) for case, r, b, c in self.readings() if case["name"] == "mixed"
        )
        page: dict[str, Any] = {"entries": []}
        args = (self.app, board, row, context, page, None)
        self.assertIn("goal", paseo.panel(*args)["line_steps"])
        board["annotate_unreadable"] = annotation_words.STORE_UNREADABLE
        body = paseo.panel(*args)
        self.assertIsNone(body["next_step"])
        self.assertEqual({}, body["line_steps"])

    def test_a_reader_knows_when_to_ask_the_agent_to_continue(self) -> None:
        row, board, context = next(
            (r, b, c) for case, r, b, c in self.readings() if case["name"] == "mixed"
        )
        work = context["sources"]["work"]
        missed = ["outcome-not-reached"]
        for scope, state, end, reasons, kind, words in (
            ("last-turn", "idle", None, missed, "continue-session", "Paseo composer"),
            ("last-turn", "needs_input", None, missed, "answer-session", "respond there"),
            ("last-turn", "idle", 1000, missed, "review-result", "ended session"),
            ("last-turn", "needs_input", 1000, missed, "review-result", "ended session"),
            ("last-turn", "working", None, missed, "wait", "Let the session"),
            ("last-turn", "unknown", None, missed, "wait", "Let the session"),
            ("mid-flight", "idle", None, missed, "wait", "Let the session"),
            ("last-turn", "idle", None, [*missed, "other"], "wait", "Let the session"),
        ):
            with self.subTest(scope=scope, state=state, end=end, reasons=reasons):
                row["annotation_assessment"]["scope"] = scope
                row.update(state=state, ended_at=end)
                work["analysis_levels"][0]["reasons"] = reasons
                work["drift_views"][0]["analysis"]["reasons"] = reasons
                step = paseo.panel(self.app, board, row, context, {"entries": []}, None)[
                    "next_step"
                ]
                self.assertEqual(kind, step.get("kind"))
                self.assertIn(words, step["sentence"])
                if kind != "wait":
                    self.assertIsNone(step["control"])
        work["analysis_levels"][0]["reasons"] = missed
        work["drift_views"][0]["analysis"]["reasons"] = missed
        row["declared_native_state"] = {"state": "working", "active": True, "state_detail": ""}
        for scope, level, native in (
            ("last-turn", "not_enough", "working"),
            ("final", "not_enough", "idle"),
            ("last-turn", "high", "idle"),
            ("last-turn", None, "idle"),
        ):
            with self.subTest(scope=scope, level=level):
                row["annotation_assessment"]["scope"] = scope
                row["declared_native_state"]["state"] = native
                work["drift_views"][0]["analysis"]["level"] = level
                step = paseo.panel(self.app, board, row, context, {"entries": []}, None)[
                    "next_step"
                ]
                self.assertNotEqual("continue-session", step.get("kind"))

    def test_a_reader_never_gets_continue_for_a_failed_check_or_an_unplaced_line(self) -> None:
        row, board, context = next(
            (r, b, c) for case, r, b, c in self.readings() if case["name"] == "mixed"
        )
        work = context["sources"]["work"]
        view = work["drift_views"][0]
        view["lines"] = [{"key": "goal", "state": "not-reached", "cites": [], "numbers": []}]
        view["analysis"]["reasons"] = ["outcome-not-reached"]
        published = work["analysis_levels"][0]
        published["reasons"] = ["outcome-not-reached"]
        for level, result in (("not_enough", "failed"), ("high", "passed"), (None, "passed")):
            with self.subTest(level=level):
                context["semantic"]["facts"][1]["result"] = result
                published["level"] = level
                step = paseo.panel(self.app, board, row, context, {"entries": []}, None)[
                    "next_step"
                ]
                self.assertNotEqual("continue-session", step.get("kind"))

    def test_a_reader_can_name_a_recorded_tracker_result_when_only_messages_support_it(
        self,
    ) -> None:
        case = drift_fixture.TheServedViewWithholdsWhatThePageWithholdsTest().case()
        row, board, context = case["session"], case["payload"], case["context"]
        row["annotation_goal"] = "File a tracker issue"
        raw = row["annotation_assessment"]
        goal = raw["criteria"]["goal"]
        goal.update(
            result=reading_wording.RESULT_CONSISTENT, detail="", clause=row["annotation_goal"]
        )
        work = context["sources"]["work"]
        work["analysis_levels"][0].update(level="not_enough", reasons=["line-not-shown-by-a-check"])
        scan = dict.fromkeys((*levels.SCAN_KEYS, "ci_passed", "ci_failed", "ci_not_recorded"), 0)
        work["tool_reports"] = [dict(scan, harness="claude", sid="s1")]
        for source, result, count, kind in (
            ("typed", reading_wording.RESULT_CONSISTENT, 0, "name-result"),
            ("typed", reading_wording.RESULT_CONSISTENT, 1, "name-result"),
            ("excerpt", reading_wording.RESULT_CONSISTENT, 0, "edit-goal"),
            ("unroomed", reading_wording.RESULT_CONSISTENT, 0, "edit-goal"),
            ("typed", reading_wording.RESULT_UNVERIFIABLE, 0, "name-result"),
            ("typed", reading_wording.RESULT_UNVERIFIABLE, 1, None),
        ):
            with self.subTest(source=source, result=result, count=count):
                goal["result"] = result
                raw["coverage"] = {
                    "goal_source": source,
                    "tail_truncated": False,
                    "tail_start": None,
                    "unlisted": 0,
                    "unread_checks": 0,
                }
                work["tool_reports"][0]["check_runs"] = count
                work["drift_views"] = [drift_fixture.view(case)]
                body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                step = body["next_step"]
                messages = result == reading_wording.RESULT_CONSISTENT and source == "typed"
                self.assertEqual(messages, body.get("goal_messages_only", False))
                self.assertEqual(
                    messages, body.get("explanation") == drift_steps.GOAL_MESSAGES_ONLY
                )
                self.assertEqual(kind, step.get("kind"))
                self.assertEqual({}, body["line_steps"])
                if kind is None:
                    self.assertIn("such as a passing test", step["sentence"])
                else:
                    self.assertEqual("goal-editor", step["control"])
                    self.assertNotIn("test", step["sentence"])
                    if kind == "name-result":
                        self.assertIn("a created issue", step["sentence"])
                        self.assertIn("recorded evidence of the outcome before", step["sentence"])
                    else:
                        self.assertIn("only an excerpt", step["sentence"])

        goal["result"] = reading_wording.RESULT_CONSISTENT
        board["reading"] = {"off": True}
        work["tool_reports"][0]["check_runs"] = 1
        work["drift_views"] = [drift_fixture.view(case)]
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertEqual(drift_steps.GOAL_MESSAGES_ONLY, body["explanation"])
        self.assertEqual("name-result", body["next_step"].get("kind"))
        self.assertEqual("goal-editor", body["next_step"]["control"])
        self.assertIn("name a recorded result", body["next_step"]["sentence"])
        board["reading"] = {}

        goal.update(result=reading_wording.RESULT_CONSISTENT, cites=["m1", "missing"])
        for scan_count in (None, 0, 1):
            with self.subTest(mixed_citations=True, count=scan_count):
                work["tool_reports"][0]["check_runs"] = scan_count
                work["drift_views"] = [drift_fixture.view(case)]
                body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                self.assertNotIn("goal_messages_only", body)
                self.assertNotIn("explanation", body)
                self.assertIn("a created issue", body["next_step"]["sentence"])

    def test_a_reader_can_make_room_for_an_unread_check_beside_a_reply(self) -> None:
        case = drift_fixture.TheServedViewWithholdsWhatThePageWithholdsTest().case()
        row, board, context = case["session"], case["payload"], case["context"]
        row.update(annotation_at=145, annotation_goal_saved_at=145)
        raw = row["annotation_assessment"]
        goal = raw["criteria"]["goal"]
        goal.update(result=reading_wording.RESULT_CONSISTENT, detail="")
        work = context["sources"]["work"]
        work["analysis_levels"][0].update(level="not_enough", reasons=["line-not-shown-by-a-check"])
        raw["coverage"] = {
            "goal_source": "typed",
            "tail_truncated": False,
            "tail_start": None,
            "unlisted": 0,
            "unread_checks": 1,
        }
        facts = context["semantic"]["facts"]
        facts.append(dict(facts[0], fact_id="u", type="user_message", by="person:me", at=120))
        for cites in (["u", "m1"], ["m1", "missing"], ["m1"]):
            with self.subTest(unread=True, cites=cites):
                goal["cites"] = cites
                work["drift_views"] = [drift_fixture.view(case)]
                self.assertEqual("raisePrompt", work["drift_views"][0]["check_step"])
                body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                self.assertIn("Raise the Prompt size limit", body["next_step"]["sentence"])

    def test_a_codex_goal_without_checks_gets_no_level_note(self) -> None:
        row = self.data["sessions"][1]
        row["annotation_assessment"]["criteria"]["goal"].update(
            result=reading_wording.RESULT_UNVERIFIABLE, detail="", cites=[]
        )
        context = _context("codex", FULL)
        scan = dict.fromkeys((*levels.SCAN_KEYS, "ci_passed", "ci_failed", "ci_not_recorded"), 0)
        context["sources"]["work"]["tool_reports"] = [
            dict(scan, harness="codex", sid=FULL, check_runs=0)
        ]
        self.context.side_effect = None
        self.context.return_value = context
        status, body = self.get("/api/paseo/session?harness=codex&sid=" + FULL)
        self.assertEqual(200, status)
        self.assertEqual(
            {
                "kind": "name-result",
                "control": "goal-editor",
                "sentence": drift_steps.STEPS["nameResult"]["sentence"],
            },
            body["next_step"],
        )

    def test_a_withheld_retry_keeps_the_current_excerpt_row_read_only(self) -> None:
        row = self.prompt_reading("excerpt")
        row.update(
            annotation_reading_withheld="Failed",
            annotation_reading_withheld_at=250,
            annotation_reading_withheld_reason="claude-timed-out",
        )
        body = self.get(PANEL + SHORT)[1]
        self.assertIsNone(body["drift_view"]["stale"])
        self.assertEqual("Check progress again to try once more.", body["next_step"]["sentence"])
        line = body["line_steps"]["goal"]
        self.assertIn("only an excerpt", line["sentence"])
        self.assertIsNone(line["control"])

    def prompt_reading(self, source: str) -> dict[str, Any]:
        self.data = board()
        self.data["reading_jobs"] = {}
        row: dict[str, Any] = self.data["sessions"][0]
        row["annotation_goal_source"] = "first-prompt"
        raw = row["annotation_assessment"]
        raw.update(goal_source="first-prompt", goal_source_at=90)
        raw["coverage"] = {
            "goal_source": source,
            "tail_truncated": False,
            "tail_start": None,
            "unlisted": 0,
            "unread_checks": 0,
        }
        raw["criteria"]["goal"].update(
            result=reading_wording.RESULT_UNVERIFIABLE,
            why=reading_wording.WHY_NO_WORK_SHOWN,
            detail="",
        )
        row["annotation_assessment"] = annotation_records._assessment(raw, 1000)
        self.assertIsNotNone(row["annotation_assessment"])
        self.enterContext(mock.patch.object(focused_reading, "stored_work", return_value={}))
        return row

    def test_a_replaced_goal_has_no_steps_from_the_old_reading(self) -> None:
        for source in ("excerpt", "unroomed"):
            with self.subTest(source=source):
                row = self.prompt_reading(source)
                current = self.get(PANEL + SHORT)[1]["next_step"]
                self.assertEqual("edit-goal", current["kind"])
                self.assertEqual("goal-editor", current["control"])
                row.update(
                    annotation_goal="Publish the release notes in NEWS.md",
                    annotation_goal_source="typed",
                    annotation_revision=4,
                    annotation_at=280,
                    annotation_goal_saved_at=280,
                )
                status, body = self.get(PANEL + SHORT)
                self.assertEqual(200, status)
                self.assertEqual("intent", body["drift_view"]["stale"]["kind"])
                self.assertEqual("check-progress", body["next_step"]["control"])
                self.assertIn("Check progress again", body["next_step"]["sentence"])
                self.assertEqual({}, body["line_steps"])

    def test_a_reader_gets_the_goal_editor_on_the_card_only(self) -> None:
        row, board, context = next(
            (r, b, c) for case, r, b, c in self.readings() if case["name"] == "no-lines"
        )
        view = context["sources"]["work"]["drift_views"][0]
        view.update(check_step="nameResult", stale={"kind": "work"})
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertEqual("check-progress", body["next_step"]["control"])
        self.assertEqual(
            {"sentence": drift_steps.STEPS["nameResult"]["sentence"], "control": None},
            body["line_steps"]["goal"],
        )
        view["stale"] = None
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertEqual("goal-editor", body["next_step"]["control"])
        self.assertEqual({}, body["line_steps"])

    def test_a_reader_sees_why_a_first_check_cannot_run(self) -> None:
        row = self.data["sessions"][0]
        row["annotation_assessment"] = None
        self.data.update(reading_jobs={}, reading_check="passed")
        live = {
            "harness": "claude",
            "sid": SHORT,
            "revision": 3,
            "level": "not_enough",
            "reasons": ["no-passing-check"],
        }
        context = _context("claude", SHORT)
        work = context["sources"]["work"]
        work["live_levels"] = [live]
        work["live_monitor"] = {"on": True}
        work["drift_views"] = [
            drift_view.derive(*row_progress.derive_inputs(row, self.data), context, [])
        ]
        for policy, kind, words in (
            ({"reason": "daily-cap", "retry_at": 2000}, "wait", "Daily check limit reached"),
            ({"off": True}, "resume-ai", "Resume AI use"),
            ({"reason": "model-calls-paused"}, "resume-ai", "Resume AI use"),
            ({"reason": "run-disabled", "off": True}, "restart-model-calls", "Model calls are off"),
            ({"reason": "store-unavailable", "off": True}, "wait", "Restore access"),
            ({}, "check-progress", "Check progress to read"),
        ):
            with self.subTest(policy=policy):
                self.data["reading"] = policy
                body = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)
                step = body["next_step"]
                self.assertEqual(kind, step.get("kind"))
                self.assertIn(words, step["sentence"])
                self.assertEqual(policy.get("retry_at"), body.get("retry_at"))
                self.assertIsNone(step["control"])
        row["reading_eligibility"] = {
            "ok": False,
            "reason": "settling",
            "sentence": "Still settling.",
        }
        for combined_policy, until, check, kind, sentence in (
            (
                {"reason": "model-calls-paused"},
                1001,
                "passed",
                "resume-ai",
                "Resume AI use on the Compass board.",
            ),
            (
                None,
                999,
                "not-run",
                "wait",
                (
                    "Reading availability has not been read, so no reading can be offered. "
                    "Compass asks again with the next update."
                ),
            ),
        ):
            with self.subTest(policy=combined_policy, until=until):
                self.data.update(reading=combined_policy, reading_check=check)
                row["reading_eligibility"]["until"] = until
                step = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)[
                    "next_step"
                ]
                self.assertEqual({"kind": kind, "sentence": sentence, "control": None}, step)

        self.data["reading"] = {}
        row["reading_eligibility"]["until"] = 999
        self.data["reading_check"] = "not-run"
        step = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)["next_step"]
        self.assertEqual("wait", step.get("kind"))
        self.assertIn("unavailable in this build", step["sentence"])
        self.data["reading"] = {"reason": "store-unavailable"}
        step = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)["next_step"]
        self.assertEqual("wait", step["kind"])
        self.assertIn(
            "Restore access to the Compass store before checking progress.", step["sentence"]
        )
        self.data["reading"] = {}
        self.data["reading_check"] = "accepted"
        step = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)["next_step"]
        self.assertEqual("check-progress", step["kind"])
        self.data["reading_routes"]["claude"]["provider"] = None
        self.data["reading"] = {"reason": "model-calls-paused"}
        step = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)["next_step"]
        self.assertEqual(
            terminal_fixture.ANextStepUnderEveryReasonTest.words()["panel"]["noReader"], step
        )
        work["drift_views"][0]["estimate"]["source"] = "monitor"
        work["live_monitor"]["level"] = {
            "floor_applied": True,
            "fallback_reasons": ["no-passing-check"],
        }
        step = paseo.panel(self.app, self.data, row, context, {"entries": []}, None)["next_step"]
        self.assertEqual("wait", step.get("kind"))

    def test_a_reader_gets_the_rendered_cards_advice_and_only_visible_line_actions(self) -> None:
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()
        for board_case, row, board, context in self.readings():
            # Where the board asks for a done line, the panel's goal is the line (#1492).
            case = board_case | PANEL_DEPARTURES.get(board_case["name"], {})
            with self.subTest(reading=case["name"]):
                body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                # The board's control unless the panel does it in its own goal editor.
                expected = card_words(words, case["step"], row["harness"]) | (
                    {"control": None} if case["control"] == "none" else {}
                )
                self.assertEqual(expected, body["next_step"])
                # A row that would repeat the card's sentence says nothing in the panel (#1477),
                # even though the row carries no control of its own.
                expected_lines = {
                    key: words["panel"][name] | {"control": None}
                    for key, name in case["lines"].items()
                    if words["panel"][name]["sentence"] != expected["sentence"]
                }
                for step in body["line_steps"].values():
                    self.assertNotEqual(expected["sentence"], step["sentence"])
                self.assertEqual(expected_lines, body["line_steps"])
                said = terminal_reading.render(
                    row,
                    board,
                    terminal_reading.adapt(context["sources"]["work"]["drift_views"][0]),
                    adopted=None,
                    again_hint="",
                )
                for key, name in board_case["lines"].items():
                    label = "Goal" if key == "goal" else "Line 1"
                    self.assertTrue(
                        any(
                            label in line and line.endswith("Next step: " + words["steps"][name])
                            for line in said
                        ),
                        said,
                    )

    def test_a_reader_learns_only_when_a_current_above_low_check_cited_no_departure(self) -> None:
        cases = {case["name"]: (row, board, ctx) for case, row, board, ctx in self.readings()}
        row, board, context = cases["no-lines"]
        work = context["sources"]["work"]
        analysis = {
            "harness": "claude",
            "sid": "s1",
            "level": levels.MEDIUM,
            "read_at": 1000,
            "revision_read": 3,
            "reasons": [levels.REASON_LINE_NOT_SHOWN],
        }
        for changes, expected in (
            ({}, True),
            ({"level": levels.HIGH}, True),
            ({"level": levels.EXTREME}, True),
            ({"level": levels.NONE_OR_LOW}, False),
            ({"level": levels.NOT_ENOUGH}, False),
            ({"read_at": 999}, False),
            ({"revision_read": 2}, False),
            ({"sid": "other"}, False),
        ):
            with self.subTest(changes=changes):
                work["analysis_levels"] = [analysis | changes]
                work["drift_views"] = [
                    drift_view.derive(*row_progress.derive_inputs(row, board), context, [])
                ]
                body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                view = body["drift_view"]
                self.assertIsNone(view["pill"])
                if expected or changes.get("level") == levels.NONE_OR_LOW:
                    self.assertTrue(view["analysis"]["withheld"])
                    self.assertEqual(levels.NOT_ENOUGH, view["analysis"]["level"])
                if expected:
                    self.assertIs(body.get("no_departure_cited"), True)
                else:
                    self.assertNotIn("no_departure_cited", body)

        work["analysis_levels"] = [analysis]
        for change in (
            {"annotation_goal_unreadable": True},
            {"annotation_reading_withheld": True, "annotation_reading_withheld_at": 1001},
            {"annotation_assessment": row["annotation_assessment"] | {"evidence_through": 100}},
        ):
            with self.subTest(change=change):
                changed = row | change
                work["drift_views"] = [
                    drift_view.derive(*row_progress.derive_inputs(changed, board), context, [])
                ]
                body = paseo.panel(self.app, board, changed, context, {"entries": []}, None)
                self.assertNotIn("no_departure_cited", body)

        row, board, context = cases["failed-level"]
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertTrue(body["drift_view"]["failed_check"])
        self.assertIn("Fix the failing check", body["next_step"]["sentence"])
        self.assertNotIn("no_departure_cited", body)

    def test_a_panel_reader_is_told_a_check_failed_and_edits_the_goal_in_the_panel(self) -> None:
        cases = {case["name"]: (case, row, board, ctx) for case, row, board, ctx in self.readings()}
        for name in ("failed-level", "failed-codex", "failed"):
            with self.subTest(reading=name):
                _case, row, board, context = cases[name]
                body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
                said = [body["next_step"]["sentence"]]
                said.extend(step["sentence"] for step in body["line_steps"].values())
                self.assertTrue(all("failing check" in sentence for sentence in said), said)
                printed = terminal_reading.render(
                    row,
                    board,
                    terminal_reading.adapt(context["sources"]["work"]["drift_views"][0]),
                    adopted=None,
                    again_hint="",
                )
                steps = [line for line in printed if "Next step:" in line]
                self.assertTrue(steps and all("failing check" in line for line in steps), printed)
        # A later message is the reader's to weigh: the panel never says it changed the goal.
        _case, row, board, context = cases["open"]
        step = paseo.panel(self.app, board, row, context, {"entries": []}, None)["next_step"]
        self.assertEqual(
            {
                "sentence": "You sent a later message. If it changes your goal, edit the goal to "
                "include it. If it doesn't, keep the goal on the Compass board. Then check "
                "progress again.",
                "control": "goal-editor",
            },
            step,
        )
        self.assertNotIn("changed the direction", json.dumps(step))
        # The panel saves no outcome line, so its goal is the line: a reader whose goal already
        # says what done looks like is never asked to say it again, and the goal row adds no
        # second step (#1492).
        _case, row, board, context = cases["no-lines"]
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertEqual(
            {
                "sentence": "Run a check that shows your goal is done (a test, lint or build), "
                "then check progress again. Compass needs recorded evidence of the outcome, such "
                "as a passing test, before it gives a level.",
                "control": "check-progress",
            },
            body["next_step"],
        )
        self.assertEqual({}, body["line_steps"])
        self.assertNotIn("what done looks like", json.dumps(body))
        # Codex gets no level, so the panel never says when Compass gives one.
        row = row | {"harness": "codex"}
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertEqual(
            "Run a check that shows your goal is done (a test, lint or build), then check "
            "progress again.",
            body["next_step"]["sentence"],
        )
        self.assertEqual({}, body["line_steps"])
        # The walkthrough's shape: the level names the line no check showed, and the goal row says
        # its check does not show it. Both are about the goal, so the card says it once.
        _case, row, board, context = cases["no-lines"]
        view = context["sources"]["work"]["drift_views"][0]
        context["sources"]["work"] = context["sources"]["work"] | {
            "analysis_levels": [
                {
                    "harness": "claude",
                    "sid": "s1",
                    "level": "not_enough",
                    "read_at": 1000,
                    "revision_read": 3,
                    "computed_at": 1000,
                    "reasons": ["line-not-shown-by-a-check"],
                    "cites": [],
                }
            ],
            "drift_views": [
                view
                | {"lines": [line | {"why": "check-does-not-show-it"} for line in view["lines"]]}
            ],
        }
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertTrue(
            body["next_step"]["sentence"].startswith("Run a check that shows your goal is done"),
            body["next_step"],
        )
        self.assertEqual({}, body["line_steps"])
        # A saved line keeps the board's step, and the row that says which line it means.
        row = row | {"annotation_line_1": "Tests pass"}
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertTrue(
            body["next_step"]["sentence"].startswith("Run a check that shows this line is done"),
            body["next_step"],
        )
        self.assertEqual(
            {"goal": {"sentence": STEPS_PANEL_RUN_LINE, "control": None}}, body["line_steps"]
        )

    def test_only_a_well_formed_failed_check_is_named_on_a_row(self) -> None:
        def failed() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
            _case, row, board, context = next(
                item for item in self.readings() if item[0]["name"] == "failed"
            )
            return row, board, context

        row, board, context = failed()
        view = drift_view.derive(*row_progress.derive_inputs(row, board), context, [])
        self.assertIs(True, view["failed_check"])
        # A reading this build cannot read, or one that is not a record, names no failure.
        for name, assessment in (
            ("an unknown field", {**row["annotation_assessment"], "future_field": True}),
            ("not a record", "not a record"),
        ):
            with self.subTest(name):
                row, board, context = failed()
                row["annotation_assessment"] = assessment
                view = drift_view.derive(*row_progress.derive_inputs(row, board), context, [])
                self.assertIs(False, view["failed_check"])
        # The terminal takes only a true flag: a string is no failure.
        row, board, context = failed()
        view = drift_view.derive(*row_progress.derive_inputs(row, board), context, [])
        said = terminal_reading.render(
            row,
            board,
            terminal_reading.adapt({**view, "failed_check": "false"}),
            adopted=None,
            again_hint="",
        )
        steps = [line for line in said if "Next step:" in line]
        self.assertTrue(steps, said)
        self.assertFalse(any("failing check" in line for line in steps), steps)

    def test_a_reader_is_asked_about_a_later_message_once(self) -> None:
        # The server's own recording: a cited goal the later messages demote, so its row and the
        # card would both ask about the later message, with the same goal editor.
        def recorded(kind: str) -> dict[str, Any]:
            path = f"frontend/test/fixtures/client-contract/{kind}-focused-drift.json"
            body = json.loads((terminal_fixture.ROOT / path).read_text())["response"]["body"]
            return cast("dict[str, Any]", body)

        board, context = recorded("data"), recorded("context")
        row = next(session for session in board["sessions"] if session["sid"] == "a1b2c3d4")
        view = drift_view.derive(*row_progress.derive_inputs(row, board), context, [])
        context["sources"]["work"]["drift_views"] = [view]
        self.assertEqual("baseline-open", view["lines"][0]["why"])
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertEqual("goal-editor", body["next_step"]["control"])
        self.assertTrue(body["next_step"]["sentence"].startswith("You sent a later message."))
        self.assertNotIn(body["next_step"], body["line_steps"].values())
        # A row whose advice differs from the card keeps it.
        context["sources"]["work"]["drift_views"] = [
            view | {"lines": [view["lines"][0] | {"why": ""}]}
        ]
        body = paseo.panel(self.app, board, row, context, {"entries": []}, None)
        self.assertIn("goal", body["line_steps"])
        self.assertNotEqual(body["next_step"], body["line_steps"]["goal"])

    def test_only_a_reader_with_a_current_vague_goal_is_told_to_save_new_words(self) -> None:
        for case, row, board, context in self.readings():
            if "vague" not in case["name"]:
                continue
            with self.subTest(reading=case["name"]):
                view = context["sources"]["work"]["drift_views"][0]
                said = terminal_reading.render(
                    row, board, terminal_reading.adapt(view), adopted=None, again_hint="Check again"
                )
                if case["name"] == "vague":
                    self.assertEqual(1, sum("Next step:" in line for line in said))
                    self.assertIn('--goal "..." --session HARNESS:ID', " ".join(said))
                else:
                    self.assertIn("Out of date", said)
                    self.assertNotIn('--goal "..." --session HARNESS:ID', " ".join(said))

    def test_a_reader_gets_the_board_and_terminal_step_for_every_abstention(self) -> None:
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()
        row = self.data["sessions"][0]
        row["state"] = "idle"
        row["annotation_line_1"] = "The queue drains"
        line = {"key": "line_1", "state": "cant-tell", "cites": [], "numbers": []}
        view: dict[str, Any] = {
            "reading": True,
            "lines": [line],
            "unsettled": True,
            "check_step": "runCheckLine",
        }
        context = {"sources": {"work": {"drift_views": [view]}}}

        def panel() -> dict[str, Any]:
            context["sources"]["work"]["analysis_levels"] = [
                {**view.get("analysis", {}), "harness": row["harness"], "sid": row["sid"]}
            ]
            return paseo.panel(
                self.app, self.data, row, context, self.page(None, None, "claude", SHORT), None
            )

        line.update(why="uncited", limit="route")
        self.assertEqual(
            words["panel"]["checkAgain"]["sentence"], panel()["line_steps"]["line_1"]["sentence"]
        )
        line.pop("limit")
        for token, name in words["line"].items():
            with self.subTest(line=token):
                line["why"] = token
                expected = words["panel"][name].copy()
                if expected["control"] == "check-progress":
                    expected["control"] = None
                self.assertEqual({"line_1": expected}, panel()["line_steps"])
                said = terminal_reading.render(
                    row, self.data, terminal_reading.adapt(view), adopted=None, again_hint=""
                )
                self.assertIn("Next step: " + words["steps"][name], "\n".join(said))
        for token, name in words["level"].items():
            with self.subTest(level=token):
                view["analysis"] = {"level": "not_enough", "reasons": [token]}
                expected = (
                    CONTINUE_STEP
                    if token == levels.REASON_OUTCOME_NOT_REACHED
                    else card_words(words, name)
                )
                self.assertEqual(expected, panel()["next_step"])
        view["analysis"] = {"level": "high", "reasons": ["failed-check", "later-direction"]}
        self.assertEqual(words["panel"]["fixCheck"], panel()["next_step"])
        view["analysis"].update(level="not_enough", reasons=["later-direction"])
        view["analysis"]["reasons"].append("record-changed")
        self.assertEqual(words["panel"]["checkAgainNow"], panel()["next_step"])
        view["analysis"]["reasons"].pop()
        view["unsettled"] = False
        self.assertEqual(words["panel"]["directionUnavailable"], panel()["next_step"])
        view["analysis"] = {
            "level": "not_enough",
            "reasons": ["entries-not-listed", "failed-check"],
        }
        self.assertEqual(words["panel"]["fixCheck"], panel()["next_step"])
        view["analysis"]["reasons"] = ["unrecognised", "intent-names-no-folder", "failed-check"]
        self.assertEqual(words["panel"]["fixCheck"], panel()["next_step"])
        view["latest_check_withheld"] = True
        for paused in (False, True):
            self.data["reading"]["off"] = paused
            for token, default in {**words["withheld"], "model supplied text": "tryAgain"}.items():
                with self.subTest(withheld=token, paused=paused):
                    row["annotation_reading_withheld_reason"] = token
                    name = default
                    if paused:
                        name = words["withheldPaused"].get(
                            token, name if token in words["withheld"] else "resumeAi"
                        )
                    expected = card_words(words, name, "codex")
                    if paused and expected["control"] == "check-progress":
                        expected["control"] = None
                    self.assertEqual(expected, panel()["next_step"])
                    self.assertEqual(
                        words["steps"][name], terminal_reading.withheld_step(row, paused=paused)
                    )

    def expect_step(self, view: dict[str, Any], kind: str | None) -> None:
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()
        row = self.data["sessions"][0]
        context = {"sources": {"work": {"drift_views": [view]}}}
        context["sources"]["work"]["analysis_levels"] = [
            {**view.get("analysis", {}), "harness": row["harness"], "sid": row["sid"]}
        ]
        panel = paseo.panel(
            self.app, self.data, row, context, self.page(None, None, "claude", SHORT), None
        )
        expected = card_words(words, words["absence"][kind]) if kind else None
        self.assertEqual(expected, panel["next_step"], kind)

    def test_a_reader_sees_which_goal_or_reader_is_missing_before_the_first_check(self) -> None:
        row = self.data["sessions"][0]
        view: dict[str, Any] = {"lines": []}
        row["annotation_assessment"] = None
        self.expect_step(view, None)
        self.data["reading_jobs"] = {}
        self.data["annotate"] = False
        self.expect_step(view, None)
        self.data["annotate"] = True
        self.data["annotate_unreadable"] = "unavailable"
        self.expect_step(view, None)
        self.data["annotate_unreadable"] = ""
        saved = row.copy()
        for key in list(row):
            if key.startswith("annotation_"):
                del row[key]
        self.expect_step(view, "goal-state-unknown")
        row.update(saved)
        row["annotation_goal_unreadable"] = True
        self.expect_step(view, None)
        row["annotation_goal_unreadable"] = False
        row["annotation_reading_refused"] = True
        self.expect_step(view, "check-unreadable")
        row.update(annotation_reading_refused=False, annotation_goal="")
        self.expect_step(view, "no-goal")
        row["annotation_goal"] = "Ship the queue"
        route = self.data["reading_routes"].pop("claude")
        self.expect_step(view, None)
        self.data["reading_routes"]["claude"] = {**route, "provider": None}
        self.expect_step(view, "no-reader")
        self.data["reading_routes"]["claude"] = {**route, "provider": "claude"}
        self.data["reading_check"] = "passed"
        self.expect_step(view, "not-checked")
        row.update(annotation_goal="", annotation_line_6="Ships")
        self.expect_step(view, "not-checked")
        row["annotation_line_6"] = "  "
        self.expect_step(view, "no-goal")
        row["annotation_goal"] = "Ship"
        view["estimate"] = {"level": "not_enough"}
        self.expect_step(view, "too-early")

    def test_a_reader_with_no_saved_line_is_asked_for_a_check_of_the_goal(self) -> None:
        # The panel saves no outcome line, so the goal is the line and nothing asks for one (#1492).
        row = self.data["sessions"][0]
        coverage = {
            "tail_truncated": False,
            "unlisted": 0,
            "unread_checks": 0,
            "goal_source": "typed",
        }
        row["annotation_assessment"] = {"coverage": coverage, "evidence_through": 200}
        self.expect_step({"lines": [], "reading": True, "check_step": "runCheck"}, "no-check-shown")

    def test_a_reader_gets_one_step_for_the_first_missing_part_of_a_check(self) -> None:
        row = self.data["sessions"][0]
        view: dict[str, Any] = {"lines": [], "check_step": "runCheck"}
        coverage = {
            "tail_truncated": False,
            "tail_start": None,
            "unlisted": 0,
            "unread_checks": 1,
            "goal_source": "excerpt",
        }
        row["annotation_assessment"] = {"coverage": coverage, "evidence_through": 200}
        view.update(reading=True, malformed="unknown")
        self.expect_step(view, "unreadable-reading")
        view.update(malformed="", departures=["goal"])
        self.expect_step(view, None)
        view["departures"] = []
        self.expect_step(view, "excerpt-goal")
        coverage["goal_source"] = "typed"
        # With no saved line the goal is the line, so the panel never asks for one (#1492).
        self.expect_step(view, "cut-short")
        row["annotation_line_1"] = "The queue drains"
        view["lines"] = [{"key": "line_1", "state": "cant-tell", "numbers": [], "cites": []}]
        self.expect_step(view, "too-early")
        view["lines"][0]["state"] = "consistent"
        view["lines"].append({"key": "claims", "state": "cant-tell", "numbers": [], "cites": []})
        self.expect_step(view, "cut-short")
        view["lines"].pop()
        view["lines"][0]["state"] = "not-reached"
        self.expect_step(view, "cut-short")
        view["lines"][0]["state"] = "cant-tell"
        row["annotation_assessment"].pop("evidence_through")
        self.expect_step(view, "cut-short")
        row["annotation_assessment"]["evidence_through"] = 200
        coverage.pop("tail_truncated")
        self.expect_step(view, "no-check-shown")
        coverage["tail_truncated"] = True
        self.expect_step(view, "cut-short")
        view["analysis"] = {"level": "not_enough", "reasons": ["outcome-not-reached"]}
        self.expect_step(view, "too-early")
        view["analysis"]["level"] = "high"
        self.expect_step(view, "cut-short")
        view.pop("analysis")
        coverage["tail_truncated"] = False
        view["lines"][0]["key"] = "goal"
        self.expect_step(view, "cut-short")
        view["lines"][0]["key"] = "line_1"
        row["annotation_assessment"]["scope"] = "final"
        self.expect_step(view, "cut-short")
        coverage["unread_checks"] = 0
        self.expect_step(view, "no-check-shown")
        view.update(stale={"kind": "intent"}, latest_check_withheld=True)
        self.expect_step(view, "out-of-date")
        view.update(stale=None, latest_check_withheld=False, pill={"level": "medium"})
        self.expect_step(view, None)
        view["pill"] = None
        row["annotation_not_accurate"] = True
        self.expect_step(view, None)

    def test_a_reader_can_edit_a_vague_goal_from_the_same_reading_in_all_three_views(self) -> None:
        row = self.data["sessions"][0]
        row["annotation_assessment"]["criteria"]["goal"] = {
            "result": reading_wording.RESULT_GOAL_UNCLEAR,
            "cites": [],
            "why": "",
        }
        status, body = self.get(PANEL + FULL)
        self.assertEqual(200, status)
        words = terminal_fixture.ANextStepUnderEveryReasonTest.words()
        name = words["absence"]["goal-unclear"]
        self.assertEqual(words["panel"][name], body["next_step"])
        self.assertEqual({}, body["line_steps"])
        self.assertEqual("goal-editor", body["next_step"]["control"])
        said = terminal_reading.render(
            row, self.data, terminal_reading.adapt(body["drift_view"]), adopted=None, again_hint=""
        )
        self.assertIn("Next step: " + words["steps"][name], "\n".join(said))

    def test_a_reader_sees_the_same_job_and_capacity_for_full_and_board_ids(self) -> None:
        self.assertEqual(self.get(PANEL + SHORT), self.get(PANEL + FULL))
        answer = self.get(PANEL + FULL)[1]
        self.assertEqual("job", answer["reading_job"]["id"])
        self.assertEqual("Goals share a prefix.", answer["session"]["annotation_binding_why"])
        codex_panel = self.get("/api/paseo/session?harness=codex&sid=" + FULL)[1]
        self.assertIsNone(codex_panel["reading_job"])
        self.assertEqual(10, codex_panel["prompt_size"]["prompt_bytes"])

    def quoted_transcript(self, harness: str) -> tuple[Path, str, dict[str, Any]]:
        claude_session = harness == "claude"
        sid = SHORT if claude_session else FULL
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / (FULL + ".jsonl")
        self.enterContext(
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(path))
        )
        stamp = "1970-01-01T00:03:20Z"
        message: dict[str, Any] = (
            {
                "type": "user",
                "sessionId": FULL,
                "uuid": SID,
                "timestamp": stamp,
                "message": {"role": "user", "content": "Review this"},
            }
            if claude_session
            else {
                "type": "response_item",
                "timestamp": stamp,
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Review this"}],
                },
            }
        )
        rows = [] if claude_session else [{"type": "session_meta", "payload": {"id": FULL}}]
        path.write_text("".join(json.dumps(r) + "\n" for r in [*rows, message]))
        fact = record_pages._fact(self.app.config, json.dumps(message).encode(), harness, sid)
        assert fact
        self.record.side_effect = None
        self.record.return_value = {
            "state": "ok",
            "reached_start": True,
            "entries": [{**fact, "ordinal": 41}],
        }
        self.context.side_effect = None
        self.context.return_value = {"semantic": {"facts": []}, "sources": {"work": {}}}
        assessment = self.data["sessions"][0 if claude_session else 1]["annotation_assessment"]
        assessment["criteria"]["goal"]["cites"] = [fact["fact_id"]]
        return path, f"/api/paseo/session?harness={harness}&sid={FULL}", message

    def test_a_reader_gets_no_position_or_count_beyond_the_read_budget(self) -> None:
        path, url, _ = self.quoted_transcript("claude")
        self.stamp(path, "claude")
        config = self.app.config
        size = path.stat().st_size
        for limit, value in (
            ("session_source_page_max_bytes", size - 1),
            ("session_source_line_max_bytes", size - 1),
            ("session_source_page_max_seconds", 0),
        ):
            with self.subTest(limit=limit):
                self.app.config = dataclasses.replace(config, **{limit: value})
                answer = self.get(url)[1]
                self.assertIsNone(answer["entries_since"])
                self.assertIsNone(answer["citations"][0]["uuid"])
        self.app.config = config
        with mock.patch.object(paseo, "time") as clock:
            clock.monotonic.side_effect = [0, 0, 10]
            self.assertIsNone(self.get(url)[1]["entries_since"])
        stamp = row_progress.transcript(str(path))
        assert stamp
        with mock.patch.object(
            row_progress, "current_transcript", return_value=stamp._replace(size=44)
        ):
            self.assertIsNone(self.get(url)[1]["citations"][0]["uuid"])

        with (
            mock.patch.object(
                row_progress, "current_transcript", return_value=stamp._replace(size=size + 1)
            ),
            mock.patch.object(paseo, "json", wraps=json) as parser,
        ):
            self.assertIsNone(self.get(url)[1]["citations"][0]["uuid"])
            self.assertEqual([size], [len(c.args[0]) for c in parser.loads.call_args_list])
        self.data["sessions"][0]["annotation_assessment"] = None
        with mock.patch.object(paseo, "_transcript_rows", return_value=[]) as scan:
            self.assertIsNone(self.get(url)[1]["entries_since"])
            scan.assert_not_called()

    def test_a_reader_can_locate_one_claude_message_without_receiving_arbitrary_ids(self) -> None:
        path, url, message = self.quoted_transcript("claude")
        message.pop("sessionId")
        path.write_text(json.dumps(message) + "\n")
        (quote,) = self.get(url)[1]["citations"]
        self.assertEqual(
            (SID, "41", "user_message", 200),
            (quote["uuid"], quote["number"], quote["type"], quote["at"]),
        )
        self.assertNotIn("line", quote)
        queued = {
            "type": "attachment",
            "uuid": FULL,
            "timestamp": "bad",
            "attachment": {
                "type": "queued_command",
                "commandMode": "prompt",
                "origin": {"kind": "human"},
                "prompt": "Review this",
                "timestamp": message["timestamp"],
            },
        }
        for distinct in ({**message, "uuid": FULL}, queued):
            with self.subTest(distinct=distinct):
                path.write_text(json.dumps(message) + "\n" + json.dumps(distinct) + "\n")
                self.assertEqual(SID, self.get(url)[1]["citations"][0]["uuid"])
        for other in (
            {**message, "uuid": SID.upper(), "timestamp": "1970-01-01T00:03:21Z"},
            {**queued, "uuid": SID},
        ):
            with self.subTest(other=other):
                path.write_text(json.dumps(message) + "\n" + json.dumps(other) + "\n")
                self.assertIsNone(self.get(url)[1]["citations"][0]["uuid"])
        path.write_text(
            path.read_text().splitlines()[0].replace(SID, SID.upper())
            + "\n"
            + json.dumps({**message, "timestamp": "1970-01-01T00:03:21Z"})
            + "\n"
        )
        self.assertIsNone(self.get(url)[1]["citations"][0]["uuid"])
        with path.open("w") as dest:
            dest.write(
                json.dumps(message) + "\n" + json.dumps({"type": "system", "uuid": 123}) + "\n"
            )
        self.assertEqual(SID, self.get(url)[1]["citations"][0]["uuid"])
        unrelated = {
            **message,
            "uuid": FULL,
            "timestamp": "1970-01-01T00:03:21Z",
            "message": {"role": "user", "content": "Review this too"},
        }
        path.write_text(json.dumps(message) + "\n" + json.dumps(unrelated) + "\n")
        self.add_message(unrelated, "claude")
        with mock.patch.object(message_events, "PRESS_TEXT_MAX_CHARS", 12):
            self.assertEqual(SID, self.get(url)[1]["citations"][0]["uuid"])
        for value in ("private words", 123):
            path.write_text(json.dumps({**message, "uuid": value}) + "\n")
            body = self.get(url)[1]
            self.assertNotIn("private words", json.dumps(body))
            self.assertIsNone(body["citations"][0]["uuid"])

    def test_a_reader_keeps_the_panel_while_either_agent_appends(self) -> None:
        for harness in ("claude", "codex"):
            path, url, message = self.quoted_transcript(harness)

            def append(
                *_args: Any, path: Path = path, message: dict[str, Any] = message, **_kwargs: Any
            ) -> dict[str, Any]:
                with path.open("a") as dest:
                    dest.write(json.dumps(message) + "\n")
                return cast("dict[str, Any]", self.record.return_value)

            self.record.side_effect = append
            with self.subTest(harness=harness):
                self.assertEqual(200, self.get(url)[0])

    def test_a_reader_never_gets_a_neighbours_codex_draft_or_check(self) -> None:
        path, url, message = self.quoted_transcript("codex")
        original = path.read_text()
        with path.open("a") as dest:
            dest.write(original.splitlines()[0] + "\n")
        self.assertIsNone(self.get(url)[1]["citations"][0]["line"])
        path.write_text(original.replace('"id":', '"session_id":'))
        self.assertEqual(2, self.get(url)[1]["citations"][0]["line"])
        path.write_text(original)

        def replace_header(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            path.write_text(original.replace(FULL, SID))
            return cast("dict[str, Any]", self.record.return_value)

        self.record.side_effect = replace_header
        self.assertEqual(409, self.get(url)[0])
        self.record.side_effect = None
        for head in (
            {"type": "session_meta", "payload": {"session_id": SID, "id": FULL}},
            {"type": "response_item", "payload": {"id": FULL}},
            {"type": "session_meta", "payload": {"id": SID}},
        ):
            with self.subTest(head=head):
                path.write_text(json.dumps(head) + "\n" + json.dumps(message) + "\n")
                self.assertEqual((409, {"contract_version": 1, "reason": "changed"}), self.get(url))
                self.data["sessions"][1].update(
                    annotation_assessment=None,
                    annotation_goal="",
                    first_prompt="Foreign instruction",
                    first_prompt_at=150,
                )
                self.assertEqual(409, self.get(url)[0])

    def test_a_reader_never_gets_a_position_from_a_replaced_rollout(self) -> None:
        path, url, _ = self.quoted_transcript("codex")
        stamp = row_progress.transcript(str(path))
        assert stamp
        for other in (
            stamp._replace(device=stamp.device + 1),
            stamp._replace(inode=stamp.inode + 1),
            stamp._replace(size=stamp.size - 1),
        ):
            with mock.patch.object(row_progress, "current_transcript", side_effect=[stamp, other]):
                self.assertEqual((409, {"contract_version": 1, "reason": "changed"}), self.get(url))
        for other in (
            stamp._replace(device=stamp.device + 1),
            stamp._replace(inode=stamp.inode + 1),
            stamp._replace(size=stamp.size + 1),
        ):
            with mock.patch.object(row_progress, "current_transcript", return_value=other):
                self.assertIsNone(self.get(url)[1]["citations"][0]["line"])

    def test_a_reader_keeps_the_codex_line_after_an_earlier_dated_append(self) -> None:
        path, url, message = self.quoted_transcript("codex")
        (quote,) = self.get(url)[1]["citations"]
        self.assertEqual((2, "41"), (quote["line"], quote["number"]))
        self.assertNotIn("ordinal", quote)
        self.assertNotIn("uuid", quote)
        with path.open("a") as dest:
            dest.write(json.dumps({**message, "timestamp": "1970-01-01T00:03:19Z"}) + "\n")
        self.assertEqual(2, self.get(url)[1]["citations"][0]["line"])

    def test_a_reader_can_locate_the_completed_codex_call_by_its_start_time(self) -> None:
        path, url, _ = self.quoted_transcript("codex")
        base = path.read_text()
        item = {"id": "call", "type": "CommandExecution"}
        payload = {
            "type": "item_completed",
            "started_at_ms": 150000,
            "completed_at_ms": 151000,
            "item": item,
        }
        command = {"type": "event_msg", "payload": payload}
        other = {**command, "timestamp": "1970-01-01T00:03:21Z"}
        context = self.context.return_value = _context("codex", FULL)
        self.context.side_effect = None
        fact = context["semantic"]["facts"][0]
        branch = {"harness": "codex", "sid": FULL, "record_id": "call"}
        fact.update(type="tool_report", branch=branch, ordinal=41, ordinal_sub=1)
        self.data["sessions"][1]["annotation_assessment"]["criteria"]["goal"]["cites"] = ["m1"]
        for invalid in (
            {**other, "type": "response_item"},
            {**other, "payload": {**payload, "type": "other"}},
            {**other, "payload": {**payload, "item": {**item, "type": "Reasoning"}}},
            {**other, "payload": {**payload, "item": {**item, "id": []}}},
        ):
            path.write_text(base + json.dumps(command) + "\n" + json.dumps(invalid) + "\n")
            self.assertEqual(3, self.get(url)[1]["citations"][0]["line"])
        payload.pop("started_at_ms")
        fact["at"] = 151
        path.write_text(base + json.dumps(other) + "\n")
        self.assertEqual(3, self.get(url)[1]["citations"][0]["line"])
        with path.open("a") as dest:
            dest.write(
                json.dumps(
                    {
                        "type": "response_item",
                        "timestamp": "1970-01-01T00:02:31Z",
                        "payload": {
                            "type": "function_call",
                            "name": "write_stdin",
                            "call_id": "call",
                            "arguments": "invalid",
                        },
                    }
                )
                + "\n"
            )
        self.assertEqual(3, self.get(url)[1]["citations"][0]["line"])
        fact["type"] = "agent_message"
        self.assertIsNone(self.get(url)[1]["citations"][0]["line"])
        fact["type"] = "tool_report"
        fact["branch"] = {**branch, "record_id": []}
        self.assertIsNone(self.get(url)[1]["citations"][0]["line"])
        fact["branch"] = branch
        branch["sid"] = SID
        self.assertIsNone(self.get(url)[1]["citations"][0]["line"])

    def test_a_reader_never_follows_a_duplicate_call_hidden_by_oversized_text(self) -> None:
        path, url, message = self.quoted_transcript("claude")
        context = self.context.return_value = _context("claude", SHORT)
        self.context.side_effect = None
        fact = context["semantic"]["facts"][0]
        fact.update(
            type="tool_report",
            at=200,
            branch={"harness": "claude", "sid": SHORT, "record_id": "call"},
            ordinal=41,
            ordinal_sub=1,
        )
        self.data["sessions"][0]["annotation_assessment"]["criteria"]["goal"]["cites"].append("m1")
        block = {"type": "tool_use", "id": "call", "name": "Bash", "input": {"command": "pytest"}}
        call = {
            **message,
            "type": "assistant",
            "uuid": FULL,
            "message": {"role": "assistant", "content": [block]},
        }
        base = path.read_text() + json.dumps(call) + "\n"
        for content in ([{**block, "type": "text"}], [None], None, [{**block, "id": []}], [block]):
            other = {**call, "uuid": None, "message": {"role": "assistant", "content": content}}
            if content == [block]:
                other["type"] = "user"
            path.write_text(base + json.dumps(other) + "\n")
            self.assertEqual(
                FULL,
                next(
                    q["uuid"] for q in self.get(url)[1]["citations"] if q["type"] == "tool_report"
                ),
            )
        with mock.patch.object(message_events, "PRESS_TEXT_MAX_CHARS", 12):
            for duplicate in (False, True):
                blocks: list[dict[str, Any]] = [
                    {"type": "text", "text": "Review this with more detail"}
                ]
                if duplicate:
                    blocks.append(block)
                path.write_text(
                    base
                    + json.dumps(
                        {**call, "uuid": None, "message": {"role": "assistant", "content": blocks}}
                    )
                    + "\n"
                )
                ids = {q["type"]: q["uuid"] for q in self.get(url)[1]["citations"]}
                self.assertEqual(
                    {"user_message": None, "tool_report": None if duplicate else FULL}, ids
                )

    def test_a_reader_sees_only_numbered_entries_beyond_the_saved_byte_boundary(self) -> None:
        for harness in ("claude", "codex"):
            path, url, message = self.quoted_transcript(harness)
            with self.subTest(no_stamp=harness):
                self.assertIsNone(self.get(url)[1]["entries_since"])
            self.stamp(path, harness)
            self.assertEqual(0, self.get(url)[1]["entries_since"])
            later = {**message, "timestamp": "1970-01-01T00:03:19Z", "uuid": FULL}
            with path.open("a") as dest:
                dest.write(json.dumps(later) + "\n")
            self.add_message(later, harness)
            with self.subTest(harness=harness):
                self.assertEqual(1, self.get(url)[1]["entries_since"])
            with path.open("a") as dest:
                dest.write(
                    json.dumps({"type": "system", "timestamp": "1970-01-01T00:03:21Z"}) + "\n"
                )
                dest.write(
                    json.dumps(
                        {
                            "type": "event_msg",
                            "timestamp": "1970-01-01T00:03:22Z",
                            "payload": {"type": "token_count"},
                        }
                    )
                    + "\n"
                )
            self.assertEqual(1, self.get(url)[1]["entries_since"])

    def test_a_reader_counts_the_codex_prompt_without_its_echo_or_unnumbered_reply(self) -> None:
        path, url, _ = self.quoted_transcript("codex")
        self.stamp(path, "codex")
        rollout = Rollout(path.parent)
        rollout.prompt("Now add tests")
        rollout.rows += [
            {
                "type": "event_msg",
                "timestamp": rollout.rows[1]["timestamp"],
                "payload": {"type": "user_message", "message": "Now add tests"},
            },
            {
                "type": "response_item",
                "timestamp": rollout.rows[1]["timestamp"],
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Done"}],
                },
            },
        ]
        rollout.item({"type": "CommandExecution"})
        with path.open("a") as dest:
            dest.writelines(json.dumps(r) + "\n" for r in rollout.rows[1:])
        self.add_message(rollout.rows[1], "codex")
        self.assertEqual(1, self.get(url)[1]["entries_since"])

    def stamp(self, path: Path, harness: str) -> None:
        index = int(harness == "codex")
        row = self.data["sessions"][index]
        entry = self.entries[index]
        entry["assessment"] = row["annotation_assessment"]
        entry["reading_evidence"] = reading_evidence.capture(
            row,
            [],
            entry["assessment"],
            floor=None,
            transcript_bytes=path.stat().st_size,
            mark={"key": "p", "lineage": "a" * 32, "generation": 1},
        )

    def add_message(self, record: dict[str, Any], harness: str) -> None:
        fact = record_pages._fact(
            self.app.config,
            json.dumps(record).encode(),
            harness,
            SHORT if harness == "claude" else FULL,
        )
        assert fact
        self.record.return_value["entries"].append({**fact, "ordinal": 42})

    def test_a_reader_gets_no_count_for_an_undated_or_incomplete_read(self) -> None:
        path, url, _ = self.quoted_transcript("claude")
        self.stamp(path, "claude")
        base = path.read_text()
        for extra in (
            "[]",
            '{"type":"user"}',
            '{"timestamp":"bad"}',
            '{"type":"attachment","attachment":{"type":"queued_command","commandMode":"prompt","origin":{"kind":"human"},"prompt":"Continue"}}',
            '{"sessionId":"other","timestamp":"1970-01-01T00:03:21Z"}',
            "{",
        ):
            path.write_text(base + extra + "\n")
            with self.subTest(extra=extra):
                answer = self.get(url)[1]
                self.assertIsNone(answer["entries_since"])
                if extra in ("[]", "{"):
                    self.assertIsNone(answer["citations"][0]["uuid"])
        path.write_text(base.rstrip())
        self.assertIsNone(self.get(url)[1]["entries_since"])
        path.write_text(base)
        self.record.return_value["bound"] = "time"
        self.assertIsNone(self.get(url)[1]["entries_since"])
        self.record.return_value.pop("bound")
        source = {"harness": "claude", "sid": SHORT}
        for work in (
            {"omitted": [source]},
            {"tool_reports": [{**source, "reads_from": 123}]},
            {"tool_reports": [{**source, "subagent_transcripts_unread": 1}]},
        ):
            self.context.return_value["sources"]["work"] = work
            with self.subTest(work=work):
                self.assertIsNone(self.get(url)[1]["entries_since"])
        self.context.return_value["sources"]["work"] = {}
        self.record.return_value["reached_start"] = False
        self.assertIsNone(self.get(url)[1]["entries_since"])
        self.record.return_value["reached_start"] = True
        stored = self.entries[0]
        for change in ({"read_at": 199}, {"project": "f" * 32}, {"transcript_bytes": 1}):
            with mock.patch.dict(stored["reading_evidence"], change):
                self.assertIsNone(self.get(url)[1]["entries_since"])
        stored["assessment"] = {**stored["assessment"], "read_at": 199}
        self.assertIsNone(self.get(url)[1]["entries_since"])

    def test_a_reader_sees_elapsed_session_time_until_the_snapshot_or_the_observed_end(
        self,
    ) -> None:
        row = self.data["sessions"][0]
        row.update(started_at=750.5, finished_at=900)
        self.app.clock = lambda: 1050
        for state, end, seconds in (
            ("working", None, 249),
            ("needs_input", None, 249),
            ("idle", 800, 49),
            ("idle", 750.5, 0),
        ):
            with self.subTest(state=state, end=end):
                row.update(state=state, ended_at=end)
                self.assertEqual(seconds, self.get(PANEL + FULL)[1]["running_for_seconds"])

    def test_a_reader_sees_only_the_quiet_sessions_own_recorded_span(self) -> None:
        row = self.data["sessions"][0]
        row.update(state="idle", started_at=750.5, own_activity=800, last_activity=999)
        for change, expected in (
            ({}, 49),
            ({"own_activity": 750.5}, 0),
            ({"own_activity": 1000}, 249),
            (
                {
                    "state": "working",
                    "declared_native_state": {"state": "idle", "active": False, "state_detail": ""},
                },
                49,
            ),
        ):
            with self.subTest(change=change), mock.patch.dict(row, change):
                body = self.get(PANEL + FULL)[1]
                self.assertIsNone(body["running_for_seconds"])
                self.assertEqual(expected, body.get("start_to_last_activity_seconds"))

    def test_a_reader_gets_no_quiet_span_without_a_known_start_and_own_activity_or_after_end(
        self,
    ) -> None:
        row = self.data["sessions"][0]
        row.update(state="idle", started_at=750, own_activity=800, last_activity=950)
        for change in (
            {"state": "working"},
            {"state": "needs_input", "wait_unconfirmed": True},
            {"ended_at": 900},
            {"ended_at": 0},
            {"started_at": None},
            {"started_at": 0},
            {"own_activity": None},
            {"own_activity": True},
            {"own_activity": 749},
            {"own_activity": 1001},
        ):
            with self.subTest(change=change), mock.patch.dict(row, change):
                self.assertNotIn("start_to_last_activity_seconds", self.get(PANEL + FULL)[1])
        for generated in (None, 799, 2**54):
            self.data["generated"] = generated
            if generated == 2**54:
                row.update(started_at=1, own_activity=generated)
            self.assertNotIn("start_to_last_activity_seconds", self.get(PANEL + FULL)[1])

    def test_a_reader_never_sees_a_running_clock_from_a_start_alone_or_invalid_dates(self) -> None:
        row = self.data["sessions"][0]
        row.update(started_at=750, last_activity=950, finished_at=900)
        for change in (
            {"state": "idle"},
            {"state": "needs_input", "wait_unconfirmed": True},
            {"declared_native_state": {"state": "idle", "active": False, "state_detail": ""}},
            {"started_at": None},
            {"started_at": True},
            {"started_at": 1001},
            {"ended_at": 749},
            {"ended_at": 1001},
            {"ended_at": 0},
        ):
            with self.subTest(change=change), mock.patch.dict(row, change):
                self.assertIsNone(self.get(PANEL + SHORT)[1]["running_for_seconds"])
        self.data.pop("generated")
        self.assertIsNone(self.get(PANEL + SHORT)[1]["running_for_seconds"])
        row["ended_at"] = 800
        self.assertIsNone(self.get(PANEL + SHORT)[1]["running_for_seconds"])

    def test_a_reader_gets_no_duration_from_an_invalid_snapshot_time(self) -> None:
        self.data["sessions"][0].update(started_at=0.5, ended_at=1)
        for generated in (0, True, float("inf"), "bad"):
            with self.subTest(generated=generated):
                self.data["generated"] = generated
                self.assertIsNone(self.get(PANEL + SHORT)[1]["running_for_seconds"])

    def test_a_reader_gets_only_durations_the_panel_can_represent_exactly(self) -> None:
        for start, generated, expected in (
            (1, 2**53, 2**53 - 1),
            (2, 2**53 + 2, None),
            (1, 2**54, None),
        ):
            with self.subTest(start=start, generated=generated):
                self.data["sessions"][0]["started_at"] = start
                self.data["generated"] = generated
                self.assertEqual(expected, self.get(PANEL + SHORT)[1]["running_for_seconds"])

    def test_a_reader_gets_no_file_total_from_a_partial_or_unreadable_scan(self) -> None:
        self.data["sessions"][0]["changed"] = 42
        context = _context("claude", SHORT)
        self.context.side_effect = None
        self.context.return_value = context
        for report in (
            {"commands_unreadable": True},
            {"written_paths": 0, "reads_from": 300},
            {"written_paths": 0, "reads_from": 0},
            {"written_paths": 2, "subagent_transcripts_unread": 1},
            {"written_paths": 1, "unread_calls": 1},
            {"written_paths": True},
            {"written_paths": -1},
            {"written_paths": 2**53},
        ):
            with self.subTest(report=report):
                context["sources"]["work"]["tool_reports"] = [
                    {"harness": "claude", "sid": "other", "written_paths": 8},
                    {"harness": "claude", "sid": SHORT, **report},
                ]
                self.assertIsNone(self.get(PANEL + SHORT)[1]["files_changed"])

    def test_a_reader_never_spends_or_refreshes_by_polling(self) -> None:
        self.publish()
        with (
            mock.patch.object(guarded_model.GuardedModel, "__call__") as attempts,
            mock.patch.object(reading_policy, "reserve") as spend,
            mock.patch.object(model_runners, "claude_exec") as claude,
            mock.patch.object(model_runners, "codex_exec") as codex,
        ):
            for path in (PANEL + SHORT, BATCH + KEY):
                self.assertEqual(200, self.get(path)[0])
                for flag in ("refresh=1", "observer_model=1", "refresh=1&observer_model=1"):
                    self.assertEqual(400, self.get(path + "&" + flag)[0])
            self.assertEqual(
                0, attempts.call_count + spend.call_count + claude.call_count + codex.call_count
            )
        self.assertFalse(self.context.call_args.kwargs["model_consent"])
        self.assertFalse(self.context.call_args.kwargs["refresh"])
        self.assertFalse(self.context.call_args.kwargs["update_history"])

    def test_a_reader_cannot_open_a_neighbour_or_search_history_on_a_miss(self) -> None:
        self.assertEqual(404, self.get(PANEL + FULL[:-1] + "f")[0])
        self.collect.assert_called_once_with(show_all=False, passive=True)
        self.data["sessions"].append(_row("claude", SHORT, resume_id=FULL[:-1] + "f"))
        for sid in (SHORT, FULL):
            self.assertEqual(
                (409, {"contract_version": 1, "reason": "ambiguous"}), self.get(PANEL + sid)
            )
        self.context.assert_not_called()

    def test_a_reader_can_tell_a_draft_from_unreadable_or_discarded_words(self) -> None:
        row = self.data["sessions"][0]
        row.update(
            annotation_goal="",
            annotation_revision=None,
            annotation_assessment=None,
            first_prompt="Plan this",
            first_prompt_at=8,
        )
        self.data["reading"].update(used=101, reason="daily-cap")
        status, answer = self.get(PANEL + SHORT)
        self.assertEqual(200, status)
        self.assertEqual(
            {"text": "Plan this", "at": 8, "source": "first-prompt", "cut": True}, answer["draft"]
        )
        self.assertEqual([], answer["goal_history"])
        self.assertEqual((0, "daily-cap"), (answer["checks_left"], answer["reading_reason"]))
        for key, value in (("annotation_goal_unreadable", True), ("annotation_discarded_at", 10)):
            row[key] = value
            self.assertIsNone(self.get(PANEL + SHORT)[1]["draft"])
            del row[key]
        self.data["annotate_unreadable"] = "Cannot read goals."
        answer = self.get(PANEL + SHORT)[1]
        self.assertIsNone(answer["draft"])
        self.assertIsNone(answer["goal_history"])

    def test_a_reader_can_adopt_only_the_draft_and_moment_the_board_verified(self) -> None:
        claude_row, codex_row = self.data["sessions"]
        for row in (claude_row, codex_row):
            row.update(
                annotation_goal="",
                annotation_revision=None,
                annotation_assessment=None,
                first_prompt="Start",
                first_prompt_at=100,
            )
        codex_row["codex_prompt_sources"] = {"first_prompt": None, "title": None}
        path = "/api/paseo/session?harness=codex&sid=" + FULL
        with self.subTest("no native prompt"):
            self.assertIsNone(self.get(path)[1]["draft"])
        with self.subTest("native time the press cannot yet accept"):
            codex_row["codex_prompt_sources"] = {"first_prompt": {"at": 1001, "fact_id": "future"}}
            self.assertIsNone(self.get(path)[1]["draft"])
        for row, request, updates, expected in (
            (
                codex_row,
                path,
                {"codex_prompt_sources": {"first_prompt": {"fact_id": "u1", "at": 105.5}}},
                {
                    "source": "first-prompt",
                    "text": "Start",
                    "at": 105.5,
                    "fact_id": "u1",
                    "cut": True,
                },
            ),
            (
                codex_row,
                path,
                {
                    "codex_prompt_sources": {"title": {"fact_id": "u2", "at": 600.001}},
                    "title": "Fix",
                    "prompt_states_work": True,
                    "prompt_at": 600,
                },
                {
                    "source": "latest-prompt",
                    "text": "Fix",
                    "at": 600.001,
                    "fact_id": "u2",
                    "cut": True,
                },
            ),
            (
                claude_row,
                PANEL + FULL,
                {"first_prompt_sender": "helper"},
                {"source": "sent-prompt", "text": "Start", "at": 100, "cut": True},
            ),
            (
                claude_row,
                PANEL + FULL,
                {"session_goal": {"text": "Full goal", "offered": "Full", "cut": True, "at": 50}},
                {"source": "session-goal", "text": "Full", "cut": True, "at": 50},
            ),
        ):
            with self.subTest(expected=expected):
                row.update(updates)
                draft = self.get(request)[1]["draft"]
                self.assertEqual(expected, draft)
                self.assertIsNotNone(
                    annotation_store._adoption(
                        row, draft["source"], draft["text"], draft["at"], self.app.clock()
                    )
                )

    def test_a_reader_never_receives_whole_message_fields_or_another_sessions_evidence(
        self,
    ) -> None:
        self.data["reading_jobs"][KEY]["reader_words"] = "private"
        self.data["reading_jobs"][KEY]["steps"][0]["agent_words"] = "private"
        self.record.side_effect = None
        fact = _context("claude", "someone-else")["semantic"]["facts"][0]
        self.record.return_value = {"state": "ok", "entries": [{**fact, "subject": "private"}]}
        status, answer = self.get(PANEL + SHORT)
        self.assertEqual(200, status)
        self.assertNotIn("private", json.dumps(answer))
        self.assertEqual([], answer["citations"])

    def test_a_reader_can_follow_scoped_quotes_to_messages_failures_and_stored_ci(self) -> None:
        assessment = self.data["sessions"][0]["annotation_assessment"]
        assessment["criteria"]["goal"]["cites"] = ["m1", "command", "ci:42:0", "missing", "foreign"]
        assessment["ci"] = {
            "read_at": 195,
            "error": "",
            "source": "goal",
            "repository": "owner/project",
            "number": 42,
            "head": "a" * 40,
            "session_head": "a" * 40,
            "head_matches": True,
            "required_only": False,
            "caution": False,
            "counts": {"pass": 0, "fail": 1, "pending": 0, "skipping": 0, "cancel": 0},
            "checks": [{"name": "unit-suite", "bucket": "fail"}],
        }
        fact = _context("claude", SHORT)["semantic"]["facts"][0]
        self.record.side_effect = None
        self.record.return_value = {
            "state": "ok",
            "entries": [
                {
                    **fact,
                    "ordinal": 41,
                    "summary": "a" * 500,
                    "agent_words": "private",
                    "reader_words": "private",
                },
                {
                    **fact,
                    "fact_id": "command",
                    "ordinal": 41,
                    "ordinal_sub": 1,
                    "type": "tool_report",
                    "at": 160,
                    "subject": "check",
                    "result": "failed",
                    "summary": "pytest tests/test_queue.py",
                },
                {
                    **fact,
                    "fact_id": "foreign",
                    "source_session": {"harness": "codex", "sid": SHORT},
                    "summary": "private",
                },
            ],
        }
        answer = self.get(PANEL + FULL)[1]
        self.assertNotIn("private", json.dumps(answer))
        self.assertEqual(
            [
                ("m1", "41", 150, "a" * 180),
                ("command", "41.1", 160, "pytest tests/test_queue.py"),
                ("ci:42:0", None, 195, "unit-suite"),
            ],
            [(q["fact_id"], q["number"], q["at"], q.get("summary")) for q in answer["citations"]],
        )

    def test_a_reader_cannot_match_a_long_id_to_an_unidentified_prefix(self) -> None:
        self.data["sessions"][0]["resume_id"] = None
        self.assertEqual(404, self.get(PANEL + FULL)[0])
        self.publish()
        self.assertEqual("not-found", self.get(BATCH + "claude:" + FULL)[1]["checks"][0]["status"])

    def test_a_reader_gets_no_invented_checks_left_when_usage_is_unknown(self) -> None:
        for reason in ("store-unavailable", "run-disabled"):
            self.data["reading"]["reason"] = reason
            answer = self.get(PANEL + SHORT)[1]
            self.assertEqual(reason, answer["reading_reason"])
            self.assertIsNone(answer["checks_left"])
        for field, bad in (
            ("limit", 0),
            ("limit", True),
            ("limit", 2**53),
            ("used", -1),
            ("used", 0.5),
            ("used", 2**53),
        ):
            with self.subTest(field=field, bad=bad):
                self.data["reading"] = {"limit": 100, "used": 0, "reason": "", field: bad}
                self.assertIsNone(self.get(PANEL + SHORT)[1]["checks_left"])
        self.data["reading"] = {"reason": "model-calls-paused"}
        self.assertIsNone(self.get(PANEL + SHORT)[1]["checks_left"])

    def test_a_reader_sees_previous_goal_runs_newest_first_including_a_return_after_a_clear(
        self,
    ) -> None:
        revisions = self.entries[0]["revisions"]
        revisions[2:2] = [
            {"n": n, "at": at, "goal": goal, "lines": []}
            for n, (at, goal) in enumerate(((30, "Build"), (40, ""), (50, "Build")), 3)
        ]
        revisions[-1]["n"] = 6
        self.data["sessions"][0]["annotation_revision"] = 6
        history = self.get(PANEL + SHORT)[1]["goal_history"]
        self.assertEqual(
            [("Build", 50), ("Build", 30), ("Plan", 10)], [(r["goal"], r["at"]) for r in history]
        )

    def test_a_reader_gets_no_check_metadata_when_annotations_are_off_or_unreadable(self) -> None:
        for field, value in (("annotate", False), ("annotate_unreadable", "Unreadable")):
            with self.subTest(field=field), mock.patch.dict(self.data, {field: value}):
                self.publish()
                self.assertEqual(
                    [{"session": KEY, "status": "unavailable"}], self.get(BATCH + KEY)[1]["checks"]
                )
                self.assertIsNone(self.get(PANEL + SHORT)[1]["goal_history"])

    def test_a_reader_sees_a_marked_current_check_withheld_without_a_stale_warning(self) -> None:
        self.data["sessions"][0].update(annotation_not_accurate=True, stored_progress="high")
        self.publish()
        item = self.get(BATCH + KEY)[1]["checks"][0]
        self.assertEqual(
            (True, None, "withheld", False),
            (item["checked"], item["level"], item["absence"], item["out_of_date"]),
        )

    def test_a_reader_cannot_poll_with_a_trailing_empty_query_field(self) -> None:
        for path in (PANEL + SHORT, BATCH + KEY):
            self.assertEqual(
                (400, {"contract_version": 1, "reason": "invalid-request"}), self.get(path + "&")
            )

    def test_a_reader_only_gets_history_consistent_with_the_selected_goal(self) -> None:
        self.entries[0]["revisions"][-1]["goal"] = "other session"
        status, answer = self.get(PANEL + SHORT)
        self.assertEqual(200, status)
        self.assertIsNone(answer["goal_history"])

    def test_a_reader_sees_missing_evidence_and_an_unavailable_view_as_such(self) -> None:
        self.record.side_effect = None
        self.record.return_value = {"state": "ok", "entries": []}
        self.context.side_effect = None
        self.context.return_value = {"semantic": {"facts": []}}
        self.data["reading_jobs"] = {}
        self.assertEqual([], self.get(PANEL + SHORT)[1]["citations"])
        with mock.patch.object(drift_view, "derive", side_effect=ValueError):
            self.app.state.drift_view_cache.clear()
            answer = self.get(PANEL + SHORT)[1]
            self.assertEqual("unavailable", answer["drift_view"].get("state"))
            self.assertIsNone(answer["next_step"])
            self.assertEqual({}, answer["line_steps"])
            self.assertEqual([], answer["citations"])

    def test_a_reader_cannot_poll_more_than_fifty_or_smuggle_another_identity(self) -> None:
        query = BATCH + "&session=".join(["codex:" + "x" * 128] * 50)
        for bad in (
            query + "&session=" + KEY,
            BATCH,
            BATCH + "claude:a:b",
            BATCH + "codex:x/y",
            PANEL + "x" * 129,
            PANEL + SHORT + "&sid=other",
            PANEL + SHORT + "&all=1",
            BATCH + "pi:1",
            PANEL + SHORT + "&harness=codex",
        ):
            self.assertEqual(400, self.get(bad)[0])
        self.data["sessions"].append(_row("codex", "x" * 128))
        self.publish()
        status, answer = self.get(query)
        self.assertEqual(200, status)
        self.assertEqual(50, len(answer["checks"]))
        self.assertLess(len(json.dumps(answer).encode()), 32768)
        self.collect.assert_not_called()

    def test_a_reader_gets_only_stored_answers_in_request_order_without_a_collection(self) -> None:
        row = self.data["sessions"][0]
        row["stored_progress"] = "high"
        self.data["sessions"] += [
            _row("claude", "empty", annotation_assessment=None),
            _row("claude", "changed", annotation_revision=4, stored_progress="high"),
            _row("claude", "withdrawn", annotation_assessment={"scope": "withdrawn"}),
            _row("claude", "unknown"),
            _row("claude", "stale", stored_progress="out-of-date"),
            _row("claude", "double"),
            _row("claude", "double"),
            _row(
                "claude",
                "held",
                annotation_reading_withheld="failed",
                annotation_reading_withheld_at=201,
                stored_progress="high",
            ),
            _row("claude", "unreadable", annotation_goal_unreadable=True),
        ]
        self.publish()
        keys = [
            f"claude:{FULL}",
            f"codex:{FULL}",
            *[
                "claude:" + key
                for key in (
                    "empty",
                    "changed",
                    "withdrawn",
                    "unknown",
                    "stale",
                    "double",
                    "held",
                    "unreadable",
                    "missing",
                )
            ],
        ]
        status, body = self.get(BATCH + "&session=".join(keys))
        self.assertEqual(200, status)
        self.assertEqual(1, body["contract_version"])
        items = body["checks"]
        self.assertEqual(keys, [item["session"] for item in items])
        self.assertEqual(
            {
                "session": keys[0],
                "sid": SHORT,
                "status": "ok",
                "checked": True,
                "level": None,
                "checked_at": 200,
                "out_of_date": False,
                "absence": "cant-tell",
            },
            items[0],
        )
        self.assertEqual(
            [
                "departure-only",
                "not-checked",
                "intent",
                "withdrawn",
                "cant-tell",
                "work",
                "ambiguous",
                "withheld",
                "unavailable",
                "not-found",
            ],
            [item.get("absence") or item["status"] for item in items[1:]],
        )
        self.assertTrue(all(item.get("level") is None for item in items[1:]))
        self.assertFalse(items[2]["checked"])
        self.assertTrue(items[5]["checked"])
        self.assertIsNone(items[4]["checked_at"])
        self.assertEqual([3, 4, 6], [i for i, item in enumerate(items) if item.get("out_of_date")])
        self.collect.assert_not_called()
        self.context.assert_not_called()
        self.record.assert_not_called()

    def test_a_reader_never_gets_a_badge_from_a_cold_expired_or_all_history_board(self) -> None:
        self.publish(all_rows=True)
        for age in (None, 300):
            if age:
                self.publish(age=age)
            self.assertEqual(
                (
                    200,
                    {"contract_version": 1, "checks": [{"session": KEY, "status": "unavailable"}]},
                ),
                self.get(BATCH + KEY),
            )
        self.collect.assert_not_called()

    def test_a_reader_sees_on_track_only_for_a_proven_stored_pill(self) -> None:
        self.publish()
        with (
            mock.patch.object(row_progress, "transcript", return_value=mock.Mock(path="record")),
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value="record"),
            mock.patch.object(row_progress, "annotation_stamp", return_value=(1,)),
            mock.patch.object(row_progress, "_stores_hold", return_value=True),
            mock.patch.object(row_progress.ClaudePrefixes, "unambiguous", return_value={SHORT}),
            mock.patch.object(annotation_file, "load", return_value=self.entries),
            mock.patch.object(row_progress.Proof, "holds", return_value=True) as proof,
            mock.patch.object(drift_view, "derive") as derive,
        ):
            self.entries[0]["assessment"] = self.data["sessions"][0]["annotation_assessment"]
            for source, level, available in (
                ("estimate", levels.NONE_OR_LOW, True),
                ("analysis", None, True),
                ("analysis", levels.NONE_OR_LOW, False),
                ("analysis", levels.NONE_OR_LOW, True),
            ):
                self.record.side_effect = self.page if available else None
                self.record.return_value = {"state": "unavailable"}
                derive.return_value = {"pill": {"source": source, "level": level}}
                self.app.state.drift_view_cache.clear()
                self.assertEqual(200, self.get(PANEL + SHORT)[0])
                self.assertEqual(
                    level if source == "analysis" and available else None,
                    self.get(BATCH + KEY)[1]["checks"][0]["level"],
                )
            proof.return_value = False
            self.assertIsNone(self.get(BATCH + KEY)[1]["checks"][0]["level"])


class PaseoProgressTest(_RowProgress):
    def test_a_reader_is_not_told_a_hidden_departure_went_uncited(self) -> None:
        self.path = self.path.rename(self.path.with_name(SID + ".jsonl"))
        self.save_goal(lines=("Leave unrelated.py alone",))
        assessment = self.departure()
        criteria = assessment["criteria"]
        criteria["line_1"] = criteria.pop("goal")
        criteria["goal"] = _unverifiable()
        self.record(assessment)
        self.assertEqual(1, len(self.entry()["assessment"]["criteria"]["line_1"]["cites"]))
        for providers in (("claude",), ()):
            with (
                self.subTest(providers=providers),
                named_machine(),
                cli_on_path(*providers),
                self.serving(self.cold(resume_id=SID)) as port,
            ):
                status, body = LeaseRoute.call(port, "GET", PANEL + SID)
                self.assertEqual(200, status)
                view = body["drift_view"]
                self.assertEqual(not providers, view["limited"])
                self.assertEqual(["line_1"] if providers else [], view["departures"])
                self.assertNotIn("no_departure_cited", body)

    def on_track(self) -> dict[str, Any]:
        through = START.timestamp() + self.session.seconds
        return _reading(
            {
                "goal": {
                    "result": reading_wording.RESULT_CONSISTENT,
                    "cites": [self.passing_check()],
                    "why": reading_wording.WHY_STANDS,
                }
            },
            read_at=through + 1,
            evidence_through=through,
        )

    def checked_codex(self, app: aggregate.Application) -> None:
        root = self.root / "rollouts"
        rollout = Rollout(self.root, thread=FULL)
        rollout.rows[0]["payload"]["session_id"] = FULL
        rollout.prompt("Review the queue")
        rollout.patch({str(self.root / "queue.py"): {"type": "add", "content": "pass"}})
        codex_fixture.CodexUsageTest()._rollout(root, "rollout-test.jsonl", self.now, rollout.rows)
        app.config = dataclasses.replace(
            self.config, store_roots={**self.config.store_roots, "codex.sessions": (str(root),)}
        )
        fact = record_pages._fact(app.config, json.dumps(rollout.rows[1]).encode(), "codex", FULL)
        assert fact
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                app.config,
                app.state,
                "codex",
                FULL,
                goal="Review the queue",
                lines=[],
                expected_revision=0,
                now=START.timestamp(),
            ),
        )
        check = _reading(
            {
                "goal": {
                    "result": reading_wording.RESULT_CONSISTENT,
                    "cites": [fact["fact_id"]],
                    "why": reading_wording.WHY_STANDS,
                }
            },
            read_at=START.timestamp() + 10,
        )
        self.assertEqual(
            "stored",
            annotation_readings.record_reading(
                app.config,
                app.state,
                "codex",
                FULL,
                assessment=cast("reading_records.Assessment", check),
            ),
        )

    def fixture_cases(self) -> list[dict[str, Any]]:
        self.path = self.path.rename(self.path.with_name(SID + ".jsonl"))
        self.session.rows[1]["uuid"] = FULL
        self.save_goal(lines=())
        self.record(self.on_track())
        scan = turns.scan_turns(self.config, self.state, str(self.path), "claude")
        app = self.cold(resume_id=SID, started_at=turns.started_at(scan))
        row = sessions.base_session("codex", FULL, "other")
        row.update(
            state="idle",
            last_activity=self.now,
            first_prompt="Review the queue",
            first_prompt_at=self.now - 5,
            codex_prompt_sources={
                "first_prompt": {"at": self.now - 5, "fact_id": "u1"},
                "title": None,
            },
        )
        app.harnesses += (
            harness_registry.HarnessSpec(
                key="codex",
                label="Codex",
                discover=lambda *_: True,
                collect=lambda *_: [row.copy()],
            ),
        )
        key = "claude:" + SID[:8]
        job = reading_slot.start_job(
            self.config,
            key,
            provider="claude",
            label="Claude",
            now=self.now,
            prepared_job_id="1" * 32,
        )
        assert job is not None
        self.addCleanup(reading_slot.end_job, self.config, key, expected_job=job)
        job.notice = lane_permission.note(
            self.config,
            kind="reading",
            provider="claude",
            destination="api.anthropic.com",
            content=reading_policy.CONTENT_VERSION,
            tool_output="api.anthropic.com",
            now=self.now,
        )
        cases = []
        with named_machine(), cli_on_path("claude", "codex"), self.serving(app) as port:
            app.warm_row_progress = None

            def read(path: str) -> None:
                status, body = LeaseRoute.call(port, "GET", path)
                cases.append({"path": path, "status": status, "body": body})

            read(BATCH + key)
            read(PANEL + SID)
            read("/api/paseo/session?harness=codex&sid=" + FULL)
            routes = self.get(port, "/api/data")["reading_routes"]
            for case, harness in zip(cases[1:3], ("claude", "codex"), strict=True):
                route = case["body"]["reading_route"]
                self.assertTrue(route["consent_token"] == routes[harness]["consent_token"])
            read(
                BATCH
                + key
                + "&session=codex:"
                + FULL
                + "&session="
                + key
                + "&session=claude:missing"
            )
            read(PANEL + "unknown")
            read(PANEL + SID + "&refresh=1")
            read(BATCH + key + "&observer_model=1")
            app.state.claude_transcript_collisions = frozenset({SID[:8]})
            read(PANEL + SID[:8])
            read(BATCH + key + "&session=codex:" + FULL)
            app.snapshot.clear()
            app.config = dataclasses.replace(self.config, model_calls_disabled=True)
            read("/api/paseo/session?harness=codex&sid=" + FULL)
            app.state.claude_transcript_collisions = frozenset()
            self.session.prompt("Now add tests")
            self.session.bash("pytest -q", "1 passed")
            self.session._entry("assistant", [{"type": "text", "text": "Done"}])
            self.session.save(self.path)
            app.snapshot.clear()
            read(PANEL + SID)
            self.checked_codex(app)
            row["active"] = True
            app.snapshot.clear()
            read("/api/paseo/session?harness=codex&sid=" + FULL)
            reading_slot.end_job(self.config, key, expected_job=job)
            app.config = self.config
            self.abstentions(app, read)
        return cases

    def abstentions(self, app: aggregate.Application, read: Callable[[str], None]) -> None:
        through = START.timestamp() + self.session.seconds
        for index, criterion in enumerate(
            (
                _unverifiable(),
                {
                    "result": reading_wording.RESULT_GOAL_UNCLEAR,
                    "why": reading_wording.WHY_STANDS,
                    "cites": [],
                },
            )
        ):
            self.record(
                _reading({"goal": criterion}, read_at=through + 2 + index, evidence_through=through)
            )
            app.snapshot.clear()
            read(PANEL + SID)
        with mock.patch("compass_runtime.annotation_readings.time.time", return_value=through + 4):
            annotation_readings.record_withheld(
                self.config,
                self.state,
                "claude",
                SID[:8],
                reason=reading_wording.WITHHELD_JOB_UNRECORDED,
                spent=False,
                job_id="a" * 32,
            )
        reading_policy.pause(self.config, now=self.now)
        app.snapshot.clear()
        read(PANEL + SID)

    def test_a_reader_gets_the_pinned_panel_for_each_provider_and_refusal(self) -> None:
        cases = self.fixture_cases()
        self.assertEqual(3595, cases[1]["body"]["running_for_seconds"])
        self.assertEqual(0, cases[1]["body"]["files_changed"])
        self.assertIsNone(cases[2]["body"]["running_for_seconds"])
        self.assertIsNone(cases[2]["body"]["files_changed"])
        self.assertEqual(1, cases[-4]["body"]["files_changed"])
        self.assertEqual(FULL, cases[1]["body"]["citations"][0]["uuid"])
        self.assertEqual(0, cases[1]["body"]["entries_since"])
        uncertain, vague, paused = [c["body"] for c in cases[-3:]]
        self.assertEqual("not_enough", uncertain["drift_view"]["analysis"]["level"])
        self.assertEqual({"goal"}, set(uncertain["line_steps"]))
        self.assertIsNone(uncertain["line_steps"]["goal"]["control"])
        self.assertEqual(
            reading_wording.RESULT_GOAL_UNCLEAR, vague["drift_view"]["lines"][0]["result"]
        )
        self.assertEqual("goal-editor", vague["next_step"]["control"])
        self.assertEqual({}, vague["line_steps"])
        self.assertEqual("model-calls-paused", paused["reading_reason"])
        self.assertTrue(paused["drift_view"]["latest_check_withheld"])
        self.assertEqual("Resume AI use on the Compass board.", paused["next_step"]["sentence"])
        self.assertEqual(3, cases[-5]["body"]["entries_since"])
        self.assertEqual(2, cases[-4]["body"]["citations"][0]["line"])
        self.assertIsNotNone(cases[-4]["body"]["checked_at"])
        self.assertIsNone(cases[-4]["body"]["entries_since"])
        for case in cases:
            if "keep_goal" in case["body"]:
                # The binding includes this run's temporary file identity and timestamps.
                request = case["body"]["keep_goal"]["request"]
                self.assertRegex(request["paseo_keep"], r"^[0-9a-f]{64}$")
                request["paseo_keep"] = "0" * 64
        self.assertEqual(json.loads(FIXTURE.read_text(encoding="utf-8")), cases)

    def check(self, port: int) -> dict[str, Any]:
        return cast("dict[str,Any]", self.get(port, BATCH + "claude:" + SID[:8])["checks"][0])

    def test_a_reader_keeps_the_badge_when_the_session_page_discovers_a_departure(self) -> None:
        self.save_goal(lines=())
        self.record(self.departure())
        app = self.cold()
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertIsNone(self.poll(port))
            with mock.patch.object(app, "collect", side_effect=OSError) as collect:
                self.assertEqual(levels.MEDIUM, self.page(port)["pill"]["level"])
                self.assertEqual(levels.MEDIUM, self.check(port).get("level"))
                collect.assert_not_called()
            self.assertEqual(levels.MEDIUM, self.poll(port))

    def test_a_reader_keeps_the_page_answer_if_marking_progress_fails(self) -> None:
        self.save_goal(lines=())
        self.record(self.departure())
        app = self.cold()
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertIsNone(self.poll(port))
            with mock.patch.object(app.snapshot, "progress_changed", side_effect=OSError) as mark:
                self.assertEqual(levels.MEDIUM, self.page(port)["pill"]["level"])
                mark.assert_called_once()
            self.assertEqual(levels.MEDIUM, self.check(port).get("level"))

    def test_a_reader_keeps_the_badge_when_the_harness_is_unreadable_during_the_page(
        self,
    ) -> None:
        self.save_goal(lines=())
        self.record(self.departure())
        app = self.cold()
        (spec,) = app.harnesses
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertIsNone(self.poll(port))
            failed = dataclasses.replace(spec, collect=mock.Mock(side_effect=PermissionError))
            with mock.patch.object(app, "harnesses", (failed,)):
                self.assertEqual(levels.MEDIUM, self.page(port)["pill"]["level"])
            self.assertEqual(levels.MEDIUM, self.check(port).get("level"))
            self.now += 30
            self.assertEqual(levels.MEDIUM, self.check(port).get("level"))
            self.assertEqual(levels.MEDIUM, self.poll(port))

    def test_a_reader_gets_new_progress_on_both_board_variants_after_opening_a_session(
        self,
    ) -> None:
        self.save_goal(lines=())
        self.record(self.departure())
        app = self.cold()
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertIsNone(self.poll(port))
            self.assertIsNone(self.get(port, "/api/data?all=1")["sessions"][0]["stored_progress"])
            panel = self.get(port, PANEL + SID[:8])
            self.assertEqual(levels.MEDIUM, panel["drift_view"]["pill"]["level"])
            self.assertEqual(levels.MEDIUM, self.page(port)["pill"]["level"])
            self.assertEqual(levels.MEDIUM, self.check(port).get("level"))
            self.assertEqual(levels.MEDIUM, self.poll(port))
            self.assertEqual(
                levels.MEDIUM, self.get(port, "/api/data?all=1")["sessions"][0]["stored_progress"]
            )

    def test_a_reader_sees_later_work_even_if_the_board_polled_during_the_page(self) -> None:
        self.save_goal(lines=())
        self.record(self.departure())
        self.session.write(str(Path(self.session.cwd) / "later.py"))
        self.session.save(self.path)
        app = self.cold()
        remember = row_progress.remember

        def poll_first(*args: Any) -> bool:
            self.now += app.config.collect_memo_sec + 1
            self.assertIsNone(self.poll(port))
            return remember(*args)

        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertIsNone(self.poll(port))
            with mock.patch.object(row_progress, "remember", side_effect=poll_first):
                self.assertEqual("work", self.page(port)["stale"]["kind"])
            badge = self.check(port)
            self.assertEqual("work", badge.get("absence"))
            self.assertTrue(badge["out_of_date"])
            self.assertIsNone(badge["level"])
            self.assertEqual(row_progress.OUT_OF_DATE, self.poll(port))

    def test_a_reader_gets_the_input_request_after_opening_a_session(self) -> None:
        self.save_goal(lines=())
        self.record(self.departure())
        app = self.cold()
        app.monotonic = lambda: self.now
        coordinator = observation.Observation(
            app, clock=app.clock, monotonic=app.monotonic, load_parent_claims=False
        )
        app.overlays = coordinator
        coordinator._collect("tick")
        client = app.state.streams.register(limit=8)
        assert client is not None
        self.addCleanup(app.state.streams.release, client)
        self.now += 1
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertEqual(levels.MEDIUM, self.page(port)["pill"]["level"])
            self.assertIsNone(client.wait(timeout=0))
            self.now += app.config.collect_memo_sec - 1
            coordinator.submit("claude", {"v": 1, "event": "input_requested", "session_id": SID})
            coordinator._collect("event")
            self.assertIsNotNone(client.wait(timeout=0))
            self.assertEqual("needs_input", self.get(port, "/api/data")["sessions"][0]["state"])

    def test_a_reader_cannot_revive_a_cleared_badge_by_finishing_a_session_read(self) -> None:
        self.save_goal(lines=())
        self.record(self.departure())
        app = self.cold()
        remember = row_progress.remember

        def clear_during_read(*args: Any) -> bool:
            changed = remember(*args)
            app.snapshot.clear()
            return changed

        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertIsNone(self.poll(port))
            with mock.patch.object(row_progress, "remember", side_effect=clear_during_read):
                self.assertEqual(levels.MEDIUM, self.page(port)["pill"]["level"])
            self.assertEqual("unavailable", self.check(port)["status"])

    def test_a_reader_keeps_both_badges_when_a_panel_discovers_a_departure(self) -> None:
        rows = self.seed_projects(held=2)
        app = self.projects_app(rows)
        with self.serving(app) as port:
            app.warm_row_progress = None
            keys = ["claude:" + r["sid"] for r in rows]
            batch = BATCH + "&session=".join(keys)
            self.get(port, "/api/project-context?project=fixture-0&session=" + keys[0])
            self.get(port, "/api/data")
            self.assertEqual(levels.MEDIUM, self.get(port, batch)["checks"][0]["level"])
            panel = self.get(port, PANEL + rows[1]["sid"])
            self.assertEqual(levels.MEDIUM, panel["drift_view"]["pill"]["level"])
            with mock.patch.object(app, "collect") as collect:
                self.assertEqual(
                    [levels.MEDIUM] * 2,
                    [item.get("level") for item in self.get(port, batch)["checks"]],
                )
                collect.assert_not_called()

    def test_a_reader_loses_on_track_when_another_board_saves_a_goal(self) -> None:
        self.check_proof("save")

    def test_a_reader_loses_on_track_when_the_annotation_file_disappears(self) -> None:
        self.check_proof("delete")

    def test_a_reader_loses_on_track_when_a_second_transcript_claims_the_prefix(self) -> None:
        self.check_proof("collision")

    def test_a_reader_loses_a_departure_when_a_second_transcript_claims_the_prefix(self) -> None:
        self.check_proof("collision", departure=True)

    def check_proof(self, change: str, *, departure: bool = False) -> None:
        self.save_goal(lines=())
        self.record(self.departure() if departure else self.on_track())
        app = self.cold(resume_id=self.path.stem)
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.page(port)
            self.poll(port)
            self.assertEqual(
                levels.MEDIUM if departure else levels.NONE_OR_LOW, self.check(port)["level"]
            )
            if change == "save":
                other = build_runtime_state(self.config, started=self.now)
                self.assertEqual(
                    "stored",
                    annotation_store.annotate(
                        self.config,
                        other,
                        "claude",
                        SID[:8],
                        goal="New goal",
                        lines=[],
                        expected_revision=1,
                        now=self.now + 1,
                    ),
                )
            elif change == "delete":
                Path(annotation_locks.store_path(self.config)).unlink()
            else:
                self.path.with_name(SID + ".jsonl").write_bytes(self.path.read_bytes())
            self.now += 31
            with mock.patch.object(app, "collect") as collect:
                self.assertIsNone(self.check(port).get("level"))
                collect.assert_not_called()


class PaseoTranscriptTest(LeaseRoute):
    def test_a_reader_polling_a_cold_board_never_starts_an_automatic_check(self) -> None:
        for path, expected in (
            (PANEL + "missing", 404),
            (PANEL + caps.SID, 200),
            (BATCH + "claude:target", 200),
            ("/api/data", 200),
        ):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                scenario = caps._Scenario(Path(tmp))
                scenario.grant()
                scenario.save_intent(caps.SID)
                scenario.poll("working")
                row = sessions.base_session("claude", caps.SID, "synthetic/project")
                row.update(state="idle", last_activity=scenario.now)
                app = scenario.app()
                app.harnesses = (
                    harness_registry.HarnessSpec(
                        key="claude",
                        label="Claude",
                        discover=lambda *_: True,
                        collect=lambda *_, row=row: [row.copy()],
                    ),
                )
                warmer = mock.Mock()
                with (
                    scenario.models(),
                    mock.patch.object(
                        reading_policy, "reserve", wraps=reading_policy.reserve
                    ) as reserve,
                    mock.patch.object(live_lease.Leases, "step") as tick,
                    self.serving(app) as port,
                ):
                    app.warm_row_progress = warmer
                    for _ in range(2):
                        self.assertEqual(expected, self.call(port, "GET", path)[0])
                    count = int(path == "/api/data")
                    self.assertEqual((count,) * 4, scenario.totals())
                    reserve.assert_not_called()
                    self.assertEqual(count, warmer.call_count)
                    tick.assert_not_called()

    def test_a_reader_cannot_follow_a_warm_claude_prefix_to_another_transcript(self) -> None:
        self.now = START.timestamp() + 60
        os.utime(self.path, (self.now, self.now))
        app = self.app()
        app.harnesses = (dataclasses.replace(app.harnesses[0], collect=claude.collect),)
        with self.serving(app) as port:
            app.collect_json(show_all=False)
            self.assertTrue(self.lease(port, "start", visible=False)[1]["ok"])
            status, panel = self.call(port, "GET", PANEL + SID)
            self.assertEqual(200, status)
            self.assertTrue(panel["live_monitor"]["on"])
            self.assertIsNotNone(panel["drift_view"]["estimate"])
            other = SID[:-1] + "2"
            replacement = self.path.with_name(other + ".jsonl")
            replacement.write_text(self.path.read_text().replace(SID, other))
            os.utime(replacement, (self.now, self.now))
            refused = (409, {"contract_version": 1, "reason": "ambiguous"})
            with self.subTest("both files"):
                self.assertEqual(refused, self.call(port, "GET", PANEL + SID))
            self.path.unlink()
            with self.subTest("badge after replacement"):
                self.assertEqual(
                    "ambiguous",
                    self.call(port, "GET", BATCH + "claude:" + SID)[1]["checks"][0]["status"],
                )
            self.assertEqual(refused, self.call(port, "GET", PANEL + SID))
            replacement.rename(self.path)
            self.session.save(self.path)

            def replace_during_read(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
                self.path.rename(replacement)
                return {"state": "ok", "entries": []}

            with mock.patch.object(
                focused_context, "_record_page", side_effect=replace_during_read
            ) as record:
                self.assertEqual(refused, self.call(port, "GET", PANEL + SID))
                record.assert_called_once()
            replacement.write_text(replacement.read_text().replace(SID, other))
            os.utime(replacement, (self.now, self.now))
            app.snapshot.clear()
            self.assertEqual(refused, self.call(port, "GET", PANEL + other))
            self.assertEqual(
                "ambiguous",
                self.call(port, "GET", BATCH + "claude:" + other)[1]["checks"][0]["status"],
            )

    def test_a_reader_cannot_reopen_a_foreign_draft_after_a_header_conflict(self) -> None:
        for mode in ("empty", "child", "role", "thread", "physical", "same-stamp", "foreign"):
            with self.subTest(mode=mode):
                self._check_panel_replacement(mode)

    def _check_panel_replacement(self, mode: str) -> None:
        app = self.app()
        app.snapshot.clear()
        root = self.root / mode
        app.config = dataclasses.replace(
            app.config, store_roots={**app.config.store_roots, "codex.sessions": (str(root),)}
        )
        app.harnesses = (
            harness_registry.HarnessSpec(
                key="codex", label="Codex", discover=lambda *_: True, collect=codex.collect
            ),
        )
        rollout = Rollout(self.root, thread=FULL)
        rollout.rows[0]["payload"].update(session_id=FULL, source="cli")
        rollout.prompt("Original")
        path = codex_fixture.CodexUsageTest()._rollout(
            root, "rollout-test.jsonl", self.now, rollout.rows
        )
        url = "/api/paseo/session?harness=codex&sid=" + FULL
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertEqual(200, self.call(port, "GET", url)[0])
            app.config = dataclasses.replace(app.config, collect_memo_sec=60)
            app.collect_json(show_all=False)
            old = path.stat()
            replacement = (
                path if mode in ("same-stamp", "role", "thread") else path.with_suffix(".new")
            )
            if mode == "empty":
                replacement.write_bytes(b"")
            elif mode in ("role", "child", "thread"):
                rollout.rows[0]["payload"].update(id=SID)
                if mode != "thread":
                    rollout.rows[0]["payload"].update(
                        thread_source="subagent", parent_thread_id=FULL
                    )
                replacement.write_text("".join(json.dumps(row) + "\n" for row in rollout.rows))
            else:
                text = path.read_text().replace("Original", "Foreign!")
                replacement.write_text(text if mode == "physical" else text.replace(FULL, SID))
            os.utime(replacement, ns=(old.st_mtime_ns, old.st_mtime_ns))
            if replacement != path:
                replacement.replace(path)
            with mock.patch.object(
                focused_context,
                "assemble_project_drift",
                wraps=focused_context.assemble_project_drift,
            ) as assemble:
                status, answer = self.call(port, "GET", url)
                self.assertEqual((409, "changed"), (status, answer.get("reason")))
                self.assertNotIn("session", answer)
                assemble.assert_not_called()
            if mode in ("same-stamp", "foreign"):
                self.assertEqual(404, self.call(port, "GET", url)[0])

    def test_a_reader_cannot_inherit_another_codex_sessions_goals_or_check(self) -> None:
        rollouts = self.root / "rollouts"
        config = build_runtime_config(
            environ={"HOME": str(self.root), "COMPASS_HOME": str(self.root / "codex-state")},
            platform_name="linux",
            os_name="posix",
            launcher_path=self.root / "server.py",
            store_root_overrides={"codex.sessions": str(rollouts)},
        )
        state = build_runtime_state(config, started=self.now)
        first = "a" * 64
        second = first + "-other"
        for sid in (first, second):
            codex_fixture.CodexUsageTest()._rollout(
                rollouts,
                f"rollout-{sid}.jsonl",
                self.now - 1,
                [
                    {
                        "type": "session_meta",
                        "payload": {"id": sid, "cwd": str(self.root), "source": "cli"},
                    },
                    {
                        "type": "event_msg",
                        "timestamp": "2026-09-24T03:00:05Z",
                        "payload": {"type": "user_message", "message": "Plan"},
                    },
                ],
            )
        # Earlier builds could save a goal and a reading under this truncated key.
        legacy = {
            "harness": "codex",
            "sid": first,
            "revisions": [
                {"n": n + 1, "at": self.now - 30 + n, "goal": goal, "lines": []}
                for n, goal in enumerate(("Earlier", "Current"))
            ],
            "assessment": _reading(
                {"goal": _unverifiable()}, revision_read=2, read_at=self.now - 10
            ),
        }
        self.assertTrue(annotation_file.save(config, (), raw=[legacy]))
        spec = harness_registry.HarnessSpec(
            key="codex", label="Codex", discover=lambda *_: True, collect=codex.collect
        )
        app = aggregate.Application(
            config,
            state,
            (spec,),
            native_notifier=lambda _: "",
            popup_notifier=lambda *_: None,
            diagnostic_sink=lambda _: None,
            clock=lambda: self.now,
        )
        with self.serving(app) as port:
            app.warm_row_progress = None
            rows = json.loads(app.collect_json(show_all=False)[1])["sessions"]
            self.assertCountEqual([first, second], [row["sid"] for row in rows])
            for sid in (first, second):
                with self.subTest(sid=sid):
                    self.assertEqual(
                        (409, {"contract_version": 1, "reason": "ambiguous"}),
                        self.call(port, "GET", "/api/paseo/session?harness=codex&sid=" + sid),
                    )
                    self.assertEqual(
                        [{"session": "codex:" + sid, "status": "ambiguous"}],
                        self.call(port, "GET", BATCH + "codex:" + sid)[1]["checks"],
                    )

    def link_transcript(self, link: Path, target: Path) -> None:
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("symlink creation not permitted")

    def test_a_reader_gets_no_file_total_for_a_claude_task_whose_transcript_link_is_broken(
        self,
    ) -> None:
        self.path.unlink()
        self.link_transcript(self.path, self.root / "missing.jsonl")
        tasks = self.root / "tasks"
        task = tasks / f"session-{SID[:8]}" / "1.json"
        task.parent.mkdir(parents=True)
        task.write_text(json.dumps({"id": "1", "subject": "Edit the parser"}))
        os.utime(task, (self.now, self.now))
        app = self.app()
        app.config = dataclasses.replace(
            app.config, store_roots={**app.config.store_roots, "claude.tasks": (str(tasks),)}
        )
        app.harnesses = (dataclasses.replace(app.harnesses[0], collect=claude.collect),)
        with self.serving(app) as port:
            status, body = self.call(port, "GET", PANEL + SID[:8])
            self.assertEqual(200, status)
            self.assertIsNone(body["session"]["resume_id"])
            self.assertIsNone(body["files_changed"])

    def test_a_reader_gets_no_file_total_when_a_collected_codex_rollout_target_vanishes(
        self,
    ) -> None:
        root = self.root / "rollouts"
        rollout = Rollout(self.root, thread=FULL)
        rollout.rows[0]["payload"]["session_id"] = FULL
        rollout.prompt("Edit two files")
        rollout.patch(
            {str(self.root / name): {"type": "add", "content": "pass"} for name in ("a.py", "b.py")}
        )
        link = codex_fixture.CodexUsageTest()._rollout(
            root, f"rollout-{FULL}.jsonl", self.now, rollout.rows
        )
        target = link.rename(self.root / "target.jsonl")
        self.link_transcript(link, target)
        app = self.app()
        app.config = dataclasses.replace(
            app.config, store_roots={**app.config.store_roots, "codex.sessions": (str(root),)}
        )
        app.harnesses = (
            harness_registry.HarnessSpec(
                key="codex", label="Codex", discover=lambda *_: True, collect=codex.collect
            ),
        )
        with self.serving(app) as port:
            app.warm_row_progress = None
            _, board = app.collect_json(show_all=False, passive=True)
            self.assertEqual([FULL], [row["sid"] for row in json.loads(board)["sessions"]])
            target.unlink()
            status, body = self.call(port, "GET", "/api/paseo/session?harness=codex&sid=" + FULL)
            self.assertEqual(200, status)
            self.assertIsNone(body["files_changed"])

    def test_a_reader_counts_distinct_workspace_writes_beyond_the_list_without_a_check(
        self,
    ) -> None:
        paths = [
            str(Path(self.session.cwd) / f"private-{i}.py")
            for i in range(tool_entries.TOOL_REPORT_MAX_ENTRIES + 1)
        ]
        for path in paths:
            self.session.write(path)
        self.session.edit(paths[0])
        self.session.write(str(self.root / "outside.py"))
        self.session.call("Write", {"file_path": "unfinished.py"})
        self.session.save(self.path)
        with (
            mock.patch.object(guarded_model.GuardedModel, "__call__") as attempts,
            mock.patch.object(reading_policy, "reserve") as spend,
            self.serving(self.app(resume_id=SID)) as port,
        ):
            for _ in range(2):
                status, panel = self.call(port, "GET", PANEL + SID)
                self.assertEqual(200, status)
                self.assertEqual(len(paths), panel["files_changed"])
                self.assertNotIn("private-", json.dumps(panel))
                self.assertNotIn("what_happened", panel)
                self.assertIsNone(panel["checked_at"])
            attempts.assert_not_called()
            spend.assert_not_called()

    def test_a_reader_gets_the_saved_goal_and_page_view_without_starting_a_check(self) -> None:
        with (
            mock.patch.object(guarded_model.GuardedModel, "__call__") as attempts,
            self.serving(self.app(resume_id=SID)) as port,
        ):
            status, panel = self.call(port, "GET", PANEL + SID)
            self.assertEqual(200, status)
            self.assertEqual(GOAL, panel["session"]["annotation_goal"])
            self.assertEqual(
                panel["drift_view"], self.focused(port)["sources"]["work"]["drift_views"][0]
            )
            self.assertIsNone(panel["checked_at"])
            self.assertIsNone(panel["reading_job"])
            self.assertFalse(panel["live_monitor"]["on"])
            self.assertEqual(0, attempts.call_count)


class _CodexPanel(LeaseRoute):
    def codex_app(self, rollout: Rollout, mtime: float) -> aggregate.Application:
        app = self.app()
        root = self.root / "rollouts"
        app.config = dataclasses.replace(
            app.config, store_roots={**app.config.store_roots, "codex.sessions": (str(root),)}
        )
        app.harnesses = (
            harness_registry.HarnessSpec(
                key="codex", label="Codex", discover=lambda *_: True, collect=codex.collect
            ),
        )
        codex_fixture.CodexUsageTest()._rollout(root, "rollout-test.jsonl", mtime, rollout.rows)
        return app

    def settled(self) -> tuple[Rollout, float]:
        rollout = Rollout(self.root, thread=FULL, start_ms=int((self.now - 60) * 1000))
        rollout.rows[0]["payload"].update(session_id=FULL, source="cli")
        rollout.prompt("Run the tests")
        rollout.command("pytest -q", "1 passed")
        for kind, payload in (
            (
                "response_item",
                {
                    "type": "message",
                    "role": "assistant",
                    "phase": "final_answer",
                    "content": [{"type": "output_text", "text": "The tests pass."}],
                },
            ),
            ("event_msg", {"type": "task_complete", "turn_id": "turn-1"}),
        ):
            rollout.ms += 2000
            rollout.rows.append({"timestamp": rollout._iso(), "type": kind, "payload": payload})
        return rollout, rollout.ms / 1000


class PanelKeepTest(_CodexPanel):
    WORDS = (
        "Verify billing first. " + "Check invoices. " * 14 + "Leave CSV alone.",
        "Run lint too.",
    )
    HEADERS: ClassVar = {"X-Compass-Client": "paseo"}

    def setUp(self) -> None:
        super().setUp()
        for words in self.WORDS:
            self.session.prompt(words)
        self.session.save(self.path)
        self.port = self.enterContext(self.serving(self.app(resume_id=SID)))

    def panel(self) -> dict[str, Any]:
        status, reply = self.call(self.port, "GET", PANEL + SID)
        self.assertEqual(200, status)
        return cast("dict[str, Any]", reply)

    def press(self, body: dict[str, Any]) -> tuple[int, Any]:
        return self.call(self.port, "POST", "/api/annotate", body, self.HEADERS)

    def target(self) -> dict[str, Any]:
        panel = self.panel()
        self.assertEqual(2, panel["drift_view"]["unsettled_count"])
        self.assertIsNotNone(panel.get("keep_goal"))
        return cast("dict[str, Any]", panel["keep_goal"])

    def test_a_reader_keeps_the_saved_goal_after_reviewing_every_later_message(self) -> None:
        with mock.patch.object(guarded_model.GuardedModel, "__call__") as attempts:
            keep = self.target()
            self.assertEqual(list(self.WORDS), [m["text"] for m in keep["messages"]])
            self.assertEqual(2, len({m["fact_id"] for m in keep["messages"]}))
            self.assertIn("keep the goal.", keep["sentence"])
            self.assertNotIn("on the Compass board", keep["sentence"])
            body = keep["request"]
            self.assertEqual(SID[:8], body["sid"])
            self.assertEqual(1, body["expected_revision"])
            self.assertEqual(START.timestamp() + self.session.seconds, body["settle_through"])
            self.assertEqual(body["settle_through"], keep["messages"][-1]["at"])
            self.assertNotIn("messages", body)
            status, reply = self.press(body)
            self.assertEqual((200, "stored", True), (status, reply["outcome"], reply["persisted"]))
            after = self.panel()
            self.assertNotIn("keep_goal", after)
            self.assertFalse(after["drift_view"]["unsettled"])
            self.assertEqual(GOAL, after["session"]["annotation_goal"])
            self.assertEqual(1, after["session"]["annotation_revision"])
            self.assertFalse(self.press(body)[1]["persisted"])
            attempts.assert_not_called()

    def test_the_reader_reviews_literal_command_words_before_keeping_the_goal(self) -> None:
        words = "Change <header> only. Keep <footer> unchanged."
        self.session.rows[-1]["message"]["content"] = prompt_command("review", words)
        self.session.save(self.path)
        keep = self.target()
        self.assertEqual("/review " + words, keep["messages"][-1]["text"])
        self.assertTrue(self.press(keep["request"])[1]["persisted"])

    def test_the_reader_cannot_keep_a_command_with_unclear_boundaries(self) -> None:
        raw = prompt_command("review", "Change <header>")
        for command in (
            raw + " omitted",
            raw + " " * 2000,
            raw.replace("</command-args>", "</command-name>"),
            raw.replace("<command-args>Change <header></command-args>", "omitted"),
            raw + " omitted</command-args>",
            raw.replace("Change", "<command-args>Change"),
            raw.replace("<command-args>", "omitted<command-args>"),
            raw.replace("Change", "<command-name>/other</command-name>Change"),
            raw.removesuffix("</command-args>"),
        ):
            with self.subTest(command=command):
                self.session.rows[-1]["message"]["content"] = command
                self.session.save(self.path)
                self.application.snapshot.clear()
                self.assertNotIn("keep_goal", self.panel())

    def test_a_reader_can_keep_after_a_harness_command_before_or_after_the_goal(self) -> None:
        for command, index in (("compact", 1), ("model", -1)):
            with self.subTest(command=command):
                rows = self.session.rows.copy()
                text = (
                    f"<command-name>/{command}</command-name>\n"
                    f"<command-message>{command}</command-message>"
                )
                control = rows[index] | {
                    "uuid": "control",
                    "message": {"role": "user", "content": text},
                }
                rows.insert(index, control)
                self.path.write_text("".join(json.dumps(r) + "\n" for r in rows))
                self.application.snapshot.clear()
                self.assertEqual(list(self.WORDS), [m["text"] for m in self.target()["messages"]])
                control["timestamp"] = None
                self.path.write_text("".join(json.dumps(r) + "\n" for r in rows))
                self.application.snapshot.clear()
                self.assertNotIn("keep_goal", self.panel())

    def test_a_reader_can_keep_after_a_copied_correction_and_review_only_the_follow_up(
        self,
    ) -> None:
        del self.session.rows[-2:]
        self.session.save(self.path)
        correction = "Please return to the saved goal and leave CSV untouched."
        self.assertEqual("stored", self.register(correction, now=self.now))
        self.session.prompt(correction)
        self.session.prompt("Run lint too.")
        self.session.save(self.path)
        panel = self.panel()
        self.assertEqual(1, panel["drift_view"]["unsettled_count"])
        self.assertIn("keep_goal", panel)
        self.assertEqual(["Run lint too."], [m["text"] for m in panel["keep_goal"]["messages"]])

    def test_a_reader_can_keep_after_a_closed_codex_hold_and_review_only_the_follow_up(
        self,
    ) -> None:
        rollout, stop = self.settled()
        app = self.codex_app(rollout, self.now)
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                app.config, app.state, "codex", FULL, goal="Run tests", now=stop
            ),
        )
        self.assertTrue(codex_holds.register(app.config, FULL, stop + 1))
        rollout.prompt("Compass correction: fix the failing test.")
        held_at = rollout.ms / 1000
        check = _reading(
            {
                "goal": {
                    "result": reading_wording.RESULT_CONSISTENT,
                    "cites": [],
                    "why": reading_wording.WHY_STANDS,
                }
            },
            read_at=held_at + 1,
            evidence_through=held_at,
            scope=reading_wording.SCOPE_LAST_TURN,
        )
        self.assertEqual(
            "stored",
            annotation_readings.record_reading(
                app.config,
                app.state,
                "codex",
                FULL,
                assessment=cast("reading_records.Assessment", check),
            ),
        )
        rollout.prompt("Check the build as well.")
        url = "/api/paseo/session?harness=codex&sid=" + FULL
        with self.serving(self.codex_app(rollout, self.now)) as port:
            panel = self.call(port, "GET", url)[1]
            self.assertEqual(1, panel["drift_view"]["unsettled_count"])
            self.assertIn("keep_goal", panel)
            messages = panel["keep_goal"]["messages"]
            self.assertEqual(["Check the build as well."], [m["text"] for m in messages])
            read = focused_context._record_page

            def stale(*args: Any, **kwargs: Any) -> dict[str, Any]:
                return read(*args, **kwargs) | {"hold_version": codex_holds.version(())}

            with mock.patch.object(focused_context, "_record_page", side_effect=stale):
                self.assertNotIn("keep_goal", self.call(port, "GET", url)[1])

        rollout.rows.append(rollout.rows[-2])
        with self.serving(self.codex_app(rollout, self.now)) as port:
            self.assertNotIn("keep_goal", self.call(port, "GET", url)[1])

    def test_a_reader_cannot_keep_over_a_cut_ambiguous_or_undated_message(self) -> None:
        for problem in (
            "cut",
            "padded",
            "expanded",
            "duplicate",
            "undated",
            "future",
            "foreign",
            "unreadable",
        ):
            with self.subTest(problem=problem):
                rows = self.session.rows.copy()
                message = rows[-2]
                if problem == "cut":
                    rows[-2] = message | {"message": {"role": "user", "content": "x" * 2000}}
                elif problem == "padded":
                    rows[-2] = message | {
                        "message": {
                            "role": "user",
                            "content": "Keep this" + " " * 2000 + "but remove that",
                        }
                    }
                elif problem == "expanded":
                    rows[-2] = message | {
                        "message": {
                            "role": "user",
                            "content": "--password 1 " * 86 + " " * 950 + "DELETE EVERYTHING",
                        }
                    }
                elif problem == "duplicate":
                    rows.append(message)
                elif problem == "undated":
                    rows.append(message | {"timestamp": None})
                elif problem == "future":
                    rows[-1] = message | {"timestamp": "2099-01-01T00:00:00Z"}
                elif problem == "foreign":
                    rows.append(message | {"sessionId": FULL})
                self.path.write_text("".join(json.dumps(r) + "\n" for r in rows))
                if problem == "unreadable":
                    with self.path.open("a") as stream:
                        stream.write("{\n")
                self.application.snapshot.clear()
                self.assertNotIn("keep_goal", self.panel())

    def test_a_reader_with_saved_lines_and_only_a_draft_goal_cannot_keep_it(self) -> None:
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                self.config,
                self.state,
                "claude",
                SID[:8],
                goal="",
                expected_revision=1,
                now=self.now,
            ),
        )
        self.application.snapshot.clear()
        panel = self.panel()
        self.assertTrue(panel["session"]["annotation_revision"])
        self.assertTrue(panel["drift_view"]["unsettled"])
        self.assertNotIn("keep_goal", panel)

    def test_a_reader_cannot_keep_over_another_answer_to_the_same_revision(self) -> None:
        keep = self.target()
        settle = annotation_store.settle

        def answer(*args: Any, **kwargs: Any) -> str:
            settle(
                self.config,
                self.state,
                "claude",
                SID[:8],
                through=keep["messages"][0]["at"],
                expected_revision=keep["request"]["expected_revision"],
                reviewed=[[keep["messages"][0]["fact_id"], keep["messages"][0]["at"]]],
                now=self.now,
            )
            return settle(*args, **kwargs)

        with mock.patch.object(annotation_store, "settle", side_effect=answer):
            self.assertFalse(self.press(keep["request"])[1]["persisted"])
        self.assertEqual(1, self.panel()["drift_view"]["unsettled_count"])

    def test_a_reader_is_sent_to_the_board_when_the_page_or_saved_goal_is_uncertain(self) -> None:
        # The row must still name the stored owner when individual records omit the id.
        for message in self.session.rows:
            message.pop("sessionId", None)
        self.session.save(self.path)
        self.target()
        render = paseo.panel

        def changed(app: Any, board: Any, row: Any, context: Any, page: Any, source: Any) -> Any:
            view = context["sources"]["work"]["drift_views"][0]
            view.update(view_change)
            return render(app, board, row | row_change, context, page | page_change, source)

        for page_change, row_change, view_change in (
            ({"reached_start": False}, {}, {}),
            ({"bound": "time"}, {}, {}),
            ({}, {"annotation_at": self.now}, {}),
            ({}, {"annotation_goal_unreadable": True}, {}),
            ({}, {"annotation_revision": 2}, {}),
            ({}, {"resume_id": FULL}, {}),
            ({}, {}, {"unsettled_count": 1}),
            ({}, {}, {"state": "unavailable"}),
        ):
            with (
                self.subTest(page=page_change, row=row_change, view=view_change),
                mock.patch.object(paseo, "panel", side_effect=changed),
            ):
                self.assertNotIn("keep_goal", self.panel())
        self.application.config = dataclasses.replace(
            self.config, session_source_page_max_bytes=self.path.stat().st_size - 1
        )
        self.assertNotIn("keep_goal", self.panel())

    def test_a_reader_cannot_keep_if_the_panel_skips_or_adds_a_message(self) -> None:
        candidates = drift_evidence.conflict_candidates

        def different(*args: Any, **kwargs: Any) -> Any:
            pending = candidates(*args, **kwargs)
            if not pending:
                return []
            if case == "missing":
                return pending[1:]
            if case == "changed time":
                return [dataclasses.replace(pending[0], at=pending[0].at + 1), *pending[1:]]
            if case == "gate":
                return [dataclasses.replace(pending[0], type="gate_decision"), *pending[1:]]
            return [dataclasses.replace(pending[0], id="extra"), *pending]

        for case in ("missing", "extra", "changed time", "gate"):
            self.application.state.drift_view_cache.clear()
            with (
                self.subTest(case=case),
                mock.patch.object(drift_evidence, "conflict_candidates", side_effect=different),
            ):
                self.assertNotIn("keep_goal", self.panel())

    def test_a_reader_must_review_changed_words_even_when_the_titles_and_times_match(self) -> None:
        body = self.target()["request"]
        with mock.patch.object(
            annotation_prompts, "direction_review", return_value=("Different words", False, True)
        ):
            self.assertFalse(self.press(body)[1]["persisted"])
        self.assertTrue(self.panel()["drift_view"]["unsettled"])

    def test_a_reader_gets_no_keep_offer_if_the_record_moves_during_review(self) -> None:
        review = annotation_prompts.direction_review

        def append(*args: Any, **kwargs: Any) -> tuple[str, bool, bool]:
            self.session.prompt("A later message")
            self.session.save(self.path)
            return review(*args, **kwargs)

        with mock.patch.object(annotation_prompts, "direction_review", side_effect=append):
            self.assertNotIn("keep_goal", self.panel())

    def test_a_reader_sees_masked_words_only_in_the_keep_offer(self) -> None:
        self.session.prompt("Build first.\nUse --password DEMO_ONLY locally.")
        self.session.save(self.path)
        message = self.panel()["keep_goal"]["messages"][-1]
        self.assertIn("Use --password", message["text"])
        self.assertNotIn("DEMO_ONLY", message["text"])

    def test_a_reader_cannot_keep_with_a_missing_or_changed_target_or_mix_in_an_edit(self) -> None:
        body = self.target()["request"]
        before = annotation_file.load(self.config)
        for key in ("paseo_keep", "expected_revision", "settle_through"):
            with self.subTest(missing=key):
                self.assertEqual(400, self.press({k: v for k, v in body.items() if k != key})[0])
        for extra in (
            {"goal": "Other"},
            {"clear": True},
            {"expected_revision": True},
            {"paseo_keep": None},
            {"paseo_keep": "short"},
            {"harness": "other"},
            {"settle_through": True},
            {"expected_revision": None},
        ):
            with self.subTest(extra=extra):
                self.assertEqual(400, self.press(body | extra)[0])
        for change in (
            {"paseo_keep": "0" * 64},
            {"settle_through": self.now},
            {"expected_revision": 2},
        ):
            with self.subTest(change=change):
                self.assertFalse(self.press(body | change)[1]["persisted"])
        self.assertEqual(before, annotation_file.load(self.config))

    def test_a_reader_cannot_keep_over_a_message_that_arrived_at_the_same_time(self) -> None:
        body = self.target()["request"]
        self.session.seconds -= 5
        self.session.prompt("Also change the CSV.")
        self.session.save(self.path)
        self.assertFalse(self.press(body)[1]["persisted"])
        self.assertEqual(3, self.panel()["drift_view"]["unsettled_count"])

    def test_a_reader_cannot_keep_after_the_record_changes_while_waiting_to_save(self) -> None:
        body = self.target()["request"]
        settle = annotation_store.settle
        original = annotation_file.load(self.config)
        store = Path(annotation_locks.store_path(self.config))
        other = SID[:-1] + "2"

        def replace_entry(*args: Any, **kwargs: Any) -> str:
            entries = annotation_file.load(self.config)
            revision = entries[0]["revisions"][-1]
            self.assertEqual(1, revision["n"])
            if field == "goal":
                revision["goal"] = "Review a different project."
            else:
                entries[0]["claude_id"] = other
            self.assertTrue(annotation_file.save(self.config, entries))
            if field == "claude_id":
                # Admit the replacement owner without moving the transcript. A rename
                # would also change the path in the digest and hide a missing owner.
                with mock.patch.object(annotation_file, "_native_id", return_value=other):
                    return settle(*args, **kwargs)
            return settle(*args, **kwargs)

        for field in ("goal", "claude_id"):
            with self.subTest(field=field):
                with mock.patch.object(
                    annotation_store, "settle", side_effect=replace_entry
                ) as save:
                    status, reply = self.press(body)
                saved = json.loads(store.read_bytes())["entries"][0]
                self.assertTrue(annotation_file.save(self.config, original))
                annotation_file.refresh(self.config, self.state)
                save.assert_called_once()
                self.assertEqual(
                    (200, "refused", False), (status, reply["outcome"], reply["persisted"])
                )
                self.assertNotIn("settled", saved)

        def change(*args: Any, **kwargs: Any) -> str:
            self.session.rows[-2]["message"]["content"][0]["text"] = (
                self.WORDS[0][:-10] + "Change CSV."
            )
            self.session.save(self.path)
            return settle(*args, **kwargs)

        with mock.patch.object(annotation_store, "settle", side_effect=change):
            self.assertFalse(self.press(body)[1]["persisted"])
        self.assertTrue(self.panel()["drift_view"]["unsettled"])

    def test_a_reader_cannot_keep_after_another_reader_saves_a_new_goal(self) -> None:
        body = self.target()["request"]
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                self.config, self.state, "claude", SID[:8], goal="Other", now=self.now
            ),
        )
        self.assertFalse(self.press(body)[1]["persisted"])
        self.assertNotIn("settled", annotation_file.load(self.config)[0])


class ReusedPrefixAfterChurnTest(LeaseRoute):
    """A new transcript reusing a short id never opens as the earlier session.

    The owner map bounds the ids whose file is gone. An id Compass still holds state under keeps
    its history past that bound: once it lost it, a new file with the same eight characters
    opened on the panel with the earlier session's saved goal.
    """

    REFUSED = (409, "ambiguous", "ambiguous")

    def setUp(self) -> None:
        super().setUp()
        self.now = START.timestamp() + 60
        os.utime(self.path, (self.now, self.now))
        self.raw = self.path.read_text()
        self.board = self.app()
        self.board.config = dataclasses.replace(self.board.config, max_cache_entries=2)
        self.board.harnesses = (
            dataclasses.replace(self.board.harnesses[0], collect=claude.collect),
        )

    def goal_row(self, port: int) -> dict[str, Any]:
        status, answer = self.call(port, "GET", "/api/session?harness=claude&sid=" + SID[:8])
        self.assertEqual(200, status)
        return cast("dict[str, Any]", answer["session"])

    def refused_goal(self, port: int) -> None:
        row = self.goal_row(port)
        self.assertEqual("", row["annotation_goal"])
        self.assertTrue(row["annotation_goal_unreadable"])
        self.assertIn("Keep a copy", row["annotation_binding_why"])
        self.assertIsNone(row["annotation_revision"])
        self.assertEqual([], self.call(port, "GET", "/api/annotations")[1]["annotations"])

    def refused_save(self, port: int, **change: Any) -> None:
        path = Path(annotation_locks.store_path(self.config))
        before = path.read_bytes() if path.exists() else None
        status, reply = self.call(
            port, "POST", "/api/annotate", {"harness": "claude", "sid": SID[:8], **change}
        )
        self.assertEqual(200, status)
        self.assertEqual("refused", reply["outcome"])
        self.assertFalse(reply["persisted"])
        self.assertEqual("unmatchable_session", reply["reason"]["code"])
        advice = (
            "Select the session again" if "group" in change or "clear" in change else "Keep a copy"
        )
        self.assertIn(advice, reply["reason"]["message"])
        self.assertIsNone(reply["revision"])
        self.assertIsNone(reply["saved_revision"])
        self.assertEqual(before, path.read_bytes() if path.exists() else None)

    def test_a_reader_reopening_the_same_goal_after_a_restart_keeps_its_owner_private(self) -> None:
        self.board.state = build_runtime_state(self.config, started=self.now)
        with self.serving(self.board) as port:
            row = self.goal_row(port)
            self.assertEqual(GOAL, row["annotation_goal"])
            self.assertEqual("", row["annotation_binding_why"])
            self.assertNotIn("claude_id", json.dumps(row))
            history = self.call(port, "GET", "/api/annotations")[1]
            self.assertEqual(GOAL, history["annotations"][0]["goal"])
            self.assertNotIn(SID, json.dumps(history))
            self.assertNotIn("claude_id", json.dumps(history))
            path = Path(annotation_locks.store_path(self.config))
            raw = json.loads(path.read_bytes())
            raw["entries"][0]["revisions"] = [{"shape": "from a later build"}]
            path.write_text(json.dumps(raw))
            before = path.read_bytes()
            self.refresh()
            row = self.goal_row(port)
            why = (
                "Compass found a saved goal record for this session but can't read it. "
                "Open the session in the version of Compass that saved it."
            )
            with self.subTest(case="newer schema"):
                self.assertTrue(row["annotation_goal_unreadable"])
                self.assertEqual(why, row["annotation_goal_why"])
                self.assertEqual("", row["annotation_binding_why"])
            for change in ({"goal": "Edited"}, {"settle_through": self.now}):
                with self.subTest(change=change):
                    _, reply = self.call(
                        port,
                        "POST",
                        "/api/annotate",
                        {"harness": "claude", "sid": SID[:8], **change},
                    )
                    self.assertFalse(reply["persisted"])
                    self.assertEqual(
                        "unreadable" if "goal" in change else "refused", reply["outcome"]
                    )
                    self.assertEqual(
                        {
                            "code": "unreadable_revision",
                            "message": why
                            + " Your changes weren't saved. Keep a copy of what you typed.",
                        },
                        reply["reason"],
                    )
                    self.assertEqual(before, path.read_bytes())

    def test_a_reader_never_hears_a_replaced_transcripts_unreadable_goal_is_theirs(self) -> None:
        path = Path(annotation_locks.store_path(self.config))
        raw = json.loads(path.read_bytes())
        raw["entries"][0]["revisions"][0]["lines"] = [{"source": "future", "text": "Private"}]
        path.write_text(json.dumps(raw))
        before = path.read_bytes()
        other = SID[:-1] + "2"
        self.path.unlink()
        self.make(other)
        self.board.state = build_runtime_state(self.config, started=self.now)
        with self.serving(self.board) as port:
            row = self.goal_row(port)
            self.assertEqual(other, row["resume_id"])
            with self.subTest(action="open"):
                self.assertEqual("", row["annotation_goal_why"])
                self.assertNotIn("Private", json.dumps(row))
                self.refused_goal(port)
            self.refused_save(port, goal="Edit", expected_resume_id=other)
            self.assertEqual(before, path.read_bytes())

    def test_a_reader_cannot_see_or_edit_the_previous_goal_after_a_cold_replacement(self) -> None:
        entry = annotation_file.load(self.config)[0]
        for case in (
            "changed during collection",
            "cached legacy",
            "missing resume",
            "missing path",
        ):
            with self.subTest(case=case):
                cached = entry.copy()
                native = SID[:-1] + "2" if case == "changed during collection" else SID
                if case == "cached legacy":
                    cached.pop("claude_id", None)
                row: Any = {
                    "harness": "claude",
                    "sid": SID[:8],
                    "resume_id": None if case == "missing resume" else native,
                }
                owner = (
                    None if case == "missing path" else str(self.path.with_name(native + ".jsonl"))
                )
                board_rows._attach_annotations([row], (cached,), claude_owners={SID[:8]: owner})
                self.assertEqual("", row["annotation_goal"])
                self.assertTrue(row["annotation_goal_unreadable"])
                self.assertIn("Keep a copy", row["annotation_binding_why"])
        self.path.unlink()
        other = SID[:-1] + "2"
        self.make(other)
        self.board.state = build_runtime_state(self.config, started=self.now)
        with self.serving(self.board) as port:
            self.assertEqual(other, self.goal_row(port)["resume_id"])
            self.refused_goal(port)
            self.refused_save(port, goal="New goal", expected_revision=1)
            self.assertNotIn(GOAL, json.dumps(self.call(port, "GET", PANEL + other)))

    def test_a_reader_cannot_discard_the_previous_goal_after_a_warm_replacement(self) -> None:
        with self.serving(self.board) as port:
            self.assertEqual(GOAL, self.goal_row(port)["annotation_goal"])
            self.path.unlink()
            self.make(SID[:-1] + "2")
            self.assertEqual([], self.call(port, "GET", "/api/annotations")[1]["annotations"])
            self.refresh()
            self.refused_goal(port)
            self.refused_save(port, clear=True, expected_revision=1)

            with self.subTest(case="second dashboard"):
                Path(annotation_locks.store_path(self.config)).unlink()
                second = build_runtime_state(self.config, started=self.now)
                self.assertEqual(
                    "stored",
                    annotation_store.annotate(
                        self.config, second, "claude", SID[:8], goal="Second"
                    ),
                )
                self.refresh()
                self.refused_goal(port)
                self.refused_save(port, goal="Second", expected_revision=1)

    def test_a_reader_cannot_change_a_goal_while_two_files_share_the_key(self) -> None:
        with self.serving(self.board) as port:
            self.assertEqual(GOAL, self.goal_row(port)["annotation_goal"])
            self.refused_save(
                port, goal="Wrong view", expected_revision=1, expected_resume_id=SID[:-1] + "2"
            )
            twin = self.make(SID[:-1] + "2")
            hidden = twin.parent.parent / "second"
            hidden.mkdir()
            twin.rename(hidden / twin.name)
            scan = os.scandir

            def partial(directory: Any) -> Any:
                if str(directory) == str(hidden):
                    raise PermissionError
                return scan(directory)

            with (
                self.subTest(case="partial"),
                mock.patch.object(os, "scandir", side_effect=partial),
            ):
                self.refresh()
                self.refused_goal(port)
                self.refused_save(port, goal="Edited", expected_revision=1)
            self.refresh()
            self.refused_goal(port)
            self.refused_save(port, group="Review")

            # Either file can be enumerated last. Neither may win, even on a cold read.
            store = Path(annotation_locks.store_path(self.config))
            original = store.read_bytes()
            raw = json.loads(original)
            for native in (SID, twin.stem):
                with self.subTest(owner=native):
                    raw["entries"][0]["claude_id"] = native
                    store.write_text(json.dumps(raw))
                    self.assertFalse(annotation_file.load(self.config))
            store.write_bytes(original)
            spawn = mock.Mock()
            self.board.unasked_lane = unasked.Lane(
                self.config, popup_notifier=mock.Mock(), spawn=spawn
            )
            self.board.collect(show_all=True)
            (hidden / twin.name).unlink()
            os.utime(self.path, (self.now - 300, self.now - 300))
            self.board.snapshot.clear()
            lane = self.board.unasked_lane
            with mock.patch.object(lane, "consider", wraps=lane.consider) as consider:
                self.board.collect(show_all=True)
            with self.subTest(case="unasked"):
                spawn.assert_not_called()
                self.assertFalse(consider.call_args.args[2])
            with self.subTest(case="restored"):
                self.refused_goal(port)
            with self.subTest(case="explicit reading"):
                self.assertFalse(annotation_file.fresh(self.config, self.board.state).entries)
            for change in (
                {"group": ""},
                {"group": "Review"},
                {"goal": GOAL, "expected_revision": 1},
            ):
                with self.subTest(change=change):
                    self.refused_save(port, **change)
            self.board.state = build_runtime_state(self.config, started=self.now)
            self.refresh()
            self.assertEqual(GOAL, self.goal_row(port)["annotation_goal"])

    def test_a_reader_cannot_save_a_first_goal_if_the_transcript_changed_while_editing(
        self,
    ) -> None:
        path = Path(annotation_locks.store_path(self.config))
        other = SID[:-1] + "2"
        for case in ("warm", "restart", "eviction"):
            with self.subTest(case=case), self.serving(self.board) as port:
                path.unlink(missing_ok=True)
                self.path.with_name(other + ".jsonl").unlink(missing_ok=True)
                self.make(SID)
                self.board.state = build_runtime_state(self.config, started=self.now)
                self.refresh()
                draft = self.goal_row(port)
                self.assertEqual(SID, draft["resume_id"])
                self.path.unlink()
                if case == "eviction":
                    self.refresh()
                    self.churn(3)
                    self.assertNotIn(SID[:8], self.board.state.claude_transcript_owners or {})
                self.make(other)
                if case == "restart":
                    self.board.state = build_runtime_state(self.config, started=self.now)
                if case != "warm":
                    self.refresh()
                self.refused_save(
                    port,
                    goal="For the original",
                    expected_revision=0,
                    expected_resume_id=draft["resume_id"],
                )
                self.assertFalse(path.exists())
                self.board.state = build_runtime_state(self.config, started=self.now)
                self.refresh()
                current = self.goal_row(port)
                self.assertEqual(other, current["resume_id"])
                self.assertEqual("", current["annotation_goal"])
                self.refused_save(port, goal="No proof", expected_revision=0)
                _, reply = self.call(
                    port,
                    "POST",
                    "/api/annotate",
                    {
                        "harness": "claude",
                        "sid": SID[:8],
                        "goal": "For the new session",
                        "expected_revision": 0,
                        "expected_resume_id": current["resume_id"],
                    },
                )
                self.assertTrue(reply["persisted"])
                self.assertEqual("For the new session", self.goal_row(port)["annotation_goal"])

    def test_a_reader_keeps_a_legacy_goal_on_disk_without_giving_it_to_the_only_match(self) -> None:
        path = Path(annotation_locks.store_path(self.config))
        legacy = {
            "harness": "claude",
            "sid": SID[:8],
            "revisions": [{"n": 1, "goal": GOAL, "at": 1, "lines": []}],
        }
        marker = {"harness": "claude", "sid": "abcd1234", "revisions": [], "discarded": 2}
        self.assertTrue(annotation_file.save(self.config, (), raw=[legacy, marker]))
        self.assertEqual(
            annotation_words.FORGET_KEPT_UNBOUND, annotation_discard.forget(self.config)
        )
        with self.serving(self.board) as port:
            self.refused_goal(port)
            self.refused_save(port, goal="Replacement")
            self.assertEqual(
                "stored",
                annotation_store.annotate(self.config, self.state, "pi", SID[:8], goal="Other"),
            )
            self.assertIn(legacy, json.loads(path.read_bytes())["entries"])
            self.assertIn(marker, json.loads(path.read_bytes())["entries"])

    def make(self, sid: str) -> Path:
        path = self.path.with_name(sid + ".jsonl")
        path.write_text(self.raw.replace(SID, sid))
        os.utime(path, (self.now, self.now))
        return path

    def churn(self, count: int = 2) -> None:
        """Files that come and go, enough to fill the allowance for ids without a file."""
        fillers = [self.path.with_name(f"{n:08x}{SID[8:]}.jsonl") for n in range(count)]
        for path in fillers:
            path.touch()
            os.utime(path, (1, 1))
        self.refresh()
        for path in fillers:
            path.unlink()
        self.refresh()

    def refresh(self) -> None:
        self.board.snapshot.clear()
        self.board.collect_json(show_all=False, passive=True)

    def answer(self, port: int, sid: str) -> tuple[int, Any, str]:
        """The panel's status and reason, or its goal when it opens, and the badge's status."""
        self.board.snapshot.clear()
        status, panel = self.call(port, "GET", PANEL + sid)
        said = panel["session"]["annotation_goal"] if status == 200 else panel.get("reason")
        badge = self.call(port, "GET", BATCH + "claude:" + sid)[1]["checks"][0]["status"]
        return status, said, badge

    def test_a_new_session_never_opens_with_a_goal_saved_before_churn(self) -> None:
        with self.serving(self.board) as port:
            self.assertEqual((200, GOAL, "ok"), self.answer(port, SID))
            self.path.unlink()
            self.refresh()
            self.churn()
            self.make(SID[:-1] + "2")
            self.assertEqual(self.REFUSED, self.answer(port, SID[:-1] + "2"))

    def test_a_sessions_own_file_coming_back_after_churn_still_opens(self) -> None:
        # A volume unmounted or a synced folder evicted, then restored: the same file, so
        # the history kept under the saved goal names it as the owner.
        with self.serving(self.board) as port:
            self.assertEqual((200, GOAL, "ok"), self.answer(port, SID))
            away = self.path.with_suffix(".away")
            self.path.rename(away)
            self.refresh()
            self.churn()
            away.rename(self.path)
            self.assertEqual((200, GOAL, "ok"), self.answer(port, SID))

    def test_a_vanished_collision_stays_refused_after_churn(self) -> None:
        with self.serving(self.board) as port:
            self.assertEqual((200, GOAL, "ok"), self.answer(port, SID))
            twin = self.make(SID[:-1] + "3")
            self.refresh()
            twin.unlink()
            self.path.unlink()
            self.refresh()
            self.churn()
            self.make(SID[:-1] + "2")
            self.assertEqual(self.REFUSED, self.answer(port, SID[:-1] + "2"))

    def test_saved_state_with_no_owner_on_record_is_refused(self) -> None:
        # The goal's own file is gone before this board ever saw it, so nothing says which
        # file it belonged to. Only the first collection accepts every file it finds.
        self.path.unlink()
        with self.serving(self.board) as port:
            self.refresh()
            self.make(SID[:-1] + "2")
            self.assertEqual(self.REFUSED, self.answer(port, SID[:-1] + "2"))

    def test_a_file_still_on_disk_does_not_use_the_allowance(self) -> None:
        # Neither id holds any state, so only the allowance keeps their history. The
        # fixture's own file stays on disk throughout and must not take a slot.
        gone = ["a1a1a1a1" + SID[8:-1] + "1", "b2b2b2b2" + SID[8:-1] + "1"]
        with self.serving(self.board) as port:
            paths = [self.make(sid) for sid in gone]
            self.refresh()
            for path in paths:
                path.unlink()
            self.refresh()
            for sid in gone:
                reused = sid[:-1] + "2"
                self.make(reused)
                self.assertEqual(self.REFUSED, self.answer(port, reused), reused)

    def test_a_collision_without_saved_state_stays_refused_once_both_files_go(self) -> None:
        pair = ["c3c3c3c3" + SID[8:-1] + "1", "c3c3c3c3" + SID[8:-1] + "3"]
        with self.serving(self.board) as port:
            paths = [self.make(sid) for sid in pair]
            self.refresh()
            for path in paths:
                path.unlink()
            self.refresh()
            self.make(pair[0][:-1] + "2")
            self.assertEqual(self.REFUSED, self.answer(port, pair[0][:-1] + "2"))

    def test_a_new_session_past_the_cap_opens(self) -> None:
        with self.serving(self.board) as port:
            self.assertEqual((200, GOAL, "ok"), self.answer(port, SID))
            for n in range(4):
                self.make(f"d{n}d{n}d{n}d{n}" + SID[8:])
            self.refresh()
            self.churn()
            fresh = "abababab" + SID[8:]
            self.make(fresh)
            self.assertEqual((200, "", "ok"), self.answer(port, fresh))

    def test_a_lease_holds_its_short_id_until_it_ends(self) -> None:
        with self.serving(self.board) as port:
            self.board.collect_json(show_all=False)
            self.assertNotIn(SID[:8], self.board.state.claude_lease_sids)
            self.assertTrue(self.lease(port, "start", visible=False)[1]["ok"])
            self.assertEqual(frozenset({SID[:8]}), self.board.state.claude_lease_sids)
            self.assertIn(SID[:8], claude.retained_keys(self.board.state))
            self.lease(port, "stop")
            self.assertEqual(frozenset(), self.board.state.claude_lease_sids)


class FirstMessageDraftTest(LeaseRoute):
    """The panel drafts a goal from the first message's words, not the board's 140-character
    preview, and adopting that draft stores those words (DEC-24 item 2)."""

    WORDS = " ".join(
        f"Step {n}: move the invoice export to the new queue and keep the old CSV columns."
        for n in range(1, 7)
    )

    def setUp(self) -> None:
        # The route's setUp without its saved goal: a draft shows only over no goal.
        super(LeaseRoute, self).setUp()
        patch = mock.patch.object(reading_route, "destination", return_value="api.anthropic.com")
        patch.start()
        self.addCleanup(patch.stop)

    def claude_app(self, words: str) -> aggregate.Application:
        self.session = type(self.session)(Path(self.session.cwd))
        self.session.prompt(words)
        self.session.bash("pytest -q", "1 passed")
        self.path.unlink()
        self.path = self.path.with_name(SID + ".jsonl")
        self.session.save(self.path)
        self.now = START.timestamp() + 60
        os.utime(self.path, (self.now, self.now))
        app = self.app()
        app.harnesses = (dataclasses.replace(app.harnesses[0], collect=claude.collect),)
        return app

    def codex_app(self, words: str) -> aggregate.Application:
        app = self.app()
        root = self.root / "rollouts"
        app.config = dataclasses.replace(
            app.config, store_roots={**app.config.store_roots, "codex.sessions": (str(root),)}
        )
        app.harnesses = (
            harness_registry.HarnessSpec(
                key="codex", label="Codex", discover=lambda *_: True, collect=codex.collect
            ),
        )
        rollout = Rollout(self.root, thread=FULL, start_ms=int((self.now - 30) * 1000))
        rollout.rows[0]["payload"].update(session_id=FULL, source="cli")
        rollout.prompt(words)
        codex_fixture.CodexUsageTest()._rollout(root, "rollout-test.jsonl", self.now, rollout.rows)
        return app

    def drafted(self, port: int, harness: str, sid: str) -> dict[str, Any]:
        self.application.snapshot.clear()
        status, panel = self.call(port, "GET", f"/api/paseo/session?harness={harness}&sid={sid}")
        self.assertEqual(200, status, panel)
        self.assertIsNotNone(panel["draft"], panel)
        return cast("dict[str, Any]", panel["draft"])

    def adopt(self, port: int, harness: str, sid: str, draft: dict[str, Any]) -> str:
        key = SID[:8] if harness == "claude" else sid
        body = {
            "harness": harness,
            "sid": key,
            "adopt": draft["source"],
            "expected_prompt": draft["text"],
            "expected_prompt_at": draft["at"],
            "expected_revision": 0,
            **({"prompt_fact": draft["fact_id"]} if draft.get("fact_id") else {}),
        }
        status, answer = self.call(port, "POST", "/api/annotate", body)
        self.assertEqual(200, status, answer)
        entry = annotation_file.find(annotation_file.load(self.config), harness, key)
        assert entry is not None, answer
        return str(entry["revisions"][-1]["goal"])

    def test_a_reader_adopts_the_first_messages_words_not_its_preview(self) -> None:
        for harness in ("claude", "codex"):
            with self.subTest(harness=harness):
                app = (
                    self.claude_app(self.WORDS)
                    if harness == "claude"
                    else self.codex_app(self.WORDS)
                )
                sid = SID if harness == "claude" else FULL
                with self.serving(app) as port:
                    app.warm_row_progress = None
                    draft = self.drafted(port, harness, sid)
                    self.assertEqual("first-prompt", draft["source"])
                    self.assertEqual(self.WORDS, draft["text"])
                    self.assertIs(False, draft["cut"])
                    self.assertEqual(self.WORDS, self.adopt(port, harness, sid, draft))

    def test_a_reader_sees_a_first_message_past_the_goals_bound_marked_as_cut(self) -> None:
        words = (self.WORDS + " ") * 4
        self.assertGreater(len(words), self.config.annotation_goal_cap_chars)
        app = self.claude_app(words)
        with self.serving(app) as port:
            app.warm_row_progress = None
            draft = self.drafted(port, "claude", SID)
            self.assertIs(True, draft["cut"])
            self.assertLessEqual(len(draft["text"]), self.config.annotation_goal_cap_chars)
            self.assertTrue(words.startswith(draft["text"].rstrip("…").rstrip()))
            saved = self.adopt(port, "claude", SID, draft)
            self.assertEqual(draft["text"], saved)

    def test_the_boards_preview_draft_still_adopts(self) -> None:
        app = self.claude_app(self.WORDS)
        with self.serving(app) as port:
            app.warm_row_progress = None
            (row,) = self.call(port, "GET", "/api/data")[1]["sessions"]
            preview = {"source": "first-prompt", "text": row["first_prompt"]}
            preview["at"] = row["first_prompt_at"]
            self.assertNotEqual(self.WORDS, preview["text"])
            self.assertEqual(preview["text"], self.adopt(port, "claude", SID, preview))

    TWO_LINES = "Fix the build.\nDone when tests pass."
    FOLDED = "Fix the build. Done when tests pass."

    def peer_app(self, words: str) -> aggregate.Application:
        app = self.claude_app(words)
        origin = {"kind": "peer", "verifiedLocal": True, "name": "helper", "body": words}
        self.session.rows[0].update(isMeta=True, origin=origin)
        self.session.save(self.path)
        os.utime(self.path, (self.now, self.now))
        return app

    def mirrored_app(self, words: str) -> aggregate.Application:
        # Codex writes an `event_msg/user_message` mirror before the native record, same time.
        app = self.codex_app(words)
        path = next((self.root / "rollouts").rglob("*.jsonl"))
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        mirror = {"type": "user_message", "message": words}
        rows.insert(1, {"timestamp": rows[1]["timestamp"], "type": "event_msg", "payload": mirror})
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        os.utime(path, (self.now, self.now))
        return app

    def test_a_reader_gets_every_line_of_the_first_message_whichever_record_holds_it(
        self,
    ) -> None:
        padded = "Fix the build." + " " * 1990 + "Done when tests pass."
        cases = (
            ("sent by another session", "claude", self.peer_app, self.TWO_LINES),
            ("a Codex mirror line", "codex", self.mirrored_app, self.TWO_LINES),
            ("padded past the record reader's bound", "claude", self.claude_app, padded),
        )
        for name, harness, make, words in cases:
            with self.subTest(name):
                self.setUp()
                app = make(words)
                sid = SID if harness == "claude" else FULL
                with self.serving(app) as port:
                    app.warm_row_progress = None
                    draft = self.drafted(port, harness, sid)
                    self.assertEqual(self.FOLDED, draft["text"])
                    self.assertIs(False, draft["cut"])
                    self.assertEqual(self.FOLDED, self.adopt(port, harness, sid, draft))

    def test_a_reader_never_sees_a_preview_called_whole_when_its_words_are_unread(self) -> None:
        app = self.claude_app(self.TWO_LINES)
        with (
            mock.patch.object(transcript_words, "first_prompt_words", return_value=None),
            self.serving(app) as port,
        ):
            app.warm_row_progress = None
            draft = self.drafted(port, "claude", SID)
        self.assertEqual("Fix the build.", draft["text"])
        self.assertIs(True, draft["cut"])

    def test_a_reader_sees_a_named_secret_masked_across_lines(self) -> None:
        app = self.claude_app("Fix the build.\nUse --password DEMO_ONLY for local tests.")
        with self.serving(app) as port:
            app.warm_row_progress = None
            draft = self.drafted(port, "claude", SID)
            self.assertNotIn("DEMO_ONLY", draft["text"])
            self.assertTrue(draft["text"].startswith("Fix the build. Use --password "))
            self.assertEqual(draft["text"], self.adopt(port, "claude", SID, draft))

    def test_the_reader_sees_a_cut_when_masking_expands_the_first_message(self) -> None:
        app = self.claude_app("a" * 987 + " --token\u202ex Z")
        with self.serving(app) as port:
            app.warm_row_progress = None
            draft = self.drafted(port, "claude", SID)
        self.assertTrue(draft["cut"])
        self.assertNotIn(" Z", draft["text"])

    def test_a_first_message_at_the_bound_is_whole_and_one_past_it_is_cut(self) -> None:
        cap = self.config.annotation_goal_cap_chars
        for length, cut in ((cap, False), (cap + 1, True)):
            with self.subTest(length=length):
                self.setUp()
                app = self.claude_app("x" * length)
                with self.serving(app) as port:
                    app.warm_row_progress = None
                    draft = self.drafted(port, "claude", SID)
                self.assertIs(cut, draft["cut"])
                self.assertLessEqual(len(draft["text"]), cap)

    def test_words_the_first_message_never_held_are_refused_and_nothing_is_stored(self) -> None:
        app = self.claude_app(self.TWO_LINES)
        with self.serving(app) as port:
            app.warm_row_progress = None
            draft = self.drafted(port, "claude", SID)
            forged = {**draft, "text": self.TWO_LINES + " Also delete the backups."}
            body = {
                "harness": "claude",
                "sid": SID[:8],
                "adopt": forged["source"],
                "expected_prompt": forged["text"],
                "expected_prompt_at": forged["at"],
                "expected_revision": 0,
            }
            answer = self.call(port, "POST", "/api/annotate", body)[1]
            # The whole words under another source than the first prompt's are refused too.
            other = {**body, "expected_prompt": draft["text"], "adopt": "latest-prompt"}
            other_answer = self.call(port, "POST", "/api/annotate", other)[1]
        self.assertEqual(annotation_words.OUTCOME_REFUSED, answer["outcome"])
        self.assertEqual(annotation_words.OUTCOME_REFUSED, other_answer["outcome"])
        self.assertIsNone(
            annotation_file.find(annotation_file.load(self.config), "claude", SID[:8])
        )

    def test_a_codex_first_message_names_its_own_fact_or_adopts_nothing(self) -> None:
        app = self.codex_app(self.TWO_LINES)
        with self.serving(app) as port:
            app.warm_row_progress = None
            draft = self.drafted(port, "codex", FULL)
            (row,) = self.call(port, "GET", "/api/data")[1]["sessions"]
            self.assertEqual(
                row["codex_prompt_sources"]["first_prompt"]["fact_id"], draft["fact_id"]
            )
            body = {
                "harness": "codex",
                "sid": FULL,
                "adopt": draft["source"],
                "expected_prompt": draft["text"],
                "expected_prompt_at": draft["at"],
                "expected_revision": 0,
                "prompt_fact": "fact:" + "0" * 16,
            }
            answer = self.call(port, "POST", "/api/annotate", body)[1]
            self.assertEqual(annotation_words.OUTCOME_REFUSED, answer["outcome"])
            self.assertIsNone(
                annotation_file.find(annotation_file.load(self.config), "codex", FULL)
            )
            # A row whose native message is another record's offers no whole words under it.
            other = json.loads(json.dumps(row))
            other["codex_prompt_sources"]["first_prompt"]["fact_id"] = "fact:" + "1" * 16
            self.assertIsNone(paseo.first_prompt_choice(app, other))
            # An older page names no fact and adopts the preview.
            preview = {"source": draft["source"], "text": row["first_prompt"], "at": draft["at"]}
            self.assertEqual("Fix the build.", self.adopt(port, "codex", FULL, preview))

    def test_the_board_is_told_when_the_first_message_preview_leaves_words_out(self) -> None:
        padded = "Fix the build." + " " * 1990 + "Done when tests pass."
        for words, cut in ((self.TWO_LINES, True), (padded, True), ("Fix the build.", False)):
            with self.subTest(words=words[:20]):
                self.setUp()
                app = self.claude_app(words)
                with self.serving(app) as port:
                    app.warm_row_progress = None
                    (row,) = self.call(port, "GET", "/api/data")[1]["sessions"]
                self.assertEqual("Fix the build.", row["first_prompt"])
                self.assertIs(cut, row["first_prompt_cut"])

    def test_a_panel_polling_unchanged_bytes_reads_the_opening_once(self) -> None:
        app = self.claude_app(self.TWO_LINES)
        url = f"/api/paseo/session?harness=claude&sid={SID}"
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.call(port, "GET", url)
            with mock.patch.object(
                transcripts, "_first_prompt_record", wraps=transcripts._first_prompt_record
            ) as scan:
                for _ in range(3):
                    self.assertEqual(self.FOLDED, self.call(port, "GET", url)[1]["draft"]["text"])
        self.assertEqual(0, scan.call_count)


class FinalAnswerTimeTest(unittest.TestCase):
    """The agent's final answer is dated at the newest stop the row holds, never after the file."""

    ROW: ClassVar[dict[str, Any]] = {
        "harness": "codex",
        "sid": "s1",
        "state": "idle",
        "last_output": "done",
        "last_activity": 110,
    }

    def test_an_answer_never_takes_a_stop_later_than_the_file(self) -> None:
        (event,) = semantic_history._final_output_events([{**self.ROW, "turn_end_at": 120}])
        self.assertEqual((110.0, 110.0), (event["at"], event["fact"]["at"]))

    def test_an_older_hook_gives_way_to_the_stop_the_transcript_records(self) -> None:
        row = {**self.ROW, "finished_at": 100, "turn_end_at": 109}
        (event,) = semantic_history._final_output_events([row])
        self.assertEqual(109.0, event["at"])

    def test_a_hook_alone_dates_the_answer(self) -> None:
        row = {**self.ROW, "harness": "claude", "finished_at": 105, "turn_end_at": None}
        (event,) = semantic_history._final_output_events([row])
        self.assertEqual(105.0, event["at"])

    def test_an_answer_keeps_its_id_when_it_takes_the_stop(self) -> None:
        older = semantic_history._final_output_events([{**self.ROW, "turn_end_at": None}])
        newer = semantic_history._final_output_events([{**self.ROW, "turn_end_at": 109}])
        merged = semantic_history._merge(older, newer)
        self.assertEqual(
            [("final:codex:s1:110.000000", 109.0)], [(e["event_id"], e["at"]) for e in merged]
        )


class SettledCheckTest(_CodexPanel):
    """A check stored on a settled session stays current until a real entry arrives after it.

    A Codex rollout's file time lands after its `task_complete`, measured 62 ms on a real one, and
    the agent's final answer was dated at that file time, so a last-turn check, whose newest entry
    stops at the turn's stop, read as out of date the moment it was stored.
    """

    def setUp(self) -> None:
        super(LeaseRoute, self).setUp()

    def check(self, app: aggregate.Application, port: int) -> dict[str, Any]:
        (row,) = self.call(port, "GET", "/api/data")[1]["sessions"]
        stop = reading_ledger.observed_stop(row)
        assert stop is not None, row
        facts = focused_context._facts_of(focused_context._session_context(app, dict(row)))
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                app.config,
                app.state,
                "codex",
                FULL,
                goal="Run the tests",
                lines=[],
                expected_revision=0,
                now=self.now - 70,
            ),
        )
        # Dated as the press dates a last-turn check: its newest entry at or before the stop.
        check = _reading(
            {
                "goal": {
                    "result": reading_wording.RESULT_CONSISTENT,
                    "cites": [],
                    "why": reading_wording.WHY_STANDS,
                }
            },
            read_at=self.now,
            evidence_through=reading._newest(facts, "codex", FULL, until=stop[0]),
            scope=reading_wording.SCOPE_LAST_TURN,
        )
        self.assertEqual(
            "stored",
            annotation_readings.record_reading(
                app.config,
                app.state,
                "codex",
                FULL,
                assessment=cast("reading_records.Assessment", check),
            ),
        )
        app.snapshot.clear()
        app.state.drift_view_cache.clear()
        status, panel = self.call(port, "GET", f"/api/paseo/session?harness=codex&sid={FULL}")
        self.assertEqual(200, status, panel)
        return cast("dict[str, Any]", panel)

    def test_a_reader_can_keep_a_saved_codex_goal_but_never_a_draft_or_held_message(self) -> None:
        rollout, stop = self.settled()
        rollout.prompt("Check the build as well.")
        app = self.codex_app(rollout, self.now)
        url = "/api/paseo/session?harness=codex&sid=" + FULL
        with self.serving(app) as port:
            draft = self.call(port, "GET", url)[1]
            self.assertIsNotNone(draft["draft"])
            self.assertNotIn("keep_goal", draft)
            self.assertEqual(
                "stored",
                annotation_store.annotate(
                    app.config, app.state, "codex", FULL, goal="Run tests", now=stop
                ),
            )
            app.snapshot.clear()
            panel = self.call(port, "GET", url)[1]
            self.assertIsNotNone(panel.get("keep_goal"))
            keep = panel["keep_goal"]
            self.assertEqual(["Check the build as well."], [m["text"] for m in keep["messages"]])
            read = focused_context._record_page

            def unverified(*args: Any, **kwargs: Any) -> dict[str, Any]:
                return read(*args, **kwargs) | {"hold_version": None}

            with mock.patch.object(focused_context, "_record_page", side_effect=unverified):
                self.assertNotIn("keep_goal", self.call(port, "GET", url)[1])
            with mock.patch.object(codex_holds, "before_save", return_value=None):
                self.assertFalse(
                    self.call(port, "POST", "/api/annotate", keep["request"])[1]["persisted"]
                )
            self.assertTrue(codex_holds.register(app.config, FULL, stop + 1))
            self.assertFalse(
                self.call(port, "POST", "/api/annotate", keep["request"])[1]["persisted"]
            )
            self.assertNotIn("keep_goal", self.call(port, "GET", url)[1])

    def test_a_reader_keeps_a_saved_codex_goal_without_starting_a_check(self) -> None:
        rollout, stop = self.settled()
        rollout.prompt("Check the build as well.")
        app = self.codex_app(rollout, self.now)
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                app.config, app.state, "codex", FULL, goal="Run tests", now=stop
            ),
        )
        url = "/api/paseo/session?harness=codex&sid=" + FULL
        with self.serving(app) as port:
            keep = self.call(port, "GET", url)[1]["keep_goal"]
            reply = self.call(port, "POST", "/api/annotate", keep["request"])[1]
            self.assertEqual("stored", reply["outcome"])
            panel = self.call(port, "GET", url)[1]
            self.assertFalse(panel["drift_view"]["unsettled"])
            self.assertIsNone(panel["reading_job"])

    def test_a_codex_check_is_current_over_trailing_bookkeeping(self) -> None:
        rollout, stop = self.settled()
        self.now = stop + 30
        app = self.codex_app(rollout, stop + 0.062)
        with self.serving(app) as port:
            app.warm_row_progress = None
            panel = self.check(app, port)
            self.assertIsNone(panel["drift_view"]["stale"], panel["drift_view"])

    def test_a_codex_check_goes_out_of_date_when_a_later_turn_answers_after_it(self) -> None:
        # The first turn's stop hook is the newest one delivered and still within the activity
        # grace. A short second turn, with no reader message and its hooks missed, answers after
        # the check: that answer is work the check never read, never the first turn's stop.
        rollout, stop = self.settled()
        self.now = stop + 8.1
        app = self.codex_app(rollout, stop)
        overlays = _EndedSource(ended=False)
        idle = events.Overlay(
            "codex",
            FULL,
            1,
            events.OVERLAY_IDLE,
            stop,
            effective_at=stop + app.config.overlay_idle_dwell_sec,
            event="turn_stopped",
        )
        cast("Any", overlays).finished_at = lambda *_: stop
        cast("Any", overlays).overlays_for = lambda *_: [idle]
        app.overlays = cast("Any", overlays)
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.assertIsNone(self.check(app, port)["drift_view"]["stale"])
            for seconds, kind, payload in (
                (8.3, "event_msg", {"type": "task_started", "turn_id": "turn-2"}),
                (
                    9.6,
                    "response_item",
                    {
                        "type": "message",
                        "role": "assistant",
                        "phase": "final_answer",
                        "content": [
                            {"type": "output_text", "text": "Correction: the tests failed."}
                        ],
                    },
                ),
                (9.8, "event_msg", {"type": "task_complete", "turn_id": "turn-2"}),
            ):
                rollout.ms = int((stop + seconds) * 1000)
                rollout.rows.append({"timestamp": rollout._iso(), "type": kind, "payload": payload})
            codex_fixture.CodexUsageTest()._rollout(
                self.root / "rollouts", "rollout-test.jsonl", stop + 9.862, rollout.rows
            )
            self.now = stop + 60
            app.snapshot.clear()
            app.state.drift_view_cache.clear()
            (row,) = self.call(port, "GET", "/api/data")[1]["sessions"]
            facts = focused_context._facts_of(focused_context._session_context(app, dict(row)))
            panel = self.call(port, "GET", f"/api/paseo/session?harness=codex&sid={FULL}")[1]
        answers = sorted(
            (fact["at"], fact["summary"]) for fact in facts if fact["type"] == "result"
        )
        self.assertEqual(
            [(stop, "The tests pass."), (stop + 9.8, "Correction: the tests failed.")], answers
        )
        self.assertEqual("work", (panel["drift_view"]["stale"] or {}).get("kind"), panel)

    def test_a_codex_check_goes_out_of_date_when_a_real_entry_arrives(self) -> None:
        rollout, stop = self.settled()
        self.now = stop + 30
        app = self.codex_app(rollout, stop + 0.062)
        with self.serving(app) as port:
            app.warm_row_progress = None
            self.check(app, port)
            rollout.prompt("Now the linter")
            rollout.command("ruff check .", "All checks passed!")
            codex_fixture.CodexUsageTest()._rollout(
                self.root / "rollouts", "rollout-test.jsonl", rollout.ms / 1000, rollout.rows
            )
            self.now = rollout.ms / 1000 + 5
            app.snapshot.clear()
            app.state.drift_view_cache.clear()
            panel = self.call(port, "GET", f"/api/paseo/session?harness=codex&sid={FULL}")[1]
            self.assertEqual("work", (panel["drift_view"]["stale"] or {}).get("kind"), panel)
