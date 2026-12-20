#!/usr/bin/env python3
"""Compute each group's conflict surfaces and decide which group may enter the queue.

A serial surface (the built page, the shipped SKILL.md, config.py, the flaky ledger)
admits one landing unit at a time, in plan order. A unit is one independent PR,
or one native stack (groups that share `stack` in state), which lands in one queue run with each
layer carrying its own generated files. Compass tracks the fingerprint for merge groups
(cards/land.md), outside plan order. `claim` records a group's surfaces from its diff,
`can-queue` says whether its unit is first in line for every surface it holds, `can-stack` refuses
a parent still in review, and `next` names the unit that rebases and regenerates after a landing.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path
from typing import Any

import bdlib
from bdlib import BurndownError


def stamp_files(repo: Path, profile: dict[str, Any]) -> list[str]:
    """Files in the Codex parser fingerprint, read from the repository's own stamp script."""
    command = profile["surfaces"].get("fingerprint_command") or []
    if not command:
        # A repository with no fingerprint; an empty argv would start an interactive Python.
        return []
    failure = (
        "could not check the fingerprint claim. Check the profile command and retry "
        "with --repo pointing to a checkout containing the fingerprint script."
    )
    try:
        done = subprocess.run(
            [sys.executable, *command],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise BurndownError(failure) from error
    files = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    if not files:
        raise BurndownError(failure)
    return files


def classify(paths: list[str], profile: dict[str, Any], fingerprint: list[str]) -> list[str]:
    rules: dict[str, list[str]] = profile["surfaces"]["globs"]
    found: set[str] = set()
    for path in paths:
        for surface, globs in rules.items():
            if any(fnmatch.fnmatch(path, glob) for glob in globs):
                found.add(surface)
        if path in fingerprint:
            found.add("fingerprint")
    return sorted(found)


def changed_paths(repo: Path, base: str, head: str) -> list[str]:
    merge_base = bdlib.git(repo, "merge-base", base, head).strip()
    return [
        p for p in bdlib.git(repo, "diff", "--name-only", f"{merge_base}..{head}").splitlines() if p
    ]


def unit_of(state: dict[str, Any], group: str) -> str:
    """The landing unit: the group's stack when it has one, else the group itself."""
    record = state.get("groups", {}).get(group, {})
    return f"stack:{record['stack']}" if record.get("stack") else group


def holders(state: dict[str, Any], surface: str) -> list[tuple[int, str]]:
    """Landing units holding a surface, earliest plan order first (a stack at its lowest layer)."""
    first: dict[str, int] = {}
    for name, group in state.get("groups", {}).items():
        if surface in group.get("surfaces", []) and group.get("stage") not in bdlib.DONE:
            unit = unit_of(state, name)
            first[unit] = min(first.get(unit, 1 << 30), int(group.get("order", 0)))
    return sorted((order, unit) for unit, order in first.items())


def can_queue(state: dict[str, Any], group: str, serial: list[str]) -> tuple[bool, list[str]]:
    record = state["groups"].get(group)
    if record is None:
        raise BurndownError(f"no group {group}")
    waits = []
    unit = unit_of(state, group)
    for surface in record.get("surfaces", []):
        if surface not in serial:
            continue
        line = holders(state, surface)
        if line and line[0][1] != unit:
            waits.append(f"{surface}: {line[0][1]} lands first")
    return not waits, waits


def can_stack(state: dict[str, Any], group: str, parent: str) -> tuple[bool, str]:
    record = state["groups"].get(parent)
    if record is None:
        raise BurndownError(f"no group {parent}")
    if record.get("stage") in ("REVIEW", "FIX"):
        return False, f"{parent} is in {record['stage']}; stack {group} after its review settles"
    return True, f"{group} may stack on {parent}"


def next_after_landing(
    state: dict[str, Any], profile: dict[str, Any], serial: list[str]
) -> list[str]:
    lines = []
    for surface in serial:
        line = holders(state, surface)
        if not line:
            continue
        name = line[0][1]
        regen = profile["surfaces"]["regen"].get(surface)
        step = f"; regenerate with: {regen}" if regen else ""
        lines.append(f"{surface}: {name} is next; rebase it onto main{step}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("surfaces", help="print the surfaces a diff touches")
    p.add_argument("--repo", default=".")
    p.add_argument("--base", default="origin/main")
    p.add_argument("--head", default="HEAD")
    p = sub.add_parser("claim", help="record a group's surfaces from its diff")
    p.add_argument("run_dir")
    p.add_argument("group")
    p.add_argument("--repo", default=".")
    p.add_argument("--base", default="origin/main")
    p.add_argument("--head", default="HEAD")
    for name in ("can-queue", "next"):
        p = sub.add_parser(name)
        p.add_argument("run_dir")
        if name == "can-queue":
            p.add_argument("group")
    p = sub.add_parser("can-stack")
    p.add_argument("run_dir")
    p.add_argument("group")
    p.add_argument("--on", required=True)
    args = parser.parse_args(argv)
    try:
        profile = bdlib.load_profile()
        serial = list(profile["surfaces"]["serial"])
        if args.command in ("surfaces", "claim"):
            repo = Path(args.repo).resolve()
            paths = changed_paths(repo, args.base, args.head)
            found = classify(paths, profile, stamp_files(repo, profile))
            print(" ".join(found) or "none")
            if args.command == "claim":
                run_dir = bdlib.run_path(args.run_dir)
                with bdlib.update_state(run_dir) as state:
                    state["groups"].setdefault(args.group, {"stage": "PLAN"})["surfaces"] = found
                    bdlib.append_event_unlocked(
                        run_dir, "surfaces", group=args.group, surfaces=found
                    )
                    for surface in found:
                        if surface in serial:
                            mine = unit_of(state, args.group)
                            line = [n for _, n in holders(state, surface) if n != mine]
                            if line:
                                print(f"shares {surface} with {', '.join(line)}: one PR at a time")
            return 0
        state = bdlib.read_state(bdlib.run_path(args.run_dir))
        if args.command == "can-queue":
            ok, waits = can_queue(state, args.group, serial)
            print("QUEUE" if ok else "WAIT: " + "; ".join(waits))
            return 0 if ok else 1
        if args.command == "can-stack":
            ok, message = can_stack(state, args.group, args.on)
            print(("OK: " if ok else "REFUSE: ") + message)
            return 0 if ok else 1
        for text in next_after_landing(state, profile, serial) or ["no serial surface is waiting"]:
            print(text)
    except BurndownError as error:
        print(f"surface_lock: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
