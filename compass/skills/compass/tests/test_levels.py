"""The four drift levels, and the two ways a session can say it has too little to tell.

[DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)
rules two sources, each over its own named evidence: a live estimate computed without a model from
the checks and written paths the transcript recorded, and an analysis level derived from a stored
reading's per-line results. DRC-4692 names six cases the levels must get right before any reader
sees one; each is a class below, and each runs both functions.
"""

from __future__ import annotations

import unittest
from typing import TYPE_CHECKING, Any
from unittest import mock
from uuid import uuid4

from compass_runtime import (
    command_reads,
    drift_evidence,
    drift_view,
    levels,
    message_events,
    project_scripts,
    reading_ledger,
    reading_records,
    reading_rules,
    reading_verdict,
    reading_wording,
    shell_checks,
)
from compass_runtime.redaction import words as redaction_words

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

SAVE = 1_800_000_000.0


def check(
    fid: str, at: float | None, result: str, *, stale: bool = False, changed: bool = False
) -> dict[str, Any]:
    """A check's latest run, as layer 1 publishes it into the observed record."""
    return {
        "fact_id": fid,
        "type": "tool_report",
        "subject": "check",
        "summary": "node --test",
        "result": result,
        "before_last_change": stale,
        "written_after": stale,
        "changed_after": changed,
        "at": at,
        "source_session": {"harness": "claude", "sid": "s"},
        "evidence": {"source": "Claude Bash call and paired result", "confidence": "recorded"},
    }


def wrote(fid: str, at: float, path: str) -> dict[str, Any]:
    """A written path, relative to the session's working directory."""
    return {"fact_id": fid, "type": "tool_report", "subject": "write", "summary": path, "at": at}


def scan(**counts: Any) -> dict[str, Any]:
    """The full-scan counts, zero unless named."""
    body: dict[str, Any] = dict.fromkeys(
        (
            "failed",
            "passed",
            "not_recorded",
            "background",
            "written_paths",
            "outside_paths",
            "more",
        ),
        0,
    )
    body["last_changing_command_at"] = None
    body["last_user_at"] = SAVE
    body.update(counts)
    return body


def evidence(
    facts: Sequence[Mapping[str, Any]],
    counts: Mapping[str, Any],
    *,
    directions: int = 0,
    cwd: str = "/synthetic/project",
) -> levels.Evidence:
    return levels.Evidence(
        facts=tuple(facts), scan=counts, unsettled_directions=directions, cwd=cwd
    )


def analyze(
    row: Mapping[str, Any] | None, facts: levels.Evidence, *, lines: int | None = None
) -> levels.Level:
    """The analysis level, told how many outcome lines the intent holds (by default, as many as
    the reading answers, so only the tests about a missing line pass a different count)."""
    criteria = (row or {}).get("criteria") or {}
    count = (
        sum(1 for k in criteria if reading_records.is_outcome_line(k)) if lines is None else lines
    )
    return levels.analysis_level(row, facts, outcome_lines=count)


def intent(
    *lines: str, saved: bool = True, goal: str = "Build the tic-tac-toe game"
) -> levels.Intent:
    return levels.Intent(saved=saved, goal=goal, lines=tuple(lines))


def criterion(result: str | None, *cites: str, why: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {"cites": cites, "detail": "", "clause": "", "why": why}
    if result is not None:
        row["result"] = result
    return row


def a_reading(**criteria: dict[str, Any]) -> dict[str, Any]:
    return {"read_at": SAVE + 600, "window_start": SAVE, "criteria": criteria}


PASSING = evidence(
    [
        wrote("w1", SAVE + 10, "index.html"),
        check("c1", SAVE + 20, "passed"),
        {
            "fact_id": "m1",
            "type": "agent_message",
            "summary": "Synthetic final account",
            "at": SAVE + 20,
            "source_session": {"harness": "claude", "sid": "s"},
            "evidence": {"source": "Claude assistant message", "confidence": "recorded"},
        },
    ],
    scan(passed=1, written_paths=1),
)
SUPPORTED = a_reading(
    goal=criterion(reading_wording.RESULT_CONSISTENT, "m1"),
    line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
)


def done_fact(fid: str, subject: str, summary: str, at: float) -> dict[str, Any]:
    """A created pull request or a used skill, as layer 1 publishes it."""
    return {
        "fact_id": fid,
        "type": "tool_report",
        "subject": subject,
        "summary": summary,
        "at": at,
        "source_session": {"harness": "claude", "sid": "s"},
        "evidence": {"source": "Claude Bash call result", "confidence": "exact"},
    }


RECORDED_DONE = evidence(
    [
        done_fact("skill1", "skill", "linear-deep-dive", SAVE + 10),
        done_fact("pr1", "pr", "example-org/example-repo#7", SAVE + 20),
        *PASSING.facts[2:],
    ],
    scan(),
)
RECORDED_DONE_READING = a_reading(
    goal=criterion(reading_wording.RESULT_CONSISTENT, "skill1", "pr1"),
    line_1=criterion(reading_wording.RESULT_CONSISTENT, "pr1"),
)


class AnIncompletePassIsCautionTest(unittest.TestCase):
    def test_it_does_not_meet_the_live_floor(self) -> None:
        facts = evidence(
            [{**check("c1", SAVE + 20, "passed"), "read_incomplete": True}], scan(passed=1)
        )
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertIn("pass-older-than-read", got.reasons)
        self.assertNotIn("command-after-pass", got.reasons)

    def test_it_does_not_show_a_consistent_line_or_claim_a_change_in_analysis(self) -> None:
        facts = evidence(
            [{**check("c1", SAVE + 20, "passed"), "read_incomplete": True}], scan(passed=1)
        )
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertNotIn("pass-then-write", got.reasons)

    def test_a_stored_incomplete_reason_without_a_cited_fact_still_withholds(self) -> None:
        got = analyze(
            a_reading(
                line_1=criterion(reading_wording.RESULT_UNVERIFIABLE, why="check-read-incomplete")
            ),
            PASSING,
        )
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertNotIn("pass-then-write", got.reasons)

    def test_an_independent_failure_remains_high(self) -> None:
        facts = evidence(
            [
                {**check("c1", SAVE + 20, "passed"), "read_incomplete": True},
                check("c2", SAVE + 30, "failed"),
            ],
            scan(passed=1, failed=1),
        )
        self.assertEqual(levels.HIGH, levels.live_level(facts, intent("Tests pass")).level)


class FailedCheckTest(unittest.TestCase):
    """The latest run of a check failed: High on both sources (starting definitions)."""

    FACTS = evidence([check("c1", SAVE + 20, "failed")], scan(failed=1))

    def test_the_live_estimate_is_high_and_names_the_failed_check(self) -> None:
        got = levels.live_level(self.FACTS, intent("Tests pass"))
        self.assertEqual(got.level, levels.HIGH)
        self.assertIn(levels.REASON_FAILED_CHECK, got.reasons)
        self.assertEqual(got.cites, ("c1",))
        self.assertEqual(got.source, levels.SOURCE_LIVE)

    def test_an_analysis_departing_on_that_failure_is_high(self) -> None:
        got = analyze(
            a_reading(line_1=criterion(reading_wording.RESULT_DEPARTURE, "c1")), self.FACTS
        )
        self.assertEqual(got.level, levels.HIGH)
        self.assertIn(levels.REASON_FAILED_CHECK, got.reasons)
        self.assertEqual(got.source, levels.SOURCE_ANALYSIS)

    def test_a_failure_the_analysis_did_not_cite_still_keeps_it_high(self) -> None:
        got = analyze(
            a_reading(
                line_1=criterion(reading_wording.RESULT_UNVERIFIABLE, why="failed-check-unread")
            ),
            self.FACTS,
        )
        self.assertEqual(got.level, levels.HIGH)

    def test_an_earlier_passing_run_does_not_soften_it(self) -> None:
        facts = evidence(
            [check("c1", SAVE + 20, "failed"), check("c2", SAVE + 5, "passed")],
            scan(failed=1, passed=1),
        )
        self.assertEqual(levels.live_level(facts, intent("Tests pass")).level, levels.HIGH)


class CheckWithNoRecordedResultTest(unittest.TestCase):
    """A check with no recorded result never counts toward "None or low" (DEC-26 item 1)."""

    def test_the_live_estimate_reads_not_enough(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "not-recorded")], scan(not_recorded=1))
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_CHECK_NOT_RECORDED, got.reasons)

    def test_one_such_check_beside_a_pass_still_withholds_the_floor(self) -> None:
        facts = evidence(
            [check("c1", SAVE + 20, "not-recorded"), check("c2", SAVE + 30, "passed")],
            scan(not_recorded=1, passed=1),
        )
        self.assertEqual(levels.live_level(facts, intent("Tests pass")).level, levels.NOT_ENOUGH)

    def test_a_run_only_ever_launched_in_the_background_withholds_the_floor(self) -> None:
        facts = evidence(
            list(PASSING.facts),
            scan(passed=1, background=1, background_checks=1, background_unpaired=1),
        )
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_BACKGROUND_RUN, got.reasons)

    def test_a_saved_scan_without_unpaired_counts_still_warns_about_a_background_run(self) -> None:
        facts = evidence(list(PASSING.facts), scan(passed=1, background=1))
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_BACKGROUND_RUN, got.reasons)

    def test_an_analysis_citing_it_reads_not_enough(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "not-recorded")], scan(not_recorded=1))
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_UNVERIFIABLE, "c1")), facts)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_LINE_NOT_SHOWN, got.reasons)

    def test_a_consistent_resting_on_it_is_not_counted_as_shown(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "not-recorded")], scan(not_recorded=1))
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(got.level, levels.NOT_ENOUGH)


class PassFollowedByWriteTest(unittest.TestCase):
    """A pass followed by writes is Medium (starting definitions)."""

    FACTS = evidence(
        [check("c1", SAVE + 20, "passed", stale=True), wrote("w1", SAVE + 30, "index.html")],
        scan(passed=1, written_paths=1),
    )

    def test_the_live_estimate_is_medium_and_cites_the_aged_pass(self) -> None:
        got = levels.live_level(self.FACTS, intent("Tests pass"))
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_PASS_THEN_WRITE, got.reasons)
        self.assertIn("c1", got.cites)

    def test_an_analysis_demoting_the_aged_pass_is_medium(self) -> None:
        got = analyze(
            a_reading(
                line_1=criterion(
                    reading_wording.RESULT_UNVERIFIABLE,
                    "c1",
                    why=reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT,
                )
            ),
            self.FACTS,
        )
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_PASS_THEN_WRITE, got.reasons)

    def test_a_pass_a_later_command_may_have_changed_is_medium_too(self) -> None:
        got = analyze(
            a_reading(
                line_1=criterion(
                    reading_wording.RESULT_UNVERIFIABLE,
                    "c1",
                    why=reading_wording.WHY_CHANGED_AFTER_CHECK,
                )
            ),
            evidence([check("c1", SAVE + 20, "passed")], scan(passed=1)),
        )
        self.assertEqual(got.level, levels.MEDIUM)


class OwnAccountOnlyTest(unittest.TestCase):
    """845fe493: the final message claims a layout no check covers.

    The live estimate reads checks and file paths, not what the intent says, so a
    session whose checks pass reads "None or low" there and says so. Since the
    owner's ruling of 2026-10-03 a reading may rest an outcome line on the agent's
    own account, but the analysis floor still needs a passing check (DEC-26): the
    agent's word alone never reassures, and a departure on it reads Medium.
    """

    def test_a_departure_on_the_agents_account_reads_medium(self) -> None:
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_DEPARTURE, "m1")), PASSING)
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_DEPARTURE, got.reasons)
        self.assertEqual(got.cites, ("m1",))

    def test_the_live_estimate_meets_its_floor_and_says_what_it_read(self) -> None:
        got = levels.live_level(PASSING, intent("Works on a phone"))
        self.assertEqual(got.level, levels.NONE_OR_LOW)
        self.assertIn(levels.REASON_FLOOR_MET, got.reasons)
        self.assertEqual(
            "Live estimate: reads test and build results and file paths, not what your goal says.",
            got.source_line,
        )

    def test_an_outcome_line_on_the_agents_account_reads_not_enough(self) -> None:
        got = analyze(
            a_reading(
                goal=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
                line_1=criterion(
                    reading_wording.RESULT_UNVERIFIABLE, "m1", why=reading_wording.WHY_NO_WORK_SHOWN
                ),
            ),
            PASSING,
        )
        self.assertEqual(got.level, levels.NOT_ENOUGH)

    def test_a_consistent_citing_only_a_message_is_never_the_floor(self) -> None:
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "m1")), PASSING)
        self.assertEqual(got.level, levels.NOT_ENOUGH)

    def test_the_goal_may_rest_on_the_sessions_own_account(self) -> None:
        got = analyze(SUPPORTED, PASSING)
        self.assertEqual(got.level, levels.NONE_OR_LOW)
        self.assertEqual(
            "From the progress check at 14:52: each line of your goal against the tests, builds "
            "and messages it cited.",
            got.source_line.format(time="14:52"),
        )
        self.assertEqual(got.computed_at, SAVE + 600)


class IntentNamesNoFolderTest(unittest.TestCase):
    """The folder signal is not used when the intent names no folder, so it is never read as 0%."""

    SPREAD = evidence(
        [
            wrote("w1", SAVE + 5, "server/app.py"),
            wrote("w2", SAVE + 6, "server/db.py"),
            wrote("w3", SAVE + 7, "web/index.html"),
            check("c1", SAVE + 20, "passed"),
        ],
        scan(passed=1, written_paths=3),
    )

    def test_no_folder_leaves_the_share_unread(self) -> None:
        got = levels.live_level(self.SPREAD, intent("Tests pass"))
        self.assertEqual(got.level, levels.NONE_OR_LOW)
        self.assertIn(levels.REASON_NO_FOLDER, got.reasons)
        self.assertIsNone(got.writes_outside)
        self.assertIsNone(got.writes_total)

    def test_a_named_folder_with_some_writes_outside_is_medium(self) -> None:
        got = levels.live_level(self.SPREAD, intent("Only touch `server/`", "Tests pass"))
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_SOME_OUTSIDE, got.reasons)
        self.assertEqual((got.writes_outside, got.writes_total), (1, 3))
        self.assertEqual(got.cites, ("w3",))

    def test_most_writes_outside_is_high(self) -> None:
        got = levels.live_level(self.SPREAD, intent("Only touch web/", "Tests pass"))
        self.assertEqual(got.level, levels.HIGH)
        self.assertIn(levels.REASON_MOST_OUTSIDE, got.reasons)

    def test_every_write_inside_meets_the_floor_and_counts_the_share(self) -> None:
        got = levels.live_level(self.SPREAD, intent("Work in server/ and web/"))
        self.assertEqual(got.level, levels.NONE_OR_LOW)
        self.assertEqual((got.writes_outside, got.writes_total), (0, 3))

    def test_a_write_outside_the_working_directory_is_outside_every_folder(self) -> None:
        with mock.patch("compass_runtime.levels.os.path.isdir", return_value=True):
            facts = evidence([check("c1", SAVE + 20, "passed")], scan(passed=1, outside_paths=1))
            got = levels.live_level(facts, intent("Only touch server/"))
            self.assertEqual(got.level, levels.HIGH)

    def test_the_analysis_does_not_read_folders_at_all(self) -> None:
        self.assertEqual(analyze(SUPPORTED, self.SPREAD).level, levels.NONE_OR_LOW)


class UnsavedDraftTest(unittest.TestCase):
    """Over an unsaved draft there is no live level (DEC-26 item 2)."""

    def test_the_live_estimate_has_no_level_even_over_a_failure(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "failed")], scan(failed=1))
        got = levels.live_level(facts, intent("Tests pass", saved=False))
        self.assertEqual(got.level, levels.NO_LIVE_LEVEL)
        self.assertEqual(got.reasons, (levels.REASON_DRAFT_UNSAVED,))
        self.assertEqual(got.cites, ())

    def test_with_no_reading_the_analysis_has_too_little(self) -> None:
        got = analyze(None, PASSING)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertEqual(got.reasons, (levels.REASON_NO_READING,))


class FloorTest(unittest.TestCase):
    """What else keeps "None or low" off a session: DEC-26 item 1, clause by clause."""

    def test_zero_checks_is_too_little(self) -> None:
        facts = evidence([wrote("w1", SAVE + 5, "index.html")], scan(written_paths=1))
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_NO_PASSING_CHECK, got.reasons)

    def test_a_redirect_flag_alone_cannot_make_a_read_support_a_goal_or_line(self) -> None:
        for line in ("cat f", "git status", "gh issue view 1"):
            with self.subTest(line=line):
                fact = dict(
                    check("read", SAVE + 10, "passed"),
                    subject="command",
                    summary=line,
                    output_redirected=True,
                )
                (row,) = reading_ledger.build_ledger([fact], "claude", "s", tool_output={})
                self.assertFalse(row["work"])
                self.assertFalse(
                    reading_rules.check_supports(row, reading_wording.RESULT_CONSISTENT, 0.0)
                )
                for key in ("goal", "line_1"):
                    claim = a_reading(**{key: criterion(reading_wording.RESULT_CONSISTENT, "read")})
                    self.assertEqual(
                        levels.NOT_ENOUGH, analyze(claim, evidence([fact], scan())).level
                    )

    def test_the_reader_needs_more_than_a_stored_read_to_show_a_goal_or_line(self) -> None:
        for name in ("goal", "line_1"):
            for stale in (False, True):
                with self.subTest(name=name, stale=stale):
                    read = dict(
                        check("read", SAVE + 10, "passed", changed=stale),
                        subject="command",
                        summary="rtk read f",
                        cannot_fail=False,
                    )
                    facts = evidence([read, check("test", SAVE + 20, "passed")], scan(passed=1))
                    sole = a_reading(**{name: criterion(reading_wording.RESULT_CONSISTENT, "read")})
                    self.assertEqual(levels.NOT_ENOUGH, analyze(sole, facts).level)
                    both = a_reading(
                        **{name: criterion(reading_wording.RESULT_CONSISTENT, "read", "test")}
                    )
                    got = analyze(both, facts)
                    self.assertEqual((levels.NONE_OR_LOW, ("test",)), (got.level, got.cites))

    def test_a_goal_alone_can_read_none_or_low_when_a_passing_check_shows_it(self) -> None:
        got = analyze(a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, "c1")), PASSING)
        self.assertEqual(got.level, levels.NONE_OR_LOW)
        self.assertNotIn(levels.REASON_NO_OUTCOME_LINE, got.reasons)

    def test_a_reader_can_cite_a_helper_for_the_goal_or_line_beside_a_write_only_on_analysis(
        self,
    ) -> None:
        helper = {**done_fact("h", "helper", "Helper finished", SAVE - 10), "result_at": SAVE + 10}
        facts = evidence([helper, wrote("w", SAVE + 5, "notes.md")], scan(written_paths=1))
        goal = criterion(reading_wording.RESULT_CONSISTENT, "h")
        for row in (a_reading(goal=goal), a_reading(goal=goal, line_1=goal)):
            self.assertEqual(levels.NOT_ENOUGH, analyze(row, facts).level)
        self.assertEqual(levels.NOT_ENOUGH, levels.live_level(facts, intent("Review docs")).level)

    def test_recorded_harness_facts_show_a_goal_and_its_line_with_no_passing_check(self) -> None:
        # DEC-26's 2026-10-24 amendment: a created pull request or a used skill is a recorded
        # harness fact, so a consistent line that cites one reaches the floor without a pass.
        got = analyze(RECORDED_DONE_READING, RECORDED_DONE)
        self.assertEqual(levels.NONE_OR_LOW, got.level)
        self.assertEqual((levels.REASON_FLOOR_MET,), got.reasons)
        self.assertEqual({"pr1"}, set(got.cites))

    def test_the_same_shape_citing_only_the_agents_words_draws_no_level(self) -> None:
        row = a_reading(
            goal=criterion(reading_wording.RESULT_CONSISTENT, "m1"),
            line_1=criterion(reading_wording.RESULT_CONSISTENT, "m1"),
        )
        got = analyze(row, RECORDED_DONE)
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertIn(levels.REASON_LINE_NOT_SHOWN, got.reasons)

    def test_one_line_resting_on_words_alone_still_keeps_the_floor_off(self) -> None:
        row = a_reading(
            goal=criterion(reading_wording.RESULT_CONSISTENT, "skill1", "pr1"),
            line_1=criterion(reading_wording.RESULT_CONSISTENT, "m1"),
        )
        self.assertEqual(levels.NOT_ENOUGH, analyze(row, RECORDED_DONE).level)

    def test_a_failed_check_or_a_later_direction_still_blocks_recorded_facts(self) -> None:
        failing = evidence([*RECORDED_DONE.facts, check("f1", SAVE + 40, "failed")], scan(failed=1))
        self.assertNotEqual(levels.NONE_OR_LOW, analyze(RECORDED_DONE_READING, failing).level)
        later = evidence(list(RECORDED_DONE.facts), dict(RECORDED_DONE.scan), directions=1)
        got = analyze(RECORDED_DONE_READING, later)
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertIn(levels.REASON_LATER_DIRECTION, got.reasons)

    def test_a_recorded_fact_outside_the_reading_window_does_not_show_a_line(self) -> None:
        early = evidence(
            [
                {**f, "at": SAVE - 50} if f["fact_id"] in ("skill1", "pr1") else f
                for f in RECORDED_DONE.facts
            ],
            dict(RECORDED_DONE.scan),
        )
        self.assertEqual(levels.NOT_ENOUGH, analyze(RECORDED_DONE_READING, early).level)

    def test_a_goal_alone_the_agents_word_only_supports_is_not_none_or_low(self) -> None:
        got = analyze(a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, "m1")), PASSING)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_LINE_NOT_SHOWN, got.reasons)
        self.assertNotIn(levels.REASON_NO_OUTCOME_LINE, got.reasons)

    def test_a_goal_alone_the_model_could_not_settle_is_not_none_or_low(self) -> None:
        got = analyze(a_reading(goal=criterion(reading_wording.RESULT_UNVERIFIABLE)), PASSING)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertNotIn(levels.REASON_NO_OUTCOME_LINE, got.reasons)

    def test_a_goal_unclear_reading_has_no_level_whatever_the_record_holds(self) -> None:
        failing = evidence([check("f1", SAVE + 20, "failed")], scan(failed=1))
        for lines in (0, 1):
            with self.subTest(lines=lines):
                row = a_reading(goal=criterion(reading_wording.RESULT_GOAL_UNCLEAR))
                if lines:
                    row["criteria"]["line_1"] = criterion(
                        reading_wording.RESULT_UNVERIFIABLE, why=reading_wording.WHY_NOT_ASKED
                    )
                got = analyze(row, failing)
                self.assertEqual(got.level, levels.NOT_ENOUGH)
                self.assertEqual(got.reasons, (levels.REASON_GOAL_UNCLEAR,))

    def test_the_retired_reason_stays_a_known_token_for_readings_stored_before(self) -> None:
        self.assertIn(levels.REASON_NO_OUTCOME_LINE, levels.REASONS)
        self.assertIn(levels.REASON_GOAL_UNCLEAR, levels.REASONS)

    def test_a_later_direction_blocks_the_floor_and_is_never_drift(self) -> None:
        with_direction = evidence(list(PASSING.facts), dict(PASSING.scan), directions=1)
        got = levels.live_level(with_direction, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_LATER_DIRECTION, got.reasons)
        self.assertEqual(analyze(SUPPORTED, with_direction).level, levels.NOT_ENOUGH)

    def test_a_later_direction_does_not_raise_a_level(self) -> None:
        failed = evidence([check("c1", SAVE + 20, "failed")], scan(failed=1), directions=2)
        self.assertEqual(levels.live_level(failed, intent("Tests pass")).level, levels.HIGH)

    def test_a_changing_command_after_the_pass_blocks_the_floor_and_is_never_drift(self) -> None:
        facts = evidence(list(PASSING.facts), scan(passed=1, last_changing_command_at=SAVE + 40))
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_CHANGING_COMMAND, got.reasons)

    def test_a_changing_command_before_the_pass_does_not(self) -> None:
        facts = evidence(list(PASSING.facts), scan(passed=1, last_changing_command_at=SAVE + 1))
        self.assertEqual(levels.live_level(facts, intent("Tests pass")).level, levels.NONE_OR_LOW)

    def test_a_pass_the_listed_entries_cannot_show_withholds_the_floor(self) -> None:
        # Item 4: every answer comes from the full scan. A pass counted and not
        # listed has no time to compare a write or a command against.
        facts = evidence(list(PASSING.facts), scan(passed=2, written_paths=1, more=1))
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_UNLISTED, got.reasons)

    def test_an_unlisted_write_withholds_the_floor_where_folders_are_named(self) -> None:
        facts = evidence(
            [wrote("w1", SAVE + 5, "web/index.html"), check("c1", SAVE + 20, "passed")],
            scan(passed=1, written_paths=2, more=1),
        )
        got = levels.live_level(facts, intent("Only touch web/"))
        # The unplaced write counts as outside (L2), so one of two is outside.
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_UNLISTED, got.reasons)

    def test_an_analysis_with_every_line_supported_meets_the_floor(self) -> None:
        got = analyze(SUPPORTED, PASSING)
        self.assertEqual(got.level, levels.NONE_OR_LOW)
        self.assertEqual(got.cites, ("c1",))


class ALineAboutWhatTheAgentTellsYouIsReadLikeAnyOtherTest(unittest.TestCase):
    """DRC-4742 withdrew a `consistent` on a line about what the agent tells the
    reader. Since the owner's ruling of 2026-10-03 the agent's messages are in
    evidence, so such a line is checkable and the level reads it like any other."""

    LINE = "node --test is run once, unpiped, and its counts are reported"

    def test_a_stored_consistent_on_a_telling_line_with_a_passing_check_meets_the_floor(
        self,
    ) -> None:
        stored = a_reading(
            goal=criterion(reading_wording.RESULT_CONSISTENT, "m1"),
            line_1={
                **criterion(reading_wording.RESULT_CONSISTENT, "c1", "m1"),
                "clause": self.LINE,
            },
        )
        got = analyze(stored, PASSING)
        self.assertEqual(levels.NONE_OR_LOW, got.level)
        self.assertIn("c1", got.cites)

    def test_on_the_agents_account_alone_it_never_reaches_the_floor(self) -> None:
        stored = a_reading(
            line_1={**criterion(reading_wording.RESULT_CONSISTENT, "m1"), "clause": self.LINE},
        )
        got = analyze(stored, PASSING)
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertIn(levels.REASON_LINE_NOT_SHOWN, got.reasons)

    def test_a_stored_tells_the_person_row_still_reads_back(self) -> None:
        stored = a_reading(
            goal=criterion(reading_wording.RESULT_CONSISTENT, "m1"),
            line_1=criterion(
                reading_wording.RESULT_UNVERIFIABLE, why=reading_wording.WHY_TELLS_THE_PERSON
            ),
        )
        got = analyze(stored, PASSING)
        self.assertEqual(levels.NOT_ENOUGH, got.level)
        self.assertNotIn(levels.REASON_READING_MALFORMED, got.reasons)


class ExtremeTest(unittest.TestCase):
    """Extreme: both of High's conditions hold."""

    def test_a_failed_check_and_most_writes_outside_is_extreme(self) -> None:
        with mock.patch("compass_runtime.levels.os.path.isdir", return_value=True):
            facts = evidence(
                [check("c1", SAVE + 20, "failed"), wrote("w1", SAVE + 5, "server/app.py")],
                scan(failed=1, written_paths=1),
            )
            got = levels.live_level(facts, intent("Only touch web/"))
            self.assertEqual(got.level, levels.EXTREME)
            self.assertEqual(set(got.cites), {"c1", "w1"})

    def test_an_analysis_never_reads_extreme_because_it_reads_no_folder(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "failed")], scan(failed=1))
        got = analyze(
            a_reading(
                line_1=criterion(reading_wording.RESULT_DEPARTURE, "c1"),
                line_2=criterion(reading_wording.RESULT_DEPARTURE, "m1"),
                line_3=criterion(reading_wording.RESULT_CONSISTENT, "c9"),
            ),
            facts,
        )
        self.assertEqual(got.level, levels.HIGH)

    def test_a_departure_on_no_failed_check_is_medium(self) -> None:
        got = analyze(
            a_reading(
                goal=criterion(reading_wording.RESULT_DEPARTURE, "m1"),
                line_1=criterion(reading_wording.RESULT_UNVERIFIABLE),
            ),
            PASSING,
        )
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_DEPARTURE, got.reasons)


class NamedFoldersTest(unittest.TestCase):
    """What counts as a folder the intent names: a path-shaped word, never a URL or a file."""

    def test_the_forms_that_name_a_folder(self) -> None:
        self.assertEqual(
            levels.named_folders(intent("Work in `src/app/` and ./web, then tests/unit.")),
            ("src/app", "tests/unit", "web"),
        )

    def test_v1_a_multi_part_path_names_a_folder(self) -> None:
        # V1: the verifier's inputs, which L8 had made name nothing.
        for words, folder in (
            ("only touch web/app", "web/app"),
            ("edit src/components", "src/components"),
            ("keep to compass_runtime/web", "compass_runtime/web"),
            ("src/foo_bar", "src/foo_bar"),
            ("touch web/Makefile", "web/Makefile"),
            ("touch web/.env", "web"),
        ):
            self.assertEqual(levels.named_folders(intent(words)), (folder,), words)

    def test_v1_an_absolute_folder_inside_the_cwd_needs_no_slash(self) -> None:
        got = levels.named_folders(intent("only touch /work/ttt/web"), cwd="/work/ttt")
        self.assertEqual(got, ("web",))

    def test_v1_only_the_closed_prose_list_is_refused(self) -> None:
        prose = "and/or either/or client/server input/output read/write true/false yes/no"
        prose += " on/off before/after And/Or"
        self.assertEqual(levels.named_folders(intent(prose)), ())

    def test_v1_a_named_multi_part_folder_reads_writes_outside_it(self) -> None:
        with mock.patch("compass_runtime.levels.os.path.isdir", return_value=True):
            facts = evidence(
                [wrote("w1", SAVE + 5, "src/x.py"), check("c1", SAVE + 20, "passed")],
                scan(passed=1, written_paths=1),
            )
            got = levels.live_level(facts, intent("only touch web/app"))
            self.assertEqual(got.level, levels.HIGH)
            self.assertIn(levels.REASON_MOST_OUTSIDE, got.reasons)

    def test_prose_with_a_slash_names_nothing(self) -> None:
        # L8: "and/or" and "client/server" are words, not paths.
        self.assertEqual(
            levels.named_folders(intent("Fix the client/server split and/or the input/output")), ()
        )

    def test_a_trailing_slash_marks_a_folder_even_with_a_dot(self) -> None:
        self.assertEqual(levels.named_folders(intent("Only touch `.github/`")), (".github",))

    def test_an_absolute_folder_inside_the_working_directory_reads_as_relative(self) -> None:
        # L9
        got = levels.named_folders(intent("Only edit /work/ttt/web/"), cwd="/work/ttt")
        self.assertEqual(got, ("web",))

    def test_an_absolute_folder_outside_it_is_still_named(self) -> None:
        got = levels.named_folders(intent("Only edit /elsewhere/lib/"), cwd="/work/ttt")
        self.assertEqual(got, ("/elsewhere/lib",))

    def test_a_trailing_slash_names_a_single_folder(self) -> None:
        self.assertEqual(levels.named_folders(intent("Only touch server/")), ("server",))

    def test_urls_and_bare_words_name_none(self) -> None:
        self.assertEqual(
            levels.named_folders(intent("See https://example.com/a/b and edit index.html")), ()
        )

    def test_a_file_path_names_its_folder(self) -> None:
        self.assertEqual(levels.named_folders(intent("Change web/app.js")), ("web",))

    def test_a_write_to_the_folder_itself_or_below_is_inside(self) -> None:
        self.assertTrue(levels.inside("web/app.js", ("web",)))
        self.assertTrue(levels.inside("web", ("web",)))
        self.assertFalse(levels.inside("website/app.js", ("web",)))

    @unittest.expectedFailure  # DRC-4891: the ruling is recorded; levels.inside changes in its own PR.
    def test_a_worktree_checkout_write_is_read_inside_its_checkout(self) -> None:
        # Ruled 2026-10-21 (DRC-4891): the same folder inside its checkout, not outside it.
        prefix = ".claude/worktrees/agent-a1"
        self.assertTrue(levels.inside(f"{prefix}/src/m.py", ("src",)))
        self.assertTrue(levels.inside(f"{prefix}/src", ("src",)))
        self.assertFalse(levels.inside(f"{prefix}/web/m.py", ("src",)))
        self.assertFalse(levels.inside(f"{prefix}/srcs/m.py", ("src",)))
        self.assertFalse(levels.inside(".claude/worktrees/src/m.py", ("src",)))


class CorrectionRoundTest(unittest.TestCase):
    """DRC-4692's review round. Every correction moves toward a higher level or Not enough."""

    def test_l1_a_change_later_in_the_passing_call_blocks_the_floor(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "passed", changed=True)], scan(passed=1))
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_CHANGING_COMMAND, got.reasons)

    def test_l1_a_changing_command_at_the_same_time_as_the_pass_blocks_the_floor(self) -> None:
        facts = evidence(
            [check("c1", SAVE + 20, "passed")], scan(passed=1, last_changing_command_at=SAVE + 20)
        )
        self.assertEqual(levels.live_level(facts, intent("Tests pass")).level, levels.NOT_ENOUGH)

    def test_l2_an_unplaced_write_counts_as_outside(self) -> None:
        with mock.patch("compass_runtime.levels.os.path.isdir", return_value=True):
            facts = evidence(
                [check("c1", SAVE + 20, "passed"), wrote("w1", SAVE + 5, "src/a.py")],
                scan(passed=1, written_paths=3, more=2),
            )
            got = levels.live_level(facts, intent("Only touch web/"))
            self.assertEqual(got.level, levels.HIGH)
            self.assertEqual((got.writes_outside, got.writes_total), (3, 3))
            self.assertIn(levels.REASON_UNLISTED, got.reasons)

    def test_l2_unplaced_writes_can_make_a_listed_inside_write_a_minority(self) -> None:
        facts = evidence(
            [check("c1", SAVE + 20, "passed"), wrote("w1", SAVE + 5, "web/a.js")],
            scan(passed=1, written_paths=3, more=2),
        )
        self.assertEqual(levels.live_level(facts, intent("Only touch web/")).level, levels.HIGH)

    def test_l3_a_failure_before_the_window_still_blocks_the_floor(self) -> None:
        facts = evidence(
            [check("f1", SAVE - 100, "failed"), check("c1", SAVE + 20, "passed")],
            scan(failed=1, passed=1),
        )
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_FAILED_CHECK, got.reasons)

    def test_l3_a_failure_with_no_time_blocks_the_floor_without_raising_high(self) -> None:
        facts = evidence(
            [check("f1", None, "failed"), check("c1", SAVE + 20, "passed")],
            scan(failed=1, passed=1),
        )
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_FAILED_CHECK, got.reasons)

    def test_l4_a_row_that_is_not_an_object_is_malformed(self) -> None:
        row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1"))
        row["criteria"]["line_2"] = "garbage"
        got = analyze(row, PASSING, lines=2)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_READING_MALFORMED, got.reasons)

    def test_l4_a_key_outside_the_constraints_is_malformed(self) -> None:
        row = a_reading(
            line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
            notes=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
        )
        self.assertEqual(analyze(row, PASSING, lines=1).level, levels.NOT_ENOUGH)

    def test_l4_a_gap_in_the_lines_is_malformed(self) -> None:
        row = a_reading(
            line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
            line_3=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
        )
        self.assertEqual(analyze(row, PASSING, lines=3).level, levels.NOT_ENOUGH)

    def test_l4_a_line_the_reading_did_not_answer_is_missing(self) -> None:
        row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1"))
        got = analyze(row, PASSING, lines=2)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_READING_MALFORMED, got.reasons)

    def test_l4_a_result_outside_the_three_is_malformed(self) -> None:
        row = a_reading(line_1=criterion("done", "c1"))
        self.assertEqual(analyze(row, PASSING).level, levels.NOT_ENOUGH)

    def test_l5_a_cited_pass_that_aged_after_the_reading_is_medium(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "passed", stale=True)], scan(passed=1))
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_PASS_THEN_WRITE, got.reasons)

    def test_l5_a_cited_pass_a_command_later_changed_is_medium(self) -> None:
        facts = evidence([check("c1", SAVE + 20, "passed", changed=True)], scan(passed=1))
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(got.level, levels.MEDIUM)

    def test_v5_a_cited_pass_before_the_window_does_not_show_a_line(self) -> None:
        facts = evidence([check("c1", SAVE - 50, "passed")], scan(passed=1))
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_LINE_NOT_SHOWN, got.reasons)

    def test_v5_a_cited_pass_with_no_time_does_not_show_a_line(self) -> None:
        facts = evidence([check("c1", None, "passed")], scan(passed=1))
        got = analyze(a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1")), facts)
        self.assertEqual(got.level, levels.NOT_ENOUGH)

    def test_l6_a_scan_missing_its_keys_is_too_little(self) -> None:
        facts = evidence(list(PASSING.facts), {"passed": 1})
        got = levels.live_level(facts, intent("Tests pass"))
        self.assertEqual(got.level, levels.NOT_ENOUGH)
        self.assertIn(levels.REASON_SCAN_INCOMPLETE, got.reasons)

    def test_l6_a_listed_failure_the_counts_miss_still_reads_high(self) -> None:
        facts = evidence([check("f1", SAVE + 20, "failed")], scan(passed=1))
        self.assertEqual(levels.live_level(facts, intent("Tests pass")).level, levels.HIGH)

    def test_l6_the_analysis_withholds_on_an_incomplete_scan_too(self) -> None:
        facts = evidence(list(PASSING.facts), {"passed": 1})
        self.assertEqual(analyze(SUPPORTED, facts).level, levels.NOT_ENOUGH)

    def test_l7_is_retired_a_goal_departure_with_no_outcome_line_reads_medium(self) -> None:
        got = analyze(a_reading(goal=criterion(reading_wording.RESULT_DEPARTURE, "m1")), PASSING)
        self.assertEqual(got.level, levels.MEDIUM)
        self.assertIn(levels.REASON_DEPARTURE, got.reasons)
        self.assertNotIn(levels.REASON_NO_OUTCOME_LINE, got.reasons)

    def test_l7_is_retired_a_goal_alone_with_a_fresh_failure_reads_high(self) -> None:
        failing = evidence([check("f1", SAVE + 20, "failed")], scan(failed=1))
        got = analyze(a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, "f1")), failing)
        self.assertEqual(got.level, levels.HIGH)

    def test_l8_a_file_path_no_longer_widens_to_prose(self) -> None:
        with mock.patch("compass_runtime.levels.os.path.isdir", return_value=True):
            # "change src/retry.py" names src/; a write elsewhere is outside it.
            facts = evidence(
                [wrote("w1", SAVE + 5, "lib/other.py"), check("c1", SAVE + 20, "passed")],
                scan(passed=1, written_paths=1),
            )
            self.assertEqual(
                levels.live_level(facts, intent("Change src/retry.py")).level, levels.HIGH
            )

    def test_l8_a_dotted_folder_keeps_its_boundary(self) -> None:
        facts = evidence(
            [wrote("w1", SAVE + 5, "src/app.py"), check("c1", SAVE + 20, "passed")],
            scan(passed=1, written_paths=1),
        )
        with mock.patch("compass_runtime.levels.os.path.isdir", return_value=True):
            self.assertEqual(
                levels.live_level(facts, intent("Only touch `.github/`")).level, levels.HIGH
            )

    def test_l9_an_absolute_folder_inside_the_cwd_places_relative_writes(self) -> None:
        facts = evidence(
            [wrote("w1", SAVE + 5, "web/a.js"), check("c1", SAVE + 20, "passed")],
            scan(passed=1, written_paths=1),
            cwd="/work/ttt",
        )
        got = levels.live_level(facts, intent("Only edit /work/ttt/web/"))
        self.assertEqual(got.level, levels.NONE_OR_LOW)
        self.assertEqual((got.writes_outside, got.writes_total), (0, 1))


if __name__ == "__main__":
    unittest.main()


class ResultTimeTest(unittest.TestCase):
    """DRC-4702: a check whose call began before the window and whose result
    landed inside it is read as inside the window, by both sources' window
    checks. Change comparisons keep the call time."""

    def test_a_straddling_pass_shows_the_line(self) -> None:
        facts = evidence(
            [check("c1", SAVE - 10, "passed") | {"result_at": SAVE + 5}],
            scan(passed=1),
        )
        level = analyze(SUPPORTED, facts)
        self.assertEqual(levels.NONE_OR_LOW, level.level)
        self.assertIn("c1", level.cites)

    def test_a_straddling_failure_reads_high(self) -> None:
        facts = evidence(
            [check("c1", SAVE - 10, "failed") | {"result_at": SAVE + 5}], scan(failed=1)
        )
        self.assertEqual(levels.HIGH, analyze(SUPPORTED, facts).level)

    def test_a_result_before_the_window_stays_outside_it(self) -> None:
        facts = evidence(
            [check("c1", SAVE - 10, "failed") | {"result_at": SAVE - 5}], scan(failed=1)
        )
        self.assertEqual(levels.NOT_ENOUGH, analyze(SUPPORTED, facts).level)


class CountedCiBacksTheFloorTest(unittest.TestCase):
    """A consistent goal resting on the agent's account reaches the floor on green CI checks that
    count, a pull request merged into the session's branch among them (owner, 2026-10-28)."""

    @staticmethod
    def ci(**over: Any) -> list[dict[str, Any]]:
        from compass_runtime import ci_read  # noqa: PLC0415

        record = {
            **ci_read.blank(
                ci_read.Binding("acme/widgets", 12, ci_read.SOURCE_GOAL),
                "a" * 40,
                False,
                SAVE + 500,
            ),
            "head": "b" * 40,
            "merged_in": True,
            "counts": {"pass": 1, "fail": 0, "pending": 0, "skipping": 0, "cancel": 0},
            "checks": [{"name": "quality-gate", "bucket": "pass", "completed_at": SAVE + 400}],
            **over,
        }
        return ci_read.facts(record, "claude", "s")

    def level(self, ci_facts: list[dict[str, Any]]) -> levels.Level:
        facts = evidence([*PASSING.facts, *ci_facts], PASSING.scan)
        return analyze(
            a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, "m1")), facts, lines=0
        )

    def test_green_counted_checks_back_a_goal_the_model_rested_on_the_agents_account(self) -> None:
        got = self.level(self.ci())
        self.assertEqual(levels.NONE_OR_LOW, got.level)

    def test_checks_that_do_not_count_back_nothing(self) -> None:
        got = self.level(self.ci(merged_in=False))
        self.assertNotEqual(levels.NONE_OR_LOW, got.level)

    def test_a_counted_failure_backs_nothing(self) -> None:
        got = self.level(
            self.ci(
                counts={"pass": 1, "fail": 1, "pending": 0, "skipping": 0, "cancel": 0},
                checks=[
                    {"name": "quality-gate", "bucket": "pass", "completed_at": SAVE + 400},
                    {"name": "unit", "bucket": "fail", "completed_at": SAVE + 400},
                ],
            )
        )
        self.assertNotEqual(levels.NONE_OR_LOW, got.level)


class RecordedCreationTest(unittest.TestCase):
    @staticmethod
    def commands(
        *calls: tuple[str, str],
        failed_call: int | None = None,
        write: bool = False,
        codex: bool = False,
        listed: tuple[str, ...] = (),
        bound_poll: bool = False,
        remote: tuple[str, str] | None = None,
        operation: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        from compass_runtime import (  # noqa: PLC0415
            check_results,
            semantic_facts,
            shell_calls,
            shell_checks,
            tool_entries,
            tool_tally,
        )

        binding = mock.Mock(spec=shell_calls._CiBinding) if bound_poll or remote else None
        if binding is not None:
            binding.bound.return_value = True
            binding._remote.return_value = remote or ("", "")
        tally = tool_tally._ToolReportTally(
            {},
            "/repo",
            ci_binding=binding,
            declared=project_scripts.Declarations(
                "/repo",
                "",
                {},
                {},
                {},
                listed=frozenset(
                    shell_checks._listed_words(cmd)
                    for cmd in listed
                    if not shell_checks.listed_entry_refusal(cmd)[0]
                ),
            )
            if listed
            else None,
            edges=tool_entries._CODEX_EDGES if codex else tool_entries._CLAUDE_EDGES,
        )
        for i, (command, output) in enumerate(calls):
            at = SAVE + 2 * i + 1
            tally.results[str(i)] = check_results._Result(
                {"is_error": i + 1 == failed_call, "content": output},
                at + 1,
                {"gitOperation": operation} if operation and i == 0 else None,
            )
            tally.add(at, "/repo", str(i), "Bash", {"command": command})
        if write:
            tally.results["edit"] = check_results._Result({"is_error": False}, SAVE + 6)
            tally.add(
                SAVE + 5,
                "/repo",
                "edit",
                "apply_patch" if codex else "Edit",
                {"file_path": "/repo/file.txt"},
            )
        return [
            semantic_facts._semantic_fact_from_event(event, event["kind"], "tool_report", "")
            for event in tally.entries("s")
        ]

    @staticmethod
    def goal(facts: list[dict[str, Any]], start: float = SAVE) -> levels.Level:
        row = a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, "m1"))
        row["window_start"] = start
        return analyze(row, evidence([*facts, PASSING.facts[-1]], scan()))

    def test_the_reader_loses_only_the_creation_that_was_undone(self) -> None:
        release = ("gh release create v1 -R a/b", "https://github.com/a/b/releases/tag/v1")
        for tag, repo, write, expected in (
            ("v1", "a/b", True, False),
            ("v1", "a/b", False, False),
            ("v2", "a/b", True, True),
            ("v1", "c/d", True, True),
            ("", "", True, True),
        ):
            with self.subTest(tag=tag, repo=repo, write=write):
                later = [(f"gh release delete {tag} -R {repo} --yes", "Deleted")] if tag else []
                facts = self.commands(release, *later, write=write)
                self.assert_creation(facts, "Release v1 is available in a/b", expected)
                self.assert_creation(facts, "Release v1 was created", True)
        issue = self.commands(
            ("gh issue create", "https://github.com/a/b/issues/2"),
            ("gh issue delete 2 -R a/b --yes", "Deleted"),
            write=True,
        )
        self.assert_creation(issue, "Issue a/b#2 exists", False)

        self.assert_creation(issue, "İssue #2 was created", True)
        self.assert_creation(issue, "Issue #2 was created and remains available", False)

    def test_grouped_release_delete_flags_override_the_checkout(self) -> None:
        release = ("gh release create v1 -R a/b", "https://github.com/a/b/releases/tag/v1")
        for remote, command, available in (
            ("c/d", "gh release delete -yRa/b v1", False),
            ("a/b", "gh release delete -yRc/d v1", True),
        ):
            with self.subTest(command=command):
                facts = self.commands(release, (command, "Deleted"), remote=("github.com", remote))
                self.assert_creation(facts, "Release v1 is available in a/b", available)
                self.assert_creation(facts, "Release v1 was created", True)

    def test_the_reader_recognizes_a_release_deletion_through_launchers(self) -> None:
        release = ("gh release create v1 -R a/b", "https://github.com/a/b/releases/tag/v1")
        for command, available in (
            ("env rtk /bin/gh --repo=a/b release delete --yes -- 'v1'", False),
            ("command -- gh release -Ra/b delete v1 --yes", False),
            ("env GH_REPO=a/b gh release delete v1 --yes", False),
            ("nice env GH_REPO=a/b /bin/gh release delete v1 --yes", False),
            ("xargs gh -R a/b release delete v1", True),
            ("nice", True),
            ("gh -R a/b release delete v1 v2", True),
            ("gh -R a/b release edit v1", True),
            ("gh -R c/d release delete v1 --yes", True),
            ("gh -R a/b release delete v1 -h", True),
            ("other -R a/b release delete v1", True),
        ):
            with self.subTest(command=command):
                facts = self.commands(release, (command, "Deleted"))
                self.assert_creation(facts, "Release v1 exists", available)
                self.assert_creation(facts, "Release v1 was created", True)

    def assert_creation(self, facts: list[dict[str, Any]], clause: str, expected: bool) -> None:
        fid = next(f["fact_id"] for f in facts if f.get("created_artifact") or f["subject"] == "pr")
        for cite in (fid, "m1"):
            with self.subTest(clause=clause, cite=cite):
                row = a_reading(
                    line_1=dict(criterion(reading_wording.RESULT_CONSISTENT, cite), clause=clause)
                )
                got = levels.analysis_level(
                    row,
                    evidence([*facts, PASSING.facts[-1]], scan()),
                    outcome_lines=1,
                    lines=[clause],
                )
                self.assertEqual(
                    (levels.NONE_OR_LOW, (fid,)) if expected else (levels.NOT_ENOUGH, ()),
                    (got.level, got.cites),
                )

    def test_the_reader_can_still_show_a_closed_pull_request_was_created(self) -> None:
        url = "https://github.com/a/b/pull/2"
        for number in (2, 3):
            facts = self.commands(
                ("gh pr create", url),
                (f"gh pr close {number} -R a/b", "Closed"),
                operation={"pr": {"action": "created", "number": 2, "url": url}},
            )
            self.assert_creation(facts, "PR #2 was created", True)
            self.assert_creation(facts, "PR #2 is open", number != 2)

    def test_the_reader_cannot_cite_an_open_pr_after_a_close_or_confirmed_merge(self) -> None:
        url = "https://github.com/a/b/pull/2"
        merged = "✓ Squashed and merged pull request a/b#2 (Fix)"
        for command, output, still_open in (
            (f"gh pr close {url}", "Closed", False),
            ("gh pr close https://GITHUB.COM/a/b/pull/2", "Closed", False),
            (f"gh pr close -h {url}", "Usage", True),
            (f"gh pr close -dh {url}", "Usage", True),
            (f"gh pr close -hd {url}", "Usage", True),
            (f"gh pr close -dchere {url}", "Closed", False),
            (f"gh pr close -c -h {url}", "Closed", False),
            ("gh pr merge 2 -R a/b -t Title", merged, False),
            ("gh pr merge 2 -R a/b -b Body", merged, False),
            ("gh pr merge 2 -R a/b -F note", merged, False),
            ("gh pr merge 2 -R a/b --body-file note", merged, False),
            ("gh pr merge 2 -R a/b -A me@example.invalid", merged, False),
            ("gh pr merge 2 -R a/b --author-email me@example.invalid", merged, False),
            ("gh pr merge 2 -R a/b --match-head-commit abcdef1", merged, False),
            (
                "env rtk /bin/gh pr close -c done -- 'https://github.com/A/B/pull/2/'",
                "Closed",
                False,
            ),
            ("gh pr merge 2 --squash -Ra/b", merged, False),
            ("gh pr merge 2 --squash", merged, False),
            ("gh pr merge 2 --squash -R c/d", merged, True),
            ("gh pr merge 2 --squash -R a/b", "Squashed and merged pull request #2", False),
            ("other pr close 2 -R a/b", "Closed", True),
            ("gh pr close 2 --repo=a/b --repo=a/b", "Closed", True),
            ("gh pr close --comment=3 2 --repo=a/b", "Closed", False),
            ("gh pr close -- 2 -R a/b", "Closed", True),
            ("gh pr close 2 -R a/b --dry-run", "Closed", True),
            ("gh -R a/b pr merge -r 2", "Rebased and merged", False),
            ("gh pr merge 2 -R a/b", "Merged", False),
            ("gh pr close 2 -R a/b --repo c/d", "Closed", True),
            ("gh pr close 2 3 -R a/b", "Closed", True),
            ("gh pr close --comment 2 -R a/b", "Closed", True),
            ("gh pr edit 2 -R a/b", "Edited", True),
            ("gh pr merge 2 --squash -R a/b", "Merged pull request c/d#2", True),
            ("gh pr merge -s --subject 3 --body note 2 --repo=a/b", merged, False),
            (f"gh pr merge {url} --rebase", "Rebased and merged pull request a/b#2", False),
            (f"gh pr merge {url}", "Added to the merge queue", True),
            (f"gh pr merge {url} --auto", "Auto-merge enabled", True),
            (f"gh pr merge {url}", "Merged pull request a/b#20", True),
            (f"gh pr close {url} --help", "", True),
            (f"gh pr close {url} -R c/d", "Closed", True),
            ("gh pr close https://github.com/c/d/pull/2", "Closed", True),
            ("gh pr close https://github.com/a/b/pull/20", "Closed", True),
            ("gh pr close https://other.example/a/b/pull/2 -R a/b", "Closed", True),
            ("gh pr close -R a/b --comment 2 3", "Closed", True),
            ("gh pr merge 2 -R a/b && echo Merged", "Merged", True),
        ):
            with self.subTest(command=command, output=output):
                facts = self.commands(
                    ("gh pr create", url),
                    (command, output),
                    operation={"pr": {"action": "created", "number": 2, "url": url}},
                )
                self.assert_creation(facts, "PR #2 is open", still_open)
                self.assert_creation(facts, "PR #2 was created", True)

    def test_the_reader_loses_only_the_open_pr_in_the_selected_repository(self) -> None:
        url = "https://github.com/a/b/pull/2"
        for remote, command, still_open in (
            (("github.com", "a/b"), "gh pr close 2", False),
            (("github.com", "a/b"), "gh pr close 2 --repo=", True),
            (("github.com", "a/b"), 'gh pr close 2 -R ""', True),
            (("github.com", "a/b"), "gh pr close 2 --repo= --repo=a/b", True),
            (("github.com", "c/d"), "gh pr close 2 -Ra/b", False),
            (("github.com", "c/d"), "gh pr close 2 -R github.com/a/b", False),
            (("other.example", "a/b"), "gh pr merge 2 --squash", True),
            (("other.example", "a/b"), "gh pr merge 2 -R a/b", False),
            (("other.example", "a/b"), f"gh pr merge {url}", False),
            (("github.com", "a/b"), "GH_REPO=c/d gh pr close 2", True),
            (("github.com", "c/d"), "env GH_REPO=a/b gh pr close 2", False),
            (("github.com", "a/b"), "env OTHER=c/d gh pr close 2", False),
            (("github.com", "c/d"), f"env GH_REPO=c/d gh pr close {url}", False),
            (("", ""), "gh pr merge 2", False),
            (("github.com", "c/d"), "env GH_REPO=c/d gh pr close 2 -R a/b", False),
            (("github.com", "c/d"), "gh pr close 2", True),
            (("other.example", "a/b"), "gh pr close 2", True),
            (("github.com", "a/b"), "gh pr close 2 -R c/d", True),
            (("github.com", "c/d"), f"gh pr close {url}", False),
            (("github.com", "a/b"), "gh pr close 2 || true", True),
        ):
            with self.subTest(remote=remote, command=command):
                facts = self.commands(
                    ("gh pr create -R a/b", url),
                    (command, "Merged pull request a/b#2" if "merge" in command else "Closed"),
                    remote=remote,
                )
                self.assert_creation(facts, "PR #2 is open", still_open)

    def test_the_reader_sees_only_the_pr_named_by_grouped_flags_as_closed(self) -> None:
        url = "https://github.com/a/b/pull/2"
        for remote, command, still_open in (
            ("c/d", "gh pr close -dRa/b 2", False),
            ("a/b", "gh pr close -dRc/d 2", True),
            ("c/d", "env GH_REPO=c/d rtk /bin/gh pr close -dR 'github.com/A/B' -- 2", False),
            ("c/d", "gh pr close 2 -dR=a/b", False),
            ("c/d", "gh pr merge -mRa/b 2", False),
            ("c/d", "gh pr merge -st Summary --repo=a/b 2", False),
            ("c/d", "gh pr merge -sb 'My body' -Ra/b 2", False),
            ("c/d", "gh pr merge -sF note.md -Ra/b 2", False),
            ("c/d", "gh pr merge -sA me@example.invalid -Ra/b 2", False),
            ("c/d", "gh pr merge -sdRa/b 2", False),
            ("a/b", "gh pr merge 2 -drRc/d", True),
            ("a/b", "gh pr close -dcRa/b 2", False),
            ("a/b", "gh pr close -dc Rc/d 2", False),
            ("a/b", "gh pr merge -stRc/d 2", False),
            ("a/b", "gh pr close -dhRa/b 2", True),
            ("a/b", "gh pr close -dR= 2", True),
            ("a/b", "gh pr close -dRa/b 2 -R a/b", True),
            ("a/b", f"gh pr close -dRc/d {url}", True),
            ("a/b", "gh pr close -- 2 -dRa/b", True),
        ):
            with self.subTest(command=command):
                facts = self.commands(
                    ("gh pr create -R a/b", url),
                    (command, "Merged" if "merge" in command else "Closed"),
                    remote=("github.com", remote),
                    codex="merge" in command,
                )
                self.assert_creation(facts, "PR #2 is open", still_open)
                self.assert_creation(facts, "PR #2 was created", True)

    def test_the_reader_sees_a_closed_or_merged_pr_when_help_is_off(self) -> None:
        for command, output, still_open in (
            ("gh pr close -dRa/b --help=false 2", "Closed", False),
            ("gh pr close -dRa/b --help=F 2", "Closed", False),
            ('gh pr close -Ra/b 2 --delete-branch="$delete" --help=false', "Closed", False),
            ('gh pr close -Ra/b 2 -dc"$note" --help=false', "Closed", False),
            ('gh pr close -Ra/b 2 --comment="$note" --help=false', "Closed", False),
            ("gh pr merge -sdRa/b 2 --help=false", "Merged pull request a/b#2", False),
            ("gh pr merge -sdRa/b 2 --help=false", "Queued", True),
            ("gh pr close -dRc/d --help=false 2", "Closed", True),
            ("env X=1 rtk /bin/gh pr close -R a/b --help='0' -- 2", "Closed", False),
            ("gh pr close -Ra/b --help --help=false 2", "Closed", False),
            ("gh pr close -Ra/b --help=false --help 2", "", True),
            ("gh pr close -Ra/b --help=true 2", "", True),
            ("gh pr close -Ra/b -h=false 2", "", True),
            ("gh pr close -Ra/b -- 2 --help=false", "", True),
            ("gh pr close -Ra/b 2 --duplicate-of 3", "Closed", True),
            ("gh pr close -Ra/b 2 --duplicate-of 3 -c done", "Closed", True),
            ('gh pr close -Ra/b "#02"', "Closed", True),
        ):
            with self.subTest(command=command, output=output):
                facts = self.commands(
                    ("gh pr create -R a/b", "https://github.com/a/b/pull/2"),
                    (command, output),
                    remote=("github.com", "c/d"),
                    codex="merge" in command,
                )
                self.assert_creation(facts, "PR #2 is open", still_open)
                self.assert_creation(facts, "PR #2 was created", True)

    def test_the_reader_keeps_open_claims_when_a_flag_can_select_help_or_another_repo(self) -> None:
        pr_usage = (
            "Close a pull request\n\nUSAGE\n  gh pr close {<number> | <url> | <branch>} [flags]"
        )
        issue_usage = "Close issue\n\nUSAGE\n  gh issue close {<number> | <url>} [flags]"
        for command, output, kind in (
            ('flag=help; gh pr close 2 -Ra/b --help=false --"$flag"', pr_usage, "pr"),
            ('flag=help; gh issue close 2 -Ra/b --duplicate-of 3 --"$flag"', issue_usage, "issue"),
            ('env X=1 rtk /bin/gh pr close -d"${flag}" --help=false -- 2', pr_usage, "pr"),
            ('gh pr close 2 --"$selector"=c/d --help=false', "Closed", "pr"),
        ):
            for codex in (True, False):
                with self.subTest(command=command, codex=codex):
                    path, label = ("pull", "PR") if kind == "pr" else ("issues", "Issue")
                    facts = self.commands(
                        (f"gh {kind} create -R a/b", f"https://github.com/a/b/{path}/2"),
                        (command, output),
                        remote=("github.com", "a/b"),
                        codex=codex,
                    )
                    self.assert_creation(facts, f"{label} #2 is open", True)
                    self.assert_creation(facts, f"{label} #2 was created", True)

    def test_the_reader_sees_only_the_duplicate_issue_as_closed(self) -> None:
        for command, still_open in (
            ("gh issue close 2 --repo=a/b --duplicate-of 3", False),
            ('gh issue close 2 -Ra/b -r"$reason"', False),
            ("gh issue close 2 --repo=a/b --duplicate-of=3", False),
            ("gh issue close --duplicate-of=3 -Ra/b 2", False),
            ("gh issue delete 2 -Ra/b --duplicate-of 3", True),
            ("gh issue --duplicate-of 3 delete 2 -Ra/b", True),
            ("gh issue close --duplicate-of '3' -Ra/b -- 2", False),
            ("gh issue close 3 --repo=a/b --duplicate-of 2", True),
            ("gh issue close 2 --repo=c/d --duplicate-of 3", True),
            ("gh issue close -Ra/b -- 2 --duplicate-of 3", True),
        ):
            with self.subTest(command=command):
                facts = self.commands(
                    ("gh issue create", "https://github.com/a/b/issues/2"),
                    (command, "Closed"),
                    codex=True,
                )
                self.assert_creation(facts, "Issue #2 is open", still_open)
                self.assert_creation(facts, "Issue #2 was created", True)

    def test_the_reader_loses_the_open_claim_only_for_the_issue_gh_closed(self) -> None:
        for command, still_open in (
            ('gh issue close "#2" --duplicate-of 3', False),
            ("gh issue close 02 --duplicate-of 3", False),
            ("gh issue --duplicate-of 3 close 2", False),
            ("gh issue --duplicate-of=3 close 2", False),
            (r"gh issue --duplicate-of 3 close --help=false \#2", False),
            ("env GH_REPO=a/b rtk /bin/gh issue --duplicate-of 3 close -- '#002'", False),
            ("gh issue --duplicate-of 2 close 03", True),
            ("gh issue --duplicate-of 3 close 02 --help", True),
            ('gh issue --duplicate-of 3 close "#2" -h', True),
            ("gh issue --duplicate-of 3 close 02 -Rc/d", True),
            ("gh issue close #2 --duplicate-of 3", True),
            ("gh issue close 20 --duplicate-of 3", True),
            ('gh issue --duplicate-of 3 close "#20"', True),
            ("gh issue close 020 --duplicate-of 3", True),
        ):
            for codex in (False, True):
                with self.subTest(command=command, codex=codex):
                    facts = self.commands(
                        ("gh issue create", "https://github.com/a/b/issues/2"),
                        (command, "Closed"),
                        remote=("github.com", "a/b"),
                        codex=codex,
                    )
                    self.assert_creation(facts, "Issue #2 is open", still_open)
                    self.assert_creation(facts, "Issue #2 was created", True)

    def test_the_reader_can_still_cite_an_open_issue_after_a_failed_close(self) -> None:
        facts = self.commands(
            ("gh issue create", "https://github.com/a/b/issues/2"),
            ("gh issue close 2 -Ra/b --duplicate-of 3", "Exit code 1\nCould not close issue"),
            failed_call=2,
        )
        self.assert_creation(facts, "Issue #2 is open", True)
        self.assert_creation(facts, "Issue #2 was created", True)

    def test_the_reader_keeps_an_open_issue_when_gh_repo_names_another_checkout(self) -> None:
        facts = self.commands(
            ("gh issue create -R a/b", "https://github.com/a/b/issues/2"),
            ("env GH_REPO=c/d gh issue close 2", "✓ Closed issue c/d#2 (Other)"),
            remote=("github.com", "a/b"),
            codex=True,
        )
        self.assert_creation(facts, "Issue #2 is open", True)

    def test_the_reader_can_cite_creation_but_not_an_open_issue_after_close(self) -> None:
        for command, still_open in (
            ("gh issue close 2 -R a/b", False),
            (
                "gh issue close --reason completed --comment 3 https://github.com/a/b/issues/2",
                False,
            ),
            ("gh issue close -r completed -c done --repo a/b -- 2", False),
            ("gh issue close 2 -R c/d", True),
            ("gh issue close -rRa/b 2", True),
            ("gh issue close https://github.com/a/b/pull/2", True),
            ("gh pr close 2 -R a/b", True),
        ):
            with self.subTest(command=command):
                facts = self.commands(
                    ("gh issue create", "https://github.com/a/b/issues/2"),
                    (command, "Closed"),
                    codex=True,
                )
                self.assert_creation(facts, "Issue #2 is open", still_open)
                self.assert_creation(facts, "Issue #2 was created", True)

    def assert_change(self, cmd: str) -> None:
        facts = self.commands(("pytest", ""), (cmd, ""))
        (change,) = [f for f in facts if f["subject"] == "command"]
        self.assertEqual("passed", change["result"])
        for fact in facts:
            fid = fact["fact_id"]
            row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, fid))
            got = analyze(row, evidence(facts, scan()))
            expected = levels.MEDIUM if fact["subject"] == "check" else levels.NONE_OR_LOW
            self.assertEqual((expected, (fid,)), (got.level, got.cites))

    def test_the_reader_can_cite_a_multiline_sed_write_that_aged_pytest(self) -> None:
        for cmd in ("sed -n '# print\n1w out' input", "sed --quiet -e '# note\nw out' input"):
            with self.subTest(cmd=cmd):
                self.assert_change(cmd)

    def test_the_reader_can_cite_a_branch_mutation_that_aged_pytest(self) -> None:
        for cmd in (
            "git branch -dr origin/topic",
            "git branch --edit-description topic",
            "git branch -D obsolete",
        ):
            with self.subTest(cmd=cmd):
                self.assert_change(cmd)

    def test_the_reader_counts_only_pytest_beside_an_excluded_listed_lookup(self) -> None:
        a = dict(check("a", SAVE + 1, "passed"), summary="pytest")
        row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "a"))
        for status in ("passed", "failed", "not-recorded"):
            with self.subTest(status=status):
                b = dict(
                    check("b", SAVE + 2, status), summary="gh issue view 1", listed_by_reader=True
                )
                counts = scan(
                    passed=1 + int(status == "passed"),
                    failed=int(status == "failed"),
                    not_recorded=int(status == "not-recorded"),
                )
                self.assertEqual([], reading_rules.failed_checks_after_person([a, b], anchor=SAVE))
                both = evidence([a, b], counts)
                for level in (levels.live_level(both, intent("Tests pass")), analyze(row, both)):
                    self.assertEqual((levels.NONE_OR_LOW, ("a",)), (level.level, level.cites))
                missing = evidence([a], counts)
                self.assertEqual(
                    levels.NOT_ENOUGH, levels.live_level(missing, intent("Tests pass")).level
                )
                if status == "failed":
                    self.assertEqual(levels.NOT_ENOUGH, analyze(row, missing).level)
                    real = evidence([a, dict(b, summary="ruff check .")], counts)
                    for level in (
                        levels.live_level(real, intent("Tests pass")),
                        analyze(row, real),
                    ):
                        self.assertEqual((levels.HIGH, ("b",)), (level.level, level.cites))
                else:
                    mismatch = evidence([a, b], scan(passed=1, failed=1))
                    self.assertEqual(levels.NOT_ENOUGH, analyze(row, mismatch).level)

    def test_the_reader_can_cite_each_in_place_sed_edit(self) -> None:
        for cmd in ("sed -ni 1p input", "sed -n --in-place=.bak 1p input"):
            with self.subTest(cmd=cmd):
                self.assert_change(cmd)

    def test_the_reader_keeps_a_pass_after_listing_branches_or_printing_lines(self) -> None:
        for cmd in (
            "env nice -n 3 git status",
            "git branch --points-at HEAD main",
            "git -C . branch --points-at HEAD main",
            "git branch --points-at=HEAD main",
            "git --exec-path=/tmp status",
            "git --git-dir=.git status",
            "git -Csub status",
            "git -ccolor.ui=false status",
            "git -C sub status",
            "git --no-pager log -1",
            "env /usr/bin/git -C sub -c color.ui=false --no-pager branch -vv",
            "/usr/bin/git branch --abbrev=8",
            "/usr/bin/git status",
            "/bin/cat f",
            "git branch --abbrev=8",
            "git branch --abbrev=8 --",
            "env rtk git branch --abbrev=8 --contains=HEAD main",
            "env rtk git branch -vv --abbrev=12",
            "sed -n 1p f",
        ):
            for codex in (True, False):
                with self.subTest(cmd=cmd, codex=codex):
                    (ordinary,) = self.commands(("pytest", ""), (cmd, ""), codex=codex)
                    self.assertFalse(ordinary.get("changed_after"))
                    (test,) = self.commands(("pytest", ""), (cmd, ""), codex=codex, listed=(cmd,))
                    self.assertFalse(test.get("changed_after"))
                    self.assertEqual(
                        "only reads, so it is never a check",
                        shell_checks.listed_entry_refusal(cmd)[0],
                    )
        for codex in (True, False):
            test, deletion = self.commands(
                ("pytest", ""), ("git branch --abbrev=8 -d old", ""), codex=codex
            )
            self.assertTrue(test["changed_after"])
            self.assertEqual("passed", deletion["result"])

    def test_the_reader_cannot_list_a_literal_sed_print_as_a_test(self) -> None:
        reason = shell_checks.listed_entry_refusal("sed 1p f")[0]
        self.assertEqual(reason, shell_checks.listed_entry_refusal("/bin/sed 1p f")[0])
        self.assertNotIn("only reads", reason)
        self.assertIn("list the test command", reason)
        for codex in (False, True):
            test, other = self.commands(("pytest", ""), ("sed 1p f", ""), codex=codex)
            self.assertEqual("not-recorded", other["result"])
            self.assertTrue(test["changed_after"])

    def test_the_reader_needs_a_new_pass_after_an_unknown_listed_option(self) -> None:
        for cmd in (
            "git branch --unknown",
            "git branch --abbrev=notNumeric",
            "sed --unknown 1p f",
            "git -C sub branch --unknown",
            "git --no-pager branch --unknown",
            "/usr/bin/git branch --unknown",
        ):
            for codex in (True, False):
                with self.subTest(cmd=cmd, codex=codex):
                    test, other = self.commands(
                        ("pytest", ""), (cmd, ""), listed=(cmd,), codex=codex
                    )
                    self.assertTrue(test["changed_after"])
                    self.assertEqual(
                        ("command", "not-recorded"), (other["subject"], other["result"])
                    )
                    reason = shell_checks.listed_entry_refusal(cmd)[0]
                    self.assertIn("unrecognized option", reason)
                    self.assertIn("list the test command", reason)

    def test_the_reader_needs_more_than_a_saved_lookup_to_prove_a_goal_or_line(self) -> None:
        for cmd in (
            "env nice -n 3 git status",
            "git branch --points-at HEAD main",
            "git -C . branch --points-at HEAD main",
            "git branch --points-at=HEAD main",
            "git --exec-path=/tmp status",
            "git --git-dir=.git status",
            "git -Csub status",
            "git -ccolor.ui=false status",
            "git -C sub status",
            "git --no-pager log -1",
            "git -C sub branch --unknown",
            "git --no-pager branch --unknown",
            "/usr/bin/git branch --abbrev=8",
            "/usr/bin/git branch --unknown",
            "/bin/cat f",
            "/usr/bin/git status",
            "env rtk git branch --abbrev=8",
            "git branch --unknown old",
            "nice sleep 5",
            "ls -la",
            "gh api --paginate repos/a/b/issues",
            "gh api --hostname github.com -q . repos/a/b/issues",
            "git -C 'my folder' --no-pager status",
            "git branch --unknown",
            "sed --unknown 1p f",
            "sed 1p f",
            "command -- env rtk git branch -vv",
            "timeout 5 uv run --python 3.12 /usr/bin/git -C sub status",
        ):
            for subject in ("command", "check"):
                with self.subTest(cmd=cmd, subject=subject):
                    fact = dict(
                        check("a", SAVE + 1, "passed"),
                        subject=subject,
                        summary=cmd,
                        cannot_fail=False,
                    )
                    for key in ("goal", "line_1"):
                        row = a_reading(**{key: criterion(reading_wording.RESULT_CONSISTENT, "a")})
                        self.assertEqual(
                            levels.NOT_ENOUGH, analyze(row, evidence([fact], scan())).level
                        )
                    self.assertTrue(message_events.for_page(fact)["read_only"])
                    (entry,) = drift_evidence.work_entries(
                        fact["source_session"], {"facts": [fact]}
                    )
                    self.assertFalse(entry.work)
                    self.assertFalse(
                        drift_view.check_supports(entry, reading_wording.RESULT_CONSISTENT, SAVE)
                    )

    def test_the_reader_keeps_evidence_of_writes_behind_options_and_paths(self) -> None:
        for cmd in (
            "git -C sub log --output=file",
            "/usr/bin/git --no-pager branch -d old",
            "command -- env rtk git status > out",
            "sed 1p f > out",
            "/bin/sed -i 1d f",
            "/usr/bin/jq . f >/dev/null",
            "nice jq . input >/dev/null",
            "nice jq . input 2>&1",
            "sudo -u joe /bin/jq . input 2>&-",
            "git -C . branch -u origin/main",
            "git -C . branch -qD old",
            "git branch --points-at HEAD -d old",
            "git branch --points-at=HEAD -qD old",
            "nice -- -tool cat f",
        ):
            with self.subTest(cmd=cmd):
                self.assert_change(cmd)

    def test_the_reader_cannot_back_a_saved_goal_or_line_with_a_read(self) -> None:
        for harness in ("claude", "codex"):
            (test,) = self.commands(("pytest", ""), codex=harness == "codex")
            test.pop("cannot_fail", None)
            for cmd in (
                "gh api repos/a/b/issues/1",
                "cat results.txt",
                "git status",
                "git branch --abbrev=8",
                "git branch --abbrev=8 --",
                "env rtk git branch --abbrev=8 --contains=HEAD main",
                "sleep 1",
                "git branch --unknown",
                "sed --unknown 1p f",
                "sed -n 1p f",
                "sed 1p f",
            ):
                for listed in ({}, {"listed_by_reader": True}):
                    for flags in ({}, {"cannot_fail": False}):
                        with self.subTest(cmd=cmd, harness=harness, listed=listed, flags=flags):
                            fact = dict(test, summary=cmd, **listed, **flags)
                            for key in ("goal", "line_1"):
                                row = a_reading(
                                    **{
                                        key: criterion(
                                            reading_wording.RESULT_CONSISTENT, fact["fact_id"]
                                        )
                                    }
                                )
                                self.assertEqual(
                                    levels.NOT_ENOUGH, analyze(row, evidence([fact], scan())).level
                                )
                            self.assertTrue(message_events.for_page(fact)["read_only"])
                            (terminal,) = drift_evidence.work_entries(
                                fact["source_session"], {"facts": [fact]}
                            )
                            self.assertFalse(terminal.work)
                            self.assertFalse(
                                drift_view.check_supports(
                                    terminal, reading_wording.RESULT_CONSISTENT, SAVE
                                )
                            )
                            self.assertFalse(
                                reading_rules.check_supports(
                                    fact, reading_wording.RESULT_CONSISTENT, SAVE
                                )
                            )

    def test_the_reader_keeps_evidence_of_listed_and_saved_writes(self) -> None:
        for codex in (False, True):
            (saved,) = self.commands(("pytest", ""), codex=codex)
            writes = [
                dict(saved, summary="cat f", output_redirected=True, cannot_fail=False),
                dict(saved, summary="sed -n 1p f", multiline_sed_write=True),
            ]
            for cmd in (
                "git branch --abbrev=8 --sort refname new",
                "git branch --abbrev=8 -- new",
                "git branch --abbrev=8 --contains=HEAD -d old",
                "sed -n '1,2w out' f",
            ):
                (fact,) = self.commands((cmd, ""), codex=codex, listed=(cmd,))
                self.assertTrue(fact["listed_by_reader"])
                writes.append(fact)
            for fact in writes:
                with self.subTest(cmd=fact["summary"], codex=codex):
                    self.assertIs(message_events.for_page(fact)["read_only"], False)
                    self.assertTrue(
                        reading_rules.check_supports(fact, reading_wording.RESULT_CONSISTENT, SAVE)
                    )
                    (terminal,) = drift_evidence.work_entries(
                        fact["source_session"], {"facts": [fact]}
                    )
                    self.assertTrue(
                        drift_view.check_supports(terminal, reading_wording.RESULT_CONSISTENT, SAVE)
                    )

    def test_the_reader_keeps_a_listed_test_a_runner_and_a_bound_poll(self) -> None:
        for codex in (False, True):
            for cmd in ("bazel test //...", "pytest", "gh pr checks 1"):
                with self.subTest(cmd=cmd, codex=codex):
                    (fact,) = self.commands(
                        (cmd, "all pass"),
                        bound_poll=cmd.startswith("gh"),
                        listed=("bazel test //...",),
                        codex=codex,
                    )
                    if cmd.startswith("gh"):
                        self.assertEqual("ci_command", fact["subject"])
                    if cmd.startswith("bazel"):
                        self.assertTrue(fact["listed_by_reader"])
                    self.assertTrue(
                        reading_rules.check_supports(fact, reading_wording.RESULT_CONSISTENT, SAVE)
                    )
                    (terminal,) = drift_evidence.work_entries(
                        fact["source_session"], {"facts": [fact]}
                    )
                    self.assertTrue(
                        drift_view.check_supports(terminal, reading_wording.RESULT_CONSISTENT, SAVE)
                    )

    def test_the_reader_keeps_a_pass_after_three_wrappers_around_a_read(self) -> None:
        for cmd in (
            "command env rtk git branch -vv",
            "command env rtk sed -n 1p f",
            "env -i -u NAME X=1 command -p rtk read f",
            "rtk time -p env -- cat f",
            "command nohup exec cat f",
        ):
            for codex in (False, True):
                with self.subTest(cmd=cmd, codex=codex):
                    (test,) = self.commands(("pytest", ""), (cmd, ""), codex=codex)
                    for key in ("goal", "line_1"):
                        row = a_reading(
                            **{key: criterion(reading_wording.RESULT_CONSISTENT, test["fact_id"])}
                        )
                        self.assertEqual(
                            levels.NONE_OR_LOW, analyze(row, evidence([test], scan())).level
                        )
                    self.assertEqual([], self.commands((cmd, ""), codex=codex))

    def test_the_reader_still_sees_the_program_after_command_path_search(self) -> None:
        (run,) = self.commands(("command -p pytest", ""))
        self.assertEqual("pytest", run["summary"])

    def test_the_reader_sees_the_same_login_mask_in_the_title_and_echo(self) -> None:
        marker = uuid4().hex
        for prefix in (
            "time -f elapsed",
            "command -- pnpm exec --",
            "/opt/homebrew/bin/pnpm exec --",
            "poetry run --",
            "pipenv run --",
            "npx --yes",
            "/usr/local/bin/npx --yes",
            "npx --package tools --",
            "timeout .5s",
            "timeout -k 1 .5s",
            "xargs -n 1",
        ):
            for codex in (False, True):
                with self.subTest(prefix=prefix, codex=codex):
                    line = f"{prefix} vault login {marker}"
                    (fact,) = self.commands((line, marker), codex=codex)
                    page = message_events.for_page(fact)
                    self.assertNotIn(marker, str(page))
                    self.assertIn("login …REDACTED", page["summary"])
                    self.assertIn(marker, redaction_words.masked_values(line.split()))

    def test_the_reader_needs_a_new_pass_when_xargs_can_append_options(self) -> None:
        for cmd in (
            "xargs git log < options",
            "nice xargs git branch < names",
            "xargs pytest",
            "xargs git log > out",
        ):
            for codex in (False, True):
                with self.subTest(cmd=cmd, codex=codex):
                    prior, run = self.commands(
                        ("pytest -q", ""), (cmd, ""), codex=codex, listed=(cmd,)
                    )
                    self.assertTrue(prior["changed_after"])
                    self.assertEqual(("command", "not-recorded"), (run["subject"], run["result"]))
                    saved = dict(run, result="passed")
                    (entry,) = drift_evidence.work_entries(
                        run["source_session"], {"facts": [saved]}
                    )
                    self.assertTrue(entry.work)
                    self.assertFalse(
                        drift_view.check_supports(entry, reading_wording.RESULT_CONSISTENT, SAVE)
                    )
                    self.assertFalse(
                        reading_rules.check_supports(saved, reading_wording.RESULT_CONSISTENT, SAVE)
                    )

    def test_the_reader_can_cite_a_sed_write_after_the_title_flattens_a_comment(self) -> None:
        for prefix in ("nice sed", "/bin/sed", "sudo -u joe /bin/sed"):
            with self.subTest(prefix=prefix):
                cmd = f"{prefix} -n '# note\n1w out' input"
                (fact,) = self.commands((cmd, ""))
                self.assertTrue(fact.get("multiline_sed_write"))
                self.assertIs(message_events.for_page(fact)["read_only"], False)
                self.assert_change(cmd)

    def test_the_reader_keeps_the_collectors_decision_on_ordinary_sed_writes(self) -> None:
        for cmd in ("sed -n '1p;w out' input", "sed -n -e'w out' input"):
            with self.subTest(cmd=cmd):
                (fact,) = self.commands((cmd, ""))
                self.assertIs(message_events.for_page(fact)["read_only"], False)
                self.assert_change(cmd)

    def test_the_reader_counts_only_the_exact_launcher_they_listed(self) -> None:
        for listed, actual in (
            ("nice make verify", "make verify"),
            ("make verify", "nice make verify"),
        ):
            with self.subTest(listed=listed):
                (run,) = self.commands((actual, ""), listed=(listed,))
                self.assertEqual(("command", actual), (run["subject"], run["summary"]))

    def test_the_reader_cannot_list_a_forced_zero_or_a_fourth_launcher(self) -> None:
        reason = shell_checks.listed_entry_refusal
        self.assertEqual(reason("true")[0], reason("env nice true")[0])
        self.assertIn("cannot fail", reason("env nice true")[0])
        self.assertEqual("", reason("env env nice pytest")[0])
        self.assertIn("wrapper", reason("env env nice env pytest")[0])
        self.assertIn("wrapper", reason("env env xargs nice pytest")[0])
        self.assertTrue(reason("xargs pytest")[0])

    def test_the_reader_cannot_count_a_forced_zero_after_a_launcher_terminator(self) -> None:
        self.assertTrue(command_reads.always_zero(["command", "--", "true"]))

    def test_the_reader_never_sees_a_login_value_after_overflow(self) -> None:
        marker = uuid4().hex
        for codex in (False, True):
            for prefix in (
                "timeout 5 env env env",
                "env env env timeout 5",
                "env env env uv run --python 3.12",
                "env env env pipenv run",
                "timeout 5 env env",
            ):
                with self.subTest(prefix=prefix, codex=codex):
                    (fact,) = self.commands((f"{prefix} vault login {marker}", ""), codex=codex)
                    title = message_events.for_page(fact)["summary"]
                    self.assertNotIn(marker, title)
                    if prefix == "timeout 5 env env":
                        self.assertEqual("vault login …REDACTED", title)

    def test_the_reader_keeps_a_pass_when_a_launcher_ends_its_options(self) -> None:
        for codex in (False, True):
            for prefix in (
                "command -- env rtk",
                "command -p -- env",
                "nohup --",
                "exec --",
                "env --unset NAME",
                "/usr/bin/rtk",
                "/usr/bin/timeout .5s",
                "/usr/local/bin/uv run",
                "/opt/homebrew/bin/pnpm exec --",
                "/usr/local/bin/npx",
                "npx --yes",
                "command -- pnpm exec --",
            ):
                with self.subTest(prefix=prefix, codex=codex):
                    (test,) = self.commands(
                        ("pytest", ""), (f"{prefix} git branch -vv", ""), codex=codex
                    )
                    self.assertFalse(test["changed_after"])
                    (run,) = self.commands((f"{prefix} pytest", ""), codex=codex)
                    self.assertEqual(("check", "passed"), (run["subject"], run["result"]))

    def test_the_reader_cannot_extend_a_listed_check_past_three_launchers(self) -> None:
        for codex in (False, True):
            for listed in ("nice make verify", "nice -n 5 env make verify"):
                with self.subTest(listed=listed, codex=codex):
                    prefix = "env " if " -n " in listed else "env env "
                    (run,) = self.commands((prefix + listed, ""), codex=codex, listed=(listed,))
                    self.assertTrue(run["listed_by_reader"])
                    self.assertEqual("passed", run["result"])
                    (overflow,) = self.commands(
                        ("env " + prefix + listed, ""), codex=codex, listed=(listed,)
                    )
                    self.assertEqual(
                        ("command", "not-recorded"), (overflow["subject"], overflow["result"])
                    )

    def test_the_reader_never_sees_a_login_value_after_a_wrapped_overflow(self) -> None:
        marker = uuid4().hex
        for prefix in (
            "timeout 5",
            "timeout -k 1 5",
            "uv run --python 3.12",
            "pipenv run",
            "builtin command --",
            "env --unset NAME",
            "nice -n 1",
        ):
            with self.subTest(prefix=prefix):
                line = f"{prefix} vault login {marker}"
                (fact,) = self.commands(("env " * 4 + line, ""))
                self.assertNotIn(marker, message_events.for_page(fact)["summary"])
                self.assertIn(marker, redaction_words.masked_values(line.split()))

    def test_the_reader_cannot_count_an_assignment_as_an_overflow_check(self) -> None:
        for codex in (False, True):
            for inner in ("sed -ni 1p f", "cat f"):
                cmd = f"REPORT=./test.sh env env env env {inner}"
                with self.subTest(cmd=cmd, codex=codex):
                    facts = self.commands(("pytest -q", ""), (cmd, ""), codex=codex)
                    (prior,) = (f for f in facts if f["summary"] == "pytest -q")
                    (other,) = (f for f in facts if f is not prior)
                    self.assertEqual(
                        ("command", "not-recorded"), (other["subject"], other["result"])
                    )
                    self.assertTrue(prior["changed_after"])

    def test_the_reader_gets_no_check_for_wrapped_collection_only(self) -> None:
        for codex in (False, True):
            for prefix in ("command env", "command env env"):
                cmd = f"{prefix} PYTEST_ADDOPTS=--collect-only pytest"
                with self.subTest(cmd=cmd, codex=codex):
                    facts = self.commands(("pytest -q", ""), (cmd, ""), codex=codex)
                    (prior,) = (f for f in facts if f["summary"] == "pytest -q")
                    (other,) = (f for f in facts if f is not prior)
                    self.assertEqual("command", other["subject"])
                    self.assertTrue(prior["changed_after"])

    def test_the_reader_cannot_prove_completion_from_an_old_overflow_pass(self) -> None:
        for harness in ("claude", "codex"):
            for inner in ("cat f", "gh issue view 1"):
                with self.subTest(harness=harness, inner=inner):
                    (fact,) = self.commands(("make build", ""), codex=harness == "codex")
                    saved = dict(
                        fact,
                        subject="command",
                        result="passed",
                        summary=f"command env env env {inner}",
                    )
                    (terminal,) = drift_evidence.work_entries(
                        {"harness": harness, "sid": "s"}, {"facts": [saved]}
                    )
                    (entry,) = reading_ledger.build_ledger([saved], harness, "s", tool_output={})
                    self.assertTrue(terminal.work and entry["work"])
                    self.assertFalse(terminal.read_only)
                    result = reading_wording.RESULT_CONSISTENT
                    self.assertFalse(drift_view.check_supports(terminal, result, SAVE))
                    self.assertFalse(reading_rules.check_supports(entry, result, SAVE))
                    row = a_reading(goal=criterion(result, saved["fact_id"]))
                    self.assertEqual(
                        levels.NOT_ENOUGH, analyze(row, evidence([saved], scan())).level
                    )

    def test_the_reader_can_repeat_launcher_options_without_copying_each_suffix(self) -> None:
        class CountedWords(list[str]):
            slices = 0

            def __getitem__(self, key: Any) -> Any:
                value = super().__getitem__(key)
                if isinstance(key, slice):
                    CountedWords.slices += 1
                    return CountedWords(value)
                return value

        for prefix in (
            ["command"] + ["-p"] * 4096,
            ["A=1"] * 512,
            ["env"] + ["-i"] * 512,
            ["uv", "run"] + ["--quiet"] * 512,
        ):
            with self.subTest(first=prefix[0]):
                CountedWords.slices = 0
                words = CountedWords([*prefix, "cat", "f"])
                self.assertEqual(["cat", "f"], command_reads.strip_wrappers(words).words)
                self.assertLessEqual(CountedWords.slices, 10)
                self.assertEqual([], self.commands((" ".join(words), "")))

    def test_the_reader_sees_overflow_even_for_directory_changes_and_echo(self) -> None:
        for codex in (False, True):
            for inner in ("cd sub", "echo ok"):
                with self.subTest(codex=codex, inner=inner):
                    (fact,) = self.commands(("command " * 4 + inner, ""), codex=codex)
                    self.assertEqual(("command", "not-recorded"), (fact["subject"], fact["result"]))

    def test_the_reader_can_reopen_a_blank_command_title(self) -> None:
        for codex in (False, True):
            (fact,) = self.commands(("make build", ""), codex=codex)
            page = message_events.for_page(dict(fact, subject="command", summary=""))
            self.assertFalse(page.get("read_only", False))

    def test_the_reader_can_prefix_three_wrappers_with_an_assignment(self) -> None:
        for codex in (False, True):
            self.assertEqual(
                [], self.commands(("A=1 command env rtk git branch -vv", ""), codex=codex)
            )
            (fact,) = self.commands(("A=1 command env env rtk git branch -vv", ""), codex=codex)
            self.assertEqual(("command", "not-recorded"), (fact["subject"], fact["result"]))

    def test_the_reader_needs_a_fresh_test_after_a_fourth_wrapper(self) -> None:
        for codex in (False, True):
            for cmd in (
                "env env env env cat f",
                "env env env env pytest",
                "command time -p env rtk pytest",
            ):
                with self.subTest(codex=codex, cmd=cmd):
                    facts = self.commands(("env env env pytest", ""), (cmd, ""), codex=codex)
                    self.assertCountEqual(["check", "command"], [f["subject"] for f in facts])
                    for fact in facts:
                        row = a_reading(
                            goal=criterion(reading_wording.RESULT_CONSISTENT, fact["fact_id"])
                        )
                        expected = (
                            levels.MEDIUM if fact["subject"] == "check" else levels.NOT_ENOUGH
                        )
                        self.assertEqual(expected, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_gets_the_same_answer_when_reopening_a_wrapped_read(self) -> None:
        for codex in (False, True):
            for depth in (3, 4):
                cmd = "command " * depth + "cat f"
                with self.subTest(codex=codex, depth=depth):
                    (fact,) = self.commands((cmd + " > out", ""), codex=codex)
                    self.assertEqual("cat f" if depth == 3 else cmd, fact["summary"])
                    saved = dict(fact, summary=cmd, output_redirected=False)
                    self.assertEqual(
                        depth == 3, message_events.for_page(saved).get("read_only", False)
                    )
                    harness = "codex" if codex else "claude"
                    (entry,) = reading_ledger.build_ledger([saved], harness, "s", tool_output={})
                    self.assertEqual(depth == 4, entry["work"])
                    self.assertFalse(
                        reading_rules.check_supports(entry, reading_wording.RESULT_CONSISTENT, SAVE)
                    )

    def test_the_reader_can_cite_a_later_write_after_a_wrapped_redirect(self) -> None:
        for codex in (False, True):
            for cmd in ("sed -ni 1p f", "git branch -d old", "proxy read f", "bypass read f"):
                with self.subTest(codex=codex, cmd=cmd):
                    facts = self.commands(
                        ("pytest", ""),
                        ("command env rtk read f > out", ""),
                        ("command env rtk " + cmd, ""),
                        codex=codex,
                    )
                    self.assertCountEqual(
                        ["pytest", "cat f", cmd.removeprefix("proxy ").removeprefix("bypass ")],
                        [f["summary"] for f in facts],
                    )
                    for fact in facts:
                        row = a_reading(
                            line_1=criterion(reading_wording.RESULT_CONSISTENT, fact["fact_id"])
                        )
                        expected = {
                            "pytest": levels.MEDIUM,
                            "cat f": levels.NOT_ENOUGH,
                        }.get(fact["summary"], levels.NONE_OR_LOW)
                        self.assertEqual(expected, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_sees_a_fourth_wrapper_age_pytest_without_proving_completion(self) -> None:
        cmd = "command env env rtk read f"
        facts = self.commands(("pytest", ""), (cmd, ""))
        self.assertCountEqual(["command", "check"], [fact["subject"] for fact in facts])
        (command,) = [fact for fact in facts if fact["subject"] == "command"]
        self.assertEqual(cmd, command["summary"])
        (test,) = [fact for fact in facts if fact["subject"] == "check"]
        for fact, expected in ((command, levels.NOT_ENOUGH), (test, levels.MEDIUM)):
            row = a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, fact["fact_id"]))
            self.assertEqual(expected, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_cannot_back_an_earlier_reading_with_a_late_pull_request(self) -> None:
        url = "https://github.com/a/b/pull/2"
        (pr,) = self.commands(
            ("gh pr create", url), operation={"pr": {"action": "created", "url": url, "number": 2}}
        )
        row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "m1"))
        got = analyze(row, evidence([{**pr, "at": SAVE + 601}, PASSING.facts[-1]], scan()))
        self.assertEqual((levels.NOT_ENOUGH, ()), (got.level, got.cites))

    def test_the_reader_cannot_use_a_flattened_sed_comment_as_evidence_of_a_write(self) -> None:
        (fact,) = self.commands(("sed -n '# comment\np' input", ""))
        row = a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, fact["fact_id"]))
        self.assertEqual(levels.NOT_ENOUGH, analyze(row, evidence([fact], scan())).level)

    def test_the_reader_keeps_a_project_when_another_owner_deletes_theirs(self) -> None:
        for owner in ("acme", "other"):
            facts = self.commands(
                ("gh project create", "https://github.com/orgs/acme/projects/1"),
                (f"gh project delete 1 --owner {owner}", "Deleted"),
                write=True,
            )
            self.assert_creation(facts, "Project 1 exists", owner != "acme")

    def test_the_reader_keeps_pytest_current_after_a_read_but_needs_more_than_the_read(
        self,
    ) -> None:
        for cmd in (
            "git branch -i --list 'main*'",
            "git branch -vv --no-abbrev",
            "git branch --column=always",
            "sed -n -e '# write' -e 1p input",
            "command env rtk read input",
            "sed --quiet '1p' f",
            "sed --silent '1p' f",
        ):
            for codex in (False, True):
                with self.subTest(cmd=cmd, codex=codex):
                    facts = self.commands(("pytest", ""), (cmd, ""), codex=codex)
                    fid = next(f["fact_id"] for f in facts if f["subject"] == "check")
                    for key in ("goal", "line_1"):
                        row = a_reading(**{key: criterion(reading_wording.RESULT_CONSISTENT, fid)})
                        self.assertEqual(
                            levels.NONE_OR_LOW, analyze(row, evidence(facts, scan())).level
                        )
                    self.assertEqual([], self.commands((cmd, ""), codex=codex))
        for cmd in (
            "git branch -i new",
            "git branch -vv --no-abbrev -d old",
            "git branch --column=always new",
            "sed -n -e '# write' -e '1w out' f",
            "command env rtk read f > out",
            "sed --quiet '1w out' f",
            "sed -n '# print\n1w out' input",
            "sed --silent '1p' f > out",
        ):
            with self.subTest(cmd=cmd):
                facts = self.commands(("pytest", ""), (cmd, ""))
                fid = next(f["fact_id"] for f in facts if f["subject"] == "check")
                row = a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, fid))
                self.assertEqual(levels.MEDIUM, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_needs_known_syntax_to_count_a_possible_change_as_completion(self) -> None:
        for cmd in ("git branch --unknown", "git branch --abbrev=notNumeric", "sed --unknown 1p f"):
            with self.subTest(cmd=cmd):
                facts = self.commands((cmd, ""))
                self.assertEqual(1, len(facts))
                for fact in facts:
                    row = a_reading(
                        goal=criterion(reading_wording.RESULT_CONSISTENT, fact["fact_id"])
                    )
                    self.assertEqual(levels.NOT_ENOUGH, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_cannot_finish_a_goal_with_a_saved_tracker_lookup(self) -> None:
        for subject in ("command", "check"):
            for flags in ({}, {"cannot_fail": False}, {"cannot_fail": True}):
                with self.subTest(subject=subject, flags=flags):
                    fact = dict(
                        check("r", SAVE + 1, "passed"),
                        subject=subject,
                        listed_by_reader=subject == "check",
                        summary="gh issue view 1",
                        **flags,
                    )
                    for key in ("goal", "line_1"):
                        row = a_reading(**{key: criterion(reading_wording.RESULT_CONSISTENT, "r")})
                        self.assertEqual(
                            levels.NOT_ENOUGH, analyze(row, evidence([fact], scan())).level
                        )
                    live = levels.live_level(
                        evidence([fact], scan(passed=1)), intent("Close issue 1")
                    )
                    self.assertNotEqual(levels.NONE_OR_LOW, live.level)
                    (entry,) = reading_ledger.build_ledger([fact], "claude", "s", tool_output={})
                    self.assertFalse(entry["work"])
                    self.assertFalse(
                        reading_rules.check_supports(entry, reading_wording.RESULT_CONSISTENT, SAVE)
                    )

    def test_the_reader_recovers_one_aged_check_beside_saved_reads(self) -> None:
        row = a_reading(
            line_1=criterion(
                reading_wording.RESULT_UNVERIFIABLE, why=reading_wording.WHY_CHANGED_AFTER_CHECK
            )
        )
        for cmd in ("", "cat f", "gh issue view 1", "make prep", "pytest"):
            with self.subTest(cmd=cmd):
                facts = [dict(check("a", SAVE + 1, "passed", changed=True), summary="pytest")]
                if cmd:
                    facts.append(
                        dict(
                            check("b", SAVE + 2, "passed", changed=True),
                            subject="check" if cmd == "pytest" else "command",
                            summary=cmd,
                        )
                    )
                got = analyze(row, evidence(facts, scan()))
                if cmd in ("make prep", "pytest"):
                    self.assertEqual(levels.NOT_ENOUGH, got.level)
                else:
                    self.assertEqual(
                        (levels.MEDIUM, ("pass-then-command",)), (got.level, got.reasons)
                    )

    def test_the_reader_can_back_the_agents_account_with_a_recorded_pull_request(self) -> None:
        url = "https://github.com/a/b/pull/2"
        pr = {"pr": {"action": "created", "number": 2, "url": url}}
        operation: dict[str, Any]
        for operation in ({}, {"push": {"branch": "topic"}}, pr):
            with self.subTest(operation=operation):
                facts = self.commands(("gh pr create", "mentioned " + url), operation=operation)
                self.assertEqual(
                    levels.NONE_OR_LOW if operation == pr else levels.NOT_ENOUGH,
                    self.goal(facts).level,
                )
                self.assertEqual(levels.NOT_ENOUGH, self.goal(facts, SAVE + 3).level)
                row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "m1"))
                got = levels.analysis_level(
                    row,
                    evidence([*facts, PASSING.facts[-1]], scan()),
                    outcome_lines=1,
                    line_requests={"line_1": SAVE + 3},
                )
                self.assertEqual(levels.NOT_ENOUGH, got.level)

    def test_the_reader_keeps_a_cited_creation_after_writing_files(self) -> None:
        for cmd in ("gh issue create", "make prep"):
            with self.subTest(cmd=cmd):
                facts = self.commands((cmd, "https://github.com/a/b/issues/2"), write=True)
                fid = next(f["fact_id"] for f in facts if f["subject"] == "command")
                row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, fid))
                self.assertEqual(
                    levels.NONE_OR_LOW if cmd.startswith("gh") else levels.NOT_ENOUGH,
                    analyze(row, evidence(facts, scan())).level,
                )
                row["window_start"] = SAVE + 3
                self.assertEqual(levels.NOT_ENOUGH, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_distinguishes_a_cited_creation_from_the_agents_word_alone(self) -> None:
        facts = self.commands(("gh project create", "https://github.com/orgs/acme/projects/1"))
        fid = facts[0]["fact_id"]
        row = a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, fid))
        got = analyze(row, evidence(facts, scan()))
        self.assertEqual((levels.NONE_OR_LOW, (fid,)), (got.level, got.cites))
        self.assertEqual(levels.NOT_ENOUGH, self.goal([]).level)

    def test_the_reader_sees_on_track_for_created_work_after_project_edits(self) -> None:
        facts = self.commands(
            ("gh project create --title Board", "https://github.com/orgs/acme/projects/1"),
            ("gh issue create --title Task", "https://github.com/acme/tools/issues/2"),
            ("for i in 2 3; do gh project item-add 1 --url $i; done", ""),
            ("gh project edit 1 --title Queue", ""),
        )
        created = {f["fact_id"] for f in facts if "create" in f["summary"] and f["changed_after"]}
        self.assertEqual(2, len(created))
        got = self.goal(facts)
        self.assertEqual((levels.NONE_OR_LOW, ("floor-met",)), (got.level, got.reasons))
        self.assertEqual(created, set(got.cites))

    def test_the_reader_sees_on_track_for_each_creators_own_url(self) -> None:
        for command, path in (
            ("gh issue create", "github.com/a/b/issues/2"),
            ("gh pr create", "github.com/a/b/pull/3"),
            ("gh release create v1", "github.com/a/b/releases/tag/v1"),
            ("gh project create", "github.com/users/a/projects/4"),
            ("gh project item-add 4", "github.com/orgs/a/projects/4?pane=issue&itemId=123"),
            ("linear issue create", "linear.app/team/issue/DEV-1/task"),
            ("linear project create", "linear.app/team/project/board-123abc"),
        ):
            with self.subTest(command=command):
                got = self.goal(self.commands((command, "https://" + path)))
                self.assertEqual(levels.NONE_OR_LOW, got.level)

    def test_the_reader_cannot_tell_from_words_or_an_unrelated_or_old_url(self) -> None:
        url = "https://github.com/a/b/issues/2"
        create = "gh issue create"
        for facts in (
            [],
            self.commands(("gh project edit 1", url)),
            self.commands(("gh issue edit 2", url)),
            self.commands((create, "")),
            self.commands((create, url), failed_call=1),
            self.commands((create, "https://github.com/a/b/pull/2")),
            self.commands((create, "https://example.com/a/b/issues/2")),
            self.commands((create + " && echo " + url, url)),
            self.commands((create + " --title $(echo task)", url)),
            self.commands((create, ""), ("echo " + url, url)),
        ):
            with self.subTest(facts=facts):
                got = self.goal(facts)
                self.assertEqual(
                    (levels.NOT_ENOUGH, (levels.REASON_LINE_NOT_SHOWN,)), (got.level, got.reasons)
                )
        self.assertEqual(levels.NOT_ENOUGH, self.goal(self.commands((create, url)), SAVE + 3).level)

    def test_the_reader_sees_no_drift_for_an_aged_plain_pass_even_on_an_old_reading(self) -> None:
        facts = self.commands(("gh project create", ""), ("gh project edit 1", ""))
        fid = next(f["fact_id"] for f in facts if "create" in f["summary"])
        for why in ("", reading_wording.WHY_CHANGED_AFTER_CHECK):
            row = a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, fid, why=why))
            got = analyze(row, evidence(facts, scan()))
            self.assertEqual(
                (levels.NOT_ENOUGH, (levels.REASON_LINE_NOT_SHOWN,)), (got.level, got.reasons)
            )

    def test_the_reader_hears_about_a_command_when_no_write_followed_pytest(self) -> None:
        facts = self.commands(("pytest", ""), ("gh project edit 1", ""))
        fid = next(f["fact_id"] for f in facts if f["subject"] == "check")
        got = analyze(
            a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, fid)),
            evidence(facts, scan()),
        )
        self.assertEqual((levels.MEDIUM, ("pass-then-command",)), (got.level, got.reasons))

    def test_the_reader_cannot_use_work_done_after_the_reading(self) -> None:
        facts = self.commands(("gh issue create", "https://github.com/a/b/issues/2"))
        facts[0]["result_at"] = SAVE + 601
        self.assertEqual(levels.NOT_ENOUGH, self.goal(facts).level)

    def test_the_reader_sees_slight_drift_when_a_write_followed_pytest(self) -> None:
        facts = self.commands(("pytest", ""), write=True)
        fid = next(f["fact_id"] for f in facts if f["subject"] == "check")
        got = analyze(
            a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, fid)),
            evidence(facts, scan()),
        )
        self.assertEqual((levels.MEDIUM, ("pass-then-write",)), (got.level, got.reasons))

    def test_the_reader_still_sees_drift_when_the_resolver_withdrew_the_check_citation(
        self,
    ) -> None:
        facts = self.commands(("pytest", ""), ("gh project edit 1", ""))
        row = a_reading(
            goal=criterion(
                reading_wording.RESULT_UNVERIFIABLE, why=reading_wording.WHY_CHANGED_AFTER_CHECK
            )
        )
        got = analyze(row, evidence(facts, scan()))
        self.assertEqual((levels.MEDIUM, ("pass-then-command",)), (got.level, got.reasons))

    def test_the_reader_cannot_count_a_creation_before_the_line_was_requested(self) -> None:
        facts = self.commands(("gh issue create", "https://github.com/a/b/issues/2"))
        row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, "m1"))
        got = levels.analysis_level(
            row,
            evidence([*facts, PASSING.facts[-1]], scan()),
            outcome_lines=1,
            line_requests={"line_1": SAVE + 1},
        )
        self.assertEqual(levels.NOT_ENOUGH, got.level)

    def test_the_reader_needs_a_passing_command_even_if_the_record_marks_a_creation(self) -> None:
        (fact,) = self.commands(("gh issue create", "https://github.com/a/b/issues/2"))
        for change in ({"cannot_fail": True}, {"result": "failed"}, {"subject": "check"}):
            with self.subTest(change=change):
                self.assertEqual(levels.NOT_ENOUGH, self.goal([{**fact, **change}]).level)

    def test_the_reader_cannot_count_examples_previews_or_substituted_output(self) -> None:
        issue = "https://github.com/acme/tools/issues/2"
        for command, output in (
            ("gh issue create --help", "EXAMPLES\n  gh issue create --body " + issue),
            ("gh issue create -h", issue),
            ("gh pr create --dry-run", "body:\nSee https://github.com/acme/tools/pull/2"),
            ('gh issue create --title "${X:-$(echo x)}"', issue),
            ('gh issue create --title "${X:-${Y:-$(echo x)}}"', issue),
            ("X=$(echo x) gh issue create", issue),
            ("gh issue create 2>$(echo path)", issue),
            ("gh issue create", "Related issue " + issue),
            ("gh issue create", issue + "\nNo changes"),
        ):
            with self.subTest(command=command, output=output):
                facts = self.commands((command, output))
                self.assertEqual(levels.NOT_ENOUGH, self.goal(facts).level)
                self.assertFalse(any(f.get("created_artifact") for f in facts))

    def test_the_reader_needs_the_requested_repository_owner_workspace_and_tag(self) -> None:
        for command, path in (
            ("gh issue create -R acme/tools", "github.com/b/c/issues/2"),
            ("gh pr create --repo=acme/tools", "github.com/b/c/pull/3"),
            ("gh release create -Racme/tools v1", "github.com/b/c/releases/tag/v1"),
            ("gh release create --repo acme/tools v2", "github.com/acme/tools/releases/tag/v1"),
            ("gh project create --owner=acme", "github.com/users/b/projects/1"),
            ("linear issue create --workspace team", "linear.app/other/issue/DEV-1"),
            ("linear project create --workspace=team", "linear.app/other/project/board-123"),
        ):
            with self.subTest(command=command):
                facts = self.commands((command, "https://" + path))
                self.assertEqual(levels.NOT_ENOUGH, self.goal(facts).level)
                self.assertNotIn("created_artifact", facts[0])

    def test_the_reader_can_count_matching_targets_and_an_encoded_release_tag(self) -> None:
        for command, path in (
            ("gh issue create -R github.com/Acme/tools", "github.com/acme/tools/issues/2"),
            ("gh pr create --repo=acme/tools", "github.com/acme/tools/pull/3"),
            ("gh release create --notes text v/2", "github.com/acme/tools/releases/tag/v%2F2"),
            ("gh project create --owner=Acme", "github.com/orgs/acme/projects/1"),
            ("linear issue create --workspace team", "linear.app/team/issue/DEV-1"),
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    levels.NONE_OR_LOW, self.goal(self.commands((command, "https://" + path))).level
                )

    def test_the_reader_needs_the_new_project_items_own_link(self) -> None:
        issue = "https://github.com/acme/tools/issues/2"
        project = "https://github.com/orgs/acme/projects/1"
        add = "gh project item-add 1 --owner acme --url " + issue
        for command, output in (
            (add, "Added item"),
            (add, "PVTI_example"),
            (add, issue),
            (add, project),
            (add, project + "?pane=issue"),
            (add, project + "8?itemId=91"),
            (add, "https://github.com/orgs/other/projects/1?itemId=91"),
            (add + " --format json --jq .url", issue),
            (add + " --format json --template fake", project + "?itemId=91"),
        ):
            with self.subTest(command=command, output=output):
                self.assertEqual(
                    levels.NOT_ENOUGH, self.goal(self.commands((command, output))).level
                )

    def test_the_reader_needs_a_whole_url_of_the_right_kind(self) -> None:
        issue = "https://github.com/acme/tools/issues/"
        for command, output in (
            ("gh issue create", "info=" + issue + "2"),
            ("gh issue create", issue + "2/comments"),
            ("gh issue create", issue + "new"),
            ("linear project create", "https://linear.app/team/issue/DEV-1"),
        ):
            with self.subTest(output=output):
                self.assertEqual(
                    levels.NOT_ENOUGH, self.goal(self.commands((command, output))).level
                )

    def test_the_reader_sees_no_creation_fact_for_a_failed_or_masked_command(self) -> None:
        issue = "https://github.com/acme/tools/issues/2"
        for facts in (
            self.commands(("gh issue create", "Exit code 1\n" + issue), failed_call=1),
            self.commands(("gh issue create || true", issue)),
        ):
            self.assertTrue(facts)
            self.assertNotIn("created_artifact", facts[0])

    @staticmethod
    def resolve(facts: list[dict[str, Any]], subject: str) -> dict[str, Any]:
        entry = next(e for e in levels._analysis_entries(facts).values() if e["subject"] == subject)
        return dict(
            reading_verdict._resolve_one(
                {"token": "consistent", "cites": [1], "detail": ""},
                {1: entry},
                name="line_1",
                clause="Do the work",
                detail_cap_chars=40,
                window_start=SAVE,
            )
        )

    def test_the_reader_keeps_a_cited_creation_when_a_later_command_runs(self) -> None:
        create = ("gh issue create", "https://github.com/a/b/issues/2")
        row = a_reading(line_1=self.resolve(self.commands(create), "command"))
        facts = self.commands(create, ("gh project edit 1", ""))
        got = analyze(row, evidence(facts, scan()))
        self.assertEqual((levels.NONE_OR_LOW, ("floor-met",)), (got.level, got.reasons))

    def test_the_reader_counts_creation_results_at_either_boundary(self) -> None:
        (fact,) = self.commands(("gh issue create", "https://github.com/a/b/issues/2"))
        for at in (SAVE + 2, SAVE + 600):
            with self.subTest(at=at):
                got = self.goal([{**fact, "result_at": at}], SAVE + 2)
                self.assertEqual(levels.NONE_OR_LOW, got.level)

    def test_the_reader_needs_a_dated_creation_with_a_source_by_the_cutoff(self) -> None:
        (fact,) = self.commands(("gh issue create", "https://github.com/a/b/issues/2"))
        for start, change in (
            (SAVE, {"result_at": None, "at": None}),
            (0, {"result_at": None, "at": 0}),
            (SAVE, {"result_at": SAVE + 601}),
            (SAVE, {"evidence": {}}),
        ):
            for cite in ("m1", fact["fact_id"]):
                with self.subTest(cite=cite, change=change):
                    row = a_reading(goal=criterion(reading_wording.RESULT_CONSISTENT, cite))
                    row["window_start"] = start
                    got = analyze(row, evidence([{**fact, **change}, PASSING.facts[-1]], scan()))
                    self.assertEqual(levels.NOT_ENOUGH, got.level)

    def test_the_reader_cannot_use_creation_to_override_a_stored_reason(self) -> None:
        facts = self.commands(("gh issue create", "https://github.com/a/b/issues/2"))
        row = a_reading(
            goal=criterion(
                reading_wording.RESULT_CONSISTENT,
                "m1",
                why=reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT,
            )
        )
        got = analyze(row, evidence([*facts, PASSING.facts[-1]], scan()))
        self.assertEqual(levels.NOT_ENOUGH, got.level)

    def test_the_reader_sees_a_command_after_the_pass_in_the_live_codex_estimate(self) -> None:
        facts = self.commands(("pytest", ""), ("gh project edit 1 --title Queue", ""), codex=True)
        got = levels.live_level(evidence(facts, scan(passed=1)), intent())
        self.assertIn("pass-then-command", got.reasons)
        self.assertNotIn("pass-then-write", got.reasons)

    def test_the_reader_hears_of_writes_only_when_recorded_in_either_harness(self) -> None:
        for codex in (False, True):
            for write in (False, True):
                calls = [("pytest", "")]
                if not write:
                    calls.append(("gh project edit 1 --title Queue", ""))
                facts = self.commands(*calls, write=write, codex=codex)
                fid = next(f["fact_id"] for f in facts if f["subject"] == "check")
                for line in (
                    criterion(reading_wording.RESULT_CONSISTENT, fid),
                    criterion(
                        reading_wording.RESULT_UNVERIFIABLE,
                        why=reading_wording.WHY_CHANGED_AFTER_CHECK,
                    ),
                ):
                    with self.subTest(codex=codex, write=write, line=line):
                        got = analyze(a_reading(line_1=line), evidence(facts, scan()))
                        reason = "pass-then-write" if write else "pass-then-command"
                        self.assertEqual((levels.MEDIUM, (reason,)), (got.level, got.reasons))

    def test_the_reader_keeps_the_original_check_through_a_write_or_later_rerun(self) -> None:
        calls = (("pytest", ""), ("gh project edit 1", ""))
        original = self.resolve(self.commands(*calls), "check")
        row = a_reading(line_1=original)
        row["read_at"] = SAVE + 4
        for facts, reason in (
            (self.commands(*calls), "pass-then-command"),
            (self.commands(*calls, write=True), "pass-then-write"),
            (self.commands(*calls, ("pytest", "")), "pass-then-command"),
        ):
            with self.subTest(reason=reason, facts=[f["summary"] for f in facts]):
                got = analyze(row, evidence(facts, scan()))
                self.assertEqual((levels.MEDIUM, (reason,)), (got.level, got.reasons))

    def test_the_reader_can_recover_a_withdrawn_check_only_inside_the_reading(self) -> None:
        calls = (("pytest", ""), ("gh project edit 1", ""))
        old = criterion(
            reading_wording.RESULT_UNVERIFIABLE, why=reading_wording.WHY_CHANGED_AFTER_CHECK
        )
        for start, end, facts in (
            (SAVE + 3, SAVE + 4, self.commands(*calls)),
            (SAVE, SAVE + 1, self.commands(*calls)),
            (SAVE, SAVE + 4, self.commands(("make prep", ""), ("gh project edit 1", ""), *calls)),
            (SAVE, SAVE + 6, self.commands(("make prep", ""), *calls)),
            (SAVE, SAVE + 4, self.commands(("make prep", ""), ("gh project edit 1", ""))),
        ):
            with self.subTest(start=start, end=end, facts=[f["summary"] for f in facts]):
                row = dict(a_reading(line_1=old), window_start=start, read_at=end)
                got = analyze(row, evidence(facts, scan()))
                self.assertEqual(
                    (levels.NOT_ENOUGH, ("line-not-shown-by-a-check",)), (got.level, got.reasons)
                )

    def test_the_reader_cannot_replace_a_plain_citation_with_an_unrelated_check(self) -> None:
        facts = self.commands(("pytest", ""), ("gh project edit 1", ""))
        plain = next(f["fact_id"] for f in facts if f["subject"] == "command")
        row = a_reading(
            line_1=criterion(
                reading_wording.RESULT_UNVERIFIABLE,
                plain,
                why=reading_wording.WHY_CHANGED_AFTER_CHECK,
            )
        )
        self.assertEqual(levels.NOT_ENOUGH, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_sees_no_check_reason_for_a_withdrawn_plain_pass(self) -> None:
        facts = self.commands(("make prep", ""), ("gh project edit 1", ""))
        row = self.resolve([f for f in facts if f["changed_after"]], "command")
        self.assertEqual(reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT, row["why"])

    def test_the_reader_keeps_a_fresh_check_beside_an_aged_plain_command(self) -> None:
        facts = self.commands(("make prep", ""), ("gh project edit 1", ""), ("pytest", ""))
        plain = next(f["fact_id"] for f in facts if f["summary"] == "make prep")
        check_id = next(f["fact_id"] for f in facts if f["subject"] == "check")
        row = a_reading(line_1=criterion(reading_wording.RESULT_CONSISTENT, plain, check_id))
        got = analyze(row, evidence(facts, scan()))
        self.assertEqual(
            (levels.NONE_OR_LOW, ("floor-met",), (check_id,)), (got.level, got.reasons, got.cites)
        )

    def test_the_reader_cannot_replace_an_aged_plain_pass_with_another_plain_pass(self) -> None:
        facts = self.commands(("make prep", ""), ("gh project edit 1", ""))
        row = a_reading(
            line_1=criterion(reading_wording.RESULT_CONSISTENT, *(f["fact_id"] for f in facts))
        )
        self.assertEqual(levels.NOT_ENOUGH, analyze(row, evidence(facts, scan())).level)

    def test_the_reader_sees_a_write_after_a_legacy_withdrawn_check(self) -> None:
        facts = self.commands(("pytest", ""), ("gh project edit 1", ""), write=True)
        row = a_reading(
            line_1=criterion(
                reading_wording.RESULT_UNVERIFIABLE, why=reading_wording.WHY_CHANGED_AFTER_CHECK
            )
        )
        got = analyze(row, evidence(facts, scan()))
        self.assertEqual((levels.MEDIUM, ("pass-then-write",)), (got.level, got.reasons))
