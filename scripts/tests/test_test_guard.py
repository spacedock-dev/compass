"""A pull request is stopped when it adds an empty test or grows an area past its budget."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_fitness
import test_guard

SUPPORT = """
import unittest


class Case(unittest.TestCase):
    def expect_words(self, page):
        self.assertIn("words", page)

    def settle(self):
        pass


def assert_saved(found):
    assert found


def read_page():
    return "words"


class Contract(unittest.TestCase):
    def test_left_empty(self):
        pass


class Hooked(unittest.TestCase):
    def test_by_hook(self):
        self.hook()

    def hook(self):
        pass


class World:
    def __init__(self, case):
        self.case = case

    def proves(self):
        self.case.assertEqual(1, len(read_page()))
"""

# name -> (the body of one test, the pattern it breaks or None)
BODIES = {
    "nothing_is_checked": ("read_page()", "no-assertion"),
    "only_a_helper_that_checks_nothing": ("self.settle()", "no-assertion"),
    "two_literals": ("self.assertEqual(1, 1)", "constants-only"),
    "a_constant_and_its_value": ("self.assertEqual(config.LIMIT, 5)", "constants-only"),
    "a_bare_assert_of_a_table": ("assert 'a' in config.NAMES", "constants-only"),
    "a_mock_was_called": ("send = Mock()\nrun(send)\nsend.assert_called()", "mock-only"),
    "a_mock_has_the_called_flag": ("send = Mock()\nself.assertTrue(send.called)", "mock-only"),
    "a_helper_only_checks_a_mock": ("self.sent(Mock())", "mock-only"),
    "output_of_a_call": ("self.assertEqual('words', read_page())", None),
    "two_tables_that_must_agree": ("self.assertEqual(config.NAMES, other.PATCHABLE)", None),
    "a_local_value": ("page = read_page()\nself.assertEqual(page, 'words')", None),
    "a_constant_an_action_may_change": ("run(None)\nself.assertEqual(config.SEEN, [])", None),
    "what_the_mock_was_called_with": ("send = Mock()\nsend.assert_called_with(1)", None),
    "nothing_was_sent": ("send = Mock()\nsend.assert_not_called()", None),
    "a_count_of_calls": ("send = Mock()\nself.assertEqual(send.call_count, 3)", None),
    "a_raised_refusal": ("with self.assertRaises(ValueError):\n    read_page()", None),
    "a_command_that_must_succeed": ("subprocess.run(['x'], check=True)", None),
    "an_inherited_helper": ("self.expect_words(read_page())", None),
    "a_shared_function": ("assert_saved(read_page())", None),
    "a_shared_object": ("World(self).proves()", None),
    "a_helper_handed_to_cleanup": ("self.addCleanup(self.expect_words, 'words')", None),
    "a_helper_it_cannot_find": ("self.from_a_mixin()", None),
    "a_function_handed_the_case": ("elsewhere.run_table(self)", None),
    "a_call_it_cannot_read": ("open_board()", None),
    "a_count_of_one": ("send = Mock()\nsend.assert_called_once()", None),
    "a_constant_worked_out_by_a_call": ("self.assertIn('words', DOC)", None),
    "only_plain_calls": ("os.getcwd().upper()", "no-assertion"),
    "an_action_and_then_true": ("read_page()\nself.assertTrue(True)", "constants-only"),
    "a_literal_held_in_a_name": (
        "found = 'words'\nread_page()\nself.assertEqual(found, 'words')",
        "constants-only",
    ),
}


def python_tree(root: Path) -> None:
    """One test class per row, so a row reads as one test."""
    tests = root / "scripts/tests"
    tests.mkdir(parents=True)
    (tests / "shared.py").write_text(SUPPORT, encoding="utf-8")
    methods = [
        f"    def test_{name}(self):\n{textwrap.indent(body, ' ' * 8)}\n"
        for name, (body, _) in BODIES.items()
    ]
    methods.append("    def sent(self, send):\n        send.assert_called()\n")
    head = "import os\nimport shared\nfrom shared import Case, World, assert_saved, read_page\n"
    head += "\nDOC = read_page()\n\nclass T(Case):\n"
    # Listed twice under two names, with a teardown that checks, and never listed at all.
    more = (
        "\n\nclass Reopened(shared.Contract):\n    pass\n"
        "\nclass Closing(unittest.IsolatedAsyncioTestCase):\n"
        "    async def asyncTearDown(self):\n        self.assertEqual(self.seen, 1)\n\n"
        "    async def test_it(self):\n        self.seen = 1\n"
        "\nclass Bare(shared.Hooked):\n    pass\n"
        "\nclass Checked(shared.Hooked):\n    def hook(self):\n        self.assertEqual(os.sep, 1)\n"
        "\nclass NotACase:\n    def test_it(self):\n        pass\n"
    )
    body = "import unittest\n" + head + "\n".join(methods) + more
    (tests / "test_rows.py").write_text(body, encoding="utf-8")


class PatternTest(unittest.TestCase):
    def test_a_writer_is_refused_for_an_empty_test_and_not_for_a_normal_one(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            python_tree(Path(temp))
            found = test_guard.python_findings(Path(temp))
        for name, (_, pattern) in BODIES.items():
            with self.subTest(name):
                self.assertEqual(
                    pattern, found.pop(f"scripts/tests/test_rows.py::T.test_{name}", None)
                )
        self.assertEqual(
            {"scripts/tests/shared.py::Contract.test_left_empty": "no-assertion"}, found
        )


OLD_REASON = "An older feature."
AREA = {"area": "small", "suite": "scripts", "modules": ["test_*"]}
FIRST = """
import unittest
import lib


class Saving(unittest.TestCase):
    def test_a_reader_keeps_a_saved_goal(self):
        self.assertEqual("goal", lib.save_goal("goal"))

    def test_a_reader_sees_the_clock(self):
        self.assertTrue(lib.clock())
"""
ADDED = """
    def test_a_reader_keeps_a_second_saved_goal(self):
        self.assertEqual("other", lib.save_goal("other"))
"""
OLD = "scripts/tests/test_old.py::Old.test_nothing"


def git(root: Path, *command: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
    argv = ["git", *identity, *command]
    subprocess.run(argv, cwd=root, check=True, capture_output=True)


class GuardRunTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write(
            "scripts/tests/lib.py",
            "def save_goal(g):\n    return g\n\ndef clock():\n    return 0\n",
        )
        self.write("scripts/tests/test_goals.py", FIRST)
        self.write(
            "scripts/tests/test_old.py",
            "import unittest\n\nclass Old(unittest.TestCase):\n"
            "    def test_nothing(self):\n        pass\n",
        )
        self.budget(3, OLD_REASON)
        self.exceptions(before=[OLD])
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "base")

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def budget(self, tests: int, raised: str = "") -> None:
        area = {**AREA, "baseline": {"tests": tests, "cpu_seconds": 10.0}, "raised": raised}
        self.write("scripts/fitness/small.json", json.dumps(area))

    def exceptions(self, before: list[str], reasons: dict[str, str] | None = None) -> None:
        found = {"before_the_check": {"small": before}, "reasons": reasons or {}}
        self.write("scripts/test_guard_exceptions.json", json.dumps(found))

    def guard(self, base: str = "HEAD") -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = test_guard.main(["--root", str(self.root), "python", "--base", base])
        return code, out.getvalue()

    def test_a_writer_is_told_which_existing_tests_to_merge_with_when_over_budget(self) -> None:
        self.assertEqual((0, ""), (self.guard()[0], ""))
        self.write("scripts/tests/test_goals.py", FIRST + ADDED)
        code, said = self.guard()
        self.assertEqual(1, code, said)
        self.assertIn("small has 4 tests; its budget is 3", said)
        new = said.index("test_a_reader_keeps_a_second_saved_goal")
        near = said.index("test_a_reader_keeps_a_saved_goal")
        self.assertLess(new, near)
        self.assertNotIn("sees_the_clock", said)
        self.assertIn("Merge, adjust or remove", said)
        self.assertNotIn("raise", said.lower())
        # A bigger figure needs its reason; with one, it and a figure above its count are only said.
        self.write("scripts/tests/test_goals.py", FIRST)
        for raised, failed, words in (
            ("", 1, "its figure went up from 3 to 4 with no new reason"),
            (OLD_REASON, 1, "with no new reason"),
            (" ", 1, 'say why in one line under "raised"'),
            ("Two\nlines.", 1, "with no new reason"),
            ("Shared goals.", 0, "its figure went up from 3 to 4. Shared goals."),
            ("Shared goals.", 0, "lower its figure to 3"),
        ):
            with self.subTest(raised=raised, words=words):
                self.budget(4, raised)
                code, said = self.guard()
                self.assertEqual(failed, code, said)
                self.assertIn(words, said)
        # A rename does not hide a raise.
        for tests, failed in ((3, 0), (4, 1)):
            area = {**AREA, "area": "renamed", "baseline": {"tests": tests}}
            self.write("scripts/fitness/small.json", json.dumps(area))
            code, said = self.guard()
            self.assertEqual((failed, failed == 1), (code, "up from 3 to 4" in said), said)
        self.budget(3)
        self.write("frontend/unclaimed.test.ts", "")
        self.assertIn("unclaimed.test.ts has no area", self.guard()[1])
        # Vitest is asked to expand its tables; its static parse counts each table once.
        row = {"name": "rows > one", "file": str(self.root.resolve() / "frontend/a.test.ts")}

        def vitest(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            rows = [row, row] if "--staticParse=false" in argv else [row]
            return subprocess.CompletedProcess(argv, 0, json.dumps(rows, indent=1), "")

        with mock.patch("subprocess.run", vitest):
            listed = test_guard.vitest_listing(self.root.resolve())
        self.assertEqual(2, len(listed))
        # The record the figures come from leaves out what that listing leaves out.
        cases = [{"fullName": s, "status": s} for s in ("passed", "skipped", "pending", "todo")]
        report = {"testResults": [{"name": row["file"], "assertionResults": cases}]}

        def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            out = next(a.split("=", 1)[1] for a in argv if a.startswith("--outputFile="))
            Path(out).write_text(json.dumps(report), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")

        root = self.root.resolve()
        with mock.patch("subprocess.run", run):
            test_fitness.measure_frontend(root, root, "vitest", argparse.Namespace(coverage=False))
        recorded = json.loads((root / "vitest.tests.json").read_text(encoding="utf-8"))
        self.assertEqual([["frontend/a.test.ts::passed", "frontend/a.test.ts"]], recorded)

    def test_the_exception_list_can_only_shrink_unless_an_entry_says_why(self) -> None:
        added = "scripts/tests/test_goals.py::Saving.test_a_reader_sees_nothing"
        self.write(
            "scripts/tests/test_goals.py",
            FIRST.replace("test_a_reader_sees_the_clock", "test_a_reader_sees_nothing").replace(
                "self.assertTrue(lib.clock())", "lib.clock()"
            ),
        )
        for case, before, reasons, code, words in (
            ("unlisted", [OLD], {}, 1, f"{added}: no assertion"),
            ("added without a reason", [OLD, added], {}, 1, "needs its own line under reasons"),
            ("a blank reason", [OLD], {added: " "}, 1, "give it a line under"),
            ("a reason", [OLD], {added: "a smoke run of the clock"}, 0, ""),
            ("stale", [OLD, "gone::T.test_x"], {added: "smoke"}, 1, "no longer applies"),
        ):
            with self.subTest(case):
                self.exceptions(before, reasons)
                found, said = self.guard()
                self.assertEqual(code, found, said)
                self.assertIn(words, said)
        code, said = self.guard("no-such-base")
        self.assertEqual(2, code, said)
        self.assertIn("git fetch origin no-such-base", said)


class TimeTest(unittest.TestCase):
    def test_a_slow_runner_passes_and_one_area_that_outgrew_the_others_is_named(self) -> None:
        budgets = dict.fromkeys(("a", "b", "c", "d"), 100.0)
        for case, measured, over in (
            ("as recorded", (100, 100, 100, 100), []),
            ("a runner twice as slow", (200, 210, 190, 260), []),
            ("one area grew", (100, 100, 100, 250), ["d"]),
            ("one grew on a slow runner", (200, 200, 200, 400), ["d"]),
            ("everything grew", (400, 400, 400, 400), ["a", "b", "c", "d"]),
        ):
            with self.subTest(case):
                found = dict(zip(budgets, map(float, measured), strict=True))
                self.assertEqual(over, [row[0] for row in test_guard.over_time(found, budgets)])
        one, two = "test_a.T.test_works", "test_a.T.test_waits"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "scripts/fitness").mkdir(parents=True)
            area = {**AREA, "baseline": {"tests": 2, "cpu_seconds": 1.0}}
            (root / "scripts/fitness/small.json").write_text(json.dumps(area), encoding="utf-8")
            (root / "run").mkdir()
            listed = json.dumps([[one, "test_a"], [two, "test_a"]])
            (root / "run/scripts.tests.json").write_text(listed, encoding="utf-8")
            for case, cpu, wanted, words in (
                ("only wall time is long", {one: 0.1, two: 0.1}, 0, ""),
                ("CPU time is long", {one: 9.0, two: 0.1}, 1, f"9.00s CPU  {one}"),
                ("a test has no record", {one: 0.1}, 1, two),
                ("nothing was recorded", {}, 1, "check is incomplete"),
            ):
                times = {t: {"s": 100.0, "cpu": s, "outcome": "passed"} for t, s in cpu.items()}
                (root / "run/scripts.times.json").write_text(
                    json.dumps({"tests": times}), encoding="utf-8"
                )
                out = io.StringIO()
                with self.subTest(case), contextlib.redirect_stdout(out):
                    got = test_guard.main(["--root", temp, "time", "--from", "run", "--strict"])
                    self.assertEqual(wanted, got, out.getvalue())
                    self.assertIn(words, out.getvalue())


if __name__ == "__main__":
    unittest.main()
