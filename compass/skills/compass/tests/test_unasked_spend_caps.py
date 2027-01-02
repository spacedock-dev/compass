"""Replays from PRs #1186 and #1199 against the real lane and departure store.

The fake model counts calls at the provider boundary. A refused admission never
reaches it. Disk-backed counts survive a dashboard restart or a killed worker.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import multiprocessing
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest import mock

from compass_runtime import (
    aggregate,
    annotation_file,
    annotation_locks,
    departures,
    http_api,
    model_runners,
    notifications,
    reading,
    reading_policy,
    reading_wording,
    supervise,
    unasked,
)
from compass_runtime import io as runtime_io
from compass_runtime.state import build_runtime_state

from . import test_codex_holds as codex_fixture
from . import test_unasked_failures as failure_fixture
from .reading_pins import cli_on_path, named_machine
from .test_unasked import _annotation, _assessment, _config

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from multiprocessing.connection import Connection

START = 1_700_000_000.0
STEP = 1_601.0
SID = "target"
HARNESS = "claude"
CRASHED = 79
WAIT = 12.0
REPLY = '{"goal":{"result":"departure","cites":[1],"detail":"Direction changed."}}'
RESTART_WORDS = "Read the same work before and after a restart."


class Totals(NamedTuple):
    calls: int
    charges: int
    popups: int
    visible: int


class _EventLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, entry: str | tuple[str, str]) -> None:
        # One unbuffered append survives os._exit and keeps concurrent writers' records intact.
        with self.path.open("ab", buffering=0) as log:
            log.write(f"{json.dumps(entry)}\n".encode())

    def read(self) -> list[str | list[str]]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        return [json.loads(line) for line in lines]


class _Scenario:
    def __init__(self, root: Path, *, now: float = START) -> None:
        self.root = root
        self.config = _config(root)
        self.now = now
        self.sid = SID
        self.words = ""
        self.prompts = _EventLog(root / "prompts")
        self.diagnostics: list[str] = []
        self.at_model: Callable[[], Any] = lambda: None
        self.at_answer: Callable[[], Any] = lambda: None
        self.at_notifier: Callable[[], Any] = lambda: None
        self.result = reading_wording.RESULT_DEPARTURE
        self.restart()

    def restart(self) -> None:
        self.state = build_runtime_state(self.config, started=self.now)
        self.lane = unasked.Lane(
            self.config,
            popup_notifier=self.notify,
            diagnostic_sink=self.diagnostics.append,
            clock=lambda: self.now,
            produce=self.produce,
            facts_for=lambda _state, row, _now: [
                {
                    "fact_id": (
                        hashlib.sha256(self.words.encode()).hexdigest()
                        if self.words
                        else f"work-{int(self.now)}"
                    ),
                    "type": "user_message",
                    "summary": self.words or f"Continue the project work at {int(self.now)}",
                    "at": START - 1,
                    "source_session": {"harness": row["harness"], "sid": row["sid"]},
                }
            ],
            spawn=lambda work: work(),
        )

    @contextlib.contextmanager
    def models(self) -> Iterator[None]:
        def fake(_model: Any, prompt: str, **_options: Any) -> tuple[str, str]:
            self.mark("calls")
            self.prompts.append(prompt)
            self.at_model()
            return REPLY, "ok"

        with (
            named_machine(),
            cli_on_path("codex"),
            # An earlier dashboard test can shut down the shared worker's supervisor.
            mock.patch.object(supervise, "_SHUTDOWN", Event()),
            mock.patch.object(reading.CodexReadingModel, "__call__", fake),
            mock.patch.object(reading.ClaudeReadingModel, "__call__", fake),
            mock.patch.object(model_runners, "reading_workdir_root", return_value=str(self.root)),
        ):
            yield

    def grant(self) -> None:
        reading_policy.set_unasked_grant(
            self.config, True, provider="codex", destination="OpenAI", now=self.now
        )

    def produce(self, *_args: Any, **kwargs: Any) -> Any:
        _reply, status = kwargs["model"]("Synthetic work", output_cap_bytes=100)
        if status != "ok":
            return None, status, False
        self.at_answer()
        return _assessment(self.result), "", True

    def mark(self, event: str) -> None:
        _EventLog(self.root / event).append(self.sid)

    def notify(self, _title: str, _body: str) -> str:
        self.at_notifier()
        self.mark("popups")
        return "handed-over"

    def events(self, name: str) -> list[str | list[str]]:
        return _EventLog(self.root / name).read()

    def totals(self, sid: str | None = None) -> Totals:
        entries = departures.load(self.config)
        ids = {entry["sid"] for entry in entries if entry["at"] >= START}
        subjects = ids if sid is None else {sid}
        visible = sum(len(departures.published(entries, HARNESS, key)) for key in subjects)
        session, day = departures.counts(entries, HARNESS, sid or SID, since=START)
        return Totals(
            sum(sid is None or key == sid for key in self.events("calls")),
            day if sid is None else session,
            sum(sid is None or key == sid for key in self.events("popups")),
            visible,
        )

    def save_intent(self, sid: str) -> None:
        entries = annotation_file.load(self.config)
        if annotation_file.find(entries, HARNESS, sid) is None and not annotation_file.save(
            self.config, (*entries, _annotation(sid))
        ):
            raise RuntimeError(f"could not save the synthetic intent for {sid}")

    def poll(self, state: str) -> None:
        row = {
            "harness": HARNESS,
            "sid": self.sid,
            "state": state,
            "project": "synthetic/project",
            "ended_at": self.now if state == "idle" else None,
        }
        self.lane.consider(self.state, [row], annotation_file.load(self.config), now=self.now)

    def offer(self, sid: str = SID) -> None:
        self.sid = sid
        self.save_intent(sid)
        self.poll("working")
        self.poll("idle")

    def attempts(self, *, daily: bool, count: int = 20) -> None:
        for index in range(count):
            self.now += STEP
            self.offer(f"attempt-{index}" if daily else SID)

    def app(self, *, attach: bool = True) -> aggregate.Application:
        app = aggregate.Application(
            self.config,
            self.state,
            (),
            native_notifier=lambda _path: "",
            popup_notifier=self.notify,
            diagnostic_sink=self.diagnostics.append,
            clock=lambda: self.now,
        )
        if attach:
            app.unasked_lane = self.lane
        return app


def _stop(app: aggregate.Application, action: str) -> str:
    handler: Any = object.__new__(http_api._RequestHandler)
    handler.server = SimpleNamespace(application=app, model_switch=Lock())
    handler._send = mock.Mock()
    handler._reject = mock.Mock()
    if action == "clear":
        raw = json.dumps(
            {"harness": HARNESS, "sid": SID, "clear": True, "expected_revision": 4}
        ).encode()
        handler.headers = {"Content-Length": str(len(raw))}
        handler._read_body = mock.Mock(return_value=raw)
        handler._annotate()
    elif action == "pause":
        handler._reading_setting({"consent": "off"})
    else:
        handler._unasked_grant(HARNESS, {"unasked_grant": False})
    handler._reject.assert_not_called()
    handler._send.assert_called_once()
    reply = json.loads(handler._send.call_args.args[0])
    return str(reply.get("outcome", "stored" if reply.get("ok") else reply))


def _processes() -> Any:
    """Real child processes, forked from a server that has this module imported already.

    A spawned one imports the package for itself, which costs more than its test does.
    """
    if "forkserver" not in multiprocessing.get_all_start_methods():
        return multiprocessing.get_context("spawn")
    context = multiprocessing.get_context("forkserver")
    context.set_forkserver_preload([__name__])
    return context


def _worker(root: Path, mode: str, now: float, sid: str, channel: Connection) -> None:
    scenario = _Scenario(root, now=now)
    with scenario.models(), contextlib.ExitStack() as stack:
        if mode == "race":

            def wait_in_model() -> None:
                channel.send("model entered")
                if not channel.poll(WAIT):
                    raise TimeoutError("parent did not release fake model")
                channel.recv()

            scenario.at_model = wait_in_model
        elif mode == "before-charge":
            scenario.at_answer = lambda: os._exit(CRASHED)
        else:

            def crash(*_args: Any, **_kwargs: Any) -> None:
                os._exit(CRASHED)

            scenario.words = RESTART_WORDS
            if mode == "before-handoff":
                stack.enter_context(mock.patch.object(scenario.lane, "_raise", crash))
            elif mode == "at-notifier":
                scenario.at_notifier = lambda: os._exit(CRASHED)
            elif mode == "after-delivery":
                stack.enter_context(mock.patch.object(notifications, "record_outcome", crash))
        scenario.offer(sid)
        channel.send("finished")


def _stop_from_second_dashboard(root: Path, action: str, now: float, channel: Connection) -> None:
    scenario = _Scenario(root, now=now)
    with scenario.models():
        channel.send(_stop(scenario.app(), action))


def _hold_store_lock(root: Path, channel: Connection) -> None:
    config = _config(root)
    path = departures.store_path(config)
    with runtime_io.held_file_lock(f"{path}.lock", wait=1, root=str(config.state_home)) as lock:
        channel.send(lock)
        if not channel.poll(WAIT):
            raise TimeoutError("parent did not release departure lock")
        channel.recv()


class UnaskedSpendCapsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.scenario = self.new_scenario()

    def new_scenario(self) -> _Scenario:
        directory = self.enterContext(tempfile.TemporaryDirectory(prefix="cap-"))
        scenario = _Scenario(Path(directory))
        self.enterContext(scenario.models())
        scenario.grant()
        return scenario

    @contextlib.contextmanager
    def child(self, target: Callable[..., None], *args: Any) -> Iterator[tuple[Any, Connection]]:
        ctx = _processes()
        parent, child = ctx.Pipe()
        process = ctx.Process(target=target, args=(*args, child))
        process.start()
        child.close()
        try:
            yield process, parent
        finally:
            parent.close()
            process.join(1)
            if process.is_alive():
                process.terminate()
                process.join(3)
            process.close()

    def child_message(self, channel: Connection) -> str:
        if not channel.poll(WAIT):
            self.fail("worker neither reached the fake model nor finished")
        return str(channel.recv())

    def test_ordinary_departure_and_three_unchanged_polls(self) -> None:
        s = self.scenario
        s.offer()
        for _ in range(3):
            s.now += STEP
            s.poll("idle")
        self.assertEqual(Totals(1, 1, 1, 1), s.totals())

    def test_distinct_departure_after_restart_reads_a_2121_character_prompt(self) -> None:
        s = self.scenario
        fixture = codex_fixture.CodexHoldTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.save_goal()
        fixture.message(codex_fixture.OTHER, codex_fixture.START + 6)
        s.config = fixture.app.config = replace(fixture.config, unasked_enabled=True)
        s.sid = codex_fixture.IDENTITY["sid"]
        s.now = codex_fixture.START + 400
        s.grant()

        def check(ended_at: float) -> Totals:
            now = s.now
            state = build_runtime_state(s.config, started=now)
            lane = unasked.Lane(
                s.config,
                popup_notifier=s.notify,
                clock=lambda: now,
                spawn=lambda work: work(),
                diagnostic_sink=s.diagnostics.append,
            )
            row = {**fixture.row(), "ended_at": ended_at}
            entries = annotation_file.load(s.config)
            for status in ("working", "idle"):
                lane.consider(state, [{**row, "state": status}], entries, now=now)
            stored = departures.load(s.config)
            return Totals(
                len(s.events("calls")),
                departures.counts(
                    stored, "codex", codex_fixture.IDENTITY["sid"], since=codex_fixture.START
                )[1],
                len(s.events("popups")),
                len(departures.published(stored, "codex", codex_fixture.IDENTITY["sid"])),
            )

        self.assertEqual(Totals(1, 1, 1, 1), check(codex_fixture.START + 8), s.diagnostics)
        s.now += STEP
        long_prompt = "A long reader prompt " + "x" * 2100
        self.assertEqual(2121, len(long_prompt))
        fixture.message(long_prompt, codex_fixture.START + 12)
        self.assertEqual(Totals(2, 2, 2, 2), check(codex_fixture.START + 15), s.diagnostics)
        self.assertIn("A long reader prompt", s.prompts.read()[-1])

    def test_ordinary_twenty_attempts_respect_each_cap_even_without_departures(self) -> None:
        for daily, limit in ((False, 3), (True, 12)):
            with self.subTest(daily=daily):
                s = self.new_scenario()
                s.result = reading_wording.RESULT_CONSISTENT
                s.attempts(daily=daily)
                self.assertEqual(Totals(limit, limit, 0, 0), s.totals())

    def test_unasked_off_at_startup_attaches_no_lane(self) -> None:
        s = self.scenario
        s.config = replace(s.config, unasked_enabled=False)
        self.assertIsNone(s.app(attach=False).unasked_lane)
        self.assertEqual(Totals(0, 0, 0, 0), s.totals())

    def test_pause_before_new_work(self) -> None:
        s = self.scenario
        s.offer()
        self.stop("pause")
        s.now += STEP
        s.offer()
        self.assertEqual(Totals(1, 1, 1, 1), s.totals())

    def test_one_busy_lock_after_model_admission_preserves_the_caps(self) -> None:
        for daily, limit in ((False, 3), (True, 12)):
            with self.subTest(daily=daily):
                s = self.new_scenario()
                with contextlib.ExitStack() as held:

                    def hold_once(s: _Scenario = s) -> None:
                        s.at_model = lambda: None
                        _process, channel = held.enter_context(self.child(_hold_store_lock, s.root))
                        self.assertEqual(runtime_io.LOCK_HELD, self.child_message(channel))
                        held.callback(channel.send, "release")

                    s.at_model = hold_once
                    s.now += STEP
                    s.offer("first" if daily else SID)
                s.attempts(daily=daily)
                self.assertEqual(Totals(limit, limit, limit, limit), s.totals())

    def test_historical_store_at_the_424_character_boundary_preserves_caps(self) -> None:
        for daily, limit in ((False, 3), (True, 12)):
            with self.subTest(daily=daily):
                s = self.new_scenario()
                historical = [
                    departures.Check(
                        harness=HARNESS,
                        sid=f"past-{index % 120}",
                        at=START - (90 + index // 4) * 86400 - index,
                        constraint="goal",
                        clause="Collect parcels",
                        reading="P" * 424,
                        evidence="e1",
                        revision=4,
                        cutoff=START - 10_000_000,
                        cutoff_text="Past check.",
                        withdrawn=False,
                    )
                    for index in range(360)
                ]
                self.assertTrue(departures.save(s.config, historical))
                self.assertEqual(360, len(departures.load(s.config)))
                # Two past the cap.
                s.attempts(daily=daily, count=limit + 2)
                # Late in the same rolling day the cap still holds.
                s.now = START + unasked.DAY_SEC
                s.offer("late" if daily else SID)
                totals = s.totals()
                self.assertTrue(1 <= totals.calls <= limit, totals)
                self.assertEqual(
                    Totals(totals.calls, totals.calls, totals.calls, totals.calls), totals
                )
                self.assertTrue(
                    {(row["sid"], row["at"]) for row in historical}
                    <= {(row["sid"], row["at"]) for row in departures.load(s.config)}
                )

    @unittest.expectedFailure
    def test_readable_store_with_no_write_capacity_refuses_spend(self) -> None:
        """DRC-5666. A valid file that cannot grow is distinct from an oversized read."""
        s = self.scenario
        s.offer("historical")
        path = Path(departures.store_path(s.config))
        original = path.read_bytes()
        s.config = replace(s.config, departure_read_cap_bytes=len(original))
        s.now += STEP
        s.restart()
        s.offer()
        self.assertEqual((Totals(1, 1, 1, 1), original), (s.totals(), path.read_bytes()))

    def seed_last_slot(self) -> None:
        s = self.scenario
        for sid in [SID, SID, *(f"other-{index}" for index in range(9))]:
            s.now += STEP
            s.offer(sid)
        self.assertEqual(Totals(11, 11, 11, 11), s.totals())
        self.assertEqual(Totals(2, 2, 2, 2), s.totals(SID))
        s.now += STEP

    def race_dashboards(self, second_sid: str) -> None:
        s = self.scenario
        with self.child(_worker, s.root, "race", s.now, SID) as (first, one):
            self.assertEqual("model entered", self.child_message(one))
            with self.child(_worker, s.root, "race", s.now + 1, second_sid) as (second, two):
                second_event = self.child_message(two)
                one.send("return")
                first.join(WAIT)
                self.assertEqual(0, first.exitcode)
                if second_event == "model entered":
                    two.send("return")
                second.join(WAIT)
                self.assertEqual(0, second.exitcode)

    @unittest.expectedFailure
    def test_two_dashboards_cannot_both_admit_the_last_slot(self) -> None:
        """DRC-5666. Two already-running providers used to spend the last slot twice."""
        s = self.scenario
        self.seed_last_slot()
        self.race_dashboards(SID)
        self.assertEqual((Totals(3, 3, 3, 3), Totals(12, 12, 12, 12)), (s.totals(SID), s.totals()))

    @unittest.expectedFailure
    def test_last_session_slot_is_shared_even_below_the_daily_cap(self) -> None:
        """DRC-5666. The daily cap alone cannot prevent a fourth call for a session."""
        s = self.scenario
        for _ in range(2):
            s.now += STEP
            s.offer()
        s.now += STEP
        self.race_dashboards(SID)
        self.assertEqual(Totals(3, 3, 3, 3), s.totals())

    @unittest.expectedFailure
    def test_last_daily_slot_is_shared_across_different_sessions(self) -> None:
        """DRC-5666. Per-session locks alone cannot prevent a thirteenth call per day."""
        s = self.scenario
        for index in range(11):
            s.now += STEP
            s.offer(f"already-checked-{index}")
        s.now += STEP
        self.race_dashboards("new-session")
        self.assertEqual(Totals(12, 12, 12, 12), s.totals())

    def crash_worker(self, mode: str) -> None:
        s = self.scenario
        with self.child(_worker, s.root, mode, s.now, SID) as (process, _channel):
            process.join(WAIT)
            self.assertEqual(CRASHED, process.exitcode, s.diagnostics)

    @unittest.expectedFailure
    def test_crash_after_spend_before_charge_keeps_the_last_slot_used(self) -> None:
        """DRC-5666. Losing the process must leave its reservation counted."""
        self.seed_last_slot()
        s = self.scenario
        self.crash_worker("before-charge")
        s.now += STEP
        s.restart()
        s.offer()
        self.assertEqual(
            (3, 12, 11, 11),
            (s.totals(SID).calls, s.totals().calls, s.totals().popups, s.totals().visible),
        )

    def unwritable_attempts(self, *, daily: bool) -> Totals:
        s = self.scenario
        Path(departures.store_path(s.config)).mkdir()
        s.attempts(daily=daily)
        return s.totals()

    @unittest.expectedFailure
    def test_unwritable_primary_store_refuses_twenty_distinct_session_attempts(self) -> None:
        """DRC-5666. Main reaches the model on all twenty attempts."""
        self.assertEqual(Totals(0, 0, 0, 0), self.unwritable_attempts(daily=False))

    @unittest.expectedFailure
    def test_unwritable_primary_store_refuses_twenty_distinct_board_attempts(self) -> None:
        """DRC-5666. Main reaches the model on all twenty attempts."""
        self.assertEqual(Totals(0, 0, 0, 0), self.unwritable_attempts(daily=True))

    @unittest.expectedFailure
    def test_publication_contention_and_failed_charge_on_unchanged_evidence(self) -> None:
        """DRC-5666. The #1186 review reproduced this with 16 uncharged calls."""
        s = self.scenario
        s.words = "The evidence stays the same on every transition."
        s.save_intent(SID)
        Path(departures.store_path(s.config)).mkdir()
        with annotation_file.hold_completions(s.config, {SID}, wait=0, make_home=True):
            for _ in range(16):
                s.now += STEP
                s.offer()
        self.assertEqual(Totals(0, 0, 0, 0), s.totals())

    def refuse_indeterminate_store(self, contents: bytes, *, unreadable: bool = False) -> None:
        s = self.scenario
        path = Path(departures.store_path(s.config))
        path.write_bytes(contents)
        native_open = runtime_io.open_regular

        def open_regular(name: Any, **options: Any) -> int:
            if unreadable and Path(name) == path:
                raise PermissionError("synthetic departure read failure")
            return native_open(name, **options)

        with mock.patch.object(runtime_io, "open_regular", open_regular):
            s.offer()
        self.assertEqual((Totals(0, 0, 0, 0), contents), (s.totals(), path.read_bytes()))

    @unittest.expectedFailure
    def test_unreadable_store_is_not_an_empty_budget(self) -> None:
        """DRC-5666. Failed read must preserve the bytes."""
        self.refuse_indeterminate_store(b'{"v":1,"entries":[]}', unreadable=True)

    @unittest.expectedFailure
    def test_truncated_store_is_not_an_empty_budget(self) -> None:
        """DRC-5666. A partial document cannot authorize a charge."""
        self.refuse_indeterminate_store(b'{"v":1,"entries":[')

    @unittest.expectedFailure
    def test_malformed_store_is_not_an_empty_budget(self) -> None:
        """DRC-5666. A parseable but invalid document is also indeterminate."""
        self.refuse_indeterminate_store(b'{"v":1,"entries":"invalid"}')

    @unittest.expectedFailure
    def test_oversized_store_is_not_an_empty_budget(self) -> None:
        """DRC-5666. The read ceiling must fail closed."""
        self.refuse_indeterminate_store(b" " * (self.scenario.config.departure_read_cap_bytes + 1))

    @contextlib.contextmanager
    def file_lock_result(
        self, result: str, *, suffix: str = "compass-departures.json.lock"
    ) -> Iterator[None]:
        native_lock = runtime_io.held_file_lock

        @contextlib.contextmanager
        def lock(path: Any, **options: Any) -> Iterator[str]:
            if str(path).endswith(suffix):
                yield result
            else:
                with native_lock(path, **options) as held:
                    yield held

        with mock.patch.object(runtime_io, "held_file_lock", lock):
            yield

    @unittest.expectedFailure
    def test_busy_admission_lock_refuses_spend(self) -> None:
        """DRC-5666. Main has only a process-local spend guard."""
        with self.file_lock_result(runtime_io.LOCK_BUSY):
            self.scenario.offer()
        self.assertEqual(Totals(0, 0, 0, 0), self.scenario.totals())

    @unittest.expectedFailure
    def test_unsupported_admission_lock_refuses_spend(self) -> None:
        """DRC-5666. The annotation fallback cannot protect a shared budget."""
        with self.file_lock_result(runtime_io.LOCK_UNSUPPORTED):
            self.scenario.offer()
        self.assertEqual(Totals(0, 0, 0, 0), self.scenario.totals())

    def stop(self, action: str) -> str:
        return _stop(self.scenario.app(), action)

    @unittest.expectedFailure
    def test_clear_during_model_keeps_the_charge_but_drops_the_words(self) -> None:
        """DRC-5666. A successful early Clear wins against the first departure."""
        s = self.scenario
        outcomes = []
        s.at_model = lambda: outcomes.append(self.stop("clear"))
        s.offer()
        self.assertEqual((["stored"], Totals(1, 1, 0, 0)), (outcomes, s.totals()))

    @unittest.expectedFailure
    def test_clear_immediately_before_publication_keeps_only_the_charge(self) -> None:
        """DRC-5666. Clear also wins after the model has answered."""
        s = self.scenario
        original = s.lane._departures
        outcomes = []

        def clear_before_write(*args: Any, **kwargs: Any) -> Any:
            rows = original(*args, **kwargs)
            outcomes.append(self.stop("clear"))
            return rows

        with mock.patch.object(s.lane, "_departures", clear_before_write):
            s.offer()
        self.assertEqual((["stored"], Totals(1, 1, 0, 0)), (outcomes, s.totals()))

    def handoff_stop(self, action: str, *, remote: bool = False) -> tuple[list[str], Totals]:
        s = self.scenario
        original = s.lane._raise
        outcomes: list[str] = []

        def stop_before_handoff(*args: Any, **kwargs: Any) -> Any:
            if remote:
                with self.child(_stop_from_second_dashboard, s.root, action, s.now) as (
                    process,
                    channel,
                ):
                    outcomes.append(self.child_message(channel))
                    process.join(WAIT)
                    self.assertEqual(0, process.exitcode)
            else:
                outcomes.append(self.stop(action))
            return original(*args, **kwargs)

        with mock.patch.object(s.lane, "_raise", stop_before_handoff):
            s.offer()
        return outcomes, s.totals()

    @unittest.expectedFailure
    def test_clear_at_notifier_handoff_suppresses_the_popup(self) -> None:
        """DRC-5655. The board has zero departures before the notifier can send."""
        self.assertEqual((["stored"], Totals(1, 1, 0, 0)), self.handoff_stop("clear"))

    @unittest.expectedFailure
    def test_pause_at_notifier_handoff_suppresses_the_popup(self) -> None:
        """DRC-5655. Pause can win even after a departure exists."""
        self.assertEqual((["stored"], Totals(1, 1, 0, 1)), self.handoff_stop("pause"))

    @unittest.expectedFailure
    def test_unasked_off_at_notifier_handoff_suppresses_the_popup(self) -> None:
        """DRC-5655. Revoking the grant has the same handoff ordering."""
        self.assertEqual((["stored"], Totals(1, 1, 0, 1)), self.handoff_stop("off"))

    @unittest.expectedFailure
    def test_another_dashboard_can_clear_a_pending_popup(self) -> None:
        """DRC-5655. The second dashboard has its own lane and shares the store."""
        self.assertEqual((["stored"], Totals(1, 1, 0, 0)), self.handoff_stop("clear", remote=True))

    @unittest.expectedFailure
    def test_another_dashboard_can_pause_a_pending_popup(self) -> None:
        """DRC-5655. A process-local stop misses the other dashboard's pending popup."""
        self.assertEqual((["stored"], Totals(1, 1, 0, 1)), self.handoff_stop("pause", remote=True))

    @unittest.expectedFailure
    def test_another_dashboard_can_turn_off_a_pending_popup(self) -> None:
        """DRC-5655. Revocation must be observed from either dashboard."""
        self.assertEqual((["stored"], Totals(1, 1, 0, 1)), self.handoff_stop("off", remote=True))

    def test_clear_works_on_unsupported_locks_with_unasked_off(self) -> None:
        s = self.scenario
        s.config = replace(s.config, unasked_enabled=False)
        s.save_intent(SID)
        # The annotation store keeps its existing unsupported-filesystem behavior.
        with mock.patch.object(
            runtime_io,
            "held_file_lock",
            lambda *_a, **_k: contextlib.nullcontext(runtime_io.LOCK_UNSUPPORTED),
        ):
            self.assertEqual("stored", _stop(s.app(attach=False), "clear"))
        entry = annotation_file.find(annotation_file.load(s.config), HARNESS, SID)
        self.assertFalse(entry and entry["revisions"])
        self.assertEqual(Totals(0, 0, 0, 0), s.totals())

    def while_notifier_stuck(self, s: _Scenario, action: Callable[[], Any]) -> Any:
        entered, release = Event(), Event()

        def wait_at_notifier() -> None:
            entered.set()
            if not release.wait(WAIT):
                raise TimeoutError("test did not release the notifier")

        s.at_notifier = wait_at_notifier
        with ThreadPoolExecutor(2) as pool:
            publishing = pool.submit(s.offer)
            try:
                self.assertTrue(entered.wait(WAIT), s.diagnostics)
                operation = pool.submit(action)
                # Allow one second of scheduling slack on the five-second deadline.
                return operation.result(timeout=6)
            finally:
                release.set()
                publishing.result(timeout=WAIT)

    def test_clear_pause_and_off_return_while_the_notifier_is_stuck(self) -> None:
        for action in ("clear", "pause", "off"):
            with self.subTest(action=action):
                self.scenario = s = self.new_scenario()
                self.assertEqual(
                    "stored", self.while_notifier_stuck(s, functools.partial(self.stop, action))
                )
                totals = s.totals()
                self.assertEqual(
                    (1, 1, 0 if action == "clear" else 1),
                    (totals.calls, totals.charges, totals.visible),
                )

    def stopped_before_delivery(self, action: str) -> Totals:
        s = self.scenario
        self.assertEqual(
            "stored", self.while_notifier_stuck(s, functools.partial(self.stop, action))
        )
        return s.totals()

    @unittest.expectedFailure
    def test_clear_drops_a_stalled_popup(self) -> None:
        """DRC-5655. A notifier that wakes after Clear must not deliver withdrawn words."""
        self.assertEqual(Totals(1, 1, 0, 0), self.stopped_before_delivery("clear"))

    @unittest.expectedFailure
    def test_pause_drops_a_stalled_popup(self) -> None:
        """DRC-5655. Returning from Pause is also a delivery boundary."""
        self.assertEqual(Totals(1, 1, 0, 1), self.stopped_before_delivery("pause"))

    @unittest.expectedFailure
    def test_unasked_off_drops_a_stalled_popup(self) -> None:
        """DRC-5655. A timed-out handoff cannot send when the notifier wakes."""
        self.assertEqual(Totals(1, 1, 0, 1), self.stopped_before_delivery("off"))

    def test_unrelated_annotation_save_completes_while_notifier_is_blocked(self) -> None:
        s = self.scenario
        self.while_notifier_stuck(s, lambda: s.save_intent("unrelated"))
        self.assertIsNotNone(
            annotation_file.find(annotation_file.load(s.config), HARNESS, "unrelated")
        )
        self.assertEqual(Totals(1, 1, 1, 1), s.totals())

    def snapshot_after_crash_and_restart(self, mode: str) -> tuple[Totals, Totals]:
        s = self.scenario
        s.words = RESTART_WORDS
        self.crash_worker(mode)
        before = s.totals()
        s.now += STEP
        s.restart()
        s.offer()
        return before, s.totals()

    @unittest.expectedFailure
    def test_crash_after_commit_before_handoff_does_not_respend(self) -> None:
        """DRC-5655. Carry the evidence identity across the commit-to-popup gap."""
        expected = Totals(1, 1, 0, 1)
        self.assertEqual(
            (expected, expected), self.snapshot_after_crash_and_restart("before-handoff")
        )

    @unittest.expectedFailure
    def test_crash_at_notifier_entry_does_not_retry_a_popup(self) -> None:
        """DRC-5655. An interrupted handoff can leave a board row without a popup."""
        expected = Totals(1, 1, 0, 1)
        self.assertEqual((expected, expected), self.snapshot_after_crash_and_restart("at-notifier"))

    @unittest.expectedFailure
    def test_crash_after_delivery_does_not_spend_or_alert_again(self) -> None:
        """DRC-5655. The outcome write is after delivery and can be lost."""
        expected = Totals(1, 1, 1, 1)
        self.assertEqual(
            (expected, expected), self.snapshot_after_crash_and_restart("after-delivery")
        )

    @unittest.expectedFailure
    def test_quiet_hours_departure_is_remembered_after_restart(self) -> None:
        """DRC-5655. A departure committed in quiet hours has the same evidence identity."""
        s = self.scenario
        s.words = RESTART_WORDS
        with mock.patch.object(notifications, "is_quiet_hours", return_value=True):
            s.offer()
            s.now += STEP
            s.restart()
            s.offer()
        self.assertEqual(Totals(1, 1, 0, 1), s.totals())

    def obsolete_sidecar_cases(self, *, restart: bool) -> list[Totals]:
        outcomes = []
        for contents in (None, b"{", b"x" * 64, b"x" * 34_000):
            s = self.new_scenario()
            s.words = RESTART_WORDS
            if restart:
                s.offer()
                s.now += STEP
                s.restart()
            path = Path(s.config.state_home) / "compass-unasked-dispatches"
            if contents is None:
                path.mkdir()
            else:
                path.write_bytes(contents)
            s.offer()
            outcomes.append(s.totals())
            if contents is None:
                self.assertTrue(path.is_dir())
            else:
                self.assertEqual(contents, path.read_bytes())
        return outcomes

    def test_obsolete_popup_sidecar_is_ignored_and_left_untouched(self) -> None:
        self.assertEqual([Totals(1, 1, 1, 1)] * 4, self.obsolete_sidecar_cases(restart=False))

    @unittest.expectedFailure
    def test_obsolete_sidecar_cannot_make_unchanged_evidence_spend_after_restart(self) -> None:
        """DRC-5655. Truncated, oversized and non-hex sidecars never authorize spend."""
        self.assertEqual([Totals(1, 1, 1, 1)] * 4, self.obsolete_sidecar_cases(restart=True))

    def handoff_io(self, target: str, *, lock_result: str = runtime_io.LOCK_BUSY) -> Totals:
        s = self.scenario
        path = Path(
            annotation_locks.store_path(s.config)
            if target == "annotation"
            else departures.store_path(s.config)
        )
        original = s.lane._raise
        native_open = runtime_io.open_regular
        failed = False

        def fault_once(name: Any, **options: Any) -> int:
            nonlocal failed
            if Path(name) == path and not failed:
                failed = True
                raise PermissionError("transient post-commit read failure")
            return native_open(name, **options)

        def handoff(*args: Any, **kwargs: Any) -> Any:
            if target == "lock":
                with self.file_lock_result(lock_result):
                    return original(*args, **kwargs)
            with mock.patch.object(runtime_io, "open_regular", fault_once):
                return original(*args, **kwargs)

        with mock.patch.object(s.lane, "_raise", handoff):
            s.offer()
        return s.totals()

    def test_transient_departure_reread_cannot_lose_a_committed_popup(self) -> None:
        self.assertEqual(Totals(1, 1, 1, 1), self.handoff_io("departure"))

    def test_transient_annotation_reread_cannot_lose_a_committed_popup(self) -> None:
        self.assertEqual(Totals(1, 1, 1, 1), self.handoff_io("annotation"))

    def test_departure_lock_busy_only_at_handoff_cannot_lose_the_popup(self) -> None:
        self.assertEqual(Totals(1, 1, 1, 1), self.handoff_io("lock"))

    def test_departure_lock_unsupported_only_at_handoff_cannot_lose_the_popup(self) -> None:
        self.assertEqual(
            Totals(1, 1, 1, 1), self.handoff_io("lock", lock_result=runtime_io.LOCK_UNSUPPORTED)
        )

    def test_a_legacy_departure_survives_a_new_charge(self) -> None:
        s = self.scenario
        s.offer()
        old = departures.load(s.config)
        self.assertEqual(Totals(1, 1, 1, 1), s.totals())
        s.now += STEP
        s.restart()
        s.offer()
        self.assertEqual(Totals(2, 2, 2, 2), s.totals())
        self.assertIn(old[0], departures.load(s.config))

    @unittest.expectedFailure
    def test_unchanged_evidence_stays_checked_when_its_visible_row_ages_out(self) -> None:
        """DRC-5655. New departures must never evict an eligible intent's identity."""
        s = self.scenario
        s.config = replace(s.config, departure_max_entries=2)
        s.restart()
        s.words = "The target evidence stays the same while unrelated rows arrive."
        s.offer()
        for sid in ("other-one", "other-two"):
            s.now += STEP
            s.offer(sid)
        self.assertEqual(0, s.totals(SID).visible)
        self.assertIsNotNone(annotation_file.find(annotation_file.load(s.config), HARNESS, SID))
        s.now += STEP
        s.restart()
        s.offer()
        self.assertEqual(
            (1, 1, 0), (s.totals(SID).calls, s.totals(SID).popups, s.totals(SID).visible)
        )

    def test_public_departure_has_only_the_legacy_fields(self) -> None:
        s = self.scenario
        s.offer()
        (row,) = departures.published(departures.load(s.config), HARNESS, SID)
        self.assertEqual(
            {
                "harness",
                "sid",
                "at",
                "constraint",
                "clause",
                "reading",
                "evidence",
                "revision",
                "cutoff",
                "cutoff_text",
                "follow_up",
            },
            set(row),
        )


class UnaskedFailedOutputReplayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = failure_fixture.TheLaneIsHandedFailuresAndNothingElse()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        root = Path(self.fixture.temp.name)
        self.prompts = _EventLog(root / "prompts")
        self.popups = _EventLog(root / "popups")
        self.enterContext(mock.patch.object(self.fixture, "prompts", self.prompts))
        self.enterContext(mock.patch.object(self.fixture, "popups", self.popups))
        self.facts = [failure_fixture.WORDS, failure_fixture._report("bad", "failed", 4_200.0)]
        self.tails = {"call-bad": failure_fixture.TAIL}
        self.answer = {
            "goal": {"result": "departure", "cites": [2], "detail": "The retry check failed."}
        }

    def lane(self) -> unasked.Lane:
        # The existing fixture substitutes default tails for a falsey mapping.
        return self.fixture._lane(self.facts, self.answer, tails=self.tails)

    def poll(self, lane: unasked.Lane, *, now: float) -> None:
        with mock.patch.object(failure_fixture, "NOW", now):
            self.fixture._consider(lane)

    def totals(self) -> Totals:
        fixture = self.fixture
        stored = departures.load(fixture.config)
        return Totals(
            len(self.prompts.read()),
            departures.counts(stored, HARNESS, "s-1", since=0)[1],
            len(self.popups.read()),
            len(departures.published(stored, HARNESS, "s-1")),
        )

    def test_live_tail_loss_is_not_new_work(self) -> None:
        lane = self.lane()
        self.poll(lane, now=5_000)
        self.tails["unrelated"] = "No output for the failed check."
        del self.tails["call-bad"]
        self.poll(lane, now=6_601)
        self.assertEqual(Totals(1, 1, 1, 1), self.totals())

    def test_live_tail_edits_alone_do_not_trigger_a_new_call(self) -> None:
        lane = self.lane()
        self.poll(lane, now=5_000)
        for index in range(3):
            self.tails["call-bad"] = f"Changed failed-output tail {index}"
            self.poll(lane, now=6_601 + index * STEP)
        self.assertEqual(Totals(1, 1, 1, 1), self.totals())

    def test_a_changed_failed_tail_is_sent_after_restart(self) -> None:
        self.poll(self.lane(), now=5_000)
        self.fixture.state = build_runtime_state(self.fixture.config, started=6_601)
        self.tails["call-bad"] = "Changed failed-output tail after restart"
        self.poll(self.lane(), now=6_601)
        self.assertEqual(Totals(2, 2, 2, 2), self.totals())
        self.assertIn(self.tails["call-bad"], self.prompts.read()[-1])

    @unittest.expectedFailure
    def test_durable_evidence_match_then_loss_of_an_entry_does_not_spend(self) -> None:
        """DRC-5655. Restore the live evidence comparison after a durable match."""
        self.poll(self.lane(), now=5_000)
        self.fixture.state = build_runtime_state(self.fixture.config, started=6_601)
        lane = self.lane()
        self.poll(lane, now=6_601)
        self.facts.pop()
        self.poll(lane, now=8_202)
        self.assertEqual(Totals(1, 1, 1, 1), self.totals())
