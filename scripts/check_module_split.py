#!/usr/bin/env python3
"""Show that a split of a runtime module moved every definition unchanged.

    python3 scripts/check_module_split.py --base <commit> <module path>... [--head <ref>]

It takes every top-level definition and constant the named modules had at the base and finds it
among all runtime modules now (every `.py` file under `compass/skills/compass/`, tests excluded):
moved or stayed, unchanged or requalified, or else changed, missing or duplicated. A definition
the base did not have is new. Without `--head` it reads the working tree, untracked files
included. It exits 0 when nothing is changed, missing, duplicated, new or re-exported by the
module it left, 1 when something is, and 2 when it cannot read what it was asked to.

"Unchanged" is an identical syntax tree, so comments and formatting are outside it and
docstrings are inside it. "Requalified" is a tree that differs only in the module a name is
reached through (`helper()` to `other.helper()`, `.config` to `..config`), where the new
spelling names the module that now defines it. An identical tree is still changed when one of
its names now means something else or nothing: a moved body reads its new module's globals.

What counts as a definition:

- A definition is a name in a module, with every module-level statement that binds it, in order.
  So an augmented assignment, a second `def` of the same name, a `del`, and an import that a
  fallback definition replaces all have to travel together.
- A decorator is part of its function or class.
- A definition under `if`, `try`, `with`, `for`, `while` or `match` includes that header, so
  moving it out of the condition changes it.
- Each name of a tuple target is a definition holding the whole statement.
- `__all__` is export metadata, not a definition. Naming a moved name there re-exports it.
- A definition replaced by `name = other.name`, where `other` now defines `name`, is a
  re-export. A constant that already read that way at the base is a definition like any other.

Module-level statements that bind no name are listed, not judged; bare strings are skipped.
Callers in modules that were not named are not compared.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import copy
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

ROOT = Path(__file__).resolve().parents[1]
SKILL = "compass/skills/compass"
# Names every module has for itself: a body that reads one reads a different value once moved.
MODULE_NAMES = frozenset(
    {"__name__", "__file__", "__package__", "__spec__", "__doc__", "__path__", "__loader__"}
)
WRAP = 96

# A module, and a name in it; no name means the module itself.
Target = tuple[str, str | None]
Signature = tuple[tuple[tuple[str, ...], str], ...]
FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


class CheckError(Exception):
    """The check could not read what it was asked to compare."""


@dataclass(frozen=True)
class Statement:
    node: ast.stmt
    context: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ref:
    """One name a definition reaches outside itself, as written and as resolved."""

    spelling: str
    via: str | None
    target: Target | None
    write: bool = False
    imported: bool = False


@dataclass(frozen=True, order=True)
class Imported:
    source: str
    item: str
    type_only: bool


@dataclass
class Module:
    name: str
    path: str
    package: str
    definitions: dict[str, list[Statement]] = field(default_factory=lambda: defaultdict(list))
    imports: dict[str, Target] = field(default_factory=dict)
    type_imports: dict[str, Target] = field(default_factory=dict)
    aliases: dict[str, Target] = field(default_factory=dict)
    stars: list[str] = field(default_factory=list)
    exported: set[str] = field(default_factory=set)
    rebound: set[str] = field(default_factory=set)
    loose: list[Statement] = field(default_factory=list)
    imported: set[Imported] = field(default_factory=set)

    def absolute(self, level: int, module: str | None) -> str:
        if not level:
            return module or ""
        parts = self.package.split(".") if self.package else []
        parts = parts[: len(parts) - (level - 1)]
        return ".".join([*parts, module] if module else parts)


# Reading one module


def leaves(
    body: list[ast.stmt], context: tuple[str, ...] = (), type_only: bool = False
) -> Iterator[tuple[Statement, bool]]:
    """Each simple statement, with the compound headers around it."""
    for node in body:
        blocks: list[tuple[list[ast.stmt], str, bool]] = []
        match node:
            case ast.If():
                test = ast.unparse(node.test)
                checking = type_only or test.endswith("TYPE_CHECKING")
                blocks = [
                    (node.body, f"if {test}", checking),
                    (node.orelse, f"else of if {test}", type_only),
                ]
            case ast.Try() | ast.TryStar():
                blocks = [(node.body, "try", type_only)]
                blocks += [
                    (
                        handler.body,
                        f"except {ast.unparse(handler.type) if handler.type else ''}",
                        type_only,
                    )
                    for handler in node.handlers
                ]
                blocks += [
                    (node.orelse, "else of try", type_only),
                    (node.finalbody, "finally", type_only),
                ]
            case ast.For() | ast.AsyncFor():
                header = f"for {ast.unparse(node.target)} in {ast.unparse(node.iter)}"
                blocks = [
                    (node.body, header, type_only),
                    (node.orelse, f"else of {header}", type_only),
                ]
            case ast.While():
                header = f"while {ast.unparse(node.test)}"
                blocks = [
                    (node.body, header, type_only),
                    (node.orelse, f"else of {header}", type_only),
                ]
            case ast.With() | ast.AsyncWith():
                header = f"with {', '.join(ast.unparse(item) for item in node.items)}"
                blocks = [(node.body, header, type_only)]
            case ast.Match():
                subject = ast.unparse(node.subject)
                blocks = [
                    (
                        case.body,
                        _case_header(subject, case),
                        type_only,
                    )
                    for case in node.cases
                ]
            case _:
                yield Statement(node, context), type_only
        for block, header, checking in blocks:
            yield from leaves(block, (*context, header), checking)


def _case_header(subject: str, case: ast.match_case) -> str:
    guard = f" if {ast.unparse(case.guard)}" if case.guard else ""
    return f"match {subject} case {ast.unparse(case.pattern)}{guard}"


def bound_names(node: ast.stmt) -> list[str]:
    """The names a statement defines, imports aside."""
    targets: list[ast.expr] = []
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return [node.name]
        case ast.Assign():
            targets = node.targets
        case ast.AnnAssign() | ast.AugAssign():
            targets = [node.target]
        case ast.TypeAlias():
            targets = [node.name]
    return list(
        dict.fromkeys(
            found.id
            for target in targets
            for found in ast.walk(target)
            if isinstance(found, ast.Name) and isinstance(found.ctx, ast.Store)
        )
    )


def writes_export_list(node: ast.stmt) -> bool:
    """A statement that builds `__all__`: binding it, or calling one of its methods."""
    match node:
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id="__all__")))):
            return True
    return "__all__" in bound_names(node)


def deleted_names(node: ast.stmt) -> list[str]:
    if not isinstance(node, ast.Delete):
        return []
    return [target.id for target in node.targets if isinstance(target, ast.Name)]


def read_import(module: Module, statement: ast.Import | ast.ImportFrom, type_only: bool) -> None:
    bindings = module.type_imports if type_only else module.imports
    for alias in statement.names:
        shown = (
            f"{alias.name} as {alias.asname}" if alias.asname not in (None, alias.name) else None
        )
        if isinstance(statement, ast.Import):
            module.imported.add(Imported("", shown or alias.name, type_only))
            first = alias.name.partition(".")[0]
            bindings[alias.asname or first] = (alias.name if alias.asname else first, None)
            continue
        source = module.absolute(statement.level, statement.module)
        module.imported.add(Imported(source, shown or alias.name, type_only))
        if alias.name == "*":
            if not type_only:
                module.stars.append(source)
        else:
            bindings[alias.asname or alias.name] = (source, alias.name)


def read_statement(
    module: Module, statement: Statement, type_only: bool, defined: set[str]
) -> None:
    node = statement.node
    if writes_export_list(node):
        module.exported.update(
            found.value
            for found in ast.walk(node)
            if isinstance(found, ast.Constant) and isinstance(found.value, str)
        )
        return
    if isinstance(node, ast.Import | ast.ImportFrom):
        read_import(module, node, type_only)
        names = [alias.asname or alias.name.partition(".")[0] for alias in node.names]
    else:
        names = bound_names(node) or deleted_names(node)
    found = [name for name in names if name in defined]
    for name in found:
        module.definitions[name].append(statement)
    bare_string = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    if not found and not bare_string and not isinstance(node, ast.Import | ast.ImportFrom):
        module.loose.append(statement)


def read_module(name: str, path: str, source: bytes) -> Module:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as error:
        raise CheckError(f"{path} does not parse: {error}") from error
    is_package = Path(path).name == "__init__.py"
    module = Module(name, path, name if is_package else name.rpartition(".")[0])
    statements = list(leaves(tree.body))
    defined = {found for statement, _ in statements for found in bound_names(statement.node)}
    defined.discard("__all__")
    for node in tree.body:
        own = list(leaves([node]))
        binds = any(
            bound_names(statement.node) or isinstance(statement.node, ast.Import | ast.ImportFrom)
            for statement, _ in own
        )
        if own and (own[0][0].node is node or binds):
            for statement, type_only in own:
                read_statement(module, statement, type_only, defined)
        else:
            module.loose.append(Statement(node))
    module.rebound = {
        found for node in ast.walk(tree) if isinstance(node, ast.Global) for found in node.names
    }
    return module


# Resolving names


def scope_names(body: Iterable[ast.AST]) -> tuple[set[str], set[str]]:
    """The names a function or class body binds for itself, and those it declares global."""
    names: set[str] = set()
    declared: set[str] = set()
    pending = list(body)
    while pending:
        node = pending.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                names.add(node.name)
                continue
            case ast.Lambda():
                continue
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                names.update(
                    found.target.id for found in ast.walk(node) if isinstance(found, ast.NamedExpr)
                )
                continue
            case ast.Name(ctx=ast.Store() | ast.Del()):
                names.add(node.id)
            case ast.Global():
                declared.update(node.names)
            case ast.Import() | ast.ImportFrom():
                names.update(alias.asname or alias.name.partition(".")[0] for alias in node.names)
            case ast.ExceptHandler() | ast.MatchAs() | ast.MatchStar() if node.name:
                names.add(node.name)
            case ast.MatchMapping() if node.rest:
                names.add(node.rest)
        pending.extend(ast.iter_child_nodes(node))
    return names - declared, declared


@dataclass(frozen=True)
class Scope:
    names: set[str]
    declared: set[str] = field(default_factory=set)
    is_class: bool = False


def refs(node: ast.AST) -> list[Ref]:
    found: list[Ref] = getattr(node, "_refs", [])
    return found


def mark(node: ast.AST, found: list[Ref]) -> None:
    node._refs = found  # type: ignore[attr-defined]  # noqa: SLF001 - our own annotation


class Normaliser(ast.NodeTransformer):
    """Drop the module each outside name is reached through, and record what it was."""

    def __init__(self, tree: Tree, module: Module) -> None:
        self.tree = tree
        self.module = module
        self.scopes: list[Scope] = []
        self.typed = False

    def annotation(self, node: ast.expr) -> ast.expr:
        """Visit where a name is not read while the code runs, so a type-only import serves."""
        outer, self.typed = self.typed, True
        visited: ast.expr = self.visit(node)
        self.typed = outer
        return visited

    def resolve(self, name: str) -> Target | None:
        return self.tree.resolve(self.module.name, name, typed=self.typed)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        if node.annotation:
            node.annotation = self.annotation(node.annotation)
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        node.annotation = self.annotation(node.annotation)
        node.target = self.visit(node.target)
        if node.value:
            node.value = self.visit(node.value)
        return node

    def visit_TypeAlias(self, node: ast.TypeAlias) -> ast.AST:
        node.name = self.visit(node.name)
        node.value = self.annotation(node.value)
        return node

    def local(self, name: str) -> bool:
        for depth, scope in enumerate(reversed(self.scopes)):
            if name in scope.declared:
                return False
            if name in scope.names and not (depth and scope.is_class):
                return True
        return False

    def inside(self, scope: Scope, nodes: list[ast.stmt]) -> list[ast.stmt]:
        self.scopes.append(scope)
        visited = [self.visit(node) for node in nodes]
        self.scopes.pop()
        return visited

    def function(self, node: FunctionNode) -> FunctionNode:
        node.decorator_list = [self.visit(found) for found in node.decorator_list]
        node.args = self.visit(node.args)
        if node.returns:
            node.returns = self.annotation(node.returns)
        names, declared = scope_names(node.body)
        names |= {found.arg for found in ast.walk(node.args) if isinstance(found, ast.arg)}
        node.body = self.inside(Scope(names, declared), node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self.function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self.function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        node.decorator_list = [self.visit(found) for found in node.decorator_list]
        node.bases = [self.visit(found) for found in node.bases]
        node.keywords = [self.visit(found) for found in node.keywords]
        names, declared = scope_names(node.body)
        node.body = self.inside(Scope(names, declared, is_class=True), node.body)
        return node

    def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
        node.args = self.visit(node.args)
        self.scopes.append(
            Scope({found.arg for found in ast.walk(node.args) if isinstance(found, ast.arg)})
        )
        node.body = self.visit(node.body)
        self.scopes.pop()
        return node

    def comprehension(self, node: ast.expr) -> ast.AST:
        targets = {
            found.id
            for generator in ast.walk(node)
            if isinstance(generator, ast.comprehension)
            for found in ast.walk(generator.target)
            if isinstance(found, ast.Name)
        }
        self.scopes.append(Scope(targets))
        visited = self.generic_visit(node)
        self.scopes.pop()
        return visited

    def visit_ListComp(self, node: ast.ListComp) -> ast.AST:
        return self.comprehension(node)

    def visit_SetComp(self, node: ast.SetComp) -> ast.AST:
        return self.comprehension(node)

    def visit_DictComp(self, node: ast.DictComp) -> ast.AST:
        return self.comprehension(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> ast.AST:
        return self.comprehension(node)

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if not self.local(node.id):
            write = not isinstance(node.ctx, ast.Load)
            via = self.tree.source_of(self.module, node.id)
            mark(node, [Ref(node.id, via, self.resolve(node.id), write)])
        return node

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        chain: list[ast.Attribute] = []
        root: ast.expr = node
        while isinstance(root, ast.Attribute):
            chain.append(root)
            root = root.value
        if not isinstance(root, ast.Name) or self.local(root.id):
            return self.generic_visit(node)
        target = self.resolve(root.id)
        if target is None or target[1] is not None:
            return self.generic_visit(node)
        spelling = root.id
        for position in reversed(range(len(chain))):
            attribute = chain[position]
            spelling = f"{spelling}.{attribute.attr}"
            member = self.tree.follow((target[0], attribute.attr))
            if member[1] is None:
                target = member
                continue
            name = ast.Name(id=attribute.attr, ctx=attribute.ctx)
            write = not isinstance(attribute.ctx, ast.Load)
            mark(name, [Ref(spelling, target[0], member, write)])
            if not position:
                return name
            chain[position - 1].value = name
            return node
        mark(node, [Ref(spelling, target[0], target)])
        return node

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.AST:
        source = self.module.absolute(node.level, node.module)
        written = f"from {'.' * node.level}{node.module or ''} import "
        mark(
            node,
            [
                Ref(
                    written + alias.name + (f" as {alias.asname}" if alias.asname else ""),
                    source,
                    self.tree.follow((source, alias.name)),
                    imported=True,
                )
                for alias in node.names
            ],
        )
        node.module, node.level = None, 0
        return node


class Tree:
    """Every runtime module at one commit, or in the working tree."""

    def __init__(self, sources: dict[str, bytes], before: Tree | None = None) -> None:
        self.modules: dict[str, Module] = {}
        for path, source in sorted(sources.items()):
            name = dotted(path)
            if name in self.modules:
                raise CheckError(f"{path} and {self.modules[name].path} are both module {name}")
            self.modules[name] = read_module(name, path, source)
        self._normalised: dict[tuple[str, str], tuple[Signature, list[ast.stmt]]] = {}
        self.forwarding = self._forwarding()
        if before:
            self._drop_re_exports(before)

    def _forwarding(self) -> dict[tuple[str, str], Target]:
        """The definitions written `name = other.name`, where `other` defines `name`."""
        found: dict[tuple[str, str], Target] = {}
        for module in self.modules.values():
            for name, statements in module.definitions.items():
                node = statements[0].node
                if len(statements) != 1 or not isinstance(node, ast.Assign | ast.AnnAssign):
                    continue
                if bound_names(node) != [name] or not isinstance(
                    node.value, ast.Name | ast.Attribute
                ):
                    continue
                target = self.value_of(module.name, node.value)
                if (
                    target
                    and target[1] == name
                    and target[0] != module.name
                    and target[0] in self.modules
                ):
                    found[module.name, name] = target
        return found

    def _drop_re_exports(self, before: Tree) -> None:
        """A definition that became a forwarding alias is a re-export of what left."""
        for (module, name), target in self.forwarding.items():
            if before.defines(module, name) and (module, name) not in before.forwarding:
                del self.modules[module].definitions[name]
                self.modules[module].aliases[name] = target

    def value_of(self, module: str, node: ast.expr) -> Target | None:
        if isinstance(node, ast.Name):
            return self.resolve(module, node.id)
        if isinstance(node, ast.Attribute):
            owner = self.value_of(module, node.value)
            if owner and owner[1] is None:
                return self.follow((owner[0], node.attr))
        return None

    def resolve(
        self,
        module: str,
        name: str,
        seen: frozenset[Target] = frozenset(),
        *,
        typed: bool = False,
    ) -> Target | None:
        """What a module-level name means: where it is defined, followed through imports.

        An import made only for type checking counts only where `typed` says the name is
        written in an annotation.
        """
        found = self.modules[module]
        if name in found.definitions:
            return (module, name)
        imported = found.imports.get(name) or found.aliases.get(name)
        if typed:
            imported = imported or found.type_imports.get(name)
        if imported:
            return self.follow(imported, seen)
        for star in found.stars:
            if star in self.modules and name in self.modules[star].definitions:
                return (star, name)
        if name in MODULE_NAMES:
            return (module, name)
        return ("builtins", name) if hasattr(builtins, name) else None

    def follow(self, target: Target, seen: frozenset[Target] = frozenset()) -> Target:
        module, name = target
        if name is None:
            return target
        if f"{module}.{name}" in self.modules:
            return (f"{module}.{name}", None)
        if module not in self.modules or target in seen:
            return target
        return self.resolve(module, name, seen | {target}) or target

    def source_of(self, module: Module, name: str) -> str | None:
        """The module a bare name is taken from, as this module writes it."""
        if name in module.definitions:
            return module.name
        imported = (
            module.imports.get(name) or module.aliases.get(name) or module.type_imports.get(name)
        )
        return imported[0] if imported else None

    def is_module(self, module: str, name: str) -> bool:
        target = self.resolve(module, name)
        return target is not None and target[1] is None

    def defines(self, module: str, name: str) -> bool:
        return module in self.modules and name in self.modules[module].definitions

    def normalised(self, module: str, name: str) -> tuple[Signature, list[ast.stmt]]:
        key = (module, name)
        if key not in self._normalised:
            found = self.modules[module]
            nodes: list[ast.stmt] = []
            signature: list[tuple[tuple[str, ...], str]] = []
            for statement in found.definitions[name]:
                node = Normaliser(self, found).visit(copy.deepcopy(statement.node))
                nodes.append(node)
                signature.append((statement.context, ast.dump(node)))
            self._normalised[key] = (tuple(signature), nodes)
        return self._normalised[key]

    def signature(self, module: str, name: str) -> Signature:
        return self.normalised(module, name)[0]

    def label(self, module: str) -> str:
        return self.modules[module].path if module in self.modules else module


def dotted(path: str) -> str:
    return path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


# Comparing the two trees


@dataclass
class Outcome:
    """Where one base definition went."""

    module: str
    name: str
    destinations: list[str]
    reasons: list[str] = field(default_factory=list)
    requalified: list[tuple[str, str]] = field(default_factory=list)

    @property
    def category(self) -> str:
        if not self.destinations:
            return "missing"
        if len(self.destinations) > 1:
            return "duplicated"
        if self.reasons:
            return "changed"
        moved = "stayed" if self.destinations[0] == self.module else "moved"
        return f"{moved}, requalified" if self.requalified else f"{moved} unchanged"


class Comparison:
    def __init__(self, base: Tree, head: Tree, named: list[str]) -> None:
        self.base = base
        self.head = head
        self.named = named
        self.outcomes: list[Outcome] = []
        self.moves: dict[Target, set[str]] = {}
        sources: dict[str, list[str]] = defaultdict(list)
        for module in named:
            for name in base.modules[module].definitions:
                sources[name].append(module)
        for name, modules in sources.items():
            self.outcomes.extend(self.match(name, modules))
        self.outcomes.sort(key=lambda found: (found.module, found.name))
        self.moves = {
            (found.module, found.name): set(found.destinations)
            for found in self.outcomes
            if found.destinations
        }
        for outcome in self.outcomes:
            if len(outcome.destinations) == 1:
                self.verify(outcome)

    def same(self, source: str, destination: str, name: str) -> bool:
        return self.base.signature(source, name) == self.head.signature(destination, name)

    def candidates(self, name: str, sources: list[str]) -> list[str]:
        """The modules whose definition of `name` could be one of the sources."""
        found = [module for module in sources if self.head.defines(module, name)]
        for module in self.head.modules:
            if module in sources or not self.head.defines(module, name):
                continue
            if not self.base.defines(module, name) or (
                self.base.signature(module, name) != self.head.signature(module, name)
                and any(self.same(source, module, name) for source in sources)
            ):
                found.append(module)
        return found

    def match(self, name: str, sources: list[str]) -> list[Outcome]:
        free = self.candidates(name, sources)
        taken: dict[str, str] = {}
        # Identical before edited, and each pass gives a module its own definition first, so two
        # modules that share a name are not paired crosswise.
        for exact, own in ((True, True), (True, False), (False, True), (False, False)):
            for source in sources:
                if source in taken:
                    continue
                for found in [source] if own else list(free):
                    if found in free and (not exact or self.same(source, found, name)):
                        taken[source] = found
                        free.remove(found)
                        break
        outcomes = [
            Outcome(source, name, [taken[source]] if source in taken else []) for source in sources
        ]
        for extra in free:
            # A copy, or the name still defined where it was. Another tree under the same name in
            # a third module is its own definition, and the new-definition pass reports it.
            for outcome in outcomes:
                if outcome.destinations and (
                    extra in sources or self.same(outcome.module, extra, name)
                ):
                    outcome.destinations.append(extra)
                    break
        return outcomes

    def verify(self, outcome: Outcome) -> None:
        source, name, destination = outcome.module, outcome.name, outcome.destinations[0]
        if not self.same(source, destination, name):
            outcome.reasons.append(self.difference(source, destination, name))
            return
        if (
            destination != source
            and self.base.defines(destination, name)
            and self.base.signature(destination, name) != self.head.signature(destination, name)
        ):
            outcome.reasons.append(
                f"replaced a different {name} that {self.head.label(destination)} already had"
            )
        _, before = self.base.normalised(source, name)
        _, after = self.head.normalised(destination, name)
        for old_statement, new_statement in zip(before, after, strict=True):
            walked = zip(ast.walk(old_statement), ast.walk(new_statement), strict=True)
            for old_node, new_node in walked:
                self.compare(outcome, refs(old_node), refs(new_node))
        outcome.reasons = list(dict.fromkeys(outcome.reasons))
        outcome.requalified = list(dict.fromkeys(outcome.requalified))

    def difference(self, source: str, destination: str, name: str) -> str:
        """Tell an edit apart from identical text whose module prefix leads nowhere now."""
        old = self.base.modules[source].definitions[name]
        new = self.head.modules[destination].definitions[name]
        if len(old) == len(new) and all(map(same_statement, old, new)):
            lost = sorted(
                {
                    node.id
                    for statement in old
                    for node in ast.walk(statement.node)
                    if isinstance(node, ast.Name)
                    and self.base.is_module(source, node.id)
                    and not self.head.is_module(destination, node.id)
                }
            )
            if lost:
                where = self.head.label(destination)
                return f"the text is the same, but `{'`, `'.join(lost)}` is not a module in {where}"
        return "the syntax tree differs"

    def compare(self, outcome: Outcome, before: list[Ref], after: list[Ref]) -> None:
        if bool(before) != bool(after):
            if before:
                outcome.reasons.append(f"`{before[0].spelling}` is now a local name")
            else:
                outcome.reasons.append(f"`{after[0].spelling}` was a local name and no longer is")
            return
        for old, new in zip(before, after, strict=True):
            expected = self.relocated(old.target)
            if new.target not in expected:
                outcome.reasons.append(
                    f"`{new.spelling}` now means {self.show(new.target)},"
                    f" not {self.show(min(expected, key=str))}"
                )
                continue
            problem = self.reach(outcome, old, new)
            if problem:
                outcome.reasons.append(problem)
            elif old.spelling != new.spelling:
                outcome.requalified.append((old.spelling, new.spelling))

    def reach(self, outcome: Outcome, old: Ref, new: Ref) -> str | None:
        """Why a spelling that resolves correctly still does not do what it did."""
        if new.target is None or new.target[1] is None:
            return None
        home, name = new.target
        if old.spelling != new.spelling and new.via not in (None, home):
            return f"`{new.spelling}` names {self.head.label(new.via)}, which only imports {name}"
        destination = outcome.destinations[0]
        if new.imported or "." in new.spelling or new.via in (None, destination):
            return None
        if new.write:
            return f"writes {name} through an import, so it rebinds this module's copy"
        by_value_before = "." not in old.spelling and old.via != outcome.module
        if (
            not by_value_before
            and home in self.head.modules
            and name in self.head.modules[home].rebound
        ):
            return f"imports {name} by value, but {self.head.label(home)} rebinds it while it runs"
        return None

    def relocated(self, target: Target | None) -> set[Target | None]:
        if target is None or target[1] is None or target not in self.moves:
            return {target}
        return {(module, target[1]) for module in self.moves[target]}

    def show(self, target: Target | None) -> str:
        if target is None:
            return "nothing"
        module, name = target
        tree = self.head if module in self.head.modules else self.base
        label = tree.label(module)
        return label if name is None else f"{label}:{name}"

    # What is around the definitions

    def new_definitions(self) -> list[tuple[str, str]]:
        used = {(module, found.name) for found in self.outcomes for module in found.destinations}
        return sorted(
            (module.path, name)
            for module in self.head.modules.values()
            for name in module.definitions
            if not self.base.defines(module.name, name) and (module.name, name) not in used
        )

    def leftovers(self) -> list[str]:
        found: list[str] = []
        for outcome in self.outcomes:
            module = self.head.modules.get(outcome.module)
            name = outcome.name
            if module is None or name in module.definitions:
                continue
            how: list[str] = []
            imported = module.imports.get(name) or module.aliases.get(name)
            if imported:
                how.append(f"still bound from {self.head.label(imported[0])}")
            how += [
                f"brought back by the star import of {self.head.label(star)}"
                for star in module.stars
                if self.starred(star, name)
            ]
            if name in module.exported:
                how.append("still named in __all__")
            if how:
                found.append(f"{name} in {module.path}: {'; '.join(how)}")
        return found

    def starred(self, module: str, name: str) -> bool:
        if not self.head.defines(module, name):
            return False
        exported = self.head.modules[module].exported
        return name in exported if exported else not name.startswith("_")

    def moved_methods(self) -> list[str]:
        found: list[str] = []
        for outcome in self.outcomes:
            if outcome.category not in ("changed", "missing", "duplicated"):
                continue
            before = methods(self.base.modules[outcome.module].definitions[outcome.name])
            after: dict[str, FunctionNode] = {}
            for destination in outcome.destinations:
                after.update(methods(self.head.modules[destination].definitions[outcome.name]))
            for name in before.keys() - after.keys():
                where = self.find_method(name, ast.dump(before[name]))
                label = self.base.label(outcome.module)
                found.append(f"{outcome.name}.{name} ({label}) -> {where}")
        return sorted(found)

    def find_method(self, method: str, tree: str) -> str:
        """Where a method that left its class is now, among what this change wrote."""
        matches: list[tuple[bool, str]] = []
        for module in self.head.modules.values():
            for name, statements in module.definitions.items():
                if self.base.defines(module.name, name) and (
                    self.base.signature(module.name, name) == self.head.signature(module.name, name)
                ):
                    continue
                node = statements[-1].node
                if name == method and isinstance(node, FunctionNode):
                    matches.append((ast.dump(node) == tree, f"{method} in {module.path}"))
                member = methods(statements).get(method)
                if member:
                    where = f"{name}.{method} in {module.path}"
                    matches.append((ast.dump(member) == tree, where))
        if not matches:
            return "not found"
        identical = [where for same, where in matches if same]
        if identical:
            return f"{', '.join(identical)}, identical"
        return f"{', '.join(where for _, where in matches)}, different"

    def scope(self) -> list[str]:
        """The named modules, everything a definition went to, and every new module."""
        found = set(self.named)
        for outcome in self.outcomes:
            found.update(outcome.destinations)
        found.update(dotted(path) for path, _ in self.new_definitions())
        found.update(name for name in self.head.modules if name not in self.base.modules)
        return sorted(found, key=lambda name: (name not in self.named, name))

    def import_changes(self) -> list[str]:
        found: list[str] = []
        for name in self.scope():
            old = self.base.modules.get(name)
            new = self.head.modules.get(name)
            before = old.imported if old else set()
            after = new.imported if new else set()
            label = self.head.label(name) if new else self.base.label(name)
            for sign, changed in (("-", before - after), ("+", after - before)):
                grouped: dict[tuple[str, bool], list[str]] = defaultdict(list)
                for imported in sorted(changed):
                    grouped[imported.source, imported.type_only].append(imported.item)
                for (source, type_only), items in grouped.items():
                    head = f"from {source} import " if source else "import "
                    note = " (type checking only)" if type_only else ""
                    found.append(f"{label}: {sign} {head}{', '.join(items)}{note}")
        return found

    def loose_statements(self) -> list[str]:
        scope = self.scope()
        before = [
            (name, statement)
            for name in scope
            if name in self.base.modules
            for statement in self.base.modules[name].loose
        ]
        unclaimed = [
            (name, statement)
            for name in scope
            if name in self.head.modules
            for statement in self.head.modules[name].loose
        ]
        found: list[str] = []
        for name, statement in before:
            matches = [pair for pair in unclaimed if same_statement(pair[1], statement)]
            here = [pair for pair in matches if pair[0] == name]
            if here:
                unclaimed.remove(here[0])
                if name in self.named:
                    found.append(f"{self.base.label(name)}: {first_line(statement)}, still there")
            elif matches:
                unclaimed.remove(matches[0])
                destination = self.head.label(matches[0][0])
                found.append(
                    f"{self.base.label(name)}: {first_line(statement)}, now in {destination}"
                )
            else:
                found.append(f"{self.base.label(name)}: {first_line(statement)}, gone")
        found += [
            f"{self.head.label(name)}: {first_line(statement)}, new"
            for name, statement in unclaimed
        ]
        return found


def methods(statements: list[Statement]) -> dict[str, FunctionNode]:
    return {
        member.name: member
        for statement in statements
        if isinstance(statement.node, ast.ClassDef)
        for member in statement.node.body
        if isinstance(member, FunctionNode)
    }


def same_statement(one: Statement, other: Statement) -> bool:
    return one.context == other.context and ast.dump(one.node) == ast.dump(other.node)


def first_line(statement: Statement) -> str:
    line = ast.unparse(statement.node).partition("\n")[0]
    return line if len(line) <= WRAP else f"{line[: WRAP - 3]}..."


# The report


def wrapped(names: list[str]) -> list[str]:
    lines: list[str] = []
    for name in names:
        if lines and len(lines[-1]) + len(name) + 2 <= WRAP:
            lines[-1] = f"{lines[-1]}, {name}"
        else:
            lines.append(name)
    return [f"    {line}" for line in lines]


def grouped_by_destination(comparison: Comparison, category: str) -> list[str]:
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for outcome in comparison.outcomes:
        if outcome.category == category:
            source = comparison.base.label(outcome.module)
            destination = comparison.head.label(outcome.destinations[0])
            groups[source, destination].append(outcome.name)
    lines: list[str] = []
    for (source, destination), names in sorted(groups.items()):
        where = source if category.startswith("stayed") else f"{source} -> {destination}"
        lines.append(f"  {where} ({len(names)})")
        lines += wrapped(sorted(names))
    return lines


def requalified_lines(comparison: Comparison) -> list[str]:
    lines: list[str] = []
    for outcome in comparison.outcomes:
        if not outcome.category.endswith("requalified"):
            continue
        source = comparison.base.label(outcome.module)
        destination = comparison.head.label(outcome.destinations[0])
        where = f"stayed in {source}" if source == destination else f"{source} -> {destination}"
        lines += [f"  {outcome.name}: {old} -> {new} ({where})" for old, new in outcome.requalified]
    return lines


def failed_lines(comparison: Comparison) -> dict[str, list[str]]:
    changed: list[str] = []
    missing: list[str] = []
    duplicated: list[str] = []
    for outcome in comparison.outcomes:
        source = comparison.base.label(outcome.module)
        destinations = [comparison.head.label(found) for found in outcome.destinations]
        if outcome.category == "changed":
            where = f"{source} -> {destinations[0]}"
            changed.append(f"  {outcome.name}: {where}: {'; '.join(outcome.reasons)}")
        elif outcome.category == "duplicated":
            duplicated.append(f"  {outcome.name}: {', '.join(destinations)}")
        elif outcome.category == "missing":
            twins = [
                module.path
                for module in comparison.base.modules.values()
                if module.name != outcome.module
                and comparison.base.defines(module.name, outcome.name)
                and comparison.base.signature(module.name, outcome.name)
                == comparison.base.signature(outcome.module, outcome.name)
            ]
            note = f"; an identical one was already in {', '.join(twins)}" if twins else ""
            missing.append(f"  {outcome.name} ({source}){note}")
    return {"Changed": changed, "Missing": missing, "Duplicated": duplicated}


def report(comparison: Comparison, allowed: set[str]) -> tuple[list[str], list[str]]:
    """The report's lines, and what makes it fail."""
    new = comparison.new_definitions()
    leftovers = comparison.leftovers()
    moved_methods = comparison.moved_methods()
    totals: dict[str, int] = defaultdict(int)
    for outcome in comparison.outcomes:
        totals[outcome.category] += 1
    refused = [name for _, name in new if name not in allowed]
    lines = [f"definitions at base: {len(comparison.outcomes)}"]
    moved = ("moved unchanged", "moved, requalified", "stayed unchanged", "stayed, requalified")
    lines += [f"{category}: {totals[category]}" for category in moved]
    lines += [
        f"{category}: {totals[category]}" for category in ("changed", "missing", "duplicated")
    ]
    permitted = len(new) - len(refused)
    lines.append(f"new: {len(new)}" + (f" ({permitted} allowed)" if permitted else ""))
    lines.append(f"leftover re-exports: {len(leftovers)}")
    lines.append(f"methods moved out of a class: {len(moved_methods)}")

    failed = failed_lines(comparison)
    sections = {
        "Moved unchanged": grouped_by_destination(comparison, "moved unchanged"),
        "Stayed unchanged": grouped_by_destination(comparison, "stayed unchanged"),
        "Requalified": requalified_lines(comparison),
        **failed,
        "New": [f"  {name} ({path}){', allowed' if name in allowed else ''}" for path, name in new],
        "Methods moved out of a class": [f"  {line}" for line in moved_methods],
        "Leftover re-exports": [f"  {line}" for line in leftovers],
        "Imports changed": [f"  {line}" for line in comparison.import_changes()],
        "Statements that define no name (not judged)": [
            f"  {line}" for line in comparison.loose_statements()
        ],
    }
    for title, body in sections.items():
        if body:
            lines += ["", title, *body]
    lines += [
        f"\n--allow-new {name}: no new definition has that name"
        for name in sorted(allowed - {name for _, name in new})
    ]
    problems = [f"{totals[key.lower()]} {key.lower()}" for key, body in failed.items() if body]
    if refused:
        problems.append(f"{len(refused)} new")
    if leftovers:
        problems.append(f"{len(leftovers)} leftover re-exports")
    return lines, problems


# Reading the repository


def git(root: Path, *args: str, send: bytes | None = None) -> bytes:
    done = subprocess.run(  # noqa: S603 - a fixed program, and refs follow --end-of-options
        ["git", *args],  # noqa: S607 - the reader's own git
        cwd=root,
        input=send,
        capture_output=True,
        check=False,
    )
    if done.returncode:
        raise CheckError(f"git {args[0]}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def is_runtime(path: str) -> bool:
    return path.endswith(".py") and not path.startswith(f"{SKILL}/tests/")


def commit_of(root: Path, ref: str) -> str:
    found = git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    return found.decode().strip()


def sources_at(root: Path, commit: str) -> dict[str, bytes]:
    wanted: list[tuple[str, str]] = []
    for entry in git(root, "ls-tree", "-r", "-z", commit, "--", SKILL).decode().split("\0"):
        if not entry:
            continue
        details, path = entry.split("\t", 1)
        mode, _, blob = details.split()
        if mode.startswith("100") and is_runtime(path):
            wanted.append((path, blob))
    send = "".join(f"{blob}\n" for _, blob in wanted).encode()
    output = git(root, "cat-file", "--batch", send=send)
    sources: dict[str, bytes] = {}
    position = 0
    for path, _ in wanted:
        end = output.index(b"\n", position)
        size = int(output[position:end].split()[-1])
        sources[path.removeprefix(f"{SKILL}/")] = output[end + 1 : end + 1 + size]
        position = end + 1 + size + 1
    return sources


def sources_in_tree(root: Path) -> dict[str, bytes]:
    listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", SKILL)
    return {
        path.removeprefix(f"{SKILL}/"): (root / path).read_bytes()
        for path in listed.decode().split("\0")
        if is_runtime(path) and (root / path).is_file() and not (root / path).is_symlink()
    }


def named_module(root: Path, base: Tree, spelling: str) -> str:
    """The module a reader named: from the root, from here, or as the report prints it."""
    given = Path(spelling)
    for candidate in (root / given, Path.cwd() / given, root / SKILL / given):
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root / SKILL):
            continue
        relative = resolved.relative_to(root / SKILL).as_posix()
        if any(module.path == relative for module in base.modules.values()):
            return dotted(relative)
    raise CheckError(f"{spelling} is not a runtime module at the base")


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("--base", required=True, help="the commit before the split")
    parser.add_argument("--head", help="the commit after it (default: the working tree)")
    parser.add_argument(
        "--allow-new", action="append", default=[], metavar="NAME", help="admit this new definition"
    )
    parser.add_argument("modules", nargs="+", metavar="module", help="a module that was split")
    args = parser.parse_args(argv)
    root = root.resolve()
    try:
        base_commit = commit_of(root, args.base)
        base = Tree(sources_at(root, base_commit))
        head_commit = commit_of(root, args.head) if args.head else None
        after = sources_at(root, head_commit) if head_commit else sources_in_tree(root)
        head = Tree(after, before=base)
        named = list(dict.fromkeys(named_module(root, base, module) for module in args.modules))
        lines, problems = report(Comparison(base, head, named), set(args.allow_new))
    except CheckError as error:
        print(f"check_module_split: {error}", file=sys.stderr)
        return 2
    print("Module split check")
    print(f"base: {base_commit[:9]}  head: {head_commit[:9] if head_commit else 'working tree'}")
    print(f"named: {', '.join(base.label(module) for module in named)}")
    print()
    print("\n".join(lines))
    print()
    print(f"FAIL: {', '.join(problems)}" if problems else "PASS")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
