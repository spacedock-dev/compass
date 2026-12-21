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

from .redaction_surfaces import SURFACES, predecessor, render, render_text, summary

SNAPSHOT = Path(__file__).with_name("fixtures") / "redaction-verdicts.json"


class CorpusTest(unittest.TestCase):
    def test_readers_keep_long_values_private_across_unlisted_headers_and_separators(self) -> None:
        _, plant, parts = spelling("b00000")
        for cue, gap in (
            ("auth", " "),
            ("Cookie:", " "),
            ("PGPASS", "="),
            ("credentials", "="),
            ("X-Api-Key:", "\n"),
            ("password", "\n"),
            ("password", "\u00a0"),
            ("token", " => "),
            ("client_secret", "->"),
            ("passcode", ": "),
        ):
            line = cue + gap + plant
            short = "Start. <b> " + line + " Done."
            edge = (short + " ordinary words " * 1100)[:16384]
            self.assertTrue(records.redact_secrets(edge).startswith(records.redact_secrets(short)))
            self.assertTrue(records.redact_secrets(edge + " ") == records.SECRET_MARKER)
            self.check_long_windows(line, parts)

    def test_readers_never_see_a_long_value_after_another_cue_or_linking_word(self) -> None:
        raw, plant, parts = spelling("b00000")
        for line in (CUES[4] + " " + raw, CUES[6] + " " + raw, CUES[11] + " is " + plant):
            self.check_long_windows(line, parts)

    def check_long_windows(self, line: str, parts: tuple[str, ...]) -> None:
        for at_start in (True, False):
            padding = " ordinary words " * 1100
            body = (line + padding) if at_start else (padding + line)
            text = "Start. <b> " + body + " Done."
            for name, shown in render_text(text, len(text) * 2).items():
                with self.subTest(surface=name, at_start=at_start):
                    self.assertTrue(hidden(shown, parts))
                    self.assertTrue(shown == records.SECRET_MARKER)

    def test_readers_keep_protection_when_a_change_edits_an_unsampled_case(self) -> None:
        selected, outside = "000000", "000001"
        old = {selected: "11111111", outside: "00000000"}
        improved = dict.fromkeys(old, "11111111")
        with (
            patch(f"{__name__}.IDS", list(old)),
            patch(f"{__name__}.sample", return_value={selected}),
            patch(f"{__name__}.SNAPSHOT") as snapshot,
            patch(f"{__name__}.predecessor") as prior,
            patch(f"{__name__}.verdict", side_effect=old.__getitem__),
            patch(f"{__name__}.summary"),
            patch(f"{__name__}.check_long_messages"),
        ):
            prior.return_value = json.dumps(improved)
            snapshot.read_text.return_value = json.dumps(old)
            with self.assertRaisesRegex(AssertionError, outside):
                check_corpus(compare_base=True)
            prior.return_value = json.dumps(old)
            snapshot.read_text.return_value = json.dumps(improved)
            with self.assertRaisesRegex(AssertionError, outside):
                check_corpus(compare_base=True)

    def test_readers_get_the_seeded_full_product_in_both_lengths(self) -> None:
        ids = ["000000", "000001", "000002"]
        with (
            patch(f"{__name__}.IDS", ids),
            patch(f"{__name__}.sample", return_value={ids[0]}),
            patch(f"{__name__}.SNAPSHOT") as snapshot,
            patch(f"{__name__}.verdict", return_value="11111111") as observe,
            patch(f"{__name__}.summary"),
            patch(f"{__name__}.check_long_messages") as long_run,
        ):
            snapshot.read_text.return_value = json.dumps(dict.fromkeys(ids, "11111111"))
            check_corpus(seed=1)
            expected = ids.copy()
            random.Random(1).shuffle(expected)
            self.assertEqual([call.args[0] for call in observe.call_args_list], expected)
            long_run.assert_called_once_with(expected)

    def test_readers_cannot_gain_an_undeclared_difference_or_a_malformed_snapshot(self) -> None:
        with patch(f"{__name__}.IDS", ["000000"]):
            with self.assertRaisesRegex(AssertionError, "000000 invalid verdicts"):
                read_snapshot(json.dumps({"000000": "x1111111"}))
            with self.assertRaisesRegex(AssertionError, "000000 undeclared"):
                read_snapshot(json.dumps({"000000": "10101010"}))
            with self.assertRaisesRegex(AssertionError, "000000"):
                read_snapshot("{}")
            with (
                patch(f"{__name__}.sample", return_value={"000000"}),
                patch(f"{__name__}.SNAPSHOT") as snapshot,
                patch(f"{__name__}.verdict", return_value="11111100"),
                patch(f"{__name__}.summary"),
                patch(f"{__name__}.check_long_messages"),
            ):
                snapshot.read_text.return_value = json.dumps({"000000": "00000000"})
                with self.assertRaisesRegex(AssertionError, "000000"):
                    check_corpus()

    def test_readers_are_protected_in_every_long_text_window(self) -> None:
        _, _, parts = spelling("b00000")
        for name in ("page", "clip", "row", "model", "direction", "output"):
            answers = dict.fromkeys(SURFACES[:6], records.SECRET_MARKER)
            answers[name] = "Opening. " + records.SECRET_MARKER + parts[1][:5] + " Closing."
            with (
                patch(f"{__name__}.render_text", return_value=answers),
                self.assertRaisesRegex(AssertionError, name),
            ):
                check_long_messages(["b00000"])

    def test_a_reader_never_sees_a_five_letter_stem_beside_a_marker(self) -> None:
        snapshot = read_snapshot(SNAPSHOT.read_text(encoding="utf-8"))
        case = next(c for c in sorted(sample()) if snapshot[c] == "11111111")
        raw, plant, parts = spelling(case)
        shown = render(raw, plant)
        shown["page"] += parts[1][:5]
        with (
            patch(f"{__name__}.render", return_value=shown),
            patch(f"{__name__}.sample", return_value={case}),
            patch(f"{__name__}.summary"),
        ):
            self.assertTrue(verdict(case)[0] == "0")
            with self.assertRaisesRegex(AssertionError, f"{case} newly visible on page"):
                check_corpus()

    def test_readers_keep_every_protection_in_the_sample(self) -> None:
        with patch(f"{__name__}.summary") as report:
            check_corpus()
        self.assertEqual(9, report.call_count)
        self.assertIn("cases 512,", report.call_args_list[0].args[0])

    def test_readers_get_every_spelling_axis_on_each_run(self) -> None:
        self.assertEqual(20736, len(set(IDS)))
        self.assertTrue(sample() == set(random.Random(1869).sample(IDS, 512)))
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
    return records.SECRET_MARKER in shown and not any(
        part[i : i + 5] in shown for part in parts for i in range(len(part) - 4)
    )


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
        # Put a plant inside both the direction prefix and the output tail.
        raw = (
            "Opening. <b> "
            + lines[0]
            + "\n"
            + "ordinary words " * 1100
            + "\n"
            + "\n".join(lines)
            + "\nEnd of the examples. Closing."
        )
        answers = render_text(raw, len(raw) * 2)
        for name in SURFACES[:6]:
            shown = answers[name]
            if not hidden(shown, ("Orchid", "River", "Birch")):
                raise AssertionError(
                    f"Newly visible long message value on {name} in batch {offset}"
                )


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
