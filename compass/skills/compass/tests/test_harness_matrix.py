"""The harness matrix in COMPATIBILITY.md says what the runtime does, one row per harness.

Each test derives the expected answer from the registry, the event adapters or the route
resolver, so a cell that disagrees with the code fails here instead of misleading a reader.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))
import event_hook
import statusline_hook
from compass_runtime import aggregate, observer, reading_route

from .support import SERVER_PATH

ROOT = SERVER_PATH.parents[3]
NAMES = {
    "claude": "Claude Code",
    "codex": "Codex",
    "pi": "Pi",
    "gemini": "Gemini CLI",
    "antigravity": "Antigravity / AGY",
    "copilot": "Copilot",
    "opencode": "OpenCode",
    "cursor": "Cursor",
    "goose": "Goose",
    "droid": "Droid",
}
COLUMNS = (
    "Harness",
    "Waits reported",
    "Turn stop observed",
    "Hooks",
    "Progress-check reader",
    "Desktop notification",
    "Set it up",
)
MATRIX_LINK = "COMPATIBILITY.md#harness-matrix"
# Pi has no event adapter for a turn stop; its collector reads the `stopReason` Pi writes on every
# finished assistant message (`collectors/pi.py`, `_activity`).
STORE_TURN_STOP = frozenset({"pi"})


def matrix() -> dict[str, dict[str, str]]:
    text = (ROOT / "COMPATIBILITY.md").read_text(encoding="utf-8")
    section = text.split("\n## Harness matrix\n", 1)[1].split("\n## ", 1)[0]
    table = [line for line in section.splitlines() if line.startswith("|")]
    header = [cell.strip() for cell in table[0].strip("|").split("|")]
    assert tuple(header) == COLUMNS, header
    rows: dict[str, dict[str, str]] = {}
    for line in table[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        rows[cells[0]] = dict(zip(header, cells, strict=True))
    return rows


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


class HarnessMatrixTest(unittest.TestCase):
    def test_a_reader_finds_one_row_for_each_harness_the_board_supports(self) -> None:
        keys = [spec.key for spec in aggregate.default_harnesses()]
        self.assertEqual([NAMES[key] for key in keys], list(matrix()))

    def test_a_reader_is_told_a_harness_reports_waits_exactly_when_the_registry_says_it_does(
        self,
    ) -> None:
        rows = matrix()
        for spec in aggregate.default_harnesses():
            cell = rows[NAMES[spec.key]]["Waits reported"]
            with self.subTest(harness=spec.key):
                self.assertEqual(spec.reports_needs_input, cell.startswith("Yes"), cell)
                if spec.reports_needs_input_when:
                    self.assertTrue(cell.startswith("Yes"), cell)

    def test_a_reader_is_promised_a_desktop_notification_only_where_a_wait_can_be_reported(
        self,
    ) -> None:
        rows = matrix()
        for spec in aggregate.default_harnesses():
            cell = rows[NAMES[spec.key]]["Desktop notification"]
            with self.subTest(harness=spec.key):
                self.assertEqual(spec.reports_needs_input, not cell.startswith("None"), cell)

    def test_a_reader_is_told_a_turn_stop_is_observed_exactly_where_an_adapter_or_the_store_reports_one(
        self,
    ) -> None:
        hooks = {
            harness
            for harness, mapping in event_hook.EVENTS_BY_HARNESS.items()
            if "turn_stopped" in mapping.values()
        }
        status_line = (
            {"antigravity"} if "turn_stopped" in statusline_hook.AGENT_STATES.values() else set()
        )
        observed = hooks | status_line | STORE_TURN_STOP
        self.assertEqual({"claude", "codex", "gemini", "antigravity", "pi"}, observed)
        rows = matrix()
        for key, name in NAMES.items():
            with self.subTest(harness=key):
                self.assertEqual(
                    key in observed, rows[name]["Turn stop observed"].startswith("Yes")
                )

    def test_a_reader_is_told_a_harness_has_a_progress_check_reader_exactly_where_one_exists(
        self,
    ) -> None:
        readable = {*observer.TRANSCRIPT_HARNESSES, *observer.DIRECTION_HARNESSES}
        rows = matrix()
        for key, name in NAMES.items():
            cell = rows[name]["Progress-check reader"]
            with self.subTest(harness=key):
                self.assertEqual(key not in readable, cell.startswith("None"), cell)

    def test_a_reader_learns_which_cli_reads_each_harness_in_the_order_the_route_picks_it(
        self,
    ) -> None:
        rows = matrix()
        installed = lambda name: f"/usr/bin/{name}"  # noqa: E731 - both CLIs present
        for key in ("pi", "antigravity"):
            pressed = reading_route.resolve(key, binary_resolver=installed, environ={})
            unasked = reading_route.resolve(
                key, binary_resolver=installed, environ={}, unasked=True
            )
            self.assertEqual(("codex", "claude"), (pressed["provider"], unasked["provider"]))
            self.assertIn(
                "Codex, then Claude Code; unasked checks, the reverse",
                rows[NAMES[key]]["Progress-check reader"],
            )
        for key, own in (("claude", "Claude Code"), ("codex", "Codex")):
            route = reading_route.resolve(key, binary_resolver=installed, environ={})
            self.assertEqual(key, route["provider"])
            self.assertTrue(rows[NAMES[key]]["Progress-check reader"].startswith(own))

    def test_a_reader_is_told_which_hooks_ship_with_each_harness_and_how_many_events(self) -> None:
        rows = matrix()
        counts = {
            "claude": len(json.loads(read("compass/hooks/hooks.json"))["hooks"]),
            "codex": len(json.loads(read("compass/hooks/codex-hooks.json"))["hooks"]),
            "gemini": len(json.loads(read("compass-gemini/hooks/hooks.json"))["hooks"]),
            "antigravity": len(json.loads(read("compass/hooks.json"))["compass"]),
            "droid": len(json.loads(read("compass-droid/hooks/hooks.json"))["hooks"]),
        }
        words = {2: "two", 5: "five", 8: "eight", 10: "ten"}
        for key, count in counts.items():
            with self.subTest(harness=key):
                self.assertIn(f"{words[count]} events", rows[NAMES[key]]["Hooks"])
        for key in ("pi", "copilot", "opencode", "cursor", "goose"):
            with self.subTest(harness=key):
                self.assertNotRegex(rows[NAMES[key]]["Hooks"], r"events")

    def test_a_reader_can_follow_every_setup_link_in_the_matrix(self) -> None:
        for name, row in matrix().items():
            for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", row["Set it up"]):
                with self.subTest(harness=name, target=target):
                    self.assertTrue((ROOT / target).is_file(), target)


class PagesLinkTheMatrixTest(unittest.TestCase):
    def test_every_page_that_names_which_harness_reports_or_reads_links_the_matrix(self) -> None:
        for relative in (
            "compass/skills/compass/reference/dashboard.md",
            "compass/skills/compass/reference/notifications.md",
            "compass/skills/compass/reference/intent-and-drift.md",
            "HOW_TO_USE_TERMINAL.md",
            "docs/how-it-works.md",
            "docs/how-to/12-check-progress.md",
        ):
            with self.subTest(page=relative):
                self.assertIn(MATRIX_LINK, read(relative))

    def test_no_page_says_every_other_harness_is_read_by_codex(self) -> None:
        stale = re.compile(
            r"every other (?:session|harness) is\s+read by Codex"
            r"|Codex first for other harnesses"
            r"|reaches Claude Code and Codex alone",
            re.IGNORECASE,
        )
        for relative in (
            "COMPATIBILITY.md",
            "docs/how-it-works.md",
            "docs/how-to/12-check-progress.md",
            "compass/skills/compass/reference/intent-and-drift.md",
        ):
            with self.subTest(page=relative):
                self.assertIsNone(stale.search(read(relative)))


if __name__ == "__main__":
    unittest.main()
