from __future__ import annotations

import http.client
import json
import os
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock
from urllib.parse import urlencode

from compass_runtime import (
    aggregate,
    codex_holds,
    http_api,
    project_context,
    reading,
    terminal_drift,
)
from compass_runtime import annotations as annotation_store
from compass_runtime.collectors import codex
from compass_runtime.config import build_runtime_config
from compass_runtime.state import build_runtime_state

from .support import make_server, serve_until_closed
from .test_codex import _stamp
from .test_codex_turn_stop import SID
from .test_drift_view import BY_NAME, view

START = 1_795_926_600.0
IDENTITY = {"harness": "codex", "sid": SID}
FIRST = "Add a queue for delivery."
CORRECTION = "Back to my goal: Add a queue for delivery."
OTHER = "Rename the workers before opening the queue."
NEW = "Add metrics for the queue."
IMAGE = {"type": "input_image", "image_url": "data:image/png;base64,eA=="}


class CodexHoldTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "sessions" / "2026" / "11" / "29" / f"rollout-{SID}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.store = root / "state"
        cwd = root / "delivery"
        cwd.mkdir()
        self.config = build_runtime_config(
            environ={"HOME": str(root), "COMPASS_HOME": str(self.store)},
            platform_name="linux",
            os_name="posix",
            launcher_path=root / "server.py",
            store_root_overrides={"codex.sessions": str(root / "sessions")},
        )
        self.state = build_runtime_state(self.config, started=START)
        self.now = START + 5
        self.records: list[dict[str, Any]] = [
            {
                "timestamp": _stamp(START),
                "type": "session_meta",
                "payload": {"id": SID, "cwd": str(cwd), "source": "cli"},
            }
        ]
        self.message(FIRST, START + 1)
        self.app = aggregate.Application(
            self.config,
            self.state,
            (aggregate.HarnessSpec("codex", "Codex", lambda *_: True, codex.collect),),
            native_notifier=lambda _path: "",
            popup_notifier=lambda _title, _body: None,
            diagnostic_sink=lambda _message: None,
            clock=lambda: self.now,
        )

    def message(
        self,
        text: str,
        at: float,
        *,
        content: list[dict[str, str]] | None = None,
    ) -> None:
        self.records.append(
            {
                "timestamp": _stamp(at),
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": content
                    if content is not None
                    else [{"type": "input_text", "text": text}],
                },
            }
        )
        self.write_rollout()
        self.now = max(self.now, at + 1)

    def write_rollout(self, *, partial: str = "") -> None:
        self.path.write_text(
            "".join(json.dumps(record) + "\n" for record in self.records) + partial
        )
        os.utime(self.path, (time.time(), START + 5))

    def start_server(self) -> int:
        httpd = make_server(application=self.app)
        thread = serve_until_closed(httpd)
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.shutdown)
        return int(httpd.server_port)

    def request(
        self, port: int, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            if payload is None:
                conn.request("GET", path)
            else:
                conn.request(
                    "POST",
                    path,
                    body=json.dumps({**IDENTITY, **payload}),
                    headers={"Content-Type": "application/json"},
                )
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def row(self) -> dict[str, Any]:
        self.state.snapshot.clear()
        (row,) = self.app.collect(show_all=True)["sessions"]
        return dict(row)

    def copy(self, port: int) -> None:
        self.assertEqual((200, {"ok": True}), self.request(port, "/api/correction/copied", {}))

    def context(self, port: int, *, prompts: bool = False) -> dict[str, Any]:
        query = urlencode(
            {
                "project": self.row()["project_key"],
                "session": f"codex:{SID}",
                "prompts": int(prompts),
            }
        )
        status, body = self.request(port, f"/api/project-context?{query}")
        self.assertEqual(200, status)
        return body

    def native(self) -> list[dict[str, Any]]:
        return project_context.transcript_user_facts(
            self.config, self.state, str(self.path), "codex", SID, goal_choices=True
        )

    def fact_at(self, at: float) -> str:
        return next(str(fact["fact_id"]) for fact in self.native() if fact["at"] == at)

    def held_facts(self) -> list[dict[str, Any]]:
        return codex_holds.mark_facts(self.config, self.native())

    def save_goal(self) -> None:
        self.assertEqual(
            "stored",
            annotation_store.annotate(
                self.config, self.state, "codex", SID, goal=FIRST, now=START + 2
            ),
        )

    def complete(self, at: float, *, started: float | None = None) -> None:
        self.assertEqual(
            "stored",
            annotation_store.record_reading(
                self.config,
                self.state,
                "codex",
                SID,
                completed_at=at,
                assessment={
                    "revision_read": 1,
                    "revision_read_at": START + 2,
                    "window_start": START + 2,
                    "evidence_through": None,
                    "read_at": at if started is None else started,
                    "scope": reading.SCOPE_MID_FLIGHT,
                    "scope_text": reading.SCOPE_TEXT[reading.SCOPE_MID_FLIGHT],
                    "ended_at_read": None,
                    "stamp": "test",
                    "cutoff": "Checked the record",
                    "criteria": {
                        reading.CONSTRAINT_GOAL: {
                            "result": reading.RESULT_UNVERIFIABLE,
                            "cites": (),
                            "detail": "",
                            "clause": FIRST,
                            "why": reading.WHY_CHECK_DOES_NOT_SHOW_IT,
                        }
                    },
                },
            ),
        )
        self.now = max(self.now, at + 1)

    def test_copy_keeps_only_one_open_window_and_only_ids_and_times(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.now += 2
        self.copy(port)
        stored = Path(codex_holds.store_path(self.config)).read_text()
        self.assertEqual(
            {"v": 1, "sessions": {SID: [[START + 5, None]]}},
            json.loads(stored),
        )
        self.assertFalse((self.store / "compass-copied-corrections.json").exists())

    def test_project_context_and_record_page_keep_the_readers_words(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(CORRECTION, START + 6)
        self.message(OTHER, START + 7)
        query = urlencode({"project": self.row()["project_key"], "session": f"codex:{SID}"})
        code, record = self.request(port, f"/api/session-record?{query}")
        self.assertEqual(200, code)
        for facts in (self.context(port)["semantic"]["facts"], record["entries"]):
            held = [fact for fact in facts if fact.get("codex_held")]
            self.assertEqual({CORRECTION, OTHER}, {fact["summary"] for fact in held})
            for fact in held:
                self.assertEqual(reading.AUTHOR_PERSON, reading.author_of(fact))
                self.assertNotIn("copied", fact)
        self.assertEqual([], self.row()["copied_prompts"])

    def test_the_goal_picker_omits_every_held_message(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(CORRECTION, START + 6)
        self.message(OTHER, START + 7)
        self.assertEqual(
            [FIRST],
            [choice["text"] for choice in self.context(port, prompts=True)["prompt_choices"]],
        )

    def test_find_goal_reads_only_unheld_prompts(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        handler = SimpleNamespace(
            server=SimpleNamespace(application=self.app),
            _session_facts=lambda _row: self.native(),
        )
        prompts = http_api._RequestHandler._goal_find_prompts(handler, self.row(), "codex", SID)  # type: ignore[arg-type]
        self.assertEqual([FIRST], [prompt.text for prompt in prompts])

    def test_the_next_check_reads_held_words_as_a_persons_message(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        context = http_api._session_context(self.app, self.row())
        fact = next(fact for fact in context["semantic"]["facts"] if fact.get("summary") == OTHER)
        self.assertTrue(fact["codex_held"])
        self.assertEqual(reading.AUTHOR_PERSON, reading.author_of(fact))

    def test_direction_lookup_refuses_held_words(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        fact_id = self.fact_at(START + 6)
        found = project_context.direction_lookup(self.config, self.state, "codex", SID, fact_id)
        self.assertEqual("", found.words.text)
        code, answer = self.request(port, "/api/direction", {"fact_id": fact_id})
        self.assertEqual((200, False, "not_found"), (code, answer["ok"], answer["reason"]))

    def test_annotate_refuses_a_held_outcome_line(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.copy(port)
        self.message(OTHER, START + 6)
        _, answer = self.request(
            port,
            "/api/annotate",
            {"add_direction": self.fact_at(START + 6), "text": OTHER, "expected_revision": 1},
        )
        self.assertEqual("refused", answer["outcome"])
        self.assertFalse(self.row()["annotation_line_1"])

    def test_annotate_refuses_a_held_chosen_prompt(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        _, answer = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "chosen-prompt",
                "prompt_fact": self.fact_at(START + 6),
                "expected_prompt": OTHER,
                "expected_prompt_at": START + 6,
                "expected_revision": 0,
            },
        )
        self.assertEqual("refused", answer["outcome"])
        self.assertFalse(self.row()["annotation_goal"])

    def test_annotate_refuses_a_held_latest_prompt(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        row = self.row()
        self.assertEqual(OTHER, row["title"])
        self.assertTrue(row["prompt_states_work"])
        self.assertEqual(["title"], row["codex_held_prompt_fields"])
        _, answer = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": START + 6,
                "expected_revision": 0,
            },
        )
        self.assertEqual("refused", answer["outcome"])

    def test_terminal_prompt_candidate_withholds_held_sources(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        row = self.row()
        self.assertIsNone(terminal_drift.prompt_candidate(row, "latest-prompt"))
        self.assertIsNotNone(terminal_drift.prompt_candidate(row, "first-prompt"))
        self.assertIsNone(
            terminal_drift.prompt_candidate(
                {**row, "codex_held_prompt_fields": None}, "first-prompt"
            )
        )

    def test_a_stale_terminal_adoption_request_is_still_refused_under_the_writer(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        row = self.row()
        row["codex_held_prompt_fields"] = []
        # The terminal read an unmarked row. The writer must still check the live hold.
        with mock.patch.object(
            self.app, "collect_json", return_value=(0, json.dumps({"sessions": [row]}))
        ):
            _, answer = self.request(
                port,
                "/api/annotate",
                {
                    "adopt": "latest-prompt",
                    "expected_prompt": OTHER,
                    "expected_prompt_at": START + 6,
                    "expected_revision": 0,
                    "empty_intent_only": True,
                },
            )
        self.assertEqual("refused", answer["outcome"])

    def test_completion_reopens_adoption_for_new_messages_and_preserves_the_hold(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.copy(port)
        self.message(OTHER, START + 7)
        self.complete(START + 9, started=START + 6)
        self.message(NEW, START + 10)
        choices = self.context(port, prompts=True)["prompt_choices"]
        self.assertEqual({FIRST, NEW}, {choice["text"] for choice in choices})
        self.assertEqual(
            [START + 7], [fact["at"] for fact in self.held_facts() if fact.get("codex_held")]
        )
        _, refused = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "chosen-prompt",
                "prompt_fact": self.fact_at(START + 7),
                "expected_prompt": OTHER,
                "expected_prompt_at": START + 7,
                "expected_revision": 1,
            },
        )
        _, accepted = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "chosen-prompt",
                "prompt_fact": self.fact_at(START + 10),
                "expected_prompt": NEW,
                "expected_prompt_at": START + 10,
                "expected_revision": 1,
            },
        )
        self.assertEqual(("refused", "stored"), (refused["outcome"], accepted["outcome"]))

    def test_lazy_closure_survives_a_failed_write_at_completion(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.copy(port)
        self.message(OTHER, START + 7)
        with mock.patch.object(codex_holds, "close"):
            self.complete(START + 9, started=START + 6)
        self.state = build_runtime_state(self.config, started=self.now)
        self.message(NEW, START + 10)
        self.assertEqual([START + 7], [f["at"] for f in self.held_facts() if f.get("codex_held")])
        self.assertEqual(
            [[START + 5, START + 9]],
            json.loads(Path(codex_holds.store_path(self.config)).read_text())["sessions"][SID],
        )

    def test_hold_survives_rollout_replacement(self) -> None:
        port = self.start_server()
        self.copy(port)
        path = self.path
        self.path = path.with_suffix(".next")
        self.message(OTHER, START + 6)
        self.path.replace(path)
        self.path = path
        self.assertTrue(next(f for f in self.held_facts() if f["at"] == START + 6)["codex_held"])

    def test_hold_survives_a_partial_last_line(self) -> None:
        port = self.start_server()
        self.write_rollout(partial='{"type":"response')
        self.copy(port)
        self.message(OTHER, START + 6)
        self.write_rollout(partial='{"type":"response_item",')
        self.assertTrue(next(f for f in self.held_facts() if f["at"] == START + 6)["codex_held"])

    def test_a_message_with_an_attachment_is_held(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6, content=[IMAGE, {"type": "input_text", "text": OTHER}])
        facts = self.held_facts()
        self.assertEqual([START + 6], [fact["at"] for fact in facts if fact.get("codex_held")])

    def test_compass_actions_are_excluded_using_the_original_blocks(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message("$compass drift", START + 6)
        self.message(
            "", START + 7, content=[IMAGE, {"type": "input_text", "text": "$compass drift"}]
        )
        self.message(
            "",
            START + 8,
            content=[
                {"type": "input_text", "text": "$compass"},
                {"type": "input_text", "text": "drift"},
            ],
        )
        self.assertEqual([START + 8], [f["at"] for f in self.held_facts() if f.get("codex_held")])
        self.assertEqual(START + 8, self.row()["prompt_at"])

    def test_messages_with_the_same_second_use_their_own_times(self) -> None:
        port = self.start_server()
        self.now = START + 5.2
        self.copy(port)
        self.message(OTHER, START + 5.1)
        self.message(OTHER, START + 5.3)
        self.message(CORRECTION, START + 5.3)
        self.assertEqual(
            {START + 5.3},
            {f["at"] for f in self.held_facts() if f.get("codex_held")},
        )
        self.assertEqual(2, sum(f.get("codex_held") is True for f in self.held_facts()))

    def test_a_truncated_store_withholds_every_codex_adoption_and_preserves_display(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        Path(codex_holds.store_path(self.config)).write_text('{"v":1,"sessions":')
        context = self.context(port, prompts=True)
        self.assertEqual([], context["prompt_choices"])
        self.assertIsNone(self.row()["codex_held_prompt_fields"])
        self.assertEqual(
            {FIRST, OTHER},
            {
                f["summary"]
                for f in context["semantic"]["facts"]
                if reading.author_of(f) == "person"
            },
        )
        _, latest = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": START + 6,
                "expected_revision": 0,
            },
        )
        self.assertEqual("refused", latest["outcome"])
        self.assertEqual((503, {"ok": False}), self.request(port, "/api/correction/copied", {}))

    def test_nine_and_then_thirty_three_cycles_keep_earlier_holds(self) -> None:
        self.save_goal()
        for cycle in range(33):
            start = START + 10 + 4 * cycle
            self.assertTrue(codex_holds.register(self.config, SID, start))
            self.complete(start + 2)
            if cycle in (8, 32):
                windows = codex_holds.for_session(self.config, SID)
                self.assertIsNotNone(windows)
                assert windows is not None
                self.assertEqual(min(cycle + 1, 32), len(windows))
                self.assertTrue(
                    all(codex_holds.held(windows, START + 11 + 4 * n) for n in range(cycle + 1))
                )
                self.assertEqual(cycle == 32, codex_holds.held(windows, START + 13))
                self.assertFalse(codex_holds.held(windows, START + 17))

                for previous in range(cycle + 1):
                    self.assertEqual("refused", self.adopt_at(START + 11 + 4 * previous))
        self.assertEqual("stored", self.adopt_at(START + 17))

    def adopt_at(self, at: float) -> str:
        revision = self.row()["annotation_revision"]
        return annotation_store.adopt(
            self.config,
            self.state,
            self.row(),
            source=reading.PROMPT_CHOSEN,
            expected_text=OTHER,
            expected_at=at,
            now=self.now,
            expected_revision=revision,
            chosen={"fact_id": "fixture", "at": at, "text": OTHER, "cut": False},
        )


class HoldRulesTest(unittest.TestCase):
    def test_rule_seven_reads_held_text_but_a_departure_cannot_rest_on_it(self) -> None:
        fact = {
            "type": "user_message",
            "fact_id": "held",
            "at": START + 6,
            "source_session": IDENTITY,
            "codex_held": True,
            "summary": OTHER,
        }
        self.assertEqual(reading.AUTHOR_PERSON, reading.author_of(fact))
        self.assertEqual(
            frozenset({"held"}),
            reading.settled_reader_words(
                [fact], "codex", SID, floor=START + 2, settled_through=None
            ),
        )
        self.assertEqual(START + 8, reading.typed_window_start([fact], "codex", SID, START + 8))

    def test_a_held_message_cannot_bind_an_outcome_request(self) -> None:
        fact = {
            "type": "user_message",
            "fact_id": "source",
            "at": START + 6,
            "source_session": IDENTITY,
            "summary": OTHER,
            "request_source_digest": "a" * 64,
            "request_words_digest": reading._request_digest(OTHER),
        }

        def binding(source: dict[str, Any]) -> reading.LineRequest | None:
            return reading.line_request_binding(
                [source], source_id="source", text=OTHER, harness="codex", sid=SID, now=START + 8
            )

        self.assertIsNotNone(binding(fact))
        self.assertEqual([fact], reading.listed_request_sources([fact], [fact]))
        held = {**fact, "codex_held": True}
        self.assertIsNone(binding(held))
        self.assertEqual([], reading.listed_request_sources([fact], [held]))

    def test_a_saved_goal_cannot_reread_a_held_prompt_as_its_source(self) -> None:
        fact = {
            "type": "user_message",
            "fact_id": "source",
            "at": START + 6,
            "source_session": IDENTITY,
            reading.WORDS_FIELD: OTHER,
        }
        revision = {"goal_source": "chosen-prompt", "goal_source_at": START + 6, "goal": OTHER}
        self.assertEqual(("source", OTHER), reading.adopted_prompt(revision, [fact], "codex", SID))
        self.assertIsNone(
            reading.adopted_prompt(revision, [{**fact, "codex_held": True}], "codex", SID)
        )

    def test_a_held_later_direction_leaves_a_codex_departure_standing_without_a_level(self) -> None:
        case = deepcopy(BY_NAME["a-codex-departure-reads-as-a-departure"])
        row = case["session"]
        fact = {
            "type": "user_message",
            "fact_id": "held",
            "at": row["annotation_assessment"]["read_at"],
            "source_session": {"harness": "codex", "sid": row["sid"]},
            "summary": OTHER,
        }
        case["context"]["semantic"]["facts"].append(fact)
        self.assertEqual([], view(case)["departures"])
        fact["codex_held"] = True
        # A record fetched before the context got its mark can replace the
        # message summary, while the newer hold must still govern directions.
        case["record"] = {"entries": [{**fact, "codex_held": False}]}
        answer = view(case)
        self.assertEqual(["goal"], answer["departures"])
        self.assertEqual(0, answer["unsettled_count"])
        self.assertIsNone(answer["pill"])
