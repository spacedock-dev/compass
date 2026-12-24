"""Analyze metadata is bounded, word-free, and follows the outcome store."""

from __future__ import annotations

import copy
import importlib
import importlib.util
import inspect
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest import mock

from compass_runtime import (
    analyze_capacity,
    analyze_diagnostics,
    annotation_discard,
    annotation_file,
    annotation_locks,
    annotation_readings,
    annotation_view,
    annotation_words,
    claude_settings,
    guarded_model,
    reading,
    reading_jobs,
    reading_prompt,
    reading_records,
    reading_wording,
    supervise,
)
from compass_runtime import annotations as annotation_store

from . import test_annotations, test_reading
from .support import make_runtime

if TYPE_CHECKING:
    from collections.abc import Callable


def diagnostic() -> dict[str, Any]:
    return {
        "version": 1,
        "input": {
            "kind": "actual-input",
            "prompt_bytes": 10,
            "elapsed_ms": 125,
            "outcome": "ok",
            "attempt_reserved": True,
            "model_invoked": True,
        },
        "capacity": None,
    }


class DiagnosticSchemaTest(unittest.TestCase):
    def validator(self) -> Any:
        self.assertIsNotNone(importlib.util.find_spec("compass_runtime.analyze_diagnostics"))
        return importlib.import_module("compass_runtime.analyze_diagnostics").validate

    def test_valid_input_and_current_policy_survive_without_words_or_false_fit_proof(self) -> None:
        validate = self.validator()
        value = diagnostic()
        admission = analyze_capacity.Admission(
            "codex", "secret model sentinel", "private system sentinel", requested_maximum=2_097_152
        )
        admission('A"界🙂\\')
        value["capacity"] = admission.measurement
        checked = validate(value)
        self.assertEqual(value, checked)
        self.assertIsNot(checked, value)
        checked["input"]["prompt_bytes"] = 1
        self.assertEqual(10, value["input"]["prompt_bytes"])
        self.assertNotIn("sentinel", json.dumps(checked))
        self.assertFalse(checked["capacity"]["fit_verified"])
        self.assertFalse(checked["capacity"]["policy_verified"])
        self.assertIsNone(checked["capacity"]["window_tokens"])

    def test_absent_measurements_are_unknown_and_capacity_requires_matching_actual_input(
        self,
    ) -> None:
        validate = self.validator()
        self.assertIsNone(validate(None))
        self.assertEqual(
            {"version": 1, "input": None, "capacity": None},
            validate({"version": 1, "input": None, "capacity": None}),
        )
        admission = analyze_capacity.Admission("codex", "unknown", "", requested_maximum=524_288)
        admission("abc")
        value = diagnostic()
        value["capacity"] = admission.measurement
        self.assertIsNone(validate(value))
        value["input"] = None
        self.assertIsNone(validate(value))

    def test_malformed_counts_labels_extra_fields_and_verification_claims_are_refused(self) -> None:
        validate = self.validator()
        admission = analyze_capacity.Admission("codex", "unknown", "", requested_maximum=524_288)
        admission('A"界🙂\\')
        base = diagnostic()
        base["capacity"] = admission.measurement
        corruptions = (
            ((), "version", True),
            ((), "words", "secret sentinel"),
            (("input",), "prompt_bytes", -1),
            (("input",), "prompt_bytes", True),
            (("input",), "elapsed_ms", float("nan")),
            (("input",), "elapsed_ms", 2**53),
            (("input",), "outcome", "secret sentinel"),
            (("input",), "kind", "capacity-preview"),
            (("input",), "model_invoked", "yes"),
            (("capacity",), "fit_verified", True),
            (("capacity",), "policy_verified", True),
            (("capacity",), "configuration_reason", "secret sentinel"),
            (("capacity",), "window_source", "secret sentinel"),
            (("capacity",), "prompt", "secret sentinel"),
            (("capacity",), "estimated_total_tokens", -1),
        )
        for path, key, wrong in corruptions:
            with self.subTest(path=path, key=key, wrong=wrong):
                value = copy.deepcopy(base)
                section = value
                for part in path:
                    section = section[part]
                section[key] = wrong
                self.assertIsNone(validate(value))


class DiagnosticStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config, self.state = make_runtime(
            state_dir=Path(directory.name), state_home=directory.name
        )
        annotation_store.annotate(self.config, self.state, "claude", "s1", goal="request", now=10)

    def record(self, value: Any, *, why: str = "", read_at: float = 90) -> str:
        operation = (
            annotation_readings.record_withheld if why else annotation_readings.record_reading
        )
        self.assertIn("analyze_diagnostic", inspect.signature(operation).parameters)
        arguments = (
            {"reason": why, "spent": False}
            if why
            else {
                "assessment": test_annotations.AReadingIsKeptBesideTheWordsItReadTest._assessment(
                    read_at=read_at
                )
            }
        )
        return operation(
            self.config, self.state, "claude", "s1", analyze_diagnostic=value, **arguments
        )

    def reopened(self) -> Any:
        return annotation_file.find(annotation_file.load(self.config), "claude", "s1")

    def test_reading_then_refusal_metadata_round_trip_beside_the_retained_assessment(self) -> None:
        value = diagnostic()
        self.assertEqual(annotation_words.OUTCOME_STORED, self.record(value))
        reopened = self.reopened()
        self.assertEqual(value, annotation_view.published(reopened)["reading_diagnostic"])
        self.assertEqual(value, reopened["reading_diagnostic"])
        refused = {"version": 1, "input": None, "capacity": None}
        self.assertEqual(
            annotation_words.OUTCOME_STORED,
            self.record(refused, why=reading_wording.WITHHELD_RECORD_UNREAD),
        )
        reopened = self.reopened()
        self.assertIn("assessment", reopened)
        self.assertEqual(refused, annotation_view.published(reopened)["reading_diagnostic"])

    def test_bad_metadata_is_refused_without_a_write_or_a_raw_sentinel(self) -> None:
        self.record(diagnostic())
        before = self.reopened()
        bad = {**diagnostic(), "private": "secret sentinel"}
        self.assertEqual(annotation_words.OUTCOME_REFUSED, self.record(bad))
        self.assertEqual(
            annotation_words.OUTCOME_REFUSED,
            self.record(bad, why=reading_wording.WITHHELD_MODEL_FAILED),
        )
        self.assertEqual(before, self.reopened())
        self.assertNotIn("sentinel", json.dumps(annotation_view.published(self.reopened())))

    def test_legacy_or_malformed_loaded_metadata_is_unknown_without_losing_the_assessment(
        self,
    ) -> None:
        self.record(diagnostic())
        path = Path(annotation_locks.store_path(self.config))
        stored = json.loads(path.read_text())
        stored["entries"][0]["reading_diagnostic"] = {"secret": "sentinel"}
        path.write_text(json.dumps(stored))
        reopened = self.reopened()
        self.assertIn("assessment", reopened)
        self.assertIsNone(annotation_view.published(reopened).get("reading_diagnostic"))
        self.record(None, read_at=100)
        self.assertIsNone(annotation_view.published(self.reopened()).get("reading_diagnostic"))

    def test_late_assessment_cannot_replace_diagnostics_and_clear_prevents_resurrection(
        self,
    ) -> None:
        value = diagnostic()
        self.record(value, read_at=100)
        late = {"version": 1, "input": None, "capacity": None}
        self.record(late, read_at=90)
        self.assertEqual(value, annotation_view.published(self.reopened())["reading_diagnostic"])
        annotation_discard.clear(self.config, self.state, "claude", "s1", now=110)
        self.assertEqual(annotation_words.OUTCOME_REFUSED, self.record(value, read_at=120))
        self.assertEqual(
            annotation_words.OUTCOME_REFUSED,
            self.record(value, why=reading_wording.WITHHELD_MODEL_FAILED),
        )
        self.assertIsNone(annotation_view.published(self.reopened()).get("reading_diagnostic"))

    def test_store_serialization_and_direct_publication_do_not_carry_unvalidated_metadata(
        self,
    ) -> None:
        self.record(diagnostic())
        entry = self.reopened()
        entry["reading_diagnostic"] = {"secret": "sentinel"}
        self.assertNotIn("sentinel", json.dumps(annotation_view.published(entry)))
        self.assertTrue(annotation_file.save(self.config, [entry]))
        self.assertNotIn("sentinel", Path(annotation_locks.store_path(self.config)).read_text())

    def test_input_reservation_must_agree_with_the_outcomes_spend_flag(self) -> None:
        self.assertEqual(
            annotation_words.OUTCOME_REFUSED,
            self.record(diagnostic(), why=reading_wording.WITHHELD_MODEL_FAILED),
        )
        self.assertNotIn("readings", self.reopened())


class ProducerDiagnosticTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config, _ = make_runtime(state_dir=Path(directory.name), state_home=directory.name)
        patcher = mock.patch.object(supervise, "_SHUTDOWN", threading.Event())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.snapshots: list[dict[str, Any]] = []
        self.prompts: list[str] = []

    def produce(self, **over: Any) -> Any:
        self.assertIn("on_diagnostic", inspect.signature(reading.produce).parameters)

        def model(prompt: str, **_kwargs: Any) -> tuple[str, str]:
            self.prompts.append(prompt)
            return "{}", "ok"

        guarded = guarded_model.GuardedModel(
            self.config,
            model,
            lambda: 200.0,
            admit_prompt=analyze_capacity.Admission(
                "codex", "unknown", "", requested_maximum=524_288
            ),
        )
        arguments: dict[str, Any] = {
            "now": 200.0,
            "stamp_text": "fixture",
            "model": guarded,
            "read_agent_words": True,
            "on_diagnostic": self.snapshots.append,
        }
        arguments.update(over)
        return reading.produce(
            self.config,
            {"harness": "claude", "sid": "s1", "state": "working"},
            [{"n": 1, "at": 50.0, "goal": "request"}],
            [test_reading.WhatOnePressActuallyCostsAndProduces.FACT],
            **arguments,
        )

    def test_prepared_bytes_match_actual_call_and_unknown_source_stays_unknown(self) -> None:
        self.produce()
        diagnostic = self.snapshots[-1]
        self.assertEqual(len(self.prompts[0].encode()), diagnostic["prepared"]["prompt_bytes"])
        self.assertEqual(
            diagnostic["prepared"]["prompt_bytes"], diagnostic["input"]["prompt_bytes"]
        )
        self.assertEqual(1, diagnostic["selection"]["selected_messages"])
        self.assertIsNone(diagnostic["selection"]["selected_source_characters"])
        self.assertIsNone(diagnostic["selection"]["expanded_message_characters"])
        self.assertNotIn("whole", json.dumps(diagnostic))
        self.assertNotIn("request", json.dumps(diagnostic).replace("requested_maximum", ""))

    def test_postassembly_error_keeps_prepared_measurement_without_invocation(self) -> None:
        def broken() -> Any:
            raise RuntimeError("private source sentinel")

        with self.assertRaisesRegex(RuntimeError, "private source sentinel"):
            self.produce(record_coverage_lookup=broken)
        diagnostic = self.snapshots[-1]
        self.assertGreater(diagnostic["prepared"]["prompt_bytes"], 0)
        self.assertIsNone(diagnostic["input"])
        self.assertIsNone(diagnostic["capacity"])
        self.assertEqual([], self.prompts)
        self.assertNotIn("sentinel", json.dumps(diagnostic))

    def test_reused_sink_early_refusal_resets_prepared_and_model_measurements(self) -> None:
        self.produce()
        self.produce(record_withheld=reading_wording.WITHHELD_RECORD_UNREAD)
        self.assertEqual(
            {"version": 1, "input": None, "capacity": None, "prepared": None, "selection": None},
            self.snapshots[-1],
        )

    def test_serialized_message_bytes_and_partial_characters_come_from_the_printed_row(
        self,
    ) -> None:
        self.assertIn("measure", inspect.signature(reading_prompt.build_prompt).parameters)
        words = '界🙂"\\' * 3000
        row: reading_records.LedgerEntry = {
            "id": "a",
            "at": 10.0,
            "type": "agent_message",
            "by": "agent",
            "author": "agent",
            "source": "transcript",
            "summary": "short",
            "agent_words": json.dumps("old excerpt"),
        }
        prompt, selected = reading_prompt.build_prompt(
            [row],
            goal="request",
            max_bytes=16000,
            measure=True,
            message_lookup=lambda _wanted, _cap: [
                {"id": "a", "at": 10.0, "words": words, "total": len(words)}
            ],
        )
        coverage = selected.diagnostic
        assert coverage is not None
        self.assertEqual(1, coverage["eligible_messages"])
        self.assertEqual(1, coverage["selected_messages"])
        printed = next(line for line in prompt.splitlines(keepends=True) if line.startswith("[1]"))
        self.assertEqual(len(printed.encode()), coverage["serialized_message_bytes"])
        self.assertEqual(selected.entries[0]["text_read"], coverage["expanded_message_characters"])
        self.assertGreater(coverage["expanded_message_characters"], 0)
        self.assertLess(
            coverage["expanded_message_characters"], coverage["selected_source_characters"]
        )
        self.assertEqual(len(words), coverage["selected_source_characters"])
        self.assertNotIn("whole", coverage)
        _, ordinary = reading_prompt.build_prompt([row], goal="request", max_bytes=16000)
        self.assertIsNone(ordinary.diagnostic)

    def test_unselected_rows_do_not_turn_selected_counts_into_whole_source_coverage(self) -> None:
        rows: list[reading_records.LedgerEntry] = [
            {
                "id": str(index),
                "at": float(index),
                "type": "agent_message",
                "by": "agent",
                "author": "agent",
                "source": "transcript",
                "summary": "x" * 3000,
                "agent_words": json.dumps("not necessarily printed"),
            }
            for index in (1, 2)
        ]
        prompt, selected = reading_prompt.build_prompt(
            rows, goal="request", max_bytes=6000, measure=True
        )
        coverage = selected.diagnostic
        assert coverage is not None
        self.assertEqual(2, coverage["eligible_messages"])
        self.assertEqual(1, coverage["selected_messages"])
        self.assertIsNone(coverage["expanded_message_characters"])
        self.assertIsNone(coverage["selected_source_characters"])
        printed = next(line for line in prompt.splitlines(keepends=True) if line.startswith("[1]"))
        self.assertEqual(len(printed.encode()), coverage["serialized_message_bytes"])

    def test_empty_selection_keeps_measured_construction_but_has_no_model_trace(self) -> None:
        result = self.produce(max_prompt_bytes=1)
        self.assertIsNone(result[0])
        diagnostic = self.snapshots[-1]
        self.assertEqual(0, diagnostic["prepared"]["prompt_bytes"])
        self.assertEqual(0, diagnostic["selection"]["selected_entries"])
        self.assertEqual(1, diagnostic["selection"]["eligible_entries"])
        self.assertIsNone(diagnostic["input"])
        self.assertEqual([], self.prompts)

    def test_captured_preparation_rejects_word_fields_and_impossible_counts(self) -> None:
        self.produce()
        validate = importlib.import_module("compass_runtime.analyze_diagnostics").validate
        base = self.snapshots[-1]
        for section, key, value in (
            ("prepared", "prompt_bytes", True),
            ("prepared", "build_elapsed_ms", -1),
            ("prepared", "words", "sentinel"),
            ("selection", "selected_entries", 2**53),
            ("selection", "selected_messages", 100),
            ("selection", "selected_source_characters", -1),
            ("selection", "serialized_message_bytes", base["prepared"]["prompt_bytes"] + 1),
            ("selection", "whole", True),
        ):
            with self.subTest(section=section, key=key):
                corrupt = copy.deepcopy(base)
                corrupt[section][key] = value
                self.assertIsNone(validate(corrupt))


def overflow_diagnostic(prompt_bytes: int = 400_000) -> dict[str, Any]:
    """A press that Claude Code refused for its size, as the store keeps it."""
    value = diagnostic()
    value["input"].update(prompt_bytes=prompt_bytes, outcome="context-limit")
    value["cli_failure"] = {
        "reason": "context-limit",
        "source": "stdout",
        "returncode": 1,
        "api_status": None,
        "reported_tokens": 215_000,
        "reported_limit": 200_000,
    }
    return value


class CliFailureSchemaTest(unittest.TestCase):
    """The closed copy of a failed Claude Code call: labels and small numbers, never words."""

    def setUp(self) -> None:
        self.module = importlib.import_module("compass_runtime.analyze_diagnostics")

    def test_a_context_limit_and_an_http_status_survive_as_closed_fields(self) -> None:
        value = overflow_diagnostic()
        self.assertEqual(value, self.module.validate(value))
        http = diagnostic()
        http["input"]["outcome"] = "error"
        http["cli_failure"] = {
            "reason": "unknown",
            "source": "stderr",
            "returncode": 1,
            "api_status": 529,
            "reported_tokens": None,
            "reported_limit": None,
        }
        self.assertEqual(http, self.module.validate(http))
        bare = copy.deepcopy(http)
        bare["cli_failure"].update(source="none", api_status=None)
        self.assertEqual(bare, self.module.validate(bare))

    def test_anything_but_the_closed_fields_drops_the_whole_record(self) -> None:
        corruptions: tuple[tuple[str, Any], ...] = (
            ("message", "PRIVATE token-secret"),
            ("reason", "PRIVATE"),
            ("reason", "none"),
            ("source", "both"),
            ("returncode", 0),
            ("returncode", True),
            ("returncode", 256),
            # A signal is Compass or the system ending the call, never Claude Code's own failure.
            ("returncode", -9),
            ("returncode", -1),
            ("returncode", "1"),
            ("api_status", 399),
            ("api_status", 600),
            ("api_status", 400.0),
            ("api_status", "400"),
            ("reported_tokens", None),
            ("reported_tokens", 0),
            ("reported_tokens", 10**9),
            ("reported_limit", -1),
            ("reported_limit", "200000"),
        )
        for key, wrong in corruptions:
            with self.subTest(key=key, wrong=wrong):
                value = overflow_diagnostic()
                value["cli_failure"][key] = wrong
                self.assertIsNone(self.module.validate(value))

    def test_the_failure_must_agree_with_the_input_it_reports_on(self) -> None:
        changes: tuple[Callable[[dict[str, Any]], Any], ...] = (
            lambda v: v.update(input=None, capacity=None),
            lambda v: v["input"].update(outcome="error"),
            lambda v: v["input"].update(model_invoked=False),
            lambda v: v["cli_failure"].update(
                reason="unknown", reported_tokens=None, reported_limit=None
            ),
            lambda v: v["cli_failure"].update(source="none"),
        )
        for change in changes:
            value = overflow_diagnostic()
            change(value)
            with self.subTest(value=json.dumps(value)[-160:]):
                self.assertIsNone(self.module.validate(value))
        numbers_without_overflow = overflow_diagnostic()
        numbers_without_overflow["input"]["outcome"] = "error"
        numbers_without_overflow["cli_failure"]["reason"] = "rate-limited"
        self.assertIsNone(self.module.validate(numbers_without_overflow))

    def test_a_reader_gets_a_learned_date_only_from_a_closed_integer_record(self) -> None:
        value = diagnostic()
        value["sizing"] = {
            "configured_prompt_bytes": 524_288,
            "sized_prompt_bytes": 19_674,
            "reported_limit": 151_000,
            "learned_at": 1_700_000_100,
        }
        self.assertEqual(value, self.module.validate(value))
        for invalid in ("PRIVATE", 0, True, 253_402_300_800):
            with self.subTest(invalid=invalid):
                value["sizing"]["learned_at"] = invalid
                self.assertIsNone(self.module.validate(value))

    def test_sizing_is_closed_and_never_above_the_setting_or_below_the_floor(self) -> None:
        value = diagnostic()
        value["sizing"] = {
            "configured_prompt_bytes": 524_288,
            "sized_prompt_bytes": 279_069,
            "reported_limit": 200_000,
        }
        self.assertEqual(value, self.module.validate(value))
        for key, wrong in (
            ("sized_prompt_bytes", 524_288),
            ("sized_prompt_bytes", 16_383),
            ("configured_prompt_bytes", 2_097_153),
            ("reported_limit", 0),
            ("words", "PRIVATE"),
        ):
            with self.subTest(key=key, wrong=wrong):
                corrupt = copy.deepcopy(value)
                corrupt["sizing"][key] = wrong
                self.assertIsNone(self.module.validate(corrupt))

    def test_the_floor_is_the_settings_minimum(self) -> None:
        from compass_runtime import settings  # noqa: PLC0415 - the one comparison here

        self.assertEqual(settings.ANALYZE_PROMPT_MIN_BYTES, self.module.SIZING_FLOOR_BYTES)
        self.assertEqual(2_097_152, self.module.SIZING_CEILING_BYTES)
        self.assertEqual(settings.LIMITS[0].key, "analyze_prompt_bytes")
        self.assertEqual(settings.LIMITS[0].maximum, self.module.SIZING_CEILING_BYTES)


def sizing_state(configured: int = 524_288, sized: int = 279_069) -> dict[str, Any]:
    """The stored smaller size after an overflow, as `prompt_sizing_after` writes it."""
    return {
        "configured_prompt_bytes": configured,
        "sized_prompt_bytes": sized,
        "reported_limit": 200_000,
        "provider": "claude",
    }


def cancelled_diagnostic() -> dict[str, Any]:
    """A press that ran and failed, stored without a failure copy (a Cancel or a stop)."""
    value = diagnostic()
    value["input"]["outcome"] = "error"
    return value


class NextPressSizingTest(unittest.TestCase):
    """After a context limit, presses read less until the reader changes the Prompt size limit.

    Owner, 2026-12-02: the smaller size lasts until the setting changes, not for one press.
    """

    def setUp(self) -> None:
        self.module = importlib.import_module("compass_runtime.analyze_diagnostics")

    def after(
        self, existing: Any, last: Any, configured: int = 524_288, provider: str = "claude"
    ) -> Any:
        return self.module.prompt_sizing_after(existing, last, configured, provider)

    def test_the_next_budget_scales_the_sent_bytes_by_the_reported_limit_with_a_margin(
        self,
    ) -> None:
        # 400,000 bytes measured at ~215,000 tokens; three quarters of a 200,000-token limit.
        state = self.after(None, overflow_diagnostic())
        self.assertEqual(sizing_state(sized=400_000 * 200_000 * 3 // (215_000 * 4)), state)
        budget, sizing = self.module.next_prompt_bytes(state, 524_288, "claude")
        self.assertEqual(279_069, budget)
        self.assertEqual(
            {
                "configured_prompt_bytes": 524_288,
                "sized_prompt_bytes": 279_069,
                "reported_limit": 200_000,
            },
            sizing,
        )
        checked = diagnostic()
        checked["sizing"] = sizing
        self.assertIsNotNone(self.module.validate(checked))

    def test_the_setting_still_caps_and_the_floor_still_holds(self) -> None:
        # Any change to the setting reads at the new setting, a lower one included.
        state = self.after(None, overflow_diagnostic())
        self.assertEqual((100_000, None), self.module.next_prompt_bytes(state, 100_000, "claude"))
        small = self.after(None, overflow_diagnostic(prompt_bytes=20_000))
        budget, sizing = self.module.next_prompt_bytes(small, 524_288, "claude")
        self.assertEqual(16_384, budget)
        self.assertEqual(16_384, sizing["sized_prompt_bytes"])

    def test_nothing_is_sized_when_the_last_check_cannot_be_read_less(self) -> None:
        tiny = overflow_diagnostic(prompt_bytes=16_384)
        self.assertIsNone(self.after(None, tiny))
        self.assertEqual((524_288, None), self.module.next_prompt_bytes(None, 524_288, "claude"))
        self.assertIsNone(self.module.sized_prompt_bytes(16_384, 215_000, 200_000))
        self.assertEqual(16_384, self.module.sized_prompt_bytes(16_385, 215_000, 200_000))
        # An overflow at the floor keeps the size already in force rather than dropping it.
        state = sizing_state(sized=16_384)
        self.assertEqual(state, self.after(state, tiny))

    def test_any_other_last_outcome_leaves_the_smaller_size_in_force(self) -> None:
        # Inverted by the 2026-12-02 ruling: this test once held that any other outcome put the
        # setting back. Now no outcome but a changed setting does.
        no_numbers = overflow_diagnostic()
        no_numbers["cli_failure"].update(reported_tokens=None, reported_limit=None)
        http = overflow_diagnostic()
        http["input"]["outcome"] = "error"
        http["cli_failure"].update(
            reason="unknown", api_status=400, reported_tokens=None, reported_limit=None
        )
        early = {"version": 1, "input": None, "capacity": None}
        refused = diagnostic()
        refused["input"].update(outcome="refused", model_invoked=False, attempt_reserved=False)
        state = sizing_state()
        for last in (
            None,
            early,
            refused,
            cancelled_diagnostic(),
            diagnostic(),
            no_numbers,
            http,
            {"secret": "PRIVATE"},
        ):
            with self.subTest(last=json.dumps(last)[:80]):
                self.assertEqual(state, self.after(state, last))
                self.assertIsNone(self.after(None, last))
                budget, _ = self.module.next_prompt_bytes(
                    self.after(state, last), 524_288, "claude"
                )
                self.assertEqual(279_069, budget)

    def test_a_second_overflow_shrinks_from_the_bytes_that_press_sent(self) -> None:
        state = self.after(None, overflow_diagnostic())
        again = self.after(state, overflow_diagnostic(prompt_bytes=270_000))
        self.assertEqual(sizing_state(sized=270_000 * 200_000 * 3 // (215_000 * 4)), again)
        self.assertLess(again["sized_prompt_bytes"], state["sized_prompt_bytes"])

    def test_a_changed_setting_reads_at_the_new_setting_and_drops_the_old_size(self) -> None:
        state = self.after(None, overflow_diagnostic())
        for changed in (100_000, 1_048_576):
            with self.subTest(changed=changed):
                self.assertEqual(
                    (changed, None), self.module.next_prompt_bytes(state, changed, "claude")
                )
                # The next Claude outcome at the new setting leaves no stale size behind.
                self.assertIsNone(self.after(state, diagnostic(), configured=changed))
        # Setting it back before a press finds the size where it was.
        self.assertEqual(279_069, self.module.next_prompt_bytes(state, 524_288, "claude")[0])

    def test_a_codex_press_neither_uses_nor_clears_the_claude_size(self) -> None:
        state = self.after(None, overflow_diagnostic())
        self.assertEqual((524_288, None), self.module.next_prompt_bytes(state, 524_288, "codex"))
        self.assertEqual(state, self.after(state, diagnostic(), provider="codex"))
        self.assertEqual(state, self.after(state, diagnostic(), 1_048_576, "codex"))
        self.assertIsNone(self.after(None, overflow_diagnostic(), provider="codex"))

    def test_the_stored_size_is_closed(self) -> None:
        self.assertEqual(sizing_state(), self.module.prompt_sizing(sizing_state()))
        for key, wrong in (
            ("provider", "codex"),
            ("provider", None),
            ("sized_prompt_bytes", 524_288),
            ("sized_prompt_bytes", 16_383),
            ("configured_prompt_bytes", 2_097_153),
            ("configured_prompt_bytes", True),
            ("reported_limit", 0),
            ("words", "PRIVATE"),
        ):
            with self.subTest(key=key, wrong=wrong):
                corrupt = sizing_state()
                corrupt[key] = wrong
                self.assertIsNone(self.module.prompt_sizing(corrupt))
                self.assertEqual(
                    (524_288, None), self.module.next_prompt_bytes(corrupt, 524_288, "claude")
                )

    def test_a_limit_the_cli_estimated_under_still_reads_less(self) -> None:
        # The provider refused although the CLI's estimate fit: the margin alone still shrinks it.
        self.assertEqual(300_000, self.module.sized_prompt_bytes(400_000, 150_000, 200_000))


class CliFailureStoreTest(unittest.TestCase):
    """The closed copy reaches the store and the published row as validated, and nothing else."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config, self.state = make_runtime(
            state_dir=Path(directory.name), state_home=directory.name
        )
        annotation_store.annotate(self.config, self.state, "claude", "s1", goal="request", now=10)

    def reopened(self) -> Any:
        return annotation_file.find(annotation_file.load(self.config), "claude", "s1")

    def test_the_closed_failure_round_trips_and_is_published(self) -> None:
        value = overflow_diagnostic()
        self.assertEqual(
            annotation_words.OUTCOME_STORED,
            self.record(value, why=reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED),
        )
        reopened = self.reopened()
        self.assertEqual(value, reopened["reading_diagnostic"])
        self.assertEqual(value, annotation_view.published(reopened)["reading_diagnostic"])

    def record(self, value: Any, *, why: str) -> str:
        return annotation_readings.record_withheld(
            self.config,
            self.state,
            "claude",
            "s1",
            reason=why,
            spent=True,
            analyze_diagnostic=value,
        )

    def test_a_planted_word_in_a_loaded_failure_drops_it_on_load_and_publication(self) -> None:
        self.record(overflow_diagnostic(), why=reading_wording.WITHHELD_CONTEXT_LIMIT)
        path = Path(annotation_locks.store_path(self.config))
        stored = json.loads(path.read_text())
        stored["entries"][0]["reading_diagnostic"]["cli_failure"]["message"] = "PRIVATE"
        path.write_text(json.dumps(stored))
        reopened = self.reopened()
        self.assertNotIn("reading_diagnostic", reopened)
        self.assertNotIn("PRIVATE", json.dumps(annotation_view.published(reopened)))


class PromptSizingStoreTest(unittest.TestCase):
    """The smaller size an overflow sets is stored apart from the press record, and kept."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config, self.state = make_runtime(
            state_dir=Path(directory.name), state_home=directory.name
        )
        annotation_store.annotate(self.config, self.state, "claude", "s1", goal="request", now=10)
        self.press = analyze_diagnostics.PressSetting(524_288, "claude")

    def reopened(self) -> Any:
        return annotation_file.find(annotation_file.load(self.config), "claude", "s1")

    def withheld(self, value: Any, why: str, **kwargs: Any) -> str:
        return annotation_readings.record_withheld(
            self.config,
            self.state,
            "claude",
            "s1",
            reason=why,
            spent=True,
            analyze_diagnostic=value,
            **kwargs,
        )

    def test_an_overflow_stores_the_size_and_every_later_outcome_keeps_it(self) -> None:
        self.withheld(
            overflow_diagnostic(),
            reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
            prompt_setting=self.press,
        )
        self.assertEqual(sizing_state(), self.reopened()["prompt_sizing"])
        # A cancelled press, a refusal, a recovered marker and an edited goal each leave it.
        self.withheld(
            cancelled_diagnostic(), reading_wording.WITHHELD_CANCELLED, prompt_setting=self.press
        )
        self.withheld(None, reading_wording.WITHHELD_INTERRUPTED)
        annotation_store.annotate(self.config, self.state, "claude", "s1", goal="edited", now=20)
        self.assertEqual(sizing_state(), self.reopened()["prompt_sizing"])
        # Publication without the current setting cannot say what budget is active.
        public = annotation_view.published(self.reopened())
        self.assertNotIn("prompt_sizing", public)
        self.assertNotIn("prompt_sizing", json.dumps(public))

    def test_a_changed_setting_drops_it_at_the_next_claude_outcome(self) -> None:
        self.withheld(
            overflow_diagnostic(),
            reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
            prompt_setting=self.press,
        )
        self.withheld(
            cancelled_diagnostic(),
            reading_wording.WITHHELD_CLAUDE_FAILED,
            prompt_setting=analyze_diagnostics.PressSetting(1_048_576, "claude"),
        )
        self.assertNotIn("prompt_sizing", self.reopened())

    def succeeded(self, press: analyze_diagnostics.PressSetting) -> str:
        criteria = {
            name: {
                "result": reading_wording.RESULT_UNVERIFIABLE,
                "cites": (),
                "detail": "",
                "clause": "",
            }
            for name in (reading_records.CONSTRAINT_GOAL,)
        }
        assessment: Any = {
            "revision_read": 1,
            "stamp": "",
            "cutoff": "",
            "scope": reading_wording.SCOPE_FINAL,
            "scope_text": reading_wording.SCOPE_TEXT[reading_wording.SCOPE_FINAL],
            "ended_at_read": 99.0,
            "criteria": criteria,
        }
        return annotation_readings.record_reading(
            self.config, self.state, "claude", "s1", assessment=assessment, prompt_setting=press
        )

    def test_a_success_keeps_it_at_the_same_setting_and_drops_it_at_another(self) -> None:
        self.withheld(
            overflow_diagnostic(),
            reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
            prompt_setting=self.press,
        )
        self.succeeded(self.press)
        self.assertEqual(sizing_state(), self.reopened()["prompt_sizing"])
        # The reader changed the limit and the check read in full: setting it back reads in full too.
        self.succeeded(analyze_diagnostics.PressSetting(262_144, "claude"))
        self.assertNotIn("prompt_sizing", self.reopened())

    def test_a_planted_word_drops_the_stored_size_on_load(self) -> None:
        self.withheld(
            overflow_diagnostic(),
            reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
            prompt_setting=self.press,
        )
        path = Path(annotation_locks.store_path(self.config))
        stored = json.loads(path.read_text())
        stored["entries"][0]["prompt_sizing"]["words"] = "PRIVATE"
        path.write_text(json.dumps(stored))
        self.assertNotIn("prompt_sizing", self.reopened())
        self.withheld(None, reading_wording.WITHHELD_INTERRUPTED)
        self.assertNotIn("PRIVATE", path.read_text())


# What Claude Code 2.1.333 prints on an overflow (docs/captures/claude/
# cli-failure-shapes-2.1.333-macos), with words a provider could echo planted after the template.
CLI_OVERFLOW = (
    "Prompt is too long · the request is ~215000 tokens (limit 200000) but this "
    "conversation is only ~2524 tokens PRIVATE token-secret /Users/alice alice@example.com\n"
).encode()
PLANTED = ("PRIVATE", "token-secret", "/Users/alice", "@example")


class ClaudeFailureCaptureTest(unittest.TestCase):
    """The model, the guard and the producer carry the closed copy, and never a CLI word."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config, _ = make_runtime(state_dir=Path(directory.name), state_home=directory.name)
        for patcher in (
            mock.patch.object(supervise, "_SHUTDOWN", threading.Event()),
            mock.patch.object(
                claude_settings,
                "resolve",
                return_value=claude_settings.Controls(deployment="direct"),
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def model(
        self, *, stdout: bytes = b"", stderr: bytes = b"", raises: Any = None, returncode: int = 1
    ) -> Any:
        def runner(command: list[str], **kwargs: Any) -> Any:
            kwargs["stdout"].write(stdout)
            kwargs["stderr"].write(stderr)
            if raises is not None:
                raise raises
            return subprocess.CompletedProcess(command, returncode)

        return reading.ClaudeReadingModel(
            self.config, runner=runner, binary_resolver=lambda _n: "/synthetic/claude", analyze=True
        )

    def assert_wordless(self, *values: Any) -> None:
        encoded = json.dumps(values)
        for word in PLANTED:
            self.assertNotIn(word, encoded)

    def test_an_overflow_keeps_its_closed_copy_and_names_the_smaller_next_press(self) -> None:
        model = self.model(stdout=CLI_OVERFLOW)
        self.assertEqual(("", "context-limit"), model("x" * 40_000, output_cap_bytes=64))
        self.assertEqual(
            {
                "reason": "context-limit",
                "source": "stdout",
                "returncode": 1,
                "api_status": None,
                "reported_tokens": 215_000,
                "reported_limit": 200_000,
            },
            model.cli_failure,
        )
        self.assertEqual(reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED, model.failure_reason())
        self.assert_wordless(model.cli_failure, model.diagnostic)

    def test_an_overflow_that_cannot_read_less_keeps_the_settings_sentence(self) -> None:
        for prompt in ("x" * 100, "x" * 16_384):
            with self.subTest(size=len(prompt)):
                model = self.model(stdout=CLI_OVERFLOW)
                self.assertEqual(("", "context-limit"), model(prompt, output_cap_bytes=64))
                self.assertEqual(reading_wording.WITHHELD_CONTEXT_LIMIT, model.failure_reason())
        unnumbered = self.model(stdout=b"Prompt is too long PRIVATE")
        unnumbered("x" * 40_000, output_cap_bytes=64)
        self.assertEqual(reading_wording.WITHHELD_CONTEXT_LIMIT, unnumbered.failure_reason())

    def test_an_http_status_and_a_wordless_failure_keep_only_closed_fields(self) -> None:
        model = self.model(stdout=b"API Error: 529 Overloaded PRIVATE token-secret")
        self.assertEqual(("", "failed"), model("p", output_cap_bytes=64))
        self.assertEqual(
            {
                "reason": "unknown",
                "source": "stdout",
                "returncode": 1,
                "api_status": 529,
                "reported_tokens": None,
                "reported_limit": None,
            },
            model.cli_failure,
        )
        self.assertEqual(reading_wording.WITHHELD_CLAUDE_FAILED, model.failure_reason())
        silent = self.model(stderr=b"something else PRIVATE")
        silent("p", output_cap_bytes=64)
        self.assertEqual("none", silent.cli_failure["source"])
        self.assertIsNone(silent.cli_failure["api_status"])
        self.assert_wordless(model.cli_failure, silent.cli_failure)

    def test_an_overflow_with_a_zero_figure_keeps_the_label_and_no_figures(self) -> None:
        model = self.model(stdout="Prompt is too long \u00b7 ~0 tokens (limit 0) PRIVATE".encode())
        self.assertEqual(("", "context-limit"), model("x" * 40_000, output_cap_bytes=64))
        self.assertEqual(
            {
                "reason": "context-limit",
                "source": "stdout",
                "returncode": 1,
                "api_status": None,
                "reported_tokens": None,
                "reported_limit": None,
            },
            model.cli_failure,
        )
        self.assertEqual(reading_wording.WITHHELD_CONTEXT_LIMIT, model.failure_reason())

    def test_no_closed_copy_when_a_signal_ended_the_call(self) -> None:
        # A Cancel or a stop kills the process group: exit -9, which is not Claude Code failing.
        model = self.model(stdout=CLI_OVERFLOW, returncode=-9)
        model("x" * 40_000, output_cap_bytes=64)
        self.assertIsNone(model.cli_failure)

    def test_no_closed_copy_without_a_nonzero_exit(self) -> None:
        timed_out = self.model(stdout=CLI_OVERFLOW, raises=subprocess.TimeoutExpired("P", 1))
        timed_out("p", output_cap_bytes=64)
        self.assertIsNone(timed_out.cli_failure)
        fresh = self.model()
        self.assertIsNone(fresh.cli_failure)

    def test_the_closed_copy_rides_the_guard_into_the_producer_snapshot(self) -> None:
        snapshots: list[dict[str, Any]] = []
        guarded = guarded_model.GuardedModel(
            self.config,
            self.model(stdout=CLI_OVERFLOW),
            lambda: 200.0,
            admit_prompt=analyze_capacity.Admission(
                "codex", "unknown", "", requested_maximum=524_288
            ),
        )
        assessment, why, spent = reading.produce(
            self.config,
            {"harness": "claude", "sid": "s1", "state": "working"},
            [{"n": 1, "at": 50.0, "goal": "request"}],
            [test_reading.WhatOnePressActuallyCostsAndProduces.FACT],
            now=200.0,
            stamp_text="fixture",
            model=guarded,
            read_agent_words=True,
            on_diagnostic=snapshots.append,
        )
        self.assertIsNone(assessment)
        # The fixture's prompt is under the floor, so the next press cannot read less.
        self.assertEqual(reading_wording.WITHHELD_CONTEXT_LIMIT, why)
        self.assertTrue(spent)
        last = snapshots[-1]
        self.assertEqual("context-limit", last["input"]["outcome"])
        self.assertEqual(200_000, last["cli_failure"]["reported_limit"])
        self.assertEqual(last, analyze_diagnostics.validate(last))
        self.assert_wordless(snapshots)

    def test_a_guard_whose_model_never_ran_reports_no_failure(self) -> None:
        model = self.model(stdout=CLI_OVERFLOW)
        model("x", output_cap_bytes=64)
        guarded = guarded_model.GuardedModel(self.config, model, lambda: 200.0)
        self.assertIsNone(guarded.cli_failure)

    def test_the_sized_sentence_is_chosen_only_for_a_context_limit(self) -> None:
        class Told:
            def __init__(self, reason: str) -> None:
                self.reason = reason

            def failure_reason(self) -> str:
                return self.reason

        sized = Told(reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED)
        self.assertEqual(
            (reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED, True),
            reading._call_failed(cast("Any", sized), "context-limit"),
        )
        self.assertEqual(
            (reading_wording.WITHHELD_CONTEXT_LIMIT, True),
            reading._call_failed(cast("Any", Told("PRIVATE")), "context-limit"),
        )
        self.assertEqual(
            (reading_wording.WITHHELD_CONTEXT_LIMIT, True),
            reading._call_failed(cast("Any", object()), "context-limit"),
        )
        # A failure that is not a context limit can never borrow the promise.
        self.assertEqual(
            (reading_wording.WITHHELD_MODEL_FAILED, True),
            reading._call_failed(cast("Any", sized), "failed"),
        )

    def test_the_sized_sentence_promises_less_in_plain_words(self) -> None:
        sentence = reading_wording.WITHHELD[reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED]
        self.assertEqual(
            "This session is too large for Claude Code to read in one check. The check was "
            "counted and no new reading was saved. Until you change the Prompt size limit, checks will "
            "read less of the session.",
            sentence,
        )


class SizedPromiseWriteTest(unittest.TestCase):
    """The job keeps the smaller-next-press sentence only beside a record that supports it."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config, self.state = make_runtime(
            state_dir=Path(directory.name), state_home=directory.name
        )
        annotation_store.annotate(self.config, self.state, "claude", "s1", goal="request", now=10)

    def write(
        self,
        diagnostic: dict[str, Any] | None,
        why: str = reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED,
        setting: analyze_diagnostics.PressSetting | None = None,
    ) -> str:
        application = mock.Mock(config=self.config, state=self.state)
        application.clock.return_value = 100.0
        job = mock.Mock(harness="claude", sid="s1", id="")
        reading_jobs._write_outcome(
            application,
            job,
            (None, why, True),
            analyze_diagnostic=diagnostic,
            prompt_setting=setting,
        )
        return str(annotation_view.published(self.entry())["reading_withheld"])

    def entry(self) -> Any:
        entry = annotation_file.find(annotation_file.load(self.config), "claude", "s1")
        assert entry is not None
        return entry

    def test_a_reader_whose_check_is_stopped_sees_no_failure_copy_or_smaller_budget(self) -> None:
        setting = analyze_diagnostics.PressSetting(524_288, "claude")
        for why in (
            reading_wording.WITHHELD_INTERRUPTED,
            reading_wording.WITHHELD_UNSTOPPED,
            reading_wording.WITHHELD_OVERSIZED,
        ):
            with self.subTest(why=why):
                self.write(overflow_diagnostic(), why, setting)
                stored = self.entry()
                self.assertEqual("context-limit", stored["reading_diagnostic"]["input"]["outcome"])
                self.assertNotIn("cli_failure", stored["reading_diagnostic"])
                self.assertNotIn("prompt_sizing", stored)
        # The positive control: the same record from a press that ended on its own sets the size.
        self.write(overflow_diagnostic(), reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED, setting)
        self.assertIn("cli_failure", self.entry()["reading_diagnostic"])
        self.assertEqual(279_069, self.entry()["prompt_sizing"]["sized_prompt_bytes"])

    def test_a_supporting_record_keeps_the_promise(self) -> None:
        self.assertEqual(
            "This session is too large for Claude Code to read in one check. No new reading was saved. "
            "Until you change the Prompt size limit, checks will read less of the session. "
            "This check counted against your daily limit.",
            self.write(overflow_diagnostic()),
        )

    def test_without_that_record_the_sentence_falls_back_to_the_setting(self) -> None:
        tiny = overflow_diagnostic(prompt_bytes=16_384)
        for diagnostic in (None, tiny, diagnostic_with_outcome("context-limit")):
            with self.subTest(diagnostic=json.dumps(diagnostic)[:60]):
                self.assertEqual(
                    "This session is too large for Claude Code to read in one check. No new reading was saved. "
                    "Lower the Prompt size limit in Settings, then press Check progress again. "
                    "This check counted against your daily limit.",
                    self.write(diagnostic),
                )


def diagnostic_with_outcome(outcome: str) -> dict[str, Any]:
    value = diagnostic()
    value["input"]["outcome"] = outcome
    return value
