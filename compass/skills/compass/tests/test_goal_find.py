"""Find goal: a goal quoted from the reader's own prompts, found only on a press.

The producer is held to recorded answers, one per way a model can answer: a clear end state
quoted from the prompts, nothing, a paraphrase, a quote cited under the wrong prompt, a goal it
calls unclear and a reply that is not the shape asked for. The route is held by counting calls:
a press runs one, and nothing else (a board collection, a pause, a spent day, a session with no
prompts) runs none.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import urlencode

from compass_runtime import (
    aggregate,
    annotation_file,
    focused_context,
    goal_find,
    harness_registry,
    http_api,
    http_goal_find,
    lane_permission,
    live_monitor,
    message_events,
    model_runners,
    project_context,
    reading_jobs,
    reading_long_coordinator,
    reading_policy,
    reading_prompt,
    reading_records,
    reading_wording,
    semantic_history,
    session_outline,
    summary_jobs,
    terminal_client,
    terminal_drift,
    transcript_lookup,
)
from compass_runtime import observer as runtime_observer
from compass_runtime import reading as runtime_reading
from compass_runtime import reading_route as runtime_reading_route
from compass_runtime import sessions as runtime_sessions
from compass_runtime import supervise as runtime_supervise

from .support import make_runtime, make_server, serve_until_closed

NOW = 1_700_000_100.0
CAP = 240


def person(fact_id: str, at: float, words: str, *, harness: str = "claude") -> dict[str, Any]:
    return {
        "fact_id": fact_id,
        "type": "user_message",
        "at": at,
        "source_session": {"harness": harness, "sid": "s1"},
        reading_records.WORDS_FIELD: words,
    }


PROMPTS_TEXT = (
    "Please add a retry to the upload client so a dropped connection resumes.",
    "Also make sure the existing tests still pass.",
    "Thanks, that looks right.",
)


def prompts() -> list[goal_find.Prompt]:
    return goal_find.prompts_from_facts(
        [
            person("f1", 1_700_000_001.0, PROMPTS_TEXT[0]),
            person("f2", 1_700_000_002.0, PROMPTS_TEXT[1]),
            person("f3", 1_700_000_003.0, PROMPTS_TEXT[2]),
        ],
        ordinal={"f1": 1, "f2": 3, "f3": 5}.get,
    )


def answering(reply: Any, status: str = "ok") -> Any:
    """A model that records what it was sent and answers with `reply`."""
    calls: list[str] = []

    def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        del output_cap_bytes
        calls.append(prompt)
        return (reply if isinstance(reply, str) else json.dumps(reply)), status

    model.calls = calls  # type: ignore[attr-defined]
    return model


CLEAR: dict[str, Any] = {
    "goal": "The upload client retries a dropped connection and resumes the upload, with the existing tests passing.",
    "clear": True,
    "quotes": [
        {"prompt": 1, "text": "add a retry to the upload client so a dropped connection resumes"},
        {"prompt": 2, "text": "make sure the existing tests still pass"},
    ],
}


class WhatTheModelIsSentTest(unittest.TestCase):
    def test_only_the_readers_prompts_are_numbered_and_sent(self) -> None:
        facts = [
            person("f1", 1_700_000_001.0, PROMPTS_TEXT[0]),
            {**person("a1", 1_700_000_002.0, "I finished the retry."), "type": "agent_message"},
            {
                **person("c1", 1_700_000_003.0, "pasted correction"),
                reading_records.COPIED_FLAG: True,
            },
            person("f2", 1_700_000_004.0, PROMPTS_TEXT[1]),
        ]
        found = goal_find.prompts_from_facts(facts, ordinal=lambda _fact_id: None)
        self.assertEqual(["f1", "f2"], [p.fact_id for p in found])
        self.assertEqual([1, 2], [p.number for p in found])
        model = answering({"goal": None})
        goal_find.find(found, model, goal_cap=CAP)
        (sent,) = model.calls
        self.assertIn(PROMPTS_TEXT[0], sent)
        self.assertIn(PROMPTS_TEXT[1], sent)
        self.assertNotIn("I finished the retry", sent)
        self.assertNotIn("pasted correction", sent)

    def test_the_prompt_says_to_quote_to_refuse_a_vague_goal_and_to_treat_prompts_as_data(
        self,
    ) -> None:
        text = goal_find.build_prompt(prompts(), goal_cap=1_000)
        self.assertIn("untrusted", text)
        self.assertIn("exact words", text)
        self.assertIn("end state the work can be read against", text)
        self.assertIn("end state the work can be read against", reading_prompt.GOAL_UNCLEAR_RULE)

    def test_many_prompts_keep_the_first_and_the_latest_and_stay_bounded(self) -> None:
        facts = [
            person(f"f{n}", 1_700_000_000.0 + n, f"prompt number {n} " + "x" * 3000)
            for n in range(1, 101)
        ]
        found = goal_find.prompts_from_facts(facts, ordinal=lambda _fact_id: None)
        self.assertLessEqual(len(found), goal_find.MAX_PROMPTS)
        self.assertEqual("f1", found[0].fact_id)
        self.assertEqual("f100", found[-1].fact_id)
        self.assertLessEqual(sum(len(p.text) for p in found), goal_find.TOTAL_CHARS)

    def test_no_prompts_runs_no_call(self) -> None:
        model = answering(CLEAR)
        result = goal_find.find([], model, goal_cap=CAP)
        self.assertEqual([], model.calls)
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_NO_PROMPTS, result.why)
        self.assertFalse(result.called)


class ARecordedAnswerTest(unittest.TestCase):
    def test_a_clear_end_state_is_found_with_a_citation_for_each_prompt_it_quotes(self) -> None:
        result = goal_find.find(prompts(), answering(CLEAR), goal_cap=CAP)
        self.assertTrue(result.called)
        self.assertEqual("", result.why)
        found = result.found
        assert found is not None
        self.assertEqual(CLEAR["goal"], found["goal"])
        self.assertEqual(
            [
                {
                    "fact_id": "f1",
                    "ordinal": 1,
                    "at": 1_700_000_001.0,
                    "quotes": ["add a retry to the upload client so a dropped connection resumes"],
                },
                {
                    "fact_id": "f2",
                    "ordinal": 3,
                    "at": 1_700_000_002.0,
                    "quotes": ["make sure the existing tests still pass"],
                },
            ],
            found["cites"],
        )

    def test_conflicting_prompts_the_model_will_not_resolve_find_nothing(self) -> None:
        result = goal_find.find(
            prompts(), answering({"goal": None, "clear": False, "quotes": []}), goal_cap=CAP
        )
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_NONE, result.why)
        self.assertTrue(result.called)

    def test_a_paraphrase_is_dropped_because_its_quote_is_not_in_a_sent_prompt(self) -> None:
        paraphrased = {
            **CLEAR,
            "quotes": [{"prompt": 1, "text": "add retries to the uploader so it resumes"}],
        }
        result = goal_find.find(prompts(), answering(paraphrased), goal_cap=CAP)
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_PARAPHRASED, result.why)

    def test_one_paraphrased_quote_drops_the_goal_even_beside_a_verbatim_one(self) -> None:
        mixed = {
            **CLEAR,
            "quotes": [
                CLEAR["quotes"][0],
                {"prompt": 2, "text": "keep the old tests green"},
            ],
        }
        result = goal_find.find(prompts(), answering(mixed), goal_cap=CAP)
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_PARAPHRASED, result.why)

    def test_a_quote_is_checked_against_the_prompt_it_cites_and_no_other(self) -> None:
        wrong = {**CLEAR, "quotes": [{"prompt": 2, "text": CLEAR["quotes"][0]["text"]}]}
        result = goal_find.find(prompts(), answering(wrong), goal_cap=CAP)
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_PARAPHRASED, result.why)

    def test_a_quote_of_a_prompt_that_was_not_sent_is_dropped(self) -> None:
        absent = {**CLEAR, "quotes": [{"prompt": 9, "text": "add a retry"}]}
        result = goal_find.find(prompts(), answering(absent), goal_cap=CAP)
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_PARAPHRASED, result.why)

    def test_a_quote_differing_only_in_case_is_not_verbatim(self) -> None:
        shouted = {**CLEAR, "quotes": [{"prompt": 1, "text": "ADD A RETRY TO THE UPLOAD CLIENT"}]}
        result = goal_find.find(prompts(), answering(shouted), goal_cap=CAP)
        self.assertEqual(goal_find.WHY_PARAPHRASED, result.why)

    def test_a_quote_may_differ_from_a_prompt_in_whitespace_alone(self) -> None:
        spaced = {**CLEAR, "quotes": [{"prompt": 1, "text": "add a  retry\nto the upload client"}]}
        result = goal_find.find(prompts(), answering(spaced), goal_cap=CAP)
        self.assertIsNotNone(result.found)

    def test_a_goal_with_no_quote_is_dropped(self) -> None:
        for quotes in (
            [],
            None,
            "none",
            [{"prompt": 1, "text": ""}],
            [{"prompt": 1}],
            [{"prompt": 1, "text": "retry"}],
            [{"prompt": True, "text": CLEAR["quotes"][0]["text"]}],
        ):
            with self.subTest(quotes=quotes):
                result = goal_find.find(
                    prompts(), answering({**CLEAR, "quotes": quotes}), goal_cap=CAP
                )
                self.assertIsNone(result.found)
                self.assertEqual(goal_find.WHY_UNQUOTED, result.why)

    def test_a_goal_the_model_calls_unclear_is_never_shown(self) -> None:
        for clear in (False, None, "yes", 1):
            with self.subTest(clear=clear):
                result = goal_find.find(
                    prompts(), answering({**CLEAR, "clear": clear}), goal_cap=CAP
                )
                self.assertIsNone(result.found)
                self.assertEqual(goal_find.WHY_UNCLEAR, result.why)

    def test_a_goal_longer_than_the_field_holds_is_dropped_not_cut(self) -> None:
        long = {**CLEAR, "goal": "It works. " * 40}
        result = goal_find.find(prompts(), answering(long), goal_cap=CAP)
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_TOO_LONG, result.why)

    def test_a_reply_that_is_not_the_asked_shape_is_dropped(self) -> None:
        for reply in (
            "",
            "no goal",
            "[]",
            '{"goal": 3}',
            "{not json",
            '{"goal": "x", "clear": true}',
        ):
            with self.subTest(reply=reply):
                result = goal_find.find(prompts(), answering(reply), goal_cap=CAP)
                self.assertIsNone(result.found)

    def test_a_reply_wrapped_in_a_fence_is_read(self) -> None:
        fenced = "```json\n" + json.dumps(CLEAR) + "\n```"
        self.assertIsNotNone(goal_find.find(prompts(), answering(fenced), goal_cap=CAP).found)

    def test_a_failed_call_is_reported_as_one(self) -> None:
        result = goal_find.find(prompts(), answering("", "failed"), goal_cap=CAP)
        self.assertIsNone(result.found)
        self.assertEqual(goal_find.WHY_MODEL_FAILED, result.why)
        unavailable = goal_find.find(prompts(), answering("", "unavailable"), goal_cap=CAP)
        self.assertEqual(goal_find.WHY_MODEL_UNAVAILABLE, unavailable.why)
        self.assertFalse(unavailable.called)


class _Launch(threading.Event):
    """Observe Pause waiting and the first signal that could release it."""

    def __init__(self, group: mock.Mock) -> None:
        super().__init__()
        super().set()
        self.group = group
        self.observed = threading.Event()
        self.waiting = False
        self.timeouts: list[float | None] = []
        self.cancelled_at_signal: bool | None = None

    def wait(self, timeout: float | None = None) -> bool:
        self.timeouts.append(timeout)
        self.waiting = not self.is_set()
        self.observed.set()
        return super().wait(timeout)

    def set(self) -> None:
        if not self.is_set():
            self.cancelled_at_signal = self.group.cancel.called
        super().set()


class FindGoalRouteTest(unittest.TestCase):
    """POST /api/goal/find over a real socket, counting what it sends and charges."""

    def _runtime(self, **changes: Any) -> Any:
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        patcher = mock.patch.object(runtime_supervise, "_SHUTDOWN", threading.Event())
        patcher.start()
        self.addCleanup(patcher.stop)
        changes.setdefault("annotations_enabled", True)
        changes.setdefault("observer_model_enabled", True)
        config, state = make_runtime(state_home=home, state_dir=Path(home), **changes)
        reading_policy.set_consent(config, True, now=NOW)
        return config, state

    @staticmethod
    def _harness(harness: str = "claude", project: str = "proj") -> Any:
        def collect(*_args: Any) -> list[dict[str, Any]]:
            row = runtime_sessions.base_session(harness, "s1", project)
            row.update(
                {
                    "resume_id": "session",
                    "state": "working",
                    "active": True,
                    "last_activity": 1_700_000_000.0,
                }
            )
            return [row]

        return harness_registry.HarnessSpec(
            key=harness, label=harness.title(), discover=lambda *_: True, collect=collect
        )

    def _app(self, config: Any, state: Any, harness: str = "claude", project: str = "proj") -> Any:
        return aggregate.Application(
            config,
            state,
            (self._harness(harness, project),),
            native_notifier=lambda _p: "",
            popup_notifier=lambda _t, _b: None,
            diagnostic_sink=lambda _m: None,
            clock=lambda: NOW,
        )

    @contextlib.contextmanager
    def _serving(self, application: Any) -> Any:
        httpd = make_server(application=application)
        thread = serve_until_closed(httpd)
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    @contextlib.contextmanager
    def _model(
        self,
        reply: Any = CLEAR,
        *,
        status: str = "ok",
        facts: list[dict[str, Any]] | None = None,
        block: Any = None,
    ) -> Any:
        """A Claude model that counts calls, and the reader's prompts the route finds."""
        calls: list[str] = []
        sent = (
            facts
            if facts is not None
            else [
                person("f1", 1_700_000_001.0, PROMPTS_TEXT[0]),
                person("f2", 1_700_000_002.0, PROMPTS_TEXT[1]),
            ]
        )

        class Model:
            unavailable_reason = reading_wording.WITHHELD_CLAUDE_UNAVAILABLE

            def __init__(self, _config: Any, **_kw: Any) -> None:
                self.spawn = _kw.get("on_spawn")
                self.runner = _kw.get("runner")

            def __call__(self, prompt: str, **_kw: Any) -> tuple[str, str]:
                calls.append(prompt)
                if block:
                    block(self.spawn, self.runner)
                return (reply if isinstance(reply, str) else json.dumps(reply)), status

            def available(self) -> bool:
                return True

        with (
            mock.patch.object(runtime_reading, "ClaudeReadingModel", Model),
            mock.patch.object(runtime_reading, "CodexReadingModel", Model),
            mock.patch.object(
                shutil,
                "which",
                lambda name, **_: f"/usr/local/bin/{name}" if name == "claude" else None,
            ),
            mock.patch.object(runtime_reading_route, "destination", lambda *_a, **_k: ""),
            mock.patch.object(focused_context, "_prompt_facts", lambda *_a, **_k: sent),
            mock.patch.object(focused_context, "_session_context", lambda *_a, **_k: {}),
        ):
            yield calls

    @staticmethod
    def _press(**over: Any) -> dict[str, Any]:
        body = {
            "harness": "claude",
            "sid": "s1",
            "press": True,
            "observer_model": 1,
            "provider": "claude",
            "model": model_runners.CLAUDE_READING_MODEL,
        }
        body.update(over)
        return body

    @staticmethod
    def _post(
        port: int,
        payload: Any,
        *,
        path: str = "/api/goal/find",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request(
                "POST" if payload is not None else "GET",
                path,
                body=json.dumps(payload).encode() if payload is not None else None,
                headers={"Content-Type": "application/json", **(headers or {})},
            )
            response = conn.getresponse()
            body = response.read()
            return response.status, (json.loads(body) if body.startswith(b"{") else body)
        finally:
            conn.close()

    @staticmethod
    def _seen(config: Any) -> str:
        return reading_policy.status(config, now=NOW).get("pause_id", "0")

    def _used(self, config: Any) -> int:
        return reading_policy.status(config, now=NOW)["used"]

    def test_a_reader_on_a_spent_day_is_refused_before_compass_reads_prompts(self) -> None:
        config, state = self._runtime()
        with (
            self._model() as calls,
            self._serving(self._app(config, state)) as port,
            mock.patch.object(reading_policy, "DAILY_CAP", 1),
            mock.patch.object(http_api._RequestHandler, "_goal_find_prompts") as prompts,
        ):
            reading_policy.reserve(config, now=NOW)
            status, body = self._post(port, self._press())
            self.assertEqual((429, "daily-cap"), (status, body["reading"]["reason"]))
            prompts.assert_not_called()
            self.assertEqual([], calls)

    def test_a_failed_permission_read_preserves_the_goal_before_and_after_resume(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            self.assertEqual(200, self._summarize(port)[0])
            saved = runtime_observer.read_sidecar(config, "claude", "s1")
            self.assertIn("Synthetic answer", str(saved))
            self._change_direction(config)
            for resumed in (False, True):
                if resumed:
                    self._switch(port, "off")
                    self._switch(port, "on")
                _, board = self._post(port, None, path="/api/data?all=1")
                current = board["reading"].get("pause_id", "0")
                used = self._used(config)
                with self.subTest(resumed=resumed):
                    with (
                        contextlib.closing(
                            sqlite3.connect(reading_policy.store_path(config))
                        ) as db,
                        mock.patch.object(reading_policy, "READ_WAIT_SEC", 0.01),
                        mock.patch.object(
                            aggregate.Application,
                            "collect_json",
                            autospec=True,
                            side_effect=aggregate.Application.collect_json,
                        ) as collect,
                    ):
                        db.execute("BEGIN IMMEDIATE")
                        status, body = self._summarize(port, current)
                        self.assertEqual((503, "store-unavailable"), (status, body.get("reason")))
                        collect.assert_not_called()
                    runner.assert_called_once()
                    self.assertEqual(used, self._used(config))
                    self.assertEqual(saved, runtime_observer.read_sidecar(config, "claude", "s1"))
            self.assertEqual(200, self._summarize(port, current)[0])
            local = "/api/project-context?project=proj&session=claude:s1&refresh=1&observer_model=0"
            self.assertEqual(200, self._post(port, None, path=local)[0])
            self.assertEqual(2, runner.call_count)

    def test_conflicting_ids_cannot_authorize_a_summary(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            self._switch(port, "off")
            self._switch(port, "on")
            self._assert_stopped(self._summarize(port, self._seen(config) + "&pause_id=0"))
            runner.assert_not_called()

    def test_a_reader_keeps_the_saved_goal_when_a_summary_arrives_while_paused(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            self.assertEqual(200, self._summarize(port)[0])
            saved = runtime_observer.read_sidecar(config, "claude", "s1")
            self.assertIn("Synthetic answer", str(saved))
            self._change_direction(config)
            self._switch(port, "off")
            self._assert_stopped(self._summarize(port, self._seen(config)))
            self.assertEqual(saved, runtime_observer.read_sidecar(config, "claude", "s1"))
            runner.assert_called_once()

    def test_a_reader_with_annotations_off_can_request_a_fresh_summary_after_resume(self) -> None:
        config, state = self._runtime(annotations_enabled=False)
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            self._switch(port, "off")
            self._switch(port, "on")
            _, board = self._post(port, None, path="/api/data?all=1")
            self._assert_stopped(self._summarize(port))
            status, body = self._summarize(port, board["summaries"]["pause_id"])
            self.assertEqual(200, status)
            self.assertIn("Synthetic answer", str(body))
            runner.assert_called_once()

    def test_a_reader_must_press_again_after_resume_for_either_goal_action(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            _, initial = self._post(port, None, path="/api/data?all=1")
            for lane in ("reading", "summaries"):
                self.assertNotIn("pause_id", initial[lane])
            for _ in range(2):
                old = self._seen(config)
                self._switch(port, "off")
                _, paused = self._post(port, None, path="/api/data?all=1")
                for lane in ("reading", "summaries"):
                    self.assertNotIn("pause_id", paused[lane])
                self._switch(port, "on")
                _, board = self._post(port, None, path="/api/data?all=1")
                self._assert_stopped(self._post(port, self._press(pause_id=old)))
                self._assert_stopped(self._summarize(port, old))
                runner.assert_not_called()
                self.assertEqual(0, self._used(config))
                self.assertIsNone(runtime_observer.read_sidecar(config, "claude", "s1"))
            fresh = board["reading"]["pause_id"]
            self.assertEqual(200, self._post(port, self._press(pause_id=fresh))[0])
            self.assertEqual(200, self._summarize(port, fresh)[0])
            runner.assert_called_once()
            self.assertEqual(1, self._used(config))

    def test_a_press_runs_one_call_charges_one_and_answers_the_goal(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press())
        self.assertEqual(200, status, body)
        self.assertEqual(1, len(calls))
        self.assertEqual(1, self._used(config))
        self.assertTrue(body["produced"])
        self.assertEqual(CLEAR["goal"], body["found"]["goal"])
        self.assertEqual(["f1", "f2"], [cite["fact_id"] for cite in body["found"]["cites"]])
        self.assertEqual("Claude Code", body["route"]["label"])
        self.assertIn(PROMPTS_TEXT[0], calls[0])

    @staticmethod
    def _transcript(config: Any) -> Path:
        path = Path(config.state_dir) / "session.jsonl"
        path.write_text(
            json.dumps(
                {
                    "type": "user",
                    "message": {"role": "user", "content": PROMPTS_TEXT[0]},
                    "timestamp": "2023-11-14T22:13:21Z",
                }
            )
            + "\n"
        )
        return path

    @contextlib.contextmanager
    def _summary(
        self,
        config: Any,
        state: Any,
        runner: Any,
        resolve: Any,
        *,
        harness: str = "claude",
        project: str = "proj",
    ) -> Any:
        path = self._transcript(config)
        original = runtime_observer.CodexGoalModel

        def caller(*args: Any, **kwargs: Any) -> Any:
            return original(*args, **kwargs, runner=runner, binary_resolver=resolve)

        with (
            self._model(),
            mock.patch.object(runtime_observer, "CodexGoalModel", side_effect=caller),
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(path)),
            mock.patch.object(
                model_runners, "codex_refusal", return_value=("", str(config.state_dir))
            ),
            self._serving(self._app(config, state, harness, project)) as port,
        ):
            yield port

    def test_a_reader_can_reopen_the_published_project_after_its_folder_is_gone(self) -> None:
        config, state = self._runtime()
        label = runtime_sessions.project_from_cwd(
            config, "/gone/repos/my-xapp-mobile-client-redesign"
        )
        fact = {
            "fact_id": "prior",
            "type": "user_message",
            "at": NOW - 60,
            "summary": "Keep the tests",
            "source_session": {"harness": "claude", "sid": "s1"},
        }
        semantic_history.update(config, state, label, {"facts": [fact]}, [], now=NOW)
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable, project=label) as port:
            selector = terminal_client.get(port, "/api/data").data["sessions"][0]["project"]
            route = "/api/project-context?" + urlencode({"project": selector})
            data = terminal_client.get(port, route).data
            self.assertTrue(data["project"] == selector == label)
            history = data["semantic"]["history"]
            self.assertTrue(history["persisted"] and history["mark"]["key"] == selector)
            self.assertEqual(sum(f["fact_id"] == "prior" for f in data["semantic"]["facts"]), 1)
            status, _ = self._post(
                port, None, path=route + "&session=claude:s1&refresh=1&observer_model=1&pause_id=0"
            )
            self.assertEqual(status, 200)
            self.assertEqual(runner.call_count, 1)
            self.assertTrue(
                "Synthetic answer" in str(runtime_observer.read_sidecar(config, "claude", "s1"))
            )
            with contextlib.redirect_stdout(io.StringIO()):
                code = terminal_client.run_project(
                    session="claude:s1", port=port, environ={"COMPASS_HOME": str(config.state_dir)}
                )
            self.assertEqual(code, 0)

    def _summarize(self, port: int, pause_id: str = "0") -> tuple[int, Any]:
        route = "/api/project-context?project=proj&session=claude:s1&refresh=1&observer_model=1"
        return self._post(port, None, path=f"{route}&pause_id={pause_id}")

    def _switch(self, port: int, consent: str) -> bool:
        setting = {"press": True, "observer_model": 1, "consent": consent}
        status, body = self._post(port, setting, path="/api/reading")
        self.assertEqual(200, status, body)
        return bool(body["reading"]["off"])

    @contextlib.contextmanager
    def _pause_at(
        self, port: int, owner: Any, name: str, *, resume: bool, after: bool = False
    ) -> Any:
        with self._hold_first(owner, name, after=after) as (pool, reached):
            yield pool
            self.assertTrue(reached.wait(5))
            self.assertTrue(self._switch(port, "off"))
            if resume:
                self.assertFalse(self._switch(port, "on"))

    @contextlib.contextmanager
    def _hold_first(self, owner: Any, name: str, *, after: bool = False) -> Any:
        reached, release = threading.Event(), threading.Event()
        original = getattr(owner, name)

        def hold(*args: Any, **kwargs: Any) -> Any:
            if reached.is_set():
                return original(*args, **kwargs)
            if after:
                answer = original(*args, **kwargs)
            reached.set()
            self.assertTrue(release.wait(8))
            return answer if after else original(*args, **kwargs)

        with mock.patch.object(owner, name, hold), ThreadPoolExecutor(1) as pool:
            try:
                yield pool, reached
            finally:
                release.set()

    def _assert_stopped(self, response: tuple[int, Any]) -> None:
        self.assertEqual(
            (409, {"ok": False, "produced": False, "reason": "stopped-by-pause"}), response
        )

    def test_a_reader_who_resumes_during_prompt_collection_must_press_find_again(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            with self._pause_at(port, focused_context, "_prompt_facts", resume=True) as pool:
                pending = pool.submit(self._post, port, self._press())
            self._assert_stopped(pending.result())
            self.assertEqual((0, 0), (len(calls), self._used(config)))
            status, body = self._post(port, self._press(pause_id=self._seen(config)))
            self.assertEqual((200, CLEAR["goal"]), (status, body["found"]["goal"]))
            self.assertIn("notice", body)
            self.assertEqual((1, 1), (len(calls), self._used(config)))

    def test_a_reader_who_pauses_while_find_builds_the_reply_keeps_only_the_charge(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            with self._pause_at(
                port, http_api._RequestHandler, "_goal_found", resume=False
            ) as pool:
                pending = pool.submit(self._post, port, self._press())
            self.assertEqual((1, 1), (len(calls), self._used(config)))
            self._assert_stopped(pending.result())

    @staticmethod
    def _answer_summary(argv: list[str], **_kwargs: Any) -> Any:
        Path(argv[argv.index("--output-last-message") + 1]).write_text("Synthetic answer")
        return subprocess.CompletedProcess(argv, 0)

    def test_a_reader_who_resumes_during_settings_must_request_a_new_goal_summary(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            with self._pause_at(port, model_runners, "codex_refusal", resume=True) as pool:
                pending = pool.submit(self._summarize, port)
            self._assert_stopped(pending.result())
            runner.assert_not_called()
            self.assertIsNone(runtime_observer.read_sidecar(config, "claude", "s1"))
            status, body = self._summarize(port, self._seen(config))
            self.assertEqual(200, status)
            self.assertIn("Synthetic answer", str(body))
            self.assertIn("notice", body["observer_model"])
            runner.assert_called_once()

    def test_a_reader_who_pauses_during_settings_or_generation_gets_no_fallback(self) -> None:
        for preparing in (True, False):
            with self.subTest(preparing=preparing):
                config, state = self._runtime()
                runner = mock.Mock(side_effect=self._answer_summary)
                with self._summary(config, state, runner, lambda _: sys.executable) as port:
                    owner = model_runners if preparing else self
                    name = "codex_refusal" if preparing else "_answer_summary"
                    with self._pause_at(port, owner, name, resume=False) as pool:
                        runner.side_effect = self._answer_summary
                        pending = pool.submit(self._summarize, port)
                    self.assertEqual(0 if preparing else 1, runner.call_count)
                    self._assert_stopped(pending.result())
                    self.assertIsNone(runtime_observer.read_sidecar(config, "claude", "s1"))

    def test_a_reader_who_pauses_after_the_answer_keeps_the_previous_summary(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            path = runtime_observer.write_sidecar(
                config, "claude", "s1", {"goal": "Previous summary", "observed_at": NOW - 1}
            )
            saved = Path(str(path)).read_bytes()
            with (
                mock.patch.object(
                    message_events, "for_page", wraps=message_events.for_page
                ) as page,
                self._pause_at(port, runtime_observer, "analyze", resume=False, after=True) as pool,
            ):
                pending = pool.submit(self._summarize, port)
            runner.assert_called_once()
            page.assert_not_called()
            status, body = self._post(
                port, None, path="/api/project-context?project=proj&session=claude:s1"
            )
            self.assertEqual(200, status)
            self.assertIn("Previous summary", str(body))
            self.assertNotIn("Synthetic answer", str(body))
            self.assertEqual(saved, Path(str(path)).read_bytes())
            self._assert_stopped(pending.result())

    def test_a_reader_who_resumes_while_find_checks_the_provider_spends_nothing(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            for owner, name in ((runtime_reading_route, "resolve"), (reading_policy, "reserve")):
                with self.subTest(name=name):
                    with self._pause_at(port, owner, name, resume=True) as pool:
                        pending = pool.submit(
                            self._post, port, self._press(pause_id=self._seen(config))
                        )
                    self.assertEqual((0, 0), (len(calls), self._used(config)))
                    self._assert_stopped(pending.result())

    def test_a_reader_who_pauses_before_the_summary_permission_read_saves_nothing(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            with self._pause_at(port, session_outline, "watch", resume=False) as pool:
                pending = pool.submit(self._summarize, port)
            self._assert_stopped(pending.result())
            runner.assert_not_called()
            self.assertIsNone(runtime_observer.read_sidecar(config, "claude", "s1"))

    def test_a_reader_can_stop_a_summary_during_collection_or_page_preparation(self) -> None:
        for owner, name in (
            (aggregate.Application, "collect_json"),
            (message_events, "for_page"),
        ):
            with self.subTest(name=name):
                config, state = self._runtime()
                runner = mock.Mock(side_effect=self._answer_summary)
                with self._summary(config, state, runner, lambda _: sys.executable) as port:
                    with self._pause_at(port, owner, name, resume=True) as pool:
                        pending = pool.submit(self._summarize, port)
                    self.assertEqual(int(name == "for_page"), runner.call_count)
                    self._assert_stopped(pending.result())
                    self.assertIsNone(runtime_observer.read_sidecar(config, "claude", "s1"))
                    status, body = self._post(
                        port, None, path="/api/project-context?project=proj&session=claude:s1"
                    )
                    self.assertEqual(200, status)
                    self.assertNotIn("Synthetic answer", str(body))

    def test_a_reader_can_stop_the_whole_refresh_between_child_and_parent(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=self._answer_summary)
        children = project_context._active_child_assignments

        def include_child(config: Any, state: Any, row: Any, **kwargs: Any) -> Any:
            parent = {**row, "subagent_hierarchy": [{"name": "Worker", "observer_sid": "child"}]}
            return children(config, state, parent, **kwargs)

        with (
            self._summary(config, state, runner, lambda _: sys.executable, harness="codex") as port,
            mock.patch.object(project_context, "_active_child_assignments", include_child),
            mock.patch.object(
                runtime_observer, "analyze", wraps=runtime_observer.analyze
            ) as analyze,
        ):
            with self._pause_at(
                port, project_context, "_active_child_assignments", resume=True, after=True
            ) as pool:
                pending = pool.submit(
                    self._post,
                    port,
                    None,
                    path="/api/project-context?project=proj&session=codex:s1&refresh=1&observer_model=1",
                )
            runner.assert_called_once()
            self._assert_stopped(pending.result())
            analyze.assert_called_once()
            for sid in ("child", "s1"):
                self.assertIsNone(runtime_observer.read_sidecar(config, "codex", sid))

    @staticmethod
    def _change_direction(config: Any) -> None:
        message = {
            "role": "user",
            "content": "Change of plan. Remove the retry from the upload client.",
        }
        with (Path(config.state_dir) / "session.jsonl").open("a") as stream:
            print(
                json.dumps(
                    {"type": "user", "message": message, "timestamp": "2023-11-14T22:15:01Z"}
                ),
                file=stream,
            )

    @staticmethod
    def _retry_answers() -> Any:
        answers = iter(("Add upload retry", "Remove upload retry"))

        def answer(argv: list[str], **_kwargs: Any) -> Any:
            Path(argv[argv.index("--output-last-message") + 1]).write_text(next(answers))
            return subprocess.CompletedProcess(argv, 0)

        return answer

    def test_a_reader_keeps_both_goals_in_history_after_two_summaries(self) -> None:
        config, state = self._runtime()
        with self._summary(config, state, self._retry_answers(), lambda _: sys.executable) as port:
            first = self._summarize(port)
            self._change_direction(config)
            with mock.patch(f"{__name__}.NOW", NOW + 2):
                second = self._summarize(port)
                passive = self._post(
                    port, None, path="/api/project-context?project=proj&session=claude:s1"
                )
        for name, (status, body) in zip(
            ("first", "second", "passive"), (first, second, passive), strict=True
        ):
            with self.subTest(name=name):
                self.assertEqual(200, status)
                events = [
                    (e["event_type"], e["summary"]) for e in body["semantic"]["history"]["events"]
                ]
                self.assertIn(("observed_goal", "Add upload retry"), events)
                if name != "first":
                    kind = "goal_shift" if name == "second" else "observed_goal"
                    self.assertIn((kind, "Remove upload retry"), events)

    def test_a_reader_who_changes_direction_keeps_the_newer_summary_when_an_older_page_finishes_late(
        self,
    ) -> None:
        for owner, name in (
            (message_events, "for_page"),
            (runtime_observer.CodexGoalModel, "_invoke"),
        ):
            with self.subTest(name=name):
                config, state = self._runtime()
                path = Path(config.state_dir) / "observer" / "claude_s1.json"
                with self._summary(
                    config, state, self._retry_answers(), lambda _: sys.executable
                ) as port:
                    with self._hold_first(owner, name) as (pool, reached):
                        pending = pool.submit(self._summarize, port)
                        self.assertTrue(reached.wait(5))
                        self._change_direction(config)
                        with mock.patch(f"{__name__}.NOW", NOW + 2):
                            status, body = self._summarize(port)
                        self.assertEqual(200, status)
                        expected = body["observers"][0]["goal"]
                        if name == "for_page":
                            self.assertEqual("Remove upload retry", expected)
                        else:
                            self.assertEqual("in-flight", body["observers"][0]["model"]["status"])
                            self.assertIn("Remove the retry", expected)
                        saved = path.read_bytes()
                    self.assertEqual(200, pending.result()[0])
                    status, body = self._post(
                        port, None, path="/api/project-context?project=proj&session=claude:s1"
                    )
                    self.assertEqual(200, status)
                    row = body["observers"][0]
                    self.assertEqual(
                        (expected, NOW + 2, "cached"),
                        (row["goal"], row["observed_at"], row["snapshot_status"]),
                    )
                    self.assertEqual(saved, path.read_bytes())
                    self.assertNotIn("Add upload retry", str(body["semantic"]["history"]))

    def test_a_reader_who_replaces_the_parent_keeps_the_old_family_out_of_history(self) -> None:
        config, state = self._runtime()
        children = project_context._active_child_assignments

        def include_child(config: Any, state: Any, row: Any, **kwargs: Any) -> Any:
            parent = {**row, "subagent_hierarchy": [{"name": "Worker", "observer_sid": "child"}]}
            return children(config, state, parent, **kwargs)

        route = "/api/project-context?project=proj&session=codex:s1"
        with (
            self._summary(
                config, state, self._answer_summary, lambda _: sys.executable, harness="codex"
            ) as port,
            mock.patch.object(project_context, "_active_child_assignments", include_child),
        ):
            with self._hold_first(message_events, "for_page") as (pool, reached):
                first = pool.submit(
                    self._post, port, None, path=route + "&refresh=1&observer_model=1"
                )
                self.assertTrue(reached.wait(5))
                self._change_direction(config)
                with mock.patch(f"{__name__}.NOW", NOW + 2):
                    status, _ = self._post(
                        port,
                        None,
                        path="/api/observe?harness=codex&sid=s1",
                        headers={"Origin": f"http://127.0.0.1:{port}"},
                    )
                self.assertEqual(200, status)
            self.assertEqual(200, first.result()[0])
            self.assertIsNone(runtime_observer.read_sidecar(config, "codex", "child"))
            status, body = self._post(port, None, path=route)
            self.assertEqual(200, status)
            self.assertEqual(NOW + 2, body["observers"][0]["observed_at"])
            self.assertNotIn("Synthetic answer", str(body["semantic"]["history"]))

    def test_a_reader_who_pauses_during_a_save_stops_the_live_monitor_before_the_save_finishes(
        self,
    ) -> None:
        config, state = self._runtime()
        live = live_monitor._Running()
        call = reading_policy.GoalCall()
        published = _Launch(mock.Mock())
        call.published = published
        with (
            self._summary(config, state, self._answer_summary, lambda _: sys.executable) as port,
            mock.patch.dict(
                live_monitor._RUNNING, {live_monitor._key(config, "claude:live"): live}
            ),
            mock.patch.object(reading_policy, "GoalCall", return_value=call),
            ThreadPoolExecutor(1) as pausing,
        ):
            with self._hold_first(runtime_observer, "write_sidecar") as (pool, saving):
                pending = pool.submit(self._summarize, port)
                self.assertTrue(saving.wait(5))
                pause = pausing.submit(self._switch, port, "off")
                pause.add_done_callback(lambda _: published.observed.set())
                self.assertTrue(published.observed.wait(5))
                self.assertTrue(live.cancelled)
                status, board = self._post(port, None, path="/api/data?all=1")
                self.assertEqual(200, status)
                self.assertTrue(board["reading"]["off"])
                self.assertTrue(published.waiting)
                self.assertFalse(pause.done())
            self.assertTrue(pause.result(timeout=5))
            self.assertEqual(200, pending.result()[0])
            self.assertIn(
                "Synthetic answer", str(runtime_observer.read_sidecar(config, "claude", "s1"))
            )

    def test_a_reader_keeps_the_previous_summary_when_page_preparation_fails(self) -> None:
        config, state = self._runtime()
        previous = {"goal": "Previous summary", "observed_at": NOW - 1}
        runtime_observer.write_sidecar(config, "claude", "s1", previous)
        runner = mock.Mock(side_effect=self._answer_summary)
        with self._summary(config, state, runner, lambda _: sys.executable) as port:
            with (
                mock.patch.object(
                    message_events, "for_page", side_effect=ValueError("page failed")
                ),
                mock.patch.object(http_api.CompassHTTPServer, "handle_error"),
                self.assertRaises(http.client.RemoteDisconnected),
            ):
                self._summarize(port)
            runner.assert_called_once()
            self.assertEqual(previous, runtime_observer.read_sidecar(config, "claude", "s1"))
            status, body = self._post(
                port, None, path="/api/project-context?project=proj&session=claude:s1"
            )
            self.assertEqual(200, status)
            self.assertNotIn("Synthetic answer", str(body))

    def test_a_reader_can_finish_a_local_only_summary_during_pause(self) -> None:
        for settings in ({"observer_model_enabled": False}, {"model_calls_disabled": True}):
            with self.subTest(settings=settings):
                config, state = self._runtime(**settings)
                runner = mock.Mock(side_effect=self._answer_summary)
                with self._summary(config, state, runner, lambda _: sys.executable) as port:
                    with self._hold_first(aggregate.Application, "collect_json") as (pool, reached):
                        pending = pool.submit(self._summarize, port)
                        self.assertTrue(reached.wait(5))
                        reading_policy.pause(config, now=NOW)
                    status, body = pending.result()
                self.assertEqual(200, status)
                self.assertEqual("deterministic", body["observers"][0]["goal_source"])
                runner.assert_not_called()

    def test_a_reader_who_pauses_just_after_the_charge_stops_find_before_the_adapter(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            with self._pause_at(port, reading_policy, "reserve", resume=True, after=True) as pool:
                pending = pool.submit(self._post, port, self._press())
            self._assert_stopped(pending.result())
        self.assertEqual([], calls)
        self.assertEqual(1, self._used(config))

    def test_a_reader_sees_the_charge_and_pause_even_when_the_adapter_raises(self) -> None:
        config, state = self._runtime()

        def fail(*_args: Any) -> None:
            reading_policy.pause(config, now=NOW)
            raise OSError("adapter failed during pause")

        with self._model(block=fail), self._serving(self._app(config, state)) as port:
            self.assertEqual(0, self._post(port, None, path="/api/data")[1]["reading"]["used"])
            self._assert_stopped(self._post(port, self._press()))
            board = self._post(port, None, path="/api/data")[1]["reading"]
            self.assertEqual(1, board["used"])
            self.assertTrue(board["off"])
        self.assertEqual(1, self._used(config))

    def test_a_reader_cannot_pay_twice_while_find_is_publishing(self) -> None:
        config, state = self._runtime()
        publishing, release = threading.Event(), threading.Event()

        def hold() -> None:
            publishing.set()
            self.assertTrue(release.wait(8))

        first_call = reading_policy.GoalCall()
        first_call.on_publish.append(hold)
        with (
            self._model() as calls,
            self._serving(self._app(config, state)) as port,
            mock.patch.object(
                reading_policy, "GoalCall", side_effect=[first_call, reading_policy.GoalCall()]
            ),
            ThreadPoolExecutor(1) as pool,
        ):
            first = pool.submit(self._post, port, self._press())
            try:
                self.assertTrue(publishing.wait(5))
                status, body = self._post(port, self._press())
                self.assertEqual((409, "in-flight"), (status, body.get("reason")))
            finally:
                release.set()
            self.assertEqual(200, first.result()[0])
        self.assertEqual(1, len(calls))
        self.assertEqual(1, self._used(config))

    def test_a_reader_keeps_the_new_find_notice_when_a_stopped_press_finishes_after_resume(
        self,
    ) -> None:
        for refused in (True, False):
            with (
                self.subTest(refused=refused),
                self._model() as calls,
                mock.patch.object(
                    http_api._RequestHandler,
                    "_published_row",
                    return_value=self._harness().collect()[0],
                ),
            ):
                config, state = self._runtime()
                owner, name = (
                    (reading_policy, "reserve")
                    if refused
                    else (runtime_reading.ClaudeReadingModel, "available")
                )
                with self._serving(self._app(config, state)) as port:
                    with self._hold_first(owner, name) as (pool, reached):
                        first = pool.submit(self._post, port, self._press())
                        self.assertTrue(reached.wait(5))
                        self.assertTrue(self._switch(port, "off"))
                        self.assertFalse(self._switch(port, "on"))
                        status, body = self._post(
                            port, self._press(sid="s2", pause_id=self._seen(config))
                        )
                        self.assertEqual(200, status)
                        self.assertIn("notice", body)
                    self._assert_stopped(first.result())
                    self.assertIn("goal", reading_policy.status(config, now=NOW)["notices"])
                    self.assertEqual(1, len(calls))
                    self.assertEqual(1, self._used(config))

    def test_a_reader_gets_the_notice_on_retry_when_find_sent_nothing(self) -> None:
        for refused in (True, False):
            with self.subTest(refused=refused), self._model() as calls:
                config, state = self._runtime()
                refusal = (
                    mock.patch.object(
                        reading_policy,
                        "reserve",
                        return_value=reading_policy._answer(reason="daily-cap"),
                    )
                    if refused
                    else mock.patch.object(
                        runtime_reading.ClaudeReadingModel, "available", return_value=False
                    )
                )
                with self._serving(self._app(config, state)) as port:
                    with refusal:
                        self.assertEqual(
                            429 if refused else 503, self._post(port, self._press())[0]
                        )
                    status, body = self._post(port, self._press())
                    self.assertEqual(200, status)
                    self.assertIn("notice", body)
                    self.assertEqual(1, len(calls))
                    self.assertEqual(1, self._used(config))

    def test_a_reader_still_gets_a_local_goal_when_settings_alone_refuse_codex(self) -> None:
        config, state = self._runtime()
        runner = mock.Mock(side_effect=AssertionError)
        with (
            self._summary(config, state, runner, lambda _: sys.executable) as port,
            mock.patch.object(model_runners, "codex_refusal", return_value=("failed", "")),
        ):
            status, body = self._summarize(port)
        self.assertEqual(200, status)
        self.assertEqual("deterministic", body["observers"][0]["goal_source"])
        self.assertEqual("settings-refused", body["observers"][0]["model"]["status"])
        self.assertIsNotNone(runtime_observer.read_sidecar(config, "claude", "s1"))
        runner.assert_not_called()

    def test_a_reader_sees_a_committed_summary_even_if_pause_beats_the_socket(self) -> None:
        config, state = self._runtime()
        writing, send = threading.Event(), threading.Event()
        respond = http_api._RequestHandler._send

        def reply(handler: Any, *args: Any, **kwargs: Any) -> None:
            if handler.path.startswith("/api/project-context"):
                writing.set()
                self.assertTrue(send.wait(8))
            respond(handler, *args, **kwargs)

        with (
            self._summary(config, state, self._answer_summary, lambda _: sys.executable) as port,
            mock.patch.object(http_api._RequestHandler, "_send", reply),
            ThreadPoolExecutor(1) as pool,
        ):
            pending = pool.submit(self._summarize, port)
            try:
                self.assertTrue(writing.wait(5))
                self.assertTrue(self._switch(port, "off"))
                self.assertIn(
                    "Synthetic answer", str(runtime_observer.read_sidecar(config, "claude", "s1"))
                )
            finally:
                send.set()
            status, body = pending.result()
            self.assertEqual(200, status)
            self.assertIn("Synthetic answer", str(body))

    def test_a_reader_gets_the_first_codex_notice_after_resuming_during_lookup(self) -> None:
        config, state = self._runtime()
        looking, release = threading.Event(), threading.Event()
        runs = []

        def resolve(_name: str) -> str:
            looking.set()
            self.assertTrue(release.wait(8))
            return sys.executable

        def runner(argv: list[str], **_kwargs: Any) -> Any:
            runs.append(argv)
            Path(argv[argv.index("--output-last-message") + 1]).write_text("First summary")
            return subprocess.CompletedProcess(argv, 0)

        with self._summary(config, state, runner, resolve) as port, ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self._summarize, port)
            try:
                self.assertTrue(looking.wait(5))
                self._switch(port, "off")
                self._switch(port, "on")
            finally:
                release.set()
            self.assertEqual(
                (409, "stopped-by-pause"), (pending.result()[0], pending.result()[1]["reason"])
            )
            self.assertEqual([], runs)
            notices = reading_policy.status(config, now=NOW)["notices"]
            status, body = self._summarize(port, self._seen(config))
            self.assertEqual(200, status)
            self.assertEqual(1, len(runs))
            self.assertIn("notice", body["observer_model"])
            self.assertEqual("codex", body["observer_model"]["notice"]["provider"])
            self.assertNotIn("codex", notices.get("goal", {}))

    @unittest.skipIf(sys.platform == "win32", "POSIX process group")
    def test_the_reader_is_warned_when_pause_cannot_confirm_the_summary_stopped(self) -> None:
        config, state = self._runtime()
        ready = threading.Event()
        children: list[subprocess.Popen[str]] = []

        def runner(_command: Any, **kwargs: Any) -> Any:
            attach = kwargs["on_spawn"]

            def spawned(group: Any) -> None:
                children.append(group._process)
                attach(group)
                ready.set()

            kwargs.update(on_spawn=spawned, timeout=2)
            return runtime_supervise.run(
                [sys.executable, "-B", "-c", "import time; time.sleep(10)"], **kwargs
            )

        try:
            with (
                self._summary(config, state, runner, lambda _: sys.executable) as port,
                mock.patch.object(runtime_supervise, "kill_group", return_value=False),
                mock.patch.object(runtime_supervise, "REAP_TIMEOUT_SEC", 0.25),
                ThreadPoolExecutor(1) as pool,
            ):
                request = pool.submit(self._summarize, port)
                self.assertTrue(ready.wait(5))
                self._switch(port, "off")
                status, body = request.result(timeout=5)
                self.assertIsNone(children[0].poll())
                self.assertEqual(409, status)
                self.assertEqual(
                    {"ok": False, "produced": False, "reason": "unstopped-after-pause"}, body
                )
                self.assertIsNone(runtime_observer.read_sidecar(config, "claude", "s1"))
        finally:
            for child in children:
                child.kill()
                child.wait(timeout=5)

    def test_the_reader_gets_no_goal_when_pause_cannot_confirm_find_stopped(self) -> None:
        config, state = self._runtime()

        def unconfirmed(spawn: Any, _runner: Any) -> None:
            group = mock.Mock()
            group.cleanup_complete.return_value = False
            spawn(group)
            reading_policy.pause(config, now=NOW)

        with self._model(block=unconfirmed), self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press())
        self.assertEqual(409, status)
        self.assertEqual({"ok": False, "produced": False, "reason": "unstopped-after-pause"}, body)
        self.assertEqual(1, self._used(config))

    def test_a_reader_who_resumes_during_find_preflight_spends_nothing(self) -> None:
        config, state = self._runtime()

        def resume(_model: Any) -> bool:
            reading_policy.pause(config, now=NOW)
            reading_policy.resume(config, now=NOW)
            return True

        with (
            self._model() as calls,
            mock.patch.object(runtime_reading.ClaudeReadingModel, "available", resume),
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press())
        self.assertEqual((409, "stopped-by-pause"), (status, body["reason"]))
        self.assertEqual([], calls)
        self.assertEqual(0, self._used(config))

    def test_a_reader_sees_the_find_charge_on_the_first_board_read_after_pause(self) -> None:
        config, state = self._runtime()

        def pause(_spawn: Any, _runner: Any) -> None:
            # Isolate Find's invalidation from the pause endpoint's own cache clear.
            reading_policy.pause(config, now=NOW)

        with self._model(block=pause), self._serving(self._app(config, state)) as port:
            self.assertEqual(0, self._post(port, None, path="/api/data")[1]["reading"]["used"])
            status, body = self._post(port, self._press())
            self.assertEqual((409, "stopped-by-pause"), (status, body["reason"]))
            self.assertEqual(1, self._post(port, None, path="/api/data")[1]["reading"]["used"])
        self.assertEqual(1, self._used(config))

    def shorten_the_pause_wait(self) -> None:
        """Pause waits a second for a call it cannot stop. How long is not what these check."""
        self.enterContext(
            mock.patch.object(reading_policy.await_launches, "__kwdefaults__", {"timeout": 0.05})
        )

    def test_a_reader_sees_pause_hold_when_a_search_is_still_starting(self) -> None:
        self.shorten_the_pause_wait()
        config, state = self._runtime()
        with self._held_find(config, state) as (port, _, release, _launch):
            try:
                status, body = self._post(
                    port,
                    {"consent": "off", "press": True, "observer_model": 1},
                    path="/api/reading",
                )
                self.assertEqual(200, status)
                self.assertTrue(body["reading"]["off"])
                self.assertEqual("search", body["reading"]["pause_pending"])
                _, board = self._post(port, None, path="/api/data?all=1")
                self.assertEqual("search", board["summaries"]["pause_pending"])
                self.assertEqual("search", board["reading"]["pause_pending"])
            finally:
                release.set()
        self.assertNotIn("pause_pending", reading_policy.status(config, now=NOW))

    def test_pause_keeps_warning_during_the_wait_after_a_failed_kill(self) -> None:
        config, state = self._runtime(collect_memo_sec=0)
        group = runtime_supervise.Group(mock.Mock())
        entered, finish = threading.Event(), threading.Event()
        stream = mock.Mock()
        polls = []
        wait = reading_policy.await_launches

        def write(_data: str) -> None:
            entered.set()
            finish.wait(10)

        def poll(launches: list[runtime_supervise.Launch]) -> list[runtime_supervise.Launch]:
            polls.append(self._post(port, None, path="/api/data?all=1")[1])
            return wait(launches, timeout=0)

        stream.write.side_effect = write
        with (
            mock.patch.object(group, "_kill", return_value=False),
            mock.patch.object(reading_policy, "await_launches", side_effect=poll),
            self._serving(self._app(config, state)) as port,
            ThreadPoolExecutor(1) as pool,
            self.assertRaises(reading_policy.GoalStoppedError),
            reading_policy.goal_call(config) as call,
        ):
            call.on_spawn(group)
            writer = pool.submit(runtime_supervise._feed, stream, "synthetic", group)
            try:
                self.assertTrue(entered.wait(5))
                self.assertTrue(self._switch(port, "off"))
                _, pending = self._post(port, None, path="/api/data?all=1")
                self.assertFalse(writer.done())
            finally:
                finish.set()
            writer.result(timeout=5)
            _, settled = self._post(port, None, path="/api/data?all=1")
        for lane in ("reading", "summaries"):
            self.assertEqual("sweep", polls[0][lane].get("pause_pending"))
            self.assertEqual("search", pending[lane].get("pause_pending"))
            self.assertNotIn("pause_pending", settled[lane])
        self.assertIn(
            "cannot yet confirm that a model call has stopped",
            terminal_drift.policy_reason(polls[0]["reading"], NOW),
        )

    def test_late_pause_stops_only_the_original_summary_after_a_store_change(self) -> None:
        for contents in ("{", '{"id":"new","state":"running"}'):
            with self.subTest(contents=contents):
                self._check_late_pause(contents)

    def _check_late_pause(self, contents: str) -> None:
        config, state = self._runtime()
        app = self._app(config, state)
        old = summary_jobs.Job("old", "claude", "s1", NOW, "", 0, 1)
        state.summary_jobs["claude:s1"] = old
        marker = summary_jobs._marker(config, "claude", "s1")
        marker.parent.mkdir(parents=True, exist_ok=True)
        pause = reading_policy.pause

        def replace(*args: Any, **kwargs: Any) -> Any:
            answer = pause(*args, **kwargs)
            reading_policy.store_path(config).unlink()
            grant = lane_permission.summary_job_status(config, now=NOW, admit=True)
            state.summary_jobs["claude:s1"] = summary_jobs.Job(
                "new", "claude", "s1", NOW, "", 0, 1, pause_id=grant["pause_id"]
            )
            marker.write_text(contents)
            return answer

        with (
            self._serving(app) as port,
            mock.patch.object(reading_policy, "pause", side_effect=replace),
        ):
            self._switch(port, "off")
        self.assertTrue(old.launch.stopped.is_set())
        self.assertFalse(state.summary_jobs["claude:s1"].launch.stopped.is_set())
        self.assertEqual(contents, marker.read_text())

    def test_pause_finds_a_summary_writing_from_a_replaced_store(self) -> None:
        self.shorten_the_pause_wait()
        config, state = self._runtime(collect_memo_sec=0)
        app = self._app(config, state)
        grant = lane_permission.summary_job_status(config, now=NOW, admit=True)
        job = summary_jobs.Job("old", "claude", "s1", NOW, "", 0, 1, pause_id=grant["pause_id"])
        state.summary_jobs["claude:s1"] = job
        group = runtime_supervise.Group(mock.Mock())
        job.launch.on_spawn(group)
        group.prompt_done.clear()
        reading_policy.store_path(config).unlink()
        with (
            self._serving(app) as port,
            mock.patch.object(group, "_kill", return_value=False) as kill,
        ):
            try:
                _, reply = self._post(
                    port,
                    {"consent": "off", "press": True, "observer_model": 1},
                    path="/api/reading",
                )
                _, pending = self._post(port, None, path="/api/data?all=1")
                kill.assert_called()
                for policy in (reply["reading"], pending["reading"], pending["summaries"]):
                    self.assertEqual("summary", policy.get("pause_pending"))
                self.assertIn(
                    "cannot yet confirm that a summary has stopped",
                    terminal_drift.policy_reason(pending["reading"], NOW),
                )
            finally:
                group.prompt_done.set()
            _, settled = self._post(port, None, path="/api/data?all=1")
            for lane in ("reading", "summaries"):
                self.assertNotIn("pause_pending", settled[lane])

    def test_a_reader_sees_the_first_poll_warn_while_pause_checks_a_failed_kill(self) -> None:
        self.shorten_the_pause_wait()
        config, state = self._runtime(collect_memo_sec=60)
        group = runtime_supervise.Group(mock.Mock())
        entered, finish = threading.Event(), threading.Event()
        stream = mock.Mock()
        polls: list[Any] = []
        launches = live_monitor.launches

        def write(_data: str) -> None:
            entered.set()
            finish.wait(10)

        def poll(runtime: Any) -> Any:
            polls.append(self._post(port, None, path="/api/data?all=1")[1])
            return launches(runtime)

        stream.write.side_effect = write
        with (
            mock.patch.object(group, "_kill", return_value=False),
            mock.patch.object(live_monitor, "launches", side_effect=poll),
            self._serving(self._app(config, state)) as port,
            ThreadPoolExecutor(1) as pool,
            self.assertRaises(reading_policy.GoalStoppedError),
            reading_policy.goal_call(config) as call,
        ):
            _, before = self._post(port, None, path="/api/data?all=1")
            call.on_spawn(group)
            writer = pool.submit(runtime_supervise._feed, stream, "synthetic", group)
            try:
                self.assertTrue(entered.wait(5))
                _, response = self._post(
                    port,
                    {"consent": "off", "press": True, "observer_model": 1},
                    path="/api/reading",
                )
                self.assertFalse(writer.done())
                polls.append(self._post(port, None, path="/api/data?all=1")[1])
            finally:
                finish.set()
            writer.result(timeout=5)
        self.assertFalse(before["reading"]["off"])
        self.assertTrue(polls[0]["reading"]["off"])
        for lane in ("reading", "summaries"):
            self.assertEqual("sweep", polls[0][lane].get("pause_pending"))
            self.assertEqual("search", polls[1][lane].get("pause_pending"))
        self.assertEqual("search", response["reading"].get("pause_pending"))
        self.assertNotIn("pause_pending", reading_policy.status(config, now=NOW))

    def test_a_reader_waits_for_an_in_progress_prompt_even_if_the_kill_fails(self) -> None:
        self.shorten_the_pause_wait()
        config, state = self._runtime()
        group = runtime_supervise.Group(mock.Mock())
        entered, finish = threading.Event(), threading.Event()
        stream = mock.Mock()

        def write(_data: str) -> None:
            entered.set()
            finish.wait(8)

        stream.write.side_effect = write
        with (
            mock.patch.object(group, "_kill", return_value=False),
            self._serving(self._app(config, state)) as port,
            ThreadPoolExecutor(1) as pool,
            self.assertRaises(reading_policy.GoalStoppedError),
            reading_policy.goal_call(config) as call,
        ):
            call.on_spawn(group)
            pool.submit(runtime_supervise._feed, stream, "synthetic", group)
            try:
                self.assertTrue(entered.wait(5))
                status, body = self._post(
                    port,
                    {"consent": "off", "press": True, "observer_model": 1},
                    path="/api/reading",
                )
            finally:
                finish.set()
        self.assertEqual((200, "search"), (status, body["reading"].get("pause_pending")))
        self.assertNotIn("pause_pending", reading_policy.status(config, now=NOW))

    def test_a_reader_is_warned_when_registration_fails_after_find_starts(self) -> None:
        config, state = self._runtime()
        group = mock.Mock()
        group.cleanup_complete.return_value = False

        def fail(_group: Any) -> None:
            reading_policy.pause(config, now=NOW)
            raise OSError("registration failed")

        with (
            self._model(block=lambda attach, runner: runner(["fake"], on_spawn=attach)),
            mock.patch.object(runtime_supervise, "_spawn", return_value=group),
            mock.patch.object(runtime_supervise, "_LIVE") as live,
            self._serving(self._app(config, state)) as port,
        ):
            live.add.side_effect = fail
            status, body = self._post(port, self._press())
            self.assertEqual((409, "unstopped-after-pause"), (status, body["reason"]))
            self.assertTrue(group.cancel.called)

    def test_a_reader_cannot_see_pause_confirmed_while_a_goal_cli_is_starting(self) -> None:
        self._pause_launch("starting")

    def test_a_reader_can_finish_pausing_when_a_goal_cli_fails_to_start(self) -> None:
        self._pause_launch("failed")

    def test_a_reader_can_pause_at_handoff_without_waiting_for_the_model_answer(self) -> None:
        self._pause_launch("handoff")

    def _pause_launch(self, stage: str) -> None:
        for summary in (False, True):
            with self.subTest(summary=summary):
                self._pause_one_launch(stage, summary=summary)

    @contextlib.contextmanager
    def _launch_route(self, *, summary: bool) -> Any:
        config, state = self._runtime()

        def find(attach: Any, runner: Any) -> None:
            runner(["fake"], on_spawn=attach)

        if summary:
            with self._summary(
                config, state, runtime_supervise.run, lambda _: sys.executable
            ) as port:
                yield port, self._summarize
        else:
            with self._model(block=find), self._serving(self._app(config, state)) as port:
                yield port, lambda port: self._post(port, self._press())

    def _pause_one_launch(self, stage: str, *, summary: bool) -> None:
        starting, create = threading.Event(), threading.Event()
        created, handoff = threading.Event(), threading.Event()
        answer = threading.Event()
        group = mock.Mock()
        group.cleanup_complete.return_value = True
        group._over_limit.return_value = False
        group._oversized = False
        launch = _Launch(group)
        call = reading_policy.GoalCall()
        call.launch_done = launch

        def spawn(*_args: Any, **_kwargs: Any) -> Any:
            starting.set()
            self.assertTrue(create.wait(8))
            if stage == "failed":
                raise OSError("cannot start")
            return group

        def run(_group: Any, _data: Any, _timeout: Any, attach: Any) -> int:
            created.set()
            self.assertTrue(handoff.wait(8))
            attach(group)
            self.assertTrue(answer.wait(8))
            return 0

        with (
            mock.patch.object(reading_policy, "GoalCall", return_value=call),
            mock.patch.object(runtime_supervise, "_spawn", spawn),
            mock.patch.object(
                runtime_supervise, "_run_windows" if sys.platform == "win32" else "_run_posix", run
            ),
            self._launch_route(summary=summary) as (port, press),
            ThreadPoolExecutor(2) as pool,
        ):
            request = pool.submit(press, port)
            try:
                self.assertTrue(starting.wait(5))
                if stage == "handoff":
                    create.set()
                    self.assertTrue(created.wait(5))
                pause = pool.submit(self._switch, port, "off")
                # Race the wait against a premature HTTP reply, never a clock.
                pause.add_done_callback(lambda _: launch.observed.set())
                self.assertTrue(launch.observed.wait(5))
                self.assertTrue(launch.waiting)
                self.assertFalse(pause.done())
                create.set()
                if stage != "failed":
                    self.assertTrue(created.wait(5))
                    self.assertFalse(launch.is_set())
                    handoff.set()
                pause.result(timeout=5)
                self.assertEqual(stage != "failed", launch.cancelled_at_signal)
            finally:
                create.set()
                handoff.set()
                answer.set()
                launch.set()
            status, body = request.result(timeout=5)
            self.assertEqual((409, "stopped-by-pause"), (status, body["reason"]))

    @contextlib.contextmanager
    def _held_find(self, config: Any, state: Any) -> Any:
        starting, release = threading.Event(), threading.Event()
        call = reading_policy.GoalCall()
        launch = _Launch(mock.Mock())
        call.launch_done = launch

        def spawn(*_args: Any, **_kwargs: Any) -> None:
            starting.set()
            self.assertTrue(release.wait(8))
            raise OSError("cannot start")

        def pause() -> Future[bool]:
            launch.observed.clear()
            reply = pool.submit(self._switch, port, "off")
            reply.add_done_callback(lambda _: launch.observed.set())
            self.assertTrue(launch.observed.wait(5))
            self.assertTrue(launch.waiting)
            self.assertFalse(reply.done())
            return reply

        with (
            mock.patch.object(runtime_supervise, "_spawn", spawn),
            self._model(block=lambda attach, runner: runner(["fake"], on_spawn=attach)),
            self._serving(self._app(config, state)) as port,
            ThreadPoolExecutor(3) as pool,
        ):
            try:
                with mock.patch.object(reading_policy, "GoalCall", return_value=call):
                    find = pool.submit(self._post, port, self._press())
                    self.assertTrue(starting.wait(5))
                yield port, pause, release, launch
            finally:
                release.set()
                launch.set()
            status, body = find.result(timeout=5)
            self.assertEqual((409, "stopped-by-pause"), (status, body["reason"]))

    def test_resume_during_live_cancellation_keeps_the_new_tick(self) -> None:
        config, state = self._runtime()
        fresh = live_monitor._Running()
        sweeping = threading.Event()
        proceed = threading.Event()
        cancel = live_monitor.cancel_all
        setting = http_api._RequestHandler._reading_setting

        def sweep(*args: Any) -> None:
            sweeping.set()
            self.assertTrue(proceed.wait(5))
            cancel(*args)

        @contextlib.contextmanager
        def observe(lock: Any) -> Any:
            # If Resume would block, let Pause finish. Otherwise let the new tick
            # enter the registry before the sweep, exposing either missing lock.
            if lock.locked():
                proceed.set()
            with lock:
                yield

        def entering(handler: Any, payload: Any) -> bool:
            if payload.get("consent") == "on":
                handler.server.model_switch = observe(handler.server.model_switch)
            return setting(handler, payload)

        def resume() -> None:
            self.assertFalse(self._switch(port, "on"))
            live_monitor._RUNNING[live_monitor._key(config, "claude:new")] = fresh
            proceed.set()

        with (
            self._serving(self._app(config, state)) as port,
            mock.patch.dict(live_monitor._RUNNING, {}),
            mock.patch.object(live_monitor, "cancel_all", sweep),
            mock.patch.object(http_api._RequestHandler, "_reading_setting", entering),
            ThreadPoolExecutor(2) as pool,
        ):
            pause = pool.submit(self._switch, port, "off")
            self.assertTrue(sweeping.wait(5))
            pool.submit(resume).result(timeout=5)
            pause.result(timeout=5)
            self.assertFalse(fresh.cancelled)

    def test_pause_reports_each_blocked_launch_until_it_settles(self) -> None:
        for lane in ("live", "summary", "ordinary", "unasked"):
            config, state = self._runtime()
            app = self._app(config, state)
            launch = runtime_supervise.Launch("summary" if lane == "summary" else "check")
            with self.subTest(lane=lane), contextlib.ExitStack() as stack:
                if lane == "live":
                    tick = live_monitor._Running()
                    tick.launch = launch
                    key = live_monitor._key(config, "claude:s1")
                    stack.enter_context(mock.patch.dict(live_monitor._RUNNING, {key: tick}))
                elif lane == "summary":
                    stack.enter_context(
                        mock.patch.object(summary_jobs, "stop_running", return_value=[launch])
                    )
                elif lane == "ordinary":
                    stack.enter_context(
                        mock.patch.object(reading_jobs, "pause_all", return_value=[launch])
                    )
                else:
                    app.unasked_lane = mock.Mock()
                    app.unasked_lane.stop.return_value = launch
                with (
                    self._serving(app) as port,
                    launch.launch(),
                    mock.patch.object(launch.launch_done, "wait", return_value=False),
                ):
                    status, body = self._post(
                        port,
                        {"press": True, "observer_model": 1, "consent": "off"},
                        path="/api/reading",
                    )
                    self.assertEqual(200, status)
                    self.assertEqual(launch.kind, body["reading"].get("pause_pending"))
                self.assertNotIn("pause_pending", reading_policy.status(config, now=NOW))

    def test_a_reader_who_resumes_before_the_job_sweep_keeps_the_new_live_check(self) -> None:
        config, state = self._runtime()
        fresh = live_monitor._Running()
        key = live_monitor._key(config, "claude:new")
        sweep = reading_long_coordinator.stop_all

        def resume(*args: Any, **kwargs: Any) -> Any:
            self.assertFalse(self._switch(port, "on"))
            live_monitor._RUNNING[key] = fresh
            return sweep(*args, **kwargs)

        with (
            self._serving(self._app(config, state)) as port,
            mock.patch.dict(live_monitor._RUNNING, {}),
            mock.patch.object(reading_long_coordinator, "stop_all", resume),
        ):
            self.assertFalse(self._switch(port, "off"))
            self.assertFalse(fresh.cancelled)

    def test_a_reader_stops_the_live_monitor_while_find_is_still_starting(self) -> None:
        config, state = self._runtime()
        tick = live_monitor._Running()
        with (
            mock.patch.dict(live_monitor._RUNNING, {live_monitor._key(config, "claude:old"): tick}),
            self._held_find(config, state) as (_, pause, release, _),
        ):
            reply = pause()
            self.assertTrue(tick.cancelled)
            release.set()
            self.assertTrue(reply.result(timeout=2))

    def test_a_reader_who_resumes_while_pause_waits_keeps_new_work_and_sees_ai_on(self) -> None:
        config, state = self._runtime()
        fresh = live_monitor._Running()
        with self._held_find(config, state) as (port, pause, release, _):
            reply = pause()
            self.assertFalse(self._switch(port, "on"))
            with mock.patch.dict(
                live_monitor._RUNNING, {live_monitor._key(config, "claude:new"): fresh}
            ):
                release.set()
                off = reply.result(timeout=2)
                status, board = self._post(port, None, path="/api/data?all=1")
                self.assertEqual((200, False), (status, board["reading"]["off"]))
                self.assertEqual((board["reading"]["off"], False), (off, fresh.cancelled))

    def test_two_readers_wait_for_the_second_launch_without_blocking_another_board(self) -> None:
        config, state = self._runtime()
        other, _ = self._runtime()

        def register() -> None:
            with reading_policy.goal_call(other):
                pass

        ready, finish = threading.Event(), threading.Event()

        def first_goal() -> None:
            with (
                self.assertRaises(reading_policy.GoalStoppedError),
                reading_policy.goal_call(config) as first,
            ):
                first.on_spawn(mock.Mock())
                ready.set()
                finish.wait(8)

        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(first_goal)
            try:
                self.assertTrue(ready.wait(5))
                with self._held_find(config, state) as (_, pause, release, launch):
                    one = pause()
                    pool.submit(register).result(timeout=5)
                    two = pause()
                    self.assertEqual(2, len(launch.timeouts))
                    for limit in launch.timeouts:
                        self.assertIsNotNone(limit)
                    self.assertFalse(one.done())
                    release.set()
                    self.assertTrue(one.result(timeout=2))
                    self.assertTrue(two.result(timeout=2))
            finally:
                finish.set()
            first.result(timeout=5)

    def test_a_reader_can_pause_without_waiting_for_an_injected_runner_to_answer(self) -> None:
        config, state = self._runtime()
        started, release = threading.Event(), threading.Event()

        def runner(*_args: Any, **_kwargs: Any) -> None:
            started.set()
            self.assertTrue(release.wait(8))
            raise OSError("stopped")

        with (
            self._summary(config, state, runner, lambda _: sys.executable) as port,
            ThreadPoolExecutor(2) as pool,
        ):
            summary = pool.submit(self._summarize, port)
            try:
                self.assertTrue(started.wait(5))
                self.assertTrue(pool.submit(self._switch, port, "off").result(timeout=5))
            finally:
                release.set()
            status, body = summary.result(timeout=5)
            self.assertEqual((409, "stopped-by-pause"), (status, body["reason"]))

    def test_a_reader_can_pause_both_goals_at_the_last_launch_check(self) -> None:
        lock = runtime_supervise._LOCK
        store = reading_policy._store_pause

        def stopped(*args: Any, **kwargs: Any) -> Any:
            stopping.set()
            return store(*args, **kwargs)

        @contextlib.contextmanager
        def pause_at_lock() -> Any:
            # The runner already checked. Only the check inside supervise.run remains.
            pauses.append(pool.submit(self._switch, port, "off"))
            self.assertTrue(stopping.wait(5))
            with lock:
                yield

        def find(spawn: Any, runner: Any) -> None:
            with mock.patch.object(runtime_supervise, "_LOCK", pause_at_lock()):
                runner(["fake"], on_spawn=spawn)

        for summary in (False, True):
            with (
                self.subTest(summary=summary),
                mock.patch.object(runtime_supervise, "_spawn", side_effect=OSError) as launch,
                mock.patch.object(reading_policy, "_store_pause", stopped),
                ThreadPoolExecutor(1) as pool,
                contextlib.ExitStack() as cleanup,
            ):
                call = reading_policy.GoalCall()
                cleanup.enter_context(
                    mock.patch.object(reading_policy, "GoalCall", return_value=call)
                )
                cleanup.callback(call.launch_done.set)
                pauses: list[Future[Any]] = []
                stopping = threading.Event()
                config, state = self._runtime()
                if summary:
                    with (
                        self._summary(
                            config, state, runtime_supervise.run, lambda _: sys.executable
                        ) as port,
                        mock.patch.object(runtime_supervise, "_LOCK", pause_at_lock()),
                    ):
                        status, body = self._summarize(port)
                else:
                    with self._model(block=find), self._serving(self._app(config, state)) as port:
                        status, body = self._post(port, self._press())
                self.assertEqual((409, "stopped-by-pause"), (status, body["reason"]))
                self.assertTrue(pauses[0].result(timeout=2))
                launch.assert_not_called()

    def test_a_reader_stopping_before_codex_runs_gets_no_notice_or_answer(self) -> None:
        config, _ = self._runtime()
        runner = mock.Mock(side_effect=OSError)
        caller = runtime_observer.CodexGoalModel(
            config,
            runner=runner,
            binary_resolver=lambda _: sys.executable,
            consent=True,
            session_key="claude:s1",
            clock=lambda: NOW,
        )

        def pause(*_args: Any) -> dict[str, Any]:
            self.assertIsNotNone(caller.notice)
            reading_policy.pause(config, now=NOW)
            return {}

        with (
            mock.patch.object(
                model_runners, "codex_refusal", return_value=("", str(config.state_dir))
            ),
            mock.patch.object(model_runners, "_spawn_hook", side_effect=pause),
        ):
            self.assertIsNone(caller(PROMPTS_TEXT[0], ""))
        self.assertEqual("stopped-by-pause", caller.metadata()["status"])
        self.assertIsNone(caller.notice)
        runner.assert_not_called()

    def test_a_readers_find_waits_for_pause_to_be_stored_before_registering(self) -> None:
        config, state = self._runtime()
        lock = reading_policy._GOAL_LOCK
        store = reading_policy._store_pause
        writing, registering = threading.Event(), threading.Event()
        blocked: list[bool] = []

        class Admission:
            def __enter__(self) -> None:
                if writing.is_set():
                    blocked.append(lock.locked())
                    registering.set()
                lock.acquire()

            def __exit__(self, *_args: object) -> None:
                lock.release()

        def hold(*args: Any, **kwargs: Any) -> Any:
            writing.set()
            self.assertTrue(registering.wait(5))
            writing.clear()
            return store(*args, **kwargs)

        with (
            self._model() as calls,
            self._serving(self._app(config, state)) as port,
            mock.patch.object(reading_policy, "_GOAL_LOCK", Admission()),
            mock.patch.object(reading_policy, "_store_pause", side_effect=hold),
            ThreadPoolExecutor(1) as pool,
        ):
            pause = pool.submit(reading_policy.pause, config, now=NOW)
            self.assertTrue(writing.wait(5))
            status, body = self._post(port, self._press())
            self.assertTrue(pause.result()[0]["off"])
        self.assertEqual([True], blocked)
        self.assertEqual((403, "model-calls-paused"), (status, body["reading"]["reason"]))
        self.assertEqual([], calls)

    def test_pausing_after_a_charge_prevents_launch_and_keeps_the_attempt(self) -> None:
        config, state = self._runtime()
        launches = mock.Mock()

        def pause(_spawn: Any, runner: Any) -> None:
            reading_policy.pause(config, now=NOW)
            with self.assertRaises(runtime_supervise.ClosedError):
                runner(["fake"])

        with (
            mock.patch.object(runtime_supervise, "run", launches),
            self._model(block=pause),
            self._serving(self._app(config, state)) as port,
        ):
            status, body = self._post(port, self._press())
        self.assertEqual(409, status)
        self.assertEqual("stopped-by-pause", body["reason"])
        launches.assert_not_called()
        self.assertEqual(1, self._used(config))

    def test_a_readers_pause_leaves_other_boards_and_finished_calls_alone(self) -> None:
        config, state = self._runtime()
        other, _ = self._runtime()
        group = mock.Mock()

        def other_pause(spawn: Any, _runner: Any) -> None:
            spawn(group)
            reading_policy.pause(other, now=NOW)

        with self._model(block=other_pause), self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press())
        self.assertEqual(200, status)
        self.assertEqual(CLEAR["goal"], body["found"]["goal"])
        reading_policy.pause(config, now=NOW)
        group.cancel.assert_not_called()

    def test_pausing_stops_both_goals_and_resuming_cannot_show_either_late_reply(self) -> None:
        self._pause_goals(before_spawn=False)

    def test_a_reader_who_pauses_before_the_children_start_still_stops_both_goals(self) -> None:
        self._pause_goals(before_spawn=True)

    def test_a_reader_sees_the_pause_even_when_stopping_the_provider_raises_an_error(self) -> None:
        self._pause_goals(before_spawn=False, fail=True)

    def _pause_goals(self, *, before_spawn: bool, fail: bool = False) -> None:
        config, state = self._runtime()
        path = self._transcript(config)
        started = [threading.Event(), threading.Event()]
        groups = [mock.Mock(), mock.Mock()]
        for group in groups:
            group.cleanup_complete.return_value = True
        release = threading.Event()

        def block(index: int, spawn: Any) -> None:
            if not before_spawn:
                spawn(groups[index])
            started[index].set()
            self.assertTrue(release.wait(8))
            if before_spawn:
                spawn(groups[index])
            if fail:
                raise OSError("stopped")

        def codex(*_args: Any, **kwargs: Any) -> tuple[str, str]:
            kwargs["before_call"]()
            block(1, kwargs.get("on_spawn"))
            return "late summary", "ok"

        with (
            self._model(block=lambda spawn, _runner: block(0, spawn)) as calls,
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(path)),
            mock.patch.object(model_runners, "codex_refusal", return_value=("", "/unused")),
            mock.patch.object(model_runners, "codex_exec", side_effect=codex) as execute,
            self._serving(self._app(config, state)) as port,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            find = pool.submit(self._post, port, self._press())
            summary = pool.submit(self._summarize, port)
            try:
                self.assertTrue(all(event.wait(5) for event in started))

                self._switch(port, "off")
                stopped = [group.cancel.called for group in groups]
                self.assertEqual(403, self._post(port, self._press())[0])
                self._switch(port, "on")
            finally:
                release.set()
            if not before_spawn:
                self.assertEqual([True, True], stopped)
            for future in (find, summary):
                status, body = future.result()
                self.assertEqual(409, status, body)
                self.assertEqual("stopped-by-pause", body["reason"])
                self.assertNotIn("late summary", str(body))
                self.assertNotIn(CLEAR["goal"], str(body))
            for group in groups:
                group.cancel.assert_called_once()
            self.assertIsNone(runtime_observer.read_sidecar(config, "claude", "s1"))
            self.assertEqual(1, len(calls))
            self.assertEqual(1, execute.call_count)
            self.assertEqual(1, self._used(config))
            with self._model():
                self.assertEqual(200, self._post(port, self._press(pause_id=self._seen(config)))[0])
            self.assertEqual(2, self._used(config))

    def test_nothing_runs_without_a_press(self) -> None:
        config, state = self._runtime()
        application = self._app(config, state)
        with self._model() as calls, self._serving(application) as port:
            for _ in range(3):
                application.collect_json(show_all=False)
            for body in (self._press(press=False), self._press(press=None)):
                status, _ = self._post(port, body)
                self.assertEqual(400, status)
            status, _ = self._post(port, self._press(observer_model=0))
            self.assertEqual(400, status)
        self.assertEqual([], calls)
        self.assertEqual(0, self._used(config))

    def test_nothing_runs_while_model_calls_are_paused(self) -> None:
        config, state = self._runtime()
        reading_policy.set_consent(config, False, now=NOW)
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press())
        self.assertEqual(403, status, body)
        self.assertEqual("model-calls-paused", body["reading"]["reason"])
        self.assertFalse(body["produced"])
        self.assertEqual([], calls)
        self.assertEqual(0, self._used(config))

    def test_nothing_runs_under_the_startup_switch_that_turns_model_calls_off(self) -> None:
        config, state = self._runtime(model_calls_disabled=True)
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            status, _ = self._post(port, self._press())
        self.assertEqual(503, status)
        self.assertEqual([], calls)

    def test_a_spent_day_refuses_before_the_model_and_a_press_counts_against_it(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            for _ in range(reading_policy.DAILY_CAP):
                status, _ = self._post(port, self._press())
                self.assertEqual(200, status)
            status, body = self._post(port, self._press())
        self.assertEqual(429, status)
        self.assertEqual("daily-cap", body["reading"]["reason"])
        self.assertEqual(reading_policy.DAILY_CAP, len(calls))

    def test_a_reply_goes_out_after_the_press_is_no_longer_marked_running(self) -> None:
        # Measured in CI 2026-10-23: the mark was cleared after the reply, so a press sent as soon
        # as the last answer arrived could be refused "in-flight" (the spent-day test above, 409).
        held_at_send: list[int] = []
        send = http_api._RequestHandler._send

        def spy(handler: Any, *args: Any, **kwargs: Any) -> None:
            with http_goal_find._GOAL_FINDING_LOCK:
                held_at_send.append(len(http_goal_find._GOAL_FINDING))
            send(handler, *args, **kwargs)

        config, state = self._runtime()
        with (
            self._model(),
            mock.patch.object(http_api._RequestHandler, "_send", spy),
            self._serving(self._app(config, state)) as port,
        ):
            status, _ = self._post(port, self._press())
            self.assertEqual(200, status)
            with mock.patch.object(reading_policy, "DAILY_CAP", 1):
                status, _ = self._post(port, self._press())
            self.assertEqual(429, status)
        self.assertEqual([0, 0], held_at_send)

    def test_a_paraphrase_is_charged_because_the_call_ran_but_shows_no_goal(self) -> None:
        config, state = self._runtime()
        paraphrased = {**CLEAR, "quotes": [{"prompt": 1, "text": "add retries to the uploader"}]}
        with self._model(paraphrased) as calls, self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press())
        self.assertEqual(200, status)
        self.assertEqual(1, len(calls))
        self.assertEqual(1, self._used(config))
        self.assertFalse(body["produced"])
        self.assertIsNone(body["found"])
        self.assertEqual(goal_find.WHY_PARAPHRASED, body["why"])

    def test_a_session_with_no_prompts_sends_nothing_and_charges_nothing(self) -> None:
        config, state = self._runtime()
        with self._model(facts=[]) as calls, self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press())
        self.assertEqual(200, status)
        self.assertEqual([], calls)
        self.assertEqual(0, self._used(config))
        self.assertEqual(goal_find.WHY_NO_PROMPTS, body["why"])

    def test_a_receiver_that_moved_since_the_page_drew_it_is_refused_before_any_call(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press(provider="codex"))
            self.assertEqual(409, status)
            self.assertEqual("provider-changed", body["reason"])
            status, body = self._post(port, self._press(model="another-model"))
            self.assertEqual(409, status)
        self.assertEqual([], calls)

    def test_an_unknown_session_answers_like_a_known_one_that_found_nothing(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            status, body = self._post(port, self._press(sid="nope"))
        self.assertEqual(200, status)
        self.assertFalse(body["produced"])
        self.assertEqual([], calls)

    def test_a_harness_with_no_prompt_to_adopt_is_not_read(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state, "pi")) as port:
            status, body = self._post(port, self._press(harness="pi", provider="codex"))
        self.assertEqual(200, status)
        self.assertFalse(body["produced"])
        self.assertEqual([], calls)

    def test_a_lured_request_runs_nothing(self) -> None:
        config, state = self._runtime()
        with self._model() as calls, self._serving(self._app(config, state)) as port:
            for headers in (
                {"Sec-Fetch-Site": "same-site"},
                {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
            ):
                status, _ = self._post(port, self._press(), headers=headers)
                self.assertEqual(403, status)
        self.assertEqual([], calls)
        self.assertEqual(0, self._used(config))

    def test_nothing_is_stored_in_the_annotation_store(self) -> None:
        config, state = self._runtime()
        with self._model() as _calls, self._serving(self._app(config, state)) as port:
            self._post(port, self._press())
        self.assertIsNone(annotation_file.find(annotation_file.load(config), "claude", "s1"))


if __name__ == "__main__":
    unittest.main()
