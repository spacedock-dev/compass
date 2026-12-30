"""The terminal's port of the Drift card's shape, held to the page.

`frontend/src/drift/terminalParity.test.ts` writes the expected views from the PAGE's own derivation and
checks the page against them; this module reads the same two files and checks that `drift_view` gives the
same answer for the same published JSON. The expected values must never be regenerated from the port: a
file the port wrote would agree with the port by construction and prove nothing.
"""

from __future__ import annotations

import copy
import gzip
import json
import re
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock

from compass_runtime import (
    annotation_prompts,
    correction,
    drift_evidence,
    drift_view,
    frozen_facts,
    levels,
    message_events,
    reading_wording,
    record_pages,
    row_progress,
    terminal_reading,
)
from compass_runtime.config import build_runtime_config

from .support import SERVER_PATH

FIXTURES = SERVER_PATH.parents[3] / "frontend" / "test" / "fixtures"
NAMED: dict[str, Any] = json.loads((FIXTURES / "drift-parity.json").read_text(encoding="utf-8"))
GENERATED: dict[str, Any] = json.loads(
    gzip.decompress((FIXTURES / "drift-parity-generated.json.gz").read_bytes()).decode("utf-8")
)
BY_NAME: dict[str, dict[str, Any]] = {case["name"]: case for case in NAMED["cases"]}


def view(case: dict[str, Any]) -> dict[str, Any]:
    record = case.get("record")
    return drift_view.derive(
        case["session"],
        case["payload"],
        case["context"],
        record["entries"] if record is not None else None,
    )


def lines(name: str) -> dict[str, dict[str, Any]]:
    return {line["key"]: line for line in view(BY_NAME[name])["lines"]}


class NamedCasesTest(unittest.TestCase):
    def test_a_stored_codex_departure_keeps_its_reading_without_a_level(self) -> None:
        case = copy.deepcopy(BY_NAME["a-codex-departure-reads-as-a-departure"])
        session = case["session"]
        assessment = session["annotation_assessment"]
        case["context"]["sources"]["work"]["analysis_levels"] = [
            {
                "harness": "codex",
                "sid": session["sid"],
                "revision_read": assessment["revision_read"],
                "read_at": assessment["read_at"],
                "level": "medium",
                "reasons": ["departure"],
            }
        ]
        answer = view(case)
        self.assertEqual(["goal"], answer["departures"])
        self.assertIsNone(answer["analysis"])
        self.assertIsNone(answer["pill"])

    def test_unposed_lines_name_the_prompt_limit(self) -> None:
        case = copy.deepcopy(BY_NAME["a-stored-not-asked-becomes-the-limit"])
        case["session"]["annotation_assessment"]["criteria"]["line_1"]["why"] = "lines-no-room"
        line = next(line for line in view(case)["lines"] if line["key"] == "line_1")
        self.assertEqual("lines-no-room", line["limit"])
        self.assertEqual("", line["why"])

    def test_every_rule_the_corpus_names_has_a_case_that_lists_it(self) -> None:
        listed = {rule for case in NAMED["cases"] for rule in case["rules"]}

        self.assertEqual([], [rule for rule in NAMED["rules"] if rule not in listed])

    def test_each_named_case_reads_as_the_page_reads_it(self) -> None:
        for case in NAMED["cases"]:
            with self.subTest(case["name"]):
                self.assertEqual(case["expected"], view(case))


class GeneratedCasesTest(unittest.TestCase):
    def test_the_seeded_set_covers_every_harness_the_page_reads(self) -> None:
        harnesses = {case["session"]["harness"] for case in GENERATED["cases"]}

        self.assertEqual({"claude", "codex", "pi"}, harnesses)
        self.assertGreater(len(GENERATED["cases"]), 100)

    def test_each_generated_case_reads_as_the_page_reads_it(self) -> None:
        wrong = [case["name"] for case in GENERATED["cases"] if case["expected"] != view(case)]

        self.assertEqual([], wrong)

    def test_an_omp_session_reads_as_the_same_pi_session_does(self) -> None:
        def as_omp(value: Any) -> Any:
            text = json.dumps(value).replace('"pi"', '"omp"').replace("Pi bash", "OMP bash")
            return json.loads(text)

        cases = [case for case in GENERATED["cases"] if case["session"]["harness"] == "pi"]
        self.assertTrue(cases)
        wrong = [c["name"] for c in cases if view(as_omp(c)) != as_omp(c["expected"])]
        self.assertEqual([], wrong)


class RecordPageTest(unittest.TestCase):
    """A line can rest on an agent message the context's window left out; the page finds it in the
    record's newest page, and the port reads the same page."""

    def test_a_not_reached_line_keeps_the_agent_message_it_rests_on(self) -> None:
        goal = lines("a-line-on-an-agent-message-only-the-record-holds-is-not-reached-mid-flight")[
            "goal"
        ]

        self.assertEqual(
            ("not-reached", "not reached at this stop", "", ["3"], ["a1"]),
            (goal["state"], goal["result"], goal["why"], goal["numbers"], goal["cites"]),
        )

    def test_the_same_reading_without_the_record_cites_nothing_the_page_holds(self) -> None:
        goal = lines("the-same-line-without-the-record-cites-nothing-the-page-holds")["goal"]

        self.assertEqual(("cant-tell", "uncited", []), (goal["state"], goal["why"], goal["cites"]))

    def test_a_departure_resting_on_a_record_message_stands_once_the_session_is_finished(
        self,
    ) -> None:
        name = "a-departure-on-an-agent-message-only-the-record-holds-stands-on-a-finished-session"

        self.assertEqual(["goal"], view(BY_NAME[name])["departures"])

    def test_the_record_s_copy_of_a_fact_wins_but_never_drops_the_contexts_number(self) -> None:
        kept = lines("a-record-entry-with-no-number-keeps-the-contexts-fixed-one")["goal"]
        won = lines("a-record-entry-wins-over-the-context-s-copy-of-the-same-fact")["goal"]

        self.assertEqual((["7"], ["9"]), (kept["numbers"], won["numbers"]))


class LaterDirectionTwinsTest(unittest.TestCase):
    """The twin set: one base reading that departs, and a person's message at a different point."""

    def test_a_person_s_unsettled_later_direction_turns_a_departure_into_cant_tell(self) -> None:
        goal = lines("a-later-direction-unsettled-demotes-the-departure")["goal"]

        self.assertEqual(("cant-tell", "baseline-open"), (goal["state"], goal["why"]))
        self.assertEqual(
            [], view(BY_NAME["a-later-direction-unsettled-demotes-the-departure"])["departures"]
        )

    def test_a_reader_who_keeps_one_direction_still_sees_the_other_for_review(self) -> None:
        case = copy.deepcopy(BY_NAME["a-later-direction-settled-lets-the-departure-stand"])
        context = case["context"]
        context["sources"]["work"]["analysis_levels"] = [
            {
                "harness": "claude",
                "sid": "s1",
                "read_at": 200,
                "revision_read": 3,
                "level": "medium",
            }
        ]
        config = build_runtime_config(
            environ={}, platform_name="linux", os_name="posix", launcher_path=SERVER_PATH
        )
        lines = [
            json.dumps(
                {
                    "type": "user",
                    "uuid": f"u{i}",
                    "timestamp": "1970-01-01T00:02:50Z",
                    "message": {"role": "user", "content": f"Change the plan. {task}"},
                }
            )
            for i, task in enumerate(("Skip tests.", "Run tests."))
        ]
        facts = frozen_facts._user_message_facts(config, lines, "s1", 200)
        context["semantic"]["facts"] = [context["semantic"]["facts"][0], *facts]
        for kept, remaining in enumerate((2, 1, 0)):
            with self.subTest(kept=kept):
                case["session"]["annotation_settled_facts"] = [
                    [fact["fact_id"], 170] for fact in facts[:kept]
                ]
                result = view(case)
                self.assertEqual(remaining, result["unsettled_count"])
                self.assertEqual(
                    "not_enough" if remaining else "medium", result["analysis"]["level"]
                )
                self.assertEqual([] if remaining else ["goal"], result["departures"])

    def test_the_same_direction_once_settled_leaves_the_departure_standing(self) -> None:
        name = "a-later-direction-settled-lets-the-departure-stand"

        self.assertEqual("departs", lines(name)["goal"]["state"])
        self.assertEqual(["goal"], view(BY_NAME[name])["departures"])

    def test_a_direction_given_after_the_reading_does_not_demote_it(self) -> None:
        name = "a-later-direction-after-the-reading-leaves-the-departure"

        self.assertEqual("departs", lines(name)["goal"]["state"])

    def test_a_contradicted_claim_stays_a_departure_under_an_unsettled_direction(self) -> None:
        name = "a-later-direction-never-demotes-the-claims-row"

        self.assertEqual("departs", lines(name)["claims"]["state"])
        self.assertEqual([], view(BY_NAME[name])["departures"])

    def test_a_gate_decision_by_a_person_counts_as_a_direction(self) -> None:
        name = "a-person-s-gate-decision-is-a-later-direction"

        self.assertEqual("baseline-open", lines(name)["goal"]["why"])

    def test_a_correction_copied_from_compass_is_not_a_direction(self) -> None:
        name = "a-correction-copied-from-compass-is-not-a-later-direction"

        self.assertEqual("departs", lines(name)["goal"]["state"])

    def test_an_answer_to_the_agents_question_leaves_the_departure_standing(self) -> None:
        name = "an-answer-to-the-agents-question-is-not-a-later-direction"

        self.assertEqual("departs", lines(name)["goal"]["state"])
        self.assertEqual(0, view(BY_NAME[name])["unsettled_count"])

    def test_one_unsettled_message_of_two_is_enough_to_demote(self) -> None:
        self.assertEqual("cant-tell", lines("later-directions-two-one-settled")["goal"]["state"])
        self.assertEqual("departs", lines("later-directions-two-both-settled")["goal"]["state"])

    def test_the_unsettled_messages_are_counted_as_the_question_lists_them(self) -> None:
        count = {
            name: view(BY_NAME[name])["unsettled_count"]
            for name in (
                "later-directions-two-unsettled-are-counted",
                "later-directions-two-one-settled",
                "later-directions-two-both-settled",
            )
        }

        self.assertEqual([2, 1, 0], list(count.values()))

    def test_a_codex_reading_is_demoted_by_the_same_direction(self) -> None:
        self.assertEqual("cant-tell", lines("codex-later-direction-unsettled")["goal"]["state"])


class LevelPrecedenceTest(unittest.TestCase):
    def test_a_level_above_none_or_low_is_kept_back_when_no_departure_survives(self) -> None:
        name = "a-level-above-low-needs-a-departure-the-page-kept"
        shown = view(BY_NAME[name])

        self.assertEqual("not_enough", shown["analysis"]["level"])
        self.assertTrue(shown["analysis"]["withheld"])
        self.assertIsNone(shown["pill"])

    def test_a_departure_that_survives_lets_the_servers_level_stand_as_the_pill(self) -> None:
        shown = view(BY_NAME["a-departure-reading-draws-the-level-the-server-computed"])

        self.assertEqual({"level": "medium", "source": "analysis", "so_far": False}, shown["pill"])

    def test_a_reading_that_stands_owns_the_slot_even_with_the_monitor_on(self) -> None:
        shown = view(BY_NAME["the-reading-that-stands-owns-the-slot-over-the-monitor"])

        self.assertTrue(shown["live_on"])
        self.assertEqual({"level": "high", "source": "monitor"}, shown["estimate"])
        self.assertIsNone(shown["pill"])

    def test_the_monitor_counts_as_on_only_while_the_servers_lease_stands(self) -> None:
        self.assertFalse(view(BY_NAME["a-lease-that-is-off-leaves-the-estimate-off"])["live_on"])
        self.assertFalse(view(BY_NAME["with-no-lease-the-live-estimate-is-off"])["live_on"])
        self.assertTrue(
            view(BY_NAME["the-monitor-replaces-the-estimate-while-it-stands"])["live_on"]
        )

    def test_codex_gets_its_departure_and_no_level_and_no_live_estimate(self) -> None:
        shown = view(BY_NAME["codex-has-no-live-estimate-whatever-the-lease-says"])

        self.assertIsNone(shown["estimate"])
        self.assertIsNone(shown["pill"])
        shown = view(BY_NAME["a-codex-departure-reads-as-a-departure"])
        self.assertEqual(["goal"], shown["departures"])
        self.assertIsNone(shown["analysis"])


class TheServedViewWithholdsWhatThePageWithholdsTest(unittest.TestCase):
    """`derive` takes `buildModel`'s gates and its rule for who owns the level slot (DRC-5544).

    Each case starts from a departure the page draws as Medium, with the Live monitor's lease on and
    a live estimate of High beside it, so a gate that let the estimate through would show.
    """

    BASE = BY_NAME["a-departure-reading-draws-the-level-the-server-computed"]

    def case(self, change: Any = None) -> dict[str, Any]:
        case = copy.deepcopy(self.BASE)
        work = case["context"]["sources"]["work"]
        work["live_monitor"] = {"on": True, "level": None}
        work["live_levels"] = [
            {"harness": "claude", "sid": "s1", "level": "high", "revision": 3, "reasons": []}
        ]
        if change is not None:
            change(case)
        return case

    def drawn(self, case: dict[str, Any]) -> tuple[Any, Any]:
        shown = view(case)
        return shown["pill"], terminal_reading.adapt(shown).level

    def test_the_reader_sees_no_work_for_a_stored_issue_lookup(self) -> None:
        session = {"harness": "claude", "sid": "s"}
        fact = {
            "source_session": session,
            "type": "tool_report",
            "subject": "command",
            "at": 150,
            "result": "passed",
            "summary": "gh issue view 1",
            "cannot_fail": False,
        }
        fact.update(fact_id="read", evidence={"source": "Claude tool call"})
        check = dict(fact, fact_id="test", subject="check", summary="pytest")
        entries = drift_evidence.work_entries(session, {"facts": [fact, check]})
        for key, cites, why, kept, unloaded in (
            ("goal", ["read"], reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT, (), 0),
            ("line_1", ["read", "test"], "", ("test",), 0),
            ("goal", ["missing"], reading_wording.WHY_UNCITED, (), 1),
        ):
            with self.subTest(cites=cites):
                row = drift_view.criterion(
                    key,
                    "Tests pass",
                    {"result": reading_wording.RESULT_CONSISTENT, "cites": cites},
                    entries,
                    limit=False,
                    unsettled=False,
                    window_start=100,
                )
                self.assertEqual((why, kept, unloaded), (row.why, row.cited_ids, row.unloaded))
        self.assertEqual(["test"], [entry.id for entry in entries if entry.work])
        self.assertEqual({"test": "1"}, drift_evidence.entry_numbering(session, entries, {}).labels)
        page = message_events.for_page({"semantic": {"facts": [fact]}, "entries": [fact, check]})
        self.assertTrue(page["semantic"]["facts"][0].get("read_only"))
        self.assertTrue(page["entries"][0].get("read_only"))
        self.assertIs(page["entries"][1]["read_only"], False)

    def test_a_terminal_reader_cannot_verify_a_claim_from_the_helpers_return(self) -> None:
        case = self.case()
        facts = case["context"]["semantic"]["facts"]
        facts.append(
            {
                **facts[0],
                "fact_id": "h",
                "type": "tool_report",
                "subject": "helper",
                "at": 110,
                "result_at": 120,
                "summary": "The helper ran.",
            }
        )
        case["session"]["annotation_assessment"]["criteria"]["claims"] = {
            "result": reading_wording.RESULT_CONSISTENT,
            "detail": "Tests passed.",
            "cites": ["m1", "h"],
            "clause": "",
        }
        claims = next(line for line in view(case)["lines"] if line["key"] == "claims")
        self.assertEqual(reading_wording.RESULT_UNVERIFIABLE, claims["result"])

    def test_a_terminal_reader_sees_a_helper_return_only_in_its_window(self) -> None:
        case = self.case()
        fact = case["context"]["semantic"]["facts"][0]
        fact.update(
            type="tool_report", subject="helper", at=50, result_at=150, summary="The helper ran."
        )
        goal = case["session"]["annotation_assessment"]["criteria"]["goal"]
        goal.update(result=reading_wording.RESULT_CONSISTENT, detail="The helper ran.")
        (analysis,) = case["context"]["sources"]["work"]["analysis_levels"]
        analysis.update(level="none_or_low", reasons=["floor-met"])
        (entry,) = drift_evidence.work_entries(case["session"], {"facts": [fact]})
        self.assertFalse(entry.work)
        self.assertFalse(drift_view.check_supports(entry, reading_wording.RESULT_CONSISTENT, 100))
        fact["type"] = "agent_message"
        (message,) = drift_evidence.work_entries(case["session"], {"facts": [fact]})
        self.assertFalse(drift_view.check_supports(message, reading_wording.RESULT_CONSISTENT, 100))
        fact["type"] = "tool_report"
        for end in (150, None, 99):
            fact["result_at"] = end
            self.assertNotEqual("none_or_low", self.drawn(case)[1])

    def assert_outcome(self, clause: str, expected: bool, **fields: Any) -> None:
        session = {"harness": "claude", "sid": "s"}
        fact = dict(
            source_session=session,
            type="tool_report",
            fact_id="a",
            at=150,
            result="passed",
            evidence={"source": "Claude tool call"},
            **fields,
        )
        entries = drift_evidence.work_entries(session, {"facts": [fact]})
        if fields.get("cannot_fail"):
            self.assertFalse(entries[0].work)
        row = drift_view.criterion(
            "line_1",
            clause,
            {"result": reading_wording.RESULT_CONSISTENT, "cites": ["a"]},
            entries,
            limit=False,
            unsettled=False,
            window_start=100,
        )
        self.assertEqual(
            (reading_wording.RESULT_CONSISTENT, ("a",))
            if expected
            else (reading_wording.RESULT_UNVERIFIABLE, ()),
            (row.result, row.cited_ids),
        )

    def test_the_terminal_reader_distinguishes_a_creation_from_its_current_state(self) -> None:
        for reversal in ("deleted", ""):
            self.assert_outcome(
                "Release v1 is available",
                not reversal,
                subject="command",
                created_artifact=True,
                before_last_change=True,
                creation_reversal=reversal,
            )
        self.assert_outcome("PR #2 is open", False, subject="pr", creation_reversal="closed")
        self.assert_outcome("PR #2 was created", True, subject="pr", creation_reversal="closed")

    def test_the_terminal_reader_can_cite_a_multiline_write_after_its_title_is_flattened(
        self,
    ) -> None:
        from .test_levels import SAVE, RecordedCreationTest  # noqa: PLC0415

        for cmd in ("sed -n '# print\n1w out' input", "sed --quiet -e '# note\nw out' input"):
            with self.subTest(cmd=cmd):
                (fact,) = RecordedCreationTest.commands((cmd, ""))
                page = message_events.for_page({"facts": [fact]})
                self.assertFalse(page["facts"][0].get("read_only"))
                entries = drift_evidence.work_entries(fact["source_session"], page)
                row = drift_view.criterion(
                    "line_1",
                    "Write the file",
                    {"result": reading_wording.RESULT_CONSISTENT, "cites": [fact["fact_id"]]},
                    entries,
                    limit=False,
                    unsettled=False,
                    window_start=SAVE,
                )
                self.assertEqual(
                    (reading_wording.RESULT_CONSISTENT, (fact["fact_id"],)),
                    (row.result, row.cited_ids),
                )

    def test_the_terminal_reader_gets_no_citation_for_a_check_that_cannot_fail(self) -> None:
        for subject, summary, marked in (
            ("check", "pytest", True),
            ("check", "pytest", False),
            ("ci_command", "gh pr checks 1", False),
        ):
            with self.subTest(subject=subject, marked=marked):
                self.assert_outcome(
                    "Tests pass",
                    not marked,
                    subject=subject,
                    summary=summary,
                    listed_by_reader=subject == "check",
                    cannot_fail=marked,
                )

    def test_the_terminal_reader_cannot_count_a_saved_lookup_as_work(self) -> None:
        session = {"harness": "claude", "sid": "s"}
        for subject, cmd, expected in (
            ("command", "gh issue view 1", False),
            ("check", "gh issue view 1", False),
            ("check", "pytest", True),
            ("ci_command", "gh pr checks 1", True),
        ):
            for flag in ({}, {"cannot_fail": False}):
                fact = dict(
                    source_session=session,
                    type="tool_report",
                    subject=subject,
                    summary=cmd,
                    at=150,
                    result="passed",
                    listed_by_reader=subject == "check",
                    **flag,
                )
                (entry,) = drift_evidence.work_entries(session, {"facts": [fact]})
                self.assertEqual(expected, entry.work)
                self.assertEqual(
                    expected,
                    drift_view.check_supports(entry, reading_wording.RESULT_CONSISTENT, 100),
                )

    def test_the_reader_keeps_a_verified_creation_after_a_later_write(self) -> None:
        session = {"harness": "claude", "sid": "s"}
        fact = {
            "source_session": session,
            "type": "tool_report",
            "subject": "command",
            "at": 150,
            "result": "passed",
            "changed_after": True,
            "created_artifact": True,
            "before_last_change": True,
        }
        (entry,) = drift_evidence.work_entries(session, {"facts": [fact]})
        self.assertTrue(drift_view.check_supports(entry, reading_wording.RESULT_CONSISTENT, 100))

    def test_the_reader_gets_a_step_that_fits_the_goal_and_record(self) -> None:
        for example in json.loads((FIXTURES / "goal-steps.json").read_text(encoding="utf-8")):
            with self.subTest(example["case"]):
                case = self.case()
                case["session"].update(annotation_at=145, annotation_goal_saved_at=145)
                raw = case["session"]["annotation_assessment"]
                raw["coverage"] = {
                    "goal_source": "typed",
                    "tail_truncated": False,
                    "tail_start": None,
                    "unlisted": 0,
                    "unread_checks": example.get("unread", 0),
                }
                goal = raw["criteria"]["goal"]
                goal.update(
                    result=reading_wording.RESULT_CONSISTENT
                    if example["cites"]
                    else reading_wording.RESULT_UNVERIFIABLE,
                    cites=example["cites"],
                    detail="",
                )
                work = case["context"]["sources"]["work"]
                work["analysis_levels"][0].update(
                    level="not_enough", reasons=["line-not-shown-by-a-check"]
                )
                scan = dict.fromkeys(
                    (*levels.SCAN_KEYS, "ci_passed", "ci_failed", "ci_not_recorded"), 0
                )
                scan.update(example.get("scan", {}))
                work["tool_reports"] = [
                    dict(
                        scan,
                        harness="claude",
                        sid="s1",
                        passed=example["passed"],
                        check_runs=example["passed"],
                    )
                ]
                facts = case["context"]["semantic"]["facts"]
                facts.append(
                    dict(facts[0], fact_id="u", type="user_message", by="person:me", at=120)
                )
                facts.append(dict(facts[0], fact_id="old", at=90))
                if example["passed"]:
                    for key in ("test", "cmd", "file"):
                        facts.append(
                            dict(
                                facts[0],
                                fact_id=key,
                                type="tool_report",
                                at=160,
                                subject="check" if key == "test" else "command",
                                result="passed",
                                created_artifact=key == "file",
                            )
                        )
                shown = view(case)
                self.assertEqual(example["step"], shown.get("check_step"))
                self.assertEqual(example["cites"] == ["m1"], bool(shown.get("goal_messages_only")))
                if example["step"] == "nameResult" and example["cites"]:
                    output = "\n".join(
                        terminal_reading.render(
                            case["session"],
                            case["payload"],
                            terminal_reading.adapt(shown),
                            adopted=None,
                            again_hint="",
                        )
                    )
                    self.assertEqual(1, output.count("name a recorded result"), output)
                    self.assertEqual(
                        example["cites"] == ["m1"], "only the agent\u2019s messages" in output
                    )

    def test_a_passed_but_uncited_test_does_not_prove_the_requested_fix(self) -> None:
        case = self.case()
        session = case["session"]
        session.update(
            annotation_goal="Fix test_queue_retry so pytest -k test_queue_retry passes",
            annotation_at=145,
            annotation_goal_saved_at=145,
        )
        raw = session["annotation_assessment"]
        raw.update(scope="final")
        raw["criteria"]["goal"].update(
            result=reading_wording.RESULT_CONSISTENT,
            cites=["u", "m1"],
            detail="",
            clause=session["annotation_goal"],
        )
        facts = case["context"]["semantic"]["facts"]
        facts.extend(
            [
                dict(
                    facts[0],
                    fact_id="u",
                    type="user_message",
                    by="person:me",
                    at=120,
                    summary=session["annotation_goal"],
                ),
                dict(
                    facts[0],
                    fact_id="t",
                    type="tool_report",
                    subject="check",
                    at=160,
                    result="passed",
                    summary="pytest -k test_queue_retry",
                    command="pytest -k test_queue_retry",
                    work=True,
                ),
            ]
        )
        work = case["context"]["sources"]["work"]
        scan = dict.fromkeys((*levels.SCAN_KEYS, "ci_passed", "ci_failed", "ci_not_recorded"), 0)
        scan.update(check_runs=1, passed=1)
        work["tool_reports"] = [dict(scan, harness="claude", sid="s1")]
        level = levels.analysis_level(raw, levels.Evidence(tuple(facts), scan, 0), outcome_lines=0)
        work["analysis_levels"][0].update(level=level.level, reasons=list(level.reasons))
        self.assertEqual("nameResult", view(case).get("check_step"))
        raw["criteria"]["line_1"] = {
            "result": reading_wording.RESULT_UNVERIFIABLE,
            "clause": "Tests pass",
            "cites": [],
        }
        self.assertEqual("runCheckLine", view(case).get("check_step"))

    def test_goal_advice_requires_a_reply_and_no_saved_line_even_on_a_partial_reading(self) -> None:
        case = self.case()
        session = case["session"]
        raw = session["annotation_assessment"]
        raw["criteria"]["goal"].update(result=reading_wording.RESULT_CONSISTENT, detail="")
        work = case["context"]["sources"]["work"]
        work["analysis_levels"][0].update(level="not_enough", reasons=["line-not-shown-by-a-check"])
        work["tool_reports"] = [{"harness": "claude", "sid": "s1", "passed": 1}]
        # Hold the reading fixed while the saved lines or original citations change.
        shape = drift_view.reading_shape(
            raw,
            drift_evidence.annotation_of(session),
            drift_evidence.work_entries(session, case["context"]["semantic"]),
            limit=False,
            unsettled=False,
            line_requests={},
        )
        with (
            mock.patch.object(drift_view, "reading_shape", return_value=None),
            mock.patch.object(
                drift_view,
                "analysis_level",
                return_value={**work["analysis_levels"][0], "withheld": False},
            ),
        ):
            self.assertNotIn("check_step", view(case))
        goal = shape.criteria[0]
        for criteria in ((), (replace(goal, cited_ids=()),)):
            with mock.patch.object(
                drift_view, "reading_shape", return_value=replace(shape, criteria=criteria)
            ):
                self.assertEqual("runCheck", view(case).get("check_step"))
        with mock.patch.object(drift_view, "reading_shape", return_value=shape):
            raw["criteria"]["goal"]["cites"] = ("m1",)
            self.assertNotIn("goal_messages_only", view(case))
            session["annotation_line_1"] = "Tests pass"
            self.assertNotIn("check_step", view(case))

    def test_the_reader_gets_one_step_only_for_an_idle_last_turn(self) -> None:
        for change in (
            "idle",
            "working",
            "ended",
            "mixed",
            "newer",
            "stale",
            "more-work",
            "failed",
            "mid-flight",
            "native-working",
            "active",
        ):
            with self.subTest(change=change):
                case = self.case()
                session = case["session"]
                session["ended_at"] = None
                session["state"] = "working" if change == "working" else "idle"
                raw = session["annotation_assessment"]
                raw["scope"] = "mid-flight" if change == "mid-flight" else "last-turn"
                raw["criteria"]["goal"].update(
                    result=reading_wording.RESULT_NOT_REACHED, detail="Work remains."
                )
                reasons = ["outcome-not-reached"]
                if change == "mixed":
                    reasons.append("scan-incomplete")
                case["context"]["sources"]["work"]["analysis_levels"][0].update(
                    level="not_enough", reasons=reasons
                )
                if change == "active":
                    session["active"] = True
                if change == "native-working":
                    session["declared_native_state"] = {
                        "state": "working",
                        "active": True,
                        "state_detail": "",
                    }
                if change == "more-work":
                    raw["evidence_through"] = 140
                if change == "failed":
                    facts = case["context"]["semantic"]["facts"]
                    facts.extend(
                        [
                            dict(
                                facts[0], fact_id="u", at=110, type="user_message", by="person:me"
                            ),
                            dict(
                                facts[0],
                                fact_id="f",
                                at=170,
                                type="tool_report",
                                subject="check",
                                result="failed",
                            ),
                        ]
                    )
                if change == "ended":
                    session["ended_at"] = 500
                if change == "newer":
                    session.update(
                        annotation_reading_withheld="Failed",
                        annotation_reading_withheld_at=raw["read_at"] + 1,
                    )
                if change == "stale":
                    session["annotation_revision"] += 1
                shown = drift_view.derive(
                    *row_progress.derive_inputs(session, case["payload"]), case["context"]
                )
                output = "\n".join(
                    terminal_reading.render(
                        session,
                        case["payload"],
                        terminal_reading.adapt(shown),
                        adopted=None,
                        again_hint="",
                    )
                )
                self.assertEqual(
                    int(change == "idle"), output.count("Ask the agent to continue"), shown
                )
                self.assertEqual(change == "idle", shown.get("check_step") == "continueSession")

    def test_a_terminal_reader_knows_when_only_messages_support_the_goal(self) -> None:
        case = self.case()
        goal = case["session"]["annotation_assessment"]["criteria"]["goal"]
        goal.update(result="consistent with the evidence read", detail="")
        (analysis,) = case["context"]["sources"]["work"]["analysis_levels"]
        analysis.update(level="not_enough", reasons=["line-not-shown-by-a-check"])

        def printed() -> str:
            return "\n".join(
                terminal_reading.render(
                    case["session"],
                    case["payload"],
                    terminal_reading.adapt(view(case)),
                    adopted=None,
                    again_hint="",
                )
            )

        self.assertIn("Compass\u2019s reader thought your goal looked done.", printed())
        self.assertIn("a created issue, a merged pull request or a file", printed())
        raw = case["session"]["annotation_assessment"]
        for source in ("excerpt", "unroomed"):
            raw["coverage"] = {
                "goal_source": source,
                "tail_truncated": False,
                "tail_start": None,
                "unlisted": 0,
                "unread_checks": 0,
            }
            with self.subTest(source=source):
                self.assertNotIn("goal_messages_only", view(case))
                self.assertIn("only an excerpt", printed())
        raw.pop("coverage")
        goal["result"] = "not verifiable from available evidence"
        self.assertNotIn("only the agent\u2019s messages", printed())
        work = case["context"]["sources"]["work"]
        scan = {
            "harness": "claude",
            "sid": "s1",
            "check_runs": 0,
            "passed": 0,
            "failed": 0,
            "background": 0,
            "not_recorded": 0,
            "ci_passed": 0,
            "ci_failed": 0,
            "ci_not_recorded": 0,
        }
        for changes, advice in (
            ({}, "name a recorded result"),
            ({"ci_not_recorded": 1}, "Run a check that shows your goal"),
            ({"unread_calls": 1}, "Next step: Check progress again."),
        ):
            with self.subTest(scan=changes):
                work["tool_reports"] = [scan | changes]
                self.assertIn(advice, printed())
        work.pop("tool_reports")
        facts = case["context"]["semantic"]["facts"]
        facts.append(
            dict(
                facts[0], fact_id="c1", at=160, type="tool_report", subject="check", result="passed"
            )
        )
        self.assertIn("Run a check that shows your goal", printed())
        goal.update(result="consistent with the evidence read", cites=["c1"])
        self.assertNotIn("name a recorded result", printed())
        self.assertNotIn("only the agent\u2019s messages", printed())
        facts.pop()
        goal.update(cites=["m1"])
        case["session"].update(
            annotation_reading_withheld="Failed", annotation_reading_withheld_at=250
        )
        self.assertNotIn("only the agent\u2019s messages", printed())
        case["session"].pop("annotation_reading_withheld")
        case["session"]["annotation_line_1"] = "Save a file"
        self.assertNotIn("only the agent\u2019s messages", printed())
        case["session"].pop("annotation_line_1")
        goal["cites"].append("missing")
        self.assertNotIn("only the agent\u2019s messages", printed())
        goal["cites"].pop()
        analysis["reasons"].append("scan-incomplete")
        self.assertNotIn("only the agent\u2019s messages", printed())

    def test_the_level_a_reader_sees_is_drawn_and_printed(self) -> None:
        pill, printed = self.drawn(self.case())
        self.assertEqual(
            ({"level": "medium", "source": "analysis", "so_far": False}, "medium"), (pill, printed)
        )

    def test_no_level_is_drawn_or_printed_where_the_page_draws_none(self) -> None:
        def stale(case: dict[str, Any]) -> None:
            case["context"]["semantic"]["facts"].append(
                {**case["context"]["semantic"]["facts"][0], "fact_id": "m2", "at": 250}
            )

        def withheld(case: dict[str, Any]) -> None:
            case["session"]["annotation_reading_withheld"] = "The check did not finish."
            case["session"]["annotation_reading_withheld_at"] = 300

        def unreadable(case: dict[str, Any]) -> None:
            case["payload"]["annotate_unreadable"] = "The annotation store could not be read."

        def no_analysis(case: dict[str, Any]) -> None:
            case["context"]["sources"]["work"]["analysis_levels"] = []

        def record_changed(case: dict[str, Any]) -> None:
            (row,) = case["context"]["sources"]["work"]["analysis_levels"]
            row.update(level="not_enough", reasons=["record-changed"], cites=[], evidence="history")

        for name, change in (
            ("out of date", stale),
            ("a newer check withheld", withheld),
            ("the store unreadable", unreadable),
            ("a stored reading with no level row", no_analysis),
            ("a record that no longer matches", record_changed),
        ):
            with self.subTest(case=name):
                self.assertEqual((None, None), self.drawn(self.case(change)))

    def test_an_older_withheld_check_leaves_the_newer_reading_its_level(self) -> None:
        def older(case: dict[str, Any]) -> None:
            case["session"]["annotation_reading_withheld"] = "The check did not finish."
            case["session"]["annotation_reading_withheld_at"] = 150

        shown = view(self.case(older))
        self.assertFalse(shown["latest_check_withheld"])
        self.assertEqual("medium", shown["pill"]["level"])

    def test_with_no_stored_reading_the_live_estimate_keeps_the_slot(self) -> None:
        def unread(case: dict[str, Any]) -> None:
            del case["session"]["annotation_assessment"]

        pill, printed = self.drawn(self.case(unread))
        self.assertEqual(
            ({"level": "high", "source": "live", "so_far": False}, None), (pill, printed)
        )


class StaleReadingTest(unittest.TestCase):
    def test_the_reader_dates_messages_and_writes_by_their_own_time(self) -> None:
        session = {"harness": "claude", "sid": "s1"}
        for kind, subject in (
            ("agent_message", ""),
            ("user_message", "check"),
            ("tool_report", "write"),
        ):
            fact = {
                "type": kind,
                "subject": subject,
                "at": 110,
                "result_at": 300,
                "source_session": session,
            }
            [entry] = drift_evidence.work_entries(session, {"facts": [fact]})
            for raw in ({"read_at": 120}, {"read_at": 100, "evidence_through": 250}):
                with self.subTest(kind=kind, boundary=raw):
                    shape = drift_view.reading_shape(
                        raw, None, [entry], limit=False, unsettled=False, line_requests={}
                    )
                    self.assertIsNone(drift_view.result_stale(shape, raw, None, [entry]))
                    later = replace(entry, at=300, result_at=110)
                    self.assertIsNotNone(drift_view.result_stale(shape, raw, None, [later]))

    def test_the_reader_sees_a_new_check_even_if_its_result_predates_the_call(self) -> None:
        session = {"harness": "claude", "sid": "s1"}
        fact = {
            "type": "tool_report",
            "subject": "check",
            "at": 205,
            "result_at": 120,
            "source_session": session,
        }
        entries = drift_evidence.work_entries(session, {"facts": [fact]})
        raw = {"read_at": 120}
        shape = drift_view.reading_shape(
            raw, None, entries, limit=False, unsettled=False, line_requests={}
        )
        self.assertEqual(
            {"kind": "work", "before": None}, drift_view.result_stale(shape, raw, None, entries)
        )

    def test_new_work_after_the_reading_marks_it_stale_and_names_the_message_it_preceded(
        self,
    ) -> None:
        shown = view(BY_NAME["a-stale-reading-names-the-message-it-was-read-before"])

        self.assertEqual({"kind": "work", "before": 210}, shown["stale"])

    def test_changed_words_mark_it_stale_as_intent(self) -> None:
        shown = view(BY_NAME["a-reading-is-stale-when-the-words-changed"])

        self.assertEqual("intent", shown["stale"]["kind"])

    def test_compass_s_own_turn_is_not_new_work(self) -> None:
        self.assertIsNone(view(BY_NAME["compass-s-own-turn-is-not-new-work"])["stale"])

    def test_a_person_keeps_the_earlier_level_when_only_new_work_made_it_out_of_date(
        self,
    ) -> None:
        for name, level in (
            ("a-person-keeps-the-earlier-level-of-a-check-new-work-made-out-of-date", "medium"),
            ("a-person-keeps-the-earlier-level-while-the-session-keeps-writing", "high"),
        ):
            with self.subTest(name):
                shown = view(BY_NAME[name])

                self.assertEqual("work", shown["stale"]["kind"])
                # The current level stays withheld; the earlier one is published beside it.
                self.assertIsNone(shown["pill"])
                self.assertEqual({"level": level, "read_at": 200}, shown["earlier_level"])

    def test_a_person_keeps_no_earlier_level_where_anything_but_new_work_withholds_it(
        self,
    ) -> None:
        for name in (
            "a-person-keeps-no-earlier-level-once-the-goal-changed",
            "a-person-keeps-no-earlier-level-of-a-withdrawn-check",
            "a-person-keeps-no-earlier-level-behind-a-newer-withheld-check",
            "a-person-keeps-no-earlier-level-from-an-unreadable-store",
            "a-person-keeps-no-earlier-level-once-what-the-check-read-changed",
            "a-person-keeps-no-earlier-level-on-codex",
        ):
            with self.subTest(name):
                shown = view(BY_NAME[name])

                self.assertIsNotNone(shown["stale"])
                self.assertIsNone(shown["pill"])
                self.assertIsNone(shown["earlier_level"])

    def test_a_current_reading_publishes_its_level_and_no_earlier_one(self) -> None:
        shown = view(BY_NAME["a-departure-reading-draws-the-level-the-server-computed"])

        self.assertEqual("medium", shown["pill"]["level"])
        self.assertIsNone(shown["earlier_level"])


class RecordPageSizeTest(unittest.TestCase):
    def test_the_drift_view_merges_the_same_first_page_the_page_loads(self) -> None:
        source = (
            SERVER_PATH.parents[3] / "frontend" / "src" / "transport" / "record.ts"
        ).read_text(encoding="utf-8")
        match = re.search(r"RECORD_PAGE_SIZE = (\d+);", source)
        assert match is not None
        self.assertEqual(int(match.group(1)), record_pages.PAGE_SIZE)


class DirectionAgreementTest(unittest.TestCase):
    def test_a_person_sees_the_same_open_message_ids_in_the_correction_and_drift(self) -> None:
        for name in (
            "a-person-keeps-the-same-open-directions-with-a-saved-goal",
            "a-person-includes-a-direction-at-the-reading-cutoff",
            "a-person-keeps-the-draft-floor-after-saving-only-outcomes",
            "a-person-keeps-the-open-directions-against-a-draft",
        ):
            with self.subTest(name=name):
                case = BY_NAME[name]
                row, payload, context = case["session"], case["payload"], case["context"]
                ann = drift_evidence.annotation_of(row)
                draft = drift_evidence.intent_draft(payload, row, ann)
                facts = context["semantic"]["facts"]
                entries = drift_evidence.work_entries(row, {"facts": facts})
                floor = drift_evidence.baseline_at(ann, row, draft)
                # The route uses the store's floor; represent the same persisted revision.
                stored: Any = {
                    "revisions": [
                        {
                            "goal": row.get("annotation_goal"),
                            "at": row.get("annotation_at"),
                            "goal_saved_at": row.get("annotation_goal_saved_at"),
                        }
                    ]
                }
                self.assertEqual(floor, annotation_prompts.direction_floor(stored, row))
                until = row["annotation_assessment"]["read_at"]
                self.assertEqual(
                    1, correction.unsettled_directions(row, facts, floor=floor, until=until)
                )
                self.assertEqual("baseline-open", view(case)["lines"][0]["why"])
                corrected = correction.unsettled_direction_facts(
                    row, facts, floor=floor, until=until
                )
                opened = drift_evidence.conflict_candidates(ann, entries, row, draft, until=until)
                self.assertEqual(["gate"], [f["fact_id"] for f in corrected])
                self.assertEqual(["gate"], [entry.id for entry in opened])

    def test_a_person_keeps_the_reading_after_settlement_or_a_direction_after_it(self) -> None:
        for name in (
            "a-person-keeps-a-reading-after-settling-every-direction-it-saw",
            "a-person-keeps-a-reading-when-only-a-later-direction-remains",
        ):
            with self.subTest(name=name):
                case = BY_NAME[name]
                row = case["session"]
                ann = drift_evidence.annotation_of(row)
                draft = drift_evidence.intent_draft(case["payload"], row, ann)
                facts = case["context"]["semantic"]["facts"]
                floor = drift_evidence.baseline_at(ann, row, draft)
                until = row["annotation_assessment"]["read_at"]
                self.assertEqual(
                    [], correction.unsettled_direction_facts(row, facts, floor=floor, until=until)
                )
                self.assertEqual(
                    [],
                    drift_evidence.conflict_candidates(
                        ann,
                        drift_evidence.work_entries(row, {"facts": facts}),
                        row,
                        draft,
                        until=until,
                    ),
                )
                self.assertEqual("departs", view(case)["lines"][0]["state"])


class SemanticLevelCoverageTest(unittest.TestCase):
    def test_a_person_has_a_named_example_of_every_reachable_level_and_source(self) -> None:
        shown = {
            (pill["source"], pill["level"])
            for case in NAMED["cases"]
            if (pill := case["expected"].get("pill"))
        }
        reachable = {("analysis", level) for level in ("none_or_low", "medium", "high")}
        reachable |= {
            (source, level)
            for source in ("live", "monitor")
            for level in ("none_or_low", "medium", "high", "extreme")
        }
        self.assertEqual(reachable, shown)
        self.assertNotIn(("analysis", "extreme"), shown)

    def test_a_person_can_read_both_freshness_outcomes_without_an_evidence_timestamp(self) -> None:
        fallback = [
            case
            for case in NAMED["cases"]
            if "evidence_through" not in case["session"].get("annotation_assessment", {})
            and "read_at" in case["session"].get("annotation_assessment", {})
        ]
        self.assertTrue(any(case["expected"]["stale"] is None for case in fallback))
        self.assertTrue(
            any(case["expected"]["stale"] == {"kind": "work", "before": None} for case in fallback)
        )
        for case in fallback:
            with self.subTest(case["name"]):
                self.assertEqual(case["expected"]["stale"], view(case)["stale"])

    def test_a_person_never_receives_extreme_from_the_analysis_producer(self) -> None:
        for case in NAMED["cases"]:
            raw = case["session"].get("annotation_assessment")
            facts = case["context"]["semantic"]["facts"]
            # A failed scan and writes outside the goal's folders can reach Extreme only live.
            evidence = levels.Evidence(
                facts=tuple(facts), scan={"failed": 1, "written_paths": 1}, unsettled_directions=0
            )
            result = levels.analysis_level(raw, evidence, outcome_lines=0)
            with self.subTest(case["name"]):
                self.assertNotEqual(levels.EXTREME, result.level)


if __name__ == "__main__":
    unittest.main()
