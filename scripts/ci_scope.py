#!/usr/bin/env python3
"""Decide which of the quality gate's lanes a pull request's changes can affect.

`quality-gate.yml` and `validate.yml` both run this before anything measurable, and each job
runs only when a lane it belongs to is on. There are seven lanes:

- ``python``: ruff, mypy, the coverage run and, after the merge and nightly, the dashboard suite
  on the newest CPython. On when Python or what the Python suites assert on changed.
- ``frontend``: Biome, strict types, Vitest under coverage, the bundle rebuild and Storybook. On
  when the frontend's sources, its toolchain or a document its tests read changed.
- ``python_suites``: the Python suites once on Linux, with no lint, types, coverage or macOS. On
  for data the Python tests read but no Python executes (a document, a fixture, a skill's
  Markdown), and with either full lane.
- ``lint``: ruff alone, which also formats the Python blocks inside Markdown. On with ``python``
  and for a Markdown file that holds one.
- ``contract``: the frontend tests that start or read the Python runtime (``pnpm test:dev``, the
  build tests and the Vitest files that name it). The Storybook job also runs ``pnpm test:parser``
  and ``pnpm test:installed`` on either the contract or frontend lane. The contract lane runs
  when the runtime changed and the whole frontend lane is not already running.
- ``frontend_docs``: only the Vitest files that read the changed documents, named in
  ``frontend_docs_tests``. On for a document no other frontend file reads, when the whole frontend
  lane is not already running. A citation in any frontend file is read by the citation check
  (CITATION_CHECK), which resolves every one against the document's headings.
- ``workflows``: actionlint over ``.github/workflows``. On for any workflow or local action. A
  workflow file also runs the Python suites: their shape tests and release rehearsals read every
  workflow.

``platform`` is not a lane of its own: it says whether the macOS jobs of the ``python``,
``frontend`` and ``contract`` lanes run. They are optional: the aggregator does not wait for them
(owner, 2026-12-24), and no pull request starts them (owner, 2027-01-02). On for the reviewed
PLATFORM_PATHS, the gate's wiring, an unknown path, and every push to main, nightly run and manual
dispatch. On a pull request it says only that the change needs a run on a Mac before it lands.

The Python suites read nearly every file under ``frontend/`` (measured 2026-11-01 with an audit
hook: every tracked frontend file was opened by at least one test), so a frontend change also runs
those suites once on Linux. That is ``python_suites``, and it is the run ``validate.yml`` uses to
decide whether its own copy of the dashboard suite is the only one.

A merge queue entry (``merge_group``) is diffed against the branch it will land on
(``merge_group.base_ref``), not against ``merge_group.base_sha``: the queue builds an entry on the
head of the entry ahead of it, so that SHA would show this pull request alone, while the entry is
measured on every pull request queued ahead of it too. The merge base with the base branch makes
the diff their union, so a queue run turns on the lanes its pull requests turned on, and no more.

``study`` and ``arc`` are not lanes either: each says whether the script suite includes one group
of slow tests, the qualification study's (``run_tests.STUDY_MODULES``, over half that suite's
time) or the arc skill's (``run_tests.ARC_MODULES``). A group runs when a changed path is one it
depends on: a file in the import closure of its modules, a file that closure names, its data, the
detector, runner, workflows or requirements, or an unknown path. The study also runs for the Codex
parser fingerprint and a deleted Python file, and the arc tests for any deleted file, because they
check that the paths the skill names exist. A closure that cannot be worked out runs the group, and
so does every push to main, nightly run and manual dispatch. A queue entry is answered from the
same union diff, so it never leaves out tests that one of its pull requests could affect.

Each event runs one of four modes (``Scope.mode``), and ``Scope.jobs`` turns lanes and mode into
the one yes or no per gate job that both the job's ``if:`` and the aggregator read:

- A pull request runs its lanes on Linux, on 3.12 and under coverage on 3.14. The 3.15 and macOS
  legs wait for the push to main (owner rulings), so a failure only they show is found just after
  the merge.
- A merge queue entry checks integration, not portability. It runs its lanes once on Linux and
  skips the portability legs: the 3.12 floor (unless it is the entry's only suite run), the 3.15
  leg and every macOS leg. The pull request ran the floor on its own head, and the queue sat
  waiting for macOS runners for hours on 2026-11-24 while nothing it would have measured had
  changed. ``platform`` is off in the queue even when the detector fails open.
- A push to main runs only those portability legs, every lane and macOS included. The queue has
  just run everything else on that exact commit, which is what lands.
- The nightly schedule and a manual dispatch run every job, so a fail-open gap surfaces within a
  day. A pull request the detector cannot read runs every lane too, without the macOS and
  3.15 legs, and a queue entry every lane without the portability legs.

It FAILS OPEN. Anything it cannot compute, and any path it does not recognise, turns every lane
on: a wrong "off" skips a job that could catch a regression, and a wrong "on" costs a runner. A
change that touches only prose no test reads turns every lane off, and ``validate.yml``'s
unfiltered dashboard suite is then the only run, which is the backstop for a misread document.
"""

from __future__ import annotations

import argparse
import fnmatch
import functools
import json
import os
import posixpath
import re
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

_AFFECTED = ".claude/skills/burndown/scripts"

if TYPE_CHECKING:
    from collections.abc import Callable

PYTHON = "python"
FRONTEND = "frontend"
CONTRACT = "contract"
SUITES = "python_suites"
LINT = "lint"
FRONTEND_DOCS = "frontend_docs"
PLATFORM = "platform"
WORKFLOWS = "workflows"

# The run modes, one per kind of event (see the module docstring).
PULL_REQUEST = "pull_request"
QUEUE = "merge_group"
MAIN = "push"
FULL = "full"
WORKFLOW_FILES = ".github/workflows/*"
# Local composite actions, which actionlint checks wherever a workflow `uses:` one.
ACTION_FILES = ".github/actions/*"

# Root files the frontend toolchain reads. A change to any of them can change what Biome, tsc,
# Vitest, the bundle or Storybook does.
JS_TOOLING = frozenset(
    {
        ".node-version",
        ".npmrc",
        "biome.json",
        "components.json",
        "package.json",
        "playwright.config.ts",
        "pnpm-lock.yaml",
        "pnpm-workspace.yaml",
        "vitest.config.mts",
    }
)
# Prose no linter parses. A document a test reads is found by the scans below first, so it never
# reaches this list; SECURITY.md, README.md and MANUAL.md are absent because dashboard tests open
# them by path.
PROSE = (
    "HOW_TO_USE.md",
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    "COMPATIBILITY.md",
    "CODE_OF_CONDUCT.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/ISSUE_TEMPLATE/*",
    "docs/*.md",
)
# Workflows that wire up the gate's own jobs or the release's rebuild of the bundle. Any other
# workflow runs the Python suites and actionlint (the `workflows` lane), and nothing else.
GATE_WIRING = (
    ".github/workflows/quality-gate.yml",
    ".github/workflows/validate.yml",
    ".github/workflows/release.yml",
    ".github/workflows/release.yaml",
    ".github/workflows/frontend*.yml",
    ".github/workflows/frontend*.yaml",
    ".github/actions/*",
    "scripts/ci_scope.py",
    "scripts/coverage_exception.py",
    # The test check, what it counts with, and the budgets the frontend half reads.
    "scripts/test_guard.py",
    "scripts/test_fitness.py",
    "scripts/fitness/vitest.json",
    "scripts/fitness/storybook.json",
)
# Data the Python tests read and nothing executes: it can break an assertion, not a lint, a type,
# the coverage figure or a platform. Checked before BACKEND, which holds code.
PYTHON_DATA = (
    "tests/*",
    "sample-session/*",
    ".agents/*",
    ".claude/*",
    ".gitignore",
    ".gitattributes",
    "*.md",
    "LICENSE",
    "NOTICE",
)
BACKEND = (
    "compass/*",
    "compass-gemini/*",
    "compass-droid/*",
    "scripts/*",
    "pyproject.toml",
    "requirements*.txt",
    "requirements*.in",
)
# Code whose behaviour differs between macOS and Linux, so a Linux run cannot stand in for it.
# Reviewed 2026-11-06 from a grep of the runtime, launchers and scripts for sys.platform, os.name,
# kqueue, waitid, osascript, darwin, signals and process groups, and from the macOS-only failures
# on record. Left out on purpose: `os.name` and `win32` branches (no CI runner takes them), and
# modules that take the platform as an argument (`config.platform_name` in http_asks, aggregate,
# quota and observation; `platform.system()` defaults in claude_settings and reading_route), whose
# tests pass "darwin" explicitly on Linux ([D-4](docs/design-cross-platform.md#d-4)). The nightly
# run catches what this list misses.
PLATFORM_PATHS = (
    # The launcher and its two byte-identical copies forward signals to the server.
    "compass/skills/compass/launch.py",
    "compass-gemini/hooks/launch.py",
    "compass-droid/hooks/launch.py",
    # The exit watch (kqueue on 3.12, waitid on 3.13+) and process-group kills.
    "compass/skills/compass/compass_runtime/supervise.py",
    # The daemon's fork and setsid, and signal handling.
    "compass/skills/compass/compass_runtime/daemon_log.py",
    "compass/skills/compass/compass_runtime/daemon_start.py",
    "compass/skills/compass/compass_runtime/lifecycle.py",
    # `ps` on macOS and `/proc` on Linux.
    "compass/skills/compass/compass_runtime/process_facts.py",
    # The private folder a model call starts in, which macOS and Linux choose differently.
    "compass/skills/compass/compass_runtime/model_runners.py",
    # File locks.
    "compass/skills/compass/compass_runtime/io.py",
    # macOS's own `/tmp` and `/var` links and its lookup-only open flag, which the plan reads walk
    # through, and the system Git config each OS keeps in its own place.
    "compass/skills/compass/compass_runtime/held_directories.py",
    "compass/skills/compass/compass_runtime/plan_files.py",
    "compass/skills/compass/compass_runtime/plan_checkouts.py",
    # osascript notifications.
    "compass/skills/compass/compass_runtime/notifications.py",
    # The owned development server `pnpm test:dev` starts and supervises.
    "compass/skills/compass/compass_runtime/frontend_dev.py",
    "frontend/dev/*",
    # Terminal automation, and the drivers that start harnesses in their own process groups.
    "scripts/capture_terminal_identity.py",
    "scripts/capture_focus_raise.py",
    "scripts/observe_journey.py",
    "scripts/ordinary_turn_driver.py",
    # Timing bounds that passed on Linux and failed on the slower macOS runners: the scrub's
    # (0.80 s, 1.20 s and 0.31 s, #745) and the footer's stalled-read deadline (0.352 s, #787). The
    # link scan has time bounds of its own, which ran there while it was part of `records.py`.
    "compass/skills/compass/compass_runtime/value_scrub.py",
    "compass/skills/compass/compass_runtime/link_hosts.py",
    "compass/skills/compass/compass_runtime/terminal_client.py",
    "compass/skills/compass/compass_runtime/terminal_footer.py",
    "compass/skills/compass/tests/test_records.py",
    "compass/skills/compass/tests/test_footer.py",
    # The shared test config takes sys.platform, so the macOS legs run every default test as darwin.
    "compass/skills/compass/tests/support.py",
    # What the macOS legs install: the lockfile's per-OS native bindings (esbuild, rolldown, biome,
    # lightningcss) and the Node that loads them, and the wheels requirements-validation.txt pins
    # (installed through requirements-release.txt, its hashed copy).
    ".node-version",
    ".npmrc",
    "package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "requirements-validation.txt",
    "requirements-release.txt",
    "requirements-build.txt",
    # The tests of the above, which are what the macOS legs run.
    "compass/skills/compass/tests/test_supervise.py",
    "compass/skills/compass/tests/test_lifecycle.py",
    "compass/skills/compass/tests/test_launch.py",
    "compass/skills/compass/tests/test_launch_and_send_pins.py",
    "compass/skills/compass/tests/test_notifications.py",
    "compass/skills/compass/tests/test_frontend_dev.py",
    "scripts/tests/test_capture_terminal_identity.py",
    "scripts/tests/test_capture_focus_raise.py",
    "scripts/tests/test_ordinary_turn_driver.py",
)

# What `pnpm test:dev` starts and the Vitest and build tests import. The page under `web/` is not
# here: it is built output, and a change to it runs the whole frontend lane.
RUNTIME = ("compass/skills/compass/server.py", "compass/skills/compass/compass_runtime/*")
WEB = "compass/skills/compass/compass_runtime/web/*"

# `docs/captures/README.md` is read through a path DocumentedCaptureFiguresTest composes from
# CAPTURES, which no literal scan finds. Composed reads need a reviewed entry here.
COMPOSED_PYTHON_READS = frozenset({"docs/captures/README.md"})

# vitest.config.mts's include globs, held to it by test_ci_scope.
VITEST_FILES = ("frontend/**/*.test.ts", "frontend/**/*.test.tsx")
# The Vitest file that resolves every frontend citation against the cited document's headings.
CITATION_CHECK = "frontend/test/docCitations.test.ts"

JS_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".mts")
SOURCE_SUFFIXES = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs"})
_QUOTES = "\"'"
LITERAL = re.compile(
    "[" + _QUOTES + r"]((?:docs/[^" + _QUOTES + r"\r\n]+|[\w.-]+)\.md)[" + _QUOTES + "]"
)
CITATION = re.compile(r"\(((?:\.\./)*docs/[^)\s]+\.md)#")


# A change to one of these runs every optional group whatever its imports say: what chooses and
# runs them, and what they run with. GATE_WIRING and every workflow do too.
TESTS_ALWAYS = (
    "scripts/ci_scope.py",
    "scripts/run_tests.py",
    f"{_AFFECTED}/affected_tests.py",
    f"{_AFFECTED}/bdlib.py",
    "pyproject.toml",
    "requirements*",
    # Any of these can change the bytes a fixture is checked out with.
    ".gitattributes",
    "*/.gitattributes",
)
# The registry imports every collector to register it, and no study code collects a board, so that
# edge alone is not followed. A collector the study reaches any other way still counts.
REGISTRY = "compass/skills/compass/compass_runtime/harness_registry.py"
# The scripts tests' `from tests.x` is `scripts/tests`, and the resolver matches the name to the
# dashboard suite's package too, whose `__init__` imports the whole runtime. No arc test loads it
# (measured 2027-01-02 with an audit hook).
DASHBOARD_PACKAGE = "compass/skills/compass/tests/__init__.py"
# Imported by a study test for `heading_slugs`; the paths it quotes are the inventory of every file
# it validates, not files the study reads.
INVENTORY = "scripts/validate_plugins.py"


def _past_the_registry(source: str, found: str) -> bool:
    return source == REGISTRY and "/collectors/" in found


def _dashboard_package(_source: str, found: str) -> bool:
    return found == DASHBOARD_PACKAGE


@dataclass(frozen=True)
class OptionalTests:
    """Script test modules, `run_tests.group_modules(name)`, that run only when affected."""

    name: str  # the output, and `run_tests.py`'s option
    # What the tests read through composed paths and globs, which no scan of names finds.
    data: tuple[str, ...]
    # An import, as (importer, imported), that the closure leaves out.
    unfollowed: Callable[[str, str], bool]
    # Whether `data` covers Python too. Study Python is answered by its imports.
    python_data: bool = False
    # The suffix of a deleted file that runs them: `""` is every file.
    deleted: str = ".py"
    fingerprint: bool = False


STUDY = OptionalTests(
    name="study",
    data=(
        "scripts/tests/fixtures/*",
        "tests/*",
        "docs/abstention/*",
        "docs/drift-replay/*",
        "docs/security/*",
    ),
    unfollowed=_past_the_registry,
    fingerprint=True,
)
ARC = OptionalTests(
    name="arc",
    # Its tests glob the skill's pages and scripts, and read the Codex alias as a link.
    data=(".claude/skills/arc/*", ".agents/skills/arc"),
    python_data=True,
    unfollowed=_dashboard_package,
    deleted="",
)
OPTIONAL_TESTS = (STUDY, ARC)

STAMP_SECONDS = 60
# Loads the resolver does not read: a bare name passed to `import_module`, and the imports in a
# program held in a string for a child process. Matched in the source text, so prose can add a
# file, which only runs more.
LOADED_BY_NAME = re.compile(
    r"""(?:import_module|__import__)\(\s*["'](?P<call>[\w.]+)["']"""
    r"""|(?:^|;|\\n|["'])[ \t]*(?:"""
    r"""from[ \t]+(?P<package>[\w.]+)[ \t]+import[ \t]+"""
    r"""(?:\((?P<wrapped>[\w\s,]+)|(?P<names>[\w \t,]+))"""
    r"""|import[ \t]+(?P<modules>[\w. \t,]+))""",
    re.MULTILINE,
)


def _loaded_by_name(source: Path, index: dict[str, set[Path]]) -> set[Path]:
    """The repository files `source` loads in the ways `LOADED_BY_NAME` matches."""
    names: set[str] = set()
    for match in LOADED_BY_NAME.finditer(source.read_text(encoding="utf-8")):
        listed = match["wrapped"] or match["names"] or match["modules"] or ""
        # The first word of each entry: `a as b` loads `a`.
        words = [entry.split()[0] for entry in listed.split(",") if entry.split()]
        if package := match["package"]:
            names.add(package)
            words = [f"{package}.{word}" for word in words]
        names.update(words)
        names.add(match["call"] or "")
    return {
        path
        for parts in (name.split(".") for name in names)
        for end in range(1, len(parts) + 1)
        for path in index.get(".".join(parts[:end]), ())
    }


@functools.cache
def _module_index(root: Path) -> dict[str, set[Path]]:
    """The repository's Python modules by name, read once for every group."""
    import affected_tests  # noqa: PLC0415 - `_closure` put it on the path

    return affected_tests.module_index(affected_tests.python_files(root), root)


def _closure(root: Path, group: OptionalTests) -> list[Path]:
    """Every repository file the group's modules import, directly or through another."""
    # The burndown's import resolver and the runner that names the modules, from this script's own
    # tree whatever `--root` is. Imported here, where a failure runs the tests: at the top, a tree
    # without them would lose the lane answers too.
    here = Path(__file__).resolve()
    sys.path[:0] = [str(here.parent), str(here.parents[1] / _AFFECTED)]
    import affected_tests  # noqa: PLC0415
    import run_tests  # noqa: PLC0415

    modules = run_tests.group_modules(group.name)
    seeds = [root / f"scripts/tests/{name}.py" for name in sorted(modules)]
    index = _module_index(root)
    seen = set(seeds)
    stack = list(seeds)
    while stack:
        source = stack.pop()
        found = affected_tests.imports_of(source, index)  # raises on a file it cannot read
        found |= _loaded_by_name(source, index)
        importer = source.relative_to(root).as_posix()
        found = {
            path
            for path in found
            if not group.unfollowed(importer, path.relative_to(root).as_posix())
        }
        stack.extend(found - seen)
        seen |= found
    return sorted(seen)


@functools.cache
def group_inputs(root: Path, group: OptionalTests) -> tuple[frozenset[str], str]:
    """The files the group's tests reach under `root`, and the text a name they read would be in.

    Read once. Raises when it cannot be worked out.
    """
    root = root.resolve()
    files = {path.relative_to(root).as_posix(): path for path in _closure(root, group)}
    text = "\n".join(
        path.read_text(encoding="utf-8") for name, path in files.items() if name != INVENTORY
    )
    return frozenset(files), text


@functools.cache
def parser_fingerprint(root: Path) -> frozenset[str]:
    """`codex_parser_stamp.py --files`. Raises when the script cannot answer."""
    result = subprocess.run(  # noqa: S603 - this interpreter on the repository's own script
        [sys.executable, str(root / "scripts/codex_parser_stamp.py"), "--files"],
        capture_output=True,
        text=True,
        check=True,
        timeout=STAMP_SECONDS,
    )
    return frozenset(result.stdout.split())


def _trigger(path: str, root: Path, group: OptionalTests) -> str | None:  # noqa: PLR0911 - one per reason
    """Why this changed path runs the group's tests, or None when it cannot affect them."""
    if _matches(path, (*TESTS_ALWAYS, *GATE_WIRING, WORKFLOW_FILES)):
        return "chooses or runs the tests"
    if not any(applies(path) for applies, _ in RULES):
        return "is an unknown path"
    if (group.python_data or not path.endswith(".py")) and _matches(path, group.data):
        return "is data they read"
    files, text = group_inputs(root, group)
    if path in files:
        return "is a file they import"
    if path.endswith(group.deleted) and not (root / path).exists():
        return "is a deleted Python file" if group.deleted else "is a deleted file"
    # Quoted, whole or as the last part of a path: `"io.py"` does not name `radio.py`.
    if re.search(r"""["'/]""" + re.escape(path.rpartition("/")[2]) + r"""["']""", text):
        return "is a file they name"
    if group.fingerprint and path in parser_fingerprint(root):
        return "is in the Codex parser fingerprint"
    return None


def optional_scope(paths: list[str], root: Path, group: OptionalTests) -> tuple[bool, str]:
    """Whether these changed paths run the group's tests, and the line that says why."""
    tests = f"{group.name} tests"
    try:
        for path in paths:
            if why := _trigger(path, root, group):
                return True, f"{tests} run: {path} {why}"
    except Exception as error:  # noqa: BLE001 - any failure to work the list out runs them all
        return True, f"{tests} run: their inputs could not be worked out ({error!r})"
    return False, f"{tests} skipped: no changed file is one they depend on"


@dataclass(frozen=True)
class Scope:
    """Which lanes are on, and why, one line per changed path."""

    python: bool
    frontend: bool
    contract: bool
    reasons: tuple[str, ...]

    suites: bool = False
    lint: bool = False
    frontend_docs_tests: tuple[str, ...] = ()
    platform: bool = False
    workflows: bool = False
    mode: str = PULL_REQUEST
    study: bool = True
    study_why: str = "study tests run: every run that is not scoped by paths includes them"
    arc: bool = True
    arc_why: str = "arc tests run: every run that is not scoped by paths includes them"

    @property
    def python_suites(self) -> bool:
        """Whether the gate runs the Python suites at all, on any lane."""
        return self.python or self.frontend or self.suites

    def outputs(self) -> dict[str, str]:
        """The `$GITHUB_OUTPUT` lines, as names and `true`/`false`."""
        flags = {
            "python": self.python,
            "lint": self.python or self.lint,
            "frontend": self.frontend,
            "contract": self.contract,
            "python_suites": self.python_suites,
            "frontend_docs": bool(self.frontend_docs_tests),
        }
        found = {name: str(value).lower() for name, value in flags.items()}
        # One line, space-separated, for `vitest run`; repository paths hold no spaces.
        found["frontend_docs_tests"] = " ".join(self.frontend_docs_tests)
        found["platform"] = str(self.platform).lower()
        found["workflows"] = str(self.workflows).lower()
        found["study"] = str(self.study).lower()
        found["arc"] = str(self.arc).lower()
        return found

    def jobs(self) -> dict[str, bool]:
        """Whether each gate job runs, keyed by its job id in quality-gate.yml.

        The job's `if:` and the aggregator read this one answer, so they cannot disagree, and the
        aggregator fails when these keys and its `needs` differ.
        """
        integration = self.mode != MAIN
        portability = self.mode != QUEUE
        # macOS runs after the merge and nightly, never on a pull request (owner, 2027-01-02).
        macos = self.platform and self.mode in (MAIN, FULL)
        return {
            "actionlint": self.workflows and integration,
            "lint": (self.python or self.lint) and integration,
            "typecheck": self.python and integration,
            "test": self.python and integration,
            "coverage": self.python and integration,
            # In the queue only when `test` runs no suite, so a document a test reads is still run.
            "runtime-floor": self.python_suites and (portability or not self.python),
            "platform-tests": self.python and macos,
            # The newest CPython runs after the merge and nightly, not on a pull request (owner).
            "platform-tests-current": self.python and self.mode in (MAIN, FULL),
            "frontend": self.frontend and integration,
            # The whole Vitest suite, so it covers what the contract lane reads too.
            "frontend-macos": (self.frontend or self.contract) and macos,
            "frontend-coverage": self.frontend and integration,
            "frontend-production": self.frontend and integration,
            # It also carries the release's two browser proofs, which the contract lane needs.
            "storybook": (self.frontend or self.contract) and integration,
            "frontend-contract": self.contract and integration,
            "frontend-docs": bool(self.frontend_docs_tests) and integration,
        }


EVERYTHING = Scope(
    python=True,
    frontend=True,
    contract=False,
    reasons=("every lane: fail open",),
    platform=True,
    workflows=True,
    mode=FULL,
)
# A push to main: every lane's portability legs, which the merge queue skipped.
MAIN_RUN = replace(EVERYTHING, reasons=("push to main: the legs the merge queue skips",), mode=MAIN)


def _matches(path: str, patterns: tuple[str, ...] | frozenset[str]) -> bool:
    # fnmatch's `*` crosses `/`, as a shell `case` glob does, so `docs/*.md` covers every depth.
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def _sources(root: Path, top: str) -> list[Path]:
    base = root / top
    if not base.exists():
        return []
    return sorted(
        path
        for path in base.rglob("*")
        if path.is_file()
        and path.suffix in SOURCE_SUFFIXES
        and "node_modules" not in path.relative_to(root).parts
    )


def _reads(root: Path, tops: tuple[str, ...]) -> dict[str, tuple[set[str], set[str]]]:
    """Each source under `tops` that reads a document: what it names, and what it cites.

    A literal scan, not dependency analysis: it finds `"docs/x.md"`, `'README.md'` and a
    `(../docs/x.md#anchor)` citation, and a composed path needs an entry in
    COMPOSED_PYTHON_READS. Raises on a source it cannot decode, so the caller fails open.
    """
    found: dict[str, tuple[set[str], set[str]]] = {}
    for top in tops:
        for path in _sources(root, top):
            text = path.read_text(encoding="utf-8")
            named = set(LITERAL.findall(text))
            here = path.relative_to(root).parent.as_posix()
            cited = {
                posixpath.normpath(cite if cite.startswith("docs/") else posixpath.join(here, cite))
                for cite in CITATION.findall(text)
            }
            if named or cited:
                found[path.relative_to(root).as_posix()] = (named, cited)
    return found


def _documents_read(root: Path, tops: tuple[str, ...]) -> set[str]:
    """Documents a test or runtime source under `tops` names by literal path or cites by anchor."""
    found: set[str] = set()
    for named, cited in _reads(root, tops).values():
        found |= named | cited
    return found


def python_documents(root: Path) -> set[str]:
    """Documents the Python suites, or the runtime citations they check, read."""
    found = _documents_read(
        root,
        ("compass/skills/compass/tests", "scripts/tests", "compass/skills/compass/compass_runtime"),
    )
    return found | COMPOSED_PYTHON_READS


def bundle_sources(root: Path) -> set[str]:
    """The files `pnpm build` hashes into `react.integrity.json`, read from the builder itself.

    A change to any of them makes `pnpm build:check` fail until the bundle is rebuilt, wherever it
    lives; `.gitattributes` is one no location rule would send to the frontend lane. Raises when the
    list cannot be found, so the caller fails open.
    """
    source = (root / "frontend/build/package.mjs").read_text(encoding="utf-8")
    web = re.search(r"^const WEB = '([^']+)';", source, re.MULTILINE)
    body = re.search(r"async function authoredSources\(root\) \{(.*?)\];", source, re.DOTALL)
    if web is None or body is None:
        message = "frontend/build/package.mjs no longer lists its authored sources where expected"
        raise ValueError(message)
    found = set(re.findall(r"'([^'\n]+)'", body.group(1)))
    found |= {
        f"{web.group(1)}/{name}" for name in re.findall(r"`\$\{WEB\}/([^`]+)`", body.group(1))
    }
    if not found:
        message = "frontend/build/package.mjs lists no authored sources"
        raise ValueError(message)
    return found


def is_vitest_file(path: str) -> bool:
    """Whether `vitest run` collects this repository path."""
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in VITEST_FILES)


@dataclass(frozen=True)
class FrontendReads:
    """Files the frontend reads outside its own tree, by what has to run when one changes.

    `whole` runs the whole lane: the bundle's inputs, and a document some file Vitest does not
    collect reads (a story, a proof, a build script), which no one Vitest file can stand for.
    `tests` maps every other document to the Vitest files that read it.
    """

    whole: frozenset[str]
    tests: dict[str, frozenset[str]]

    def __contains__(self, path: object) -> bool:
        return path in self.whole or path in self.tests


def frontend_documents(root: Path) -> FrontendReads:
    """What the frontend reads outside its own tree, and which of its files read it."""
    whole = set(bundle_sources(root))
    tests: dict[str, set[str]] = {}
    # Without the check a citation has no Vitest reader, so the whole lane stands in for one.
    check = (root / CITATION_CHECK).is_file()
    for source, (named, cited) in _reads(root, ("frontend",)).items():
        for document in named:
            if is_vitest_file(source):
                tests.setdefault(document, set()).add(source)
            else:
                whole.add(document)
        for document in cited:
            if check:
                tests.setdefault(document, set()).add(CITATION_CHECK)
            else:
                whole.add(document)
    return FrontendReads(
        whole=frozenset(whole),
        tests={doc: frozenset(found) for doc, found in tests.items() if doc not in whole},
    )


# ruff format reads these fences in every Markdown file but docs/plans (pyproject.toml).
PYTHON_FENCE = re.compile(r"^\s*```\s*(?:python3?|py|pyi)\b", re.MULTILINE)


def _formats_python(root: Path, path: str) -> bool:
    if not path.endswith(".md") or fnmatch.fnmatchcase(path, "docs/plans/*"):
        return False
    try:
        text = (root / path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return False  # deleted: nothing left to format
    return PYTHON_FENCE.search(text) is not None


def _plugin_markdown(path: str) -> bool:
    return path.endswith(".md") and path.startswith(
        ("compass/", "compass-gemini/", "compass-droid/")
    )


def _script_javascript(path: str) -> bool:
    # Nothing ties a script's JavaScript to the frontend toolchain, but nothing stops it either.
    return path.startswith("scripts/") and path.endswith(JS_SUFFIXES)


# First match wins. The order is the decision: the gate's own wiring before prose, the built page
# and the runtime before the rest of the plugin, data before the code patterns that contain it.
RULES: tuple[tuple[Callable[[str], bool], frozenset[str]], ...] = (
    (lambda path: _matches(path, GATE_WIRING), frozenset({PYTHON, FRONTEND, PLATFORM})),
    (lambda path: _matches(path, PROSE), frozenset()),
    (lambda path: fnmatch.fnmatchcase(path, WORKFLOW_FILES), frozenset({SUITES})),
    # A Python test backend under frontend/test is ruff- and mypy-checked like any other.
    (
        lambda path: path.startswith("frontend/") and path.endswith(".py"),
        frozenset({PYTHON, FRONTEND}),
    ),
    (lambda path: path.startswith("frontend/"), frozenset({FRONTEND})),
    (
        lambda path: path in JS_TOOLING or fnmatch.fnmatchcase(path, "tsconfig*.json"),
        frozenset({FRONTEND}),
    ),
    (lambda path: fnmatch.fnmatchcase(path, WEB), frozenset({PYTHON, FRONTEND})),
    (lambda path: _matches(path, RUNTIME), frozenset({PYTHON, CONTRACT})),
    (_script_javascript, frozenset({PYTHON, FRONTEND})),
    # Python anywhere is linted and typed, whatever directory of data it sits in.
    (lambda path: path.endswith((".py", ".pyi")), frozenset({PYTHON})),
    (_plugin_markdown, frozenset({SUITES})),
    (lambda path: _matches(path, PYTHON_DATA), frozenset({SUITES})),
    (lambda path: _matches(path, BACKEND), frozenset({PYTHON})),
)


def _by_location(path: str) -> set[str]:
    for applies, found in RULES:
        if applies(path):
            return set(found)
    return {PYTHON, FRONTEND, PLATFORM, WORKFLOWS}


def lanes(path: str, python_docs: set[str], frontend_docs: FrontendReads) -> set[str]:
    """The lanes one changed path turns on. Unknown paths turn on both full lanes and macOS.

    Who reads a file adds to what its location turns on, so a document a test reads is never
    prose, whatever its directory says.
    """
    read = {SUITES} if path in python_docs else set()
    if path in frontend_docs.whole:
        read.add(FRONTEND)
    elif path in frontend_docs.tests:
        read.add(FRONTEND_DOCS)
    if _matches(path, PLATFORM_PATHS):
        read.add(PLATFORM)
    if _matches(path, (WORKFLOW_FILES, ACTION_FILES)):
        read.add(WORKFLOWS)
    return read | _by_location(path)


def scope(
    paths: list[str], root: Path, documents: tuple[set[str], FrontendReads] | None = None
) -> Scope:
    """The lanes a set of changed paths turns on, read against the sources under `root`.

    `documents` is the (Python, frontend) document scan, when the caller already has it.
    """
    paths = [path for path in paths if path]
    if not paths:
        return EVERYTHING
    python_docs, frontend_docs = documents or (python_documents(root), frontend_documents(root))
    on: set[str] = set()
    tests: set[str] = set()
    reasons = []
    for path in paths:
        found = lanes(path, python_docs, frontend_docs)
        if _formats_python(root, path):
            found.add(LINT)
        on |= found
        tests |= frontend_docs.tests.get(path, frozenset())
        reasons.append(f"{path}: {', '.join(sorted(found)) or 'prose'}")
    # The graph takes seconds to build, and with no Python suite on there is nothing to leave out.
    suites_run = bool(on & {PYTHON, FRONTEND, SUITES})
    optional = {
        group.name: optional_scope(paths, root, group)
        if suites_run
        else (False, f"{group.name} tests not run: no Python suite runs")
        for group in OPTIONAL_TESTS
    }
    return Scope(
        study=optional[STUDY.name][0],
        study_why=optional[STUDY.name][1],
        arc=optional[ARC.name][0],
        arc_why=optional[ARC.name][1],
        python=PYTHON in on,
        frontend=FRONTEND in on,
        contract=CONTRACT in on and FRONTEND not in on,
        reasons=tuple(reasons),
        suites=SUITES in on,
        lint=LINT in on,
        # The whole lane runs every Vitest file already.
        frontend_docs_tests=() if FRONTEND in on else tuple(sorted(tests)),
        platform=PLATFORM in on,
        workflows=WORKFLOWS in on,
    )


def changed_paths(base: str, head: str) -> list[str] | None:
    """The paths a pull request or a queue group changes, or None when Git cannot say."""

    def git(*args: str) -> str | None:
        result = subprocess.run(  # noqa: S603 - fixed git argv, no shell
            ["git", *args],  # noqa: S607 - git from PATH, as the workflow's checkout does
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout if result.returncode == 0 else None

    merge_base = git("merge-base", base, head)
    if not merge_base or not merge_base.strip():
        return None
    # --no-renames lists a move's old path too: something may still read the file it left.
    diff = git("diff", "--name-only", "--no-renames", merge_base.strip(), head)
    return diff.splitlines() if diff else None


def queue_base(base_ref: str) -> str:
    """The remote-tracking branch a merge queue entry lands on, from ``merge_group.base_ref``."""
    branch = base_ref.removeprefix("refs/heads/")
    return f"origin/{branch}" if branch else ""


def decide(event: str, base: str, head: str, root: Path, base_ref: str = "") -> Scope:
    """The scope of one workflow run. Every failure resolves to every lane on.

    A pull request and a merge queue entry are scoped from their paths. A queue entry never runs
    macOS, even failing open (the module docstring says why). A push to main runs the portability
    legs; anything else (the nightly schedule, a manual dispatch) runs everything.
    """
    if event == QUEUE:
        found = _from_paths(queue_base(base_ref), head, root)
        return replace(found, platform=False, mode=QUEUE)
    if event == MAIN:
        return MAIN_RUN
    if event != PULL_REQUEST:
        return EVERYTHING
    # Failing open turns every lane on; the event is still a pull request.
    return replace(_from_paths(base, head, root), mode=PULL_REQUEST)


def _from_paths(base: str, head: str, root: Path) -> Scope:
    if not base or not head:
        return EVERYTHING
    try:
        paths = changed_paths(base, head)
        return scope(paths, root) if paths else EVERYTHING
    except (OSError, UnicodeDecodeError, ValueError):
        return EVERYTHING


def main(argv: list[str] | None = None) -> int:
    """Print the lanes; append them to `$GITHUB_OUTPUT` when it is set."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event", default=os.environ.get("EVENT", ""))
    parser.add_argument("--base", default=os.environ.get("BASE_SHA", ""))
    parser.add_argument("--head", default=os.environ.get("HEAD_SHA", ""))
    parser.add_argument(
        "--base-ref",
        default=os.environ.get("BASE_REF", ""),
        help="a merge queue entry's base branch (merge_group.base_ref); replaces --base there",
    )
    parser.add_argument("--root", type=Path, default=Path())
    parser.add_argument(
        "--paths", nargs="*", help="classify these paths instead of asking Git (for a dry run)"
    )
    args = parser.parse_args(argv)
    if args.paths is not None:
        try:
            result = scope(args.paths, args.root)
        except (OSError, UnicodeDecodeError, ValueError):
            result = EVERYTHING
    else:
        result = decide(args.event, args.base, args.head, args.root, args.base_ref)
    for line in (*result.reasons, result.study_why, result.arc_why):
        print(line)
    lines = [f"{name}={value}" for name, value in result.outputs().items()]
    lines.append(f"jobs={json.dumps(result.jobs(), separators=(',', ':'))}")
    print("\n".join(lines))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with Path(output).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
