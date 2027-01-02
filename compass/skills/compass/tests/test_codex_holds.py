from __future__ import annotations

import http.client
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock
from urllib.parse import urlencode

from compass_runtime import (
    aggregate,
    annotation_file,
    annotation_locks,
    annotation_prompts,
    annotation_readings,
    codex_holds,
    codex_reading,
    correction,
    departures,
    drift_evidence,
    focused_context,
    harness_registry,
    http_api,
    reading,
    reading_final_call,
    reading_goal_proof,
    reading_ledger,
    reading_records,
    reading_source_words,
    reading_wording,
    terminal_client,
    terminal_goal,
    terminal_intent,
    terminal_sessions,
    transcript_words,
    unasked,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import io as runtime_io
from compass_runtime.collectors import codex
from compass_runtime.config import build_runtime_config
from compass_runtime.state import build_runtime_state
from compass_runtime.terminal_client import GoalRequest

from .support import make_server, serve_until_closed
from .test_codex import _stamp
from .test_codex_compass_action import captured_image_messages
from .test_codex_turn_stop import SID
from .test_correction import check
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
            (harness_registry.HarnessSpec("codex", "Codex", lambda *_: True, codex.collect),),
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

    def write_rollout(self, *, partial: str = "", mtime: float = START + 5) -> None:
        self.path.write_text(
            "".join(json.dumps(record) + "\n" for record in self.records) + partial
        )
        os.utime(self.path, (time.time(), mtime))

    def start_server(self) -> int:
        httpd = make_server(application=self.app)
        thread = serve_until_closed(httpd)
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.shutdown)
        self.httpd = httpd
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

    def copy_receipt(self, port: int) -> str:
        with mock.patch.object(correction, "compose", return_value={"ok": True}):
            status, answer = self.request(port, "/api/correction", {})
        self.assertEqual(200, status)
        return str(answer["copy_receipt"])

    def copy(self, port: int) -> None:
        receipt = self.copy_receipt(port)
        self.assertEqual(
            (200, {"ok": True, "registered": True}),
            self.request(port, "/api/correction/copied", {"receipt": receipt}),
        )

    def test_copy_with_a_receipt_is_unconfirmed_if_the_rollout_disappears(self) -> None:
        port = self.start_server()
        receipt = self.copy_receipt(port)
        self.path.unlink()
        self.assertEqual(
            (200, {"ok": False}),
            self.request(port, "/api/correction/copied", {"receipt": receipt}),
        )
        self.assertFalse(Path(codex_holds.store_path(self.config)).exists())

    def test_copy_with_a_receipt_reports_a_persistence_failure(self) -> None:
        port = self.start_server()
        receipt = self.copy_receipt(port)
        with mock.patch.object(runtime_io, "atomic_write_owner_only", side_effect=OSError):
            self.assertEqual(
                (503, {"ok": False}),
                self.request(port, "/api/correction/copied", {"receipt": receipt}),
            )
        self.assertFalse(Path(codex_holds.store_path(self.config)).exists())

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
        return transcript_words.transcript_user_facts(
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
            annotation_readings.record_reading(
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
                    "scope": reading_wording.SCOPE_MID_FLIGHT,
                    "scope_text": reading_wording.SCOPE_TEXT[reading_wording.SCOPE_MID_FLIGHT],
                    "ended_at_read": None,
                    "stamp": "test",
                    "cutoff": "Checked the record",
                    "criteria": {
                        reading_records.CONSTRAINT_GOAL: {
                            "result": reading_wording.RESULT_UNVERIFIABLE,
                            "cites": (),
                            "detail": "",
                            "clause": FIRST,
                            "why": reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT,
                        }
                    },
                },
            ),
        )
        self.now = max(self.now, at + 1)

    def test_a_previous_completion_cannot_close_a_new_press(self) -> None:
        self.save_goal()
        for seconds in (10, 5):
            with self.subTest(seconds=seconds):
                self.assertTrue(codex_holds.register(self.config, SID, START + 5))
                self.complete(START + 10, started=START + 10)
                self.assertTrue(codex_holds.register(self.config, SID, START + seconds))
                self.message(OTHER, START + 11)
                self.row()
                self.assertEqual("refused", self.adopt_at(START + 11))
                self.complete(START + 12, started=START + 10)
                self.message(NEW, START + 13)
                self.assertFalse(
                    next(f for f in self.held_facts() if f["summary"] == NEW).get(
                        codex_holds.HELD_FLAG
                    )
                )

    def test_a_second_copy_after_rollback_cannot_make_a_prior_check_eligible(self) -> None:
        self.save_goal()
        self.assertTrue(codex_holds.register(self.config, SID, START + 10))
        self.complete(START + 8)
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        self.message(OTHER, START + 11)
        self.assertTrue(
            next(f for f in self.held_facts() if f["summary"] == OTHER).get(codex_holds.HELD_FLAG)
        )

    def test_a_delayed_close_cannot_reuse_the_previous_publication(self) -> None:
        self.save_goal()
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        with mock.patch.object(codex_holds, "close_locked"):
            self.complete(START + 8)
        self.assertTrue(codex_holds.register(self.config, SID, START + 8))
        self.message(OTHER, START + 9)
        self.assertTrue(
            next(f for f in self.held_facts() if f["summary"] == OTHER).get(codex_holds.HELD_FLAG)
        )
        self.complete(START + 11)
        self.message(NEW, START + 12)
        self.assertFalse(
            next(f for f in self.held_facts() if f["summary"] == NEW).get(codex_holds.HELD_FLAG)
        )

    def test_copy_without_a_composition_is_uniformly_unconfirmed(self) -> None:
        port = self.start_server()
        self.assertEqual((200, {"ok": False}), self.request(port, "/api/correction/copied", {}))
        self.assertEqual(
            (200, {"ok": False}),
            self.request(port, "/api/correction/copied", {"sid": "missing"}),
        )

    def test_copy_flushes_the_file_and_replacement_directory(self) -> None:
        with mock.patch.object(os, "fsync", wraps=os.fsync) as sync:
            self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        self.assertGreaterEqual(sync.call_count, 2 if os.name != "nt" else 1)

    def test_copy_refuses_unsupported_locking(self) -> None:
        with mock.patch.object(runtime_io, "_lock_fd", return_value=runtime_io.LOCK_UNSUPPORTED):
            self.assertFalse(codex_holds.register(self.config, SID, START + 5))
        self.assertFalse(Path(codex_holds.store_path(self.config)).exists())

    def test_copy_reserves_space_for_every_pending_endpoint(self) -> None:
        self.save_goal()
        self.assertTrue(codex_holds.register(self.config, "other", START + 5))
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        path = Path(codex_holds.store_path(self.config))
        admitted = path.stat().st_size
        path.unlink()
        with mock.patch.object(codex_holds, "_READ_CAP_BYTES", admitted):
            self.assertTrue(codex_holds.register(self.config, "other", START + 5))
            self.assertFalse(codex_holds.register(self.config, SID, START + 5))

    def test_copy_keeps_only_one_open_window_and_only_ids_and_times(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.now += 2
        self.copy(port)
        stored = Path(codex_holds.store_path(self.config)).read_text()
        self.assertEqual(
            {"v": 1, "sessions": {SID: [[START + 5, None]]}, "opened_after": {SID: ""}},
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
                self.assertEqual(reading_records.AUTHOR_PERSON, reading_records.author_of(fact))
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

    def test_each_read_names_the_hold_ranges_it_used(self) -> None:
        port = self.start_server()
        row = self.row()
        self.message(OTHER, START + 6)
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        version = codex_holds.version(codex_holds.for_session(self.config, SID))
        self.assertIsNotNone(version)
        self.assertNotEqual(row["codex_hold_version"], version)
        context = self.context(port, prompts=True)
        query = urlencode({"project": row["project_key"], "session": f"codex:{SID}"})
        _, record = self.request(port, f"/api/session-record?{query}")
        for name, actual in (
            ("context", context.get("codex_hold_versions", {}).get(SID)),
            ("picker", context.get("prompt_hold_version")),
            ("record", record.get("hold_version")),
        ):
            with self.subTest(read=name):
                self.assertEqual(version, actual)
        self.assertTrue(any(f.get("codex_held") for f in context["semantic"]["facts"]))
        self.assertEqual([FIRST], [choice["text"] for choice in context["prompt_choices"]])
        self.assertTrue(any(f.get("codex_held") for f in record["entries"]))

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

    def test_a_stale_multi_source_find_cannot_save_after_one_source_is_held(self) -> None:
        port = self.start_server()
        self.message(OTHER, START + 6)
        sources = [{"fact_id": self.fact_at(at), "at": at} for at in (START + 1, START + 6)]
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.server = self.httpd
        goal = "Deliver the queue with named workers."
        found = handler._guard_found_goal(SID, {"goal": goal, "cites": sources})
        self.assertIsNotNone(found)
        assert found is not None
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        self.assertIsNone(handler._guard_found_goal(SID, {"goal": goal, "cites": sources}))
        _, response = self.request(
            port,
            "/api/annotate",
            {
                "goal": goal,
                "expected_revision": 0,
                "found_goal": {"receipt": found["receipt"], "sources": sources},
            },
        )
        self.assertEqual("refused", response["outcome"])
        self.assertIsNone(response["reason"])
        self.assertIsNone(self.row()["annotation_revision"])

    def test_an_ordinary_codex_chosen_prompt_saves(self) -> None:
        port = self.start_server()
        self.message(OTHER, START + 6)
        (choice,) = [
            choice
            for choice in self.context(port, prompts=True)["prompt_choices"]
            if choice["at"] == START + 6
        ]
        code, chosen = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "chosen-prompt",
                "prompt_fact": choice["fact_id"],
                "expected_prompt": OTHER,
                "expected_prompt_at": START + 6,
                "expected_revision": 0,
            },
        )
        self.assertEqual((200, "stored"), (code, chosen["outcome"]))
        self.assertEqual(OTHER, self.row()["annotation_goal"])

    def test_an_ordinary_codex_find_saves(self) -> None:
        port = self.start_server()
        self.message(OTHER, START + 6)
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.server = self.httpd
        sources = [{"fact_id": self.fact_at(START + 6), "at": START + 6}]
        goal = "Deliver the queue with named workers."
        found = handler._guard_found_goal(SID, {"goal": goal, "cites": sources})
        assert found is not None
        code, detected = self.request(
            port,
            "/api/annotate",
            {
                "goal": goal,
                "expected_revision": 0,
                "found_goal": {"receipt": found["receipt"], "sources": sources},
            },
        )
        self.assertEqual((200, "stored"), (code, detected["outcome"]))
        self.assertEqual(goal, self.row()["annotation_goal"])

    def test_a_restarted_server_reports_a_stale_find_receipt(self) -> None:
        port = self.start_server()
        self.message(OTHER, START + 6)
        source: codex_holds.NativeReference = {"fact_id": self.fact_at(START + 6), "at": START + 6}

        def payload(httpd: Any) -> dict[str, Any]:
            handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
            handler.server = httpd
            receipt = handler._found_goal_receipt(SID, OTHER, [source])
            return {
                "goal": OTHER,
                "expected_revision": 0,
                "found_goal": {"receipt": receipt, "sources": [source]},
            }

        old = payload(self.httpd)
        for malformed in (
            {"receipt": "invalid", "sources": [source]},
            {"receipt": "g" * 64, "sources": [source]},
            {"receipt": old["found_goal"]["receipt"], "sources": [{"at": source["at"]}]},
        ):
            with self.subTest(malformed=malformed):
                _, invalid = self.request(port, "/api/annotate", {**old, "found_goal": malformed})
                self.assertEqual("refused", invalid["outcome"])
                self.assertIsNone(invalid["reason"])
        with make_server(application=self.app) as restarted:
            thread = serve_until_closed(restarted)
            try:
                new_port = int(restarted.server_port)
                _, refused = self.request(new_port, "/api/annotate", old)
                self.assertEqual("refused", refused["outcome"])
                self.assertEqual({"code": "stale_found_goal"}, refused["reason"])
                self.assertEqual(
                    "stored",
                    self.request(new_port, "/api/annotate", payload(restarted))[1]["outcome"],
                )
            finally:
                restarted.shutdown()
                thread.join(5)

    def test_the_next_check_reads_held_words_as_a_persons_message(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        context = focused_context._session_context(self.app, self.row())
        fact = next(fact for fact in context["semantic"]["facts"] if fact.get("summary") == OTHER)
        self.assertTrue(fact["codex_held"])
        self.assertEqual(reading_records.AUTHOR_PERSON, reading_records.author_of(fact))

    def test_an_unasked_reading_cannot_raise_a_departure_on_held_words_alone(self) -> None:
        self.save_goal()
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        self.message(OTHER, START + 6)
        row = {**self.row(), "state": "idle", "ended_at": START + 8}
        now = START + 208
        lane = unasked.Lane(
            self.config,
            popup_notifier=lambda *_: "",
            diagnostic_sink=lambda *_: None,
            clock=lambda: now,
        )
        (entry,) = annotation_file.load(self.config)
        asked: list[str] = []

        def model(prompt: str, **_opts: Any) -> tuple[str, str]:
            asked.append(prompt)
            self.assertIn(OTHER, prompt)
            return '{"goal":{"result":"departure","cites":[1],"detail":"Direction changed."}}', "ok"

        # Without a resolvable model CLI the route refuses first and this would pass vacuously.
        with (
            mock.patch.object(
                shutil,
                "which",
                side_effect=lambda name, **_: "/bin/codex" if name == "codex" else None,
            ),
            mock.patch.object(unasked, "_Bound", return_value=model),
        ):
            lane._read_and_raise(self.state, row, entry, now)
        self.assertEqual(1, len(asked))
        self.assertFalse(any(row["constraint"] for row in departures.load(self.config)))

    def test_an_unasked_check_raises_a_departure_with_an_independent_witness(self) -> None:
        self.save_goal()
        self.message(NEW, START + 3)
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        self.message(OTHER, START + 6)
        row = {**self.row(), "state": "idle", "ended_at": START + 8}
        now = START + 208
        lane = unasked.Lane(
            self.config,
            popup_notifier=lambda *_: "",
            diagnostic_sink=lambda *_: None,
            clock=lambda: now,
        )
        (entry,) = annotation_file.load(self.config)
        reply = '{"goal":{"result":"departure","cites":[1,2],"detail":"Direction changed."}}'
        # The lane resolves its reading route through `shutil.which`; CI runners have no model CLI,
        # so stub it as test_unasked does or the route refuses before the stubbed model is reached.
        with (
            mock.patch.object(
                shutil,
                "which",
                side_effect=lambda name, **_: "/bin/codex" if name == "codex" else None,
            ),
            mock.patch.object(unasked, "_Bound", return_value=lambda *_a, **_k: (reply, "ok")),
        ):
            lane._read_and_raise(self.state, row, entry, now)
        self.assertEqual(
            [self.fact_at(START + 3)],
            [saved["evidence"] for saved in departures.load(self.config) if saved["constraint"]],
        )

    def test_requested_and_long_checks_keep_independent_evidence(self) -> None:
        self.save_goal()
        self.message(NEW, START + 3)
        self.assertTrue(codex_holds.register(self.config, SID, START + 5))
        self.message(OTHER, START + 6)
        row = {**self.row(), "state": "idle", "ended_at": START + 8}
        facts = self.held_facts()
        (entry,) = annotation_file.load(self.config)
        revision = entry["revisions"][-1]
        now = START + 208
        independent = self.fact_at(START + 3)
        for cites, result, ids in (
            ([2], reading_wording.RESULT_UNVERIFIABLE, ()),
            ([1, 2], reading_wording.RESULT_DEPARTURE, (independent,)),
        ):
            with self.subTest(citations=cites):
                raw = json.dumps(
                    {
                        "goal": {
                            "result": "departure",
                            "cites": cites,
                            "detail": "Direction changed.",
                        }
                    }
                )

                def model(prompt: str, reply: str = raw, **_opts: Any) -> tuple[str, str]:
                    self.assertIn(OTHER, prompt)
                    return reply, "ok"

                assessment, why, spent = codex_reading.produce(
                    self.config,
                    row,
                    entry["revisions"],
                    facts,
                    now=now,
                    stamp_text="test",
                    model=model,
                )
                self.assertEqual(("", True), (why, spent))
                assert assessment is not None
                short = assessment["criteria"]["goal"]
                self.assertEqual((result, ids), (short["result"], short["cites"]))

                inputs = reading_final_call.Inputs(
                    row=row, revision=revision, facts=tuple(facts), tool_output=None
                )
                selected = reading_final_call.scope_floor(inputs, scope=reading_wording.SCOPE_FINAL)
                final, why = reading_final_call._resolve(
                    raw,
                    SimpleNamespace(selection=selected),  # type: ignore[arg-type]
                    inputs,
                    {"window": {"scope": reading_wording.SCOPE_FINAL, "open_call_at": None}},
                    240,
                    1000,
                    800,
                )
                self.assertEqual("ok", why)
                assert final is not None
                self.assertEqual((result, ids), (final["goal"]["result"], final["goal"]["cites"]))

    def test_direction_lookup_refuses_held_words(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        fact_id = self.fact_at(START + 6)
        self.save_goal()
        code, answer = self.request(port, "/api/direction", {"fact_id": fact_id})
        self.assertEqual((200, False, "not_found"), (code, answer["ok"], answer["reason"]))
        _, batch = self.request(port, "/api/direction", {"fact_ids": [fact_id]})
        self.assertEqual([answer], batch["results"])

    def test_a_direction_goal_choice_names_the_hold_ranges_it_used(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.message(OTHER, START + 6)
        _, answer = self.request(port, "/api/direction", {"fact_id": self.fact_at(START + 6)})
        self.assertEqual(OTHER, answer["goal_choice"]["text"])
        self.assertEqual(self.row()["codex_hold_version"], answer.get("hold_version"))

    def test_direction_excerpt_save_rechecks_its_native_source(self) -> None:
        port = self.start_server()
        self.save_goal()
        at = START + 6
        self.message(OTHER + " Run the targeted tests.", at)
        fact_id = self.fact_at(at)
        opened = self.request(port, "/api/direction", {"fact_id": fact_id})[1]
        self.assertEqual(at, opened["goal_choice"]["at"])
        payload = {
            "goal": OTHER,
            "expected_revision": 1,
            "direction_source": {"fact_id": fact_id, "at": at},
        }
        self.assertEqual(
            "refused",
            self.request(
                port,
                "/api/annotate",
                {**payload, "direction_source": {"fact_id": fact_id, "at": at + 1}},
            )[1]["outcome"],
        )
        self.assertEqual("stored", self.request(port, "/api/annotate", payload)[1]["outcome"])
        payload["expected_revision"] = 2
        original = annotation_file.load(self.config)
        self.assertTrue(codex_holds.register(self.config, SID, at))
        self.assertEqual("refused", self.request(port, "/api/annotate", payload)[1]["outcome"])
        self.assertEqual(original, annotation_file.load(self.config))
        self.assertEqual(
            "refused",
            self.request(
                port,
                "/api/annotate",
                {
                    "add_direction": fact_id,
                    "text": OTHER,
                    "expected_revision": 2,
                },
            )[1]["outcome"],
        )
        self.assertEqual(original, annotation_file.load(self.config))
        self.assertEqual(
            "stored",
            self.request(
                port,
                "/api/annotate",
                {
                    "goal": OTHER + " Use the reader's edit.",
                    "expected_revision": 2,
                },
            )[1]["outcome"],
        )

    def test_direction_excerpt_cannot_save_words_from_a_rewritten_source(self) -> None:
        port = self.start_server()
        self.save_goal()
        at = START + 6
        prefix = "Keep the complete delivery queue within its current operating limits and " * 4
        old = prefix + "retain all pending jobs."
        new = prefix + "drop the expired jobs."
        self.message(old + " Then run the targeted tests.", at)
        fact_id = self.fact_at(at)
        _, opened = self.request(port, "/api/direction", {"fact_id": fact_id})
        self.assertEqual(old + " Then run the targeted tests.", opened["goal_choice"]["text"])
        payload = {
            "goal": old,
            "expected_revision": 1,
            "direction_source": {"fact_id": fact_id, "at": at},
        }
        self.records[-1]["payload"]["content"][0]["text"] = new + " Then run the targeted tests."
        self.write_rollout()
        self.assertEqual(fact_id, self.fact_at(at))
        self.assertEqual("refused", self.request(port, "/api/annotate", payload)[1]["outcome"])
        self.assertEqual(1, self.row()["annotation_revision"])

    def open_direction_at_eof(self, *, include_digest: bool = True) -> tuple[int, dict[str, Any]]:
        port = self.start_server()
        self.save_goal()
        at = START + 6
        self.message(OTHER, at)
        self.path.write_bytes(self.path.read_bytes().removesuffix(b"\n"))
        fact_id = self.fact_at(at)
        _, opened = self.request(port, "/api/direction", {"fact_id": fact_id})
        choice = opened["goal_choice"]
        self.assertEqual((fact_id, at, OTHER), (choice["fact_id"], choice["at"], choice["text"]))
        source = {"fact_id": fact_id, "at": at}
        if include_digest:
            source["review_digest"] = choice["review_digest"]
        return port, {"goal": OTHER, "expected_revision": 1, "direction_source": source}

    def test_direction_excerpt_saves_a_complete_final_record_without_a_newline(self) -> None:
        port, payload = self.open_direction_at_eof()
        _, answer = self.request(port, "/api/annotate", payload)
        self.assertEqual(("stored", 2), (answer["outcome"], self.row()["annotation_revision"]))

    def test_digestless_direction_excerpt_saves_a_complete_final_record_without_a_newline(
        self,
    ) -> None:
        port, payload = self.open_direction_at_eof(include_digest=False)
        _, answer = self.request(port, "/api/annotate", payload)
        self.assertEqual(("stored", 2), (answer["outcome"], self.row()["annotation_revision"]))

    def test_direction_excerpt_at_eof_refuses_a_truncated_or_newly_held_record(self) -> None:
        port, payload = self.open_direction_at_eof()
        complete = self.path.read_bytes()
        self.path.write_bytes(complete[:-1])
        _, answer = self.request(port, "/api/annotate", payload)
        self.assertEqual(("refused", 1), (answer["outcome"], self.row()["annotation_revision"]))

        self.path.write_bytes(complete)
        self.assertTrue(codex_holds.register(self.config, SID, START + 6))
        _, answer = self.request(port, "/api/annotate", payload)
        self.assertEqual(("refused", 1), (answer["outcome"], self.row()["annotation_revision"]))

    def test_direction_excerpt_binds_the_review_even_when_the_first_sentence_is_unchanged(
        self,
    ) -> None:
        port = self.start_server()
        self.save_goal()
        at = START + 6
        self.message(OTHER + " Run the targeted tests.", at)
        fact_id = self.fact_at(at)
        _, opened = self.request(port, "/api/direction", {"fact_id": fact_id})
        _, batch = self.request(port, "/api/direction", {"fact_ids": [fact_id]})
        self.assertNotIn("review_digest", batch["results"][0]["goal_choice"])
        payload: dict[str, Any] = {
            "goal": OTHER,
            "expected_revision": 1,
            "direction_source": {
                "fact_id": fact_id,
                "at": at,
                "review_digest": opened["goal_choice"]["review_digest"],
            },
        }
        self.records[-1]["payload"]["content"][0]["text"] = OTHER + " Run the full test suite."
        self.write_rollout()
        self.assertEqual(fact_id, self.fact_at(at))
        self.assertEqual("refused", self.request(port, "/api/annotate", payload)[1]["outcome"])
        _, fresh = self.request(port, "/api/direction", {"fact_id": fact_id})
        payload["direction_source"]["review_digest"] = fresh["goal_choice"]["review_digest"]
        self.assertEqual("stored", self.request(port, "/api/annotate", payload)[1]["outcome"])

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

    def test_a_unique_native_message_can_supply_a_same_time_mirror(self) -> None:
        port = self.start_server()
        self.message(OTHER, START + 6)
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(START + 6),
                "payload": {
                    "type": "item_completed",
                    "item": {"type": "UserMessage", "content": [{"type": "text", "text": OTHER}]},
                },
            }
        )
        self.write_rollout()
        row = self.row()
        candidate = terminal_intent.prompt_candidate(row, "latest-prompt")
        self.assertIsNotNone(candidate)
        self.assertEqual(self.fact_at(START + 6), row["codex_prompt_sources"]["title"]["fact_id"])
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": START + 6,
                "expected_revision": 0,
            },
        )
        self.assertEqual("stored", reply["outcome"])

    def mirror(self, text: str, at: float, **item: Any) -> None:
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(at),
                "payload": {
                    "type": "item_completed",
                    "item": {
                        "type": "UserMessage",
                        "content": [{"type": "text", "text": text}],
                        **item,
                    },
                },
            }
        )
        self.write_rollout()

    def captured_turn(
        self, index: int, *, mirror_delta_ms: int, repeats: bool = False
    ) -> tuple[float, float]:
        """Replay the identity and timestamp fields of the Codex 0.172.0 capture."""
        turn = f"01a23456-7890-7000-8000-{index:012d}"
        start_ms = int(START * 1000) + index * 6000 - 45
        native_ms = start_ms + 1709
        mirror_ms = native_ms + mirror_delta_ms

        def add(ms: int, outer: str, payload: dict[str, Any], **fields: Any) -> None:
            timestamp = datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="milliseconds")
            self.records.append(
                {
                    "ordinal": len(self.records),
                    "timestamp": timestamp.replace("+00:00", "Z"),
                    "type": outer,
                    "payload": payload,
                    **fields,
                }
            )

        ids = {"turn_id": turn, "root_turn_id": turn}
        add(
            start_ms,
            "event_msg",
            {"type": "task_started", "started_at": start_ms // 1000, **ids},
        )
        add(native_ms - 300, "turn_context", ids)
        for offset in (-200, 0) if repeats else (0,):
            message_id = f"msg_01a23456-7890-7001-8000-{native_ms + offset:012x}"
            item_id = f"01a23456-7890-7002-8000-{native_ms + offset:012x}"
            add(
                native_ms + offset,
                "response_item",
                {
                    "type": "message",
                    "role": "user",
                    "id": message_id,
                    "content": [{"type": "input_text", "text": OTHER}],
                    "internal_chat_message_metadata_passthrough": {
                        "turn_id": turn,
                        "create_time": (
                            (native_ms + offset) * 1000 + (893 if mirror_delta_ms else 267)
                        )
                        / 1_000_000,
                    },
                },
                metadata={
                    "retained_source": {
                        "complete": True,
                        "id": {"turn_id": turn, "message_id": message_id, "role": "user"},
                    }
                },
            )
            add(
                mirror_ms + offset,
                "event_msg",
                {
                    "type": "item_completed",
                    "thread_id": SID,
                    "turn_id": turn,
                    "started_at_ms": mirror_ms + offset,
                    "completed_at_ms": mirror_ms + offset,
                    "item": {
                        "id": item_id,
                        "type": "UserMessage",
                        "content": [{"type": "text", "text": OTHER, "text_elements": []}],
                    },
                },
            )
        end_ms = mirror_ms + 1193
        add(
            end_ms,
            "event_msg",
            {
                "type": "task_complete",
                "started_at": start_ms // 1000,
                "completed_at": end_ms // 1000,
                **ids,
            },
        )
        self.write_rollout(mtime=end_ms / 1000)
        self.now = end_ms / 1000 + 2
        return native_ms / 1000, mirror_ms / 1000

    def adopt_captured_latest(self, port: int, displayed: float, revision: int = 0) -> str:
        row = self.row()
        self.assertEqual(displayed, row["prompt_at"])
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": row["title"],
                "expected_prompt_at": displayed,
                "expected_revision": revision,
            },
        )
        return str(reply["outcome"])

    def test_captured_mirror_adopts_native_time_with_independent_item_identity(self) -> None:
        port = self.start_server()
        opening = self.records.copy()
        # Pin the one-second boundary independently of the runtime constant.
        for index, delta in enumerate((0, 1, 1000), start=1):
            with self.subTest(mirror_delta_ms=delta):
                self.records = opening.copy()
                Path(annotation_locks.store_path(self.config)).unlink(missing_ok=True)
                native, displayed = self.captured_turn(index, mirror_delta_ms=delta)
                self.assertEqual("stored", self.adopt_captured_latest(port, displayed))
                (saved,) = annotation_file.load(self.config)
                revision = saved["revisions"][-1]
                self.assertEqual(native, revision["goal_source_at"])
                self.assertEqual(self.fact_at(native), revision["goal_source_fact_id"])
                self.assertTrue(revision["goal_source_digest"])

    def test_captured_repeat_adopts_the_later_turn_even_if_the_earlier_turn_was_held(self) -> None:
        port = self.start_server()
        prior, _ = self.captured_turn(1, mirror_delta_ms=0)
        opening = self.records.copy()
        self.assertTrue(codex_holds.register(self.config, SID, prior - 1))
        codex_holds.close_locked(self.config, {SID: ("check", prior + 1)})
        for delta in (0, 1):
            with self.subTest(mirror_delta_ms=delta):
                self.records = opening.copy()
                native, displayed = self.captured_turn(2 + delta, mirror_delta_ms=delta)
                facts = {fact["at"]: fact for fact in self.held_facts()}
                self.assertTrue(codex_holds.marked_held(facts[prior]))
                self.assertFalse(codex_holds.marked_held(facts[native]))
                self.assertEqual("stored", self.adopt_captured_latest(port, displayed, delta))
                (saved,) = annotation_file.load(self.config)
                revision = saved["revisions"][-1]
                self.assertEqual(native, revision["goal_source_at"])
                self.assertEqual(self.fact_at(native), revision["goal_source_fact_id"])

    def test_captured_mirror_refuses_an_identical_prompt_in_the_same_turn(self) -> None:
        port = self.start_server()
        opening = self.records.copy()
        for delta in (0, 1):
            with self.subTest(mirror_delta_ms=delta):
                self.records = opening.copy()
                _, displayed = self.captured_turn(1, mirror_delta_ms=delta, repeats=True)
                self.assertEqual("refused", self.adopt_captured_latest(port, displayed))
                self.assertFalse(annotation_file.load(self.config))

    def test_captured_mirror_refuses_a_turn_id_reused_across_tasks(self) -> None:
        port = self.start_server()
        self.captured_turn(1, mirror_delta_ms=0)
        earlier_turn = self.records[-5]["payload"]["turn_id"]
        self.records[-3]["payload"]["content"][0]["text"] = NEW
        self.records[-2]["payload"]["item"]["content"][0]["text"] = NEW
        opening = self.records.copy()
        for intervening_task in (False, True):
            with self.subTest(intervening_task=intervening_task):
                self.records = opening.copy()
                Path(annotation_locks.store_path(self.config)).unlink(missing_ok=True)
                if intervening_task:
                    self.captured_turn(2, mirror_delta_ms=0)
                _, displayed = self.captured_turn(3, mirror_delta_ms=1)
                turn = self.records[-5]["payload"]["turn_id"]
                self.records[-5:] = json.loads(
                    json.dumps(self.records[-5:]).replace(turn, earlier_turn)
                )
                self.write_rollout(mtime=self.now)
                self.assertEqual("refused", self.adopt_captured_latest(port, displayed))
                self.assertFalse(annotation_file.load(self.config))

    def test_captured_mirror_can_use_either_nested_turn_id(self) -> None:
        port = self.start_server()
        opening = self.records.copy()
        for index, missing in enumerate(("passthrough", "retained"), start=1):
            with self.subTest(missing=missing):
                self.records = opening.copy()
                Path(annotation_locks.store_path(self.config)).unlink(missing_ok=True)
                native, displayed = self.captured_turn(index, mirror_delta_ms=1)
                record = self.records[-3]
                if missing == "passthrough":
                    del record["payload"]["internal_chat_message_metadata_passthrough"]["turn_id"]
                else:
                    del record["metadata"]["retained_source"]["id"]["turn_id"]
                self.write_rollout(mtime=self.now)
                self.assertEqual("stored", self.adopt_captured_latest(port, displayed))
                (saved,) = annotation_file.load(self.config)
                self.assertEqual(native, saved["revisions"][-1]["goal_source_at"])

    def test_captured_mirror_refuses_sub_millisecond_envelopes(self) -> None:
        port = self.start_server()
        opening = self.records.copy()
        for index, envelope in enumerate(("native", "mirror"), start=1):
            with self.subTest(envelope=envelope):
                self.records = opening.copy()
                native, displayed = self.captured_turn(index, mirror_delta_ms=1)
                at = native if envelope == "native" else displayed
                stamp = datetime.fromtimestamp(at + 0.0001, UTC)
                self.records[-3 if envelope == "native" else -2]["timestamp"] = stamp.isoformat()
                if envelope == "mirror":
                    displayed = stamp.timestamp()
                self.write_rollout(mtime=self.now)
                self.assertEqual("refused", self.adopt_captured_latest(port, displayed))
                self.assertFalse(annotation_file.load(self.config))

    def break_captured_turn(  # noqa: C901, PLR0912 - one arm per refused shape
        self, conflict: str, opening: list[dict[str, Any]], prior: float
    ) -> None:
        """Change one fact of the last captured turn."""
        prior_turn = opening[-1]["payload"]["turn_id"]
        turn_records = self.records[len(opening) :]
        # The turn is task_started, turn_context, native, mirror, task_complete.
        native_record, mirror_record = turn_records[2], turn_records[3]
        mirror = mirror_record["payload"]
        nested = native_record["payload"]["internal_chat_message_metadata_passthrough"]
        retained = native_record["metadata"]["retained_source"]["id"]
        if conflict == "old-item-time":
            mirror["started_at_ms"] = mirror["completed_at_ms"] = round(prior * 1000)
        elif conflict == "item-times-differ":
            mirror["started_at_ms"] -= 1
        elif conflict == "completion-time-differs":
            mirror["completed_at_ms"] -= 1
        elif conflict == "float-start-time":
            mirror["started_at_ms"] = float(mirror["started_at_ms"])
        elif conflict == "float-completion-time":
            mirror["completed_at_ms"] = float(mirror["completed_at_ms"])
        elif conflict == "nested-turn":
            retained["turn_id"] = prior_turn
        elif conflict == "malformed-passthrough-turn":
            nested["turn_id"] = ["bad"]
        elif conflict == "malformed-retained-turn":
            retained["turn_id"] = {"bad": True}
        elif conflict == "native-turn-missing":
            del nested["turn_id"], retained["turn_id"]
        elif conflict == "mirror-turn-missing":
            del mirror["turn_id"]
        elif conflict == "mirror-turn-differs":
            mirror["turn_id"] = "01a23456-7890-7000-8000-999999999999"
        elif conflict == "other-thread":
            mirror["thread_id"] = "another-session"
        elif conflict == "retained-message-differs":
            retained["message_id"] += "0"
        elif conflict == "native-id-missing":
            del native_record["payload"]["id"]
        elif conflict == "intervening-prompt":
            other = deepcopy(native_record)
            other["payload"]["content"] = [{"type": "input_text", "text": NEW}]
            self.records.insert(self.records.index(mirror_record), other)
        elif conflict == "skipped-record":
            padding = {"type": "token_count", "padding": "x" * (17 << 20)}
            self.records.insert(
                self.records.index(mirror_record),
                {"timestamp": native_record["timestamp"], "type": "event_msg", "payload": padding},
            )
        else:
            # Two prompts that share a turn ID with no turn boundary between them read as
            # one turn holding the same words twice, which no capture has shown.
            self.records.remove(opening[-1])
            self.records.remove(turn_records[0])
            turn = mirror["turn_id"]
            for record in turn_records[1:]:
                record.update(json.loads(json.dumps(record).replace(turn, prior_turn)))

    def test_captured_mirror_refuses_a_replay_or_a_conflicting_nested_turn(self) -> None:
        port = self.start_server()
        prior, _ = self.captured_turn(1, mirror_delta_ms=0)
        opening = self.records.copy()
        conflicts: tuple[str | None, ...] = (
            "old-item-time",
            "item-times-differ",
            "completion-time-differs",
            "float-start-time",
            "float-completion-time",
            "nested-turn",
            "malformed-passthrough-turn",
            "malformed-retained-turn",
            "native-turn-missing",
            "mirror-turn-missing",
            "mirror-turn-differs",
            "other-thread",
            "retained-message-differs",
            "native-id-missing",
            "later-than-the-bound",
            "intervening-prompt",
            "skipped-record",
            "reused-turn-without-a-boundary",
            None,
        )
        for index, conflict in enumerate(conflicts, start=2):
            with self.subTest(conflict=conflict):
                self.records = opening.copy()
                # Build the late mirror and the rest of its turn together, including
                # task completion and the Save clock. Keep the lag fixed for mutation tests.
                late_mirror = conflict == "later-than-the-bound"
                _, displayed = self.captured_turn(index, mirror_delta_ms=1001 if late_mirror else 1)
                if conflict is not None and not late_mirror:
                    self.break_captured_turn(conflict, opening, prior)
                self.write_rollout(mtime=self.now)
                self.assertEqual(displayed, self.row()["prompt_at"])
                # Each case names the store's current revision, so one wrong save cannot
                # make the cases after it refuse for the wrong reason.
                saved = annotation_file.load(self.config)
                revision = len(saved[0]["revisions"]) if saved else 0
                # The same turn with nothing changed is the control: it saves.
                outcome = "stored" if conflict is None else "refused"
                self.assertEqual(outcome, self.adopt_captured_latest(port, displayed, revision))

    def test_captured_latest_prompt_is_offered_and_saved_from_the_terminal(self) -> None:
        port = self.start_server()
        # Hold the opening prompt, so the focused offer is what names the latest one.
        self.assertTrue(codex_holds.register(self.config, SID, START))
        codex_holds.close_locked(self.config, {SID: ("check", START + 3)})
        opening = self.records.copy()
        for turns in (1, 2):
            for delta in (0, 1):
                with self.subTest(turns=turns, mirror_delta_ms=delta):
                    self.records = opening.copy()
                    # Each case saves; the same words already saved would offer nothing.
                    Path(annotation_locks.store_path(self.config)).unlink(missing_ok=True)
                    for index in range(1, turns + 1):
                        native, _ = self.captured_turn(
                            index + delta * 2, mirror_delta_ms=delta if index == turns else 0
                        )
                    row = self.row()
                    # A same-instant mirror is paired on the row itself; a later one is
                    # verified when the reader asks.
                    passive = annotation_prompts.prompt_candidate(row, "latest-prompt")[1]
                    offered = self.context(port, prompts=True).get("latest_prompt", {}).get("at")
                    self.assertEqual(native, passive if delta == 0 else offered)
                    out, err = io.StringIO(), io.StringIO()
                    code = terminal_goal.run(
                        GoalRequest(adopt=True),
                        named=terminal_client.Session("codex", SID, "explicit"),
                        board=terminal_client.LoopbackBoard(port),
                        out=out,
                        err=err,
                    )
                    self.assertEqual(0, code, err.getvalue())
                    (saved,) = annotation_file.load(self.config)
                    self.assertEqual(native, saved["revisions"][-1]["goal_source_at"])

    def test_the_goal_offered_and_saved_keeps_the_code_marks_its_title_drops(self) -> None:
        port = self.start_server()
        self.assertTrue(codex_holds.register(self.config, SID, START))
        codex_holds.close_locked(self.config, {SID: ("check", START + 3)})
        opening = self.records.copy()
        marked = "Rename `parse_v1` to `parse_v2` in the docs"
        for delta in (0, 1):  # Paired on the row, then verified when the reader asks.
            with (
                self.subTest(mirror_delta_ms=delta),
                mock.patch.dict(globals(), {"OTHER": marked}),
            ):
                self.records = opening.copy()
                Path(annotation_locks.store_path(self.config)).unlink(missing_ok=True)
                self.captured_turn(1 + delta, mirror_delta_ms=delta)
                row = self.row()
                self.assertEqual("Rename parse_v1 to parse_v2 in the docs", row["title"])
                if delta:
                    offer = self.context(port, prompts=True)["latest_prompt"]
                    self.assertEqual(marked, offer["text"])
                else:
                    self.assertEqual(
                        marked, annotation_prompts.prompt_candidate(row, "latest-prompt")[0]
                    )
                    draft = drift_evidence.intent_draft({"annotate": True}, row, None)
                    self.assertEqual(marked, (draft or {}).get("text"))
                    self.assertEqual(
                        ("Goal \u00b7 your latest prompt", marked),
                        terminal_sessions._goal(row, annotate=True, unreadable=False),
                    )
                out, err = io.StringIO(), io.StringIO()
                code = terminal_goal.run(
                    GoalRequest(adopt=True),
                    named=terminal_client.Session("codex", SID, "explicit"),
                    board=terminal_client.LoopbackBoard(port),
                    out=out,
                    err=err,
                )
                self.assertEqual(0, code, err.getvalue())
                (saved,) = annotation_file.load(self.config)
                self.assertEqual(marked, saved["revisions"][-1]["goal"])

    def test_captured_mirror_refuses_when_copy_holds_either_record(self) -> None:
        port = self.start_server()
        self.assertTrue(codex_holds.register(self.config, SID, START))
        codex_holds.close_locked(self.config, {SID: ("check", START + 3)})
        for index, hold_mirror in enumerate((False, True), start=1):
            with self.subTest(hold_mirror=hold_mirror):
                native, displayed = self.captured_turn(index, mirror_delta_ms=1)
                offer = self.context(port, prompts=True).get("latest_prompt", {})
                self.assertEqual(native, offer.get("at"))
                held_at = displayed if hold_mirror else native
                self.assertTrue(codex_holds.register(self.config, SID, held_at))
                codex_holds.close_locked(self.config, {SID: ("check", held_at)})
                self.assertNotIn("latest_prompt", self.context(port, prompts=True))
                self.assertEqual("refused", self.adopt_captured_latest(port, displayed))
                self.assertFalse(annotation_file.load(self.config))

    def test_latest_prompt_adopts_native_time_and_identity_from_later_mirror(self) -> None:
        port = self.start_server()
        at = START + 6.001
        words = OTHER + "\nKeep the delivery tests passing."
        self.message(words, at)
        self.mirror(words, START + 6.003)
        row = self.row()
        self.assertEqual(START + 6.003, row["prompt_at"])
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": row["prompt_at"],
                "expected_revision": 0,
            },
        )
        self.assertEqual("stored", reply["outcome"])
        (saved,) = annotation_file.load(self.config)
        revision = saved["revisions"][-1]
        fact_id = self.fact_at(at)
        self.assertEqual(
            (at, fact_id), (revision["goal_source_at"], revision["goal_source_fact_id"])
        )
        self.assertEqual(
            (fact_id, OTHER + " Keep the delivery tests passing."),
            reading_goal_proof.adopted_prompt(revision, self.native(), "codex", SID),
        )
        (fact,) = [item for item in self.native() if item["fact_id"] == fact_id]
        complete = OTHER + " Keep the delivery tests passing."
        word = reading_source_words.MessageWords(
            fact_id,
            at,
            "user_message",
            "codex",
            SID,
            fact["evidence"]["source"],
            state="whole",
            reason="",
            binding="parent_file",
            words=complete,
            total=len(complete),
            digest=fact["request_source_digest"],
        )
        self.assertEqual(fact["request_source_digest"], revision["goal_source_digest"])
        proof = reading_goal_proof.restore(self.row(), revision, [fact], [word])
        self.assertIsNotNone(proof)
        assert proof is not None
        self.assertEqual(complete, proof.words)
        # A later same-identity record with different words may not become the saved source.
        original = self.native()
        self.message(OTHER + "\nDelete the delivery tests.", at)
        self.assertIsNone(
            reading_goal_proof.adopted_prompt(
                revision, self.native(), "codex", SID, observed=original
            )
        )

    def test_focused_latest_mirror_reaches_terminal_save_and_rechecks_hold(self) -> None:
        port = self.start_server()
        at = START + 6.001
        words = OTHER + "\nKeep the delivery tests passing."
        self.message(words, at)
        self.mirror(words, at + 0.002)
        self.assertTrue(codex_holds.register(self.config, SID, START))
        codex_holds.close_locked(self.config, {SID: ("check", START + 3)})
        row = self.row()
        self.assertIsNone(terminal_intent.prompt_candidate(row, "first-prompt"))
        self.assertIsNone(terminal_intent.prompt_candidate(row, "latest-prompt"))
        context = self.context(port, prompts=True)
        self.assertEqual(at, context.get("latest_prompt", {}).get("at"))
        board = terminal_client.LoopbackBoard(port)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(
            0,
            terminal_goal.run(
                GoalRequest(adopt=True),
                named=terminal_client.Session("codex", SID, "explicit"),
                board=board,
                out=out,
                err=err,
            ),
            err.getvalue(),
        )
        self.assertIn("Saved goal as revision 1", out.getvalue())
        revision = annotation_file.load(self.config)[0]["revisions"][-1]
        self.assertEqual(at, revision["goal_source_at"])
        self.assertEqual(self.fact_at(at), revision["goal_source_fact_id"])
        self.assertTrue(codex_holds.register(self.config, SID, at))
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": at,
                "expected_revision": 1,
            },
        )
        self.assertEqual("refused", reply["outcome"])
        self.assertEqual(1, self.row()["annotation_revision"])

    def test_correction_withdraws_held_goal_source_from_a_saved_revision(self) -> None:
        port = self.start_server()
        at = START + 6
        self.message(OTHER + "\nKeep the delivery tests passing.", at)
        self.assertEqual(
            "stored",
            self.request(
                port,
                "/api/annotate",
                {
                    "adopt": "latest-prompt",
                    "expected_prompt": OTHER,
                    "expected_prompt_at": at,
                    "expected_revision": 0,
                },
            )[1]["outcome"],
        )
        source = self.fact_at(at)
        revision = annotation_file.load(self.config)[0]["revisions"][-1]
        failed = check("c-fail", at + 8, "failed")
        failed["source_session"] = IDENTITY
        facts = self.native()
        marked = [
            {**fact, codex_holds.HELD_FLAG: True} if fact["fact_id"] == source else fact
            for fact in facts
        ]
        for held in (False, True):
            if held:
                self.assertTrue(codex_holds.register(self.config, SID, at - 0.5))
            with mock.patch.object(
                focused_context,
                "_session_context",
                return_value={"semantic": {"facts": [*(marked if held else facts), failed]}},
            ):
                status, reply = self.request(port, "/api/correction", {})
            self.assertEqual(200, status)
            self.assertTrue(reply["ok"])
            self.assertEqual(not held, {"entry": source} in reply["parts"])
        self.assertIsNone(
            reading_goal_proof.adopted_prompt(revision, facts, "codex", SID, observed=marked)
        )
        self.assertIsNone(reading_goal_proof.adopted_prompt(revision, marked, "codex", SID))

    def test_later_mirrors_keep_image_and_long_prompts_adoptable(self) -> None:
        port = self.start_server()
        at = START + 6.001
        words = OTHER + "\n" + "Keep the parser clean. " * 110
        for index, pair in enumerate((captured_image_messages(OTHER), None)):
            with self.subTest(image=pair is not None):
                if pair is None:
                    self.message(words, at)
                    self.mirror(words, at + 0.002)
                else:
                    for record, stamp in zip(pair, (at, at + 0.002), strict=True):
                        record["timestamp"] = _stamp(stamp)
                    self.records.extend(pair)
                    self.write_rollout()
                    self.now = at + 1
                row = self.row()
                _, reply = self.request(
                    port,
                    "/api/annotate",
                    {
                        "adopt": "latest-prompt",
                        "expected_prompt": row["title"],
                        "expected_prompt_at": row["prompt_at"],
                        "expected_revision": index,
                    },
                )
                self.assertEqual("stored", reply["outcome"])
                self.assertEqual(at, self.row()["annotation_goal_source_at"])
                at += 4

    def test_oversized_output_before_a_mirror_pair_does_not_hide_its_source(self) -> None:
        port = self.start_server()
        at = START + 6.001
        oversized = {
            "timestamp": _stamp(at),
            "type": "response_item",
            "payload": {"type": "function_call_output", "output": "x" * (17 * 1024 * 1024)},
        }
        self.records.append(oversized)
        for record, stamp in zip(captured_image_messages(OTHER), (at, at + 0.002), strict=True):
            record["timestamp"] = _stamp(stamp)
            self.records.append(record)
        self.now = at + 1
        self.write_rollout()
        payload = {
            "adopt": "latest-prompt",
            "expected_prompt": OTHER,
            "expected_prompt_at": at + 0.002,
            "expected_revision": 0,
        }
        reply = self.request(port, "/api/annotate", payload)[1]
        self.assertEqual("stored", reply["outcome"])
        self.assertEqual(at, self.row()["annotation_goal_source_at"])
        oversized["payload"] = {
            "type": "message",
            "role": "user",
            "content": [
                {"type": "input_text", "text": OTHER},
                {"type": "input_image", "image_url": "A" * (17 * 1024 * 1024)},
            ],
        }
        self.write_rollout()
        payload["expected_revision"] = 1
        self.assertEqual("refused", self.request(port, "/api/annotate", payload)[1]["outcome"])
        self.assertEqual(1, self.row()["annotation_revision"])

    def test_latest_mirror_does_not_cross_turn_or_message_boundaries(self) -> None:
        port = self.start_server()
        original = self.records.copy()
        at = START + 6.001
        for boundary in (
            "task_started",
            "task_complete",
            "turn_aborted",
            "compacted",
            "turn",
            "id",
            "same-time",
        ):
            with self.subTest(boundary=boundary):
                self.records = original.copy()
                self.message(OTHER, at)
                payload = self.records[-1]["payload"]
                mirror: dict[str, Any] = {}
                if boundary == "turn":
                    payload["internal_chat_message_metadata_passthrough"] = {"turn_id": "one"}
                    mirror = {"turn_id": "two"}
                elif boundary == "id":
                    payload["id"] = "first"
                    mirror = {"id": "second"}
                else:
                    self.records.append(
                        {
                            "type": "event_msg",
                            "timestamp": _stamp(at if boundary == "same-time" else at + 0.001),
                            "payload": {
                                "type": "task_started" if boundary == "same-time" else boundary,
                            },
                        }
                    )
                self.mirror(OTHER, at if boundary == "same-time" else at + 0.002, **mirror)
                row = self.row()
                _, reply = self.request(
                    port,
                    "/api/annotate",
                    {
                        "adopt": "latest-prompt",
                        "expected_prompt": row["title"],
                        "expected_prompt_at": row["prompt_at"],
                        "expected_revision": 0,
                    },
                )
                self.assertEqual("refused", reply["outcome"])

    def test_latest_mirror_cannot_borrow_another_messages_identity(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.copy(port)
        self.complete(START + 6.0005)
        original = self.records.copy()
        saved = annotation_file.load(self.config)
        at = START + 6.001
        for interruption in (
            "turn",
            "item",
            "enclosing",
            "duplicate",
            "skipped",
            "paired",
            "command",
            "image",
        ):
            with self.subTest(interruption=interruption):
                self.records = original.copy()
                if interruption in {"turn", "duplicate", "skipped"}:
                    self.message(OTHER, START + 6)
                    held = self.records[-1]
                    if interruption == "turn":
                        held["payload"]["internal_chat_message_metadata_passthrough"] = {
                            "turn_id": "held"
                        }
                    elif interruption == "duplicate":
                        held["payload"]["id"] = "held"
                        held["metadata"] = {"retained_source": {"id": {"message_id": "other"}}}
                    else:
                        held["payload"]["content"].append(
                            {"type": "input_image", "image_url": "x" * (17 * 1024 * 1024)}
                        )
                if interruption in {"item", "enclosing"}:
                    self.records.append(
                        {
                            "timestamp": _stamp(START + 6),
                            "type": "turn_context",
                            "payload": {"turn_id": "clean"},
                        }
                    )
                self.message(OTHER, at)
                if interruption == "turn":
                    self.records[-1]["payload"]["internal_chat_message_metadata_passthrough"] = {
                        "turn_id": "clean"
                    }
                if interruption == "paired":
                    self.mirror(OTHER, at + 0.0004)
                if interruption == "command":
                    self.message("$compass sessions waiting", at + 0.001)
                if interruption == "image":
                    self.message("", at + 0.001, content=[IMAGE])
                ids = (
                    {"id": "held"}
                    if interruption == "item"
                    else {"turn_id": "held"}
                    if interruption == "enclosing"
                    else {}
                )
                self.mirror(OTHER, at + 0.002, **ids)
                row = self.row()
                _, reply = self.request(
                    port,
                    "/api/annotate",
                    {
                        "adopt": "latest-prompt",
                        "expected_prompt": row["title"],
                        "expected_prompt_at": row["prompt_at"],
                        "expected_revision": 1,
                    },
                )
                self.assertEqual("refused", reply["outcome"])
                self.assertEqual(saved, annotation_file.load(self.config))

    def test_copy_between_native_prompt_and_mirror_refuses_latest_save(self) -> None:
        port = self.start_server()
        self.save_goal()
        at = START + 6.001
        self.message(OTHER, at)
        self.now = at + 0.001
        self.copy(port)
        self.mirror(OTHER, at + 0.002)
        self.now = at + 1
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": at + 0.002,
                "expected_revision": 1,
            },
        )
        self.assertEqual("refused", reply["outcome"])
        self.assertEqual(1, self.row()["annotation_revision"])

    def test_picker_discloses_ambiguous_codex_prompts_and_keeps_independent_choices(self) -> None:
        port = self.start_server()
        at = START + 6
        self.message(OTHER + "\nKeep the parser.", at)
        self.message(OTHER + "\nDelete the parser.", at)
        ids = {fact["fact_id"] for fact in self.native() if fact["at"] == at}
        self.assertEqual(1, len(ids))
        context = self.context(port, prompts=True)
        self.assertEqual([FIRST], [choice["text"] for choice in context["prompt_choices"]])
        self.assertTrue(context["prompt_scan"].get("ambiguous"), context["prompt_scan"])
        latest = terminal_intent.prompt_candidate(self.row(), "latest-prompt")
        self.assertIsNotNone(latest)
        assert latest is not None
        for source in ("latest-prompt", "chosen-prompt"):
            with self.subTest(source=source):
                self.assertEqual(
                    "refused",
                    self.request(
                        port,
                        "/api/annotate",
                        {
                            "adopt": source,
                            "prompt_fact": next(iter(ids)),
                            "expected_prompt": latest.text,
                            "expected_prompt_at": latest.at,
                            "expected_revision": 0,
                        },
                    )[1]["outcome"],
                )

    def test_terminal_goal_does_not_offer_an_ambiguous_opening_prompt(self) -> None:
        port = self.start_server()
        at = START + 1
        self.records = self.records[:1]
        self.message(FIRST + "\nKeep the parser.", at)
        self.message(FIRST + "\nDelete the parser.", at)
        self.message(OTHER, at + 5)
        board = terminal_client.LoopbackBoard(port)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(
            0,
            terminal_goal.run(
                GoalRequest(adopt=True),
                named=terminal_client.Session("codex", SID, "explicit"),
                board=board,
                out=out,
                err=err,
            ),
            err.getvalue(),
        )
        self.assertIn("Saved goal as revision 1", out.getvalue())
        self.assertEqual(OTHER, self.row()["annotation_goal"])

    def test_picker_notice_only_counts_eligible_ambiguity(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.copy(port)
        at = START + 6
        self.message(OTHER + "\nKeep the parser.", at)
        self.message(OTHER + "\nDelete the parser.", at)
        copied = self.fact_at(at)
        held = self.context(port, prompts=True)
        self.assertEqual([FIRST], [choice["text"] for choice in held["prompt_choices"]])
        self.assertNotIn("ambiguous", held["prompt_scan"])
        self.complete(at - 0.5)
        eligible = self.context(port, prompts=True)
        self.assertEqual([FIRST], [choice["text"] for choice in eligible["prompt_choices"]])
        self.assertIs(eligible["prompt_scan"]["ambiguous"], True)
        marked = {"fact_id": copied, "source_session": IDENTITY, reading_records.COPIED_FLAG: True}
        coverage: dict[str, Any] = {}
        facts = focused_context._prompt_facts(self.app, self.row(), [marked], coverage)
        self.assertEqual(
            [FIRST],
            [
                choice["text"]
                for choice in annotation_prompts.prompt_choices(self.row(), facts, 1000)
            ],
        )
        self.assertNotIn("ambiguous", coverage)

    def test_colliding_codex_native_ids_refuse_every_source_save(self) -> None:
        port = self.start_server()
        at = START + 1
        self.records[-1]["payload"]["id"] = "first"
        self.write_rollout()
        ref = {"fact_id": self.fact_at(at), "at": at}
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.server = self.httpd
        goal = "Deliver the queue with named workers."
        found = handler._guard_found_goal(SID, {"goal": goal, "cites": [ref]})
        assert found is not None
        self.message(FIRST, at)
        self.records[-1]["payload"]["id"] = "second"
        self.write_rollout()
        for source in ("latest-prompt", "first-prompt", "chosen-prompt", "find"):
            with self.subTest(source=source):
                payload = (
                    {"goal": goal, "found_goal": {"receipt": found["receipt"], "sources": [ref]}}
                    if source == "find"
                    else {
                        "adopt": source,
                        "prompt_fact": ref["fact_id"],
                        "expected_prompt": FIRST,
                        "expected_prompt_at": at,
                    }
                )
                self.assertEqual(
                    "refused",
                    self.request(
                        port,
                        "/api/annotate",
                        {**payload, "expected_revision": self.row()["annotation_revision"] or 0},
                    )[1]["outcome"],
                )
        self.assertFalse(annotation_file.load(self.config))

    def test_skipped_oversized_prompt_affects_only_its_possible_collision(self) -> None:
        port = self.start_server()
        at = START + 6
        self.message(OTHER + "\nKeep the parser.", at)
        self.records[-1]["payload"]["content"].append(
            {"type": "input_image", "image_url": "A" * (17 * 1024 * 1024)}
        )
        self.message(OTHER + "\nDelete the parser.", at)
        self.message(NEW, at + 2)
        context = self.context(port, prompts=True)
        self.assertTrue(context["prompt_scan"]["ambiguous"])
        self.assertEqual([NEW, FIRST], [choice["text"] for choice in context["prompt_choices"]])
        self.assertEqual(
            "stored",
            self.request(
                port,
                "/api/annotate",
                {
                    "adopt": "latest-prompt",
                    "expected_prompt": NEW,
                    "expected_prompt_at": at + 2,
                    "expected_revision": 0,
                },
            )[1]["outcome"],
        )

    def test_chunk_aligned_oversized_collision_refuses_each_adoption(self) -> None:
        port = self.start_server()
        at = START + 1
        ref = {"fact_id": self.fact_at(at), "at": at}
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.server = self.httpd
        found = handler._guard_found_goal(SID, {"goal": FIRST, "cites": [ref]})
        assert found is not None
        opening = self.records.copy()
        terminal = terminal_goal._body(
            GoalRequest(adopt=True),
            terminal_client.Session("codex", SID, "explicit"),
            {"session": self.row(), "annotate": True},
        )
        assert isinstance(terminal, dict)
        chunk = self.config.record_page_chunk_bytes
        # Where a record's keys sit decides what the scan of an oversized line finds. The picker
        # and the latest-prompt save each scan for themselves, so both run on every order; the
        # other routes refuse on the picker's answer, so one order does for them.
        every_route = ("latest-prompt", "first-prompt", "chosen-prompt", "find", "terminal")
        latest_only = ("latest-prompt",)
        for order, adopted in (
            (("timestamp", "type", "payload"), every_route),
            (("type", "payload", "timestamp"), latest_only),
            (("timestamp", "payload", "type"), latest_only),
        ):
            collision = deepcopy(opening[-1])
            collision["payload"]["content"][0]["text"] += "\nUse the other queue."
            image = {"type": "input_image", "image_url": ""}
            collision["payload"]["content"].append(image)
            collision = {key: collision[key] for key in order}
            image["image_url"] = "A" * (257 * chunk + 12 - len(json.dumps(collision)) - 1)
            self.records = [*opening, collision]
            self.write_rollout()
            with self.subTest(order=order):
                context = self.context(port, prompts=True)
                self.assertEqual([], context["prompt_choices"])
                self.assertTrue(context["prompt_scan"]["ambiguous"])
                for source in adopted:
                    with self.subTest(source=source):
                        payload = {
                            "adopt": source,
                            "prompt_fact": ref["fact_id"],
                            "expected_prompt": FIRST,
                            "expected_prompt_at": at,
                        }
                        if source == "find":
                            payload = {
                                "goal": FIRST,
                                "found_goal": {"receipt": found["receipt"], "sources": [ref]},
                            }
                        elif source == "terminal":
                            payload = terminal
                        reply = self.request(
                            port, "/api/annotate", {**payload, "expected_revision": 0}
                        )[1]
                        self.assertEqual("refused", reply["outcome"])
                self.assertFalse(annotation_file.load(self.config))
                self.message(OTHER, at + 2)
                independent = self.context(port, prompts=True)
                self.assertEqual(
                    [OTHER], [choice["text"] for choice in independent["prompt_choices"]]
                )

    def test_oversized_agent_records_leave_same_time_prompt_eligible(self) -> None:
        port = self.start_server()
        at = START + 6
        opening = self.records.copy()
        for kind in ("reasoning", "function_call_output", "custom_tool_call_output"):
            self.records = [
                *opening,
                {
                    "timestamp": _stamp(at),
                    "type": "response_item",
                    "payload": {"type": kind, "padding": "x" * (17 * 1024 * 1024)},
                },
            ]
            words = f"{OTHER} ({kind})"
            self.message(words, at)
            with self.subTest(kind=kind):
                context = self.context(port, prompts=True)
                self.assertEqual(
                    [words, FIRST], [choice["text"] for choice in context["prompt_choices"]]
                )
                self.assertFalse(context["prompt_scan"].get("ambiguous"))
                self.assertEqual(
                    "stored",
                    self.request(
                        port,
                        "/api/annotate",
                        {
                            "adopt": "latest-prompt",
                            "expected_prompt": words,
                            "expected_prompt_at": at,
                            "expected_revision": self.row()["annotation_revision"] or 0,
                        },
                    )[1]["outcome"],
                )

    def test_latest_native_prompt_survives_a_newer_oversized_agent_event(self) -> None:
        port = self.start_server()
        at = START + 6
        self.message(OTHER, at)
        self.records.append(
            {
                "timestamp": _stamp(at + 1),
                "type": "event_msg",
                "payload": {"type": "token_count", "padding": "x" * (17 * 1024 * 1024)},
            }
        )
        self.write_rollout()
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": at,
                "expected_revision": 0,
            },
        )
        self.assertEqual("stored", reply["outcome"])

    def test_a_mirror_does_not_choose_between_identical_native_words(self) -> None:
        for identifier in ("first", "second"):
            self.message(OTHER, START + 6)
            self.records[-1]["id"] = identifier
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(START + 6),
                "payload": {
                    "type": "item_completed",
                    "item": {"type": "UserMessage", "content": [{"type": "text", "text": OTHER}]},
                },
            }
        )
        self.write_rollout()
        self.assertIsNone(terminal_intent.prompt_candidate(self.row(), "latest-prompt"))

    def test_the_same_native_message_is_refused_across_its_later_mirror(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.copy(port)
        self.message(OTHER, START + 6.001)
        self.complete(START + 6.002)
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(START + 6.003),
                "payload": {
                    "type": "item_completed",
                    "item": {
                        "type": "UserMessage",
                        "id": "u1",
                        "content": [{"type": "text", "text": OTHER}],
                    },
                },
            }
        )
        self.write_rollout()
        row = self.row()
        self.assertNotIn(
            OTHER, [p["text"] for p in self.context(port, prompts=True)["prompt_choices"]]
        )
        self.assertIsNone(terminal_intent.prompt_candidate(row, "latest-prompt"))
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "latest-prompt",
                "expected_prompt": OTHER,
                "expected_prompt_at": row["prompt_at"],
                "expected_revision": row["annotation_revision"],
            },
        )
        self.assertEqual("refused", reply["outcome"])
        self.assertEqual(row["annotation_revision"], self.row()["annotation_revision"])

    def test_the_writer_refuses_a_native_prompt_removed_after_the_row_was_read(self) -> None:
        port = self.start_server()
        row = self.row()
        original = annotation_store.adopt

        def removed(*args: Any, **kwargs: Any) -> str:
            self.path.unlink()
            return original(*args, **kwargs)

        with mock.patch.object(annotation_store, "adopt", side_effect=removed):
            _, reply = self.request(
                port,
                "/api/annotate",
                {
                    "adopt": "latest-prompt",
                    "expected_prompt": FIRST,
                    "expected_prompt_at": row["prompt_at"],
                    "expected_revision": 0,
                },
            )
        self.assertEqual("refused", reply["outcome"])
        self.assertFalse(annotation_file.load(self.config))

    def test_first_prompt_remains_adoptable_after_a_cached_collection(self) -> None:
        port = self.start_server()
        row = self.row()
        _, answer = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "first-prompt",
                "expected_prompt": FIRST,
                "expected_prompt_at": row["first_prompt_at"],
                "expected_revision": 0,
            },
        )
        self.assertEqual("stored", answer["outcome"])

    def test_terminal_prompt_candidate_withholds_held_sources(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        row = self.row()
        self.assertIsNone(terminal_intent.prompt_candidate(row, "latest-prompt"))
        self.assertIsNotNone(terminal_intent.prompt_candidate(row, "first-prompt"))
        self.assertIsNone(
            terminal_intent.prompt_candidate(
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
        with mock.patch.object(codex_holds, "close_locked"):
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
                if reading_records.author_of(f) == "person"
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
        self.assertEqual(
            (503, {"ok": False}),
            self.request(port, "/api/correction/copied", {"receipt": self.copy_receipt(port)}),
        )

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
                    all(
                        codex_holds.held(windows, {"fact_id": "held", "at": START + 11 + 4 * n})
                        for n in range(cycle + 1)
                    )
                )
                self.assertEqual(
                    cycle == 32, codex_holds.held(windows, {"fact_id": "gap", "at": START + 13})
                )
                self.assertFalse(codex_holds.held(windows, {"fact_id": "gap", "at": START + 17}))

                for previous in range(cycle + 1):
                    self.assertEqual("refused", self.adopt_at(START + 11 + 4 * previous))
        self.assertEqual("stored", self.adopt_at(START + 17))

    def test_the_33rd_window_rechecks_the_departure_on_both_surfaces(self) -> None:
        self.save_goal()
        case = deepcopy(BY_NAME["a-codex-departure-reads-as-a-departure"])
        row = case["session"]
        row.update(sid=SID, annotation_at=START + 14, annotation_goal_saved_at=START + 14)
        row["annotation_assessment"].update(
            read_at=START + 200, revision_read_at=START + 14, evidence_through=START + 199
        )
        facts = case["context"]["semantic"]["facts"]
        facts[0].update(type="user_message", by="person", at=START + 13, source_session=IDENTITY)
        for cycle in range(32):
            opened = START + 10 + 4 * cycle
            self.assertTrue(codex_holds.register(self.config, SID, opened))
            self.complete(opened + 2)

        def result() -> tuple[list[str], list[str], bool]:
            case["context"]["semantic"]["facts"] = codex_holds.mark_facts(self.config, facts)
            answer = view(case)
            composed = correction.compose(
                row, case["context"]["semantic"]["facts"], floor=START + 14, lines_judged=True
            )
            return answer["departures"], answer["cited"], composed["ok"]

        self.assertEqual((["goal"], ["m1"], True), result())
        self.assertTrue(codex_holds.register(self.config, SID, START + 138))
        self.assertEqual(([], [], False), result())
        facts.append(
            {
                **facts[0],
                "type": "agent_message",
                "by": "agent",
                "fact_id": "work2",
                "at": START + 15,
            }
        )
        row["annotation_assessment"]["criteria"]["goal"]["cites"].append("work2")
        self.assertEqual((["goal"], ["work2"], True), result())

    def adopt_at(self, at: float) -> str:
        revision = self.row()["annotation_revision"]
        return annotation_store.adopt(
            self.config,
            self.state,
            self.row(),
            source=reading_records.PROMPT_CHOSEN,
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
        self.assertEqual(reading_records.AUTHOR_PERSON, reading_records.author_of(fact))
        self.assertEqual(
            frozenset({"held"}),
            codex_reading.uncitable_reader_words(
                [fact], "codex", SID, floor=START + 2, settled_through=None
            ),
        )
        self.assertEqual(
            START + 8,
            reading_records.typed_window_start(
                codex_holds.eligible_facts([fact]), "codex", SID, START + 8
            ),
        )

    def test_a_held_message_cannot_bind_an_outcome_request(self) -> None:
        fact = {
            "type": "user_message",
            "fact_id": "source",
            "at": START + 6,
            "source_session": IDENTITY,
            "summary": OTHER,
            "request_source_digest": "a" * 64,
            "request_words_digest": reading_ledger._request_digest(OTHER),
        }

        def binding(source: dict[str, Any]) -> reading_ledger.LineRequest | None:
            return reading_ledger.line_request_binding(
                codex_holds.eligible_facts([source]),
                source_id="source",
                text=OTHER,
                harness="codex",
                sid=SID,
                now=START + 8,
            )

        self.assertIsNotNone(binding(fact))
        self.assertEqual([fact], reading_ledger.listed_request_sources([fact], [fact]))
        held = {**fact, "codex_held": True}
        self.assertIsNone(binding(held))
        self.assertEqual(
            [], reading_ledger.listed_request_sources([fact], codex_holds.eligible_facts([held]))
        )

    def test_a_saved_goal_cannot_reread_a_held_prompt_as_its_source(self) -> None:
        fact = {
            "type": "user_message",
            "fact_id": "source",
            "at": START + 6,
            "source_session": IDENTITY,
            reading_records.WORDS_FIELD: OTHER,
        }
        revision = {"goal_source": "chosen-prompt", "goal_source_at": START + 6, "goal": OTHER}
        self.assertEqual(("source", OTHER), reading.adopted_prompt(revision, [fact], "codex", SID))
        self.assertIsNone(
            reading.adopted_prompt(
                revision, codex_holds.eligible_facts([{**fact, "codex_held": True}]), "codex", SID
            )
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
