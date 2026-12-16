"""The top of SECURITY.md is navigation: a summary, how to report, and a list of every section."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))
import validate_plugins

from .support import SERVER_PATH

ROOT = SERVER_PATH.parents[3]
TABLE = "compass/skills/compass/reference/intent-and-drift.md#what-each-model-call-sends"
TOUR = "docs/how-it-works.md#what-can-leave-your-machine"


def read() -> str:
    return (ROOT / "SECURITY.md").read_text(encoding="utf-8")


def top() -> str:
    return read().split("\n## ", 1)[0]


def before_contents() -> str:
    return top().split("**Contents**", 1)[0]


def headings() -> list[str]:
    return [line[3:] for line in read().splitlines() if line.startswith("## ")]


class SecurityTopTest(unittest.TestCase):
    def test_the_summary_links_the_model_call_table_and_the_tour(self) -> None:
        self.assertIn(f"({TABLE})", top())
        self.assertIn(f"({TOUR})", top())
        for switch in ("--no-observer-model", "--no-ci-read", "--no-plan-trackers", "--no-reach"):
            with self.subTest(switch=switch):
                self.assertIn(f"`{switch}`", top())

    def test_the_summary_says_what_the_release_lookup_sends(self) -> None:
        # The request carries a User-Agent, not only a version string
        # (`SECURITY.md#daily-update-checks`), so the summary names every part of it.
        clause = re.search(r"release lookup \((.*?)\)\.", before_contents(), re.DOTALL)
        assert clause is not None
        words = " ".join(clause.group(1).split())
        self.assertIn("User-Agent", words)
        for part in ("Compass version", "OS", "architecture"):
            with self.subTest(part=part):
                self.assertIn(part, words)

    def test_how_to_report_comes_before_the_first_section_and_resolves(self) -> None:
        self.assertIn("(#reporting-a-vulnerability)", before_contents())
        self.assertIn(
            "reporting-a-vulnerability", validate_plugins.heading_slugs(ROOT / "SECURITY.md")
        )
        self.assertIn("Please do not open a public issue", before_contents())

    def test_the_contents_list_names_every_section_in_order(self) -> None:
        listed = re.findall(r"^- \[(.+?)\]\(#([^)]+)\)$", top(), re.MULTILINE)
        expected = [(title, validate_plugins.slugify_heading(title)) for title in headings()]
        self.assertEqual(expected, listed)
        self.assertGreaterEqual(len(listed), 31)

    def test_the_policy_sections_still_start_where_they_did(self) -> None:
        self.assertEqual("Scope", headings()[0])
        self.assertTrue(read().startswith("# Security policy\n\n"))
        self.assertEqual(1, read().count("\n## Reporting a vulnerability\n"))


if __name__ == "__main__":
    unittest.main()
