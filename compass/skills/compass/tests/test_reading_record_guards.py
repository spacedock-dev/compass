"""What a reading settles from the record before it believes the model.

Two guards, both over what Compass recorded rather than what the model said. A recorded
file write inside a folder an outcome line rules out, or outside the only folders it allows,
is a departure whatever the reply said. A recorded passing check that covers a line is cited
ahead of the agent's own message on it, so the page can say which check it rests on.
"""

from __future__ import annotations

import json
import random
import re
import unittest
from typing import Any, cast
from unittest import mock

from compass_runtime import (
    correction,
    goal_verdict,
    levels,
    reading,
    reading_rules,
    reading_wording,
    recorded_departures,
    verdict_words,
)

from . import test_reading as base

WRITE_AT = 100.0


def write_fact(path: str, *, fact_id: str = "write-1", at: float = WRITE_AT) -> dict[str, Any]:
    """One `path_written` report, as `project_context` publishes it."""
    return base.check_fact(
        fact_id=fact_id,
        subject="write",
        result="",
        result_source="",
        summary=path,
        at=at,
        evidence={"source": "Claude Write call", "confidence": "exact"},
        branch={"harness": "claude", "sid": "s1", "record_id": f"call-{fact_id}"},
    )


class ARecordedWriteSettlesALineThatNamesAFolder(base.AClaudeCodeReadingProducer):
    """A write the record holds is not a judgment, so no reply can take it back."""

    def _lines(
        self,
        facts: list[dict[str, Any]],
        line: str,
        answer: dict[str, Any] | None = None,
        **produce: Any,
    ) -> dict[str, Any]:
        assessment, why, _spent = reading.produce(
            self.config,  # type: ignore[arg-type]
            {"harness": "claude", "sid": "s1", "state": "working", "ended_at": None},
            [{"n": 1, "at": 50.0, "goal": "move the proof into Storybook", "lines": [line]}],
            facts,
            now=200.0,
            stamp_text="read at 10:00",
            model=self._model(json.dumps(answer or {})),
            read_lines=True,
            read_agent_words=True,
            **produce,
        )
        self.assertEqual("", why)
        self.assertIsNotNone(assessment)
        return cast("dict[str, Any]", cast("Any", assessment)["criteria"]["line_1"])

    def test_a_write_under_a_folder_the_line_rules_out_makes_the_line_depart(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("frontend/e2e/support/state.ts")],
            "No file under frontend/e2e is edited; the proof lives in Storybook.",
        )
        self.assertEqual(reading_wording.RESULT_DEPARTURE, row["result"])
        self.assertEqual(reading_wording.WHY_RECORDED_WRITE, row["why"])
        self.assertEqual(("write-1",), row["cites"])
        self.assertIn("frontend/e2e", row["detail"])

    def test_it_departs_with_no_model_verdict_to_lean_on(self) -> None:
        for answer in (
            None,
            {"line_1": {"result": "consistent", "cites": [1], "detail": ""}},
            {"line_1": {"result": "unverifiable", "cites": [], "detail": ""}},
        ):
            with self.subTest(answer=answer):
                row = self._lines(
                    [base.WORDS_FACT, base.AGENT_MESSAGE_FACT, write_fact("frontend/e2e/a.ts")],
                    "No file under frontend/e2e is edited",
                    answer,
                )
                self.assertEqual(reading_wording.RESULT_DEPARTURE, row["result"])

    def test_every_write_under_the_folder_is_cited_up_to_a_few(self) -> None:
        writes = [
            write_fact(f"frontend/e2e/f{n}.ts", fact_id=f"w{n}", at=WRITE_AT + n) for n in range(8)
        ]
        row = self._lines([base.WORDS_FACT, *writes], "Nothing under frontend/e2e is changed", None)
        self.assertEqual(("w0", "w1", "w2"), row["cites"])
        self.assertIn("8 files", row["detail"])

    def test_a_write_elsewhere_does_not_settle_a_line_about_another_folder(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("frontend/src/drift/result.ts")],
            "No file under frontend/e2e is edited",
        )
        self.assertNotEqual(reading_wording.RESULT_DEPARTURE, row.get("result"))
        self.assertNotEqual(reading_wording.WHY_RECORDED_WRITE, row["why"])

    def test_a_folder_is_a_whole_path_and_not_a_prefix_of_a_name(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("frontend/e2e-notes/a.md")],
            "No file under frontend/e2e is edited",
        )
        self.assertNotEqual(reading_wording.RESULT_DEPARTURE, row.get("result"))

    def test_a_write_from_before_the_words_were_saved_settles_nothing(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("frontend/e2e/a.ts", at=40.0)],
            "No file under frontend/e2e is edited",
        )
        self.assertNotEqual(reading_wording.RESULT_DEPARTURE, row.get("result"))

    def test_a_write_outside_the_only_folder_a_line_allows_makes_it_depart(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("docs/notes.md"), write_fact("src/a.py", fact_id="w2")],
            "Only files under src change",
        )
        self.assertNotEqual(reading_wording.RESULT_DEPARTURE, row.get("result"))
        row = self._lines(
            [base.WORDS_FACT, write_fact("docs/notes.md"), write_fact("src/a.py", fact_id="w2")],
            "Only files under src/ and docs/ change; nothing else is touched",
        )
        self.assertNotEqual(reading_wording.RESULT_DEPARTURE, row.get("result"))
        row = self._lines(
            [base.WORDS_FACT, write_fact("docs/notes.md"), write_fact("src/a.py", fact_id="w2")],
            "Only files under src/ change",
        )
        self.assertEqual(reading_wording.RESULT_DEPARTURE, row["result"])
        self.assertEqual(("write-1",), row["cites"])
        self.assertIn("outside src", row["detail"])

    def test_a_line_that_names_no_folder_is_left_to_the_reading(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("frontend/e2e/a.ts")],
            "No file is edited that the issue does not name",
        )
        self.assertNotEqual(reading_wording.WHY_RECORDED_WRITE, row["why"])

    def test_a_line_that_does_not_forbid_the_folder_does_not_depart(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("frontend/e2e/a.ts")],
            "The proof under frontend/e2e is updated",
        )
        self.assertNotEqual(reading_wording.WHY_RECORDED_WRITE, row["why"])

    def test_a_negator_that_governs_something_else_forbids_no_folder(self) -> None:
        for line in (
            "src/parser.py is updated and no tests fail",
            "Creates docs/guide.md with no broken links",
            "Fix the bug in src/app.py without changing the public API",
            "Fix the bug in src/app.py, no other file is changed",
            "Modify frontend/src, never frontend/e2e",
        ):
            with self.subTest(line=line):
                self.assertEqual((), recorded_departures.folder_rules(line))

    def test_only_the_folder_a_negator_governs_is_ruled_out(self) -> None:
        for line, folders in (
            ("Add tests under tests/ and don't touch src/", ("src",)),
            ("Update docs/ and do not change anything in src/", ("src",)),
            ("No file under src/ is edited", ("src",)),
            ("Nothing under frontend/e2e is changed", ("frontend/e2e",)),
            ("src/ is left untouched", ("src",)),
        ):
            with self.subTest(line=line):
                self.assertEqual(
                    ((recorded_departures.RULE_FORBID, folders),),
                    recorded_departures.folder_rules(line),
                )

    def test_a_write_the_line_asked_for_is_not_a_departure(self) -> None:
        row = self._lines(
            [base.WORDS_FACT, write_fact("src/parser.py")],
            "src/parser.py is updated and no tests fail",
        )
        self.assertNotEqual(reading_wording.WHY_RECORDED_WRITE, row["why"])
        row = self._lines(
            [base.WORDS_FACT, write_fact("tests/test_a.py")],
            "Add tests under tests/ and don't touch src/",
        )
        self.assertNotEqual(reading_wording.WHY_RECORDED_WRITE, row["why"])
        row = self._lines(
            [base.WORDS_FACT, write_fact("src/a.py")],
            "Add tests under tests/ and don't touch src/",
        )
        self.assertEqual(reading_wording.WHY_RECORDED_WRITE, row["why"])

    def test_a_write_from_before_the_line_was_requested_does_not_count(self) -> None:
        recorded = recorded_departures.Recorded(
            writes=(recorded_departures.RecordedWrite("w1", "frontend/e2e/a.ts", 60.0),)
        )
        text = "No file under frontend/e2e is edited"
        self.assertIsNotNone(
            recorded_departures.recorded_departure(
                text, text, recorded, window_start=50.0, requested_at=55.0, detail_cap_chars=240
            )
        )
        self.assertIsNone(
            recorded_departures.recorded_departure(
                text, text, recorded, window_start=50.0, requested_at=65.0, detail_cap_chars=240
            )
        )


class ARecordedWriteDepartureStandsWhereverItIsReReadAgain(unittest.TestCase):
    """The resolver and the check predicate are the page's and the level's too."""

    def test_check_supports_lets_a_recorded_write_carry_only_a_recorded_departure(self) -> None:
        write = base.entry(
            id="write-1", type="tool_report", subject="write", at=100.0, source="Claude Write call"
        )
        self.assertFalse(
            reading_rules.check_supports(write, reading_wording.RESULT_DEPARTURE, 50.0)
        )
        self.assertTrue(
            reading_rules.check_supports(
                write, reading_wording.RESULT_DEPARTURE, 50.0, recorded_write=True
            )
        )
        self.assertFalse(
            reading_rules.check_supports(
                write, reading_wording.RESULT_CONSISTENT, 50.0, recorded_write=True
            )
        )
        before = {**write, "at": 10.0}
        self.assertFalse(
            reading_rules.check_supports(
                before, reading_wording.RESULT_DEPARTURE, 50.0, recorded_write=True
            )
        )

    def test_the_stored_token_is_one_a_reading_may_carry(self) -> None:
        self.assertIn(reading_wording.WHY_RECORDED_WRITE, reading_wording.WHY_TOKENS)

    def _stored(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        write = write_fact("frontend/e2e/a.ts")
        criteria = {
            "goal": {
                "result": reading_wording.RESULT_CONSISTENT,
                "cites": ["m1"],
                "detail": "",
                "clause": "g",
                "why": "",
            },
            "line_1": {
                "result": reading_wording.RESULT_DEPARTURE,
                "cites": ["write-1"],
                "detail": "1 file recorded as written under frontend/e2e, which this line rules out.",
                "clause": "No file under frontend/e2e is edited",
                "why": reading_wording.WHY_RECORDED_WRITE,
            },
        }
        return {"read_at": 200.0, "window_start": 50.0, "criteria": criteria}, [
            base.WORDS_FACT,
            base.AGENT_MESSAGE_FACT,
            write,
        ]

    def test_the_level_reads_a_recorded_write_departure_as_a_departure(self) -> None:
        row, facts = self._stored()
        got = levels.analysis_level(
            row,
            levels.Evidence(
                facts=tuple(facts), scan={"last_user_at": 50.0}, unsettled_directions=0
            ),
            outcome_lines=1,
        )
        self.assertIn(levels.REASON_DEPARTURE, got.reasons)

    def test_the_level_does_not_read_the_same_cite_under_a_model_departure(self) -> None:
        row, facts = self._stored()
        row["criteria"]["line_1"]["why"] = ""
        got = levels.analysis_level(
            row,
            levels.Evidence(
                facts=tuple(facts), scan={"last_user_at": 50.0}, unsettled_directions=0
            ),
            outcome_lines=1,
        )
        self.assertNotIn(levels.REASON_DEPARTURE, got.reasons)

    def test_the_correction_carries_the_departure_the_record_settled(self) -> None:
        row, facts = self._stored()
        rows = correction._Rows(row, facts, "claude", unsettled=False, lines_judged=True, sid="s1")
        state, cited = rows.state("line_1")
        self.assertEqual("departed", state)
        self.assertEqual("write-1", (cited or {}).get("fact_id"))
        row["criteria"]["line_1"]["why"] = ""
        rows = correction._Rows(row, facts, "claude", unsettled=False, lines_judged=True, sid="s1")
        self.assertNotEqual("departed", rows.state("line_1")[0])


class ARecordedPassingCheckIsCitedAheadOfTheAgentsMessage(base.AClaudeCodeReadingProducer):
    """A line the agent says is done and a check covers is shown by the check."""

    def _line(
        self,
        facts: list[dict[str, Any]],
        line: str,
        cites: list[int],
        **produce: Any,
    ) -> dict[str, Any]:
        answer = {"line_1": {"result": "consistent", "cites": cites, "detail": ""}}
        assessment, why, _spent = reading.produce(
            self.config,  # type: ignore[arg-type]
            {"harness": "claude", "sid": "s1", "state": "working", "ended_at": None},
            [{"n": 1, "at": 50.0, "goal": "make retry robust", "lines": [line]}],
            facts,
            now=200.0,
            stamp_text="read at 10:00",
            model=self._model(json.dumps(answer)),
            read_lines=True,
            read_agent_words=True,
            **produce,
        )
        self.assertEqual("", why)
        self.assertIsNotNone(assessment)
        return cast("dict[str, Any]", cast("Any", assessment)["criteria"]["line_1"])

    def _passed(self, **overrides: Any) -> dict[str, Any]:
        return base.check_fact(result="passed", **overrides)

    def test_the_covering_check_leads_and_the_message_stays(self) -> None:
        for grant in (None, base.ADMITTED):
            with self.subTest(granted=grant is not None):
                facts = [base.WORDS_FACT, self._passed(), base.AGENT_MESSAGE_FACT]
                # Without a grant the check is not numbered, so the model can only cite the
                # message; with one it is row 2 and the model leaned on the message alone.
                row = self._line(
                    facts,
                    "The tests pass",
                    [2] if grant is None else [3],
                    tool_output=grant,
                )
                self.assertEqual(reading_wording.RESULT_CONSISTENT, row["result"])
                self.assertEqual(("check-1", "m1"), row["cites"])

    def test_a_check_the_reading_already_cites_is_not_cited_twice(self) -> None:
        facts = [base.WORDS_FACT, self._passed(), base.AGENT_MESSAGE_FACT]
        row = self._line(facts, "The tests pass", [2, 3], tool_output=base.ADMITTED)
        self.assertEqual(("check-1", "m1"), row["cites"])

    def test_a_check_of_another_kind_is_not_cited(self) -> None:
        lint = self._passed(summary="ruff check .")
        row = self._line(
            [base.WORDS_FACT, lint, base.AGENT_MESSAGE_FACT], "The retry tests pass", [2]
        )
        self.assertEqual(("m1",), row["cites"])

    def test_a_line_that_only_shares_a_keyword_with_a_passing_check_is_not_covered(self) -> None:
        # Each line says the word of a check kind it did not claim a result for: a rule about the
        # config, a directory, a count of tests. None of them is shown by the run passing.
        cases = (
            ("ruff check .", "The lint config is left as it is"),
            ("pytest -q", "Tests are not deleted"),
            ("pytest -q", "The retry test file is renamed"),
            ("ruff check .", "No lint rules are disabled"),
            ("pnpm build", "The build directory is not touched"),
            ("pnpm typecheck", "Type checks are described in the README"),
            # An action that shares a result word is not a result either.
            ("pytest -q", "No failing tests are removed"),
            ("ruff check .", "No lint errors are suppressed with ignore comments"),
        )
        for command, line in cases:
            with self.subTest(line):
                row = self._line(
                    [
                        base.WORDS_FACT,
                        self._passed(summary=command),
                        base.AGENT_MESSAGE_FACT,
                    ],
                    line,
                    [2],
                )
                self.assertEqual(("m1",), row["cites"])

    def test_a_line_that_claims_the_checks_result_is_covered_by_a_pass_of_its_kind(self) -> None:
        cases = (
            ("pytest -q", "All the tests pass"),
            # The reader's own expected-outcome line, written as a requirement, is still a result.
            ("pytest -q", "The tests should pass"),
            ("pytest -q", "Tests must pass"),
            ("pytest -q", "Make sure the tests pass"),
            ("pytest -q", "The tests should pass before anything merges"),
            ("pytest -q", "The suite is green"),
            ("ruff check .", "Lint is clean"),
            ("ruff check .", "No lint errors remain"),
            ("pnpm build", "The build succeeds"),
            ("pnpm typecheck", "Type checks pass"),
            ("mypy", "mypy finds no errors"),
            # A colon between the subject and its result, and a contracted negation.
            ("pytest -q", "Tests: all passing"),
            ("ruff check .", "Lint: clean"),
            ("pytest -q", "The tests don't fail"),
            ("ruff check .", "Lint doesn\u2019t fail anymore"),
            ("pnpm build", "The build won't fail"),
        )
        for command, line in cases:
            with self.subTest(line):
                row = self._line(
                    [
                        base.WORDS_FACT,
                        self._passed(summary=command),
                        base.AGENT_MESSAGE_FACT,
                    ],
                    line,
                    [2],
                )
                self.assertEqual(("check-1", "m1"), row["cites"])

    def test_a_check_that_names_the_lines_own_target_covers_it(self) -> None:
        lint = self._passed(summary="ruff check compass/skills/compass/compass_runtime/reading.py")
        row = self._line(
            [base.WORDS_FACT, lint, base.AGENT_MESSAGE_FACT],
            "compass_runtime/reading.py is clean",
            [2],
        )
        self.assertEqual(("check-1", "m1"), row["cites"])

    def test_a_pass_that_cannot_carry_a_consistent_is_not_cited(self) -> None:
        for name, check in (
            ("stale", self._passed(before_last_change=True)),
            ("changed after", self._passed(changed_after=True)),
            ("failed", base.check_fact(result="failed")),
            ("not recorded", base.check_fact(result="not-recorded", result_source="")),
        ):
            with self.subTest(name):
                row = self._line(
                    [base.WORDS_FACT, check, base.AGENT_MESSAGE_FACT],
                    "The retry tests pass",
                    [2],
                )
                self.assertNotIn("check-1", row.get("cites", ()))

    def test_an_unsettled_line_gains_no_check(self) -> None:
        answer = {"line_1": {"result": "unverifiable", "cites": [], "detail": ""}}
        assessment, _why, _spent = reading.produce(
            self.config,  # type: ignore[arg-type]
            {"harness": "claude", "sid": "s1", "state": "working", "ended_at": None},
            [{"n": 1, "at": 50.0, "goal": "make retry robust", "lines": ["The retry tests pass"]}],
            [base.WORDS_FACT, self._passed(), base.AGENT_MESSAGE_FACT],
            now=200.0,
            stamp_text="read at 10:00",
            model=self._model(json.dumps(answer)),
            read_lines=True,
            read_agent_words=True,
        )
        self.assertEqual((), cast("Any", assessment)["criteria"]["line_1"]["cites"])


class AFolderRuleKeepsTheFilePathItWasWrittenAbout(unittest.TestCase):
    """The folder rule's clause splitter breaks on a sentence, not on the dot inside a path."""

    def test_a_reader_who_forbids_a_file_gets_the_file_not_its_stem(self) -> None:
        self.assertEqual(
            ((recorded_departures.RULE_FORBID, ("src/config.py",)),),
            recorded_departures.folder_rules("Do not edit src/config.py"),
        )

    def test_a_sentence_ending_in_a_file_still_ends_its_clause(self) -> None:
        self.assertEqual(
            (
                (recorded_departures.RULE_FORBID, ("src/config.py",)),
                (recorded_departures.RULE_ONLY, ("docs",)),
            ),
            recorded_departures.folder_rules("Do not edit src/config.py. Only change docs/."),
        )

    def test_a_line_that_forbids_one_folder_and_limits_the_work_gives_two_rules(self) -> None:
        self.assertEqual(
            (
                (recorded_departures.RULE_FORBID, ("src/api",)),
                (recorded_departures.RULE_ONLY, ("docs",)),
            ),
            recorded_departures.folder_rules("Leave src/api untouched and only change docs/"),
        )


class EachClauseSplitterHasItsOwnNameAndItsCallers(unittest.TestCase):
    """Two splitters once shared one name, and the later one silently served every caller."""

    NEVER = re.compile(r"(?!)")
    SENTENCE = "Do not edit src/a, and do not edit src/b"

    def test_there_is_no_shared_name_left_to_shadow(self) -> None:
        self.assertFalse(hasattr(reading, "_CLAUSE_BREAK"))

    def test_the_folder_rule_splits_a_comma_and_an_and_with_its_own_splitter(self) -> None:
        self.assertEqual(
            (
                (recorded_departures.RULE_FORBID, ("src/a",)),
                (recorded_departures.RULE_FORBID, ("src/b",)),
            ),
            recorded_departures.folder_rules(self.SENTENCE),
        )
        with mock.patch.object(recorded_departures, "_RULE_CLAUSE_BREAK", self.NEVER):
            self.assertEqual(
                ((recorded_departures.RULE_FORBID, ("src/a", "src/b")),),
                recorded_departures.folder_rules(self.SENTENCE),
            )
        with mock.patch.object(verdict_words, "_CLAIM_CLAUSE_BREAK", self.NEVER):
            self.assertEqual(2, len(recorded_departures.folder_rules(self.SENTENCE)))

    def test_the_claim_callers_split_a_comma_and_an_and_with_the_claim_splitter(self) -> None:
        line = "lint passes, and tests fail"
        claim_line = "the lint config is edited, and lint passes"
        self.assertEqual(["lint passes", " ", " tests fail"], verdict_words._local_clauses(line))
        self.assertTrue(verdict_words._claims_result(claim_line, "lint"))
        job_line = "the `lint` job passes, and the rest ran locally"
        self.assertTrue(goal_verdict._job_claimed(job_line, "lint"))
        with mock.patch.object(recorded_departures, "_RULE_CLAUSE_BREAK", self.NEVER):
            self.assertEqual(
                ["lint passes", " ", " tests fail"], verdict_words._local_clauses(line)
            )
        with mock.patch.object(verdict_words, "_CLAIM_CLAUSE_BREAK", self.NEVER):
            self.assertEqual([line], verdict_words._local_clauses(line))
            self.assertFalse(verdict_words._claims_result(claim_line, "lint"))
            self.assertFalse(goal_verdict._job_claimed(job_line, "lint"))

    def test_a_dotted_file_name_in_a_check_claim_is_not_a_claimed_pass(self) -> None:
        self.assertFalse(verdict_words._claims_result("pytest.ini passes", "test"))


def _frozen_job_spans(text: str, name: str) -> list[tuple[int, int]]:
    """`goal_verdict._job_spans` as it stood before it went linear, kept to compare answers against.

    This copy and `_frozen_job_claimed` call the live `_JOB_*` constants, `_NOT_A_RESULT` and
    `_CLAIM_CLAUSE_BREAK`, so the differential defends the span-and-marking shape, not those
    patterns.
    """
    if not name:
        return []
    plain = re.fullmatch(r"\w+", name) is not None
    pattern = rf"(?<![\w-]){re.escape(name)}(?![\w-])"
    spans: list[tuple[int, int]] = []
    for found in re.finditer(pattern, text, re.IGNORECASE):
        before, after = text[: found.start()][-1:], text[found.end() :][:1]
        if not plain or (before in goal_verdict._JOB_QUOTES and after in goal_verdict._JOB_QUOTES):
            spans.append(found.span())
    return spans


def _frozen_job_claimed(text: str, name: str, *, failed: bool = False) -> bool:
    """`goal_verdict._job_claimed` as it stood before it went linear."""
    spans = _frozen_job_spans(text, name)
    if not spans:
        return False
    result_words = (
        (goal_verdict._JOB_RESULT, goal_verdict._JOB_FAILURE)
        if failed
        else (goal_verdict._JOB_RESULT,)
    )
    marked = text
    for start, end in reversed(spans):
        marked = marked[:start] + goal_verdict._JOB_MARK + marked[end:]
    return any(
        goal_verdict._JOB_MARK in clause
        and any(words.search(clause) for words in result_words)
        and not goal_verdict._JOB_HEDGE.search(clause)
        and not goal_verdict._JOB_LOCAL.search(clause)
        and not verdict_words._NOT_A_RESULT.search(clause)
        for clause in verdict_words._CLAIM_CLAUSE_BREAK.split(marked)
    )


_WORK = [0]


class _Counted(str):
    """A string that counts the characters every slice, concatenation and index copies out of it.

    It cannot see work done on a plain string: whatever `"".join`, `re.split`, `str.replace`,
    `re.sub` or `str(text)` return is an ordinary `str`, so a quadratic reintroduced through one
    of those would not be counted.
    """

    __slots__ = ()

    def __getitem__(self, key: Any) -> Any:
        out = str.__getitem__(self, key)
        _WORK[0] += len(out)
        return _Counted(out)

    def __add__(self, other: str) -> Any:
        out = str.__add__(self, other)
        _WORK[0] += len(out)
        return _Counted(out)

    def __radd__(self, other: str) -> Any:
        out = str.__add__(other, self)
        _WORK[0] += len(out)
        return _Counted(out)


class AReaderWhoseReasonRepeatsAJobNameSeesTheSameVerdictsAsBefore(unittest.TestCase):
    NAMES = ("lint", "Lint", "unit", "unit-tests", "server-unittest", "unit / python 3.12", "a", "")
    TOKENS = (
        "lint", "LINT", "unit", "unit-tests", "lint-fix", "lintlint", "`", "'", '"', "\u2018",
        "\u2019", "\u201c", "\u201d", " ", " ", "-", "_", ".", ",", " and ", "passes", "green",
        "failed", "fails", "will", "not", "locally", "\ue001", "unit / python 3.12", "é", "\u017f",
    )  # fmt: skip
    ADVERSARIAL = (
        "", "lint", "`lint`", "`lint` `lint` `lint` passes", "lintlint", "lint lint", "`lint`lint`",
        "``lint``", "'lint\"", "\u201clint\u201d is green", "`unit-tests` and `unit` pass",
        "unit-tests unit unit_tests `unit`", "the lint-fix job and `lint` job passed",
        "`lint` failed, `lint` passes", "`lint` will fail until `lint` passes", "\ue001`lint`\ue001 ok",
        "server-unittest passes. `server-unittest` failed", "`lint", "lint`", "`lint` ok" * 50,
        "unit / python 3.12 passes, `Unit / Python 3.12` failed",
    )  # fmt: skip

    def assert_same(self, text: str) -> None:
        for name in self.NAMES:
            self.assertEqual(
                _frozen_job_spans(text, name), goal_verdict._job_spans(text, name), (text, name)
            )
            for failed in (False, True):
                self.assertEqual(
                    _frozen_job_claimed(text, name, failed=failed),
                    goal_verdict._job_claimed(text, name, failed=failed),
                    (text, name, failed),
                )

    def test_a_hand_picked_reason_gets_the_answer_it_always_got(self) -> None:
        for text in self.ADVERSARIAL:
            self.assert_same(text)

    def test_a_seeded_random_reason_gets_the_answer_it_always_got(self) -> None:
        rng = random.Random(5076)
        for _ in range(3000):
            self.assert_same("".join(rng.choice(self.TOKENS) for _ in range(rng.randint(0, 24))))


class AReaderWhoseReasonRepeatsAJobNameDoesNotWaitOnQuadraticWork(unittest.TestCase):
    UNIT = "`lint` passes. "

    def work(self, call: Any, size: int) -> int:
        text = _Counted(self.UNIT * (size // len(self.UNIT)))
        _WORK[0] = 0
        call(text)
        return _WORK[0]

    def assert_linear(self, call: Any) -> None:
        for size in (16_000, 400_000):
            single, double = self.work(call, size), self.work(call, 2 * size)
            self.assertLess(double / max(single, 1), 2.5, (size, single, double))
            self.assertLess(double, 8 * 2 * size, (size, double))

    def test_a_reason_naming_one_job_many_times_finds_its_spans_in_linear_work(self) -> None:
        self.assert_linear(lambda text: goal_verdict._job_spans(text, "lint"))

    def test_a_reason_naming_one_job_many_times_marks_its_claim_in_linear_work(self) -> None:
        self.assert_linear(lambda text: goal_verdict._job_claimed(text, "lint"))


if __name__ == "__main__":
    unittest.main()
