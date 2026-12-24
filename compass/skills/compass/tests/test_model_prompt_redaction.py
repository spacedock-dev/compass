from __future__ import annotations

import contextlib
import unittest
from unittest import mock

from compass_runtime import (
    goal_find,
    live_monitor,
    message_events,
    model_runners,
    observer,
    reading,
    reading_ledger,
    reading_prompt,
    session_summary,
    summary_jobs,
)
from compass_runtime.redaction import rows

from . import test_reading_final_call as final_tests
from .support import make_config
from .test_agent_words import _person


class ModelPrivacyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = make_config()
        self.marker = "violet" + str(73291)
        self.raw = "periwinkle " + "password" + "=" + self.marker
        self.masked = rows.redact_secrets(self.raw)
        self.assertFalse(self.marker in self.masked)

    def check_prompt(self, prompt: str) -> None:
        self.assertTrue("periwinkle" in prompt and "REDACTED" in prompt)
        self.assertFalse(self.marker in prompt)
        self.assertTrue(rows.redact_secrets(prompt) == prompt)

    def test_a_reader_can_never_launch_a_marked_prompt_in_tests(self) -> None:
        runner = mock.Mock()
        prepared = model_runners.PreparedClaude("/unused", "", "", None, runner, None, "unused")
        with (
            mock.patch.object(
                model_runners,
                "prepare_claude_exec",
                side_effect=lambda *_a, **_kw: contextlib.nullcontext(prepared),
            ),
            mock.patch.object(model_runners, "claude_lane_refusal", return_value="refused"),
        ):
            with self.assertRaisesRegex(AssertionError, "unredacted"):
                model_runners.codex_exec(
                    self.config, self.raw, output_cap_bytes=64, binary_resolver=lambda _: None
                )
            with self.assertRaisesRegex(AssertionError, "unredacted"):
                model_runners.claude_exec(self.config, self.raw, output_cap_bytes=64)
            with self.assertRaisesRegex(AssertionError, "unredacted"):
                prepared(self.raw, output_cap_bytes=64)
            prepared.system_prompt = self.raw
            with self.assertRaisesRegex(AssertionError, "unredacted"):
                prepared("safe", output_cap_bytes=64)
        self.assertEqual(0, runner.call_count)

    def test_a_reader_can_summarize_parent_and_child_goals_privately(self) -> None:
        with (
            mock.patch.object(model_runners, "codex_refusal", return_value=("", "")),
            mock.patch.object(model_runners, "codex_exec", return_value=("goal", "ok")) as send,
        ):
            for child in (False, True):
                model = observer.CodexGoalModel(self.config, child_assignment=child)
                model._summarize(self.raw, self.raw, mock.Mock())
                self.check_prompt(send.call_args.args[1])
            self.assertEqual(2, send.call_count)

    def test_a_reader_can_find_and_monitor_a_goal_and_summarize_marked_turns(self) -> None:
        prompt = goal_find.Prompt(1, "user", 100, None, self.raw)
        turn = live_monitor.Turn(1, "user", "asked", self.raw)
        line = session_summary._Line(1, mock.Mock(), "asked", self.raw)
        phase = mock.Mock()
        phase.title.text = self.raw
        earlier = session_summary._earlier([mock.Mock(phases=[phase])], self.config)
        self.check_prompt(earlier)
        summary = summary_jobs.ClaudeSummaryModel(mock.Mock(config=self.config), mock.Mock())
        with mock.patch.object(model_runners, "claude_exec", return_value=("", "failed")) as send:
            goal_find.find([prompt], reading.ClaudeReadingModel(self.config), goal_cap=256)
            summary(
                session_summary._prompt([line], 2, 2, earlier, self.config), output_cap_bytes=64
            )
            summary(session_summary._lede_prompt([line], self.config), output_cap_bytes=64)
            self.assertEqual(3, send.call_count)
            for call in send.call_args_list:
                self.check_prompt(call.args[1])
        prepared = mock.Mock(return_value=("", "failed"))
        with (
            mock.patch.object(live_monitor, "settings_refusal", return_value=""),
            mock.patch.object(
                model_runners, "prepare_claude_exec", return_value=contextlib.nullcontext(prepared)
            ),
            live_monitor.prepare(self.config) as monitor,
        ):
            monitor(live_monitor.build_prompt(self.raw, [turn]), output_cap_bytes=64)
        self.check_prompt(prepared.call_args.args[0])

    def test_a_readers_pressed_and_unasked_checks_hide_the_words_at_both_clis(self) -> None:
        ledger = reading_ledger.build_ledger([_person("rule", 100, self.raw)], "claude", "s1")
        for lean in (True, False):
            prompt, selection = reading_prompt.build_prompt(
                ledger, goal="Ship", max_bytes=20000, lean=lean
            )
            self.assertEqual(1, len(selection.entries))
            for name, model in (
                ("claude_exec", reading.ClaudeReadingModel),
                ("codex_exec", reading.CodexReadingModel),
            ):
                with mock.patch.object(model_runners, name, return_value=("", "ok")) as send:
                    model(self.config)(prompt, output_cap_bytes=64)
                    self.check_prompt(send.call_args.args[1])

    def test_a_readers_long_check_masks_the_source_before_maps_and_final_citations(self) -> None:
        case = final_tests.FinalCallTest()
        case.setUp()
        self.addCleanup(case.doCleanups)
        record = {"type": "user", "message": {"role": "user", "content": self.raw}}
        words = message_events.whole_message_words(self.config, record, "claude", 4096)
        self.check_prompt(words)
        case.facts[0] = _person("rule", 100, words)
        case.prepare()
        case.invoke()
        for calls in (case.fixture.calls, case.calls):
            self.assertEqual(1, len(calls))
            self.check_prompt(calls[0][1])
