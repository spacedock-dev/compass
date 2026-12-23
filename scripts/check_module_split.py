#!/usr/bin/env python3
"""Show that a split of a runtime module moved every definition unchanged.

    python3 scripts/check_module_split.py --base <commit> <module path>... [--head <ref>]

It takes every top-level definition and constant the named modules had at the base and finds it
among all runtime modules now (every `.py` file under `compass/skills/compass/`, tests excluded):
moved or stayed, unchanged or requalified, or else changed, missing or duplicated. A definition
the base did not have is new. What a module that received a definition already had is compared
too. Without `--head` it reads the working tree, untracked files included. It exits 0 when
nothing is changed, missing, duplicated, new, star imported or re-exported by the module it
left, 1 when something is, and 2 when it cannot read what it was asked to.

A definition is unchanged when two things hold:

- Its syntax tree is identical. Comments and formatting are outside that, docstrings inside.
- Every name written anywhere in it is bound to the same thing at module level in both modules,
  followed through imports to the module that defines it. A name is left out only when Python's
  own `symtable` says that no scope of the definition reads it from the module. A class body can
  read the module first, so its names count unless nothing in it reads them. A name bound in
  neither module passes only where the definition stayed or binds it itself.

"Requalified" is a tree that differs only in the module a name is reached through (`helper()` to
`other.helper()`), where the new spelling names the module that defines it.

A definition is a name in a module, with every module-level statement that binds it, in order: a
second `def`, an augmented assignment, a `del`, an import that a fallback replaces, a `for` or
`with` target, a walrus, a `match` capture. A name bound only by `global` in functions is one
too. It includes its decorators and the header of each `if`, `try`, `with`, `for`, `while` or
`match` around it. Each name of a tuple target holds the whole statement. `__all__` is not a
definition: naming a moved name there re-exports it, and so does leaving `name = other.name`.

A name imported on a condition, more than once or for type checking only is never resolved to one
of its bindings: all of them have to match, conditions included. An import for type checking
serves a name written only in annotations, where `from __future__ import annotations` keeps them
as text. Star imports are refused where the change reached.

A PASS does not prove:

- that callers in modules that received nothing were updated, or kept their own code;
- that the new order of definitions and imports runs, or that a cyclic import still loads;
- anything about a name spelled in a string: `getattr`, `setattr`, `mock.patch`, a quoted type;
- that a submodule from outside the runtime is loaded (`import a` where `import a.b` was);
- anything about statements that bind no name, which are listed and not judged;
- that the split is a good one, or that the tests pass.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import copy
import subprocess
import symtable
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

ROOT = Path(__file__).resolve().parents[1]
SKILL = "compass/skills/compass"
# Names that give each module its own answer: a body that reads one reads another value once moved.
OWN_ANSWER = frozenset(
    {"__name__", "__file__", "__package__", "__spec__", "__doc__", "__path__", "__loader__"}
    | {"globals", "eval", "exec"}
)
WIDTH = 96

# A module, and a name in it; no name means the module itself.
Place = tuple[str, str | None]
# The blocks around a statement: which block, and the compound statement's header alone.
Context = tuple[tuple[str, ast.stmt], ...]
FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
ImportNode = ast.Import | ast.ImportFrom
COMPOUND = (ast.If, ast.For, ast.While, ast.With, ast.Try, ast.TryStar, ast.Match)
BLOCKS = ("body", "orelse", "finalbody")


class CheckError(Exception):
    """The check could not read what it was asked to compare."""


@dataclass(frozen=True)
class Statement:
    node: ast.stmt
    context: Context = ()

    def text(self) -> list[str]:
        around = [part for branch, header in self.context for part in (branch, ast.dump(header))]
        return [*around, ast.dump(self.node)]

    def shown(self) -> str:
        parts = [*(header for _, header in self.context), self.node]
        line = " ".join(ast.unparse(part).strip().partition("\n")[0] for part in parts)
        return line if len(line) <= WIDTH else f"{line[: WIDTH - 3]}..."


@dataclass(frozen=True)
class Binding:
    """One way a module binds a name it does not define: an import, or a `del` with no target."""

    target: Place | None
    context: Context
    type_only: bool


@dataclass
class Module:
    name: str
    path: str
    package: str
    nodes: list[ast.AST]
    definitions: dict[str, list[Statement]] = field(default_factory=lambda: defaultdict(list))
    imports: dict[str, list[Binding]] = field(default_factory=lambda: defaultdict(list))
    stars: list[str] = field(default_factory=list)
    exported: set[str] = field(default_factory=set)
    # For the reviewer: imports, and statements that bind no name.
    listed: Counter[str] = field(default_factory=Counter)
    loose: Counter[str] = field(default_factory=Counter)

    @property
    def postponed(self) -> bool:
        kept_as_text = Binding(("__future__", "annotations"), (), type_only=False)
        return kept_as_text in self.imports["annotations"]

    def declared(self) -> list[str]:
        """The names its functions declare `global`, so that running code can rebind them."""
        return sorted(
            {name for node in self.nodes if isinstance(node, ast.Global) for name in node.names}
        )

    def imports_in(self, nodes: Iterable[ast.AST]) -> dict[str, list[Place]]:
        """What each import among these nodes binds, whatever scope it is in."""
        found: dict[str, list[Place]] = defaultdict(list)
        for node in nodes:
            for name, target in self.imported(node) if isinstance(node, ImportNode) else ():
                found[name].append(target)
        return found

    def imported(self, node: ImportNode) -> Iterator[tuple[str, Place]]:
        for alias in node.names:
            if isinstance(node, ast.ImportFrom):
                parts = self.package.split(".")[: 1 - node.level or None] if node.level else []
                source = ".".join([*parts, node.module] if node.module else parts)
                yield alias.asname or alias.name, (source, alias.name)
            else:
                first = alias.name.partition(".")[0]
                yield alias.asname or first, (alias.name if alias.asname else first, None)


# Reading one module


def bare[Node: ast.AST](node: Node) -> Node:
    """A statement, or a handler or case of one, without the blocks inside it."""
    kept = copy.copy(node)
    for name, value in ast.iter_fields(node):
        if name in BLOCKS:
            setattr(kept, name, [])
        elif name in ("handlers", "cases"):
            setattr(kept, name, [bare(part) for part in value])
    return kept


def leaves(body: list[ast.stmt], context: Context = ()) -> Iterator[Statement]:
    """Each simple statement and each compound header, with the headers around it."""
    for node in body:
        if not isinstance(node, COMPOUND):
            yield Statement(node, context)
            continue
        header = bare(node)
        yield Statement(header, context)
        blocks = [(name, getattr(node, name, [])) for name in BLOCKS]
        parts = [*getattr(node, "handlers", []), *getattr(node, "cases", [])]
        blocks += [(f"part {index}", part.body) for index, part in enumerate(parts)]
        for branch, block in blocks:
            yield from leaves(block, (*context, (branch, header)))


def bound(nodes: Iterable[ast.AST]) -> set[str]:
    """The names these nodes bind, in whatever scope they are."""
    names: set[object] = set()
    for node in nodes:
        if isinstance(node, ast.alias):
            names.add(node.asname or node.name.partition(".")[0])
        elif isinstance(node, ast.Name):
            names.add(None if isinstance(node.ctx, ast.Load) else node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        else:  # A def, a class, a handler, a type parameter, a capture or the rest of a mapping.
            names |= {getattr(node, "name", None), getattr(node, "rest", None)}
    return {name for name in names if isinstance(name, str)}


def read_from_module(parts: list[ast.stmt]) -> set[str]:
    """The names Python would look up in the module, or bind there, when it runs these."""
    whole = copy.deepcopy(parts)
    for node in [found for part in whole for found in ast.walk(part)]:
        if getattr(node, "body", None) == []:  # A header is kept without its block.
            node.body = [ast.Pass()]  # type: ignore[attr-defined]
        if isinstance(node, ast.Try | ast.TryStar) and not node.handlers:
            node.finalbody = [ast.Pass()]
    found: set[str] = set()
    tables = [symtable.symtable("\n".join(map(ast.unparse, whole)), "definition", "exec")]
    while tables:
        table = tables.pop()
        tables += table.get_children()
        # A class body looks in the module for what it has not bound yet.
        kind = table.get_type()
        found |= {
            one.get_name()
            for one in table.get_symbols()
            if kind == "module" or one.is_global() or (kind == "class" and one.is_referenced())
        }
    return found


def module_names(node: ast.stmt) -> set[str]:
    """The names a statement binds in the module itself."""
    pending: list[ast.AST] = [bare(node)]
    nodes: list[ast.AST] = []
    while pending:
        found = pending.pop()
        if isinstance(found, ast.comprehension):
            pending += [found.iter, *found.ifs]
        elif not isinstance(found, ast.arg | ast.type_param):
            nodes.append(found)
            pending += ast.iter_child_nodes(found)
    # `except ... as name` is unbound again when its handler ends.
    return bound(found for found in nodes if not isinstance(found, ast.ExceptHandler))


def import_condition(context: Context) -> tuple[Context, bool]:
    """The condition an import runs under, and whether only a type checker follows it."""
    kept: list[tuple[str, ast.stmt]] = []
    type_only = False
    for branch, header in context:
        test = header.test if isinstance(header, ast.If) else None
        negated = isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not)
        test = test.operand if isinstance(test, ast.UnaryOp) and negated else test
        if "TYPE_CHECKING" not in (getattr(test, "id", None), getattr(test, "attr", None)):
            kept.append((branch, header))
        elif negated == (branch == "orelse"):
            type_only = True
    return tuple(kept), type_only


def read_statement(module: Module, statement: Statement) -> None:
    node = statement.node
    names = module_names(node)
    match node:
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id="__all__")))):
            names = {"__all__"}
    if "__all__" in names:
        constants = [found.value for found in ast.walk(node) if isinstance(found, ast.Constant)]
        module.exported.update(value for value in constants if isinstance(value, str))
        return
    for name in names:
        module.definitions[name].append(statement)
    context, type_only = import_condition(statement.context)
    if not names and not isinstance(node, COMPOUND):
        module.loose[statement.shown()] += 1
    elif isinstance(node, ast.Delete):
        for name in names:
            module.imports[name].append(Binding(None, context, type_only))
    elif isinstance(node, ImportNode):
        for alias, (name, target) in zip(node.names, module.imported(node), strict=True):
            source = f"from {target[0]} " if isinstance(node, ast.ImportFrom) else ""
            shown = f" as {alias.asname}" if alias.asname not in (None, alias.name) else ""
            note = " (type checking only)" if type_only else ""
            module.listed[f"{source}import {alias.name}{shown}{note}"] += 1
            if name == "*":
                module.stars.append(target[0])
            else:
                module.imports[name].append(Binding(target, context, type_only))


def imports_only(statements: list[Statement]) -> bool:
    return all(isinstance(found.node, ImportNode | ast.Delete) for found in statements)


def read_module(name: str, path: str, source: bytes) -> Module:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as error:
        raise CheckError(f"{path} does not parse: {error}") from error
    package = name if Path(path).name == "__init__.py" else name.rpartition(".")[0]
    module = Module(name, path, package, list(ast.walk(tree)))
    for node in tree.body:
        own = list(leaves([node]))
        if len(own) > 1 and not any(module_names(found.node) for found in own):
            module.loose[Statement(node).shown()] += 1
        elif not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            for statement in own:
                read_statement(module, statement)
    for local in module.declared():
        if imports_only(module.definitions[local]):
            module.definitions[local].append(Statement(ast.Global([local])))
    for local in [local for local, own in module.definitions.items() if imports_only(own)]:
        del module.definitions[local]
    return module


# Reading the names of one definition


@dataclass(frozen=True)
class Ref:
    """One name as a definition writes it, what it leads to, and the module it is taken from."""

    spelling: str
    place: Place | None
    via: str
    # What the first name of the spelling is, and whether the definition binds that name too.
    root: Place | None = None
    local: bool = False
    typed: bool = False
    bare: bool = False
    # Whether Python resolves every use of the name inside the definition.
    private: bool = False


class Reader(ast.NodeTransformer):
    """Drop the module each name is reached through, and record every name and where it leads."""

    def __init__(self, tree: Tree, module: Module, statements: list[Statement]) -> None:
        self.tree = tree
        self.module = module
        self.texts = [found.text() for found in statements]
        parts = [[*(header for _, header in found.context), found.node] for found in statements]
        nodes = [node for around in parts for part in around for node in ast.walk(part)]
        slots = [getattr(node, slot, None) for node in nodes for slot in ("annotation", "returns")]
        inside = {id(node) for found in slots if found for node in ast.walk(found)}
        names = [node for node in nodes if isinstance(node, ast.Name)]
        self.annotated = bool(inside)
        self.names = {node.id for node in names}
        self.local = bound(nodes)
        self.private = self.local - read_from_module([part for around in parts for part in around])
        self.imports = module.imports_in(nodes)
        # The names a type-checking import can serve: those that no running code reads.
        self.typed = self.names if module.postponed else set()
        self.typed = self.typed - {node.id for node in names if id(node) not in inside}
        self.refs: list[Ref] = []
        trees = [[ast.dump(self.visit(copy.deepcopy(part))) for part in around] for around in parts]
        branches = [[branch for branch, _ in found.context] for found in statements]
        self.signature = (trees, branches)

    def name(self, name: str) -> Ref:
        here, typed = self.module.name, name in self.typed
        place = self.tree.meaning(here, name, typed=typed)
        choices = self.tree.choices((here, name), typed=typed)
        taken = choices[0].target if choices and place != (here, name) else None
        via = taken[0] if taken else here
        return Ref(
            name,
            place,
            via,
            place,
            name in self.local,
            typed,
            bare=True,
            private=name in self.private,
        )

    def visit_Name(self, node: ast.Name) -> ast.AST:
        self.refs.append(self.name(node.id))
        return node

    def visit_Global(self, node: ast.Global) -> ast.AST:
        self.refs += map(self.name, node.names)
        return node

    def visit_Call(self, node: ast.Call) -> ast.AST:
        match node:
            case ast.Call(func=ast.Name(id="vars"), args=[]):
                self.refs.append(Ref("vars()", (self.module.name, "vars()"), self.module.name))
        return self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        chain: list[ast.Attribute] = []
        root: ast.expr = node
        while isinstance(root, ast.Attribute):
            chain.append(root)
            root = root.value
        first = self.name(root.id) if isinstance(root, ast.Name) else None
        # A name the definition binds itself may not be the module, so its prefix is kept.
        if first is None or first.local or first.place is None or first.place[1]:
            for place in self.tree.reached(self.imports, node):
                self.refs.append(Ref(ast.unparse(node), place, place[0]))
            return self.generic_visit(node)
        spelling, place, via = first.spelling, first.place, first.via
        while chain and place[1] is None:
            attribute = chain.pop()
            spelling, via = f"{spelling}.{attribute.attr}", place[0]
            place = self.tree.owner((via, attribute.attr))
        self.refs.append(replace(first, spelling=spelling, place=place, via=via, bare=False))
        if place[1] is None:
            return node
        name = ast.Name(id=attribute.attr, ctx=attribute.ctx)
        if not chain:
            return name
        chain[-1].value = name
        return node

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.AST:
        written = f"from {'.' * node.level}{node.module or ''} import"
        for alias, (_, target) in zip(node.names, self.module.imported(node), strict=True):
            spelling = f"{written} {alias.name}" + (f" as {alias.asname}" if alias.asname else "")
            self.refs.append(Ref(spelling, self.tree.owner(target), target[0]))
        node.module, node.level = None, 0
        return node


class Tree:
    """Every runtime module at one commit, or in the working tree."""

    def __init__(self, sources: dict[str, bytes]) -> None:
        self.modules: dict[str, Module] = {}
        for path, source in sorted(sources.items()):
            name = dotted(path)
            if name in self.modules:
                raise CheckError(f"{path} and {self.modules[name].path} are both module {name}")
            self.modules[name] = read_module(name, path, source)
        self.sources = {dotted(path): source for path, source in sources.items()}
        self.readings: dict[tuple[str, str], Reader] = {}
        # What running code gives a new value: a copy taken by an import does not follow it.
        self.rebound: set[Place] = set()
        for module in self.modules.values():
            self.rebound.update((module.name, name) for name in module.declared())
            imports = module.imports_in(module.nodes)
            for node in module.nodes:
                if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
                    self.rebound.update(self.reached(imports, node))

    def reached(self, imports: dict[str, list[Place]], node: ast.expr) -> list[Place]:
        """What a dotted name can lead to through these imports."""
        if isinstance(node, ast.Name):
            return [self.owner(target) for target in imports.get(node.id, ())]
        if isinstance(node, ast.Attribute):
            owners = self.reached(imports, node.value)
            return [self.owner((place[0], node.attr)) for place in owners if not place[1]]
        return []

    def defines(self, place: Place) -> bool:
        return place[0] in self.modules and place[1] in self.modules[place[0]].definitions

    def choices(self, place: Place, *, typed: bool = False) -> list[Binding]:
        """Every binding of a name that its module only imports."""
        module, name = place
        if name is None or module not in self.modules or self.defines(place):
            return []
        found = self.modules[module].imports.get(name, [])
        if typed:
            found = [replace(binding, type_only=False) for binding in found]
        return list(dict.fromkeys(found))

    def owner(
        self, place: Place, seen: frozenset[Place] = frozenset(), *, typed: bool = False
    ) -> Place:
        """Where a name is defined, followed through imports that can mean only one thing."""
        choices = self.choices(place, typed=typed)
        if place in seen or not choices:
            # A package's own name hides the module inside it that shares the name.
            child = f"{place[0]}.{place[1]}"
            return place if self.defines(place) or child not in self.modules else (child, None)
        if choices[1:] or not choices[0].target or choices[0].context or choices[0].type_only:
            return place
        return self.owner(choices[0].target, seen | {place})

    def meaning(self, module: str, name: str, *, typed: bool = False) -> Place | None:
        """What a bare name means at module level."""
        if self.defines((module, name)) or self.modules[module].imports.get(name):
            return self.owner((module, name), typed=typed)
        if name in OWN_ANSWER:
            return (module, name)
        return ("builtins", name) if hasattr(builtins, name) else None

    def read(self, module: str, name: str) -> Reader:
        if (module, name) not in self.readings:
            found = self.modules[module]
            self.readings[module, name] = Reader(self, found, found.definitions[name])
        return self.readings[module, name]

    def label(self, module: str) -> str:
        return self.modules[module].path if module in self.modules else module

    def functions(self) -> set[tuple[str, str]]:
        """Every top-level function and every method, as a path and a dotted name."""
        return {
            (module.path, name if found is top else f"{name}.{found.node.name}")
            for module in self.modules.values()
            for name, statements in module.definitions.items()
            for top in statements
            for found in (top, *leaves(top.node.body if isinstance(top.node, ast.ClassDef) else []))
            if isinstance(found.node, FunctionNode)
        }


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
    requalified: list[str] = field(default_factory=list)

    @property
    def category(self) -> str:
        if len(self.destinations) != 1:
            return "duplicated" if self.destinations else "missing"
        if self.reasons:
            return "changed"
        moved = "stayed" if self.destinations[0] == self.module else "moved"
        return f"{moved}, requalified" if self.requalified else f"{moved} unchanged"


class Comparison:
    def __init__(self, base: Tree, head: Tree, named: list[str]) -> None:
        self.base = base
        self.head = head
        self.named = named
        self.comparing: set[tuple[Place, Place]] = set()
        sources: dict[str, list[str]] = defaultdict(list)
        for module in named:
            for name in base.modules[module].definitions:
                sources[name].append(module)
        self.outcomes = [
            found
            for name, modules in sorted(sources.items())
            for found in self.match(name, modules)
        ]
        self.moves: dict[Place, set[Place]] = {
            (found.module, found.name): {(module, found.name) for module in found.destinations}
            for found in self.outcomes
        }
        self.aliases = [found for found in self.outcomes if self.forwards(found)]
        for found in self.aliases:
            found.destinations.remove(found.module)
        # What a module that received something already had: a move there can change it too.
        received = {module for found in self.outcomes for module in found.destinations}
        self.hosted = [
            Outcome(module, name, [module] if head.defines((module, name)) else [])
            for module in sorted((received & base.modules.keys()) - set(named))
            for name in sorted(base.modules[module].definitions)
        ]
        for outcome in (*self.outcomes, *self.hosted):
            if len(outcome.destinations) == 1:
                self.verify(outcome)
        self.touched = {name for name, _ in base.sources.items() ^ head.sources.items()}

    # Where each definition went

    def match(self, name: str, sources: list[str]) -> list[Outcome]:
        """Pair each source with the module that has its definition now, and find extra copies."""
        free = [
            module
            for module in self.head.modules
            if self.head.defines((module, name))
            and (module in sources or not self.base.defines((module, name)))
        ]
        # Identical before edited, then a module's own before another's, so that two modules that
        # share a name are not paired crosswise.
        pairs = sorted(
            (
                old.signature != self.head.read(module, name).signature,
                module != source,
                source,
                module,
            )
            for source in sources
            for old in (self.base.read(source, name),)
            for module in free
        )
        found: dict[str, list[str]] = {source: [] for source in sources}
        for copies in (False, True):
            for edited, _, source, module in pairs:
                # Another tree under this name in a third module is new, not a copy.
                extra = copies and (module in sources or not edited)
                if module in free and (extra or not found[source]):
                    found[source].append(module)
                    free.remove(module)
        return [Outcome(source, name, modules) for source, modules in found.items()]

    def forwards(self, outcome: Outcome) -> bool:
        """Whether all the original module kept of a moved name is `name = other.name`."""
        if len(outcome.destinations) < 2 or outcome.module not in outcome.destinations:
            return False
        statements = self.head.modules[outcome.module].definitions[outcome.name]
        value = getattr(statements[0].node, "value", None)
        return len(statements) == 1 and getattr(value, "attr", None) == outcome.name

    # Whether it is the same

    def verify(self, outcome: Outcome) -> None:
        old = self.base.read(outcome.module, outcome.name)
        new = self.head.read(outcome.destinations[0], outcome.name)
        outcome.reasons = list(dict.fromkeys(self.problems(old, new)))
        if old.annotated and old.module.postponed != new.module.postponed:
            outcome.reasons.append("only one module has `from __future__ import annotations`")
        pairs = [(one.spelling, two.spelling) for one, two in zip(old.refs, new.refs, strict=False)]
        spellings = dict.fromkeys(f"{one} -> {two}" for one, two in pairs if one != two)
        outcome.requalified = list(spellings)

    def problems(self, old: Reader, new: Reader) -> list[str]:
        """Why these are not the same code reading the same names."""
        pairs = list(zip(old.refs, new.refs, strict=False))
        if old.signature != new.signature:
            # With the same text, a name that no longer leads to a module is what differs.
            names = old.names if old.texts == new.texts else ()
            pairs = [(old.name(name), new.name(name)) for name in sorted(names)]
        found = [
            self.problem(one, two, old.module.name, new.module.name)
            for one, two in pairs
            if not (one.private and two.private)
        ]
        if old.signature != new.signature and not any(found):
            return ["the syntax tree differs"]
        return [problem for problem in found if problem]

    def problem(self, old: Ref, new: Ref, source: str, destination: str) -> str | None:
        written, typed = f"`{new.spelling}`", old.typed and new.typed
        pairs = [(old.place, new.place), (old.root, new.root)]
        for then, now in pairs if old.spelling == new.spelling else pairs[:1]:
            if not self.agree(then, now, typed=typed):
                return f"{written} now means {self.show(now)}, not {self.show(then, was=True)}"
        if new.place is None:
            unknown = source != destination and not old.local
            return f"{written} is bound nowhere this check can see" if unknown else None
        if old.spelling != new.spelling and (old.local or new.local):
            return f"{written} was `{old.spelling}`, and the definition binds one of them itself"
        home, name = new.place
        copied_before = old.bare and old.via == new.via != source
        if name and new.via not in (destination, home, old.via):
            return f"{written} names {self.head.label(new.via)}, which only imports {name}"
        copied = new.bare and new.via != destination and not copied_before
        if copied and new.place in self.head.rebound:
            return f"imports {name} by value, but it is rebound in {self.head.label(home)}"
        return None

    def agree(self, old: Place | None, new: Place | None, *, typed: bool) -> bool:
        """Whether a name leads to the same thing in both trees, whichever binding is in force."""
        if old is None or new is None:
            return old == new
        before = self.base.choices(old, typed=typed)
        after = self.head.choices(new, typed=typed)
        if not before and not after:
            return new in (self.moves.get(old) or {old})
        if (old, new) in self.comparing:
            return True  # Modules that import from each other differ elsewhere, if they do.
        self.comparing.add((old, new))
        same = len(before) == len(after) and all(
            self.same_binding(old[0], one, new[0], two)
            for one, two in zip(before, after, strict=True)
        )
        self.comparing.remove((old, new))
        return same

    def same_binding(self, source: str, old: Binding, destination: str, new: Binding) -> bool:
        then = self.base.owner(old.target) if old.target else None
        now = self.head.owner(new.target) if new.target else None
        if old.type_only != new.type_only or not self.agree(then, now, typed=False):
            return False
        sides = ((self.base, source, old), (self.head, destination, new))
        conditions = [
            Reader(tree, tree.modules[module], [Statement(ast.Pass(), one.context)])
            for tree, module, one in sides
        ]
        return not self.problems(*conditions)

    def show(self, place: Place | None, *, was: bool = False) -> str:
        """A place for the reader; what a name was is shown where it is now."""
        if place is None:
            return "nothing"
        moved = min(self.moves.get(place) or {place}, key=str) if was else place
        tree = self.base if was and moved == place else self.head
        several = " (on a condition, for type checking, or more than once)"
        name = f":{moved[1]}" if moved[1] else ""
        return tree.label(moved[0]) + name + (several if tree.choices(moved) else "")

    # What is around the definitions

    def new_definitions(self) -> list[tuple[str, str]]:
        used = {place for places in self.moves.values() for place in places}
        return sorted(
            (module.path, name)
            for module in self.head.modules.values()
            for name in module.definitions
            if not self.base.defines((module.name, name)) and (module.name, name) not in used
        )

    def leftovers(self) -> list[str]:
        found: list[str] = []
        for outcome in self.outcomes:
            module, name = self.head.modules.get(outcome.module), outcome.name
            if not module or module.name in outcome.destinations:
                continue
            targets = [one.target for one in module.imports.get(name, []) if not one.type_only]
            how = [f"still bound from {self.head.label(one[0])}" for one in targets if one]
            how += ["still assigned from another module"] * (outcome in self.aliases)
            how += ["still named in __all__"] * (name in module.exported)
            readers = [self.head.read(module.name, one) for one in module.definitions]
            if how and any(name in reader.names for reader in readers):
                home = self.head.owner((module.name, name))[0].rpartition(".")[2]
                how.append(f"used here, so reach it as {home}.{name}")
            found += [f"{name} in {module.path}: {'; '.join(how)}"] if how else []
        return found

    def star_imports(self) -> list[str]:
        """Star imports that could bind, or bring back, a name the change touched."""
        return [
            f"from {tree.label(star)} import * in {module.path}{when}"
            for tree, when in ((self.base, " at the base"), (self.head, ""))
            for module in tree.modules.values()
            for star in module.stars
            if self.touched & {module.name, star}
        ]

    def moved_methods(self) -> list[str]:
        """Each method its class no longer has, and what now has its name and did not before."""
        before, after = self.base.functions(), self.head.functions()
        found: list[str] = []
        for outcome in self.outcomes:
            path = self.base.label(outcome.module)
            kept = {
                name for home, name in after if home in map(self.head.label, outcome.destinations)
            }
            owned = {name for home, name in before if home == path and name not in kept}
            for name in sorted(name for name in owned if name.startswith(f"{outcome.name}.")):
                method = name.rpartition(".")[2]
                new = [one for one in sorted(after - before) if one[1].split(".")[-1] == method]
                places = ", ".join(f"{one} in {home}" for home, one in new)
                found.append(f"{name} ({path}) -> {places or 'not found'}")
        return found

    def changes(self, kind: str) -> list[str]:
        """What the named modules, then every other touched one, gained and lost of `kind`."""
        found: list[str] = []
        for name in [*self.named, *sorted(self.touched - set(self.named))]:
            old, new = (
                getattr(tree.modules.get(name), kind, None) for tree in (self.base, self.head)
            )
            before, after = old or Counter(), new or Counter()
            kept = before & after if kind == "loose" and name in self.named else Counter()
            for sign, lines in (("-", before - after), ("+", after - before), ("=", kept)):
                label = (self.base if name in self.base.modules else self.head).label(name)
                found += [f"{label}: {sign} {line}" for line in sorted(lines.elements())]
        return found


# The report

COUNTED = ("moved unchanged", "moved, requalified", "stayed unchanged", "stayed, requalified")
FAILING = ("changed", "missing", "duplicated", "new", "star imports", "leftover re-exports")


def report(comparison: Comparison, allowed: set[str]) -> tuple[list[str], list[str]]:
    """The report's lines, and what makes it fail."""
    base, head = comparison.base, comparison.head
    placed: dict[str, list[str]] = defaultdict(list)
    sections: dict[str, list[str]] = {name: [] for name in ("unchanged", "requalified", *FAILING)}
    hosted = [found for found in comparison.hosted if found.category in FAILING]
    for found in (*comparison.outcomes, *hosted):
        source, now = base.label(found.module), ", ".join(map(head.label, found.destinations))
        where = source if now == source else f"{source} -> {now or 'nowhere'}"
        if found.category in FAILING:
            line = f"{found.name}: {where}: {'; '.join(found.reasons)}"
            sections[found.category].append(line.removesuffix(": "))
        elif not found.requalified:
            placed[f"{found.category}, {where}"].append(found.name)
        for way in found.requalified if found.category not in FAILING else ():
            sections["requalified"].append(f"{found.name}: {way} ({where})")
    for where, names in sorted(placed.items()):
        sections["unchanged"].append(f"{where} ({len(names)}): {', '.join(names)}")
    new = comparison.new_definitions()
    sections["new"] = [f"{name} ({path})" for path, name in new if name not in allowed]
    sections["star imports"] = comparison.star_imports()
    sections["leftover re-exports"] = comparison.leftovers()
    counts = {name: len(sections[name]) for name in FAILING}
    sections["allowed new"] = [f"{name} ({path})" for path, name in new if name in allowed]
    sections["methods moved out of a class"] = comparison.moved_methods()
    sections["imports changed"] = comparison.changes("listed")
    sections["statements that define no name (not judged)"] = comparison.changes("loose")

    totals = Counter(found.category for found in comparison.outcomes)
    lines = [f"definitions at base: {len(comparison.outcomes)}"]
    lines += [f"{name}: {totals[name]}" for name in COUNTED]
    lines += [f"{name}: {count}" for name, count in counts.items()]
    lines.append(f"also compared, in modules that received one: {len(comparison.hosted)}")
    for title, body in sections.items():
        if body:
            lines += ["", title.capitalize(), *(f"  {line}" for line in body)]
    return lines, [f"{count} {name}" for name, count in counts.items() if count]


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
        head = Tree(after)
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
