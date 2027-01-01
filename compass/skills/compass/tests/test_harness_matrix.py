"""The harness matrix in COMPATIBILITY.md says what the runtime does, one row per harness.

Each test derives the expected answer from the registry, the event adapters or the route
resolver, so a cell that disagrees with the code fails here instead of misleading a reader.
"""

from __future__ import annotations

import importlib
import inspect
import json
import os
import pkgutil
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))
import event_hook
import statusline_hook
from compass_runtime import (
    cli,
    harness_registry,
    reading_route,
    terminal_sessions,
    transcript_lookup,
)
from compass_runtime import collectors as collector_package

from .fixtures import _iso, _jsonl, build_codex, build_copilot, build_pi
from .support import SERVER_PATH, HarnessContractTestCase

ROOT = SERVER_PATH.parents[3]
NAMES = {
    "claude": "Claude Code",
    "codex": "Codex",
    "pi": "Pi",
    "omp": "OMP",
    "gemini": "Gemini CLI",
    "antigravity": "Antigravity / AGY",
    "copilot": "Copilot",
    "opencode": "OpenCode",
    "cursor": "Cursor",
    "goose": "Goose",
    "droid": "Droid",
    "kilo": "Kilo Code",
    "kimi": "Kimi Code",
    "qwen": "Qwen Code",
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
# One collector module per harness, found by name rather than listed: a harness whose collector
# starts or stops publishing `turn_end_at` then moves the answer without anyone editing this file.
COLLECTORS = {
    module.name: importlib.import_module(f"compass_runtime.collectors.{module.name}")
    for module in pkgutil.iter_modules(collector_package.__path__)
}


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
        keys = [spec.key for spec in harness_registry.default_harnesses()]
        self.assertEqual([NAMES[key] for key in keys], list(matrix()))

    def test_a_reader_is_told_a_harness_reports_waits_exactly_when_the_registry_says_it_does(
        self,
    ) -> None:
        rows = matrix()
        for spec in harness_registry.default_harnesses():
            cell = rows[NAMES[spec.key]]["Waits reported"]
            with self.subTest(harness=spec.key):
                self.assertEqual(spec.reports_needs_input, cell.startswith("Yes"), cell)
                if spec.reports_needs_input_when:
                    self.assertTrue(cell.startswith("Yes"), cell)

    def test_a_reader_is_promised_a_desktop_notification_only_where_a_wait_can_be_reported(
        self,
    ) -> None:
        rows = matrix()
        for spec in harness_registry.default_harnesses():
            cell = rows[NAMES[spec.key]]["Desktop notification"]
            with self.subTest(harness=spec.key):
                self.assertEqual(spec.reports_needs_input, not cell.startswith("None"), cell)

    def test_a_reader_is_told_a_turn_stop_is_observed_exactly_where_the_board_can_publish_one(
        self,
    ) -> None:
        # The board calls an idle session Quiet only on a turn stop it was given: an adapter's
        # `turn_stopped` event (`finished_at`) or a `turn_end_at` a collector writes from the
        # session's own record. A store's end-of-turn record that no collector publishes does not
        # count, because the row still reads "State not published" (`ProducedTurnStopTest`).
        hooks = {
            harness
            for harness, mapping in event_hook.EVENTS_BY_HARNESS.items()
            if "turn_stopped" in mapping.values()
        }
        status_line = (
            {"antigravity"} if "turn_stopped" in statusline_hook.AGENT_STATES.values() else set()
        )
        published = {
            key
            for key in NAMES
            if '"turn_end_at": ' in inspect.getsource(COLLECTORS[key])
            and terminal_sessions.observed_quiet(
                {"state": "idle", "harness": key, "turn_end_at": 1.0}
            )
        }
        observed = hooks | status_line | published
        self.assertEqual({"claude", "codex", "gemini", "antigravity", "kimi", "qwen"}, observed)
        rows = matrix()
        for key, name in NAMES.items():
            with self.subTest(harness=key):
                self.assertEqual(
                    key in observed, rows[name]["Turn stop observed"].startswith("Yes")
                )

    def test_a_reader_is_told_a_harness_has_a_progress_check_reader_exactly_where_one_exists(
        self,
    ) -> None:
        readable = {*transcript_lookup.TRANSCRIPT_HARNESSES, *transcript_lookup.DIRECTION_HARNESSES}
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
        for key in ("pi", "omp", "antigravity"):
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

    def test_a_reader_is_told_antigravity_is_read_by_its_typed_directions_only(self) -> None:
        rows = matrix()
        for key in transcript_lookup.DIRECTION_HARNESSES:
            with self.subTest(harness=key):
                self.assertTrue(
                    rows[NAMES[key]]["Progress-check reader"].startswith(
                        "Reads your typed directions only, never its work"
                    )
                )
        for key in transcript_lookup.TRANSCRIPT_HARNESSES:
            with self.subTest(harness=key):
                self.assertNotIn("typed directions", rows[NAMES[key]]["Progress-check reader"])

    def test_a_reader_is_told_a_failed_launch_does_not_try_the_other_cli(self) -> None:
        # The route is decided once, before anything is spent: its docstring says so, and the
        # route names one provider, with the other CLI serving only when the first cannot.
        self.assertIn(
            "never a second provider after a launch failed",
            " ".join(inspect.getsource(reading_route).split()),
        )
        both = lambda name: f"/usr/bin/{name}"  # noqa: E731
        only_codex = lambda name: f"/usr/bin/{name}" if name == "codex" else None  # noqa: E731
        first = reading_route.resolve("claude", binary_resolver=both, environ={})
        fallback = reading_route.resolve("claude", binary_resolver=only_codex, environ={})
        self.assertEqual(("claude", False), (first["provider"], first["fallback"]))
        self.assertEqual(("codex", True), (fallback["provider"], fallback["fallback"]))
        text = " ".join(read("COMPATIBILITY.md").split())
        self.assertIn("a launch that fails does not try the other CLI", text)

    def test_a_reader_is_told_claude_code_gives_way_to_codex_when_it_is_missing_or_not_qualified(
        self,
    ) -> None:
        cell = matrix()["Claude Code"]["Progress-check reader"]
        self.assertTrue(
            cell.startswith("Claude Code; Codex when Claude Code is missing or not qualified")
        )
        # An unqualified CLI (a relative path) routes exactly as a missing one does.
        relative = lambda name: name if name == "claude" else f"/usr/bin/{name}"  # noqa: E731
        route = reading_route.resolve("claude", binary_resolver=relative, environ={})
        self.assertEqual(("codex", True), (route["provider"], route["fallback"]))

    def test_a_reader_is_told_the_claude_session_end_hook_ships_and_a_second_one_goes_by_hand(
        self,
    ) -> None:
        self.assertIn("SessionEnd", json.loads(read("compass/hooks/hooks.json"))["hooks"])
        cell = matrix()["Claude Code"]["Hooks"]
        self.assertIn("`SessionEnd` among them", cell)
        self.assertIn("By hand, to `/api/notify`", cell)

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
        for key in ("pi", "omp", "copilot", "opencode", "cursor", "goose", "kilo", "kimi", "qwen"):
            with self.subTest(harness=key):
                self.assertNotRegex(rows[NAMES[key]]["Hooks"], r"events")

    def test_a_reader_can_follow_every_setup_link_in_the_matrix(self) -> None:
        for name, row in matrix().items():
            for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", row["Set it up"]):
                with self.subTest(harness=name, target=target):
                    self.assertTrue((ROOT / target).is_file(), target)


def _ended_copilot(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    """A Copilot session whose own store says the turn finished: `session.task_complete`."""
    patch = build_copilot(root, when - 60, sid, title)
    path = root / "session-state" / sid / "events.jsonl"
    stop = {"type": "session.task_complete", "timestamp": _iso(when), "data": {}}
    _jsonl(path, [*_lines(path), stop], when)
    return patch


def _ended_pi(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    """A Pi session whose last assistant record carries `stopReason: "stop"`."""
    patch = build_pi(root, when - 60, sid, title)
    path = next(root.rglob("*.jsonl"))
    reply = {
        "type": "message",
        "id": "reply001",
        "parentId": "user0001",
        "timestamp": _iso(when),
        "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": "Done."}],
            "stopReason": "stop",
            "timestamp": int(when * 1000),
        },
    }
    _jsonl(path, [*_lines(path), reply], when)
    return patch


def _ended_opencode(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    """An OpenCode v2 store: the session went idle after it was busy, with an `idle` message."""
    millis = int(when * 1000)
    root.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(root / "opencode.db"))
    con.execute(
        "CREATE TABLE session_v2 (id TEXT, parent_id TEXT, directory TEXT, title TEXT,"
        " time_updated INTEGER, time_archived INTEGER, model TEXT, time_busy INTEGER,"
        " time_idle INTEGER)"
    )
    con.execute(
        "INSERT INTO session_v2 VALUES (?, NULL, '/w/proj', ?, ?, NULL, NULL, ?, ?)",
        (sid, title, millis, millis - 60_000, millis),
    )
    con.execute(
        "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT,"
        " seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)"
    )
    for seq, (kind, created, data) in enumerate(
        (("user", millis - 60_000, {"text": title}), ("idle", millis, {}))
    ):
        con.execute(
            "INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
            (f"m{seq}", sid, kind, seq, created, created, json.dumps(data)),
        )
    con.commit()
    con.close()
    os.utime(root / "opencode.db", (when, when))
    return {"OPENCODE_DATA": str(root)}


def _ended_codex(root: Path, when: float, sid: str, title: str) -> dict[str, str]:
    """The control: a Codex rollout ending in `task_complete`, whose row the board reads as Quiet."""
    patch = build_codex(root, when - 60, sid, title)
    path = next(root.rglob("rollout-*.jsonl"))
    stop = {
        "type": "event_msg",
        "timestamp": _iso(when),
        "payload": {"type": "task_complete", "turn_id": "t1"},
    }
    _jsonl(path, [*_lines(path), stop], when)
    return patch


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class ProducedTurnStopTest(HarnessContractTestCase):
    """What the board publishes for a session whose own record says its turn ended.

    The matrix's "Turn stop observed" column is about the board, not about a record the runtime
    happens to parse: Copilot's `session.task_complete` ends the turn timer, and a session shows
    Quiet only when a stop is published (`terminal_sessions.observed_quiet`).
    """

    def _row(self, build: Any, key: str) -> dict[str, Any]:
        # Far enough back that the row is idle, so any stop would show as Quiet.
        data = self.collect(build, when=self.NOW - 600)
        (row,) = self.sessions_for(data, key)
        return row

    def test_a_recorded_turn_end_in_codex_reads_quiet(self) -> None:
        row = self._row(_ended_codex, "codex")
        self.assertEqual("Quiet", terminal_sessions.row_state(row, question=False))

    def test_a_recorded_turn_end_in_a_store_the_board_does_not_read_a_stop_from_reads_not_published(
        self,
    ) -> None:
        for key, build in (
            ("copilot", _ended_copilot),
            ("opencode", _ended_opencode),
            ("pi", _ended_pi),
        ):
            with self.subTest(harness=key):
                row = self._row(build, key)
                self.assertEqual("idle", row["state"])
                self.assertIsNone(row["finished_at"])
                self.assertIsNone(row["turn_end_at"])
                self.assertEqual(
                    "State not published", terminal_sessions.row_state(row, question=False)
                )

    def test_a_reader_is_told_no_stop_for_each_of_those_stores(self) -> None:
        rows = matrix()
        for key in ("copilot", "opencode", "pi"):
            with self.subTest(harness=key):
                self.assertTrue(rows[NAMES[key]]["Turn stop observed"].startswith("No"))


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


class EverySupportedToolIsNamedTest(unittest.TestCase):
    """What a person reads before installing names each tool in the registry, and no other."""

    MANIFESTS = (
        "compass/.claude-plugin/plugin.json",
        "compass/.codex-plugin/plugin.json",
        "compass/plugin.json",
        "compass-gemini/gemini-extension.json",
        "compass-droid/.factory-plugin/plugin.json",
    )

    def assert_names_every_tool(self, text: str) -> None:
        names = [
            name.removeprefix("and ").strip()
            for name in re.sub(r"\s*\([^)]*\)", "", text).split(",")
        ]
        labels = [spec.label for spec in harness_registry.default_harnesses()]
        # Whole words: a label may be the short form of a name ("Copilot" in "GitHub Copilot
        # CLI"), and a bare substring would let "Pi" pass on some other word.
        named = {
            label: [name for name in names if re.search(rf"\b{re.escape(label)}\b", name)]
            for label in labels
        }
        self.assertEqual({}, {label: found for label, found in named.items() if len(found) != 1})
        self.assertEqual(len(labels), len(names), names)

    def listed(self, text: str, before: str, after: str) -> str:
        text = " ".join(text.split())  # argparse wraps --help to the terminal's width
        self.assertIn(before, text)
        listed, end, _ = text.partition(before)[2].partition(after)
        self.assertTrue(end, f"no {after!r} after the list")
        return listed

    def test_every_manifest_description_names_them(self) -> None:
        for relative in self.MANIFESTS:
            with self.subTest(manifest=relative):
                description = json.loads(read(relative))["description"]
                self.assert_names_every_tool(
                    self.listed(description, "A local dashboard for ", ".")
                )

    def test_the_long_description_codex_shows_names_them(self) -> None:
        interface = json.loads(read("compass/.codex-plugin/plugin.json"))["interface"]
        self.assert_names_every_tool(
            self.listed(interface["longDescription"], "token output rate across ", ".")
        )

    def test_the_help_text_names_them(self) -> None:
        self.assert_names_every_tool(
            self.listed(cli.build_parser().format_help(), "data is discovered): ", ". Serves")
        )


if __name__ == "__main__":
    unittest.main()
