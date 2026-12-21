"""Measure fresh markers on physical lines, once in Validate outside the coverage matrix.

Run python3 -m compass.skills.compass.tests.test_redaction_prose to check all three collections.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from compass_runtime.records import SECRET_MARKER

from .redaction_surfaces import ROOT, SURFACES, predecessor, render, summary

CEILINGS = Path(__file__).with_name("fixtures") / "redaction-ceilings.json"
COLLECTIONS = {
    "steering": ("tests/raw_sessions/*/steering-excerpts.txt", 11, 22871),
    "sample": ("sample-session/milestone-session.jsonl", 1, 1015),
    "guides": ("docs/how-to/*.md", 31, 1),
}


class ProseTest(unittest.TestCase):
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
        limits = read_limits(CEILINGS.read_text(encoding="utf-8"))
        if COMPARE and (data := predecessor(CEILINGS)) is not None:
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
