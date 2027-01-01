#!/usr/bin/env python3
"""Report how fit the tests are, by area. It reports, and removes no test and no file of yours.

    python3 scripts/test_fitness.py measure [--suite NAME ...] [--lines] [--coverage] [-j N]
                                            [--shard K/N]
    python3 scripts/test_fitness.py report
    python3 scripts/test_fitness.py compare BEFORE AFTER
    python3 scripts/test_fitness.py reach FILE[:FIRST[-LAST]] | TEST-ID
    python3 scripts/test_fitness.py slow [--over SECONDS]
    python3 scripts/test_fitness.py baseline [--area NAME]
    python3 scripts/test_fitness.py shard-costs

`measure` runs the suites and writes what it saw to `--out` (`.test-fitness/`); the other commands
read that folder (`--from`). `--lines` records which source lines each Python test reaches, which
`reach` and the own-line counts need, and `--coverage` records statement and branch coverage. Take
them in two runs: some tests skip themselves under coverage. A measurement drops lines and coverage
taken from other source than it sees. `report`, `compare`, `reach` and `slow` take `--json`.

Areas are `scripts/fitness/<area>.json`, and every test module belongs to exactly one: a module
with none stops the command.

Lines run in a child process, for a value an earlier test cached, or by a thread that outlives its
test are not seen, so no test recorded on a line does not mean no test covers it.
"""

from __future__ import annotations

import argparse
import ast
import collections
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
AREAS = "scripts/fitness"
TOTALS = "totals.json"
# What `fitness_weekly.py` holds the counts to. With `totals.json`, not an area.
NOT_AREAS = (TOTALS, "ceilings.json")
SHARD_COSTS = "scripts/shard_costs.json"
# The cores of the Linux runners the gate's shards run on.
RUNNER_CORES = 4
# Where each suite's tests are: (start folder, top folder) for unittest, patterns for Vitest.
PYTHON_SUITES = {
    "dashboard": ("compass/skills/compass/tests", "."),
    "scripts": ("scripts/tests", "scripts/tests"),
}
FRONTEND_SUITES = {
    "vitest": ("frontend/**/*.test.ts", "frontend/**/*.test.tsx"),
    "storybook": ("frontend/stories/**/*.stories.tsx",),
}
SUITES = (*PYTHON_SUITES, *FRONTEND_SUITES)
# `frontend/storybook/parts.mjs` splits the story files in three, because one browser page ran out
# of memory on the whole set.
STORY_SHARDS = 3
SLOWEST = 5
BLIND = (
    "Lines run in a child process, for a value an earlier test cached, or by a thread that outlives"
    " its test are not seen, so no test recorded on a line does not mean no test covers it."
)
INEXACT = "inputs may differ: a place to look, not proof"
# What was not measured, which is never counted as reaching nothing.
UNMEASURED = ("skipped", "failed", "unrecorded")
# The files whose change makes recorded lines and coverage those of other code.
SOURCE_SUFFIXES = (".py", ".ts", ".tsx", ".mts", ".mjs", ".js", ".css")
# What the frontend import graph can answer about.
IMPORTABLE = (".ts", ".tsx", ".mjs", ".json", ".css")

# The lines one test reached: for each source file, an integer with bit N set for line N. A full run
# holds 27.6 million test-and-line pairs, which as tuples in sets took 6.4 GB.
Reached = dict[str, int]
Lines = dict[str, Reached]


class FitnessError(Exception):
    """A refusal, printed as one line."""


# ---------------------------------------------------------------------------- areas


def load_areas(root: Path) -> list[dict[str, Any]]:
    areas = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((root / AREAS).glob("*.json"))
        if path.name not in NOT_AREAS
    ]
    if not areas:
        message = f"no area files under {root / AREAS}"
        raise FitnessError(message)
    return areas


def test_files(root: Path, suite: str) -> list[str]:
    """The suite's test modules on disk, as repository paths."""
    if suite in PYTHON_SUITES:
        found = (root / PYTHON_SUITES[suite][0]).rglob("test*.py")
    else:
        found = (path for pattern in FRONTEND_SUITES[suite] for path in root.glob(pattern))
    return sorted(
        path.relative_to(root).as_posix() for path in found if "node_modules" not in path.parts
    )


def owners(areas: list[dict[str, Any]], suite: str, path: str) -> list[str]:
    """The areas that claim a module: by name in a Python suite, by path pattern in the others."""
    name = Path(path).stem if suite in PYTHON_SUITES else path
    return [
        area["area"]
        for area in areas
        if area["suite"] == suite and any(fnmatch.fnmatch(name, m) for m in area["modules"])
    ]


def check_membership(root: Path, areas: list[dict[str, Any]]) -> None:
    wrong = []
    for suite in SUITES:
        for path in test_files(root, suite):
            claimed = owners(areas, suite, path)
            if not claimed:
                wrong.append(f"{path} has no area; add it to one of {AREAS}/*.json")
            elif len(claimed) > 1:
                wrong.append(f"{path} is in more than one area: {', '.join(claimed)}")
    if wrong:
        raise FitnessError("\n".join(wrong))


# ---------------------------------------------------------------------------- measuring


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path: Path, default: object = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def source_hashes(root: Path) -> dict[str, str]:
    found = {}
    for folder, folders, files in os.walk(root):
        folders[:] = [f for f in folders if not f.startswith(".") and f != "node_modules"]
        for name in files:
            if name.endswith(SOURCE_SUFFIXES):
                path = Path(folder, name)
                found[path.relative_to(root).as_posix()] = file_hash(path)
    return found


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint(hashes: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def inventory(start: str, top: str) -> list[list[str]]:
    """Every test unittest discovers, as [id, module]. Run in the measured tree."""
    found: list[list[str]] = []
    pending: list[unittest.TestSuite | unittest.TestCase] = [
        unittest.TestLoader().discover(start, top_level_dir=top)
    ]
    while pending:
        item = pending.pop()
        if isinstance(item, unittest.TestSuite):
            pending.extend(item)
            continue
        if type(item).__module__ == "unittest.loader":
            message = f"a test module did not import: {item.id()}"
            raise FitnessError(message)
        found.append([item.id(), type(item).__module__.rsplit(".", 1)[-1]])
    return sorted(found)


def in_own_process(root: Path, question: str, suite: str) -> Any:
    """What this script answers about a suite from a process of its own."""
    start, top = PYTHON_SUITES[suite]
    with tempfile.TemporaryDirectory(prefix="fitness-home-") as home:
        # Discovery imports the test modules, which must not reach the reader's own store.
        private = {**os.environ, "COMPASS_HOME": home}
        listing = subprocess.run(  # noqa: S603 - our own commands
            [sys.executable, str(HERE / "test_fitness.py"), question, start, top],
            cwd=root,
            env=private,
            capture_output=True,
            text=True,
            check=False,
        )
    if listing.returncode:
        raise FitnessError(listing.stderr.strip())
    return json.loads(listing.stdout.splitlines()[-1])


def list_tests(root: Path, suite: str) -> list[list[str]]:
    """The suite's `inventory`, taken in a process of its own."""
    found: list[list[str]] = in_own_process(root, "_inventory", suite)
    return found


def pack(numbers: Iterable[int]) -> int:
    """Distinct line numbers as one integer."""
    return sum(map((1).__lshift__, numbers))


def unpack(bits: int) -> list[int]:
    text = bin(bits)[:1:-1]
    found, number = [], text.find("1")
    while number >= 0:
        found.append(number)
        number = text.find("1", number + 1)
    return found


def union(many: Iterable[Reached]) -> Reached:
    total: Reached = {}
    for reached in many:
        for name, bits in reached.items():
            total[name] = total.get(name, 0) | bits
    return total


def reached_twice(many: Iterable[Reached]) -> Reached:
    """The lines that more than one of these reach."""
    once: Reached = {}
    twice: Reached = {}
    for reached in many:
        for name, bits in reached.items():
            seen = once.get(name, 0)
            twice[name] = twice.get(name, 0) | (seen & bits)
            once[name] = seen | bits
    return twice


def count(reached: Reached) -> int:
    return sum(bits.bit_count() for bits in reached.values())


def write_lines(path: Path, lines: Lines) -> None:
    """A test at a time: the whole run as one object of lists would not fit a small machine."""
    with path.open("w", encoding="utf-8") as out:
        out.write("{")
        for number, (test, reached) in enumerate(sorted(lines.items())):
            files = {name: unpack(bits) for name, bits in sorted(reached.items())}
            out.write(("," if number else "") + f"\n{json.dumps(test)}:")
            out.write(json.dumps(files, separators=(",", ":")))
        out.write("\n}\n")


def read_lines(path: Path) -> Lines:
    def packed(found: dict[str, Any]) -> dict[str, Any]:
        # Each test's lists are packed as soon as they are parsed, so they never pile up.
        return {key: pack(v) if isinstance(v, list) else v for key, v in found.items()}

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    found: Lines = json.loads(text, object_hook=packed)
    return found


def run_alone(start: str, top: str) -> list[str]:
    """The ids `run_tests.py` runs one at a time. Run in the measured tree."""
    import run_tests  # noqa: PLC0415 - only this question needs the runner

    units = run_tests.discover(start, top, "test*.py")
    return sorted(
        test.id() for tests in units.values() if run_tests.is_real_time(tests) for test in tests
    )


def list_alone(root: Path, suite: str) -> set[str]:
    """The suite's `run_alone`, taken in a process of its own."""
    return set(in_own_process(root, "_alone", suite))


def read_records(raw: Path) -> tuple[dict[str, dict[str, Any]], Lines]:
    """Sum the probe's records by test id: a class imported by two modules runs twice.

    Lines run in `setUpClass` and `setUpModule` go to every test of that class or module.
    """
    times: dict[str, dict[str, Any]] = {}
    lines: Lines = {}
    setups: Lines = {}
    rank = ("skipped", "passed", "failed")  # the worst news last
    for path in sorted(raw.glob("*.jsonl")):
        for text in path.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(text)
            except ValueError:
                continue  # a worker killed mid-write
            if "id" in record:
                total = times.setdefault(record["id"], {"s": 0.0, "cpu": 0.0, "outcome": "skipped"})
                total["s"] += record["s"]
                total["cpu"] += record["cpu"]
                total["outcome"] = max(total["outcome"], record["outcome"], key=rank.index)
            if "lines" in record:
                into = (
                    lines.setdefault(record["id"], {})
                    if "id" in record
                    else setups.setdefault(record["setup"], {})
                )
                for name, numbers in record["lines"].items():
                    into[name] = into.get(name, 0) | pack(numbers)
    for test, reached in lines.items():
        cls = test.rsplit(".", 1)[0]
        for key in (cls, cls.rsplit(".", 1)[0]):
            for name, bits in setups.get(key, {}).items():
                reached[name] = reached.get(name, 0) | bits
    return times, lines


def measure_python(
    root: Path, out: Path, suite: str, args: argparse.Namespace, source: dict[str, str]
) -> bool:
    start, top = PYTHON_SUITES[suite]
    write_json(out / f"{suite}.tests.json", list_tests(root, suite))

    raw = out / f"raw-{suite}"
    shutil.rmtree(raw, ignore_errors=True)
    raw.mkdir()
    probe = [str(HERE / "fitness_probe"), os.environ.get("PYTHONPATH", "")]
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(filter(None, probe)),
        "FITNESS_OUT": str(raw),
        "FITNESS_ROOT": str(root),
        "FITNESS_TESTS": str(root / start),
        "FITNESS_LINES": "1" if args.lines else "",
    }
    command = [sys.executable, str(HERE / "run_tests.py"), "-s", start, "-t", top]
    command += ["-j", str(args.jobs)] if args.jobs else []
    command += ["--coverage"] if args.coverage else []
    command += ["--shard", args.shard] if args.shard else []
    # Coverage writes where it always does: a test that checks the runner's own data files would
    # follow a COVERAGE_FILE set here, and fail. What this run wrote is moved out afterwards.
    before = set(root.glob(".coverage.*"))
    passed = subprocess.run(command, cwd=root, env=env, check=False).returncode == 0  # noqa: S603
    if args.coverage:
        workers = {path.stem for path in raw.glob("*.jsonl")}
        for data in set(root.glob(".coverage.*")) - before:
            writer = re.search(r"\.pid(\d+)\.X", data.name)
            if writer and writer[1] in workers:
                shutil.move(data, out / "coverage" / data.name)
    times, lines = read_records(raw)
    saved = read_json(out / f"{suite}.times.json")
    mark = fingerprint(source)
    # Line recording and coverage both slow a test. Neither replaces plain times of this source,
    # and coverage, the slower of the two, replaces no times of it at all.
    stale = saved is None or saved.get("source") != mark
    if stale or (not args.coverage and (not args.lines or saved["with_lines"])):
        found = {"with_lines": args.lines, "source": mark, "tests": times}
        write_json(out / f"{suite}.times.json", found)
    if args.lines:
        write_lines(out / f"{suite}.lines.json", lines)
        outcomes = {test: row["outcome"] for test, row in times.items()}
        about = {"commit": git_commit(root), "source": source, "outcomes": outcomes}
        write_json(out / f"{suite}.lines.meta.json", about)
    shutil.rmtree(raw)
    return passed


def python_coverage(root: Path, out: Path) -> dict[str, float]:
    env = {**os.environ, "COVERAGE_FILE": str(out / "coverage" / ".coverage")}
    report = out / "python-coverage.json"
    for command in (["combine"], ["json", "--fail-under=0", "-o", str(report)]):
        subprocess.run(  # noqa: S603 - our own commands
            [sys.executable, "-m", "coverage", *command],
            cwd=root,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
    totals = json.loads(report.read_text(encoding="utf-8"))["totals"]
    return {
        "statements": round(100 * totals["covered_lines"] / totals["num_statements"], 2),
        "branches": round(100 * totals["covered_branches"] / totals["num_branches"], 2),
    }


def measure_frontend(root: Path, out: Path, suite: str, args: argparse.Namespace) -> bool:
    base = ["node", "node_modules/vitest/vitest.mjs", "run", "--reporter=dot", "--reporter=json"]
    if suite == "storybook":
        base += ["--config", "frontend/.storybook/vitest.config.mts", "--project", "storybook"]
        base += ["--maxWorkers=1"]
        runs = [[f"--shard={i}/{STORY_SHARDS}"] for i in range(1, STORY_SHARDS + 1)]
        env = {**os.environ, "STORYBOOK_DISABLE_TELEMETRY": "1"}
    else:
        runs = [[]]
        env = dict(os.environ)
        if args.coverage:
            base += ["--coverage", f"--coverage.reportsDirectory={out / 'frontend-coverage'}"]
    tests: list[list[str]] = []
    times: dict[str, dict[str, Any]] = {}
    passed = True
    for number, extra in enumerate(runs):
        report = out / f"raw-{suite}-{number}.json"
        report.unlink(missing_ok=True)
        command = [*base, f"--outputFile={report}", *extra]
        done = subprocess.run(command, cwd=root, env=env, check=False)  # noqa: S603
        passed = done.returncode == 0 and passed
        if not report.exists():
            message = f"{suite}: Vitest wrote no report"
            raise FitnessError(message)
        for file in json.loads(report.read_text(encoding="utf-8"))["testResults"]:
            path = Path(file["name"]).resolve().relative_to(root).as_posix()
            for case in file["assertionResults"]:
                # A skipped test did not run, and `vitest list` leaves it out too.
                if case.get("status") in ("skipped", "pending", "todo"):
                    continue
                test = f"{path}::{case['fullName']}"
                tests.append([test, path])
                status = case.get("status", "passed")
                total = times.setdefault(test, {"s": 0.0, "cpu": 0.0, "outcome": status})
                total["s"] += (case.get("duration") or 0) / 1000
        report.unlink()
    write_json(out / f"{suite}.tests.json", sorted(tests))
    write_json(out / f"{suite}.times.json", {"with_lines": False, "tests": times})
    return passed


def frontend_coverage(out: Path) -> dict[str, float]:
    total = read_json(out / "frontend-coverage" / "coverage-summary.json")["total"]
    return {key: total[key]["pct"] for key in ("lines", "statements", "functions", "branches")}


def git_commit(root: Path) -> str:
    def git(*command: str) -> str:
        argv = ["git", *command]
        done = subprocess.run(argv, cwd=root, capture_output=True, text=True, check=False)  # noqa: S603
        return done.stdout.strip()

    return git("rev-parse", "HEAD") + (
        " with local changes" if git("status", "--porcelain") else ""
    )


def drop_other_source(out: Path, meta: dict[str, Any], source: dict[str, str]) -> None:
    """Remove the lines and coverage this command wrote from code other than `source`."""
    for suite in PYTHON_SUITES:
        about = read_json(out / f"{suite}.lines.meta.json", {})
        if about.get("source") != source:
            (out / f"{suite}.lines.json").unlink(missing_ok=True)
            (out / f"{suite}.lines.meta.json").unlink(missing_ok=True)
    mark = fingerprint(source)
    for kind in ("python_coverage", "frontend_coverage"):
        if meta.get(kind, {}).get("source") != mark:
            meta.pop(kind, None)
    if meta.get("source") != mark:
        meta.pop("failed", None)
    meta["source"] = mark


def measure(root: Path, args: argparse.Namespace) -> int:
    out = (root / args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    meta = read_json(out / "meta.json", {})
    source = source_hashes(root)
    drop_other_source(out, meta, source)
    meta.update(
        commit=git_commit(root),
        python=platform.python_version(),
        platform=f"{platform.system()} {platform.machine()}",
    )
    suites = args.suite or list(SUITES)
    if args.coverage:
        shutil.rmtree(out / "coverage", ignore_errors=True)
        (out / "coverage").mkdir()
    failed = []
    for suite in suites:
        if suite in PYTHON_SUITES:
            passed = measure_python(root, out, suite, args, source)
        else:
            passed = measure_frontend(root, out, suite, args)
        if not passed:
            failed.append(suite)
    if args.coverage:
        mark = meta["source"]
        python = [suite for suite in suites if suite in PYTHON_SUITES]
        if python:
            found = python_coverage(root, out)
            meta["python_coverage"] = {**found, "suites": python, "source": mark}
        if "vitest" in suites:
            meta["frontend_coverage"] = {**frontend_coverage(out), "source": mark}
    meta["failed"] = sorted(set(meta.get("failed", ())) - set(suites) | set(failed))
    write_json(out / "meta.json", meta)
    if failed:
        print(f"tests failed in: {', '.join(failed)}; their figures are kept", file=sys.stderr)
    return 1 if failed else 0


# ---------------------------------------------------------------------------- reading a run


def load_run(root: Path, folder: str, *, with_lines: bool = True) -> dict[str, Any]:
    """One measured folder: tests by suite, times and reached lines by test id."""
    out = (root / folder).resolve()
    meta = read_json(out / "meta.json", {})
    meta.pop("source", None)
    for kind in ("python_coverage", "frontend_coverage"):
        meta.get(kind, {}).pop("source", None)
    run: dict[str, Any] = {"meta": meta, "tests": {}}
    run["times"], run["lines"], run["outcomes"], run["source"] = {}, {}, {}, {}
    for suite in SUITES:
        tests = read_json(out / f"{suite}.tests.json")
        if tests is None:
            continue
        run["tests"][suite] = tests
        times = read_json(out / f"{suite}.times.json", {"tests": {}})["tests"]
        run["times"].update(times)
        outcomes = {test: row["outcome"] for test, row in times.items() if "outcome" in row}
        if with_lines and (lines := read_lines(out / f"{suite}.lines.json")):
            run["lines"].update(lines)
            about = read_json(out / f"{suite}.lines.meta.json", {})
            run["source"][suite] = about.get("source", {})
            # What the lines were taken from, not a plain run's outcomes.
            outcomes = about.get("outcomes", outcomes)
        run["outcomes"].update(outcomes)
    if not run["tests"]:
        message = f"nothing measured in {out}; run `test_fitness.py measure` first"
        raise FitnessError(message)
    return run


def by_area(
    areas: list[dict[str, Any]], run: dict[str, Any]
) -> tuple[dict[str, list[str]], list[str]]:
    """Each measured area's test ids, once per time unittest or Vitest would run them.

    Also the measured modules that do not have exactly one area.
    """
    grouped: dict[str, list[str]] = {}
    orphans = set()
    for suite, tests in run["tests"].items():
        for test, module in tests:
            claimed = owners(areas, suite, module)
            if len(claimed) == 1:
                grouped.setdefault(claimed[0], []).append(test)
            else:
                orphans.add(module)
    return grouped, sorted(orphans)


def unmeasured(run: dict[str, Any], suite_tests: Iterable[str]) -> dict[str, list[str]]:
    """The tests with no usable record, by why."""
    found: dict[str, list[str]] = {kind: [] for kind in UNMEASURED}
    for test in suite_tests:
        outcome = run["outcomes"].get(test)
        if outcome is None and test not in run["times"] and test not in run["lines"]:
            outcome = "unrecorded"
        if outcome in found:
            found[outcome].append(test)
    return found


def figures(areas: list[dict[str, Any]], run: dict[str, Any], over: float) -> dict[str, Any]:
    grouped, _ = by_area(areas, run)
    # A test that skipped or failed did not do its work, so its lines are not its footprint.
    lines: Lines = {
        test: reached
        for test, reached in run["lines"].items()
        if run["outcomes"].get(test, "passed") == "passed"
    }
    shared = reached_twice(lines.values())
    footprints = collections.Counter(frozenset(r.items()) for r in lines.values() if r)
    python = {a["area"] for a in areas if a["suite"] in PYTHON_SUITES}
    report: dict[str, Any] = {}
    for area, tests in sorted(grouped.items()):
        ids = list(dict.fromkeys(tests))
        times = {test: run["times"].get(test, {"s": 0.0, "cpu": 0.0}) for test in ids}
        slowest = sorted(ids, key=lambda test: (-times[test]["s"], test))[:SLOWEST]
        left_out = unmeasured(run, ids)
        row: dict[str, Any] = {
            "tests": len(tests),
            "seconds": round(sum(t["s"] for t in times.values()), 1),
            "slowest": [{"test": t, "seconds": round(times[t]["s"], 2)} for t in slowest],
            **{kind: len(found) for kind, found in left_out.items()},
            "not_measured": left_out,
        }
        # Vitest reports no CPU time, and a zero here would read as a measured one.
        if area in python:
            row["cpu_seconds"] = round(sum(t["cpu"] for t in times.values()), 1)
            row["over_cpu_limit"] = sum(t["cpu"] > over for t in times.values())
        recorded = [test for test in ids if test in lines]
        if recorded:
            mine = union(lines[test] for test in recorded)
            inside = set(recorded)
            outside = union(reached for test, reached in lines.items() if test not in inside)
            row.update(
                lines_reached=count(mine),
                lines_only_here=count({f: bits & ~outside.get(f, 0) for f, bits in mine.items()}),
                no_own_line=sum(
                    bool(lines[t]) and not any(b & ~shared.get(f, 0) for f, b in lines[t].items())
                    for t in recorded
                ),
                no_line_reached=sum(not lines[t] for t in recorded),
                same_lines_as_another=sum(
                    bool(lines[t]) and footprints[frozenset(lines[t].items())] > 1 for t in recorded
                ),
            )
        report[area] = row
    return report


def check_measured(areas: list[dict[str, Any]], run: dict[str, Any]) -> None:
    orphans = by_area(areas, run)[1]
    if orphans:
        message = f"measured tests with no single area, so no totals: {', '.join(orphans)}"
        raise FitnessError(message)


def not_run_by_unittest(root: Path) -> int:
    """The `node --test` files, which no area holds and `measure` does not run."""
    return sum("node_modules" not in path.parts for path in root.glob("frontend/**/*.test.mjs"))


def listed(names: list[str], limit: int = 10) -> list[str]:
    more = [f"    … {len(names) - limit} more (--json for all)"] if len(names) > limit else []
    return [f"    {name}" for name in names[:limit]] + more


def print_area(area: str, row: dict[str, Any]) -> None:
    cpu = f", {row['cpu_seconds']}s CPU" if "cpu_seconds" in row else ""
    print(f"\n{area}: {row['tests']} tests, {row['seconds']}s{cpu}")
    if "lines_reached" in row:
        print(
            f"  reaches {row['lines_reached']} lines, {row['lines_only_here']} no other area"
            f" reaches; {row['no_own_line']} tests reach no line of their own,"
            f" {row['no_line_reached']} reach none, {row['same_lines_as_another']} reach"
            f" exactly what another test reaches ({INEXACT})"
        )
    for kind, names in row["not_measured"].items():
        if names:
            print(f"  {len(names)} {kind}, not measured:")
            print("\n".join(listed(names)))
    for slow in row["slowest"]:
        print(f"  {slow['seconds']:7.2f}s  {slow['test']}")


def report_command(root: Path, areas: list[dict[str, Any]], args: argparse.Namespace) -> int:
    run = load_run(root, args.source)
    check_measured(areas, run)
    node = not_run_by_unittest(root)
    result = {
        "meta": run["meta"],
        "areas": figures(areas, run, args.over),
        "node_test_files_not_measured": node,
        "note": BLIND,
    }
    if args.json:
        print(json.dumps(result, indent=1))
        return 0
    print(f"commit {run['meta'].get('commit', 'unknown')}")
    if run["meta"].get("failed"):
        print(f"tests failed in: {', '.join(run['meta']['failed'])}")
    for kind in ("python_coverage", "frontend_coverage"):
        if kind in run["meta"]:
            print(f"{kind.replace('_', ' ')}: {run['meta'][kind]}")
    for area, row in result["areas"].items():
        print_area(area, row)
    if node:
        print(f"\nNot measured: {node} *.test.mjs files that `pnpm test` and `pnpm test:dev` run.")
    print(f"\n{BLIND}")
    return 0


def comparison(
    areas: list[dict[str, Any]], before: dict[str, Any], after: dict[str, Any], over: float
) -> dict[str, Any]:
    old, new = figures(areas, before, over), figures(areas, after, over)
    (old_ids, old_orphans), (new_ids, new_orphans) = by_area(areas, before), by_area(areas, after)
    # A module a trim removed may have left its area already; it is named, not dropped in silence.
    result: dict[str, Any] = {"areas": {}, "no_area": sorted({*old_orphans, *new_orphans})}
    for area in sorted(set(old) & set(new)):
        change = {
            key: [old[area][key], new[area][key]]
            for key in old[area]
            if key not in ("slowest", "not_measured") and key in new[area]
        }
        change["added"] = sorted(set(new_ids[area]) - set(old_ids[area]))
        change["removed"] = sorted(set(old_ids[area]) - set(new_ids[area]))
        result["areas"][area] = change
    result["not_in_both"] = sorted(set(old) ^ set(new))
    for kind in ("python_coverage", "frontend_coverage"):
        if kind in before["meta"] and kind in after["meta"]:
            result[kind] = [before["meta"][kind], after["meta"][kind]]
    if before["lines"] and after["lines"]:
        old_lines, new_lines = union(before["lines"].values()), union(after["lines"].values())
        result["lines_no_longer_reached"] = {
            name: unpack(gone)
            for name, bits in sorted(old_lines.items())
            if (gone := bits & ~new_lines.get(name, 0))
        }
    return result


def compare_command(root: Path, areas: list[dict[str, Any]], args: argparse.Namespace) -> int:
    before, after = load_run(root, args.before), load_run(root, args.after)
    result = comparison(areas, before, after, args.over)
    if args.json:
        print(json.dumps(result, indent=1))
        return 0
    for area, change in result["areas"].items():
        parts = [
            f"{key} {value[0]} -> {value[1]}"
            for key, value in change.items()
            if key not in ("added", "removed") and value[0] != value[1]
        ]
        moved = f"{len(change['added'])} added, {len(change['removed'])} removed"
        print(f"{area}: {'; '.join(parts) or 'no change'} ({moved})")
    if result["no_area"]:
        print(f"no single area, so left out: {', '.join(result['no_area'])}")
    if result["not_in_both"]:
        print(f"measured on one side only: {', '.join(result['not_in_both'])}")
    for kind in ("python_coverage", "frontend_coverage"):
        if kind in result:
            print(f"{kind.replace('_', ' ')}: {result[kind][0]} -> {result[kind][1]}")
    if "lines_no_longer_reached" in result:
        lost = result["lines_no_longer_reached"]
        print(f"lines no test reaches any more: {sum(map(len, lost.values()))}")
        for name, numbers in lost.items():
            print(f"  {name}: {', '.join(map(str, numbers[:20]))}{' …' * (len(numbers) > 20)}")
    return 0


def slow_command(root: Path, _areas: list[dict[str, Any]], args: argparse.Namespace) -> int:
    run = load_run(root, args.source, with_lines=False)
    python = {test for suite in PYTHON_SUITES for test, _ in run["tests"].get(suite, [])}
    # Vitest reports no CPU time, so a frontend test is held to its wall time.
    found = [
        {"test": test, "cpu_seconds": round(t["cpu"], 2), "seconds": round(t["s"], 2)}
        for test, t in run["times"].items()
        if (t["cpu"] if test in python else t["s"]) > args.over
    ]
    found.sort(key=lambda row: (-row["cpu_seconds"], -row["seconds"], row["test"]))
    if args.json:
        print(json.dumps(found, indent=1))
        return 0
    for row in found:
        print(f"{row['cpu_seconds']:7.2f}s CPU {row['seconds']:7.2f}s  {row['test']}")
    print(f"{len(found)} tests over {args.over}s (CPU for Python, wall time for the frontend)")
    return 0


# ---------------------------------------------------------------------------- reach

IMPORT = re.compile(r"""(?:\bfrom\s+|\bimport\s*\(?\s*)['"]([^'"]+)['"]""")


def import_graph(root: Path) -> dict[Path, set[Path]]:
    """Each frontend module, and the modules that import it."""
    sources = {
        path.resolve()
        for pattern in (f"frontend/**/*{suffix}" for suffix in IMPORTABLE)
        for path in root.glob(pattern)
        if "node_modules" not in path.parts
    }
    importers: dict[Path, set[Path]] = {}
    for path in sources:
        if path.suffix == ".json":
            continue
        for found_spec in IMPORT.findall(path.read_text(encoding="utf-8", errors="replace")):
            spec = found_spec.partition("?")[0]
            if spec.startswith("@/"):
                base = root / "frontend/src" / spec[2:]
            elif spec.startswith("."):
                base = path.parent / spec
            else:
                continue
            base = Path(os.path.normpath(base))
            for name in (base, *(base.parent / (base.name + e) for e in (".ts", ".tsx", ".mjs"))):
                found = name if name in sources else None
                if found is None and (name / "index.ts") in sources:
                    found = name / "index.ts"
                if found is not None:
                    importers.setdefault(found, set()).add(path)
                    break
    return importers


def frontend_importers(root: Path, target: str) -> dict[str, int]:
    """Test and story files that import `target`, with how many imports away each is."""
    importers = import_graph(root)
    start = (root / target).resolve()
    depth = {start: 0}
    queue = collections.deque([start])
    while queue:
        current = queue.popleft()
        for source in importers.get(current, ()):
            if source not in depth:
                depth[source] = depth[current] + 1
                queue.append(source)
    return {
        path.relative_to(root).as_posix(): steps
        for path, steps in depth.items()
        if path.name.endswith((".test.ts", ".test.tsx", ".test.mjs", ".stories.tsx"))
    }


def reach_source(run: dict[str, Any], name: str, first: int, last: int) -> list[dict[str, Any]]:
    found = []
    for test, reached in run["lines"].items():
        bits = reached.get(name, 0) >> first
        if last < sys.maxsize:
            bits &= (1 << max(0, last - first + 1)) - 1
        if here := bits.bit_count():
            found.append({"test": test, "lines": here, "elsewhere": count(reached) - here})
    # Most of the asked lines first; among equals, the most focused test.
    return sorted(found, key=lambda row: (-row["lines"], row["elsewhere"], row["test"]))


def load_lines(path: Path) -> set[int]:
    """The lines that run when the module loads: everything outside a function's body."""
    found: set[int] = set()
    pending: list[ast.AST] = [ast.parse(path.read_bytes())]
    while pending:
        node = pending.pop()
        functions = (ast.FunctionDef, ast.AsyncFunctionDef)
        if isinstance(node, functions):
            top = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            found.update(range(top, node.body[0].lineno))
            continue
        if isinstance(node, (ast.stmt, ast.excepthandler)):
            inside = [n for n in ast.walk(node) if isinstance(n, functions)]
            lines = set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
            for function in inside:
                lines -= set(range(function.body[0].lineno, (function.end_lineno or 0) + 1))
            found |= lines
        pending.extend(ast.iter_child_nodes(node))
    return found


def reach_test(run: dict[str, Any], wanted: str) -> tuple[str, list[dict[str, Any]]]:
    known = {*run["lines"], *run["outcomes"]}
    ids = [test for test in known if test == wanted or test.endswith(f".{wanted}")]
    if len(ids) != 1:
        message = f"{len(ids)} recorded tests match {wanted!r}: {', '.join(sorted(ids)[:5])}"
        raise FitnessError(message)
    outcome = run["outcomes"].get(ids[0], "passed")
    if outcome != "passed":
        message = f"{ids[0]} {outcome} in the measured run, so there are no lines to compare"
        raise FitnessError(message)
    mine = run["lines"].get(ids[0])
    if not mine:
        message = f"{ids[0]} reached no source line in the test process. {BLIND}"
        raise FitnessError(message)
    total = count(mine)
    found = []
    for test, reached in run["lines"].items():
        shared = count({name: bits & reached.get(name, 0) for name, bits in mine.items()})
        if shared and test != ids[0] and run["outcomes"].get(test, "passed") == "passed":
            found.append({"test": test, "shared": shared, "of": total, "its_lines": count(reached)})
    found.sort(key=lambda row: (-row["shared"], row["its_lines"], row["test"]))
    return ids[0], found


def repository_path(root: Path, name: str) -> str:
    """`name` as the repository knows it, or "" when it is a test id rather than a file."""
    path = root / name
    if path.is_file():
        try:
            return path.resolve().relative_to(root).as_posix()
        except ValueError:
            message = f"{name} is outside {root}"
            raise FitnessError(message) from None
    if ("/" in name and "::" not in name) or name.endswith(SOURCE_SUFFIXES):
        message = f"there is no file {name}"
        raise FitnessError(message)
    return ""


def reach_frontend(root: Path, name: str, result: dict[str, Any]) -> list[str]:
    if not name.endswith(IMPORTABLE):
        message = f"{name}: only imports of {', '.join(IMPORTABLE)} files can be answered"
        raise FitnessError(message)
    found = frontend_importers(root, name)
    result["how"] = "files that import it; Vitest and Storybook record no lines per test"
    result["tests"] = [
        {"test": path, "imports_away": steps}
        for path, steps in sorted(found.items(), key=lambda row: (row[1], row[0]))
    ]
    return [f"  {row['imports_away']} away  {row['test']}" for row in result["tests"]]


def recorded_run(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    run = load_run(root, args.source)
    if not run["lines"]:
        message = "no lines recorded; run `test_fitness.py measure --lines` first"
        raise FitnessError(message)
    return run


def reach_file(
    root: Path, run: dict[str, Any], name: str, asked: tuple[int, int], result: dict[str, Any]
) -> list[str]:
    if not name.endswith(".py"):
        message = f"{name}: lines are recorded for Python files only"
        raise FitnessError(message)
    now = file_hash(root / name)
    if any(source.get(name) != now for source in run["source"].values()):
        message = f"{name} has changed since its lines were recorded; run `measure --lines` again"
        raise FitnessError(message)
    first, last = asked
    loaded = len([line for line in load_lines(root / name) if first <= line <= last])
    found = reach_source(run, name, first, last)
    passed = [row for row in found if run["outcomes"].get(row["test"], "passed") == "passed"]
    result["how"] = f"tests that reach these lines. {BLIND}"
    result["tests"] = passed
    result["run_when_the_module_loads"] = loaded
    return [f"  {row['lines']:4d} lines  {row['test']}" for row in passed]


def reach_command(root: Path, _areas: list[dict[str, Any]], args: argparse.Namespace) -> int:
    match = re.fullmatch(r"(.+?)(?::(\d+)(?:-(\d+))?)?", args.target)
    assert match  # noqa: S101 - `.+?` matches any non-empty argument
    first, last = int(match[2] or 0), int(match[3] or match[2] or sys.maxsize)
    name = repository_path(root, match[1])
    result: dict[str, Any] = {"target": args.target}
    left_out: dict[str, list[str]] = {}
    if name.startswith("frontend/"):
        rows = reach_frontend(root, name, result)
    else:
        run = recorded_run(root, args)
        python = [test for suite in run["source"] for test, _ in run["tests"][suite]]
        left_out = result["not_measured"] = unmeasured(run, dict.fromkeys(python))
        if name:
            rows = reach_file(root, run, name, (first, last), result)
        else:
            chosen, result["tests"] = reach_test(run, args.target)
            result["target"] = chosen
            result["how"] = f"tests that reach the lines this one reaches ({INEXACT}). {BLIND}"
            rows = [f"  {r['shared']}/{r['of']}  {r['test']}" for r in result["tests"]]
    if args.json:
        print(json.dumps(result, indent=1))
        return 0
    loaded = result.get("run_when_the_module_loads", 0)
    if loaded and not rows and loaded >= last - first + 1:
        print(f"{result['target']}: run when the module loads, so no test is credited. {BLIND}")
    else:
        print(f"{result['target']}: {len(rows)} {result['how']}")
        if loaded:
            print(f"{loaded} of these lines run when the module loads, so no test has them.")
    print("\n".join(rows[: args.limit]))
    if len(rows) > args.limit:
        print(f"  … {len(rows) - args.limit} more (--limit, or --json for all)")
    for kind, names in left_out.items():
        if names:
            print(f"{len(names)} {kind}, so not measured and not listed above:")
            print("\n".join(listed(names)))
    return 0


# ---------------------------------------------------------------------------- baseline


def baseline_command(root: Path, areas: list[dict[str, Any]], args: argparse.Namespace) -> int:
    run = load_run(root, args.source)
    check_measured(areas, run)
    rows = figures(areas, run, args.over)
    wanted = [a for a in areas if a["area"] == args.area] if args.area else areas
    if not wanted or any(a["area"] not in rows for a in wanted):
        missing = [a["area"] for a in wanted if a["area"] not in rows] or [args.area]
        message = f"not measured: {', '.join(missing)}"
        raise FitnessError(message)
    for area in wanted:
        dropped = ("slowest", "not_measured")
        row = {k: v for k, v in rows[area["area"]].items() if k not in dropped}
        write_json(root / AREAS / f"{area['area']}.json", {**area, "baseline": row})
    if not args.area:
        write_json(root / AREAS / TOTALS, {**run["meta"], "cpu_limit_seconds": args.over})
    print(f"baseline written for {len(wanted)} areas")
    return 0


# ---------------------------------------------------------------------------- shard costs


def shard_costs_command(root: Path, _areas: list[dict[str, Any]], args: argparse.Namespace) -> int:
    """Write what each measured module adds to a shard, which `run_tests.py --shard` balances by."""
    run = load_run(root, args.source, with_lines=False)
    import run_tests  # noqa: PLC0415 - only this question needs the runner

    try:
        run_tests.load_costs(root / SHARD_COSTS)
        costs = read_json(root / SHARD_COSTS, {})
    except SystemExit:  # the runner refuses this file, so it is written anew
        costs = {}
    for suite in PYTHON_SUITES:
        if suite not in run["tests"]:
            continue
        alone = list_alone(root, suite)
        found: collections.Counter[str] = collections.Counter()
        # One row per test: a test another module imports is listed again, and its recorded
        # time already sums every run of it.
        for test, module in dict(run["tests"][suite]).items():
            seconds = run["times"].get(test, {}).get("s", 0.0)
            found[module] += seconds if test in alone else seconds / RUNNER_CORES
        costs[suite] = {module: round(cost, 1) for module, cost in found.items()}
    write_json(root / SHARD_COSTS, costs)
    print(f"shard costs written to {SHARD_COSTS}")
    return 0


# ---------------------------------------------------------------------------- command line


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    top.add_argument("--root", type=Path, default=ROOT, help="the tree to measure")
    commands = top.add_subparsers(dest="command", required=True)

    one = commands.add_parser("measure", help="run the suites and record them")
    one.add_argument("--suite", action="append", choices=SUITES, help="default: all four")
    one.add_argument("--lines", action="store_true", help="record each Python test's lines")
    one.add_argument("--coverage", action="store_true")
    one.add_argument("--shard", metavar="K/N", help="run one share of each Python suite")
    one.add_argument("-j", "--jobs", type=int)
    one.add_argument("--out", default=".test-fitness")

    for name, help_text in (
        ("report", "figures by area"),
        ("compare", "what changed between two measured folders"),
        ("reach", "existing tests that reach the same lines"),
        ("slow", "tests over a time limit"),
        ("baseline", "commit the measured figures to the area files"),
        ("shard-costs", "write what each module adds to a shard of the suite"),
    ):
        one = commands.add_parser(name, help=help_text)
        if name == "compare":
            one.add_argument("before")
            one.add_argument("after")
        else:
            one.add_argument("--from", dest="source", default=".test-fitness")
        if name == "reach":
            one.add_argument("target", help="a source file, FILE:LINE, FILE:A-B, or a test id")
            one.add_argument("--limit", type=int, default=25)
        if name == "baseline":
            one.add_argument("--area")
        elif name != "shard-costs":
            one.add_argument("--json", action="store_true")
        one.add_argument("--over", type=float, default=2.0, help="the slow limit, in seconds")
    return top


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_inventory"]:
        print(json.dumps(inventory(argv[1], argv[2])))
        return 0
    if argv[:1] == ["_alone"]:
        sys.path.insert(0, str(Path(argv[2]).resolve()))
        print(json.dumps(run_alone(argv[1], argv[2])))
        return 0
    args = parser().parse_args(argv)
    root = args.root.resolve()
    try:
        areas = load_areas(root)
        check_membership(root, areas)
        if args.command == "measure":
            return measure(root, args)
        command = {
            "report": report_command,
            "compare": compare_command,
            "reach": reach_command,
            "slow": slow_command,
            "baseline": baseline_command,
            "shard-costs": shard_costs_command,
        }[args.command]
        return command(root, areas, args)
    except FitnessError as error:
        print(f"test_fitness: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
