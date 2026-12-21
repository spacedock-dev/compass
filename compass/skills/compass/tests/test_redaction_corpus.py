"""Generated spelling product. After improving the filter, lock in the new hidden bits with

python3 -m compass.skills.compass.tests.test_redaction_corpus --update

Use --seed N to replay a full scheduled run. The six case indices below are append-only.
"""

from __future__ import annotations

import argparse
import itertools
import json
import random
import unittest
from pathlib import Path
from unittest.mock import patch

from compass_runtime import records

from .redaction_surfaces import SURFACES, predecessor, render, summary

SNAPSHOT = Path(__file__).with_name("fixtures") / "redaction-verdicts.json"


class CorpusTest(unittest.TestCase):
    def test_readers_keep_every_protection_in_the_sample(self) -> None:
        with patch(f"{__name__}.summary") as report:
            check_corpus()
        self.assertEqual(9, report.call_count)
        self.assertIn("cases 512,", report.call_args_list[0].args[0])

    def test_readers_get_every_spelling_axis_on_each_run(self) -> None:
        self.assertEqual(20736, len(set(IDS)))
        for i, axis in enumerate(AXES):
            self.assertEqual(set(range(len(axis))), {int(c[i], 16) for c in sample()})
        _, plant, parts = spelling("000000")
        for shown in render(plant, plant).values():
            self.assertTrue(all(part in shown for part in parts))

    def test_readers_cannot_lose_a_hidden_value_in_an_edited_snapshot(self) -> None:
        with self.assertRaisesRegex(AssertionError, "000000"):
            compare("000000", "11111111", "11111110")

    def test_readers_get_matching_answers_outside_the_declared_differences(self) -> None:
        with self.assertRaisesRegex(AssertionError, "000000"):
            agree("000000", "11111111", "11111110")

    def test_readers_are_protected_even_if_only_a_middle_fragment_survives(self) -> None:
        _, _, parts = spelling("000000")
        self.assertFalse(hidden(records.SECRET_MARKER + parts[1], parts))


CUES = (
    "Authorization: Bearer",
    "DB_PASSWORD",
    "--password",
    "SESSION",
    "token",
    "pwd",
    "secret",
    "api_key",
    "--token",
    "-p",
    "Authorization: Basic",
    "password",
)
SEPARATORS = (" ", "\t", "=", ": ", ":", " = ")
QUOTES = ("", "'", '"')
ENCODINGS = ("raw", "percent", "hidden", "markup")
TAILS = ("", " next", ";", ",", ")", " && done")
JOINERS = ("", "-", "_", ".")
AXES = (CUES, SEPARATORS, QUOTES, ENCODINGS, TAILS, JOINERS)
IDS = [
    "".join(row) for row in itertools.product(*["0123456789abcdef"[: len(axis)] for axis in AXES])
]


def sample() -> set[str]:
    return set(random.Random(1869).sample(IDS, 512))


def spelling(case: str) -> tuple[str, str, tuple[str, ...]]:
    cue, sep, quote, encoding, tail, joiner = (
        axis[int(index, 16)] for axis, index in zip(AXES, case, strict=True)
    )
    if encoding == "percent":
        sep = "".join(f"%{ord(ch):02X}" for ch in sep)
    elif encoding in {"hidden", "markup"}:
        cue = cue[:-1] + ("\u200b" if encoding == "hidden" else "<b>") + cue[-1]
    parts = ("Orchid" + case[:2], "River" + case[2:4], "Birch" + case[4:])
    plant = joiner.join(parts)
    return cue + sep + quote + plant + quote + tail, plant, parts


def hidden(shown: str, parts: tuple[str, ...]) -> bool:
    return records.SECRET_MARKER in shown and not any(part in shown for part in parts)


def verdict(case: str) -> str:
    raw, plant, parts = spelling(case)
    shown = render(raw, plant)
    return "".join("1" if hidden(shown[name], parts) else "0" for name in SURFACES)


# Mixed observations on the predecessor, in SURFACES order. No entry can override
# a hidden bit. A partial improvement must be recorded before it can become mixed.
DIFFERENCES = {
    "11111100": "The text recognizers see a span that the split argv parser misses, leaving echo without a value.",
    "11111110": "Argv masks a word but does not recover the bare value for echo.",
    "00011010": "Prose and argv treat assignments as private, but argv does not supply a matching echo value.",
    "00011011": "Prose and argv protect assignments outside the page grammar and echo knows the value.",
    "00011000": "Only prose and direction recognize the assignment after normalizing words.",
}


def compare(case: str, before: str, after: str) -> None:
    for name, old, new in zip(SURFACES, before, after, strict=True):
        if old == "1" and new == "0":
            raise AssertionError(f"{case} newly visible on {name}")


def agree(case: str, expected: str, observed: str) -> None:
    if len(set(observed)) > 1 and (observed != expected or observed not in DIFFERENCES):
        raise AssertionError(f"{case} undeclared surface disagreement")


def read_snapshot(data: str) -> dict[str, str]:
    rows: dict[str, str] = json.loads(data)
    if list(rows) != IDS:
        raise AssertionError(
            "Missing or reordered case " + next(iter(set(IDS) - set(rows)), "index")
        )
    for case, bits in rows.items():
        if not isinstance(bits, str) or len(bits) != len(SURFACES) or set(bits) - set("01"):
            raise AssertionError(f"{case} invalid verdicts")
        agree(case, bits, bits)
    return rows


def check_long_messages(cases: list[str]) -> None:
    # Main withheld these messages outright. Even spellings visible on every
    # short surface must stay private here. Batch them to keep the PR run small.
    for offset in range(0, len(cases), 512):
        batch = cases[offset : offset + 512]
        lines = [spelling(case)[0] for case in batch]
        raw = (
            "Opening. <b> "
            + "ordinary words " * 1100
            + "\n"
            + "\n".join(lines)
            + "\nEnd of the examples. Closing."
        )
        for shown in (
            records.redact_secrets(raw),
            records.redact_clip(raw, len(raw) * 2),
            records.safe_text(raw, len(raw) * 2),
            records.mask_prose(raw),
        ):
            if not (shown.startswith("Opening.") and shown.endswith("Closing.")):
                raise AssertionError(f"Lost surrounding text in batch {offset}")
            if not hidden(shown, ("Orchid", "River", "Birch")):
                raise AssertionError(f"Newly visible long message value in batch {offset}")


def check_corpus(
    *, seed: int | None = None, update: bool = False, compare_base: bool = False
) -> None:
    expected = read_snapshot(SNAPSHOT.read_text(encoding="utf-8"))
    selected = sample()
    baseline = expected
    if compare_base and (data := predecessor(SNAPSHOT)) is not None:
        baseline = read_snapshot(data)
        for case, bits in baseline.items():
            compare(case, bits, expected[case])
            if bits != expected[case]:
                selected.add(case)
    cases = IDS.copy() if seed is not None or update else sorted(selected)
    if seed is not None:
        summary(f"Redaction seed {seed}")
        random.Random(seed).shuffle(cases)
    results = {case: verdict(case) for case in cases}
    summary(
        f"Redaction cases {len(results)}, mixed {sum(len(set(bits)) > 1 for bits in results.values())}"
    )
    for i, name in enumerate(SURFACES):
        gains = sum(bits[i] > baseline[c][i] for c, bits in results.items())
        losses = sum(bits[i] < baseline[c][i] for c, bits in results.items())
        summary(f"- {name} newly hidden {gains}, newly visible {losses}")
    for case, bits in results.items():
        compare(case, expected[case], bits)
        agree(case, bits if update else expected[case], bits)
    check_long_messages(cases)
    if update:
        SNAPSHOT.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true")
    mode.add_argument("--compare-base", action="store_true")
    mode.add_argument("--seed", type=int)
    check_corpus(**vars(parser.parse_args()))
