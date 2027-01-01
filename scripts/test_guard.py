#!/usr/bin/env python3
"""Stop new empty tests, and areas that outgrow their budget.

    python3 scripts/test_guard.py python [--base REF]
    python3 scripts/test_guard.py frontend [--base REF]
    python3 scripts/test_guard.py time --from DIR [--strict]

`python` and `frontend` fail on a test with no assertion, one that only compares constants, or one
that only checks that a mock was called, and on an area with more tests than the `tests` figure in
`scripts/fitness/<area>.json`. `--base` names the commit the change starts from: it says which
tests are new, and holds the exception list to shrinking. `time` compares the CPU a
`test_fitness.py measure` run saw with the `cpu_seconds` figures, and only warns without
`--strict`.

The patterns are read from the source, not from a run. A helper is followed when it is in the same
file or in a test support module. A generated test, an assertion made by code the reader of the
source cannot find, and a helper supplied by a subclass are not followed, and such a test is let
through: a false refusal costs more than a miss.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import collections
import concurrent.futures
import json
import math
import re
import statistics
import subprocess
import sys
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import test_fitness

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
EXCEPTIONS = {
    "python": "scripts/test_guard_exceptions.json",
    "frontend": "frontend/build/test-exceptions.json",
}
SUITES = {"python": ("dashboard", "scripts"), "frontend": ("vitest", "storybook")}
PARSER = "frontend/build/test-patterns.mjs"
PATTERNS = {
    "no-assertion": "no assertion",
    "constants-only": "only constants compared",
    "mock-only": "only checks that a mock was called",
}
# An area may take this many times the CPU time recorded for it, on a machine that matches the
# middle area. Two plain runs on one Mac put an area at up to 1.23 times its record (2027-01-02).
# No CI run has recorded CPU time, so the rest is room for Linux runners.
MARGIN = 2.0
# The middle area itself, against its record. A runner slower than the Mac that recorded the
# figures is expected; three times slower is the suite having grown everywhere.
CEILING = 3.0

REAL, CONSTANT, MOCK = "real", "constant", "mock"
BARE_MOCK = frozenset(
    {"assert_called", "assert_called_once", "assert_awaited", "assert_awaited_once"}
)
COMPARISONS = frozenset(
    {
        "assertEqual",
        "assertNotEqual",
        "assertIs",
        "assertIsNot",
        "assertIn",
        "assertNotIn",
        "assertGreater",
        "assertGreaterEqual",
        "assertLess",
        "assertLessEqual",
        "assertAlmostEqual",
        "assertNotAlmostEqual",
        "assertDictEqual",
        "assertListEqual",
        "assertTupleEqual",
        "assertSetEqual",
        "assertCountEqual",
        "assertSequenceEqual",
        "assertMultiLineEqual",
    }
)
UNARY = frozenset({"assertTrue", "assertFalse", "assertIsNone", "assertIsNotNone"})
# A name that says it checks, for a callee whose body cannot be found.
CHECKS = re.compile(r"^_*(assert|expect|check|verify|must|require|prove|fail)", re.IGNORECASE)
CASE_METHODS = frozenset(dir(unittest.TestCase))
CONSTANT_NAME = re.compile(r"_?[A-Z][A-Z0-9_]+")
SHAPES = frozenset(
    {"len", "set", "sorted", "list", "tuple", "frozenset", "dict", "str", "min", "max"}
)

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


class Module(NamedTuple):
    functions: dict[str, FunctionNode]
    classes: dict[str, ast.ClassDef]
    methods: dict[str, list[FunctionNode]]
    imports: dict[str, tuple[str, str]]  # local name -> (module stem, name in it or "")


def read_module(source: bytes | str) -> tuple[Module, ast.Module]:
    tree = ast.parse(source)
    found = Module({}, {}, collections.defaultdict(list), {})
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found.imports.update(imported_names(node))
        elif isinstance(node, ast.ClassDef):
            found.classes.setdefault(node.name, node)
            for child in node.body:
                if isinstance(child, FunctionNode):
                    found.methods[child.name].append(child)
    for node in tree.body:
        if isinstance(node, FunctionNode):
            found.functions[node.name] = node
    return found, tree


def imported_names(node: ast.Import | ast.ImportFrom) -> dict[str, tuple[str, str]]:
    if isinstance(node, ast.Import):
        return {a.asname or a.name: (a.name.rsplit(".", 1)[-1], "") for a in node.names}
    stem = (node.module or "").rsplit(".", 1)[-1]
    return {a.asname or a.name: (stem, a.name) for a in node.names}


class Support:
    """The test folders' modules, by stem, each read once when a test first names it."""

    def __init__(self, folder: Path) -> None:
        self.paths = {path.stem: path for path in sorted(folder.rglob("*.py"))}
        self.read: dict[str, Module] = {}
        self.summaries: dict[tuple[int, int], tuple[set[str], bool]] = {}

    def summary(
        self, module: Module, owner: ast.ClassDef, node: FunctionNode
    ) -> tuple[set[str], bool]:
        """What one function checks and whether it acts, read once for all its callers."""
        key = (id(node), id(owner))
        if key not in self.summaries:
            self.summaries[key] = (set(), False)  # a helper that calls itself adds nothing
            reading = Reading(self, module, owner)
            local = {
                n.id
                for n in ast.walk(node)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            }
            for item in (*node.decorator_list, *node.body):
                reading.walk(item, local)
            self.summaries[key] = (reading.checks, reading.acts)
        return self.summaries[key]

    def module(self, stem: str) -> Module | None:
        if stem not in self.read and stem in self.paths:
            self.read[stem] = read_module(self.paths[stem].read_bytes())[0]
        return self.read.get(stem)

    def imported(self, module: Module, name: str) -> tuple[Module, str] | None:
        stem, inner = module.imports.get(name, ("", ""))
        # `from tests import support` names a module, not something in one.
        if inner and inner in self.paths:
            stem, inner = inner, ""
        found = self.module(stem)
        return (found, inner) if found else None


def inner(node: ast.expr) -> list[ast.expr] | None:
    """What an expression of literals is made of, or None for anything else."""
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return node.elts
    if isinstance(node, ast.Dict):
        return [part for part in (*node.keys, *node.values) if part]
    if isinstance(node, (ast.UnaryOp, ast.BinOp, ast.Subscript)):
        return [part for part in ast.iter_child_nodes(node) if isinstance(part, ast.expr)]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        return node.args if node.func.id in SHAPES else None
    return None


def named(node: ast.expr) -> set[str]:
    """The constants an expression names."""
    found = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
    found |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    return {name for name in found if CONSTANT_NAME.fullmatch(name)}


class Reading:
    """What one test checks, following the helpers it names."""

    def __init__(self, support: Support, module: Module, owner: ast.ClassDef) -> None:
        self.support = support
        self.checks: set[str] = set()
        self.acts = False  # a call that is not itself a check, which may change a "constant"
        self.module = module
        self.owner = owner

    def method(
        self, module: Module, owner: ast.ClassDef, name: str, seen: frozenset[str] = frozenset()
    ) -> tuple[Module, ast.ClassDef, FunctionNode] | None:
        for node in owner.body:
            if isinstance(node, FunctionNode) and node.name == name:
                return module, owner, node
        for base in owner.bases:
            label = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", "")
            if label in seen:
                continue
            found = self.class_named(module, label)
            if found and (inner := self.method(*found, name, seen | {label})):
                return inner
        return None

    def class_named(self, module: Module, name: str) -> tuple[Module, ast.ClassDef] | None:
        if name in module.classes:
            return module, module.classes[name]
        if found := self.support.imported(module, name):
            other, inner = found
            if inner in other.classes:
                return other, other.classes[inner]
        return None

    def follow(self, module: Module, owner: ast.ClassDef | None, node: FunctionNode) -> None:
        checks, acts = self.support.summary(module, owner or self.owner, node)
        self.checks |= checks
        self.acts |= acts

    def walk(self, node: ast.AST, local: set[str]) -> None:
        if isinstance(node, ast.Assert):
            self.checks.add(self.truth(node.test, local))
        elif isinstance(node, ast.Raise):
            self.checks.add(REAL)
        elif isinstance(node, ast.Call):
            self.call(node, local)
        elif isinstance(node, (ast.Name, ast.Attribute)):
            self.refer(node, local)
        for child in ast.iter_child_nodes(node):
            # The callee was read by `call`.
            if not (isinstance(node, ast.Call) and child is node.func):
                self.walk(child, local)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            self.walk(node.func.value, local)

    def refer(self, node: ast.Name | ast.Attribute, local: set[str]) -> None:
        """A helper named without being called, such as one handed to `addCleanup`."""
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id in {"self", "cls"}:
                if found := self.method(self.module, self.owner, node.attr):
                    self.follow(*found)
                elif node.attr.startswith(("assert", "fail")):
                    self.checks.add(REAL)
        elif node.id not in local and node.id in self.module.functions:
            self.follow(self.module, None, self.module.functions[node.id])

    def call(self, node: ast.Call, local: set[str]) -> None:
        func = node.func
        if any(k.arg == "check" and getattr(k.value, "value", None) is True for k in node.keywords):
            self.checks.add(REAL)
        if isinstance(func, ast.Attribute):
            self.attribute_call(node, func, local)
        elif isinstance(func, ast.Name):
            self.name_call(node, func.id, local)

    def attribute_call(self, node: ast.Call, func: ast.Attribute, local: set[str]) -> None:
        name = func.attr
        on = func.value.id if isinstance(func.value, ast.Name) else ""
        if name in BARE_MOCK:
            self.checks.add(MOCK)
            return
        if on in {"self", "cls"}:
            if found := self.method(self.module, self.owner, name):
                self.follow(*found)
            elif name in COMPARISONS and len(node.args) > 1:
                self.checks.add(self.compared(node.args[0], node.args[1], local))
            elif name in UNARY and node.args:
                kind = self.truth(node.args[0], local)
                # "Nothing was called" is a fact about the absence, which is worth checking.
                self.checks.add(REAL if kind == MOCK and name != "assertTrue" else kind)
            elif CHECKS.match(name) or name not in CASE_METHODS:
                self.checks.add(REAL)
            return
        if name.startswith("assert_"):
            self.checks.add(REAL)
            return
        self.other_call(node, on, name)

    def other_call(self, node: ast.Call, on: str, name: str) -> None:
        self.acts = True
        imported = self.support.imported(self.module, on) if on else None
        if imported and not imported[1] and name in imported[0].functions:
            self.follow(imported[0], None, imported[0].functions[name])
            return
        if on in self.module.imports and not imported:
            self.unknown(node, name)
            return
        # An object of unknown type: every method of that name in this file and in what it imports
        # counts, to be lenient.
        here = [self.support.imported(self.module, local) for local in self.module.imports]
        places = [self.module, *{id(f[0]): f[0] for f in here if f}.values()]
        bodies = [(place, body) for place in places for body in place.methods.get(name, [])]
        for place, body in bodies:
            self.follow(place, None, body)
        if not bodies:
            self.unknown(node, name)

    def unknown(self, node: ast.Call, name: str) -> None:
        handed = any(isinstance(a, ast.Name) and a.id == "self" for a in node.args)
        if handed or CHECKS.match(name):
            self.checks.add(REAL)

    def name_call(self, node: ast.Call, name: str, local: set[str]) -> None:
        if name in SHAPES or (name not in local and hasattr(builtins, name)):
            return
        self.acts = True
        module = self.module
        if name in module.functions:
            self.follow(module, None, module.functions[name])
        elif found := self.class_named(module, name):
            for body in found[1].body:
                if isinstance(body, FunctionNode):
                    self.follow(*found, body)
        else:
            imported = self.support.imported(module, name)
            if imported and imported[1] in imported[0].functions:
                self.follow(imported[0], None, imported[0].functions[imported[1]])
            else:
                self.unknown(node, name)

    def constant(self, node: ast.expr, local: set[str]) -> bool:
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, ast.Name):
            return node.id not in local and bool(CONSTANT_NAME.fullmatch(node.id))
        if isinstance(node, ast.Attribute):
            owner = node.value
            while isinstance(owner, ast.Attribute):
                owner = owner.value
            outside = isinstance(owner, ast.Name) and owner.id not in {"self", "cls", *local}
            return outside and bool(CONSTANT_NAME.fullmatch(node.attr))
        parts = inner(node)
        return parts is not None and all(self.constant(part, local) for part in parts)

    def compared(self, left: ast.expr, right: ast.expr, local: set[str]) -> str:
        for one, other in ((left, right), (right, left)):
            flag = isinstance(one, ast.Attribute) and one.attr == "called"
            if flag and getattr(other, "value", None) is True:
                return MOCK
        both = self.constant(left, local) and self.constant(right, local)
        # Two named constants held against each other is a cross-check between two tables.
        return CONSTANT if both and len(named(left) | named(right)) < 2 else REAL

    def truth(self, node: ast.expr, local: set[str]) -> str:
        if isinstance(node, ast.Attribute) and node.attr in {"called", "call_count"}:
            return MOCK
        if isinstance(node, ast.Compare) and len(node.comparators) == 1:
            return self.compared(node.left, node.comparators[0], local)
        return CONSTANT if self.constant(node, local) else REAL

    def pattern(self) -> str | None:
        if not self.checks:
            return "no-assertion"
        if REAL in self.checks:
            return None
        if MOCK in self.checks:
            return "mock-only"
        return None if self.acts else "constants-only"


def python_tests(tree: ast.Module) -> Iterator[tuple[ast.ClassDef, FunctionNode]]:
    """Each `test*` method of a class outside any function: a planted fixture suite is not ours."""
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop(0)
        if isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, FunctionNode) and child.name.startswith("test"):
                    yield node, child
        if not isinstance(node, FunctionNode):
            pending.extend(ast.iter_child_nodes(node))


def file_findings(folder: Path, root: Path, name: str) -> dict[str, str]:
    support = Support(folder)
    module, tree = read_module((root / name).read_bytes())
    found: dict[str, str] = {}
    for owner, node in python_tests(tree):
        reading = Reading(support, module, owner)
        reading.follow(module, owner, node)
        # A class that tears down by checking is checking every one of its tests.
        if teardown := reading.method(module, owner, "tearDown"):
            reading.follow(*teardown)
        if pattern := reading.pattern():
            found[f"{name}::{owner.name}.{node.name}"] = pattern
    return found


def python_findings(root: Path) -> dict[str, str]:
    """The pattern each Python test breaks, by `path::Class.method`."""
    jobs = [
        (root / test_fitness.PYTHON_SUITES[suite][0], root, name)
        for suite in SUITES["python"]
        for name in test_fitness.test_files(root, suite)
    ]
    found: dict[str, str] = {}
    # Parsing every test file takes half a minute on one core.
    with concurrent.futures.ProcessPoolExecutor() as pool:
        for one in pool.map(file_findings, *zip(*jobs, strict=True), chunksize=8):
            found.update(one)
    return found


# ---------------------------------------------------------------------------- the frontend


def parse_frontend(root: Path, files: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Each test and story in these (name, source) files, read by the TypeScript parser."""
    done = subprocess.run(  # noqa: S603 - our own script
        ["node", str(ROOT / PARSER), str(root)],  # noqa: S607 - node from PATH
        input=json.dumps(files),
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        message = f"{PARSER} failed: {done.stderr.strip()}"
        raise test_fitness.FitnessError(message)
    found: list[dict[str, Any]] = json.loads(done.stdout)
    return found


def frontend_tests(root: Path) -> list[dict[str, Any]]:
    names = [n for suite in SUITES["frontend"] for n in test_fitness.test_files(root, suite)]
    return parse_frontend(root, [(n, (root / n).read_text(encoding="utf-8")) for n in names])


def vitest_listing(root: Path) -> list[list[str]]:
    """Every test Vitest collects, without running one.

    Not the static parse, which leaves `it.each` unexpanded (3,098 names for 4,607 tests).
    """
    done = subprocess.run(
        ["node", "node_modules/vitest/vitest.mjs", "list", "--json", "--staticParse=false"],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        message = f"vitest list failed: {done.stderr.strip()[-2000:]}"
        raise test_fitness.FitnessError(message)
    rows = json.loads(done.stdout[done.stdout.index("[\n") :])
    return [
        [f"{path}::{row['name']}", path]
        for row in rows
        for path in [Path(row["file"]).resolve().relative_to(root).as_posix()]
    ]


# ---------------------------------------------------------------------------- budgets


def inventories(root: Path, kind: str, parsed: list[dict[str, Any]]) -> dict[str, Any]:
    """The tests each suite holds, as [id, module], counted the way the area figures were."""
    if kind == "python":
        return {
            suite: test_fitness.list_tests(root, suite)
            for suite in SUITES[kind]
            if test_fitness.test_files(root, suite)
        }
    stories = [[row["id"], row["file"]] for row in parsed if row["file"].endswith(".stories.tsx")]
    return {"vitest": vitest_listing(root), "storybook": stories}


def git(root: Path, *command: str) -> str | None:
    argv = ["git", *command]
    done = subprocess.run(argv, cwd=root, capture_output=True, text=True, check=False)  # noqa: S603
    return done.stdout if done.returncode == 0 else None


class Test(NamedTuple):
    file: str
    words: frozenset[str]


def words_of(name: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z][a-z]{2,}", name)}


def python_words(name: str, source: bytes | str) -> dict[str, Test]:
    """Each test in a file, with what it is about: its name's words and the names it uses."""
    found = {}
    for owner, node in python_tests(ast.parse(source)):
        used = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
        used |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        used = {u for u in used if not u.startswith("assert") and u not in {"self", "cls"}}
        words = frozenset(words_of(node.name) | used)
        found[f"{name}::{owner.name}.{node.name}"] = Test(name, words)
    return found


def described(
    root: Path, kind: str, files: list[tuple[str, str]], parsed: list[dict[str, Any]] | None = None
) -> dict[str, Test]:
    if kind == "python":
        return {k: v for name, text in files for k, v in python_words(name, text).items()}
    rows = parse_frontend(root, files) if parsed is None else parsed
    return {
        row["id"]: Test(row["file"], frozenset(words_of(row["title"]) | set(row["uses"])))
        for row in rows
    }


def new_tests(root: Path, kind: str, base: str, now: dict[str, Test]) -> dict[str, Test] | None:
    """The tests this change adds, or None when the base cannot be read."""
    merge_base = (git(root, "merge-base", base, "HEAD") or "").strip()
    if not merge_base:
        return None
    changed = git(root, "diff", "--name-only", "--no-renames", merge_base) or ""
    changed += git(root, "ls-files", "--others", "--exclude-standard") or ""
    names = {test.file for test in now.values()} & set(changed.splitlines())
    before = [
        (name, text)
        for name in sorted(names)
        if (text := git(root, "show", f"{merge_base}:{name}")) is not None
    ]
    old = described(root, kind, before) if before else {}
    return {test: row for test, row in now.items() if row.file in names and test not in old}


def nearest(new: str, tests: dict[str, Test], area: set[str], limit: int = 3) -> list[str]:
    """The area's tests that share the rarest names with this one.

    A name that more than a quarter of the area uses says nothing about what a test is about.
    """
    often = collections.Counter(w for name in area for w in tests[name].words)
    rare = {w for w, uses in often.items() if uses <= max(2, len(area) // 4)}
    scored = []
    for name in area - {new}:
        shared = tests[new].words & tests[name].words & rare
        # One shared name is chance more often than not.
        if len(shared) > 1:
            score = sum(math.log((len(area) + 1) / often[w]) for w in shared)
            scored.append((-score, name))
    return [name for _, name in sorted(scored)[:limit]]


def area_of(areas: list[dict[str, Any]], file: str) -> str:
    for suite in test_fitness.SUITES:
        claimed = test_fitness.owners(areas, suite, file)
        inside = file.startswith(test_fitness.PYTHON_SUITES.get(suite, ("frontend",))[0])
        if claimed and inside:
            return claimed[0]
    return ""


def over_count(root: Path, kind: str, base: str, parsed: list[dict[str, Any]]) -> list[str]:
    areas = test_fitness.load_areas(root)
    test_fitness.check_membership(root, areas)
    suites = inventories(root, kind, parsed)
    grouped, orphans = test_fitness.by_area(areas, {"tests": suites})
    if orphans:
        message = f"tests with no single area: {', '.join(orphans)}"
        raise test_fitness.FitnessError(message)
    over = {
        area["area"]: (len(grouped.get(area["area"], [])), area["baseline"]["tests"])
        for area in areas
        if area["suite"] in SUITES[kind]
        and len(grouped.get(area["area"], [])) > area["baseline"]["tests"]
    }
    if not over:
        return []
    names = [n for suite in SUITES[kind] for n in test_fitness.test_files(root, suite)]
    files = [(n, (root / n).read_text(encoding="utf-8")) for n in names]
    now = described(root, kind, files, parsed if kind == "frontend" else None)
    added = new_tests(root, kind, base, now) if base else None
    said = []
    for area, (have, budget) in sorted(over.items()):
        said.append(
            f"{area} has {have} tests; its budget is {budget}."
            " Merge, adjust or remove tests in this area before adding one."
        )
        inside = {name for name, test in now.items() if area_of(areas, test.file) == area}
        if added is None:
            said.append("  Pass --base REF to list the new tests and the ones they overlap.")
            continue
        mine = sorted(inside & set(added))
        for name in mine[:10]:
            said.append(f"  new: {name}")
            old = nearest(name, now, inside - set(added) | {name})
            said += [f"    overlaps: {other}" for other in old]
            said += [] if old else [f"    no close one by name; read {now[name].file}"]
        if len(mine) > 10:
            said.append(f"  … {len(mine) - 10} more new tests")
    return said


# ---------------------------------------------------------------------------- exceptions


def before_the_check(listed: dict[str, Any]) -> list[str]:
    """Every listed test. The file groups them by area so two cleanups edit different lines."""
    return [test for tests in listed["before_the_check"].values() for test in tests]


def unlisted(root: Path, kind: str, base: str, found: dict[str, str]) -> list[str]:
    path = EXCEPTIONS[kind]
    empty: dict[str, Any] = {"before_the_check": {}, "reasons": {}}
    listed = test_fitness.read_json(root / path, empty)
    before, reasons = before_the_check(listed), listed["reasons"]
    said = [
        f"{test}: {PATTERNS[pattern]}. Check what a reader gets, or give it a line under"
        f" reasons in {path}."
        for test, pattern in sorted(found.items())
        if test not in before and not str(reasons.get(test, "")).strip()
    ]
    said += [
        f"{test}: this entry in {path} no longer applies. Remove it."
        for test in sorted({*before, *reasons} - set(found))
    ]
    text = git(root, "show", f"{base}:{path}") if base else None
    if text is not None:
        said += [
            f"{test}: added to before_the_check in {path}. That list only shrinks; the test"
            " needs its own line under reasons."
            for test in sorted(set(before) - set(before_the_check(json.loads(text))))
        ]
    said += [
        f"{test}: a reason in {path} is one line."
        for test, reason in sorted(reasons.items())
        if "\n" in str(reason).strip()
    ]
    return said


def check(root: Path, kind: str, base: str) -> int:
    if kind == "python":
        parsed: list[dict[str, Any]] = []
        found = python_findings(root)
    else:
        parsed = frontend_tests(root)
        found = {row["id"]: row["pattern"] for row in parsed if row["pattern"]}
    said = unlisted(root, kind, base, found) + over_count(root, kind, base, parsed)
    if said:
        print("\n".join(said))
    return 1 if said else 0


# ---------------------------------------------------------------------------- time


def over_time(
    measured: dict[str, float], budgets: dict[str, float]
) -> list[tuple[str, float, float]]:
    """Areas over their CPU time, as (area, measured, limit).

    The figures were recorded on another machine, so each area is held against how much slower
    this run's middle area is, and that middle is held under `CEILING`.
    """
    ratios = {area: seconds / budgets[area] for area, seconds in measured.items()}
    if not ratios:
        return []
    machine = min(max(statistics.median(ratios.values()), 1.0), CEILING / MARGIN)
    return [
        (area, measured[area], round(budgets[area] * machine * MARGIN, 1))
        for area, ratio in sorted(ratios.items())
        if ratio > machine * MARGIN
    ]


def time_command(root: Path, folder: str, *, strict: bool) -> int:
    areas = test_fitness.load_areas(root)
    run = test_fitness.load_run(root, folder, with_lines=False)
    rows = test_fitness.figures(areas, run, 2.0)
    budgets = {
        a["area"]: a["baseline"]["cpu_seconds"] for a in areas if "cpu_seconds" in a["baseline"]
    }
    measured = {
        area: row["cpu_seconds"]
        for area, row in rows.items()
        if area in budgets and "cpu_seconds" in row
    }
    over = over_time(measured, budgets)
    for area, seconds, limit in over:
        print(
            f"{'' if strict else 'warning: '}{area} took {seconds}s of CPU; its budget"
            f" allows {limit}s on this machine. Merge, adjust or remove tests in this area."
        )
        for slow in rows[area]["slowest"]:
            print(f"  {slow['seconds']:7.2f}s  {slow['test']}")
    return 1 if over and strict else 0


def main(argv: list[str] | None = None) -> int:
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    top.add_argument("--root", type=Path, default=ROOT)
    commands = top.add_subparsers(dest="command", required=True)
    for kind in SUITES:
        one = commands.add_parser(kind, help=f"check the {kind} tests")
        one.add_argument("--base", default="", help="the commit the change starts from")
    one = commands.add_parser("time", help="compare a measured run's CPU time")
    one.add_argument("--from", dest="source", default=".test-fitness")
    one.add_argument("--strict", action="store_true", help="fail rather than warn")
    args = top.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "time":
            return time_command(root, args.source, strict=args.strict)
        return check(root, args.command, args.base)
    except test_fitness.FitnessError as error:
        print(f"test_guard: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
