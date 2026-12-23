"""Two or three cues side by side. A value masked when its cue stands alone stays masked.

python3 -m compass.skills.compass.tests.test_redaction_compositions --full

runs every recorded case. --update records what a change newly hides, --seed N replays a nightly
run, and --list names each case that already shows a value. Validate runs --compare-base once,
outside the coverage matrix.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import string
import unittest
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import patch

from . import redaction_compositions as compositions
from .redaction_compositions import SHAPES, Case, revealed, surfaces, verdict
from .redaction_surfaces import predecessor, summary

RECORD = Path(__file__).with_name("fixtures") / "redaction-compositions.json"
# Two of these name one of up to 3,844 distinct verdicts.
DIGITS = string.digits + string.ascii_letters
Verdicts = dict[Case, str]


def _group(case: Case) -> str:
    return f"{case.plane}/{case.layout} {case.shapes[0]}"


def counted(verdicts: Verdicts) -> dict[str, dict[str, int]]:
    """How many cases already show a value a second cue brought into view, by the cue's family."""
    found: dict[str, Counter[str]] = {}
    for case in verdicts:
        for name, bits in revealed(case, verdicts).items():
            for place, shape in enumerate(case.shapes):
                if bits >> place & 1:
                    found.setdefault(SHAPES[shape].family, Counter())[name] += 1
    return {family: dict(sorted(found[family].items())) for family in sorted(found)}


def write_record(verdicts: Verdicts) -> str:
    codes = sorted(set(verdicts.values()))
    index = {bits: DIGITS[i // 62] + DIGITS[i % 62] for i, bits in enumerate(codes)}
    groups: dict[str, str] = {}
    for case, bits in verdicts.items():
        groups[_group(case)] = groups.get(_group(case), "") + index[bits]
    record = {
        "revealed": counted(verdicts),
        "axes": compositions.axes(),
        "codes": " ".join(codes),
        "verdicts": groups,
    }
    return json.dumps(record, indent=1) + "\n"


def read_record(data: str) -> Verdicts:
    record: dict[str, Any] = json.loads(data)
    now = compositions.axes()
    for axis, marks in record["axes"].items():
        for name, mark in marks.items():
            if now[axis].get(name) != mark:
                raise AssertionError(f"{name} changed or left {axis}. Add a new spelling instead")
    codes = record["codes"].split()
    rows = {name: iter(row) for name, row in record["verdicts"].items()}
    verdicts = {}
    for case in compositions.plan(record["axes"]):
        try:
            row = rows[_group(case)]
            high, low = DIGITS.index(next(row)), DIGITS.index(next(row))
            verdicts[case] = codes[high * 62 + low]
        except (KeyError, StopIteration, ValueError, IndexError):
            raise AssertionError(f"{case.name} has no recorded verdict") from None
        if len(verdicts[case]) != len(surfaces(case)):
            raise AssertionError(f"{case.name} has an invalid verdict")
    if any(next(row, "") for row in rows.values()):
        raise AssertionError("The record holds more cases than its axes give")
    if record["revealed"] != counted(verdicts):
        raise AssertionError("The revealed counts do not match the verdicts")
    return verdicts


def gained(case: Case, before: str, after: str) -> str:
    """The surfaces that show more than they did, with which cue, and never the value."""
    places = dict(enumerate(case.shapes, case.start))
    return ", ".join(
        f"{surface} ({' and '.join(places[i] for i in places if new >> i & 1)})"
        for surface, new in (
            (surface, int(b) & ~int(a))
            for surface, a, b in zip(surfaces(case), before, after, strict=True)
        )
        if new
    )


def refuse(title: str, rows: list[str]) -> None:
    if rows:
        more = f"\nand {len(rows) - 20} more" if len(rows) > 20 else ""
        raise AssertionError(f"{len(rows)} {title}\n" + "\n".join(rows[:20]) + more)


def observe(cases: list[Case], jobs: int) -> Verdicts:
    if jobs == 1:
        return {case: verdict(case) for case in cases}
    with ProcessPoolExecutor(jobs) as pool:
        return dict(zip(cases, pool.map(verdict, cases, chunksize=32), strict=True))


def check_compositions(
    *,
    seed: int | None = None,
    full: bool = False,
    update: bool = False,
    compare_base: bool = False,
    jobs: int = 1,
) -> None:
    recorded = read_record(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else {}
    plan = compositions.plan(compositions.axes())
    missing = [case.name for case in plan if case not in recorded]
    if not update:
        refuse("cases have no recorded verdict. Run --update", missing)
    cases = [
        case for case, sampled in plan.items() if sampled or full or update or seed is not None
    ]
    if compare_base and (data := predecessor(RECORD)) is not None:
        base = read_record(data)
        rows = [(case, gained(case, bits, recorded[case])) for case, bits in base.items()]
        refuse("cases newly visible in the record", [f"{c.name}: {on}" for c, on in rows if on])
        cases = list(
            dict.fromkeys([*cases, *(c for c, bits in base.items() if recorded[c] != bits)])
        )
    if seed is not None:
        summary(f"Composition seed {seed}")
        random.Random(seed).shuffle(cases)
    seen = observe(cases, jobs)
    merged = recorded | seen
    shown = sum(bool(revealed(case, merged)) for case in cases)
    summary(f"Redaction compositions {len(cases)}, already revealed {shown}")
    known = [case for case in cases if case in recorded]
    refuse(
        "cases newly visible",
        [f"{c.name}: {on}" for c in known if (on := gained(c, recorded[c], seen[c]))],
    )
    if update:
        RECORD.write_text(write_record({case: seen[case] for case in plan}), encoding="utf-8")
        return
    refuse(
        "cases hide more than the record says. Run --update to keep that",
        [f"{c.name}: {gained(c, seen[c], recorded[c])}" for c in known if seen[c] != recorded[c]],
    )


class CompositionTest(unittest.TestCase):
    """The runner on a few cases. Validate and the nightly job run the plan itself."""

    alone = Case("text", "plain", ("flag",), (), 1)
    first = Case("text", "plain", ("cookie",), ())
    pair = Case("text", "plain", ("cookie", "flag"), ("space",))
    hidden = "0" * 13
    shown = "2" + "0" * 12

    def run_with(self, recorded: str, seen: str, base: str | None = None, **mode: Any) -> None:
        cases = {self.alone: False, self.first: False, self.pair: base is None}

        def rows(bits: str) -> Verdicts:
            return {self.alone: self.hidden, self.first: self.hidden, self.pair: bits}

        def read(data: str) -> Verdicts:
            return rows(data)

        with (
            patch(f"{__name__}.compositions.plan", return_value=cases),
            patch(f"{__name__}.read_record", side_effect=read),
            patch(f"{__name__}.predecessor", return_value=base),
            patch(f"{__name__}.observe", side_effect=lambda cases, _: dict.fromkeys(cases, seen)),
            patch(f"{__name__}.summary"),
            patch(f"{__name__}.RECORD") as record,
        ):
            record.read_text.return_value = recorded
            check_compositions(compare_base=base is not None, **mode)

    def test_a_reader_never_sees_a_value_the_record_or_the_base_hid(self) -> None:
        with self.assertRaisesRegex(AssertionError, r"cookie \+space\+ flag: page \(flag\)"):
            self.run_with(self.hidden, self.shown)
        # The edited record agrees with the filter, and only the merge base disagrees.
        with self.assertRaisesRegex(AssertionError, "newly visible in the record"):
            self.run_with(self.shown, self.shown, base=self.hidden)
        # A changed row is run even when the sample leaves it out.
        with self.assertRaisesRegex(AssertionError, "newly visible"):
            self.run_with(self.hidden, self.shown, base=self.shown)
        with self.assertRaisesRegex(AssertionError, "newly visible"):
            self.run_with(self.hidden, self.shown, update=True)
        self.run_with(self.shown, self.shown)
        self.run_with(self.hidden, self.hidden, base=self.hidden)

    def test_a_value_hidden_again_has_to_leave_the_record(self) -> None:
        with self.assertRaisesRegex(AssertionError, "hide more than the record says"):
            self.run_with(self.shown, self.hidden)

    def test_only_a_cue_that_works_alone_and_stands_apart_counts_as_revealed(self) -> None:
        rows = {self.alone: self.hidden, self.first: self.hidden, self.pair: self.shown}
        self.assertEqual({"page": 2}, revealed(self.pair, rows))
        self.assertEqual({}, revealed(self.pair, rows | {self.alone: self.shown}))
        glued = Case("text", "plain", ("cookie", "flag"), ("dash",))
        self.assertEqual({}, revealed(glued, rows | {glued: self.shown}))

    def test_a_record_reads_back_and_refuses_an_edited_spelling_or_a_missing_case(self) -> None:
        few: compositions.Axes = {
            axis: dict(list(marks.items())[:3]) for axis, marks in compositions.axes().items()
        }
        few |= dict.fromkeys(("core_shapes", "labels"), few["shapes"])
        with patch.object(compositions, "axes", return_value=few):
            verdicts = {case: "0" * len(surfaces(case)) for case in compositions.plan(few)}
            data = write_record(verdicts)
            self.assertEqual(verdicts, read_record(data))
            record = json.loads(data)
            group = next(iter(record["verdicts"]))
            for broken in (
                record | {"verdicts": record["verdicts"] | {group: ""}},
                record
                | {"verdicts": record["verdicts"] | {group: record["verdicts"][group] + "00"}},
                record | {"revealed": {"flag": {"page": 1}}},
                record | {"axes": few | {"shapes": {"auth-bearer": "00000000"}}},
            ):
                with self.assertRaises(AssertionError):
                    read_record(json.dumps(broken))

    def test_the_plan_reaches_every_cue_joiner_and_layout(self) -> None:
        plan = compositions.plan(compositions.axes())
        sampled = [case for case, run in plan.items() if run]
        for cases in (list(plan), sampled):
            self.assertEqual(set(SHAPES), {name for case in cases for name in case.shapes})
            self.assertEqual(
                set(compositions.JOINERS), {name for case in cases for name in case.joiners}
            )
            layouts = {layout for shares in compositions.SHARES.values() for layout in shares}
            self.assertEqual(layouts, {(case.plane, case.layout) for case in cases})

    def test_the_planted_words_reach_every_surface_without_a_cue(self) -> None:
        # Otherwise a surface that shows nothing would pass as one that hides.
        for case in (self.pair, Case("project", "plain", ("cookie", "flag"), ("space",))):
            words = compositions.planted(case)
            shown = compositions.answers(case.plane, " ".join(words.values()), words.values())
            for name in surfaces(case):
                self.assertTrue(all(compositions.visible(shown[name], w) for w in words.values()))

    def test_the_record_matches_the_plan_and_the_filter(self) -> None:
        recorded = read_record(RECORD.read_text(encoding="utf-8"))
        self.assertEqual(set(compositions.plan(compositions.axes())), set(recorded))
        for case in random.Random(1869).sample([c for c in recorded if c.plane != "tagged"], 60):
            self.assertEqual("", gained(case, recorded[case], verdict(case)), case.name)


def print_revealed() -> None:
    verdicts = read_record(RECORD.read_text(encoding="utf-8"))
    for case in verdicts:
        if found := revealed(case, verdicts):
            cues = {case.shapes[i] for bits in found.values() for i in range(3) if bits >> i & 1}
            print(f"{case.name}: {', '.join(sorted(cues))} on {', '.join(found)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--update", action="store_true")
    mode.add_argument("--compare-base", action="store_true")
    mode.add_argument("--seed", type=int)
    mode.add_argument("--list", action="store_true")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    options = vars(parser.parse_args())
    if options.pop("list"):
        print_revealed()
    else:
        check_compositions(**options)
