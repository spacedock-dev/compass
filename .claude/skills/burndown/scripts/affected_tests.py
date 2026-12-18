#!/usr/bin/env python3
"""Print every Python test module a change reaches: affected_tests.py <worktree> --base <ref>.

A test module is affected when it, or any repository module it imports directly or through other
repository modules (a runtime package's own imports included), is a changed Python file; or when
any file in that import closure names a changed file by its path, its file name or, for a fixture
directory, the directory's name. `--files` takes the changed files instead of asking Git. The
scan is conservative: an import it cannot place is matched to every file it could mean, and a
string naming a dotted module counts as an import. Changed test modules are printed too.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import re
import sys
from pathlib import Path

import bdlib

SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "worktrees"})
TEST_GLOB = "test_*.py"
TEST_DIRS = frozenset({"tests", "test"})
# Directory names too common to say which fixture a test reads.
GENERIC_DIRS = frozenset(
    {"tests", "test", "fixtures", "docs", "src", "web", "frontend", "scripts", "data", "lib"}
)
DOTTED = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")


def python_files(root: Path) -> list[Path]:
    found = []
    for path in root.rglob("*.py"):
        parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in parts[:-1]):
            continue
        found.append(path)
    return sorted(found)


def module_index(files: list[Path], root: Path) -> dict[str, set[Path]]:
    """Each dotted suffix of a file's path: `compass_runtime.io` finds `compass_runtime/io.py`.

    A bare top-level name that the standard library also owns (`io`, `json`) is left out: a test's
    `import io` means the library, and the runtime's `io.py` is reached as `compass_runtime.io`.
    """
    index: dict[str, set[Path]] = {}
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    for path in files:
        parts = list(path.relative_to(root).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for start in range(len(parts)):
            name = ".".join(parts[start:])
            if name and not (start == len(parts) - 1 and name in stdlib):
                index.setdefault(name, set()).add(path)
    return index


def _resolve_relative(path: Path, level: int, module: str | None, names: list[str]) -> set[Path]:
    base = path.parent
    for _ in range(level - 1):
        base = base.parent
    target = base.joinpath(*module.split(".")) if module else base
    found: set[Path] = set()
    for candidate in (target.with_suffix(".py"), target / "__init__.py"):
        if candidate.is_file():
            found.add(candidate)
    for name in names:
        for candidate in (target / f"{name}.py", target / name / "__init__.py"):
            if candidate.is_file():
                found.add(candidate)
    return found


def imports_of(path: Path, index: dict[str, set[Path]]) -> set[Path]:
    """Repository files `path` imports; a parse failure imports everything it could name."""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        words = set(re.findall(r"[A-Za-z_][\w.]*", text))
        return {p for word in words for p in index.get(word, ())}
    names: set[str] = set()
    found: set[Path] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and DOTTED.match(node.value)
        ):
            # importlib.import_module("compass_runtime.web.page") and patch targets. The longest
            # indexed prefix of two parts or more: "reading.py" or "self.config" is not an import.
            parts = node.value.split(".")
            for end in range(len(parts), 1, -1):
                if ".".join(parts[:end]) in index:
                    found |= index[".".join(parts[:end])]
                    break
            continue
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            aliases = [alias.name for alias in node.names if alias.name != "*"]
            if node.level:
                found |= _resolve_relative(path, node.level, node.module, aliases)
            elif node.module:
                names.add(node.module)
                names.update(f"{node.module}.{alias}" for alias in aliases)
    for name in names:
        parts = name.split(".")
        # Importing a.b.c runs a/__init__.py and a/b/__init__.py too.
        for end in range(1, len(parts) + 1):
            found |= index.get(".".join(parts[:end]), set())
    found.discard(path)
    return found


def tokens_for(changed: str) -> set[str]:
    """What a file that reads `changed` would write: its path, its name, or, for a fixture under a
    test directory, the directory's name, since a test often lists that directory."""
    relative = Path(changed)
    found = {changed, relative.name}
    if changed.endswith(".py"):
        found.add(relative.stem)
    parent = relative.parent
    fixture = any(part in TEST_DIRS for part in parent.parts)
    if fixture and parent.name and parent.name not in GENERIC_DIRS:
        found.add(parent.name)
    return found


def literal_pattern(changed: list[str]) -> re.Pattern[str] | None:
    """One pattern for every token, bounded so `reading.py` does not match `xreading.py`."""
    tokens = sorted({t for c in changed for t in tokens_for(c)}, key=len, reverse=True)
    if not tokens:
        return None
    alternation = "|".join(re.escape(t) for t in tokens)
    return re.compile(r"(?<![\w.-])(?:" + alternation + r")(?![\w-])")


def in_test_tree(path: Path, root: Path) -> bool:
    return any(part in TEST_DIRS for part in path.relative_to(root).parts[:-1])


def inventory_reached(root: Path, changed: list[str]) -> bool:
    path = "scripts/frontend-migration.json"
    if path in changed:
        return True
    try:
        inventory = json.loads((root / path).read_text(encoding="utf-8"))
        # Match the committed-file check in test_frontend_inventory, including its groups.
        proofs = {
            oracle
            for group in ("parts", "surfaces", "routes", "reader_state", "storage")
            for row in inventory[group]
            for oracle in row["oracles"]
        }
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return not proofs.isdisjoint(changed)


def affected(root: Path, changed: list[str], test_globs: list[str] | None = None) -> list[str]:
    """Test modules a change reaches, as paths relative to `root`.

    A test reaches a changed Python module through its own imports and then through the imports
    of non-test modules (a runtime package's own). It does not reach through a shared test helper's
    imports: a package `__init__` or support module that loads the whole runtime for fixtures would
    make every test reach every change. A helper the test imports still counts when it is itself
    changed or names a changed file.
    """
    root = root.resolve()
    files = python_files(root)
    index = module_index(files, root)
    graph = {path: imports_of(path, index) for path in files}
    changed_py = {root / c for c in changed if c.endswith(".py") and (root / c).is_file()}
    # A deleted module, a non-Python file or a Python file the scan skipped is found by name.
    pattern = literal_pattern([c for c in changed if (root / c) not in changed_py])
    texts: dict[Path, bool] = {}

    def names_changed(path: Path) -> bool:
        if pattern is None:
            return False
        if path not in texts:
            text = path.read_text(encoding="utf-8", errors="replace")
            texts[path] = pattern.search(text) is not None
        return texts[path]

    # Every non-test module whose imports, followed through non-test modules, reach a change.
    importers: dict[Path, set[Path]] = {}
    for source, targets in graph.items():
        if in_test_tree(source, root):
            continue
        for target in targets:
            importers.setdefault(target, set()).add(source)
    reached = set(changed_py)
    stack = list(changed_py)
    while stack:
        for source in importers.get(stack.pop(), ()):
            if source not in reached:
                reached.add(source)
                stack.append(source)

    def hit(test: Path) -> bool:
        # The proof paths live in the inventory, outside the test's import graph.
        if test == root / "scripts/tests/test_frontend_inventory.py" and inventory_reached(
            root, changed
        ):
            return True
        if test in changed_py or names_changed(test):
            return True
        for target in graph.get(test, ()):
            if target in reached:
                return True
            if in_test_tree(target, root) and names_changed(target):
                return True
        return False

    tests = [p for p in files if fnmatch.fnmatch(p.name, TEST_GLOB)]
    if test_globs:
        tests = [
            p
            for p in tests
            if any(fnmatch.fnmatch(p.relative_to(root).as_posix(), g) for g in test_globs)
        ]
    return sorted(t.relative_to(root).as_posix() for t in tests if hit(t))


def changed_files(worktree: Path, base: str) -> list[str]:
    """Paths that differ from the merge base with `base`, uncommitted and untracked included."""
    merge_base = bdlib.git(worktree, "merge-base", base, "HEAD").strip()
    tracked = bdlib.git(worktree, "diff", "--name-only", "--no-renames", merge_base).splitlines()
    untracked = bdlib.git(worktree, "ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({p for p in (*tracked, *untracked) if p})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("worktree", type=Path)
    parser.add_argument("--base", help="the ref the change is measured against")
    parser.add_argument("--files", nargs="*", help="the changed files, instead of --base")
    parser.add_argument(
        "--tests", action="append", help="only test files matching this glob (repeatable)"
    )
    args = parser.parse_args(argv)
    if args.files is None and not args.base:
        parser.error("give --base or --files")
    try:
        changed = args.files if args.files is not None else changed_files(args.worktree, args.base)
    except bdlib.BurndownError as error:
        print(f"affected_tests: {error}", file=sys.stderr)
        return 1
    for line in affected(args.worktree, changed, args.tests):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
