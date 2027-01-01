"""A planted mistake is reported as caught only when a test fails because of it."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import seeded_faults

LIB = """
def hide(text):
    return "***" if "key" in text else text


def unused():
    return 1
"""

CATCHES = """
    def test_a_key_is_hidden(self):
        self.assertEqual(lib.hide("key"), "***")
"""

SUITE = """
import unittest

import lib


class T(unittest.TestCase):
    def test_other_text_is_kept(self):
        self.assertEqual(lib.hide("a"), "a")

    def test_the_late_module_loads(self):
        import late
"""


PINNED = """
import ast
import pathlib
import unittest


class T(unittest.TestCase):
    def test_the_source_is_the_recorded_one(self):
        found = ast.dump(ast.parse(pathlib.Path("lib.py").read_text()))
        self.assertEqual(found, ast.dump(ast.parse(pathlib.Path("lib.recorded").read_text())))
"""


WAITS = """
import os
import unittest

import beside  # found only with the scripts tests' folder on the path, as their suite has it
import lib


class T(unittest.TestCase):
    def test_the_answer_arrives(self):
        if lib.unused() != 1:
            raise TimeoutError("no answer")

    def test_the_output_is_left_open(self):
        if lib.unused() == 7:
            os.close(1)
            self.fail("closed")
"""


def fault(name: str, find: str, replace: str, **more: object) -> dict[str, object]:
    return {
        "id": name,
        "file": "lib.py",
        "find": find,
        "replace": replace,
        "loses": "a key would be shown",
        "tests": ["test_lib"],
        **more,
    }


SHOWN = fault("shown", '"***" if', "text if")


def tree(root: Path, faults: list[dict[str, object]], suite: str = SUITE + CATCHES) -> Path:
    for name, text in {
        "lib.py": LIB,
        "test_lib.py": suite,
        "late.py": "LATE = 1\n",
        "lib.recorded": LIB,
        "test_pinned.py": PINNED,
        "test_waits.py": WAITS,
        "scripts/tests/beside.py": "",
        "test_red.py": "import unittest\n\nclass T(unittest.TestCase):\n    def test_red(self):\n        self.fail()\n",
        "scripts/faults/tools.json": json.dumps(faults),
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)  # noqa: S607 - git from PATH
    return root


def seed(root: Path, *argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = seeded_faults.main(["--root", str(root), "--workers", "1", *argv])
    return code, out.getvalue()


class ARunSaysWhatTheTestsCatchTest(unittest.TestCase):
    def test_each_fault_is_reported_for_what_happened_and_the_checkout_is_untouched(self) -> None:
        faults = [
            fault("shown", '"***" if', "text if", note="a note does not hide a catch"),
            fault("spare", "return 1", "return 2"),
            fault("explained", "def unused", "def spare", note="nothing calls it"),
            fault("gone", "return 1", "return 3", tests=["test_lib.T.test_removed"]),
            # Imported inside a test, so only the compile check keeps this from reading as caught.
            {**fault("unreadable", "LATE = 1", "LATE = ("), "file": "late.py"},
            fault("already-red", "return 1", "return 4", tests=["test_red"]),
            # Red on any edit at all, so red with this one planted says nothing.
            fault("fingerprint", "return 1", "return 5", tests=["test_pinned"]),
            # A test's own time limit says the machine was slow, not that it saw the mistake.
            fault("waited", "return 1", "return 6", tests=["test_waits.T.test_the_answer_arrives"]),
            # The result still arrives from a test that closes standard output.
            fault(
                "closed",
                "return 1",
                "return 7",
                tests=["test_waits.T.test_the_output_is_left_open"],
            ),
        ]
        expected = {
            "shown": "caught",
            "spare": "missed",
            "explained": "noted",
            "gone": "missing",
            "unreadable": "broken",
            "already-red": "unclean",
            "fingerprint": "unclean",
            "waited": "timeout",
            "closed": "caught",
        }
        with tempfile.TemporaryDirectory() as folder:
            root = tree(Path(folder), faults)
            code, text = seed(root)
            self.assertEqual((root / "lib.py").read_text(encoding="utf-8"), LIB)
        self.assertEqual(code, 1, text)
        self.assertIn(
            "test_a_key_is_hidden (test_lib.T.test_a_key_is_hidden): AssertionError", text
        )
        for name, status in expected.items():
            with self.subTest(name):
                self.assertRegex(text, rf"(?m)^  {status} +{name} ")

    def test_removing_the_test_that_catches_a_fault_fails_the_command(self) -> None:
        for suite, code, status in ((SUITE + CATCHES, 0, "caught"), (SUITE, 1, "missed")):
            with self.subTest(status), tempfile.TemporaryDirectory() as folder:
                found, text = seed(tree(Path(folder), [SHOWN], suite))
                self.assertEqual(found, code, text)
                self.assertRegex(text, rf"(?m)^  {status} +shown ")

    def test_a_fault_whose_tests_run_too_long_is_not_counted_as_caught(self) -> None:
        # No waiting: no interpreter starts within a millisecond.
        with tempfile.TemporaryDirectory() as folder:
            code, text = seed(tree(Path(folder), [SHOWN]), "--timeout", "0.001")
        self.assertEqual(code, 1, text)
        self.assertRegex(text, r"(?m)^  timeout +shown ")

    def test_text_that_no_longer_matches_the_source_stops_the_run_by_name(self) -> None:
        table = {"0 times": "no such line", "2 times": "return"}
        for count, find in table.items():
            with self.subTest(count), tempfile.TemporaryDirectory() as folder:
                code, text = seed(tree(Path(folder), [fault("old", find, "x")]))
                self.assertEqual(code, 2, text)
                self.assertIn(f"old: the text to replace occurs {count} in lib.py", text)


class AFrontendFileThatWillNotLoadIsNotACatchTest(unittest.TestCase):
    def test_only_a_failed_test_counts(self) -> None:
        def report(file: str, *cases: str) -> dict[str, Any]:
            results = [{"fullName": "a story", "status": status} for status in cases]
            return {
                "numPassedTests": cases.count("passed"),
                "testResults": [{"status": file, "message": "bad", "assertionResults": results}],
            }

        stopped = report("failed", "failed")
        stopped["testResults"][0]["assertionResults"][0]["failureMessages"] = [
            "Error: Test timed out in 5000ms.\nIf this is a long-running test, pass a timeout."
        ]
        table = {
            "timeout": stopped,
            "failed": report("failed", "failed"),
            "broken": report("failed"),
            "passed": report("passed", "passed"),
            "missing": report("passed", "skipped"),
        }
        for status, found in table.items():
            with self.subTest(status):
                self.assertEqual(seeded_faults.judge_vitest(found, "")["status"], status)


if __name__ == "__main__":
    unittest.main()
