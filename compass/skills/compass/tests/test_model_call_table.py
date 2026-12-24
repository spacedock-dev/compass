"""One table says what each model call sends, and MANUAL.md keeps short rows that link the rest."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))
import validate_plugins
from compass_runtime import (
    config as runtime_config,
)
from compass_runtime import (
    goal_find,
    model_runners,
    project_context,
    reading_long_plan,
    reading_policy,
    reading_records,
    reading_route,
    settings,
)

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
        # Every figure below is read from the runtime, never from SECURITY.md or this table, so a
        # limit that changes in code fails here until the table says the new number.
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
        self.assertIn(f"per {int(config.live_monitor_window_sec // 60)} minutes", monitor)
        self.assertIn(f"{config.live_monitor_daily_cap} per rolling 24 hours", monitor)
        self.assertIn(f"apart from the {reading_policy.DAILY_CAP}", monitor)

    def test_the_check_progress_and_long_analysis_limits_are_the_runtimes(self) -> None:
        rows = {row[0].split("**")[1]: row for row in table_rows()}
        sends, limit = rows["Check progress"][1], rows["Check progress"][3]
        self.assertIn(f"{reading_policy.DAILY_CAP} attempts per rolling 24 hours", limit)
        self.assertIn(f"{model_runners.OBSERVER_READING_TIMEOUT_SEC} seconds", limit)
        self.assertIn(f"up to {reading_route._WORDS_CAP:,} characters", sends)
        self.assertIn(f"up to {reading_route._FINAL_REPLY_CHARS:,}", sends)
        self.assertIn(f"last {reading_route.TOOL_OUTPUT_TAIL_CHARS} characters", sends)
        long_sends, long_limit = rows["Long analysis"][1], rows["Long analysis"][3]
        passes = reading_long_plan.MAX_EVIDENCE_PASSES
        self.assertIn(f"up to {passes} windows", long_sends)
        self.assertIn(f"{passes + 1} calls at most", long_limit)
        prompt = next(item for item in settings.LIMITS if item.key == "analyze_prompt_bytes")
        self.assertIn(f"{prompt.default // 1024} KiB by default", long_limit)
        self.assertIn(f"({prompt.maximum // 1024**2} MiB at most)", long_limit)
        self.assertIn(
            f"{reading_long_plan.AGGREGATE_INPUT_BYTES // 1024**2} MiB in all", long_limit
        )
        self.assertIn(f"each reply {reading_records.REPLY_CAP_BYTES:,} bytes", long_limit)
        self.assertIn(f"Drawn from the same {reading_policy.DAILY_CAP} attempts", long_limit)

    def test_the_ci_read_names_each_cli_the_press_notice_names(self) -> None:
        # The press notice says which CLIs read CI (`reading_route.CI_READ_PART`); a GitLab user
        # must not read the table as saying only GitHub is asked.
        sends = table_rows()[0][1]
        names = re.findall(r"\b(glab|gh)\b", reading_route.CI_READ_PART)
        self.assertEqual({"gh", "glab"}, set(names))
        for name in names:
            with self.subTest(cli=name):
                self.assertIn(f"`{name}`", sends)
        self.assertIn("merge request", sends)

    def test_the_live_monitor_row_says_when_its_checks_run(self) -> None:
        # Checks run only while the session is on screen with the switch on, or while a terminal
        # holder keeps the lease (`docs/security/readings.md#the-live-monitor`); consent alone
        # spends nothing.
        trigger = table_rows()[6][0]
        self.assertIn("on screen", trigger)
        self.assertIn("terminal holder", trigger)

    def test_the_find_goal_and_summary_limits_are_the_runtimes(self) -> None:
        rows = {row[0].split("**")[1]: row for row in table_rows()}
        find_sends, find_limit = rows["Find goal"][1], rows["Find goal"][3]
        self.assertIn(
            f"at most {goal_find.MAX_PROMPTS}, {goal_find.TOTAL_CHARS:,} characters", find_sends
        )
        self.assertIn(f"Counted in the {reading_policy.DAILY_CAP} attempts", find_limit)
        goal_sends, goal_limit = rows["Goal summary"][1], rows["Goal summary"][3]
        children = {3: "three"}[project_context.MAX_ACTIVE_CHILD_OBSERVERS]
        self.assertIn(f"up to {children} active child sessions", goal_sends)
        self.assertIn(
            f"at most {model_runners.OBSERVER_MODEL_MAX_PROMPT_BYTES // 1024} KiB", goal_sends
        )
        self.assertIn(f"{model_runners.OBSERVER_MODEL_TIMEOUT_SEC} seconds", goal_limit)
        summary = rows["Session summary"][3]
        self.assertIn(f"{runtime_config.SESSION_SUMMARY_MAX_CALLS} calls", summary)
        self.assertIn(f"{runtime_config.SESSION_SUMMARY_MAX_BYTES_SENT // 1024} KiB", summary)
        self.assertIn(f"{int(runtime_config.SESSION_SUMMARY_MAX_SECONDS)} seconds", summary)
        self.assertIn(
            f"{runtime_config.SESSION_SUMMARY_ROLLING_CAP} calls per rolling 24 hours", summary
        )

    def test_what_an_unasked_check_sends_is_what_its_own_route_says_it_sends(self) -> None:
        # The cell is held to the route's own disclosure (`reading_route.unasked_parts`), which is
        # what the first-press notice shows: your goal and your messages, never the agent's, and
        # failed commands only from a Claude Code session read by Claude Code.
        cell = table_rows()[2][1]
        installed = lambda name: f"/usr/bin/{name}"  # noqa: E731 - both CLIs present
        route = reading_route.resolve("claude", binary_resolver=installed, environ={}, unasked=True)
        sent = reading_route.unasked_parts(route)[0].lower()
        self.assertIn("your goal", sent)
        self.assertIn("your messages", sent)
        self.assertNotIn("agent's", " ".join(reading_route.unasked_parts(route)).lower())
        self.assertTrue(cell.startswith("Your goal and your messages."), cell)
        self.assertIn("Never the agent's messages", cell)
        self.assertTrue(reading_route.unasked_sends_failures(route))
        label = reading_route.LABELS[reading_route.CLAUDE]
        self.assertIn(f"Failed commands only, on {label}", cell)
        for harness in ("codex", "pi", "gemini"):
            with self.subTest(harness=harness):
                other = reading_route.resolve(
                    harness, binary_resolver=installed, environ={}, unasked=True
                )
                self.assertFalse(reading_route.unasked_sends_failures(other))

    def test_the_notification_reference_agrees_with_the_table_on_what_an_unasked_check_reads(
        self,
    ) -> None:
        # The route's own disclosure sends your messages beside your goal, so no page may say the
        # lane reads the goal "alone".
        installed = lambda name: f"/usr/bin/{name}"  # noqa: E731 - both CLIs present
        route = reading_route.resolve("claude", binary_resolver=installed, environ={}, unasked=True)
        self.assertIn("your messages", reading_route.unasked_parts(route)[0])
        text = " ".join(read("compass/skills/compass/reference/notifications.md").split())
        self.assertNotIn("typed goal alone", text)
        self.assertIn(
            "It reads your typed goal and your messages, never the agent's messages or your "
            "expected outcome lines",
            text,
        )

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
