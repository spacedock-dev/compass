"""The focused outline groups recorded evidence without a model or word publication."""

from __future__ import annotations

import dataclasses
import hashlib
import http.client
import importlib
import itertools
import json
import math
import os
import random
import re
import shutil
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from unittest import mock
from urllib.parse import urlparse

from compass_runtime import (
    aggregate,
    http_api,
    model_runners,
    project_scripts,
    reader_checks,
    summary_store,
    tool_tally,
    transcript_lookup,
)
from compass_runtime.config import build_runtime_config
from compass_runtime.state import build_runtime_state

from . import steps, test_record_pages, test_session_source
from .support import make_server, poll_fast
from .test_claude_checks import Transcript, hook_stdout
from .test_project_script_checks import git, package

# How long a test waits for a poll that returns at once on an idle runner, and how long a
# held read waits to be released: longer, so a poll that blocks fails the wait instead.
WAIT_SEC = 30.0
HOLD_SEC = 2 * WAIT_SEC

if TYPE_CHECKING:
    from collections.abc import Iterator

# Loaded by name, as each test loads `session_source`. A static import would type every private
# helper, and these tests narrow none of their optional results.
outline_scan = importlib.import_module("compass_runtime.outline_scan")
outline_streams = importlib.import_module("compass_runtime.outline_streams")


class OutlineFactBoundsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.outline = importlib.import_module("compass_runtime.session_outline")
        self.source = importlib.import_module("compass_runtime.session_source")
        self.assertTrue(
            hasattr(self.outline, "_merge_facts"), "bounded word-free fact admission is missing"
        )

    def observation(
        self,
        fact_id: str = "check-1",
        *,
        offset: int = 10,
        authority: tuple[int, int] = (0, 10),
        result: str | None = "failed",
        at: float = 100,
        retired: bool = False,
    ) -> Any:
        entry = self.source.SourceEntry(
            fact_id,
            "fingerprint",
            "check",
            "agent",
            "parent",
            at,
            "pytest tests",
            result=result,
            path="src/a.py",
            folder="src",
            subject="pytest tests",
            words="PRIVATE-WORDS-SENTINEL " * 1000,
        )
        return self.outline._FactObservation(
            fact_id, None if retired else entry, (offset, 0, 0), authority
        )

    def test_retained_facts_strip_words_and_projection_preserves_display_fields(self) -> None:
        observation = self.observation()
        result = self.outline._merge_facts(None, [observation])
        self.assertFalse(result.limited)
        fact = result.graph.facts["check-1"]
        self.assertFalse(hasattr(fact, "words"))
        projected = self.outline._ordered_entries(result.graph)
        self.assertEqual((dataclasses.replace(observation.entry, words=None),), projected)
        self.assertNotIn("PRIVATE-WORDS-SENTINEL", repr(result.graph))
        self.assertIsNot(observation.entry, fact)
        pending = [result.graph]
        seen: set[int] = set()
        while pending:
            value = pending.pop()
            if id(value) in seen:
                continue
            seen.add(id(value))
            self.assertNotIsInstance(
                value,
                (
                    self.source.SourceEntry,
                    self.source.SourcePage,
                    self.source.SourceCursor,
                    self.source.SourceSnapshot,
                    bytes,
                ),
            )
            if dataclasses.is_dataclass(value):
                for field in dataclasses.fields(value):
                    self.assertNotIn(field.name, {"words", "input", "raw", "fragment"})
                    pending.append(getattr(value, field.name))
            elif isinstance(value, (dict, MappingProxyType)):
                pending.extend(value.keys())
                pending.extend(value.values())
            elif isinstance(value, (tuple, list)):
                pending.extend(value)
            elif isinstance(value, str):
                self.assertNotIn("PRIVATE-WORDS-SENTINEL", value)

    def test_source_metadata_is_joined_by_fact_id_in_any_mapping_order(self) -> None:
        first, second = self.observation("first").entry, self.observation("second").entry
        page = self.source.SourcePage(
            "ok",
            "claude",
            "root",
            (first, second),
            positions=(("second", (20, 0, 0)), ("first", (10, 0, 0))),
            observations=(("first", 30), ("second", 40)),
        )
        observations = tuple(self.outline._observations(page))
        self.assertEqual(
            [("first", (10, 0, 0), (0, 30)), ("second", (20, 0, 0), (0, 40))],
            [(item.fact_id, item.position, item.authority) for item in observations],
        )
        for changes in (
            {"positions": (("first", (10, 0, 0)), ("first", (20, 0, 0)))},
            {"positions": (("first", (10, 0, 0)),)},
            {"observations": (("first", 30), ("other", 40))},
            {"observations": (("first", 30), ("first", 40))},
            {"observations": (("first", 30), ("second", -1))},
            {"entries": (first, first)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                tuple(self.outline._observations(dataclasses.replace(page, **changes)))

    def test_older_pass_and_unknown_cannot_downgrade_newer_failure(self) -> None:
        first = self.outline._merge_facts(None, [self.observation(authority=(0, 100))])
        for status in ("passed", None):
            with self.subTest(status=status):
                later = self.outline._merge_facts(
                    first.graph, [self.observation(authority=(0, 20), result=status)]
                )
                self.assertEqual("failed", later.graph.facts["check-1"].result)
                self.assertEqual((0, 100), later.graph.facts["check-1"].authority)

    def test_replacement_and_empty_replacement_retire_without_resurrection(self) -> None:
        first = self.outline._merge_facts(None, [self.observation()])
        replaced = self.outline._merge_facts(
            first.graph,
            [
                self.observation(retired=True, authority=(0, 50)),
                self.observation("renamed", authority=(0, 50), result="passed"),
            ],
        )
        self.assertEqual(["renamed"], list(replaced.graph.facts))
        replay = self.outline._merge_facts(replaced.graph, [self.observation()])
        self.assertEqual(["renamed"], list(replay.graph.facts))
        empty = self.outline._merge_facts(
            replay.graph,
            [
                self.observation("renamed", retired=True, authority=(1, 0)),
                self.observation("never-emitted", retired=True, authority=(1, 0)),
            ],
        )
        self.assertEqual({}, dict(empty.graph.facts))
        self.assertEqual({"check-1", "renamed", "never-emitted"}, set(empty.graph.retired))
        fresh = self.outline._merge_facts(
            empty.graph, [self.observation("renamed", authority=(1, 1), result="passed")]
        )
        self.assertEqual("passed", fresh.graph.facts["renamed"].result)

    def test_projection_uses_physical_order_despite_backward_timestamps(self) -> None:
        result = self.outline._merge_facts(
            None,
            [
                self.observation("last", offset=20, at=1, result="passed"),
                self.observation("first", offset=10, at=100),
            ],
        )
        entries = self.outline._ordered_entries(result.graph)
        self.assertEqual(["first", "last"], [entry.fact_id for entry in entries])
        self.assertEqual({"first"}, self.outline._runs(entries).fixed)

    def test_retirement_wins_an_equal_authority_replay(self) -> None:
        prior = self.outline._merge_facts(None, [self.observation()])
        result = self.outline._merge_facts(
            prior.graph,
            [
                self.observation(retired=True),
                self.observation(),
            ],
        )
        self.assertEqual({}, dict(result.graph.facts))
        self.assertEqual({"check-1": (0, 10)}, dict(result.graph.retired))

    def test_oversized_display_field_is_refused_before_retention(self) -> None:
        prior = self.outline._merge_facts(None, [self.observation()])
        observation = self.observation("large")
        observation = dataclasses.replace(
            observation,
            entry=dataclasses.replace(observation.entry, title="long display title " * 10_000),
        )
        result = self.outline._merge_facts(
            prior.graph, [observation], limits=self.outline._FactLimits(bytes=20_000)
        )
        self.assertTrue(result.limited)
        self.assertIs(prior.graph, result.graph)

    def test_byte_object_and_fact_refusals_preserve_previous_graph_and_frontier(self) -> None:
        prior = self.outline._merge_facts(None, [self.observation()], extras={"frontier": 10})
        for limits in (
            self.outline._FactLimits(bytes=1),
            self.outline._FactLimits(objects=1),
            self.outline._FactLimits(facts=1),
        ):
            with self.subTest(limits=limits):
                refused = self.outline._merge_facts(
                    prior.graph,
                    [self.observation("second")],
                    extras={"frontier": 100},
                    limits=limits,
                )
                self.assertTrue(refused.limited)
                self.assertEqual("outline_state_limit", refused.reason)
                self.assertIs(prior.graph, refused.graph)
                self.assertEqual({"frontier": 10}, refused.graph.extras)
                self.assertEqual(["check-1"], list(prior.graph.facts))

    def test_answer_plan_and_checkpoint_share_the_admission_budget(self) -> None:
        for extras in (
            {"answer": {"blocks": ["answer" * 1000]}},
            {"plan": {"windows": [str(index) for index in range(1000)]}},
            {"checkpoint": MappingProxyType({str(index): index for index in range(1000)})},
        ):
            with self.subTest(key=next(iter(extras))):
                result = self.outline._merge_facts(
                    None,
                    [self.observation()],
                    extras=extras,
                    limits=self.outline._FactLimits(bytes=4000, objects=100),
                )
                self.assertTrue(result.limited)
                self.assertIsNone(result.graph)

    def test_tombstones_are_bounded_and_candidates_stop_at_first_refusal(self) -> None:
        seen: list[int] = []

        def changes() -> Iterator[Any]:
            for index in range(100):
                seen.append(index)
                yield self.observation(str(index), retired=True)

        result = self.outline._merge_facts(
            None, changes(), limits=self.outline._FactLimits(facts=2)
        )
        self.assertTrue(result.limited)
        self.assertEqual([0, 1, 2], seen)
        self.assertIsNone(result.graph)

    def test_actual_retained_graph_has_no_source_payload_objects(self) -> None:
        for forbidden in (
            self.observation().entry,
            self.source.SourcePage("ok", "claude", "root"),
            b"PRIVATE-RAW-FRAGMENT",
            {"input": "PRIVATE-INPUT-SENTINEL"},
            {"words": "PRIVATE-WORDS-SENTINEL"},
        ):
            with self.subTest(kind=type(forbidden).__name__):
                result = self.outline._merge_facts(None, [], extras=forbidden)
                self.assertTrue(result.limited)
                self.assertIsNone(result.graph)

    def test_input_json_mapping_cannot_enter_retained_extras(self) -> None:
        result = self.outline._merge_facts(
            None, (), extras={"input_json": "owned raw command sentinel"}
        )
        self.assertTrue(result.limited)
        self.assertIsNone(result.graph)

    def test_pending_call_cannot_enter_retained_extras(self) -> None:
        pending = self.source.PendingCall(
            "parent",
            100,
            "/synthetic",
            "call-1",
            "Bash",
            '{"command":"owned raw command sentinel"}',
        )
        result = self.outline._merge_facts(None, (), extras=pending)
        self.assertTrue(result.limited)
        self.assertIsNone(result.graph)

    def test_measurement_counts_slots_dicts_keys_proxies_and_fixed_hash_state(self) -> None:
        @dataclasses.dataclass
        class Checkpoint:
            digest: object
            locators: object

        small = Checkpoint(hashlib.sha256(), MappingProxyType({"position": (10, 20)}))
        allowed = self.outline._merge_facts(None, [self.observation()], extras=small)
        self.assertFalse(allowed.limited)
        for payload in (
            Checkpoint(hashlib.sha256(), {"large-key" * 1000: None}),
            MappingProxyType({"key": "large-value" * 1000}),
            list(range(1000)),
        ):
            with self.subTest(kind=type(payload).__name__):
                self.assertIsNone(
                    self.outline._measure_facts(
                        payload, self.outline._FactLimits(bytes=3000, objects=100)
                    )
                )


class SessionOutlineTest(unittest.TestCase):
    def setUp(self) -> None:
        test_session_source.stop_the_clock(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "session.jsonl"
        self.config = build_runtime_config(
            environ={"HOME": str(self.root), "COMPASS_HOME": str(self.root / "state")},
            platform_name="linux",
            os_name="posix",
            launcher_path=self.root / "server.py",
        )
        self.state = build_runtime_state(self.config, started=1)
        self.outline = importlib.import_module("compass_runtime.session_outline")
        self.source = importlib.import_module("compass_runtime.session_source")

    def test_the_reader_gets_the_same_neutral_status_for_missing_and_denied_records(self) -> None:
        for error in (FileNotFoundError, PermissionError):
            with (
                self.subTest(error=error),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(outline_streams, "_outline_stamps", side_effect=error),
            ):
                answer, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
                self.assertEqual("unavailable", answer["state"])
                self.assertEqual("unavailable", answer.get("reason"))

    def test_blocks_include_leading_work_spans_counts_failures_and_folders(self) -> None:
        transcript = Transcript(self.root)
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.prompt("Change the synthetic module.")
        transcript.write(str(self.root / "src/a.py"))
        transcript.bash("mypy src", "1 error", is_error=True)
        transcript.prompt("Add another synthetic case.")
        transcript.save(self.path)
        page = self.source.read(self.config, str(self.path), "claude", "root")
        result = self.outline.build(page, self.config)
        self.assertEqual(("compass", "grouping"), (result["made_by"], result["basis"]))
        self.assertEqual(3, len(result["blocks"]))
        leading, middle, last = result["blocks"]
        self.assertIsNone(leading["prompt"])
        self.assertEqual(1, leading["counts"]["checks_failed"])
        self.assertEqual("failed", leading["failures"][0]["result"])
        self.assertEqual(3, middle["span"]["entries"])
        self.assertEqual([{"folder": "src", "files": 1}], middle["folders"])
        self.assertEqual(page.entries[-1].fact_id, last["span"]["last"])
        self.assertNotIn('"words":', json.dumps(result))

    def test_a_failing_run_followed_by_a_passing_run_of_the_same_check_is_fixed(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Write the failing test first, then make it pass.")
        transcript.bash("pytest tests/test_a.py", "1 failed", is_error=True)
        transcript.write(str(self.root / "src/a.py"))
        transcript.bash("pytest tests/test_a.py", "1 passed")
        transcript.prompt("Now lint it.")
        transcript.bash("ruff check .", "1 error", is_error=True)
        transcript.save(self.path)
        first, second = self.outline.build(
            self.source.read(self.config, str(self.path), "claude", "root"), self.config
        )["blocks"]
        self.assertEqual(
            (2, 0, 1),
            (
                first["counts"]["checks"],
                first["counts"]["checks_failed"],
                first["counts"]["checks_fixed"],
            ),
        )
        self.assertEqual([], first["failures"])
        # A check still red at the end of the read stays a failure.
        self.assertEqual(
            (1, 0), (second["counts"]["checks_failed"], second["counts"]["checks_fixed"])
        )
        self.assertEqual(["failed"], [row["result"] for row in second["failures"]])

    def test_a_fix_in_a_later_part_still_clears_the_earlier_failure(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Break it on purpose.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.prompt("Now fix it.")
        transcript.bash("pytest tests", "1 passed")
        transcript.save(self.path)
        first, second = self.outline.build(
            self.source.read(self.config, str(self.path), "claude", "root"), self.config
        )["blocks"]
        self.assertEqual(
            (0, 1), (first["counts"]["checks_failed"], first["counts"]["checks_fixed"])
        )
        self.assertEqual(
            (0, 0), (second["counts"]["checks_failed"], second["counts"]["checks_fixed"])
        )

    def test_a_check_that_failed_again_after_passing_is_failing_once(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Keep the suite green.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.bash("pytest tests", "1 passed")
        transcript.bash("pytest tests", "2 failed", is_error=True)
        transcript.bash("pytest tests", "3 failed", is_error=True)
        transcript.save(self.path)
        (block,) = self.outline.build(
            self.source.read(self.config, str(self.path), "claude", "root"), self.config
        )["blocks"]
        self.assertEqual(
            (1, 0), (block["counts"]["checks_failed"], block["counts"]["checks_fixed"])
        )
        self.assertEqual(1, len(block["failures"]))

    def test_a_prompt_longer_than_the_title_bound_is_cut_at_a_word_with_an_ellipsis(self) -> None:
        words = [f"word{n:03d}" for n in range(80)]
        # Every bound the cut could land on, so a cut inside a word cannot hide at one offset.
        for lead in range(9):
            with self.subTest(lead=lead):
                transcript = Transcript(self.root)
                transcript.prompt(("a" * lead + " " if lead else "") + " ".join(words))
                transcript.save(self.path)
                page = self.source.read(self.config, str(self.path), "claude", "root")
                (block,) = self.outline.build(page, self.config)["blocks"]
                title = block["prompt"]["title"]
                self.assertTrue(title.endswith("…"), title)
                kept = title.removesuffix("…").split()
                self.assertTrue(all(word in words or word == "a" * lead for word in kept), title)

    def test_a_check_still_failing_in_the_next_phase_is_listed_once(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Keep the suite green.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.prompt("Look at the lint.")
        transcript.bash("pytest tests", "2 failed", is_error=True)
        transcript.bash("ruff check .", "1 error", is_error=True)
        transcript.save(self.path)
        first, second = self.outline.build(
            self.source.read(self.config, str(self.path), "claude", "root"), self.config
        )["blocks"]
        self.assertEqual(1, len(first["failures"]))
        self.assertEqual(1, first["counts"]["checks_failed"])
        # The pytest failure is the first part's; this part lists only the check that is new.
        self.assertEqual(["ruff check ."], [row["title"] for row in second["failures"]])
        self.assertEqual(1, second["counts"]["checks_failed"])
        self.assertEqual(2, second["counts"]["checks"])

    def test_a_failure_fixed_after_two_phases_counts_as_fixed_once(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Break it.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.prompt("Still broken.")
        transcript.bash("pytest tests", "2 failed", is_error=True)
        transcript.bash("pytest tests", "1 passed")
        transcript.save(self.path)
        first, second = self.outline.build(
            self.source.read(self.config, str(self.path), "claude", "root"), self.config
        )["blocks"]
        self.assertEqual(
            1, first["counts"]["checks_fixed"] + second["counts"]["checks_fixed"], (first, second)
        )

    def test_a_failure_after_a_fix_is_a_new_failure_in_the_next_phase(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Break it.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.bash("pytest tests", "1 passed")
        transcript.prompt("Break it again.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.save(self.path)
        first, second = self.outline.build(
            self.source.read(self.config, str(self.path), "claude", "root"), self.config
        )["blocks"]
        self.assertEqual(
            (0, 1), (first["counts"]["checks_failed"], first["counts"]["checks_fixed"])
        )
        self.assertEqual(["pytest tests"], [row["title"] for row in second["failures"]])

    def test_a_failure_the_highlight_cap_dropped_is_listed_by_the_next_phase(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Run the checks.")
        transcript.bash("pytest tests/test_a.py", "1 failed", is_error=True)
        transcript.bash("pytest tests/test_b.py", "1 failed", is_error=True)
        transcript.prompt("Run them again.")
        transcript.bash("pytest tests/test_a.py", "1 failed", is_error=True)
        transcript.bash("pytest tests/test_b.py", "1 failed", is_error=True)
        transcript.save(self.path)
        config = dataclasses.replace(self.config, session_outline_highlights=1)
        first, second = self.outline.build(
            self.source.read(config, str(self.path), "claude", "root"), config
        )["blocks"]
        self.assertEqual(["pytest tests/test_b.py"], [row["title"] for row in first["failures"]])
        # The dropped one was never shown, so the next part still owes the reader a row for it.
        self.assertEqual(["pytest tests/test_a.py"], [row["title"] for row in second["failures"]])

    def test_the_server_cut_title_story_fixture_is_what_the_server_makes(self) -> None:
        # The ServerCutTitleEndsAtAWord story draws this title; reverting the cut turns it red here.
        fixture = json.loads(
            (Path(__file__).parents[4] / "frontend/test/fixtures/server-cut-title.json").read_text(
                encoding="utf-8"
            )
        )
        transcript = Transcript(self.root)
        transcript.prompt(fixture["prompt"])
        transcript.save(self.path)
        page = self.source.read(self.config, str(self.path), "claude", "root")
        (block,) = self.outline.build(page, self.config)["blocks"]
        self.assertEqual(fixture["title"], block["prompt"]["title"])

    def test_a_complete_title_of_exactly_the_bound_is_not_cut_again(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Fix " + "x" * 107 + ".")
        transcript.save(self.path)
        page = self.source.read(self.config, str(self.path), "claude", "root")
        (block,) = self.outline.build(page, self.config)["blocks"]
        title = block["prompt"]["title"]
        self.assertEqual(112, len(title))
        self.assertTrue(title.endswith("x."), title)

    def test_an_opening_failure_with_unread_work_after_it_is_unknown_not_failing(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Synthetic first request.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        for n in range(30):
            transcript.prompt(f"Synthetic later request {n}: {'pad ' * 40}")
            transcript.bash(f"ruff check {n}", "1 passed")
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=2500
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            result, _plan = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        first = result["blocks"][0]
        self.assertTrue(first["opening"])
        self.assertEqual(
            (0, 1, []),
            (
                first["counts"]["checks_failed"],
                first["counts"]["checks_unknown"],
                first["failures"],
            ),
        )

    def test_a_fix_in_an_admitted_hidden_opening_group_stays_known(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Synthetic first request.")
        transcript.bash("pytest tests", "1 failed", is_error=True)
        transcript.prompt("Synthetic second request.")
        transcript.bash("pytest tests", "1 passed")
        for n in range(30):
            transcript.prompt(f"Synthetic later request {n}: {'pad ' * 40}")
            transcript.bash(f"ruff check {n}", "1 passed")
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=1_000_000
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            result, _plan = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        first = result["blocks"][0]
        self.assertTrue(first["opening"])
        self.assertEqual(
            (0, 0), (first["counts"]["checks_failed"], first["counts"]["checks_unknown"])
        )
        self.assertEqual(1, first["counts"]["checks_fixed"])

    def test_all_parent_poll_reads_share_one_actual_byte_allowance(self) -> None:
        self._large()
        config = dataclasses.replace(self.config, session_outline_max_bytes=6000)
        meter = test_session_source.SessionSourceTest()
        meter.source = self.source
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            meter._meter_source_reads() as reads,
        ):
            for _poll in range(4):
                before = reads[0]
                result, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
                self.assertGreater(reads[0] - before, 0)
                self.assertLessEqual(reads[0] - before, 6000)
                self.assertTrue(result["blocks"][0]["opening"])

    def test_block_cap_keeps_the_opening_and_the_newest_and_counts_dropped_blocks(self) -> None:
        self.path.write_text(
            "".join(
                json.dumps(test_record_pages.RecordPagesTest.record(i)) + "\n" for i in range(5)
            )
        )
        config = dataclasses.replace(self.config, session_outline_max_blocks=2)
        result = self.outline.build(
            self.source.read(config, str(self.path), "claude", "root"), config
        )
        self.assertEqual(2, result["more_blocks"])
        self.assertEqual(
            ["Build synthetic step 0.", "Build synthetic step 3.", "Build synthetic step 4."],
            [b["prompt"]["title"] for b in result["blocks"]],
        )
        self.assertEqual([True, False, False], [b["opening"] for b in result["blocks"]])

    def _large(self, prompts: int = 40) -> Transcript:
        transcript = Transcript(self.root)
        for n in range(prompts):
            transcript.prompt(f"Synthetic request number {n}: {'pad ' * 40}")
            transcript.bash(f"pytest tests/test_{n}.py", "1 passed")
        transcript.save(self.path)
        return transcript

    def test_a_session_larger_than_the_read_bound_still_has_a_phase_at_its_first_prompt(
        self,
    ) -> None:
        self._large()
        config = dataclasses.replace(self.config, session_outline_max_bytes=6000)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            result, _plan = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        self.assertTrue(result["coverage"]["unread"])
        self.assertGreater(result["coverage"]["unread"][0]["start_offset"], 0)
        first, *rest = result["blocks"]
        self.assertTrue(first["opening"])
        self.assertTrue(first["prompt"]["title"].startswith("Synthetic request number 0:"))
        # The head read reached the second prompt, so the opening part is whole.
        self.assertFalse(first["partial"])
        self.assertEqual((1, 0), (first["counts"]["checks"], first["counts"]["checks_failed"]))
        self.assertTrue(rest)
        self.assertEqual([False] * len(rest), [b["opening"] for b in rest])
        self.assertTrue(rest[-1]["prompt"]["title"].startswith("Synthetic request number 39:"))
        self.assertNotIn('"words":', json.dumps(result))

    def test_the_opening_part_is_marked_partial_when_its_read_ends_inside_it(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("The only prompt, then a long run of work.")
        for n in range(60):
            transcript.bash(f"pytest tests/test_{n}.py", "1 passed" + " ok" * 40)
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=4000, session_outline_head_bytes=3000
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            result, _plan = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        first, second = result["blocks"]
        self.assertEqual(
            ("The only prompt, then a long run of work.", True, True),
            (first["prompt"]["title"], first["opening"], first["partial"]),
        )
        # The newest window's own part has no prompt to name and is not the opening.
        self.assertEqual(
            (None, False, False), (second["prompt"], second["opening"], second["partial"])
        )
        self.assertLess(first["counts"]["checks"], 60)

    def test_a_first_prompt_past_the_head_budget_leaves_no_block_marked_as_the_opening(
        self,
    ) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Synthetic first request. " + "x " * 2000)
        transcript.bash("pytest tests/test_first.py", "1 passed")
        for n in range(30):
            transcript.prompt(f"Synthetic later request {n}: {'pad ' * 40}")
            transcript.bash(f"pytest tests/test_{n}.py", "1 passed")
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=1000
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            result, _plan = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        self.assertGreater(result["coverage"]["start_offset"], 0)
        self.assertTrue(result["blocks"])
        self.assertEqual([False] * len(result["blocks"]), [b["opening"] for b in result["blocks"]])

    def test_a_read_that_starts_at_the_beginning_makes_no_head_read(self) -> None:
        self._large(3)
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as read,
        ):
            result, _plan = self.outline.for_session_with_plan(
                self.config, self.state, "claude", "root"
            )
        self.assertEqual(1, read.call_count)
        self.assertEqual([True, False, False], [b["opening"] for b in result["blocks"]])
        self.assertFalse(result["blocks"][0]["partial"])

    def test_highlights_are_bounded_and_counts_are_not(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Run synthetic checks.")
        for n in range(6):
            transcript.bash(f"pytest tests/test_{n}.py", "1 failed", is_error=True)
            transcript.write(str(self.root / f"folder{n}/a.py"))
        transcript.save(self.path)
        config = dataclasses.replace(self.config, session_outline_highlights=2)
        block = self.outline.build(
            self.source.read(config, str(self.path), "claude", "root"), config
        )["blocks"][0]
        self.assertEqual(6, block["counts"]["checks_failed"])
        for key in ("checks", "failures", "folders"):
            self.assertEqual(2, len(block[key]))

    def test_cache_reuses_object_and_rebuilds_after_append(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Read the synthetic record.")
        transcript.save(self.path)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            first = self.outline.for_session(self.config, self.state, "claude", "root")
            with mock.patch.object(
                outline_streams, "_read_outline", side_effect=AssertionError("cache must stat only")
            ):
                self.assertIs(
                    first, self.outline.for_session(self.config, self.state, "claude", "root")
                )
            transcript.prompt("Read the next synthetic record.")
            transcript.save(self.path)
            later = self.outline.for_session(self.config, self.state, "claude", "root")
        self.assertIsNot(first, later)
        self.assertEqual(2, len(later["blocks"]))

    def test_a_reader_sees_a_rewritten_helper_after_the_main_record_grows(self) -> None:
        main = Transcript(self.root)
        main.prompt("Start the work.")
        main.save(self.path)
        child = Transcript(self.root)
        child.bash("pytest tests/old.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        path = self.path.with_suffix("") / "subagents" / "agent-0001.jsonl"
        child.save(path)

        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            self.outline.for_session(self.config, self.state, "claude", "root")
            first = self.outline.for_session(self.config, self.state, "claude", "root")
            self.assertTrue(first["coverage"]["complete"])

            stamp = path.stat()
            path.write_bytes(path.read_bytes().replace(b"old.py", b"new.py"))
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertEqual(self.source._stamp(stamp), self.source._stamp(path.stat()))

            main_stamp = self.path.stat()
            main.prompt("Continue the work.")
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(main.rows[-1]) + "\n")
            os.utime(self.path, ns=(main_stamp.st_atime_ns, main_stamp.st_mtime_ns))

            for _ in range(4):
                updated = self.outline.for_session(self.config, self.state, "claude", "root")
                if updated["coverage"]["complete"]:
                    break

        self.assertTrue(updated["coverage"]["complete"])
        self.assertEqual(
            ["pytest tests/new.py"],
            [check["title"] for block in updated["blocks"] for check in block["checks"]],
        )

    def test_a_reader_sees_a_rewrite_that_keeps_the_record_the_same_size(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Original request.")
        transcript.save(self.path)

        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            first = self.outline.for_session(self.config, self.state, "claude", "root")
            self.assertTrue(first["coverage"]["complete"])

            stamp = self.path.stat()
            self.path.write_bytes(
                self.path.read_bytes().replace(b"Original request.", b"Adjusted request.")
            )
            os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))
            updated = self.outline.for_session(self.config, self.state, "claude", "root")

        self.assertTrue(updated["coverage"]["complete"])
        self.assertEqual(
            ["Adjusted request."], [block["prompt"]["title"] for block in updated["blocks"]]
        )

    def test_a_reader_can_read_a_changed_helper_after_an_earlier_refusal(self) -> None:
        self._large(1)
        child = Transcript(self.root)
        child.write(str(self.root / "recovered.py"))
        for row in child.rows:
            row["isSidechain"] = True
        path = self.path.with_suffix("") / "subagents" / "agent-aaaa.jsonl"
        child.save(path)
        open_binary = self.source.runtime_io._open_binary

        def temporarily_unreadable(name: str, **kwargs: Any) -> Any:
            if name == str(path):
                raise PermissionError(name)
            return open_binary(name, **kwargs)

        for refusal in ("unreadable_subagent", "outline_dependency_limit"):
            with (
                self.subTest(refusal=refusal),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
            ):
                state = build_runtime_state(self.config, started=1)
                if refusal == "unreadable_subagent":
                    self.outline.for_session(self.config, state, "claude", "root")
                    with mock.patch.object(
                        self.source.runtime_io, "_open_binary", temporarily_unreadable
                    ):
                        rejected = self.outline.for_session(self.config, state, "claude", "root")
                    self.assertEqual(
                        {"main_complete": True, "helpers_complete": 0, "helpers_total": 1},
                        rejected["coverage"]["records"],
                    )
                    with path.open("ab") as handle:
                        handle.write(b"{}\n")
                else:
                    with mock.patch.object(
                        outline_streams, "_outline_reconcile", side_effect=ValueError(refusal)
                    ):
                        rejected = self.outline.for_session(self.config, state, "claude", "root")
                    replacement = path.with_suffix(".replacement")
                    child.save(replacement)
                    replacement.replace(path)
                self.assertIn(refusal, [gap["reason"] for gap in rejected["coverage"]["unread"]])
                for _ in range(4):
                    recovered = self.outline.for_session(self.config, state, "claude", "root")
                    if recovered["coverage"]["complete"]:
                        break
                self.assertTrue(recovered["coverage"]["complete"])
                self.assertEqual(
                    1, sum(b["counts"]["subagent_entries"] for b in recovered["blocks"])
                )

    def test_a_reader_can_finish_an_outline_with_40_helpers(self) -> None:
        self._large(1)
        directory = self.path.with_suffix("") / "subagents"
        for index in range(40):
            child = Transcript(self.root)
            child.calls = index
            child.write(str(self.root / f"helper_{index}.py"))
            for row in child.rows:
                row["isSidechain"] = True
            child.save(directory / f"agent-{index:04x}.jsonl")
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(44):
                answer = self.outline.for_session(self.config, self.state, "claude", "root")
                if answer["reason"] or answer["coverage"]["complete"]:
                    break
        self.assertIsNone(answer["reason"])
        self.assertTrue(answer["coverage"]["complete"])
        self.assertEqual(40, sum(block["counts"]["subagent_entries"] for block in answer["blocks"]))
        retained = next(iter(self.state.session_outlines.values()))
        self.assertIsNotNone(self.outline._measure_facts(retained, self.outline._FACT_LIMITS))

    def test_a_reader_sees_how_many_of_327_helpers_fit_before_a_state_limit(self) -> None:
        self._large(1)
        directory = self.path.with_suffix("") / "subagents"
        for index in range(327):
            child = Transcript(self.root)
            child.calls = index
            child.write(str(self.root / f"helper_{index}.py"))
            for row in child.rows:
                row["isSidechain"] = True
            child.save(directory / f"agent-{index:04x}.jsonl")
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.outline, "_FACT_LIMITS", self.outline._FactLimits(facts=3)),
        ):
            for _poll in range(6):
                result = self.outline.for_session(self.config, self.state, "claude", "root")
                if result["reason"]:
                    break
        self.assertEqual("outline_state_limit", result["reason"])
        self.assertEqual(
            {"main_complete": True, "helpers_complete": 1, "helpers_total": 327},
            result["coverage"]["records"],
        )

    def test_unchanged_bounded_polls_keep_opening_and_fill_missing_middle(self) -> None:
        transcript = Transcript(self.root)
        for number in range(12):
            transcript.prompt(f"Synthetic phase {number}: {'pad ' * 40}")
            transcript.bash(f"pytest tests/test_{number}.py", "1 passed")
            transcript.write(str(self.root / f"src/file_{number}.py"))
        transcript.save(self.path)
        size = self.path.stat().st_size
        config = dataclasses.replace(
            self.config,
            session_outline_max_bytes=6000,
            session_outline_head_bytes=1800,
            session_outline_max_seconds=30,
            session_outline_max_blocks=64,
            session_source_page_max_seconds=30,
        )
        self.assertGreater(size, 3 * config.session_outline_max_bytes)
        self.assertLess(max(map(len, self.path.read_bytes().splitlines())), 1500)
        whole = self.source.read(config, str(self.path), "claude", "root", max_bytes=size + 1)
        self.assertTrue(whole.coverage.complete)
        expected = self.outline.build(whole, config)
        self.assertEqual(12, sum(block["counts"]["checks"] for block in expected["blocks"]))
        self.assertEqual(12, sum(block["counts"]["files"] for block in expected["blocks"]))
        opening_id = expected["blocks"][0]["prompt"]["fact_id"]
        newest_id = expected["blocks"][-1]["prompt"]["fact_id"]

        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            first, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
            self.assertFalse(first["coverage"]["complete"])
            self.assertTrue(first["blocks"][0]["opening"])
            remaining = sum(
                region["end_offset"] - region["start_offset"]
                for region in first["coverage"]["unread"]
                if region["stream"] == "parent"
            )
            self.assertGreater(remaining, 0)
            result = first
            for _poll in range(100):
                prompt_ids = {
                    block["prompt"]["fact_id"] for block in result["blocks"] if block["prompt"]
                }
                self.assertTrue({opening_id, newest_id} <= prompt_ids)
                missing = sum(
                    region["end_offset"] - region["start_offset"]
                    for region in result["coverage"]["unread"]
                    if region["stream"] == "parent"
                )
                self.assertLessEqual(missing, remaining)
                remaining = missing
                if result["coverage"]["complete"]:
                    break
                result, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
            self.assertTrue(
                result["coverage"]["complete"],
                f"unchanged bounded polls never filled the missing middle: {remaining} bytes unread",
            )
            self.assertEqual([], result["coverage"]["unread"])
            self.assertEqual(expected["blocks"], result["blocks"])
            self.assertEqual(12, sum(block["counts"]["checks"] for block in result["blocks"]))
            self.assertEqual(12, sum(block["counts"]["files"] for block in result["blocks"]))
            again, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
            self.assertIs(result, again)
            self.assertEqual(expected["blocks"], again["blocks"])

    def test_impossible_retained_metadata_limit_never_retries_source_reads(self) -> None:
        self._large()
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.outline, "_FACT_LIMITS", self.outline._FactLimits(bytes=1)),
            mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as read,
        ):
            for _poll in range(3):
                answer, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
                self.assertEqual("outline_state_limit", answer["reason"])
                self.assertFalse(answer["coverage"]["complete"])
            self.assertEqual(0, read.call_count)

    def test_refused_parent_growth_keeps_known_facts_and_stops_unchanged_reads(self) -> None:
        self._large()
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=1800
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            first, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
            graph = next(iter(self.state.session_outlines.values()))
            before = graph.extras.checkpoint
            limits = dataclasses.replace(self.outline._FACT_LIMITS, facts=len(graph.facts))
            with mock.patch.object(self.outline, "_FACT_LIMITS", limits):
                limited, _ = self.outline.for_session_with_plan(
                    config, self.state, "claude", "root"
                )
                self.assertEqual("outline_state_limit", limited["reason"])
                self.assertEqual(first["blocks"], limited["blocks"])
                retained = next(iter(self.state.session_outlines.values()))
                self.assertIs(before, retained.extras.checkpoint)
                self.assertIsNotNone(self.outline._measure_facts(retained, limits))
                with mock.patch.object(
                    outline_streams,
                    "_read_outline",
                    side_effect=AssertionError("unchanged refusal must not read"),
                ):
                    again, _ = self.outline.for_session_with_plan(
                        config, self.state, "claude", "root"
                    )
                self.assertIs(limited, again)

    def test_parent_cache_graph_retains_no_transcript_payload_objects(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Synthetic opening. " + "PRIVATE-UNRETAINED-SENTINEL " * 100)
        transcript.call("Bash", {"command": "pytest tests", "private": "PRIVATE-INPUT-SENTINEL"})
        for number in range(20):
            transcript.prompt(f"Later {number}. " + "padding " * 50)
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=4000
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            self.outline.for_session_with_plan(config, self.state, "claude", "root")
        graph = next(iter(self.state.session_outlines.values()))
        self.assertIsNotNone(self.outline._measure_facts(graph, self.outline._FACT_LIMITS))
        self.assertNotIn("PRIVATE-INPUT-SENTINEL", repr(graph))
        self.assertNotIn("PRIVATE-UNRETAINED-SENTINEL " * 10, repr(graph))
        pending = [graph]
        while pending:
            value = pending.pop()
            self.assertNotIsInstance(
                value,
                (
                    self.source.SourcePage,
                    self.source.SourceEntry,
                    self.source.SourceCursor,
                    self.source.SourceSnapshot,
                    bytes,
                ),
            )
            if dataclasses.is_dataclass(value):
                for field in dataclasses.fields(value):
                    self.assertNotIn(field.name, {"words", "input_json", "fragment"})
                    pending.append(getattr(value, field.name))
            elif isinstance(value, (dict, MappingProxyType)):
                pending.extend(value.values())
            elif isinstance(value, (tuple, list)):
                pending.extend(value)

    def _declaration_record(self, **scripts: str) -> Transcript:
        project_scripts.reset()
        self.addCleanup(project_scripts.reset)
        self.config = dataclasses.replace(
            self.config,
            git_probe_enabled=True,
            session_outline_max_bytes=4000,
            session_outline_head_bytes=1400,
            session_outline_max_blocks=64,
        )
        git(self.root, "init", "-q")
        (self.root / "package.json").write_text(package(**scripts))
        git(self.root, "add", "package.json")
        git(self.root, "commit", "-q", "-m", "owned base")
        transcript = Transcript(self.root)
        transcript.prompt("Owned classification reconciliation.")
        return transcript

    def _settle_declaration_outline(self) -> list[dict[str, Any]]:
        whole = self.source.read(self.config, str(self.path), "claude", "root", max_bytes=100000)
        self.assertTrue(whole.coverage.complete)
        expected = self.outline.build(whole, self.config)
        meter = test_session_source.SessionSourceTest()
        meter.source = self.source
        answers = []
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            meter._meter_source_reads() as reads,
        ):
            for _poll in range(100):
                before = reads[0]
                answer, plan = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
                self.assertLessEqual(reads[0] - before, self.config.session_outline_max_bytes)
                answers.append(answer)
                if answer["coverage"]["complete"]:
                    break
            self.assertTrue(answer["coverage"]["complete"], "classification replay never settled")
            self.assertEqual(expected["blocks"], answer["blocks"])
            self.assertIsNotNone(plan)
            self.assertFalse(plan["complete"])
            before = reads[0]
            again, _ = self.outline.for_session_with_plan(self.config, self.state, "claude", "root")
            self.assertIs(answer, again)
            self.assertEqual(before, reads[0])
        graph = next(iter(self.state.session_outlines.values()))
        self.assertIsNotNone(self.outline._measure_facts(graph, self.outline._FACT_LIMITS))
        for forbidden in ("input_json", "words=", "fragment=", "SourcePage(", "SourceCursor("):
            self.assertNotIn(forbidden, repr(graph))
        return answers

    def test_cached_late_parent_head_matches_all_canonical_fields_and_order(self) -> None:
        self._declaration_record(typecheck="tsc --noEmit")
        for missing in ("cwd", "timestamp"):
            self.state = build_runtime_state(self.config, started=1)
            transcript = Transcript(self.root)
            transcript.prompt("Owned late head.")
            if missing == "cwd":
                transcript.bash(f"cd {self.root} && pnpm typecheck", "1 passed")
                transcript.write(str(self.root / "src/early.py"))
                transcript.bash("pytest tests/direct.py", "1 passed")
            for number in range(55):
                transcript.prompt(f"Before metadata {number}. " + "padding " * 20)
            for row in transcript.rows:
                row.pop(missing, None)
            transcript.prompt("First canonical metadata.")
            for number in range(8):
                transcript.prompt(f"After metadata {number}. " + "padding " * 20)
            transcript.save(self.path)
            if missing == "timestamp":
                child = Transcript(self.root)
                child.bash("pnpm typecheck", "1 passed")
                child.write(str(self.root / "src/child.py"))
                for row in child.rows:
                    row["isSidechain"] = True
                child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
            with self.subTest(missing=missing):
                self._settle_declaration_outline()
                whole = self.source.read(
                    self.config, str(self.path), "claude", "root", max_bytes=100000
                )
                graph = next(iter(self.state.session_outlines.values()))
                self.assertEqual(
                    tuple(dataclasses.replace(entry, words=None) for entry in whole.entries),
                    self.outline._ordered_entries(graph),
                )

    def test_cached_declaration_withdrawal_matches_whole_source_after_replay(self) -> None:
        transcript = self._declaration_record(typecheck="tsc --noEmit")
        transcript.bash("pnpm typecheck; pytest tests/direct.py", "1 passed")
        transcript.write(str(self.root / "src/keep.py"))
        for number in range(6):
            transcript.prompt(f"Before declaring write {number}. " + "padding " * 80)
        transcript.write(str(self.root / "package.json"))
        for number in range(6):
            transcript.prompt(f"After declaring write {number}. " + "padding " * 80)
        transcript.bash("pnpm typecheck", "1 passed")
        transcript.save(self.path)
        answers = self._settle_declaration_outline()
        self.assertTrue(
            any(
                check["title"] == "pnpm typecheck"
                for block in answers[0]["blocks"]
                for check in block["checks"]
            )
        )
        self.assertEqual(
            ["pytest tests/direct.py"],
            [check["title"] for block in answers[-1]["blocks"] for check in block["checks"]],
        )
        self.assertEqual(2, sum(block["counts"]["files"] for block in answers[-1]["blocks"]))

    def test_cached_withdrawal_restores_a_previously_unemitted_check(self) -> None:
        transcript = self._declaration_record(test="echo skipped")
        transcript.bash("pnpm test", "1 passed")
        for number in range(6):
            transcript.prompt(f"Before declaration removal {number}. " + "padding " * 80)
        transcript.write(str(self.root / "package.json"))
        for number in range(6):
            transcript.prompt(f"After declaration removal {number}. " + "padding " * 80)
        transcript.save(self.path)
        answers = self._settle_declaration_outline()
        self.assertFalse(any(block["checks"] for block in answers[0]["blocks"]))
        self.assertEqual(
            ["pnpm test"],
            [check["title"] for block in answers[-1]["blocks"] for check in block["checks"]],
        )

    def test_cached_withdrawal_preserves_unaffected_latest_failure(self) -> None:
        transcript = self._declaration_record(typecheck="tsc --noEmit")
        self.config = dataclasses.replace(self.config, session_outline_max_bytes=6000)
        direct = transcript.call("Bash", {"command": "pytest tests/direct.py"})
        transcript.bash("pnpm typecheck", "1 passed")
        for number in range(4):
            transcript.prompt(f"Before earlier result {number}. " + "padding " * 80)
        transcript.result(direct, "1 passed")
        transcript.write(str(self.root / "package.json"))
        for number in range(10):
            transcript.prompt(f"Before tail failure {number}. " + "padding " * 80)
        transcript.result(direct, "Exit code 1\n1 failed", is_error=True)
        transcript.prompt("After the latest direct result. " + "padding " * 130)
        transcript.save(self.path)
        for answer in self._settle_declaration_outline():
            self.assertEqual(
                ["failed"],
                [
                    check["result"]
                    for block in answer["blocks"]
                    for check in block["checks"]
                    if check["title"] == "pytest tests/direct.py"
                ],
            )

    def test_cached_replayed_call_accepts_a_later_result(self) -> None:
        transcript = self._declaration_record(typecheck="tsc --noEmit")
        call = transcript.call("Bash", {"command": "pnpm typecheck"})
        for number in range(6):
            transcript.prompt(f"Before unrelated withdrawal {number}. " + "padding " * 80)
        transcript.write(str(self.root / reader_checks.FILENAME))
        for number in range(10):
            transcript.prompt(f"Before later result {number}. " + "padding " * 80)
        transcript.result(call, "1 passed")
        for number in range(8):
            transcript.prompt(f"After later result {number}. " + "padding " * 80)
        transcript.save(self.path)
        answers = self._settle_declaration_outline()
        results = [
            [check["result"] for block in answer["blocks"] for check in block["checks"]]
            for answer in answers
        ]
        self.assertIn(["not-recorded"], results)
        self.assertEqual(["passed"], results[-1])
        graph = next(iter(self.state.session_outlines.values()))
        checks = [fact for fact in graph.facts.values() if fact.kind == "check"]
        self.assertTrue(checks)
        self.assertTrue(all(fact.authority[0] > 0 for fact in checks))

    def test_cached_native_eof_keeps_polling_until_classification_settles(self) -> None:
        transcript = self._declaration_record(typecheck="tsc --noEmit")
        transcript.bash("pnpm typecheck", "1 passed")
        transcript.prompt("Pad 0. " + "padding " * 50)
        transcript.write(str(self.root / "package.json"))
        transcript.prompt("Final. " + "padding " * 200)
        transcript.save(self.path)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            self.outline.for_session_with_plan(self.config, self.state, "claude", "root")
            pending, _ = self.outline.for_session_with_plan(
                self.config, self.state, "claude", "root"
            )
            graph = next(iter(self.state.session_outlines.values()))
            checkpoint = graph.extras.checkpoint
            self.assertEqual(checkpoint.stamp[2], checkpoint.frontier.offset)
            self.assertTrue(checkpoint.replay)
            self.assertFalse(pending["coverage"]["complete"])
            self.assertIn(
                "classification_pending", [gap["reason"] for gap in pending["coverage"]["unread"]]
            )
        answers = self._settle_declaration_outline()
        self.assertFalse(any(block["checks"] for block in answers[-1]["blocks"]))
        graph = next(iter(self.state.session_outlines.values()))
        self.assertTrue(graph.retired)
        self.assertTrue(all(authority[0] > 0 for authority in graph.retired.values()))

    def test_cached_dependency_limit_is_terminal_without_claiming_completion(self) -> None:
        transcript = self._declaration_record(typecheck="tsc --noEmit")
        transcript.bash("pnpm typecheck", "1 passed")
        transcript.save(self.path)
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(outline_scan, "_OUTLINE_DEPENDENCY_LIMIT", 0),
        ):
            answer, _ = self.outline.for_session_with_plan(
                self.config, self.state, "claude", "root"
            )
            self.assertFalse(answer["coverage"]["complete"])
            self.assertIn(
                "outline_dependency_limit", [gap["reason"] for gap in answer["coverage"]["unread"]]
            )
            self.assertEqual({"parent"}, {gap["stream"] for gap in answer["coverage"]["unread"]})
            with mock.patch.object(
                outline_streams,
                "_read_outline",
                side_effect=AssertionError("terminal refusal must not reread"),
            ):
                again, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertIs(answer, again)

    def test_cold_later_failure_survives_revisiting_earlier_pass(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Run the owned check.")
        call = transcript.call("Bash", {"command": "pytest tests"})
        for number in range(4):
            transcript.prompt(f"Before first result {number}. " + "padding " * 50)
        transcript.result(call, "1 passed", is_error=False)
        for number in range(8):
            transcript.prompt(f"Before latest result {number}. " + "padding " * 50)
        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
        transcript.prompt("After the last result. " + "padding " * 130)
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=1800
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(20):
                answer, plan = self.outline.for_session_with_plan(
                    config, self.state, "claude", "root"
                )
                checks = [check for block in answer["blocks"] for check in block["checks"]]
                self.assertEqual(["failed"], [check["result"] for check in checks])
                if answer["coverage"]["complete"]:
                    break
            self.assertTrue(answer["coverage"]["complete"])
            self.assertIsNotNone(plan)
            self.assertFalse(plan["complete"])

    def test_cold_denial_tombstone_prevents_replayed_call_resurrection(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Run the owned check.")
        call = transcript.call("Bash", {"command": "pytest tests"})
        for number in range(4):
            transcript.prompt(f"Before first result {number}. " + "padding " * 50)
        transcript.result(call, "1 passed", is_error=False)
        for number in range(8):
            transcript.prompt(f"Before latest result {number}. " + "padding " * 50)
        transcript.result(call, "Permission denied by reader.", is_error=True)
        transcript.prompt("After the last result. " + "padding " * 130)
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=1800
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(20):
                answer, plan = self.outline.for_session_with_plan(
                    config, self.state, "claude", "root"
                )
                checks = [check for block in answer["blocks"] for check in block["checks"]]
                self.assertEqual([], checks)
                if answer["coverage"]["complete"]:
                    break
            self.assertTrue(answer["coverage"]["complete"])
            self.assertIsNotNone(plan)
            self.assertFalse(plan["complete"])

    @contextmanager
    def _blocked_poll(self, config: Any = None) -> Iterator[tuple[Any, Any, list[str]]]:
        entered, release = threading.Event(), threading.Event()
        calls: list[str] = []
        real = outline_streams._read_outline

        def blocked(*args: Any, **kwargs: Any) -> Any:
            calls.append(args[3])
            result = real(*args, **kwargs)
            if len(calls) == 1:
                entered.set()
                if not release.wait(HOLD_SEC):
                    raise AssertionError("owned read barrier timed out")
            return result

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(outline_streams, "_read_outline", side_effect=blocked),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(
                self.outline.for_session_with_plan,
                config or self.config,
                self.state,
                "claude",
                "root",
            )
            try:
                self.assertTrue(entered.wait(WAIT_SEC))
                yield pool, first, calls
            finally:
                release.set()
                first.result(timeout=WAIT_SEC)

    def test_same_session_cold_poll_is_singleflight_and_truthfully_busy(self) -> None:
        self._large(2)
        with self._blocked_poll() as (pool, first, calls):
            second = pool.submit(
                self.outline.for_session_with_plan, self.config, self.state, "claude", "root"
            )
            pending, plan = second.result(timeout=WAIT_SEC)
            self.assertEqual(("unavailable", "outline_busy"), (pending["state"], pending["reason"]))
            self.assertIsNone(pending["coverage"])
            self.assertIsNone(plan)
            self.assertEqual(["root"], calls)
        self.assertEqual("ok", first.result()[0]["state"])
        self.assertEqual(0, self.state.session_outline_active)

    def test_same_session_busy_poll_returns_prior_accepted_progress_promptly(self) -> None:
        self._large()
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=6000, session_outline_head_bytes=1800
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            accepted = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        with self._blocked_poll(config) as (pool, _first, calls):
            second = pool.submit(
                self.outline.for_session_with_plan, config, self.state, "claude", "root"
            )
            answer = second.result(timeout=WAIT_SEC)
            self.assertIs(accepted[0], answer[0])
            self.assertIs(accepted[1], answer[1])
            self.assertEqual(["root"], calls)

    def test_config_replacement_fences_late_result_and_publication(self) -> None:
        self._large(2)
        changed = dataclasses.replace(
            self.config,
            session_summary_attempts_per_part=self.config.session_summary_attempts_per_part + 1,
        )
        with self._blocked_poll() as (pool, first, calls):
            second = pool.submit(
                self.outline.for_session_with_plan, changed, self.state, "claude", "root"
            )
            self.assertEqual("outline_busy", second.result(timeout=WAIT_SEC)[0]["reason"])
            self.assertEqual(["root"], calls)
        self.assertEqual("stale", first.result()[0]["state"])
        self.assertEqual({}, self.state.session_outlines)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            current = self.outline.for_session_with_plan(changed, self.state, "claude", "root")
        self.assertEqual("ok", current[0]["state"])
        self.assertEqual(0, self.state.session_outline_active)

    def test_source_replacement_fences_late_result_and_publication(self) -> None:
        self._large(2)
        with self._blocked_poll() as (pool, first, _calls):
            replacement = Transcript(self.root)
            replacement.prompt("Replacement source generation.")
            replacement.save(self.path)
            second = pool.submit(
                self.outline.for_session_with_plan, self.config, self.state, "claude", "root"
            )
            self.assertEqual("outline_busy", second.result(timeout=WAIT_SEC)[0]["reason"])
        # The record moved while the refresh ran, so its progress is kept and shown unconfirmed,
        # never as a whole outline.
        late = first.result()[0]
        self.assertEqual("ok", late["state"])
        self.assertFalse(late["coverage"]["complete"])
        self.assertIn("unconfirmed", [gap["reason"] for gap in late["coverage"]["unread"]])
        # The bytes it read are not the replacement's: the next poll hashes them, finds the
        # difference and reads the replacement from zero.
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            current = self.outline.for_session(self.config, self.state, "claude", "root")
        self.assertTrue(current["coverage"]["complete"])
        self.assertEqual(
            ["Replacement source generation."], [b["prompt"]["title"] for b in current["blocks"]]
        )

    def test_evicted_slot_cannot_publish_or_return_over_recreated_slot(self) -> None:
        self._large(2)
        with self._blocked_poll() as (pool, first, calls):
            with self.state.session_outline_lock:
                self.state.session_outline_slots.clear()
                self.state.session_outlines.clear()
            second = pool.submit(
                self.outline.for_session_with_plan, self.config, self.state, "claude", "root"
            )
            newer = second.result(timeout=WAIT_SEC)
            self.assertEqual("ok", newer[0]["state"])
            self.assertEqual(["root", "root"], calls)
        self.assertEqual("stale", first.result()[0]["state"])
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            self.assertIs(
                newer[0],
                self.outline.for_session_with_plan(self.config, self.state, "claude", "root")[0],
            )
        self.assertEqual(0, self.state.session_outline_active)

    def test_evicted_busy_slots_do_not_release_active_work_capacity(self) -> None:
        self._large(2)
        config = dataclasses.replace(self.config, session_outline_cache_limit=1)
        with self._blocked_poll(config) as (pool, _first, calls):
            for number in range(5):
                with self.state.session_outline_lock:
                    self.state.session_outline_slots.clear()
                next_poll = pool.submit(
                    self.outline.for_session_with_plan,
                    config,
                    self.state,
                    "claude",
                    f"cold-{number}",
                )
                self.assertEqual("outline_busy", next_poll.result(timeout=WAIT_SEC)[0]["reason"])
                self.assertEqual(["root"], calls)
                self.assertEqual(1, self.state.session_outline_active)
        self.assertEqual(0, self.state.session_outline_active)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            self.assertEqual(
                "ok",
                self.outline.for_session_with_plan(config, self.state, "claude", "after")[0][
                    "state"
                ],
            )

    def test_source_exception_releases_slot_and_active_permit(self) -> None:
        self._large(2)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            with (
                mock.patch.object(
                    outline_streams,
                    "_read_outline",
                    side_effect=OSError("owned fixture read failure"),
                ),
                self.assertRaisesRegex(OSError, "owned fixture"),
            ):
                self.outline.for_session_with_plan(self.config, self.state, "claude", "root")
            self.assertEqual(0, self.state.session_outline_active)
            self.assertEqual(
                "ok",
                self.outline.for_session_with_plan(self.config, self.state, "claude", "root")[0][
                    "state"
                ],
            )

    def test_registry_lock_never_covers_stat_source_plan_or_graph_measurement(self) -> None:
        self._large(2)

        def outside_registry(real: Any, *args: Any, **kwargs: Any) -> Any:
            acquired = self.state.session_outline_lock.acquire(blocking=False)
            self.assertTrue(acquired, "expensive work ran under the registry lock")
            if acquired:
                self.state.session_outline_lock.release()
            return real(*args, **kwargs)

        owners = [
            (outline_streams, "_outline_stamps"),
            (outline_streams, "_read_outline"),
            (self.outline, "_plan"),
            (self.outline, "_project_parent"),
            (self.outline, "_measure_facts"),
        ]
        with ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                )
            )
            for owner, name in owners:
                real = getattr(owner, name)
                stack.enter_context(
                    mock.patch.object(
                        owner,
                        name,
                        side_effect=lambda *args, real=real, **kwargs: outside_registry(
                            real, *args, **kwargs
                        ),
                    )
                )
            answer, _ = self.outline.for_session_with_plan(
                self.config, self.state, "claude", "root"
            )
        self.assertTrue(answer["coverage"]["complete"])

    def test_cooperative_row_or_plan_overrun_keeps_verified_progress(self) -> None:
        self._large(2)
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        for stage in ("source", "plan"):
            self.state = build_runtime_state(self.config, started=1)
            now = [100.0]
            target = self.source if stage == "source" else self.outline
            name = "_message" if stage == "source" else "_plan"
            real = getattr(target, name)

            def overrun(*args: Any, real: Any = real, now: list[float] = now, **kwargs: Any) -> Any:
                result = real(*args, **kwargs)
                now[0] += 0.3
                return result

            meter = test_session_source.SessionSourceTest()
            meter.source = self.source
            with (
                self.subTest(stage=stage),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(
                    self.outline.time, "monotonic", side_effect=lambda now=now: now[0]
                ),
                mock.patch.object(target, name, side_effect=overrun),
                meter._meter_source_reads() as reads,
            ):
                answer, _plan = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
                self.assertLessEqual(reads[0], self.config.session_outline_max_bytes)
                self.assertEqual("ok", answer["state"])
                self.assertTrue(answer["blocks"][0]["opening"])
                graph = next(iter(self.state.session_outlines.values()))
                self.assertGreater(graph.extras.checkpoint.frontier.end_offset, 0)
                self.assertEqual(1, graph.extras.checkpoint.next_stream)
                # The next poll gets the child, not an endless retry of the discarded parent.
                answer, _plan = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
                self.assertTrue(
                    any(block["counts"]["subagent_entries"] for block in answer["blocks"])
                )

    def test_default_budget_wordful_parent_and_children_eventually_complete(self) -> None:
        transcript = Transcript(self.root)
        for number in range(8):
            transcript.prompt(f"Owned wordful phase {number}. " + "padding " * 24000)
        transcript.save(self.path)
        for name in ("agent-ab12.jsonl", "workflows/owned/agent-ab12.jsonl"):
            child = Transcript(self.root)
            for number in range(2):
                child.bash(f"pytest tests/child_{number}.py", "1 passed " + "output " * 14000)
            for row in child.rows:
                row["isSidechain"] = True
            child.save(self.path.with_suffix("") / "subagents" / name)
        self.assertEqual(0.25, self.config.session_outline_max_seconds)
        self.assertEqual(2 * 1024 * 1024, self.config.session_outline_max_bytes)
        whole = self.source.read(
            self.config,
            str(self.path),
            "claude",
            "root",
            max_bytes=8 * 1024 * 1024,
            deadline=self.outline.time.monotonic() + 30,
        )
        self.assertTrue(whole.coverage.complete)
        expected = {entry.fact_id for entry in whole.entries}
        opening = whole.entries[0].fact_id
        meter = test_session_source.SessionSourceTest()
        meter.source = self.source
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            meter._meter_source_reads() as reads,
        ):
            for _poll in range(24):
                before = reads[0]
                answer, plan = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
                self.assertLessEqual(reads[0] - before, self.config.session_outline_max_bytes)
                self.assertEqual("ok", answer["state"])
                graph = next(iter(self.state.session_outlines.values()))
                self.assertIn(opening, graph.facts)
                if plan is not None:
                    self.assertFalse(plan["complete"])
                if answer["coverage"]["complete"]:
                    break
            self.assertTrue(
                answer["coverage"]["complete"], "wordful parent starved the remaining streams"
            )
            self.assertEqual(expected, set(graph.facts))
            before = reads[0]
            again, _ = self.outline.for_session_with_plan(self.config, self.state, "claude", "root")
            self.assertIs(answer, again)
            self.assertEqual(before, reads[0])

    def test_word_heavy_partial_page_defers_optional_plan(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Owned large words. " + "padding " * 20000)
        transcript.save(self.path)
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(
                self.outline.session_summary,
                "plan",
                side_effect=AssertionError(
                    "optional word-heavy partial estimate must not consume the poll"
                ),
            ),
        ):
            answer, plan = self.outline.for_session_with_plan(
                self.config, self.state, "claude", "root"
            )
        self.assertEqual("ok", answer["state"])
        self.assertFalse(answer["coverage"]["complete"])
        self.assertIsNone(plan)

    def test_final_validation_rejects_changed_inventory_or_source_after_overrun(self) -> None:  # noqa: C901 - one scenario per overrun kind
        self._large(2)
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        directory = self.path.with_suffix("") / "subagents"
        child.save(directory / "agent-ab12.jsonl")
        added = directory / "agent-added.jsonl"
        for finish, changed in (
            (3, "source"),
            (3, "inventory"),
            (3, "validation_time"),
            (4, "source"),
            (4, "inventory"),
            (4, "validation_time"),
        ):
            self.state = build_runtime_state(self.config, started=1)
            now = [100.0]
            calls = [0]
            real = outline_streams._outline_stamps

            def stamps(
                *args: Any,
                calls: list[int] = calls,
                finish: int = finish,
                changed: str = changed,
                now: list[float] = now,
                real: Any = real,
                **kwargs: Any,
            ) -> Any:
                calls[0] += 1
                if calls[0] == finish:
                    if changed == "inventory":
                        child.save(added)
                    elif changed == "source":
                        with self.path.open("a") as handle:
                            handle.write("\n")
                    else:
                        # The finishing allowance is finite, not a freshness-check bypass.
                        now[0] = kwargs["deadline"] + 0.001
                return real(*args, **kwargs)

            message = self.source._message

            def overrun(
                *args: Any, message: Any = message, now: list[float] = now, **kwargs: Any
            ) -> Any:
                result = message(*args, **kwargs)
                now[0] += 0.3
                return result

            with (
                self.subTest(finish=finish, changed=changed),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(
                    self.outline.time, "monotonic", side_effect=lambda now=now: now[0]
                ),
                mock.patch.object(outline_streams, "_outline_stamps", side_effect=stamps),
                mock.patch.object(self.source, "_message", side_effect=overrun),
            ):
                answer, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            if changed == "validation_time":
                self.assertEqual("time", answer["reason"])
                self.assertEqual([], answer["blocks"])
                # The read is kept as a checkpoint so the next poll resumes from it; only
                # its answer is withheld, because nothing confirmed the files did not move.
                # Call 3 is the source's own re-check, which cuts the read itself and leaves
                # nothing to keep; call 4 is the poll's, after a finished read.
                self.assertEqual(
                    [finish == 4],
                    [
                        graph.extras.checkpoint is not None
                        for graph in self.state.session_outlines.values()
                    ],
                )
            elif finish == 4:
                # The poll's own finish check saw the record move after a finished read: the
                # progress is kept and published unconfirmed instead of being thrown away.
                self.assertEqual("ok", answer["state"])
                self.assertFalse(answer["coverage"]["complete"])
                self.assertIn(
                    "unconfirmed", [gap["reason"] for gap in answer["coverage"]["unread"]]
                )
                self.assertEqual(1, len(self.state.session_outlines))
            else:
                self.assertEqual("stale", answer["state"])
                self.assertEqual({}, self.state.session_outlines)
            self.assertEqual(0, self.state.session_outline_active)
            if added.exists():
                added.unlink()

    def test_source_deadline_includes_time_spent_before_slot_admission(self) -> None:
        self._large(2)
        now = [100.0]
        deadlines = []
        real = outline_streams._read_outline

        stamps = outline_streams._outline_stamps

        def inventory(*args: Any, **kwargs: Any) -> Any:
            now[0] = 109.0
            return stamps(*args, **kwargs)

        def read(*args: Any, **kwargs: Any) -> Any:
            deadlines.append(kwargs["deadline"])
            return real(*args, **kwargs)

        config = dataclasses.replace(self.config, session_outline_max_seconds=10)
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.outline.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(outline_streams, "_outline_stamps", side_effect=inventory),
            mock.patch.object(outline_streams, "_read_outline", side_effect=read),
        ):
            self.outline.for_session_with_plan(config, self.state, "claude", "root")
        self.assertEqual([110.0], deadlines)

    def test_a_finish_recheck_that_runs_out_of_time_keeps_the_finished_read(self) -> None:
        self._large()
        config = dataclasses.replace(self.config, session_outline_max_bytes=6000)
        real = outline_streams._read_outline
        afters: list[Any] = []

        def spy(*args: Any, **kwargs: Any) -> Any:
            afters.append(kwargs.get("after"))
            return real(*args, **kwargs)

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(outline_streams, "_read_outline", side_effect=spy),
        ):
            real_finish = outline_streams._outline_finish_stamps

            def outline_recheck_times_out(*args: Any, **kwargs: Any) -> Any:
                # Only the poll's own re-check; the source's inner one has no `remaining`.
                if "remaining" in kwargs:
                    raise ValueError("time")
                return real_finish(*args, **kwargs)

            with mock.patch.object(
                outline_streams, "_outline_finish_stamps", side_effect=outline_recheck_times_out
            ):
                first, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
            self.assertEqual(("unavailable", "time"), (first["state"], first["reason"]))
            kept = next(iter(self.state.session_outlines.values())).extras.checkpoint
            self.assertTrue(kept.accepted, "the finished read was thrown away")
            second, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        self.assertEqual("ok", second["state"])
        self.assertEqual([None, kept], afters, "the next poll restarted instead of resuming")

    def test_a_kept_read_is_resumed_unconfirmed_once_the_record_has_grown(self) -> None:
        self._large()
        config = dataclasses.replace(self.config, session_outline_max_bytes=6000)
        real = outline_streams._read_outline
        afters: list[Any] = []

        def spy(*args: Any, **kwargs: Any) -> Any:
            afters.append(kwargs.get("after"))
            return real(*args, **kwargs)

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(outline_streams, "_read_outline", side_effect=spy),
        ):
            real_finish = outline_streams._outline_finish_stamps

            def outline_recheck_times_out(*args: Any, **kwargs: Any) -> Any:
                if "remaining" in kwargs:
                    raise ValueError("time")
                return real_finish(*args, **kwargs)

            with mock.patch.object(
                outline_streams, "_outline_finish_stamps", side_effect=outline_recheck_times_out
            ):
                self.outline.for_session_with_plan(config, self.state, "claude", "root")
            kept = next(iter(self.state.session_outlines.values())).extras.checkpoint
            self.assertTrue(kept.accepted)
            # The record grows between polls, so the kept read describes bytes that moved.
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(self.path.read_text(encoding="utf-8").splitlines(keepends=True)[-1])
            self.outline.for_session_with_plan(config, self.state, "claude", "root")
        resumed = afters[1]
        self.assertIsNotNone(resumed, "a read kept for an older record was thrown away")
        # It carries its progress to the new stamp, and rests on nothing confirmed until the
        # bytes it consumed are hashed again under that stamp.
        self.assertEqual(self.path.stat().st_size, resumed.stamp[2])
        self.assertEqual(kept.frontier.end_offset, resumed.frontier.end_offset)
        self.assertIsNone(resumed.confirmed)

    def test_the_finish_recheck_gets_the_polls_remaining_time_with_a_floor(self) -> None:
        self._large(2)
        budgets: list[float] = []
        real = outline_streams._outline_stamps
        now = [100.0]

        def spy(path: str, harness: str, *, deadline: float) -> Any:
            budgets.append(round(deadline - now[0], 3))
            return real(path, harness, deadline=deadline)

        config = dataclasses.replace(self.config, session_outline_max_seconds=10)
        for clock, expected in ((101.0, 9.0), (109.99, 0.1)):
            budgets.clear()
            state = build_runtime_state(self.config, started=1)

            def read_then_advance(*args: Any, _clock: float = clock, **kwargs: Any) -> Any:
                result = self.source_read(*args, **kwargs)
                now[0] = _clock
                return result

            self.source_read = outline_streams._read_outline
            with (
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(self.outline.time, "monotonic", side_effect=lambda: now[0]),
                mock.patch.object(self.source.time, "monotonic", side_effect=lambda: now[0]),
                mock.patch.object(outline_streams, "_outline_stamps", side_effect=spy),
                mock.patch.object(outline_streams, "_read_outline", side_effect=read_then_advance),
            ):
                now[0] = 100.0
                self.outline.for_session_with_plan(config, state, "claude", "root")
            self.assertEqual(expected, budgets[-1], clock)

    def test_the_poll_deadline_starts_after_the_transcript_is_found(self) -> None:
        self._large(2)
        now = [100.0]
        stamp_deadlines: list[float] = []
        real = outline_streams._outline_stamps

        def resolve(*_args: Any) -> str:
            now[0] = 109.0
            return str(self.path)

        def spy(path: str, harness: str, *, deadline: float) -> Any:
            stamp_deadlines.append(deadline)
            return real(path, harness, deadline=deadline)

        config = dataclasses.replace(self.config, session_outline_max_seconds=10)
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", side_effect=resolve),
            mock.patch.object(self.outline.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(outline_streams, "_outline_stamps", side_effect=spy),
        ):
            self.outline.for_session_with_plan(config, self.state, "claude", "root")
        self.assertEqual(119.0, stamp_deadlines[0])

    def test_blocked_parent_read_does_not_block_another_session(self) -> None:
        self._large(2)
        other = self.root / "other.jsonl"
        other.write_bytes(self.path.read_bytes())
        entered, release = threading.Event(), threading.Event()
        real = outline_streams._read_outline

        def blocked(*args: Any, **kwargs: Any) -> Any:
            result = real(*args, **kwargs)
            if args[3] == "root":
                entered.set()
                if not release.wait(HOLD_SEC):
                    raise AssertionError("owned read barrier timed out")
            return result

        with (
            mock.patch.object(
                transcript_lookup,
                "resolve_transcript",
                side_effect=lambda _c, _s, _h, sid: str(self.path if sid == "root" else other),
            ),
            mock.patch.object(outline_streams, "_read_outline", side_effect=blocked),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(
                self.outline.for_session_with_plan, self.config, self.state, "claude", "root"
            )
            try:
                self.assertTrue(entered.wait(WAIT_SEC))
                second = pool.submit(
                    self.outline.for_session_with_plan, self.config, self.state, "claude", "other"
                )
                try:
                    result = second.result(timeout=WAIT_SEC)
                except TimeoutError:
                    self.fail("session B waited behind session A source I/O")
                self.assertEqual("ok", result[0]["state"])
            finally:
                release.set()
                self.assertEqual("ok", first.result(timeout=WAIT_SEC)[0]["state"])

    def test_codex_polls_accumulate_person_only_in_order_with_one_byte_budget(self) -> None:
        rows = []
        for number in range(12):
            rows.extend(
                [
                    test_record_pages.RecordPagesTest.record(
                        number * 3,
                        harness="codex",
                        text=f"Owned person phase {number}. " + "PERSON_PRIVATE_SENTINEL " * 8,
                    ),
                    test_record_pages.RecordPagesTest.record(
                        number * 3 + 1,
                        harness="codex",
                        role="assistant",
                        text="ASSISTANT_PRIVATE_SENTINEL " * 8,
                    ),
                    {
                        "type": "response_item",
                        "timestamp": "2026-10-01T00:00:00Z",
                        "payload": {
                            "type": "function_call",
                            "name": "shell_command",
                            "call_id": f"call-{number}",
                            "arguments": '{"command":"TOOL_PRIVATE_SENTINEL pytest tests"}',
                        },
                    },
                ]
            )
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        config = dataclasses.replace(
            self.config,
            session_outline_max_bytes=2400,
            session_outline_head_bytes=700,
            session_outline_max_blocks=64,
        )
        whole = self.source.read(
            config, str(self.path), "codex", "root", max_bytes=self.path.stat().st_size + 1
        )
        expected = [entry.fact_id for entry in whole.entries]
        self.assertEqual(12, len(expected))
        meter = test_session_source.SessionSourceTest()
        meter.source = self.source
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            meter._meter_source_reads() as reads,
        ):
            for _poll in range(30):
                before = reads[0]
                result, plan = self.outline.for_session_with_plan(
                    config, self.state, "codex", "root"
                )
                self.assertIsNone(plan)
                self.assertLessEqual(reads[0] - before, 2400)
                ids = [block["prompt"]["fact_id"] for block in result["blocks"]]
                self.assertTrue({expected[0], expected[-1]} <= set(ids))
                if result["coverage"]["complete"]:
                    break
            self.assertTrue(
                result["coverage"]["complete"], "unchanged Codex polls never fill the middle"
            )
            self.assertEqual(expected, [block["prompt"]["fact_id"] for block in result["blocks"]])
            self.assertEqual("not_read", result["coverage"]["agent_replies"])
            self.assertEqual("not_admitted", result["coverage"]["checks_and_files"])
            self.assertEqual(
                ["codex_agent_words_not_admitted", "codex_checks_and_files_not_admitted"],
                result["coverage"]["notes"],
            )
            self.assertTrue(all(block["counts"]["checks"] == 0 for block in result["blocks"]))
            self.assertLessEqual(reads[0] - before, 2400)
            retained = next(iter(self.state.session_outlines.values()))
            self.assertIsNotNone(self.outline._measure_facts(retained, self.outline._FACT_LIMITS))
            self.assertNotIn("ASSISTANT_PRIVATE_SENTINEL", repr(retained))
            self.assertNotIn("TOOL_PRIVATE_SENTINEL", repr(retained))
            self.assertNotIn("PERSON_PRIVATE_SENTINEL " * 8, repr(retained))
            before = reads[0]
            again, plan = self.outline.for_session_with_plan(config, self.state, "codex", "root")
            self.assertIs(result, again)
            self.assertIsNone(plan)
            self.assertEqual(before, reads[0])

    def test_codex_cold_state_refusal_preserves_person_only_admission_flags(self) -> None:
        self.path.write_text(
            json.dumps(test_record_pages.RecordPagesTest.record(0, harness="codex")) + "\n"
        )
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(self.outline, "_FACT_LIMITS", self.outline._FactLimits(bytes=1)),
        ):
            answer, plan = self.outline.for_session_with_plan(
                self.config, self.state, "codex", "root"
            )
        self.assertEqual("outline_state_limit", answer["reason"])
        self.assertIsNone(plan)
        self.assertEqual("not_read", answer["coverage"]["agent_replies"])
        self.assertEqual("not_admitted", answer["coverage"]["checks_and_files"])
        self.assertEqual(
            ["codex_agent_words_not_admitted", "codex_checks_and_files_not_admitted"],
            answer["coverage"]["notes"],
        )

    def test_plan_shares_outline_read_cache_and_config_invalidation(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Read the synthetic record.")
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config,
            session_summary_max_seconds=601,
            session_summary_max_calls=3,
            session_summary_call_timeout=61,
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            with mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as read:
                outline, plan = self.outline.for_session_with_plan(
                    config, self.state, "claude", "root"
                )
                again, cached = self.outline.for_session_with_plan(
                    config, self.state, "claude", "root"
                )
                self.assertEqual(1, read.call_count)
                self.assertIs(outline, again)
                self.assertIs(plan, cached)
            assert plan is not None
            self.assertEqual(
                {"reason": None, "complete": True, "parts": 2, "windows": 1, "calls": 3},
                {key: plan[key] for key in ("reason", "complete", "parts", "windows", "calls")},
            )
            self.assertEqual(4, plan["minutes"])
            self.assertEqual(3, plan["largest_read"]["calls"])
            self.assertEqual(61, plan["largest_read"]["call_timeout"])
            changed = dataclasses.replace(config, session_summary_max_seconds=60)
            _, plan = self.outline.for_session_with_plan(changed, self.state, "claude", "root")
            self.assertEqual(1, plan["minutes"])
            self.assertIsNotNone(
                self.outline._measure_facts(self.state.session_outlines, self.outline._FACT_LIMITS)
            )

    def test_plan_off_a_partial_read_counts_the_whole_job_call_ceiling(self) -> None:
        transcript = Transcript(self.root)
        for n in range(20):
            transcript.prompt(f"Read synthetic record number {n} with some padding words.")
        transcript.save(self.path)
        config = dataclasses.replace(self.config, session_outline_max_bytes=600)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            outline, plan = self.outline.for_session_with_plan(config, self.state, "claude", "root")
        self.assertFalse(outline["coverage"]["complete"])
        assert plan is not None
        self.assertFalse(plan["complete"])
        self.assertEqual(config.session_summary_max_calls, plan["calls"])
        self.assertEqual(
            math.ceil(
                min(
                    config.session_summary_max_calls * config.session_summary_call_timeout,
                    config.session_summary_max_seconds,
                )
                / 60
            ),
            plan["minutes"],
        )

    def test_time_clipped_outline_is_not_cached(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Read the synthetic record.")
        transcript.save(self.path)
        config = dataclasses.replace(self.config, session_outline_max_seconds=-1.0)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            first = self.outline.for_session(config, self.state, "claude", "root")
            second = self.outline.for_session(config, self.state, "claude", "root")
        self.assertEqual("ok", first["state"])
        self.assertIn("time", [region["reason"] for region in first["coverage"]["unread"]])
        self.assertEqual({}, dict(self.state.session_outlines))
        self.assertIsNot(first, second)

    def test_unmatched_focus_keeps_the_outline_shape(self) -> None:
        built = self.outline.build(
            self.source.SourcePage("unavailable", "claude", "root"), self.config
        )
        result = self.outline.unmatched(self.config, "claude", "root")
        self.assertEqual(set(built), set(result))
        self.assertEqual(
            ("unavailable", "session_not_matched", "compass", "grouping", "claude"),
            (
                result["state"],
                result["reason"],
                result["made_by"],
                result["basis"],
                result["harness"],
            ),
        )

    def test_unsupported_does_not_resolve_or_stat(self) -> None:
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", side_effect=AssertionError("no disk")
        ):
            result = self.outline.for_session(self.config, self.state, "pi", "root")
        self.assertEqual(
            ("unsupported", "no_paged_record", []),
            (result["state"], result["reason"], result["blocks"]),
        )

    def test_repeated_native_rows_are_coalesced_on_cold_resumed_and_appended_polls(self) -> None:
        transcript = Transcript(self.root)
        for number in range(18):
            transcript.prompt(f"Owned duplicate phase {number}: " + "padding " * 70)
        transcript.rows.insert(5, dict(transcript.rows[4]))
        transcript.save(self.path)
        config = dataclasses.replace(
            self.config,
            session_outline_max_bytes=4000,
            session_outline_head_bytes=1000,
            session_outline_max_blocks=64,
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for expected in (18, 19):
                for _poll in range(30):
                    answer, _ = self.outline.for_session_with_plan(
                        config, self.state, "claude", "root"
                    )
                    ids = [block["prompt"]["fact_id"] for block in answer["blocks"]]
                    self.assertEqual(len(ids), len(set(ids)))
                    if answer["coverage"]["complete"]:
                        break
                self.assertTrue(answer["coverage"]["complete"])
                self.assertEqual(expected, len(ids))
                transcript.rows.append(dict(transcript.rows[4]))
                transcript.prompt("New phase after duplicate append.")
                transcript.save(self.path)

    def test_child_polls_replay_canonical_order_and_complete_all_streams(self) -> None:
        self._check_child_polls(self.root)

    def test_the_reader_can_finish_child_outlines_across_preview_splits(self) -> None:
        # The recorded cwd changes every line's length. At 16 bytes the forward page
        # ends between the last previewed call and its result. Seeing the same call
        # again must not require a spare dependency slot.
        for width in (16, 32, 49, 50, 51, 68):
            with self.subTest(width=width):
                self.state = build_runtime_state(self.config, started=1)
                self._check_child_polls(Path("x" * width))
        with mock.patch.object(outline_scan, "_OUTLINE_DEPENDENCY_LIMIT", 0):
            self.state = build_runtime_state(self.config, started=1)
            self._check_child_polls(Path("x" * 16))

    def _check_child_polls(self, cwd: Path) -> None:
        parent = Transcript(cwd)
        for number in range(10):
            parent.prompt(f"Parent phase {number}. " + "padding " * 60)
            parent.bash(f"pytest tests/parent_{number}.py", "1 passed")
        parent.save(self.path)
        child = Transcript(cwd)
        child.bash("pytest tests/child_first.py", "1 failed", is_error=True)
        call = child.call("Bash", {"command": "pytest tests/old.py"})
        for number in range(5):
            child.prompt(f"PRIVATE_CHILD_PADDING {number}. " + "private " * 100)
        child.hook_rewrite(call, hook_stdout("pytest tests/new.py"))
        for number in range(5):
            child.prompt(f"PRIVATE_CHILD_AFTER_REWRITE {number}. " + "private " * 100)
        child.result(call, "1 passed")
        child.bash("pytest tests/backward.py", "1 passed")
        child.rows[-2]["timestamp"] = child.rows[0]["timestamp"]
        sibling = Transcript(cwd)
        sibling.bash("pytest tests/sibling.py", "1 passed")
        for transcript, name in (
            (child, "agent-ab12.jsonl"),
            (sibling, "workflows/owned/agent-ab12.jsonl"),
        ):
            for row in transcript.rows:
                row["isSidechain"] = True
            transcript.save(self.path.with_suffix("") / "subagents" / name)
        config = dataclasses.replace(
            self.config,
            session_outline_max_bytes=2800,
            session_outline_head_bytes=900,
            session_outline_max_blocks=64,
        )
        whole = self.source.read(config, str(self.path), "claude", "root", max_bytes=100000)
        self.assertTrue(whole.coverage.complete)
        expected = self.outline.build(whole, config)
        self.assertEqual(14, sum(block["counts"]["checks"] for block in expected["blocks"]))
        meter = test_session_source.SessionSourceTest()
        meter.source = self.source
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(
                self.source, "source_stamps", side_effect=AssertionError("unbounded inventory")
            ),
            meter._meter_source_reads() as reads,
        ):
            streams: set[str] = set()
            for _poll in range(80):
                before = reads[0]
                result, plan = self.outline.for_session_with_plan(
                    config, self.state, "claude", "root"
                )
                self.assertLessEqual(reads[0] - before, 2800)
                streams.update(region["stream"] for region in result["coverage"]["unread"])
                if _poll == 0:
                    self.assertFalse(result["coverage"]["complete"])
                    self.assertTrue(
                        any(region["stream"] != "parent" for region in result["coverage"]["unread"])
                    )
                if result["coverage"]["complete"]:
                    break
            self.assertTrue(
                result["coverage"]["complete"],
                "bounded child polls never reached all-stream completion",
            )
            self.assertLessEqual(streams, {"parent", "agent-ab12", "workflows/owned/agent-ab12"})
            self.assertEqual(expected["blocks"], result["blocks"])
            self.assertIsNotNone(plan)
            self.assertFalse(plan["complete"])
            before = reads[0]
            again, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
            self.assertIs(result, again)
            self.assertEqual(before, reads[0])
            retained = next(iter(self.state.session_outlines.values()))
            self.assertIsNotNone(self.outline._measure_facts(retained, self.outline._FACT_LIMITS))
            self.assertNotIn("PRIVATE_CHILD_PADDING", repr(retained))
            self.assertNotIn("PRIVATE_CHILD_AFTER_REWRITE", repr(retained))

    def test_bounded_inventory_refusal_is_explicit_without_unbounded_fallback(self) -> None:
        self._large(1)
        child = Transcript(self.root)
        child.bash("pytest tests", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(self.path)),
            mock.patch.object(
                self.source,
                "source_stamps",
                side_effect=AssertionError("unbounded inventory must not run"),
            ),
            mock.patch.object(outline_scan, "_OUTLINE_STREAM_LIMIT", 1),
        ):
            result, plan = self.outline.for_session_with_plan(
                self.config, self.state, "claude", "root"
            )
        self.assertEqual(
            ("unavailable", "outline_stream_limit"), (result["state"], result["reason"])
        )
        self.assertIsNone(result["coverage"])
        self.assertIsNone(plan)
        self.assertEqual(0, self.state.session_outline_active)

    def test_a_reader_distinguishes_the_record_limit_at_finish_from_before_reading(self) -> None:
        self._large(1)
        finish = outline_streams._outline_finish_stamps
        for fail_at in (1, 2):
            calls = 0

            def too_many_helpers(*args: Any, fail_at: int = fail_at, **kwargs: Any) -> Any:
                nonlocal calls
                calls += 1
                if calls == fail_at:
                    raise ValueError("outline_stream_limit")
                return finish(*args, **kwargs)

            with (
                self.subTest(fail_at=fail_at),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(outline_streams, "_outline_finish_stamps", too_many_helpers),
            ):
                state = build_runtime_state(self.config, started=1)
                answer = self.outline.for_session(self.config, state, "claude", "root")
                self.assertEqual(
                    ("unavailable", "outline_finish_stream_limit"),
                    (answer["state"], answer["reason"]),
                )
                self.assertIsNone(answer["coverage"])

    def test_child_inventory_time_cut_keeps_frontier_retryable(self) -> None:
        self._large(1)
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            first, _ = self.outline.for_session_with_plan(self.config, self.state, "claude", "root")
            checkpoint = next(iter(self.state.session_outlines.values())).extras.checkpoint
            real = outline_streams._outline_stamps
            calls = [0]

            def cut_once(*args: Any, **kwargs: Any) -> Any:
                calls[0] += 1
                if calls[0] == 3:
                    raise ValueError("time")
                return real(*args, **kwargs)

            with mock.patch.object(outline_streams, "_outline_stamps", side_effect=cut_once):
                clipped, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertEqual(first["blocks"], clipped["blocks"])
            self.assertEqual("time", clipped["reason"])
            gaps = clipped["coverage"]["unread"]
            for _retry in range(2):
                calls[0] = 0
                with mock.patch.object(outline_streams, "_outline_stamps", side_effect=cut_once):
                    repeated, _ = self.outline.for_session_with_plan(
                        self.config, self.state, "claude", "root"
                    )
                self.assertEqual(gaps, repeated["coverage"]["unread"])
            self.assertIs(
                checkpoint, next(iter(self.state.session_outlines.values())).extras.checkpoint
            )
            for _poll in range(4):
                complete, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
                if complete["coverage"]["complete"]:
                    break
            self.assertTrue(
                complete["coverage"]["complete"], "one time cut permanently stopped child progress"
            )
            self.assertEqual(2, sum(block["counts"]["checks"] for block in complete["blocks"]))

    def test_unfinished_child_is_terminal_partial_without_unchanged_rereads(self) -> None:
        self._large(1)
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        path = self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl"
        child.save(path)
        path.write_bytes(path.read_bytes()[:-8])
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(4):
                answer, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertFalse(answer["coverage"]["complete"])
            self.assertIn(
                ("agent-ab12", "partial_line"),
                [(gap["stream"], gap["reason"]) for gap in answer["coverage"]["unread"]],
            )
            with mock.patch.object(
                outline_streams,
                "_read_outline",
                side_effect=AssertionError("partial EOF must be stat-only"),
            ):
                again, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertIs(answer, again)

    def test_child_inventory_deadline_before_or_after_read_is_not_an_http_error(self) -> None:
        self._large(1)
        for fail_at in (1, 4):
            self.state = build_runtime_state(self.config, started=1)
            calls = [0]
            real = outline_streams._outline_stamps

            def deadline(
                *args: Any,
                calls: list[int] = calls,
                fail_at: int = fail_at,
                real: Any = real,
                **kwargs: Any,
            ) -> Any:
                calls[0] += 1
                if calls[0] == fail_at:
                    raise ValueError("time")
                return real(*args, **kwargs)

            with (
                self.subTest(fail_at=fail_at),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(outline_streams, "_outline_stamps", side_effect=deadline),
            ):
                answer, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertEqual(("unavailable", "time"), (answer["state"], answer["reason"]))
            self.assertIsNone(answer["coverage"])
            # A cut before the read has nothing to keep; one after it keeps the finished read.
            self.assertEqual(fail_at == 4, bool(self.state.session_outlines))
            self.assertEqual(0, self.state.session_outline_active)

    def test_unreadable_child_does_not_stop_healthy_sibling_progress(self) -> None:
        self._large(1)
        directory = self.path.with_suffix("") / "subagents"
        (directory / "agent-dead.jsonl").mkdir(parents=True)
        child = Transcript(self.root)
        child.bash("pytest tests/healthy.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        child.save(directory / "agent-eeee.jsonl")
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(4):
                answer, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertFalse(answer["coverage"]["complete"])
            self.assertEqual(2, sum(block["counts"]["checks"] for block in answer["blocks"]))
            self.assertIn(
                ("agent-dead", "unreadable_subagent"),
                [(gap["stream"], gap["reason"]) for gap in answer["coverage"]["unread"]],
            )
            checkpoint = next(iter(self.state.session_outlines.values())).extras.checkpoint
            self.assertTrue(checkpoint.children[0][1].stopped)
            self.assertTrue(checkpoint.children[1][1].parent_complete)
            with mock.patch.object(
                outline_streams,
                "_read_outline",
                side_effect=AssertionError("settled gap must not spin"),
            ):
                again, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertIs(answer, again)

    def test_child_fix_in_hidden_group_reconciles_opening_failure(self) -> None:
        parent = Transcript(self.root)
        parent.prompt("Opening failed check.")
        parent.bash("pytest tests/shared.py", "1 failed", is_error=True)
        parent.prompt("Hidden delegated repair.")
        child = Transcript(self.root)
        child.seconds = parent.seconds
        child.bash("pytest tests/shared.py", "1 passed")
        parent.seconds += 20
        parent.prompt("Newest phase.")
        parent.save(self.path)
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        config = dataclasses.replace(self.config, session_outline_max_blocks=1)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(4):
                answer, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
                if answer["coverage"]["complete"]:
                    break
        self.assertTrue(answer["coverage"]["complete"])
        self.assertEqual(1, answer["more_blocks"])
        first = answer["blocks"][0]
        self.assertEqual(
            (1, 0, 0),
            (
                first["counts"]["checks_fixed"],
                first["counts"]["checks_failed"],
                first["counts"]["checks_unknown"],
            ),
        )

    def test_source_checkpoint_refusal_retains_prior_child_graph_and_is_sticky(self) -> None:
        self._large(1)
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            first, _ = self.outline.for_session_with_plan(self.config, self.state, "claude", "root")
            previous = next(iter(self.state.session_outlines.values())).extras.checkpoint
            with mock.patch.object(outline_scan, "_OUTLINE_CHECKPOINT_BYTES", 1):
                limited, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertEqual("outline_state_limit", limited["reason"])
            self.assertEqual(first["blocks"], limited["blocks"])
            self.assertIs(
                previous, next(iter(self.state.session_outlines.values())).extras.checkpoint
            )
            with mock.patch.object(
                outline_streams,
                "_read_outline",
                side_effect=AssertionError("source refusal must not repeat"),
            ):
                again, _ = self.outline.for_session_with_plan(
                    self.config, self.state, "claude", "root"
                )
            self.assertIs(limited, again)

    def test_child_work_is_not_the_opening_when_parent_opening_is_unread(self) -> None:
        parent = Transcript(self.root)
        parent.prompt("Unread opening. " + "padding " * 600)
        parent.save(self.path)
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        config = dataclasses.replace(
            self.config, session_outline_max_bytes=2000, session_outline_head_bytes=500
        )
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(10):
                answer, _ = self.outline.for_session_with_plan(config, self.state, "claude", "root")
                if answer["blocks"]:
                    break
        self.assertTrue(answer["blocks"])
        self.assertFalse(answer["coverage"]["complete"])
        self.assertFalse(any(block["opening"] for block in answer["blocks"]))

    def test_cache_rebuilds_for_child_only_append(self) -> None:
        parent = Transcript(self.root)
        parent.prompt("Delegate synthetic checks.")
        parent.save(self.path)
        child = Transcript(self.root)
        child.bash("pytest tests", "1 passed")
        path = self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl"
        for row in child.rows:
            row["isSidechain"] = True
        child.save(path)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(4):
                first = self.outline.for_session(self.config, self.state, "claude", "root")
                if first["coverage"]["complete"]:
                    break
            self.assertTrue(first["coverage"]["complete"])
            child.bash("pytest tests", "1 failed", is_error=True)
            for row in child.rows:
                row["isSidechain"] = True
            child.save(path)
            for _poll in range(4):
                later = self.outline.for_session(self.config, self.state, "claude", "root")
                if later["coverage"]["complete"]:
                    break
            self.assertTrue(later["coverage"]["complete"])
        self.assertIsNot(first, later)
        self.assertEqual(1, sum(block["counts"]["checks_failed"] for block in later["blocks"]))
        rewritten = Transcript(self.root)
        rewritten.bash("pytest tests", "1 passed")
        for row in rewritten.rows:
            row["isSidechain"] = True
        rewritten.save(path)
        with mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        ):
            for _poll in range(4):
                updated = self.outline.for_session(self.config, self.state, "claude", "root")
                if updated["coverage"]["complete"]:
                    break
        self.assertTrue(updated["coverage"]["complete"])
        self.assertIsNot(later, updated)
        self.assertEqual(0, sum(block["counts"]["checks_failed"] for block in updated["blocks"]))
        self.assertEqual(1, sum(block["counts"]["checks"] for block in updated["blocks"]))

    def check_handler(self, handler: Any) -> None:
        application = handler.server.application
        application.config = self.config
        application.state = self.state
        row = {"harness": "claude", "sid": "root", "project": "synthetic"}
        application.collect_json = lambda **_: (1, json.dumps({"sessions": [row]}).encode())
        for harness in ("claude", "codex", "pi"):
            row["harness"] = harness
            self.path.write_text(
                json.dumps(test_record_pages.RecordPagesTest.record(1, harness=harness)) + "\n"
            )
            with (
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(
                    model_runners, "prepare_claude_exec", side_effect=AssertionError("no model")
                ) as claude,
                mock.patch.object(
                    model_runners, "codex_exec", side_effect=AssertionError("no model")
                ) as codex,
            ):
                with mock.patch.object(
                    outline_streams, "_read_outline", wraps=outline_streams._read_outline
                ) as source_read:
                    result = self.request(
                        handler, f"/api/project-context?project=synthetic&session={harness}:root"
                    )
                self.assertEqual(0 if harness == "pi" else 1, source_read.call_count)
            self.assertEqual(0, claude.call_count + codex.call_count)
            summary = result["sources"]["summary"]
            if harness == "claude":
                plan = summary["plan"]
                # Two parts, two attempts each, at the default 180 s timeout; the 600 s job
                # ceiling caps the 720 s that would give.
                self.assertEqual(
                    {"complete": True, "parts": 2, "windows": 1, "calls": 4, "minutes": 10},
                    {
                        key: plan[key]
                        for key in ("complete", "parts", "windows", "calls", "minutes")
                    },
                )
                self.assertEqual(
                    self.config.session_summary_window_bytes,
                    plan["largest_read"]["window_bytes"],
                )
            else:
                self.assertIsNone(summary["plan"])
            outline = result["sources"]["outline"]
            self.assertEqual("unsupported" if harness == "pi" else "ok", outline["state"])
            if harness == "pi":
                self.assertEqual("no_paged_record", outline["reason"])
            else:
                self.assertEqual(1, len(outline["blocks"]))
                self.assertEqual(
                    "not_read" if harness == "codex" else "read",
                    outline["coverage"]["agent_replies"],
                )
            self.assertNotIn('"words":', json.dumps(outline))
        self.assertNotIn(
            "outline", self.request(handler, "/api/project-context?project=synthetic")["sources"]
        )

    def test_focused_http_plan_is_null_for_existing_or_unavailable_summary(self) -> None:
        handler: Any = object.__new__(http_api._RequestHandler)
        handler.server = mock.Mock(application=mock.Mock())
        application = handler.server.application
        application.config = self.config
        application.state = self.state
        application.clock.return_value = 1_790_000_000.0
        row = {"harness": "claude", "sid": "root", "project": "synthetic"}
        application.collect_json = lambda **_: (1, json.dumps({"sessions": [row]}).encode())
        handler._local_ok = lambda: True
        handler._send = mock.Mock()
        transcript = Transcript(self.root)
        transcript.prompt("Inspect")
        transcript.save(self.path)
        for state, exists in (("ok", True), ("unavailable", False)):
            with (
                self.subTest(state=state),
                mock.patch.object(
                    transcript_lookup, "resolve_transcript", return_value=str(self.path)
                ),
                mock.patch.object(
                    summary_store,
                    "for_session",
                    return_value={
                        "state": state,
                        "exists": exists,
                        "job": None,
                    },
                ),
            ):
                result = self.request(
                    handler, "/api/project-context?project=synthetic&session=claude:root"
                )
                self.assertIsNone(result["sources"]["summary"]["plan"])
        result = self.request(
            handler, "/api/project-context?project=synthetic&session=claude:missing"
        )
        self.assertIsNone(result["sources"]["summary"]["plan"])

    def request(self, handler: Any, path: str) -> Any:
        handler._project_context(urlparse(path))
        return json.loads(handler._send.call_args.args[0])

    def test_focused_http_handler_adds_outline_without_model_consent(self) -> None:
        handler: Any = object.__new__(http_api._RequestHandler)
        handler.server = mock.Mock(application=mock.Mock())
        handler.server.application.clock.return_value = 1_790_000_000.0
        handler._local_ok = lambda: True
        handler._send = mock.Mock()
        self.check_handler(handler)

    def test_focused_http_over_ephemeral_loopback(self) -> None:
        try:
            server = make_server()
        except PermissionError:
            self.skipTest("sandbox denies loopback socket binding")
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=poll_fast(server), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        handler = mock.Mock(server=server)

        def request(_handler: Any, path: str) -> Any:
            connection = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=WAIT_SEC
            )
            self.addCleanup(connection.close)
            connection.request("GET", path)
            response = connection.getresponse()
            self.assertEqual(200, response.status)
            return json.loads(response.read())

        with mock.patch.object(self, "request", side_effect=request):
            self.check_handler(handler)


class OutlineResumeTest(unittest.TestCase):
    """A growing record keeps its outline progress, and no answer rests on unconfirmed bytes.

    Compare completed answers with a fresh read of the final bytes, except when a check
    reuses a discarded Read id. A grown record that fits one refresh is read again from zero,
    so a test of resuming reads with an allowance its record exceeds.
    """

    def setUp(self) -> None:
        test_session_source.stop_the_clock(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "session.jsonl"
        self.config = build_runtime_config(
            environ={"HOME": str(self.root), "COMPASS_HOME": str(self.root / "state")},
            platform_name="linux",
            os_name="posix",
            launcher_path=self.root / "server.py",
        )
        self.small = dataclasses.replace(self.config, session_outline_max_bytes=4000)
        self.state = build_runtime_state(self.config, started=1)
        self.outline = importlib.import_module("compass_runtime.session_outline")
        self.source = importlib.import_module("compass_runtime.session_source")
        patcher = mock.patch.object(
            transcript_lookup, "resolve_transcript", return_value=str(self.path)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def large(self, prompts: int = 40) -> Transcript:
        transcript = Transcript(self.root)
        for n in range(prompts):
            transcript.prompt(f"Synthetic request number {n}: {'pad ' * 40}")
            transcript.bash(f"pytest tests/test_{n}.py", "1 passed")
        transcript.save(self.path)
        return transcript

    def append(self, transcript: Transcript, before: int) -> None:
        """Write the rows added since `before`, the way a live session grows its record."""
        with self.path.open("a", encoding="utf-8") as handle:
            for row in transcript.rows[before:]:
                handle.write(json.dumps(row) + "\n")

    def poll(self, config: Any = None, state: Any = None) -> dict[str, Any]:
        answer: dict[str, Any] = self.outline.for_session_with_plan(
            config or self.config, state or self.state, "claude", "root"
        )[0]
        return answer

    def observe(self, ended: bool) -> None:
        self.outline.observe_ends(
            self.small,
            self.state,
            [
                {"harness": "claude", "sid": "other", "ended_at": 99.0},
                {"harness": "claude", "sid": "root", "ended_at": 100.0 if ended else None},
            ],
        )

    def test_a_reader_only_wakes_the_worker_for_a_requested_partial_outline(self) -> None:
        self.large(12)
        with mock.patch.object(self.outline, "_start_worker") as start:
            self.assertFalse(self.poll(self.small)["coverage"]["complete"])
            start.assert_not_called()
        rows = mock.MagicMock()
        self.outline.observe_ends(self.small, self.state, rows)
        rows.__iter__.assert_not_called()
        self.focus(ended=False)
        unrelated = mock.MagicMock()
        unrelated.__getitem__.side_effect = {"harness": "claude", "sid": "other"}.__getitem__
        self.outline.observe_ends(self.small, self.state, [unrelated])
        unrelated.get.assert_not_called()
        self.assertIsNone(self.state.session_outline_worker)
        slot = next(iter(self.state.session_outline_slots.values()))
        self.assertEqual(1024, slot.focus.remaining)

    def test_a_reader_keeps_progress_if_the_worker_cannot_start_or_exits_early(self) -> None:
        self.large(12)
        self.assertFalse(self.focus(ended=False)["coverage"]["complete"])
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError):
            self.observe(True)
        self.assertIsNone(self.state.session_outline_worker)
        self.state.session_outline_worker = threading.current_thread()
        with (
            mock.patch.object(self.outline, "_pending", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            self.outline._finish(self.small, self.state)
        self.assertIsNone(self.state.session_outline_worker)
        self.observe(False)
        self.assertFalse(list(self.outline._pending(self.state)))
        # A normal exit must release ownership in the same lock scope as the empty scan.
        self.state.session_outline_worker = threading.current_thread()
        self.outline._run_turns(self.small, self.state)
        self.assertIsNone(self.state.session_outline_worker)
        self.observe(True)
        self.wait_for_outline()
        self.assertTrue(self.poll(self.small)["coverage"]["complete"])

    def test_a_reader_can_lose_the_cached_checkpoint_between_turns(self) -> None:
        self.large(12)
        self.assertFalse(self.focus(ended=False)["coverage"]["complete"])
        key, slot = next(iter(self.state.session_outline_slots.items()))
        graph = self.state.session_outlines[key]
        slot.focus.ended = True
        for replacement in (None, dataclasses.replace(graph, extras=None)):

            def evict(*_args: Any, value: Any = replacement, **_kwargs: Any) -> None:
                self.state.session_outlines[key] = value

            with mock.patch.object(self.outline, "for_session_with_plan", side_effect=evict):
                self.outline._take_turn(self.small, self.state, key, slot.focus)
            self.assertFalse(list(self.outline._pending(self.state)))
            self.state.session_outlines[key] = graph

    def test_a_reader_holding_the_page_lease_does_not_exhaust_stall_attempts(self) -> None:
        self.large(12)
        self.assertFalse(self.focus(ended=False)["coverage"]["complete"])
        key, slot = next(iter(self.state.session_outline_slots.items()))
        slot.focus.ended = True
        with slot.lock:
            for _ in range(3):
                self.outline._take_turn(self.small, self.state, key, slot.focus)
        self.observe(True)
        self.wait_for_outline()
        with mock.patch.object(
            outline_streams, "_read_outline", wraps=outline_streams._read_outline
        ) as reads:
            self.assertTrue(self.poll(self.small)["coverage"]["complete"])
            reads.assert_not_called()

    def test_a_reader_gets_the_latest_board_decision_during_lookup(self) -> None:
        self.large(16)
        self.focus(ended=False)
        for ended in (False, True):

            def resolve(*_args: Any, decision: bool = ended) -> str:
                self.observe(decision)
                return str(self.path)

            with mock.patch.object(transcript_lookup, "resolve_transcript", side_effect=resolve):
                self.assertFalse(self.focus(ended=not ended)["coverage"]["complete"])
            self.wait_for_outline(timeout=WAIT_SEC if ended else 5)
            with mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as reads:
                self.assertEqual(ended, self.poll(self.small)["coverage"]["complete"])
                self.assertEqual(int(not ended), reads.call_count)

    def test_a_reader_finishes_the_last_path_even_when_reopened_during_collection(self) -> None:
        self.large(16)
        self.focus(ended=False)
        other = self.path.with_name("other.jsonl")
        shutil.copyfile(self.path, other)
        with mock.patch.object(transcript_lookup, "resolve_transcript", return_value=str(other)):
            self.focus(ended=False)
        self.focus(ended=False)

        def rows() -> Any:
            self.assertFalse(self.focus(ended=False)["coverage"]["complete"])
            yield {"harness": "claude", "sid": "root", "ended_at": 90.0}

        self.outline.observe_ends(self.small, self.state, rows())
        self.wait_for_outline()
        with mock.patch.object(
            outline_streams, "_read_outline", wraps=outline_streams._read_outline
        ) as reads:
            self.assertTrue(self.poll(self.small)["coverage"]["complete"])
            reads.assert_not_called()

    def test_a_reader_gets_a_confirmed_outline_after_the_last_check_times_out(self) -> None:
        self.large(1)
        finish = outline_streams._outline_finish_stamps
        checks = 0

        def timeout_once(*args: Any, **kwargs: Any) -> Any:
            nonlocal checks
            if "remaining" in kwargs:
                checks += 1
                if checks == 1:
                    raise ValueError("time")
            return finish(*args, **kwargs)

        with mock.patch.object(outline_streams, "_outline_finish_stamps", side_effect=timeout_once):
            self.assertEqual("time", self.focus(ended=True)["reason"])
            self.wait_for_outline()
            self.assertEqual(2, checks)
        self.assertTrue(self.poll(self.small)["coverage"]["complete"])

    def test_a_reader_gets_the_late_records_after_a_final_read(self) -> None:
        transcript = self.large(10)
        original = self.outline._read_candidate
        appended = False

        def flush(*args: Any) -> Any:
            nonlocal appended
            result = original(*args)
            if not appended and result[0][0]["coverage"]["complete"]:
                appended = True
                before = len(transcript.rows)
                for i in range(12):
                    transcript.prompt(f"Late request {i} {'pad ' * 140}")
                self.append(transcript, before)
            return result

        with mock.patch.object(self.outline, "_read_candidate", side_effect=flush):
            self.focus(ended=True)
            self.wait_for_outline()
        self.assertTrue(appended)
        with mock.patch.object(
            outline_streams, "_read_outline", wraps=outline_streams._read_outline
        ) as reads:
            answer = self.poll(self.small)
            reads.assert_not_called()
        self.assertTrue(answer["coverage"]["complete"])
        self.assertEqual(self.oracle(self.small)["blocks"], answer["blocks"])

    def test_a_reader_can_close_the_page_before_the_session_ends(self) -> None:

        for prompts, helpers in ((8, 0), (10, 2), (16, 4)):
            with self.subTest(prompts=prompts, helpers=helpers):
                self.state = build_runtime_state(self.small, started=1)
                self.large(prompts)
                for index in range(helpers):
                    child = Transcript(self.root)
                    child.calls = index + prompts
                    child.write(str(self.root / f"helper_{index}.py"))
                    for record in child.rows:
                        record["isSidechain"] = True
                    child.save(self.path.with_suffix("") / "subagents" / f"agent-{index:04x}.jsonl")
                app = aggregate.Application(
                    self.small,
                    self.state,
                    (),
                    native_notifier=lambda _: "",
                    popup_notifier=lambda *_: None,
                    diagnostic_sink=lambda _: None,
                )
                row = {"harness": "claude", "sid": "root", "ended_at": 123.0}
                with mock.patch.object(app, "collect", return_value={"sessions": [row]}):
                    app.collect_json(show_all=False)
                    self.assertFalse(self.state.session_outlines)
                    first = self.focus(ended=False)
                    self.assertFalse(first["coverage"]["complete"])
                    self.assertIsNone(self.state.session_outline_worker)
                    app.snapshot.clear()
                    with mock.patch.object(
                        outline_streams, "_read_outline", wraps=outline_streams._read_outline
                    ) as reads:
                        app.collect_json(show_all=False)
                        self.wait_for_outline()
                        self.assertLessEqual(reads.call_count, 20)
                        reads.reset_mock()
                        answer = self.poll(self.small)
                        self.assertEqual(0, reads.call_count)
                    self.assertTrue(answer["coverage"]["complete"])
                    self.assertEqual(
                        helpers, sum(b["counts"]["subagent_entries"] for b in answer["blocks"])
                    )

    def focus(self, *, ended: bool, stop: threading.Event | None = None) -> dict[str, Any]:
        result: dict[str, Any] = self.outline.for_session_with_plan(
            self.small,
            self.state,
            "claude",
            "root",
            stopping=stop or threading.Event(),
            ended=ended,
        )[0]
        return result

    def wait_for_outline(self, timeout: float = WAIT_SEC) -> None:
        worker = self.state.session_outline_worker
        if worker:
            worker.join(timeout)
            if worker.is_alive():
                with self.state.session_outline_lock:
                    self.state.session_outline_slots.clear()
                worker.join(WAIT_SEC)
                self.fail("The outline worker did not stop")

    def test_a_reader_gets_one_worker_even_when_the_board_repeats_an_end(self) -> None:
        self.large(10)
        entered, release = threading.Event(), threading.Event()
        row = {"harness": "claude", "sid": "root", "ended_at": 100.0}

        def resolve(*_args: Any) -> str:
            if threading.current_thread() is not caller:
                entered.set()
                release.wait(HOLD_SEC)
            return str(self.path)

        caller = threading.current_thread()
        with mock.patch.object(transcript_lookup, "resolve_transcript", side_effect=resolve):
            self.focus(ended=True)
            try:
                self.assertTrue(entered.wait(WAIT_SEC))
                worker = self.state.session_outline_worker
                self.outline.observe_ends(self.small, self.state, [row])
                self.assertIs(worker, self.state.session_outline_worker)
            finally:
                release.set()
                self.wait_for_outline()
        self.assertTrue(self.focus(ended=True)["coverage"]["complete"])
        self.assertIsNone(self.state.session_outline_worker)

    def test_a_reader_gets_no_more_reads_if_the_end_is_withdrawn_during_lookup(self) -> None:
        self.large(12)
        row = {"harness": "claude", "sid": "root", "ended_at": None}

        def resume(*_args: Any) -> str:
            if threading.current_thread() is self.state.session_outline_worker:
                self.outline.observe_ends(self.small, self.state, [row])
            return str(self.path)

        with mock.patch.object(
            outline_streams, "_read_outline", wraps=outline_streams._read_outline
        ) as reads:
            with mock.patch.object(transcript_lookup, "resolve_transcript", side_effect=resume):
                self.focus(ended=True)
                self.wait_for_outline(timeout=5)
            self.assertEqual(1, reads.call_count)
        self.assertFalse(self.poll(self.small)["coverage"]["complete"])

        key, slot = next(iter(self.state.session_outline_slots.items()))
        focus = slot.focus
        with mock.patch.object(transcript_lookup, "resolve_transcript") as lookup:
            self.outline._take_turn(self.small, self.state, key, focus)
            focus.ended = True
            slot.focus = None
            self.outline._take_turn(self.small, self.state, key, focus)
            self.outline._take_turn(self.small, self.state, "evicted", focus)
            lookup.assert_not_called()

    def test_a_reader_never_gets_background_work_for_a_replacement_path(self) -> None:
        self.large(12)
        other = self.path.with_name("other.jsonl")
        shutil.copyfile(self.path, other)
        with mock.patch.object(
            transcript_lookup,
            "resolve_transcript",
            side_effect=[str(self.path), *([str(other)] * 4)],
        ):
            self.focus(ended=True)
            self.wait_for_outline()
        self.assertEqual(1, len(self.state.session_outlines))
        self.assertFalse(self.poll(self.small)["coverage"]["complete"])

        key, slot = next(iter(self.state.session_outline_slots.items()))
        prior = slot.focus
        self.focus(ended=False)
        current = slot.focus
        with mock.patch.object(
            outline_streams, "_read_outline", wraps=outline_streams._read_outline
        ) as reads:
            # A lookup started before the page reopened cannot claim its replacement.
            self.outline.for_session_with_plan(
                self.small, self.state, "claude", "root", expected=prior
            )
            current.ended = True
            self.outline.for_session_with_plan(
                self.config, self.state, "claude", "root", expected=current
            )
            reads.assert_not_called()
        self.assertTrue(self.poll()["coverage"]["complete"])
        self.assertIsNone(self.state.session_outline_slots[key].focus)

    def test_a_reader_can_resume_after_a_background_error(self) -> None:
        self.large(12)
        with (
            mock.patch.object(self.outline, "_FINISH_PASSES", 2),
            mock.patch.object(
                transcript_lookup,
                "resolve_transcript",
                side_effect=[str(self.path), OSError(), str(self.path)],
            ) as lookup,
        ):
            self.focus(ended=True)
            self.wait_for_outline()
            self.assertEqual(2, lookup.call_count)
        self.assertFalse(self.poll(self.small)["coverage"]["complete"])
        self.focus(ended=True)
        self.wait_for_outline()
        self.assertTrue(self.poll(self.small)["coverage"]["complete"])

    def test_a_reader_keeps_partial_coverage_when_the_server_stops(self) -> None:
        self.large(12)
        stop = threading.Event()
        caller = threading.current_thread()

        def resolve(*_args: Any) -> str:
            if threading.current_thread() is not caller:
                stop.set()
            return str(self.path)

        with (
            mock.patch.object(transcript_lookup, "resolve_transcript", side_effect=resolve),
            mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as reads,
        ):
            self.focus(ended=True, stop=stop)
            self.wait_for_outline(timeout=5)
            self.assertTrue(stop.is_set())
            self.assertEqual(1, reads.call_count)
        self.assertFalse(self.poll(self.small)["coverage"]["complete"])

        self.assertIsNone(self.state.session_outline_worker)
        self.assertEqual([], list(self.outline._pending(self.state)))
        stop.clear()

        def cancel(_delay: float) -> bool:
            stop.set()
            return True

        with (
            mock.patch.object(stop, "wait", side_effect=cancel),
            mock.patch.object(transcript_lookup, "resolve_transcript") as lookup,
        ):
            self.outline._finish(self.small, self.state)
            lookup.assert_not_called()

    def test_a_reader_keeps_partial_coverage_when_background_reads_stall(self) -> None:
        self.large(12)
        original = self.outline._read_candidate

        def stalled(config: Any, request: Any, cached: Any) -> Any:
            return (
                original(config, request, cached)
                if cached is None
                else (cached.extras.result, cached)
            )

        with mock.patch.object(self.outline, "_read_candidate", side_effect=stalled) as reads:
            self.focus(ended=True)
            self.wait_for_outline()
            self.assertEqual(4, reads.call_count)
        self.assertFalse(self.poll(self.small)["coverage"]["complete"])

        self.observe(False)
        attempts = 0

        def intermittent(config: Any, request: Any, cached: Any) -> Any:
            nonlocal attempts
            attempts += 1
            if attempts in {1, 2, 4, 5}:
                return cached.extras.result, cached
            return original(config, request, cached)

        with mock.patch.object(self.outline, "_read_candidate", side_effect=intermittent):
            self.observe(True)
            self.wait_for_outline()
        with mock.patch.object(
            outline_streams, "_read_outline", wraps=outline_streams._read_outline
        ) as reads:
            self.assertTrue(self.poll(self.small)["coverage"]["complete"])
            reads.assert_not_called()

    def test_a_reader_keeps_partial_coverage_at_the_background_budget(self) -> None:
        self.large(16)
        with (
            mock.patch.object(self.outline, "_FINISH_PASSES", 2),
            mock.patch.object(
                outline_streams, "_read_outline", wraps=outline_streams._read_outline
            ) as reads,
        ):
            self.focus(ended=True)
            self.wait_for_outline()
            self.assertEqual(3, reads.call_count)
            self.assertFalse(self.poll(self.small)["coverage"]["complete"])

            self.observe(True)
            self.wait_for_outline()
            self.assertEqual(4, reads.call_count)
            self.observe(False)
            self.observe(True)
            self.wait_for_outline()
            self.assertEqual(6, reads.call_count)

    def oracle(self, config: Any = None) -> dict[str, Any]:
        config = config or self.config
        whole = self.source.read(config, str(self.path), "claude", "root", max_bytes=10_000_000)
        self.assertTrue(whole.coverage.complete)
        built: dict[str, Any] = self.outline.build(whole, config)
        return built

    def settle(self, config: Any = None, polls: int = 60) -> dict[str, Any]:
        result = {}
        for _ in range(polls):
            result = self.poll(config)
            self.check(result, config)
            if result["coverage"]["complete"]:
                break
        self.assertTrue(result["coverage"]["complete"], "the outline never finished")
        return result

    def check(self, result: dict[str, Any], config: Any = None) -> None:
        """Incomplete, or equal to the oracle; never a whole outline with other facts."""
        if result["coverage"]["complete"]:
            expected = self.oracle(config)
            self.assertEqual(expected["blocks"], result["blocks"])
            self.assertEqual(expected["more_blocks"], result["more_blocks"])

    def reasons(self, result: dict[str, Any]) -> list[str]:
        return [gap["reason"] for gap in result["coverage"]["unread"]]

    def kept(self) -> Any:
        return next(iter(self.state.session_outlines.values())).extras.checkpoint

    def test_a_growing_outline_completes_over_refreshes_while_the_record_keeps_growing(
        self,
    ) -> None:
        transcript = self.large()
        results = []
        for n in range(40):
            result = self.poll(self.small)
            self.check(result, self.small)
            results.append(result["coverage"]["complete"])
            before = len(transcript.rows)
            transcript.prompt(f"Appended request {n}: {'pad ' * 40}")
            self.append(transcript, before)
        self.assertTrue(any(results), "a growing record never completed")
        self.assertTrue(all(results[results.index(True) :]), "it stopped being complete")

    def test_with_a_short_hash_allowance_a_growing_outline_completes_only_once_growth_stops(
        self,
    ) -> None:
        transcript = self.large()
        with mock.patch.object(outline_streams, "_OUTLINE_VERIFY_BYTES", 4000):
            for n in range(30):
                result = self.poll(self.small)
                self.check(result, self.small)
                self.assertFalse(result["coverage"]["complete"], n)
                before = len(transcript.rows)
                transcript.prompt(f"Appended request {n}: {'pad ' * 40}")
                self.append(transcript, before)
            self.settle(self.small)

    def test_an_append_between_refreshes_completes_with_the_oracle_facts(self) -> None:
        transcript = self.large(6)
        first = self.settle(self.small)
        before = len(transcript.rows)
        transcript.prompt("Another request.")
        transcript.bash("pytest tests/test_later.py", "1 failed", is_error=True)
        self.append(transcript, before)
        later = self.settle(self.small)
        self.assertIsNot(first, later)
        self.assertEqual(1, sum(b["counts"]["checks_failed"] for b in later["blocks"]))

    def test_a_prompt_rewritten_mid_record_then_more_appended_is_never_shown_old_and_whole(
        self,
    ) -> None:
        # The same-length rewrite leaves every line boundary where it was, so only the digest of
        # what was consumed can tell it from an append.
        for config, rewrite in itertools.product(
            (self.config, self.small),
            (b"REWRITTEN request number 3 and more:", b"request number 8:"),
        ):
            with self.subTest(budget=config.session_outline_max_bytes, rewrite=rewrite):
                self.state = build_runtime_state(self.config, started=1)
                transcript = self.large(10)
                self.settle(config)
                self.path.write_bytes(self.path.read_bytes().replace(b"request number 3:", rewrite))
                before = len(transcript.rows)
                transcript.prompt("A later request.")
                self.append(transcript, before)
                final = self.settle(config)
                titles = [b["prompt"]["title"] for b in final["blocks"] if b["prompt"]]
                self.assertEqual(2, sum("number 8" in t or "REWRITTEN" in t for t in titles))

    def test_a_prompt_rewritten_in_the_preview_window_is_not_kept_old(self) -> None:
        config = dataclasses.replace(self.config, session_outline_max_bytes=6000)
        transcript = self.large()
        first = self.poll(config)
        self.assertFalse(first["coverage"]["complete"])
        # The newest window was read in isolation; one of its prompts is rewritten in place
        # before the record grows, so what the preview kept is no longer the record's.
        data = self.path.read_bytes()
        self.path.write_bytes(
            data.replace(b"request number 38:", b"REWRITTEN request number 38 and more:")
        )
        before = len(transcript.rows)
        transcript.prompt("A later request.")
        self.append(transcript, before)
        final = self.settle(config)
        titles = [b["prompt"]["title"] for b in final["blocks"] if b["prompt"]]
        self.assertTrue(any("REWRITTEN" in title for title in titles), titles)

    def test_a_later_failed_result_for_a_call_that_passed_is_not_missed(self) -> None:
        for config in (self.config, self.small):
            with self.subTest(budget=config.session_outline_max_bytes):
                self.state = build_runtime_state(self.config, started=1)
                transcript = self.large(8)
                before = len(transcript.rows)
                call = transcript.bash("pytest tests/test_flip.py", "1 passed")
                self.append(transcript, before)
                self.settle(config)
                before = len(transcript.rows)
                transcript.prompt("A later request.")
                transcript.result(call, "Exit code 1\n1 failed", is_error=True)
                self.append(transcript, before)
                final = self.settle(config)
                self.assertEqual(1, sum(b["counts"]["checks_failed"] for b in final["blocks"]))

    def test_a_repeated_call_row_after_the_result_is_not_missed(self) -> None:
        for config in (self.config, self.small):
            with self.subTest(budget=config.session_outline_max_bytes):
                self.state = build_runtime_state(self.config, started=1)
                transcript = self.large(8)
                before = len(transcript.rows)
                call = transcript.bash("pytest tests/test_dup.py", "1 passed")
                self.append(transcript, before)
                self.settle(config)
                before = len(transcript.rows)
                transcript.prompt("A later request.")
                # Claude Code re-references a resolved call by appending its row again.
                repeated = dict(transcript.rows[-3])
                repeated["uuid"] = "repeated-row"
                transcript.rows.append(repeated)
                transcript.result(call, "Exit code 1\n1 failed", is_error=True)
                self.append(transcript, before)
                final = self.settle(config)
                self.assertEqual(1, sum(b["counts"]["checks_failed"] for b in final["blocks"]))

    def test_a_row_naming_a_resolved_call_makes_the_read_fresh_only_until_it_completes(
        self,
    ) -> None:
        transcript = self.large(8)
        before = len(transcript.rows)
        call = transcript.bash("pytest tests/test_flip.py", "1 passed")
        self.append(transcript, before)
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
        self.append(transcript, before)
        result = self.poll(self.small)
        self.check(result, self.small)
        self.assertTrue(self.kept().fresh_only or result["coverage"]["complete"])
        self.settle(self.small)
        self.assertFalse(self.kept().fresh_only)

    def poll_until_first_classification(self, config: Any) -> dict[str, Any]:
        now = [0.0]
        original = tool_tally._ToolReportTally.add

        def slow(tally: Any, *args: Any, **kwargs: Any) -> None:
            original(tally, *args, **kwargs)
            now[0] = 1_000.0

        with (
            mock.patch.object(self.source.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(self.outline.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(tool_tally._ToolReportTally, "add", slow),
        ):
            return self.poll(config)

    def test_a_refresh_that_gives_rows_back_at_the_deadline_does_not_restart_when_the_record_grows(
        self,
    ) -> None:
        transcript = self.large(40)
        # Room for several calls in one refresh, so the deadline cuts between them.
        roomy = dataclasses.replace(self.config, session_outline_max_bytes=12_000)
        cut = self.poll_until_first_classification(roomy)
        self.assertFalse(cut["coverage"]["complete"])
        reached = self.kept().frontier.end_offset
        self.assertGreater(reached, 0)
        before = len(transcript.rows)
        transcript.prompt("A request that arrived while the outline was catching up.")
        self.append(transcript, before)
        for _ in range(60):
            result = self.poll(roomy)
            self.check(result, roomy)
            self.assertFalse(self.kept().fresh_only)
            self.assertGreaterEqual(self.kept().frontier.end_offset, reached)
            reached = self.kept().frontier.end_offset
            if result["coverage"]["complete"]:
                break
        self.assertTrue(result["coverage"]["complete"], "the outline never finished")

    def slow_bookkeeping(self, step: float) -> ExitStack:
        """Every measurement of the stored outline takes `step` seconds on a clock the tests drive."""
        now = [100.0]
        real = self.outline._measure_facts

        def measure(value: object, limits: Any) -> Any:
            # The slot's identity is fixed-size; only the stored outline's measurements grow.
            if limits is not self.outline._SLOT_LIMITS:
                now[0] += step
            return real(value, limits)

        stack = ExitStack()
        stack.enter_context(mock.patch.object(self.outline.time, "monotonic", lambda: now[0]))
        stack.enter_context(mock.patch.object(self.source.time, "monotonic", lambda: now[0]))
        stack.enter_context(mock.patch.object(self.outline, "_measure_facts", measure))
        return stack

    def test_bookkeeping_that_outlasts_the_budget_still_leaves_each_refresh_time_to_read(
        self,
    ) -> None:
        self.large(30)
        reached = 0
        with self.slow_bookkeeping(self.config.session_outline_max_seconds * 2):
            for _ in range(80):
                result = self.poll(self.small)
                self.check(result, self.small)
                if result["coverage"]["complete"]:
                    break
                kept = next(iter(self.state.session_outlines.values()), None)
                end = kept.extras.checkpoint.frontier.end_offset if kept else 0
                self.assertGreater(end, reached, "a refresh read nothing")
                reached = end
        self.assertTrue(result["coverage"]["complete"], "the outline never finished")

    def test_an_outline_with_many_facts_and_helpers_completes_when_measuring_it_is_slow(
        self,
    ) -> None:
        self.large(30)
        for number in range(3):
            child = Transcript(self.root)
            for turn in range(12):
                child.bash(f"pytest tests/helper_{number}_{turn}.py", "1 passed")
            for row in child.rows:
                row["isSidechain"] = True
            child.save(self.path.with_suffix("") / "subagents" / f"agent-{number:04d}.jsonl")
        with self.slow_bookkeeping(self.config.session_outline_max_seconds / 2):
            result = self.settle(self.small, polls=200)
        self.assertEqual([], list(result["coverage"]["unread"]))

    def test_a_restart_is_logged_with_a_reason_and_none_of_the_session(self) -> None:
        transcript = self.large(8)
        before = len(transcript.rows)
        call = transcript.bash("pytest tests/test_secret_flip.py", "1 passed")
        self.append(transcript, before)
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
        self.append(transcript, before)
        with self.assertLogs("compass_runtime.session_outline", level="WARNING") as logs:
            self.poll(self.small)
        lines = [record.getMessage() for record in logs.records]
        self.assertTrue(any("restart: reason=outline_call_filter record=" in m for m in lines))
        self.assertFalse(any("secret_flip" in m or "pytest" in m for m in lines))

    LOG_LINE = re.compile(
        r"^Outline (restart|refused): reason=[a-z_]+ record=(main|helper) offset=\d+$"
    )

    def logged(self, logs: Any) -> list[str]:
        lines = [record.getMessage() for record in logs.records]
        for line in lines:
            self.assertRegex(line, self.LOG_LINE)
        return lines

    def test_a_restart_names_the_record_that_restarted_and_an_offset_inside_it(self) -> None:
        self.large(12)
        child = Transcript(self.root)
        for turn in range(12):
            child.prompt(f"helper turn {turn} {'pad ' * 30}")
            call = child.bash(f"pytest tests/helper_{turn}.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        helper = self.path.with_suffix("") / "subagents" / "agent-0000.jsonl"
        child.save(helper)
        self.settle(self.small, polls=200)
        before = len(child.rows)
        child.result(call, "Exit code 1\n1 failed", is_error=True)
        child.rows[-1]["isSidechain"] = True
        with helper.open("a", encoding="utf-8") as handle:
            for row in child.rows[before:]:
                handle.write(json.dumps(row) + "\n")
        with self.assertLogs("compass_runtime.session_outline", level="WARNING") as logs:
            self.poll(self.small)
        lines = self.logged(logs)
        self.assertEqual(1, len(lines), lines)
        self.assertIn("record=helper", lines[0])
        offset = int(lines[0].rsplit("offset=", 1)[1])
        self.assertLessEqual(offset, helper.stat().st_size)

    def test_a_stuck_outline_logs_once_when_it_turns_fresh_only_not_on_every_refresh(self) -> None:
        transcript = self.large(8)
        before = len(transcript.rows)
        call = transcript.bash("pytest tests/test_flip.py", "1 passed")
        self.append(transcript, before)
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
        self.append(transcript, before)
        now = [0.0]
        original = tool_tally._ToolReportTally.add

        def slow(tally: Any, *args: Any, **kwargs: Any) -> None:
            original(tally, *args, **kwargs)
            now[0] += 1_000.0

        stuck = 0
        with (
            self.assertLogs("compass_runtime.session_outline", level="WARNING") as logs,
            mock.patch.object(self.source.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(self.outline.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(tool_tally._ToolReportTally, "add", slow),
        ):
            for n in range(6):
                self.poll(self.small)
                stuck += self.kept().fresh_only
                before = len(transcript.rows)
                transcript.prompt(f"Appended request {n}.")
                self.append(transcript, before)
        self.assertGreaterEqual(stuck, 3, "the outline never stayed fresh-only")
        self.assertEqual(1, len(self.logged(logs)))

    def test_a_refusal_for_the_stored_outline_size_is_logged_with_its_reason(self) -> None:
        transcript = self.large()
        self.poll(self.small)
        # The stored outline already exceeds the allowance, so the check before reading refuses.
        limits = dataclasses.replace(self.outline._FACT_LIMITS, bytes=1)
        before = len(transcript.rows)
        for n in range(10):
            transcript.bash(f"pytest tests/test_more_{n}.py", "1 passed")
        self.append(transcript, before)
        with (
            mock.patch.object(self.outline, "_FACT_LIMITS", limits),
            self.assertLogs("compass_runtime.session_outline", level="WARNING") as logs,
        ):
            self.poll(self.small)
        lines = self.logged(logs)
        self.assertTrue(any("refused: reason=outline_state_limit record=main" in m for m in lines))

    def test_a_record_whose_earlier_bytes_changed_logs_the_refused_resume(self) -> None:
        self.large()
        self.poll(self.small)
        # A record that shrank cannot be resumed, and still exceeds one refresh's allowance.
        data = self.path.read_bytes()[: self.path.stat().st_size // 2]
        self.path.write_bytes(data[: data.rindex(b"\n") + 1])
        with self.assertLogs("compass_runtime.session_outline", level="WARNING") as logs:
            self.poll(self.small)
        lines = self.logged(logs)
        self.assertTrue(any("restart: reason=resume_refused record=main" in m for m in lines))

    def test_the_deadline_extension_is_only_the_bookkeeping_time_measured(self) -> None:
        self.large(30)
        now = [100.0]
        stops = []
        real = outline_streams._read_outline

        def read(*args: Any, **kwargs: Any) -> Any:
            stops.append(kwargs["deadline"] - now[0])
            return real(*args, **kwargs)

        with (
            mock.patch.object(self.outline.time, "monotonic", lambda: now[0]),
            mock.patch.object(self.source.time, "monotonic", lambda: now[0]),
            mock.patch.object(outline_streams, "_read_outline", read),
        ):
            self.poll(self.small)
        self.assertEqual(1, len(stops))
        self.assertAlmostEqual(self.small.session_outline_max_seconds, stops[0])

    def test_calls_issued_in_parallel_keep_the_frontier_moving_when_the_cut_falls_between(
        self,
    ) -> None:
        transcript = Transcript(self.root)
        for n in range(40):
            transcript.prompt(f"Synthetic request number {n}: {'pad ' * 40}")
            first = transcript.call("Bash", {"command": f"pytest tests/test_a{n}.py"})
            second = transcript.call("Bash", {"command": f"pytest tests/test_b{n}.py"})
            transcript.result(first, "1 passed", is_error=False)
            transcript.result(second, "1 passed", is_error=False)
        transcript.save(self.path)
        roomy = dataclasses.replace(self.config, session_outline_max_bytes=12_000)
        now = [0.0]
        original = tool_tally._ToolReportTally.add

        def slow(tally: Any, *args: Any, **kwargs: Any) -> None:
            original(tally, *args, **kwargs)
            now[0] += 1_000.0

        reached, fresh = [], []
        with (
            mock.patch.object(self.source.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(self.outline.time, "monotonic", side_effect=lambda: now[0]),
            mock.patch.object(tool_tally._ToolReportTally, "add", slow),
        ):
            for n in range(12):
                self.poll(roomy)
                reached.append(self.kept().frontier.end_offset)
                fresh.append(self.kept().fresh_only)
                before = len(transcript.rows)
                transcript.prompt(f"Appended request {n}.")
                self.append(transcript, before)
        self.assertFalse(any(fresh), "the growing read went fresh-only")
        self.assertEqual(sorted(set(reached)), reached[: len(set(reached))])
        self.assertGreater(reached[-1], reached[1], "the frontier stopped advancing")

    def test_a_rewrite_that_keeps_size_and_time_is_invisible_as_it_always_was(self) -> None:
        self.large(6)
        first = self.settle()
        stamp = self.path.stat()
        self.path.write_bytes(
            self.path.read_bytes().replace(b"request number 3", b"request number 9")
        )
        os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(self.source._stamp(stamp), self.source._stamp(self.path.stat()))
        self.assertIs(first, self.poll())

    def test_a_same_stamp_helper_rewrite_is_seen_once_the_main_record_grows(self) -> None:
        main = self.large(4)
        child = Transcript(self.root)
        child.bash("pytest tests/old.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        helper = self.path.with_suffix("") / "subagents" / "agent-0001.jsonl"
        child.save(helper)
        self.settle(self.small)
        stamp = helper.stat()
        helper.write_bytes(helper.read_bytes().replace(b"old.py", b"new.py"))
        os.utime(helper, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        before = len(main.rows)
        main.prompt("Continue.")
        self.append(main, before)
        final = self.settle(self.small)
        self.assertEqual(
            ["pytest tests/new.py"],
            [c["title"] for b in final["blocks"] for c in b["checks"] if "new" in c["title"]],
        )

    def test_growth_the_read_finds_is_withheld_and_growth_the_poll_finds_is_unconfirmed(
        self,
    ) -> None:
        transcript = self.large(6)
        self.settle(self.small)
        for where in ("confirm", "finish"):
            with self.subTest(where=where):
                before = len(transcript.rows)
                transcript.prompt(f"Another request, {where}.")
                self.append(transcript, before)
                real_confirm = outline_streams._outline_confirm
                real_finish = outline_streams._outline_finish_stamps

                def touch() -> None:
                    row = dict(transcript.rows[0])
                    row["uuid"] = f"interloper-{len(transcript.rows)}"
                    row["message"] = {
                        "role": "user",
                        "content": [{"type": "text", "text": f"Late {len(transcript.rows)}."}],
                    }
                    transcript.rows.append(row)
                    with self.path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(row) + "\n")

                def rewrites_after_confirming(*args: Any, **kwargs: Any) -> Any:
                    confirmed = real_confirm(*args, **kwargs)  # noqa: B023 - the patch is applied inside the same iteration
                    touch()
                    return confirmed

                def rewrites_before_the_last_check(*args: Any, **kwargs: Any) -> Any:
                    if "remaining" in kwargs:
                        touch()
                    return real_finish(*args, **kwargs)  # noqa: B023 - the patch is applied inside the same iteration

                patched = (
                    mock.patch.object(
                        outline_streams, "_outline_confirm", rewrites_after_confirming
                    )
                    if where == "confirm"
                    else mock.patch.object(
                        outline_streams, "_outline_finish_stamps", rewrites_before_the_last_check
                    )
                )
                with patched:
                    moved = self.poll(self.small)
                if where == "confirm":
                    # The read's own end check sees the growth: the update is withheld.
                    self.assertEqual("stale", moved["state"])
                else:
                    # Only the poll's later check sees it: published unconfirmed (rule 7).
                    self.assertEqual("ok", moved["state"])
                    self.assertFalse(moved["coverage"]["complete"])
                    self.assertIn("unconfirmed", self.reasons(moved))
                self.settle(self.small)

    def test_a_same_stamp_rewrite_between_confirming_and_using_is_today_s_answer(self) -> None:
        transcript = self.large(6)
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.prompt("Another request.")
        self.append(transcript, before)
        expected = self.oracle(self.small)
        real = outline_streams._outline_confirm

        def rewrites_in_place(*args: Any, **kwargs: Any) -> Any:
            confirmed = real(*args, **kwargs)
            stamp = self.path.stat()
            self.path.write_bytes(
                self.path.read_bytes().replace(b"request number 3", b"request number 9")
            )
            os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            return confirmed

        with mock.patch.object(outline_streams, "_outline_confirm", rewrites_in_place):
            seen = self.poll(self.small)
        # The stamp did not move, which is all today's reader can see too.
        self.assertTrue(seen["coverage"]["complete"])
        self.assertEqual(expected["blocks"], seen["blocks"])
        # The next growth hashes what the answer rested on and finds the rewrite.
        before = len(transcript.rows)
        transcript.prompt("One more request.")
        self.append(transcript, before)
        self.settle(self.small)

    def test_a_record_that_grows_by_a_few_bytes_each_poll_keeps_its_progress(self) -> None:
        self.large()
        for config in (self.config, self.small):
            with self.subTest(budget=config.session_outline_max_bytes):
                self.state = build_runtime_state(self.config, started=1)
                completed = []
                frontiers = []
                for n in range(30):
                    result = self.poll(config)
                    self.check(result, config)
                    completed.append(result["coverage"]["complete"])
                    frontiers.append(self.kept().frontier.end_offset)
                    with self.path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps({"type": "summary", "summary": f"s{n}"}) + "\n")
                self.assertEqual(sorted(frontiers), frontiers, "progress went backwards")
                self.assertTrue(any(completed), "progress stalled while the record grew")

    def test_a_helper_that_was_unreadable_and_recovers_completes_without_a_stamp_change(
        self,
    ) -> None:
        self.large(3)
        child = Transcript(self.root)
        child.write(str(self.root / "recovered.py"))
        for row in child.rows:
            row["isSidechain"] = True
        helper = self.path.with_suffix("") / "subagents" / "agent-aaaa.jsonl"
        child.save(helper)
        open_binary = self.source.runtime_io._open_binary

        def unreadable(name: str, **kwargs: Any) -> Any:
            if name == str(helper):
                raise PermissionError(name)
            return open_binary(name, **kwargs)

        with mock.patch.object(self.source.runtime_io, "_open_binary", unreadable):
            for _ in range(4):
                blocked = self.poll()
        self.assertFalse(blocked["coverage"]["complete"])
        self.assertIn("unreadable_subagent", self.reasons(blocked))
        stamp = helper.stat()
        recovered = self.settle()
        self.assertEqual(self.source._stamp(stamp), self.source._stamp(helper.stat()))
        self.assertEqual(1, sum(b["counts"]["subagent_entries"] for b in recovered["blocks"]))

    def test_verification_that_runs_out_of_time_keeps_its_progress_for_an_unchanged_stamp(
        self,
    ) -> None:
        transcript = self.large()
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.prompt("Another request.")
        self.append(transcript, before)
        real = outline_streams._outline_confirm_stream
        cuts = [3]

        def times_out(path: str, checkpoint: Any, budget: Any, left: list[int]) -> Any:
            ticks = [0]

            def clock() -> float:
                ticks[0] += 1
                return budget.deadline + 1 if ticks[0] > cuts[0] else 0.0

            with mock.patch.object(self.source.time, "monotonic", clock):
                return real(path, checkpoint, budget, left)

        offsets = []
        facts = []
        with (
            mock.patch.object(outline_streams, "_OUTLINE_VERIFY_CHUNK", 500),
            mock.patch.object(outline_streams, "_outline_confirm_stream", times_out),
        ):
            for _ in range(3):
                result = self.poll(self.small)
                self.assertFalse(result["coverage"]["complete"])
                self.assertIn("unconfirmed", self.reasons(result))
                verify = self.kept().verify
                offsets.append(verify.offset if verify else None)
                facts.append(len(next(iter(self.state.session_outlines.values())).facts))
        # Three chunks of 500 bytes before each cut, and the next poll carries on from there.
        self.assertEqual([1500, 3000, 4500], offsets)
        self.assertEqual(sorted(facts), facts, "forward facts were retired by a time cut")
        # A changed stamp starts the hashing over rather than crediting what was done.
        before = len(transcript.rows)
        transcript.prompt("Yet another request.")
        self.append(transcript, before)
        with (
            mock.patch.object(outline_streams, "_OUTLINE_VERIFY_CHUNK", 500),
            mock.patch.object(outline_streams, "_outline_confirm_stream", times_out),
        ):
            self.poll(self.small)
        self.assertEqual(offsets[0], self.kept().verify.offset)
        self.settle(self.small)

    def test_thousands_of_read_only_calls_do_not_refuse_the_outline(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("Read a great many files.")
        for n in range(5000):
            call = transcript.call("Read", {"file_path": f"/synthetic/file_{n}.txt"})
            transcript.result(call, "contents")
        transcript.save(self.path)
        # A small allowance keeps each refresh short: the clock is stopped here, so the poll's
        # deadline cannot cut a refresh that reads thousands of rows at once.
        config = dataclasses.replace(self.config, session_outline_max_bytes=96 * 1024)
        self.settle(config, polls=80)
        before = len(transcript.rows)
        transcript.prompt("Now run the checks.")
        transcript.bash("pytest tests", "1 passed")
        self.append(transcript, before)
        final = self.settle(config, polls=80)
        self.assertNotIn("outline_state_limit", self.reasons(final))
        size = len(json.dumps(outline_scan._outline_metadata(self.kept())).encode())
        self.assertLess(size, outline_scan._OUTLINE_CHECKPOINT_BYTES)

    def test_a_helper_added_to_a_session_is_read_from_zero_beside_the_kept_main_record(
        self,
    ) -> None:
        main = self.large(4)
        self.settle(self.small)
        kept = self.kept()
        child = Transcript(self.root)
        child.bash("pytest tests/child.py", "1 failed", is_error=True)
        for row in child.rows:
            row["isSidechain"] = True
        child.save(self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl")
        final = self.settle(self.small)
        self.assertEqual(1, sum(b["counts"]["subagent_entries"] for b in final["blocks"]))
        self.assertEqual(kept.frontier.end_offset, self.kept().frontier.end_offset)
        self.assertEqual(len(main.rows), len(self.path.read_bytes().splitlines()))

    def test_a_truncated_or_replaced_record_is_read_from_zero(self) -> None:
        self.large(8)
        self.settle()
        replacement = Transcript(self.root)
        replacement.prompt("A different, shorter record.")
        replacement.save(self.path)
        final = self.settle()
        self.assertEqual(
            ["A different, shorter record."], [b["prompt"]["title"] for b in final["blocks"]]
        )
        swapped = self.path.with_suffix(".swap")
        other = Transcript(self.root)
        other.prompt("Swapped in under the same name, and longer than before. " + "x" * 400)
        other.save(swapped)
        swapped.replace(self.path)
        final = self.settle()
        self.assertTrue(final["blocks"][0]["prompt"]["title"].startswith("Swapped in"))

    def test_the_outline_says_earlier_work_is_unconfirmed_while_it_is(self) -> None:
        transcript = self.large(6)
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.prompt("Another request.")
        self.append(transcript, before)
        with mock.patch.object(outline_streams, "_OUTLINE_VERIFY_BYTES", 0):
            result = self.poll(self.small)
        self.assertFalse(result["coverage"]["complete"])
        self.assertIn("unconfirmed", self.reasons(result))
        self.assertTrue(result["blocks"], "earlier work was hidden while it was unconfirmed")

    def planned(
        self, state: Any = None, config: Any = None
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Poll until the outline is whole, returning its answer and summary plan."""
        result: tuple[dict[str, Any], dict[str, Any] | None] = ({}, None)
        for _ in range(60):
            result = self.outline.for_session_with_plan(
                config or self.config, state or self.state, "claude", "root"
            )
            if result[0]["coverage"] and result[0]["coverage"]["complete"]:
                break
        self.assertTrue(result[0]["coverage"]["complete"], "the outline never finished")
        return result

    def test_a_grown_record_never_quotes_the_summary_plan_from_before_it_grew(self) -> None:
        # The record fits one refresh before it grows and not after, so the growth resumes.
        config = dataclasses.replace(self.config, session_outline_max_bytes=64 * 1024)
        transcript = self.large(20)
        _answer, first = self.planned(config=config)
        assert first is not None
        self.assertTrue(first["complete"])
        before = len(transcript.rows)
        for n in range(400):
            transcript.prompt(f"Growth request {n}: {'word ' * 60}")
        self.append(transcript, before)
        self.assertGreater(self.path.stat().st_size, config.session_outline_max_bytes)
        _answer, plan = self.planned(config=config)
        _answer, fresh = self.planned(build_runtime_state(self.config, started=1))
        assert fresh is not None
        self.assertTrue(fresh["complete"])
        self.assertNotEqual(first["parts"], fresh["parts"])
        # A plan off a partial read is never quoted; a whole one must be the grown record's.
        if plan is not None and plan["complete"]:
            self.assertEqual(fresh, plan)

    def test_a_grown_record_that_fits_one_refresh_is_reread_and_quotes_its_whole_plan(
        self,
    ) -> None:
        transcript = self.large(20)
        _answer, first = self.planned()
        before = len(transcript.rows)
        for n in range(400):
            transcript.prompt(f"Growth request {n}: {'word ' * 60}")
        self.append(transcript, before)
        self.assertLess(self.path.stat().st_size, self.config.session_outline_max_bytes)
        _answer, plan = self.planned()
        _answer, fresh = self.planned(build_runtime_state(self.config, started=1))
        assert first is not None and fresh is not None
        self.assertNotEqual(first["parts"], fresh["parts"])
        self.assertTrue(fresh["complete"])
        # The whole grown record fits one refresh, so it is read again from zero and its plan
        # is exact, as before a growing record kept its progress.
        self.assertEqual(fresh, plan)
        self.assertFalse(self.kept().fresh_only)

    def test_many_helpers_that_made_calls_do_not_refuse_the_outline(self) -> None:
        self.large(1)
        directory = self.path.with_suffix("") / "subagents"
        # 160 helpers filled the state limit when each kept its own call filters. A few show
        # that none keeps them; the nightly run has all 160.
        helpers = 160 if steps.NIGHTLY else 12
        for index in range(helpers):
            child = Transcript(self.root)
            child.bash(f"pytest tests/helper_{index}.py", "1 passed")
            for row in child.rows:
                row["isSidechain"] = True
            child.save(directory / f"agent-{index:04x}.jsonl")
        final = self.settle(polls=200)
        self.assertIsNone(final.get("reason"))
        self.assertEqual(helpers, sum(b["counts"]["subagent_entries"] for b in final["blocks"]))
        # The call filters are the outline's, held once on the main record.
        self.assertTrue(all(child.calls_since == 0 for _, child in self.kept().children))

    def test_the_reader_sees_the_last_helpers_failure_when_call_history_fills_the_outline(
        self,
    ) -> None:
        root = Path("/nonexistent/compass-review")
        parent = Transcript(root)
        parent.prompt("Check the project")
        call = parent.bash("pytest tests/A.py", "1 passed")
        parent.save(self.path)
        directory = self.path.with_suffix("") / "subagents"
        for index in range(6):
            child = Transcript(root)
            for _ in range(20):
                child.bash("echo hello", "hello")
            if index == 5:
                child.bash("pytest tests/B.py", "1 failed", is_error=True)
            for row in child.rows:
                row["isSidechain"] = True
            child.save(directory / f"agent-{index:04x}.jsonl")
        config = dataclasses.replace(self.config, session_outline_max_bytes=24_000)
        limits = dataclasses.replace(self.outline._FACT_LIMITS, bytes=512 * 1024)
        with mock.patch.object(self.outline, "_FACT_LIMITS", limits):
            final = self.settle(config, polls=7)
        self.assertEqual(2, sum(b["counts"]["checks"] for b in final["blocks"]))
        self.assertEqual(1, sum(b["counts"]["checks_failed"] for b in final["blocks"]))
        self.assertFalse(self.kept().resolved)
        before = len(parent.rows)
        parent.result(call, "Exit code 1\n1 failed", is_error=True)
        self.append(parent, before)
        self.assertFalse(self.poll(config)["coverage"]["complete"])
        self.assertTrue(self.kept().fresh_only)
        updated = self.settle(config)
        self.assertEqual(2, sum(b["counts"]["checks_failed"] for b in updated["blocks"]))

    def test_a_fresh_only_read_stays_fresh_only_across_a_second_growth(self) -> None:
        transcript = self.large()
        before = len(transcript.rows)
        call = transcript.bash("pytest tests/test_flip.py", "1 passed")
        self.append(transcript, before)
        self.settle(self.small, polls=200)
        before = len(transcript.rows)
        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
        self.append(transcript, before)
        self.check(self.poll(self.small), self.small)
        self.assertTrue(self.kept().fresh_only)
        restarted = self.kept().frontier.end_offset
        before = len(transcript.rows)
        transcript.prompt("Growth before the fresh read completes.")
        self.append(transcript, before)
        result = self.poll(self.small)
        self.check(result, self.small)
        self.assertFalse(result["coverage"]["complete"])
        # Read from zero again, not resumed past where the first fresh refresh stopped.
        self.assertTrue(self.kept().fresh_only)
        self.assertLessEqual(self.kept().frontier.end_offset, restarted)
        final = self.settle(self.small, polls=200)
        self.assertEqual(1, sum(b["counts"]["checks_failed"] for b in final["blocks"]))
        self.assertFalse(self.kept().fresh_only)

    def test_a_busy_poll_after_the_record_grew_does_not_return_the_earlier_answer(self) -> None:
        transcript = self.large(6)
        first = self.settle()
        slot = next(iter(self.state.session_outline_slots.values()))
        self.assertTrue(slot.lock.acquire(blocking=False))
        try:
            # Held, with the record unchanged: the earlier answer is still the answer.
            self.assertIs(first, self.poll())
            before = len(transcript.rows)
            transcript.prompt("Another request.")
            self.append(transcript, before)
            busy = self.poll()
        finally:
            slot.lock.release()
        self.assertIsNot(first, busy)
        self.assertEqual(("unavailable", "outline_busy"), (busy["state"], busy["reason"]))
        self.settle()

    def test_a_helper_that_was_read_then_turns_unreadable_is_reported_unreadable(self) -> None:
        main = self.large(4)
        child = Transcript(self.root)
        child.bash("pytest tests/helper.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        helper = self.path.with_suffix("") / "subagents" / "agent-0001.jsonl"
        child.save(helper)
        self.assertEqual(
            1, sum(b["counts"]["subagent_entries"] for b in self.settle(self.small)["blocks"])
        )
        open_binary = self.source.runtime_io._open_binary

        def unreadable(name: str, **kwargs: Any) -> Any:
            if name == str(helper):
                raise PermissionError(name)
            return open_binary(name, **kwargs)

        before = len(main.rows)
        main.prompt("Continue.")
        self.append(main, before)
        stamp = self.source._stamp(helper.stat())
        with mock.patch.object(self.source.runtime_io, "_open_binary", unreadable):
            for _ in range(6):
                result = self.poll(self.small)
                self.check(result, self.small)
        self.assertEqual(stamp, self.source._stamp(helper.stat()))
        self.assertIn("unreadable_subagent", self.reasons(result))
        self.assertNotIn("unconfirmed", self.reasons(result))
        self.assertEqual(0, sum(b["counts"]["subagent_entries"] for b in result["blocks"]))

    def test_a_stream_stopped_on_a_limit_is_not_left_waiting_to_be_checked_again(self) -> None:
        transcript = Transcript(self.root)
        transcript.prompt("first " * 200)
        transcript.prompt("second")
        transcript.save(self.path)
        boundary = len(self.path.read_bytes().splitlines(keepends=True)[0])
        deadline = self.source.time.monotonic() + 30
        _page, opened = outline_scan._read_outline_parent(
            self.config, str(self.path), "claude", "root", max_bytes=boundary, deadline=deadline
        )
        _page, stopped = outline_scan._read_outline_parent(
            self.config,
            str(self.path),
            "claude",
            "root",
            after=opened,
            max_bytes=boundary,
            deadline=deadline,
        )
        self.assertTrue(stopped.stopped)
        stamp = self.source._stamp(self.path.stat())
        helper = self.path.with_suffix("") / "subagents" / "agent-0001.jsonl"
        helper.parent.mkdir(parents=True)
        helper.write_text("")
        inventory = ((str(self.path), stamp), (str(helper), self.source._stamp(helper.stat())))
        root = dataclasses.replace(stopped, inventory=inventory[:1])
        resumed, _drops = outline_streams.resume_outline(
            root, inventory, "claude", "root", str(self.path)
        )
        budget = self.source._Budget(10_000, deadline, deadline)
        confirmed = outline_streams._outline_confirm(str(self.path), resumed, budget)
        reasons = [region.reason for region in outline_streams._outline_unread(confirmed, "bytes")]
        self.assertIn("outline_boundary_limit", reasons)
        self.assertNotIn("unconfirmed", reasons)

    def test_record_counts_say_what_was_read_while_it_is_checked_again(self) -> None:
        transcript = self.large(4)
        directory = self.path.with_suffix("") / "subagents"
        for index in range(3):
            child = Transcript(self.root)
            child.bash(f"pytest tests/helper_{index}.py", "1 passed")
            for row in child.rows:
                row["isSidechain"] = True
            child.save(directory / f"agent-{index:04x}.jsonl")
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.prompt("Another request.")
        self.append(transcript, before)
        with mock.patch.object(outline_streams, "_OUTLINE_VERIFY_BYTES", 0):
            result = self.poll(self.small)
        self.assertEqual(["unconfirmed"], sorted(set(self.reasons(result))))
        self.assertEqual(
            {"main_complete": True, "helpers_complete": 3, "helpers_total": 3},
            result["coverage"]["records"],
        )

    def check_reused_call(self, sequence: str) -> None:
        # Keep row lengths stable so the same id straddles the opening and newest windows.
        transcript = Transcript(Path("/nonexistent/compass-review"))
        transcript.prompt("First request")
        first, *actions = sequence.split()
        call = (
            transcript.call("Write", {"file_path": "a.py", "content": "hello"})
            if first == "write"
            else transcript.call("Bash", {"command": "pytest tests/A.py"})
        )
        results = {
            "created": ("File created successfully at: a.py", {}),
            "pass": ("1 passed", {"is_error": False}),
            "deny": ("Permission denied by reader.", {"is_error": True}),
            "fail": ("Exit code 1\n1 failed", {"is_error": True}),
        }
        for index, action in enumerate(actions, 1):
            if action == "gap":
                for n in range(6):
                    transcript.prompt(f"next {index}.{n} " + "pad " * 36)
            elif action == "prompt":
                transcript.prompt(f"next {index} " + "pad " * 36)
            elif action in {"A", "B", "echo"}:
                transcript.calls = 0
                command = "echo nothing" if action == "echo" else f"pytest tests/{action}.py"
                self.assertEqual(call, transcript.call("Bash", {"command": command}))
            elif action == "duplicate":
                transcript.rows.append(dict(transcript.rows[1], uuid=f"repeat{index}"))
            elif action == "also-B":
                content = transcript.rows[-1]["message"]["content"]
                content.append(dict(content[0], input={"command": "pytest tests/B.py"}))
            elif action == "rewrite":
                transcript.hook_rewrite(call, hook_stdout("pytest tests/H.py"))
            else:
                output, flags = results[action]
                transcript.result(call, output, **flags)
        transcript.save(self.path)
        for allowance in (3000, 4000, 6000):
            with self.subTest(sequence=sequence, allowance=allowance):
                self.state = build_runtime_state(self.config, started=1)
                self.settle(dataclasses.replace(self.config, session_outline_max_bytes=allowance))

    def test_the_reader_never_sees_a_denied_check_pass_when_echo_reuses_its_id(self) -> None:
        self.check_reused_call("A deny gap echo gap pass prompt")

    def test_the_reader_sees_updates_between_the_opening_and_the_preview(self) -> None:
        self.check_reused_call("A pass gap fail gap duplicate")
        self.check_reused_call("A pass gap rewrite gap duplicate")
        self.check_reused_call("A pass gap B gap rewrite")

    def test_the_reader_sees_one_check_from_the_last_input_rewrite_and_result(self) -> None:
        self.check_reused_call("A B gap pass")
        self.check_reused_call("A rewrite gap pass gap duplicate")
        self.check_reused_call("A pass gap B pass gap")
        self.check_reused_call("A pass fail gap duplicate")
        self.check_reused_call("A pass gap A also-B gap")

    def test_the_reader_sees_no_file_after_a_late_write_failure(self) -> None:
        self.check_reused_call("write created gap fail")

    def test_the_reader_sees_a_check_under_the_later_request_when_it_reuses_a_paged_read_id(
        self,
    ) -> None:
        transcript = Transcript(Path("/nonexistent/compass-review"))
        transcript.prompt("First request")
        call = transcript.call("Read", {"file_path": "a.py"})
        transcript.result(call, "contents", is_error=False)
        for n in range(16):
            transcript.prompt(f"next {n} " + "pad " * 36)
        transcript.calls = 0
        self.assertEqual(call, transcript.call("Bash", {"command": "pytest tests/A.py"}))
        transcript.result(call, "1 passed", is_error=False)
        for n in range(10):
            transcript.prompt(f"after {n} " + "pad " * 36)
        transcript.save(self.path)

        def requests(answer: dict[str, Any]) -> list[str]:
            return [b["prompt"]["title"] for b in answer["blocks"] for _ in b["checks"]]

        self.assertEqual(["First request"], requests(self.oracle()))
        for _ in range(60):
            paged = self.poll(self.small)
            if paged["coverage"]["complete"]:
                break
        self.assertTrue(paged["coverage"]["complete"])
        (request,) = requests(paged)
        self.assertTrue(request.startswith("next 15 "), request)

    def test_the_reader_sees_a_repeated_check_under_its_first_request(self) -> None:
        transcript = self.large(8)
        transcript.rows.append(dict(transcript.rows[1], uuid="repeated"))
        transcript.save(self.path)
        self.settle(self.small)

    def test_the_reader_never_sees_a_repeated_check_from_a_compass_turn(self) -> None:
        transcript = self.large(8)
        transcript.rows.append(dict(transcript.rows[1], uuid="repeated"))
        transcript.save(self.path)
        with mock.patch.object(self.source.compass_turns, "spans", return_value=((0, None),)):
            self.settle(self.small)

    def test_the_reader_sees_the_last_call_input_with_the_last_result(self) -> None:
        transcript = self.large(8)
        first = transcript.rows[1]
        transcript.rows.append(dict(first, uuid="repeated"))
        last = json.loads(json.dumps(first))
        last["uuid"] = "last"
        block = last["message"]["content"][0]
        block["input"]["command"] = "pytest tests/changed.py"
        transcript.rows.append(last)
        for n in range(8):
            transcript.prompt(f"Before result {n}: " + "padding " * 50)
        transcript.result(block["id"], "Exit code 1\n1 failed", is_error=True)
        transcript.save(self.path)
        for allowance in (3000, 4000, 6000):
            with self.subTest(allowance=allowance):
                self.settle(dataclasses.replace(self.config, session_outline_max_bytes=allowance))

    def test_the_reader_sees_the_last_result_even_many_requests_later(self) -> None:
        transcript = self.large(8)
        call = transcript.rows[1]["message"]["content"][0]["id"]
        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
        transcript.save(self.path)
        self.settle(self.small)

    def test_the_reader_sees_only_the_rewritten_check_with_its_earlier_result(self) -> None:
        transcript = self.large(8)
        call = transcript.rows[1]["message"]["content"][0]["id"]
        transcript.hook_rewrite(call, hook_stdout("pytest tests/new.py"))
        transcript.save(self.path)
        self.settle(self.small)

    def test_the_reader_sees_the_same_checks_across_every_repeated_call_boundary(self) -> None:
        for seed in range(steps.sample(50, 1)):
            for allowance in (3000, 4000, 6000):
                with self.subTest(seed=seed, allowance=allowance):
                    rng = random.Random(seed)
                    config = dataclasses.replace(self.config, session_outline_max_bytes=allowance)
                    transcript = Transcript(Path("/nonexistent/compass-review"))
                    transcript.prompt("First request")
                    call = transcript.bash("pytest tests/A.py", "1 passed")
                    for n in range(15):
                        transcript.prompt(f"Next {n} " + "pad " * rng.randrange(30, 90))
                    transcript.save(self.path)
                    self.state = build_runtime_state(config, started=1)
                    if seed % 10 == 0:
                        self.settle(config)
                        before = len(transcript.rows)
                        transcript.bash("pytest tests/other.py", "1 passed")
                        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
                        transcript.rows.append(dict(transcript.rows[1], uuid="after-result"))
                        self.append(transcript, before)
                        cut = self.poll_until_first_classification(config)
                        self.assertIn("time", self.reasons(cut))
                        final = self.settle(config)
                        self.assertEqual(1, final["blocks"][0]["counts"]["checks_failed"])
                    for n in range(5):
                        self.check(self.poll(config), config)
                        before = len(transcript.rows)
                        transcript.rows.append(dict(transcript.rows[1], uuid=f"repeat{n}"))
                        if rng.randrange(3) == 0:
                            transcript.hook_rewrite(call, hook_stdout("pytest tests/B.py"))
                        if rng.randrange(2):
                            failed = rng.choice((True, False))
                            transcript.result(
                                call,
                                "Exit code 1\n1 failed" if failed else "1 passed",
                                is_error=failed,
                            )
                        self.append(transcript, before)
                    self.settle(config)
                    self.state = build_runtime_state(config, started=1)
                    self.settle(config)

    def test_the_reader_keeps_the_first_check_in_place_as_equivalent_rows_arrive(self) -> None:
        transcript = self.large(10)
        first = transcript.rows[1]
        call = first["message"]["content"][0]["id"]
        self.settle(self.small)
        for action in ("repeat", "result", "rewrite", "both"):
            before = len(transcript.rows)
            transcript.prompt(f"Next request {action}")
            if action in {"repeat", "both"}:
                transcript.rows.append(dict(first, uuid=action))
            if action in {"result", "both"}:
                transcript.result(call, "2 passed", is_error=False)
            if action == "rewrite":
                transcript.hook_rewrite(call, hook_stdout("pytest tests/test_0.py"))
            self.append(transcript, before)
            answer = self.poll(self.small)
            self.assertTrue(answer["coverage"]["complete"], action)
            self.check(answer, self.small)

    def test_the_reader_gets_a_fresh_outline_when_a_repeat_changes_the_check(self) -> None:
        for change in (
            "command",
            "time",
            "rewrite",
            "missing",
            "no evidence",
            "background",
            "cwd",
            "name",
        ):
            with self.subTest(change=change):
                self.state = build_runtime_state(self.config, started=1)
                transcript = self.large(10)
                first = transcript.rows[1]
                call = first["message"]["content"][0]["id"]
                with mock.patch.object(
                    outline_scan,
                    "_OUTLINE_RESOLVED_LIMIT",
                    1 if change == "missing" else outline_scan._OUTLINE_RESOLVED_LIMIT,
                ):
                    initial = self.settle(self.small)
                if change == "no evidence":
                    key, graph = next(iter(self.state.session_outlines.items()))
                    checkpoint = self.kept()
                    resolved = tuple(
                        dataclasses.replace(item, evidence=None) if item.call_id == call else item
                        for item in checkpoint.resolved
                    )
                    self.assertNotEqual(checkpoint.resolved, resolved)
                    progress = dataclasses.replace(
                        graph.extras, checkpoint=dataclasses.replace(checkpoint, resolved=resolved)
                    )
                    self.state.session_outlines[key] = dataclasses.replace(graph, extras=progress)
                before = len(transcript.rows)
                row = json.loads(json.dumps(first))
                row["uuid"] = "again"
                tool = row["message"]["content"][0]
                if change == "command":
                    tool["input"]["command"] = "pytest tests/new.py"
                elif change == "background":
                    tool["input"]["run_in_background"] = True
                elif change == "cwd":
                    row["cwd"] = str(self.root / "elsewhere")
                elif change == "name":
                    tool["name"] = "Read"
                elif change == "time":
                    row["timestamp"] = transcript.rows[-1]["timestamp"]
                if change == "rewrite":
                    transcript.hook_rewrite(call, hook_stdout("pytest tests/new.py"))
                else:
                    transcript.rows.append(row)
                self.append(transcript, before)
                answer = self.poll(self.small)
                self.assertFalse(answer["coverage"]["complete"])
                self.assertTrue(self.kept().fresh_only)
                final = self.settle(self.small)
                if change in {"background", "name"}:
                    self.assertEqual(1, initial["blocks"][0]["counts"]["checks"])
                    self.assertEqual(0, final["blocks"][0]["counts"]["checks"])

    def test_the_reader_sees_the_new_file_when_a_write_repeats_with_different_input(self) -> None:
        root = Path("/nonexistent/compass-review")
        for change in ("cwd", "name", "file_path"):
            with self.subTest(change=change):
                self.state = build_runtime_state(self.config, started=1)
                transcript = Transcript(root)
                transcript.prompt("Update the file")
                transcript.write("a.py")
                transcript.rows[1]["cwd"] = str(root / "sub1")
                for n in range(12):
                    transcript.prompt(f"Later request {n} " + "pad " * 40)
                transcript.save(self.path)
                initial = self.settle(self.small)
                before = len(transcript.rows)
                row = json.loads(json.dumps(transcript.rows[1]))
                row["uuid"] = "again"
                tool = row["message"]["content"][0]
                if change == "cwd":
                    row["cwd"] = str(root / "sub2")
                elif change == "name":
                    tool["name"] = "Read"
                else:
                    tool["input"]["file_path"] = "b.py"
                transcript.rows.append(row)
                self.append(transcript, before)
                self.assertFalse(self.poll(self.small)["coverage"]["complete"])
                self.assertTrue(self.kept().fresh_only)
                final = self.settle(self.small)
                self.assertNotEqual(initial["blocks"][0], final["blocks"][0])
                self.assertEqual(
                    0 if change == "name" else 1, final["blocks"][0]["counts"]["files"]
                )

    def test_the_reader_sees_a_pending_check_fail_when_its_result_arrives(self) -> None:
        transcript = self.large(8)
        before = len(transcript.rows)
        call = transcript.call("Bash", {"command": "pytest tests/pending.py"})
        self.append(transcript, before)
        self.settle(self.small)
        (pending,) = self.kept().calls
        self.assertEqual(call, pending.call_id)
        self.assertIsNone(pending.evidence)
        before = len(transcript.rows)
        transcript.result(call, "Exit code 1\n1 failed", is_error=True)
        self.append(transcript, before)
        final = self.settle(self.small)
        self.assertEqual(1, sum(b["counts"]["checks_failed"] for b in final["blocks"]))

    def test_the_reader_keeps_the_rewritten_check_when_the_typed_call_returns(self) -> None:
        transcript = Transcript(Path("/nonexistent/compass-review"))
        transcript.prompt("Check the change")
        call = transcript.call("Bash", {"command": "echo original"})
        transcript.hook_rewrite(call, hook_stdout("pytest tests/A.py"))
        transcript.result(call, "1 passed", is_error=False)
        for n in range(12):
            transcript.prompt(f"Later request {n} " + "pad " * 40)
        transcript.save(self.path)
        self.settle(self.small)
        before = len(transcript.rows)
        transcript.rows.append(dict(transcript.rows[1], uuid="repeat"))
        transcript.result(call, "2 passed", is_error=False)
        self.append(transcript, before)
        answer = self.poll(self.small)
        self.assertTrue(answer["coverage"]["complete"])
        self.check(answer, self.small)

    def test_a_bounded_fuzz_never_shows_a_whole_outline_with_other_facts(self) -> None:
        for seed in range(steps.sample(60, 8)):
            with self.subTest(seed=seed):
                self.fuzz(seed)

    def signature(self, helper: Path) -> tuple[Any, ...]:
        return (
            self.source._stamp(self.path.stat()),
            self.source._stamp(helper.stat()) if helper.exists() else None,
        )

    def fuzz(self, seed: int) -> None:  # noqa: C901, PLR0912, PLR0915 - one randomized walk over every kind of step
        rng = random.Random(seed)
        self.state = build_runtime_state(self.config, started=1)
        for stale in self.path.parent.glob("session*"):
            if stale.is_dir():
                shutil.rmtree(stale)
            else:
                stale.unlink()
        config = rng.choice((self.config, self.small))
        transcript = self.large(rng.randint(2, 8))
        helper = self.path.with_suffix("") / "subagents" / "agent-ab12.jsonl"
        child = Transcript(self.root)
        child.bash("pytest tests/helper.py", "1 passed")
        for row in child.rows:
            row["isSidechain"] = True
        calls: list[str] = []
        unreadable = [False]
        open_binary = self.source.runtime_io._open_binary

        def maybe_unreadable(name: str, **kwargs: Any) -> Any:
            if unreadable[0] and name == str(helper):
                raise PermissionError(name)
            return open_binary(name, **kwargs)

        last: dict[str, Any] | None = None
        pinned = False
        trace: list[str] = []
        with mock.patch.object(self.source.runtime_io, "_open_binary", maybe_unreadable):
            for step in range(12):
                op = rng.choice(
                    (
                        "append",
                        "append",
                        "call",
                        "result",
                        "late",
                        "dup",
                        "rewrite",
                        "same",
                        "truncate",
                        "add",
                        "remove",
                        "unreadable",
                        "recover",
                        "poll",
                        "poll",
                    )
                )
                signature = self.signature(helper)
                before = len(transcript.rows)
                trace.append(op)
                if op == "append":
                    transcript.prompt(f"Fuzz request {seed}.{step}")
                    transcript.bash(f"pytest tests/test_fuzz_{step}.py", "1 passed")
                    self.append(transcript, before)
                elif op == "call":
                    calls.append(transcript.call("Bash", {"command": f"pytest tests/c{step}.py"}))
                    self.append(transcript, before)
                elif op == "result" and calls:
                    transcript.result(calls.pop(0), "1 passed")
                    self.append(transcript, before)
                elif op == "late" and calls:
                    transcript.result(calls[0], "Exit code 1\n1 failed", is_error=True)
                    self.append(transcript, before)
                elif op == "dup":
                    row = dict(next(r for r in transcript.rows if r["type"] == "assistant"))
                    row["uuid"] = f"dup-{step}"
                    transcript.rows.append(row)
                    self.append(transcript, before)
                elif op == "rewrite":
                    self.path.write_bytes(
                        self.path.read_bytes().replace(
                            b"Synthetic request", b"Edited synthetic request", 1
                        )
                    )
                    transcript.rows = [
                        json.loads(line) for line in self.path.read_text().splitlines()
                    ]
                elif op == "same" and last is not None and last["coverage"]["complete"]:
                    stamp = self.path.stat()
                    data = self.path.read_bytes()
                    self.path.write_bytes(data.replace(b"pad pad", b"pod pad", 1))
                    os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    transcript.rows = [
                        json.loads(line) for line in self.path.read_text().splitlines()
                    ]
                    pinned = True
                elif op == "truncate":
                    lines = self.path.read_bytes().splitlines(keepends=True)
                    self.path.write_bytes(b"".join(lines[: max(1, len(lines) - 2)]))
                    transcript.rows = [
                        json.loads(line) for line in self.path.read_text().splitlines()
                    ]
                elif op == "add":
                    child.save(helper)
                elif op == "remove" and helper.exists():
                    helper.unlink()
                elif op == "unreadable":
                    unreadable[0] = True
                elif op == "recover":
                    unreadable[0] = False
                if self.signature(helper) != signature and op != "same":
                    pinned = False
                result = self.poll(config)
                if pinned and last is not None:
                    # Today's reader cannot see a rewrite that keeps the stamp.
                    self.assertIs(last, result)
                elif not unreadable[0] or not helper.exists():
                    try:
                        self.check(result, config)
                    except AssertionError as error:
                        raise AssertionError(
                            f"seed {seed} budget {config.session_outline_max_bytes}: {trace}"
                        ) from error
                last = result
