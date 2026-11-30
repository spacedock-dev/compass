from __future__ import annotations

import http.client
import json
import os
import shutil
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
    codex_reading,
    correction,
    departures,
    http_api,
    project_context,
    reading,
    reading_final_call,
    reading_goal_proof,
    terminal_drift,
    transcripts,
    unasked,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import io as runtime_io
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
        self.assertIsNone(self.row()["annotation_revision"])

    def test_the_next_check_reads_held_words_as_a_persons_message(self) -> None:
        port = self.start_server()
        self.copy(port)
        self.message(OTHER, START + 6)
        context = http_api._session_context(self.app, self.row())
        fact = next(fact for fact in context["semantic"]["facts"] if fact.get("summary") == OTHER)
        self.assertTrue(fact["codex_held"])
        self.assertEqual(reading.AUTHOR_PERSON, reading.author_of(fact))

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
        (entry,) = annotation_store.load(self.config)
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
        (entry,) = annotation_store.load(self.config)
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
        (entry,) = annotation_store.load(self.config)
        revision = entry["revisions"][-1]
        now = START + 208
        independent = self.fact_at(START + 3)
        for cites, result, ids in (
            ([2], reading.RESULT_UNVERIFIABLE, ()),
            ([1, 2], reading.RESULT_DEPARTURE, (independent,)),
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
                selected = reading_final_call.scope_floor(inputs, scope=reading.SCOPE_FINAL)
                final, why = reading_final_call._resolve(
                    raw,
                    SimpleNamespace(selection=selected),  # type: ignore[arg-type]
                    inputs,
                    {"window": {"scope": reading.SCOPE_FINAL, "open_call_at": None}},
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

    def test_latest_prompt_adopts_native_time_and_identity_from_a_later_mirror(self) -> None:
        port = self.start_server()
        native_at, mirror_at = START + 6.001, START + 6.003
        words = OTHER + "\nKeep the delivery tests passing."
        self.message(words, native_at)
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(mirror_at),
                "payload": {
                    "type": "item_completed",
                    "item": {"type": "UserMessage", "content": [{"type": "text", "text": words}]},
                },
            }
        )
        self.write_rollout()
        fact_id = self.fact_at(native_at)
        row = self.row()
        self.assertEqual(mirror_at, row["prompt_at"])
        self.assertEqual(
            {"fact_id": fact_id, "at": native_at}, row["codex_prompt_sources"]["title"]
        )
        payload = {
            "adopt": "latest-prompt",
            "expected_prompt": row["title"],
            "expected_prompt_at": native_at,
            "expected_revision": 0,
        }
        self.assertEqual(
            "refused",
            self.request(port, "/api/annotate", {**payload, "expected_prompt_at": mirror_at})[1][
                "outcome"
            ],
        )
        self.assertEqual("stored", self.request(port, "/api/annotate", payload)[1]["outcome"])
        revision = annotation_store.load(self.config)[0]["revisions"][-1]
        self.assertEqual(native_at, revision["goal_source_at"])
        self.assertEqual(fact_id, revision["goal_source_fact_id"])
        native = self.native()
        self.assertEqual(
            (fact_id, " ".join(words.split())),
            reading_goal_proof.adopted_prompt(revision, native, "codex", SID),
        )
        self.assertIsNone(
            reading_goal_proof.adopted_prompt(
                revision, [{**fact, "fact_id": "other"} for fact in native], "codex", SID
            )
        )

    def test_a_mirror_cannot_borrow_a_prompt_from_another_turn(self) -> None:
        port = self.start_server()
        self.save_goal()
        self.copy(port)
        for elapsed, turn in ((6.001, "held"), (6.002, "eligible")):
            self.message(OTHER, START + elapsed)
            self.records[-1]["metadata"] = {
                "retained_source": {"id": {"turn_id": turn, "role": "user", "message_id": turn}}
            }
            if turn == "held":
                self.complete(START + 6.0015)
        self.mirror(OTHER, START + 6.003, turn="held")
        row = self.row()
        self.assertEqual(OTHER, row["title"])
        self.assertIsNone(row["codex_prompt_sources"]["title"])

    def test_a_same_time_mirror_cannot_cross_task_started(self) -> None:
        at = START + 6.001
        self.message(OTHER, at)
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(at),
                "payload": {"type": "task_started", "turn_id": "next"},
            }
        )
        self.mirror(OTHER, at)
        self.assertIsNone(self.row()["codex_prompt_sources"]["title"])

    def test_a_mirror_cannot_choose_between_two_nearby_native_messages(self) -> None:
        for elapsed in (6.001, 6.003):
            self.message(OTHER, START + elapsed)
        self.mirror(OTHER, START + 6.003)
        self.assertIsNone(self.row()["codex_prompt_sources"]["title"])

    def test_codex_writes_require_unique_native_records_and_complete_coverage(self) -> None:
        port = self.start_server()
        handler = http_api._RequestHandler.__new__(http_api._RequestHandler)
        handler.server = self.httpd
        at = START + 6
        opening = "Follow up on the delivery queue."
        for skipped in (False, True):
            with self.subTest(skipped=skipped):
                self.records = self.records[:2]
                self.message(opening, at)
                self.records[-1]["payload"]["id"] = "one"
                if skipped:
                    self.records[-1]["payload"]["content"].append(
                        {**IMAGE, "image_url": IMAGE["image_url"] + "A" * (17 * 1024 * 1024)}
                    )
                self.message(opening, at)
                self.records[-1]["payload"]["id"] = "two"
                self.write_rollout()
                source: codex_holds.NativeReference = {"fact_id": self.fact_at(at), "at": at}
                receipt = handler._found_goal_receipt(SID, opening, [source])
                for fields in (
                    {"adopt": "latest-prompt"},
                    {"adopt": "chosen-prompt", "prompt_fact": source["fact_id"]},
                    {"goal": opening, "found_goal": {"receipt": receipt, "sources": [source]}},
                ):
                    with self.subTest(source=fields.get("adopt", "find")):
                        _, reply = self.request(
                            port,
                            "/api/annotate",
                            {
                                **fields,
                                "expected_prompt": opening,
                                "expected_prompt_at": at,
                                "expected_revision": 0,
                            },
                        )
                        if reply["outcome"] != "refused":
                            annotation_store.clear(self.config, self.state, "codex", SID)
                            self.state.snapshot.clear()
                        self.assertEqual("refused", reply["outcome"])
                self.assertIsNone(
                    handler._guard_found_goal(SID, {"goal": opening, "cites": [source]})
                )

    def test_adopted_goal_recovery_refuses_rewritten_and_conflicting_native_words(self) -> None:
        port = self.start_server()
        at = START + 6.001
        opening = "Follow up on the delivery queue."
        original = opening + "\nKeep the parser."
        self.message(original, at)
        self.mirror(original, at + 0.002)
        self.assertEqual(
            "stored",
            self.request(
                port,
                "/api/annotate",
                {
                    "adopt": "latest-prompt",
                    "expected_prompt": opening,
                    "expected_prompt_at": at,
                    "expected_revision": 0,
                },
            )[1]["outcome"],
        )
        revision = annotation_store.load(self.config)[0]["revisions"][-1]
        self.assertEqual(
            (self.fact_at(at), " ".join(original.split())),
            reading_goal_proof.adopted_prompt(revision, self.native(), "codex", SID),
        )
        tail = project_context._ordinary_word_fact(self.config, self.records[2], "codex", SID)
        assert tail is not None
        self.message(opening + "\nDelete the parser.", at)
        with self.subTest(change="additional record and original words still in the context"):
            candidates = reading._goal_source_candidates(self.row(), [tail], self.native())
            self.assertIsNone(reading_goal_proof.adopted_prompt(revision, candidates, "codex", SID))
        with self.subTest(change="replacement under the same ID"):
            del self.records[2:4]
            self.write_rollout()
            self.assertEqual(revision["goal_source_fact_id"], self.fact_at(at))
            self.assertIsNone(
                reading_goal_proof.adopted_prompt(revision, self.native(), "codex", SID)
            )
        with self.subTest(change="saved before native content was recorded"):
            legacy = {k: v for k, v in revision.items() if k != "goal_source_digest"}
            self.assertIsNone(
                reading_goal_proof.adopted_prompt(legacy, self.native(), "codex", SID)
            )

    def test_long_colliding_prompts_keep_an_independent_choice_and_withdraw_the_draft(self) -> None:
        port = self.start_server()
        opening = "Follow up on the delivery queue."
        for ending in ("Ship the parser.", "Ship the tokenizer."):
            self.message(f"{opening}\n{ending}" + " detail" * 360, START + 20)
        with self.subTest(surface="picker"):
            ctx = self.context(port, prompts=True)
            self.assertEqual([FIRST], [choice["text"] for choice in ctx["prompt_choices"]])
            self.assertTrue(ctx["prompt_scan"].get("ambiguous"))
        with self.subTest(surface="terminal"):
            row = self.row()
            self.assertEqual(opening, row["title"])
            self.assertIsNone(terminal_drift.prompt_candidate(row, "latest-prompt"))
        (independent,) = ctx["prompt_choices"]
        self.assertEqual(
            "stored",
            self.request(
                port,
                "/api/annotate",
                {
                    "adopt": "chosen-prompt",
                    "prompt_fact": independent["fact_id"],
                    "expected_prompt": independent["text"],
                    "expected_prompt_at": independent["at"],
                    "expected_revision": 0,
                },
            )[1]["outcome"],
        )

    def mirror(self, words: str, at: float, *, turn: str | None = None) -> None:
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(at),
                "payload": {
                    "type": "item_completed",
                    "item": {"type": "UserMessage", "content": [{"type": "text", "text": words}]},
                    **({"turn_id": turn} if turn else {}),
                },
            }
        )
        self.write_rollout()

    def test_a_later_mirror_cannot_borrow_the_identity_of_an_older_prompt(self) -> None:
        self.message(OTHER, START + 6)
        self.records.append(
            {
                "type": "event_msg",
                "timestamp": _stamp(START + 7),
                "payload": {
                    "type": "item_completed",
                    "item": {"type": "UserMessage", "content": [{"type": "text", "text": OTHER}]},
                },
            }
        )
        self.write_rollout()
        self.assertIsNone(terminal_drift.prompt_candidate(self.row(), "latest-prompt"))

    def test_the_picker_explains_a_prompt_collision_beside_an_independent_choice(self) -> None:
        port = self.start_server()
        opening = "Follow up on the delivery queue."
        for words in ("Ship the parser.", "Ship the tokenizer."):
            self.message(f"{opening}\n{words}", START + 20)
        ctx = self.context(port, prompts=True)
        self.assertEqual([FIRST], [choice["text"] for choice in ctx["prompt_choices"]])
        self.assertTrue(ctx["prompt_scan"].get("ambiguous"))
        _, reply = self.request(
            port,
            "/api/annotate",
            {
                "adopt": "chosen-prompt",
                "prompt_fact": self.fact_at(START + 20),
                "expected_prompt": opening,
                "expected_prompt_at": START + 20,
                "expected_revision": 0,
            },
        )
        self.assertEqual("refused", reply["outcome"])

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
        malformed = {**old, "found_goal": {"receipt": "invalid", "sources": [source]}}
        self.assertIsNone(self.request(port, "/api/annotate", malformed)[1]["reason"])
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
        candidate = terminal_drift.prompt_candidate(row, "latest-prompt")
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
        self.assertIsNone(terminal_drift.prompt_candidate(self.row(), "latest-prompt"))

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
        self.assertIsNone(terminal_drift.prompt_candidate(row, "latest-prompt"))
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
        self.assertFalse(annotation_store.load(self.config))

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
        self.message(OTHER, START + 17)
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
            source=reading.PROMPT_CHOSEN,
            expected_text=OTHER,
            expected_at=at,
            now=self.now,
            expected_revision=revision,
            chosen={
                "fact_id": next(
                    (fact["fact_id"] for fact in self.native() if fact["at"] == at), "held-fixture"
                ),
                "at": at,
                "text": OTHER,
                "cut": False,
            },
            native_source_lookup=lambda: transcripts.native_codex_prompt_facts(
                self.config, self.state, str(self.path), SID
            ),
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
            codex_reading.uncitable_reader_words(
                [fact], "codex", SID, floor=START + 2, settled_through=None
            ),
        )
        self.assertEqual(
            START + 8,
            reading.typed_window_start(codex_holds.eligible_facts([fact]), "codex", SID, START + 8),
        )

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
                codex_holds.eligible_facts([source]),
                source_id="source",
                text=OTHER,
                harness="codex",
                sid=SID,
                now=START + 8,
            )

        self.assertIsNotNone(binding(fact))
        self.assertEqual([fact], reading.listed_request_sources([fact], [fact]))
        held = {**fact, "codex_held": True}
        self.assertIsNone(binding(held))
        self.assertEqual(
            [], reading.listed_request_sources([fact], codex_holds.eligible_facts([held]))
        )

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
