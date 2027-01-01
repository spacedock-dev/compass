#!/usr/bin/env python3
"""Refuse a builder hand-back that is not ready for review.

A hand-back passes only when: the hand-back file names a commit that is the branch head, the
branch has commits beyond the base, the worktree is clean with no untracked files, and the file
has an "Unexplained failures" section. A failure listed there, or a line that reports a failure
and puts it down to load, flakiness or contention, that names a module the branch touches blocks
the hand-back: the coordinator reruns it alone on the base and the head before anything else. A
list of modules rerun alone, with no failure reported, does not.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import bdlib
from bdlib import BurndownError

SECTION_RE = re.compile(
    r"^\s{0,3}(#{1,6}\s*)?\**unexplained failures\**\s*:?\s*(.*)$", re.IGNORECASE
)
NONE_RE = re.compile(r"^[\s\-*]*(none|nothing|no unexplained failures|n/a)\.?\s*$", re.IGNORECASE)
# "Timing" is left out on purpose: builders name timing tests without blaming load. These are
# searched with test and file names taken out: a module rerun alone is test_harness_contention.
LOAD_RE = re.compile(
    r"flak|under load|contention|local load|passed (only )?on retry", re.IGNORECASE
)
# A blame counts only on a line that reports a failure; a flake or a pass on retry is one.
FAILURE_RE = re.compile(
    r"fail|error|time[ds]?[ -]?out|\bred\b|flak|on retry|did(n't| not) pass|broke|crash|\bhung\b"
    r"|traceback|exception|assert|in use|passed (alone|on its own|when rerun)",
    re.IGNORECASE,
)
# "Nothing passed only on retry" reports no flake. It must end its clause: "nothing ... except
# test_history" names one.
NO_RETRY_RE = re.compile(
    r"\b(nothing|none|no tests?) passed (only )?on retry(?=\s*(?:[.;)]|$))", re.IGNORECASE
)
# Test and file names: a token with an underscore, or a dot between two letters.
NAME_RE = re.compile(r"[\w./-]*(?:_|\w\.\w)[\w./-]*")
TOKEN_RE = re.compile(r"[A-Za-z_][\w./-]*")


@dataclass
class Verdict:
    ok: bool = True
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def refuse(self, reason: str) -> None:
        self.ok = False
        self.reasons.append(reason)


def section(text: str) -> list[str] | None:
    """The lines of the Unexplained failures section, or None when it is missing."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = SECTION_RE.match(line)
        if not match:
            continue
        body = [match.group(2)] if match.group(2).strip() else []
        for follow in lines[index + 1 :]:
            if re.match(r"^\s{0,3}#{1,6}\s", follow):
                break
            body.append(follow)
        return [line for line in body if line.strip()]
    return None


def module_names(paths: list[str]) -> set[str]:
    """Names a test id or path can use for each touched file: `config`, `test_config`."""
    names: set[str] = set()
    for raw in paths:
        stem = Path(raw).stem
        if not stem or stem == "__init__":
            continue
        base = stem.removeprefix("test_").removesuffix(".test").removesuffix(".stories")
        names.update({stem, base, f"test_{base}"})
    return names


def touched_names(line: str, touched: set[str]) -> set[str]:
    found: set[str] = set()
    for token in TOKEN_RE.findall(line):
        for part in re.split(r"[./]", token):
            if part in touched:
                found.add(part)
    return found


def blames_load(line: str) -> bool:
    """True when the line reports a failure and puts it down to load or flakiness."""
    prose = NO_RETRY_RE.sub(" ", NAME_RE.sub(" ", line))
    return bool(LOAD_RE.search(prose) and FAILURE_RE.search(prose))


def assess(text: str, touched_files: list[str]) -> Verdict:
    verdict = Verdict()
    body = section(text)
    touched = module_names(touched_files)
    if body is None:
        verdict.refuse('no "Unexplained failures" section; write "None" when there are none')
    elif not (len(body) == 1 and NONE_RE.match(body[0])):
        for line in body:
            if NONE_RE.match(line):
                continue
            names = touched_names(line, touched)
            if names:
                joined = ", ".join(sorted(names))
                verdict.refuse(
                    f"unexplained failure in a touched module ({joined}): {line.strip()}"
                )
            else:
                verdict.warnings.append(f"unexplained failure outside the change: {line.strip()}")
    for line in text.splitlines():
        if blames_load(line):
            names = touched_names(line, touched)
            if names:
                verdict.refuse(
                    "a failure put down to load or flakiness names a touched module "
                    f"({', '.join(sorted(names))}); rerun it alone on base and head: {line.strip()}"
                )
    return verdict


def check(handback: Path, worktree: Path, base: str) -> Verdict:
    verdict = Verdict()
    if not handback.is_file() or handback.stat().st_size == 0:
        verdict.refuse(f"hand-back file missing or empty: {handback}")
        return verdict
    text = handback.read_text(encoding="utf-8", errors="replace")
    head = bdlib.git(worktree, "rev-parse", "HEAD").strip()
    merge_base = bdlib.git(worktree, "merge-base", base, "HEAD").strip()
    ahead = bdlib.git(worktree, "rev-list", "--count", f"{merge_base}..HEAD").strip()
    if ahead == "0":
        verdict.refuse(f"the branch has no commits beyond {base}")
    shas = {s.lower() for s in re.findall(r"\b[0-9a-fA-F]{7,40}\b", text)}
    if not any(head.startswith(sha) for sha in shas):
        verdict.refuse(f"the hand-back does not name the branch head {head[:10]}")
    status = bdlib.git(worktree, "status", "--porcelain", "--untracked-files=all")
    if status.strip():
        count = len(status.splitlines())
        verdict.refuse(f"the worktree is not clean ({count} modified or untracked files)")
    touched = [
        p
        for p in bdlib.git(worktree, "diff", "--name-only", f"{merge_base}..HEAD").splitlines()
        if p
    ]
    content = assess(text, touched)
    verdict.reasons += content.reasons
    verdict.warnings += content.warnings
    verdict.ok = verdict.ok and content.ok
    return verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("handback")
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--run-dir", help="record the result as an event and on the job")
    parser.add_argument("--job")
    args = parser.parse_args(argv)
    try:
        verdict = check(Path(args.handback), Path(args.worktree), args.base)
    except BurndownError as error:
        print(f"check_handback: {error}", file=sys.stderr)
        return 2
    for reason in verdict.reasons:
        print(f"REFUSE: {reason}")
    for warning in verdict.warnings:
        print(f"WARN: {warning}")
    print("OK" if verdict.ok else "REFUSED")
    if args.run_dir:
        run_dir = bdlib.run_path(args.run_dir)
        with bdlib.update_state(run_dir) as state:
            if args.job and args.job in state.get("jobs", {}):
                state["jobs"][args.job]["handback_checked"] = "ok" if verdict.ok else "refused"
            bdlib.append_event_unlocked(
                run_dir, "handback_check", job=args.job, ok=verdict.ok, reasons=verdict.reasons
            )
    return 0 if verdict.ok else 1


if __name__ == "__main__":
    sys.exit(main())
