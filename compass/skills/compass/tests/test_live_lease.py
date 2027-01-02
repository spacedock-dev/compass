"""The Live monitor's lease: who holds it, when it lapses, and what ends it.

[DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)
puts the TTL clock on the server, and the owner's ruling stops the monitor when the reader leaves.
Every time here is a fake clock and no test sends a beacon: a killed tab sends nothing.
"""

from __future__ import annotations

import dataclasses
import itertools
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import lane_permission, live_lease, live_monitor, reading_policy, reading_route

from .support import make_config
from .test_live_monitor import GOAL, FakeRunner, facts

NOW = 1_700_000_000.0
HARNESS, SID, KEY = "claude", "one", "claude:one"
TAB_A, TAB_B = "tab-a", "tab-b"


class Rig(unittest.TestCase):
    """A lease table over fake rows and a fake tick, on a clock the test moves."""

    def setUp(self) -> None:
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.state_dir = Path(state.name)
        self.config = dataclasses.replace(
            make_config(), state_dir=self.state_dir, live_monitor_daily_cap=50
        )
        patch = mock.patch.object(reading_route, "destination", return_value="api.anthropic.com")
        patch.start()
        self.addCleanup(patch.stop)
        self.now = NOW
        self.rows: dict[tuple[str, str], dict[str, Any]] = {
            (HARNESS, SID): {"harness": HARNESS, "sid": SID, "ended_at": None}
        }
        self.ticks: list[tuple[str, float]] = []
        self.inputs_built = 0
        self.verdict = live_monitor.Tick("skipped", "unchanged")
        self.leases = self.make()
        self.addCleanup(self.leases.close)

    def make(self, config: Any = None) -> live_lease.Leases:
        return live_lease.Leases(
            config or self.config,
            clock=lambda: self.now,
            row_for=lambda harness, sid: self.rows.get((harness, sid)),
            inputs_for=self._inputs,
            tick=self._tick,
            start_thread=False,
        )

    def _inputs(self, _h: str, _s: str, _row: Any) -> live_lease.Inputs:
        self.inputs_built += 1
        return live_lease.Inputs(
            transcript_path="/synthetic/session.jsonl",
            facts=[],
            intent=GOAL,
            estimate={"level": "none_or_low"},
        )

    def _tick(self, _config: Any, session_key: str, **_kwargs: Any) -> live_monitor.Tick:
        self.ticks.append((session_key, self.now))
        return self.verdict

    def at(self, seconds: float) -> None:
        self.now = NOW + seconds

    def run_for(self, seconds: float, *, every: float = 5.0, beat: tuple[str, ...] = ()) -> None:
        """Advance the clock, beating for the tabs named, and let the ticker pass each step."""
        end = self.now + seconds
        while self.now < end:
            self.now += every
            for tab in beat:
                self.leases.beat(HARNESS, SID, tab)
            self.leases.step()

    def start(self, tab: str = TAB_A, **options: Any) -> dict[str, Any]:
        return self.leases.start(HARNESS, SID, tab, **options)


class StartIsRefusedFor(Rig):
    def test_a_person_whose_session_ends_during_preparation_gets_no_holder(self) -> None:
        def prepare() -> str:
            self.assertTrue(self.leases._lock.acquire(blocking=False))
            self.leases._lock.release()
            self.rows[(HARNESS, SID)]["ended_at"] = NOW
            return ""

        answer = self.start(holder_kind="terminal", prepare=prepare)
        self.assertFalse(answer["ok"])
        self.assertFalse(answer["state"]["on"])
        self.assertEqual([], self.ticks)

    def test_an_ended_session(self) -> None:
        self.rows[(HARNESS, SID)]["ended_at"] = NOW - 5
        refused = self.start()
        self.assertEqual((False, "unavailable"), (refused["ok"], refused["reason"]))
        self.assertFalse(refused["state"]["on"])

    def test_a_harness_other_than_claude_code(self) -> None:
        self.rows[("codex", SID)] = {"harness": "codex", "sid": SID, "ended_at": None}
        refused = self.leases.start("codex", SID, TAB_A)
        self.assertEqual((False, "unsupported-harness"), (refused["ok"], refused["reason"]))

    def test_the_sample_session(self) -> None:
        self.rows[(HARNESS, "sample")] = {"harness": HARNESS, "sid": "sample", "ended_at": None}
        refused = self.leases.start(HARNESS, "sample", TAB_A)
        self.assertEqual((False, "sample"), (refused["ok"], refused["reason"]))

    def test_a_session_the_board_does_not_hold(self) -> None:
        refused = self.leases.start(HARNESS, "nobody", TAB_A)
        self.assertEqual((False, "unavailable"), (refused["ok"], refused["reason"]))

    def test_an_ended_session_and_an_unknown_one_are_refused_in_the_same_words(self) -> None:
        # A start must not tell a caller which session ids exist.
        self.rows[(HARNESS, SID)]["ended_at"] = NOW - 5
        ended = self.start()
        unknown = self.leases.start(HARNESS, "nobody", TAB_A)
        self.assertEqual((ended["ok"], ended["reason"]), (unknown["ok"], unknown["reason"]))
        self.assertEqual("unavailable", ended["reason"])

    def test_a_session_with_two_rows_is_refused_too(self) -> None:
        self.rows[(HARNESS, SID)] = {"harness": HARNESS, "sid": SID, "ambiguous": True}
        self.assertEqual("unavailable", self.start()["reason"])

    def test_paused_model_calls(self) -> None:
        reading_policy.set_consent(self.config, False, now=NOW)
        refused = self.start()
        self.assertEqual((False, "paused"), (refused["ok"], refused["reason"]))

    def test_claude_code_settings_that_move_the_call_with_a_reason_of_their_own(self) -> None:
        # The lanes' shared settings check, asked at the start so the switch says why at once
        # rather than turning on and making no check.
        with mock.patch.object(
            live_monitor, "settings_refusal", return_value=live_monitor.SETTINGS_REFUSED
        ) as checked:
            refused = self.start()
        checked.assert_called_with(self.config)
        self.assertEqual((False, "settings-refused"), (refused["ok"], refused["reason"]))
        self.assertFalse(refused["state"]["on"])
        self.run_for(70, beat=(TAB_A,))
        self.assertEqual([], self.ticks)

    def test_the_startup_switch_that_refuses_every_model_call(self) -> None:
        off = dataclasses.replace(self.config, model_calls_disabled=True)
        leases = self.make(off)
        self.addCleanup(leases.close)
        refused = leases.start(HARNESS, SID, TAB_A)
        self.assertEqual((False, "no-observer-model"), (refused["ok"], refused["reason"]))

    def test_none_of_them_leaves_a_lease_behind_or_runs_a_check(self) -> None:
        self.rows[(HARNESS, SID)]["ended_at"] = NOW - 5
        self.start()
        self.run_for(300, beat=(TAB_A,))
        self.assertEqual([], self.ticks)
        self.assertFalse(self.leases.state(HARNESS, SID)["on"])


class AStartedLease(Rig):
    def test_publishes_the_clock_the_server_holds(self) -> None:
        answer = self.start()
        self.assertTrue(answer["ok"])
        state = answer["state"]
        self.assertEqual(
            (True, NOW, NOW + 1200.0, NOW + 1800.0, None),
            (
                state["on"],
                state["started_at"],
                state["banner_due_at"],
                state["deadline"],
                state["confirm_by"],
            ),
        )
        self.assertEqual("Live monitor · Haiku", state["label"])
        self.assertIsNone(state["level"])

    def test_it_carries_what_is_sent_and_where_for_the_page_to_show(self) -> None:
        state = self.start()["state"]
        self.assertEqual("api.anthropic.com", state["destination"])
        for phrase in ("Haiku", "api.anthropic.com", "once a minute", "Pause all AI use"):
            self.assertIn(phrase, state["disclosure"])

    def test_it_says_nothing_of_what_is_sent_while_off(self) -> None:
        state = self.leases.state(HARNESS, SID)
        self.assertEqual(
            (False, None, None), (state["on"], state["disclosure"], state["destination"])
        )

    def test_a_second_tab_joins_without_moving_the_clock(self) -> None:
        self.start(TAB_A)
        self.at(30)
        second = self.start(TAB_B)
        self.assertEqual(NOW, second["state"]["started_at"])

    def test_nothing_is_written_to_disk_for_it(self) -> None:
        before = sorted(self.state_dir.iterdir())
        self.start()
        self.run_for(120, beat=(TAB_A,))
        self.assertEqual(before, sorted(self.state_dir.iterdir()))

    def test_a_restart_starts_with_no_leases_and_makes_no_check_until_a_new_start(self) -> None:
        self.start()
        self.run_for(70, beat=(TAB_A,))
        self.assertTrue(self.ticks)
        restarted = self.make()
        self.addCleanup(restarted.close)
        self.assertFalse(restarted.state(HARNESS, SID)["on"])
        before = len(self.ticks)
        self.now += 300
        restarted.beat(HARNESS, SID, TAB_A)
        restarted.step()
        self.assertEqual(before, len(self.ticks))


class ALeaseThatIsAbandoned(Rig):
    def test_a_killed_tab_ends_the_lease_left_within_the_grace_and_no_check_follows(self) -> None:
        # No stop, no beacon: the tab simply stops beating.
        self.start()
        self.run_for(30, beat=(TAB_A,))
        checks_while_alive = len(self.ticks)
        self.assertGreaterEqual(checks_while_alive, 1)
        self.run_for(self.config.live_monitor_lapse_sec + 10, beat=())
        state = self.leases.state(HARNESS, SID)
        self.assertFalse(state["on"])
        self.assertEqual("left", state["last_end"]["reason"])
        count = len(self.ticks)
        self.run_for(600, beat=())
        self.assertEqual(count, len(self.ticks))

    def test_the_grace_is_the_configured_lapse_not_a_beacon(self) -> None:
        self.start()
        self.at(self.config.live_monitor_lapse_sec - 1)
        self.leases.step()
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.at(self.config.live_monitor_lapse_sec + 1)
        self.leases.step()
        self.assertFalse(self.leases.state(HARNESS, SID)["on"])

    def test_one_tab_leaving_does_not_stop_another_tabs_monitor(self) -> None:
        self.start(TAB_A)
        self.start(TAB_B)
        self.leases.stop(HARNESS, SID, TAB_A)
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.leases.stop(HARNESS, SID, TAB_B)
        state = self.leases.state(HARNESS, SID)
        self.assertEqual((False, "stopped"), (state["on"], state["last_end"]["reason"]))

    def test_a_hidden_tab_pauses_the_checks_and_resumes_them_within_the_ttl(self) -> None:
        self.start()
        self.run_for(5, beat=(TAB_A,))
        self.leases.beat(HARNESS, SID, TAB_A, visible=False)
        paused_at = len(self.ticks)
        self.run_for(600)  # hidden for ten minutes, sending nothing
        self.assertEqual(paused_at, len(self.ticks))
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.leases.beat(HARNESS, SID, TAB_A, visible=True)
        self.run_for(70, beat=(TAB_A,))
        self.assertGreater(len(self.ticks), paused_at)


class TwoTabsSpendNoMoreThanOne(Rig):
    def test_two_tabs_beating_one_session_produce_at_most_one_check_a_minute(self) -> None:
        self.start(TAB_A)
        self.start(TAB_B)
        self.run_for(600, beat=(TAB_A, TAB_B))
        starts = [at for _key, at in self.ticks]
        self.assertGreaterEqual(len(starts), 5)
        for earlier, later in itertools.pairwise(starts):
            self.assertGreaterEqual(later - earlier, self.config.live_monitor_interval_sec)


class TheSessionEnds(Rig):
    def test_a_session_that_gains_an_end_ends_its_lease_on_the_next_pass(self) -> None:
        self.start()
        self.run_for(10, beat=(TAB_A,))
        self.rows[(HARNESS, SID)]["ended_at"] = self.now
        before = len(self.ticks)
        self.leases.step()
        state = self.leases.state(HARNESS, SID)
        self.assertEqual((False, "ended"), (state["on"], state["last_end"]["reason"]))
        self.assertEqual(before, len(self.ticks))
        self.assertEqual("unavailable", self.start()["reason"])

    def test_a_session_that_leaves_the_board_ends_its_lease(self) -> None:
        self.start()
        del self.rows[(HARNESS, SID)]
        self.leases.step()
        self.assertEqual("ended", self.leases.state(HARNESS, SID)["last_end"]["reason"])


class TheQuestionAndTheClock(Rig):
    def test_confirm_by_appears_at_twenty_minutes_and_the_lease_ends_unanswered_at_thirty(
        self,
    ) -> None:
        self.start()
        self.run_for(1195, beat=(TAB_A,))
        self.assertIsNone(self.leases.state(HARNESS, SID)["confirm_by"])
        self.run_for(10, beat=(TAB_A,))
        state = self.leases.state(HARNESS, SID)
        self.assertEqual(NOW + 1800.0, state["confirm_by"])
        # Checks go on while the question stands, then stop at the deadline.
        self.run_for(590, beat=(TAB_A,))
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.run_for(10, beat=(TAB_A,))
        state = self.leases.state(HARNESS, SID)
        self.assertEqual((False, "unanswered"), (state["on"], state["last_end"]["reason"]))
        count = len(self.ticks)
        self.run_for(300, beat=(TAB_A,))
        self.assertEqual(count, len(self.ticks))

    def test_yes_resets_the_clock_and_the_next_question_is_twenty_minutes_later(self) -> None:
        self.start()
        self.run_for(1300, beat=(TAB_A,))
        answer = self.leases.confirm(HARNESS, SID, TAB_A, yes=True)
        self.assertTrue(answer["ok"])
        state = answer["state"]
        self.assertEqual(
            (self.now, self.now + 1200.0), (state["started_at"], state["banner_due_at"])
        )
        self.assertIsNone(state["confirm_by"])
        self.run_for(1195, beat=(TAB_A,))
        self.assertIsNone(self.leases.state(HARNESS, SID)["confirm_by"])
        self.run_for(10, beat=(TAB_A,))
        self.assertIsNotNone(self.leases.state(HARNESS, SID)["confirm_by"])

    def test_no_ends_the_lease_declined(self) -> None:
        self.start()
        self.run_for(1300, beat=(TAB_A,))
        answer = self.leases.confirm(HARNESS, SID, TAB_A, yes=False)
        self.assertEqual(
            (False, "declined"), (answer["state"]["on"], answer["state"]["last_end"]["reason"])
        )
        count = len(self.ticks)
        self.run_for(120, beat=(TAB_A,))
        self.assertEqual(count, len(self.ticks))

    def test_a_yes_after_the_deadline_is_refused_and_the_monitor_is_off(self) -> None:
        self.start()
        self.run_for(1790, beat=(TAB_A,))
        self.at(1805)
        answer = self.leases.confirm(HARNESS, SID, TAB_A, yes=True)
        self.assertFalse(answer["ok"])
        self.assertEqual(
            (False, "unanswered"), (answer["state"]["on"], answer["state"]["last_end"]["reason"])
        )

    def test_an_answer_when_no_question_is_open_changes_nothing(self) -> None:
        self.start()
        self.run_for(100, beat=(TAB_A,))
        answer = self.leases.confirm(HARNESS, SID, TAB_A, yes=False)
        self.assertTrue(answer["ok"])
        self.assertTrue(answer["state"]["on"])

    def test_the_second_tabs_late_no_does_not_undo_the_first_tabs_yes(self) -> None:
        self.start(TAB_A)
        self.start(TAB_B)
        self.run_for(1300, beat=(TAB_A, TAB_B))
        self.leases.confirm(HARNESS, SID, TAB_A, yes=True)
        late = self.leases.confirm(HARNESS, SID, TAB_B, yes=False)
        self.assertTrue(late["state"]["on"])

    def test_the_shipped_timings_are_twenty_and_thirty_and_nothing_shortens_them(self) -> None:
        config = make_config()
        self.assertEqual(
            (1200.0, 1800.0), (config.live_monitor_banner_sec, config.live_monitor_window_sec)
        )
        from compass_runtime import cli  # noqa: PLC0415

        options = {
            option for action in cli.build_parser()._actions for option in action.option_strings
        }
        self.assertFalse(
            {o for o in options if "monitor" in o} - {"--claude-monitor-model", "--monitor"}
        )


class WhatEndsTheLeaseOtherwise(Rig):
    def test_a_spent_cap_ends_it_cap(self) -> None:
        self.verdict = live_monitor.Tick("refused", "cap")
        self.start()
        self.run_for(70, beat=(TAB_A,))
        state = self.leases.state(HARNESS, SID)
        self.assertEqual((False, "cap"), (state["on"], state["last_end"]["reason"]))

    def test_one_refused_tick_is_skipped_and_the_next_one_retries(self) -> None:
        # A settings file caught mid-write reads as unreadable once; that must not end the lease.
        self.verdict = live_monitor.Tick("refused", "settings-refused")
        self.start()
        self.run_for(20, beat=(TAB_A,))
        self.assertEqual(1, len(self.ticks))
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.verdict = live_monitor.Tick("skipped", "unchanged")
        self.run_for(60, beat=(TAB_A,))
        self.assertEqual(2, len(self.ticks))
        self.assertEqual(NOW + 20 + 60 - 15, self.ticks[1][1], "retried one interval later")
        state = self.leases.state(HARNESS, SID)
        self.assertTrue(state["on"])
        self.assertIsNone(state["last_end"])

    def test_two_refused_ticks_in_a_row_end_it_with_their_own_reason(self) -> None:
        # Settings changed after the start: each tick is refused uncharged, and the second ends
        # the lease saying so instead of staying on and checking nothing.
        self.verdict = live_monitor.Tick("refused", "settings-refused")
        self.start()
        self.run_for(80, beat=(TAB_A,))
        self.assertEqual(2, len(self.ticks))
        state = self.leases.state(HARNESS, SID)
        self.assertEqual((False, "settings-refused"), (state["on"], state["last_end"]["reason"]))

    def _three_ticks(self, between: live_monitor.Tick) -> dict[str, Any]:
        refused = live_monitor.Tick("refused", "settings-refused")
        verdicts = iter([refused, between, refused])

        def tick(_config: Any, session_key: str, **_kwargs: Any) -> live_monitor.Tick:
            self.ticks.append((session_key, self.now))
            return next(verdicts)

        leases = live_lease.Leases(
            self.config,
            clock=lambda: self.now,
            row_for=lambda harness, sid: self.rows.get((harness, sid)),
            inputs_for=self._inputs,
            tick=tick,
            start_thread=False,
        )
        self.addCleanup(leases.close)
        leases.start(HARNESS, SID, TAB_A)
        end = self.now + 140
        while self.now < end and len(self.ticks) < 3:
            self.now += 5
            leases.beat(HARNESS, SID, TAB_A)
            leases.step()
        self.assertEqual(3, len(self.ticks))
        return leases.state(HARNESS, SID)

    def test_a_check_between_two_refusals_starts_the_count_again(self) -> None:
        for between in (live_monitor.Tick("ran"), live_monitor.Tick("failed", "timeout")):
            with self.subTest(status=between.status):
                self.ticks.clear()
                self.assertTrue(self._three_ticks(between)["on"])

    def test_a_tick_that_ran_no_check_does_not_start_the_count_again(self) -> None:
        state = self._three_ticks(live_monitor.Tick("skipped", "unchanged"))
        self.assertEqual((False, "settings-refused"), (state["on"], state["last_end"]["reason"]))

    def test_pause_ends_every_lease_paused_and_cancels_a_check_in_flight(self) -> None:
        self.rows[(HARNESS, "two")] = {"harness": HARNESS, "sid": "two", "ended_at": None}
        self.start()
        self.leases.start(HARNESS, "two", TAB_A)
        with mock.patch.object(live_monitor, "cancel_all", return_value=1) as cancelled:
            ended = self.leases.stop_all("paused")
        self.assertEqual(2, ended)
        cancelled.assert_called_once_with(self.config, "model-calls-paused")
        for sid in (SID, "two"):
            state = self.leases.state(HARNESS, sid)
            self.assertEqual((False, "paused"), (state["on"], state["last_end"]["reason"]))

    def test_a_pause_that_lands_between_passes_ends_the_lease_on_the_next(self) -> None:
        self.start()
        reading_policy.set_consent(self.config, False, now=NOW)
        self.run_for(10, beat=(TAB_A,))
        self.assertEqual("paused", self.leases.state(HARNESS, SID)["last_end"]["reason"])
        self.assertEqual([], self.ticks)

    def test_a_later_start_forgets_the_earlier_end(self) -> None:
        self.start()
        self.leases.stop(HARNESS, SID, TAB_A)
        self.assertIsNotNone(self.leases.state(HARNESS, SID)["last_end"])
        self.start()
        self.assertIsNone(self.leases.state(HARNESS, SID)["last_end"])

    def test_a_check_that_raises_does_not_stop_the_ticker_or_the_lease(self) -> None:
        def boom(*_args: Any, **_kwargs: Any) -> live_monitor.Tick:
            msg = "synthetic"
            raise RuntimeError(msg)

        messages: list[str] = []
        leases = live_lease.Leases(
            self.config,
            clock=lambda: self.now,
            row_for=lambda h, s: self.rows.get((h, s)),
            inputs_for=lambda *_: live_lease.Inputs("/x", [], GOAL, {"level": "none_or_low"}),
            tick=boom,
            diagnostic_sink=messages.append,
            start_thread=False,
        )
        self.addCleanup(leases.close)
        leases.start(HARNESS, SID, TAB_A)
        leases.step()
        self.assertTrue(leases.state(HARNESS, SID)["on"])
        self.assertTrue(messages)


class AHiddenTabIsNeverTicked(Rig):
    def test_a_start_from_a_hidden_tab_holds_the_lease_and_runs_no_check(self) -> None:
        answer = self.start(visible=False)
        self.assertTrue(answer["ok"])
        self.assertFalse(answer["state"]["visible"])
        self.run_for(300)
        self.assertEqual([], self.ticks)
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.leases.beat(HARNESS, SID, TAB_A, visible=True)
        self.run_for(70, beat=(TAB_A,))
        self.assertTrue(self.ticks)

    def test_a_start_is_visible_unless_it_says_otherwise(self) -> None:
        self.assertTrue(self.start()["state"]["visible"])


class OnlyAHolderCanBeat(Rig):
    def test_a_tab_that_never_started_cannot_join_by_beating(self) -> None:
        self.start(TAB_A)
        answer = self.leases.beat(HARNESS, SID, TAB_B)
        self.assertEqual((False, "not-monitoring"), (answer["ok"], answer["reason"]))
        self.assertTrue(answer["state"]["on"])
        self.assertEqual({TAB_A}, set(live_monitor._SESSIONS[(str(self.state_dir), KEY)].holders))
        # So the one holder leaving stops it, with no stranger left holding it.
        self.leases.stop(HARNESS, SID, TAB_A)
        self.assertFalse(self.leases.state(HARNESS, SID)["on"])

    def test_a_holder_that_lapsed_while_the_computer_slept_does_not_revive_the_lease(self) -> None:
        self.start(TAB_A)
        self.at(500)
        answer = self.leases.beat(HARNESS, SID, TAB_A)
        self.assertFalse(answer["ok"])
        self.assertEqual("left", answer["state"]["last_end"]["reason"])

    def test_a_yes_from_a_tab_that_does_not_hold_the_lease_changes_nothing(self) -> None:
        self.start(TAB_A)
        self.run_for(1300, beat=(TAB_A,))
        started = (live_monitor.window(self.config, KEY) or {})["started_at"]
        self.leases.confirm(HARNESS, SID, TAB_B, yes=True)
        self.assertEqual(started, (live_monitor.window(self.config, KEY) or {})["started_at"])


class ATickThatCannotRunBuildsNothing(Rig):
    def test_a_check_that_is_not_ready_builds_no_inputs(self) -> None:
        self.start()
        with mock.patch.object(live_monitor, "ready", return_value="busy"):
            self.run_for(30, beat=(TAB_A,))
        self.assertEqual(0, self.inputs_built)
        self.assertEqual([], self.ticks)
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])

    def test_a_spent_cap_found_before_the_inputs_ends_the_lease_cap(self) -> None:
        self.start()
        with mock.patch.object(live_monitor, "ready", return_value="cap"):
            self.run_for(10, beat=(TAB_A,))
        self.assertEqual(0, self.inputs_built)
        self.assertEqual("cap", self.leases.state(HARNESS, SID)["last_end"]["reason"])


class ADuplicateRowDoesNotEndTheLease(Rig):
    def test_two_rows_skip_the_check_and_keep_the_lease(self) -> None:
        self.start()
        self.rows[(HARNESS, SID)] = {"harness": HARNESS, "sid": SID, "ambiguous": True}
        self.run_for(30, beat=(TAB_A,))
        self.assertEqual([], self.ticks)
        state = self.leases.state(HARNESS, SID)
        self.assertEqual((True, None), (state["on"], state["last_end"]))
        self.rows[(HARNESS, SID)] = {"harness": HARNESS, "sid": SID, "ended_at": None}
        self.run_for(10, beat=(TAB_A,))
        self.assertTrue(self.ticks)


class TheTickerComesAndGoesWithTheLeases(Rig):
    def _threaded(self) -> live_lease.Leases:
        fast = dataclasses.replace(self.config, live_monitor_ticker_sec=0.01)
        leases = live_lease.Leases(
            fast,
            clock=lambda: self.now,
            row_for=lambda h, s: self.rows.get((h, s)),
            inputs_for=self._inputs,
            tick=self._tick,
            start_thread=True,
        )
        self.addCleanup(leases.close)
        return leases

    def _until(self, check: Any) -> bool:
        for _ in range(300):
            if check():
                return True
            threading.Event().wait(0.01)
        return False

    def test_the_ticker_exits_when_no_lease_remains_and_returns_with_the_next_start(self) -> None:
        leases = self._threaded()
        self.assertFalse(leases.running())
        leases.start(HARNESS, SID, TAB_A)
        self.assertTrue(leases.running())
        leases.stop(HARNESS, SID, TAB_A)
        self.assertTrue(self._until(lambda: not leases.running()))
        leases.start(HARNESS, SID, TAB_A)
        self.assertTrue(leases.running())

    def test_a_table_that_was_closed_starts_nothing(self) -> None:
        leases = self._threaded()
        leases.close()
        answer = leases.start(HARNESS, SID, TAB_A)
        self.assertFalse(answer["ok"])
        self.assertFalse(leases.running())
        self.assertFalse(leases.state(HARNESS, SID)["on"])


class TheRealCheckBehindTheLease(Rig):
    """The real tick, a stub runner and a real transcript: the level reaches the lease's state."""

    def test_a_started_lease_publishes_the_haiku_level_it_earned(self) -> None:
        transcript = self.state_dir.parent / f"{self.state_dir.name}-session.jsonl"
        transcript.write_text('{"n":1}\n', encoding="utf-8")
        self.addCleanup(transcript.unlink)
        runner = FakeRunner()
        leases = live_lease.Leases(
            self.config,
            clock=lambda: self.now,
            row_for=lambda h, s: self.rows.get((h, s)),
            inputs_for=lambda *_: live_lease.Inputs(
                str(transcript), facts(), GOAL, {"level": "none_or_low", "reasons": []}
            ),
            runner=runner,
            binary_resolver=lambda _name: "/synthetic/bin/claude",
            start_thread=False,
        )
        self.addCleanup(leases.close)
        leases.start(HARNESS, SID, TAB_A)
        self.now += 10
        leases.beat(HARNESS, SID, TAB_A)
        leases.step()
        state = leases.state(HARNESS, SID)
        self.assertEqual("none_or_low", state["level"]["level"])
        self.assertEqual("Live monitor · Haiku", state["level"]["source"])
        self.assertEqual(1, len(runner.calls))


class ATerminalHolder(Rig):
    def test_a_terminal_reader_keeps_monitoring_without_a_question_or_browser_clock(self) -> None:
        self.start(holder_kind="terminal")
        self.run_for(1810, beat=(TAB_A,))
        state = self.leases.state(HARNESS, SID)
        self.assertTrue(state["on"])
        for field in ("started_at", "banner_due_at", "deadline", "confirm_by"):
            self.assertIsNone(state[field], field)
        self.assertNotIn("unless you say", state["disclosure"])
        self.assertNotIn("you are viewing", state["disclosure"])
        self.assertTrue(self.ticks)

    def test_a_terminal_reader_whose_sidecar_dies_loses_the_lease_even_if_hidden(self) -> None:
        self.start(holder_kind="terminal", visible=False)
        self.at(self.config.live_monitor_lapse_sec)
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.at(self.config.live_monitor_lapse_sec + 1)
        self.leases.step()
        state = self.leases.state(HARNESS, SID)
        self.assertEqual((False, "left"), (state["on"], state["last_end"]["reason"]))
        self.assertEqual([], self.ticks)

    def test_a_reader_cannot_reclassify_an_existing_holder_by_starting_again(self) -> None:
        for original, replacement in (("browser", "terminal"), ("terminal", "browser")):
            with self.subTest(original=original):
                self.start(holder_kind=original)
                self.run_for(1210, beat=(TAB_A,))
                self.start(holder_kind=replacement)
                self.leases.beat(HARNESS, SID, TAB_A)
                state = self.leases.beat(HARNESS, SID, TAB_A, visible=False)["state"]
                self.assertEqual(original == "terminal", state["visible"])
                self.assertEqual(original == "terminal", state["deadline"] is None)
                self.run_for(610, beat=(TAB_A,))
                self.assertEqual(original == "terminal", self.leases.state(HARNESS, SID)["on"])
                self.leases.stop(HARNESS, SID, TAB_A)

    def test_a_browser_reader_whose_question_expires_leaves_the_terminal_reader_monitoring(
        self,
    ) -> None:
        self.start()
        self.start(TAB_B, holder_kind="terminal")
        self.run_for(1810, beat=(TAB_A, TAB_B))
        state = self.leases.state(HARNESS, SID)
        self.assertTrue(state["on"])
        self.assertIsNone(state["confirm_by"])
        self.assertIsNone(state["deadline"])
        self.assertEqual("not-monitoring", self.leases.beat(HARNESS, SID, TAB_A)["reason"])
        self.leases.stop(HARNESS, SID, TAB_B)
        self.assertFalse(self.leases.state(HARNESS, SID)["on"])

    def test_a_browser_reader_saying_no_removes_tabs_and_keeps_the_terminal_reader(self) -> None:
        self.start()
        self.start("another-tab")
        self.start(TAB_B, holder_kind="terminal")
        self.run_for(1210, beat=(TAB_A, TAB_B, "another-tab"))
        self.leases.confirm(HARNESS, SID, TAB_A, yes=False)
        self.assertTrue(self.leases.state(HARNESS, SID)["on"])
        self.assertEqual("not-monitoring", self.leases.beat(HARNESS, SID, "another-tab")["reason"])
        self.leases.stop(HARNESS, SID, TAB_B)
        self.assertFalse(self.leases.state(HARNESS, SID)["on"])

    def test_a_terminal_reader_cannot_answer_the_browser_readers_question(self) -> None:
        self.start()
        self.start(TAB_B, holder_kind="terminal")
        self.run_for(1210, beat=(TAB_A, TAB_B))
        before = self.leases.state(HARNESS, SID)["deadline"]
        self.leases.confirm(HARNESS, SID, TAB_B, yes=True)
        self.leases.confirm(HARNESS, SID, TAB_B, yes=False)
        self.assertEqual(before, self.leases.state(HARNESS, SID)["deadline"])

    def test_a_terminal_reader_and_a_tab_share_checks_and_either_can_leave(self) -> None:
        for leaving, remaining in ((TAB_A, TAB_B), (TAB_B, TAB_A)):
            with self.subTest(leaving=leaving):
                self.start()
                self.start(TAB_B, holder_kind="terminal")
                self.run_for(600, beat=(TAB_A, TAB_B))
                starts = [at for _key, at in self.ticks]
                self.assertEqual(10, len(starts))
                self.leases.stop(HARNESS, SID, leaving)
                self.assertTrue(self.leases.state(HARNESS, SID)["on"])
                self.run_for(60, beat=(remaining,))
                self.assertEqual(11, len(self.ticks))
                self.leases.stop(HARNESS, SID, remaining)
                self.assertFalse(self.leases.state(HARNESS, SID)["on"])
                self.ticks.clear()


class ATerminalReaderGetsRealChecks(Rig):
    def make_real(self, *, daily_cap: int = 240) -> tuple[live_lease.Leases, FakeRunner]:
        self.config = dataclasses.replace(self.config, live_monitor_daily_cap=daily_cap)
        self.transcript = self.state_dir / "terminal-session.jsonl"
        self.transcript.write_text('{"n":1}\n', encoding="utf-8")
        self.turns: list[dict[str, Any]] = []
        runner = FakeRunner()
        leases = live_lease.Leases(
            self.config,
            clock=lambda: self.now,
            row_for=lambda h, s: self.rows.get((h, s)),
            inputs_for=lambda *_: live_lease.Inputs(
                str(self.transcript), facts(*self.turns), GOAL, {"level": "none_or_low"}
            ),
            runner=runner,
            binary_resolver=lambda _name: "/synthetic/bin/claude",
            start_thread=False,
        )
        self.addCleanup(leases.close)
        return leases, runner

    def work(self, leases: live_lease.Leases, seconds: int) -> None:
        for offset in range(0, seconds, 20):
            self.now = NOW + offset
            leases.beat(HARNESS, SID, TAB_A)
            if offset % 60 == 0:
                with self.transcript.open("a", encoding="utf-8") as handle:
                    handle.write('{"n":2}\n')
                self.turns.append(
                    {
                        "fact_id": f"turn-{offset}",
                        "type": "user_message",
                        "at": self.now,
                        "reader_words": f"Check turn {offset}.",
                    }
                )
            leases.step()

    def test_a_terminal_reader_gets_three_hours_of_checks_and_keeps_the_level_at_rollover(
        self,
    ) -> None:
        leases, runner = self.make_real()
        leases.start(HARNESS, SID, TAB_A, holder_kind="terminal")
        self.work(leases, 10800)
        self.assertEqual(180, len(runner.calls))
        state = leases.state(HARNESS, SID)
        self.assertTrue(state["on"])
        self.assertEqual(("none_or_low", 180), (state["level"]["level"], state["level"]["checks"]))
        before = state["level"]
        self.now = NOW + 10800
        leases.beat(HARNESS, SID, TAB_A)
        self.assertEqual(before, leases.state(HARNESS, SID)["level"])
        leases.step()  # unchanged transcript at the next boundary sends nothing
        self.assertEqual(180, len(runner.calls))
        self.assertEqual(before, leases.state(HARNESS, SID)["level"])

    def test_an_idle_terminal_reader_spends_nothing_and_resumes_on_new_work(self) -> None:
        leases, runner = self.make_real()
        leases.start(HARNESS, SID, TAB_A, holder_kind="terminal")
        leases.step()
        before = leases.state(HARNESS, SID)["level"]
        for offset in range(20, 7220, 20):
            self.now = NOW + offset
            leases.beat(HARNESS, SID, TAB_A)
            leases.step()
        self.assertEqual(1, len(runner.calls))
        self.assertEqual(before, leases.state(HARNESS, SID)["level"])
        self.assertTrue(leases.state(HARNESS, SID)["on"])
        self.turns.append(
            {
                "fact_id": "new-work",
                "type": "user_message",
                "at": self.now,
                "reader_words": "Run the next check.",
            }
        )
        with self.transcript.open("a", encoding="utf-8") as handle:
            handle.write('{"n":2}\n')
        for _ in range(3):
            self.now += 20
            leases.beat(HARNESS, SID, TAB_A)
        leases.step()
        self.assertEqual(2, len(runner.calls))

    def test_a_terminal_reader_stopping_at_rollover_does_not_publish_a_late_reply(self) -> None:
        leases, runner = self.make_real()
        runner.hold = True
        leases.start(HARNESS, SID, TAB_A, holder_kind="terminal")
        # Keep the holder alive while advancing the fake clock to the boundary.
        for offset in range(20, 1800, 20):
            self.now = NOW + offset
            leases.beat(HARNESS, SID, TAB_A)
        worker = threading.Thread(target=leases.step)
        worker.start()
        try:
            self.assertTrue(runner.started.wait(timeout=5))
            self.now = NOW + 1800
            leases.beat(HARNESS, SID, TAB_A)
            live_monitor.ready(self.config, KEY, self.now)
            leases.stop(HARNESS, SID, TAB_A)
            leases.start(HARNESS, SID, TAB_A, holder_kind="terminal")
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertTrue(leases.state(HARNESS, SID)["on"])
            self.assertIsNone(leases.state(HARNESS, SID)["level"])
        finally:
            leases.stop_all("stopped")
            worker.join(timeout=5)
        self.assertEqual(1, lane_permission.monitor_status(self.config, now=self.now)["used"])

    def test_a_terminal_reader_in_a_working_loop_stops_at_the_boards_rolling_day_cap(self) -> None:
        leases, runner = self.make_real()
        # The shipped 240, with all but 35 already spent today: past the thirty of one
        # window, so the day's cap is what stops the loop.
        for _ in range(205):
            lane_permission.reserve_monitor(self.config, now=NOW)
        leases.start(HARNESS, SID, TAB_A, holder_kind="terminal")
        self.work(leases, 2400)
        state = leases.state(HARNESS, SID)
        self.assertEqual((False, "cap"), (state["on"], state["last_end"]["reason"]))
        self.assertEqual(35, len(runner.calls))
        self.assertEqual(240, lane_permission.monitor_status(self.config, now=self.now)["used"])


class TheTickerThread(Rig):
    def test_close_stops_the_ticker_and_cancels_a_check_in_flight(self) -> None:
        release = threading.Event()
        entered = threading.Event()

        def slow(_config: Any, _session_key: str, **_kwargs: Any) -> live_monitor.Tick:
            entered.set()
            release.wait(timeout=10)
            return live_monitor.Tick("skipped", "unchanged")

        fast = dataclasses.replace(self.config, live_monitor_ticker_sec=0.01)
        leases = live_lease.Leases(
            fast,
            clock=lambda: self.now,
            row_for=lambda h, s: self.rows.get((h, s)),
            inputs_for=lambda *_: live_lease.Inputs("/x", [], GOAL, {"level": "none_or_low"}),
            tick=slow,
            start_thread=True,
        )
        leases.start(HARNESS, SID, TAB_A)
        self.assertTrue(entered.wait(timeout=10))
        with mock.patch.object(live_monitor, "cancel_all") as cancelled:
            release.set()
            leases.close()
        cancelled.assert_called_with(fast, "stopped")
        self.assertFalse(leases.running())
        self.assertFalse(leases.state(HARNESS, SID)["on"])


if __name__ == "__main__":
    unittest.main()


class TerminalHeartbeatTest(Rig):
    def test_a_person_s_terminal_observes_an_ended_row_without_waiting_for_the_ticker(self) -> None:
        self.start(holder_kind="terminal")
        self.rows[(HARNESS, SID)]["ended_at"] = NOW
        answer = self.leases.beat(HARNESS, SID, TAB_A)
        self.assertFalse(answer["ok"])
        self.assertFalse(answer["state"]["on"])
        self.assertEqual("ended", answer["state"]["last_end"]["reason"])

    def test_a_person_s_terminal_observes_a_missing_row_and_carries_only_activity(self) -> None:
        self.rows[(HARNESS, SID)]["last_activity"] = NOW - 10
        self.start(holder_kind="terminal")
        self.assertEqual(NOW - 10, self.leases.beat(HARNESS, SID, TAB_A)["activity"])
        del self.rows[(HARNESS, SID)]
        answer = self.leases.beat(HARNESS, SID, TAB_A)
        self.assertFalse(answer["state"]["on"])

    def test_a_person_s_row_is_read_outside_the_lease_lock(self) -> None:
        self.start(holder_kind="terminal")
        original = self.leases._row_for

        def row(harness: str, sid: str) -> Any:
            self.assertTrue(self.leases._lock.acquire(blocking=False))
            self.leases._lock.release()
            return original(harness, sid)

        observed = mock.Mock(side_effect=row)
        self.leases._row_for = observed
        self.leases.beat(HARNESS, SID, TAB_A)
        observed.assert_called_once_with(HARNESS, SID)
