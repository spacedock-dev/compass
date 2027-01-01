"""Codex's recorded turn finish, read as a turn stop (owner, 2026-11-02).

The rollout shapes below are the ones measured over 1,087 real rollouts: `task_complete` closes a
turn, and Codex then appends a `thread_settings_applied` record or the stopped turn's own
`item_completed` command without any turn having started. Those two do not retire the stop.
Everything else after it is a new turn's work and does.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from compass_runtime import codex_transcripts
from compass_runtime.collectors import codex as codex_collector

from .support import RuntimeTestCase, make_runtime, runtime, store_patch
from .test_codex import _stamp

SID = "44444444-4444-4444-4444-444444444444"
STOP_AT = 1000.0  # seconds after the rollout's first record


def _record(when: float, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"timestamp": _stamp(when), "type": kind, "payload": payload}


def _started(when: float, turn: str = "t1") -> dict[str, Any]:
    return _record(when, "event_msg", {"type": "task_started", "turn_id": turn, "started_at": when})


def _complete(when: float, turn: str = "t1") -> dict[str, Any]:
    return _record(when, "event_msg", {"type": "task_complete", "turn_id": turn})


def _aborted(when: float, turn: str = "t1") -> dict[str, Any]:
    return _record(when, "event_msg", {"type": "turn_aborted", "turn_id": turn})


def _settings(when: float) -> dict[str, Any]:
    return _record(when, "event_msg", {"type": "thread_settings_applied", "thread_settings": {}})


def _command_done(when: float, turn: str) -> dict[str, Any]:
    return _record(
        when,
        "event_msg",
        {
            "type": "item_completed",
            "turn_id": turn,
            "completed_at_ms": int(when * 1000),
            "item": {"type": "CommandExecution", "id": "c1"},
        },
    )


def _model_output(when: float) -> dict[str, Any]:
    return _record(when, "response_item", {"type": "function_call", "name": "exec"})


class CodexTurnStopTest(RuntimeTestCase):
    """What a collection publishes as `turn_end_at` and `work_activity` for a Codex rollout."""

    def setUp(self) -> None:
        super().setUp()
        self.now = time.time()
        # The stop is far enough back that every later record is older than the press.
        self.stop = self.now - 300

    def _head(self) -> list[dict[str, Any]]:
        return [
            {"type": "session_meta", "payload": {"id": SID, "cwd": "/tmp/project"}},
            _started(self.stop - 60),
            _complete(self.stop),
        ]

    def _collect(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026" / "11" / "02" / "rollout-stop.jsonl"
            path.parent.mkdir(parents=True)
            path.write_text("".join(json.dumps(row) + "\n" for row in entries))
            # The file was written last just now, as a rollout Codex appended to is.
            os.utime(path, (self.now, self.now))
            with store_patch(CODEX_SESSIONS_DIR=tmp):
                config, state = runtime()
                (session,) = codex_collector.collect(config, state, self.now, 24, False)
        return session

    def test_a_finished_turn_stays_the_stop_through_records_that_are_not_new_work(self) -> None:
        stop = self.stop
        untimed = {"type": "response_item", "payload": {"type": "function_call", "name": "exec"}}
        second = [_started(stop + 20, "t2"), _complete(stop + 40, "t2")]
        # label, records after the finished turn, when the stop is read
        rows: tuple[tuple[str, list[dict[str, Any]], float], ...] = (
            ("finished", [], stop),
            ("settings-later", [_settings(stop + 200)], stop),
            ("own-command-later", [_command_done(stop + 200, "t1")], stop),
            ("same-instant", [_settings(stop), _command_done(stop, "t1")], stop),
            ("settings-in-grace", [_settings(stop + 5)], stop),
            ("newest-finish", second, stop + 40),
            ("later-finish-after-untimed", [untimed, _complete(stop + 40, "t2")], stop + 40),
        )
        for label, later, at in rows:
            with self.subTest(label):
                RuntimeTestCase.setUp(self)  # no row reads what the last one cached
                session = self._collect([*self._head(), *later])
                self.assertAlmostEqual(at, session["turn_end_at"], delta=1.0)
                self.assertEqual("idle", session["state"])
                self.assertAlmostEqual(at, session["work_activity"], delta=1.0)

    def test_new_or_unknown_work_and_an_abort_leave_no_stop(self) -> None:
        stop = self.stop
        head, meta = (
            self._head(),
            {"type": "session_meta", "payload": {"id": SID, "cwd": "/tmp/project"}},
        )
        exec_head = [{**head[0], "payload": {**head[0]["payload"], "source": "exec"}}, *head[1:]]
        untimed = {"type": "response_item", "payload": {"type": "function_call", "name": "exec"}}
        # label, records, work read since the stop time, headless
        rows = (
            ("other-turn-command", [*head, _command_done(stop + 200, "t2")], 200, None),
            ("model-output", [*head, _model_output(stop + 200)], 200, None),
            ("new-turn", [*head, _started(stop + 200, "t2")], 200, None),
            ("inside-grace", [*head, _started(stop + 5, "t2")], 5, None),
            ("inside-grace", [*head, _aborted(stop + 5, "t2")], 5, None),
            ("same-instant", [*exec_head, _aborted(stop)], 0, True),
            ("same-instant", [*exec_head, _started(stop, "t2")], 0, True),
            ("same-instant", [*exec_head, _model_output(stop)], 0, True),
            (
                "unknown-record",
                [*head, _record(stop + 200, "event_msg", {"type": "a_future_record"})],
                200,
                None,
            ),
            ("unknown-record", [*head, untimed], 0, None),
            ("aborted-only", [meta, _started(stop - 60), _aborted(stop)], 0, None),
            (
                "abort-after",
                [*head, _started(stop + 20, "t2"), _aborted(stop + 40, "t2")],
                40,
                None,
            ),
            ("no-finish", [meta, _started(stop)], 0, None),
        )
        for label, entries, worked, headless in rows:
            with self.subTest(label, last=entries[-1]["payload"].get("type")):
                RuntimeTestCase.setUp(self)  # no row reads what the last one cached
                session = self._collect(entries)
                self.assertIsNone(session["turn_end_at"])
                self.assertNotEqual("run finished", session["state_detail"])
                self.assertAlmostEqual(stop + worked, session["work_activity"], delta=1.0)
                self.assertIs(headless, session["headless"])


class CodexTranscriptNewestTurnRecordTest(RuntimeTestCase):
    """`analyze_codex_transcript`'s `last_turn_ts`: the newest record that is a turn's."""

    def _analyze(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout-a.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in entries))
            config, _ = make_runtime()
            return codex_transcripts.analyze_codex_transcript(config, str(path))

    def test_the_newest_turn_record_and_the_stop_follow_the_turns_not_the_file(self) -> None:
        head = [_started(100), _complete(200)]
        # label, records, newest turn record, stop
        rows: tuple[tuple[str, list[dict[str, Any]], float, float], ...] = (
            ("settings", [*head, _settings(900)], 200, 200),
            ("late-items", [*head, _command_done(900, "t1")], 200, 200),
            ("late-items", [*head, _command_done(900, "t2")], 900, 0),
            ("own-item", [_started(100), _command_done(150, "t1"), _complete(200)], 200, 200),
            ("abort", [*head, _started(300, "t2"), _aborted(400, "t2")], 400, 0),
            ("abort-same-instant", [*head, _aborted(200)], 200, 0),
            ("restored", [*head, _aborted(200), _complete(200, "t2")], 200, 200),
            ("empty", [], 0, 0),
        )
        for label, entries, newest, stop in rows:
            with self.subTest(label, last=len(entries)):
                RuntimeTestCase.setUp(self)  # no row reads what the last one cached
                info = self._analyze(entries)
                self.assertEqual((newest, stop), (info["last_turn_ts"], info["turn_stop_ts"]))
