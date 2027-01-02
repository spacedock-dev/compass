#!/usr/bin/env python3
"""Run a unittest discovery across worker processes, with unittest's own result.

The CI quality gate ran the dashboard suite single-process on multi-core
runners, six times per pull request. This runner keeps unittest's discovery,
fixtures and verdict, and spreads the work:

- Every worker repeats the exact ``discover`` call the serial command makes.
  That is load-bearing, not tidiness: 29 test modules never import
  ``tests/support.py`` and get their temporary ``HOME`` and ``COMPASS_HOME``
  only because discovery imports it first. A worker that imported just its
  own modules would run those against the developer's real home.
- The unit of work is a test class that has class fixtures, so ``setUpClass``
  keeps its meaning, and a single test otherwise, so a long fixture-free class
  spreads across workers. Units go into one queue, largest first, and each
  worker pulls until it is empty. Measured 2026-09-23 on the same 3705 tests
  and verdict: 131s serial, 33.8s on four workers with whole classes, 19s once
  fixture-free classes were split. A timings file gained 0.2s at four workers,
  so the queue orders on test count alone; only `--shard` reads recorded times.
- Workers are started with ``spawn`` everywhere, which is what Windows does
  anyway, so a pass on Linux says something about the other two.
- ``--coverage`` starts coverage inside each worker with a data suffix; run
  ``coverage combine`` afterwards. Coverage is imported only when asked for,
  because the runtime floor installs no coverage.
- Output a test writes to ``sys.stdout`` or ``sys.stderr`` is held, as
  ``unittest -b`` does, and shown only with that test's failure or error. A
  passing run printed 650 lines of argparse refusals and phase timings that
  tests provoke on purpose (2026-10-28), which buried the one line that mattered.
  ``--no-buffer`` prints it as it happens. A subprocess writes to the real
  descriptors and is never held.
- A module that sets ``REAL_TIME_TESTS = True``, or a test class that does,
  measures something against the real clock, which a loaded machine stretches.
  A class's own declaration wins over its module's. Its units run one at a time
  in one more worker. When ``-j`` leaves a core free, as a worktree's share of a
  machine does, that worker runs beside the others from the start; otherwise,
  as on CI, it starts after every parallel worker has exited, so they share
  the machine with nothing else in the run (``--real-time`` picks either).
  Under ``--shard`` each such module still belongs to one leg, so it runs in
  exactly one leg's serial pass.
- A worker exits as soon as its parent does, so a run killed outright leaves no
  worker behind (``exit_with_parent``).
- A test that fails or errors runs once more, on its own, after everything
  else. Passing then does not fail the run: it is listed under "Passed only on
  retry" with its first failure, and printed as a ``FLAKY-RETRY-PASSED: <id>``
  line, which ``scripts/flaky_tally.py`` reads. Failing twice, or skipping
  on the retry, fails the run as before. ``--no-retry`` turns this off. A
  class fixture or import failure has no test id and is never retried.

Every class is its own top-level run, so ``setUpModule`` runs once per class
rather than once per module. One module defines it, to start and stop a log
patch, which is indifferent to that. And two classes that land in different
workers cannot see each other's leftovers, so an order-dependent failure that
serial ``unittest`` would show every time can pass here; the serial command
still exists for chasing one.

Each worker also reports what its own discovery found, and any difference from
the parent's is an error. Without that, a class a worker failed to import ran
as an empty suite and passed, and a class only a worker found was never run:
three crafted suites went green here and red under ``unittest``.

Usage mirrors ``python -m unittest discover``::

    python scripts/run_tests.py -s compass/skills/compass/tests -t .
    python scripts/run_tests.py -s scripts/tests -t scripts/tests -j 4 --coverage
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import queue
import sys
import tempfile
import textwrap
import threading
import time
import traceback
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from multiprocessing.context import SpawnContext
    from multiprocessing.queues import Queue

# How long the parent waits on the result queue before checking whether its
# workers are still alive. A worker that dies without a word is reported as an
# error on every class it never finished, never waited on forever.
POLL_SECONDS = 5.0
JOIN_SECONDS = 30.0

# More failures than this retry nothing. Every flake on record failed one test in its run; six at
# once is a real break, and retrying it would spend those tests' time again to learn nothing.
RETRY_LIMIT = 5
REAL_TIME_MARKER = "REAL_TIME_TESTS"
FLAKY_LINE = "FLAKY-RETRY-PASSED: "


# What each module adds to a shard's wall time, in seconds, used only to balance `--shard` legs.
# `test_fitness.py shard-costs` derives it from measured test times: a module's one-at-a-time tests
# at their own time, plus its other tests over the runner's four cores. A module not listed costs
# DEFAULT_COST. The figures need not stay current: stale ones make a shard slower, never wrong,
# because every module lands in exactly one shard whatever it costs.
COSTS_FILE = Path(__file__).with_name("shard_costs.json")
DEFAULT_COST = 2.0


def load_costs(path: Path) -> dict[str, float]:
    """The recorded seconds by module, over both suites; none when no file is beside the runner.

    A file that cannot be read stops the run, so a broken committed one turns CI red. A cost
    with no place in the order, NaN above all, would let two legs disagree about who runs a
    module and leave it run by neither.
    """
    try:
        suites = json.loads(path.read_text(encoding="utf-8"))
        entries = [(module, cost) for found in suites.values() for module, cost in found.items()]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError) as error:
        message = f"{path.name} cannot be read as shard costs: {error}"
        raise SystemExit(message) from error
    for module, cost in entries:
        if type(cost) not in (int, float) or not 0 <= cost <= sys.float_info.max:
            message = f"{path.name}: {module} costs {cost!r}, not a finite number of zero or more"
            raise SystemExit(message)
    return dict(entries)


# The qualification study's test modules, over half the script suite's time. `--study false` leaves
# them out; scripts/ci_scope.py decides when, from what they import and read. A class in one of them
# that reads every source file sets `EVERY_CHANGE = True` and always runs: no dependency list can
# say when it is affected. A study module missing from this list always runs.
STUDY_MODULES = frozenset(
    {
        "test_abstention_acceptance",
        "test_abstention_claude",
        "test_abstention_codex",
        "test_abstention_continuation",
        "test_analyze_campaign",
        "test_claude_route_verification",
        "test_closure_qualification",
        "test_codex_case_candidates",
        "test_codex_case_sources",
        "test_codex_parser_stamp",
        "test_codex_qualification",
        "test_levels_cases",
        "test_live_analyze_campaign",
        "test_mark_abstention",
        "test_mark_full_production",
        "test_ordinary_turn_driver",
        "test_owned_observer",
        "test_parser_digest_memo",
        "test_prior_packet_vouch",
        "test_qualification_clause_continuation",
        "test_qualification_clause_isolation",
        "test_qualification_conditional_priority",
        "test_qualification_diagnostics",
        "test_qualification_login_resume",
        "test_qualification_retry",
        "test_qualification_same_call_binding",
        "test_qualification_semantic_measurement",
        "test_qualification_successor",
        "test_qualification_tenth",
        "test_qualification_zero_reseal",
        "test_reviewed_exports",
        "test_score_abstention",
        "test_study_home",
        "test_study_redaction",
        "test_tenth_replay",
    }
)
# The arc skill's test modules, which `--arc false` leaves out on the same terms. A new one not
# listed here always runs.
ARC_MODULES = frozenset(
    {
        "test_arc",
        "test_arc_candidate",
        "test_arc_carry",
        "test_arc_compose",
        "test_arc_land",
    }
)
# The groups `scripts/ci_scope.py` answers for; each has an option here.
OPTIONAL_GROUPS = ("study", "arc")
EVERY_CHANGE_MARKER = "EVERY_CHANGE"


def real_time_beside(choice: str, jobs: int, cores: int | None) -> bool:
    """Whether the real-time units run beside the parallel workers rather than after them.

    ``auto`` runs them beside only when the workers leave a core free. Measured 2026-12-17 on a
    10-core Mac at ``-j 3``: the dashboard suite's 618 real-time units took 258.6 s after the
    workers and 258.2 s beside them, the 113 of them over half a second 220.3 s either way and
    none more than 0.31 s longer, and the run went from 630 s to 355 s. A runner whose workers
    take every core (CI's default) keeps them after, where they were measured alone.
    """
    if choice != "auto":
        return choice == "beside"
    return jobs < (cores or 1)


def parse_shard(text: str) -> tuple[int, int]:
    """Read ``K/N`` (1-based) and refuse anything else."""
    try:
        first, count = (int(part) for part in text.split("/"))
    except ValueError:
        first = count = 0
    if not 1 <= first <= count:
        message = f"--shard expects K/N with 1 <= K <= N, got {text!r}"
        raise SystemExit(message)
    return first, count


def assign_shards(modules: Iterable[str], count: int) -> dict[str, int]:
    """Give each module one shard, heaviest first onto the lightest shard (zero-based)."""
    costs = load_costs(COSTS_FILE)
    load = [0.0] * count
    shard_of: dict[str, int] = {}
    ranked = sorted(set(modules), key=lambda name: (-costs.get(name, DEFAULT_COST), name))
    for module in ranked:
        lightest = min(range(count), key=lambda index: (load[index], index))
        shard_of[module] = lightest
        load[lightest] += costs.get(module, DEFAULT_COST)
    return shard_of


def module_of(tests: list[unittest.TestCase]) -> str:
    """The test module a unit belongs to, by its last dotted component."""
    first = tests[0]
    name = type(first).__module__
    if name == "unittest.loader":  # an import failure: its id is the module that failed
        name = first.id()
    return name.rsplit(".", 1)[-1]


def is_real_time(tests: list[unittest.TestCase]) -> bool:
    """Whether a unit declares ``REAL_TIME_TESTS = True``; nothing else counts.

    A test class's own declaration wins over its module's, so a module whose few timing
    classes measured the real clock no longer holds its other tests in the serial pass.
    Measured 2026-11-16: the serial pass was 516 s of the macOS dashboard leg's 729 s, and
    test_terminal_client alone was 88 s of it, most of it tests that time nothing.
    """
    kind = type(tests[0])
    declared = getattr(kind, REAL_TIME_MARKER, None)
    if declared is None:
        declared = getattr(sys.modules.get(kind.__module__), REAL_TIME_MARKER, False)
    return declared is True


def group_modules(group: str) -> frozenset[str]:
    """The test modules in one optional group."""
    return {"study": STUDY_MODULES, "arc": ARC_MODULES}[group]


def left_out(test: unittest.TestCase, groups: Iterable[str]) -> bool:
    """Whether leaving out these groups leaves this test out."""
    # A module that failed to import stays in, to fail the run: its marked classes went with it.
    if type(test).__module__ == "unittest.loader":
        return False
    module = module_of([test])
    return any(module in group_modules(group) for group in groups) and not getattr(
        type(test), EVERY_CHANGE_MARKER, False
    )


def skipped_line(group: str, tests: list[unittest.TestCase]) -> str:
    """What a run that left a group out says about it."""
    modules = len({module_of([test]) for test in tests})
    return (
        f"Skipped {len(tests)} {group} tests in {modules} modules: no changed file is one they "
        "depend on (scripts/ci_scope.py). The push to main and the nightly run include them."
    )


def iter_tests(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    """Yield every test case in a nested suite, in discovery order."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_tests(item)
        else:
            yield item


def has_class_fixture(kind: type) -> bool:
    """Whether a class overrides `setUpClass` or `tearDownClass` anywhere above it."""
    return any(
        getattr(kind, name).__func__ is not getattr(unittest.TestCase, name).__func__
        for name in ("setUpClass", "tearDownClass")
    )


def unit_of(test: unittest.TestCase) -> str:
    """Name a test's unit of work: its class if it has class fixtures, else itself.

    A class with `setUpClass` or `tearDownClass` stays on one worker, so the
    fixture runs once around all its tests. A class without one has nothing that
    ties its tests together, so each test is its own unit and a long class
    spreads across workers. Measured on the Windows runner 2026-09-23: one
    fixture-free class of about twenty tests took 54s of an 89s job, every
    other class at most 18s, and a class runs on one worker.

    An import failure is keyed by its own id, which names the module, because
    every one of them shares the class `unittest.loader._FailedTest` and a
    report that says only that cannot say what broke.
    """
    kind = type(test)
    name = f"{kind.__module__}.{kind.__qualname__}"
    if name == "unittest.loader._FailedTest" or not has_class_fixture(kind):
        return test.id()
    return name


def test_id_of(test: object) -> str | None:
    """The id a failure can be retried by, or None for a class fixture or import failure.

    A failing subtest reports a `_SubTest` that names its parameters; the retry runs the whole
    test it belongs to.
    """
    case = getattr(test, "test_case", test)
    if not isinstance(case, unittest.TestCase) or type(case).__module__ == "unittest.loader":
        return None
    return case.id()


def discover(
    start: str,
    top: str | None,
    pattern: str,
    shard: tuple[int, int] | None = None,
    skip: Sequence[str] = (),
    skipped: list[unittest.TestCase] | None = None,
) -> dict[str, list[unittest.TestCase]]:
    """Discover like ``unittest discover`` and group the cases by class.

    With ``shard`` (K, N) only the units of the modules assigned to leg K of N are kept. Parent and
    every worker discover with the same shard, so the inventory check still compares like with like.
    The groups named in ``skip`` are left out, before sharding, and collected into ``skipped``.
    """
    suite = unittest.TestLoader().discover(start, pattern=pattern, top_level_dir=top)
    units: dict[str, list[unittest.TestCase]] = {}
    for test in iter_tests(suite):
        if left_out(test, skip):
            if skipped is not None:
                skipped.append(test)
            continue
        units.setdefault(unit_of(test), []).append(test)
    if shard is None:
        return units
    index, count = shard
    owner = assign_shards((module_of(tests) for tests in units.values()), count)
    return {unit: tests for unit, tests in units.items() if owner[module_of(tests)] == index - 1}


def summarise(unit: str, result: unittest.TestResult, seconds: float) -> dict[str, Any]:
    """Reduce a result to picklable strings the parent can merge and print.

    Each failure and error carries the test id it can be retried by, or None.
    """
    return {
        "unit": unit,
        "seconds": seconds,
        "run": result.testsRun,
        "failures": [(str(test), text, test_id_of(test)) for test, text in result.failures],
        "errors": [(str(test), text, test_id_of(test)) for test, text in result.errors],
        "skipped": [(str(test), text) for test, text in result.skipped],
        "expected": [(str(test), text) for test, text in result.expectedFailures],
        "unexpected": [str(test) for test in result.unexpectedSuccesses],
    }


def exit_with_parent() -> None:
    """End this worker the moment the process that started it ends, however it ended.

    A parent that exits normally sends every worker the sentinel. One killed outright (a timeout,
    an agent's sandbox, ``kill -9``) never does, and its workers then wait forever: in a test, on
    a task queue whose write end they hold themselves, or at exit, flushing results into a pipe
    nobody reads. Measured 2026-11-25: 38 such workers from runs killed between 2026-10-28 and
    2026-11-14 were still alive. The parent's sentinel becomes ready when it dies, so the thread
    blocks on it and costs nothing until then. Coverage and results are lost, as is the run.
    """
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def watch() -> None:
        parent.join()
        os._exit(1)

    threading.Thread(target=watch, name="exit-with-parent", daemon=True).start()


def worker(
    index: int, config: dict[str, Any], tasks: Queue[str | None], results: Queue[tuple[Any, ...]]
) -> None:
    """Run units from ``tasks`` until the sentinel, reporting each one.

    With ``by_id`` in the config a task names one test, which runs as its own top-level suite.
    """
    exit_with_parent()
    cov = None
    if config["coverage"]:
        import coverage  # noqa: PLC0415 - optional, and absent on the runtime floor

        cov = coverage.Coverage(data_suffix=True)
        cov.start()
    try:
        units = discover(
            config["start"],
            config["top"],
            config["pattern"],
            config["shard"],
            config["skip"],
        )
        results.put(("inventory", index, {unit: len(tests) for unit, tests in units.items()}))
        lookup = units
        if config.get("by_id"):
            lookup = {test.id(): [test] for tests in units.values() for test in tests}
        while (unit := tasks.get()) is not None:
            result = unittest.TestResult()
            result.buffer = config["buffer"]
            problems: list[tuple[str, str, None]] = []
            started = time.perf_counter()
            if unit not in lookup:
                problems.append((unit, "this worker's discovery did not find the class", None))
            else:
                try:
                    # A fresh result makes this a top-level run, so TestSuite opens
                    # and closes the class and module fixtures itself.
                    unittest.TestSuite(lookup[unit])(result)
                except BaseException:  # noqa: BLE001 - report a unit, never lose it
                    problems.append((unit, traceback.format_exc(), None))
            summary = summarise(unit, result, time.perf_counter() - started)
            summary["errors"] += problems
            results.put(("unit", index, summary))
    except BaseException:  # noqa: BLE001 - a crashed worker is a reported error
        results.put(("crash", index, traceback.format_exc()))
    finally:
        if cov is not None:
            cov.stop()
            cov.save()
        results.put(("done", index))


def order_units(units: dict[str, list[unittest.TestCase]]) -> list[str]:
    """Largest class first, so the long ones start early and the queue balances."""
    return sorted(units, key=lambda unit: (-len(units[unit]), unit))


def first_line_of_failure(text: str) -> str:
    """The exception line a traceback ends with, which is what a reader quotes."""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return lines[-1] if lines else ""


def report_retries(total: dict[str, Any]) -> None:
    """Print what the retry found, then one greppable line per test that passed only on retry."""
    out = sys.stderr
    if total["retry_note"]:
        out.write(f"{total['retry_note']}\n")
    if total["retried"]:
        out.write(f"{'=' * 70}\nPassed only on retry: {len(total['retried'])}\n{'-' * 70}\n")
        for test_id, text in total["retried"]:
            out.write(f"{test_id}\n  first failure: {first_line_of_failure(text)}\n")
            out.write(textwrap.indent(text.rstrip(), "    ") + "\n")
    if total["failed_again"]:
        out.write(f"{'=' * 70}\nFailed again on retry: {len(total['failed_again'])}\n")
        for test_id, line in total["failed_again"]:
            out.write(f"  {test_id}: {line}\n")
    for test_id, _text in total["retried"]:
        out.write(f"{FLAKY_LINE}{test_id}\n")


def report(total: dict[str, Any], elapsed: float, jobs: int, *, beside: bool = False) -> bool:
    """Print unittest's closing report to stderr and return the verdict."""
    out = sys.stderr
    out.write("\n")
    for flavour, key in (("ERROR", "errors"), ("FAIL", "failures")):
        for name, text, _test_id in total[key]:
            out.write(f"{'=' * 70}\n{flavour}: {name}\n{'-' * 70}\n{text}\n")
    report_retries(total)
    # Each phase's own wall time, so a slow leg says whether its workers or its serial pass cost it.
    workers = f"{jobs} workers"
    serial = ""
    if total["serial"]:
        workers += f" in {total['parallel_seconds']:.1f}s"
        when = "beside them" if beside else "then"
        serial = f", {when} {total['serial']} units serially in {total['serial_seconds']:.1f}s"
    out.write(f"{'-' * 70}\nRan {total['run']} tests in {elapsed:.3f}s ({workers}{serial})\n\n")
    extras = [
        f"{label}={len(total[key])}"
        for label, key in (
            ("failures", "failures"),
            ("errors", "errors"),
            ("skipped", "skipped"),
            ("expected failures", "expected"),
            ("unexpected successes", "unexpected"),
            ("passed on retry", "retried"),
        )
        if total[key]
    ]
    ok = not (total["failures"] or total["errors"] or total["unexpected"]) and total["run"] > 0
    out.write(("OK" if ok else "FAILED") + (f" ({', '.join(extras)})" if extras else "") + "\n")
    return ok


def write_step_summary(total: dict[str, Any], heading: str) -> None:
    """Append the retried tests to the GitHub job summary, when there is one and anything to say."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path or not (total["retried"] or total["failed_again"]):
        return

    def code(text: str) -> str:
        return "`" + text.replace("`", "'") + "`"

    lines = []
    if total["retried"]:
        lines += [f"### Passed only on retry ({heading})", ""]
        lines += [
            f"- {code(test_id)}: first failure {code(first_line_of_failure(text))}"
            for test_id, text in total["retried"]
        ]
        lines += ["", "Record each one in the flaky-test ledger, `docs/flaky-tests.md`.", ""]
    if total["failed_again"]:
        lines += [f"### Failed again on retry ({heading})", ""]
        lines += [f"- {code(test_id)}: {code(line)}" for test_id, line in total["failed_again"]]
        lines += [""]
    with open(path, "a", encoding="utf-8") as summary:
        summary.write("\n".join(lines) + "\n")


def say_skipped(tests: list[unittest.TestCase], groups: Sequence[str]) -> None:
    """Say which tests a run left out, and why, in its output and the job summary."""
    for group in groups:
        found = [test for test in tests if left_out(test, (group,))]
        if not found:
            continue
        note = skipped_line(group, found)
        sys.stderr.write(f"\n{note}\n")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write(f"{note}\n\n")


def new_total() -> dict[str, Any]:
    """Empty totals for one run or one retry."""
    return {
        "run": 0,
        "failures": [],
        "errors": [],
        "skipped": [],
        "expected": [],
        "unexpected": [],
        "durations": [],
        "by_unit": {},
        "serial": 0,
        "parallel_seconds": 0.0,
        "serial_seconds": 0.0,
        "retried": [],
        "failed_again": [],
        "retry_note": "",
    }


def absorb(
    message: tuple[Any, ...], total: dict[str, Any], expected: dict[str, int], seen: set[str]
) -> bool:
    """Fold one worker message into the totals; True when it says the worker is done."""
    kind = message[0]
    if kind == "unit":
        summary = message[2]
        seen.add(summary["unit"])
        total["by_unit"][summary["unit"]] = summary
        total["durations"].append((summary["seconds"], summary["unit"]))
        for key in ("run", "failures", "errors", "skipped", "expected", "unexpected"):
            total[key] += summary[key]
        sys.stderr.write("F" if summary["failures"] or summary["errors"] else ".")
        sys.stderr.flush()
    elif kind == "inventory":
        found: dict[str, int] = message[2]
        for unit in sorted(set(expected) | set(found)):
            if expected.get(unit) != found.get(unit):
                total["errors"].append(
                    (
                        f"worker {message[1]} discovery",
                        (
                            f"{unit}: the parent found {expected.get(unit, 0)} tests and this "
                            f"worker found {found.get(unit, 0)}"
                        ),
                        None,
                    )
                )
    elif kind == "crash":
        total["errors"].append((f"worker {message[1]}", message[2], None))
    return bool(kind == "done")


def collect(
    results: Queue[tuple[Any, ...]],
    procs: list[Any],
    expected: dict[str, int],
    total: dict[str, Any],
) -> set[str]:
    """Merge worker reports into ``total`` until every worker is done, or every one is gone."""
    seen: set[str] = set()
    done = 0
    while done < len(procs):
        try:
            message = results.get(timeout=POLL_SECONDS)
        except queue.Empty:
            if not any(proc.is_alive() for proc in procs):
                break
            continue
        done += absorb(message, total, expected, seen)
    # A worker can finish between the last timeout and the liveness check;
    # whatever it sent is still on the queue, and is read rather than lost.
    while True:
        try:
            absorb(results.get_nowait(), total, expected, seen)
        except queue.Empty:
            break
    return seen


def run_phase(
    context: SpawnContext,
    config: dict[str, Any],
    order: list[str],
    jobs: int,
    expected: dict[str, int],
    total: dict[str, Any],
) -> int:
    """Run ``order`` on up to ``jobs`` workers into ``total``; return how many were started."""
    if not order:
        return 0
    jobs = max(1, min(jobs, len(order)))
    tasks: Queue[str | None] = context.Queue()
    results: Queue[tuple[Any, ...]] = context.Queue()
    for unit in order:
        tasks.put(unit)
    for _ in range(jobs):
        tasks.put(None)
    procs = [
        context.Process(target=worker, args=(index, config, tasks, results))
        for index in range(jobs)
    ]
    for proc in procs:
        proc.start()

    seen = collect(results, procs, expected, total)
    # Workers that died early leave tasks unread; without this the parent's
    # feeder thread waits at exit to flush them into a pipe nobody reads.
    tasks.cancel_join_thread()
    for proc in procs:
        proc.join(timeout=JOIN_SECONDS)
    total["errors"].extend(
        (unit, "the worker exited before reporting this class", None)
        for unit in order
        if unit not in seen
    )
    total["errors"].extend(
        (f"worker pid {proc.pid}", f"exit code {proc.exitcode}", None)
        for proc in procs
        if proc.exitcode not in (0, None)
    )
    return jobs


def retry_failures(
    context: SpawnContext, config: dict[str, Any], expected: dict[str, int], total: dict[str, Any]
) -> None:
    """Run each failed test once more, alone, and keep only the failures that repeat.

    The retry worker records coverage like every other worker, and ``coverage combine`` merges its
    data file with theirs. A test that passed on retry counts toward the verdict, so the lines it
    ran count toward the figure too; dropping them would let a flake lower coverage on a run the
    gate calls green. The threshold itself is unchanged.
    """
    problems = total["failures"] + total["errors"]
    ids = list(dict.fromkeys(test_id for _name, _text, test_id in problems if test_id))
    failed = len(ids) + sum(1 for entry in problems if entry[2] is None) + len(total["unexpected"])
    if not ids:
        return
    if failed > RETRY_LIMIT:
        total["retry_note"] = f"{failed} tests failed, more than {RETRY_LIMIT}: retrying none"
        return
    attempt = new_total()
    run_phase(context, {**config, "by_id": True}, ids, 1, expected, attempt)
    for test_id in ids:
        summary = attempt["by_unit"].get(test_id)
        # A skip on retry is not a pass: a test that skips when its port or socket is unavailable
        # would otherwise turn its own first failure green.
        passed = bool(
            summary
            and summary["run"]
            and not (
                summary["failures"]
                or summary["errors"]
                or summary["unexpected"]
                or summary["skipped"]
            )
        )
        if not passed:
            again = (summary["failures"] + summary["errors"]) if summary else []
            if again:
                line = first_line_of_failure(again[0][1])
            elif summary and summary["skipped"]:
                line = f"skipped on retry: {summary['skipped'][0][1]}"
            else:
                line = "the retry did not report"
            total["failed_again"].append((test_id, line))
            continue
        first = next(text for _name, text, owner in problems if owner == test_id)
        total["retried"].append((test_id, first))
        for key in ("failures", "errors"):
            total[key] = [entry for entry in total[key] if entry[2] != test_id]


def run(  # noqa: PLR0913 - one keyword per command-line option main() passes through
    start: str,
    top: str | None,
    pattern: str,
    jobs: int,
    *,
    coverage: bool,
    slowest: int = 0,
    shard: tuple[int, int] | None = None,
    buffer: bool = True,
    retry: bool = True,
    beside: bool = False,
    skip: Sequence[str] = (),
) -> bool:
    """Discover, fan out across ``jobs`` workers, run the serial pass, retry, report."""
    started = time.perf_counter()
    skipped: list[unittest.TestCase] = []
    units = discover(start, top, pattern, shard, skip, skipped)
    serial = {unit: tests for unit, tests in units.items() if is_real_time(tests)}
    parallel = {unit: tests for unit, tests in units.items() if unit not in serial}
    expected = {unit: len(tests) for unit, tests in units.items()}
    context = multiprocessing.get_context("spawn")
    config = {
        "start": start,
        "top": top,
        "pattern": pattern,
        "coverage": coverage,
        "shard": shard,
        "buffer": buffer,
        "skip": skip,
    }
    total = new_total()
    timed = new_total()

    raised: list[BaseException] = []

    def timed_pass() -> None:
        began = time.perf_counter()
        try:
            run_phase(context, config, order_units(serial), 1, expected, timed)
        except BaseException as error:  # noqa: BLE001 - re-raised by the main thread, as `after` would
            raised.append(error)
        timed["serial_seconds"] = time.perf_counter() - began

    # Its own totals: `absorb` adds to the dict it is given, from this thread and the main one.
    # A daemon, so an interrupted parent does not wait on it; its worker may still finish its
    # current unit before exiting, so Ctrl+C can take as long as one real-time unit.
    alongside = threading.Thread(target=timed_pass, name="real-time-pass", daemon=True)
    if beside:
        alongside.start()
    phase_started = time.perf_counter()
    jobs = run_phase(context, config, order_units(parallel), jobs, expected, total)
    total["parallel_seconds"] = time.perf_counter() - phase_started
    if beside:
        alongside.join()
    else:
        timed_pass()
    if raised:
        raise raised[0]
    for key in ("run", "failures", "errors", "skipped", "expected", "unexpected", "durations"):
        total[key] += timed[key]
    total["by_unit"].update(timed["by_unit"])
    total["serial"] = len(serial)
    total["serial_seconds"] = timed["serial_seconds"]
    if retry:
        retry_failures(context, config, expected, total)
        heading = start + (f", shard {shard[0]}/{shard[1]}" if shard else "")
        write_step_summary(total, heading)
    if slowest:
        sys.stderr.write(f"\nSlowest {slowest} classes:\n")
        for seconds, unit in sorted(total["durations"], reverse=True)[:slowest]:
            sys.stderr.write(f"  {seconds:7.2f}s  {unit}\n")
    say_skipped(skipped, skip)
    return report(total, time.perf_counter() - started, max(jobs, 1), beside=beside)


def main(argv: list[str] | None = None) -> int:
    """Parse ``unittest discover``-style arguments and run."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-s", "--start-directory", dest="start", default=".")
    parser.add_argument("-t", "--top-level-directory", dest="top", default=None)
    parser.add_argument("-p", "--pattern", default="test*.py")
    parser.add_argument(
        "-j", "--jobs", type=int, default=os.cpu_count() or 2, help="worker processes"
    )
    parser.add_argument("--coverage", action="store_true", help="record coverage in each worker")
    parser.add_argument(
        "--slowest", type=int, default=0, metavar="N", help="list the N slowest classes"
    )
    parser.add_argument(
        "--no-buffer",
        dest="buffer",
        action="store_false",
        help="print what tests write as they run, instead of only with a failure",
    )
    parser.add_argument(
        "--no-retry",
        dest="retry",
        action="store_false",
        help="fail on a test's first failure instead of running it once more on its own",
    )
    parser.add_argument(
        "--real-time",
        choices=("auto", "beside", "after"),
        default="auto",
        help=(
            "run REAL_TIME_TESTS units beside the workers or after them; "
            "auto: beside when -j leaves a core free"
        ),
    )
    parser.add_argument(
        "--shard",
        type=parse_shard,
        default=None,
        metavar="K/N",
        help="run only leg K of N, balancing whole modules by measured cost",
    )
    for group in OPTIONAL_GROUPS:
        parser.add_argument(
            f"--{group}",
            default="true",
            metavar="VALUE",
            help=(
                f"'false' leaves out the {group} tests ({group.upper()}_MODULES); "
                "any other value runs them"
            ),
        )
    args = parser.parse_args(argv)
    # Every worker inherits this, so no test can resolve Compass's state to the
    # developer's real ~/.compass. The dashboard suite already gets one from
    # tests/support.py; scripts/tests has no shared module, and a test there that
    # built a runtime (bench_collect's simulation, 2026-09-27) wrote fixture
    # sessions into the owner's real history store. Assigned rather than
    # defaulted, as support.py does: an exported COMPASS_HOME is the same leak.
    # HOME stays: test_abstention_claude deliberately refuses a HOME that is not
    # the account's own.
    state_home = tempfile.TemporaryDirectory(prefix="compass-runner-home-")
    os.environ["COMPASS_HOME"] = state_home.name
    if args.top:
        sys.path.insert(0, os.path.abspath(args.top))
    ok = run(
        args.start,
        args.top,
        args.pattern,
        args.jobs,
        coverage=args.coverage,
        slowest=args.slowest,
        shard=args.shard,
        buffer=args.buffer,
        retry=args.retry,
        beside=real_time_beside(args.real_time, args.jobs, os.cpu_count()),
        skip=tuple(group for group in OPTIONAL_GROUPS if getattr(args, group) == "false"),
    )
    state_home.cleanup()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
