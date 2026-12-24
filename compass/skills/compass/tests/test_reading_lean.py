"""A tentative lean beside Can't tell, and every place it must never act as a verdict.

The owner ruled on 2026-12-01 that a reading the evidence cannot settle may say which way the model
leans, marked low confidence, on a goal or outcome line the model itself left unsettled and no guard
demoted. It never sets a level, pill, footer, Steer back, earlier departure, notification or unasked
check ([the ruling](docs/design-reading-a-session.md#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell)).
Each class below is one of those promises, held against the code that would break it.
"""

from __future__ import annotations

import copy
import inspect
import json
import unittest
from typing import Any, ClassVar, cast
from unittest import mock

from compass_runtime import (
    annotations as annotation_store,
)
from compass_runtime import (
    codex_reading,
    drift_view,
    footer_lines,
    levels,
    live_monitor,
    reading,
    reading_evidence,
    reading_prompt,
    reading_reconcile_packet,
    reading_records,
    reading_verdict,
    reading_wording,
    terminal_reading,
    terminal_sessions,
)

from . import test_correction as steer
from .support import make_config
from .test_levels import PASSING, a_reading, analyze, criterion
from .test_reading import entry, person_entry

UNVERIFIABLE = reading_wording.RESULT_UNVERIFIABLE
AWAY = "Leaning: away from your goal · low confidence"
TOWARD = "Leaning: in line with your goal · low confidence"


def answer(token: str, lean: str | None = None, cites: tuple[int, ...] = ()) -> dict[str, Any]:
    """One constraint of a parsed reply, as `parse_reply` hands it to `resolve`."""
    row: dict[str, Any] = {"token": token, "cites": cites, "detail": ""}
    if lean is not None:
        row["lean"] = lean
    return row


def resolve(parsed: dict[str, Any], **over: Any) -> dict[str, reading_records.Criterion]:
    selection = over.pop("selection", None) or reading_records.Selection(
        (person_entry(), entry()), asked_output=True, asked_claims=True
    )
    return reading_verdict.resolve(
        parsed,
        selection,
        goal="ship the parser",
        lines=over.pop("lines", ["a CSV at ./out.csv"]),
        detail_cap_chars=200,
        line_cap_chars=800,
        **over,
    )


class TheReplyMayCarryALean(unittest.TestCase):
    def test_a_lean_is_kept_casefolded_and_only_from_its_two_tokens(self) -> None:
        for raw, kept in (("departure", "departure"), (" Consistent ", "consistent")):
            with self.subTest(raw=raw):
                parsed = reading_verdict.parse_reply(
                    json.dumps({"goal": {"result": "unverifiable", "cites": [], "lean": raw}})
                )
                self.assertEqual(kept, parsed["goal"]["lean"])
        refused: tuple[object, ...] = ("", "up", "not_reached", 1, None, ["departure"], {"x": 1})
        for bad in refused:
            with self.subTest(raw=bad):
                parsed = reading_verdict.parse_reply(
                    json.dumps({"goal": {"result": "unverifiable", "cites": [], "lean": bad}})
                )
                self.assertNotIn("lean", parsed["goal"])

    def test_a_reply_without_a_lean_parses_exactly_as_before(self) -> None:
        parsed = reading_verdict.parse_reply('{"goal": {"result": "unverifiable", "cites": []}}')
        self.assertEqual(["cites", "detail", "token"], sorted(parsed["goal"]))

    def test_the_header_asks_for_a_lean_once_and_the_unasked_lane_never_does(self) -> None:
        asked = reading_prompt._header("ship it", ["a CSV"], tool_note=False)
        self.assertEqual(1, asked.count(reading_prompt.LEAN_RULE))
        self.assertNotIn(
            reading_prompt.LEAN_RULE,
            reading_prompt._header("ship it", ["a"], tool_note=False, lean=False),
        )
        prompt, _ = reading_prompt.build_prompt(
            (person_entry(),), goal="ship it", max_bytes=20_000, lean=False
        )
        self.assertNotIn('"lean"', prompt)

    def test_the_rule_asks_for_a_lean_from_cited_entries_only(self) -> None:
        self.assertIn("if cited entries tilt that way", reading_prompt.LEAN_RULE)

    def test_the_long_path_asks_for_it_in_the_same_words(self) -> None:
        for scope in (reading_wording.SCOPE_FINAL, reading_wording.SCOPE_LAST_TURN):
            with self.subTest(scope=scope):
                text = reading_reconcile_packet._protocol(("a CSV",), claims=True, scope=scope)
                self.assertEqual(1, text.count(reading_prompt.LEAN_RULE))


class ALeanStandsOnlyBesideTheModelsOwnCantTell(unittest.TestCase):
    def test_the_goal_and_a_line_the_model_left_unsettled_keep_their_lean(self) -> None:
        out = resolve(
            {
                "goal": answer("unverifiable", "departure", cites=(1,)),
                "line_1": answer("unverifiable", "consistent", cites=(2,)),
            }
        )
        self.assertEqual(
            ("departure", UNVERIFIABLE, ""),
            (out["goal"]["lean"], out["goal"]["result"], out["goal"]["why"]),
        )
        self.assertEqual("consistent", out["line_1"]["lean"])

    def test_a_row_citing_nothing_keeps_no_lean(self) -> None:
        # Owner ruling, 2026-12-02: a lean needs at least one entry the row cites.
        out = resolve(
            {
                "goal": answer("unverifiable", "departure"),
                "line_1": answer("unverifiable", "consistent"),
            }
        )
        for name in ("goal", "line_1"):
            with self.subTest(name=name):
                self.assertEqual((UNVERIFIABLE, ""), (out[name]["result"], out[name]["why"]))
                self.assertNotIn("lean", out[name])

    def test_a_verdict_a_guard_demoted_keeps_no_lean(self) -> None:
        # A departure citing nothing is demoted to not verifiable by rule 3; the lean was never the model's.
        out = resolve(
            {"goal": answer("departure", "departure"), "line_1": answer("consistent", "consistent")}
        )
        for name in ("goal", "line_1"):
            with self.subTest(name=name):
                self.assertEqual(UNVERIFIABLE, out[name]["result"])
                self.assertNotEqual(reading_wording.WHY_STANDS, out[name]["why"])
                self.assertNotIn("lean", out[name])

    def test_a_standing_verdict_keeps_no_lean(self) -> None:
        out = resolve({"goal": answer("departure", "consistent", cites=(1,))}, lines=[])
        self.assertEqual(reading_wording.RESULT_DEPARTURE, out["goal"]["result"])
        self.assertNotIn("lean", out["goal"])

    def test_claims_not_reached_and_a_refused_goal_keep_no_lean(self) -> None:
        out = resolve(
            {
                "goal": answer("unverifiable", "departure"),
                "line_1": answer("not_reached", "departure", cites=(2,)),
                "claims": answer("unverifiable", "departure"),
            },
            scope=reading_wording.SCOPE_LAST_TURN,
        )
        self.assertNotIn("lean", out["claims"])
        self.assertNotIn("lean", out["line_1"])
        refused = resolve({"goal": answer("goal_unclear", "departure")})
        self.assertEqual(reading_wording.RESULT_GOAL_UNCLEAR, refused["goal"]["result"])
        self.assertTrue(all("lean" not in row for row in refused.values()))

    def test_a_line_the_prompt_never_posed_keeps_no_lean(self) -> None:
        selection = reading_records.Selection(
            (person_entry(),), asked_output=False, lines_no_room=True
        )
        out = resolve({"line_1": answer("unverifiable", "departure")}, selection=selection)
        self.assertEqual(reading_wording.WHY_LINES_NO_ROOM, out["line_1"]["why"])
        self.assertNotIn("lean", out["line_1"])

    def test_the_unasked_lane_keeps_none_it_volunteers(self) -> None:
        out = resolve({"goal": answer("unverifiable", "departure")}, lean=False)
        self.assertNotIn("lean", out["goal"])

    def test_the_resolver_keeps_no_lean_it_did_not_get_beside_the_models_own_unverifiable(
        self,
    ) -> None:
        # The resolver's own guard, held without the final filter behind it: a verdict a rule demoted
        # must not keep its lean even if a future demotion forgot to name itself in `why`.
        by_index = {1: person_entry(), 2: entry()}
        with mock.patch.object(
            reading_verdict, "_lean_kept", side_effect=lambda criterion, _name: criterion
        ):
            for token in ("departure", "consistent", "not_reached"):
                with self.subTest(token=token):
                    row = reading_verdict._resolve_one(
                        answer(token, "departure"),
                        by_index,
                        name="goal",
                        clause="ship it",
                        detail_cap_chars=200,
                    )
                    self.assertEqual(UNVERIFIABLE, row.get("result", UNVERIFIABLE))
                    self.assertNotIn("lean", row)
            kept = reading_verdict._resolve_one(
                answer("unverifiable", "departure"),
                by_index,
                name="goal",
                clause="ship it",
                detail_cap_chars=200,
            )
            self.assertEqual("departure", kept["lean"])

    def test_the_final_pass_drops_a_lean_a_later_guard_moved_off_its_row(self) -> None:
        moved: reading_records.Criterion = {
            "result": reading_wording.RESULT_DEPARTURE,
            "cites": ("f1",),
            "detail": "",
            "clause": "",
            "why": reading_wording.WHY_RECORDED_WRITE,
            "lean": "departure",
        }
        self.assertNotIn("lean", reading_verdict._lean_kept(moved, "line_1"))


class AProducedReadingCarriesTheLeanOnEveryRoute(unittest.TestCase):
    """The single prompt, and Codex, which shares its prompt and resolver."""

    class _Config:
        reading_settle_sec = 8.0
        annotation_line_cap_chars = 800
        annotation_text_cap_chars = 240
        annotation_goal_cap_chars = 1_000
        claude_reading_model = "claude-sonnet-5-5"
        codex_reading_model = "gpt-5.5"

    FACT: ClassVar[dict[str, Any]] = {
        "fact_id": "f1",
        "type": "user_message",
        "by": "",
        "summary": "please add a CSV export",
        "at": 90.0,
        "evidence": {"source": "root transcript", "confidence": "exact"},
        "source_session": {"harness": "claude", "sid": "s1"},
    }

    def produce(self, module: Any, harness: str) -> tuple[Any, str]:
        prompts: list[str] = []

        def model(prompt: str, **_kw: Any) -> tuple[str, str]:
            prompts.append(prompt)
            return '{"goal": {"result": "unverifiable", "cites": [1], "lean": "departure"}}', "ok"

        fact = {**self.FACT, "source_session": {"harness": harness, "sid": "s1"}}
        config = make_config() if module is codex_reading else cast("Any", self._Config())
        assessment, why, _spent = module.produce(
            config,
            {"harness": harness, "sid": "s1", "state": "working", "ended_at": None},
            [{"n": 3, "at": 50.0, "goal": "add a CSV export", "output": ""}],
            [fact],
            now=200.0,
            stamp_text="read at 10:00",
            model=model,
        )
        self.assertEqual("", why)
        (prompt,) = prompts
        self.assertIn(reading_prompt.LEAN_RULE, prompt)
        return assessment, prompt

    def test_a_claude_code_reading_stores_the_goals_lean(self) -> None:
        assessment, _ = self.produce(reading, "claude")
        self.assertEqual("departure", assessment["criteria"]["goal"]["lean"])

    def test_a_codex_reading_stores_the_goals_lean(self) -> None:
        assessment, _ = self.produce(codex_reading, "codex")
        self.assertEqual("departure", assessment["criteria"]["goal"]["lean"])


def stored(**criteria: Any) -> dict[str, Any]:
    return {"cites": [], "detail": "", "clause": "", "why": "", **criteria}


class TheStoreRefusesALeanItCouldNotHaveKept(unittest.TestCase):
    def test_a_lean_beside_the_models_own_cant_tell_reads_back(self) -> None:
        row = annotation_store._criterion(
            stored(result=UNVERIFIABLE, cites=["f1"], lean="consistent"), 240
        )
        assert row is not None
        self.assertEqual("consistent", row["lean"])

    def test_a_row_without_a_lean_reads_back_without_one(self) -> None:
        row = annotation_store._criterion(stored(result=UNVERIFIABLE), 240)
        assert row is not None
        self.assertNotIn("lean", row)

    def test_a_lean_beside_anything_else_refuses_the_row(self) -> None:
        for name, value in (
            (
                "departure",
                stored(result=reading_wording.RESULT_DEPARTURE, cites=["f1"], lean="departure"),
            ),
            (
                "consistent",
                stored(result=reading_wording.RESULT_CONSISTENT, cites=["f1"], lean="consistent"),
            ),
            ("not reached", stored(result=reading_wording.RESULT_NOT_REACHED, lean="departure")),
            ("no result", stored(lean="departure")),
            ("a stored reason", stored(result=UNVERIFIABLE, why="uncited", lean="departure")),
            ("an unknown token", stored(result=UNVERIFIABLE, cites=["f1"], lean="sideways")),
            ("an empty token", stored(result=UNVERIFIABLE, cites=["f1"], lean="")),
            # Owner ruling, 2026-12-02: a lean needs at least one entry the row cites.
            ("a row citing nothing", stored(result=UNVERIFIABLE, lean="departure")),
        ):
            with self.subTest(name=name):
                self.assertIsNone(annotation_store._criterion(value, 240))

    def test_a_lean_on_the_claims_row_refuses_the_reading(self) -> None:
        criteria = {
            "goal": stored(result=UNVERIFIABLE, cites=["f1"], lean="departure"),
            "claims": stored(result=UNVERIFIABLE, cites=["f1"], lean="departure"),
        }
        self.assertIsNone(annotation_store._criteria(criteria, 240))
        del criteria["claims"]["lean"]
        self.assertIsNotNone(annotation_store._criteria(criteria, 240))

    def test_a_lean_on_any_key_but_the_goal_or_a_line_refuses_the_reading(self) -> None:
        # The legacy `output` row, which reads back as `line_1`, is never a row the producer
        # leans on, so a lean there is a file the producer did not write.
        lean = stored(result=UNVERIFIABLE, cites=["f1"], lean="consistent")
        plain = stored(result=UNVERIFIABLE, cites=["f1"])
        for keys, refused in (
            (("goal", "line_1", "line_2"), False),
            (("line_2",), False),
            (("output",), True),
        ):
            with self.subTest(keys=keys):
                names = ("goal", "output") if keys == ("output",) else ("goal", "line_1", "line_2")
                criteria = {name: lean if name in keys else plain for name in names}
                kept = annotation_store._criteria(criteria, 240)
                self.assertEqual(refused, kept is None, kept)


class TheBoardViewKeepsTheLeanTheRulingsAllow(unittest.TestCase):
    """`drift_view.criterion`, the terminal's copy of the page's `criterion`."""

    def row(self, raw: dict[str, Any], **over: Any) -> drift_view.Criterion:
        return drift_view.criterion(
            over.pop("key", "line_1"),
            "Tests pass",
            raw,
            [],
            limit=over.pop("limit", False),
            unsettled=over.pop("unsettled", False),
        )

    def test_a_cited_lean_is_kept_and_a_harness_limit_does_not_hide_it(self) -> None:
        # Owner ruling, 2026-12-02: hide for an unsettled direction only, not a harness limit.
        raw = stored(result=UNVERIFIABLE, cites=["f1"], lean="consistent")
        for limit in (False, True):
            with self.subTest(limit=limit):
                self.assertEqual("consistent", self.row(raw, limit=limit).lean)

    def test_an_unsettled_later_direction_hides_it(self) -> None:
        raw = stored(result=UNVERIFIABLE, cites=["f1"], lean="departure")
        self.assertEqual("", self.row(raw, key="goal", unsettled=True).lean)

    def test_a_lean_on_a_row_citing_nothing_is_a_row_it_cannot_read(self) -> None:
        # Owner ruling, 2026-12-02: a lean needs at least one entry the row cites.
        row = self.row(stored(result=UNVERIFIABLE, lean="departure"))
        self.assertEqual(("", drift_view.WHY_MALFORMED), (row.lean, row.why))

    def test_a_lean_on_the_legacy_output_row_is_a_row_it_cannot_read(self) -> None:
        row = self.row(stored(result=UNVERIFIABLE, cites=["f1"], lean="departure"), key="output")
        self.assertEqual(("", drift_view.WHY_MALFORMED), (row.lean, row.why))


def leaned(row: dict[str, Any], lean: str) -> dict[str, Any]:
    return {**row, "lean": lean}


class ALeanNeverSetsALevel(unittest.TestCase):
    def test_the_analysis_level_reads_the_same_with_and_without_leans(self) -> None:
        for lean in ("departure", "consistent"):
            plain = a_reading(goal=criterion(UNVERIFIABLE), line_1=criterion(UNVERIFIABLE))
            leaning = a_reading(
                goal=leaned(criterion(UNVERIFIABLE), lean),
                line_1=leaned(criterion(UNVERIFIABLE), lean),
            )
            with self.subTest(lean=lean):
                self.assertEqual(analyze(plain, PASSING), analyze(leaning, PASSING))
                self.assertEqual(levels.NOT_ENOUGH, analyze(leaning, PASSING).level)

    def test_a_lean_in_line_citing_a_passing_check_is_still_no_level(self) -> None:
        # The cited pass would carry None or low under a `consistent`; under a lean it carries nothing.
        plain = a_reading(goal=criterion(UNVERIFIABLE, "m1"), line_1=criterion(UNVERIFIABLE, "c1"))
        leaning = a_reading(
            goal=leaned(criterion(UNVERIFIABLE, "m1"), "consistent"),
            line_1=leaned(criterion(UNVERIFIABLE, "c1"), "consistent"),
        )
        self.assertEqual(analyze(plain, PASSING), analyze(leaning, PASSING))
        self.assertNotEqual(levels.NONE_OR_LOW, analyze(leaning, PASSING).level)

    def test_a_lean_beside_a_supported_line_leaves_the_level_the_line_alone_sets(self) -> None:
        for lean in ("departure", "consistent"):
            with self.subTest(lean=lean):
                plain = a_reading(
                    goal=criterion(UNVERIFIABLE),
                    line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
                )
                leaning = a_reading(
                    goal=leaned(criterion(UNVERIFIABLE), lean),
                    line_1=criterion(reading_wording.RESULT_CONSISTENT, "c1"),
                )
                self.assertEqual(analyze(plain, PASSING), analyze(leaning, PASSING))

    def test_the_record_gate_holds_a_leaning_row_as_it_holds_any_other(self) -> None:
        rows = [{"level": levels.NOT_ENOUGH, "reasons": ["outcome-not-shown"], "lean": "departure"}]
        held = reading_evidence.hold(
            copy.deepcopy(rows), reading_evidence.Held(False, reading_evidence.PART_TRANSCRIPT)
        )
        self.assertEqual(levels.NOT_ENOUGH, held[0]["level"])
        self.assertEqual(["outcome-not-shown"], held[0]["reasons"])


class ALeanNeverOffersSteerBack(unittest.TestCase):
    def leaning_row(self, lean: str) -> dict[str, Any]:
        criteria = {
            "goal": steer.row_of(UNVERIFIABLE, clause=steer.GOAL, lean=lean),
            "line_1": steer.row_of(UNVERIFIABLE, clause=steer.L1, lean=lean),
        }
        for row in criteria.values():
            row["detail"] = ""
        return steer.session_row(annotation_assessment=steer.reading(**criteria))

    def test_a_lean_away_composes_exactly_what_no_lean_does(self) -> None:
        facts = (steer.check("c-pass", 115, "passed"),)
        for lean in ("departure", "consistent"):
            with self.subTest(lean=lean):
                without = copy.deepcopy(self.leaning_row(lean))
                for row in without["annotation_assessment"]["criteria"].values():
                    del row["lean"]
                self.assertEqual(
                    steer.compose(without, facts), steer.compose(self.leaning_row(lean), facts)
                )
                self.assertNotIn(
                    "departed at",
                    steer.rendered(steer.compose(self.leaning_row(lean), facts).get("parts", [])),
                )

    def test_a_lean_beside_a_departure_is_not_a_departure_to_steer_from(self) -> None:
        row = steer.session_row(
            annotation_assessment=steer.reading(
                line_1=steer.row_of(steer.DEPARTED, ("c-fail",), clause=steer.L1, lean="departure")
            )
        )
        text = steer.rendered(steer.compose(row, steer.FACTS).get("parts", []))
        self.assertNotIn(f"{steer.L1}: departed", text)


class ALeanNeverReachesTheLiveMonitor(unittest.TestCase):
    def test_the_monitor_never_asks_for_one_and_refuses_a_reply_carrying_one(self) -> None:
        turns = [live_monitor.Turn(1, "f1", "user", "ship it")]
        self.assertNotIn("lean", live_monitor.build_prompt("ship it", turns))
        reply = json.dumps(
            {"level": "not_enough", "reason": "Too little.", "cites": [], "lean": "departure"}
        )
        self.assertEqual((None, "malformed"), live_monitor._parse(reply, turns))


class TheTerminalPrintsTheLeanUnderItsLineOnly(unittest.TestCase):
    def test_the_words_are_the_pages_and_never_a_level(self) -> None:
        self.assertEqual({"departure": AWAY, "consistent": TOWARD}, terminal_reading.LEAN_WORDS)
        for words in terminal_reading.LEAN_WORDS.values():
            self.assertNotIn(words, terminal_reading.LEVEL_NAMES.values())

    def test_a_lean_beside_a_verdict_makes_the_view_unreadable(self) -> None:
        view = {
            "lines": [{"key": "goal", "state": "departs", "lean": "departure"}],
            "departures": ["goal"],
        }
        self.assertEqual("unknown", terminal_reading.adapt(view).malformed)
        good = {"lines": [{"key": "goal", "state": "cant-tell", "lean": "departure"}]}
        self.assertEqual("departure", terminal_reading.adapt(good).lines[0].lean)


class ALeanNeverReachesSessionsOrTheFooter(unittest.TestCase):
    def test_sessions_never_reads_a_lean_away_as_a_departure(self) -> None:
        row = {
            "annotation_assessment": {
                "read_at": 1.0,
                "criteria": {
                    "goal": stored(result=UNVERIFIABLE, cites=["f1"], lean="departure"),
                    "line_1": stored(result=UNVERIFIABLE, cites=["f1"], lean="departure"),
                },
            }
        }
        self.assertFalse(terminal_sessions._reading_departs(row))
        self.assertEqual([], terminal_sessions._departures(row, annotate=True))

    def test_neither_reads_the_lean_key_at_all(self) -> None:
        for module in (terminal_sessions, footer_lines):
            with self.subTest(module=module.__name__):
                self.assertNotIn('"lean"', inspect.getsource(module))


if __name__ == "__main__":
    unittest.main()
