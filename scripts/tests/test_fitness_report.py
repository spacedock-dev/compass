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
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fitness_weekly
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
    REAL_TIME_TESTS = True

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
        # The slot the dashboard suite's step counter takes while it counts.
        sys.monitoring.use_tool_id(4, "steps")
        sys.monitoring.free_tool_id(4)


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

    def test_the_slow_and_repeated_tests_show_up_and_each_module_gets_a_shard_cost(self) -> None:
        tools = ask_json(self.root, "report")["areas"]["tools"]
        self.assertEqual(tools["tests"], 3)
        self.assertEqual(tools["slowest"][0]["test"], IDS[0])
        self.assertEqual(tools["same_lines_as_another"], 2)
        self.assertEqual(tools["no_own_line"], 2)
        slow = ask_json(self.root, "slow", "--over", "0.01")
        self.assertEqual([row["test"] for row in slow], [IDS[0]])
        # A shard runs its one-at-a-time tests alone and the rest on four cores.
        seconds = dict.fromkeys(IDS, 4.0) | {PREPARED: 3.0}
        measured = self.root / ".test-fitness"
        # A test another module imports is listed once for each; its recorded time is already
        # the sum of both runs.
        inventory = json.loads((measured / "scripts.tests.json").read_text())
        tree(
            self.root / "known",
            {
                "scripts.tests.json": json.dumps([*inventory, inventory[0]]),
                "scripts.times.json": json.dumps(
                    {"tests": {t: {"s": s, "cpu": s} for t, s in seconds.items()}}
                ),
            },
        )
        costs = self.root / "scripts/shard_costs.json"
        costs.write_text('{"dashboard": {"test_kept": 7.0}}')
        code, text = ask(self.root, "shard-costs", "--from", "known")
        self.assertEqual(code, 0, text)
        # Three 4 s tests over four cores, and one 3 s test alone; a suite not measured is kept.
        self.assertEqual(
            {"dashboard": {"test_kept": 7.0}, "scripts": {"test_a": 3.0, "test_b": 3.0}},
            json.loads(costs.read_text()),
        )
        # A file the runner refuses is replaced, not carried into the new one.
        for broken in ("", '{"dashboard": []}', '{"dashboard": {"test_kept": NaN}}'):
            costs.write_text(broken)
            code, text = ask(self.root, "shard-costs", "--from", "known")
            with self.subTest(broken=broken):
                self.assertEqual(code, 0, text)
                self.assertEqual(["scripts"], list(json.loads(costs.read_text())))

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


BOT = {"login": "github-actions[bot]", "type": "Bot"}
MARK = "<!-- compass-weekly-test-report -->"
SLOW_ID = "test_a.T.test_planted_slow"
HOSTILE = "test_a.T.test_@octocat `x` <!-- y --> [z](http://evil) \n# heading"
NIGHT = {
    "id": 7,
    "html_url": "https://github.com/o/r/actions/runs/7",
    "status": "completed",
    "conclusion": "failure",
    "created_at": "2027-01-04T06:17:00Z",
}


class GitHub:
    """Answers the calls the weekly report makes, and keeps what it was asked to write."""

    def __init__(self, issues: list[dict[str, Any]] | None = None) -> None:
        self.issues = issues or []
        self.writes: list[tuple[str, str, dict[str, Any]]] = []
        self.runs: list[dict[str, Any]] = [NIGHT]
        self.jobs: list[dict[str, Any]] = []
        self.down = False

    def __call__(self, args: list[str], body: str | None = None) -> str:
        if self.down:
            raise fitness_weekly.GitHubError("gh: HTTP 500")
        path = next(a for a in args if a.startswith("repos/"))
        if body is not None:
            method = args[args.index("--method") + 1]
            self.writes.append((method, path, json.loads(body)))
            return "{}"
        if "/runs/" in path:
            return json.dumps([{"jobs": self.jobs}])
        if "/runs" in path:
            return json.dumps({"workflow_runs": self.runs})
        return json.dumps([self.issues])


def issue(number: int, body: str, **more: Any) -> dict[str, Any]:
    return {"number": number, "body": body, "user": BOT, "state": "open", **more}


class AWeek(unittest.TestCase):
    """A data folder as the measuring legs leave it, and the issue the publisher would write."""

    def setUp(self) -> None:
        self.fresh()

    def fresh(self) -> None:
        """A new tree with nothing measured and no issue, so no table row sees another's."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = tree(
            Path(folder.name).resolve(),
            {
                "scripts/fitness/tools.json": json.dumps(
                    {
                        "area": "tools",
                        "suite": "scripts",
                        "modules": ["test_a"],
                        "baseline": {"tests": 1, "cpu_seconds": 1.0},
                    }
                ),
                "scripts/fitness/totals.json": json.dumps(
                    {
                        "platform": "Darwin arm64",
                        "python_coverage": {"statements": 90.0, "branches": 80.0},
                        "frontend_coverage": {"lines": 90.0},
                    }
                ),
                "scripts/fitness/ceilings.json": '{"coverage_points_under_baseline": 5}',
                "scripts/faults/tools.json": json.dumps([{"id": "tools-one"}, {"id": "tools-two"}]),
            },
        )
        self.data = self.root / "data"

    def measured(self, tests: dict[str, tuple[float, str]], *, legs: int = 3) -> None:
        for number in range(1, legs + 1):
            mine = tests if number == 1 else {}
            tree(
                self.data / f"times-scripts-{number}",
                {
                    "scripts.tests.json": json.dumps([[t, "test_a"] for t in tests]),
                    "scripts.times.json": json.dumps(
                        {
                            "tests": {
                                t: {"s": s, "cpu": s, "outcome": outcome}
                                for t, (s, outcome) in mine.items()
                            }
                        }
                    ),
                    "meta.json": json.dumps({"commit": "abc123", "platform": "Linux x86_64"}),
                },
            )

    def dashboard(self) -> None:
        """Both legs of the other Python suite, with no tests of their own."""
        for number in (1, 2):
            tree(
                self.data / f"times-dashboard-{number}",
                {
                    "dashboard.tests.json": "[]",
                    "dashboard.times.json": '{"tests": {}}',
                    "meta.json": "{}",
                },
            )

    def frontend(self, suite: str, outcome: str = "passed", **meta: Any) -> None:
        """One Vitest or Storybook leg that ran one test."""
        test = f"frontend/a.test.ts::{suite}"
        tree(
            self.data / f"times-{suite}-1",
            {
                f"{suite}.tests.json": json.dumps([[test, "frontend/a.test.ts"]]),
                f"{suite}.times.json": json.dumps(
                    {"tests": {test: {"s": 0.1, "cpu": 0.0, "outcome": outcome}}}
                ),
                "meta.json": json.dumps(meta),
            },
        )

    def red(self, leg: str) -> None:
        tree(self.data / f"times-{leg}", {"meta.json": json.dumps({"failed": [leg[:-2]]})})

    def faults(self, **found: str) -> None:
        rows = [{"id": name.replace("_", "-"), "status": status} for name, status in found.items()]
        tree(self.data / "faults-1", {"faults.json": json.dumps(rows)})

    def publish(self, github: GitHub, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = fitness_weekly.main(
                [
                    "--root",
                    str(self.root),
                    "publish",
                    "--repo",
                    "o/r",
                    "--data",
                    str(self.data),
                    "--ref",
                    "refs/heads/main",
                    *argv,
                ],
                gh=github,
            )
        return code, out.getvalue()

    def body(self, github: GitHub) -> str:
        code, text = self.publish(github)
        self.assertEqual(code, 0, text)
        (write,) = github.writes
        return str(write[2]["body"])


def part(body: str, heading: str) -> str:
    return (
        body
        if not heading
        else body.split(f"## {heading}")[1].split("\n## ", maxsplit=1)[0].strip()
    )


ONE = {"test_a.T.test_x": (0.1, "passed")}
NEW_ISSUE = ("POST", "repos/o/r/issues", None)


class AReaderOpensTheWeeklyReportTest(AWeek):
    def again(self) -> GitHub:
        """A GitHub that already holds the report of the week measured so far, as issue 4."""
        return GitHub([issue(4, self.body(GitHub()))])

    def first(self) -> GitHub:
        self.measured(ONE)
        return GitHub()

    def good_week(self) -> GitHub:
        self.measured(ONE)
        self.dashboard()
        for suite in ("vitest", "storybook"):
            self.frontend(suite)
            claimed = {**json.loads(area(suite, "frontend/*")), "suite": suite}
            claimed["baseline"] = {"tests": 1}
            tree(self.root, {f"scripts/fitness/{suite}.json": json.dumps(claimed)})
        tree(
            self.data / "coverage-python",
            {"coverage.json": '{"statements": 90, "branches": 80}'},
        )
        tree(
            self.data / "coverage-frontend",
            {"meta.json": '{"frontend_coverage": {"lines": 90}}'},
        )
        for number in range(1, 5):
            rows = [{"id": name, "status": "caught"} for name in ("tools-one", "tools-two")]
            tree(self.data / f"faults-{number}", {"faults.json": json.dumps(rows)})
        night = {"state": "found", "url": "", "conclusion": "success", "running": False}
        tree(
            self.data / "nightly",
            {"nightly.json": json.dumps({**night, "failed": [], "unrun": []})},
        )
        # Never run by `test_fitness.py`, so a standing limit and not something that slipped.
        tree(self.root, {"frontend/build/page.test.mjs": ""})
        return GitHub()

    def since_last_week(self) -> GitHub:
        old = {"test_a.T.test_old_slow": (3.0, "passed"), "test_a.T.test_hovering": (1.9, "passed")}
        self.measured(old)
        github = self.again()
        self.measured({**old, "test_a.T.test_hovering": (2.1, "passed"), SLOW_ID: (2.5, "passed")})
        return github

    def over_a_ceiling(self) -> GitHub:
        self.measured({f"test_a.T.test_{n}": (0.1, "passed") for n in range(3)})
        self.dashboard()
        tree(
            self.data / "coverage-python",
            {"coverage.json": json.dumps({"statements": 84.9, "branches": 75.0})},
        )
        return GitHub()

    def uncaught_faults(self) -> GitHub:
        self.measured(ONE)
        self.faults(tools_one="missed")
        return GitHub()

    def broken_run(self) -> GitHub:
        self.measured(ONE)
        github = self.again()
        # One leg of three, and nothing else: CPU would be a part of the truth.
        for number in (2, 3):
            for path in (self.data / f"times-scripts-{number}").iterdir():
                path.unlink()
        tree(self.data / "coverage-python", {"coverage.json": "not json"})
        return github

    def failed_while_measuring(self) -> GitHub:
        self.measured({"test_a.T.test_x": (0.1, "failed")})
        self.red("scripts-1")
        return GitHub()

    def still_over(self) -> GitHub:
        self.over_a_ceiling()
        return self.again()

    def further_over(self) -> GitHub:
        github = self.still_over()
        self.measured({f"test_a.T.test_{n}": (0.1, "passed") for n in range(4)})
        tree(
            self.data / "coverage-python",
            {"coverage.json": json.dumps({"statements": 84.0, "branches": 75.0})},
        )
        return github

    def accepted_and_timed_out_faults(self) -> GitHub:
        self.good_week()
        for number in range(1, 5):
            self.data.joinpath(f"faults-{number}/faults.json").write_text(
                json.dumps([{"id": "tools-one", "status": "noted"}]), encoding="utf-8"
            )
        tree(self.data / "faults-4", {"faults.json": '[{"id": "tools-two", "status": "timeout"}]'})
        return GitHub()

    def partly_measured(self) -> GitHub:
        """Every leg left its files, and none of the suites is whole."""
        self.good_week()
        self.red("vitest-1")
        self.frontend("storybook")
        tree(self.data / "times-storybook-1", {"storybook.tests.json": "[]"})
        # A test no leg left a record of, as when a worker dies.
        tree(
            self.data / "times-scripts-1",
            {"scripts.times.json": '{"tests": {}}'},
        )
        (self.data / "times-dashboard-2/dashboard.times.json").unlink()
        return GitHub()

    def red_coverage(self) -> GitHub:
        self.good_week()
        tree(
            self.data / "coverage-frontend",
            {
                "meta.json": '{"failed": ["vitest"], "frontend_coverage": {"lines": 9}}',
                "vitest.times.json": '{"tests": {}}',
            },
        )
        return GitHub()

    def passed_on_retry(self) -> GitHub:
        self.good_week()
        self.measured({"test_a.T.test_x": (0.1, "failed")})
        return GitHub()

    def slow_after_a_partial_week(self) -> GitHub:
        """The earlier run never had the whole suite, so it cannot say what is new."""
        self.measured({SLOW_ID: (2.5, "passed")}, legs=2)
        github = self.again()
        self.measured({SLOW_ID: (2.5, "passed")})
        return github

    def grown(self) -> GitHub:
        self.measured(ONE)
        self.dashboard()
        github = self.again()
        self.measured({**ONE, "test_a.T.test_y": (0.1, "passed")})
        return github

    def closed_report(self) -> GitHub:
        self.measured(ONE)
        return GitHub([issue(9, f"{MARK}\n"), issue(5, f"{MARK}\n", state="closed")])

    def test_a_reader_is_told_what_this_week_s_figures_say(self) -> None:
        # Each row: the week, what is written, and the words present and absent under a heading
        # ("" is the whole body).
        table: list[tuple[Any, ...]] = [
            (
                self.first,
                NEW_ISSUE,
                {
                    "": [
                        "`tools`: tests 1 (baseline 1, +0; no earlier run)",
                        "CPU 0.1s (baseline 1.0s, -0.9s; no earlier run)",
                    ]
                },
                {},
            ),
            (
                self.good_week,
                NEW_ISSUE,
                # The whole of the section, up to the next heading.
                {
                    "": ["\n## What slipped\n\nNothing.\n\n## "],
                    "Ceilings": ["Vitest tests: 1, within the ceiling of 1"],
                    "Not measured": ["1 *.test.mjs files"],
                },
                {},
            ),
            (
                self.still_over,
                ("PATCH", "repos/o/r/issues/4", "open"),
                {
                    "Ceilings": ["3, still over the ceiling", "84.9%, still more than"],
                },
                {"What slipped": ["ceiling", "coverage:"]},
            ),
            (
                self.further_over,
                ("PATCH", "repos/o/r/issues/4", "open"),
                {"What slipped": ["4, still over the ceiling", "84.0%, still more than"]},
                {"What slipped": ["branches coverage"]},
            ),
            (
                self.accepted_and_timed_out_faults,
                NEW_ISSUE,
                {
                    "Seeded faults": [
                        "0 no test caught",
                        "Accepted, with a note (1): `tools-one`",
                        "Timed out (1): `tools-two`",
                    ],
                    "What slipped": ["Not measured: planted faults: 1 of 2 have no result"],
                    "Not measured": ["planted faults: 1 of 2"],
                },
                {"What slipped": ["no test caught"]},
            ),
            (
                self.partly_measured,
                NEW_ISSUE,
                {
                    **{
                        heading: [
                            "vitest: it went red with no failed test",
                            "storybook: its list of tests is empty",
                            "scripts: 1 of 1 have no result",
                            "dashboard leg 2 of 2",
                        ]
                        for heading in ("What slipped", "Not measured")
                    },
                    "Ceilings": ["Vitest tests: not measured", "Python tests: not measured"],
                    "Areas": ["`tools`: tests not measured"],
                    "Slow tests": ["Not measured."],
                },
                {"": ['"vitest_tests"', '"slow":{"scripts"']},
            ),
            (
                self.red_coverage,
                NEW_ISSUE,
                {"What slipped": ["Not measured: Frontend coverage"]},
                {"": ["9.0%", '"lines":9']},
            ),
            (
                self.passed_on_retry,
                NEW_ISSUE,
                {
                    "Tests that failed": ["`test_a.T.test_x`: passed only on retry"],
                    "What slipped": ["Tests that passed only on retry: 1."],
                },
                {"What slipped": ["failed while measuring"]},
            ),
            (
                self.slow_after_a_partial_week,
                ("PATCH", "repos/o/r/issues/4", "open"),
                {"Slow tests": ["No earlier run to compare with."]},
                {"What slipped": ["New slow"]},
            ),
            (
                self.grown,
                ("PATCH", "repos/o/r/issues/4", "open"),
                {"What slipped": ["Python tests grew by 1 since the last run, to 2."]},
                {},
            ),
            (
                self.since_last_week,
                ("PATCH", "repos/o/r/issues/4", "open"),
                {"": ["tests 3 (baseline 1, +2; last run 2, +1)"], "What slipped": [SLOW_ID]},
                {"What slipped": ["test_old_slow", "test_hovering"]},
            ),
            (
                self.over_a_ceiling,
                NEW_ISSUE,
                {
                    "What slipped": [
                        "Python tests: 3, over the ceiling of 1",
                        "Python statements coverage: 84.9%, more than 5 points under",
                    ]
                },
                {"What slipped": ["branches coverage: 75.0%, more", "still"]},
            ),
            (
                self.uncaught_faults,
                NEW_ISSUE,
                {
                    "": [
                        "2 planted, 1 run, 1 no test caught",
                        "Planted faults no test caught: 1.",
                        "`tools-one`: `missed`",
                        "Not run (1): `tools-two`",
                    ]
                },
                {},
            ),
            (
                self.broken_run,
                ("PATCH", "repos/o/r/issues/4", "open"),
                {
                    "What slipped": ["Not measured: scripts leg 2", "Not measured: faults leg 1"],
                    "Not measured": [
                        "scripts leg 2",
                        "dashboard leg 1",
                        "vitest",
                        "Python coverage",
                        "faults",
                    ],
                    # The figure it could not take stays for the next comparison.
                    "": ["CPU not measured (baseline 1.0s; last run 0.1s)", '"cpu":0.1'],
                },
                {},
            ),
            (
                self.failed_while_measuring,
                NEW_ISSUE,
                {
                    "Tests that failed": ["`test_a.T.test_x`"],
                    "What slipped": ["Tests that failed while measuring: 1."],
                },
                {"": ["on retry"]},
            ),
            # A closed report is reopened, the older one of two, and no new one is opened.
            (self.closed_report, ("PATCH", "repos/o/r/issues/5", "open"), {"": [MARK]}, {}),
        ]
        for week, written, present, absent in table:
            with self.subTest(week.__name__):
                self.fresh()
                github = week()
                body = self.body(github)
                ((method, path, sent),) = github.writes
                self.assertEqual((method, path, sent.get("state")), written)
                self.assertTrue(body.startswith(MARK))
                for heading, words in present.items():
                    for word in words:
                        self.assertIn(word, part(body, heading))
                for heading, words in absent.items():
                    for word in words:
                        self.assertNotIn(word, part(body, heading))


class TheReportKeepsToItsOwnIssueTest(AWeek):
    def setUp(self) -> None:
        super().setUp()
        self.measured(ONE)

    def test_someone_elses_issue_is_never_taken_over(self) -> None:
        stranger = {"login": "mallory", "type": "User"}
        github = GitHub(
            [
                issue(1, f"{MARK}\nmine", user=stranger, title="Weekly test report"),
                issue(2, f"quoting {MARK}", title="Weekly test report"),
                issue(3, f"{MARK}\n", pull_request={"url": "x"}),
            ]
        )
        self.body(github)
        self.assertEqual(github.writes[0][:2], ("POST", "repos/o/r/issues"))

    def test_text_a_test_job_or_an_editor_left_never_pings_marks_up_or_stops_the_report(
        self,
    ) -> None:
        ping = "@octocat"
        self.measured({HOSTILE: (9.0, "failed"), "test_a.T.test_x": (0.1, ping)})
        tree(
            self.data / "faults-1",
            {"faults.json": json.dumps([{"id": "tools-one", "status": ping}])},
        )
        tree(
            self.data / "coverage-python",
            {"coverage.json": json.dumps({"statements": 90, "branches": 80, ping: 1})},
        )
        night = {"state": "found", "url": ping, "conclusion": ping, "running": False}
        tree(
            self.data / "nightly",
            {"nightly.json": json.dumps({**night, "failed": [[ping, ping]], "unrun": [ping]})},
        )
        body = self.body(GitHub())
        self.assertIn(f"`{ping}`", body)
        line = next(x for x in body.splitlines() if "test_@octocat" in x)
        self.assertRegex(line, r"`test_a\.T\.test_@octocat 'x' [^`]*`")
        self.assertNotIn("\n# heading", body)
        self.assertNotIn("octocat", re.sub(r"`[^`\n]*`", "", body))

        # An edited block is no history for the field that is wrong, and the report goes out.
        hexes = ["0" * 12] * 6000
        for block in (
            '{"totals":[1]}',
            '{"totals":{"python_tests":"3"}}',
            '{"areas":{"tools":5}}',
            '{"areas":{"tools":{"tests":"about 12"}}}',
            '{"python_coverage":[90]}',
            '{"slow":{"scripts":5}}',
            '{"totals":{"python_tests":1e999}}',
            "[" * 100_000,
            json.dumps({"slow": {"vitest": hexes, "storybook": hexes, "dashboard": hexes}}),
        ):
            with self.subTest(block[:40]):
                self.fresh()
                self.measured(ONE)
                old = f"{MARK}\n<!-- compass-weekly-data\n{block}\n-->\n"
                body = self.body(GitHub([issue(4, old)]))
                self.assertLessEqual(len(body), 65_536)
                self.assertIn("## Areas", body)
                self.assertNotIn("Cut to fit", body)
                self.assertIn("no earlier run", part(body, "Areas"))
        # One odd file costs only its own section.
        lone = "test_a.T.\ud83d"
        for name, path, text in (
            ("deep nesting", "faults-1/faults.json", "[" * 200_000),
            ("huge number", "coverage-python/coverage.json", '{"statements": 1' + "0" * 400 + "}"),
            ("half an emoji", "", ""),
        ):
            with self.subTest(name):
                self.fresh()
                self.measured({lone: (9.0, "passed")} if not path else ONE)
                if path:
                    tree(self.data, {path: text})
                self.assertIn("## Areas", self.body(GitHub()))

    def test_a_dry_run_or_a_failed_listing_writes_nothing(self) -> None:
        github = GitHub()
        code, text = self.publish(github, "--dry-run")
        self.assertEqual((code, github.writes), (0, []), text)
        self.assertIn(MARK, text)
        self.assertIn("## What slipped", text)
        # Actions compares refs without regard to case; the script does not.
        code, text = self.publish(github, "--ref", "refs/heads/Main")
        self.assertEqual((code, github.writes), (0, []), text)
        # A listing that fails must not look like no issue, or a second one appears.
        github = GitHub()
        github.down = True
        code, text = self.publish(github)
        self.assertEqual((code, github.writes), (1, []), text)


def started(jobs: dict[str, Any], root: Path) -> tuple[dict[str, set[str]], ...]:
    """What the workflow's steps would write: folders by script, shares by suite, artifacts."""
    # What the other steps read, so `set -u` does not stop the report step's shell.
    unused = dict.fromkeys(("REPO", "RUN_URL", "REF", "DRY_RUN"), "x")
    unused["GITHUB_STEP_SUMMARY"] = os.devnull
    # The shipped shell, with an interpreter that only says what it was given.
    echo = 'python3() { printf "%s\\n" "$*"; }\n'
    opened: dict[str, set[str]] = {}
    parts: dict[str, set[str]] = {}
    artifacts: set[str] = set()
    for job in jobs.values():
        matrix = job.get("strategy", {}).get("matrix", {})
        rows = [
            {"suite": suite, "shard": shard}
            for suite in matrix.get("suite", [""])
            for shard in matrix.get("shard", [1])
            if {"suite": suite, "shard": shard} not in matrix.get("exclude", [])
        ]
        for row, step in [(row, step) for row in rows for step in job["steps"]]:
            where = {"SUITE": row["suite"], "SHARD": str(row["shard"])}
            if "upload-artifact" in step.get("uses", ""):
                name = step["with"]["name"]
                for key, value in where.items():
                    name = name.replace("${{ matrix." + key.lower() + " }}", value)
                artifacts.add(name)
            if "scripts/" not in step.get("run", ""):
                continue
            said = subprocess.run(
                ["bash", "-c", echo + step["run"]],  # noqa: S607 - the system's bash
                capture_output=True,
                text=True,
                check=True,
                cwd=root,
                env={**os.environ, **where, **unused},
            ).stdout.split()
            for flag in {"--out", "--json", "--data"} & set(said):
                out = said[said.index(flag) + 1].removeprefix(".test-fitness/weekly")
                opened.setdefault(said[0], set()).add(out.strip("/"))
            if "--shard" in said:
                suite = f"{said[0]} {row['suite']}"
                parts.setdefault(suite, set()).add(said[said.index("--shard") + 1])
    return opened, parts, {"all": artifacts}


class TheReportExpectsTheLegsTheWorkflowStartsTest(AWeek):
    def test_a_leg_the_workflow_starts_is_never_unread_or_reported_missing(self) -> None:
        text = (
            Path(__file__).resolve().parents[2] / ".github/workflows/weekly-tests.yml"
        ).read_text(encoding="utf-8")
        jobs = yaml.safe_load(text)["jobs"]
        opened, parts, found = started(jobs, self.root)
        artifacts = found["all"]

        def shares(count: int) -> set[str]:
            return {f"{n}/{count}" for n in range(1, count + 1)}

        legs = fitness_weekly.LEGS
        self.assertEqual(
            opened["scripts/test_fitness.py"],
            {f"times-{suite}-{n}" for suite, last in legs.items() for n in range(1, last + 1)}
            | {"coverage-frontend"},
        )
        self.assertEqual(
            opened["scripts/seeded_faults.py"],
            {f"faults-{n}/faults.json" for n in range(1, fitness_weekly.FAULT_SHARDS + 1)},
        )
        self.assertEqual(
            opened["scripts/fitness_weekly.py"],
            {"coverage-python", "nightly/nightly.json", ""},
        )
        for suite in ("dashboard", "scripts"):
            self.assertEqual(parts[f"scripts/test_fitness.py {suite}"], shares(legs[suite]))
        self.assertEqual(parts["scripts/seeded_faults.py "], shares(fitness_weekly.FAULT_SHARDS))
        report = jobs["report"]["steps"][1]["with"]
        self.assertTrue(report["merge-multiple"])
        self.assertEqual(
            {name for name in artifacts if name.startswith("weekly-")},
            {name for name in artifacts if not name.startswith("coverage-data-")},
        )
        self.assertEqual(report["pattern"], "weekly-*")
        # One folder per leg, named as the artifact, so a leg that sent nothing is seen.
        fetch = next(
            step["with"]
            for step in jobs["python-coverage"]["steps"]
            if "download-artifact" in step.get("uses", "")
        )
        self.assertNotIn("merge-multiple", fetch)
        self.assertEqual(
            (fetch["pattern"], fetch["path"]),
            ("coverage-data-*", ".test-fitness/weekly/coverage-python/coverage"),
        )
        expected = {name for name in artifacts if name.startswith("coverage-data-")}
        for name in sorted(expected)[:-1]:
            tree(self.data / "coverage" / name, {".coverage.host.pid1.X": ""})
        code = fitness_weekly.main(
            ["--root", str(self.root), "coverage", "--out", str(self.data)], gh=GitHub()
        )
        self.assertEqual((code, (self.data / "coverage.json").exists()), (1, False))


class AReaderAsksAboutTheNightlyGateTest(AWeek):
    def nightly(self, github: GitHub) -> str:
        out = self.data / "nightly/nightly.json"
        code = fitness_weekly.main(
            [
                "--root",
                str(self.root),
                "nightly",
                "--repo",
                "o/r",
                "--out",
                str(out),
                "--now",
                "2027-01-04T08:00:00Z",
            ],
            gh=github,
        )
        self.assertEqual(code, 0)
        self.measured({"test_a.T.test_x": (0.1, "passed")})
        return self.body(github)

    def test_a_reader_is_told_how_last_night_s_run_went(self) -> None:
        def job(name: str, how: str | None, runner: str | None = "r", **more: Any) -> Any:
            status = "completed" if how else "queued"
            done = "2027-01-04T07:00:00Z" if how else None
            return {
                "name": name,
                "status": status,
                "conclusion": how,
                "runner_name": runner,
                "completed_at": done,
                **more,
            }

        gate = job("quality-gate", "success")
        red = job("quality-gate", "failure")
        jobs = [
            red,
            job("Type check", "failure"),
            job("Tests (macos-latest)", "cancelled", ""),
            job("Lint", "success"),
        ]
        unrun = [gate, job("Frontend (macos-latest)", "cancelled", None)]
        old = {**gate, "completed_at": "2027-01-01T06:17:00Z"}
        skipped = job("quality-gate", "skipped")
        pending = job("quality-gate", None)
        # The latest run started long ago and its gate finished lately.
        early = {**NIGHT, "created_at": "2027-01-01T06:17:00Z"}
        running = {**NIGHT, "status": "in_progress", "conclusion": None}
        # Runs, jobs, words in the section, words not in it, and the line under "What slipped".
        table: dict[str, tuple[list[Any], list[Any], list[str], list[str], str]] = {
            "a failed job beside a macos job that never ran": (
                [NIGHT],
                jobs,
                [
                    "https://github.com/o/r/actions/runs/7",
                    "Failed: `Type check` (`failure`)",
                    "Did not run, no runner: `Tests (macos-latest)`",
                ],
                ["Failed: `Tests (macos", "Lint"],
                "quality-gate job on main ended `failure`. Jobs failed or cancelled: 1.",
            ),
            "only unrun macos jobs turned the run red": (
                [{**NIGHT, "conclusion": "cancelled"}],
                unrun,
                ["nothing that ran failed"],
                ["Failed:"],
                "",
            ),
            "the gate passed while a job still waits for a runner": (
                [running],
                [gate, job("Frontend (macos-latest)", None, None)],
                ["`success`", "Did not run, no runner"],
                ["Failed:"],
                "",
            ),
            "the gate was skipped": (
                [NIGHT],
                [skipped],
                ["`skipped`"],
                [],
                "ended `skipped`",
            ),
            "the gate has not finished": (
                [running],
                [pending],
                ["has not finished"],
                [],
                "has not finished",
            ),
            "the run has no gate job": ([NIGHT], [], ["missing"], [], "is missing"),
            "no run at all": ([], [], ["missing"], [], "is missing"),
            "a gate from days ago": ([NIGHT], [old], ["missing"], [], "is missing"),
            "an old start and a late finish": (
                [early],
                [gate],
                ["`success`"],
                ["missing"],
                "",
            ),
        }
        for name, (runs, ran, present, absent, slipped) in table.items():
            with self.subTest(name):
                self.fresh()
                github = GitHub()
                github.runs, github.jobs = runs, ran
                body = self.nightly(github)
                text = part(body, "Nightly gate on main")
                for word in present:
                    self.assertIn(word, text)
                for word in absent:
                    self.assertNotIn(word, text)
                news = part(body, "What slipped")
                if slipped:
                    self.assertIn(slipped, news)
                else:
                    self.assertNotIn("ightly", news)


if __name__ == "__main__":
    unittest.main()
