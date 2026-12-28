"""A title drafted from a prompt is read as plain words, not as Markdown."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from compass_runtime import claude_data, codex_goal_sources, codex_transcripts, prompt_words
from compass_runtime.collectors import pi as pi_collector

from . import test_codex_compass_action, test_codex_session_goal, test_pi, test_session_goal
from .fixtures import _jsonl
from .support import HarnessContractTestCase, make_runtime
from .test_header_redaction import made

T0 = test_session_goal.T0
MARKED = "# Builder: run `pytest` now"
PLAIN = "Builder: run pytest now"


class PromptTitleWordsTest(unittest.TestCase):
    def title(self, text: str) -> str | None:
        config, _ = make_runtime()
        return prompt_words.prompt_title(config, text, plain=True)

    def test_a_reader_sees_no_heading_or_code_marks_in_a_drafted_title(self) -> None:
        for raw, shown in (
            ("# Builder: build-g5", "Builder: build-g5"),
            ("### Notes", "Notes"),
            (MARKED, PLAIN),
            ("`a` then `b`", "a then b"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(shown, self.title(raw))

    def test_a_reader_keeps_every_other_mark(self) -> None:
        for raw in (
            "Fix #12",
            "#general",
            "#",
            "` `",
            "a ` stray mark",
            "```sh",
            "use ``x`` here",
            "Rename # Notes to ## Notes",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(raw, self.title(raw))

    def test_a_service_header_key_stays_masked_once_its_marks_go(self) -> None:
        config, _ = make_runtime()
        for shape in (
            "# X-Auth-Key: {}",
            "`X-Auth-Key: {}`",
            "X-Auth-Key: `{}`",
            "## `X-Auth-Key`: {}",
            "send `X-Auth-Key: {}` now",
        ):
            key = made()
            raw = shape.format(key)
            for name, shown in (
                ("claude", self.title(raw) or ""),
                ("codex", prompt_words.bounded_title(config, raw, 300, plain=True)),
            ):
                with self.subTest(shape=shape, harness=name):
                    # A failure must not print the key.
                    self.assertFalse(key[:5] in shown, "the key is readable")
                    self.assertIn("X-Auth-Key", shown)

    def test_a_credential_between_code_marks_stays_masked(self) -> None:
        # The second is split by a mark, so only the words without the marks show its shape.
        for name, raw in (
            ("quoted", "# key `AKIAIOSFODNN7EXAMPLE`"),
            ("split", "key AKIA`IOSFODNN7EXAMPLE`"),
        ):
            with self.subTest(name):
                self.assertNotIn("AKIAIOSFODNN7EXAMPLE", self.title(raw) or "")

    def test_a_title_cut_to_length_is_cut_after_its_marks_are_gone(self) -> None:
        config, _ = make_runtime()
        self.assertEqual("run it", prompt_words.prompt_title(config, "# run `it`", 6, plain=True))


class ClaudeDraftedTitleTest(unittest.TestCase):
    def title(self, records: list[dict[str, Any]]) -> str | None:
        with tempfile.TemporaryDirectory() as home:
            config, state = make_runtime()
            path = Path(home, "claude.jsonl")
            _jsonl(path, records, T0)
            return claude_data.session_title(config, state, str(path))

    def test_a_session_named_by_its_first_prompt_reads_as_plain_words(self) -> None:
        self.assertEqual(PLAIN, self.title([test_session_goal.prompt(T0, MARKED)]))

    def test_a_session_named_by_its_goal_reads_as_plain_words(self) -> None:
        records = [
            test_session_goal.prompt(T0, "/goal x"),
            *test_session_goal.set_goal(T0 + 1, MARKED),
        ]
        self.assertEqual(PLAIN, self.title(records))

    def test_a_prompt_quoting_the_goal_command_still_names_the_session(self) -> None:
        records = [
            *test_session_goal.set_goal(T0),
            test_session_goal.clear_sentinel(T0 + 1),
            test_session_goal.prompt(T0 + 2, "`/goal` is broken"),
        ]
        self.assertEqual("/goal is broken", self.title(records))


class CodexDraftedTitleTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config, self.state = make_runtime()
        self.path = Path(temp.name) / "rollout.jsonl"
        _jsonl(
            self.path,
            test_codex_compass_action.captured_messages(MARKED, command=False),
            T0,
        )

    def read(self) -> dict[str, Any]:
        return codex_transcripts.codex_instruction(self.config, self.state, str(self.path))

    def test_a_codex_prompt_names_its_session_in_plain_words(self) -> None:
        row = self.read()
        self.assertEqual(PLAIN, row["title"])
        self.assertIn("`pytest`", row["last_prompt"], "only the title drops the marks")
        self.assertEqual(MARKED, row["title_prompt"])

    def test_a_title_that_drops_nothing_publishes_no_second_copy(self) -> None:
        _jsonl(
            self.path,
            test_codex_compass_action.captured_messages("Fix #12", command=False),
            T0 + 1,
        )
        row = self.read()
        self.assertEqual(("Fix #12", None), (row["title"], row["title_prompt"]))

    def test_the_prompt_behind_a_plain_title_is_still_found(self) -> None:
        sid = "placeholder"
        row = {"harness": "codex", "sid": sid, **self.read()}
        self.assertIsNotNone(codex_goal_sources.latest(self.config, str(self.path), sid, row))


class CodexGoalNamedTitleTest(HarnessContractTestCase):
    def test_a_codex_session_named_by_its_goal_reads_as_plain_words(self) -> None:
        rollout = test_codex_session_goal.set_goal(self.NOW - 100, MARKED)
        (row,) = self.sessions_for(
            self.collect(test_codex_session_goal._store(rollout), when=self.NOW), "codex"
        )
        self.assertEqual(PLAIN, row["title"])
        self.assertEqual(MARKED, row["session_goal"]["text"])


class PiDraftedTitleTest(unittest.TestCase):
    def test_a_pi_session_named_by_its_first_prompt_reads_as_plain_words(self) -> None:
        config, state = make_runtime()
        records = [
            {"type": "session", "version": 3, "id": "marks", "cwd": "/w/proj"},
            test_pi.PiTranscriptTest._message("root", None, "2026-07-29T11:00:00Z", "user", MARKED),
        ]
        with tempfile.TemporaryDirectory() as home:
            path = Path(home, "pi.jsonl")
            test_pi.PiTranscriptTest._write(path, records)
            scan = pi_collector.scan_pi_session(config, state, str(path))
            assert scan is not None
        self.assertEqual(PLAIN, scan["title"])
