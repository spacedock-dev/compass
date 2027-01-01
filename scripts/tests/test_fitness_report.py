"""The fitness report shows a reader what is slow, what is repeated and what is already tested.

One small suite is measured once, with the real runner and probe, and every reading command is
asked about that run.
"""

from __future__ import annotations

import contextlib
import importlib.util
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_fitness

SUITE = """
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lib


class T(unittest.TestCase):
    def test_slow(self):
        lib.slow()

    def test_twice(self):
        lib.greet()

    def test_twice_again(self):
        lib.greet()
"""

LIB = """
def greet():
    return "hello"


def slow():
    return sum(range(3_000_000))


def prepare():
    return 1


LIMIT = 4
"""

# Each class is something a reader must not be told reaches nothing, or reaches more than it does.
MORE = """
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lib


class Prepared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.found = lib.prepare()

    def test_prepared(self):
        pass


class Skipped(unittest.TestCase):
    def test_skips(self):
        self.skipTest("not here")


class Made(unittest.TestCase):
    def test_made_up_code(self):
        exec(compile("1 + 1", "<string>", "exec"), {})


class Again(unittest.TestCase):
    planted = False

    def test_runs_itself_with_a_planted_failure(self):
        if Again.planted:
            self.fail("planted")
        Again.planted = True
        try:
            Again(self._testMethodName).run(unittest.TestResult())
        finally:
            Again.planted = False
"""

IDS = ["test_a.T.test_slow", "test_a.T.test_twice", "test_a.T.test_twice_again"]
PREPARED = "test_b.Prepared.test_prepared"


def tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")
    return root


def area(name: str, *modules: str) -> str:
    return json.dumps({"area": name, "suite": "scripts", "modules": list(modules)})


def ask(root: Path, *argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = test_fitness.main(["--root", str(root), *argv])
    return code, out.getvalue()


def ask_json(root: Path, *argv: str) -> Any:
    code, text = ask(root, *argv, "--json")
    assert code == 0, text
    return json.loads(text)


class AReaderAsksAboutAMeasuredSuiteTest(unittest.TestCase):
    root: Path

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = tree(
            Path(folder.name).resolve(),
            {
                "scripts/lib.py": LIB,
                "scripts/tests/test_a.py": SUITE,
                "scripts/tests/test_b.py": MORE,
                "scripts/fitness/tools.json": area("tools", "test_a"),
                "scripts/fitness/more.json": area("more", "test_b"),
            },
        )
        code, text = ask(cls.root, "measure", "--suite", "scripts", "--lines", "-j", "1")
        assert code == 0, text

    def test_the_slow_test_and_the_repeated_test_both_show_up(self) -> None:
        tools = ask_json(self.root, "report")["areas"]["tools"]
        self.assertEqual(tools["tests"], 3)
        self.assertEqual(tools["slowest"][0]["test"], IDS[0])
        self.assertEqual(tools["same_lines_as_another"], 2)
        self.assertEqual(tools["no_own_line"], 2)
        slow = ask_json(self.root, "slow", "--over", "0.01")
        self.assertEqual([row["test"] for row in slow], [IDS[0]])

    def test_a_source_file_a_line_and_a_test_each_name_the_tests_already_there(self) -> None:
        table = {
            "scripts/lib.py": [*IDS, PREPARED],
            "./scripts/lib.py": [*IDS, PREPARED],
            str(self.root / "scripts/lib.py"): [*IDS, PREPARED],
            "scripts/lib.py:3": IDS[1:],
            # Run only by `setUpClass`, which works for its class's tests.
            "scripts/lib.py:11": [PREPARED],
            "scripts/lib.py:14": [],
            IDS[1]: IDS[2:],
        }
        for target, expected in table.items():
            with self.subTest(target):
                found = ask_json(self.root, "reach", target)
                self.assertEqual(sorted(row["test"] for row in found["tests"]), expected)
                self.assertEqual(found["not_measured"]["skipped"], ["test_b.Skipped.test_skips"])
        _, text = ask(self.root, "reach", "scripts/lib.py:14")
        self.assertIn("run when the module loads", text)
        self.assertNotIn("0 tests", text)
        self.assertIn("does not mean no test covers it", text)

    def test_a_skipped_test_is_listed_apart_and_not_as_reaching_nothing(self) -> None:
        more = ask_json(self.root, "report")["areas"]["more"]
        self.assertEqual(more["not_measured"]["skipped"], ["test_b.Skipped.test_skips"])
        # A run a test makes of itself is not that test's outcome.
        self.assertEqual(more["not_measured"]["failed"], [])
        # `<string>` is no file of the repository, and the planted run reaches none either.
        self.assertEqual(more["no_line_reached"], 2)

    def test_a_question_the_run_cannot_answer_is_refused(self) -> None:
        table = {
            "test_b.Skipped.test_skips skipped": "test_b.Skipped.test_skips",
            "there is no file scripts/gone.py": "scripts/gone.py",
            "lines are recorded for Python files only": "scripts/fitness/tools.json",
            "0 recorded tests match": "T.test_gone",
        }
        for reason, target in table.items():
            with self.subTest(reason):
                code, text = ask(self.root, "reach", target)
                self.assertEqual(code, 2, text)
                self.assertIn(reason, text)


def measured(root: Path, *argv: str) -> tuple[int, str]:
    """A measurement whose suite prints to nowhere: a failing fixture test is not a failure here."""
    saved = os.dup(1), os.dup(2)
    try:
        with open(os.devnull, "w") as nowhere:
            os.dup2(nowhere.fileno(), 1)
            os.dup2(nowhere.fileno(), 2)
            return ask(root, "measure", "--suite", "scripts", "-j", "1", *argv)
    finally:
        for number, kept in enumerate(saved, start=1):
            os.dup2(kept, number)
            os.close(kept)


class ARunThatNoLongerFitsTheSourceTest(unittest.TestCase):
    def test_lines_taken_from_other_source_are_refused_and_then_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = tree(
                Path(folder).resolve(),
                {
                    "lib.py": "def f():\n    return 1\n",
                    "scripts/tests/test_a.py": "import unittest\n\nclass T(unittest.TestCase):\n"
                    "    def test_f(self):\n        self.fail('wrong')\n",
                    "scripts/fitness/tools.json": area("tools", "test_a"),
                },
            )
            code, text = measured(root, "--lines")
            self.assertEqual(code, 1, text)
            _, text = ask(root, "report")
            self.assertIn("tests failed in: scripts", text)
            self.assertIn("1 failed, not measured", text)
            (root / "lib.py").write_text("\ndef f():\n    return 1\n", encoding="utf-8")
            code, text = ask(root, "reach", "lib.py:2")
            self.assertEqual(code, 2, text)
            self.assertIn("lib.py has changed since its lines were recorded", text)
            measured(root)
            code, text = ask(root, "reach", "lib.py")
            self.assertEqual(code, 2, text)
            self.assertIn("no lines recorded", text)

    def test_a_suite_that_cannot_be_measured_stops_by_name(self) -> None:
        table = {
            "a test module did not import": "import no_such_module\n",
            "nothing measured": None,
        }
        for reason, module in table.items():
            with self.subTest(reason), tempfile.TemporaryDirectory() as folder:
                root = tree(
                    Path(folder).resolve(),
                    {
                        "scripts/tests/test_a.py": module or "",
                        "scripts/fitness/tools.json": area("tools", "test_a"),
                    },
                )
                code, text = measured(root) if module else ask(root, "report")
                self.assertEqual(code, 2, text)
                self.assertIn(reason, text)

    @unittest.skipUnless(importlib.util.find_spec("coverage"), "the floor installs no coverage")
    def test_coverage_is_read_as_itself_and_no_file_of_the_readers_goes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = tree(
                Path(folder).resolve(),
                {
                    "lib.py": "def f(v):\n    if v:\n        return 'y'\n    return 'n'\n",
                    ".coveragerc": "[run]\nbranch = True\nsource = lib\n",
                    ".coverage.mine": "kept",
                    "scripts/tests/test_a.py": "import sys, unittest\nsys.path.insert(0, '.')\n"
                    "import lib\n\nclass T(unittest.TestCase):\n"
                    "    def test_f(self):\n        lib.f(1)\n",
                    "scripts/fitness/tools.json": area("tools", "test_a"),
                },
            )
            measured(root, "--lines")
            times = (root / ".test-fitness/scripts.times.json").read_bytes()
            code, text = measured(root, "--coverage")
            self.assertEqual(code, 0, text)
            # Coverage slows a test, so its times do not stand in for the ones already there.
            self.assertEqual((root / ".test-fitness/scripts.times.json").read_bytes(), times)
            found = ask_json(root, "report")["meta"]["python_coverage"]
            self.assertEqual((found["statements"], found["branches"]), (75.0, 50.0))
            self.assertEqual((root / ".coverage.mine").read_text(encoding="utf-8"), "kept")


class TheProbeLivesInTheTreeItMeasuresTest(unittest.TestCase):
    def test_a_test_still_passes_and_the_probe_is_not_among_what_it_reaches(self) -> None:
        scripts = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            root = tree(Path(folder).resolve(), {"test_a.py": SUITE, "lib.py": LIB})
            (root / "out").mkdir()
            env = {
                **os.environ,
                "PYTHONPATH": str(scripts / "fitness_probe"),
                "FITNESS_OUT": str(root / "out"),
                "FITNESS_ROOT": str(scripts.parent),
                "FITNESS_TESTS": str(root),
                "FITNESS_LINES": "1",
            }
            sys_path = f"import sys; sys.path.insert(0, {str(root)!r})\n"
            run = sys_path + "import unittest; unittest.main('test_a', argv=['x', 'T.test_twice'])"
            done = subprocess.run(
                [sys.executable, "-c", run], env=env, capture_output=True, text=True, check=False
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            (record,) = [json.loads(row.read_text()) for row in (root / "out").iterdir()]
        self.assertNotIn("scripts/fitness_probe/sitecustomize.py", record["lines"])


class AReaderComparesTwoRunsTest(unittest.TestCase):
    def test_a_trim_shows_the_tests_removed_and_the_lines_nothing_reaches_now(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = tree(Path(folder), {"scripts/fitness/tools.json": area("tools", "test_a")})
            for name, reached in (("before", {IDS[0]: [1, 2], IDS[1]: [5]}), ("after", {})):
                seen = reached or {IDS[0]: [1]}
                tree(
                    root / name,
                    {
                        "scripts.tests.json": json.dumps([[t, "test_a"] for t in seen]),
                        "scripts.lines.json": json.dumps(
                            {t: {"scripts/lib.py": n} for t, n in seen.items()}
                        ),
                    },
                )
            found = ask_json(root, "compare", "before", "after")
        self.assertEqual(found["areas"]["tools"]["tests"], [2, 1])
        self.assertEqual(found["areas"]["tools"]["removed"], [IDS[1]])
        self.assertEqual(found["lines_no_longer_reached"], {"scripts/lib.py": [2, 5]})


class AModuleBelongsToOneAreaTest(unittest.TestCase):
    def test_the_command_stops_and_names_a_module_with_no_area_or_two(self) -> None:
        table: dict[str, dict[str, str]] = {
            "has no area": {"scripts/fitness/tools.json": area("tools", "test_other")},
            "more than one area": {
                "scripts/fitness/tools.json": area("tools", "test_a"),
                "scripts/fitness/more.json": area("more", "test_a"),
            },
        }
        for reason, areas in table.items():
            for module in ("test_a", "testother"):
                if module == "testother" and reason == "more than one area":
                    continue
                name = f"scripts/tests/{module}.py"
                with self.subTest(reason, module=module), tempfile.TemporaryDirectory() as folder:
                    root = tree(Path(folder), {name: "", **areas})
                    code, text = ask(root, "report")
                    self.assertEqual(code, 2)
                    self.assertIn(name, text)
                    self.assertIn(reason, text)

    def test_totals_are_not_printed_over_a_measured_test_with_no_area(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = tree(
                Path(folder),
                {
                    "scripts/fitness/tools.json": area("tools", "test_a"),
                    "run/scripts.tests.json": '[["test_gone.T.test_x", "test_gone"]]',
                },
            )
            code, text = ask(root, "report", "--from", "run")
        self.assertEqual(code, 2, text)
        self.assertIn("test_gone", text)


class AReaderAsksAboutAFrontendFileTest(unittest.TestCase):
    def test_the_tests_that_import_it_are_named_and_no_cpu_time_is_made_up(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = tree(
                Path(folder).resolve(),
                {
                    "scripts/fitness/ui.json": json.dumps(
                        {"area": "ui", "suite": "vitest", "modules": ["frontend/*"]}
                    ),
                    "frontend/src/lib/word.ts": "export const word = 1;",
                    "frontend/src/lib/data.json": "{}",
                    "frontend/src/lib/look.css": "",
                    "frontend/src/lib/notes.md": "",
                    "frontend/src/lib/data.test.ts": "import d from './data.json';"
                    "import './look.css?inline';",
                    "frontend/build/page.test.mjs": "",
                    "frontend/src/ui/card.ts": "import { word } from '../lib/word';",
                    "frontend/src/ui/card.test.ts": "import './card';",
                    "frontend/src/lib/word.test.ts": "import { word } from '@/lib/word';",
                    "run/vitest.tests.json": '[["a test", "frontend/src/ui/card.test.ts"]]',
                },
            )
            measured = ask_json(root, "report", "--from", "run")["areas"]["ui"]
            # Vitest reports no CPU time, so the reader is shown none rather than zero.
            self.assertNotIn("cpu_seconds", measured)
            found = ask_json(root, "reach", "frontend/src/lib/word.ts")["tests"]
            for name in ("data.json", "look.css"):
                with self.subTest(name):
                    rows = ask_json(root, "reach", f"frontend/src/lib/{name}")["tests"]
                    self.assertEqual(
                        [row["test"] for row in rows], ["frontend/src/lib/data.test.ts"]
                    )
            code, text = ask(root, "reach", "frontend/src/lib/notes.md")
            self.assertEqual(code, 2, text)
            _, text = ask(root, "report", "--from", "run")
            self.assertIn("Not measured: 1 *.test.mjs", text)
        self.assertEqual(
            [(row["test"], row["imports_away"]) for row in found],
            [("frontend/src/lib/word.test.ts", 1), ("frontend/src/ui/card.test.ts", 2)],
        )


if __name__ == "__main__":
    unittest.main()
