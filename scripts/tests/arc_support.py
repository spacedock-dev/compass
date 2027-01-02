"""Fixtures for the arc skill's tests: a temporary origin and clone, a record, and a stub `gh`.

Real temporary Git repositories stand in for this one, a stub `gh` on PATH for GitHub, and a small
script for the page build, so nothing reaches the network. This module holds no test of its own.
"""

from __future__ import annotations

import atexit
import contextlib
import functools
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/arc/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import arc
import arc_board
import arc_candidate
from arc_git import BUILT, FIXTURE, PAGE_RECORD, STAMP_TABLE

if TYPE_CHECKING:
    from tests.burndown_support import GIT_ENV, TempDirTest, commit, git, make_repo
else:
    from burndown_support import GIT_ENV, TempDirTest, commit, git, make_repo

IDENTITY = {
    "GIT_AUTHOR_NAME": "arc-test",
    "GIT_AUTHOR_EMAIL": "arc-test@example.invalid",
    "GIT_COMMITTER_NAME": "arc-test",
    "GIT_COMMITTER_EMAIL": "arc-test@example.invalid",
}
HEADER = """# demo

- **Purpose:** the board says why it waits
- **Owner:** Sam
- **Metric:** rows that say why
- **Read by:** count them
- **Target:** 90%
- **Reading:** not measured
- **Met:** no
- **Cap:** 5
- **Rhythm:** each morning
- **Next landing:** not chosen
- **Backlog:** not counted
- **Hold:** none

| Intent | Purpose | Needs | Range | Path | State | Check | Decision |
|---|---|---|---|---|---|---|---|
"""
LINES = [f"line {n}\n" for n in range(1, 31)]
BUILDER = """import pathlib
page = "".join(p.read_text() for p in sorted(pathlib.Path("src").glob("*.txt")))
for name in %r:
    pathlib.Path(name).write_text("BUILT\\n" + page)
"""
# `plan.json` holds each answer. `fail` maps the start of a command to its exit status and error.
STUB_GH = """import json, os, sys, time
folder = os.environ["GH_STUB"]
args = sys.argv[1:]
line = " ".join(args)
with open(folder + "/calls", "a") as log:
    log.write(line + "\\n")
plan = json.load(open(folder + "/plan.json"))
dequeue = "dequeuePullRequest" in line
if dequeue:
    open(folder + "/out", "w").close()
if args[:2] == ["pr", "merge"]:
    time.sleep(plan.get("merge_takes", 0))
for start, (code, words) in plan.get("fail", {}).items():
    if line.startswith(start) or (dequeue and start == "dequeue"):
        print(words, file=sys.stderr)
        sys.exit(code)
if dequeue:
    print("{}")
elif args[:2] == ["api", "graphql"]:
    if os.path.exists(folder + "/out") and "after" in plan:
        key = "after"
    else:
        key = "prs"
    answer = plan[key].pop(0) if len(plan[key]) > 1 else plan[key][0]
    json.dump(plan, open(folder + "/plan.json", "w"))
    if answer == "FAIL":
        sys.exit("no network")
    queue = plan["queue"] and {"entries": {"totalCount": len(plan["queue"]),
             "nodes": [{"pullRequest": {"number": n}} for n in plan["queue"]]}}
    if plan["queue"] == []:
        queue = {"entries": {"totalCount": 0, "nodes": []}}
    print(json.dumps({"data": {"repository": {"mergeQueue": queue, "pullRequest": answer}}}))
elif args[0] == "api" and "/rules/" in args[1]:
    print(json.dumps(plan["rules"]))
elif args[:2] == ["pr", "checks"]:
    rows = plan["required"] if "--required" in args else plan["checks"]
    print(json.dumps(rows))
    sys.exit(0 if all(r["bucket"] == "pass" for r in rows) else 8)
elif args[:2] == ["pr", "list"]:
    print(json.dumps(plan["open"]))
"""


def edited(lines: list[str], **changes: str) -> str:
    """The numbered file with some lines replaced: `edited(LINES, l3="x")`."""
    out = list(lines)
    for key, text in changes.items():
        out[int(key[1:]) - 1] = f"{text}\n"
    return "".join(out)


def fixture(stamp: str, case: str = "one") -> str:
    return json.dumps({"cases": {"a": case}, "parser_stamps": {"3.12": stamp}}, indent=2) + "\n"


def table(*entries: str, tail: str = "", inside: str = "") -> str:
    rows = "".join(f'    # why {e}\n    "{e}": (\n        "frozen"\n    ),\n' for e in entries)
    return (
        f'"""Stamps."""\n\nCOMPATIBLE_PARSER_STAMPS: dict[str, str] = {{\n{rows}{inside}}}\n{tail}'
    )


def page_record(size: str, *grew: str, above: str = "", tail: str = "The end.") -> str:
    grown = "".join(f"On 2026-12-20 the page grew by {g} bytes\nto say more.\n\n" for g in grew)
    bound = f"The packaged page may be at most **{size} bytes**."
    return f"# Sample\n\nIntro.\n\n{above}{grown}{bound}\n\n{tail}\n"


def write(repo: Path, name: str, text: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def kept_folder(prefix: str) -> Path:
    folder = tempfile.TemporaryDirectory(prefix=prefix)
    atexit.register(folder.cleanup)
    return Path(folder.name).resolve()


@functools.cache
def seed() -> Path:
    """An origin and a clone, made once and copied for each test."""
    folder = kept_folder("arc-seed-")
    _, repo = make_repo(folder)
    files = {
        "app.txt": "".join(LINES),
        "src/a.txt": "a\n",
        FIXTURE: fixture("main-1"),
        STAMP_TABLE: table("e1"),
        PAGE_RECORD: page_record("100", "10"),
        "scripts/ci_scope.py": "print('python=true\\nfrontend=false')\n",
        ".gitignore": "/arcs/\n.claude/worktrees/\n",
        **dict.fromkeys(BUILT, "BUILT\na\n"),
    }
    for name, text in files.items():
        write(repo, name, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "files")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "worktree", "add", "-q", "--detach", str(folder / "line"), "main")
    return folder


@functools.cache
def seed_main() -> str:
    return git(seed() / "clone", "rev-parse", "origin/main").strip()


def moved_copy(source: Path, to: Path) -> None:
    """Copy a clone and its worktrees; a worktree and its repository name each other by path."""
    shutil.copytree(source, to, dirs_exist_ok=True, symlinks=True)
    clone = to / "clone"
    for name in (
        *clone.glob(".git/worktrees/*/gitdir"),
        *clone.glob(".claude/worktrees/*/.git"),
        to / "line/.git",
    ):
        if name.is_file():
            name.write_text(name.read_text().replace(str(source), str(to)), encoding="utf-8")
    git(clone, "remote", "set-url", "origin", str(to / "origin.git"))


class ArcTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {**GIT_ENV, **IDENTITY}))
        self.stub = self.root / "gh"
        self.stub.mkdir()
        # This interpreter, without `site`: `env python3` can be a version manager's shim.
        (self.stub / "gh").write_text(f"#!{sys.executable} -S\n{STUB_GH}", encoding="utf-8")
        (self.stub / "gh").chmod(0o755 | stat.S_IXUSR)
        path = f"{self.stub}{os.pathsep}{os.environ['PATH']}"
        self.enterContext(mock.patch.dict(os.environ, {"PATH": path, "GH_STUB": str(self.stub)}))
        builder = self.root / "build.py"
        builder.write_text(BUILDER % (BUILT,), encoding="utf-8")
        build = ((sys.executable, str(builder)),)
        self.enterContext(mock.patch.object(arc_board, "BUILD", build))
        for check in ("STAMPS", "PAGE_BOUND"):
            self.enterContext(mock.patch.object(arc_candidate, check, ("true", check)))
        self.repo = self.root / "clone"
        self.lines = self.root / "line"
        self.start()

    def start(self) -> None:
        moved_copy(seed(), self.root)
        self.main = seed_main()

    def rev(self, name: str) -> str:
        return git(self.repo, "rev-parse", name).strip()

    def intent(self, name: str, start: str = "main", **files: str) -> str:
        """Commit files on the intent's own line and return the new tip."""
        branch = f"arc/demo/{name}"
        known = git(self.repo, "branch", "--list", branch).strip()
        git(self.lines, "checkout", "-q", *([branch] if known else ["-b", branch, start]))
        for path, text in files.items():
            write(self.lines, path, text)
        git(self.lines, "add", "-A")
        git(self.lines, "commit", "-q", "--allow-empty", "-m", name)
        git(self.lines, "checkout", "-q", "--detach")
        return self.rev(branch)

    def on_line(self, name: str, *args: str) -> str:
        """Run one git command on the intent's line and return the new tip."""
        git(self.lines, "checkout", "-q", f"arc/demo/{name}")
        git(self.lines, *args)
        git(self.lines, "checkout", "-q", "--detach")
        return self.rev(f"arc/demo/{name}")

    def advance(self, name: str, text: str) -> str:
        """Land something else on main, the way a sibling's landing does."""
        commit(self.repo, name, text, f"main changes {name}")
        git(self.repo, "push", "-q", "origin", "main")
        return self.rev("main")

    def squash(self, tip: str) -> str:
        git(self.repo, "merge", "-q", "--squash", tip)
        git(self.repo, "commit", "-q", "-m", "squash")
        git(self.repo, "push", "-q", "origin", "main")
        return self.rev("main")

    def record(self, *rows: str, **fields: str) -> None:
        text = HEADER
        for key, value in fields.items():
            label = key.replace("_", " ")
            text, count = re.subn(rf"(?m)^(- \*\*{label}:\*\*) .*$", rf"\1 {value}", text)
            self.assertEqual(count, 1, label)
        (self.repo / "arcs").mkdir(exist_ok=True)
        body = "".join(f"{row}\n" for row in rows)
        (self.repo / "arcs" / "demo.md").write_text(text + body, encoding="utf-8")

    def row(self, name: str, needs: str = "-", **cells: str) -> str:
        base = cells.get("base", self.main)
        span = cells.get("range", f"{base}..arc/demo/{name}")
        path, state = cells.get("path", "not chosen"), cells.get("state", "open")
        check, decision = cells.get("check", "not run"), cells.get("decision", "none")
        cell = f"{path} | {state} | {check} | {decision}"
        return f"| {name} | why {name} | {needs} | {span} | {cell} |"

    def arc(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = arc.main(["--repo-dir", str(self.repo), *args])
        return code, out.getvalue()

    def preview(self, *args: str) -> tuple[int, str]:
        return self.arc("preview", "demo", "--no-serve", *args)

    def status(self) -> str:
        code, text = self.arc("status", "demo")
        self.assertEqual(code, 0, text)
        return text

    @property
    def shown(self) -> Path:
        return self.repo / ".claude/worktrees/arc-demo-preview"

    @property
    def built(self) -> Path:
        return self.repo / ".claude/worktrees/arc-demo-candidate"

    def seal(self, *intents: str) -> tuple[int, str]:
        message = self.root / "message"
        message.write_text("feat: say why\n\nBecause.\n", encoding="utf-8")
        return self.arc("candidate", "demo", *intents, "--seal", "-F", str(message))

    def sealed(self, *intents: str) -> str:
        """Build and seal a candidate; its name."""
        code, text = self.arc("candidate", "demo", *intents)
        self.assertEqual(code, 0, text)
        code, text = self.seal(*intents)
        self.assertEqual(code, 0, text)
        self.said = text
        names = [intent for intent in intents if not intent.startswith("-")]
        return self.named("-".join(names))

    def named(self, landing: str) -> str:
        head = f"land/demo/{landing}"
        return f"{self.rev(f'{head}^{{tree}}')[:12]} on {self.rev(f'{head}^1')[:12]}"


class SealedTest(ArcTest):
    """Starts with intent `a` sealed. Sealing is slow, so it is done once and copied."""

    _seed: Path | None = None
    _sealed: tuple[str, str]

    def start(self) -> None:
        if SealedTest._seed is None:
            super().start()
            self.intent("a", **{"src/n.txt": "1\n", "app.txt": edited(LINES, l3="a")})
            self.record(self.row("a"))
            self.sealed("a")
            SealedTest._seed = kept_folder("arc-sealed-")
            for name in ("clone", "line", "origin.git"):
                shutil.copytree(self.root / name, SealedTest._seed / name, symlinks=True)
            source = str(self.root)
            for path in SealedTest._seed.rglob("*"):
                if path.name in ("gitdir", ".git") and path.is_file():
                    text = path.read_text().replace(source, str(SealedTest._seed))
                    path.write_text(text, encoding="utf-8")
            SealedTest._sealed = (self.main, self.named("a"))
        else:
            moved_copy(SealedTest._seed, self.root)
        self.main, self.name = SealedTest._sealed
