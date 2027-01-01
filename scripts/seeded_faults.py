#!/usr/bin/env python3
"""Plant known mistakes one at a time and say whether the tests catch each one.

    python3 scripts/seeded_faults.py [--area NAME ...] [--id ID ...] [--workers N] [--timeout S]
                                     [--shard K/N] [--json FILE]

The list is `scripts/faults/<area>.json`. Each entry names a file, the exact text to replace (it
must occur once), the replacement, what a reader would lose, and the tests expected to fail:
unittest names for Python, test or story files for the frontend. A sample, not mutation testing.

Nothing here writes to the checkout or to your Compass store. Each worker gets its own copy of the
tree and puts it back to how it started before every run. It runs the named tests with a harmless
edit beside the fault, then with the fault planted. A failure is run once more each way, and is a
`caught` only if it fails twice with the fault and passes twice without it. Anything else is not:
`unclean` (fails without the fault, or only sometimes), `timeout` (a clock ended it), `broken`
(the planted text only stopped the code from loading, or no test body ran) or `missing` (no test
ran). Each catch prints the failing test and its error.
Exits 1 unless every fault is caught or carries a `note` saying why not, and 2 when it could not
run.

Do not add a fault that can loop or grow without bound: the timeout stops the run, not the memory.
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import contextlib
import io
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FAULTS = "scripts/faults"
STORY_CONFIG = "frontend/.storybook/vitest.config.mts"
TIMEOUT_SECONDS = 120.0
# A new name in Python changes the syntax tree, which source fingerprints read; a blank line in
# other files changes the bytes. Neither changes what the file does.
HARMLESS = "_unused_by_the_fault_run = None\n"
MAX_WORKERS = 4
# How a failure reads when a clock ended the test: a loaded machine does that to correct code.
TIME_LIMIT = re.compile(
    r"(?m)^\s*(Caused by: )?[\w.]*(TimeoutError|Error: (Test|Hook) timed out)\b"
)
# The same in Vitest's words for a name, import or syntax error.
NOT_CODE = re.compile(r"(?m)^\s*(Caused by: )?(ReferenceError|SyntaxError)\b")
# A child process's traceback reaches the run's output and not the test's exception.
LOAD_ERRORS = re.compile(
    r"(?m)^(NameError|UnboundLocalError|ImportError|ModuleNotFoundError|SyntaxError): .*$"
)

Outcome = dict[str, Any]  # {"status": ..., "detail": ...}


class FaultError(Exception):
    """A refusal, printed as one line per problem."""


def wrong_with(root: Path, entry: dict[str, Any]) -> list[str]:
    source = root / entry["file"]
    count = source.read_text(encoding="utf-8").count(entry["find"]) if source.is_file() else 0
    found = []
    if count != 1:
        found.append(f"the text to replace occurs {count} times in {entry['file']}, not once")
    if source.resolve() != source:
        found.append(f"{entry['file']} is reached through a symbolic link")
    if entry["find"] == entry["replace"] or not entry["tests"]:
        found.append("it changes nothing or names no test")
    return found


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
            problems += [f"{name}: {why}" for why in wrong_with(root, entry)]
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
    # Some tests ask Git for the tracked files of the tree they are in.
    git(into, "init", "-q")
    git(into, "add", "-A", "-f")
    (into / ".git" / "pristine").write_text(git(into, "write-tree"), encoding="utf-8")
    copy_modules(root / "node_modules", into / "node_modules")


def copy_modules(modules: Path, into: Path) -> None:
    """The installed packages as the copy's own, so no run writes into the checkout's.

    A link to the checkout's packages would also put them outside the tree Vite serves from. The
    copy shares disk blocks where the file system can, which takes seconds.
    """
    if not modules.is_dir():
        return
    into.mkdir()
    share = "-c" if sys.platform == "darwin" else "--reflink=auto"
    # Tools keep their caches in dot folders; only `.pnpm` holds packages.
    kept = [
        str(entry)
        for entry in modules.iterdir()
        if entry.name == ".pnpm" or not (entry.name.startswith(".") and entry.is_dir())
    ]
    if kept:
        # `cp -R` copies pnpm's relative links as links, which then stay inside the copy.
        subprocess.run(["cp", "-R", share, *kept, str(into)], check=True, capture_output=True)  # noqa: S603, S607
    (into.parent / ".git" / "modules").write_text("\n".join(os.listdir(into)), encoding="utf-8")


def git(cwd: Path, *argv: str) -> str:
    done = subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True, text=True)  # noqa: S603, S607
    return done.stdout.strip()


def restore(copy: Path) -> None:
    """Put a copy back to how it started, whatever the last run changed or generated."""
    pristine = (copy / ".git" / "pristine").read_text(encoding="utf-8")
    git(copy, "restore", f"--source={pristine}", "--staged", "--worktree", ".")
    git(copy, "clean", "-qffdx", "-e", "node_modules")
    modules = copy / "node_modules"
    if modules.is_dir():
        kept = (copy / ".git" / "modules").read_text(encoding="utf-8").split("\n")
        for entry in modules.iterdir():
            if entry.name not in kept:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()


def run_bounded(argv: list[str], cwd: Path, timeout: float) -> tuple[int, str] | None:
    """Exit status and output, or None once the time is up and the whole group is killed."""
    home = tempfile.TemporaryDirectory(prefix="faults-home-")
    env = {
        **os.environ,
        # As `run_tests.py` does, so no test reaches the reader's own store.
        "COMPASS_HOME": home.name,
        # A file replaced and restored within a second can keep its size and time stamp.
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": "",
        "STORYBOOK_DISABLE_TELEMETRY": "1",
    }
    with home, tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out:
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


def verdict(failed: list[tuple[str, str, str]]) -> Outcome:
    """What failed tests say about a fault, given each one's name, kind and first line of why."""
    for kind in ("failed", "timeout", "broken"):
        if rows := [row for row in failed if row[1] == kind]:
            break
    shown = "; ".join(f"{name}: {why[:160]}" for name, _, why in rows[:3])
    return {"status": kind, "detail": shown}


def run_python(copy: Path, names: list[str], timeout: float) -> Outcome:
    script = copy / "scripts/seeded_faults.py"
    if not script.is_file():  # a fixture tree
        script = HERE / "seeded_faults.py"
    # A file, not standard output: a test may close or replace that. Outside the copy, so that
    # no test finds it there.
    with tempfile.TemporaryDirectory(prefix="faults-result-") as folder:
        found = Path(folder) / "result.json"
        argv = [sys.executable, str(script), "_run", str(found), *names]
        done = run_bounded(argv, copy, timeout)
        if done is None:
            return {"status": "timeout", "detail": f"over {timeout:g}s"}
        try:
            result = json.loads(found.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"status": "broken", "detail": done[1].strip()[-400:]}
    if result["failed"]:
        outcome = verdict(result["failed"])
    elif not result["passed"]:
        why = ", ".join(result["missing"]) or f"no test ran ({result['skipped']} skipped)"
        outcome = {"status": "missing", "detail": why, "unloaded": bool(result["missing"])}
    else:
        outcome = {"status": "passed", "detail": f"{result['passed']} tests passed"}
    outcome["load_errors"] = sorted({match[0] for match in LOAD_ERRORS.finditer(done[1])})
    return outcome


def chain(error: BaseException) -> list[BaseException]:
    """An error with its causes and whatever errors it wraps."""
    found: list[BaseException] = []
    pending: list[object] = [error]
    while pending:
        item = pending.pop()
        if not isinstance(item, BaseException) or item in found:
            continue
        found.append(item)
        pending += [item.__cause__, getattr(item, "reason", None), *item.args]
        if not item.__suppress_context__:
            pending.append(item.__context__)
    return found


def body_failed(traceback: Any, test: unittest.TestCase) -> bool:
    """Whether the error passed through the test method, not only its setup or a fixture."""
    method = getattr(type(test), getattr(test, "_testMethodName", ""), None)
    code = getattr(method, "__code__", None)
    while traceback is not None:
        if traceback.tb_frame.f_code is code:
            return True
        traceback = traceback.tb_next
    return False


class Reasons(unittest.TestResult):
    """Keeps each failure as its kind, type and message, without the traceback."""

    passed = 0
    in_subtest = False

    def addSubTest(  # noqa: N802
        self, test: unittest.TestCase, subtest: unittest.TestCase, err: Any
    ) -> None:
        # Only a test body opens a subtest, and a helper's `subTest` leaves the method out of
        # the traceback.
        self.in_subtest = True
        try:
            super().addSubTest(test, subtest, err)
        finally:
            self.in_subtest = False

    def addSuccess(self, test: unittest.TestCase) -> None:  # noqa: N802
        self.passed += 1
        super().addSuccess(test)

    def addExpectedFailure(self, test: unittest.TestCase, err: Any) -> None:  # noqa: N802
        self.passed += 1
        super().addExpectedFailure(test, err)

    def _exc_info_to_string(self, err: Any, test: unittest.TestCase) -> str:
        errors = chain(err[1])
        if any(isinstance(e, (NameError, ImportError, SyntaxError)) for e in errors):
            kind = "broken"
        elif any(isinstance(e, (TimeoutError, subprocess.TimeoutExpired)) for e in errors):
            kind = "timeout"
        else:
            kind = "failed" if self.in_subtest or body_failed(err[2], test) else "broken"
        return f"{kind}|{err[0].__name__}: {' '.join(str(err[1]).split())}"


def run_here(names: list[str]) -> dict[str, Any]:
    """Run unittest names in this process. A name that does not load is missing, not a failure."""
    # The two places the suites import from: the tree, and the top folder of the scripts tests.
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "scripts/tests")]
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromNames(names)
    result = Reasons()
    missing = [str(e).strip().splitlines()[-1] for e in loader.errors]
    if not missing:
        result.buffer = True
        suite.run(result)
    rows = result.failures + result.errors
    failed = [(str(test), *why.split("|", 1)) for test, why in rows]
    failed += [(str(test), "failed", "passed unexpectedly") for test in result.unexpectedSuccesses]
    return {
        "passed": result.passed,
        "skipped": len(result.skipped),
        "failed": failed,
        "missing": missing,
    }


def judge_vitest(
    report: dict[str, Any] | None, output: str, code: int, files: list[str]
) -> Outcome:
    if report is None:
        return {"status": "broken", "detail": output.strip()[-400:]}
    # A file that will not load, or a hook that fails, says nothing about what a test noticed.
    # Beside a failed test it is a follow-on, such as a recorded answer the failure left unread.
    unloaded = [
        f.get("message", "")
        for f in report["testResults"]
        if f.get("message", "") and not any(c["status"] == "failed" for c in f["assertionResults"])
    ]
    absent = [
        name
        for name in files
        if not any(str(f["name"]).endswith(name) for f in report["testResults"])
    ]
    if unloaded or absent or "Unhandled Error" in output:
        shown = unloaded or [f"not in the report: {', '.join(absent)}" if absent else output]
        return {"status": "broken", "detail": shown[0].strip()[:400]}
    failed = []
    for file in report["testResults"]:
        for case in file["assertionResults"]:
            if case["status"] != "failed":
                continue
            why = "\n".join(case.get("failureMessages") or [""])
            kind = "broken" if NOT_CODE.search(why) else "failed"
            kind = "timeout" if TIME_LIMIT.search(why) else kind
            failed.append((case["fullName"], kind, why.split("\n")[0]))
    if failed:
        return verdict(failed)
    if code:
        return {"status": "broken", "detail": f"exit {code}: {output.strip()[-400:]}"}
    if not report["numPassedTests"]:
        return {"status": "missing", "detail": "no test ran"}
    return {"status": "passed", "detail": f"{report['numPassedTests']} tests passed"}


def own_port(copy: Path) -> str:
    """A story config beside the real one with a port of its own.

    Vitest starts every browser run on one strict default port, and reads another only from the
    project's own config, so workers would refuse each other.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = Path(STORY_CONFIG).with_name("faults.config.mts")
    (copy / config).write_text(
        f"import base from './{Path(STORY_CONFIG).name}';\n"
        f"base.test.projects[0].test.api.port = {port};\n"
        "export default base;\n",
        encoding="utf-8",
    )
    return str(config)


def run_frontend(copy: Path, files: list[str], timeout: float) -> Outcome:
    gone = [name for name in files if not (copy / name).is_file()]
    if gone:
        return {"status": "missing", "detail": ", ".join(gone)}
    argv = ["node", "node_modules/vitest/vitest.mjs", "run", "--reporter=json"]
    stories = any(name.endswith(".stories.tsx") for name in files)
    if stories:
        argv += ["--config", own_port(copy), "--project", "storybook", "--maxWorkers=1"]
    with tempfile.TemporaryDirectory(prefix="faults-result-") as folder:
        report = Path(folder) / "report.json"
        done = run_bounded([*argv, f"--outputFile={report}", *files], copy, timeout)
        if done is None:
            return {"status": "timeout", "detail": f"over {timeout:g}s"}
        found = json.loads(report.read_text(encoding="utf-8")) if report.exists() else None
    return judge_vitest(found, done[1], done[0], files)


def run_tests(copy: Path, tests: list[str], timeout: float) -> Outcome:
    frontend = any(name.startswith("frontend/") for name in tests)
    return (run_frontend if frontend else run_python)(copy, tests, timeout)


def beside(source: str, find: str, python: bool) -> str:
    """`source` with an edit that does nothing, in the block that holds the start of `find`."""
    first = source.index(find) + len(find) - len(find.lstrip())
    line = source.count("\n", 0, first)
    lines = source.splitlines(keepends=True)
    if not python:
        return "".join([*lines[:line], "\n", *lines[line:]])
    around = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.stmt) and node.lineno <= line + 1 <= (node.end_lineno or 0)
    ]
    for node in sorted(around, key=lambda node: (node.end_lineno or 0) - node.lineno):
        at = node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Inside it, after a docstring, which must stay the first statement.
            at = node.body[1] if ast.get_docstring(node) and node.body[1:] else node.body[0]
        row = at.lineno - 1
        edited = "".join([*lines[:row], " " * at.col_offset + HARMLESS, *lines[row:]])
        with contextlib.suppress(SyntaxError):
            compile(edited, "harmless", "exec")
            return edited
    return f"{source}\n{HARMLESS}"


def attempt(copy: Path, fault: dict[str, Any], timeout: float, *, planted: bool) -> Outcome:
    """The fault's tests from a pristine copy, with the fault or with the harmless edit."""
    restore(copy)
    target = copy / fault["file"]
    # The copy, not the checkout: Git leaves an ignored file out, and the checkout may have moved.
    source = target.read_bytes().decode() if target.is_file() else ""
    if source.count(fault["find"]) != 1:
        why = f"the text to replace is not once in the copy of {fault['file']}"
        return {"status": "broken", "detail": why}
    python = target.suffix == ".py"
    if planted:
        edited = source.replace(fault["find"], fault["replace"])
        if edited == source:
            return {"status": "broken", "detail": "planting it changed nothing"}
        if python:
            try:
                compile(edited, fault["file"], "exec")
            except SyntaxError as error:
                why = f"the planted text does not compile: {error.msg}"
                return {"status": "broken", "detail": why}
    else:
        edited = beside(source, fault["find"], python)
    target.write_bytes(edited.encode())
    return run_tests(copy, fault["tests"], timeout)


def judge(copy: Path, fault: dict[str, Any], before: Outcome, timeout: float) -> Outcome:
    """A fault is caught when its tests fail with it twice and pass without it twice."""
    if before["status"] != "passed":
        if before["status"] != "failed":
            return before
        why = f"fails on a harmless edit, without the fault: {before['detail']}"
        return {"status": "unclean", "detail": why}
    first = attempt(copy, fault, timeout, planted=True)
    new = sorted(set(first.get("load_errors", ())) - set(before.get("load_errors", ())))
    # The control loaded these names, so a name that no longer loads is the planted text.
    if new or first.get("unloaded"):
        first = {"status": "broken", "detail": (new[0] if new else first["detail"])[:400]}
    elif first["status"] == "passed":
        note = fault.get("note")
        first = {"status": "noted" if note else "missed", "detail": note or first["detail"]}
    elif first["status"] == "failed":
        return confirm(copy, fault, first, timeout)
    return first


def confirm(copy: Path, fault: dict[str, Any], first: Outcome, timeout: float) -> Outcome:
    """Both ways once more: a test that fails only sometimes says nothing."""
    again = attempt(copy, fault, timeout, planted=True)
    if again["status"] != "failed":
        why = f"failed once with the fault and then was {again['status']}: {first['detail']}"
        return {"status": "unclean", "detail": why}
    clean = attempt(copy, fault, timeout, planted=False)
    if clean["status"] != "passed":
        why = f"without the fault, passed once and then was {clean['status']}: {clean['detail']}"
        return {"status": "unclean", "detail": why}
    return {"status": "caught", "detail": first["detail"]}


def run_area(
    faults: list[dict[str, Any]], copies: queue.Queue[Path], workers: int, timeout: float
) -> list[tuple[dict[str, Any], Outcome, float]]:
    def borrow(job: Any) -> Any:
        copy = copies.get()
        try:
            return job(copy)
        finally:
            copies.put(copy)

    def key(fault: dict[str, Any]) -> tuple[str, str, tuple[str, ...]]:
        return fault["file"], fault["find"], tuple(fault["tests"])

    def timed(fault: dict[str, Any]) -> tuple[dict[str, Any], Outcome, float]:
        started = time.perf_counter()
        outcome = borrow(lambda copy: judge(copy, fault, clean[key(fault)], timeout))
        return fault, outcome, time.perf_counter() - started

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        # Every set of tests passes on a harmless edit first, or a failure says nothing.
        wanted = {key(fault): fault for fault in faults}
        ran = pool.map(
            lambda fault: borrow(lambda copy: attempt(copy, fault, timeout, planted=False)),
            wanted.values(),
        )
        clean = dict(zip(wanted, ran, strict=True))
        return list(pool.map(timed, faults))


def run(root: Path, args: argparse.Namespace) -> int:
    faults = load_faults(root, args.area or [], args.id or [])
    if args.shard:
        part, parts = args.shard
        faults = faults[part - 1 :: parts]
    if args.list:
        for fault in faults:
            print(f"{fault['id']}  {fault['file']}  {fault['loses']}")
        return 0
    workers = max(1, min(args.workers, MAX_WORKERS))
    failures = 0
    record: list[dict[str, str]] = []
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
                record.append({"id": fault["id"], "status": outcome["status"]})
            # After each area, so a run that is cut short keeps what it finished. No detail:
            # it holds what the tests printed.
            if args.json:
                args.json.parent.mkdir(parents=True, exist_ok=True)
                args.json.write_text(json.dumps(record), encoding="utf-8")
            sys.stdout.flush()
    print(f"\n{len(faults)} faults, {failures} not caught")
    return 1 if failures else 0


def shard(text: str) -> tuple[int, int]:
    part, parts = (int(n) for n in text.split("/"))
    if not 1 <= part <= parts:
        raise ValueError(text)
    return part, parts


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
    parser.add_argument("--shard", type=shard, metavar="K/N", help="every Nth fault from the Kth")
    parser.add_argument("--json", type=Path, help="write each fault's id and status to this file")
    args = parser.parse_args(argv)
    try:
        return run(args.root.resolve(), args)
    except FaultError as error:
        print(f"seeded_faults: {error}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - a crash must not exit 1, which says a fault was not caught
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())
