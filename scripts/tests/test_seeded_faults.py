"""A planted mistake is reported as caught only when a test fails because of it."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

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


# Each class is one way a test can go red without having noticed anything.
ODD = """
import os
import pathlib
import subprocess
import sys
import unittest
import urllib.error

import lib


class Flaky(unittest.TestCase):
    def test_a_run_after_another(self):
        marker = pathlib.Path("marker")
        seen = marker.exists()
        marker.touch()
        self.assertFalse(seen, "state left behind")


class SometimesWrong(unittest.TestCase):
    def test_only_the_first_time(self):
        if lib.unused() != 1:
            once = pathlib.Path(os.environ["FAULT_ONCE"])
            seen = once.exists()
            once.touch()
            self.assertTrue(seen)


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if lib.unused() != 1:
            raise RuntimeError("no fixture")

    def test_x(self):
        pass


class Setup(unittest.TestCase):
    def setUp(self):
        if lib.unused() != 1:
            raise RuntimeError("no fixture")

    def test_x(self):
        pass


class Names(unittest.TestCase):
    def test_late_import(self):
        import late

    def test_child(self):
        done = subprocess.run([sys.executable, "late.py"], check=False)
        self.assertEqual(done.returncode, 0)


class Helper(unittest.TestCase):
    def each(self):
        with self.subTest("one"):
            self.assertEqual(lib.unused(), 1)

    def test_in_a_subtest(self):
        self.each()


class Wrapped(unittest.TestCase):
    def test_url(self):
        if lib.unused() != 1:
            raise urllib.error.URLError(TimeoutError("timed out"))


class Skipped(unittest.TestCase):
    def test_skips(self):
        self.skipTest("not here")


class Store(unittest.TestCase):
    def test_writes(self):
        (pathlib.Path(os.environ["COMPASS_HOME"]) / "marker").touch()
        pathlib.Path("node_modules/.cache").mkdir(parents=True, exist_ok=True)
        pathlib.Path("node_modules/.cache/written").touch()
        pathlib.Path("node_modules/.pnpm/kept").read_text()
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
        "test_odd.py": ODD,
        "node_modules/.pnpm/kept": "",
        "node_modules/.cache/old": "",
        ".gitignore": "node_modules/\nignored.py\n",
        "ignored.py": "IGNORED = 1\n",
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
        text = self.assert_reported(faults, expected)
        self.assertIn(
            "test_a_key_is_hidden (test_lib.T.test_a_key_is_hidden): AssertionError", text
        )

    def test_a_test_that_went_red_for_any_other_reason_is_not_a_catch(self) -> None:
        def odd(name: str, test: str, **more: object) -> dict[str, object]:
            return fault(name, "return 1", "return 8", tests=[f"test_odd.{test}"], **more)

        def late(name: str, replace: str, test: str) -> dict[str, object]:
            tests = [f"test_odd.Names.{test}"]
            return {**fault(name, "LATE = 1", replace, tests=tests), "file": "late.py"}

        faults = [
            # The control leaves nothing behind for the run with the fault to trip over.
            odd("left-behind", "Flaky"),
            odd("sometimes", "SometimesWrong"),
            odd("no-fixture", "Fixture"),
            odd("in-a-helper", "Helper"),
            odd("no-setup", "Setup"),
            late("no-name", "LATE = undefined_name", "test_late_import"),
            late("no-module", "import no_such_module", "test_late_import"),
            late("no-name-in-a-child", "LATE = undefined_name", "test_child"),
            odd("wrapped-limit", "Wrapped"),
            odd("only-skipped", "Skipped", note="a note does not run a test"),
            odd("store", "Store"),
            # Git leaves an ignored file out of the copy, so there is nothing to plant in.
            {**fault("not-copied", "IGNORED = 1", "IGNORED = 2"), "file": "ignored.py"},
        ]
        expected = {
            "left-behind": "missed",
            "sometimes": "unclean",
            "no-fixture": "broken",
            "in-a-helper": "caught",
            "no-setup": "broken",
            "no-name": "broken",
            "no-module": "broken",
            "no-name-in-a-child": "broken",
            "wrapped-limit": "timeout",
            "only-skipped": "missing",
            "store": "missed",
            "not-copied": "broken",
        }
        self.assert_reported(faults, expected)

    def assert_reported(self, faults: list[dict[str, object]], expected: dict[str, str]) -> str:
        with tempfile.TemporaryDirectory() as folder:
            root = tree(Path(folder).resolve() / "tree", faults)
            caller = Path(folder).resolve() / "store"
            caller.mkdir()
            env = {"COMPASS_HOME": str(caller), "FAULT_ONCE": str(Path(folder) / "once")}
            with mock.patch.dict(os.environ, env):
                code, text = seed(root, "--workers", "4")
            self.assertEqual((root / "lib.py").read_text(encoding="utf-8"), LIB)
            self.assertEqual(list(caller.iterdir()), [])
            self.assertFalse((root / "node_modules/.cache/written").exists())
        self.assertEqual(code, 1, text)
        for name, status in expected.items():
            with self.subTest(name):
                self.assertRegex(text, rf"(?m)^  {status} +{name} ")
        return text

    def test_removing_the_test_that_catches_a_fault_fails_the_command(self) -> None:
        both = [SHOWN, fault("spare", "return 1", "return 2")]
        # The last row is one shard of the outcomes, read as data with no test output in it.
        for suite, faults, argv, code, outcomes in (
            (SUITE + CATCHES, [SHOWN], (), 0, [("shown", "caught")]),
            (SUITE, [SHOWN], (), 1, [("shown", "missed")]),
            (SUITE, both, ("--shard", "2/2"), 1, [("spare", "missed")]),
        ):
            with self.subTest(outcomes[0]), tempfile.TemporaryDirectory() as folder:
                root = tree(Path(folder) / "tree", faults, suite)
                record = Path(folder) / "faults.json"
                found, text = seed(root, *argv, "--json", str(record))
                self.assertEqual(found, code, text)
                self.assertRegex(text, rf"(?m)^  {outcomes[0][1]} +{outcomes[0][0]} ")
                self.assertEqual(
                    json.loads(record.read_text(encoding="utf-8")),
                    [{"id": name, "status": status} for name, status in outcomes],
                )

    def test_a_fault_whose_tests_run_too_long_is_not_counted_as_caught(self) -> None:
        # No waiting: no interpreter starts within a millisecond.
        with tempfile.TemporaryDirectory() as folder:
            code, text = seed(tree(Path(folder), [SHOWN]), "--timeout", "0.001")
        self.assertEqual(code, 1, text)
        self.assertRegex(text, r"(?m)^  timeout +shown ")

    def test_a_list_that_cannot_say_anything_stops_the_run_by_name(self) -> None:
        old = fault("old", "return 1", "x")
        table: dict[str, tuple[list[dict[str, object]], list[str]]] = {
            "old: the text to replace occurs 0 times in lib.py": (
                [fault("old", "no such line", "x")],
                [],
            ),
            "old: the text to replace occurs 2 times in lib.py": (
                [fault("old", "return", "x")],
                [],
            ),
            "old: linked.py is reached through a symbolic link": (
                [{**old, "file": "linked.py"}],
                [],
            ),
            "old: it changes nothing or names no test": (
                [fault("old", "return 1", "return 1")],
                [],
            ),
            "old: the id is used twice": ([old, old], []),
            "nothing: no such fault": ([old], ["--id", "nothing"]),
            "no fault list for: nowhere": ([old], ["--area", "nowhere"]),
            "no faults under": ([], []),
        }
        for reason, (faults, argv) in table.items():
            with self.subTest(reason), tempfile.TemporaryDirectory() as folder:
                root = tree(Path(folder).resolve(), faults)
                (root / "linked.py").symlink_to(root / "lib.py")
                code, text = seed(root, *argv)
                self.assertEqual(code, 2, text)
                self.assertIn(reason, text)
        # A crash of the tool is not exit 1, which says a fault was not caught.
        with mock.patch.object(seeded_faults, "run", side_effect=RuntimeError("boom")):
            said = io.StringIO()
            with contextlib.redirect_stderr(said):
                self.assertEqual(seeded_faults.main([]), 2)
        self.assertIn("boom", said.getvalue())


class AFrontendFileThatWillNotLoadIsNotACatchTest(unittest.TestCase):
    def test_only_a_failed_test_in_a_complete_run_counts(self) -> None:
        def report(*cases: str, why: str = "", message: str = "") -> dict[str, Any]:
            results = [
                {"fullName": "a story", "status": status, "failureMessages": [why]}
                for status in cases
            ]
            file = {"name": "/copy/a.test.ts", "message": message, "assertionResults": results}
            return {"numPassedTests": cases.count("passed"), "testResults": [file]}

        late = "Error: Test timed out in 5000ms.\nIf this is long-running, pass a timeout."
        # status: report, what Vitest printed, its exit status
        table: list[tuple[str, dict[str, Any] | None, str, int]] = [
            ("passed", report("passed", "passed"), "", 0),
            ("failed", report("failed", why="AssertionError: timed out?"), "", 1),
            ("timeout", report("failed", why=late), "", 1),
            ("timeout", report("failed", why="Error: x\nCaused by: TimeoutError: y"), "", 1),
            ("broken", report("failed", why="ReferenceError: hide is not defined"), "", 1),
            ("broken", report(message="bad"), "", 1),
            ("failed", report("failed", message="recorded answers never asked for"), "", 1),
            ("broken", report("passed", message="a hook failed"), "", 1),
            ("broken", report("passed"), "", 1),
            ("broken", report("failed"), "Unhandled Errors", 1),
            ("broken", {"numPassedTests": 0, "testResults": []}, "", 0),
            ("broken", None, "no report", 1),
            ("missing", report("skipped"), "", 0),
        ]
        for status, found, output, code in table:
            with self.subTest(status=status, output=output, code=code, found=found):
                judged = seeded_faults.judge_vitest(found, output, code, ["a.test.ts"])
                self.assertEqual(judged["status"], status)


if __name__ == "__main__":
    unittest.main()
