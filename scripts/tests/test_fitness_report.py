"""The fitness report shows a reader what is slow, what is repeated and what is already tested.

One small suite is measured once, with the real runner and probe, and every reading command is
asked about that run.
"""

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
"""

IDS = ["test_a.T.test_slow", "test_a.T.test_twice", "test_a.T.test_twice_again"]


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
                "scripts/fitness/tools.json": area("tools", "test_a"),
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
            "scripts/lib.py": IDS,
            "scripts/lib.py:3": IDS[1:],
            IDS[1]: IDS[2:],
        }
        for target, expected in table.items():
            with self.subTest(target):
                found = ask_json(self.root, "reach", target)["tests"]
                self.assertEqual(sorted(row["test"] for row in found), expected)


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
        table = {
            "has no area": {"scripts/fitness/tools.json": area("tools", "test_other")},
            "more than one area": {
                "scripts/fitness/tools.json": area("tools", "test_a"),
                "scripts/fitness/more.json": area("more", "test_a"),
            },
        }
        for reason, areas in table.items():
            with self.subTest(reason), tempfile.TemporaryDirectory() as folder:
                root = tree(Path(folder), {"scripts/tests/test_a.py": "", **areas})
                code, text = ask(root, "report")
                self.assertEqual(code, 2)
                self.assertIn("scripts/tests/test_a.py", text)
                self.assertIn(reason, text)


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
        self.assertEqual(
            [(row["test"], row["imports_away"]) for row in found],
            [("frontend/src/lib/word.test.ts", 1), ("frontend/src/ui/card.test.ts", 2)],
        )


if __name__ == "__main__":
    unittest.main()
