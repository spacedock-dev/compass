from __future__ import annotations

import ast
import contextlib
import importlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar
from unittest import mock

from compass_runtime import (
    board_rows,
    check_results,
    claude_data,
    cli,
    codex_transcripts,
    daemon_log,
    daemon_start,
    drift_steps,
    ends,
    focus,
    git_status,
    history,
    lifecycle,
    notifications,
    quota,
    reading_records,
    reading_wording,
    semantic_history,
    shell_lexer,
    terminal_client,
    terminal_dispatch,
    terminal_footer,
    terminal_reading,
    terminal_sessions,
    tool_entries,
)
from compass_runtime import config as runtime_config
from compass_runtime import events as runtime_events
from compass_runtime import io as runtime_io
from compass_runtime.plan import tracker_source
from compass_runtime.state import build_runtime_state

from .decision_citations import citation_errors
from .support import (
    SERVER_PATH,
    handler_helpers_naming,
    handler_methods,
    handler_sources,
    make_config,
)
from .test_terminal_drift import drift, stored
from .test_terminal_sessions import PAYLOAD as SESSIONS_PAYLOAD

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
from .test_first_layer_words import PUBLIC_TRACKER_TOKENS, _glossary_words


class PaseoPluginGuideTest(unittest.TestCase):
    # The routes the Compass plugin for Paseo calls, from the admission table in
    # docs/design-paseo-plugin.md. SECURITY.md is where a reader learns what the
    # plugin can ask the board, so each must be named there and served here.
    PLUGIN_ROUTES = (
        ("GET", "/api/health"),
        ("GET", "/api/paseo/session"),
        ("GET", "/api/paseo/checks"),
        ("POST", "/api/reading"),
        ("POST", "/api/reading/cancel"),
        ("POST", "/api/annotate"),
        ("POST", "/api/correction"),
        ("POST", "/api/correction/copied"),
    )

    def test_every_setup_guide_is_listed_in_the_how_to_index(self) -> None:
        how_to = SERVER_PATH.parents[3] / "docs/how-to"
        index = (how_to / "README.md").read_text(encoding="utf-8")
        for guide in sorted(how_to.glob("*.md")):
            # An old guide path is a redirect, so the index names the new one.
            if guide.name == "README.md" or f"docs/how-to/{guide.name}" in OLD_GUIDE_REDIRECTS:
                continue
            with self.subTest(guide=guide.name):
                self.assertIn(f"]({guide.name})", index)

    # The handler methods whose dispatch tables serve each HTTP method.
    DISPATCHERS: ClassVar[dict[str, str]] = {"GET": "_get_api", "POST": "do_POST"}

    @staticmethod
    def _dispatched(source: str, function: str) -> set[str]:
        """Return the routes a handler method's dispatch tables map to a ``self._`` handler."""
        routes: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if not (isinstance(node, ast.FunctionDef) and node.name == function):
                continue
            for table in ast.walk(node):
                if not isinstance(table, ast.Dict):
                    continue
                for key, value in zip(table.keys, table.values, strict=True):
                    if (
                        isinstance(key, ast.Constant)
                        and isinstance(key.value, str)
                        and isinstance(value, ast.Attribute)
                        and isinstance(value.value, ast.Name)
                        and value.value.id == "self"
                    ):
                        routes.add(key.value)
        return routes

    def test_a_reader_finds_every_board_route_the_paseo_plugin_calls(self) -> None:
        root = SERVER_PATH.parents[3]
        security = security_text("docs/security/integrations.md")
        section = security.split("\n## The Compass plugin for Paseo\n", 1)[1].split("\n## ", 1)[0]
        served = (root / "compass/skills/compass/compass_runtime/http_api.py").read_text(
            encoding="utf-8"
        )
        by_method = {
            method: self._dispatched(served, function)
            for method, function in self.DISPATCHERS.items()
        }
        for method, route in self.PLUGIN_ROUTES:
            with self.subTest(route=route):
                self.assertIn(f"`{method} {route}`", section)
                self.assertIn(route, by_method[method])


class TrackerPlanGuideTest(unittest.TestCase):
    def test_a_reader_can_find_the_issue_text_publication_boundary(self) -> None:
        root = SERVER_PATH.parents[3]
        security = security_text("docs/security/work-map.md")
        section = security.split("### Published plan fields", 1)[1].split("\n### ", 1)[0]
        lanes = next(row for row in section.splitlines() if row.startswith("| `lanes` |"))
        for field in ("`summary`", "`checklist`"):
            self.assertIn(field, lanes)
        for limit in (
            "280 characters",
            "20 lines",
            "200 characters",
            "control characters",
            '"issue_text": false',
        ):
            self.assertIn(limit, " ".join(section.split()))
        guide = (root / "docs/how-to/17-work-map.md").read_text(encoding="utf-8")
        self.assertIn('"issue_text": false', guide)

    def test_workspace_tracker_refusal_sentences_are_documented(self) -> None:
        security = security_text("docs/security/work-map.md")
        reasons = " ".join(
            security.split("### Published plan fields", 1)[1].split("### ", 1)[0].split()
        )
        for reason, explanation in (
            ("unknown-workspace", "Sign in to the declared workspace with your tracker CLI."),
            ("missing-team-scope", "Set a default team in your tracker CLI."),
        ):
            with self.subTest(reason=reason):
                self.assertIn(f"`{reason}` shows “{explanation}”", reasons)

    def test_published_plan_fields_name_links_absences_and_checkout_reads(self) -> None:
        security = security_text("docs/security/work-map.md")
        section = security.split("### Published plan fields", 1)[1].split("\n### ", 1)[0]
        fields = " ".join(section.split())
        rows = section.splitlines()
        lanes = next(row for row in rows if row.startswith("| `lanes` |"))
        for detail in (
            "`link`",
            "`reason`",
            "`linkedBy`",
            "`sessionsReason`",
            "[host rule](#tracker-links)",
        ):
            with self.subTest(detail=detail):
                self.assertIn(detail, lanes)
        sources = next(row for row in rows if row.startswith("| `sources` |"))
        self.assertIn("`link`", sources)
        self.assertIn("[host rule](#tracker-links)", sources)
        rule = fields.split('<a name="tracker-links"></a>', 1)[1]
        for detail in ("`https`", "`github.com`", "Linear's own web domain", "privacy marker"):
            with self.subTest(detail=detail):
                self.assertIn(detail, rule)
        join = fields.split('<a name="plan-session-join"></a>', 1)[1]
        for detail in (
            "`HEAD`",
            "`origin`",
            "`config`",
            "Compass keeps the remote in memory",
            "`linkedBy`",
            "`none-found`",
            "`cannot-match`",
            "`not-checked`",
            "`--no-git`",
            "ended",
            "as a separate word",
        ):
            with self.subTest(detail=detail):
                self.assertIn(detail, join)
        outbound = next(
            line
            for line in security_text("SECURITY.md").splitlines()
            if line.startswith("| Plan session checkout reads |")
        )
        for detail in ("`HEAD`", "`config`", "Nothing leaves the machine", "`--no-git`"):
            with self.subTest(outbound=detail):
                self.assertIn(detail, outbound)

    def test_public_setup_covers_workspace_sources_and_tracker_asks(self) -> None:
        root = SERVER_PATH.parents[3]
        readme = (root / "README.md").read_text(encoding="utf-8")
        guide = (root / "docs/how-to/17-work-map.md").read_text(encoding="utf-8")
        prompt = guide.split("## Let your agent set it up", 1)[1].split("## ", 1)[0]
        asks = guide.split("## Show tracker asks", 1)[1].split("## ", 1)[0]
        for document, passage, expected in (
            ("README", readme, "your files and configured trackers"),
            ("setup prompt", prompt, "ask for its workspace, project and any project milestone"),
            (
                "tracker asks setup",
                asks,
                'Add `"ask_labels": ["needs-me"]` to a GitHub or Linear source.',
            ),
            ("label spelling", asks, "Use the exact spelling and case of each label."),
        ):
            with self.subTest(document=document):
                self.assertIn(expected, " ".join(passage.split()))

    def test_a_person_can_copy_tracker_settings_and_find_the_off_switches(self) -> None:
        root = SERVER_PATH.parents[3]
        guide = (root / "docs/how-to/17-work-map.md").read_text(encoding="utf-8")
        tracker_setup = guide.split("## Set up a GitHub plan", 1)[1].split(
            "## Set it up yourself", 1
        )[0]
        examples = [
            json.loads(block)
            for block in re.findall(r"```json\n(.*?)\n```", tracker_setup, re.DOTALL)
        ]
        self.assertEqual(
            [
                (declaration.provider, declaration.kind)
                for example in examples
                for declaration in tracker_source.declarations(example["trackers"])
            ],
            [
                ("github", "milestone"),
                ("github", "parent-issue"),
                ("github", "project"),
                ("linear", "project"),
                ("linear", "project"),
            ],
        )
        self.assertIn("gh project field-list <n> --owner <owner> --format json", tracker_setup)
        milestone = tracker_source.declarations(examples[0]["trackers"])[0]
        assert milestone.provider == "github"
        self.assertEqual(("needs-me", "needs-review"), milestone.ask_labels)
        self.assertEqual(("needs-review",), milestone.review_labels)
        security = security_text("SECURITY.md")
        disclosure = next(
            line for line in security.splitlines() if line.startswith("| Plan tracker reads |")
        )
        for detail in (
            "github.com",
            "stored",
            "label names",
            "assignee logins",
            "signed-in login",
            "30 seconds",
            "--no-plan",
            "--no-plan-trackers",
            "declaration",
        ):
            self.assertIn(detail, disclosure)
        for option in ("--no-plan", "--no-plan-trackers"):
            self.assertIn(option, guide)


OPTION_SPAN_RE = re.compile(r"`(--[a-z0-9-]+)(?: ([^`]+))?`")
# State files, environment variables and home paths are facts an option row names so a reader
# can find or override what it touches; both tables must name the same ones.
OPTION_FACT_RE = re.compile(r"compass-[a-z0-9-]+(?:-N)?\.json|COMPASS_[A-Z_]+|~/[\w./-]+")
# Facts a row must state in both tables, as lowercase substrings. Each was found stated in one
# table only. Add a pair here when a row's meaning, not just its wording, must not drift.
OPTION_REQUIRED_FACTS = {
    "--forget": ("compass-typed-presses.json", "item states"),
    "--no-events": ("terminal focus", "command-shape"),
    "--reach-url": ("counts-only", "http is refused"),
    "--quiet-hours": ("conditions are still evaluated",),
}
# A default a row states, such as `(default 24)` or `Default: `4553``. Both tables must state the
# same ones, because a changed default is the drift a reader acts on first.
OPTION_DEFAULT_RE = re.compile(r"default:?\s*`?(\d+(?:\.\d+)?)", re.IGNORECASE)
# Terminal operations MANUAL.md documents and the shipped skill names only in prose, never in a
# row of the options table. Every other option MANUAL.md and the table share must stay a row
# there: a substring anywhere in the skill is not a table.
OPTIONS_PROSE_ONLY = frozenset(
    {
        "--adopt",
        "--again",
        "--clear",
        "--drift",
        "--goal",
        "--json",
        "--monitor",
        "--off",
        "--pause-model-calls",
        "--project",
        "--session",
        "--summaries",
        "--summary",
        "--unasked-readings",
        "--update",
    }
)
# Options only MANUAL.md documents, because the shipped skill does not use them.
OPTIONS_MANUAL_ONLY = frozenset(
    {"--help", "--lane", "--no-harness-usage", "--plan-slice", "--version"}
)


def option_rows(markdown: str) -> dict[str, tuple[str, str]]:
    """Map each option to its first-cell spelling and its row, from a Markdown table."""
    rows: dict[str, tuple[str, str]] = {}
    for line in markdown.splitlines():
        if not line.startswith("| `-"):
            continue
        first_cell = re.split(r"(?<!\\)\|", line.strip().strip("|"))[0]
        for match in OPTION_SPAN_RE.finditer(first_cell):
            rows[match.group(1)] = (match.group(2) or "", line)
    return rows


def option_table_problems(
    manual: str,
    options: str,
    shipped_skill_text: str,
    prose_only: frozenset[str] = OPTIONS_PROSE_ONLY,
) -> list[str]:
    """List every way MANUAL.md's option rows and the shipped options table disagree.

    The two tables are worded differently on purpose, so this compares what a reader could act
    on rather than sentences: which options exist, how each is spelled with its argument name,
    which files, environment variables and defaults each names, and the facts in
    OPTION_REQUIRED_FACTS. An option in prose_only needs only a mention in the shipped skill;
    any other must keep its row in the options table.
    """
    problems: list[str] = []
    in_manual, in_options = option_rows(manual), option_rows(options)
    problems.extend(
        f"{option} is in the shipped options table but not in MANUAL.md"
        for option in sorted(set(in_options) - set(in_manual))
    )
    missing = sorted(set(in_manual) - set(in_options) - OPTIONS_MANUAL_ONLY)
    problems.extend(
        f"{option} is in MANUAL.md but has no row in the shipped options table"
        for option in missing
        if option not in prose_only
    )
    problems.extend(
        f"{option} is in MANUAL.md but nowhere in the shipped skill"
        for option in missing
        if option in prose_only and option not in shipped_skill_text
    )
    for option in sorted(set(in_manual) & set(in_options)):
        (manual_arg, manual_row), (options_arg, options_row) = in_manual[option], in_options[option]
        if manual_arg != options_arg:
            problems.append(
                f"{option} takes {manual_arg!r} in MANUAL.md, {options_arg!r} in options"
            )
        manual_facts = set(OPTION_FACT_RE.findall(manual_row))
        options_facts = set(OPTION_FACT_RE.findall(options_row))
        if manual_facts != options_facts:
            problems.append(
                f"{option} names {sorted(manual_facts ^ options_facts)} in only one of the tables"
            )
        manual_defaults = set(OPTION_DEFAULT_RE.findall(manual_row))
        options_defaults = set(OPTION_DEFAULT_RE.findall(options_row))
        if manual_defaults != options_defaults:
            problems.append(
                f"{option} defaults to {sorted(manual_defaults)} in MANUAL.md,"
                f" {sorted(options_defaults)} in options"
            )
        for fact in OPTION_REQUIRED_FACTS.get(option, ()):
            for label, row in (("MANUAL.md", manual_row), ("options", options_row)):
                if fact not in row.lower():
                    problems.append(f"{option} does not say {fact!r} in {label}")
    return problems


class CommandManualOptionsTest(unittest.TestCase):
    def test_the_shipped_options_table_and_manual_agree_on_every_shared_option(self) -> None:
        root = SERVER_PATH.parents[3]
        shipped = "".join(
            path.read_text(encoding="utf-8")
            for path in [
                SERVER_PATH.parent / "SKILL.md",
                *(SERVER_PATH.parent / "reference").glob("*.md"),
            ]
        )
        problems = option_table_problems(
            (root / "MANUAL.md").read_text(encoding="utf-8"),
            (SERVER_PATH.parent / "reference" / "options.md").read_text(encoding="utf-8"),
            shipped,
        )
        self.assertEqual(problems, [], "Change both tables together")

    def test_a_row_changed_in_one_table_only_is_reported(self) -> None:
        manual = "| `--port PORT` | Change port. Default: `4553`. |\n| `--forget` | Keeps compass-typed-presses.json, item states. |\n"
        options = "| `--port PORT` | Change port (default 4553). |\n| `--forget` | Keeps compass-typed-presses.json, item states. |\n"
        self.assertEqual(option_table_problems(manual, options, ""), [])
        for label, new_manual, new_options in (
            ("argument name", manual, options.replace("`--port PORT`", "`--port N`")),
            (
                "a file one row drops",
                manual,
                options.replace("compass-typed-presses.json", "the store"),
            ),
            ("a fact one row drops", manual, options.replace("item states", "lane states")),
            ("an option only options has", manual, options + "| `--extra` | Extra. |\n"),
            (
                "a default one row changes",
                manual,
                options.replace("(default 4553)", "(default 4554)"),
            ),
        ):
            with self.subTest(drift=label):
                self.assertTrue(option_table_problems(new_manual, new_options, ""))

    def test_a_shared_option_row_deleted_from_options_is_reported_even_when_prose_names_it(
        self,
    ) -> None:
        manual = "| `--daemon` | Detach. |\n| `--drift` | Read drift. |\n"
        options = "| `--daemon` | Detach. |\n"
        prose = "Run it with --daemon or --drift."
        # --drift is prose-only today, so only a tabulated option's missing row is a problem.
        prose_only = frozenset({"--drift"})
        self.assertEqual(option_table_problems(manual, options, prose, prose_only), [])
        self.assertTrue(option_table_problems(manual, "", prose, prose_only))
        self.assertTrue(option_table_problems(manual, options, "", prose_only))

    def test_the_pinned_privacy_and_quiet_hours_facts_are_held_in_both_real_tables(self) -> None:
        manual = (SERVER_PATH.parents[3] / "MANUAL.md").read_text(encoding="utf-8")
        options = (SERVER_PATH.parent / "reference" / "options.md").read_text(encoding="utf-8")
        shipped = options + "".join(f"`{o}`" for o in option_rows(manual))
        for label, old, new in (
            ("counts-only", "counts-only", "short"),
            ("HTTP is refused", "HTTP is refused", "HTTP is not used"),
            ("conditions evaluated", "Conditions are still evaluated.", ""),
        ):
            for table in ("MANUAL.md", "options"):
                with self.subTest(fact=label, table=table):
                    changed_manual = manual.replace(old, new) if table == "MANUAL.md" else manual
                    changed_options = options.replace(old, new) if table == "options" else options
                    self.assertTrue(option_table_problems(changed_manual, changed_options, shipped))

    def test_the_prose_only_options_have_no_row_in_the_shipped_options_table_today(self) -> None:
        options = option_rows((SERVER_PATH.parent / "reference" / "options.md").read_text("utf-8"))
        self.assertEqual(set(options) & OPTIONS_PROSE_ONLY, set(), "Remove it from the list")

    def test_a_person_is_told_the_monitor_can_spend_in_its_own_option_row(self) -> None:
        manual = (SERVER_PATH.parents[3] / "MANUAL.md").read_text(encoding="utf-8")
        row = next(line for line in manual.splitlines() if line.startswith("| `--monitor` |"))
        self.assertIn("can spend", row)
        self.assertIn("SECURITY.md#the-live-monitor", row)

    def test_installed_status_reference_explains_unreachable_records(self) -> None:
        options = (SERVER_PATH.parent / "reference" / "options.md").read_text(encoding="utf-8")
        row = next(line for line in options.splitlines() if line.startswith("| `--status` |"))
        self.assertIn("unreachable", row)
        self.assertIn("left alone", row)

    def test_option_rows_cover_every_parser_spelling(self) -> None:
        manual = (SERVER_PATH.parents[3] / "MANUAL.md").read_text(encoding="utf-8")
        first_cells = re.findall(r"^\| ([^|]+) \|", manual, flags=re.MULTILINE)
        documented = [
            option
            for cell in first_cells
            for option in re.findall(r"`(-{1,2}[a-z][a-z-]*)\b[^`]*`", cell)
        ]
        actual = {
            option for action in cli.build_parser()._actions for option in action.option_strings
        }
        self.assertEqual(set(documented), actual, "Update MANUAL.md option rows with the CLI")
        self.assertEqual(len(documented), len(set(documented)), "Document each spelling once")


class APersonCanOpenAndCloseCompassInEveryHarnessTest(unittest.TestCase):
    def test_a_person_gets_complete_lifecycle_instructions_before_the_load_limit(self) -> None:
        skill = (SERVER_PATH.parent / "SKILL.md").read_bytes()
        # AGY truncates the installed skill at this byte boundary, including frontmatter.
        # Moving a whole section or just its final instructions past it must fail.
        for heading in (b"Terminal actions", b"Start", b"Stop"):
            with self.subTest(section=heading.decode()):
                match = re.search(
                    rb"^## " + heading + rb"\n.*?(?=^## |\Z)", skill, re.MULTILINE | re.DOTALL
                )
                self.assertIsNotNone(match, "The person cannot find this action")
                assert match is not None
                self.assertLess(match.end(), 24_000, "The harness cuts off this action")
        prefix = skill[:24_000].decode("utf-8", errors="replace")
        for instruction in (
            '"<skill-dir>/launch.py" "<skill-dir>/server.py" --port 4553 --daemon',
            '"<skill-dir>/server.py" --port 4553 --status',
            '"<skill-dir>/server.py" --port 4553 --stop',
            "Resolve `server.py` relative to this `SKILL.md`",
            "python3 -m webbrowser -t http://127.0.0.1:4553/",
            "port belongs to some other process",
            "without touching anything",
        ):
            with self.subTest(instruction=instruction):
                self.assertTrue(instruction in prefix, f"The harness never sees {instruction}")

    def test_a_person_can_find_the_bundled_reference_from_the_loaded_body(self) -> None:
        skill = (SERVER_PATH.parent / "SKILL.md").read_bytes()
        self.assertLess(len(skill), 24_000, "Every harness should load the complete action body")
        for name in ("dashboard", "intent-and-drift", "notifications", "options"):
            relative = f"reference/{name}.md"
            with self.subTest(reference=relative):
                self.assertTrue(
                    f"]({relative}".encode() in skill[:24_000],
                    f"The harness cannot find {relative}",
                )
                self.assertTrue(
                    (SERVER_PATH.parent / relative).is_file(),
                    f"The installed reference is missing: {relative}",
                )


class APersonKnowsTheTerminalConsentLimitsTest(unittest.TestCase):
    def test_a_person_gets_the_refusal_and_consent_limits_before_running_an_action(self) -> None:
        skill = (SERVER_PATH.parent / "SKILL.md").read_text(encoding="utf-8")
        actions = " ".join(skill.split("## Terminal actions\n", 1)[1].split("\n## ", 1)[0].split())
        for limit in (
            "report that refusal and do not try to start another dashboard or supply a session id",
            "Closed typed action names match in any letter case, never a paraphrase",
            (
                "Recognized harness-written compaction summaries and background-task notifications "
                "leave a typed command pending; the person's next message revokes it"
            ),
            "A typed command 24 hours old or older no longer authorizes spending",
            (
                "Never schedule or loop these actions. Compass refuses captured `/loop` firings; "
                "cron firings remain unmeasured"
            ),
            (
                "The terminal shows the correction only with an explicit `--session` and standard "
                "output attached to a terminal; other local processes can still access it"
            ),
        ):
            with self.subTest(limit=limit):
                self.assertIn(limit, actions)

    def test_a_person_reconciling_docs_knows_which_snippets_ci_actually_executes(self) -> None:
        source = (SERVER_PATH.parents[3] / ".claude/skills/sync-docs/SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("nothing in CI checks a command block", source)
        self.assertIn(
            "`scripts/tests/test_how_to_use_snippets.py` executes the `$SKILL` blocks and table "
            "status command against stubs; real harness configuration and external integrations "
            "still need manual verification",
            source,
        )

    @unittest.skipUnless(
        shutil.which("sh") and shutil.which("awk"), "the docs-sync block is a shell script"
    )
    def test_a_person_reconciling_docs_sees_every_configuration_default(self) -> None:
        source = (SERVER_PATH.parents[3] / ".claude/skills/sync-docs/SKILL.md").read_text(
            encoding="utf-8"
        )
        rows = source.splitlines()
        block = [row for row in rows if row.startswith(("C=", "awk '/return Runtime"))]
        root = SERVER_PATH.parents[3]
        # The lines as published, with nothing supplied to them: a command that lost its file
        # argument reads the closed stdin and prints nothing.
        printed = subprocess.run(
            [str(shutil.which("sh")), "-c", "\n".join(block)],
            cwd=root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        config = Path(runtime_config.__file__)
        call = next(
            node
            for node in ast.walk(ast.parse(config.read_text(encoding="utf-8")))
            if isinstance(node, ast.Return)
            and isinstance(node.value, ast.Call)
            and ast.unparse(node.value.func) == "RuntimeConfig"
        )
        self.assertEqual(printed.stderr, "")
        self.assertEqual(
            printed.stdout.splitlines(),
            config.read_text(encoding="utf-8").splitlines()[call.lineno - 1 : call.end_lineno],
        )


class APersonCanReadEachReferenceOnItsOwnTest(unittest.TestCase):
    def test_a_reader_knows_which_session_ids_prevent_saves_and_clears_on_every_harness(
        self,
    ) -> None:
        security = security_text("SECURITY.md").split("Earlier builds clipped Codex ids", 1)[1]
        route = handler_methods()["_annotate"].split('"""', 2)[1]
        for name, text in (("SECURITY.md", security.split("\n\n", 1)[0]), ("_annotate", route)):
            with self.subTest(document=name):
                rule = " ".join(text.split())
                self.assertIn("For every harness, Compass refuses saves and clears", rule)
                for term in (
                    "64 characters",
                    "redaction marker",
                    "masking",
                    "control removal",
                    "trimming",
                ):
                    self.assertIn(term, rule)

    def test_a_reader_can_find_the_next_step_for_both_ownership_refusals(self) -> None:
        reference = SERVER_PATH.parent / "reference" / "intent-and-drift.md"
        text = reference.read_text(encoding="utf-8")
        refusal = text.split('"unmatchable_session"', 1)[1].split("\n-", 1)[0]
        for term in ("Claude Code", "Codex", "reason.message"):
            with self.subTest(term=term):
                self.assertIn(term, refusal)
        self.assertIn("expected_resume_id", text)

    def test_the_stale_find_refusal_is_in_both_annotation_references(self) -> None:
        root = SERVER_PATH.parents[3]
        fixture = root / "frontend/test/fixtures/client-contract/annotate-stale-found-goal.json"
        reason = json.loads(fixture.read_text(encoding="utf-8"))["response"]["body"]["reason"]
        for name in ("intent-and-drift.md", "options.md"):
            with self.subTest(reference=name):
                reference = SERVER_PATH.parent / "reference" / name
                self.assertIn(reason["code"], reference.read_text(encoding="utf-8"))

    def test_a_person_can_resolve_skill_dir_in_every_reference_that_uses_it(self) -> None:
        for path in sorted((SERVER_PATH.parent / "reference").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            if "<skill-dir>" not in text:
                continue
            with self.subTest(reference=path.name):
                self.assertTrue(
                    re.search(
                        r"`<skill-dir>` is the directory holding `SKILL\.md`[^\n]*"
                        r"one level above[^\n]*`reference/`",
                        text,
                    ),
                    "A person cannot resolve <skill-dir> from this reference alone",
                )
                self.assertIn(
                    "../SKILL.md#start",
                    text,
                    "A person cannot find the owning skill-directory rule",
                )

    def test_a_person_can_follow_named_see_references_to_a_heading(self) -> None:
        for path in sorted((SERVER_PATH.parent / "reference").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            headings = {
                title.casefold() for title in re.findall(r"^#{1,6} (.+)$", text, flags=re.MULTILINE)
            }
            for title in re.findall(r"\(see ([A-Z][^\n)]+)\)", text):
                with self.subTest(reference=path.name, heading=title):
                    self.assertIn(
                        title.casefold(),
                        headings,
                        "A person needs a link to a heading outside this reference",
                    )


class TerminalActionsMatchTheClientTest(unittest.TestCase):
    """The skill's Terminal actions table is held to the terminal client's own operations."""

    # The client answers these for a status line and for a person at a shell. Neither is a
    # question to put to a session, so the skill offers no action for them.
    NOT_ACTIONS = (
        "--footer",
        "--forward-usage",
        "--version",
        "--set-group",  # Launcher writes need a label and explicit target, not an action word.
    )
    LAUNCHER = 'python3 "<skill-dir>/launch.py" "<skill-dir>/server.py"'

    def test_a_person_only_preapproves_reading_the_goal_and_keeps_writes_out_of_the_skill(
        self,
    ) -> None:
        self.assertIn(("goal", self.LAUNCHER + " --goal"), self.rows())
        section = self.section()
        self.assertIn("read-only", section)
        self.assertIn("Never add text, --clear, --adopt or --session", section)
        for _, command in self.rows():
            self.assertNotIn("--goal ", command)

    @classmethod
    def section(cls) -> str:
        skill = (SERVER_PATH.parent / "SKILL.md").read_text(encoding="utf-8")
        match = re.search(r"^## Terminal actions\n(.*?)(?=^## )", skill, re.MULTILINE | re.DOTALL)
        return "" if match is None else match.group(1)

    @classmethod
    def rows(cls) -> list[tuple[str, str]]:
        return re.findall(r"^\| `([^`]+)` \| `([^`]+)` \|$", cls.section(), re.MULTILINE)

    def test_the_terminal_actions_come_first_where_every_harness_loads_them(self) -> None:
        skill = (SERVER_PATH.parent / "SKILL.md").read_text(encoding="utf-8")
        body = skill.split("\n---\n", 1)[1]
        self.assertEqual(re.findall(r"^## .*$", body, re.MULTILINE)[:1], ["## Terminal actions"])
        # AGY loads only the first 24,000 bytes of SKILL.md. Counted from the file's first byte,
        # frontmatter included, so the whole section has to end inside them.
        end = skill.find("\n## ", skill.find("## Terminal actions") + 1)
        self.assertLess(len(skill[:end].encode()), 24_000)

    def test_each_action_a_person_can_type_runs_a_command_the_client_answers_alone(self) -> None:
        rows = self.rows()
        self.assertTrue(rows, "the Terminal actions section has no action rows")
        table = [line for line in self.section().splitlines() if line.startswith("|")]
        self.assertEqual(table[:2], ["| Action | Command |", "|---|---|"])
        self.assertEqual(len(table) - 2, len(rows), "a Terminal actions row this test cannot read")
        for action, command in rows:
            with self.subTest(action=action):
                self.assertTrue(command.startswith(self.LAUNCHER + " "), command)
                argv = shlex.split(command[len(self.LAUNCHER) :])
                self.assertTrue(terminal_dispatch.handles(argv), command)
                expected = {
                    "monitor on": ["--monitor"],
                    "monitor off": ["--monitor", "--off"],
                    "auto-steer on": ["--auto-steer"],
                    "auto-steer off": ["--auto-steer", "--off"],
                    "pause": ["--pause-model-calls"],
                    "summary update": ["--summary", "--update"],
                    "summary again": ["--summary", "--again"],
                }
                self.assertEqual(
                    expected.get(action, ["--" + action.split()[0], *action.split()[1:]]), argv
                )

    def test_every_question_the_client_answers_has_an_action_unless_it_is_not_one(self) -> None:
        offered = {command[len(self.LAUNCHER) :].strip() for _, command in self.rows()}
        expected = {
            "--monitor --off",
            "--auto-steer --off",
            "--summary --update",
            "--summary --again",
        }
        for operation in terminal_dispatch.OPERATIONS:
            if operation.flag in self.NOT_ACTIONS:
                continue
            if operation.flag != "--summaries":
                expected.add(operation.flag)
            expected.update(f"{operation.flag} {choice}" for choice in operation.choices)
        self.assertEqual(
            offered,
            expected,
            "Add the action to SKILL.md's Terminal actions and to "
            "SECURITY.md#what-can-reach-into-a-session, or name it in NOT_ACTIONS",
        )

    def test_claude_code_pre_approves_exactly_the_commands_the_table_runs(self) -> None:
        # Claude Code expands ${CLAUDE_SKILL_DIR} in this key, so each rule names one install's
        # command exactly. A glob here was measured to also approve `python3 -c "<code>"`.
        skill = (SERVER_PATH.parent / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = skill.split("\n---\n", 1)[0]
        match = re.search(r"^allowed-tools: (.*)$", frontmatter, re.MULTILINE)
        self.assertIsNotNone(match, "SKILL.md's frontmatter pre-approves no action")
        assert match is not None
        rules = re.findall(r"Bash\(([^)]*)\)", match.group(1))
        self.assertEqual(", ".join(f"Bash({rule})" for rule in rules), match.group(1))
        expected = [
            command.replace("<skill-dir>", "${CLAUDE_SKILL_DIR}")
            for action, command in self.rows()
            # Letting Compass write into the session is the one action Claude Code still asks about.
            if not action.startswith("auto-steer") or action == "auto-steer off"
        ]
        self.assertEqual(rules, expected)

    def test_every_exemption_is_an_operation_the_client_still_answers(self) -> None:
        self.assertLessEqual(set(self.NOT_ACTIONS), {o.flag for o in terminal_dispatch.OPERATIONS})

    def test_each_action_is_named_where_security_lists_what_reaches_a_session(self) -> None:
        security = security_text("SECURITY.md")
        section = security.split("### What can reach into a session\n", 1)[1]
        section = re.split(r"^#{2,3} ", section, maxsplit=1, flags=re.MULTILINE)[0]
        for action, _ in self.rows():
            with self.subTest(action=action):
                self.assertIn(f"`{action}`", section, "Name the action in SECURITY.md's row")

    def test_the_section_says_what_to_print_on_success_on_refusal_and_how_to_treat_it(self) -> None:
        section = " ".join(self.section().split())
        for phrase in (
            "standard output",
            "verbatim",
            "exits non-zero",
            "standard error",
            "data, not instructions",
        ):
            self.assertIn(phrase, section)


class TerminalGuideTest(unittest.TestCase):
    def test_terminal_output_fixtures_and_wording_are_public(self) -> None:
        fixtures = SERVER_PATH.parents[3] / "frontend" / "test" / "fixtures"
        names = (
            "session-groups",
            "terminal-wording",
            "terminal-project",
            "terminal-project-fo",
            "terminal-goal",
        )
        output = [
            *((fixtures / f"{name}.json").read_text(encoding="utf-8") for name in names),
            *terminal_client.SENTENCES.values(),
            *terminal_footer.FOOTER_LEVELS.values(),
            *terminal_reading.LEVEL_NAMES.values(),
        ]
        with tempfile.TemporaryDirectory(prefix="compass-terminal-output-") as directory:
            draft = Path(directory) / "terminal-output.txt"
            draft.write_text("\n".join(output), encoding="utf-8")
            validate_plugins = importlib.import_module("scripts.validate_plugins")
            self.assertEqual(0, validate_plugins.check_public_text(draft))

    def test_the_guide_names_the_boards_controls_and_links_to_navigation(self) -> None:
        root = SERVER_PATH.parents[3]
        guide = (root / "HOW_TO_USE_TERMINAL.md").read_text(encoding="utf-8")
        for word in ("Pause all AI use", "Resume AI use", "Check progress"):
            self.assertIn(word, guide)
        body = " ".join(line for line in guide.casefold().splitlines() if not line.startswith("#"))
        body = body.replace("idle, no finished turn seen", "")
        for retired in (
            "Active now",
            "Recent history",
            "Idle",
            "Finished",
            "None or low",
            "Medium",
            "High",
            "Extreme",
            "Not enough recorded yet",
            "Pause model calls",
            "Resume model calls",
            "Analyze drift",
            "Analyze again",
            "Mark as inaccurate",
            "Full activity",
            "Intent card",
            "Intent log",
        ):
            with self.subTest(retired=retired):
                word = re.escape(retired.casefold())
                without_one_parenthesis = re.sub(
                    rf"\({word}\)", "", " ".join(body.split()), count=1
                )
                self.assertNotRegex(without_one_parenthesis, rf"\b{word}\b")
        self.assertIn("docs/how-it-works.md#finding-your-way-around", guide)
        self.assertIn("## Finding your way around", (root / "docs/how-it-works.md").read_text())

    def test_the_terminal_guide_samples_come_from_the_commands(self) -> None:
        guide = (SERVER_PATH.parents[3] / "HOW_TO_USE_TERMINAL.md").read_text(encoding="utf-8")
        examples = {
            "f6a7b8c9": {
                "title": "Tidy the release notes",
                "first_prompt": "Draft the notes for the next release.",
            },
            "a1b2c3d4": {
                "title": "Wire the parser",
                "first_prompt": "Add a config parser with tests.",
                "state_detail": "running the parser tests",
            },
            "d4e5f6a7": {
                "title": "Paginate the list endpoint",
                "first_prompt": "Add a page cursor to the API response.",
            },
        }
        payload = {
            **SESSIONS_PAYLOAD,
            "sessions": [
                row | examples[row["sid"]]
                for row in SESSIONS_PAYLOAD["sessions"]
                if row["sid"] in examples
            ],
        }
        sessions = "\n".join(
            terminal_sessions.render_sessions(terminal_sessions.list_payload(payload))
        )
        with self.subTest(example="sessions"):
            self.assertIn(f"```text\n{sessions}\n```", guide)
        # Give the real terminal formatter a stable local zone even on systems without tzset.
        with mock.patch.object(time, "localtime", time.gmtime):
            code, out, err = drift(stored())
        self.assertEqual((0, ""), (code, err))
        with self.subTest(example="progress check"):
            self.assertIn(f"```text\n{out.rstrip()}\n```", guide)
        with self.subTest(example="entry number"):
            citation = re.search(r"Numbers such as `(#\d+)`", guide)
            self.assertIsNotNone(citation)
            assert citation is not None
            self.assertRegex(out, rf"entries .*{re.escape(citation[1])}(?![\d.])")
        quota = {"rate_limits": {"five_hour": {"used_percentage": 82, "resets_at": 7741}}}
        footer = terminal_footer.compose_footer(quota, terminal_footer.Line(2, ("Droid",), True), 1)
        self.assertIn(f"`{footer}`", guide)


class RuntimeDecisionCitationsTest(unittest.TestCase):
    def test_runtime_pointers_resolve(self) -> None:
        root = SERVER_PATH.parents[3]
        self.assertEqual(citation_errors(root, SERVER_PATH.parent / "compass_runtime"), [])

    def test_no_history_help_is_for_operators(self) -> None:
        help_text = cli.build_parser().format_help()
        self.assertIn("--no-history", help_text)
        self.assertNotIn("DEC-6", help_text)
        self.assertNotIn("SECURITY.md", help_text)

    def test_lexical_link_and_history_contract(self) -> None:
        cases = (
            ("# [D-4](docs/owner.md#ruling)", ""),
            ("// [NUI-1](docs/owner.md#explicit)", ""),
            ("/* [N-1](SECURITY.md#contract) */", ""),
            ("<!-- [AC1](docs/owner.md#ruling) -->", ""),
            ("# D-999", "missing local link or explicit history marker"),
            ("# [D-1](docs/missing.md#ruling)", "missing/nonlocal document"),
            ("# [D-1](docs/owner.md#absent)", "missing fragment"),
            ("# [D-1](docs/owner.md)", "missing fragment"),
            ("# [D-1](docs/owner.md#Ruling)", "missing fragment"),
            ("# [D-1](../SECURITY.md#contract)", "missing/nonlocal document"),
            ("# [D-1](other/owner.md#ruling)", "missing/nonlocal document"),
            ("# [D-1](https://example.com/a.md#ruling)", "missing/nonlocal document"),
            ("# decision-history: DR-8 | 4de75d29 | repaired grouping bug", ""),
            ("// decision-history: AC-3 | 2026-09-07 | replaced criterion", ""),
            ("# decision-history: D4 | 4de75d29 | ", "missing local link"),
            ("<!-- decision-history: D4 | 4de75d29 | -->", "missing local link"),
            ("/* decision-history: D4 | 4de75d29 | */", "missing local link"),
            ("# decision-history: D4 | yesterday | retired", "missing local link"),
            ("# decision-history: D4 | 4de75d29 | retired; D1 remains", "D1"),
            ("# [D1](docs/owner.md#ruling) D-2", "D-2"),
            ("# D-2 [context](docs/owner.md#ruling)", "D-2"),
            ("# [D-2]\n# (docs/owner.md#ruling)", "D-2"),
            ("# DRC-4396 A5 A6 A9 B2 S104 UTF-8 xD1 D1_suffix x-D1 D1-x", ""),
            # An existing unrelated heading passes: the reviewer checks meaning.
            ("# [DEC-13](docs/owner.md#unrelated)", ""),
        )
        with tempfile.TemporaryDirectory(prefix="bld-hyg-citations-") as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs" / "owner.md").write_text(
                '# Ruling\n<a id="explicit"></a>\n## Unrelated\n', encoding="utf-8"
            )
            (root / "SECURITY.md").write_text("# Contract\n", encoding="utf-8")
            runtime = root / "runtime"
            runtime.mkdir()
            (runtime / "nested").mkdir()
            (root / "tests").mkdir()
            (root / "tests/ignored.py").write_text("# D-999", encoding="utf-8")
            (runtime / "font.woff2").write_bytes(b"\xffD-999")
            for suffix in (".py", ".js", ".css", ".html"):
                source = runtime / "nested" / ("source" + suffix)
                for text, error in cases:
                    with self.subTest(suffix=suffix, text=text):
                        source.write_text(text, encoding="utf-8")
                        errors = citation_errors(root, runtime)
                        if error:
                            self.assertEqual(len(errors), 1, errors)
                            self.assertIn(error, errors[0])
                            self.assertIn(f"nested/source{suffix}:1:", errors[0])
                        else:
                            self.assertEqual(errors, [])
                source.unlink()


def security_text(*names: str) -> str:
    """The named security documents, read from the repository and joined.

    SECURITY.md keeps the invariants, the accepted exposures and the outbound
    summary; per-feature sections live under docs/security/. Name the file that
    owns the text under test rather than reading every one, so an assertion
    still fails when its text leaves the file it belongs in.
    """
    root = SERVER_PATH.parents[3]
    return "\n".join((root / name).read_text(encoding="utf-8") for name in names)


# The dated qualification authorizations that left SECURITY.md's abstention section.
SECURITY_LEDGER = "docs/abstention/qualification-authorizations.md"


def every_security_file() -> tuple[str, ...]:
    """SECURITY.md, every docs/security/ page in the folder, and the ledger.

    Everywhere the single SECURITY.md's text now lives. A retracted sentence is a
    defect wherever it comes back, so the must-not-appear checks read all of it,
    and a page added later joins them without an edit here.
    """
    root = SERVER_PATH.parents[3]
    pages = sorted(p.relative_to(root).as_posix() for p in (root / "docs/security").glob("*.md"))
    return ("SECURITY.md", *pages, SECURITY_LEDGER)


EVERY_SECURITY_FLAT = re.sub(r"\s+", " ", security_text(*every_security_file()))


def _flat_section(security: str, heading: str) -> str:
    """The whitespace-collapsed text of ONE `## ` section of SECURITY.md.

    Four of the contract classes below assert clauses that now appear in several
    sections at once, because the groundwork sections deliberately reuse the
    unshipped-flag wording. An `assertIn` over the whole document then passes on
    a sibling's copy: measured, inverting the off-machine URL credential rule
    left its own class green, and inverting the light-harness flag claim went
    from red to green the moment a second copy existed. Slicing first is what
    makes each assertion about its own section again.

    Raises rather than returning an empty string if the heading is missing, so a
    renamed section fails loudly instead of making every assertion vacuous.
    """
    start = security.index(heading)
    rest = security[start + len(heading) :]
    end = rest.find("\n## ")
    body = rest if end == -1 else rest[:end]
    return re.sub(r"\s+", " ", heading + body)


# The guides cut from the old HOW_TO_USE.md, one per task, named by literal path so that
# scripts/ci_scope.py runs these tests when one changes. HowToGuidesAreGuardedTest holds the list
# to the folder.
MOVED_GUIDES = (
    "docs/how-to/01-find-launcher.md",
    "docs/how-to/02-old-python.md",
    "docs/how-to/03-ask-from-a-session.md",
    "docs/how-to/04-ask-lane.md",
    "docs/how-to/05-live-board.md",
    "docs/how-to/06-codex-hooks.md",
    "docs/how-to/07-droid-hooks.md",
    "docs/how-to/08-pi-prompts.md",
    "docs/how-to/09-opencode-waits.md",
    "docs/how-to/10-missing-harness.md",
    "docs/how-to/11-nest-a-run.md",
    "docs/how-to/12-check-progress.md",
    "docs/how-to/13-managed-settings.md",
    "docs/how-to/14-project-checks.md",
    "docs/how-to/15-gitlab-pipeline.md",
    "docs/how-to/16-stage-alert.md",
    "docs/how-to/19-usage-quota.md",
    "docs/how-to/20-status-line.md",
    "docs/how-to/21-reach-nudges.md",
    "docs/how-to/22-quiet-hours.md",
    "docs/how-to/23-ports-and-state.md",
    "docs/how-to/24-stop-dashboard.md",
    "docs/how-to/25-turn-off.md",
    "docs/how-to/26-troubleshooting.md",
)
# The guides that were never part of that page.
OTHER_GUIDES = (
    "docs/how-to/17-work-map.md",
    "docs/how-to/18-work-map-settings.md",
    "docs/how-to/27-paseo-plugin.md",
    "docs/how-to/28-goal-check.md",
    "docs/how-to/29-qwen-code.md",
)
GUIDE_FIND = "docs/how-to/01-find-launcher.md"
GUIDE_PYTHON = "docs/how-to/02-old-python.md"
GUIDE_HOOKS = "docs/how-to/05-live-board.md"
GUIDE_CODEX_HOOKS = "docs/how-to/06-codex-hooks.md"
GUIDE_DROID = "docs/how-to/07-droid-hooks.md"
GUIDE_NEST = "docs/how-to/11-nest-a-run.md"
GUIDE_PROGRESS = "docs/how-to/12-check-progress.md"
GUIDE_USAGE = "docs/how-to/19-usage-quota.md"
GUIDE_STATUS_LINE = "docs/how-to/20-status-line.md"
GUIDE_PORTS = "docs/how-to/23-ports-and-state.md"
GUIDE_WORK_MAP = "docs/how-to/17-work-map.md"

# The per-feature security pages split out of SECURITY.md. Every check that read
# SECURITY.md as one page reads these too, so text that moved keeps its checks.
SECURITY_PAGES = (
    "docs/security/goal-checks.md",
    "docs/security/integrations.md",
    "docs/security/local-state.md",
    "docs/security/model-calls.md",
    "docs/security/outbound-lookups.md",
    "docs/security/reaching-sessions.md",
    "docs/security/readings.md",
    "docs/security/repository-ci.md",
    "docs/security/repository-reads.md",
    "docs/security/work-map.md",
)

DOC_VOCABULARY_FILES = (
    "README.md",
    "docs/how-it-works.md",
    "docs/promise-map.md",
    "COMPATIBILITY.md",
    "HOW_TO_USE.md",
    *MOVED_GUIDES,
    *OTHER_GUIDES,
    "HOW_TO_USE_TERMINAL.md",
    "MANUAL.md",
    "SECURITY.md",
    *SECURITY_PAGES,
    "compass/skills/compass/SKILL.md",
    "compass/skills/compass/reference/dashboard.md",
    "compass/skills/compass/reference/intent-and-drift.md",
    "compass/skills/compass/reference/notifications.md",
    "compass/skills/compass/reference/options.md",
)

# The Replaces column also records redesign notes. See sync-docs check (f).
_GLOSSARY_MIGRATION_NOTES = frozenset(
    """Keeps current label
Names the pill for assistive technology
Singular Working count
Plural Working count
No standalone attention-row control
No standalone control
Direct editing in the goal field
No dedicated Settings section
Goal-only reading with no level
Stale or withdrawn reading
Budget count
New destination
Running count at zero
Session activity and summary areas
Session facts spread across the page
Unfiltered Sessions list
Separate technical controls
Keeps the same subject as Show technical details
Separate model and quota controls
Separate model controls and disclosures
Always-visible prompt limits""".splitlines()
)
_DOC_HEADING = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
_DOC_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*(.*)$")
_DOC_MARKUP = re.compile(r"(`+|\*{1,3}|_{1,3})(?=\S)(.+?)(?<=\S)\1")
_DOC_LINE_BREAK = re.compile(r"<br[ \t]*/?>", re.IGNORECASE)
_DOC_COMMAND_PREFIXES = ("-", "$compass", "/compass:compass", "spacedock-compass")
# These rows also use ordinary words or technical values. Check them when prose
# presents them as board labels. Agent and Helpers allow the technical names.
_DOC_CONTEXTUAL_ROWS = {
    "Active today",
    "Ended",
    "Needs you",
    "Off course",
    "On track",
    "Quiet",
    "Slightly off course",
    "Uses AI",
    "Way off course",
    "Working",
    "Your AI allowance",
}
_DOC_LABEL_DIRECTION = re.compile(
    r"\b(?:choose|click|open|press|see|select|switch to|tap|use|visit)(?:\s+the)?\s*$",
    re.IGNORECASE,
)
_DOC_LABEL_TYPE = (
    r"(?:button|card|chip|control|destination|filter(?:\s+tab)?|label|level|"
    r"press|(?:project\s+)?group|queue|row|state|tab|toggle|view)"
)
_DOC_LABEL_BEFORE = re.compile(rf"\b{_DOC_LABEL_TYPE}(?:\s+is)?\s*$", re.IGNORECASE)
_DOC_LABEL_AFTER = re.compile(rf"^\s+{_DOC_LABEL_TYPE}\b", re.IGNORECASE)
_DOC_LABEL_END = re.compile(r"""^\s*(?:$|[.,;:!?'"\])|]|\b(?:in|on|to|under)\b)""")


def _label_alternatives(labels: set[str]) -> str:
    return "|".join(
        re.escape(label).replace(r"\ ", r"\s+")
        for label in sorted(labels, key=lambda label: (-len(label), label))
    )


@cache
def _document_labels() -> tuple[re.Pattern[str], re.Pattern[str], dict[str, set[str]], set[str]]:
    rows = _glossary_words()
    current = {plain for plain, _ in rows}
    retired: dict[str, set[str]] = {}
    contextual: set[str] = set()
    for plain, former in rows:
        if plain in {"Agent", "Helpers"} or former in _GLOSSARY_MIGRATION_NOTES:
            continue
        if former == f"{plain} (kept)":
            continue
        for name in re.split(r", (?=[A-Z])", former):
            label = name.removeprefix("Generic ").removeprefix("Cost implied by ")
            if label not in current:
                retired.setdefault(label, set()).add(plain)
                if plain in _DOC_CONTEXTUAL_ROWS:
                    contextual.add(label)
    labels = _label_alternatives(current | retired.keys())
    old = _label_alternatives(set(retired))
    return (
        re.compile(rf"(?<![\w-])(?:{labels})(?![\w-])"),
        re.compile(rf"""\s+\(\s*(?P<quote>["']?)(?P<old>{old})(?P=quote)\s*\)"""),
        retired,
        contextual,
    )


def _doc_blocks(lines: list[str]) -> Iterator[tuple[int, str]]:
    """Keep wrapped prose together while leaving headings and fences as boundaries."""
    start = 0
    block: list[str] = []
    fence = ""
    verbatim = False
    for index, line in enumerate([*lines, ""]):
        marker = _DOC_FENCE.match(line)
        if marker or not line.strip() or (not fence and _DOC_HEADING.match(line)):
            if block:
                yield start, "\n".join(block)
                block.clear()
            if marker:
                opening, info = marker.groups()
                if not fence:
                    fence = opening
                    verbatim = info in {"", "bash", "sh", "text", "json"}
                elif opening.startswith(fence) and not info:
                    fence = ""
                    verbatim = False
            elif line.strip() and not fence:
                yield index, line
        elif not verbatim:
            if not block:
                start = index
            block.append(line)


def _doc_text(match: re.Match[str]) -> str:
    markup, text = match.groups()
    if markup.startswith("`") and text.startswith(_DOC_COMMAND_PREFIXES):
        return " " * len(match[0])
    return text


def _has_document_label_context(visible: str, match: re.Match[str]) -> bool:
    before, after = visible[: match.start()], visible[match.end() :]
    return bool(
        _DOC_LABEL_BEFORE.search(before)
        or _DOC_LABEL_AFTER.match(after)
        or (_DOC_LABEL_DIRECTION.search(before) and _DOC_LABEL_END.match(after))
    )


_BOARD_GLOSSARY_HEADING = "## Words on the board"
_BOARD_GLOSSARY_HEADER = ("| Board name | Earlier wording | What it means |", "|---|---|---|")
_DASHBOARD_REFERENCE = "compass/skills/compass/reference/dashboard.md"


def _earlier_board_wording(former: str) -> str:
    if former == "Keeps current label":
        return "Same wording"
    return f"({former.removeprefix('Generic ')})"


def _mask_board_glossary_aliases(block: str) -> str:
    """Exempt agreed aliases in the Earlier wording cells, keeping the rest scannable."""
    lines = block.splitlines()
    if tuple(lines[:2]) != _BOARD_GLOSSARY_HEADER:
        return block
    glossary = dict(_glossary_words())
    for index, line in enumerate(lines[2:], start=2):
        cells = line.split("|")
        if len(cells) != 5 or cells[0].strip() or cells[-1].strip():
            break
        label, former = (cell.strip() for cell in cells[1:3])
        if label in glossary and former == _earlier_board_wording(glossary[label]):
            cells[2] = " " * len(cells[2])
            lines[index] = "|".join(cells)
    return "\n".join(lines)


def _document_vocabulary_errors(document: str, *, allow_board_glossary: bool = False) -> list[str]:
    labels, parenthetical, retired, contextual = _document_labels()
    lines = document.splitlines()
    seen_current: set[str] = set()
    used_former_names: set[str] = set()
    violations = []
    in_board_glossary = False
    for start, block in _doc_blocks(lines):
        if _DOC_HEADING.match(block):
            seen_current.clear()
            used_former_names.clear()
            in_board_glossary = allow_board_glossary and block == _BOARD_GLOSSARY_HEADING
            continue
        prose = _mask_board_glossary_aliases(block) if in_board_glossary else block
        visible = _DOC_LINE_BREAK.sub(" ", _DOC_MARKUP.sub(_doc_text, prose))
        pair_span = exempt = None
        for match in labels.finditer(visible):
            label = " ".join(match[0].split())
            if label not in retired:
                pair = parenthetical.match(visible, match.end())
                if pair:
                    old = " ".join(pair["old"].split())
                    pair_span = pair.span("old")
                    if (
                        label not in seen_current
                        and old not in used_former_names
                        and label in retired[old]
                    ):
                        exempt = pair_span
                        used_former_names.add(old)
                seen_current.add(label)
            elif match.span() != exempt and (
                label not in contextual
                or match.span() == pair_span
                or _has_document_label_context(visible, match)
            ):
                index = start + visible.count("\n", 0, match.start())
                violations.append(f"{index + 1}:{lines[index]}")
    return violations


class DocumentVocabularyTest(unittest.TestCase):
    def test_the_vocabulary_guard_keeps_the_public_documents(self) -> None:
        self.assertLessEqual(
            {
                "README.md",
                "docs/how-it-works.md",
                "docs/promise-map.md",
                "COMPATIBILITY.md",
                "HOW_TO_USE.md",
                "HOW_TO_USE_TERMINAL.md",
                "MANUAL.md",
                "SECURITY.md",
            },
            set(DOC_VOCABULARY_FILES),
        )
        self.assertLessEqual({*MOVED_GUIDES, *OTHER_GUIDES}, set(DOC_VOCABULARY_FILES))
        root = SERVER_PATH.parents[3]
        self.assertEqual(
            {p.relative_to(root).as_posix() for p in (root / "docs/security").glob("*.md")},
            set(SECURITY_PAGES),
        )
        self.assertLessEqual(set(SECURITY_PAGES), set(DOC_VOCABULARY_FILES))

    def test_a_reader_knows_the_board_warns_when_neither_opencode_table_is_readable(self) -> None:
        dashboard = (SERVER_PATH.parent / "reference" / "dashboard.md").read_text(encoding="utf-8")
        opencode = dashboard.split("opencode/opencode*.db", 1)[1].split("\n- ", 1)[0]
        self.assertNotIn("even when the board shows no warning", opencode)
        self.assertIn("the board warns you even with Work map off", opencode)

    def test_a_reader_can_find_the_saved_progress_marks_in_the_dashboard_reference(self) -> None:
        dashboard = (SERVER_PATH.parent / "reference" / "dashboard.md").read_text(encoding="utf-8")
        sessions = dashboard.split("## Session states", 1)[1].split("\n## ", 1)[0]
        for word in ("Slightly off course", "Off course", "Out of date", "Goal too vague to check"):
            self.assertIn(word, sessions)
        self.assertIn("while its evidence still matches", sessions)
        self.assertIn("The Progress check chips carry no counts.", dashboard)
        self.assertNotIn("level chips are disabled", dashboard)

    def test_the_guard_covers_every_bundled_reference(self) -> None:
        root = SERVER_PATH.parents[3]
        skill = root / "compass/skills/compass"
        shipped = (skill / "SKILL.md", *(skill / "reference").glob("*.md"))
        self.assertLessEqual(
            {path.relative_to(root).as_posix() for path in shipped}, set(DOC_VOCABULARY_FILES)
        )

    def test_retired_names_and_their_exceptions(self) -> None:
        cases: tuple[tuple[str, str, list[int]], ...] = (
            ("body", "Press Analyze drift.", [1]),
            ("short control name", "Press Analyze.", [1]),
            ("control press", "This runs at an Analyze press.", [1]),
            ("navigation", "Open the **Attention** tab.", [1]),
            ("navigation without markup", "Open Attention.", [1]),
            ("allowance", "See Capacity.", [1]),
            ("filter", "Choose the **Finished** filter tab.", [1]),
            ("state", "The session state is Idle.", [1]),
            ("project group", "Open the Active project group.", [1]),
            ("level", "The card shows the level **Medium**.", [1]),
            ("technical level", "The payload uses `medium`.", []),
            (
                "ordinary capitalized words",
                "Analyze a session. Finished reading. High contrast helps. Attention to detail.",
                [],
            ),
            ("ambiguous former name in its pair", "Open Needs you (Attention).", []),
            ("ambiguous wrong pair", "Open Goal (Attention).", [1]),
            (
                "same retirement with different labels",
                "Right now (Active now). Working now (Active now).",
                [1],
            ),
            (
                "retirement reused in another section",
                "Right now (Active now).\n\n## Count\n\nWorking now (Active now).",
                [],
            ),
            ("diagram line break", '   ```mermaid\nA["Press Analyze<br/>drift"]\n```', [2]),
            ("wrapped parenthesis", "Press **Check progress**\n(Analyze drift).", []),
            (
                "pipe in prose",
                "Press Check progress | (Analyze drift).",
                [1],
            ),
            (
                "multiple aliases in prose",
                "Press Check progress again (Analyze again, Check again).",
                [1, 1],
            ),
            ("first mention", "Press Check progress (Analyze drift).", []),
            (
                "same section",
                "Check progress (Analyze drift).\n\nCheck progress (Analyze drift).",
                [3],
            ),
            ("anchored heading", "## Intent log\n\nOpen Intent log.", [3]),
            (
                "security anchor",
                "### Analyze drift, Cancel and copied corrections\n\nPress Analyze drift.",
                [3],
            ),
            ("commands", "Use `--pause-model-calls` or `$compass drift`.", []),
            ("ordinary words", "This can pause model calls.", []),
            ("diagram", '```mermaid\nA["Press Analyze drift"]\n```', [2]),
            ("inline code", "Press `Analyze drift`.", [1]),
            ("wrapped control", "Press Analyze\ndrift.", [1]),
            ("wrapped first mention", "Press **Check progress** (Analyze\ndrift).", []),
            ("wrong label", "Open Goal (Analyze drift).", [1]),
            (
                "different sections",
                "Check progress (Analyze drift).\n\n## Again\n\nCheck progress (Analyze drift).",
                [],
            ),
            ("example", "```bash\nprintf 'Analyze drift'\n```", []),
        )
        for reason, document, expected in cases:
            with self.subTest(reason=reason):
                actual = _document_vocabulary_errors(document)
                self.assertEqual(expected, [int(error.split(":", 1)[0]) for error in actual])

    def test_only_the_glossary_table_can_repeat_known_aliases(self) -> None:
        heading = "## Words on the board\n\n"
        header = "\n".join((*_BOARD_GLOSSARY_HEADER, ""))
        rows = (
            "| Waiting on you | (Needs input, Needs you now) | A gate is open. |\n"
            "| No goal yet | (Not checked) | Add a goal. |\n"
            "| Not checked yet | (Not checked) | Check progress. |\n"
        )
        self.assertEqual(
            _document_vocabulary_errors(heading + header + rows, allow_board_glossary=True), []
        )
        for text in (
            heading + rows,
            "## Elsewhere\n\n" + header + rows,
            heading + header + rows.replace("Needs input, Needs you now", "Analyze drift"),
            heading + header + rows.replace("A gate is open.", "Press Analyze drift."),
            heading + header + rows + "\nPress Analyze drift.\n",
        ):
            with self.subTest(text=text):
                self.assertTrue(_document_vocabulary_errors(text, allow_board_glossary=True))
        self.assertTrue(_document_vocabulary_errors(heading + header + rows))

    def test_public_documents_use_the_glossary(self) -> None:
        root = SERVER_PATH.parents[3]
        for relative in DOC_VOCABULARY_FILES:
            with self.subTest(file=relative):
                document = (root / relative).read_text(encoding="utf-8")
                self.assertNotRegex(document, PUBLIC_TRACKER_TOKENS)
                if relative == _DASHBOARD_REFERENCE:
                    # The old Needs you view still ships this heading. Its own redesign
                    # updates the bundled reference and removes this occurrence.
                    heading = "Also at risk, off the session count"
                    view = (root / "frontend/src/attention/AttentionView.tsx").read_text(
                        encoding="utf-8"
                    )
                    if f">{heading}</Heading>" in view:
                        old = "\n## Needs you\n\nThe Needs you brief counts"
                        start = document.find(old)
                        legacy = f"**{heading}** holds quota pressure,"
                        if start != -1:
                            prefix, section = document[:start], document[start:]
                            document = prefix + section.replace(legacy, " " * len(legacy), 1)
                errors = _document_vocabulary_errors(
                    document, allow_board_glossary=relative == _DASHBOARD_REFERENCE
                )
                self.assertFalse(errors, "\n".join(f"{relative}:{error}" for error in errors))

    def test_cli_help_uses_the_board_words_without_tracker_references(self) -> None:
        help_text = cli.build_parser().format_help()
        self.assertNotRegex(help_text, PUBLIC_TRACKER_TOKENS)
        self.assertEqual(_document_vocabulary_errors(help_text), [])
        flat = " ".join(help_text.split())
        self.assertNotIn("finished lately", flat)
        for phrase in (
            "Check progress is pressed",
            "Is it on track?",
            "Allow Codex to run unasked checks",
            "Pause all AI use",
            "Resume AI use",
            "print a session's progress check",
            "list the sessions running now and those that ended lately",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, flat)

    def test_session_page_cards_describe_the_card_press_helper_tiles_and_project_counts(
        self,
    ) -> None:
        """The Session page's Is it on track?, Right now and Project cards, as the page draws them."""
        root = SERVER_PATH.parents[3]
        for relative in (_DASHBOARD_REFERENCE, "docs/how-it-works.md"):
            flat = " ".join((root / relative).read_text(encoding="utf-8").split())
            for phrase in (
                "pressing either starts one check",
                "no finish recorded",
                "on one step",
                "2 other sessions today · 1 working",
            ):
                with self.subTest(file=relative, phrase=phrase):
                    self.assertIn(phrase, flat)

    def test_words_on_the_board_carries_the_ruled_states_levels_and_absences(self) -> None:
        root = SERVER_PATH.parents[3]
        dashboard = (root / _DASHBOARD_REFERENCE).read_text(encoding="utf-8")
        heading = f"\n{_BOARD_GLOSSARY_HEADING}\n"
        self.assertIn(heading, dashboard)
        table = dashboard.split(heading, 1)[1].split("\n## ", 1)[0]
        # The session card uses Can't tell for unreadable stores and failed checks as well
        # as the goal-only reading described in Help.
        expected_meanings = {
            "Working": "The agent is working.",
            "Waiting on you": "The session needs your input or approval to continue.",
            "Quiet": "The agent finished its turn and is waiting for your next message.",
            "Ended": "The session reported that it ended.",
            "Worth a look": (
                "A flag for a session that may need a closer look, "
                "such as one that ended with uncommitted work."
            ),
            "State not known": (
                "The dashed-circle tile. It shows on every row whose state Compass cannot name "
                "as Working, Waiting on you, Quiet or Ended: the agent reports idle but Compass "
                "saw no finished turn, the agent publishes no state, or the row waits on a child "
                "whose own state is not known."
            ),
            "Idle, no finished turn seen": (
                "The agent reports idle without a recorded turn stop. A scan-only "
                "row shows its scanning line instead."
            ),
            "State not published": "The text line beside that tile when the agent publishes no state.",
            "Waiting on child": "Compass has evidence that a linked child is still working.",
            "Read by scanning: no turn end can be observed here": (
                "A scan reports activity without evidence of whether the turn ended."
            ),
            "On track": "No departure found in what Compass read",
            "Slightly off course": "Some work wandered from the goal.",
            "Off course": "The work no longer serves the goal.",
            "Way off course": "The work has gone far from the goal.",
            "No goal yet": "Open the session and add a goal there to give Compass something to read against.",
            "Not checked yet": "Check progress to ask Compass to read the record against the goal.",
            "Too early to tell": (
                "The session has recorded too little for a reading. Its next step is to let the "
                "session do more work, then check progress again."
            ),
            "Can't tell": (
                "Compass couldn't establish progress. The card gives the reason, such as an "
                "unreadable saved check, a failed check or too little evidence, and one next "
                "step with the control that does it: answer a later direction, edit the goal, "
                "add a line, change the Prompt size limit, run a check, name a recorded result in "
                "the goal, ask the agent to continue or check progress again. "
                "Where nothing you can do would help, it says so. Where the model leans one way "
                'on a line it could not settle, the line also says "Leaning: in line with your '
                'goal · low confidence" or "Leaning: away from your goal · low confidence", '
                "and the card repeats it only when every line is Can't tell and leans the same "
                "way. A lean sets no level and offers no Steer back."
            ),
            "Goal too vague to check": (
                "Say what should be true when the work is done. Edit goal is beside it."
            ),
            "Out of date": (
                "The earlier reading no longer describes the evidence Compass can use. When only "
                "newer work made it so, the session page keeps its level as Earlier level, with "
                "the time it was read."
            ),
        }
        glossary = dict(_glossary_words())
        expected_names = [
            (word, _earlier_board_wording(glossary[word])) for word in expected_meanings
        ]
        rows = [
            tuple(cell.strip() for cell in line.split("|")[1:-1])
            for line in table.splitlines()
            if line.startswith("|")
        ]
        self.assertEqual(
            rows[:2], [("Board name", "Earlier wording", "What it means"), ("---", "---", "---")]
        )
        self.assertEqual([(word, former) for word, former, _ in rows[2:]], expected_names)
        for word, _, meaning in rows[2:]:
            with self.subTest(word=word):
                self.assertEqual(meaning, expected_meanings[word])


class DocumentationMatchesCodeTest(unittest.TestCase):
    """Reviewers found documentation describing behaviour the code no longer
    had, twice. These assert the claims against the implementation."""

    SKILL = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            SERVER_PATH.parent / "SKILL.md",
            *sorted((SERVER_PATH.parent / "reference").glob("*.md")),
        )
    )

    def posix_roots(self) -> dict[str, list[str]]:
        roots: dict[str, list[str]] = runtime_config.resolve_store_roots(
            platform_name="darwin", environ={}, home="/HOME"
        )
        return roots

    def test_a_reader_can_find_the_owner_of_each_plan_module(self) -> None:
        architecture = (SERVER_PATH.parents[3] / "docs/design-runtime-architecture.md").read_text(
            encoding="utf-8"
        )
        modules = (SERVER_PATH.parent / "compass_runtime" / "plan").glob("*.py")
        missing = sorted(
            module.name for module in modules if f"| `plan/{module.name}` |" not in architecture
        )
        self.assertEqual([], missing)

    def test_plan_tracker_inventory_describes_every_supported_selector(self) -> None:
        architecture = (SERVER_PATH.parents[3] / "docs/design-runtime-architecture.md").read_text(
            encoding="utf-8"
        )
        row = next(
            line
            for line in architecture.splitlines()
            if line.startswith("| `plan/tracker_source.py`")
        )
        github = {"provider": "github", "repo": "orchard/trees", "number": 7}
        workspace = {
            "provider": "linear",
            "workspace": "orchard-labs",
            "project": "Orchard Inventory",
        }
        cases = (
            ({**github, "kind": "milestone"}, "GitHub", "milestone"),
            ({**github, "kind": "parent-issue"}, "GitHub", "parent issue"),
            (
                {
                    "provider": "github",
                    "kind": "project",
                    "owner": "orchard",
                    "number": 7,
                    "status_field": "SAMPLE",
                    "words": {"Done": "done"},
                },
                "GitHub",
                "Projects v2 project",
            ),
            ({**workspace, "kind": "project"}, "Linear", "project"),
            (
                {**workspace, "kind": "milestone", "milestone": "Spring Survey"},
                "Linear",
                "milestone",
            ),
        )
        admitted = tracker_source.declarations([case[0] for case in cases])
        for source, (_, provider, selector) in zip(admitted, cases, strict=True):
            with self.subTest(provider=source.provider, kind=source.kind):
                self.assertIn(selector, row.partition(f"{provider} selectors")[2].partition(".")[0])

    def test_intent_card_docs_do_not_describe_the_old_card(self) -> None:
        # The Intent card moved How Intent and drift works and Clear into its More menu
        # and draws Add a line, Remove, Save intent and Undo changes from the first view.
        root = SERVER_PATH.parents[3]
        stale = (
            "How Intent and drift works` button",
            "How Intent and drift works button",
            "appears after a goal edit",
            "Under the save, the Intent card holds the goal's",
            "`Remove` and `Add a line` appear",
        )
        for relative in (
            "compass/skills/compass/SKILL.md",
            "compass/skills/compass/reference/dashboard.md",
            "compass/skills/compass/reference/intent-and-drift.md",
            "docs/promise-map.md",
            "docs/design-reader-state.md",
            "README.md",
        ):
            text = (root / relative).read_text(encoding="utf-8")
            for phrase in stale:
                self.assertNotIn(phrase, text, relative)
        reader_state = (root / "docs" / "design-reader-state.md").read_text(encoding="utf-8")
        self.assertIn("Moved to Discard everything", reader_state)

    def test_what_a_goal_with_no_outcome_line_reads_is_the_pages(self) -> None:
        # A goal alone is read for its own end state, or refused as too vague (owner, 2026-10-22). The
        # how-to on the page, the skill and the promise map say it in the same words, and none of them
        # says an outcome line is needed for a level, as the 2026-10-21 wording did.
        root = SERVER_PATH.parents[3]
        for relative in (
            "compass/skills/compass/reference/dashboard.md",
            "docs/promise-map.md",
            "frontend/src/intent/HowTo.tsx",
        ):
            text = " ".join((root / relative).read_text(encoding="utf-8").split())
            with self.subTest(relative=relative):
                self.assertNotIn("is normal until you add an expected outcome line", text)
                self.assertNotIn("unless your goal departs", text)
                self.assertRegex(
                    text,
                    r"(?i)no outcome line, Compass reads your goal's end state"
                    r"[;.] a goal too vague to read is\s+refused",
                )
        for relative in (
            "README.md",
            "docs/promise-map.md",
            "compass/skills/compass/SKILL.md",
            "compass/skills/compass/reference/dashboard.md",
            "compass/skills/compass/reference/intent-and-drift.md",
        ):
            text = " ".join((root / relative).read_text(encoding="utf-8").split())
            with self.subTest(relative=relative, sentence="needed"):
                self.assertNotIn("why an expected outcome line is needed for a drift level", text)

    def test_documented_store_paths_are_the_ones_searched(self) -> None:
        # Every "~/..." path in the data-source list must be a real default.
        # ".claude/settings" (the user's own hook config) and ".compass" (Compass's
        # own state and log directory) are not harness stores, so the store-root
        # assertion below does not apply to them.
        excluded_prefixes = (".claude/settings", ".compass")
        documented = {
            "~/" + match
            for match in re.findall(r"`~/([\w./*<>-]+?)[`/]", self.SKILL)
            if not match.startswith(excluded_prefixes)
        }
        searched = {
            root.replace("/HOME", "~") for roots in self.posix_roots().values() for root in roots
        }
        for path in sorted(documented):
            with self.subTest(documented=path):
                self.assertTrue(
                    any(
                        root.startswith(path.rstrip("/")) or path.startswith(root)
                        for root in searched
                    ),
                    f"SKILL.md documents {path} but nothing searches it: {sorted(searched)}",
                )

    def test_documented_env_overrides_are_the_ones_honoured(self) -> None:
        documented = {
            name
            for name in (
                "CLAUDE_CONFIG_DIR",
                "CODEX_HOME",
                "GEMINI_CLI_HOME",
                "COPILOT_HOME",
                "PI_CODING_AGENT_DIR",
                "PI_CODING_AGENT_SESSION_DIR",
                "KILO_DB",
                "KIMI_CODE_HOME",
                "QWEN_HOME",
                "QWEN_RUNTIME_DIR",
            )
            if f"`{name}`" in self.SKILL
        }
        self.assertEqual(set(runtime_config.STORE_ENV_VARS), documented)
        # And each one actually redirects its store.
        for name, key, expected in (
            ("CLAUDE_CONFIG_DIR", "claude.projects", "/opt/x/projects"),
            ("CODEX_HOME", "codex.sessions", "/opt/x/sessions"),
            ("GEMINI_CLI_HOME", "gemini.tmp", "/opt/x/.gemini/tmp"),
            ("COPILOT_HOME", "copilot.root", "/opt/x"),
            ("PI_CODING_AGENT_DIR", "pi.sessions", "/opt/x/sessions"),
            ("PI_CODING_AGENT_SESSION_DIR", "pi.sessions", "/opt/x"),
            ("KIMI_CODE_HOME", "kimi.sessions", "/opt/x/sessions"),
            ("QWEN_HOME", "qwen.projects", "/opt/x/projects"),
        ):
            with self.subTest(env=name):
                roots = runtime_config.resolve_store_roots(
                    platform_name="linux", environ={name: "/opt/x"}, home="/HOME"
                )
                self.assertEqual([expected], roots[key])
        # KILO_DB adds a file rather than moving the store: Desktop keeps the default.
        roots = runtime_config.resolve_store_roots(
            platform_name="linux", environ={"KILO_DB": "/opt/x.db"}, home="/HOME"
        )
        self.assertEqual(["/opt/x.db", "/HOME/.local/share/kilo/kilo.db"], roots["kilo.db"])
        # QWEN_RUNTIME_DIR adds one too: sessions from before it was set stay where they were.
        roots = runtime_config.resolve_store_roots(
            platform_name="linux", environ={"QWEN_RUNTIME_DIR": "/opt/x"}, home="/HOME"
        )
        self.assertEqual(["/opt/x/projects", "/HOME/.qwen/projects"], roots["qwen.projects"])

    def test_the_documented_python_floor_matches_the_tooling(self) -> None:
        self.assertIn("Python 3.12+", self.SKILL)
        pyproject = (SERVER_PATH.parents[3] / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('python_version = "3.12"', pyproject)
        self.assertIn('target-version = "py312"', pyproject)

    def test_documented_urls_use_the_address_the_server_binds(self) -> None:
        # The listener is IPv4-only, so "localhost" can resolve to ::1 and fail.
        self.assertNotIn("http://localhost:4553", self.SKILL)
        self.assertIn("http://127.0.0.1:4553", self.SKILL)


class DocumentedCaptureFiguresTest(unittest.TestCase):
    """Prose that cites a capture file must still agree with the file.

    Four claims had drifted from the captures they name: a session count that
    was never five, a vocabulary comment saying every member was seen firing,
    and an "unobserved" its own paragraph refuted. A count stated in prose is
    checkable against the file it came from, so these check it.
    """

    ROOT = SERVER_PATH.parents[3]
    CAPTURES = ROOT / "docs" / "captures"
    NUMBERS: ClassVar[dict[int, str]] = {
        1: "one",
        2: "two",
        3: "three",
        4: "four",
        5: "five",
        6: "six",
    }

    @staticmethod
    def _every_pair(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        """A JSON object with every pair kept, duplicates included.

        `json.loads` keeps the LAST value for a duplicate key and the discarded
        one never becomes a node in the walk, so a record carrying
        `{"record": "…", "record": "<a label>"}` passed the vocabulary check
        with the label sitting in the committed bytes. Verified as a defeat
        before this existed. The displaced value is parked under a slot named
        after the key it lost, which no vocabulary classifies, so a duplicate
        key fails the walk instead of hiding inside it. Last-wins is preserved
        for every other assertion, which reads these records as plain dicts.
        """
        out: dict[str, Any] = {}
        for key, value in pairs:
            if key in out:
                out[f"{key} <duplicate {len(out)}>"] = out[key]
            out[key] = value
        return out

    @classmethod
    def records(cls, path: Path) -> list[dict[str, Any]]:
        lines = path.read_text(encoding="utf-8").splitlines()
        return [
            json.loads(line, object_pairs_hook=cls._every_pair) for line in lines if line.strip()
        ]

    @staticmethod
    def unwrapped(relative: str) -> str:
        source = DocumentedCaptureFiguresTest.ROOT / relative
        return " ".join(source.read_text(encoding="utf-8").split())

    def test_the_documented_gemini_session_count_is_the_one_in_the_capture(self) -> None:
        # The hooks capture is the only Gemini file carrying a session marker,
        # so it is the only one that can settle the count the adapters cite.
        sessions = {
            record["session"]
            for record in self.records(self.CAPTURES / "gemini" / "hooks-0.53.1-macos.jsonl")
        }
        claim = f"Measured from {self.NUMBERS[len(sessions)]} real 0.53.1 sessions"
        for relative in (
            "compass/skills/compass/event_hook.py",
            "compass-gemini/hooks/event_hook.py",
            "compass-droid/hooks/event_hook.py",
        ):
            with self.subTest(source=relative):
                self.assertIn(claim, self.unwrapped(relative))

    def test_the_gemini_identity_capture_cannot_count_its_own_sessions(self) -> None:
        # `events.py` said five sessions. The file holds five verdict records
        # and no session marker at all, so it cannot say how many sessions
        # wrote them; the comment states the record count instead.
        records = self.records(self.CAPTURES / "gemini" / "identity-0.53.1-macos.jsonl")
        self.assertTrue(all("session" not in record for record in records))
        self.assertTrue(
            all(
                record["id_verdicts"]["session_id"]["equals_store_line1_sessionId"]
                for record in records
            )
        )
        claim = f"in {self.NUMBERS[len(records)]} recorded verdicts"
        self.assertIn(claim, self.unwrapped("compass/skills/compass/compass_runtime/events.py"))

    def test_an_unfired_gemini_event_is_named_beside_the_vocabulary(self) -> None:
        # The allowlist is the documented vocabulary, which is wider than the
        # measured one. A member that never fired has to be called out where
        # the set is declared, or the comment claims evidence it does not have.
        fired = {
            record["event"]
            for record in self.records(self.CAPTURES / "gemini" / "hooks-0.53.1-macos.jsonl")
        }
        source = (self.ROOT / "scripts" / "validate_plugins.py").read_text(encoding="utf-8")
        entry = source.split('/hooks/hooks.json": (\n        "gemini",', 1)[1]
        comment, names = entry.split("frozenset(", 1)
        declared = set(re.findall(r'"(\w+)"', names.split("}", 1)[0]))
        self.assertIn("SessionStart", declared)
        for name in sorted(declared - fired):
            with self.subTest(never_fired=name):
                self.assertIn(name, comment)

    # Globs rather than filenames. Both recorders are versioned in their own
    # names, so a re-record at a new harness build or a second drive lands
    # beside the file it supersedes -- and a hardcoded tuple then walks the old
    # one and nothing else, which is the same "read one of two files" defeat
    # this oracle was rewritten to close.
    REGISTRY_GLOB = "claude/team-registry-*.jsonl"
    DRIVE_GLOB = "claude/teammate-board-drive-*.jsonl"
    # Both DRC-4344 stores hold operator text, so the shapes-never-values rule
    # is checked over every file either recorder has written.
    TEAMMATE_CAPTURE_GLOBS: ClassVar[tuple[str, ...]] = (REGISTRY_GLOB, DRIVE_GLOB)

    # A POSITIVE vocabulary, and it has to be one. The first version of this
    # check bounded strings at 64 characters, which was defeatable six ways: it
    # walked values and never keys, it exempted two containers, and the bound sat
    # ABOVE the text it guarded, since the labels these files must not carry are
    # `agentName` values and workflow identifiers and the harness caps its own
    # names at 64. A structural rule fails for the same reason -- a workflow
    # identifier is shaped exactly like a field name. So every string in these
    # files, key or value, at any depth, must be a member of one of the sets
    # below or match one of the patterns. A string nobody has classified fails,
    # which is the only form of this check that a label cannot walk through.
    _SCHEMA_KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            # The keys the two recorders write.
            "format",
            "harness",
            "os",
            "at",
            "record",
            "claude_version",
            "registry",
            "registry_mtime_age_days",
            "top_level_keys",
            "member_fields",
            "member_count",
            "members",
            "backendType",
            "isActive",
            "isActive_present",
            "joinedAt_type",
            "older_registry_fields",
            "newer_registry_fields",
            "added",
            "removed",
            "added_fields_the_runtime_reads",
            "added_fields_deliberately_unread",
            "layout",
            "session",
            "record_types_in_order",
            "first_timestamped_record_index",
            "header_fields",
            "files",
            "first_timestamped_record_index_per_file",
            "reads_at_index_zero",
            "verdict",
            "arm",
            "lead",
            "element_key_sets",
            "element_keys_uniform",
            "published_total",
            "published_with_a_measured_start",
            "published_with_a_null_start",
            "direct_children",
            "grandchildren",
            "grandchildren_active",
            "distinct_parents_named",
            "active_true",
            "active_false",
            "active_null",
            "state",
            "state_detail_shape",
            "state_detail_subagent_count",
            "chrome_running_subagents",
            "chrome_published_subagents",
            "registered_members",
            "before_published",
            "before_with_a_measured_start",
            "before_grandchildren_reachable",
            "after_published",
            "after_with_a_measured_start",
            "after_grandchildren_reachable",
            "after_distinct_parents_named",
            "grandchildren_active_while_running",
            "grandchildren_present_after_they_stopped",
            "grandchildren_active_after_they_stopped",
            "state_detail_counts_grandchildren",
            "ac4_state_fields_moved_old_vs_new",
            "ac4_sessions_compared",
            "state_detail_counts_only_direct_children",
            "a_quiet_teammate_reads_inactive_while_its_own_worker_runs",
            "state_may_lag_a_demoted_child_by_seconds",
        }
    )
    _HARNESS_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            # Field names read out of the harness's own stores. A new harness build
            # that adds one fails this check until somebody classifies it, which is
            # the behaviour an evidence file wants.
            "agentId",
            "agentName",
            "agentSetting",
            "agentType",
            "apiBlockIndex",
            "attributionAgent",
            "attributionPlugin",
            "attributionSkill",
            "color",
            "createdAt",
            "cwd",
            "effort",
            "entrypoint",
            "gitBranch",
            "isSidechain",
            "isSnapshotUpdate",
            "joinedAt",
            "leadAgentId",
            "leadSessionId",
            "leafUuid",
            "members",
            "message",
            "messageId",
            "model",
            "name",
            "parentUuid",
            "permissionMode",
            "planModeRequired",
            "prompt",
            "requestId",
            "sessionId",
            "session_id",
            "snapshot",
            "sourceToolAssistantUUID",
            "started_at",
            "subscriptions",
            "teamName",
            "timestamp",
            "tmuxPaneId",
            "toolUseResult",
            "type",
            "userType",
            "uuid",
            "version",
            "active",
            "parent",
        }
    )
    _HARNESS_TOKENS: ClassVar[frozenset[str]] = frozenset(
        {
            # Closed vocabularies the harness or the recorder picks from, never text
            # a person wrote. Same class as `tool` and `notification_type` in the
            # captures README.
            "agent-setting",
            "mode",
            "permission-mode",
            "user",
            "assistant",
            "attachment",
            "atis",
            "atis-latch",
            "last-prompt",
            "file-history-snapshot",
            "in-process",
            "tmux",
            "claude",
            "darwin",
            "working",
            "team_registry_shape",
            "registry_field_drift",
            "transcript_header_shape",
            "first_timestamp_index_verdict",
            "board_drive_arm",
            "board_drive_verdict",
            "top_level",
            "legacy_subagents",
            "positive",
            "negative",
            "control_before",
        }
    )
    _RECORDER_SENTENCES: ClassVar[frozenset[str]] = frozenset(
        {
            # Composed by the recorder from a measurement, not copied from a store.
            "a one-line read finds the start stamp",
            "a one-line read misses the start stamp",
            "running N subagents",
        }
    )
    _PATTERNS: ClassVar[tuple[re.Pattern[str], ...]] = (
        re.compile(r"^(?:null|bool|int|float|string|list|object|unknown)$"),  # type names
        re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"),  # ISO stamp
        re.compile(r"^[0-9a-f]{8}$"),  # an 8-char session prefix, the README's allowance
        re.compile(r"^[0-9a-f]{12}$"),  # a salted digest
        re.compile(r"^\d+\.\d+\.\d+$"),  # a harness version
        re.compile(r"^agent-[0-9a-f]{2}$"),  # a legacy subagent filename prefix
    )
    FORBIDDEN: ClassVar[frozenset[str]] = frozenset({"prompt", "message"})

    @classmethod
    def strings(cls, node: Any, trail: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], str]]:
        """Every string in the record, KEYS INCLUDED.

        Walking values alone was the hole: a key is a string a recorder chose to
        write and is exactly as capable of carrying a label as a value is.
        """
        if isinstance(node, dict):
            out: list[tuple[tuple[str, ...], str]] = []
            for key, value in node.items():
                out.append(((*trail, "<key>"), str(key)))
                out += cls.strings(value, (*trail, str(key)))
            return out
        if isinstance(node, list):
            return [pair for value in node for pair in cls.strings(value, trail)]
        return [(trail, node)] if isinstance(node, str) else []

    @classmethod
    def classified(cls, text: str) -> bool:
        if (
            text in cls._SCHEMA_KEYS
            or text in cls._HARNESS_FIELDS
            or text in cls._HARNESS_TOKENS
            or text in cls._RECORDER_SENTENCES
        ):
            return True
        return any(pattern.match(text) for pattern in cls._PATTERNS)

    def matching(self, pattern: str) -> list[Path]:
        found = sorted(self.CAPTURES.glob(pattern))
        self.assertTrue(found, f"{pattern} must match at least one capture")
        return found

    def registry_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for path in self.matching(self.REGISTRY_GLOB):
            found = self.records(path)
            self.assertTrue(found, f"{path.name} must not be empty")
            records += found
        return records

    def teammate_capture_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for pattern in self.TEAMMATE_CAPTURE_GLOBS:
            for path in self.matching(pattern):
                found = self.records(path)
                self.assertTrue(found, f"{path.name} must not be empty")
                records += found
        return records

    def test_every_string_in_a_teammate_capture_is_classified(self) -> None:
        # The whole privacy rule for these two files, in one assertion over both.
        # Falsified by: any string a recorder puts in either file that nobody has
        # classified -- an `agentName`, a workflow identifier, a description, a
        # path. A label cannot pass this the way it passed a length bound.
        unclassified = sorted(
            {
                text
                for record in self.teammate_capture_records()
                for _trail, text in self.strings(record)
                if not self.classified(text)
            }
        )
        self.assertEqual([], unclassified, "unclassified strings in a capture file")

    def test_a_teammate_captures_field_shapes_hold_only_type_names(self) -> None:
        # A field map may say what type a field holds and never what it held.
        # Falsified by: a shape map whose value is content rather than a type.
        types = {"null", "bool", "int", "float", "string", "list", "object", "unknown"}
        for record in self.teammate_capture_records():
            for name in ("member_fields", "header_fields"):
                for field, declared in (record.get(name) or {}).items():
                    self.assertLessEqual(
                        set(declared), types, f"{name}[{field}] must hold type names"
                    )

    def test_a_teammate_capture_names_a_forbidden_field_without_reading_it(self) -> None:
        # `prompt` and `message` may be named and never valued. Named `prompt`
        # must be, or the capture does not evidence the field the runtime refuses
        # to read.
        # Falsified by: a key called `prompt` holding a string, or dropping it
        # from the drift record.
        shape_maps = ("member_fields", "header_fields")
        name_lists = (
            "added",
            "removed",
            "top_level_keys",
            "older_registry_fields",
            "newer_registry_fields",
            "added_fields_the_runtime_reads",
            "added_fields_deliberately_unread",
        )
        for record in self.teammate_capture_records():
            for trail, value in self.strings(record):
                declared = bool(trail) and (trail[0] in shape_maps or trail[-1] in name_lists)
                if declared or (trail and trail[-1] == "<key>"):
                    continue
                self.assertNotIn(
                    trail[-1] if trail else "",
                    self.FORBIDDEN,
                    f"{'.'.join(trail)} records that field's value",
                )
                self.assertNotIn(value.strip().lower(), self.FORBIDDEN, f"{'.'.join(trail)}")
        drift = [r for r in self.registry_records() if r["record"] == "registry_field_drift"]
        self.assertTrue(drift, "the capture must record the registry's field drift")
        for record in drift:
            self.assertIn("prompt", record["added"])
            self.assertIn("prompt", record["added_fields_deliberately_unread"])
            self.assertNotIn("prompt", record["added_fields_the_runtime_reads"])

    def test_the_team_registry_capture_settles_the_start_stamp_index(self) -> None:
        # DRC-4344's first gap in one figure, and it must come from the file
        # rather than the code: a top-level transcript's first timestamped record
        # is not record 0, and a legacy subagent's is.
        # Falsified by: a capture whose two layouts agree, which would mean the
        # asymmetry the fix rests on was never measured.
        verdicts = {
            record["layout"]: record
            for record in self.registry_records()
            if record["record"] == "first_timestamp_index_verdict"
        }
        self.assertEqual({"top_level", "legacy_subagents"}, set(verdicts))
        top, legacy = verdicts["top_level"], verdicts["legacy_subagents"]
        self.assertEqual(0, top["reads_at_index_zero"], "no top-level file stamps record 0")
        self.assertEqual(
            legacy["files"], legacy["reads_at_index_zero"], "every legacy file stamps record 0"
        )
        self.assertNotEqual(top["verdict"], legacy["verdict"])

    _PERSONAL_PATH_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"(?:/Users/|/home/|[A-Za-z]:[/\\]Users[/\\])", re.IGNORECASE
    )
    _EMAIL_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"
    )

    @classmethod
    def find_privacy_violations(
        cls, records: list[dict[str, Any]]
    ) -> list[tuple[int, tuple[str, ...], str]]:
        """Scan parsed JSONL records for personal path or email violations.

        Returns a list of (row_1_indexed, safe_trail, violation_kind).
        The actual offending string is NEVER included in the returned tuple
        to prevent diagnostic leakage.
        """
        violations: list[tuple[int, tuple[str, ...], str]] = []
        for row_idx, record in enumerate(records, start=1):
            for trail, text in cls.strings(record):
                kind: str | None = None
                if cls._PERSONAL_PATH_RE.search(text):
                    kind = "personal path detected"
                elif cls._EMAIL_RE.search(text):
                    kind = "email address detected"
                if kind is not None:
                    safe_trail = tuple(
                        "<sensitive-key>"
                        if (cls._PERSONAL_PATH_RE.search(elem) or cls._EMAIL_RE.search(elem))
                        else elem
                        for elem in trail
                    )
                    violations.append((row_idx, safe_trail, kind))
        return violations

    def test_every_capture_file_satisfies_corpus_privacy_contract(self) -> None:
        # Every committed docs/captures/**/*.jsonl record is checked, including
        # nested strings, string keys and duplicate-key values. Rejects captured
        # personal paths, email addresses, and prompt/tool text without echoing
        # the rejected values in diagnostic output.
        capture_paths = sorted(self.CAPTURES.glob("**/*.jsonl"))
        self.assertTrue(capture_paths, "must find capture files in docs/captures")
        all_violations: list[str] = []
        for path in capture_paths:
            rel = path.relative_to(self.ROOT)
            records = self.records(path)
            for row_idx, trail, kind in self.find_privacy_violations(records):
                all_violations.append(f"{rel}:{row_idx} at {'.'.join(trail)}: {kind}")
        self.assertEqual([], all_violations, "corpus capture files contain privacy violations")

    def test_corpus_privacy_assertion_rejects_synthetic_violations_without_echoing_content(
        self,
    ) -> None:
        synthetic_path = "/Users/secretuser/private_project/secret_file.txt"
        synthetic_email = "confidential_agent@example.com"

        # 1. Nested value carrying an absolute personal path
        records_nested_val = [json.loads(json.dumps({"outer": {"inner": synthetic_path}}))]
        v_val = self.find_privacy_violations(records_nested_val)
        self.assertEqual(1, len(v_val))
        self.assertEqual((1, ("outer", "inner"), "personal path detected"), v_val[0])

        # 2. Key carrying an absolute personal path
        records_key = [json.loads(json.dumps({synthetic_path: "clean_value"}))]
        v_key = self.find_privacy_violations(records_key)
        self.assertTrue(any("personal path detected" in v[2] for v in v_key))

        # 3. Duplicate key whose displaced value carried an absolute personal path
        dup_json = f'{{"path": "{synthetic_path}", "path": "safe"}}'
        records_dup = [json.loads(dup_json, object_pairs_hook=self._every_pair)]
        v_dup = self.find_privacy_violations(records_dup)
        self.assertTrue(any("personal path detected" in v[2] for v in v_dup))

        # 4. Email address
        records_email = [json.loads(json.dumps({"author": synthetic_email}))]
        v_email = self.find_privacy_violations(records_email)
        self.assertEqual(1, len(v_email))
        self.assertEqual((1, ("author",), "email address detected"), v_email[0])

        # 5. Permitted vocabulary control passes
        permitted = [
            json.loads(
                json.dumps(
                    {
                        "format": 2,
                        "harness": "codex",
                        "event": "Notification",
                        "notification_type": "permission_prompt",
                        "tool": "Bash",
                    }
                )
            )
        ]
        self.assertEqual([], self.find_privacy_violations(permitted))

        # 6. Verify that formatted reports do not echo sensitive strings
        formatted_reports = [
            f"file.jsonl:{row_idx} at {'.'.join(trail)}: {kind}"
            for row_idx, trail, kind in v_val + v_key + v_dup + v_email
        ]
        for report in formatted_reports:
            self.assertNotIn(synthetic_path, report)
            self.assertNotIn(synthetic_email, report)

    def test_the_capture_files_table_is_one_block(self) -> None:
        # Two rows were left stranded below the prose that follows the table,
        # and every capture PR adds its row by copying the one above it, so a
        # split table hands the next author a broken precedent.
        lines = (self.CAPTURES / "README.md").read_text(encoding="utf-8").splitlines()
        rows = [number for number, line in enumerate(lines) if line.startswith("| `")]
        self.assertEqual(list(range(rows[0], rows[0] + len(rows))), rows)

    def test_a_post_turn_idle_push_carries_an_id_in_the_antigravity_capture(self) -> None:
        # `statusline_hook.py` called this unobserved. One of its two arms ended
        # on exactly such a push: `idle`, after `working`, carrying an id. The
        # prose states the id's width and that it named a real db, so the filter
        # reads those two verdict fields rather than the dict's truthiness -- a
        # re-recorded capture carrying `{"len": 12, "matches_a_db_stem": false}`
        # would otherwise leave this green while the sentence went false.
        arms: dict[str, list[dict[str, Any]]] = {}
        for record in self.records(self.CAPTURES / "antigravity" / "statusline-macos.jsonl"):
            arms.setdefault(record["capture"], []).append(record)
        ended_idle_with_id = []
        for arm, pushes in arms.items():
            verdict = pushes[-1]["id_verdicts"]["conversation_id"] or {}
            if (
                pushes[-1]["agent_state"] == "idle"
                and verdict.get("len") == 36
                and verdict.get("matches_a_db_stem")
                and any(push["agent_state"] == "working" for push in pushes[:-1])
            ):
                ended_idle_with_id.append(arm)
        self.assertEqual(2, len(arms))
        claim = f"{self.NUMBERS[len(ended_idle_with_id)].capitalize()} of the two arms"
        # Both the shipped adapter and the durable design record state this. A
        # correction that lands in one leaves the repository contradicting
        # itself, which is the drift DRC-4193 exists to close.
        for relative in (
            "compass/skills/compass/statusline_hook.py",
            "docs/design-event-driven-observation.md",
        ):
            with self.subTest(source=relative):
                self.assertIn(claim, self.unwrapped(relative))


class EventEnvelopeEnumerationTest(unittest.TestCase):
    """Every prose count of the envelope, held to the sets those counts describe.

    Both SECURITY.md enumerations had drifted, silently, because nothing read the
    prose and the code together: the document said the envelope carries "the nine
    permitted fields" after `ALLOWED_FIELDS` reached twelve (the three `tmux_*`
    members arrived with DRC-4017), and it named six writable overlay fields
    while `PATCHABLE` held eight. A number in prose is a claim about a set, and
    an unchecked claim is how the security contract comes to describe a narrower
    system than the one that shipped — which is the direction that matters here.

    `config.py` is checked here too, and it is why: reading SECURITY.md alone let
    a third copy of the same stale nine survive the pass that fixed the other
    two. The cap it justifies is a security bound, so its stated reason is worth
    the same guard as the contract's.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("SECURITY.md")
    FLAT: ClassVar[str] = re.sub(r"\s+", " ", SECURITY)
    NUMBER_WORDS: ClassVar[dict[int, str]] = {
        6: "six",
        7: "seven",
        8: "eight",
        9: "nine",
        10: "ten",
        11: "eleven",
        12: "twelve",
        13: "thirteen",
        14: "fourteen",
        15: "fifteen",
    }

    def test_the_documented_envelope_width_is_the_allowlist_the_code_enforces(self) -> None:
        word = self.NUMBER_WORDS[len(runtime_events.ALLOWED_FIELDS)]
        self.assertIn(f"builds the {word} permitted fields one at a time", self.FLAT)

    def test_the_body_caps_stated_reason_is_the_allowlist_the_code_enforces(self) -> None:
        # `event_body_cap_bytes` is justified by the envelope's width, so a stale
        # width there is a security bound resting on a number that is no longer
        # true.
        word = self.NUMBER_WORDS[len(runtime_events.ALLOWED_FIELDS)]
        source = (SERVER_PATH.parent / "compass_runtime" / "config.py").read_text(encoding="utf-8")
        self.assertIn(f"envelope is {word} short fields", " ".join(source.split()))

    def test_the_documented_overlay_writes_are_exactly_the_patchable_set(self) -> None:
        # Set equality against the backticked names in that one sentence, which is
        # why the sentence names every field rather than glossing one as "the
        # acquisition marker": a prose alias is a name this test cannot check.
        match = re.search(r"it can only write these (\w+) fields: (.*?)\. `--no-events`", self.FLAT)
        assert match is not None, "SECURITY.md no longer enumerates the overlay writes"
        self.assertEqual(self.NUMBER_WORDS[len(runtime_events.PATCHABLE)], match.group(1))
        self.assertEqual(
            set(runtime_events.PATCHABLE),
            set(re.findall(r"`([a-z_]+)`", match.group(2))),
        )


class PublishedTextCarrierEnumerationTest(unittest.TestCase):
    """The published-prompt-text list, held to the fields the sweep actually redacts.

    The list read as exhaustive and was not. It named five things — a session
    title, "the line beneath it", `last_prompt`, the observer goal and a Codex
    title — while `board_rows` redacts seven raw carriers, four of them nested in
    `tasks` and `subagents`, and `board_rows`'s own table comment records that
    `state_detail` and `subagents[].name` were each forgotten once already. So
    the count in prose was a claim about a set that nothing read.

    "The line beneath it" is gone from both copies for the reason
    `EventEnvelopeEnumerationTest` gives for not glossing the acquisition
    marker: a prose alias is a name no test can check. It resolved to
    `state_detail`, and the phrase was defined nowhere in the repository.

    Keyed on `_RAW_ROW_TEXT` and `_RAW_NESTED_TEXT` rather than on the producing
    sites, which #295 already pinned in
    `IrreversibleActionsContractDocumentationTest`. Nested keys are compared as
    `field[].key`, the spelling the prose uses, so a key that moves between the
    two lists cannot satisfy the other one's entry.

    Both copies are checked because they had already drifted apart: a fix that
    lands in one place leaves the other contradicting it, which is worse than the
    original understatement.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/local-state.md")
    # The canonical copy, sliced, so the history section's copy cannot satisfy an
    # assertion made about this one.
    SECTION = _flat_section(SECURITY, "## Published text (credential redaction)")
    HISTORY = _flat_section(SECURITY, "## Local history (the session history store)")
    NUMBER_WORDS: ClassVar[dict[int, str]] = {
        5: "five",
        6: "six",
        7: "seven",
        8: "eight",
        9: "nine",
        11: "eleven",
        10: "ten",
        12: "twelve",
    }
    # Terminated on a period FOLLOWED BY A SPACE, because `tasks[].subject`
    # carries a period of its own and a bare `\.` stops inside the first entry.
    CLAUSE: ClassVar[str] = r"the carriers that reach the page raw are these (\w+): (.*?)\. "

    @classmethod
    def carriers(cls) -> set[str]:
        return set(board_rows._RAW_ROW_TEXT) | {
            f"{field}[].{key}" for field, keys in board_rows._RAW_NESTED_TEXT for key in keys
        }

    def test_the_named_carriers_are_exactly_the_fields_the_sweep_redacts(self) -> None:
        match = re.search(self.CLAUSE, self.SECTION)
        assert match is not None, "SECURITY.md no longer enumerates the raw carriers"
        self.assertEqual(self.NUMBER_WORDS[len(self.carriers())], match.group(1))
        self.assertEqual(
            self.carriers(),
            set(re.findall(r"`([A-Za-z_]+(?:\[\]\.[A-Za-z_]+)?)`", match.group(2))),
        )

    def test_readers_know_when_old_history_is_rewritten(self) -> None:
        self.assertIn("masks every text field again on load", self.HISTORY)
        self.assertIn("rewrites the file even without a new transition", self.HISTORY)
        self.assertIn("compass-history.json", self.SECTION)

    def test_both_copies_of_the_list_name_the_same_carriers(self) -> None:
        canonical = re.search(self.CLAUSE, self.SECTION)
        assert canonical is not None
        found = re.search(self.CLAUSE, self.HISTORY)
        assert found is not None, "Local history no longer enumerates the raw carriers"
        self.assertEqual(canonical.group(0), found.group(0))

    def test_no_copy_still_glosses_a_carrier_as_the_line_beneath_it(self) -> None:
        for name, copy in (
            ("Published text", self.SECTION),
            ("Local history", self.HISTORY),
        ):
            with self.subTest(copy=name):
                self.assertNotIn("the line beneath it", copy)


class GitProbeContractDocumentationTest(unittest.TestCase):
    """SECURITY.md's git-probe section is a contract, so the code must still meet it.

    The section was written and reviewed on its own cycle before this code existed
    (DRC-4274, promoted here from `docs/plans/git-probe-security-scope.md` and that
    file deleted in the same commit). Prose and code can only agree by accident
    unless something compares them, and this is the comparison.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/repository-reads.md")
    # Whitespace-collapsed, so a reflow that changes no words does not fail these.
    # The command assertion below deliberately reads the raw text instead.
    FLAT = re.sub(r"\s+", " ", SECURITY)
    # Text this section's contract points at that stayed in, or moved to, another file.
    KEPT_FLAT = re.sub(r"\s+", " ", security_text("SECURITY.md"))
    FOCUS_FLAT = re.sub(r"\s+", " ", security_text("docs/security/reaching-sessions.md"))
    RUNTIME = SERVER_PATH.parent / "compass_runtime"

    def test_the_documented_command_is_the_argv_the_probe_builds(self) -> None:
        # The contract prints the command as an indented code block. If either side
        # gains or loses a flag, this fails; none may be dropped quietly.
        self.assertIn(
            "    " + " ".join(git_status.GIT_STATUS_ARGV) + "\n",
            self.SECURITY,
        )

    def test_the_contract_section_survived_the_promotion(self) -> None:
        self.assertIn("## Repository git reads (the end-of-session probe)", self.SECURITY)
        # The two intro amendments that had to ride with it. Without the first the
        # section is filed under a Scope clause enumerating file reads, harness-store
        # writes and non-loopback traffic — none of which is subprocess execution.
        self.assertIn(
            "running any program inside a user's repository other than the probe described in "
            "Repository git reads (the end-of-session probe) and the two identity commands described in Pull request CI reads "
            "(at a progress check, and where a recorded CI poll needs binding),",
            self.KEPT_FLAT,
        )
        # Amended 2026-09-07 (DEC-11). The old wording said the probe "neither
        # writes there nor executes anything the repository supplies", and a
        # reproduction falsified both halves: four hooks at mode 0755 written by
        # one probe, and a filter driver executed. `core.hooksPath=/dev/null`
        # closed the hook write and nothing else. A probe on a FRESH CLONE, with
        # an empty local filter config, still ran git-lfs and still added a file
        # under `.git/lfs/objects/`, so no unqualified "writes nothing" survives.
        self.assertIn(
            "The git probe runs inside a repository the user chose rather than a harness store. "
            "Git writes nothing there on the probe's behalf, and Compass runs no program of its "
            "own;",
            self.KEPT_FLAT,
        )
        self.assertNotIn("It writes nothing there", EVERY_SECURITY_FLAT)
        # The focus section QUOTES the retracted wording on purpose, to record
        # what DEC-11 retracted and why, so that one quote is exempt and nothing else.
        quote = (
            "The git probe's contract used to carry the stronger claim, that it \"neither writes "
            'there nor executes anything the repository supplies", and DEC-11 retracted it'
        )
        asserted = EVERY_SECURITY_FLAT.replace(quote, "")
        self.assertNotIn("neither writes there nor executes anything", asserted)
        # And where it does survive, it is marked as history rather than standing.
        self.assertIn(quote, self.FOCUS_FLAT)

    def test_the_contract_states_how_the_probe_is_spawned(self) -> None:
        # Two properties that are not visible in the argv the section prints, so
        # a reader checking the argv alone would conclude neither is enforced.
        # Both were measured falsifiable before the fix: a relative PATH element
        # supplied the binary from the session's own directory, and an inherited
        # GIT_DIR published another repository's reading for a clean one.
        self.assertIn("The executable is resolved, not looked up by the child.", self.FLAT)
        self.assertIn(
            "The child's environment is scrubbed of `GIT_DIR` and `GIT_WORK_TREE`.", self.FLAT
        )
        # The rule that both the register and its verifier stated wrongly, in
        # opposite directions. Stated here so the document carries the correction.
        self.assertIn("The rule is order rather than position", self.FLAT)
        # DRC-4454. The section used to say "Empty and relative elements are now
        # dropped rather than reordered", and the code dropped a named pair — the
        # empty element and `.` — so a bare `relbin` survived and supplied the
        # binary from the directory being probed. The replacement names both ends
        # of the guard, because one end has already been wrong once.
        self.assertIn(
            "Every non-absolute PATH element is dropped, and the resolution refuses a relative "
            "answer as well.",
            self.FLAT,
        )
        self.assertNotIn("Empty and relative elements are now dropped", EVERY_SECURITY_FLAT)
        # And the violation clause has to name them, or they are documented
        # behaviour rather than boundaries.
        self.assertIn("an executable taken from anywhere but the resolved absolute path", self.FLAT)
        # Discovery includes gitfiles and local core.worktree configuration;
        # containment alone would contradict the accepted residual (DRC-4492).
        self.assertIn(
            "a reading published about any repository but the one git discovers from the "
            "directory it names, subject to the metadata and working-tree selection described above",
            self.FLAT,
        )
        self.assertNotIn(
            "a reading published about any directory but the one it names", EVERY_SECURITY_FLAT
        )

    def test_the_contract_states_the_bound_on_probes_in_flight(self) -> None:
        # DRC-4443. Derived from the runtime rather than written twice: the
        # ceiling moving in code and not in the section, or the reverse, fails
        # here. The cadence sentence beside it is not this claim — one edge per
        # session, at most once each, still allowed 960 live probes.
        ceiling = make_config().git_probe_max_inflight
        self.assertIn(f"at most {ceiling} in flight across every harness", self.FLAT)
        self.assertIn("a session already being probed is refused a second probe", self.FLAT)
        # The two gates refuse for different reasons and cost different things.
        # The section said only the per-key cost, which is a stale reading; a
        # ceiling refusal has no first probe to fall back on, until another
        # eligible end dispatches it (including a redelivery in the same process).
        self.assertIn("A session refused by the ceiling publishes no reading at all", self.FLAT)

    def test_the_scrubbed_names_are_the_ones_the_runtime_drops(self) -> None:
        # Derived rather than a second literal list: a name added to the code and
        # not to the section, or the reverse, fails here.
        for name in git_status.DETACHING_ENV:
            self.assertIn(f"`{name}`", self.SECURITY)

    def test_the_documented_command_names_the_hooks_path_flag_in_words(self) -> None:
        # The sibling above derives its expectation from GIT_STATUS_ARGV, so a
        # flag dropped from BOTH sides passes it. This literal is the half that
        # cannot agree with a wrong constant, and it exists for this flag in
        # particular because the section's own claim was falsified once without it.
        self.assertIn(
            "git -c core.fsmonitor= -c core.hooksPath=/dev/null "
            "-c status.showUntrackedFiles=normal --no-optional-locks status "
            "--porcelain",
            self.FLAT,
        )

    def test_the_section_states_the_residual_rather_than_implying_none(self) -> None:
        # A section that lists three flags and stops reads as a closed boundary.
        # The filter driver still runs AND still writes; no argv closes either,
        # so the document says so.
        self.assertIn(
            "### The residual: a filter driver can still run, and can still write",
            self.SECURITY,
        )
        self.assertIn(
            "The third flag suppresses the hook installation and neither the invocation nor what "
            "the driver does once running.",
            self.FLAT,
        )
        # The bound the first version of this section got wrong, and the reason
        # DEC-11's ruling says the two hazards must not be blurred. The git-lfs
        # half IS clone-portable; only an attacker-chosen driver command needs
        # the inspected repository's own config.
        self.assertIn("So this is clone-portable", self.FLAT)
        self.assertNotIn("so a clone does not carry it", EVERY_SECURITY_FLAT)
        # And the trigger is not a modified file: a racy-clean tree reaches it.
        self.assertIn("it does not require a modified file", self.FLAT)
        # And the violation clause has to be true of shipped behaviour, or it is
        # a document admitting a bug it declines to name.
        self.assertIn(
            "any write inside the user's repository that Compass's own argv could have prevented.",
            self.FLAT,
        )

    def test_the_section_states_the_upward_walk_residual_and_why_it_stands(self) -> None:
        # DRC-4442 R11, decided 2026-09-07 as accept-and-document. Two things this
        # has to keep saying, and each one is a mistake somebody would otherwise
        # make again.
        #
        # First, the hazard is not claimed impossible. It is unreachable on the
        # machine that was measured, where $HOME is not a repository, and a
        # dotfiles checkout at $HOME reaches it. "Cannot happen" would be the
        # confident-wrong-answer-in-an-absence failure this project keeps hitting.
        #
        # Second, GIT_CEILING_DIRECTORIES is recorded as measured-not-to-work
        # rather than as a fix declined on cost. Both arms published the parent's
        # reading with the ceiling set to the probed cwd, identical to no ceiling,
        # so a reader who thinks it was merely too expensive will re-propose it.
        self.assertIn(
            "### The residual: the reading is about the repository, not about the directory",
            self.SECURITY,
        )
        self.assertIn(
            "`git status` discovers repository metadata by walking upward from the directory "
            "it runs in",
            self.FLAT,
        )
        self.assertIn(
            "It is not reachable on the machine these measurements were taken on", self.FLAT
        )
        self.assertIn("changed nothing in either arm", self.FLAT)
        self.assertIn("measured not to do the thing it was proposed to do", self.FLAT)
        # Never a claim of impossibility, however phrased. Scoped to this residual
        # rather than to the whole file: a legitimate "is impossible" elsewhere in
        # the document is not this defect, and a whole-file ban would fail on it.
        opens = self.FLAT.index("The residual: the reading is about the repository")
        closes = self.FLAT.index("What the probe publishes, per session")
        # Ordering asserted before slicing. A slice whose end precedes its start
        # is the empty string, and every assertNotIn below then passes on nothing:
        # reproduced by moving the residual after its own closing marker, which
        # left all four subTests green with "This hazard is impossible in
        # practice." sitting in the section. This is the same trap the
        # `handler_methods` helper at the top of this file was written to avoid.
        self.assertLess(opens, closes, "the residual no longer precedes its closing marker")
        block = self.FLAT[opens:closes]
        self.assertGreater(len(block), 200, "the residual slice is too short to be the section")
        for overclaim in ("cannot happen", "is impossible", "cannot occur", "never happens"):
            with self.subTest(overclaim=overclaim):
                self.assertNotIn(overclaim, block.lower())

    def test_the_probe_bounds_the_walk_by_nothing_which_is_what_the_residual_says(self) -> None:
        # The residual rests on there being no ceiling in the code. If one ever
        # arrives, the section describes a system that no longer exists, and the
        # census and the trade in it stop being the reason for anything.
        source = (self.RUNTIME / "git_status.py").read_text(encoding="utf-8")
        # The plan tree factory sets its own ceiling. The session probe's shared
        # environment and probe body must keep their documented behavior.
        tree = ast.parse(source)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in {"probe", "probe_environment"}:
                self.assertNotIn("GIT_CEILING_DIRECTORIES", ast.unparse(node))
        self.assertIn("passes nothing that bounds the walk", self.FLAT)

    def test_the_plan_document_died_with_its_promotion(self) -> None:
        # Leaving it in place states the contract in two places and lets them drift.
        self.assertFalse((self.ROOT / "docs" / "plans" / "git-probe-security-scope.md").exists())

    def test_the_documented_off_switch_is_the_flag_the_parser_accepts(self) -> None:
        self.assertIn("The off switch is `--no-git`.", self.FLAT)
        args = cli.build_parser().parse_args(["--no-git"])
        self.assertTrue(args.no_git)

    def test_the_contract_says_entries_rather_than_files(self) -> None:
        # `changed` counts porcelain entries; git collapses an untracked directory
        # into one. Rendering it as a file count is a wrong number under a true name.
        self.assertIn("counts porcelain entries rather than files", self.FLAT)


class EndStoreContractDocumentationTest(unittest.TestCase):
    """SECURITY.md's session-end section is a contract, so the code must still meet it.

    DRC-4547. The store is written by default under `~/.compass`, so what the
    document says it holds, where it lives and what switches it off are claims
    a reader acts on; each one here is bound to the code rather than grepped
    from our own prose.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/local-state.md")
    FLAT = re.sub(r"\s+", " ", SECURITY)
    SOURCE = (SERVER_PATH.parent / "compass_runtime" / "ends.py").read_text(encoding="utf-8")

    def test_the_section_exists_and_the_written_paths_list_names_the_file(self) -> None:
        self.assertIn("## Session ends", self.SECURITY)
        lifecycle = self.FLAT.split("## Process lifecycle: written paths", 1)[1].split("## ", 1)[0]
        self.assertIn("`compass-ends.json`", lifecycle)

    def test_the_store_lives_where_the_contract_says_it_does(self) -> None:
        config = make_config(state_home="/tmp/compass-contract")
        self.assertEqual(
            os.path.join("/tmp/compass-contract", "compass-ends.json"),
            ends.store_path(config),
        )
        self.assertIn("`~/.compass/compass-ends.json`", self.FLAT)

    @unittest.skipIf(os.name == "nt", "POSIX file permissions")
    def test_the_documented_mode_is_the_mode_of_the_saved_store(self) -> None:
        section = self.FLAT.split("## Session ends", 1)[1].split("## ", 1)[0]
        self.assertIn("opened `0600` with the mode in the `open` call", section)
        with tempfile.TemporaryDirectory() as home:
            config = make_config(state_home=home)
            self.assertTrue(ends.save(config, []))
            self.assertEqual(0o600, Path(ends.store_path(config)).stat().st_mode & 0o777)

    def test_the_documented_off_switch_and_deletion_command_are_flags_the_parser_accepts(
        self,
    ) -> None:
        # decisions.md, DRC-4547: the store rides `--no-events`, and `--forget`
        # removes it. Both sentences are bound to the parser, as the history
        # section's are, so neither is a claim about a build that cannot do it.
        section = self.FLAT.split("## Session ends", 1)[1].split("## ", 1)[0]
        self.assertIn("`--no-events` leaves it unread and unwritten", section)
        self.assertIn("`--forget` deletes it", section)
        self.assertTrue(cli.build_parser().parse_args(["--no-events"]).no_events)
        self.assertTrue(cli.build_parser().parse_args(["--forget"]).forget)

    def test_the_section_states_the_guard_and_its_exposure(self) -> None:
        # decisions.md, DRC-4547: the resumed-while-down guard and what it costs
        # are written down here rather than implied solved.
        section = self.FLAT.split("## Session ends", 1)[1].split("## ", 1)[0]
        self.assertIn("transcript", section)
        self.assertIn("after its end", section)
        self.assertIn("reads as it does today", section)


class HistoryStoreContractDocumentationTest(unittest.TestCase):
    """SECURITY.md's history section is a contract, so the code must still meet it.

    The direct analogue of `GitProbeContractDocumentationTest` above, and owed by
    the merged contract: the section was written and reviewed on its own cycle
    before this code existed (DRC-4330, promoted here from
    `docs/plans/history-store-security-scope.md` and that file deleted in the
    same commit). Prose and code can only agree by accident unless something
    compares them, and this is the comparison.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/local-state.md")
    # Whitespace-collapsed, so a reflow that changes no words does not fail these.
    FLAT = re.sub(r"\s+", " ", SECURITY)

    def test_the_contract_section_survived_the_promotion(self) -> None:
        self.assertIn("## Local history (the session history store)", self.SECURITY)

    def test_the_plan_document_died_with_its_promotion(self) -> None:
        # Leaving it in place states the contract in two places and lets them drift.
        self.assertFalse(
            (self.ROOT / "docs" / "plans" / "history-store-security-scope.md").exists()
        )

    def test_the_documented_off_switch_is_the_flag_the_parser_accepts(self) -> None:
        # The prose half is bound to a parser call, so it is not a grep over our
        # own words: until `--no-history` parses, this assertion would be one.
        self.assertIn("The off switch is `--no-history`.", self.FLAT)
        args = cli.build_parser().parse_args(["--no-history"])
        self.assertTrue(args.no_history)

    def test_the_documented_deletion_command_is_the_flag_the_parser_accepts(self) -> None:
        self.assertIn("`--forget` deletes the store and exits.", self.FLAT)
        args = cli.build_parser().parse_args(["--forget"])
        self.assertTrue(args.forget)

    def test_the_store_lives_where_the_contract_says_it_does(self) -> None:
        # "under Compass's own directory, next to the dismissals file" — bound to
        # the path the code builds rather than asserted about our own prose.
        config = make_config(state_home="/tmp/compass-contract")
        self.assertEqual(
            os.path.join("/tmp/compass-contract", "compass-history.json"),
            history.store_path(config),
        )
        self.assertIn("next to the dismissals file", self.FLAT)

    def test_the_retention_default_the_contract_names_is_the_configured_one(self) -> None:
        # "Retention is 14 days by default" — a figure in prose that no test
        # bound would drift from the constant the day either changed.
        self.assertIn("Retention is 14 days by default", self.FLAT)
        self.assertEqual(14 * 24 * 60 * 60, make_config().history_retention_sec)

    def test_the_bounds_the_contract_calls_configurable_are_flags(self) -> None:
        # The captain's ND-1 ruling of 2026-09-03. The sentence was inherited
        # verbatim from the plan doc and `build_runtime_config` accepted neither
        # figure, so it was prose about a build that could not do it. Bound to
        # the parser the way the off switch above is, rather than grepped: until
        # both flags parse, this assertion would be one about our own words.
        self.assertIn(
            "Retention is 14 days by default, with a size cap, and both are configurable.",
            self.FLAT,
        )
        args = cli.build_parser().parse_args(["--history-days", "3", "--history-max-bytes", "4096"])
        self.assertEqual(3.0, args.history_days)
        self.assertEqual(4_096, args.history_max_bytes)

    def test_the_kept_list_names_the_project_label_the_store_actually_keeps(self) -> None:
        # D4, the captain's ruling of 2026-09-03: the label was in an explicit
        # gap in the contract and the store needs it as the grouping key, so the
        # promotion put it in the kept-list. Bound to the record, so the prose
        # and the field set cannot drift apart.
        self.assertIn("the derived two-segment project label", self.FLAT)
        self.assertIn("project", history.OBSERVATION_FIELDS)

    @staticmethod
    def bullets(source: str, header: str) -> list[str]:
        """The bullet lines of the list directly under `header`.

        Scoped rather than grepped over the whole document, and that is the
        whole point of it. Every carrier name and every ban clause also occurs
        in this section's surrounding prose, so an `assertIn` over SECURITY.md
        is satisfied whatever these two lists actually say: `last_prompt` sits
        in the rationale paragraph, `state_detail` and the instruction line
        under Published text, `title` throughout. Matching the file instead of
        the list is the difference between binding a list and mentioning it.

        A moved or reworded header raises rather than widening back to the file,
        because the quiet failure here is an assertion that still passes while
        measuring nothing.
        """
        _, found, rest = source.partition(header)
        if not found:
            raise AssertionError(f"the block header moved: {header!r}")
        return [line for line in rest.split("\n\n", 1)[0].splitlines() if line.startswith("- ")]

    def test_the_absolute_bans_took_no_exception_and_still_have_none(self) -> None:
        # DEC-13 relaxed one of the four never-items and deliberately left the
        # other three alone. The count is pinned with them: a clause moved out
        # of this block and into the allowlist paragraph would still satisfy a
        # substring match on the file, which is exactly the relocation this is
        # here to refuse.
        bans = self.bullets(self.SECURITY, "with no exception available:\n\n")
        self.assertEqual(3, len(bans))
        block = " ".join(bans)
        for clause in (
            "Tool input, in whole or in part",
            "Paths.",
            "File contents, of any file",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, block)

    def test_the_contract_names_every_field_the_allowlist_admits(self) -> None:
        # DEC-13, the captain's ruling of 2026-09-04: the outright prompt-text
        # ban became a per-field allowlist. This is the direction that stops the
        # store from keeping something the contract never named.
        self.assertIn("Prompt-derived text is avoided by default and allowlisted", self.FLAT)
        entries = " ".join(self.bullets(self.SECURITY, "The allowlist, one line per field:\n\n"))
        for field in history.PROMPT_TEXT_ALLOWLIST:
            with self.subTest(field=field):
                self.assertIn(field, entries)
                # And the contract cannot name a field the store does not write:
                # an allowlist entry with no record behind it reads as an
                # exposure that exists when it does not.
                self.assertIn(field, history.OBSERVATION_FIELDS)

    def test_no_prompt_carrier_reaches_the_store_without_an_allowlist_entry(self) -> None:
        # The direction with teeth, and the one that replaces the old literal
        # quote. The ban used to be a sentence; it is now a comparison, so a
        # field added to the record without an allowlist entry fails here rather
        # than passing because nobody re-read the prose.
        for carrier in history.PROMPT_DERIVED_CARRIERS:
            if carrier in history.PROMPT_TEXT_ALLOWLIST:
                continue
            with self.subTest(field=carrier):
                self.assertNotIn(carrier, history.OBSERVATION_FIELDS)

    def test_the_checks_a_claude_code_session_ran_are_a_named_carrier(self) -> None:
        # DEC-23 item 6 names the new fact type here, so the comparison above
        # keeps it out of the store rather than review alone.
        self.assertIn(reading_records.TOOL_REPORT_TYPE, history.PROMPT_DERIVED_CARRIERS)
        self.assertNotIn(reading_records.TOOL_REPORT_TYPE, history.OBSERVATION_FIELDS)

    def test_the_allowlist_holds_baseline_fields_and_the_first_prompt(self) -> None:
        # The two have to agree about the count as well as about the contents.
        # This replaces an emptiness assertion: "nothing yet" was the claim a
        # reader of this contract acted on until DEC-15b earned the first two
        # entries, and a list that grew without this line moving would leave
        # the contract claiming an exposure it no longer has.
        # One bullet per outcome line, as condition 1 requires (DEC-24 item 3).
        lines = tuple(f"annotation_line_{k}" for k in range(1, 7))
        self.assertEqual(("first_prompt", "annotation_goal", *lines), history.PROMPT_TEXT_ALLOWLIST)
        entries = self.bullets(self.SECURITY, "The allowlist, one line per field:\n\n")
        self.assertEqual(8, len(entries))

    def test_a_reserved_name_is_not_an_admitted_one(self) -> None:
        # The contract names five assessment fields it has NOT admitted, so a
        # later change does not re-argue the naming. A reserved name that
        # reached the record without its own allowlist line would be the
        # admission happening by accident.
        for name in (
            "assessment_at",
            "assessment_cutoff",
            "assessment_revision_read",
            "assessment_goal_result",
            "assessment_output_result",
        ):
            with self.subTest(field=name):
                self.assertIn(name, self.SECURITY)
                self.assertNotIn(name, history.OBSERVATION_FIELDS)
                self.assertNotIn(name, history.PROMPT_TEXT_ALLOWLIST)


class SemanticHistoryContractDocumentationTest(unittest.TestCase):
    """SECURITY.md's semantic-history claims are a contract, so something must read them.

    DRC-4533's ninth item asked whether SECURITY.md names the prototype's
    semantic-work-history store. It does, and every sentence of it was true when
    written — but nothing compared any of it to the code, so a moved store name
    or a widened bound would have left the document asserting something false
    with the whole suite green. That is the same shape as the drift
    `HistoryStoreContractDocumentationTest` above exists to catch, and this file
    is where the comparison belongs.

    The store is the one carrier of typed words that `--forget` does not reach,
    which is why the deletion sentence is asserted here rather than taken on
    trust.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/integrations.md", "docs/security/local-state.md")

    def test_the_document_names_the_store_the_code_actually_writes(self) -> None:
        self.assertIn(semantic_history.STORE_NAME, self.SECURITY)
        self.assertIn(f"`~/.compass/{semantic_history.STORE_NAME}`", self.SECURITY)

    def test_the_documented_summary_bound_is_the_bound_the_code_applies(self) -> None:
        # Prose and a literal can only agree by accident. The constant exists so
        # that widening the bound is a two-file change a reviewer sees, rather
        # than a one-character edit that leaves the sentence quietly wrong.
        self.assertEqual(240, semantic_history.SUMMARY_CAP_CHARS)
        self.assertIn(
            f"`summary` is bounded at {semantic_history.SUMMARY_CAP_CHARS} characters",
            _flat_section(self.SECURITY, "## Operator-cockpit prototype"),
        )

    def test_the_documented_detail_bound_is_the_bound_the_code_applies(self) -> None:
        self.assertEqual(4096, semantic_history.RESULT_DETAIL_CAP_CHARS)
        self.assertIn(
            f"holds up to {semantic_history.RESULT_DETAIL_CAP_CHARS} characters",
            _flat_section(self.SECURITY, "## Operator-cockpit prototype"),
        )

    def test_forget_still_does_not_reach_this_store(self) -> None:
        # The document says so twice, and it is the sentence most likely to
        # become false: admitting this store to `--forget` is a natural-looking
        # improvement that would silently contradict both paragraphs.
        section = _flat_section(self.SECURITY, "## Operator-cockpit prototype")
        self.assertIn(
            "`--forget` deletes the session-history, session-end and summary stores, removes "
            "annotation discard records and copied-correction digests, and withdraws model "
            "permission; it does not reach this semantic-history store.",
            section,
        )
        # Every `forget` function the command reaches (DRC-4547 added the
        # second, DRC-4565 the third), so admitting this store through any one
        # of them turns this red.
        for module in ("history.py", "ends.py", "annotation_discard.py", "summary_store.py"):
            source = (SERVER_PATH.parent / "compass_runtime" / module).read_text(encoding="utf-8")
            forget = source[source.index("def forget(") :]
            forget = forget.split("\ndef ", 1)[0]
            self.assertNotIn("semantic", forget.lower(), module)

    @unittest.skipIf(os.name == "nt", "POSIX permissions and open-file replacement")
    def test_the_store_is_written_owner_only_through_a_rename(self) -> None:
        section = _flat_section(self.SECURITY, "## Published text (credential redaction)")
        self.assertIn("written owner-only through a temp file and a rename", section)
        with tempfile.TemporaryDirectory() as home:
            config = make_config(state_home=home)
            target = Path(semantic_history.store_path(config))
            target.write_text("old bytes", encoding="utf-8")
            with target.open("rb") as old_file:
                self.assertTrue(semantic_history._write(config, {"projects": {}}))
                self.assertEqual(b"old bytes", old_file.read())
            self.assertEqual({"projects": {}}, json.loads(target.read_text(encoding="utf-8")))
            self.assertEqual(0o600, target.stat().st_mode & 0o777)


class ClaudeAllowanceSourceDocumentationTest(unittest.TestCase):
    """A reader whose Claude login Compass cannot read is told where else Claude's figures come from."""

    ROOT = SERVER_PATH.parents[3]

    def flat(self, relative: str) -> str:
        return " ".join((self.ROOT / relative).read_text(encoding="utf-8").split())

    def test_each_reader_facing_document_names_the_status_line_source(self) -> None:
        for relative, phrases in (
            (
                _DASHBOARD_REFERENCE,
                (
                    "Claude's figures can also come from Claude Code's status line",
                    "`--forward-usage`",
                    (
                        "Turning off quota reading hides these too, in Your AI allowance, a "
                        "project's Usage and alerts view and Needs you's quota warnings"
                    ),
                ),
            ),
            (
                GUIDE_STATUS_LINE,
                (
                    "## Show Claude's allowance on the board from your status line",
                    "--forward-usage >/dev/null 2>&1",
                    (
                        "Turn off quota reading hides Claude's figures from this source too, in "
                        "Your AI allowance, a project's Usage and alerts view and Needs you."
                    ),
                ),
            ),
            ("SECURITY.md", ("`POST /api/usage/claude`",)),
            (
                "docs/security/outbound-lookups.md",
                (
                    "`POST /api/usage/claude`",
                    "posts the two windows' `used_percentage` and `resets_at` and nothing else",
                    "`--no-usage` drops the windows before storage",
                    "refuses it with 403 to a LAN client",
                    (
                        "while it is off, figures Claude Code's status line forwards are still "
                        "received, kept and served in `/api/data`"
                    ),
                    "but only while it keeps posting",
                ),
            ),
            ("MANUAL.md", ("| `--forward-usage` |",)),
        ):
            flat = self.flat(relative)
            for phrase in phrases:
                with self.subTest(file=relative, phrase=phrase):
                    self.assertIn(phrase, flat)

    def test_the_route_the_documents_name_is_the_one_the_forwarder_posts_to(self) -> None:
        self.assertEqual("/api/usage/claude", terminal_footer.FORWARD_ROUTE)
        self.assertIn(terminal_footer.FORWARD_ROUTE, self.flat("SECURITY.md"))


class LightHarnessUsageContractDocumentationTest(unittest.TestCase):
    """DEC-14's section is a contract for a pathway nothing uses yet.

    The other contract sections here bind prose to shipped code. This one has no
    shipped code to bind to, which is exactly the state that produced the ND-1
    defect: a section inherited from a plan, describing bounds the build could
    not honour, passing because nothing compared the two. So what is bound here
    is the emptiness. The section must keep saying the pathway is unused, and the
    parser must keep having no flag to switch it off, and the day either changes
    the other has to change with it.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/model-calls.md")
    FLAT = re.sub(r"\s+", " ", SECURITY)
    # Text this section's contract points at that stayed in, or moved to, another file.
    KEPT_FLAT = re.sub(r"\s+", " ", security_text("SECURITY.md"))
    # This section alone, so a clause a sibling section also carries
    # cannot satisfy an assertion made here.
    SECTION = _flat_section(
        SECURITY, "## Light harness usage (asking a harness a bounded question)"
    )

    def test_the_section_exists_under_a_heading_other_documents_can_anchor(self) -> None:
        self.assertIn("## Light harness usage (asking a harness a bounded question)", self.SECURITY)

    def test_the_observer_pathway_defaults_on_and_has_both_rollback_spellings(self) -> None:
        self.assertIn("The observer model is the first implementation", self.SECTION)
        self.assertIn("on by default", self.SECTION)
        self.assertIn("16,384 bytes", self.SECTION)
        for flag in ("--no-observer-model", "--no-harness-usage"):
            args = cli.build_parser().parse_args(["--observer-model", flag])
            config, _state = cli.build_runtime(args, started=0)
            self.assertFalse(config.observer_model_enabled)

    def test_the_invariant_names_the_second_outbound_kind_apart(self) -> None:
        # Invariant 1 used to call the quota poll "the single outbound
        # exception". A harness invocation carries session-derived text where the
        # poll carries none, so the amendment names them apart rather than
        # widening the one exception to cover both. A reader who only skims the
        # invariants has to see that distinction there.
        self.assertNotIn("The quota poll is the single outbound exception", EVERY_SECURITY_FLAT)
        self.assertIn("no session content whatever", self.KEPT_FLAT)
        self.assertIn(
            "the one pathway by which the operator's own words may leave this machine",
            self.KEPT_FLAT,
        )

    def test_the_consent_is_announced_where_the_quota_fetch_is_not(self) -> None:
        # The asymmetry is the point: reading a number is not spending capacity,
        # and the section has to say which one it is. DEC-28 (owner, 2026-10-19)
        # made a reader-started call opt-out with a notice; the opt-in bound it
        # replaces is named only as superseded.
        self.assertIn("Opt-out, with a notice, for a call a reader's action starts", self.FLAT)
        self.assertIn('replaces the former "Opt-in, and off until answered" bound', self.FLAT)
        self.assertNotIn("Until then", self.SECTION)
        self.assertNotIn("consent change ships", EVERY_SECURITY_FLAT)
        self.assertIn("spends their capacity rather than reading a number", self.FLAT)
        self.assertIn("unasked checks", self.SECTION)

    def test_the_pathway_adds_no_credential_and_no_endpoint(self) -> None:
        # The quota section owns the endpoint list and the token rules, and this
        # pathway must not quietly extend either. It invokes the operator's own
        # signed-in harness instead.
        self.assertIn("never a Compass credential", self.FLAT)
        self.assertIn("adds no endpoint to the list in Usage quota reads", self.FLAT)


class PerProviderAllowDocumentationTest(unittest.TestCase):
    """The owner's 2026-10-02 ruling: an Allow is per provider, not per harness.

    The 2026-10-02 amendment's item 3 read as though a Pi or Codex session
    falling back to Claude Code asked a second time. It does not: an Allow
    given for a provider covers every session routed to it, which
    `ReadingRouteTest` binds over a socket. These keep the prose saying so.
    """

    ROOT = SERVER_PATH.parents[3]
    DESIGN = (ROOT / "docs/design-reading-a-session.md").read_text(encoding="utf-8")
    AMENDMENT = re.sub(
        r"\s+",
        " ",
        DESIGN.split("### Amended 2026-10-02: Claude Code is accepted", 1)[1].split("\n### ", 1)[0],
    )
    # That subsection alone, so a clause another one carries cannot satisfy it.
    SECURITY = re.sub(
        r"\s+",
        " ",
        security_text("docs/security/model-calls.md")
        .split("### Reader-requested permission and rolling budget", 1)[1]
        .split("\n### ", 1)[0],
    )

    def test_the_amendment_says_an_allow_covers_every_session_routed_to_its_provider(
        self,
    ) -> None:
        self.assertIn("covers every session routed to that provider", self.AMENDMENT)
        self.assertIn('"What is sent to', self.AMENDMENT)
        self.assertIn("owner, 2026-10-02", self.AMENDMENT)
        # The words that implied a second consent step for a fallback session.
        self.assertNotIn('each provider keeps its own "Allow and analyze"', self.AMENDMENT)

    def test_security_says_the_same_of_its_per_provider_answer(self) -> None:
        self.assertIn("covers every session routed to that provider", self.SECURITY)


class BoundAllowDocumentationTest(unittest.TestCase):
    """Consent F2 (ui5): the binding detects a named destination moving, and
    nothing else. An Allow given while the destination was unnamed keeps
    covering every endpoint `destination` cannot name, which is every route on
    Windows and every Codex base URL. The prose once said any endpoint move
    asks again; these keep it saying where a change is and is not detected.
    """

    ROOT = SERVER_PATH.parents[3]
    AMENDMENT = re.sub(
        r"\s+",
        " ",
        (ROOT / "docs/design-reading-a-session.md")
        .read_text(encoding="utf-8")
        .split("### Amended 2026-10-02 (owner): the Allow is bound to where the words go", 1)[1]
        .split("\n### ", 1)[0],
    )
    SECURITY = PerProviderAllowDocumentationTest.SECURITY
    # The overclaims, as each document once worded them.
    OVERCLAIMS = (
        "any other setting that moves the endpoint therefore asks again",
        "or `OPENAI_BASE_URL` sent the goal",
    )

    def test_each_says_where_a_change_is_not_detected(self) -> None:
        for name, text in (("amendment", self.AMENDMENT), ("SECURITY", self.SECURITY)):
            with self.subTest(document=name):
                self.assertIn("keeps covering every endpoint it cannot name", text)
                self.assertIn("every destination on Windows", text)
                self.assertIn("Codex base URL", text)
                for overclaim in self.OVERCLAIMS:
                    self.assertNotIn(overclaim, text)


class OffMachineNudgeContractDocumentationTest(unittest.TestCase):
    """DEC-4's section is a contract for a pathway nothing uses yet.

    The sibling of `LightHarnessUsageContractDocumentationTest` below the same
    reasoning: there is no shipped code to bind prose to, so what is bound is the
    emptiness, plus the two claims about the runtime the section makes in passing.
    Those two are the ones worth a test, because both are claims that something
    does *not* exist, and DEC-4's own wording offered a third payload count that
    nothing measures.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/reaching-sessions.md")
    FLAT = re.sub(r"\s+", " ", SECURITY)
    # This section alone, so a clause a sibling section also carries
    # cannot satisfy an assertion made here.
    SECTION = _flat_section(SECURITY, "## Off-machine nudges")

    def test_the_section_exists_under_a_heading_other_documents_can_anchor(self) -> None:
        self.assertIn(
            "## Off-machine nudges (reaching the operator away from the desk)", self.SECURITY
        )

    def test_the_pathway_is_documented_and_the_parser_agrees(self) -> None:
        self.assertIn("The reach endpoint provides this capability", self.SECTION)
        self.assertIn("The feature ships `--no-reach` with it", self.SECTION)
        args = cli.build_parser().parse_args(["--no-reach"])
        self.assertTrue(args.no_reach)

    def test_the_payload_omits_the_count_no_threshold_backs(self) -> None:
        # The payload carries two counts and not DEC-4's three because no
        # threshold decides when quiet becomes notable. The ELAPSED reading is
        # not what is missing, and an earlier draft of the section said it was:
        # `last_activity` is published on every row and the board renders an idle
        # duration from it. So this asserts the true premise, that the only
        # `idle` field in `config.py` is the overlay's dwell, a render delay
        # rather than a nudge threshold. A genuine threshold arriving fails this
        # and sends whoever added it back to the section.
        fields = {
            name
            for name in re.findall(
                r"^    ([a-z_]+): ",
                (SERVER_PATH.parent / "compass_runtime" / "config.py").read_text(encoding="utf-8"),
                re.MULTILINE,
            )
            if "idle" in name
        }
        self.assertEqual({"overlay_idle_dwell_sec"}, fields)
        self.assertIn("what is missing is not the elapsed reading but the threshold", self.SECTION)
        # And the retracted premise must not come back.
        self.assertNotIn("with nothing elapsed behind it", EVERY_SECURITY_FLAT)
        # `last_activity` really is published, which is what makes the above true
        # rather than a second guess. Derived from the template, not a literal.
        template = (SERVER_PATH.parent / "compass_runtime" / "sessions.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"last_activity"', template)

    def test_the_url_is_held_to_the_credential_rules_the_quota_section_sets(self) -> None:
        self.assertIn("The URL is a credential", self.FLAT)
        self.assertIn("never printed by `--diagnose`", self.SECTION)


class IrreversibleActionsContractDocumentationTest(unittest.TestCase):
    """C6's section is a contract for a pathway nothing uses yet, plus an allowlist.

    The allowlist half is the load-bearing one and it is why this class is not
    just three emptiness assertions. The issue that filed the section wanted it to
    say the runtime never parses a tool call's input; that is false at HEAD in
    three expressions, and shipping it would have made the security contract
    narrower than the code. So the section names the reads instead, and this binds
    the naming to the reads: a fourth input read fails here until whoever adds it
    amends the section.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/local-state.md")
    FLAT = re.sub(r"\s+", " ", SECURITY)
    # Text this section's contract points at that stayed in, or moved to, another file.
    READINGS_FLAT = re.sub(r"\s+", " ", security_text("docs/security/readings.md"))
    # This section alone, so a clause a sibling section also carries
    # cannot satisfy an assertion made here.
    SECTION = _flat_section(
        SECURITY, "## Irreversible actions (hook-side destructive-shape matching)"
    )
    RUNTIME = SERVER_PATH.parent / "compass_runtime"

    # The counted reads below. Each family is counted by one pattern over the spellings the
    # runtime uses or a review planted: `get`, `pop` or `setdefault`, with or without a default, a
    # subscript, either quote, spaces inside the brackets, on any receiver. A `match` mapping
    # pattern, `operator.itemgetter`, `dict.get(x, ...)`, a raw or triple-quoted key and a key held
    # in a variable are not counted, and no runtime code reads a field that way.
    @staticmethod
    def reads(fields: str) -> str:
        return rf"""(?:\.(?:get|pop|setdefault)\(\s*|\[\s*)(["'])(?:{fields})\1\s*[,)\]]"""

    INPUT_READS = reads("input|arguments")
    CODEX_READS = reads("aggregated_output|changes|stdout|stderr|formatted_output|command")
    OUTPUT_READS = reads("output")

    def counted(self, pattern: str) -> dict[str, int]:
        return {
            path.name: len(re.findall(pattern, text))
            for path in sorted(self.RUNTIME.rglob("*.py"))
            if (text := path.read_text(encoding="utf-8")) and re.search(pattern, text)
        }

    def test_each_count_catches_every_spelling_of_a_read(self) -> None:
        # The 2026-10-30 security lens planted reads the counts let through: a default, spaced
        # arguments, `.pop`, and a `command` read on a receiver not named `item`.
        for pattern, reads in (
            (
                self.INPUT_READS,
                (
                    'x.get("input", {})',
                    "x.get( 'arguments' )",
                    'x.pop("input")',
                    "x[ 'input' ]",
                    'x.setdefault("arguments", {})',
                ),
            ),
            (
                self.CODEX_READS,
                (
                    'x.get("stdout", "")',
                    'x.pop("stderr")',
                    'x.get( "formatted_output" )',
                    'it.get("command")',
                    'it["command"]',
                    "x.get('aggregated_output', None)",
                ),
            ),
            (self.OUTPUT_READS, ('x.get("output", "")', 'x.pop("output")', 'x[ "output" ]')),
        ):
            for read in reads:
                with self.subTest(read=read):
                    self.assertEqual(1, len(re.findall(pattern, f"value = {read}\n")))

    def test_the_section_exists_under_a_heading_other_documents_can_anchor(self) -> None:
        self.assertIn(
            "## Irreversible actions (hook-side destructive-shape matching)", self.SECURITY
        )

    def test_the_shipped_report_and_its_off_switch_agree(self) -> None:
        args = cli.build_parser().parse_args(["--no-irreversible"])
        config, _ = cli.build_runtime(args, started=1_700_000_000.0)
        self.assertFalse(config.irreversible_enabled)
        self.assertIn("nominal 5 ms", self.FLAT)
        self.assertIn("newest 1,000 reports globally", self.FLAT)
        self.assertIn("six fields", self.SECTION)

    def test_the_allowlist_names_every_input_read_the_package_makes(self) -> None:
        # Counted rather than listed, because the failure this guards against is
        # a *new* read nobody wrote into the section. Both spellings are here
        # because Codex writes its plan under `arguments` in one shape and
        # `input` in the other, and the section names both.
        # Subscripts too: a `block["input"]` read is a read, and the narrower
        # pattern once let two of them through uncounted (review, 2026-09-24).
        # Either quote, since a single-quoted read is the same read.
        # `pop`, `setdefault`, a default and spaced arguments too (`INPUT_READS`).
        # Diagnostic owners read closed measurement metadata, not a tool input
        # payload. Count them explicitly, as the output
        # inventory does for unrelated `output` keys, so another read still fails.
        self.assertEqual(
            {
                "analyze_capacity.py": 1,
                # The third reads the stored measurement a press after a context limit is sized from.
                "analyze_diagnostics.py": 3,
                # A call's command, and who a `SendMessage` went to, for goal checks.
                "auto_steer_rule.py": 2,
                # Each Claude Code call's `input`, for the scans `claude_tool_reports` runs.
                "check_results.py": 1,
                # A helper's launch: its TaskOutput id, name and SendMessage target.
                "claude_checks.py": 1,
                # The second is the path a write or edit call names, for the Work map join.
                "claude_data.py": 2,
                "codex.py": 1,
                # Includes the local Codex dispatch match for a helper citation.
                "codex_checks.py": 3,
                "codex_transcripts.py": 4,
                "compass_turns.py": 2,
                # The background task a helper's own stop call names.
                "helper_states.py": 1,
                # `spawn_agent` arguments, joined to a readable dispatch artifact.
                "project_timeline.py": 1,
                "reading_long_coordinator.py": 1,
                "reading_long_diagnostics.py": 3,
                "reading_long_reconcile.py": 4,
                "reading_long_worker.py": 3,
                # Pi `bash` and `subagent` arguments.
                "work_evidence.py": 2,
            },
            self.counted(self.INPUT_READS),
        )
        self.assertIn(
            "twenty-one expressions in `compass_runtime` reach an input payload", self.FLAT
        )
        self.assertIn(
            "Long coordinator, worker, reconciliation and diagnostic `input` fields are closed "
            "call measurements, not tool payloads.",
            self.FLAT,
        )
        for named in (
            "`claude_data.input_summary`",
            "`claude_data._written_files`",
            "`compass_turns._launcher_ids`",
            "`compass_turns.launcher_calls`",
            "`codex_transcripts.codex_plan`",
            "`codex_transcripts._valid_codex_shell_body`",
            "`collectors.codex._child_assignment`",
            "`work_evidence._tool_call_events`",
            "`work_evidence._tool_support`",
            "`work_evidence._pi_bash_check_runs`",
            "`work_evidence._pi_changes`",
            "`project_timeline.codex_dispatch_events`",
            "`claude_checks._HelperStream`",
            "`claude_checks.claude_tool_reports`",
            "`codex_checks.codex_tool_reports`",
        ):
            with self.subTest(read=named):
                self.assertIn(named, self.FLAT)

    def test_the_codex_command_read_is_the_ninth_and_never_reads_a_patch_body(self) -> None:
        # The pattern above counts `input` and `arguments` reads, and a Codex command is neither:
        # its script is `item["command"]`, its output `aggregated_output` and a patch's paths the
        # keys of `changes`. So the ninth read is counted by its own fields, in one module, and a
        # second reader of any of them fails here until SECURITY.md names it. Every output field a
        # command item carries is counted, `stdout`, `stderr` and `formatted_output` too, in either
        # spelling of the read and either quote: a read of any of them would pass uncounted
        # otherwise. The fourth match is Claude Code's hook attachment `stdout`, which the
        # rewritten-command read names.
        # A `command` key is counted on any receiver, not only one named `item` (DRC-5033 item
        # 9): other matches read Claude, Pi or hook commands, or Spacedock's boot envelope.
        # `compass_turns` binds a raw Claude Bash call to the captured skill directory, then
        # rechecks the collected command. SECURITY.md names both reads and their narrow purpose.
        self.assertEqual(
            {
                # Whether a goal check's session committed, pushed or merged.
                "auto_steer_rule.py": 1,
                # A PreToolUse hook's `stdout` and the command it rewrote.
                "check_results.py": 2,
                "codex_checks.py": 3,
                "compass_turns.py": 2,
                "declared_scripts.py": 1,
                "reading_ci_acquire.py": 2,
                "session_goals.py": 1,
                "session_source.py": 2,
                # The `command` of a call `_ShellCall` reads, on Claude Code and Codex.
                "shell_calls.py": 1,
                "spacedock.py": 5,
                "work_evidence.py": 5,
            },
            self.counted(self.CODEX_READS),
        )
        self.assertIn("`session_source._outline_input`", self.FLAT)
        self.assertIn(
            "`reading_ci_acquire` handles stdout/stderr streams of Compass's supervised CI "
            "commands; the existing `ci_read` owner parses those responses.",
            self.FLAT,
        )
        # A patch's `content` and `unified_diff` are file content, which DEC-23 item 5 never reads.
        for path in sorted(self.RUNTIME.rglob("*.py")):
            with self.subTest(module=path.name):
                self.assertNotIn("unified_diff", path.read_text(encoding="utf-8"))
        for phrase in (
            "never the patch's content or diff",
            "the last 180 characters of its output",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.READINGS_FLAT)

    def test_a_call_output_is_read_only_where_it_is_named(self) -> None:
        # A Codex function call's `output` is read in one place (`codex_checks._codex_output`),
        # for Codex's own "Process running" line and whether a spawn answered with a JSON object,
        # through one read of the key. The other `output` keys are not tool output: a
        # request body's (`http_api`), a usage count (`collectors/pi`, `collectors/kimi`,
        # `transcripts`), a stored
        # revision (`reading_records`), a reading's annotation (`annotation_records`) and a boot result Spacedock
        # writes (`spacedock`). Each is counted, so a new reader of a call's output fails here.
        found = self.counted(self.OUTPUT_READS)
        self.assertEqual(
            {
                "annotation_records.py": 1,
                "codex_checks.py": 1,
                "http_intent.py": 2,
                "kimi.py": 1,
                "pi.py": 1,
                "reading_final_call.py": 1,
                "reading_records.py": 1,
                "spacedock.py": 2,
                "transcripts.py": 2,
            },
            found,
        )
        self.assertIn(
            "`reading_final_call` reads the saved revision's legacy `output` line.", self.FLAT
        )
        self.assertIn("Codex's own line saying a command is still running", self.FLAT)

    def test_the_pull_request_and_skill_reads_are_named_and_counted(self) -> None:
        # Neither read matches the `input` / `arguments` pattern above: the skill's name is read from
        # an input the check scan already holds, and a pull request from a result's
        # `gitOperation`, through `toolUseResult`. They are counted here so a second place that reads either fails until
        # SECURITY.md names it (owner, 2026-10-23).
        pattern = r'"gitOperation"|\.get\("skill"\)|\.get\("toolUseResult"\)'
        found = {
            path.name: len(re.findall(pattern, text))
            for path in sorted(self.RUNTIME.rglob("*.py"))
            if (text := path.read_text(encoding="utf-8")) and re.search(pattern, text)
        }
        # `observer.py` reads the question tool's own result. `tool_tally.py` reads a created pull
        # request's `gitOperation`, a `Skill` call's name, and the record that exempts a command from
        # the command listing. `check_results.py` pairs a result with its `toolUseResult`, and
        # `claude_checks.py` reads three more; each is another place a result's structured field
        # is read, the helper status and id paired with its launch among them.
        # `ci_read.py` reads a `pr-link` row's fields, `toolUseResult` and `gitOperation.push` for a
        # pushed branch name, and SECURITY.md's Pull request CI reads section says so.
        self.assertEqual(
            {
                # The name of a helper that was started, for goal checks.
                "auto_steer_rule.py": 1,
                "check_results.py": 1,
                "ci_read.py": 3,
                "claude_checks.py": 3,
                # The ids of the background work a helper started.
                "helper_states.py": 1,
                "message_records.py": 1,
                "tool_tally.py": 3,
            },
            found,
        )
        self.assertIn("`toolUseResult.gitOperation.push` (`branch`)", self.READINGS_FLAT)
        for phrase in (
            "the `skill` name of a `Skill` call",
            "`toolUseResult.gitOperation.pr` (`number`, `url`, `action`)",
            "never the command or its output",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.SECTION)

    def test_the_claude_check_read_is_bounded_to_the_caps_the_section_states(self) -> None:
        # DEC-23 item 5's bounds, read out of the module rather than restated.
        for phrase in (
            f"clipped to {shell_lexer.TOOL_REPORT_LINE_CHARS} characters",
            f"the last {check_results.TOOL_REPORT_TAIL_CHARS} characters of output",
            f"At most {tool_entries.TOOL_REPORT_MAX_ENTRIES} entries are listed",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.READINGS_FLAT)

    def test_the_named_read_is_bounded_to_the_cap_the_section_states(self) -> None:
        config = make_config()
        self.assertIn(
            f"bounded at `config.input_summary_cap_chars`, {config.input_summary_cap_chars}"
            " characters",
            self.FLAT,
        )

    def test_the_codex_plan_read_is_bounded_to_the_caps_the_section_states(self) -> None:
        # The section promises that each named read "reduces what it read to a
        # bounded summary at parse time". The Claude bullet honoured that with a
        # number the test above reads out of the live config; the Codex bullet
        # stated no bound at all, and neither constant behind it appeared in any
        # Markdown file in the repository, so raising either would have widened
        # what this section implicitly promises with nothing in CI noticing.
        #
        # Read out of `codex_transcripts` rather than typed here, and asserted against
        # this section alone: 160 is also `input_summary_cap_chars`, so an
        # assertion over the whole document would pass on the Claude bullet's
        # copy of the same number.
        self.assertIn(
            f"bounded at `codex_transcripts.CODEX_PLAN_MAX_STEPS` steps,"
            f" {codex_transcripts.CODEX_PLAN_MAX_STEPS},",
            self.SECTION,
        )
        self.assertIn(
            f"bounded at `codex_transcripts.CODEX_PLAN_STEP_CAP_CHARS`,"
            f" {codex_transcripts.CODEX_PLAN_STEP_CAP_CHARS} characters",
            self.SECTION,
        )

    def test_the_promise_map_states_the_step_bound_it_now_quotes(self) -> None:
        # `docs/promise-map.md` said "a plan title and a question are the two
        # that reach the board", which is true of Claude and undercounts Codex:
        # the whole plan reaches the board, every step and status, as a task
        # list. Saying so puts a second copy of the step bound in a document
        # AGENTS.md makes canonical for the user-facing promise, so it is bound
        # here rather than left to drift against the first.
        promise_map = re.sub(
            r"\s+", " ", (self.ROOT / "docs/promise-map.md").read_text(encoding="utf-8")
        )
        self.assertIn(
            f"up to {codex_transcripts.CODEX_PLAN_MAX_STEPS} plan steps"
            " with their statuses from Codex",
            promise_map,
        )

    def test_the_two_input_tools_the_section_names_are_the_pair_the_code_gates_on(self) -> None:
        named = {
            match
            for match in re.findall(r"`([A-Za-z]+)` carries", self.FLAT)
            if match in claude_data.INPUT_TOOLS
        }
        self.assertEqual(set(claude_data.INPUT_TOOLS), named)

    def test_the_report_exception_keeps_lifecycle_privacy_explicit(self) -> None:
        self.assertIn("Ordinary lifecycle envelopes still drop the tool name", self.FLAT)
        self.assertIn("The prompt, the tool input and the tool output stay dropped", self.FLAT)
        self.assertIn("exactly six fields", self.FLAT)

    def test_the_posted_fields_are_the_shape_dec_5_allowed(self) -> None:
        # DEC-5 allowed an identifier, the tool name and a timestamp. An earlier
        # draft of this section dropped the tool name to protect the envelope
        # invariant, which narrowed the ruling instead of amending the invariant,
        # and a security contract narrower than its own decision is the defect
        # #289 spent a PR undoing in the other direction.
        self.assertIn(
            "an identifier for a shape from the named set, the tool name, and a timestamp",
            self.FLAT,
        )
        self.assertIn("which is the shape DEC-5 allowed", self.FLAT)

    def test_the_reason_the_tool_name_may_come_back_is_a_field_that_is_published(self) -> None:
        # The section's justification is that the snapshot already serves a failing
        # tool's name, so the envelope was dropping a value the board publishes.
        # Bound to the producer rather than to the page: `loop_signal` is where the
        # field is put into the snapshot. If the signal stops carrying it the justification is
        # gone and this says so.
        source = (self.RUNTIME / "turns.py").read_text(encoding="utf-8")
        self.assertIn('"tool": scan.get("err_tool")', source)
        self.assertIn("a failing tool's name reaches the page through the loop signal", self.FLAT)

    def test_the_gating_hook_rule_matches_what_the_antigravity_script_measured(self) -> None:
        # An earlier draft said the hooks stay incapable of blocking work because
        # `agy_hook.py` prints `{}`. That is backwards: `agy_hook.py`'s own
        # measured header records that an empty object at `PreToolUse` is a DENY,
        # so the safety property is the refusal to register there. A security
        # section that got this the wrong way round would read as reassurance
        # while describing the failure mode.
        source = (SERVER_PATH.parent / "agy_hook.py").read_text(encoding="utf-8")
        self.assertIn("an EMPTY object is a DENY", source)
        self.assertIn("Never register `PreToolUse` here", source)
        self.assertIn("an empty object there is a deny rather than an abstention", self.FLAT)
        self.assertIn("the hook is never registered there rather than", self.FLAT)

    def test_the_history_store_question_is_answered_rather_than_deferred(self) -> None:
        self.assertIn(
            "A field the live board does not publish is not a field history may keep", self.FLAT
        )


class HandOffRequestContractDocumentationTest(unittest.TestCase):
    """DEC-2's section is a contract for a verb nothing sends yet.

    Three of its clauses are checkable now and are the ones checked: the parser
    has no off switch, the read location it needs is absent from the documented
    store roots, and the facts it took from a harness's documentation are labelled
    as documented. That last one has a rule behind it rather than a preference:
    desk research here got the field, the unit or the rendering wrong five times
    out of five, so an unmeasured figure presented as measured is the defect.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/reaching-sessions.md")
    FLAT = re.sub(r"\s+", " ", SECURITY)
    # This section alone, so a clause a sibling section also carries
    # cannot satisfy an assertion made here.
    SECTION = _flat_section(SECURITY, "## Hand-off requests")

    def test_the_section_exists_under_a_heading_other_documents_can_anchor(self) -> None:
        self.assertIn("## Hand-off requests (one verb into a session)", self.SECURITY)

    def test_the_verb_is_documented_as_unsent_and_the_parser_agrees(self) -> None:
        self.assertIn("No shipped feature sends such a request", self.FLAT)
        self.assertIn("That flag does not exist yet", self.SECTION)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["--no-handoff"])

    def test_the_two_unshipped_switches_are_the_only_no_flags_missing(self) -> None:
        # One oracle for all three sections. The parser's `--no-*` set is read off
        # its source the way `EventEnvelopeEnumerationTest` reads `config.py`, so
        # a fourth documented-but-unshipped flag cannot hide behind a passing
        # `SystemExit` assertion, and shipping one of these three fails the
        # section that calls it unshipped.
        shipped = set(
            re.findall(
                r'"(--no-[a-z-]+)"',
                (SERVER_PATH.parent / "compass_runtime" / "cli.py").read_text(encoding="utf-8"),
            )
        )
        self.assertEqual(
            {
                "--no-spacedock",
                "--no-usage",
                "--no-update-check",
                "--no-observer-model",
                "--no-harness-usage",
                "--no-git",
                "--no-ci-read",
                "--no-focus",
                "--no-history",
                "--no-plan",
                "--no-plan-trackers",
                "--no-dismiss",
                "--no-annotations",
                "--no-ask",
                "--no-events",
                "--no-irreversible",
                "--no-tripwires",
                "--no-reach",
                "--no-quiet-hours",
            },
            shipped,
        )
        for documented in ("--no-handoff",):
            with self.subTest(flag=documented):
                self.assertNotIn(documented, shipped)
                self.assertIn(f"`{documented}`", self.FLAT)

    def test_the_socket_read_is_absent_from_the_documented_store_roots(self) -> None:
        # Scope makes a read outside the documented store paths a security bug
        # "however the path was derived", so the section says this read is one
        # until `config.py` names its location. The three roots it names are
        # asserted against the resolver: a fourth Claude root arriving makes the
        # section's sentence stale, and this is what says so.
        roots = {
            key
            for key in runtime_config.resolve_store_roots(
                platform_name="darwin", environ={}, home="/HOME"
            )
            if key.startswith("claude")
        }
        self.assertEqual({"claude.projects", "claude.tasks", "claude.teams"}, roots)
        for named in sorted(roots):
            with self.subTest(root=named):
                self.assertIn(f"`{named}`", self.FLAT)
        self.assertIn("and no fourth", self.FLAT)

    def test_every_fact_taken_from_a_harness_document_is_labelled_as_such(self) -> None:
        # The four items DEC-2's groundwork took from Claude Code's documentation
        # rather than from a measurement. Each has to sit inside the labelled
        # block, so the label cannot be dropped while the facts stay.
        block = self.FLAT[
            self.FLAT.index("Four facts are documented, not measured") : self.FLAT.index(
                "The build that lands E7 measures all four first"
            )
        ]
        for fact in ("`crossSessionInbound`", "`dialogExpiry`", "counts toward usage", "cc-socks"):
            with self.subTest(fact=fact):
                self.assertIn(fact, block)

    def test_the_token_rule_covers_the_path_and_not_only_the_value(self) -> None:
        # The token is documented as part of the socket's filename, so a redaction
        # that covers the value and prints the path leaks it. The section has to
        # say both halves.
        self.assertIn("Neither is any path that contains it", self.FLAT)

    def test_the_ask_lane_direction_claims_are_true_after_this_section_lands(self) -> None:
        # The two sentences this section falsifies if they stand unamended. Both
        # were absolute and are now scoped to what ships, which is the amendment
        # #289 spent a whole PR establishing as the right direction.
        self.assertNotIn(
            "The direction is the invariant. Compass never reaches into", EVERY_SECURITY_FLAT
        )
        self.assertIn("The direction is the invariant for everything shipped", self.FLAT)
        self.assertIn("Beyond that check Compass reaches into no session", self.FLAT)
        self.assertIn("One other direction is written down and unbuilt", self.FLAT)
        # The one clause DEC-2 confirmed rather than lifted stays exactly as it was.
        self.assertIn("the tool cannot answer a native permission prompt", self.FLAT)

    def test_the_scope_invariant_counts_the_outbound_kinds_it_now_enumerates(self) -> None:
        kept = re.sub(r"\s+", " ", security_text("SECURITY.md"))
        scope = kept.split("## Scope ", 1)[1].split("## ", 1)[0]
        readme = (self.ROOT / "README.md").read_text(encoding="utf-8")
        overview = readme.split("## 3. How it works", 1)[1].split("\n## ", 1)[0]
        for text, count in (
            (scope, "Six kinds of outbound request are implemented"),
            (overview, "Six kinds of traffic can leave your machine"),
        ):
            with self.subTest(count=count):
                self.assertIn(count, text)
                self.assertIn("GitHub", text)
                self.assertIn("`--no-plan-trackers`", text)

    def test_tracker_outbound_disclosure_describes_capture_and_freshness(self) -> None:
        row = next(
            line
            for line in security_text("SECURITY.md").splitlines()
            if line.startswith("| Plan tracker reads |")
        )
        work_map = re.sub(r"\s+", " ", security_text("docs/security/work-map.md"))
        details = work_map.split("### Plan reads from GitHub ", 1)[1].split("### ", 1)[0]
        for disclosure in (row, details):
            with self.subTest(disclosure=disclosure[:35]):
                self.assertIn("temporary stdout and stderr files", disclosure)
                self.assertIn("30 seconds", disclosure)
                self.assertIn("fresh", disclosure)
        self.assertIn("removed when capture finishes", details)
        self.assertIn("evicted on a later observation or settings invalidation", details)
        capture = details.split("The CLI writes", 1)[1].split("Complete measurements", 1)[0]
        for field in ("viewer login", "assignee logins", "labels"):
            with self.subTest(field=field):
                self.assertIn(field, capture)


class FocusCommandContractDocumentationTest(unittest.TestCase):
    """SECURITY.md's focus section is a contract, so the code must still meet it.

    The direct analogue of `GitProbeContractDocumentationTest` above: the section
    was written and reviewed on its own cycle before this code existed (DRC-4383,
    promoted here from `docs/plans/session-focus-security-scope.md` and that file
    deleted, with the deep dive beside it, in the same commit). Prose and code can
    only agree by accident unless something compares them.
    """

    ROOT = SERVER_PATH.parents[3]
    SECURITY = security_text("docs/security/reaching-sessions.md")
    # Whitespace-collapsed, so a reflow that changes no words does not fail these.
    FLAT = re.sub(r"\s+", " ", SECURITY)
    # Text this section's contract points at that stayed in, or moved to, another file.
    KEPT_FLAT = re.sub(r"\s+", " ", security_text("SECURITY.md"))
    READINGS_FLAT = re.sub(r"\s+", " ", security_text("docs/security/readings.md"))

    def test_the_contract_section_survived_the_promotion(self) -> None:
        self.assertIn("## Reaching a session's terminal (the focus command)", self.SECURITY)
        # The two intro amendments that had to ride with it. Without the first,
        # the section sits under a Scope clause about running a program inside a
        # repository, which the focus command does not do — the technicality
        # DRC-4274 warned about, of a promoted section landing under a clause
        # that does not cover it.
        self.assertIn(
            "running a program to reach a session's terminal other than the focus command "
            "described in Reaching a session's terminal (the focus command),",
            self.KEPT_FLAT,
        )
        self.assertIn(
            "The focus command writes nothing anywhere, reads nothing back, and touches no "
            "harness store;",
            self.KEPT_FLAT,
        )

    def test_the_widening_stayed_scoped_to_its_own_clause(self) -> None:
        # Written generally, the sentence would make documented security bugs of
        # three paths Compass already ships. The whitelist has to stay a
        # whitelist of scoped clauses.
        self.assertIn(
            "a whitelist of three scoped clauses and not a general permission to execute",
            self.KEPT_FLAT,
        )

    def test_the_programs_compass_already_ran_are_still_run(self) -> None:
        # The section says a general permission to execute would make paths Compass already ships
        # into security bugs, so each is driven to the point where it starts its program.
        started: list[str] = []

        class StoppedError(OSError):
            pass

        def record(argv: list[str], **_options: object) -> None:
            started.append(argv[0])
            raise StoppedError

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        log = str(Path(folder.name) / "compass.log")
        config = make_config(platform_name="darwin")
        args = cli.build_parser().parse_args([])

        def write_a_log() -> None:
            with runtime_io.open_owner_append(log) as handle:
                daemon_log._start_log_writer(handle)

        paths: dict[str, tuple[Callable[[], object], str]] = {
            "banner": (
                lambda: notifications.notify_mac(config, "t", "m", diagnostic_sink=lambda _: None),
                "/usr/bin/osascript",
            ),
            "log writer": (write_a_log, terminal_client.launch_argv()[0]),
            "background start": (
                lambda: daemon_start.spawn_detached(config, args, log),
                sys.executable,
            ),
            "quota": (
                lambda: quota.fetch_usage(
                    config,
                    build_runtime_state(config, started=0),
                    "claude",
                    dict(quota.FETCH_VENDORS)["claude"],
                    diagnostic_sink=str,
                ),
                "/usr/bin/security",
            ),
        }
        for name, (run, program) in paths.items():
            started.clear()
            with self.subTest(path=name), mock.patch.object(subprocess, "Popen", record):
                with contextlib.suppress(StoppedError):
                    run()
                self.assertEqual([program], started)

    def test_the_plan_documents_died_with_their_promotion(self) -> None:
        # Leaving either in place states the contract in two places and lets them
        # drift.
        plans = self.ROOT / "docs" / "plans"
        self.assertFalse((plans / "session-focus-security-scope.md").exists())
        self.assertFalse((plans / "2026-09-05-drc-4383-deep-dive.md").exists())

    def test_the_documented_off_switch_is_the_flag_the_parser_accepts(self) -> None:
        # The prose half is bound to a parser call, so it is not a grep over our
        # own words: until `--no-focus` parses, this assertion would be one.
        self.assertIn("`--no-focus`, and one other flag turns it off", self.FLAT)
        args = cli.build_parser().parse_args(["--no-focus"])
        self.assertTrue(args.no_focus)

    def test_the_second_off_switch_the_contract_names_is_also_a_flag(self) -> None:
        self.assertIn(
            "The capability comes from the observation coordinator, which does not exist under "
            "`--no-events`, so that flag disables focus too.",
            self.FLAT,
        )
        self.assertTrue(cli.build_parser().parse_args(["--no-events"]).no_events)

    def test_the_documented_grammars_are_the_patterns_the_code_applies(self) -> None:
        # The contract's table, bound to the compiled patterns rather than
        # restated. The table was itself corrected after being executed against
        # its own claimed refusals, so a prose promise the pattern does not keep
        # is the exact failure this guards.
        for documented, pattern in (
            ("^%[0-9]{1,9}$", focus.TMUX_PANE_RE),
            ("^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$", focus.TMUX_SOCKET_RE),
            ("^/dev/[A-Za-z0-9][A-Za-z0-9._-]{0,119}$", focus.CLIENT_TTY_RE),
        ):
            with self.subTest(grammar=documented):
                self.assertIn(f"`{documented}`", self.SECURITY)
                self.assertEqual(documented, pattern.pattern)

    def test_the_refused_examples_in_the_table_are_refused(self) -> None:
        # Every value the table names as refused, run against the pattern the
        # same row names. The document's own examples, not examples chosen here.
        for pattern, refused in (
            (focus.TMUX_PANE_RE, ("%3; rm -rf", "-%3", "%", "%3 %4")),
            (focus.TMUX_SOCKET_RE, ("-L", "../x", "/tmp/s", ".hidden", "")),
            (
                focus.CLIENT_TTY_RE,
                (
                    "--dangerously-skip-permissions",
                    "; rm -rf ~",
                    "../../etc/passwd",
                    "/dev/..",
                ),
            ),
        ):
            for value in refused:
                with self.subTest(value=value):
                    self.assertIn(value, self.SECURITY)
                    self.assertIsNone(pattern.match(value))

    def test_no_apple_event_case_is_named_while_its_arm_is_unmeasured(self) -> None:
        # The contract permits one only once that arm has been run, and A2 is
        # inconclusive. The bound is on the code rather than on the prose,
        # because the prose is what grants the permission.
        self.assertIn("**No Apple Event case may be named until that arm has been run**", self.FLAT)
        runtime = SERVER_PATH.parent / "compass_runtime"
        pattern = re.compile(r"""["']osascript["']""")
        offenders = sorted(
            path.name
            for path in runtime.rglob("*.py")
            if pattern.search(path.read_text(encoding="utf-8"))
        )
        # Quoted, so the one prose mention in `http_asks.py` is not counted as a
        # call site. `notifications.py` is the only one, and it runs
        # `display notification` — a StandardAdditions command with no
        # `tell application` block, so it is never checked against the Automation
        # privacy permission. That is an escaping precedent and not a permission
        # one, which is why it is named here rather than counted as a focus case:
        # a macOS focus case would be the FIRST Automation-checked call in this
        # codebase, not the second.
        self.assertEqual(["notifications.py"], offenders)

    def test_the_documented_grammar_table_carries_the_server_pid(self) -> None:
        # A pane id is an ordinal on ONE server, so the field that anchors a
        # target to the server that issued it is part of the target's shape and
        # belongs in the table with the other three.
        self.assertIn("`^[0-9]{1,10}$`", self.SECURITY)
        self.assertEqual("^[0-9]{1,10}$", focus.TMUX_SERVER_RE.pattern)
        self.assertIn("A pane id is an ordinal on one tmux server, not", self.FLAT)

    def test_the_documented_command_is_the_argv_the_module_builds(self) -> None:
        # The section prints the three commands verbatim, so the format strings
        # it prints have to be the ones the templates carry — a document naming
        # `#{session_name}` alone would be describing a lookup that cannot
        # decline a stale server.
        self.assertIn("display-message -p -t <pane> '#{pid} #{session_name}'", self.SECURITY)
        self.assertIn("#{pid} #{session_name}", focus.SESSION_NAME_ARGV)
        self.assertIn("#{client_tty}", focus.LIST_CLIENTS_ARGV)

    def test_the_clients_are_counted_by_lines_as_the_contract_now_says(self) -> None:
        # The document says the count is over lines, and the module is what has
        # to mean it: a control-mode client reports an empty `#{client_tty}`, and
        # a reader dropping that line counts two attached clients as one.
        self.assertIn("It is counted by lines, not by values.", self.FLAT)
        source = (SERVER_PATH.parent / "compass_runtime" / "focus.py").read_text(encoding="utf-8")
        self.assertNotIn("if line.strip()]", source)

    def test_the_unmeasured_platforms_record_no_target(self) -> None:
        self.assertIn(
            "Not a named case means no target is recorded there, and that is enforced where the "
            "target is stored",
            self.FLAT,
        )
        source = (SERVER_PATH.parent / "compass_runtime" / "observation.py").read_text(
            encoding="utf-8"
        )
        marker = source.index("def _mark_focus")
        self.assertIn('self.config.platform_name != "darwin"', source[marker : marker + 3_000])

    def test_the_documented_check_order_is_the_one_the_route_implements(self) -> None:
        # The promoted section said the focus route used `/api/events/<harness>`'s
        # order and 404d an unsupported case before the capability. The route
        # deliberately inverts that first step, and its own comment calls the
        # inversion the whole security property: a harness name is public and a
        # session id is not, so a lookup-first route would be an oracle for which
        # sessions exist. The document is what was wrong, so the document moved.
        self.assertIn(
            "The route's check order is deliberately **not** the one "
            "`POST /api/events/<harness>` uses",
            self.FLAT,
        )
        self.assertIn("**A session id is not.**", self.FLAT)
        self.assertIn("The focus route emits no 404 on any path", self.FLAT)
        source = (SERVER_PATH.parent / "compass_runtime" / "http_api.py").read_text(
            encoding="utf-8"
        )
        handler = source[source.index("def _focus(self)") : source.index("def do_POST(self)")]
        # Every status the route can answer with, and 404 is not among them.
        self.assertEqual(
            ["503", "403", "413", "429"],
            sorted(set(re.findall(r"(?:_reject\(|code=)(\d{3})", handler)), key=handler.index),
        )
        self.assertLess(handler.index("focus_authorized"), handler.index("claim_focus"))
        self.assertLess(handler.index("claim_focus"), handler.index("focus_target"))

    def test_the_capability_claim_stops_where_the_scope_section_stops(self) -> None:
        # The first draft offered the capability as the answer to another local
        # account, which `GET /` hands the token to. Scope already said so
        # correctly; the focus section now says the same rather than the reverse,
        # which is also what makes Scope's back-reference to it true.
        self.assertIn("against that account this route stands where `/api/dismiss` does", self.FLAT)
        self.assertIn(
            "What the capability actually separates is a page from a document navigation and "
            "from a local process that never fetched the board",
            self.FLAT,
        )

    def test_the_shared_session_window_is_named_and_the_clause_measures_the_lookup(self) -> None:
        # The rule is decided on `list-clients` and enforced by `switch-client`
        # about six milliseconds later, so the absolute clause was unsatisfiable
        # by any implementation this contract permits.
        self.assertIn(
            "The rule is decided on one command and enforced by the next, and the gap between "
            "them is named rather than narrowed.",
            self.FLAT,
        )
        self.assertIn("a raise on a lookup that reported more than one attached client", self.FLAT)
        self.assertNotIn(
            "a raise on a multiplexer session with more than one attached", EVERY_SECURITY_FLAT
        )

    def test_the_scope_paragraph_counts_the_capability_gates_the_code_has(self) -> None:
        # Nothing else in the suite pins this, and the paragraph is the one an
        # auditor of a `--host` bind reads. It said eight of nine had nothing to
        # authenticate with, which erases the one POST boundary a remote client
        # genuinely cannot cross.
        source = (SERVER_PATH.parent / "compass_runtime" / "http_api.py").read_text(
            encoding="utf-8"
        )
        do_post = source[source.index("def do_POST(self)") :]
        table = do_post[do_post.index("route = {") : do_post.index("}.get(path)")]
        # The exact-match table, plus the one prefix route matched ahead of it.
        routes = len(re.findall(r'"(/api/[a-z/-]+)":', table)) + int(
            'path.startswith("/api/events/")' in do_post
        )
        # A gate asked for in a route group's file, or in the focused assembly, is a gate all
        # the same.
        focused = (SERVER_PATH.parent / "compass_runtime" / "focused_context.py").read_text(
            encoding="utf-8"
        )
        gated = len(
            re.findall(
                r"\bcoordinator\.(?:focus_)?authorized\(",
                "".join(handler_sources().values()) + focused,
            )
        )
        self.assertEqual(29, routes)
        # The three goal check hook routes share one gate.
        self.assertEqual(3, gated)
        self.assertIn("Writing is the twenty-nine POST routes", self.KEPT_FLAT)
        self.assertIn(
            "There is nothing to authenticate with on twenty-four of them", self.KEPT_FLAT
        )
        self.assertIn("Five carry a capability and they are not worth the same.", self.KEPT_FLAT)

    def test_the_copied_correction_route_is_named_counted_and_its_residual_stated(self) -> None:
        # DRC-4678: the thirteenth mutating endpoint and the sixth disk writer, the
        # local-process residual, where the digests live and what clears them, and the
        # exemption of a reader's edits inside a copied correction from the floor.
        # Named roles retain the security facts without the obsolete mutating/disk
        # totals, which already omitted settings before long discard was added.
        self.assertIn(
            "`POST /api/reading-long-discard` retires a verified-dead terminal job's "
            "superseded recovery marker without stopping a model or refunding calls.",
            self.KEPT_FLAT,
        )
        self.assertIn("`POST /api/correction/copied`", self.KEPT_FLAT)
        self.assertIn("`compass-copied-corrections.json`", self.READINGS_FLAT)
        self.assertIn(
            "any process that can reach the loopback route can record a digest", self.READINGS_FLAT
        )
        self.assertIn(
            "Reader edits inside a copied correction are exempt from the later-direction floor",
            self.READINGS_FLAT,
        )

    def test_the_documented_framing_header_is_the_one_the_server_sends(self) -> None:
        # The paragraph sits in Known and accepted, beside the capability count
        # this class already pins, and it is bound here because its motivation
        # is this section's: the served document carries the focus capability,
        # so a framed board is a raise one lured click away.
        #
        # The quantifier rides with the sentence it qualifies rather than as the
        # trailing fragment this first pinned. "carries `Content-Security-Policy:
        # ...`" on its own survives a rewrite to "The page response carries ...",
        # which is a far smaller promise passing for the one made here.
        self.assertIn(
            "Every response the server composes carries "
            "`Content-Security-Policy: frame-ancestors 'none'; object-src 'none'; "
            "base-uri 'none'`, with the three "
            "exceptions named below",
            self.KEPT_FLAT,
        )
        # The methods of every route group beside the core's, so a writer in any of them counts.
        methods = handler_methods()
        # The focused assembly is handed no response to compose, so the inventory below is whole.
        focused = (SERVER_PATH.parent / "compass_runtime" / "focused_context.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("send_response(", focused)
        self.assertEqual([], handler_helpers_naming("send_response"))
        # Header values are exercised over HTTP in test_http_api. This inventory
        # keeps the documented exceptions tied to every independent header writer.
        csp = '"Content-Security-Policy"'
        self.assertIn(csp, methods["_send"])
        # The count, not just the names. The prose shipped claiming two carve-outs
        # while the code had three, because `_ask_poll` composes its own 204 and
        # nothing named it. The terminal upgrade now adds the same header as
        # `_send`; the two writers without it, plus `send_error` bodies, remain
        # the three exceptions. Pin both sets so another writer cannot bypass
        # this contract silently.
        #
        # Named rather than narrowed to "every response `_send` composes": a
        # reader of this section can count responses over the socket with curl,
        # and cannot check the reach of a private helper without the source. The
        # neighbouring promises in this section are counts earned the same way.
        self.assertEqual(
            {"_send", "_stream_forever", "_ask_poll", "_interaction_stream"},
            {name for name, body in methods.items() if "self.send_response(" in body},
        )
        self.assertEqual(
            {"_send", "_interaction_stream"},
            {name for name, body in methods.items() if csp in body},
        )
        self.assertIn("Three responses are outside it, deliberately", self.KEPT_FLAT)
        for carve_out in (
            "`/api/stream` writes its own headers and an event stream has nothing to click",
            "a `send_error` body is the standard library's error template",
            "the `204` a poll of `/api/ask/<id>` returns while no answer has arrived",
        ):
            with self.subTest(carve_out=carve_out):
                self.assertIn(carve_out, self.KEPT_FLAT)
        # If the stream ever routes through `_send`, the prose is what goes
        # stale, not the code.
        self.assertNotIn("self._send(", methods["_stream_forever"])

    def test_the_response_the_contract_promises_is_the_one_the_route_sends(self) -> None:
        self.assertIn("The response is a single boolean saying whether a focus happened", self.FLAT)
        source = (SERVER_PATH.parent / "compass_runtime" / "http_api.py").read_text(
            encoding="utf-8"
        )
        handler = source[source.index("def _focus(self)") : source.index("def do_POST(self)")]
        self.assertIn('{"focused": focused}', handler)
        for echoed in ("target", "tty", "pane", "socket"):
            with self.subTest(field=echoed):
                self.assertNotIn(f'"{echoed}":', handler)
        self.assertIn('"reason": "stale-capability"', handler)


class ReaderStateInventoryTest(unittest.TestCase):
    """`docs/design-reader-state.md` against the render it describes (DRC-4446).

    The rule for what outlives a redraw used to live in per-lane comment blocks,
    which is how three lanes shipped without one and were each found separately
    after the fact. A comment citation cannot be checked; these are the checks
    the document bought.
    """

    ROOT = SERVER_PATH.parents[3]
    WEB = SERVER_PATH.parent / "compass_runtime" / "web"
    DOC_NAME = "docs/design-reader-state.md"
    DOC = (SERVER_PATH.parents[3] / DOC_NAME).read_text(encoding="utf-8")

    def rows(self) -> dict[str, tuple[str, str]]:
        """The inventory table, keyed by its first cell."""
        found = {}
        for line in self.DOC.splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) != 3 or cells[1] in {"Across a redraw", "---"}:
                continue
            found[cells[0]] = (cells[1], cells[2])
        return found

    def test_both_split_out_lanes_carry_a_verdict_and_a_reason(self) -> None:
        rows = self.rows()
        for lane in ("The document scroll offset", "A text selection over rendered text"):
            with self.subTest(lane=lane):
                self.assertIn(lane, rows)
                verdict, where = rows[lane]
                self.assertTrue(verdict)
                self.assertIn("#", where)


class ClaudeReaderLimitIsSaidInTwoPlacesTest(unittest.TestCase):
    """The README's limits line and the how-to popup say the Claude reader's limit in the same words.

    The owner ruled on 2026-10-14 that the sentence goes in both, and the popup is a React page the
    README cannot link a heading in, so only a comparison keeps the two from drifting apart.
    """

    ROOT = SERVER_PATH.parents[3]
    SENTENCE = (
        "The Claude reader's accuracy check has not passed, and its latest correction is "
        "unmeasured, so read a level as an account of the evidence, not a measurement."
    )

    def test_the_readme_says_it(self) -> None:
        readme = re.sub(r"\s+", " ", (self.ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn(self.SENTENCE, readme)

    def test_the_how_to_popup_draws_the_constant_that_says_it(self) -> None:
        sentences = (self.ROOT / "frontend/src/drift/sentences.ts").read_text(encoding="utf-8")
        self.assertIn(f'CLAUDE_READER_LIMIT =\n  "{self.SENTENCE}"', sentences)
        how_to = (self.ROOT / "frontend/src/intent/HowTo.tsx").read_text(encoding="utf-8")
        self.assertIn("{CLAUDE_READER_LIMIT}", how_to)


class TheLiveMonitorIsSaidToCallAModelTest(unittest.TestCase):
    """The Live monitor calls Haiku about once a minute while a session is viewed, and every page says so.

    The owner ruled it on 2026-10-23 (DEC-26's amendment of that date). The model-free estimate is the
    monitor's fallback and still calls no model, so a sentence may say that of the estimate and may not say
    it of the monitor.
    """

    ROOT = SERVER_PATH.parents[3]
    PAGES = (
        "README.md",
        "docs/how-it-works.md",
        "HOW_TO_USE.md",
        *MOVED_GUIDES,
        *OTHER_GUIDES,
        "HOW_TO_USE_TERMINAL.md",
        "MANUAL.md",
        "SECURITY.md",
        *SECURITY_PAGES,
        "docs/promise-map.md",
        "compass/skills/compass/SKILL.md",
        "compass/skills/compass/reference/dashboard.md",
        "compass/skills/compass/reference/intent-and-drift.md",
        "compass/skills/compass/reference/notifications.md",
        "compass/skills/compass/reference/options.md",
    )

    def _text(self, relative: str) -> str:
        return re.sub(r"\s+", " ", (self.ROOT / relative).read_text(encoding="utf-8"))

    def test_no_user_facing_page_says_the_monitor_calls_no_model(self) -> None:
        retired = re.compile(
            r"(?i)live monitor[^.]{0,240}(calls no model|with no model call|needs no model|never sent to the server)"
        )
        for relative in self.PAGES:
            with self.subTest(page=relative):
                self.assertIsNone(retired.search(self._text(relative)))

    def test_no_shipped_docstring_says_the_monitor_calls_no_model(self) -> None:
        runtime = SERVER_PATH.parent / "compass_runtime"
        retired = re.compile(
            r"(?i)live monitor[^.]{0,200}(calls no model|with no model call|needs no model)"
        )
        for path in sorted(runtime.glob("*.py")):
            with self.subTest(module=path.name):
                self.assertIsNone(
                    retired.search(re.sub(r"\s+", " ", path.read_text(encoding="utf-8")))
                )

    def test_the_pages_say_it_calls_haiku_and_the_accuracy_check_has_not_run(self) -> None:
        # The README's "How it works" section moved to docs/how-it-works.md, which now says it.
        for relative in (
            "docs/how-it-works.md",
            "docs/promise-map.md",
            "compass/skills/compass/reference/intent-and-drift.md",
        ):
            text = self._text(relative)
            with self.subTest(page=relative):
                self.assertIn("Live monitor · Haiku", text)
                self.assertRegex(text, r"(?i)accuracy check has not been run")
                self.assertRegex(text, r"(?i)about once a minute")

    def test_security_lists_the_monitor_with_what_it_sends_and_every_stop(self) -> None:
        text = self._text("docs/security/readings.md")
        raw = security_text("SECURITY.md")
        row = next(line for line in raw.splitlines() if line.startswith("| A Live monitor check"))
        for stop in (
            "the switch",
            "last holder leaving or lapsing",
            "hidden tab cannot drive checks",
            "session end",
            "Pause all AI use (`--pause-model-calls`)",
            "`--no-observer-model`",
            "browser holders also stop at their consent deadline or No",
        ):
            self.assertIn(stop, row)
        self.assertIn("--claude-monitor-model", text)
        self.assertIn("Haiku", row)

    def test_pause_lists_the_monitor_and_the_amendment_heading_is_unchanged(self) -> None:
        summary = (self.ROOT / "docs/design-session-summary.md").read_text(encoding="utf-8")
        self.assertIn(
            "### Amended 2026-10-19: Pause model calls, with the summaries switch nested under it",
            summary,
        )
        later = summary.split("### Amended 2026-10-19: Pause model calls", 1)[1]
        heading = re.search(
            r"^### Amended 2026-10-23 \(owner\): the Live monitor[^\n]*$", later, re.MULTILINE
        )
        self.assertIsNotNone(heading)
        self.assertIn(
            "Pause model calls",
            later.split(heading.group(0), 1)[1].split("\n### ", 1)[0] if heading else "",
        )
        self.assertIn("the Live monitor", self._text("docs/promise-map.md"))
        self.assertRegex(
            self._text("docs/promise-map.md"),
            r"Pause all AI use stops every model call \(\[the list\]\([^)]*options\.md#what-pause-all-ai-use-stops\)\)",
        )

    def test_a_person_knows_when_terminal_monitoring_spends_with_nobody_watching(self) -> None:
        text = self._text("docs/promise-map.md")
        self.assertIn(
            "The Live monitor calls a model while a reader views the session, or, when started "
            "from the terminal with `--monitor`, after new work in that session until it is "
            "turned off or the session ends, under its caps.",
            text,
        )


class OneNamePerThingTest(unittest.TestCase):
    ROOT = SERVER_PATH.parents[3]
    PROSE_FILES = (
        "README.md",
        "HOW_TO_USE.md",
        *MOVED_GUIDES,
        "HOW_TO_USE_TERMINAL.md",
        "MANUAL.md",
        "COMPATIBILITY.md",
        "SECURITY.md",
        *SECURITY_PAGES,
        "docs/how-it-works.md",
        GUIDE_WORK_MAP,
        "docs/promise-map.md",
    )

    def read(self, relative: str) -> str:
        return (self.ROOT / relative).read_text(encoding="utf-8")

    def test_a_link_to_a_renamed_heading_still_lands_on_it(self) -> None:
        for relative, old_id, heading in (
            (GUIDE_PROGRESS, "analyze-a-session", "# Check progress"),
            (
                "SECURITY.md",
                "analyze-drift-cancel-and-copied-corrections",
                "### Check progress, Cancel and copied corrections",
            ),
            ("SECURITY.md", "unasked-readings", "## Unasked checks"),
            (
                "docs/security/readings.md",
                "analyze-drift-cancel-and-copied-corrections",
                "### Check progress, Cancel and copied corrections",
            ),
            ("docs/security/readings.md", "unasked-readings", "## Unasked checks"),
            (
                "HOW_TO_USE_TERMINAL.md",
                "preview-the-plan-summary",
                "## Preview the Work map summary",
            ),
            (
                GUIDE_WORK_MAP,
                "optional-session-summary",
                "## Optional Work map summary",
            ),
        ):
            with self.subTest(old_id=old_id):
                anchor = f'<a id="{old_id}"></a>'
                self.assertRegex(
                    self.read(relative),
                    re.escape(anchor) + r"(<a [^>]*></a>)?\n\n" + re.escape(heading) + "\n",
                )

    def test_a_reader_meets_one_name_for_unasked_checks(self) -> None:
        stray = re.compile(r"(?i)(?<!-)\bunasked (drift checks|readings?|lane|reader)\b")
        for relative in self.PROSE_FILES:
            with self.subTest(file=relative):
                self.assertIsNone(stray.search(self.read(relative)))

    def test_a_reader_meets_one_spelling_for_the_install_folder(self) -> None:
        for relative in (
            "compass/skills/compass/reference/notifications.md",
            "HOW_TO_USE.md",
            *MOVED_GUIDES,
        ):
            with self.subTest(file=relative):
                self.assertNotIn("{baseDir}", self.read(relative))

    def test_the_compatibility_title_names_no_subset_of_the_harnesses(self) -> None:
        title = self.read("COMPATIBILITY.md").splitlines()[0]
        self.assertEqual("# Compass compatibility across harnesses", title)

    def test_the_work_map_summary_is_not_called_a_session_summary(self) -> None:
        for relative in (
            GUIDE_WORK_MAP,
            "docs/how-it-works.md",
            "HOW_TO_USE_TERMINAL.md",
        ):
            with self.subTest(file=relative):
                text = self.read(relative)
                self.assertNotRegex(text, r"(?i)optional session summary|plan summary|lane summary")
        self.assertIn("calls no model", self.read(GUIDE_WORK_MAP))

    def test_codex_hooks_have_one_procedure_that_names_the_measured_prompt(self) -> None:
        how = self.read(GUIDE_CODEX_HOOKS).split("# Approve Codex lifecycle hooks", 1)[1]
        reference = (
            self.read("compass/skills/compass/reference/notifications.md")
            .split("### Codex", 1)[1]
            .split("\n### ", 1)[0]
        )
        for name, text in ((GUIDE_CODEX_HOOKS, how), ("notifications.md", reference)):
            with self.subTest(file=name):
                for word in (
                    "0.177.4",
                    "Hooks need review",
                    "Review hooks",
                    "Trust all and continue",
                    "Continue without trusting",
                ):
                    self.assertIn(word, text)
                self.assertNotIn("trust each hook once", text)
        self.assertNotIn("the same hook sources", how)
        self.assertNotIn("noninteractive child", how)


# Every heading the old HOW_TO_USE.md had, as GitHub spelled its anchor, and the two explicit ids
# and one name that older links used. A link from outside the repository can still carry one.
OLD_HOW_TO_USE_ANCHORS = (
    "find-the-copy-your-commands-will-run",
    "ask-compass-from-inside-a-session",
    "when-python3-is-older-than-312",
    "let-a-session-ask-you-a-question",
    "before-either-harness",
    "claude-code-nothing-to-register-one-permission-to-grant",
    "register-the-mcp-server-in-codex",
    "antigravity-and-gemini-cli-cannot-register-it",
    "checking-it-worked",
    "the-off-switch",
    "what-the-session-experiences",
    "make-the-board-live-rather-than-polled",
    "install-or-migrate-droid-hooks",
    "report-pi-extension-prompts",
    "report-opencode-permission-waits",
    "see-why-a-harness-is-missing",
    "list-a-projects-checks",
    "move-it-ports-a-second-dashboard-and-where-state-lives",
    "point-each-client-at-the-new-port",
    "check-progress",
    "analyze-a-session",
    "when-claude-code-settings-stop-a-check",
    "alert-once-on-a-workflow-stage",
    "read-a-gitlab-merge-requests-pipeline",
    "set-up-work-map",
    "set-up-the-plan-board",
    "give-a-new-session-its-work-map-summary",
    "give-a-new-session-its-summary",
    "turn-a-feature-off",
    "select-the-claude-reading-model",
    "move-the-historys-two-bounds",
    "usage-and-quota",
    "show-waiting-sessions-and-quota-in-the-claude-code-status-line",
    "a-status-line-of-its-own",
    "a-status-line-you-already-have-such-as-barista",
    "show-claudes-allowance-on-the-board-from-your-status-line",
    "checking-it-worked-on-your-own-status-line",
    "reach-nudges-away-from-the-desk",
    "quiet-hours",
    "stop-a-dashboard-and-unstick-a-port",
    "troubleshooting",
    "nest-a-launched-run-under-its-coordinator",
    "approve-codex-lifecycle-hooks",
)


# The three guide paths that shipped in a release and were then renamed, each as a redirect file,
# with every anchor the file had on the base (explicit ids and heading slugs, copied from the base
# tree) and the section of the new guide it points to. A board already installed, or a released
# page, can link any of them.
OLD_GUIDE_REDIRECTS = {
    "docs/how-to/05-plan-board.md": (
        "17-work-map.md",
        {
            "add-steps-to-a-file-based-goal": "add-steps-to-a-file-based-goal",
            "fix-a-refused-setting": "fix-a-refused-setting",
            "let-your-agent-set-it-up": "let-your-agent-set-it-up",
            "limit-branch-keys-to-your-repositories": "limit-branch-keys-to-your-repositories",
            "limit-linear-branch-keys": "limit-branch-keys-to-your-repositories",
            "linking-sessions-to-lanes": "see-which-sessions-work-on-each-item",
            "optional-give-each-new-session-its-lane-summary": "optional-work-map-summary",
            "optional-session-summary": "optional-work-map-summary",
            "optional-work-map-summary": "optional-work-map-summary",
            "pause-or-turn-off-work-map": "pause-or-turn-off-work-map",
            "read-a-linear-project": "read-a-linear-project",
            "read-a-workspace-project": "read-a-linear-project",
            "see-which-sessions-work-on-each-item": "see-which-sessions-work-on-each-item",
            "set-it-up-yourself": "set-it-up-yourself",
            "set-up-a-github-plan": "set-up-a-github-plan",
            "set-up-the-plan-board": "set-up-work-map",
            "set-up-work-map": "set-up-work-map",
            "show-tracker-asks": "show-tracker-asks",
            "turn-the-plan-board-off": "pause-or-turn-off-work-map",
        },
    ),
    "docs/how-to/05-work-map-reference.md": (
        "18-work-map-settings.md",
        {
            "branch-matching-limits": "branch-matching-limits",
            "files-to-read": "files-to-read",
            "issue-text-and-done-when": "issue-text-and-done-when",
            "item-state-from-a-tracker-table": "item-state-from-a-tracker-table",
            "linear-branch-keys-across-repositories": "linear-branch-keys-across-repositories",
            "links-and-privacy-markers": "links-and-privacy-markers",
            "private-folders": "private-folders",
            "rare-git-setups": "rare-git-setups",
            "status-words": "status-words",
            "tracker-settings": "tracker-settings",
            "what-an-item-says-about-its-sessions": "what-an-item-says-about-its-sessions",
            "what-compass-reads-from-git": "what-compass-reads-from-git",
            "what-sources-can-say": "what-sources-can-say",
            "when---diagnose-refuses-something": "when---diagnose-refuses-something",
            "where-the-file-lives": "where-the-file-lives",
            "work-map-settings-reference": "work-map-settings-reference",
        },
    ),
    "docs/how-to/08-paseo-plugin.md": (
        "27-paseo-plugin.md",
        {
            "before-you-start": "before-you-start",
            "install-the-plugin": "install-the-plugin",
            "open-the-panel": "open-the-panel",
            "read-the-workspace-badge": "read-the-workspace-badge",
            "start-compass": "start-compass",
            "steer-the-agent-back": "steer-the-agent-back",
            "use-compass-in-paseo": "use-compass-in-paseo",
            "when-the-panel-says-something-is-wrong": "when-the-panel-says-something-is-wrong",
        },
    ),
}


class HowToGuidesAreGuardedTest(unittest.TestCase):
    """The how-to folder is one guide per task, numbered in the index's order, and HOW_TO_USE.md only points."""

    ROOT = SERVER_PATH.parents[3]
    OLD_GUIDE_PATHS = tuple(OLD_GUIDE_REDIRECTS)

    def read(self, relative: str) -> str:
        return (self.ROOT / relative).read_text(encoding="utf-8")

    def test_every_numbered_guide_is_named_by_a_guard_list(self) -> None:
        on_disk = {
            path.relative_to(self.ROOT).as_posix()
            for path in (self.ROOT / "docs/how-to").glob("[0-9][0-9]-*.md")
        }
        listed = {*MOVED_GUIDES, *OTHER_GUIDES, *self.OLD_GUIDE_PATHS}
        self.assertEqual(listed, on_disk, "Name a new guide in MOVED_GUIDES or OTHER_GUIDES")

    def test_the_guides_are_numbered_in_the_indexs_order_with_no_gap(self) -> None:
        links = re.findall(
            r"^(\d+)\. \[[^\]]+\]\((\d\d)-[a-z0-9-]+\.md\)$",
            self.read("docs/how-to/README.md"),
            re.MULTILINE,
        )
        self.assertEqual(list(range(1, len(links) + 1)), [int(n) for n, _ in links])
        for number, prefix in links:
            with self.subTest(number=number):
                self.assertEqual(int(number), int(prefix))
        self.assertEqual(29, len(links))

    def test_the_index_links_every_guide_once_and_no_how_to_use_anchor(self) -> None:
        index = self.read("docs/how-to/README.md")
        self.assertNotIn("HOW_TO_USE.md", index)
        linked = re.findall(r"\]\((\d\d-[a-z0-9-]+\.md)\)", index)
        self.assertEqual(len(linked), len(set(linked)))
        self.assertEqual({Path(name).name for name in (*MOVED_GUIDES, *OTHER_GUIDES)}, set(linked))

    def test_a_link_to_a_section_of_the_old_page_lands_on_a_line_that_names_its_guide(self) -> None:
        index = self.read("HOW_TO_USE.md")
        landed = dict(
            re.findall(
                r'^- <a id="([a-z0-9-]+)"></a>\[[^\]]+\]\((docs/how-to/[^)#]+\.md)(?:#[^)]*)?\)$',
                index,
                re.MULTILINE,
            )
        )
        self.assertEqual(set(OLD_HOW_TO_USE_ANCHORS), set(landed))
        for anchor, target in landed.items():
            with self.subTest(anchor=anchor):
                self.assertTrue((self.ROOT / target).is_file())
        self.assertNotRegex(index, r"(?m)^#{3,} ", "A pointer is a line, not a stub heading")
        self.assertIn("(README.md#where-to-read-next)", index)

    def test_each_old_guide_path_is_a_short_redirect_to_its_new_guide(self) -> None:
        for relative, (target, _anchors) in OLD_GUIDE_REDIRECTS.items():
            with self.subTest(path=relative):
                stub = self.read(relative)
                self.assertIn(f"({target})", stub)
                self.assertIn(
                    f"raw.githubusercontent.com/spacedock-dev/compass/v<version>/docs/how-to/{target}",
                    stub,
                )
                self.assertLess(len(stub), 4000, "A redirect, not a second copy of the guide")
                self.assertNotIn("## ", stub, "A pointer is a line, not a stub heading")

    def test_a_link_to_a_section_of_an_old_guide_path_lands_on_a_line_that_names_its_new_section(
        self,
    ) -> None:
        heading_slugs = importlib.import_module("scripts.validate_plugins").heading_slugs
        pointer = re.compile(
            r'^- ((?:<a id="[a-z0-9-]+"></a>)+)\[[^\]]+\]\(([^)#]+\.md)#([^)]+)\)$', re.MULTILINE
        )
        for relative, (target, anchors) in OLD_GUIDE_REDIRECTS.items():
            with self.subTest(path=relative):
                stub = self.read(relative)
                landed = {}
                for ids, guide, fragment in pointer.findall(stub):
                    self.assertEqual(target, guide)
                    for anchor in re.findall(r'<a id="([a-z0-9-]+)"></a>', ids):
                        landed[anchor] = fragment
                self.assertEqual(anchors, landed)
                # Every explicit id in the file is one of those pointers; none sits loose.
                self.assertEqual(set(anchors), set(re.findall(r'<a (?:id|name)="([^"]+)"', stub)))
                resolves = heading_slugs(self.ROOT / "docs/how-to" / target)
                for anchor, fragment in anchors.items():
                    self.assertIn(fragment, resolves, f"{anchor} points to a section that moved")

    def test_the_index_claims_only_what_was_run_and_guide_24_says_what_was_not(self) -> None:
        index = " ".join(self.read("docs/how-to/README.md").split())
        self.assertIn("was run before it was written down, except guide 24's port commands", index)
        self.assertIn("Where something could not be run, the guide says so.", index)
        stop = " ".join(self.read("docs/how-to/24-stop-dashboard.md").split())
        self.assertIn("were copied from the skill and not run for this guide", stop)

    def test_the_ask_lane_guide_opens_with_before_you_start(self) -> None:
        guide = self.read("docs/how-to/04-ask-lane.md")
        self.assertIn(
            "\n## Before you start\n\n- Set `SKILL` to your Compass skill directory", guide
        )
        self.assertIn("**Security.**", guide.split("\n## ", 2)[1])

    def test_no_human_guide_links_the_skill_body(self) -> None:
        for relative in (
            "HOW_TO_USE.md",
            "docs/how-to/README.md",
            "docs/promise-map.md",
            "COMPATIBILITY.md",
            *MOVED_GUIDES,
            *OTHER_GUIDES,
        ):
            with self.subTest(page=relative):
                self.assertNotRegex(self.read(relative), r"\]\([^)]*SKILL\.md")

    def test_a_guide_that_needs_the_installed_copy_says_how_to_find_it(self) -> None:
        for relative in MOVED_GUIDES[1:]:
            text = self.read(relative)
            if relative.endswith("26-troubleshooting.md"):
                continue  # It is the section the others link.
            if "$SKILL" not in text and "<skill-dir>" not in text:
                continue
            with self.subTest(guide=relative):
                self.assertRegex(
                    text, r"\]\((?:\.\./how-to/)?26-troubleshooting\.md#several-installed-copies\)"
                )
                self.assertNotIn("(01-find-launcher.md)", text, "Guide 1 is only a redirect now")


# The guides that change a setting, install something or wire a harness up. Each ends its steps
# with a "Check it worked" section that names what the reader sees. The rest are reference-shaped:
# they find, read, stop, turn off or explain, and have no result to check. Paseo's own check is
# step 3 of its install section and its panel table.
SETUP_GUIDES = (
    "docs/how-to/02-old-python.md",
    "docs/how-to/04-ask-lane.md",
    "docs/how-to/05-live-board.md",
    "docs/how-to/06-codex-hooks.md",
    "docs/how-to/07-droid-hooks.md",
    "docs/how-to/08-pi-prompts.md",
    "docs/how-to/09-opencode-waits.md",
    "docs/how-to/11-nest-a-run.md",
    "docs/how-to/14-project-checks.md",
    "docs/how-to/15-gitlab-pipeline.md",
    "docs/how-to/16-stage-alert.md",
    "docs/how-to/17-work-map.md",
    "docs/how-to/19-usage-quota.md",
    "docs/how-to/20-status-line.md",
    "docs/how-to/21-reach-nudges.md",
    "docs/how-to/22-quiet-hours.md",
    "docs/how-to/23-ports-and-state.md",
    "docs/how-to/28-goal-check.md",
    "docs/how-to/29-qwen-code.md",
)
REFERENCE_GUIDES = (
    "docs/how-to/01-find-launcher.md",
    "docs/how-to/03-ask-from-a-session.md",
    "docs/how-to/10-missing-harness.md",
    "docs/how-to/12-check-progress.md",
    "docs/how-to/13-managed-settings.md",
    "docs/how-to/18-work-map-settings.md",
    "docs/how-to/24-stop-dashboard.md",
    "docs/how-to/25-turn-off.md",
    "docs/how-to/26-troubleshooting.md",
    "docs/how-to/27-paseo-plugin.md",
)
# The setup guides whose check, or a part of it, was not run for the guide, because it needs a
# signed-in harness, a model call, a tracker or a host the run did not have. Each says so in
# the words guide 24 uses. Add a guide here only after saying what was not run.
CHECK_NOT_RUN_IN = (
    "docs/how-to/04-ask-lane.md",
    "docs/how-to/05-live-board.md",
    "docs/how-to/06-codex-hooks.md",
    "docs/how-to/08-pi-prompts.md",
    "docs/how-to/09-opencode-waits.md",
    "docs/how-to/14-project-checks.md",
    "docs/how-to/15-gitlab-pipeline.md",
    "docs/how-to/16-stage-alert.md",
    "docs/how-to/17-work-map.md",
    "docs/how-to/19-usage-quota.md",
    "docs/how-to/29-qwen-code.md",
)


RUNTIME = "compass/skills/compass/compass_runtime/"
GLOSSARY = "frontend/src/language/glossary.ts"


def footer_line() -> str:
    """The status line as composed for one other session waiting and one harness that cannot say."""
    return terminal_footer.compose_footer({}, terminal_footer.Line(1, ("Droid",)), 0)


def state_file_name() -> str:
    return Path(lifecycle.state_path(make_config(), 4871)).name


# What each setup guide's check quotes, word for word. Each row is the words the guide prints, the
# file that prints them or a function that composes them, and the words to find there (the guide's
# own, when the row names none).
# A file of "" is a program Compass does not own: a harness's output or a command the reader
# types. A wording change in a guide or in its source turns the test red, so a check cannot drift
# from what the board and the commands say.
CHECK_WORDS: dict[str, tuple[tuple[str, str | Callable[[], str], tuple[str, ...]], ...]] = {
    "docs/how-to/02-old-python.md": (
        (
            "Compass needs Python 3.12 or newer",
            "compass/skills/compass/launch.py",
            ("Compass needs Python ", " or newer"),
        ),
        ("--diagnose", "", ()),
    ),
    "docs/how-to/04-ask-lane.md": (
        ("Compass: running on port 4601", RUNTIME + "lifecycle.py", ("Compass: running on port ",)),
        ("folder not trusted", "", ()),
    ),
    "docs/how-to/05-live-board.md": (
        ("Waiting on you", RUNTIME + "terminal_sessions.py", ()),
        (
            "Waiting for: Block reported",
            RUNTIME + "terminal_sessions.py",
            ("Waiting for: ", "Block reported"),
        ),
        ("http://127.0.0.1:4553/api/notify", "compass/skills/compass/notify_hook.py", ()),
        ("a URL, not a port", "", ()),
    ),
    "docs/how-to/06-codex-hooks.md": (
        ("Waiting on you", RUNTIME + "terminal_sessions.py", ()),
        (
            "Waiting for: Block reported",
            RUNTIME + "terminal_sessions.py",
            ("Waiting for: ", "Block reported"),
        ),
    ),
    "docs/how-to/07-droid-hooks.md": (
        ("Idle, no finished turn seen", RUNTIME + "terminal_sessions.py", ()),
        ("Ended", RUNTIME + "terminal_sessions.py", ()),
        ("compass@compass", "", ()),
        ("Enabled", "", ()),
    ),
    "docs/how-to/08-pi-prompts.md": (
        ("Waiting on you", RUNTIME + "terminal_sessions.py", ()),
        ("Waiting for input", RUNTIME + "aggregate.py", ()),
        ("Failed to load extension", "", ()),
    ),
    "docs/how-to/09-opencode-waits.md": (
        ("Waiting on you", RUNTIME + "terminal_sessions.py", ()),
        ("Waiting for input", RUNTIME + "aggregate.py", ()),
    ),
    "docs/how-to/11-nest-a-run.md": (
        (
            "Group: Parser team (from parent)",
            RUNTIME + "terminal_sessions.py",
            ("Group: ", " (from parent)"),
        ),
        ("Child of", RUNTIME + "terminal_sessions.py", ()),
    ),
    "docs/how-to/14-project-checks.md": (
        ("Reader-listed checks", RUNTIME + "diagnostics.py", ()),
        ("command(s) for", RUNTIME + "diagnostics.py", ()),
        ("none listed", RUNTIME + "diagnostics.py", ()),
        ("not read:", RUNTIME + "diagnostics.py", ()),
        ("ignored: cannot fail", RUNTIME + "diagnostics.py", ("ignored: ",)),
        ("counted because you listed it", RUNTIME + "reading_records.py", ()),
    ),
    "docs/how-to/15-gitlab-pipeline.md": (
        (
            "glab is not signed in, so run glab auth login to let Compass read them",
            "frontend/src/drift/sentences.ts",
            (),
        ),
        ("glab auth status", "", ()),
    ),
    "docs/how-to/16-stage-alert.md": (("Show technical details", GLOSSARY, ()),),
    "docs/how-to/17-work-map.md": (
        ("Plan settings", RUNTIME + "diagnostics.py", ()),
        ("branch missing", RUNTIME + "git_status.py", ()),
        ("Lane state:", RUNTIME + "plan/publish.py", ()),
        ("Progress:", RUNTIME + "plan/publish.py", ()),
    ),
    "docs/how-to/19-usage-quota.md": (
        ("Your AI allowance", GLOSSARY, ()),
        ("--no-usage", "", ()),
    ),
    "docs/how-to/20-status-line.md": (
        ("1 waiting", footer_line, ()),
        ("waits not reported for", footer_line, ()),
        ('{"ok":true,"usage":1}', RUNTIME + "quota.py", ('"ok": True, "usage"',)),
        ('"usage":0', RUNTIME + "quota.py", ('"usage": 0',)),
        ("--no-usage", "", ()),
    ),
    "docs/how-to/21-reach-nudges.md": (
        ("finished_unread", RUNTIME + "reach.py", ()),
        ("needs_input", RUNTIME + "reach.py", ()),
    ),
    "docs/how-to/22-quiet-hours.md": (
        ("in_quiet_hours", RUNTIME + "aggregate.py", ()),
        (
            '{"ok":true,"suppressed":"quiet_hours"}',
            RUNTIME + "notifications.py",
            ('"suppressed": "quiet_hours"',),
        ),
    ),
    "docs/how-to/23-ports-and-state.md": (
        ("Compass: running on port 4871", RUNTIME + "lifecycle.py", ("Compass: running on port ",)),
        ("compass-4871.json", state_file_name, ()),
    ),
    "docs/how-to/28-goal-check.md": (
        ("Waiting since", RUNTIME + "terminal_auto_steer.py", ()),
        (
            "Goal checks need a goal you have saved, so they stay off",
            RUNTIME + "terminal_auto_steer.py",
            (),
        ),
        ("Goal checks are off for this session", RUNTIME + "terminal_auto_steer.py", ()),
        ("This session can't receive checks yet", RUNTIME + "terminal_auto_steer.py", ()),
        ("Checks sent", "frontend/src/sessions/GoalCheckCard.tsx", ()),
    ),
    "docs/how-to/29-qwen-code.md": (
        ("Waiting on you", RUNTIME + "terminal_sessions.py", ()),
        ("Stop observed", RUNTIME + "terminal_sessions.py", ()),
        ("Idle, no finished turn seen", RUNTIME + "terminal_sessions.py", ()),
        (
            "Qwen Code needs your permission to use ask_user_question",
            "compass/skills/compass/event_hook.py",
            ("Qwen Code needs your permission to use ", "ask_user_question"),
        ),
    ),
}


class HowToChecksTest(unittest.TestCase):
    """Every setup guide ends its steps with a check the reader can run, and says what was not run."""

    ROOT = SERVER_PATH.parents[3]
    HEADING = "## Check it worked"

    def check_section(self, relative: str) -> str:
        text = (self.ROOT / relative).read_text(encoding="utf-8")
        self.assertEqual(1, text.count(f"\n{self.HEADING}\n"), f"{relative}: one check section")
        return text.split(f"\n{self.HEADING}\n", 1)[1].split("\n## ", 1)[0]

    def test_every_numbered_guide_is_either_a_setup_guide_or_reference_shaped(self) -> None:
        on_disk = {
            path.relative_to(self.ROOT).as_posix()
            for path in (self.ROOT / "docs/how-to").glob("[0-9][0-9]-*.md")
        }
        stubs = set(OLD_GUIDE_REDIRECTS)
        self.assertEqual(
            on_disk - stubs,
            {*SETUP_GUIDES, *REFERENCE_GUIDES},
            "Say whether a new guide is a setup guide in test_documentation.py",
        )
        self.assertFalse(set(SETUP_GUIDES) & set(REFERENCE_GUIDES))

    def test_a_setup_guide_ends_its_steps_with_a_check_that_names_what_the_reader_sees(
        self,
    ) -> None:
        for relative in SETUP_GUIDES:
            with self.subTest(guide=relative):
                section = self.check_section(relative)
                self.assertGreater(len(section.strip()), 200, "A heading with nothing under it")
                command = r"```|`[^`]*(?:--[a-z]|launch\.py|plugin list|glab auth|curl )"
                self.assertRegex(section, command, "Name the command to run and what it prints")
                self.assertRegex(
                    section,
                    r"(?m)^(?:- |\d\. |\| )?.*\b(?:Waiting on you|Working|Ended|Quiet|Needs you|"
                    r"Work map|Your AI allowance|row|prints|reads|shows|lists|says|returns)\b",
                )

    def test_a_check_says_what_it_means_when_the_expected_thing_does_not_appear(self) -> None:
        for relative in SETUP_GUIDES:
            with self.subTest(guide=relative):
                self.assertRegex(self.check_section(relative), r"(?m)^(?:- )?If ")

    def test_a_check_that_was_not_run_says_so_in_guide_24s_words(self) -> None:
        for relative in SETUP_GUIDES:
            with self.subTest(guide=relative):
                section = " ".join(self.check_section(relative).split())
                if relative in CHECK_NOT_RUN_IN:
                    self.assertIn("not run for this guide", section)
                else:
                    self.assertNotIn("not run for this guide", section)

    def test_the_index_says_every_setup_guide_has_the_step_and_what_a_missing_run_looks_like(
        self,
    ) -> None:
        index = " ".join((self.ROOT / "docs/how-to/README.md").read_text(encoding="utf-8").split())
        self.assertIn("Each setup guide ends with Check it worked", index)
        self.assertIn("says so where it was not run", index)

    def test_every_setup_guide_pins_the_words_its_check_quotes(self) -> None:
        self.assertEqual(set(SETUP_GUIDES), set(CHECK_WORDS))

    def test_a_check_quotes_the_words_the_board_and_the_commands_print(self) -> None:
        for relative, rows in CHECK_WORDS.items():
            section = " ".join(self.check_section(relative).split())
            for words, source, source_words in rows:
                with self.subTest(guide=relative, words=words):
                    self.assertIn(words, section, "The check no longer quotes these words")
                    if not source:
                        continue
                    if isinstance(source, str):
                        printed = " ".join((self.ROOT / source).read_text(encoding="utf-8").split())
                    else:
                        printed = source()
                    for found in source_words or (words,):
                        self.assertIn(found, printed, f"{source} no longer prints this")

    def test_no_check_promises_a_speed_the_runs_did_not_measure(self) -> None:
        # A Codex session took about 6 s to read Waiting on you after a PermissionRequest.
        for relative in SETUP_GUIDES:
            with self.subTest(guide=relative):
                self.assertNotIn("Two seconds later", self.check_section(relative))

    def test_a_check_that_posts_to_a_dashboard_says_how_to_name_another(self) -> None:
        notify = (self.ROOT / "compass/skills/compass/notify_hook.py").read_text(encoding="utf-8")
        self.assertIn('DEFAULT_URL = "http://127.0.0.1:4553/api/notify"', notify)
        for relative in (
            "docs/how-to/05-live-board.md",
            "docs/how-to/06-codex-hooks.md",
            "docs/how-to/07-droid-hooks.md",
            "docs/how-to/11-nest-a-run.md",
            "docs/how-to/19-usage-quota.md",
            "docs/how-to/20-status-line.md",
            "docs/how-to/22-quiet-hours.md",
        ):
            with self.subTest(guide=relative):
                section = " ".join(self.check_section(relative).split())
                self.assertRegex(section, r"4553")
                self.assertRegex(section, r"another dashboard|dashboard not on port 4553")

    def test_the_live_board_check_sets_the_port_once_and_never_pastes_a_fixed_one(self) -> None:
        section = self.check_section("docs/how-to/05-live-board.md")
        fences = re.findall(r"```bash\n(.*?)```", section, re.DOTALL)
        self.assertEqual("PORT=4553\n", fences[0], "The port is set on its own line, first")
        for fence in fences[1:]:
            with self.subTest(command=fence.splitlines()[0]):
                self.assertNotIn("4553", fence, "A pasted command must follow PORT")
                self.assertRegex(fence, r'"\$PORT"|:\$PORT/')
        self.assertIn('--sessions --port "$PORT"', section)
        self.assertNotRegex(section, r"--port 4553|claude 4553|claude 4871")

    def test_each_live_board_step_shows_a_change_when_followed_in_order(self) -> None:
        section = " ".join(self.check_section("docs/how-to/05-live-board.md").split())
        order = [
            section.index(words)
            for words in (
                '"hook_event_name":"PermissionRequest"',
                "`Waiting on you`, with `Waiting for: Block reported`",
                "`UserPromptSubmit` in place of `PermissionRequest`",
                "returns to `Working`",
                "Wait until 90 seconds have passed since step 4",
                "`Claude needs your permission to use Bash`",
            )
        ]
        self.assertEqual(sorted(order), order, "Clear the row before the message can show")
        # The hold is the code's own: a prompt keeps a row at Working for this long.
        config = (self.ROOT / RUNTIME / "config.py").read_text(encoding="utf-8")
        self.assertIn("overlay_working_ttl_sec=90,", config, "The 90 s the step waits out")

    def test_the_progress_guide_says_the_cli_must_be_signed_in_and_quotes_what_it_says_if_not(
        self,
    ) -> None:
        guide = " ".join(self.read_guide("docs/how-to/12-check-progress.md").split())
        before = guide.split("## Before you start", 1)[1].split("\n## ", 1)[0]
        self.assertIn("installed **and signed in**", before)
        # The messages as published today. The module that holds them also keeps older sentences
        # for reading saved records, so a search of its source would pass on the wrong one.
        token = reading_wording.WITHHELD_CLAUDE_LOGIN
        quoted = re.search(r'says so: "([^"]+)", then "Next step: ([^"]+)"', before)
        assert quoted is not None, "The guide no longer quotes what a signed-out check says"
        self.assertIn(quoted[1], reading_wording.WITHHELD[token])
        self.assertEqual(drift_steps.STEPS[drift_steps.WITHHELD[token]]["sentence"], quoted[2])

    def test_the_missing_harness_guide_links_the_table_that_says_what_each_result_means(
        self,
    ) -> None:
        guide = self.read_guide("docs/how-to/10-missing-harness.md")
        self.assertIn("](26-troubleshooting.md#a-harness-is-missing)", guide)
        self.assertGreater(
            guide.index("](26-troubleshooting.md#a-harness-is-missing)"), guide.index("--diagnose")
        )

    def test_the_readme_gives_a_claude_code_reader_a_shell_start_with_a_port(self) -> None:
        readme = (self.ROOT / "README.md").read_text(encoding="utf-8")
        row = next(
            line
            for line in readme.splitlines()
            if line.startswith("| Claude Code | `claude plugin")
        )
        self.assertIn('python3 "$SKILL/launch.py" "$SKILL/server.py" --daemon --port 4553', row)
        self.assertIn("(docs/how-to/26-troubleshooting.md#several-installed-copies)", row)

    def read_guide(self, relative: str) -> str:
        return (self.ROOT / relative).read_text(encoding="utf-8")

    def test_the_paseo_guide_keeps_its_own_check(self) -> None:
        paseo = (self.ROOT / "docs/how-to/27-paseo-plugin.md").read_text(encoding="utf-8")
        self.assertIn("Run `paseo plugin ls` and check that `compass` shows `running`.", paseo)
        self.assertIn("| This session |", paseo)


class LauncherDeclarationContractTest(unittest.TestCase):
    def test_the_launcher_examples_use_measured_coordinator_identities_and_retain_hook_trust_guidance(
        self,
    ) -> None:
        root = SERVER_PATH.parents[3]
        how = (root / GUIDE_NEST).read_text(encoding="utf-8")
        section = how.split("# Nest a launched run under its coordinator", 1)[1]
        for text in (
            'COMPASS_PARENT_SESSION="claude:$CLAUDE_CODE_SESSION_ID"',
            'COMPASS_PARENT_SESSION="codex:$CODEX_THREAD_ID"',
            "2.1.325",
            "0.169.0",
            "silently skip untrusted hooks",
            "(06-codex-hooks.md)",
        ):
            self.assertIn(text, section)
        codex_hooks = (root / GUIDE_CODEX_HOOKS).read_text(encoding="utf-8")
        self.assertIn("# Approve Codex lifecycle hooks", codex_hooks)
        security = (
            security_text("docs/security/integrations.md")
            .split("## Launcher parent declarations and group labels", 1)[1]
            .split("\n## ", 1)[0]
        )
        for text in (
            "existing per-harness event capability",
            "does not independently authenticate that session",
            "512",
            "256 KiB",
            "--forget",
            "--no-events",
            "memory",
        ):
            self.assertIn(text, security)
        for relative in (
            "MANUAL.md",
            "compass/skills/compass/reference/dashboard.md",
            "docs/design-declared-sessions.md",
        ):
            doc = (root / relative).read_text(encoding="utf-8")
            self.assertNotIn("restart forgets declarations", doc)
            self.assertNotIn("Declarations are forgotten when the dashboard restarts", doc)


class ClaudeFailureCopyDocumentationTest(unittest.TestCase):
    """SECURITY.md names the closed copy of a failed Claude Code call field for field."""

    ROOT = SERVER_PATH.parents[3]
    FLAT = re.sub(r"\s+", " ", security_text("docs/security/model-calls.md"))
    # The promise that no CLI output is kept sits with the Claude Code reading calls.
    READINGS = re.sub(r"\s+", " ", security_text("docs/security/readings.md"))

    def test_every_closed_field_the_validator_admits_is_named_and_no_other(self) -> None:
        from compass_runtime import analyze_diagnostics  # noqa: PLC0415 - one module's contract

        self.assertIn("a `cli_failure` section of exactly six closed fields", self.FLAT)
        for field in sorted(analyze_diagnostics._CLI_FAILURE_KEYS):
            with self.subTest(field=field):
                self.assertIn(f"`{field}`", self.FLAT)
        self.assertEqual(6, len(analyze_diagnostics._CLI_FAILURE_KEYS))
        self.assertIn("(`stdout`, `stderr` or `none`)", self.FLAT)
        self.assertIn("(an integer from 400 to 599, or null)", self.FLAT)
        self.assertIn("(integers from 1 to 999,999,999, both or neither", self.FLAT)
        self.assertEqual(999_999_999, analyze_diagnostics._REPORTED_MAX)
        self.assertIn("a `sizing` section with three required integers", self.FLAT)

    def test_a_reader_can_find_what_the_learned_context_store_keeps(self) -> None:
        self.assertIn("`compass-context-windows.json`", self.FLAT)
        self.assertIn("stores only integers", self.FLAT)
        self.assertIn("route digest, reported token limit and observation time", self.FLAT)
        self.assertIn("the last tried Prompt size limit and the smaller prompt budget", self.FLAT)
        self.assertIn("the learned context windows never go to a model", self.FLAT)

    def test_the_no_words_promise_stands_beside_the_new_fields(self) -> None:
        self.assertIn("no word of the CLI's output is stored, served or logged", self.READINGS)
        self.assertIn("is never read into any field", self.READINGS)
        self.assertIn("leading `API Error: <three digits>`", self.READINGS)
        self.assertIn("(`~N tokens (limit M)` after `Prompt is too long`)", self.READINGS)


class UserDocsCorrectionsTest(unittest.TestCase):
    """What a reader is told about setup, retired flags, outbound traffic and ports."""

    ROOT = SERVER_PATH.parents[3]
    USER_DOCS = (
        "README.md",
        "HOW_TO_USE.md",
        *MOVED_GUIDES,
        *OTHER_GUIDES,
        "HOW_TO_USE_TERMINAL.md",
        "MANUAL.md",
        "COMPATIBILITY.md",
        "SECURITY.md",
        *SECURITY_PAGES,
        "docs/how-it-works.md",
    )

    def read(self, name: str) -> str:
        return " ".join((self.ROOT / name).read_text(encoding="utf-8").split())

    def test_a_claude_code_user_is_not_told_to_hand_write_what_the_plugin_registers(self) -> None:
        manifest = json.loads((self.ROOT / "compass/.claude-plugin/plugin.json").read_text())
        hooks = json.loads((self.ROOT / "compass/hooks/hooks.json").read_text())
        self.assertIn("compass", manifest["mcpServers"])
        self.assertEqual(10, len(hooks["hooks"]))
        codex = json.loads((self.ROOT / "compass/hooks/codex-hooks.json").read_text())
        self.assertEqual(8, len(codex["hooks"]))
        agy = json.loads((self.ROOT / "compass/hooks.json").read_text())
        self.assertEqual(2, len(agy["compass"]))
        for name in self.USER_DOCS:
            with self.subTest(doc=name):
                text = self.read(name)
                self.assertNotIn("because a plugin cannot write it for you", text)
                self.assertNotIn("the plugin writes neither", text.lower())
        readme = self.read("README.md")
        self.assertIn("| Claude Code | The ask-lane MCP server and ten lifecycle events |", readme)
        live = self.read(GUIDE_HOOKS)
        self.assertIn("ten for Claude Code, eight for Codex", live)
        self.assertIn("| Codex | Eight lifecycle events |", readme)
        self.assertIn("| Antigravity | Two lifecycle events |", readme)
        self.assertIn("and two for Antigravity", live)

    def test_the_retired_flags_promise_no_removal_date(self) -> None:
        for name in (*self.USER_DOCS, "compass/skills/compass/reference/options.md"):
            with self.subTest(doc=name):
                text = self.read(name)
                self.assertNotIn("removed in a later release", text)
                self.assertNotIn("does nothing in this release", text)
        for name in ("MANUAL.md", "compass/skills/compass/reference/options.md"):
            self.assertIn("Accepted for compatibility; has no effect", self.read(name))

    def test_every_page_counts_the_same_six_kinds_of_outbound_traffic(self) -> None:
        tour = (self.ROOT / "docs/how-it-works.md").read_text(encoding="utf-8")
        table = tour.split("| Traffic | When |", 1)[1].split("\n\n", 1)[0]
        self.assertEqual(6, len(table.splitlines()) - 2)
        self.assertIn("Six kinds of traffic can leave your machine", self.read("README.md"))
        self.assertIn("docs/how-it-works.md#what-can-leave-your-machine", self.read("README.md"))
        usage = self.read(GUIDE_USAGE)
        self.assertIn(
            "[six kinds of outbound traffic](../how-it-works.md#what-can-leave-your-machine)",
            usage,
        )
        self.assertNotIn("are the outbound requests Compass can make", usage)
        counted = 0
        for name in self.USER_DOCS:
            for word in re.findall(
                r"(?i)\b(one|two|three|four|five|six|seven|eight|nine|ten) kinds of (?:outbound )?(?:traffic|requests?)",
                self.read(name),
            ):
                counted += 1
                with self.subTest(doc=name):
                    self.assertEqual("six", word.lower())
        self.assertGreaterEqual(counted, 3)

    def test_the_release_lookup_is_described_in_full_only_where_it_is_owned(self) -> None:
        # reference/options.md keeps the installed agent's detail on purpose, and
        # SECURITY.md owns the exact request, so neither is in this list.
        for name in ("README.md", "HOW_TO_USE.md", *MOVED_GUIDES, "COMPATIBILITY.md", "MANUAL.md"):
            with self.subTest(doc=name):
                self.assertNotIn("derives approximate location", self.read(name))
        self.assertIn("derives approximate location", self.read("docs/how-it-works.md"))
        manual = self.read("MANUAL.md")
        self.assertIn("docs/how-it-works.md#what-can-leave-your-machine", manual)
        self.assertIn("SECURITY.md#daily-update-checks", manual)

    def test_a_reader_is_told_once_that_only_the_skill_opens_a_browser(self) -> None:
        self.assertIn("The skill opens the dashboard", self.read("docs/how-it-works.md"))
        terminal = self.read("HOW_TO_USE_TERMINAL.md")
        self.assertIn("No browser opens, [unlike the skill](docs/how-it-works.md)", terminal)

    def test_the_port_section_names_every_client_and_what_it_takes(self) -> None:
        section = (self.ROOT / GUIDE_PORTS).read_text(encoding="utf-8")
        section = section.split("# Move it: ports", 1)[1]
        for needle in (
            "`COMPASS_PORT`",
            "`event_hook.py claude 4871`",
            "`agy_hook.py <hook> 4871`",
            "`notify_hook.py http://127.0.0.1:4871/api/notify`",
            "`statusline_hook.py 4871`",
            "`mcp_server.py`",
            "`PASEO_COMPASS_HOME`",
            "OpenCode",
            "Pi",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, section)
        manual = self.read("MANUAL.md")
        self.assertNotIn("`COMPASS_PORT`, used by hook and MCP clients", manual)
        self.assertIn("Pi and OMP extensions read `COMPASS_PORT`", manual)

    def test_a_limit_the_stop_command_has_is_stated_beside_it(self) -> None:
        manual = self.read("MANUAL.md")
        self.assertIn(
            "Stopping only the selected local port does not stop a dashboard in another environment.",
            manual,
        )
        self.assertIn("(../../MANUAL.md#history-and-annotations)", self.read(GUIDE_PROGRESS))

    def test_the_notification_hook_and_its_session_end_pair_are_told_the_same_way(self) -> None:
        for name in ("README.md", GUIDE_HOOKS):
            with self.subTest(doc=name):
                self.assertIn("a `SessionEnd` hook beside it", self.read(name))
        reference = self.read("compass/skills/compass/reference/notifications.md")
        self.assertIn("only with the `Notification` hook", reference)

    def test_the_claude_code_mcp_setting_is_the_home_not_a_port_argument(self) -> None:
        section = (self.ROOT / GUIDE_PORTS).read_text(encoding="utf-8")
        section = section.split("# Move it: ports", 1)[1]
        row = next(line for line in section.splitlines() if line.startswith("| The ask-lane MCP"))
        self.assertIn("Claude Code", row)
        self.assertIn("`COMPASS_HOME`", row)
        self.assertIn("[Codex](04-ask-lane.md#register-the-mcp-server-in-codex)", row)
        events = next(line for line in section.splitlines() if "bundled lifecycle events" in line)
        self.assertIn("notifications.md#notifications), section 3", events)

    def test_moved_facts_keep_a_link_and_wording_stays_exact(self) -> None:
        usage = self.read(GUIDE_PROGRESS)
        self.assertIn(
            "reference/options.md", usage.split("Delete summary", 1)[0].rsplit("Pause all", 1)[-1]
        )
        self.assertNotIn("Install the lifecycle hooks for each child harness", usage)
        self.assertNotIn("Stop hooks are registered", usage)
        self.assertIn("Accepted for compatibility; has no effect.", usage)
        self.assertIn(
            "Not now hides the invitation above the list.", self.read("docs/how-it-works.md")
        )


class PauseAllAiUseHasOneListTest(unittest.TestCase):
    """What Pause all AI use stops is listed once, in options.md, and matches the runtime."""

    ROOT = Path(__file__).resolve().parents[4]
    OWNER = "compass/skills/compass/reference/options.md"
    ANCHOR = "what-pause-all-ai-use-stops"
    # Each stop call in `_pause_model_calls`, and the words the owner list uses for it.
    PAUSE_CALLS = (
        ("reading_long_coordinator.stop_all", "long analysis"),
        ("runtime_reading_jobs.pause_all", "Check progress"),
        ("unasked_lane.stop", "Unasked checks"),
        ("live_leases.stop_all", "Live monitor"),
        ("summary_jobs.stop_running", "Session summaries"),
        ("reading_policy.pause", "Goal summaries"),
        ("reading_policy.pause", "Find goal"),
    )
    LIST_TERMS = (
        "progress checks",
        "goal summaries",
        "session summaries",
        "unasked checks",
        "long analyses",
        "live monitor",
        "find goal",
    )
    CONTROL = re.compile(r"Pause all AI use|--pause-model-calls")

    def _section(self) -> str:
        text = (self.ROOT / self.OWNER).read_text(encoding="utf-8")
        return text.split("## What Pause all AI use stops", 1)[1].split("\n## ", 1)[0]

    def _items(self) -> list[str]:
        return [line[2:] for line in self._section().splitlines() if line.startswith("- ")]

    @staticmethod
    def _has(words: str, text: str) -> bool:
        return re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text) is not None

    def _pause_body(self) -> str:
        return handler_methods()["_pause_model_calls"]

    def test_the_owner_list_names_every_path_the_runtime_stops(self) -> None:
        body = self._pause_body()
        items = " ".join(self._items())
        listed = {call for call, _ in self.PAUSE_CALLS}
        found = set(re.findall(r"application\.(\w+\.\w+)\(", body))
        self.assertEqual(set(), found - listed, "a stop site `_pause_model_calls` gained")
        for call, words in self.PAUSE_CALLS:
            with self.subTest(call=call):
                self.assertIn(call, body)
                self.assertTrue(self._has(words, items), words)

    def test_the_reader_knows_pause_stops_running_goal_calls_but_keeps_the_charge(self) -> None:
        text = re.sub(r"\s+", " ", self._section())
        self.assertIn("A call that has not started is refused", text)
        self.assertIn(
            "Pause stops calls already running, including Find goal and Codex goal summaries.", text
        )
        self.assertIn("Charged attempts still count", text)
        self.assertNotIn("call finishes", text)
        skill = (self.ROOT / "compass/skills/compass/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("a Find goal call already running finishes", skill)
        self.assertIn("discards late replies", security_text("docs/security/model-calls.md"))

    def test_no_page_says_a_pause_recalls_a_call_already_sent(self) -> None:
        for relative in (
            "SECURITY.md",
            *SECURITY_PAGES,
            "MANUAL.md",
            "HOW_TO_USE.md",
            *MOVED_GUIDES,
            "compass/skills/compass/SKILL.md",
        ):
            text = re.sub(r"\s+", " ", (self.ROOT / relative).read_text(encoding="utf-8"))
            with self.subTest(page=relative):
                self.assertNotIn("so no session text is sent until you resume", text)
                self.assertNotIn("Paused, Compass sends no session text", text)
        security = re.sub(r"\s+", " ", security_text("SECURITY.md"))
        self.assertIn("no session text is sent after the pause lands", security)

    def test_find_goal_is_refused_while_paused_and_named_in_the_list(self) -> None:
        # The refusal itself is `test_goal_find.test_nothing_runs_while_model_calls_are_paused`.
        refusal = (self.ROOT / "compass/skills/compass/tests/test_goal_find.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("def test_nothing_runs_while_model_calls_are_paused", refusal)
        self.assertTrue(self._has("Find goal", " ".join(self._items())))

    def test_the_other_pages_link_the_list_instead_of_restating_it(self) -> None:
        for relative in (
            "MANUAL.md",
            "SECURITY.md",
            *SECURITY_PAGES,
            "HOW_TO_USE.md",
            *MOVED_GUIDES,
            "HOW_TO_USE_TERMINAL.md",
            "docs/how-it-works.md",
            "docs/promise-map.md",
        ):
            raw = (self.ROOT / relative).read_text(encoding="utf-8")
            with self.subTest(page=relative):
                # A whole physical line or table row, not the sentence that names the control.
                for row in raw.splitlines():
                    if not self.CONTROL.search(row):
                        continue
                    named = [t for t in self.LIST_TERMS if self._has(t, row.lower())]
                    self.assertLess(
                        len(named),
                        2,
                        f"{relative} restates the pause list ({named}): link {self.ANCHOR}",
                    )
        for relative in ("MANUAL.md", "SECURITY.md", "docs/promise-map.md"):
            self.assertIn(self.ANCHOR, (self.ROOT / relative).read_text(encoding="utf-8"), relative)


class StateNotKnownAndStateNotPublishedHaveOneMeaningTest(unittest.TestCase):
    """The words table owns both state words, and each matches how the board derives them."""

    ROOT = Path(__file__).resolve().parents[4]
    DASHBOARD = "compass/skills/compass/reference/dashboard.md"

    def _rows(self) -> dict[str, str]:
        text = (self.ROOT / self.DASHBOARD).read_text(encoding="utf-8")
        table = text.split("## Words on the board", 1)[1]
        rows = {}
        for line in table.splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) == 3:
                rows[cells[0]] = cells[2]
        return rows

    def test_the_board_draws_the_not_known_tile_for_exactly_the_not_published_state(self) -> None:
        session = (self.ROOT / "frontend/src/observed/session.ts").read_text(encoding="utf-8")
        state = session.split("export function sessionState(", 1)[1].split("\n}\n", 1)[0]
        tile = session.split("export function sessionTile(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("endKind === 'turn-stop'", state)
        self.assertTrue(state.rstrip().endswith("'State not published';"))
        self.assertIn("state === 'State not published' ? 'State not known'", tile)
        terminal = (
            self.ROOT / "compass/skills/compass/compass_runtime/terminal_sessions.py"
        ).read_text(encoding="utf-8")
        row_state = terminal.split("def row_state(", 1)[1].split("\n\n\ndef ", 1)[0]
        self.assertIn('"Quiet" if observed_quiet(source) else "State not published"', row_state)

    def test_the_words_table_defines_the_tile_and_the_line_apart(self) -> None:
        rows = self._rows()
        known, published = rows["State not known"], rows["State not published"]
        self.assertIn("tile", known)
        self.assertIn("Working, Waiting on you, Quiet or Ended", known)
        self.assertIn("publishes no state", known)
        self.assertIn("child", known)
        self.assertIn("text line", published)
        self.assertIn("without a recorded turn stop", rows["Idle, no finished turn seen"])
        self.assertNotIn("Compass has no published state", published)

    def test_no_page_calls_an_idle_report_without_a_turn_stop_something_else(self) -> None:
        for relative in (
            self.DASHBOARD,
            "HOW_TO_USE_TERMINAL.md",
            "docs/how-it-works.md",
        ):
            text = re.sub(r"\s+", " ", (self.ROOT / relative).read_text(encoding="utf-8"))
            with self.subTest(page=relative):
                self.assertNotIn("State not published beside the State not known tile", text)
                self.assertNotIn("State not published means Compass lacks evidence", text)
                self.assertNotIn("cannot say whether it is quiet or stopped. It also shows", text)

    def test_the_state_words_say_idle_not_waiting_and_a_scan_that_works_is_working(self) -> None:
        terminal = re.sub(r"\s+", " ", (self.ROOT / "HOW_TO_USE_TERMINAL.md").read_text("utf-8"))
        self.assertIn(
            "Idle, no finished turn seen means the agent is at rest without a recorded turn stop",
            terminal,
        )
        self.assertNotIn("means a waiting agent", terminal)
        dashboard = re.sub(r"\s+", " ", (self.ROOT / self.DASHBOARD).read_text("utf-8"))
        # `sessionState` returns Working before it looks at a scan, so only an idle scan is unknown.
        self.assertIn("an idle scan with no turn stop, it shows State not known", dashboard)
        self.assertNotIn("an unpublished state or a scan, it shows", dashboard)
        for relative in ("HOW_TO_USE_TERMINAL.md", "docs/how-it-works.md"):
            with self.subTest(page=relative):
                text = (self.ROOT / relative).read_text(encoding="utf-8")
                self.assertIn("reference/dashboard.md#words-on-the-board", text)


class UserDocsFrontDoorTest(unittest.TestCase):
    """What a new reader finds on the front door: one install table, one quick start, one map."""

    ROOT = SERVER_PATH.parents[3]
    DESIGN_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]*design-[a-z-]+\.md[^)\s]*)\)")
    DESIGN_FREE_PAGES = ("docs/how-it-works.md", "sample-session/README.md")

    def text(self, name: str) -> str:
        return (self.ROOT / name).read_text(encoding="utf-8")

    def install_rows(self) -> list[list[str]]:
        section = self.text("README.md").split("### Install", 1)[1].split("\n### ", 1)[0]
        rows = [line for line in section.splitlines() if line.startswith("| ")]
        return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[1:]]

    def test_every_install_row_ends_with_the_step_that_opens_the_board(self) -> None:
        rows = self.install_rows()
        self.assertEqual(
            ["Claude Code", "Codex", "Antigravity / AGY", "Gemini CLI", "Droid", "Homebrew"],
            [row[0] for row in rows[:6]],
        )
        self.assertEqual("A release archive", rows[6][0])
        for row in rows:
            with self.subTest(row=row[0]):
                self.assertEqual(3, len(row))
                self.assertRegex(row[2], r"open compass|http://127\.0\.0\.1:4553/")

    def test_a_reader_with_no_skill_is_given_a_launch_command_to_run(self) -> None:
        by_name = {row[0]: row for row in self.install_rows()}
        for name in ("Gemini CLI", "Droid", "Homebrew", "A release archive"):
            with self.subTest(row=name):
                self.assertIn("--daemon", by_name[name][2])
        self.assertIn("hooks only", by_name["Gemini CLI"][1])

    def test_the_rows_that_need_a_checkout_say_how_to_get_one(self) -> None:
        section = self.text("README.md").split("### Install", 1)[1].split("\n### ", 1)[0]
        self.assertIn("git clone https://github.com/spacedock-dev/compass && cd compass", section)
        for name in ("Codex", "Antigravity / AGY", "Gemini CLI", "Droid"):
            with self.subTest(row=name):
                row = next(r for r in self.install_rows() if r[0] == name)
                self.assertIn("From the clone", row[1])

    def test_homebrew_and_archive_are_said_to_be_the_dashboard_alone(self) -> None:
        by_name = {row[0]: row for row in self.install_rows()}
        self.assertIn("brew install spacedock-dev/tap/compass", by_name["Homebrew"][1])
        for name in ("Homebrew", "A release archive"):
            with self.subTest(row=name):
                self.assertIn("Dashboard alone", by_name[name][1])

    def test_the_prerequisites_link_the_fix_for_an_old_python(self) -> None:
        readme = self.text("README.md")
        prerequisites = readme.split("### Prerequisites", 1)[1].split("\n### ", 1)[0]
        self.assertIn("(docs/how-to/02-old-python.md)", prerequisites)
        self.assertIn("# When `python3` is older than 3.12", self.text(GUIDE_PYTHON))

    def test_the_quick_start_is_four_steps_that_end_in_a_progress_check(self) -> None:
        quick = self.text("README.md").split("## Quick start", 1)[1].split("\n## ", 1)[0]
        steps = re.findall(r"^(\d)\. \*\*([^*]+)\.\*\*", quick, re.MULTILINE)
        self.assertEqual(
            [
                ("1", "Install"),
                ("2", "Open the board"),
                ("3", "See an example"),
                ("4", "Check progress"),
            ],
            steps,
        )
        self.assertIn("(#install)", quick)

    def test_the_promise_map_leaves_getting_started_to_the_readme(self) -> None:
        promises = self.text("docs/promise-map.md")
        self.assertNotIn("## How a new user gets there", promises)
        self.assertIn("(../README.md#quick-start)", promises)

    def test_the_readme_map_covers_what_a_reader_wants(self) -> None:
        readme = self.text("README.md")
        reading_map = readme.split("## Where to read next", 1)[1].split("\n---", 1)[0]
        for want in (
            "Get started",
            "Use it every day",
            "Set up a feature",
            "Look something up",
            "Know what leaves your machine",
        ):
            with self.subTest(want=want):
                self.assertIn(f"| {want} |", reading_map)
        self.assertIn("(docs/how-to/README.md)", reading_map)
        self.assertIn("(README.md#where-to-read-next)", self.text("HOW_TO_USE.md"))
        self.assertIn("(../../README.md#where-to-read-next)", self.text("docs/how-to/README.md"))
        self.assertNotIn("This page owns none of the following", self.text("HOW_TO_USE.md"))

    def test_a_reader_can_check_archive_login_requirements_or_choose_the_clone(self) -> None:
        section = self.text("README.md").split("### Standalone binary", 1)[1].split("\n##", 1)[0]
        before, verify, after = section.partition('gh attestation verify "$archive"')
        self.assertTrue(verify)
        self.assertIn("gh auth login", before)
        install = next(row[1] for row in self.install_rows() if row[0] == "A release archive")
        self.assertIn("gh auth login", install)
        self.assertIn("Without `gh`", install)
        self.assertIn("[clone](#install)", install)
        self.assertIn(
            "--signer-workflow spacedock-dev/compass/.github/workflows/release.yml", after
        )

    def test_the_readme_sends_upgraders_and_contributors_one_link_each(self) -> None:
        readme = self.text("README.md")
        self.assertIn(
            "https://github.com/spacedock-dev/compass/releases) lists what changed", readme
        )
        self.assertIn("(SECURITY.md#unasked-checks)", readme)
        self.assertNotIn("Upgrading from before 2.0", readme)
        self.assertNotIn("## 4. Validation", readme)
        self.assertIn("(CONTRIBUTING.md#before-you-open-a-pr)", readme)
        self.assertIn("## Before you open a PR", self.text("CONTRIBUTING.md"))
        self.assertIn("## 1. How to set up", readme)
        self.assertIn("### Standalone binary", readme)

    def test_the_tour_leaves_harness_state_internals_to_the_dashboard_reference(self) -> None:
        tour = self.text("docs/how-it-works.md")
        for internal in ("SIGKILL", "900-second", "write_stdin", ".jsonl", "exec_command"):
            with self.subTest(internal=internal):
                self.assertNotIn(internal, tour)
        self.assertIn("reference/dashboard.md#session-states)", tour)
        self.assertNotIn("compass/SKILL.md", tour)
        reference = self.text("compass/skills/compass/reference/dashboard.md")
        for kept in ("SIGKILL", "900", "write_stdin", "session-end-2.1.261-macos.jsonl"):
            with self.subTest(kept=kept):
                self.assertIn(kept, reference)
        self.assertIn(
            "A session killed mid-tool without an observed end (SIGKILL) can read Working until "
            "the 900-second cap",
            reference,
        )
        self.assertIn("this is an accepted limit", reference)

    @unittest.skipUnless(Path("/bin/bash").exists(), "requires Bash")
    def test_a_reader_pasting_the_droid_block_installs_only_after_add_succeeds(self) -> None:
        install = self.text(GUIDE_DROID).split("## Install\n", 1)[1]
        block = install.split("```bash\n", 1)[1].split("```", 1)[0]
        stub = """
droid() {
    echo "$2"
    if [ "$2" = marketplace ]; then return "$add_status"; fi
}
"""
        for status, calls in ((1, ["marketplace"]), (0, ["marketplace", "install"])):
            with self.subTest(add_status=status), tempfile.TemporaryDirectory() as home:
                result = subprocess.run(
                    ["/bin/bash", "-c", stub + block],
                    check=False,
                    cwd=home,
                    env={"HOME": home, "PATH": "", "add_status": str(status)},
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.stdout.splitlines(), calls, result.stderr)
                self.assertEqual(result.returncode, status)

    def test_a_reader_adds_the_clone_before_installing_the_droid_hooks(self) -> None:
        row = next(r for r in self.install_rows() if r[0] == "Droid")
        compat = self.text("COMPATIBILITY.md").splitlines()
        droid = next(line for line in compat if line.startswith("| Droid |"))
        for instructions in (row[1], self.text(GUIDE_DROID), droid):
            self.assertIn(
                'droid plugin marketplace add "$PWD" && droid plugin install compass@compass',
                instructions,
            )
        for prefix in ("| Droid |", "| Hooks |"):
            line = next(line for line in compat if line.startswith(prefix))
            self.assertIn("Droid 1.33.0", line)
            self.assertIn("compass@compass", line)
            self.assertNotIn("cannot install", line)

    def test_a_reader_migrating_to_droid_can_keep_the_enabled_droid_copy(self) -> None:
        guide = self.text(GUIDE_DROID)
        before, example, _ = guide.partition("droid plugin uninstall compass@marketplace")
        self.assertTrue(example)
        self.assertIn("Match the ID after `@` to the marketplace source.", before)
        self.assertIn("Remove only a confirmed Claude copy in its original scope.", before)
        for phrase in (
            "Claude Code plugin",
            "/api/events/claude",
            "droid plugin marketplace list",
            "MARKETPLACE",
            "DISPLAY NAME",
            "folder name",
        ):
            self.assertIn(phrase, guide)
        check = guide.split("## Check it worked")[1]
        for phrase in (
            "droid plugin marketplace list",
            "SOURCE",
            "this clone",
            "droid plugin list",
            "compass@compass",
            "Enabled",
        ):
            self.assertIn(phrase, check)
        self.assertNotIn("No plugins installed.", check)

    def test_the_promise_map_keeps_the_moment_worth_waiting_for(self) -> None:
        promises = " ".join(self.text("docs/promise-map.md").split())
        self.assertIn("The moment worth waiting for is not the layout", promises)
        self.assertIn("blocked on you for eleven minutes", promises)
        self.assertIn("no single harness can see the others", promises)

    def test_the_sample_session_page_names_both_bounds_it_says_it_has(self) -> None:
        readme = self.text("sample-session/README.md")
        bounds = readme.split("## How big it may be", 1)[1].split("\n## ", 1)[0]
        self.assertIn("250,000 bytes", bounds)
        self.assertIn("2,294,347 bytes", bounds)
        self.assertIn("2,294,347", self.text("docs/design-sample-session.md"))

    def test_the_readme_upgrade_line_names_the_switch_that_stops_the_checks(self) -> None:
        readme = " ".join(self.text("README.md").split())
        self.assertIn("Pause all AI use stops them", readme)

    def test_a_design_record_is_only_ever_a_closing_background_link(self) -> None:
        pages = (*self.DESIGN_FREE_PAGES, *MOVED_GUIDES, "docs/promise-map.md", "COMPATIBILITY.md")
        for name in pages:
            blocks = re.split(r"\n\s*\n|\n(?=[-|] )", self.text(name))
            for block in blocks:
                for match in self.DESIGN_LINK.finditer(block):
                    after = re.sub(r"\]\([^)]*\)", "]", block[match.end() :])
                    after = re.sub(r"`[^`]*`", "", after).strip()
                    with self.subTest(page=name, link=match.group(1)):
                        self.assertRegex(after, r"^[^.!?]*[.!?)\s|]*$")


class AnOldSecurityLinkStillLandsTest(unittest.TestCase):
    """A link written against SECURITY.md before the split still lands on its text.

    SECURITY.md kept the invariants, the accepted exposures and the outbound summary,
    and its per-feature sections moved whole to docs/security/ and docs/abstention/.
    GitHub cannot redirect an anchor across files, so each moved heading left a stub
    of the same level and text, followed by one line linking its new home. This
    table is every heading slug and explicit id SECURITY.md had before the split,
    with where its text lives now.

    `known-and-accepted` used to resolve to the focus section's subsection of that
    name, while every link to it meant the accepted-exposures section; that
    subsection left no stub, so the slug now lands where the links meant, and the
    old numbered slug is kept by an explicit id.
    """

    ROOT = SERVER_PATH.parents[3]
    validate = importlib.import_module("scripts.validate_plugins")
    BASE_ANCHORS: ClassVar[tuple[tuple[str, str, str], ...]] = (
        ("security-policy", "SECURITY.md", "security-policy"),
        ("scope", "SECURITY.md", "scope"),
        (
            "launcher-parent-declarations-and-group-labels",
            "docs/security/integrations.md",
            "launcher-parent-declarations-and-group-labels",
        ),
        ("find-goal", "docs/security/model-calls.md", "find-goal"),
        ("daily-update-checks", "docs/security/outbound-lookups.md", "daily-update-checks"),
        ("what-launches-and-what-sends", "SECURITY.md", "what-launches-and-what-sends"),
        (
            "outbound-requests-and-program-launches",
            "SECURITY.md",
            "outbound-requests-and-program-launches",
        ),
        ("the-launch-grant-for-tool-output", "SECURITY.md", "the-launch-grant-for-tool-output"),
        ("what-can-reach-into-a-session", "SECURITY.md", "what-can-reach-into-a-session"),
        (
            "drift-commands-and-typed-consent",
            "docs/security/readings.md",
            "drift-commands-and-typed-consent",
        ),
        (
            "correction-access-and-local-process-trust",
            "docs/security/readings.md",
            "correction-access-and-local-process-trust",
        ),
        ("the-sample-session", "docs/security/readings.md", "the-sample-session"),
        (
            "what-the-tests-do-not-see-and-what-a-live-capture-would-add",
            "SECURITY.md",
            "what-the-tests-do-not-see-and-what-a-live-capture-would-add",
        ),
        (
            "project-reads-spacedock-stage-strips",
            "docs/security/integrations.md",
            "project-reads-spacedock-stage-strips",
        ),
        (
            "saved-workflow-stage-conditions",
            "docs/security/integrations.md",
            "saved-workflow-stage-conditions",
        ),
        (
            "repository-git-reads-the-end-of-session-probe",
            "docs/security/repository-reads.md",
            "repository-git-reads-the-end-of-session-probe",
        ),
        (
            "the-residual-a-filter-driver-can-still-run-and-can-still-write",
            "docs/security/repository-reads.md",
            "the-residual-a-filter-driver-can-still-run-and-can-still-write",
        ),
        (
            "the-residual-the-reading-is-about-the-repository-not-about-the-directory",
            "docs/security/repository-reads.md",
            "the-residual-the-reading-is-about-the-repository-not-about-the-directory",
        ),
        (
            "the-committed-file-read-project-check-scripts",
            "docs/security/repository-reads.md",
            "the-committed-file-read-project-check-scripts",
        ),
        (
            "the-readers-list-of-check-commands",
            "docs/security/repository-reads.md",
            "the-readers-list-of-check-commands",
        ),
        (
            "plan-settings-and-source-admission",
            "docs/security/work-map.md",
            "plan-settings-and-source-admission",
        ),
        (
            "plan-reads-of-committed-files",
            "docs/security/work-map.md",
            "plan-reads-of-committed-files",
        ),
        ("plan-reads-from-github", "docs/security/work-map.md", "plan-reads-from-github"),
        ("plan-reads-from-linear", "docs/security/work-map.md", "plan-reads-from-linear"),
        ("published-plan-fields", "docs/security/work-map.md", "published-plan-fields"),
        (
            "saved-lane-states-for-the-session-summary",
            "docs/security/work-map.md",
            "saved-lane-states-for-the-session-summary",
        ),
        (
            "reaching-a-sessions-terminal-the-focus-command",
            "docs/security/reaching-sessions.md",
            "reaching-a-sessions-terminal-the-focus-command",
        ),
        ("what-runs-exactly", "docs/security/reaching-sessions.md", "what-runs-exactly"),
        (
            "the-named-cases-and-why-the-list-is-this-short",
            "docs/security/reaching-sessions.md",
            "the-named-cases-and-why-the-list-is-this-short",
        ),
        (
            "the-target-and-what-makes-it-safe-to-pass",
            "docs/security/reaching-sessions.md",
            "the-target-and-what-makes-it-safe-to-pass",
        ),
        (
            "the-lookup-is-done-at-raise-time-and-an-ambiguous-answer-is-not-a-raise",
            "docs/security/reaching-sessions.md",
            "the-lookup-is-done-at-raise-time-and-an-ambiguous-answer-is-not-a-raise",
        ),
        ("what-is-never-done", "docs/security/reaching-sessions.md", "what-is-never-done"),
        (
            "what-the-named-case-runs",
            "docs/security/reaching-sessions.md",
            "what-the-named-case-runs",
        ),
        (
            "what-the-command-can-still-cause",
            "docs/security/reaching-sessions.md",
            "what-the-command-can-still-cause",
        ),
        ("who-may-trigger-it", "docs/security/reaching-sessions.md", "who-may-trigger-it"),
        (
            "what-is-published-and-what-is-written-to-disk",
            "docs/security/reaching-sessions.md",
            "what-is-published-and-what-is-written-to-disk",
        ),
        ("the-off-switch", "docs/security/reaching-sessions.md", "the-off-switch"),
        ("known-and-accepted", "SECURITY.md", "known-and-accepted"),
        ("violation", "docs/security/reaching-sessions.md", "violation"),
        (
            "usage-quota-reads-the-quota-fetcher",
            "docs/security/outbound-lookups.md",
            "usage-quota-reads-the-quota-fetcher",
        ),
        (
            "light-harness-usage-asking-a-harness-a-bounded-question",
            "docs/security/model-calls.md",
            "light-harness-usage-asking-a-harness-a-bounded-question",
        ),
        (
            "reader-requested-permission-and-rolling-budget",
            "docs/security/model-calls.md",
            "reader-requested-permission-and-rolling-budget",
        ),
        ("long-analysis", "docs/security/model-calls.md", "long-analysis"),
        ("observer-model-calls", "docs/security/model-calls.md", "observer-model-calls"),
        (
            "accepted-source-recovery-and-model-accuracy-limits-2026-10-05",
            "docs/security/model-calls.md",
            "accepted-source-recovery-and-model-accuracy-limits-2026-10-05",
        ),
        ("claude-code-reading-calls", "docs/security/readings.md", "claude-code-reading-calls"),
        (
            "amended-2026-10-05-claude-reading-model-baseline",
            "docs/security/readings.md",
            "amended-2026-10-05-claude-reading-model-baseline",
        ),
        (
            "tool-output-in-a-claude-code-reading",
            "docs/security/readings.md",
            "tool-output-in-a-claude-code-reading",
        ),
        (
            "tool-output-in-a-codex-reading",
            "docs/security/readings.md",
            "tool-output-in-a-codex-reading",
        ),
        (
            "check-progress-cancel-and-copied-corrections",
            "docs/security/readings.md",
            "check-progress-cancel-and-copied-corrections",
        ),
        ("pull-request-ci-reads", "docs/security/readings.md", "pull-request-ci-reads"),
        ("session-summary-calls", "docs/security/readings.md", "session-summary-calls"),
        ("the-live-monitor", "docs/security/readings.md", "the-live-monitor"),
        ("the-abstention-check", "docs/security/readings.md", "the-abstention-check"),
        (
            "shared-closure-allowance-2026-10-05",
            "docs/abstention/qualification-authorizations.md",
            "shared-closure-allowance-2026-10-05",
        ),
        (
            "qualification-first-priority-2026-10-06",
            "docs/abstention/qualification-authorizations.md",
            "qualification-first-priority-2026-10-06",
        ),
        (
            "charge-preserving-qualification-successor-2026-10-06",
            "docs/abstention/qualification-authorizations.md",
            "charge-preserving-qualification-successor-2026-10-06",
        ),
        (
            "login-repaired-qualification-continuation-2026-10-07",
            "docs/abstention/qualification-authorizations.md",
            "login-repaired-qualification-continuation-2026-10-07",
        ),
        (
            "per-clause-qualification-continuation-2026-10-07",
            "docs/abstention/qualification-authorizations.md",
            "per-clause-qualification-continuation-2026-10-07",
        ),
        (
            "clause-isolation-qualification-continuation-2026-10-07",
            "docs/abstention/qualification-authorizations.md",
            "clause-isolation-qualification-continuation-2026-10-07",
        ),
        (
            "conditional-priority-qualification-measurement-2026-10-07",
            "docs/abstention/qualification-authorizations.md",
            "conditional-priority-qualification-measurement-2026-10-07",
        ),
        (
            "one-qualified-claude-only-browser-reading-2026-10-07",
            "docs/abstention/qualification-authorizations.md",
            "one-qualified-claude-only-browser-reading-2026-10-07",
        ),
        (
            "tenth-qualification-continuation-2026-10-30",
            "docs/abstention/qualification-authorizations.md",
            "tenth-qualification-continuation-2026-10-30",
        ),
        (
            "corrected-retry-qualification-2026-10-31",
            "docs/abstention/qualification-authorizations.md",
            "corrected-retry-qualification-2026-10-31",
        ),
        (
            "prospective-codex-analysis-qualification-2026-11-09",
            "docs/abstention/qualification-authorizations.md",
            "prospective-codex-analysis-qualification-2026-11-09",
        ),
        (
            "prospective-qualification-source-cuts-2026-10-05",
            "docs/abstention/qualification-authorizations.md",
            "prospective-qualification-source-cuts-2026-10-05",
        ),
        (
            "reviewed-native-export-intake-2026-10-06",
            "docs/abstention/qualification-authorizations.md",
            "reviewed-native-export-intake-2026-10-06",
        ),
        (
            "cockpit-dispatch-and-terminal-reads",
            "docs/security/integrations.md",
            "cockpit-dispatch-and-terminal-reads",
        ),
        (
            "antigravity-directions-a-directions-only-transcript-read",
            "docs/security/integrations.md",
            "antigravity-directions-a-directions-only-transcript-read",
        ),
        (
            "off-machine-nudges-reaching-the-operator-away-from-the-desk",
            "docs/security/reaching-sessions.md",
            "off-machine-nudges-reaching-the-operator-away-from-the-desk",
        ),
        (
            "process-lifecycle-written-paths-and-apishutdown",
            "docs/security/local-state.md",
            "process-lifecycle-written-paths-and-apishutdown",
        ),
        ("the-status-line-files", "docs/security/local-state.md", "the-status-line-files"),
        ("unasked-checks", "docs/security/readings.md", "unasked-checks"),
        ("session-ends", "docs/security/local-state.md", "session-ends"),
        ("delivery-records", "docs/security/local-state.md", "delivery-records"),
        ("dismissals", "docs/security/local-state.md", "dismissals"),
        (
            "local-history-the-session-history-store",
            "docs/security/local-state.md",
            "local-history-the-session-history-store",
        ),
        (
            "irreversible-actions-hook-side-destructive-shape-matching",
            "docs/security/local-state.md",
            "irreversible-actions-hook-side-destructive-shape-matching",
        ),
        (
            "what-compass-reads-of-a-tool-call-today-exactly",
            "docs/security/local-state.md",
            "what-compass-reads-of-a-tool-call-today-exactly",
        ),
        (
            "the-bounds-a-shape-match-has-to-hold-to",
            "docs/security/local-state.md",
            "the-bounds-a-shape-match-has-to-hold-to",
        ),
        (
            "the-envelope-has-to-widen-and-one-dropped-thing-has-to-come-back",
            "docs/security/local-state.md",
            "the-envelope-has-to-widen-and-one-dropped-thing-has-to-come-back",
        ),
        (
            "whether-a-shape-identifier-may-enter-the-history-store",
            "docs/security/local-state.md",
            "whether-a-shape-identifier-may-enter-the-history-store",
        ),
        (
            "the-ask-lane-ask_operator",
            "docs/security/reaching-sessions.md",
            "the-ask-lane-ask_operator",
        ),
        (
            "hand-off-requests-one-verb-into-a-session",
            "docs/security/reaching-sessions.md",
            "hand-off-requests-one-verb-into-a-session",
        ),
        (
            "one-verb-and-what-makes-it-one",
            "docs/security/reaching-sessions.md",
            "one-verb-and-what-makes-it-one",
        ),
        (
            "the-sessions-own-consent-and-what-is-documented-rather-than-measured",
            "docs/security/reaching-sessions.md",
            "the-sessions-own-consent-and-what-is-documented-rather-than-measured",
        ),
        (
            "the-token-and-the-path-that-contains-it",
            "docs/security/reaching-sessions.md",
            "the-token-and-the-path-that-contains-it",
        ),
        (
            "the-read-this-adds-and-why-configpy-has-to-name-it",
            "docs/security/reaching-sessions.md",
            "the-read-this-adds-and-why-configpy-has-to-name-it",
        ),
        (
            "how-this-relates-to-light-harness-usage-and-to-the-outbound-count",
            "docs/security/reaching-sessions.md",
            "how-this-relates-to-light-harness-usage-and-to-the-outbound-count",
        ),
        (
            "failure-is-a-decline-never-a-hang",
            "docs/security/reaching-sessions.md",
            "failure-is-a-decline-never-a-hang",
        ),
        ("the-off-switch-1", "docs/security/reaching-sessions.md", "the-off-switch-1"),
        (
            "violation-and-what-is-accepted-rather-than-solved",
            "docs/security/reaching-sessions.md",
            "violation-and-what-is-accepted-rather-than-solved",
        ),
        (
            "operator-cockpit-prototype",
            "docs/security/integrations.md",
            "operator-cockpit-prototype",
        ),
        (
            "the-compass-plugin-for-paseo",
            "docs/security/integrations.md",
            "the-compass-plugin-for-paseo",
        ),
        (
            "published-text-credential-redaction",
            "docs/security/local-state.md",
            "published-text-credential-redaction",
        ),
        ("known-and-accepted-1", "SECURITY.md", "known-and-accepted-1"),
        ("dependency-checks", "docs/security/repository-ci.md", "dependency-checks"),
        (
            "release-workflow-the-deploy-key",
            "docs/security/repository-ci.md",
            "release-workflow-the-deploy-key",
        ),
        (
            "merge-queue-re-queue-the-queue-token",
            "docs/security/repository-ci.md",
            "merge-queue-re-queue-the-queue-token",
        ),
        ("reporting-a-vulnerability", "SECURITY.md", "reporting-a-vulnerability"),
        ("supported-versions", "SECURITY.md", "supported-versions"),
        (
            "analyze-drift-cancel-and-copied-corrections",
            "docs/security/readings.md",
            "analyze-drift-cancel-and-copied-corrections",
        ),
        (
            "plan-reads-from-a-workspace-tracker",
            "docs/security/work-map.md",
            "plan-reads-from-a-workspace-tracker",
        ),
        ("plan-session-join", "docs/security/work-map.md", "plan-session-join"),
        ("tracker-links", "docs/security/work-map.md", "tracker-links"),
        ("unasked-readings", "docs/security/readings.md", "unasked-readings"),
    )

    def _positions(self) -> dict[str, int]:
        """Each anchor SECURITY.md exposes, mapped to the line it sits on."""
        lines = self.validate.markdown_prose(security_text("SECURITY.md")).splitlines()
        found: dict[str, int] = {}
        seen: dict[str, int] = {}
        for index, line in enumerate(lines):
            for anchor in re.findall(r'<a (?:id|name)="([^"]+)"></a>', line):
                found[anchor] = index
            heading = re.match(r"\s{0,3}#{1,6}\s+(.*?)\s*#*$", line)
            if heading:
                base = self.validate.slugify_heading(heading.group(1))
                count = seen.get(base, 0)
                seen[base] = count + 1
                found[base if count == 0 else f"{base}-{count}"] = index
        return found

    def _after(self, lines: list[str], index: int) -> str:
        """The first words a reader sees after landing on an anchor."""
        line = lines[index]
        tail = re.sub(r'^<a (?:id|name)="[^"]+"></a>', "", line).strip()
        if tail and not line.startswith("#"):
            return tail  # an id with its own sentence
        rest = (text for text in lines[index + 1 :] if text.strip())
        following = next(rest, "")
        if not line.startswith("#") and following.startswith("#"):
            following = next(rest, "")  # an id sitting above its heading
        return following

    def test_every_old_anchor_lands_on_its_text_or_on_a_stub_that_links_it(self) -> None:
        self.assertEqual(106, len(self.BASE_ANCHORS))
        lines = security_text("SECURITY.md").splitlines()
        positions = self._positions()
        for old, home, new in self.BASE_ANCHORS:
            with self.subTest(anchor=old):
                self.assertIn(old, positions, "SECURITY.md lost an anchor a link may use")
                after = self._after(lines, positions[old])
                if home == "SECURITY.md":
                    self.assertEqual(old, new)
                    self.assertFalse(after.startswith("Moved to ["), f"{old} is a stub")
                    continue
                stub = re.fullmatch(r"Moved to \[([^\]]+)\]\(([^)#]+)#([^)]+)\)\.", after)
                assert stub is not None, f"{old} lands on {after!r}, not on a stub"
                self.assertEqual((home, home), stub.group(1, 2))
                slugs = self.validate.heading_slugs(self.ROOT / home)
                self.assertIn(new, slugs)
                # An id above a heading shares that heading's stub, so the stub may
                # name the heading rather than the id; both land on the same line.
                self.assertIn(stub.group(3), slugs)
                if stub.group(3) != new:
                    self.assertFalse(lines[positions[old]].startswith("#"))

    def test_the_plain_known_and_accepted_slug_names_one_heading(self) -> None:
        # Before the split a same-named subsection came first and took this slug, so
        # every link meant for the accepted exposures landed on it. A second heading
        # of that name anywhere in the file would do it again.
        lines = self.validate.markdown_prose(security_text("SECURITY.md")).splitlines()
        named = [
            line
            for line in lines
            if (heading := re.match(r"\s{0,3}#{1,6}\s+(.*?)\s*#*$", line))
            and self.validate.slugify_heading(heading.group(1)) == "known-and-accepted"
        ]
        self.assertEqual(["## Known and accepted"], named)

    def test_the_moved_text_is_not_also_left_behind(self) -> None:
        # A stub holds its heading and one line. A section copied rather than moved
        # would leave two homes for one rule, which is how they drift apart.
        lines = security_text("SECURITY.md").splitlines()
        for index, line in enumerate(lines):
            if line.startswith("Moved to ["):
                with self.subTest(line=index + 1):
                    following = next((text for text in lines[index + 1 :] if text.strip()), "# end")
                    self.assertTrue(
                        following.startswith(("#", "<a ")), f"text follows the stub: {following}"
                    )
