#!/usr/bin/env python3
"""Resolve a built-page conflict in a rebase onto main, the way AGENTS.md requires.

Run it in a worktree stopped mid-rebase whose built page, or the page-size record in the Sample
session design record, conflicts; or after `restack.sh` stopped to re-measure the page, with
`--base` naming the layer's parent, and commit what it stages. It takes the upstream side of the
built files, rebuilds them from the merged sources, and rewrites the record: every growth sentence
the base has stays, the branch keeps exactly one sentence, its last wording, carrying the net
growth against the base (even when an earlier step of the same rebase added one), and the bound
becomes the new size. It stages those files and leaves `git rebase --continue` to the caller.
A conflict in any other file, or a branch with no "the page grew by N bytes" sentence, is refused
before anything changes.
"""

from __future__ import annotations

import argparse
import re
import shlex
import subprocess
import sys
from pathlib import Path

WEB = "compass/skills/compass/compass_runtime/web"
PAGE = f"{WEB}/react.html"
BUILT = (PAGE, f"{WEB}/react.integrity.json", f"{WEB}/react-licenses.txt")
RECORD = "docs/design-sample-session.md"
GROWTH = re.compile(r"the page grew by [\d,]+ bytes")
BOUND = re.compile(r"^The packaged page may be at most \*\*[\d,]+ bytes\*\*\.$")


class RefusedError(Exception):
    pass


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise RefusedError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def split_conflicts(text: str) -> list[tuple[list[str], list[str]] | str]:
    """Lines outside conflicts as strings, each conflict as (ours, theirs). Takes merge, diff3 and
    zdiff3 markers; a diff3 base section is dropped."""
    parts: list[tuple[list[str], list[str]] | str] = []
    hunk: tuple[list[str], list[str]] | None = None
    side = ""
    for line in text.split("\n"):
        if line.startswith("<<<<<<< "):
            hunk, side = ([], []), "ours"
        elif hunk is not None and line.startswith("||||||| "):
            side = "base"
        elif hunk is not None and line == "=======":
            side = "theirs"
        elif hunk is not None and line.startswith(">>>>>>> "):
            parts.append(hunk)
            hunk = None
        elif hunk is None:
            parts.append(line)
        elif side == "ours":
            hunk[0].append(line)
        elif side == "theirs":
            hunk[1].append(line)
    if hunk is not None:
        raise RefusedError(f"{RECORD}: an unterminated conflict")
    return parts


def plan_record(text: str, base_lines: set[str]) -> tuple[list[str], str]:
    """The record resolved to the upstream side with this branch's growth sentences and the bound
    removed, and the branch's last wording, which `finish_record` puts back with the new figures."""

    def branch_growth(line: str) -> bool:
        return bool(GROWTH.search(line)) and line not in base_lines

    incoming: list[str] = []
    earlier: list[str] = []
    lines: list[str] = []
    for part in split_conflicts(text):
        if isinstance(part, str):
            earlier += [part] if branch_growth(part) else []
            lines.append(part)
            continue
        ours, theirs = part
        incoming += [line for line in theirs if branch_growth(line)]
        other = [
            line
            for line in theirs
            if line.strip()
            and line not in ours
            and not GROWTH.search(line)
            and not BOUND.match(line)
        ]
        if other:
            raise RefusedError(
                f"{RECORD}: the incoming side edits more than the page size: {other[0]!r}"
            )
        lines += ours
    wording = (incoming or earlier or [""])[-1]
    if not wording:
        raise RefusedError(
            f"{RECORD}: no 'the page grew by N bytes' sentence of this branch to carry"
        )
    kept = [line for line in lines if not branch_growth(line)]
    if not any(BOUND.match(line) for line in kept):
        raise RefusedError(f"{RECORD}: no 'The packaged page may be at most' line")
    return kept, wording


def finish_record(kept: list[str], wording: str, size: int, base_size: int) -> str:
    bound = f"The packaged page may be at most **{size:,} bytes**."
    growth = size - base_size
    # A branch that no longer grows the page against the base has no growth to record.
    block = f"{GROWTH.sub(f'the page grew by {growth:,} bytes', wording)}\n\n{bound}"
    block = block if growth > 0 else bound
    out: list[str] = []
    for line in kept:
        if BOUND.match(line):
            if block:
                out.append(block)
            block = ""
        else:
            out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def resolve(repo: Path, base: str, rebuild: list[str]) -> str:
    root = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    unmerged = [
        p for p in git(root, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if p
    ]
    others = [path for path in unmerged if path not in (*BUILT, RECORD)]
    if others:
        raise RefusedError(f"resolve these first, then run again: {', '.join(others)}")
    base_lines = set(git(root, "show", f"{base}:{RECORD}").splitlines())
    base_size = int(git(root, "cat-file", "-s", f"{base}:{PAGE}").strip())
    record = (root / RECORD).read_text(encoding="utf-8")
    kept, wording = plan_record(record, base_lines)
    built = [path for path in BUILT if path in unmerged]
    if built:
        git(root, "checkout", "--ours", "--", *built)
    if subprocess.run(rebuild, cwd=root, check=False).returncode:
        raise RefusedError(f"the rebuild failed: {shlex.join(rebuild)}; {RECORD} is unchanged")
    size = (root / PAGE).stat().st_size
    (root / RECORD).write_text(finish_record(kept, wording, size, base_size), encoding="utf-8")
    git(root, "add", "--", RECORD, *[path for path in BUILT if (root / path).exists()])
    change = f"{base_size:,} -> {size:,} bytes ({size - base_size:+,})"
    return f"{base} {change}; staged, continue the rebase"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".", help="the worktree stopped mid-rebase")
    parser.add_argument("--base", default="origin/main", help="what the branch is rebased onto")
    parser.add_argument(
        "--rebuild", default="pnpm -s build", help="the command that builds the page"
    )
    args = parser.parse_args(argv)
    try:
        print(resolve(Path(args.repo), args.base, shlex.split(args.rebuild)))
    except RefusedError as error:
        print(f"resolve_page: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
