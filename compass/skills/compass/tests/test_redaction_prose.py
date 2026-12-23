"""Measure fresh markers on physical lines, once in Validate outside the coverage matrix.

Run python3 -m compass.skills.compass.tests.test_redaction_prose to check all three collections.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compass_runtime.redaction.patterns import SECRET_MARKER

from .redaction_surfaces import ROOT, SURFACES, predecessor, render, summary

CEILINGS = Path(__file__).with_name("fixtures") / "redaction-ceilings.json"
COLLECTIONS = {
    "steering": ("tests/raw_sessions/*/steering-excerpts.txt", 11, 22871),
    "sample": ("sample-session/milestone-session.jsonl", 1, 1015),
    "guides": ("docs/how-to/*.md", 31, 1),
}


class ProseTest(unittest.TestCase):
    def test_readers_keep_the_prose_budget_against_both_history_and_measured_lines(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "line").write_text("Ordinary words.", encoding="utf-8")
            fixture = root / "limits"
            row = dict.fromkeys(SURFACES, 0)
            old = json.dumps({"sample": row})
            with (
                patch(f"{__name__}.ROOT", root),
                patch(f"{__name__}.CEILINGS", fixture),
                patch(f"{__name__}.COLLECTIONS", {"sample": ("line", 1, 1)}),
                patch(f"{__name__}.predecessor", return_value=old),
                patch(f"{__name__}.summary"),
                patch.object(subprocess, "check_output", return_value="line\0"),
                patch(f"{__name__}.render", return_value=dict.fromkeys(SURFACES, "")) as show,
            ):
                fixture.write_text(json.dumps({"sample": {**row, "page": 1}}), encoding="utf-8")
                with self.assertRaisesRegex(AssertionError, "sample page"):
                    self.check_prose(compare_base=True)
                fixture.write_text(old, encoding="utf-8")
                show.return_value["output"] = SECRET_MARKER
                with self.assertRaisesRegex(AssertionError, "sample output"):
                    self.check_prose(compare_base=True)
                show.return_value["output"] = ""
                self.check_prose(compare_base=True)
                (root / "line").write_text("", encoding="utf-8")
                with self.assertRaises(AssertionError):
                    self.check_prose(compare_base=True)
                (root / "line").write_text("Ordinary words.", encoding="utf-8")
                with (
                    patch(f"{__name__}.COLLECTIONS", {"sample": ("line", 2, 1)}),
                    self.assertRaises(AssertionError),
                ):
                    self.check_prose(compare_base=True)
                for invalid in ({}, {"sample": {**row, "page": -1}}):
                    with self.assertRaises(AssertionError):
                        read_limits(json.dumps(invalid))

    def test_readers_lose_only_lines_with_an_additional_marker(self) -> None:
        self.assertFalse(masked(SECRET_MARKER, SECRET_MARKER))
        self.assertTrue(masked(SECRET_MARKER, SECRET_MARKER * 2))

    def test_readers_cannot_lose_another_line_by_editing_a_ceiling(self) -> None:
        limits = read_limits(CEILINGS.read_text(encoding="utf-8"))
        for group in COLLECTIONS:
            for name in SURFACES:
                raised = dict(limits[group])
                raised[name] += 1
                with self.assertRaisesRegex(AssertionError, f"{group} {name}"):
                    check(group, raised, limits[group])

    @unittest.skipUnless(__name__ == "__main__", "Once in Validate")
    def test_readers_keep_at_least_as_many_lines_of_each_collection_on_every_surface(self) -> None:
        self.check_prose(compare_base=COMPARE)

    def check_prose(self, *, compare_base: bool) -> None:
        limits = read_limits(CEILINGS.read_text(encoding="utf-8"))
        if compare_base and (data := predecessor(CEILINGS)) is not None:
            base = read_limits(data)
            for group in COLLECTIONS:
                check(group, limits[group], base[group])
        for group, (pattern, files, lines) in COLLECTIONS.items():
            tracked = subprocess.check_output(
                ["git", "ls-files", "-z", "--", pattern],  # noqa: S607
                cwd=ROOT,
                text=True,
            )
            paths = [ROOT / name for name in tracked.split("\0") if name]
            self.assertGreaterEqual(len(paths), files)
            counts = dict.fromkeys(SURFACES, 0)
            total = 0
            for path in paths:
                for line in path.read_text(encoding="utf-8").splitlines():
                    total += 1
                    answers = render(line, line)
                    for name in SURFACES:
                        counts[name] += masked(line, answers[name])
            summary(f"{group} files {len(paths)}, lines {total}, masked {counts}")
            self.assertGreaterEqual(total, lines)
            check(group, counts, limits[group])


def masked(line: str, shown: str) -> bool:
    return shown.count(SECRET_MARKER) > line.count(SECRET_MARKER)


def read_limits(data: str) -> dict[str, dict[str, int]]:
    limits: dict[str, dict[str, int]] = json.loads(data)
    if limits.keys() != COLLECTIONS.keys():
        raise AssertionError("Missing prose collection")
    for group, row in limits.items():
        if row.keys() != set(SURFACES) or any(type(n) is not int or n < 0 for n in row.values()):
            raise AssertionError(f"{group} invalid ceilings")
    return limits


def check(group: str, counts: dict[str, int], limits: dict[str, int]) -> None:
    for name in SURFACES:
        if counts[name] > limits[name]:
            raise AssertionError(f"{group} {name} {counts[name]} exceeds {limits[name]}")


if __name__ == "__main__":
    COMPARE = "--compare-base" in sys.argv
    if COMPARE:
        sys.argv.remove("--compare-base")
    unittest.main()
