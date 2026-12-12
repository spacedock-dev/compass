"""The panel and badge contracts across the real loopback boundary."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import (
    analyze_capacity,
    drift_view,
    focused_reading,
    http_api,
    levels,
    observer,
    project_context,
    reading_policy,
    row_progress,
)
from compass_runtime import (
    annotations as annotation_store,
)

from .support import RuntimeTestCase, make_server, serve_until_closed
from .test_analyze_diagnostics import diagnostic
from .test_claude_checks import SID
from .test_drift_views_published import _context, _payload, _row
from .test_live_estimate import GOAL
from .test_live_lease_http import LeaseRoute

FIXTURE = Path(__file__).parent / "fixtures" / "paseo-session-v1.json"
FULL = "abcde123-1234-4234-abcd-0123456789ab"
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
        self.enterContext(mock.patch.object(annotation_store, "active", return_value=self.entries))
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
            mock.patch.object(http_api, "_record_page", side_effect=self.page)
        )
        self.enterContext(mock.patch.object(observer, "resolve_transcript", return_value=None))
        self.enterContext(
            mock.patch.object(http_api, "_live_leases")
        ).return_value.state.return_value = {"on": True}
        self.enterContext(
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

    def test_a_reader_gets_the_pinned_panel_for_each_provider_and_refusal(self) -> None:
        for case in json.loads(FIXTURE.read_text(encoding="utf-8")):
            self.app.state.claude_transcript_collisions = (
                frozenset({SHORT}) if case["status"] == 409 else frozenset()
            )
            with self.subTest(case["path"]):
                self.assertEqual((case["status"], case["body"]), self.get(case["path"]))
        self.app.state.claude_transcript_collisions = frozenset()
        self.assertEqual(self.get(PANEL + SHORT), self.get(PANEL + FULL))

    def test_a_reader_never_spends_or_refreshes_by_polling(self) -> None:
        self.publish()
        with (
            mock.patch.object(reading_policy.GuardedModel, "__call__") as attempts,
            mock.patch.object(reading_policy, "reserve") as spend,
            mock.patch.object(observer, "claude_exec") as claude,
            mock.patch.object(observer, "codex_exec") as codex,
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
        self.collect.assert_called_once_with(show_all=False)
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
        self.assertEqual({"text": "Plan this", "at": 8}, answer["draft"])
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
        self.assertEqual([], self.get(PANEL + SHORT)[1]["citations"])
        with mock.patch.object(drift_view, "derive", side_effect=ValueError):
            self.app.state.drift_view_cache.clear()
            answer = self.get(PANEL + SHORT)[1]
            self.assertEqual("unavailable", answer["drift_view"].get("state"))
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
                "level": "high",
                "checked_at": 200,
                "out_of_date": False,
                "absence": None,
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
            mock.patch.object(observer, "resolve_transcript", return_value="record"),
            mock.patch.object(row_progress.Proof, "holds", return_value=True) as proof,
            mock.patch.object(drift_view, "derive") as derive,
        ):
            self.entries[0]["assessment"] = self.data["sessions"][0]["annotation_assessment"]
            for source in ("estimate", "analysis"):
                derive.return_value = {"pill": {"source": source, "level": levels.NONE_OR_LOW}}
                self.app.state.drift_view_cache.clear()
                self.assertEqual(200, self.get(PANEL + SHORT)[0])
                self.assertEqual(
                    levels.NONE_OR_LOW if source == "analysis" else None,
                    self.get(BATCH + KEY)[1]["checks"][0]["level"],
                )
            proof.return_value = False
            self.assertIsNone(self.get(BATCH + KEY)[1]["checks"][0]["level"])


class PaseoTranscriptTest(LeaseRoute):
    def test_a_reader_gets_the_saved_goal_and_page_view_without_starting_a_check(self) -> None:
        with (
            mock.patch.object(reading_policy.GuardedModel, "__call__") as attempts,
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
