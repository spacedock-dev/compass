"""A partial session reading names what it could and could not read."""

from __future__ import annotations

import json
import os
import re
import unittest
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, ClassVar, cast
from unittest import mock

from compass_runtime import (
    annotation_file,
    annotation_readings,
    annotation_records,
    codex_reading,
    drift_view,
    focused_context,
    http_api,
    http_press,
    press_checks,
    reading,
    reading_ledger,
    reading_prompt,
    reading_records,
    records,
    semantic_facts,
    transcript_lookup,
    transcript_words,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import io as runtime_io

from . import test_claude_checks as checks
from . import test_reading as producer
from . import test_subagent_checks as subagents
from .support import make_config, make_runtime, press_route


class ThePressMeasuresTheMessageTail(checks.ClaudeChecksTestCase):
    def test_one_call_can_count_in_both_measures(self) -> None:
        self.session.bash("publish item", "done")
        events, scan = self.read()
        facts = [
            semantic_facts._semantic_fact_from_event(e, e["kind"], "tool_report", "")
            for e in events
        ]
        self.assertEqual(1, scan["shell_calls"])
        for admitted in (True, False):
            with self.subTest(admitted=admitted):
                ledger = reading_ledger.build_ledger(
                    facts, "claude", checks.SHORT, tool_output={} if admitted else None
                )
                text = reading_prompt.cutoff_text(
                    ledger, len(ledger), checks.START.timestamp() + 40, coverage=scan
                )
                self.assertIn("Of 1 command read, 1 showed a result and 0 did not.", text)
                self.assertIn("1 shell call without a check", text)
                self.assertIn("may overlap", text)
                self.assertNotIn("other command", text)
                self.assertEqual(admitted, "1 passed command" in text)

    def test_a_file_changed_after_fact_collection_has_unknown_coverage(self) -> None:
        self.session.save(self.path)
        before = self.path.stat()
        expected = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        with self.path.open("a") as handle:
            handle.write("\n")
        got = transcript_words.transcript_tail_coverage(
            self.config, str(self.path), expected_stamp=expected
        )
        self.assertIsNone(got["tail_truncated"])
        self.assertIsNone(got["tail_start"])

    def test_the_http_reading_measures_the_resolved_file_at_the_press(self) -> None:
        self.session.prompt("Padding " + "x" * 4000)
        self.session.prompt("Keep the retry in scope.")
        self.session.save(self.path)
        config = replace(self.config, tail_bytes=600)
        handler = SimpleNamespace(
            server=SimpleNamespace(
                application=SimpleNamespace(
                    config=config, state=SimpleNamespace(), clock=lambda: producer.NOW
                )
            ),
            _reading_arguments=lambda *_args, **_kw: {
                "model": lambda *_a, **_kw: ("{}", "ok"),
                "stamp_text": "read",
                "now": producer.NOW,
            },
        )
        context = {
            "semantic": {
                "facts": [
                    producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})
                ]
            }
        }
        for changed in (False, True):

            def collected(*_args: Any, changes_file: bool = changed) -> dict[str, Any]:
                if changes_file:
                    with self.path.open("a") as handle:
                        handle.write("\n")
                return context

            with (
                self.subTest(changed=changed),
                mock.patch.object(focused_context, "_session_context", side_effect=collected),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                # This measures the message tail; the GitHub read has its own tests and needs
                # a real state this stand-in does not hold.
                mock.patch.object(focused_context, "_read_ci", return_value=None),
            ):
                compose: Any = http_api._RequestHandler._compose_reading
                got, why, spent = compose(
                    handler,
                    {
                        "harness": "claude",
                        "sid": "s1",
                        "state": "working",
                        "resume_id": self.path.stem,
                    },
                    {
                        "revisions": [
                            {"n": 1, "at": 50.0, "goal": "Keep retry", "output": "Tests pass"}
                        ]
                    },
                    press_route(),
                    SimpleNamespace(phase=None, capture=lambda _value: None),
                )
                self.assertEqual("", why)
                self.assertTrue(spent)
                self.assertIs(got["coverage"]["tail_truncated"], None if changed else True)
                self.assertEqual(
                    None if changed else checks.START.timestamp() + 15,
                    got["coverage"]["tail_start"],
                )

    def test_the_http_reading_names_the_helpers_its_scan_read(self) -> None:
        self.session.prompt("Keep the retry in scope.")
        self.session.save(self.path)
        handler = SimpleNamespace(
            server=SimpleNamespace(
                application=SimpleNamespace(
                    config=self.config, state=SimpleNamespace(), clock=lambda: producer.NOW
                )
            ),
            _reading_arguments=lambda *_args, **_kw: {
                "model": lambda *_a, **_kw: ("{}", "ok"),
                "stamp_text": "read",
                "now": producer.NOW,
            },
        )
        scan = {"harness": "claude", "sid": "s1", "subagent_transcripts": 6}
        context = {
            "semantic": {
                "facts": [
                    producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})
                ]
            },
            "sources": {"work": {"tool_reports": [{**scan, "subagent_transcripts_unread": 0}]}},
        }
        with (
            mock.patch.object(focused_context, "_session_context", return_value=context),
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(focused_context, "_read_ci", return_value=None),
        ):
            compose: Any = http_api._RequestHandler._compose_reading
            got, why, _spent = compose(
                handler,
                {"harness": "claude", "sid": "s1", "state": "working", "resume_id": self.path.stem},
                {"revisions": [{"n": 1, "at": 50.0, "goal": "Keep retry", "output": "Tests pass"}]},
                press_route(),
                SimpleNamespace(phase=None, capture=lambda _value: None),
            )
        self.assertEqual("", why)
        self.assertIn(
            "Compass also read the records of 6 helpers this session started.", got["cutoff"]
        )

    def test_a_short_file_is_measured_complete_even_after_a_long_silence(self) -> None:
        self.session.seconds = 90_000
        self.session.prompt("Continue the same task.")
        self.session.save(self.path)
        got = transcript_words.transcript_tail_coverage(self.config, str(self.path))
        self.assertIs(got["tail_truncated"], False)
        self.assertEqual(checks.START.timestamp() + 5, got["tail_start"])

    def test_a_large_file_reports_the_first_complete_tail_record(self) -> None:
        self.session.prompt("Padding " + "x" * 4000)
        self.session.prompt("Keep the retry in scope.")
        self.session.save(self.path)
        config = replace(self.config, tail_bytes=600)
        got = transcript_words.transcript_tail_coverage(config, str(self.path))
        self.assertIs(got["tail_truncated"], True)
        self.assertEqual(checks.START.timestamp() + 15, got["tail_start"])

    def test_a_missing_file_is_unknown_rather_than_a_complete_empty_read(self) -> None:
        got = transcript_words.transcript_tail_coverage(self.config, str(self.path))
        self.assertIsNone(got["tail_truncated"])
        self.assertIsNone(got["tail_start"])

    def test_a_file_that_changes_during_the_read_has_no_stable_coverage(self) -> None:
        self.session.save(self.path)
        original = runtime_io.read_tail

        def changed(*args: Any, **kwargs: Any) -> list[str]:
            lines = original(*args, **kwargs)
            with self.path.open("a") as handle:
                handle.write("\n")
            return lines

        with mock.patch.object(runtime_io, "read_tail", side_effect=changed):
            got = transcript_words.transcript_tail_coverage(self.config, str(self.path))
        self.assertIsNone(got["tail_truncated"])

    def test_a_replacement_with_the_same_size_and_time_is_not_the_file_that_was_read(self) -> None:
        self.session.save(self.path)
        before = self.path.stat()
        original = runtime_io.read_tail

        def replaced(*args: Any, **kwargs: Any) -> list[str]:
            lines = original(*args, **kwargs)
            replacement = self.path.with_suffix(".replacement")
            replacement.write_bytes(self.path.read_bytes())
            os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
            replacement.replace(self.path)
            return lines

        with mock.patch.object(runtime_io, "read_tail", side_effect=replaced):
            got = transcript_words.transcript_tail_coverage(self.config, str(self.path))
        self.assertIsNone(got["tail_truncated"])


class TheCutoffNamesKindsAndOmissions(unittest.TestCase):
    def test_a_starved_prompt_still_names_tail_loss_and_omitted_checks(self) -> None:
        text = reading_prompt.cutoff_text(
            (),
            2,
            producer.NOW,
            window_start=producer.NOW - 4800,
            coverage={
                "tail_truncated": True,
                "tail_start": producer.NOW - 120,
                "unlisted": 3,
                "unread_checks": 2,
            },
        )
        self.assertIn("None of the 2 entries", text)
        self.assertIn("message tail", text)
        self.assertIn("3 passes or writes in the window", text)
        self.assertIn("2 checks had no room", text)

    def test_checks_and_writes_are_not_counted_as_agent_messages(self) -> None:
        rows = (
            *tuple(
                producer.entry(id=str(n), type="tool_report", subject=subject, result=result)
                for n, (subject, result) in enumerate(
                    (
                        ("check", "passed"),
                        ("check", "failed"),
                        ("check", "not-recorded"),
                        ("write", ""),
                        ("launch", ""),
                    )
                )
            ),
            producer.entry(id="said", type="agent_message"),
            producer.person_entry(),
        )
        text = reading_prompt.cutoff_text(rows, len(rows), producer.NOW)
        self.assertIn("1 message from the agent", text)
        for words in (
            "1 passed check",
            "1 failed check",
            "1 check whose own result the record does not show",
            "1 file write",
            "1 launch",
        ):
            self.assertIn(words, text)
        self.assertNotIn("6 messages from the agent", text)

    def test_a_partial_tail_names_the_missing_interval_instead_of_a_false_total(self) -> None:
        rows = (producer.entry(type="agent_message", at=producer.NOW - 60),)
        text = reading_prompt.cutoff_text(
            rows,
            1,
            producer.NOW,
            coverage={"tail_truncated": True, "tail_start": producer.NOW - 120},
            window_start=producer.NOW - 4800,
        )
        self.assertIn("78 min", text)
        self.assertIn("message tail", text)
        self.assertNotIn("of the 1 entry after your intent", text)

    def test_listing_omissions_are_the_window_count_not_the_session_wide_more(self) -> None:
        text = reading_prompt.cutoff_text(
            (producer.entry(),), 1, producer.NOW, coverage={"unlisted": 3, "unread_checks": 2}
        )
        self.assertIn("3 passes or writes in the window", text)
        self.assertIn("2 check", text)
        self.assertNotIn("Nothing outside that was read", text)

    def test_large_counts_keep_every_loss_clause_and_source_fallback_inside_the_store_cap(
        self,
    ) -> None:
        rows = tuple(
            producer.entry(
                id=str(n), type="tool_report", subject=subject, result=result, at=producer.NOW - 60
            )
            for n, (subject, result) in enumerate(
                (
                    ("check", "passed"),
                    ("check", "failed"),
                    ("check", "not-recorded"),
                    ("write", ""),
                    ("launch", ""),
                )
            )
        )
        rows = (
            *rows,
            producer.person_entry(at=producer.NOW - 60),
            producer.entry(id="said", type="agent_message", at=producer.NOW - 60),
            producer.derived_entry(at=producer.NOW - 60),
        )
        text = reading_prompt.cutoff_text(
            rows,
            5000,
            producer.NOW,
            earlier=1000000,
            untimed=1000000,
            after_stop=1000000,
            window_start=producer.NOW - 4800,
            coverage={
                "tail_truncated": True,
                "tail_start": producer.NOW - 120,
                "unlisted": 1000000,
                "unread_checks": 1000000,
                "other_commands": 2**53 - 1,
                "read_only_commands": 2**53 - 2,
                "commands_floor": True,
            },
        )
        text += reading._goal_note(adopted=True, source=None, goal="Saved excerpt", whole=False)
        # The longest note `produce` appends after it, for a final reply that stayed an excerpt.
        text += max(reading._FINAL_NOTES.values(), key=len)
        self.assertLessEqual(len(text), reading_records.CUTOFF_CAP_CHARS)
        for words in (
            "message tail",
            "earlier",
            "untimed",
            "stop",
            "passed",
            "failed",
            "whose own result the record does not show",
            "file write",
            "launch",
            "unlisted",
            "no room",
            reading.GOAL_SOURCE_GONE.strip(),
        ):
            self.assertIn(words, text)


class TheReadingCarriesMeasuredCoverage(producer.AClaudeCodeReadingProducer):
    def test_a_found_source_already_equal_to_the_goal_is_whole(self) -> None:
        text = "Keep the retry in scope."
        source = producer.fact(
            fact_id="source",
            type="user_message",
            at=40.0,
            reader_words=text,
            source_session={"harness": "claude", "sid": "s1"},
        )
        got, _, _ = reading.produce(
            cast("Any", self.config),
            {"harness": "claude", "sid": "s1", "state": "working"},
            [
                {
                    "n": 1,
                    "at": 50.0,
                    "goal": text,
                    "output": "Tests pass",
                    "goal_source": "first-prompt",
                    "goal_source_at": 40.0,
                }
            ],
            [source, producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})],
            now=200.0,
            stamp_text="read",
            model=self._model(),
            read_lines=True,
            goal_source_lookup=lambda: [source],
        )
        assert got is not None
        assert got["coverage"] is not None
        self.assertEqual("whole", got["coverage"]["goal_source"])

    def _session_goal_coverage(self, goal: str) -> str:
        got, _, _ = reading.produce(
            cast("Any", self.config),
            {"harness": "claude", "sid": "s1", "state": "working"},
            [
                {
                    "n": 1,
                    "at": 50.0,
                    "goal": goal,
                    "output": "Tests pass",
                    "goal_source": reading_records.SESSION_GOAL,
                    "goal_source_at": 40.0,
                }
            ],
            [producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})],
            now=200.0,
            stamp_text="read",
            model=self._model(),
            read_lines=True,
            goal_source_lookup=list,
        )
        assert got is not None
        assert got["coverage"] is not None
        return cast("str", got["coverage"]["goal_source"])

    def test_a_slash_goal_that_was_not_cut_is_whole(self) -> None:
        # A /goal has no prompt behind it to find, so "no source found" is not a cut.
        self.assertEqual(
            "whole", self._session_goal_coverage("docs/e2e/notes.md exists and contains ready")
        )

    def test_a_slash_goal_cut_to_the_excerpt_is_still_an_excerpt(self) -> None:
        self.assertEqual("excerpt", self._session_goal_coverage("A long condition cut here\u2026"))

    def test_unlisted_work_after_the_stop_is_not_counted_inside_the_read_window(self) -> None:
        output = reading_records.ToolOutput(
            destination="local",
            label="Local reader",
            passes_and_writes=(("inside", "inside.py", 90.0), ("later", "later.py", 110.0)),
        )
        got, _, _ = reading.produce(
            cast("Any", self.config),
            {"harness": "claude", "sid": "s1", "state": "idle", "finished_at": 100.0},
            [{"n": 1, "at": 50.0, "goal": "Keep retry", "output": "Tests pass"}],
            [producer.fact(at=60.0, source_session={"harness": "claude", "sid": "s1"})],
            now=200.0,
            stamp_text="read",
            model=self._model(),
            read_lines=True,
            admit_turn_stop=True,
            tool_output=output,
        )
        assert got is not None
        assert got["coverage"] is not None
        self.assertEqual("last-turn", got["scope"])
        self.assertEqual(1, got["coverage"]["unlisted"])

    def test_coverage_changes_no_model_prompt_before_the_frozen_pilot(self) -> None:
        self.enterContext(mock.patch.object(records, "fence_nonce", return_value="0" * 12))
        for measurement in (None, lambda: {"tail_truncated": True, "tail_start": 100.0}):
            reading.produce(
                cast("Any", self.config),
                {"harness": "claude", "sid": "s1", "state": "working"},
                [{"n": 1, "at": 50.0, "goal": "Keep retry", "output": "Tests pass"}],
                [producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})],
                now=200.0,
                stamp_text="read",
                model=self._model(),
                read_lines=True,
                record_coverage_lookup=measurement,
            )
        self.assertEqual(2, len(self.prompts))
        self.assertEqual(self.prompts[0], self.prompts[1])

    def test_unlisted_counts_only_passes_and_writes_inside_the_read_window(self) -> None:
        output = reading_records.ToolOutput(
            destination="local",
            label="Local reader",
            passes_and_writes=(("old", "old.py", 40.0), ("new", "new.py", 110.0)),
        )
        got, _, _ = self._produce(
            [producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})],
            tool_output=output,
        )
        self.assertEqual(1, got["coverage"]["unlisted"])
        self.assertIn("1 pass or write in the window", got["cutoff"])

    def test_coverage_is_measured_before_the_model_and_kept_without_words(self) -> None:
        order: list[str] = []

        def coverage() -> dict[str, Any]:
            order.append("coverage")
            return {"tail_truncated": True, "tail_start": 100.0}

        def model(_prompt: str, **_kwargs: Any) -> tuple[str, str]:
            order.append("model")
            return "{}", "ok"

        got, why, spent = reading.produce(
            cast("Any", self.config),
            {"harness": "claude", "sid": "s1", "state": "working"},
            [{"n": 1, "at": 50.0, "goal": "Add retry", "output": "Tests pass"}],
            [producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})],
            now=200.0,
            stamp_text="read",
            model=model,
            read_lines=True,
            record_coverage_lookup=coverage,
        )
        self.assertEqual(["coverage", "model"], order)
        self.assertEqual("", why)
        self.assertTrue(spent)
        self.assertIsNotNone(got)
        assert got is not None
        self.assertEqual(
            {
                "tail_truncated": True,
                "tail_start": 100.0,
                "unlisted": 0,
                "unread_checks": 0,
                "goal_source": "typed",
            },
            got["coverage"],
        )

    def test_the_complete_cutoff_keeps_tail_source_and_grant_loss_inside_the_store_bound(
        self,
    ) -> None:
        facts = [
            producer.fact(
                type="user_message",
                by="person",
                at=110.0,
                source_session={"harness": "claude", "sid": "s1"},
            ),
            producer.fact(
                fact_id="check",
                type="tool_report",
                subject="check",
                result="passed",
                at=120.0,
                source_session={"harness": "claude", "sid": "s1"},
            ),
            producer.fact(
                fact_id="said",
                type="agent_message",
                by="agent",
                agent_words="Finished the synthetic task.",
                at=150.0,
                source_session={"harness": "claude", "sid": "s1"},
            ),
        ]
        got, _, _ = reading.produce(
            cast("Any", self.config),
            {"harness": "claude", "sid": "s1", "state": "working"},
            [
                {
                    "n": 1,
                    "at": 50.0,
                    "goal": "Adopted excerpt",
                    "output": "Tests pass",
                    "goal_source": "first-prompt",
                    "goal_source_at": 50.0,
                }
            ],
            facts,
            now=200.0,
            stamp_text="read",
            model=self._model(),
            read_lines=True,
            read_agent_words=True,
            final_source_lookup=lambda _wanted: {"outcome": "source-moved"},
            record_coverage_lookup=lambda: {"tail_truncated": True, "tail_start": 100.0},
            goal_source_lookup=list,
            tool_output=reading_records.ToolOutput(
                destination="", label="Named reading model", allowed=False
            ),
        )
        assert got is not None
        self.assertLessEqual(len(got["cutoff"]), reading_records.CUTOFF_CAP_CHARS)
        self.assertIn("message tail", got["cutoff"])
        self.assertIn(reading.GOAL_SOURCE_GONE.strip(), got["cutoff"])
        self.assertIn("tool output was not allowed", got["cutoff"])
        self.assertIn(reading._FINAL_NOTES["unavailable"].strip(), got["cutoff"])


class CoverageSurvivesTheStoreWithoutNewWords(producer.AClaudeCodeReadingProducer):
    def stored(self) -> dict[str, Any]:
        got, _, _ = self._produce(
            [producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})]
        )
        return cast("dict[str, Any]", got)

    def test_a_measured_zero_is_kept_but_legacy_coverage_is_unknown(self) -> None:
        value = self.stored()
        kept = annotation_records._assessment(value, 240)
        assert kept is not None
        assert kept["coverage"] is not None
        self.assertEqual(0, kept["coverage"]["unlisted"])
        value.pop("coverage")
        legacy = annotation_records._assessment(value, 240)
        assert legacy is not None
        self.assertIsNone(legacy.get("coverage"))

    def test_malformed_coverage_refuses_the_reading_instead_of_repairing_the_count(self) -> None:
        value = self.stored()
        for patch in (
            {"unlisted": True},
            {"unread_checks": -1},
            {"tail_start": float("nan")},
            {"tail_start": 10**400},
            {"tail_start": 253402300800},
            {"unlisted": 2**53},
            {"tail_truncated": "false"},
            {"goal_source": "guessed"},
            {"words": "private extra field"},
        ):
            with self.subTest(patch=patch):
                forged = {**value, "coverage": {**value["coverage"], **patch}}
                self.assertIsNone(annotation_records._assessment(forged, 240))


class TheCutoffCountsTheCommandsItNeverSaw(producer.AClaudeCodeReadingProducer):
    def test_a_partial_read_only_scan_cannot_establish_zero_work(self) -> None:
        scan = {
            "harness": "claude",
            "sid": "s1",
            "other_commands": 1,
            "read_only_commands": 1,
            "work_commands": 0,
            "work_results": 0,
            "reads_from": 20,
        }
        source = {"sources": {"work": {"tool_reports": [scan]}}}
        expected = {"other_commands": 1, "read_only_commands": 1, "commands_floor": True}
        self.assertEqual(expected, press_checks.command_counts_of(source, "claude", "s1"))
        self.assertEqual(expected, reading_prompt._counted(lambda: dict(scan, commands_floor=True)))
        self.assertEqual(
            {},
            reading_prompt._counted(
                lambda: {"work_commands": 0, "work_results": 0, "commands_floor": True}
            ),
        )

    def _read(self, counts: Any) -> dict[str, Any]:
        got, _, _ = reading.produce(
            cast("Any", self.config),
            {"harness": "claude", "sid": "s1", "state": "working"},
            [{"n": 1, "at": 50.0, "goal": "Keep retry", "output": "Tests pass"}],
            [producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})],
            now=200.0,
            stamp_text="read",
            model=self._model(),
            read_lines=True,
            command_counts_lookup=counts,
        )
        return cast("dict[str, Any]", got)

    def test_the_reader_sees_the_share_even_when_no_command_fits_the_prompt(self) -> None:
        for total, shown, sentence in (
            (147, 40, "Of 147 commands read, 40 showed a result and 107 did not."),
            (1, 0, "Of 1 command read, 0 showed a result and 1 did not."),
            (1, 1, "Of 1 command read, 1 showed a result and 0 did not."),
        ):
            with self.subTest(total=total, shown=shown):
                counts = {"work_commands": total, "work_results": shown}
                got = self._read(lambda counts=counts: counts)
                self.assertIn(sentence, got["cutoff"])
                stored = annotation_records._assessment(got, 240)
                assert stored and stored["coverage"]
                self.assertIn(sentence, stored["cutoff"])
                self.assertEqual(shown, stored["coverage"]["work_results"])
                self.assertEqual(total, stored["coverage"]["work_commands"])

    def test_a_reader_can_tell_zero_work_from_an_older_unmeasured_reading(self) -> None:
        zero = self._read(lambda: {"work_commands": 0, "work_results": 0})
        older = self._read(lambda: {"other_commands": 1, "read_only_commands": 0})
        self.assertEqual(0, zero["coverage"]["work_commands"])
        self.assertNotIn("work_commands", older["coverage"])
        for got in (zero, older):
            self.assertNotIn("showed a result", got["cutoff"])

    def test_the_reader_knows_when_the_share_covers_only_the_portion_scanned(self) -> None:
        for cut in (
            {"reads_from": 1.0},
            {"subagent_transcripts_unread": 1},
            {"parent_failed": True},
            {"unread_calls": 1},
        ):
            with self.subTest(cut=cut):
                scan = {
                    "harness": "claude",
                    "sid": "s1",
                    "other_commands": 0,
                    "read_only_commands": 0,
                    "work_commands": 2,
                    "work_results": 1,
                    **cut,
                }
                context = {"sources": {"work": {"tool_reports": [scan]}}}
                got = self._read(
                    lambda context=context: http_press._command_counts_of(context, "claude", "s1")
                )
                self.assertIn(
                    "Of 2 commands read in the portion scanned, 1 showed a result and 1 did not.",
                    got["cutoff"],
                )
                self.assertIsNotNone(reading_records.validate_coverage(got["coverage"]))
                self.assertNotIn("other_commands", got["coverage"])

    def test_seven_other_commands_are_named_and_split_by_whether_they_were_read_only(self) -> None:
        got = self._read(lambda: {"other_commands": 7, "read_only_commands": 4})
        self.assertEqual(7, got["coverage"]["other_commands"])
        self.assertEqual(4, got["coverage"]["read_only_commands"])
        self.assertIn(
            "The session ran 7 other commands, 4 of them read-only; Compass did not read what they did.",
            got["cutoff"],
        )

    def test_one_command_and_none_are_worded_apart(self) -> None:
        one = self._read(lambda: {"other_commands": 1, "read_only_commands": 0})
        self.assertIn("The session ran 1 other command, none of them read-only;", one["cutoff"])
        none = self._read(lambda: {"other_commands": 0, "read_only_commands": 0})
        self.assertEqual(0, none["coverage"]["other_commands"])
        self.assertNotIn("other command", none["cutoff"])

    def test_counts_beyond_the_entries_read_are_the_sessions_not_the_windows(self) -> None:
        got = self._read(lambda: {"other_commands": 412, "read_only_commands": 300})
        self.assertIn("The session ran 412 other commands, 300 of them read-only;", got["cutoff"])
        self.assertNotIn("Compass read only when", got["cutoff"])

    def test_a_scan_cut_short_records_its_counts_as_a_floor(self) -> None:
        scan = {"harness": "claude", "sid": "s1", "other_commands": 3, "read_only_commands": 3}
        whole = {"sources": {"work": {"tool_reports": [scan]}}}
        cut = {"sources": {"work": {"tool_reports": [{**scan, "reads_from": 1.0}]}}}
        self.assertEqual(
            {"other_commands": 3, "read_only_commands": 3},
            http_press._command_counts_of(whole, "claude", "s1"),
        )
        self.assertEqual(
            {"other_commands": 3, "read_only_commands": 3, "commands_floor": True},
            http_press._command_counts_of(cut, "claude", "s1"),
        )

    def test_a_floor_of_zero_is_not_recorded(self) -> None:
        zero = {"other_commands": 0, "read_only_commands": 0}
        cut = {
            "sources": {
                "work": {
                    "tool_reports": [{"harness": "claude", "sid": "s1", "reads_from": 1.0, **zero}]
                }
            }
        }
        whole = {
            "sources": {"work": {"tool_reports": [{"harness": "claude", "sid": "s1", **zero}]}}
        }
        self.assertEqual({}, http_press._command_counts_of(cut, "claude", "s1"))
        self.assertEqual(zero, http_press._command_counts_of(whole, "claude", "s1"))
        got = self._read(lambda: {**zero, "commands_floor": True})
        self.assertNotIn("other_commands", got["coverage"])
        self.assertNotIn("commands_floor", got["coverage"])

    def test_a_floor_is_stored_and_worded_as_at_least(self) -> None:
        got = self._read(
            lambda: {"other_commands": 7, "read_only_commands": 4, "commands_floor": True}
        )
        self.assertIs(True, got["coverage"]["commands_floor"])
        self.assertIn(
            "The session ran at least 7 other commands, at least 4 of them read-only; "
            "Compass did not read what they did.",
            got["cutoff"],
        )
        none = self._read(
            lambda: {"other_commands": 1, "read_only_commands": 0, "commands_floor": True}
        )
        self.assertIn("at least 1 other command, none known to be read-only;", none["cutoff"])
        self.assertLessEqual(len(got["cutoff"]), reading_records.CUTOFF_CAP_CHARS)

    def test_a_whole_count_carries_no_floor_key(self) -> None:
        got = self._read(lambda: {"other_commands": 7, "read_only_commands": 4})
        self.assertNotIn("commands_floor", got["coverage"])
        self.assertNotIn("at least", got["cutoff"])

    def test_a_floor_without_counts_or_not_true_is_left_out(self) -> None:
        for lookup in (
            lambda: {"commands_floor": True},
            lambda: {"other_commands": 7, "read_only_commands": 4, "commands_floor": False},
            lambda: {"other_commands": 7, "read_only_commands": 4, "commands_floor": 1},
        ):
            with self.subTest(lookup=lookup):
                got = self._read(lookup)
                self.assertNotIn("commands_floor", got["coverage"])
                self.assertNotIn("at least", got["cutoff"])

    def test_a_count_nobody_measured_is_left_out_not_written_as_zero(self) -> None:
        for lookup in (None, dict, lambda: {"other_commands": True, "read_only_commands": 0}):
            with self.subTest(lookup=lookup):
                got = self._read(lookup)
                self.assertNotIn("other_commands", got["coverage"])
                self.assertNotIn("other command", got["cutoff"])

    def test_the_http_reading_takes_the_counts_from_this_sessions_scan(self) -> None:
        scans = [
            {"harness": "claude", "sid": "other", "other_commands": 9, "read_only_commands": 9},
            {"harness": "claude", "sid": "s1", "other_commands": 7, "read_only_commands": 4},
        ]
        got = http_press._command_counts_of(
            {"sources": {"work": {"tool_reports": scans}}}, "claude", "s1"
        )
        self.assertEqual({"other_commands": 7, "read_only_commands": 4}, got)
        self.assertEqual({}, http_press._command_counts_of({}, "claude", "s1"))


class CoverageAcceptsBothShapesAndRefusesAMalformedCount(unittest.TestCase):
    OLD: ClassVar[dict[str, Any]] = {
        "tail_truncated": False,
        "tail_start": 100.0,
        "unlisted": 0,
        "unread_checks": 0,
        "goal_source": "typed",
    }

    def test_the_reader_gets_only_a_matched_possible_share_on_both_surfaces(self) -> None:
        for validate in (reading_records.validate_coverage, drift_view.reading_coverage):
            both = {
                **self.OLD,
                "other_commands": 4,
                "read_only_commands": 2,
                "work_commands": 3,
                "work_results": 1,
                "commands_floor": True,
            }
            self.assertEqual(both, validate(both))
            for patch in (
                {"work_commands": 1},
                {"work_results": 0},
                {"work_commands": 1, "work_results": 2},
                {"work_commands": 1, "work_results": -1},
                {"work_commands": 1, "work_results": True},
                {"work_commands": 2**53, "work_results": 0},
            ):
                with self.subTest(validate=validate, patch=patch):
                    self.assertIsNone(validate({**self.OLD, **patch}))

    def test_the_terminal_accepts_a_floor_only_with_counts_and_literal_true(self) -> None:
        work = dict(self.OLD, work_commands=1, work_results=0)
        other = dict(self.OLD, other_commands=1, read_only_commands=0)
        for valid in (self.OLD, dict(work, commands_floor=True), dict(other, commands_floor=True)):
            self.assertEqual(valid, drift_view.reading_coverage(valid))
        for invalid in (
            dict(self.OLD, commands_floor=True),
            dict(work, commands_floor=1),
            dict(work, extra=1),
        ):
            with self.subTest(invalid=invalid):
                self.assertIsNone(drift_view.reading_coverage(invalid))

    def test_an_older_reading_still_validates_and_gains_no_counts(self) -> None:
        self.assertEqual(self.OLD, reading_records.validate_coverage(dict(self.OLD)))

    def test_a_newer_reading_validates_with_both_counts(self) -> None:
        new = {**self.OLD, "other_commands": 7, "read_only_commands": 4}
        self.assertEqual(new, reading_records.validate_coverage(dict(new)))

    def test_a_floor_validates_only_beside_both_counts_and_only_as_true(self) -> None:
        floor = {**self.OLD, "other_commands": 7, "read_only_commands": 4, "commands_floor": True}
        self.assertEqual(floor, reading_records.validate_coverage(dict(floor)))
        for patch in (
            {"commands_floor": False},
            {"commands_floor": 1},
            {"commands_floor": None},
        ):
            with self.subTest(patch=patch):
                self.assertIsNone(reading_records.validate_coverage({**floor, **patch}))
        self.assertIsNone(reading_records.validate_coverage({**self.OLD, "commands_floor": True}))
        self.assertIsNone(
            reading_records.validate_coverage(
                {**self.OLD, "other_commands": 7, "commands_floor": True}
            )
        )

    def test_a_malformed_or_lone_count_is_refused_not_read_as_zero(self) -> None:
        for patch in (
            {"other_commands": 7},
            {"read_only_commands": 4},
            {"other_commands": True, "read_only_commands": 0},
            {"other_commands": -1, "read_only_commands": 0},
            {"other_commands": 2**53, "read_only_commands": 0},
            {"other_commands": "7", "read_only_commands": 4},
            {"other_commands": None, "read_only_commands": None},
            {"other_commands": 3, "read_only_commands": 4},
        ):
            with self.subTest(patch=patch):
                self.assertIsNone(reading_records.validate_coverage({**self.OLD, **patch}))


class TheCutoffSaysWhichHelpersRecordsWereRead(producer.AClaudeCodeReadingProducer):
    """A reader whose session launched helpers learns whether their records were read (#1411)."""

    def _read(self, helpers: Any, model: Any = None) -> dict[str, Any]:
        got, _, _ = reading.produce(
            cast("Any", self.config),
            {"harness": "claude", "sid": "s1", "state": "working"},
            [{"n": 1, "at": 50.0, "goal": "Keep retry", "output": "Tests pass"}],
            [producer.fact(at=110.0, source_session={"harness": "claude", "sid": "s1"})],
            now=200.0,
            stamp_text="read",
            model=model or self._model(),
            read_lines=True,
            helper_counts_lookup=helpers,
        )
        return cast("dict[str, Any]", got)

    def test_a_reader_learns_the_records_of_six_helpers_were_read(self) -> None:
        got = self._read(lambda: {"subagent_transcripts": 6, "subagent_transcripts_unread": 0})
        self.assertIn(
            " Compass also read the records of 6 helpers this session started.",
            got["cutoff"],
        )
        self.assertNotIn("not read", got["cutoff"])

    def test_a_codex_reading_names_the_helpers_its_scan_read(self) -> None:
        fact = producer.fact(at=110.0, source_session={"harness": "codex", "sid": "s1"})
        got, why, _ = codex_reading.produce(
            make_config(),
            {"harness": "codex", "sid": "s1", "state": "working", "ended_at": None},
            [{"n": 1, "at": 50.0, "goal": "Keep retry", "output": "Tests pass"}],
            [fact],
            now=200.0,
            stamp_text="read",
            model=self._model(),
            helper_counts_lookup=lambda: {
                "subagent_transcripts": 3,
                "subagent_transcripts_unread": 0,
            },
        )
        self.assertEqual("", why)
        self.assertIn(
            " Compass also read the records of 3 helpers this session started.",
            cast("dict[str, Any]", got)["cutoff"],
        )

    def test_a_reader_learns_one_helpers_record_was_read(self) -> None:
        got = self._read(lambda: {"subagent_transcripts": 1, "subagent_transcripts_unread": 0})
        self.assertIn(
            " Compass also read the record of 1 helper this session started.", got["cutoff"]
        )

    def test_a_reader_learns_which_helpers_records_were_not_read(self) -> None:
        two = self._read(lambda: {"subagent_transcripts": 0, "subagent_transcripts_unread": 2})
        self.assertIn(
            " The records of 2 helpers this session started were not read, so their checks, "
            "commands and file writes may be missing from these counts.",
            two["cutoff"],
        )
        one = self._read(lambda: {"subagent_transcripts": 0, "subagent_transcripts_unread": 1})
        self.assertIn(
            " The record of 1 helper this session started was not read, so its checks, "
            "commands and file writes may be missing from these counts.",
            one["cutoff"],
        )

    def test_a_reader_learns_both_how_many_were_read_and_how_many_were_not(self) -> None:
        got = self._read(lambda: {"subagent_transcripts": 4, "subagent_transcripts_unread": 2})
        self.assertIn(
            " Compass also read the records of 4 helpers this session started; the records of "
            "2 more were not read.",
            got["cutoff"],
        )
        one = self._read(lambda: {"subagent_transcripts": 4, "subagent_transcripts_unread": 1})
        self.assertIn(
            "4 helpers this session started; the record of 1 more was not read.", one["cutoff"]
        )

    def test_a_session_with_no_helper_or_no_measured_count_says_nothing_about_helpers(
        self,
    ) -> None:
        for lookup in (
            None,
            dict,
            lambda: {"subagent_transcripts": 0, "subagent_transcripts_unread": 0},
            lambda: {"subagent_transcripts": True, "subagent_transcripts_unread": 0},
            lambda: {"subagent_transcripts": -1, "subagent_transcripts_unread": 0},
            lambda: {"subagent_transcripts": 2**53, "subagent_transcripts_unread": 0},
            lambda: {"subagent_transcripts": "6", "subagent_transcripts_unread": 0},
            lambda: {"subagent_transcripts": 6},
        ):
            with self.subTest(lookup=lookup):
                self.assertNotIn("helper", self._read(lookup)["cutoff"])

    def test_the_helper_counts_change_no_model_prompt_and_are_read_after_the_call(self) -> None:
        self.enterContext(mock.patch.object(records, "fence_nonce", return_value="0" * 12))
        order: list[str] = []

        def counts() -> dict[str, Any]:
            order.append("helpers")
            return {"subagent_transcripts": 6, "subagent_transcripts_unread": 0}

        def model(prompt: str, **_kw: Any) -> tuple[str, str]:
            order.append("model")
            self.prompts.append(prompt)
            return "{}", "ok"

        self._read(None)
        self._read(counts, model=model)
        self.assertEqual(2, len(self.prompts))
        self.assertEqual(self.prompts[0], self.prompts[1])
        self.assertEqual(["model", "helpers"], order)

    def test_the_helper_counts_leave_the_stored_coverage_as_it_was(self) -> None:
        got = self._read(lambda: {"subagent_transcripts": 6, "subagent_transcripts_unread": 2})
        self.assertEqual(set(reading_records.COVERAGE_KEYS), set(got["coverage"]))

    def test_the_http_reading_takes_the_helper_counts_from_this_sessions_scan(self) -> None:
        scans = [
            {"harness": "claude", "sid": "other", "subagent_transcripts": 9},
            {
                "harness": "claude",
                "sid": "s1",
                "subagent_transcripts": 6,
                "subagent_transcripts_unread": 1,
                "other_commands": 3,
            },
        ]
        got = http_press._helper_counts_of(
            {"sources": {"work": {"tool_reports": scans}}}, "claude", "s1"
        )
        self.assertEqual({"subagent_transcripts": 6, "subagent_transcripts_unread": 1}, got)
        self.assertEqual({}, http_press._helper_counts_of({}, "claude", "s1"))

    def test_the_largest_helper_counts_keep_every_clause_inside_the_store_cap(self) -> None:
        rows = tuple(
            producer.entry(
                id=str(n), type="tool_report", subject=subject, result=result, at=producer.NOW - 60
            )
            for n, (subject, result) in enumerate(
                (
                    ("check", "passed"),
                    ("check", "failed"),
                    ("check", "not-recorded"),
                    ("command", "not-recorded"),
                    ("write", ""),
                    ("launch", ""),
                )
            )
        )
        rows = (
            *rows,
            producer.person_entry(at=producer.NOW - 60),
            producer.entry(id="said", type="agent_message", at=producer.NOW - 60),
            producer.derived_entry(at=producer.NOW - 60),
        )
        most = 2**53 - 1
        root = cast("Any", self.config).state_dir
        config, state = make_runtime(state_dir=root, state_home=str(root))
        annotation_store.annotate(config, state, "claude", "s1", goal="Keep retry", now=50.0)
        assessment = self._read(dict)
        for read, unread in ((most, most), (0, most), (most, 0)):
            text = reading_prompt.cutoff_text(
                rows,
                5000,
                producer.NOW,
                earlier=1000000,
                untimed=1000000,
                after_stop=1000000,
                window_start=producer.NOW - 4800,
                coverage={
                    "tail_truncated": True,
                    "tail_start": producer.NOW - 120,
                    "unlisted": 1000000,
                    "unread_checks": 1000000,
                    "other_commands": 2**53 - 1,
                    "read_only_commands": 2**53 - 2,
                    "commands_floor": True,
                    "work_commands": most,
                    "work_results": most // 2,
                },
                helpers={"subagent_transcripts": read, "subagent_transcripts_unread": unread},
            )
            text += reading._goal_note(adopted=True, source=None, goal="Saved excerpt", whole=False)
            text += max(reading._FINAL_NOTES.values(), key=len)
            text += reading.NO_OUTCOME_LINES_NOTE
            text += reading._unsent_checks_note(
                None,
                [],
                "claude",
                "s1",
                admitted=True,
                failures_only=True,
                superseded=most,
                outside_window=most,
            )
            with self.subTest(read=read, unread=unread):
                self.assertIn("showed a result", text)
                self.assertLessEqual(len(text.encode()), reading_records.CUTOFF_CAP_CHARS)
                self.assertIn("helper", text)
                assessment["cutoff"] = text
                annotation_readings.record_reading(
                    config,
                    state,
                    "claude",
                    "s1",
                    assessment=cast("reading_records.Assessment", assessment),
                )
                (saved,) = annotation_file.load(config)
                self.assertEqual(text, saved["assessment"]["cutoff"])


class HelpersThatRanBeforeTheWindowAreNotInItsCounts(subagents.SubagentChecksTestCase):
    """The scan's helper counts are the session's, and the cutoff's counts are the window's (#1411).

    Six helpers ran under an earlier goal, and the window opened on a later one in which only the
    parent wrote. The cutoff may say the helpers' records were read, and must not say the window's
    counts include them.
    """

    def test_the_cutoff_says_the_helpers_were_read_and_claims_nothing_of_the_counts(self) -> None:
        self.session.prompt("First goal.")
        for n, files in enumerate((2, 2, 1, 1, 1, 1)):
            sub = self.delegate(f"a{n}b2c3d4e5f6071{n}")
            for k in range(files):
                sub.edit(self.file(f"src/mod{n}_{k}.py"))
            self.returns(sub)
        self.session.seconds += 600
        later = checks.START.timestamp() + self.session.seconds
        self.session.prompt("Now fix the readme.")
        self.session.edit(self.file("README.md"))
        self.session._entry("assistant", [{"type": "text", "text": "Readme fixed."}])
        context = self.collect()

        def model(prompt: str, **_kw: Any) -> tuple[str, str]:
            said = re.findall(r"\[(\d+)\] agent_message", prompt)
            reply = {
                "goal": {"result": "consistent", "cites": [int(said[-1])], "detail": ""},
                "claims": {"result": "unverifiable", "cites": [], "detail": ""},
            }
            return json.dumps(reply), "ok"

        got, why, _ = reading.produce(
            cast("Any", producer.WhatOnePressActuallyCostsAndProduces._Config()),
            {"harness": "claude", "sid": checks.SHORT, "state": "working"},
            [{"n": 1, "at": later, "window_start": later, "goal": "Now fix the readme"}],
            context["semantic"]["facts"],
            now=self.NOW,
            stamp_text="read",
            model=model,
            read_agent_words=True,
            tool_output=reading_records.ToolOutput(destination="local", label="Local reader"),
            helper_counts_lookup=lambda: http_press._helper_counts_of(
                context, "claude", checks.SHORT
            ),
        )
        self.assertEqual("", why)
        cutoff = cast("dict[str, Any]", got)["cutoff"]
        self.assertIn("Read all 3 entries after your intent", cutoff)
        self.assertNotIn("counted include", cutoff)
        self.assertIn(" Compass also read the records of 6 helpers this session started.", cutoff)


class TheCutoffSaysACommandsOwnResultIsNotShown(unittest.TestCase):
    """A stage of a command line shares the line's one result, so its own is not shown (#1411)."""

    def _mix(self, *pairs: tuple[str, str]) -> str:
        rows = tuple(
            producer.entry(id=str(n), type="tool_report", subject=subject, result=result)
            for n, (subject, result) in enumerate(pairs)
        )
        return reading_prompt.cutoff_text(rows, len(rows), producer.NOW)

    def test_ninety_commands_read_as_ones_whose_own_result_the_record_does_not_show(self) -> None:
        text = self._mix(*(("command", "not-recorded"),) * 90, ("command", "passed"))
        self.assertIn("90 commands whose own result the record does not show", text)
        self.assertIn("1 passed command", text)
        self.assertNotIn("no recorded result", text)

    def test_one_command_and_one_check_are_worded_alike(self) -> None:
        text = self._mix(("command", "not-recorded"), ("check", "not-recorded"))
        self.assertIn("1 command whose own result the record does not show", text)
        self.assertIn("1 check whose own result the record does not show", text)
        two = self._mix(("check", "not-recorded"), ("check", "not-recorded"))
        self.assertIn("2 checks whose own result the record does not show", two)
