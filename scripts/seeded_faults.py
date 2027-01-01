#!/usr/bin/env python3
"""Plant known mistakes one at a time and say whether the tests catch each one.

    python3 scripts/seeded_faults.py [--area NAME ...] [--id ID ...] [--workers N] [--timeout S]

The list is `scripts/faults/<area>.json`. Each entry names a file, the exact text to replace (it
must occur once), the replacement, what a reader would lose, and the tests expected to fail:
unittest names for Python, test or story files for the frontend. A sample, not mutation testing.

Nothing here writes to the checkout. Each worker gets its own copy of the tree, runs the named
tests with a harmless edit to the fault's file, then plants the fault, runs them again and puts the
file back. A test that fails on the harmless edit pins the file's source, so its failure would say
nothing about the fault. A test stopped by a time limit, its own or the run's, is a `timeout` and
not a catch. Each catch prints the failing test and its error.
Exits 1 unless every fault is caught or carries a `note` saying why not.

Do not add a fault that can loop or grow without bound: the timeout stops the run, not the memory.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import io
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FAULTS = "scripts/faults"
STORY_CONFIG = "frontend/.storybook/vitest.config.mts"
# Caches Vite writes under node_modules: a copy that shared them would write into the checkout.
UNSHARED = (".vite", ".vite-temp", ".cache", ".vitest")
TIMEOUT_SECONDS = 120.0
# A new name in Python changes the syntax tree, which source fingerprints read; a blank line
# elsewhere changes the bytes. Neither changes what the file does.
HARMLESS = {".py": b"\n_unused_by_the_fault_run = None\n"}
MAX_WORKERS = 4
# How a failure reads when a clock ended the test: a loaded machine does that to correct code.
TIME_LIMIT = re.compile(r"(TimeoutExpired|TimeoutError|Error: (Test|Hook) timed out)\b")

Outcome = dict[str, Any]  # {"status": ..., "detail": ...}


class FaultError(Exception):
    """A refusal, printed as one line per problem."""


def load_faults(root: Path, areas: list[str], ids: list[str]) -> list[dict[str, Any]]:
    """The chosen entries, refusing a list that no longer matches the source."""
    faults, problems, seen = [], [], set()
    found = sorted((root / FAULTS).glob("*.json"))
    unknown = set(areas) - {path.stem for path in found}
    if unknown:
        message = f"no fault list for: {', '.join(sorted(unknown))}"
        raise FaultError(message)
    for path in found:
        for entry in json.loads(path.read_text(encoding="utf-8")):
            name = entry["id"]
            if name in seen:
                problems.append(f"{name}: the id is used twice")
            seen.add(name)
            if (areas and path.stem not in areas) or (ids and name not in ids):
                continue
            source = root / entry["file"]
            count = (
                source.read_text(encoding="utf-8").count(entry["find"]) if source.is_file() else 0
            )
            if count != 1:
                problems.append(
                    f"{name}: the text to replace occurs {count} times in {entry['file']}, not once"
                )
            if entry["find"] == entry["replace"] or not entry["tests"]:
                problems.append(f"{name}: it changes nothing or names no test")
            faults.append({**entry, "area": path.stem})
    problems += [f"{name}: no such fault" for name in ids if name not in seen]
    if problems:
        raise FaultError("\n".join(problems))
    if not faults:
        message = f"no faults under {root / FAULTS}"
        raise FaultError(message)
    return faults


def copy_tree(root: Path, into: Path) -> None:
    """The working tree as Git sees it, uncommitted and untracked files included."""
    argv = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    listed = subprocess.run(argv, cwd=root, capture_output=True, check=True)  # noqa: S603
    for name in filter(None, listed.stdout.decode().split("\0")):
        source, target = root / name, into / name
        if not source.is_symlink() and not source.is_file():
            continue  # deleted but not committed, or a linked worktree listed as a folder
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)
    modules = root / "node_modules"
    if modules.is_dir():
        (into / "node_modules").mkdir()
        for entry in modules.iterdir():
            if entry.name not in UNSHARED:
                (into / "node_modules" / entry.name).symlink_to(entry.resolve())
    # Some tests ask Git for the tracked files of the tree they are in.
    for command in (["git", "init", "-q"], ["git", "add", "-A"]):
        subprocess.run(command, cwd=into, check=True, capture_output=True)  # noqa: S603


def run_bounded(argv: list[str], cwd: Path, timeout: float) -> tuple[int, str] | None:
    """Exit status and output, or None once the time is up and the whole group is killed."""
    env = {
        **os.environ,
        # A file replaced and restored within a second can keep its size and time stamp.
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": "",
        "STORYBOOK_DISABLE_TELEMETRY": "1",
    }
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out:
        process = subprocess.Popen(  # noqa: S603 - our own commands
            argv, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            return None
        finally:
            # A test may leave a child behind; it must not outlive its fault.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        out.seek(0)
        return code, out.read()


def verdict(failed: list[tuple[str, str]]) -> Outcome:
    """What failed tests say about a fault, given each one's name and the first line of why."""
    real = [row for row in failed if not TIME_LIMIT.match(row[1])]
    shown = "; ".join(f"{name}: {why[:160]}" for name, why in (real or failed)[:3])
    return {"status": "failed" if real else "timeout", "detail": shown}


def run_python(copy: Path, names: list[str], timeout: float) -> Outcome:
    # A file, not standard output: a test may close or replace that.
    found = copy / ".fault-result.json"
    found.unlink(missing_ok=True)
    argv = [sys.executable, str(copy / "scripts/seeded_faults.py"), "_run", str(found), *names]
    if not (copy / "scripts/seeded_faults.py").is_file():  # a fixture tree
        argv[1] = str(HERE / "seeded_faults.py")
    done = run_bounded(argv, copy, timeout)
    if done is None:
        return {"status": "timeout", "detail": f"over {timeout:g}s"}
    try:
        result = json.loads(found.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "broken", "detail": done[1].strip()[-400:]}
    if result["failed"]:
        return verdict(result["failed"])
    if not result["run"]:
        return {"status": "missing", "detail": ", ".join(result["missing"]) or "no test ran"}
    return {"status": "passed", "detail": f"{result['run']} tests passed"}


class Reasons(unittest.TestResult):
    """Keeps each failure as its error's type and message, without the traceback."""

    def _exc_info_to_string(self, err: Any, _test: unittest.TestCase) -> str:
        return f"{err[0].__name__}: {' '.join(str(err[1]).split())}"


def run_here(names: list[str]) -> dict[str, Any]:
    """Run unittest names in this process. A name that does not load is missing, not a failure."""
    # The two places the suites import from: the tree, and the top folder of the scripts tests.
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "scripts/tests")]
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromNames(names)
    if loader.errors:
        return {
            "run": 0,
            "failed": [],
            "missing": [str(e).strip().splitlines()[-1] for e in loader.errors],
        }
    result = Reasons()
    result.buffer = True
    suite.run(result)
    failed = [(str(test), why) for test, why in result.failures + result.errors]
    failed += [(str(test), "passed unexpectedly") for test in result.unexpectedSuccesses]
    return {"run": result.testsRun, "failed": failed, "missing": []}


def judge_vitest(report: dict[str, Any] | None, output: str) -> Outcome:
    if report is None:
        return {"status": "broken", "detail": output.strip()[-400:]}
    failed = [
        (case["fullName"], next(iter(case.get("failureMessages") or [""])).split("\n")[0])
        for file in report["testResults"]
        for case in file["assertionResults"]
        if case["status"] == "failed"
    ]
    if failed:
        return verdict(failed)
    unloaded = [f["message"] for f in report["testResults"] if f["status"] == "failed"]
    if unloaded:
        # A file that will not load says the planted text is not code, not that a test noticed.
        return {"status": "broken", "detail": unloaded[0].strip()[:400]}
    if not report["numPassedTests"]:
        return {"status": "missing", "detail": "no test ran"}
    return {"status": "passed", "detail": f"{report['numPassedTests']} tests passed"}


def run_frontend(copy: Path, files: list[str], timeout: float) -> Outcome:
    gone = [name for name in files if not (copy / name).is_file()]
    if gone:
        return {"status": "missing", "detail": ", ".join(gone)}
    report = copy / ".fault-report.json"
    report.unlink(missing_ok=True)
    argv = ["node", "node_modules/vitest/vitest.mjs", "run", "--reporter=json"]
    if any(name.endswith(".stories.tsx") for name in files):
        argv += ["--config", STORY_CONFIG, "--project", "storybook", "--maxWorkers=1"]
    done = run_bounded([*argv, f"--outputFile={report}", *files], copy, timeout)
    if done is None:
        return {"status": "timeout", "detail": f"over {timeout:g}s"}
    found = json.loads(report.read_text(encoding="utf-8")) if report.exists() else None
    return judge_vitest(found, done[1])


def run_tests(copy: Path, tests: list[str], timeout: float) -> Outcome:
    frontend = any(name.startswith("frontend/") for name in tests)
    return (run_frontend if frontend else run_python)(copy, tests, timeout)


def control(copy: Path, file: str, tests: list[str], timeout: float) -> Outcome:
    """The same tests with an edit that does nothing, which must pass for a failure to count."""
    target = copy / file
    original = target.read_bytes()
    try:
        target.write_bytes(original + HARMLESS.get(target.suffix, b"\n"))
        return run_tests(copy, tests, timeout)
    finally:
        target.write_bytes(original)


def plant(copy: Path, fault: dict[str, Any], timeout: float) -> Outcome:
    target = copy / fault["file"]
    original = target.read_bytes()
    mutated = original.decode().replace(fault["find"], fault["replace"])
    if target.suffix == ".py":
        try:
            compile(mutated, fault["file"], "exec")
        except SyntaxError as error:
            return {"status": "broken", "detail": f"the planted text does not compile: {error.msg}"}
    try:
        target.write_bytes(mutated.encode())
        outcome = run_tests(copy, fault["tests"], timeout)
    finally:
        target.write_bytes(original)
    # A fault is caught when a test fails with it planted.
    words = {"failed": "caught", "passed": "missed"}
    status = words.get(outcome["status"], outcome["status"])
    if status == "missed" and fault.get("note"):
        status, outcome["detail"] = "noted", fault["note"]
    return {"status": status, "detail": outcome["detail"]}


def run_area(
    faults: list[dict[str, Any]], copies: queue.Queue[Path], workers: int, timeout: float
) -> list[tuple[dict[str, Any], Outcome, float]]:
    def borrow(job: Any) -> Any:
        copy = copies.get()
        try:
            return job(copy)
        finally:
            copies.put(copy)

    def timed(fault: dict[str, Any]) -> tuple[dict[str, Any], Outcome, float]:
        started = time.perf_counter()
        before = clean[fault["file"], tuple(fault["tests"])]
        if before["status"] == "passed":
            outcome = borrow(lambda copy: plant(copy, fault, timeout))
        elif before["status"] == "failed":
            outcome = {
                "status": "unclean",
                "detail": f"fails on a harmless edit, without the fault: {before['detail']}",
            }
        else:
            outcome = before
        return fault, outcome, time.perf_counter() - started

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        # Every set of tests passes on a harmless edit first, or a failure says nothing.
        wanted = sorted({(fault["file"], tuple(fault["tests"])) for fault in faults})
        ran = pool.map(
            lambda key: borrow(lambda copy: control(copy, key[0], list(key[1]), timeout)), wanted
        )
        clean = dict(zip(wanted, ran, strict=True))
        return list(pool.map(timed, faults))


def run(root: Path, args: argparse.Namespace) -> int:
    faults = load_faults(root, args.area or [], args.id or [])
    if args.list:
        for fault in faults:
            print(f"{fault['id']}  {fault['file']}  {fault['loses']}")
        return 0
    workers = max(1, min(args.workers, MAX_WORKERS))
    failures = 0
    with tempfile.TemporaryDirectory(prefix="faults-") as scratch:
        copies: queue.Queue[Path] = queue.Queue()
        for number in range(workers):
            copy = Path(scratch).resolve() / str(number)
            copy.mkdir()
            copy_tree(root, copy)
            copies.put(copy)
        for area in sorted({fault["area"] for fault in faults}):
            started = time.perf_counter()
            results = run_area(
                [f for f in faults if f["area"] == area], copies, workers, args.timeout
            )
            good = sum(outcome["status"] in {"caught", "noted"} for _, outcome, _ in results)
            failures += len(results) - good
            print(
                f"\n{area}: {good} of {len(results)} caught or noted in "
                f"{time.perf_counter() - started:.1f}s ({workers} workers)"
            )
            for fault, outcome, seconds in results:
                print(f"  {outcome['status']:7} {fault['id']} ({seconds:.1f}s): {fault['loses']}")
                print(f"          {outcome['detail']}")
            sys.stdout.flush()
    print(f"\n{len(faults)} faults, {failures} not caught")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_run"]:
        with contextlib.redirect_stdout(io.StringIO()):
            result = run_here(argv[2:])
        Path(argv[1]).write_text(json.dumps(result), encoding="utf-8")
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--area", action="append")
    parser.add_argument("--id", action="append")
    parser.add_argument("--list", action="store_true", help="print the faults and run nothing")
    parser.add_argument("--workers", type=int, default=min(MAX_WORKERS, (os.cpu_count() or 2) // 2))
    parser.add_argument("--timeout", type=float, default=TIMEOUT_SECONDS, help="per fault, seconds")
    args = parser.parse_args(argv)
    try:
        return run(args.root.resolve(), args)
    except FaultError as error:
        print(f"seeded_faults: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
