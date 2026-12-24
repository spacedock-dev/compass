"""Summary jobs use recorded replies and a budget independent of Analyze."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import (
    guarded_model,
    lane_permission,
    model_runners,
    reading_jobs,
    reading_policy,
    reading_route,
    reading_slot,
    reading_wording,
    session_source,
    session_summary,
    summary_jobs,
    summary_source,
    summary_store,
    supervise,
)
from compass_runtime import (
    io as runtime_io,
)

from .support import make_runtime
from .test_claude_checks import Transcript
from .test_session_summary import Replies, entry

if TYPE_CHECKING:
    from collections.abc import Callable

# How long a test waits for a job step that happens at once on an idle runner, and how long a
# fake holds a step the test releases: longer, so a step that blocks fails the wait instead.
WAIT_SEC = 30.0
HOLD_SEC = 2 * WAIT_SEC


def wait_job(application: Any, harness: str, sid: str, *, timeout: float) -> None:
    job = application.state.summary_jobs[f"{harness}:{sid}"]
    job.thread.join(timeout)
    if job.thread.is_alive():
        raise TimeoutError("Summary job did not finish")


class _SummaryCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.config, self.state = make_runtime(
            state_home=self.home.name, state_dir=Path(self.home.name)
        )
        patcher = mock.patch.object(supervise, "_SHUTDOWN", threading.Event())
        patcher.start()
        self.addCleanup(patcher.stop)


class APersonKeepsTheirSummary(_SummaryCase):
    def test_a_person_can_cancel_their_utf8_job_under_a_non_utf8_system_locale(self) -> None:
        application: Any = SimpleNamespace(config=self.config, state=self.state)
        self.state.summary_jobs["claude:s1"] = summary_jobs.Job(
            "mine", "claude", "s1", 100.0, "模型", 0, 1
        )
        marker = summary_jobs._marker(self.config, "claude", "s1")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{"id":"mine","state":"running","destination":"模型"}', encoding="utf-8")
        fdopen = os.fdopen

        def locale_read(fd: int, mode: str = "r", **kwargs: Any) -> Any:
            if "b" not in mode:
                kwargs.setdefault("encoding", "ascii")
            return fdopen(fd, mode, **kwargs)

        with (
            mock.patch.object(os, "fdopen", locale_read),
            mock.patch.object(summary_jobs, "_publish"),
        ):
            self.assertTrue(summary_jobs.cancel(application, "claude", "s1", expected_job="mine"))
        self.assertEqual("stopping", json.loads(marker.read_text(encoding="utf-8"))["state"])

    def test_a_person_starting_after_another_save_spends_no_call_or_notice(self) -> None:
        application: Any = SimpleNamespace(
            config=self.config, state=self.state, clock=lambda: 100.0
        )
        with (
            mock.patch.object(summary_store, "get", return_value=object()),
            mock.patch.object(lane_permission, "note") as notice,
            mock.patch.object(threading.Thread, "start") as start,
        ):
            status, answer = summary_jobs.start_source(
                application, "unused", "claude", "s1", action="start"
            )
        self.assertEqual((409, "summary-exists"), (status, answer["reason"]))
        notice.assert_not_called()
        start.assert_not_called()

    def test_a_person_cancelling_an_old_job_cannot_stop_its_replacement(self) -> None:
        application: Any = SimpleNamespace(config=self.config, state=self.state)
        with (
            mock.patch.object(summary_jobs, "published", return_value={"id": "replacement"}),
            mock.patch.object(summary_jobs, "_stop") as stop,
        ):
            self.assertFalse(summary_jobs.cancel(application, "claude", "s1", expected_job="old"))
        stop.assert_not_called()

    def test_a_person_cannot_cancel_a_durable_replacement_even_if_this_dashboard_remembers_old_work(
        self,
    ) -> None:
        application: Any = SimpleNamespace(config=self.config, state=self.state)
        marker = summary_jobs._marker(self.config, "claude", "s1")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"id": "replacement", "state": "running"}))
        with (
            mock.patch.object(summary_jobs, "published", return_value={"id": "old"}),
            mock.patch.object(summary_jobs, "_publish"),
        ):
            self.assertFalse(summary_jobs.cancel(application, "claude", "s1", expected_job="old"))
        self.assertEqual("running", json.loads(marker.read_text())["state"])


class SummaryDisclosureTest(unittest.TestCase):
    def test_names_every_fact_sent_in_plain_words(self) -> None:
        text = summary_jobs.disclosure("Anthropic")
        for fact in (
            "Sends to Anthropic through your Claude Code",
            "at most 16 KB at a time",
            "your messages",
            "text relayed in your turn",
            "the agent's replies",
            "test and build names with their result (failed, passed or not recorded)",
            "the paths of files written",
            "Titles of earlier parts go along as context",
            "sent again for its opening line",
            "Long messages can continue across parts within the job limits.",
            "redacted",
            "No command, file or other tool output is sent",
            "Turn off summaries stops these calls; Turn summaries on restores them.",
        ):
            self.assertIn(fact, text)
        # The usability review read these as jargon.
        for word in ("lede", "admits none", "display paths"):
            self.assertNotIn(word, text)
        self.assertIn("a destination Compass cannot name", summary_jobs.disclosure(""))


class SummaryGrantTest(_SummaryCase):
    def test_summary_off_survives_restart_without_changing_reading_or_goal_answers(self) -> None:
        lane_permission.note(
            self.config,
            kind="goal",
            provider="codex",
            destination="OpenAI",
            content=4,
            tool_output="",
            now=100.0,
        )
        before = reading_policy.status(self.config, now=100.0)
        self.assertTrue(lane_permission.summary_status(self.config, now=100.0)["consent"])
        lane_permission.set_summary_consent(self.config, False, now=101.0)
        restarted, _ = make_runtime(state_home=self.home.name, state_dir=Path(self.home.name))
        self.assertEqual(
            "summaries-off", lane_permission.summary_status(restarted, now=102.0)["reason"]
        )
        self.assertEqual(before, reading_policy.status(restarted, now=100.0))
        lane_permission.set_summary_consent(restarted, True, now=103.0)
        self.assertEqual(before, reading_policy.status(restarted, now=100.0))

    def test_turning_on_an_already_on_summary_does_not_revoke_a_running_grant(self) -> None:
        initial = lane_permission.summary_status(self.config, now=100.0)
        notice = lane_permission.note(
            self.config,
            kind="summary",
            provider="claude",
            destination="Anthropic",
            content=1,
            tool_output="",
            now=100.0,
        )
        answer = lane_permission.set_summary_consent(self.config, True, now=101.0)
        self.assertEqual(initial.get("generation", 0), answer.get("generation", 0))
        self.assertEqual(notice, answer["notices"]["summary"]["claude"])

    def test_idempotent_summary_receipts_and_separate_rolling_cap(self) -> None:
        config = dataclasses.replace(self.config, session_summary_rolling_cap=2)
        for receipt in ("one", "one", "two", "two"):
            self.assertEqual(
                "", lane_permission.reserve_summary(config, now=100.0, receipt=receipt)["reason"]
            )
        self.assertEqual(
            "daily-cap",
            lane_permission.reserve_summary(config, now=101.0, receipt="three")["reason"],
        )
        self.assertEqual(2, lane_permission.summary_status(config, now=101.0)["used"])
        self.assertEqual(0, reading_policy.status(config, now=101.0)["used"])
        self.assertEqual(86500.0, lane_permission.summary_status(config, now=101.0)["retry_at"])
        self.assertEqual(
            "", lane_permission.reserve_summary(config, now=86501.0, receipt="four")["reason"]
        )

    def test_summary_notice_is_independent_of_readings_and_repeats_for_destination_or_content(
        self,
    ) -> None:
        args: dict[str, Any] = {
            "kind": "summary",
            "provider": "claude",
            "destination": "Anthropic",
            "content": 1,
            "tool_output": "",
            "now": 100.0,
        }
        self.assertIsNotNone(lane_permission.note(self.config, **args))
        self.assertIsNone(lane_permission.note(self.config, **args))
        reading_policy.set_consent(self.config, False, now=101.0)
        # Model calls paused refuses summaries too, so nothing new is due, and the pause
        # clears the record: Resume shows the notice again on the next call.
        self.assertIsNone(
            lane_permission.note(self.config, **{**args, "destination": "gateway.example"})
        )
        reading_policy.resume(self.config, now=101.5)
        self.assertIsNotNone(lane_permission.note(self.config, **args))
        self.assertIsNone(lane_permission.note(self.config, **args))
        self.assertIsNotNone(
            lane_permission.note(self.config, **{**args, "destination": "gateway.example"})
        )
        self.assertIsNotNone(
            lane_permission.note(
                self.config, **{**args, "destination": "gateway.example", "content": 2}
            )
        )

    def test_run_disabled_refuses_summary_charge(self) -> None:
        answer = lane_permission.reserve_summary(
            dataclasses.replace(self.config, model_calls_disabled=True), now=100.0, receipt="one"
        )
        self.assertEqual("run-disabled", answer["reason"])
        self.assertEqual(0, lane_permission.summary_status(self.config, now=100.0)["used"])


class SummaryJobTest(_SummaryCase):
    def setUp(self) -> None:
        super().setUp()
        self.jobs = summary_jobs
        self.application: Any = type("Application", (), {})()
        self.application.config = dataclasses.replace(self.config, session_summary_window_bytes=150)
        self.config = self.application.config
        self.application.state = self.state
        self.application.clock = lambda: 100.0
        self.application.diagnostic_sink = lambda _: None
        self.application.collect_json = lambda **_: (0, b"{}")
        self.entries = tuple(
            entry(n, words="Request " + str(n) + " " + "x" * 100) for n in range(1, 4)
        )
        self.coverage = session_source.SourceCoverage(True, None, 0, 100, (), "read", "read")
        self.page = session_source.SourcePage(
            "ok",
            "claude",
            "s1",
            self.entries,
            self.coverage,
            snapshot=session_source.SourceSnapshot(
                (1, 2, 100, 4),
                100,
                "a" * 64,
                tuple((e.fact_id, e.fingerprint, e.at) for e in self.entries),
                {},
                (),
                session_source.SourceCursor("identity", ()),
            ),
        )

    def run_job(self, model: Any = None) -> Any:
        code, answer = self.jobs.start(
            self.application,
            self.page,
            action="rerun",
            model=model or Replies(),
            destination="Anthropic",
        )
        self.assertEqual(202, code, answer)
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        return answer

    def test_another_dashboard_stop_between_collection_check_and_progress_is_preserved(
        self,
    ) -> None:
        path = Path(self.home.name) / "session.jsonl"
        transcript = Transcript(path.parent)
        transcript.prompt("Inspect the parser")
        transcript.save(path)
        for action, reason in (
            ("cancel", "cancelled"),
            ("delete", "deleted"),
            ("discard", "discarded"),
        ):
            with self.subTest(action=action):
                summary_store.delete(self.config, "claude", "root")
                _, other_state = make_runtime(
                    state_home=self.home.name, state_dir=Path(self.home.name)
                )
                other = SimpleNamespace(
                    config=self.config,
                    state=other_state,
                    clock=self.application.clock,
                    collect_json=lambda **_: (0, b"{}"),
                    diagnostic_sink=lambda _: None,
                )
                collect = summary_source.collect
                durable: list[str] = []

                def interleaved(
                    *args: Any,
                    action: str = action,
                    other: Any = other,
                    collect: Any = collect,
                    durable: list[str] = durable,
                    **kwargs: Any,
                ) -> Any:
                    progress = kwargs["progress"]

                    def stop_then_progress(page: session_source.SourcePage, used: int) -> None:
                        getattr(self.jobs, action)(other, "claude", "root")
                        marker = self.jobs._marker(self.config, "claude", "root")
                        durable.append(json.loads(marker.read_text())["reason"])
                        progress(page, used)
                        durable.append(json.loads(marker.read_text())["reason"])

                    kwargs["progress"] = stop_then_progress
                    return collect(*args, **kwargs)

                model = Replies()
                with (
                    mock.patch.object(summary_source, "collect", side_effect=interleaved),
                    mock.patch.object(self.jobs, "ClaudeSummaryModel", return_value=model),
                    mock.patch.object(reading_route, "destination", return_value="Anthropic"),
                ):
                    code, answer = self.jobs.start_source(
                        self.application, str(path), "claude", "root", action="start"
                    )
                    self.assertEqual(202, code, answer)
                    wait_job(self.application, "claude", "root", timeout=WAIT_SEC)
                self.assertEqual([reason, reason], durable)
                self.assertEqual([], model.prompts)
                self.assertIsNone(summary_store.get(self.config, "claude", "root"))
                job = self.jobs.published(self.application, "claude", "root")
                assert job is not None
                self.assertEqual("cancelled", job["state"])
                self.assertEqual(reason, job["reason"])
                self.assertEqual(0, job["attempts"])

    def assert_finished_prefix(self, summary: Any) -> None:
        """The first part's phases are kept and every later entry is named as a gap.

        The stored snapshot covers the whole read, so a prefix without the gap would compare
        as unchanged while lacking its newest entries.
        """
        first, *rest = summary.blocks
        self.assertTrue(first.phases)
        self.assertTrue(rest)
        self.assertTrue(all(block.reason for block in rest))
        self.assertEqual(self.entries[-1].fact_id, rest[-1].last)
        self.assertEqual(len(self.entries), sum(block.entries for block in summary.blocks))

    def test_first_run_notices_once_and_charges_each_part_without_analyze(self) -> None:
        first = self.run_job()
        self.assertEqual("summary", first["notice"]["kind"])
        stored = summary_store.get(self.config, "claude", "s1")
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(3, len(stored.summary.blocks))
        self.assertEqual(4, lane_permission.summary_status(self.config, now=100.0)["used"])
        self.assertEqual(0, reading_policy.status(self.config, now=100.0)["used"])
        self.assertNotIn("notice", self.run_job())

    def test_old_excerpt_notice_is_renewed_before_sending_message_fragments(self) -> None:
        self.assertIsNotNone(
            lane_permission.note(
                self.config,
                kind="summary",
                provider="claude",
                destination="Anthropic",
                content=1,
                tool_output="",
                now=99.0,
            )
        )
        first = self.run_job()
        self.assertEqual(2, first["notice"]["content"])
        self.assertNotIn("notice", self.run_job())

    def test_pausing_before_each_part_sends_no_more_session_text(self) -> None:
        for part in range(1, 5):
            with self.subTest(part=part):
                reading_policy.set_consent(self.config, True, now=100.0)
                replies = Replies()

                def pause(*, stop_at: int = part, **_: Any) -> tuple[int, bytes]:
                    current = self.state.summary_jobs.get("claude:s1")
                    if current is not None and current.attempts == stop_at:
                        reading_policy.set_consent(self.config, False, now=100.0)
                    return 0, b"{}"

                self.application.collect_json = pause
                self.run_job(replies)
                self.assertEqual(part - 1, len(replies.prompts))
                self.assertEqual("model-calls-paused", self.state.summary_jobs["claude:s1"].reason)

    def test_cancel_keeps_finished_parts_and_rejects_inflight_reply(self) -> None:
        entered, release = threading.Event(), threading.Event()
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            if replies.prompts:
                entered.set()
                self.assertTrue(release.wait(HOLD_SEC))
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        try:
            self.assertTrue(self.jobs.cancel(self.application, "claude", "s1"))
        finally:
            release.set()
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        stored = summary_store.get(self.config, "claude", "s1")
        assert stored is not None
        self.assert_finished_prefix(stored.summary)
        job = self.jobs.published(self.application, "claude", "s1")
        assert job is not None
        self.assertEqual(("cancelled", [1]), (job["reason"], job["finished_parts"]))

    def test_stop_after_the_terminal_state_leaves_the_session_startable(self) -> None:
        # The window between `_run` writing a terminal state and its finally removing the
        # marker: a Cancel or Delete there must not put the finished job back in flight.
        for stop in ("cancel", "delete"):
            with self.subTest(stop=stop):
                self.state.summary_jobs.pop("claude:s1", None)
                real_marker = summary_jobs._marker
                landed: list[object] = []

                def marker(
                    config: Any,
                    harness: str,
                    sid: str,
                    *,
                    act: str = stop,
                    landed: list[object] = landed,
                    real_marker: Callable[[Any, str, str], Path] = real_marker,
                ) -> Path:
                    job = self.state.summary_jobs.get(f"{harness}:{sid}")
                    if not landed and job is not None and job.state not in summary_jobs.ACTIVE:
                        landed.append(None)
                        landed[0] = (
                            summary_jobs.cancel(self.application, harness, sid)
                            if act == "cancel"
                            else summary_jobs.delete(self.application, harness, sid)
                        )
                    return real_marker(config, harness, sid)

                with mock.patch.object(summary_jobs, "_marker", side_effect=marker):
                    self.run_job()
                self.assertTrue(landed)
                if stop == "cancel":
                    self.assertFalse(landed[0])
                job = self.state.summary_jobs["claude:s1"]
                self.assertNotIn(job.state, summary_jobs.ACTIVE)
                code, answer = self.jobs.start(
                    self.application,
                    self.page,
                    action="rerun",
                    model=Replies(),
                    destination="Anthropic",
                )
                self.assertEqual(202, code, answer)
                wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)

    def test_off_then_on_does_not_allow_a_late_reply(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return Replies()(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        lane_permission.set_summary_consent(self.config, False, now=101.0)
        lane_permission.set_summary_consent(self.config, True, now=102.0)
        release.set()
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))
        job = self.jobs.published(self.application, "claude", "s1")
        assert job is not None
        self.assertEqual("grant-changed", job["reason"])

    def test_plan_refuses_before_any_call_or_charge(self) -> None:
        self.application.config = dataclasses.replace(self.config, session_summary_max_calls=1)
        model = Replies()
        code, answer = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(422, code)
        self.assertEqual("planned_calls", answer["reason"])
        self.assertEqual([], model.prompts)
        self.assertIn("largest_read", answer)
        self.assertEqual(0, lane_permission.summary_status(self.config, now=100.0)["used"])

    def test_incremental_callback_keeps_the_existing_producer_result(self) -> None:
        results: list[Any] = []
        prior = session_summary.summarize(
            self.entries,
            self.coverage,
            "claude",
            config=self.config,
            model=Replies(),
            clock=lambda: 0.0,
        )
        result = session_summary.summarize(
            self.entries,
            self.coverage,
            "claude",
            config=self.config,
            model=Replies(),
            clock=lambda: 0.0,
            on_part=lambda summary, part, parts: results.append((summary, part, parts)),
        )
        self.assertEqual(prior, result)
        self.assertEqual([0, 1, 2, 3, 4], [r[1] for r in results])
        self.assertTrue(all(r[2] == 4 for r in results))

    def test_delete_rejects_inflight_reply_and_keeps_the_store_empty(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return Replies()(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        self.jobs.delete(self.application, "claude", "s1")
        release.set()
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))
        self.assertEqual("deleted", self.state.summary_jobs["claude:s1"].reason)

    def test_discard_stops_a_job_in_flight_and_names_the_reason(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return Replies()(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        # Nothing was stored and a job was: stopped, which `absent` alone would not say.
        self.assertEqual("stopped", self.jobs.discard(self.application, "claude", "s1"))
        release.set()
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))
        job = self.state.summary_jobs["claude:s1"]
        self.assertEqual(("discarded", "cancelled"), (job.reason, job.state))

    def test_discard_deletes_one_sessions_summary_and_no_other(self) -> None:
        self.run_job()
        other = summary_store.get(self.config, "claude", "s1")
        assert other is not None
        assert self.page.snapshot is not None
        self.assertEqual(
            "stored",
            summary_store.put(
                self.config,
                "claude",
                "s2",
                other.summary,
                self.page.snapshot,
                made_at=100.0,
                model_stamp="synthetic-model",
            ),
        )
        self.assertEqual("deleted", self.jobs.discard(self.application, "claude", "s1"))
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))
        self.assertIsNotNone(summary_store.get(self.config, "claude", "s2"))
        # Nothing stored and no job to stop: absent, never stopped.
        self.assertEqual("absent", self.jobs.discard(self.application, "claude", "s1"))

    def test_revoke_between_parts_keeps_finished_prefix_and_makes_no_next_call(self) -> None:
        replies = Replies()
        real_put = summary_store.put

        def put(*args: Any, **kwargs: Any) -> str:
            result = real_put(*args, **kwargs)
            lane_permission.set_summary_consent(self.config, False, now=101.0)
            return result

        with mock.patch.object(summary_store, "put", side_effect=put):
            self.run_job(replies)
        stored = summary_store.get(self.config, "claude", "s1")
        assert stored is not None
        self.assert_finished_prefix(stored.summary)
        self.assertEqual(1, len(replies.prompts))
        self.assertEqual("summaries-off", self.state.summary_jobs["claude:s1"].reason)

    def test_cap_stops_before_next_part_and_keeps_completed_parts(self) -> None:
        self.config = dataclasses.replace(self.config, session_summary_rolling_cap=1)
        self.application.config = self.config
        replies = Replies()
        self.run_job(replies)
        stored = summary_store.get(self.config, "claude", "s1")
        assert stored is not None
        self.assert_finished_prefix(stored.summary)
        self.assertEqual("daily-cap", self.state.summary_jobs["claude:s1"].reason)
        self.assertEqual(1, len(replies.prompts))
        # The producer's final result is saved after the cap stopped it, not only the prefix.
        job = self.state.summary_jobs["claude:s1"]
        self.assertIn(job.parts, job.finished_parts)
        self.assertEqual("refused", stored.summary.reason)

    def test_restart_reports_finished_parts_without_resuming(self) -> None:
        entered, release = threading.Event(), threading.Event()
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            if replies.prompts:
                entered.set()
                self.assertTrue(release.wait(HOLD_SEC))
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        directory = self.config.state_dir / self.jobs.MARKER_DIR
        path = next(directory.glob("*.json"))
        marker = json.loads(path.read_text())
        try:
            self.jobs.cancel(self.application, "claude", "s1")
        finally:
            release.set()
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        marker["pid"] = 999999
        path.write_text(json.dumps(marker))
        _, restarted = make_runtime(state_home=self.home.name, state_dir=Path(self.home.name))
        self.application.state = restarted
        self.assertEqual(1, self.jobs.recover(self.application, alive=lambda _: False))
        answer = self.jobs.published(self.application, "claude", "s1")
        assert answer is not None
        self.assertEqual(
            ("interrupted", "interrupted", [1]),
            (answer["state"], answer["reason"], answer["finished_parts"]),
        )
        self.assertEqual(0, self.jobs.recover(self.application, alive=lambda _: False))
        stored = summary_store.get(self.config, "claude", "s1")
        assert stored is not None
        self.assert_finished_prefix(stored.summary)
        self.assertEqual(2, lane_permission.summary_status(self.config, now=100.0)["used"])

    def test_bytes_and_seconds_plans_refuse_before_spending(self) -> None:
        for bound in ({"session_summary_max_bytes_sent": 1}, {"session_summary_max_seconds": 1.0}):
            self.application.config = dataclasses.replace(self.config, **bound)
            replies = Replies()
            code, answer = self.jobs.start(
                self.application, self.page, action="start", model=replies, destination="Anthropic"
            )
            self.assertEqual(422, code)
            self.assertIn(answer["reason"], {"planned_bytes", "planned_seconds"})
            self.assertEqual([], replies.prompts)
        self.assertEqual(0, lane_permission.summary_status(self.config, now=100.0)["used"])

    def test_analyze_and_summary_run_on_same_session_with_independent_slots(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return Replies()(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        analyze = reading_slot.start_job(
            self.config, "claude:s1", provider="claude", label="Claude", now=100.0
        )
        assert analyze is not None

        def compose(hooks: Any) -> Any:
            guarded = guarded_model.GuardedModel(
                self.config,
                lambda *_args, **_kw: ("recorded", "ok"),
                lambda: 100.0,
                provider="claude",
                destination="Anthropic",
                before_reserve=hooks.before_reserve,
                on_reserved=hooks.reserved,
            )
            guarded("synthetic", output_cap_bytes=100)
            return None, reading_wording.WITHHELD_INTERRUPTED, True

        try:
            thread = reading_jobs.launch(self.application, analyze, compose)
            thread.join(WAIT_SEC)
            self.assertFalse(thread.is_alive())
            self.assertEqual(1, reading_policy.status(self.config, now=100.0)["used"])
            self.assertEqual(1, lane_permission.summary_status(self.config, now=100.0)["used"])
        finally:
            release.set()
            wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)

    def test_update_reads_only_new_entries_and_rerun_starts_fresh(self) -> None:
        self.run_job()
        extra = entry(4, words="A new synthetic direction")
        assert self.page.snapshot is not None
        page = dataclasses.replace(
            self.page,
            entries=(*self.entries, extra),
            snapshot=dataclasses.replace(
                self.page.snapshot,
                entries=tuple((e.fact_id, e.fingerprint, e.at) for e in (*self.entries, extra)),
            ),
        )
        model = Replies()
        code, _ = self.jobs.start(
            self.application, page, action="update", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertEqual(2, len(model.prompts))
        self.assertTrue(all("Request 1" not in prompt for prompt in model.prompts))
        stored = summary_store.get(self.config, "claude", "s1")
        assert stored is not None
        self.assertEqual(4, len(stored.summary.blocks))
        model = Replies()
        code, _ = self.jobs.start(
            self.application, page, action="rerun", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertIn("Request 1", model.prompts[0])

    def test_marker_failure_refuses_without_charge_or_model_call(self) -> None:
        model = Replies()
        with mock.patch.object(
            runtime_io, "atomic_write_owner_only", side_effect=OSError("disk full")
        ):
            code, answer = self.jobs.start(
                self.application, self.page, action="start", model=model, destination="Anthropic"
            )
        self.assertEqual((503, "job-unrecorded"), (code, answer["reason"]))
        self.assertEqual([], model.prompts)
        self.assertEqual(0, lane_permission.summary_status(self.config, now=100.0)["used"])

    def test_summary_exec_uses_its_system_prompt_and_configured_timeout(self) -> None:
        captured: list[Any] = []

        def runner(command: Any, **kwargs: Any) -> Any:
            captured.append((command, kwargs["timeout"]))
            kwargs["stdout"].write(b'{"lede":"A recorded answer","cites":[1]}')
            return SimpleNamespace(returncode=0)

        text, status = model_runners.claude_exec(
            self.config,
            "synthetic prompt",
            output_cap_bytes=1000,
            runner=runner,
            binary_resolver=lambda _: "/synthetic/claude",
            system_prompt=session_summary.SYSTEM_PROMPT,
            timeout=12.5,
        )
        self.assertEqual("ok", status)
        self.assertIn("A recorded answer", text)
        argv, timeout = captured[0]
        self.assertEqual(session_summary.SYSTEM_PROMPT, argv[argv.index("--system-prompt") + 1])
        self.assertEqual(12.5, timeout)

    def test_published_answers_while_a_summary_write_holds_the_job_lock(self) -> None:
        self.run_job()
        held, release = threading.Event(), threading.Event()

        def hold() -> None:
            with summary_jobs._LOCK:
                held.set()
                release.wait(HOLD_SEC)

        holder = threading.Thread(target=hold)
        holder.start()
        self.addCleanup(holder.join)
        self.addCleanup(release.set)
        self.assertTrue(held.wait(WAIT_SEC))
        answer: list[Any] = []
        reader = threading.Thread(
            target=lambda: answer.append(self.jobs.published(self.application, "claude", "s1"))
        )
        reader.start()
        reader.join(WAIT_SEC)
        self.assertFalse(reader.is_alive(), "board collection waited on the job lock")
        self.assertEqual("complete", answer[0]["state"])

    def run_real_model(self, exec_stub: Any, clock: Any) -> list[dict[str, Any]]:
        """Run a job through the real ClaudeSummaryModel, recording what reaches claude_exec."""
        calls: list[dict[str, Any]] = []

        def claude_exec(_config: Any, prompt: str, **kwargs: Any) -> tuple[str, str]:
            calls.append(kwargs)
            text, status = exec_stub(prompt, **kwargs)
            return str(text), str(status)

        with (
            mock.patch.object(model_runners, "claude_exec", side_effect=claude_exec),
            mock.patch.object(summary_jobs.ClaudeSummaryModel, "available", return_value=True),
            mock.patch.object(summary_jobs, "_monotonic", clock),
        ):
            code, answer = self.jobs.start(
                self.application, self.page, action="start", destination="Anthropic"
            )
            self.assertEqual(202, code, answer)
            wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        return calls

    def test_real_summary_model_forwards_its_system_prompt_timeout_and_spawn_hook(self) -> None:
        self.config = dataclasses.replace(self.config, session_summary_call_timeout=137.25)
        self.application.config = self.config
        replies = Replies()

        def exec_stub(prompt: str, **kwargs: Any) -> tuple[str, str]:
            group = mock.Mock()
            kwargs["on_spawn"](group)
            self.assertIs(group, self.state.summary_jobs["claude:s1"].group)
            return replies(prompt, output_cap_bytes=kwargs["output_cap_bytes"])

        calls = self.run_real_model(exec_stub, lambda: 0.0)
        self.assertEqual(4, len(calls))
        for call in calls:
            self.assertEqual(session_summary.SYSTEM_PROMPT, call["system_prompt"])
            self.assertEqual(137.25, call["timeout"])
            self.assertEqual(self.config.session_summary_output_cap_bytes, call["output_cap_bytes"])

    def test_lock_and_publish_waits_cannot_carry_a_call_past_the_job_ceiling(self) -> None:
        # Scaled from the reviewed case: an 8 s job, 1 s calls, and a board collection inside
        # the guarded seam that takes 1.7 s before each spawn.
        self.config = dataclasses.replace(
            self.config, session_summary_max_seconds=8.0, session_summary_call_timeout=1.0
        )
        self.application.config = self.config
        now = [0.0]
        ends: list[float] = []
        replies = Replies()

        def collect_json(**_: Any) -> tuple[int, bytes]:
            now[0] += 1.7
            return 0, b"{}"

        def exec_stub(prompt: str, **kwargs: Any) -> tuple[str, str]:
            self.assertGreater(kwargs["timeout"], 0)
            now[0] += kwargs["timeout"]  # every call runs to its full timeout
            ends.append(now[0])
            return replies(prompt, output_cap_bytes=kwargs["output_cap_bytes"])

        self.application.collect_json = collect_json
        calls = self.run_real_model(exec_stub, lambda: now[0])
        self.assertTrue(calls)
        self.assertLessEqual(max(ends), 8.0)

    def test_destination_change_between_parts_stops_without_a_second_charge(self) -> None:
        model = Replies()
        current = ["Anthropic"]
        real_put = summary_store.put

        def put(*args: Any, **kwargs: Any) -> str:
            result = real_put(*args, **kwargs)
            current[0] = "gateway.example"
            return result

        with (
            mock.patch.object(reading_route, "destination", side_effect=lambda _: current[0]),
            mock.patch.object(summary_store, "put", side_effect=put),
        ):
            self.run_job(model)
        self.assertEqual(1, len(model.prompts))
        self.assertEqual("destination-changed", self.state.summary_jobs["claude:s1"].reason)
        self.assertEqual(1, lane_permission.summary_status(self.config, now=100.0)["used"])

    def test_attempt_receipts_match_calls_including_one_empty_reply_retry(self) -> None:
        model = Replies(("", "unstopped"))
        self.run_job(model)
        job = self.state.summary_jobs["claude:s1"]
        self.assertEqual(5, len(model.prompts))
        self.assertEqual(5, lane_permission.summary_receipts(self.config, job.id))
        self.assertEqual(5, job.attempts)
        self.assertEqual(0, reading_policy.status(self.config, now=100.0)["used"])

    def test_summary_off_makes_no_call_until_on_and_no_model_switch_always_refuses(self) -> None:
        model = Replies()
        lane_permission.set_summary_consent(self.config, False, now=100.0)
        for config in (self.config, dataclasses.replace(self.config, model_calls_disabled=True)):
            self.application.config = config
            code, answer = self.jobs.start(
                self.application, self.page, action="start", model=model, destination="Anthropic"
            )
            self.assertIn(code, (403, 503))
            self.assertIn(answer["reason"], ("summaries-off", "run-disabled"))
        self.assertEqual([], model.prompts)
        self.application.config = self.config
        lane_permission.set_summary_consent(self.config, True, now=101.0)
        self.run_job(model)
        self.assertGreater(len(model.prompts), 0)

    def test_summary_off_between_charge_and_model_seam_makes_no_model_call(self) -> None:
        replies = Replies()
        real = reading_jobs._publish
        turned = threading.Event()

        def publish(application: Any) -> None:
            job = self.state.summary_jobs.get("claude:s1")
            if job is not None and job.attempts == 1 and not turned.is_set():
                turned.set()
                self.jobs.set_consent(self.application, False)
            real(application)

        with mock.patch.object(reading_jobs, "_publish", side_effect=publish):
            self.run_job(replies)
        self.assertTrue(turned.is_set())
        self.assertEqual([], replies.prompts)
        self.assertEqual("summaries-off", self.state.summary_jobs["claude:s1"].reason)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))

    def test_a_reader_loses_no_summary_slot_when_pause_and_resume_beat_the_receipt(self) -> None:
        reserve = lane_permission.reserve_summary
        replies = Replies()

        def interrupt(*args: Any, **kwargs: Any) -> Any:
            reading_policy.pause(self.config, now=100)
            reading_policy.resume(self.config, now=101)
            return reserve(*args, **kwargs)

        with mock.patch.object(lane_permission, "reserve_summary", side_effect=interrupt):
            self.run_job(replies)
        job = summary_jobs.published(self.application, "claude", "s1")
        assert job is not None
        self.assertEqual([], replies.prompts)
        self.assertEqual("stopped-by-pause", job["reason"])
        self.assertEqual(0, summary_jobs.board(self.config, now=101)["used"])
        self.assertEqual(0, job["attempts"])

    def test_a_reader_keeps_the_summary_when_permission_disappears_around_a_receipt(self) -> None:
        self.run_job()
        saved = summary_store.get(self.config, "claude", "s1")
        self.assertIsNotNone(saved)
        reserve = lane_permission.reserve_summary

        def replace() -> None:
            reading_policy.store_path(self.config).unlink()
            if recreate:
                reading_policy.capture_long_permission(self.config, now=100)

        def interrupt(*args: Any, **kwargs: Any) -> Any:
            if before:
                replace()
            answer = reserve(*args, **kwargs)
            if not before:
                replace()
            return answer

        for before, recreate in ((True, True), (False, True), (True, False), (False, False)):
            with self.subTest(before=before, recreate=recreate):
                replies = Replies()
                with mock.patch.object(lane_permission, "reserve_summary", side_effect=interrupt):
                    self.run_job(replies)
                job = summary_jobs.published(self.application, "claude", "s1")
                assert job is not None
                self.assertEqual(
                    ("refused", "permission-unconfirmed"), (job["state"], job["reason"])
                )
                self.assertEqual(int(not before), job["attempts"])
                self.assertEqual(0, summary_jobs.board(self.config, now=101)["used"])
                self.assertEqual([], replies.prompts)
                self.assertEqual(saved, summary_store.get(self.config, "claude", "s1"))

    def test_shutdown_at_summary_receipt_refuses_without_spending(self) -> None:
        reserve = lane_permission.reserve_summary
        replies = Replies()

        def interrupt(*args: Any, **kwargs: Any) -> Any:
            supervise._SHUTDOWN.set()
            return reserve(*args, **kwargs)

        with mock.patch.object(lane_permission, "reserve_summary", side_effect=interrupt):
            self.run_job(replies)
        self.assertEqual("stopping", self.state.summary_jobs["claude:s1"].reason)
        self.assertEqual(0, summary_jobs.board(self.config, now=101)["used"])
        self.assertEqual([], replies.prompts)

    def test_summary_receipt_replay_at_cap_respects_summaries_off(self) -> None:
        self.config = dataclasses.replace(self.config, session_summary_rolling_cap=1)
        self.application.config = self.config
        reserve = lane_permission.reserve_summary
        reasons = []
        replies = Replies()

        def replay(*args: Any, **kwargs: Any) -> Any:
            reasons.append(reserve(*args, **kwargs)["reason"])
            lane_permission.set_summary_consent(self.config, False, now=100)
            answer = reserve(*args, **kwargs)
            reasons.append(answer["reason"])
            return answer

        with mock.patch.object(lane_permission, "reserve_summary", side_effect=replay):
            self.run_job(replies)
        self.assertEqual(["", "summaries-off"], reasons)
        self.assertEqual(1, summary_jobs.board(self.config, now=101)["used"])
        self.assertEqual([], replies.prompts)

    def test_retired_pause_ignores_a_summary_without_a_private_identity(self) -> None:
        job = summary_jobs.Job("old", "claude", "s1", 100, "", 0, 1)
        self.state.summary_jobs["claude:s1"] = job
        retired = reading_policy.LongPermission("a" * 32, 1)
        self.assertFalse(retired.covers("0"))
        self.assertEqual(
            [], summary_jobs.stop_running(self.application, "model-calls-paused", retired)
        )
        self.assertFalse(job.launch.stopped.is_set())

    def test_a_reader_keeps_one_charge_when_a_receipt_replays_after_resume(self) -> None:
        reserve = lane_permission.reserve_summary
        replayed = []

        def replay(*args: Any, **kwargs: Any) -> Any:
            reserve(*args, **kwargs)
            reading_policy.pause(self.config, now=100)
            reading_policy.resume(self.config, now=101)
            answer = reserve(*args, **kwargs)
            replayed.append(answer["reason"])
            return answer

        replies = Replies()
        with mock.patch.object(lane_permission, "reserve_summary", side_effect=replay):
            self.run_job(replies)
        self.assertEqual([""], replayed)
        self.assertEqual([], replies.prompts)
        self.assertEqual(1, summary_jobs.board(self.config, now=101)["used"])

    def test_a_reader_keeps_the_first_summary_in_a_replacement_store(self) -> None:
        _, retired, _ = reading_policy.pause(self.config, now=99)
        reading_policy.store_path(self.config).unlink()
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            summary_jobs.stop_running(self.application, "model-calls-paused", retired)
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        self.run_job(model)
        job = summary_jobs.published(self.application, "claude", "s1")
        assert job is not None
        self.assertEqual(("complete", 4), (job["state"], job["attempts"]))
        self.assertNotIn("pause_id", job)
        self.assertNotIn("pause_id", summary_jobs.board(self.config, now=101))
        self.assertNotIn("pause_id", reading_policy.status(self.config, now=101))

    def test_a_reader_keeps_the_saved_summary_if_another_board_pauses_then_resumes(self) -> None:
        self.run_job()
        old = summary_store.get(self.config, "claude", "s1")
        self.assertIsNotNone(old)
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            reading_policy.pause(self.config, now=100)
            reading_policy.resume(self.config, now=101)
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        self.run_job(model)
        grant = summary_jobs.board(self.config, now=101)
        job = summary_jobs.published(self.application, "claude", "s1")
        assert job is not None
        self.assertTrue(grant["consent"])
        self.assertFalse(grant["off"])
        self.assertEqual(5, grant["used"])
        self.assertEqual(1, len(replies.prompts))
        self.assertEqual(
            ("refused", "stopped-by-pause", 1), (job["state"], job["reason"], job["attempts"])
        )
        self.assertEqual(old, summary_store.get(self.config, "claude", "s1"))

    def test_a_second_pause_stops_the_summary_started_after_resume(self) -> None:
        reading_policy.pause(self.config, now=90)
        reading_policy.resume(self.config, now=91)
        replies = Replies()
        stopped = []

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            _, revoked, _ = reading_policy.pause(self.config, now=100)
            stopped.extend(
                summary_jobs.stop_running(self.application, "model-calls-paused", revoked)
            )
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        self.run_job(model)
        job = self.state.summary_jobs["claude:s1"]
        self.assertNotEqual("0", job.pause_id)
        self.assertEqual([job.launch], stopped)
        self.assertTrue(job.launch.stopped.is_set())

    def test_a_reader_starting_a_summary_after_resume_keeps_the_result(self) -> None:
        _, revoked, _ = reading_policy.pause(self.config, now=100)
        reading_policy.resume(self.config, now=101)
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            summary_jobs.stop_running(self.application, "model-calls-paused", revoked)
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        self.run_job(model)
        self.assertIsNotNone(summary_store.get(self.config, "claude", "s1"))

    def test_a_reader_keeps_a_summary_from_a_new_store_after_an_old_pause(self) -> None:
        reading_policy.pause(self.config, now=100)
        reading_policy.resume(self.config, now=101)
        old = reading_policy.LongPermission("a" * 32, 100)
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            summary_jobs.stop_running(self.application, "model-calls-paused", old)
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        self.run_job(model)
        self.assertIsNotNone(summary_store.get(self.config, "claude", "s1"))

    def test_a_reader_keeps_a_replacement_summary_marker_after_an_old_pause(self) -> None:
        grant = lane_permission.summary_job_status(self.config, now=99, admit=True)
        job = summary_jobs.Job("old", "claude", "s1", 100, "", 0, 1, pause_id=grant["pause_id"])
        self.state.summary_jobs["claude:s1"] = job
        marker = summary_jobs._marker(self.config, "claude", "s1")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{"id":"new","state":"running"}')
        _, revoked, _ = reading_policy.pause(self.config, now=100)
        summary_jobs.stop_running(self.application, "model-calls-paused", revoked)
        self.assertEqual("running", json.loads(marker.read_text())["state"])

    def test_a_reader_can_stop_a_starting_summary_even_if_the_marker_lock_fails(self) -> None:
        pending: list[str] = []

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            del prompt, output_cap_bytes
            _, revoked, _ = reading_policy.pause(self.config, now=100)
            job = self.state.summary_jobs["claude:s1"]
            with (
                job.launch.launch(),
                mock.patch.object(summary_jobs, "_locked", side_effect=OSError),
            ):
                launches = summary_jobs.stop_running(
                    self.application, "model-calls-paused", revoked
                )
                pending.extend(
                    item.kind for item in reading_policy.await_launches(launches, timeout=0)
                )
            return "", "failed"

        with mock.patch.object(supervise, "_spawn", side_effect=OSError) as spawn:
            self.run_job(model)
            job = self.state.summary_jobs["claude:s1"]
            with self.assertRaises(OSError):
                supervise.run(["stand-in"], launch=job.launch)
            spawn.assert_not_called()
        self.assertEqual(["summary"], pending)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))

    def test_a_reader_pausing_as_a_summary_starts_gets_a_pending_stop_and_sends_nothing(
        self,
    ) -> None:
        launches: list[Any] = []
        pending: list[str] = []

        def spawn(*_args: Any, **_kwargs: Any) -> Any:
            _, revoked, _ = reading_policy.pause(self.config, now=100)
            launches.extend(
                summary_jobs.stop_running(self.application, "model-calls-paused", revoked)
            )
            pending.extend(item.kind for item in reading_policy.await_launches(launches, timeout=0))
            raise OSError("stand-in failed to start")

        with (
            mock.patch.object(supervise, "_spawn", spawn),
            mock.patch.object(summary_jobs.ClaudeSummaryModel, "available", return_value=True),
            mock.patch.object(
                model_runners, "reading_workdir_root", return_value=str(self.config.state_dir)
            ),
            mock.patch("shutil.which", return_value=sys.executable),
            mock.patch.object(model_runners, "claude_lane_refusal", return_value=""),
        ):
            self.jobs.start(self.application, self.page, action="start", destination="Anthropic")
            wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertEqual(["summary"], pending)
        self.assertEqual("model-calls-paused", self.state.summary_jobs["claude:s1"].reason)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))

    def test_summary_off_cancels_a_call_already_running(self) -> None:
        entered, cancelled = threading.Event(), threading.Event()

        class Group:
            def cancel(self) -> None:
                cancelled.set()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            del prompt, output_cap_bytes
            self.state.summary_jobs["claude:s1"].group = Group()
            entered.set()
            self.assertTrue(cancelled.wait(HOLD_SEC))
            return "", "cancelled"

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        self.jobs.set_consent(self.application, False)
        self.assertTrue(cancelled.is_set())
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertEqual("summaries-off", self.state.summary_jobs["claude:s1"].reason)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))

    def test_readings_off_refuses_summary_start_and_stops_a_running_job(self) -> None:
        model = Replies()
        reading_policy.set_consent(self.config, False, now=100.0)
        code, answer = self.jobs.start(
            self.application, self.page, action="start", model=model, destination="Anthropic"
        )
        self.assertEqual((403, "model-calls-paused"), (code, answer["reason"]))
        status = lane_permission.summary_status(self.config, now=100.0)
        self.assertEqual((False, False), (status["consent"], status["off"]))
        self.assertEqual([], model.prompts)
        reading_policy.set_consent(self.config, True, now=101.0)
        entered, release = threading.Event(), threading.Event()

        def held(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            entered.set()
            self.assertTrue(release.wait(HOLD_SEC))
            return model(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application, self.page, action="start", model=held, destination="Anthropic"
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        reading_policy.set_consent(self.config, False, now=102.0)
        self.jobs.stop_running(self.application, "model-calls-paused")
        release.set()
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        self.assertEqual(1, len(model.prompts))
        self.assertEqual("model-calls-paused", self.state.summary_jobs["claude:s1"].reason)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))

    def extended_page(self) -> Any:
        extra = entry(4, words="A new synthetic direction")
        assert self.page.snapshot is not None
        return dataclasses.replace(
            self.page,
            entries=(*self.entries, extra),
            snapshot=dataclasses.replace(
                self.page.snapshot,
                entries=tuple((e.fact_id, e.fingerprint, e.at) for e in (*self.entries, extra)),
            ),
        )

    def test_cancelled_update_keeps_the_saved_lede(self) -> None:
        self.run_job()
        before = summary_store.get(self.config, "claude", "s1")
        assert before is not None
        self.assertIsNotNone(before.summary.lede)
        entered, release = threading.Event(), threading.Event()
        replies = Replies()

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            if replies.prompts:
                entered.set()
                self.assertTrue(release.wait(HOLD_SEC))
            return replies(prompt, output_cap_bytes=output_cap_bytes)

        code, _ = self.jobs.start(
            self.application,
            self.extended_page(),
            action="update",
            model=model,
            destination="Anthropic",
        )
        self.assertEqual(202, code)
        self.assertTrue(entered.wait(WAIT_SEC))
        try:
            self.jobs.cancel(self.application, "claude", "s1")
        finally:
            release.set()
        wait_job(self.application, "claude", "s1", timeout=WAIT_SEC)
        stored = summary_store.get(self.config, "claude", "s1")
        assert stored is not None
        self.assertEqual(before.summary.lede, stored.summary.lede)
        self.assertIsNone(stored.summary.lede_reason)

    def test_update_after_delete_refuses_instead_of_restoring_deleted_text(self) -> None:
        self.run_job()
        prior = summary_store.get(self.config, "claude", "s1")
        real_get = summary_store.get
        reads = iter([prior])

        def get(*args: Any, **kwargs: Any) -> Any:
            # The first read is the request's own, before Delete summary runs.
            return next(reads, None) or real_get(*args, **kwargs)

        self.jobs.delete(self.application, "claude", "s1")
        model = Replies()
        with mock.patch.object(summary_store, "get", side_effect=get):
            code, answer = self.jobs.start(
                self.application,
                self.extended_page(),
                action="update",
                model=model,
                destination="Anthropic",
            )
        self.assertEqual((422, "no-summary"), (code, answer["reason"]))
        self.assertEqual([], model.prompts)
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))

    def test_marker_is_removed_when_the_lock_fails_as_the_job_ends(self) -> None:
        failing = threading.Event()
        real = summary_jobs._locked
        replies = Replies()

        def locked(application: Any) -> Any:
            if failing.is_set():
                raise OSError("lock unavailable")
            return real(application)

        def model(prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
            answer = replies(prompt, output_cap_bytes=output_cap_bytes)
            failing.set()
            return answer

        with mock.patch.object(summary_jobs, "_locked", side_effect=locked):
            self.run_job(model)
        self.assertFalse(any((self.config.state_dir / self.jobs.MARKER_DIR).glob("*.json")))
        self.run_job()

    def test_torn_marker_neither_blocks_delete_nor_leaves_the_session_in_flight(self) -> None:
        self.run_job()
        marker = summary_jobs._marker(self.config, "claude", "s1")
        marker.write_text("{torn")
        self.assertEqual("deleted", self.jobs.delete(self.application, "claude", "s1"))
        self.assertIsNone(summary_store.get(self.config, "claude", "s1"))
        self.assertFalse(marker.exists())
        self.run_job()
        marker.write_text("{torn")
        self.assertEqual(0, self.jobs.recover(self.application, alive=lambda _: False))
        self.assertFalse(marker.exists())

    def test_run_disabled_still_reports_a_stored_summary_off(self) -> None:
        lane_permission.set_summary_consent(self.config, False, now=100.0)
        disabled = dataclasses.replace(self.config, model_calls_disabled=True)
        answer = lane_permission.summary_status(disabled, now=100.0)
        self.assertEqual(("run-disabled", True), (answer["reason"], answer["off"]))
        board = summary_jobs.board(disabled, now=100.0)
        self.assertTrue(board["off"])
