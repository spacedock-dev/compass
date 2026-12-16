"""One table says what each model call sends, and MANUAL.md keeps short rows that link the rest."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))
import validate_plugins

from .support import SERVER_PATH, runtime

ROOT = SERVER_PATH.parents[3]
REFERENCE = "compass/skills/compass/reference/intent-and-drift.md"
OPTIONS = "compass/skills/compass/reference/options.md"
ANCHOR = "what-each-model-call-sends"
CALLS = (
    "Check progress",
    "Long analysis",
    "Unasked checks",
    "Find goal",
    "Goal summary",
    "Session summary",
    "Live monitor",
)
COLUMNS = ("Call and what starts it", "What it sends", "Where it goes", "Limit", "Off switch")


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def table_rows() -> list[list[str]]:
    body = read(REFERENCE).split("\n## What each model call sends\n", 1)[1].split("\n## ", 1)[0]
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        for line in body.splitlines()
        if line.startswith("|")
    ]
    return rows[2:]


class ModelCallTableTest(unittest.TestCase):
    def test_the_table_has_the_five_columns_and_one_row_per_call(self) -> None:
        header = next(
            line
            for line in read(REFERENCE).splitlines()
            if line.startswith("| Call and what starts it")
        )
        self.assertEqual(COLUMNS, tuple(cell.strip() for cell in header.strip("|").split("|")))
        rows = table_rows()
        self.assertEqual(len(CALLS), len(rows))
        for call, row in zip(CALLS, rows, strict=True):
            with self.subTest(call=call):
                self.assertEqual(len(COLUMNS), len(row))
                self.assertTrue(row[0].startswith(f"**{call}**"))
                self.assertTrue(all(cell for cell in row))

    def test_every_row_can_be_stopped_the_way_the_page_says(self) -> None:
        for call, row in zip(CALLS, table_rows(), strict=True):
            with self.subTest(call=call):
                off = row[4]
                if call == "Unasked checks":
                    self.assertIn("Leave the flag off", off)
                self.assertIn("Pause all AI use", off)
                self.assertIn("`--no-observer-model`", off)

    def test_the_limits_are_the_ones_the_runtime_enforces(self) -> None:
        config = runtime()[0]
        limits = {row[0].split("**")[1]: row[3] for row in table_rows()}
        unasked = limits["Unasked checks"]
        self.assertIn(f"{config.unasked_session_cap} per session", unasked)
        self.assertIn(f"{config.unasked_daily_cap} per rolling 24 hours", unasked)
        self.assertIn(f"{int(config.unasked_session_floor_sec // 60)} minutes", unasked)
        monitor = limits["Live monitor"]
        self.assertIn(f"{config.live_monitor_prompt_cap_chars:,} characters", monitor)
        self.assertIn(f"{config.live_monitor_output_cap_bytes:,} bytes", monitor)
        self.assertIn(f"{int(config.live_monitor_timeout_sec)} seconds", monitor)
        self.assertIn(f"{config.live_monitor_session_tick_cap} checks per session", monitor)
        self.assertIn(f"{config.live_monitor_daily_cap} per rolling 24 hours", monitor)

    def test_a_pressed_check_is_not_said_to_leave_out_the_agents_words(self) -> None:
        pressed = table_rows()[0][1]
        self.assertIn("the agent's messages", pressed)
        unasked = table_rows()[2][1]
        self.assertIn("Never the agent's messages", unasked)

    def test_the_pages_that_name_model_calls_link_the_table(self) -> None:
        for relative, prefix in (
            ("docs/how-it-works.md", "../"),
            ("README.md", ""),
        ):
            with self.subTest(page=relative):
                self.assertIn(f"{prefix}{REFERENCE}#{ANCHOR}", read(relative))
        self.assertIn(ANCHOR, validate_plugins.heading_slugs(ROOT / REFERENCE))

    def test_how_it_works_no_longer_keeps_a_second_table_of_what_calls_a_model(self) -> None:
        text = read("docs/how-it-works.md")
        self.assertNotIn("| You press Find goal |", text)
        self.assertNotIn("| What happens | Which CLI |", text)


class ManualRowsTest(unittest.TestCase):
    def test_no_manual_cell_is_longer_than_its_ceiling(self) -> None:
        ceiling = validate_plugins.TABLE_CELL_CEILINGS_WORDS["MANUAL.md"]
        longest = 0
        for line in read("MANUAL.md").splitlines():
            if line.startswith("|"):
                cells = re.split(r"(?<!\\)\|", line)
                longest = max(longest, *(len(cell.split()) for cell in cells))
        self.assertLessEqual(longest, ceiling)
        self.assertLess(ceiling, 150)

    def test_every_in_full_link_lands_on_a_section_that_holds_the_whole_text(self) -> None:
        links = re.findall(rf"\({re.escape(OPTIONS)}#([^)]+-in-full)\)", read("MANUAL.md"))
        self.assertGreaterEqual(len(links), 15)
        slugs = validate_plugins.heading_slugs(ROOT / OPTIONS)
        for slug in links:
            with self.subTest(anchor=slug):
                self.assertIn(slug, slugs)
        sections = read(OPTIONS).split("\n## Terminal options in full\n", 1)[1]
        self.assertEqual(len(links), sections.count("\n### "))

    def test_the_moved_text_kept_its_consent_and_limit_sentences(self) -> None:
        full = read(OPTIONS).split("\n## Terminal options in full\n", 1)[1]
        for fact in (
            "up to 204 seconds",
            "`X25519MLKEM768`",
            "The deletions are irreversible.",
            "This does not authenticate anyone",
            "Every refusal the page can show",
            "Codex started inside a Claude Code session inherits that session's id",
            "A call that starts and fails counts toward both caps.",
            "typed consent and spend rule",
        ):
            with self.subTest(fact=fact):
                self.assertIn(fact, full)

    def test_a_shipped_reference_links_the_repository_by_blob_url_only(self) -> None:
        full = read(OPTIONS).split("\n## Terminal options in full\n", 1)[1]
        for target in re.findall(r"\]\(([^)\s]+)\)", full):
            with self.subTest(target=target):
                self.assertTrue(target.startswith(("https://", "#")), target)


if __name__ == "__main__":
    unittest.main()
