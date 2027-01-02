#!/usr/bin/env python3
"""Stop new empty tests, and areas that outgrow their budget.

    python3 scripts/test_guard.py python [--base REF]
    python3 scripts/test_guard.py frontend [--base REF]
    python3 scripts/test_guard.py time --from DIR [--strict]

`python` and `frontend` fail on a test with no assertion, one that only compares constants, or one
that only checks that a mock was called, and on an area with more tests than the `tests` figure in
`scripts/fitness/<area>.json`. `--base` names the commit the change starts from: it says which
tests are new, holds the exception list to shrinking, and prints each figure that moved. `time`
compares the CPU a `test_fitness.py measure` run saw with the `cpu_seconds` figures, and only warns
without `--strict`.

The patterns are read from the source of the tests unittest lists. "No assertion" is said only when
every call in the test and its hooks is understood: followed into test source, or known to be
plain (product code, the standard library, a method of a built-in type). Any other call lets the
test through, because a false refusal costs more than a miss.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import collections
import concurrent.futures
import datetime as dt
import functools
import http.client
import io
import json
import logging
import math
import queue
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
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

REAL, CONSTANT, LITERAL, MOCK = "real", "constant", "literal", "mock"
# `assert_called_once` counts the calls, which is let through like `call_count == 1`.
BARE_MOCK = frozenset({"assert_called", "assert_awaited"})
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

# Methods that cannot assert, on whatever object: those of the built-in and common library types.
PLAIN_METHODS = frozenset(
    name
    for kind in (
        str,
        bytes,
        bytearray,
        list,
        dict,
        set,
        tuple,
        int,
        float,
        Path,
        threading.Thread,
        threading.Event,
        threading.Condition,
        io.StringIO,
        io.BytesIO,
        re.Pattern,
        re.Match,
        dt.datetime,
        dt.timedelta,
        subprocess.Popen,
        socket.socket,
        queue.Queue,
        collections.deque,
        collections.Counter,
        tempfile.TemporaryDirectory,
        logging.Logger,
        http.client.HTTPConnection,
        http.client.HTTPResponse,
        argparse.ArgumentParser,
        unittest.mock.MagicMock,
    )
    for name in dir(kind)
) | {"acquire", "release"}
PRODUCT = ("compass", "scripts", ".claude/skills")
SETUP_HOOKS = ("setUp", "asyncSetUp", "setUpClass")
TEARDOWN_HOOKS = ("tearDown", "asyncTearDown", "tearDownClass")

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


class Module(NamedTuple):
    path: str
    functions: dict[str, FunctionNode]
    classes: dict[str, ast.ClassDef]
    methods: dict[str, list[FunctionNode]]
    imports: dict[str, tuple[str, str, str]]  # local name -> (module stem, name in it, module)
    computed: set[str]  # names assigned from a call, which are no constants


def read_module(source: bytes | str, path: str = "") -> tuple[Module, ast.Module]:
    tree = ast.parse(source)
    found = Module(path, {}, {}, collections.defaultdict(list), {}, set())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found.imports.update(imported_names(node))
        elif isinstance(node, ast.ClassDef):
            found.classes.setdefault(node.name, node)
            for child in node.body:
                if isinstance(child, FunctionNode):
                    found.methods[child.name].append(child)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value and calls(node.value):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            found.computed.update(t.id for t in targets if isinstance(t, ast.Name))
    for node in tree.body:
        if isinstance(node, FunctionNode):
            found.functions[node.name] = node
    return found, tree


def calls(node: ast.expr) -> bool:
    """Whether a value is worked out by a call, other than one that only reshapes literals."""
    return any(
        isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id in SHAPES)
        for n in ast.walk(node)
    )


def imported_names(node: ast.Import | ast.ImportFrom) -> dict[str, tuple[str, str, str]]:
    if isinstance(node, ast.Import):
        return {
            a.asname or a.name.split(".", 1)[0]: (a.name.rsplit(".", 1)[-1], "", a.name)
            for a in node.names
        }
    module = node.module or ""
    stem = module.rsplit(".", 1)[-1]
    return {a.asname or a.name: (stem, a.name, module) for a in node.names}


class Product(NamedTuple):
    stems: frozenset[str]  # the shipped and tool modules, which hold no assertion of a test
    names: frozenset[str]  # every function and method they define


@functools.cache
def product_index(root: Path) -> Product:
    stems, names = set(), set()
    for folder in PRODUCT:
        for path in (root / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            stems |= {path.stem, path.parent.name}
            names |= {
                n.name
                for n in ast.walk(ast.parse(path.read_bytes()))
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            }
    return Product(frozenset(stems), frozenset(names))


class Summary(NamedTuple):
    checks: set[str]
    acts: bool
    opaque: bool  # a call that could assert and cannot be read


class Support:
    """The test folders' modules, by stem, each read once when a test first names it."""

    def __init__(self, folder: Path, root: Path) -> None:
        self.root = root
        self.product = product_index(root)
        self.paths = {path.stem: path for path in sorted(folder.rglob("*.py"))}
        self.read: dict[str, Module] = {}
        self.summaries: dict[tuple[int, int], Summary] = {}
        # The class a test runs as, whose `self.` calls are looked up from its own file.
        self.homes: dict[int, Module] = {}

    def summary(self, module: Module, owner: ast.ClassDef, node: FunctionNode) -> Summary:
        """What one function checks and whether it acts, read once for all its callers."""
        key = (id(node), id(owner))
        if key not in self.summaries:
            # A helper that calls itself adds nothing.
            self.summaries[key] = Summary(set(), acts=False, opaque=False)
            reading = Reading(self, module, owner)
            reading.home = self.homes.get(id(owner), module)
            reading.nested = {n.name for n in ast.walk(node) if isinstance(n, FunctionNode)}
            local = {
                n.id
                for n in ast.walk(node)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            }
            reading.literals = literal_locals(node)
            for item in (*node.decorator_list, *node.body):
                reading.walk(item, local)
            self.summaries[key] = Summary(reading.checks, reading.acts, reading.opaque)
        return self.summaries[key]

    def module(self, stem: str) -> Module | None:
        if stem not in self.read and stem in self.paths:
            path = self.paths[stem]
            name = path.relative_to(self.root).as_posix()
            self.read[stem] = read_module(path.read_bytes(), name)[0]
        return self.read.get(stem)

    def imported(self, module: Module, name: str) -> tuple[Module, str] | None:
        stem, inner, _ = module.imports.get(name, ("", "", ""))
        # `from tests import support` names a module, not something in one.
        if inner and inner in self.paths:
            stem, inner = inner, ""
        found = self.module(stem)
        return (found, inner) if found else None

    def reachable(self, module: Module) -> list[Module]:
        """This module and every test module it imports, however indirectly."""
        found = {id(module): module}
        pending = [module]
        while pending:
            here = pending.pop()
            for name in here.imports:
                if (other := self.imported(here, name)) and id(other[0]) not in found:
                    found[id(other[0])] = other[0]
                    pending.append(other[0])
        return list(found.values())

    def plain_import(self, module: Module, name: str) -> bool:
        """Whether an imported name is the standard library's or the product's."""
        stem, inner, full = module.imports[name]
        top = full.split(".", 1)[0]
        return top in sys.stdlib_module_names or bool({top, stem, inner} & self.product.stems)


def literal_locals(node: FunctionNode) -> set[str]:
    """The names a function gives one written value and never changes."""
    stores = collections.Counter(
        n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    )
    shared = {
        name
        for n in ast.walk(node)
        if isinstance(n, (ast.Nonlocal, ast.Global))
        for name in n.names
    }
    return {
        t.id
        for n in ast.walk(node)
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
        for t in n.targets
        if isinstance(t, ast.Name) and stores[t.id] == 1 and t.id not in shared
    }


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
        self.opaque = False
        self.module = module
        self.owner = owner
        self.home = module  # where `owner` is written
        self.nested: set[str] = set()
        self.literals: set[str] = set()

    def method(
        self, module: Module, owner: ast.ClassDef, name: str, seen: frozenset[str] = frozenset()
    ) -> tuple[Module, ast.ClassDef, FunctionNode] | None:
        for node in owner.body:
            if isinstance(node, FunctionNode) and node.name == name:
                return module, owner, node
        for base in owner.bases:
            found = self.base_class(module, base)
            if found and found[1].name not in seen:
                inner = self.method(*found, name, seen | {found[1].name})
                if inner:
                    return inner
        return None

    def base_class(self, module: Module, base: ast.expr) -> tuple[Module, ast.ClassDef] | None:
        if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
            found = self.support.imported(module, base.value.id)
            if found and base.attr in found[0].classes:
                return found[0], found[0].classes[base.attr]
            return None
        return self.class_named(module, base.id) if isinstance(base, ast.Name) else None

    def class_named(self, module: Module, name: str) -> tuple[Module, ast.ClassDef] | None:
        if name in module.classes:
            return module, module.classes[name]
        if found := self.support.imported(module, name):
            other, inner = found
            if inner in other.classes:
                return other, other.classes[inner]
        return None

    def mine(self, name: str) -> tuple[Module, ast.ClassDef, FunctionNode] | None:
        """The method `self.name` is, on the class the test runs as."""
        return self.method(self.home, self.owner, name)

    def follow(self, module: Module, owner: ast.ClassDef | None, node: FunctionNode) -> None:
        """Read a function. With no `owner` it runs as this one does."""
        if owner:
            self.support.homes.setdefault(id(owner), module)
        found = self.support.summary(module, owner or self.owner, node)
        self.checks |= found.checks
        self.acts |= found.acts
        self.opaque |= found.opaque

    def hooks(self) -> None:
        """A teardown that checks is checking every test; a setup that can only clears them of
        having no assertion."""
        for name in TEARDOWN_HOOKS:
            if found := self.mine(name):
                self.follow(found[0], None, found[2])
        for name in SETUP_HOOKS:
            if found := self.mine(name):
                setup = self.support.summary(found[0], self.owner, found[2])
                self.opaque |= setup.opaque or bool(setup.checks)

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
                if found := self.mine(node.attr):
                    self.follow(found[0], None, found[2])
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
        else:
            self.opaque = True

    def attribute_call(self, node: ast.Call, func: ast.Attribute, local: set[str]) -> None:
        name = func.attr
        on = func.value.id if isinstance(func.value, ast.Name) else ""
        if name in BARE_MOCK:
            self.checks.add(MOCK)
            return
        if on in {"self", "cls"}:
            self.own_call(node, name, local)
            return
        if name.startswith("assert_"):
            self.checks.add(REAL)
            return
        self.acts = True
        imported = self.support.imported(self.module, on) if on else None
        if imported and not imported[1] and name in imported[0].functions:
            self.follow(imported[0], None, imported[0].functions[name])
            return
        root = func.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and root.id in self.module.imports and not imported:
            if CHECKS.match(name) or not self.support.plain_import(self.module, root.id):
                self.unknown(node, name)
            return
        self.by_name(node, name)

    def own_call(self, node: ast.Call, name: str, local: set[str]) -> None:
        if found := self.mine(name):
            self.follow(found[0], None, found[2])
        elif name in COMPARISONS and len(node.args) > 1:
            self.checks.add(self.compared(node.args[0], node.args[1], local))
        elif name in UNARY and node.args:
            kind = self.truth(node.args[0], local)
            # "Nothing was called" is a fact about the absence, which is worth checking.
            self.checks.add(REAL if kind == MOCK and name != "assertTrue" else kind)
        elif CHECKS.match(name) or name not in CASE_METHODS:
            self.checks.add(REAL)

    def by_name(self, node: ast.Call, name: str) -> None:
        """A method of an object of unknown type: every test function of that name that this file
        can reach counts, to be lenient."""
        bodies = [
            self.support.summary(place, self.owner, body)
            for place in self.support.reachable(self.module)
            for body in (*place.methods.get(name, []), place.functions.get(name))
            if body
        ]
        shared = name in PLAIN_METHODS or name in self.support.product.names
        for found in bodies:
            self.acts |= found.acts
            if not shared:
                self.checks |= found.checks
                self.opaque |= found.opaque
            # It may be the shipped one, so this only says the test is not surely empty.
            elif found.checks or found.opaque:
                self.opaque = True
        if CHECKS.match(name) and not bodies:
            self.checks.add(REAL)
        elif not bodies and not shared:
            self.unknown(node, name)

    def unknown(self, node: ast.Call, name: str) -> None:
        handed = any(isinstance(a, ast.Name) and a.id == "self" for a in node.args)
        if handed or CHECKS.match(name):
            self.checks.add(REAL)
        else:
            self.opaque = True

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
        elif (imported := self.support.imported(module, name)) and imported[1] in imported[
            0
        ].functions:
            self.follow(imported[0], None, imported[0].functions[imported[1]])
        elif name in self.nested:
            return  # its body is walked where it is written
        elif name not in module.imports or not self.support.plain_import(module, name):
            self.unknown(node, name)

    def computed(self, name: str) -> bool:
        if name in self.module.computed:
            return True
        found = self.support.imported(self.module, name)
        return bool(found and found[1] in found[0].computed)

    def constant(self, node: ast.expr, local: set[str]) -> bool:
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, ast.Attribute):
            return self.constant_of(node, local)
        if not isinstance(node, ast.Name):
            parts = inner(node)
            return parts is not None and all(self.constant(part, local) for part in parts)
        if node.id in local:
            return node.id in self.literals
        return bool(CONSTANT_NAME.fullmatch(node.id)) and not self.computed(node.id)

    def constant_of(self, node: ast.Attribute, local: set[str]) -> bool:
        owner = node.value
        while isinstance(owner, ast.Attribute):
            owner = owner.value
        if not isinstance(owner, ast.Name) or owner.id in {"self", "cls", *local}:
            return False
        found = self.support.imported(self.module, owner.id)
        if found and node.attr in found[0].computed:
            return False
        return bool(CONSTANT_NAME.fullmatch(node.attr))

    def literal(self, node: ast.expr) -> bool:
        """Whether a value is written out here, with no name anything else could change."""
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, ast.Name):
            return node.id in self.literals
        parts = inner(node)
        return parts is not None and all(self.literal(part) for part in parts)

    def compared(self, left: ast.expr, right: ast.expr, local: set[str]) -> str:
        for one, other in ((left, right), (right, left)):
            flag = isinstance(one, ast.Attribute) and one.attr == "called"
            if flag and getattr(other, "value", None) is True:
                return MOCK
        if not (self.constant(left, local) and self.constant(right, local)):
            return REAL
        if self.literal(left) and self.literal(right):
            return LITERAL
        # Two named constants held against each other is a cross-check between two tables.
        return CONSTANT if len(named(left) | named(right)) < 2 else REAL

    def truth(self, node: ast.expr, local: set[str]) -> str:
        if isinstance(node, ast.Attribute) and node.attr in {"called", "call_count"}:
            return MOCK
        if isinstance(node, ast.Compare) and len(node.comparators) == 1:
            return self.compared(node.left, node.comparators[0], local)
        if self.literal(node):
            return LITERAL
        return CONSTANT if self.constant(node, local) else REAL

    def pattern(self) -> str | None:
        if not self.checks:
            return None if self.opaque else "no-assertion"
        if REAL in self.checks:
            return None
        if MOCK in self.checks:
            return "mock-only"
        # An action may change what a named constant holds, and never what is written out.
        return None if CONSTANT in self.checks and self.acts else "constants-only"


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


def case_file(suite: str, module: str) -> str:
    """The repository file of a dotted module name in a listed test id."""
    top = test_fitness.PYTHON_SUITES[suite][1]
    return (Path(top) / f"{module.replace('.', '/')}.py").as_posix()


Cases = list[tuple[str, str]]


def listed_cases(root: Path, suites: dict[str, list[list[str]]]) -> dict[str, Cases]:
    """Each listed test as (class, method), by the file its class is in.

    A class made while the tests load is in no file, and is not judged.
    """
    found: dict[str, Cases] = collections.defaultdict(list)
    for suite, tests in suites.items():
        for test, _ in tests:
            parts = test.split(".")
            for cut in range(len(parts) - 2, 0, -1):
                name = case_file(suite, ".".join(parts[:cut]))
                if (root / name).is_file():
                    found[name].append((parts[-2], parts[-1]))
                    break
    return found


def read_cases(
    support: Support, name: str, cases: list[tuple[str, str]] | None
) -> Iterator[tuple[str, Reading, tuple[Module, ast.ClassDef, FunctionNode]]]:
    """Each case of a file, by its listed class, with the body it runs."""
    module, tree = read_module((support.root / name).read_bytes(), name)
    for cls, method in cases or [(owner.name, node.name) for owner, node in python_tests(tree)]:
        if owner := module.classes.get(cls):
            reading = Reading(support, module, owner)
            if body := reading.method(module, owner, method):
                yield f"{name}::{cls}.{method}", reading, body


def file_patterns(
    folder: Path, root: Path, name: str, cases: Cases | None = None
) -> dict[str, set[str | None]]:
    """The patterns seen for each body, by where it is written: many classes may run one."""
    found: dict[str, set[str | None]] = collections.defaultdict(set)
    for _, reading, (module, owner, node) in read_cases(Support(folder, root), name, cases):
        reading.support.homes.setdefault(id(reading.owner), reading.module)
        reading.follow(module, None, node)
        reading.hooks()
        found[f"{module.path}::{owner.name}.{node.name}"].add(reading.pattern())
    return found


def broken(found: dict[str, set[str | None]]) -> dict[str, str]:
    """A body that does better in one of the classes that run it is not empty."""
    return {test: min(p for p in seen if p) for test, seen in found.items() if None not in seen}


def file_findings(folder: Path, root: Path, name: str) -> dict[str, str]:
    """One file's findings, for looking at it on its own."""
    return broken(file_patterns(folder, root, name))


def python_listing(root: Path) -> dict[str, list[list[str]]]:
    return {
        suite: test_fitness.list_tests(root, suite)
        for suite in SUITES["python"]
        if test_fitness.test_files(root, suite)
    }


def python_findings(root: Path, listing: dict[str, Any] | None = None) -> dict[str, str]:
    """The pattern each Python test unittest lists breaks, by `path::Class.method`."""
    cases = listed_cases(root, listing or python_listing(root))
    folders = [test_fitness.PYTHON_SUITES[suite][0] for suite in SUITES["python"]]
    jobs = [
        (root / folder, root, name, rows)
        for name, rows in sorted(cases.items())
        for folder in folders
        if name.startswith(f"{folder}/")
    ]
    found: dict[str, set[str | None]] = collections.defaultdict(set)
    # Parsing every test file takes half a minute on one core.
    with concurrent.futures.ProcessPoolExecutor() as pool:
        for one in pool.map(file_patterns, *zip(*jobs, strict=True), chunksize=8):
            for test, patterns in one.items():
                found[test] |= patterns
    return broken(found)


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


def inventories(root: Path, parsed: list[dict[str, Any]]) -> dict[str, Any]:
    """The frontend's tests, as [id, module], counted the way the area figures were."""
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


def about(node: FunctionNode) -> frozenset[str]:
    used = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
    used |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    used = {u for u in used if not u.startswith("assert") and u not in {"self", "cls"}}
    return frozenset(words_of(node.name) | used)


def python_described(root: Path, listing: dict[str, Any]) -> dict[str, Test]:
    """Each listed case with what it is about: its name's words and the names its body uses."""
    found = {}
    for name, cases in listed_cases(root, listing).items():
        folder = next(f for f, _ in test_fitness.PYTHON_SUITES.values() if name.startswith(f))
        for test, _, (_, _, node) in read_cases(Support(root / folder, root), name, cases):
            found[test] = Test(name, about(node))
    return found


def frontend_described(rows: list[dict[str, Any]]) -> dict[str, Test]:
    return {
        row["id"]: Test(row["file"], frozenset(words_of(row["title"]) | set(row["uses"])))
        for row in rows
    }


def merge_base_of(root: Path, base: str) -> str:
    """Where the change starts from, or "" when no base is named. A base that cannot be read
    is refused, or the lists that only shrink would grow in silence."""
    if not base:
        return ""
    found = (git(root, "merge-base", base, "HEAD") or "").strip()
    if not found:
        message = (
            f"cannot read the base {base}; fetch it with `git fetch origin {base}`"
            " (add --unshallow in a shallow clone)"
        )
        raise test_fitness.FitnessError(message)
    return found


def new_tests(root: Path, kind: str, base: str, now: dict[str, Test]) -> dict[str, Test]:
    """The tests this change adds."""
    changed = git(root, "diff", "--name-only", "--no-renames", base) or ""
    changed += git(root, "ls-files", "--others", "--exclude-standard") or ""
    names = {test.file for test in now.values()} & set(changed.splitlines())
    before = {n: t for n in sorted(names) if (t := git(root, "show", f"{base}:{n}")) is not None}
    mine = {test: row for test, row in now.items() if row.file in names}
    if kind == "frontend":
        old = frontend_described(parse_frontend(root, list(before.items()))) if before else {}
        return {test: row for test, row in mine.items() if test not in old}
    trees = {n: ast.parse(t) for n, t in before.items()}
    old_classes = {
        f"{n}::{node.name}"
        for n, tree in trees.items()
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }
    written = {
        n: {f"{n}::{owner.name}.{node.name}" for owner, node in python_tests(tree)}
        for n, tree in trees.items()
    }
    here = {
        f"{n}::{owner.name}.{node.name}"
        for n in names
        for owner, node in python_tests(ast.parse((root / n).read_bytes()))
    }
    # New: a case of a new class, or a method written into a class that did not have it.
    return {
        test: row
        for test, row in mine.items()
        if test.rsplit(".", 1)[0] not in old_classes
        or (test in here and test not in written.get(row.file, set()))
    }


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


NO_REASON = (
    "with no new reason. Merge, adjust or remove tests first. If a big feature needs them,"
    ' say why in one line under "raised" in its area file.'
)


def load_areas(root: Path) -> list[dict[str, Any]]:
    areas = test_fitness.load_areas(root)
    for area in areas:
        if "tests" not in area.get("baseline", {}):
            message = f"{test_fitness.AREAS}/{area['area']}.json has no baseline tests figure"
            raise test_fitness.FitnessError(message)
    return areas


def reason(area: dict[str, Any]) -> str:
    """Why an area's figure went up, when its file says so in one line."""
    why = area.get("raised")
    return why.strip() if isinstance(why, str) and "\n" not in why.strip() else ""


def hidden_raises(
    kind: str, before: dict[str, tuple[str, int]], areas: list[dict[str, Any]]
) -> list[str]:
    """Areas with no old figure of their own, such as a renamed one, in a suite whose total rose."""
    refused = []
    for area in areas:
        suite = area["suite"]
        if area["area"] in before or suite not in SUITES[kind] or reason(area):
            continue
        was = sum(tests for its, tests in before.values() if its == suite)
        is_now = sum(a["baseline"]["tests"] for a in areas if a["suite"] == suite)
        if before and is_now > was:
            text = f"a new area, and the {suite} figures went up from {was} to {is_now}"
            refused.append(f"{area['area']}: {text} {NO_REASON}")
    return refused


def moved(
    root: Path, kind: str, base: str, areas: list[dict[str, Any]]
) -> tuple[list[str], list[str]]:
    """The refusals for figures raised without a reason, and what else moved since the base."""
    names = git(root, "ls-tree", "--name-only", base, f"{test_fitness.AREAS}/") or ""
    now = {area["area"]: area for area in areas}
    refused: list[str] = []
    said: list[str] = []
    before: dict[str, tuple[str, int]] = {}
    for name in names.splitlines():
        if Path(name).name == test_fitness.TOTALS or not name.endswith(".json"):
            continue
        old = json.loads(git(root, "show", f"{base}:{name}") or "{}")
        if old.get("suite") not in SUITES[kind]:
            continue
        area, new = old["area"], now.get(old["area"])
        before[area] = (old["suite"], old["baseline"]["tests"])
        if new is None:
            said.append(f"{area}: its area file is gone")
            continue
        was, is_now = old["baseline"]["tests"], new["baseline"]["tests"]
        if is_now > was:
            # A big feature may need more tests than its area holds (owner, 2027-01-02).
            why = reason(new)
            text = f"{area}: its figure went up from {was} to {is_now}"
            if why and why != reason(old):
                said.append(f"{text}. {why}")
            else:
                refused.append(f"{text} {NO_REASON}")
        if (old["suite"], old["modules"]) != (new["suite"], new["modules"]):
            said.append(f"{area}: what it claims changed")
    refused += hidden_raises(kind, before, areas)
    return refused, said


def over_count(
    root: Path, kind: str, base: str, parsed: list[dict[str, Any]], suites: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """The refusals for areas over their figure, and the notes on figures that moved."""
    areas = load_areas(root)
    test_fitness.check_membership(root, areas)
    grouped, orphans = test_fitness.by_area(areas, {"tests": suites})
    if orphans:
        message = f"tests with no single area: {', '.join(orphans)}"
        raise test_fitness.FitnessError(message)
    refused, notes = moved(root, kind, base, areas) if base else ([], [])
    sizes = {
        a["area"]: (len(grouped.get(a["area"], [])), a["baseline"]["tests"])
        for a in areas
        if a["suite"] in SUITES[kind]
    }
    notes += [
        f"{area} has {have} tests; lower its figure to {have}"
        for area, (have, budget) in sorted(sizes.items())
        if have < budget
    ]
    over = {area: (have, budget) for area, (have, budget) in sizes.items() if have > budget}
    if not over:
        return refused, notes
    now = python_described(root, suites) if kind == "python" else frontend_described(parsed)
    added = new_tests(root, kind, base, now) if base else None
    said = refused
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
    return said, notes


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
    # Absent at a readable base is a list this change starts.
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
    base = merge_base_of(root, base)
    if kind == "python":
        parsed: list[dict[str, Any]] = []
        suites = python_listing(root)
        found = python_findings(root, suites)
    else:
        parsed = frontend_tests(root)
        suites = inventories(root, parsed)
        found = {row["id"]: row["pattern"] for row in parsed if row["pattern"]}
    said = unlisted(root, kind, base, found)
    over, notes = over_count(root, kind, base, parsed, suites)
    said += over
    if said or notes:
        print("\n".join(said + notes))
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
    areas = load_areas(root)
    run = test_fitness.load_run(root, folder, with_lines=False)
    listed = [t for s in SUITES["python"] for t, _ in run["tests"].get(s, [])]
    unrecorded = sorted(set(listed) - set(run["times"]))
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
    incomplete = not listed or bool(unrecorded)
    if incomplete:
        print(
            f"{'' if strict else 'warning: '}{len(unrecorded)} of {len(listed)} Python tests"
            " have no recorded time, so the CPU check is incomplete."
        )
        for test in unrecorded[:5]:
            print(f"  {test}")
    grouped, _ = test_fitness.by_area(areas, run)
    for area, seconds, limit in over:
        print(
            f"{'' if strict else 'warning: '}{area} took {seconds}s of CPU; its budget"
            f" allows {limit}s on this machine. Merge, adjust or remove tests in this area."
        )
        cpu = {t: run["times"].get(t, {}).get("cpu", 0.0) for t in grouped[area]}
        for test in sorted(cpu, key=lambda t: (-cpu[t], t))[: test_fitness.SLOWEST]:
            print(f"  {cpu[test]:7.2f}s CPU  {test}")
    return 1 if (over or incomplete) and strict else 0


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
