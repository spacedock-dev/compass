"""Git for the arc scripts, and the derived files: those another file decides.

Derived content is the built page, the parser stamps and the page-size record. Everything else,
the rest of those same files included, is source.
"""

from __future__ import annotations

import ast
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from arc_record import Arc, ArcError, Row, parse_record, say

if TYPE_CHECKING:
    from collections.abc import Iterator

WEB = "compass/skills/compass/compass_runtime/web"
BUILT = (f"{WEB}/react.html", f"{WEB}/react.integrity.json", f"{WEB}/react-licenses.txt")
FIXTURE = "scripts/tests/fixtures/codex-qualification-tree-6370f3cc0.json"
STAMP_TABLE = "scripts/codex_case_source_compat.py"
PAGE_RECORD = "docs/design-sample-session.md"
PARTLY = (FIXTURE, STAMP_TABLE, PAGE_RECORD)
DERIVED = (*BUILT, *PARTLY)
FIXTURE_STAMPS = re.compile(rb'"parser_stamps": (\{[^}]*\})')
# One dated sentence a paragraph, as each landing writes it, directly above the bound.
GROWTH = (
    rb"^On \d{4}-\d\d-\d\d the page grew by [\d,]+ bytes"
    rb"(?:[^.!?\n]|[.!?](?=\S)|\n(?!\n))*\.\n\n"
)
PAGE_SIZE = re.compile(
    rb"(?:" + GROWTH + rb")*^The packaged page may be at most \*\*[\d,]+ bytes\*\*\.$",
    re.MULTILINE,
)
Span = tuple[int, int]
FULL_HASH = re.compile(r"[0-9a-f]{40}(?![0-9a-z])")
READS = ("rev-parse", "merge-base", "diff-tree", "cat-file", "blob")


def plain_strings(value: object) -> bool:
    return isinstance(value, dict) and all(isinstance(v, str) for v in value.values())


def fixture_span(data: bytes) -> Span | None:
    found = list(FIXTURE_STAMPS.finditer(data))
    try:
        whole = json.loads(data)
        stamps = json.loads(found[0][1]) if len(found) == 1 else None
    except ValueError:
        return None
    same = isinstance(whole, dict) and whole.get("parser_stamps") == stamps
    return found[0].span(1) if same and plain_strings(stamps) else None


def stamp_table_span(data: bytes) -> Span | None:
    """The table's braces, only while it is plain strings: any other Python in it is source."""
    if b"\r" in data:
        return None
    try:
        body = ast.parse(data.decode("utf-8")).body
    except (SyntaxError, ValueError):
        return None
    tables = []
    for node in body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        targets = [node.target] if isinstance(node, ast.AnnAssign) else targets
        if any(isinstance(t, ast.Name) and t.id == "COMPATIBLE_PARSER_STAMPS" for t in targets):
            tables.append(node.value)  # type: ignore[attr-defined]
    if len(tables) != 1 or not isinstance(tables[0], ast.Dict):
        return None
    table = tables[0]
    # The key of a `**` entry is None.
    if not all(
        isinstance(x, ast.Constant) and isinstance(x.value, str)
        for x in (*table.keys, *table.values)
    ):
        return None
    starts = [0]
    for line in data.split(b"\n"):
        starts.append(starts[-1] + len(line) + 1)
    end = starts[(table.end_lineno or 1) - 1] + (table.end_col_offset or 0)
    return starts[table.lineno - 1] + table.col_offset, end


def page_size_span(data: bytes) -> Span | None:
    found = list(PAGE_SIZE.finditer(data))
    return found[0].span() if len(found) == 1 else None


SPANS = {FIXTURE: fixture_span, STAMP_TABLE: stamp_table_span, PAGE_RECORD: page_size_span}


class Repo:
    def __init__(self, path: Path) -> None:
        self.env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        self.root = path
        found = re.search(r"(\d+)\.(\d+)", self.git("version"))
        if not found or (int(found[1]), int(found[2])) < (2, 45):
            raise ArcError(f"arc.py needs Git 2.45 or newer; this is {self.git('version')}")
        root, self.common = self.places()
        self.root = root
        # Every worktree shares the main checkout's `arcs/` and `.claude/worktrees/`.
        self.home = self.common.parent
        self.tips: dict[str, str] = {}
        self.derived: dict[tuple[str, str], str] = {}
        self.facts: dict[tuple[str, ...], subprocess.CompletedProcess[bytes]] = {}

    def places(self) -> tuple[Path, Path]:
        """The checkout and the git directory every worktree shares, in one question."""
        asked = ("--show-toplevel", "--path-format=absolute", "--git-common-dir")
        done = self.run("rev-parse", *asked)
        lines = done.stdout.strip().split("\n")
        if done.returncode == 0 and len(lines) == 2:
            return Path(lines[0]), Path(lines[1])
        # Asked one at a time, so that the failure reads as it always has.
        top = Path(self.git("rev-parse", "--show-toplevel"))
        return top, Path(self.git("rev-parse", *asked[1:], cwd=top))

    def fact(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        """A read asked again and again. Between full hashes the answer can never change."""
        fixed = all(FULL_HASH.match(x) for x in args if not x.startswith("-") and x not in READS)
        done = self.facts.get(args) or self.raw(*args)
        # Any other failure can be an object that is only missing until the next fetch.
        if fixed and (done.returncode == 0 or (args[0], done.returncode) == ("merge-base", 1)):
            self.facts[args] = done
        return done

    def raw(
        self, *args: str, cwd: Path | None = None, data: bytes | None = None, **env: str
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", *args], cwd=cwd or self.root, env={**self.env, **env}, input=data,
            capture_output=True, check=False,
        )  # fmt: skip

    def run(
        self, *args: str, cwd: Path | None = None, data: bytes | None = None, **env: str
    ) -> subprocess.CompletedProcess[str]:
        done = self.raw(*args, cwd=cwd, data=data, **env)
        out, err = (x.decode("utf-8", "surrogateescape") for x in (done.stdout, done.stderr))
        return subprocess.CompletedProcess(done.args, done.returncode, out, err)

    def git(
        self, *args: str, cwd: Path | None = None, data: bytes | None = None, **env: str
    ) -> str:
        done = self.run(*args, cwd=cwd, data=data, **env)
        if done.returncode:
            raise ArcError(f"git {' '.join(args[:3])} failed: {done.stderr.strip()[-600:]}")
        return done.stdout.strip()

    def sha(self, name: str, kind: str = "commit") -> str:
        """The object a name stands for, or nothing."""
        done = self.fact("rev-parse", "--verify", "--quiet", f"{name}^{{{kind}}}")
        return done.stdout.decode().strip() if name and done.returncode == 0 else ""

    def tip(self, row: Row) -> str:
        """Read once, so that a commit made meanwhile cannot split one command's view."""
        if row.tip and row.tip not in self.tips:
            self.tips[row.tip] = self.sha(f"refs/heads/{row.tip}")
        return self.tips.get(row.tip, "")

    def holds(self, newer: str, older: str) -> bool:
        done = self.fact("merge-base", "--is-ancestor", older, newer)
        if done.returncode not in (0, 1):
            raise ArcError(f"git could not compare {older[:12]} and {newer[:12]}")
        return done.returncode == 0

    def fork(self, one: str, other: str) -> str:
        """The newest commit both hold, or nothing."""
        return self.fact("merge-base", one, other).stdout.decode().strip()

    def entries(self, old: str, new: str) -> dict[str, str]:
        """Each path that differs, with its modes and blobs on both sides."""
        done = self.fact("diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames", old, new)
        if done.returncode:
            raise ArcError(f"git could not compare {old[:12]} and {new[:12]}")
        parts = done.stdout.decode("utf-8", "surrogateescape").split("\0")
        return dict(zip(parts[1::2], parts[0::2], strict=False))

    def names(self, old: str, new: str) -> list[str]:
        return list(self.entries(old, new))

    def fetch_main(self, *, needed: bool = True) -> str:
        done = self.run("fetch", "-q", "--no-tags", "origin",
                        "+refs/heads/main:refs/remotes/origin/main")  # fmt: skip
        main = self.sha("refs/remotes/origin/main")
        if done.returncode and (needed or not main):
            raise ArcError(f"origin/main could not be read: {done.stderr.strip()[-300:]}")
        if done.returncode:
            say(f"origin/main could not be refreshed, so this uses the copy at {main[:12]}.")
        return main

    def moved(self, old: str, new_main: str) -> str:
        count = self.git("rev-list", "--count", f"{old}..{new_main}")
        return f"main moved by {count} commit{'' if count == '1' else 's'}"

    @contextlib.contextmanager
    def scratch_objects(self) -> Iterator[None]:
        """Composing writes objects; a command that only reads keeps them out of the repository."""
        saved = self.env
        with tempfile.TemporaryDirectory(prefix="arc-objects-") as scratch:
            self.env = {
                **saved,
                "GIT_OBJECT_DIRECTORY": scratch,
                "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(self.common / "objects"),
            }
            self.derived.clear()
            try:
                yield
            finally:
                self.env = saved
                self.derived.clear()

    def normal(self, treeish: str, main: str) -> str:
        """The tree with main's copy of everything derived, so that none of it can conflict."""
        key = (treeish, main)
        if key not in self.derived:
            edits = []
            # Only what differs needs an edit, and one comparison names it, with both blobs.
            differing = self.differing(main, treeish)
            for path in DERIVED:
                if path not in differing:
                    continue
                main_mode, mode, main_blob, blob = differing[path].lstrip(":").split()[:4]
                if path in BUILT:
                    # Mode 000000, for a file main does not have, takes it out.
                    edits.append(f"{main_mode} {main_blob}\t{path}")
                elif mode != "000000" and main_mode != "000000":
                    data = self.blob_of(blob)
                    span = SPANS[path](data)
                    new = self.part_of(path, self.blob_of(main_blob))
                    # A file whose derived part does not have its known form is source, whole.
                    if span and new is not None and data[slice(*span)] != new:
                        done = self.raw("hash-object", "-w", "--stdin", "--no-filters",
                                        data=data[:span[0]] + new + data[span[1]:])  # fmt: skip
                        edits.append(f"{mode} {done.stdout.decode().strip()}\t{path}")
            self.derived[key] = self.replaced(treeish, edits)
        return self.derived[key]

    def differing(self, main: str, treeish: str) -> dict[str, str]:
        """`entries`, whose failure names the side that cannot be read, and Git's reason."""
        try:
            return self.entries(main, treeish)
        except ArcError:
            for side in (main, treeish):
                self.git("ls-tree", side, "--", *BUILT)
            raise

    def replaced(self, treeish: str, edits: list[str]) -> str:
        """The tree with these index lines put in."""
        if not edits:
            return self.sha(treeish, "tree")
        with tempfile.TemporaryDirectory(prefix="arc-index-") as scratch:
            index = f"{scratch}/index"
            self.git("read-tree", treeish, GIT_INDEX_FILE=index)
            listed = ("\n".join(edits) + "\n").encode()
            self.git("update-index", "--index-info", data=listed, GIT_INDEX_FILE=index)
            return self.git("write-tree", GIT_INDEX_FILE=index)

    def derived_part(self, treeish: str, path: str) -> bytes | None:
        """The derived part of a partly derived file, or None when it lacks its known form."""
        return self.part_of(path, self.blob(treeish, path))

    def part_of(self, path: str, data: bytes) -> bytes | None:
        span = SPANS[path](data)
        return data[slice(*span)] if span else None

    def blob_of(self, name: str) -> bytes:
        """A blob by its own hash, so that one content is read once."""
        return self.fact("cat-file", "blob", name).stdout

    def blob(self, treeish: str, path: str) -> bytes:
        """What a file holds there; one that is not there is empty."""
        done = self.fact("cat-file", "blob", f"{treeish}:{path}")
        return done.stdout if done.returncode == 0 else b""

    def snapshot(self, worktree: Path) -> str:
        """The tree of what a worktree holds now, without touching its index."""
        own = Path(self.git("rev-parse", "--absolute-git-dir", cwd=worktree))
        with tempfile.TemporaryDirectory(prefix="arc-index-") as scratch:
            index = f"{scratch}/index"
            # With its own time: a newer one hides an edit made in the second of the checkout.
            shutil.copy2(own / "index", index)
            self.git("add", "-A", cwd=worktree, GIT_INDEX_FILE=index)
            return self.git("write-tree", cwd=worktree, GIT_INDEX_FILE=index)


def read_arc(repo: Repo, name: str) -> Arc:
    path = repo.home / "arcs" / f"{name}.md"
    if path.is_file():
        return parse_record(name, path.read_text(encoding="utf-8"))
    done = repo.run("show", f"arcs:{name}.md")
    if done.returncode:
        raise ArcError(f"there is no record of `{name}`: neither {path} nor `arcs:{name}.md`")
    return parse_record(name, done.stdout)
