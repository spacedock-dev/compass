"""Guide 26 is where a reader with a symptom starts, and each symptom is one hop from its answer."""

from __future__ import annotations

import re
import unittest

from compass_runtime import cli, harness_registry

from .support import SERVER_PATH

ROOT = SERVER_PATH.parents[3]
GUIDE = "docs/how-to/26-troubleshooting.md"
SYMPTOMS = (
    "The board will not start",
    "A harness is missing",
    "No notifications",
    "A check will not run",
    "A session cannot reach the board, or a question never appears",
    "A port is stuck",
    "Several installed copies",
)
LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "pi": "Pi",
    "omp": "OMP",
    "opencode": "OpenCode",
    "cursor": "Cursor",
    "copilot": "Copilot",
    "kilo": "Kilo Code",
    "kimi": "Kimi Code",
    "qwen": "Qwen Code",
}
GUIDE_URL = "https://github.com/spacedock-dev/compass/blob/main/docs/how-to/26-troubleshooting.md"


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def section(heading: str) -> str:
    return read(GUIDE).split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


class TroubleshootingGuideTest(unittest.TestCase):
    def test_a_reader_finds_a_section_for_each_symptom(self) -> None:
        headings = re.findall(r"(?m)^## (.+)$", read(GUIDE))
        self.assertEqual(["Before you start", *SYMPTOMS], headings)

    def test_a_reader_finds_a_notification_row_for_every_harness_that_can_report_a_wait(
        self,
    ) -> None:
        rows = {
            line.strip("|").split("|")[0].strip()
            for line in section("No notifications").splitlines()
            if line.startswith("|")
        }
        reporting = {
            spec.key for spec in harness_registry.default_harnesses() if spec.reports_needs_input
        }
        self.assertEqual(set(LABELS), reporting, "A harness now reports waits: add its row")
        for key in reporting:
            with self.subTest(harness=key):
                self.assertIn(LABELS[key], rows)

    def test_a_reader_is_told_which_harnesses_report_no_wait_and_so_raise_no_alert(self) -> None:
        silent = [
            spec.label
            for spec in harness_registry.default_harnesses()
            if not spec.reports_needs_input
        ]
        intro = section("No notifications").split("\n|", 1)[0]
        for label in silent:
            with self.subTest(harness=label):
                self.assertIn(label, intro.replace("Gemini CLI", "Gemini"))

    def test_the_cursor_and_opencode_gaps_are_named_where_a_reader_looks_for_them(self) -> None:
        notifications = section("No notifications")
        self.assertRegex(notifications, r"(?m)^\| Cursor \|.*activity window")
        self.assertRegex(notifications, r"(?m)^\| OpenCode \|.*parent sessions")

    def test_the_copy_finder_lives_here_once_and_guide_one_points_to_it(self) -> None:
        self.assertEqual(1, read(GUIDE).count("unset SKILL"))
        self.assertIn('<a id="find-the-copy-your-commands-will-run"></a>', read(GUIDE))
        one = read("docs/how-to/01-find-launcher.md")
        self.assertTrue(one.startswith("# Find the copy your commands will run\n"))
        self.assertIn("(26-troubleshooting.md#several-installed-copies)", one)
        self.assertNotIn("unset SKILL", one)
        self.assertLess(len(one), 600, "Guide 1 keeps one pointer line, not a second copy")

    def test_guide_one_keeps_its_install_table_pointer_under_its_old_anchor(self) -> None:
        one = read("docs/how-to/01-find-launcher.md")
        self.assertIn("\n## Before you start\n", one)
        self.assertIn("](../../README.md#install)", one)

    def test_a_session_idle_past_the_window_is_given_as_a_reason_it_is_absent(self) -> None:
        # `--window-hours` hides a session with no activity inside the window, 24 hours by
        # default; the board's "Earlier in the last 24 hours" group is inside it, not past it.
        default = cli.build_parser().parse_args([]).window_hours
        row = next(line for line in read(GUIDE).splitlines() if "a session is absent" in line)
        self.assertIn(f"{default:g} hours by default", row)
        self.assertIn("`--window-hours`", row)
        self.assertIn("marked handled", row)

    def test_a_reader_of_the_option_reference_and_the_index_is_sent_to_the_guide(self) -> None:
        self.assertIn(f"]({GUIDE_URL})", read("compass/skills/compass/reference/options.md"))
        self.assertIn("(26-troubleshooting.md#no-notifications)", read("docs/how-to/README.md"))

    def test_every_link_in_the_guide_lands_on_a_file_that_exists(self) -> None:
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", read(GUIDE)):
            with self.subTest(target=target):
                self.assertTrue((ROOT / "docs/how-to" / target).resolve().exists(), target)


if __name__ == "__main__":
    unittest.main()
