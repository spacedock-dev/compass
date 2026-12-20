#!/usr/bin/env python3
"""Run only the suites a change can fail, record what ran and what it saved, and tally misses.

`run <worktree> --base <ref>` asks the repository's scope command (the profile's
`suites.scope_command`, Compass's `scripts/ci_scope.py`) which lanes the diff against the merge
base turns on, uncommitted and untracked files included, then runs each profile suite whose lane
is on through the suite lock and names every suite it skips with the reason. A suite that also
lists `paths` or `reach` runs only when a changed path matches one of `paths`, or
`affected_tests.py` finds a test matching `reach`. With neither match, `fingerprint_run` can
substitute a focused command for fingerprint edits. A suite with no `lanes` is chosen by those
alone, and `{dir}` in its command runs it once per changed top-level folder holding a
package.json, or once per such folder when a changed path matches its `every_dir`. It FAILS OPEN:
no changed paths, a scope command that fails, does not print a lane a suite names, or turns on a
lane neither a suite nor `suites.known_lanes` names, or any error working out a narrowing runs
every suite. `--dry-run` prints the plan.

Each run appends a `suite_run` event with the lanes, the skipped suites with their estimated
seconds, and each suite's wall time. `miss` records a failure a skipped suite or an affected-test
list did not catch; `summary` prints time run, time saved and the misses.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import affected_tests
import bdlib
import suite_lock
import surface_lock
from bdlib import BurndownError

RUN_EVENT = "suite_run"
MISS_EVENT = "suite_miss"
# Outputs of a scope command that are lists or job maps, never lanes.
NOT_LANES = frozenset({"jobs", "frontend_docs_tests"})


@dataclass
class Decision:
    name: str
    command: str
    reason: str
    run: bool
    estimate_s: float = 0.0
    commands: list[str] = field(default_factory=list)


def read_lanes(text: str) -> dict[str, bool]:
    lanes = {}
    for line in text.splitlines():
        name, sep, value = line.partition("=")
        if sep and name.isidentifier() and name not in NOT_LANES:
            lanes[name] = value.strip() == "true"
    return lanes


def ask_scope(worktree: Path, command: list[str], paths: list[str]) -> tuple[dict[str, bool], str]:
    """The lanes the scope command prints, or ({}, why it failed)."""
    if not command:
        return {}, "this profile names no scope command"
    try:
        done = subprocess.run(
            [sys.executable, *command, *paths],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {}, f"scope command failed: {error}"
    lanes = read_lanes(done.stdout)
    if done.returncode != 0 or not lanes:
        return {}, f"scope command exited {done.returncode} with no lanes"
    return lanes, ""


def top_dirs(worktree: Path, paths: list[str], every_when: list[str] | None = None) -> list[str]:
    """Changed top-level folders holding a package.json; every such folder when none changed or
    a changed path matches one of `every_when`."""
    every = sorted(
        p.name
        for p in worktree.iterdir()
        if p.is_dir() and not p.name.startswith(".") and (p / "package.json").is_file()
    )
    if not paths or any(fnmatch.fnmatch(p, g) for p in paths for g in every_when or []):
        return every
    changed = {path.split("/", 1)[0] for path in paths if "/" in path}
    return [d for d in every if d in changed]


def decide(
    worktree: Path,
    paths: list[str],
    profile: dict[str, Any],
    lanes: dict[str, bool],
    fail_open: str,
) -> list[Decision]:
    decisions = []
    for suite in (profile.get("suites") or {}).get("commands") or []:
        name, command = suite["name"], suite["run"]
        wanted = list(suite.get("lanes", []))
        decision = Decision(
            name, command, "", run=True, estimate_s=float(suite.get("typical_s", 0))
        )
        if fail_open:
            decision.reason = f"fail open: {fail_open}"
        elif wanted and not any(lanes.get(lane) for lane in wanted):
            decision.run = False
            decision.reason = f"lane {' or '.join(wanted)} is off"
        else:
            decision.run, decision.reason = narrowed(worktree, paths, suite)
            if not decision.run and suite.get("fingerprint_run"):
                try:
                    files = surface_lock.stamp_files(worktree, profile)
                except BurndownError as error:
                    decision.run, decision.reason = True, f"fail open: {error}"
                else:
                    if set(paths).intersection(files):
                        decision.run, decision.reason = True, "fingerprint changed"
                        decision.command = suite["fingerprint_run"]
        if decision.run:
            decision.commands = expand(
                worktree, decision.command, [] if fail_open else paths, suite.get("every_dir")
            )
            if not decision.commands:
                decision.run = False
                decision.reason = "no changed folder holds a package"
        decisions.append(decision)
    return decisions


def narrowed(worktree: Path, paths: list[str], suite: dict[str, Any]) -> tuple[bool, str]:
    globs, reach = suite.get("paths"), suite.get("reach")
    on = "lane on" if suite.get("lanes") else "selected by path"
    if not (globs or reach):
        return True, on
    if globs:
        hit = next((p for p in paths for g in globs if fnmatch.fnmatch(p, g)), None)
        if hit:
            return True, f"{on}; {hit} matches"
        if not reach:
            return False, f"no changed path matched {', '.join(globs)}"
    try:
        if reach:
            found = affected_tests.affected(worktree, paths, [reach])
            if found:
                return True, f"{on}; {len(found)} of its tests reach the change"
    except (OSError, ValueError, BurndownError, subprocess.SubprocessError) as error:
        return True, f"fail open: {error}"
    return False, "no changed path or test of this suite reaches the change"


def expand(
    worktree: Path, command: str, paths: list[str], every_when: list[str] | None = None
) -> list[str]:
    if "{dir}" not in command:
        return [command]
    return [command.replace("{dir}", d) for d in top_dirs(worktree, paths, every_when)]


def plan(
    worktree: Path, base: str, profile: dict[str, Any]
) -> tuple[list[Decision], dict[str, Any]]:
    config = profile.get("suites") or {}
    suites = config.get("commands") or []
    try:
        paths = affected_tests.changed_files(worktree, base)
    except BurndownError as error:
        paths, fail_open = [], f"cannot read the change: {error}"
    else:
        fail_open = "" if paths else "no changed paths"
    lanes: dict[str, bool] = {}
    named = sorted({lane for suite in suites for lane in suite.get("lanes", [])})
    if not fail_open and named:
        lanes, fail_open = ask_scope(worktree, config.get("scope_command") or [], paths)
        # A renamed or retired lane would otherwise read as off and skip its suite.
        missing = [lane for lane in named if lane not in lanes]
        if missing and not fail_open:
            fail_open = f"the scope command prints no {', '.join(missing)} lane"
        # A lane newer than the profile may gate a suite it does not know: run everything.
        known = {*named, *config.get("known_lanes", [])}
        unknown = sorted(lane for lane, on in lanes.items() if on and lane not in known)
        if unknown and not fail_open:
            fail_open = f"the scope command turns on unknown lane {', '.join(unknown)}"
    decisions = decide(worktree, paths, profile, lanes, fail_open)
    context = {
        "base": base,
        "changed": len(paths),
        "lanes_on": sorted(k for k, v in lanes.items() if v),
        "lanes_off": sorted(k for k, v in lanes.items() if not v),
        "fail_open": fail_open,
    }
    return decisions, context


def measured_estimates(run_dir: Path | None) -> dict[str, float]:
    """The last wall time this run measured for each suite, which beats the profile's seed."""
    found: dict[str, float] = {}
    if run_dir is None:
        return found
    for event in bdlib.read_jsonl(run_dir / bdlib.EVENTS):
        if event.get("type") == RUN_EVENT:
            for suite in event.get("suites", []):
                if suite.get("ran") and suite.get("exit") == 0:
                    found[suite["name"]] = float(suite.get("wall_s", 0))
    return found


def cmd_run(args: argparse.Namespace) -> int:
    worktree = args.worktree.resolve()
    profile = bdlib.load_profile()
    run_dir = bdlib.run_path(args.run_dir) if args.run_dir else None
    decisions, context = plan(worktree, args.base, profile)
    measured = measured_estimates(run_dir)
    for d in decisions:
        d.estimate_s = measured.get(d.name, d.estimate_s)
        verb = "run " if d.run else "skip"
        print(f"{verb}  {d.name}: {d.reason}")
        for command in d.commands:
            print(f"        {command}")
    if context["fail_open"]:
        print(f"sized_suites: fail open ({context['fail_open']}); every suite runs")
    if args.dry_run:
        return 0
    lock = Path(args.lock) if args.lock else (run_dir / "suite.lock" if run_dir else None)
    records, worst = [], 0
    started = time.monotonic()
    for d in decisions:
        record: dict[str, Any] = {"name": d.name, "ran": d.run, "reason": d.reason}
        if not d.run:
            record["estimate_s"] = round(d.estimate_s, 1)
        wall, code = 0.0, 0
        for command in d.commands:
            one, took = suite_lock.run_locked(
                ["/bin/sh", "-c", command],
                lock or suite_lock.default_lock(),
                cwd=worktree,
            )
            wall += took
            code = code or one
        if d.run:
            record.update(wall_s=round(wall, 1), exit=code)
            print(f"sized_suites: {d.name} exited {code} after {wall:.0f}s", flush=True)
        worst = worst or code
        records.append(record)
    if run_dir is not None:
        bdlib.append_event(
            run_dir,
            RUN_EVENT,
            group=args.group,
            head=bdlib.git(worktree, "rev-parse", "HEAD", check=False).strip(),
            suites=records,
            wall_s=round(time.monotonic() - started, 1),
            saved_s=round(sum(r.get("estimate_s", 0) for r in records), 1),
            **context,
        )
    return worst


def cmd_miss(args: argparse.Namespace) -> int:
    run_dir = bdlib.run_path(args.run_dir)
    bdlib.append_event(
        run_dir,
        MISS_EVENT,
        group=args.group,
        missed=args.missed,
        found_by=args.found_by,
        note=args.note or "",
    )
    print(f"recorded miss: {args.missed} (found by {args.found_by})")
    return 0


def summary_text(run_dir: Path) -> str:
    runs, misses = [], []
    for event in bdlib.read_jsonl(run_dir / bdlib.EVENTS):
        if event.get("type") == RUN_EVENT:
            runs.append(event)
        elif event.get("type") == MISS_EVENT:
            misses.append(event)
    ran = sum(float(s.get("wall_s", 0)) for r in runs for s in r.get("suites", []))
    saved = sum(float(r.get("saved_s", 0)) for r in runs)
    opened = sum(1 for r in runs if r.get("fail_open"))
    lines = [
        (
            f"Suite runs: {len(runs)} ({opened} failed open), "
            f"{bdlib.fmt_minutes(ran)} run, about {bdlib.fmt_minutes(saved)} skipped"
        )
    ]
    for r in runs:
        skipped = [s["name"] for s in r.get("suites", []) if not s.get("ran")]
        lines.append(
            f"  {r.get('group') or '-'} {str(r.get('head', ''))[:10]}: lanes "
            f"{', '.join(r.get('lanes_on', [])) or 'none'}; skipped {', '.join(skipped) or 'none'}"
        )
    lines.append(f"Misses: {len(misses)}")
    lines.extend(
        f"  {m.get('group') or '-'}: {m.get('missed')} (found by {m.get('found_by')})"
        + (f": {m['note']}" if m.get("note") else "")
        for m in misses
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="run the suites the change can fail")
    p.add_argument("worktree", type=Path)
    p.add_argument("--base", required=True)
    p.add_argument("--run-dir", default=os.environ.get("BURNDOWN_RUN_DIR"))
    p.add_argument("--group")
    p.add_argument("--lock")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("miss", help="record a failure a skipped suite or module list missed")
    p.add_argument("run_dir")
    p.add_argument("--group")
    p.add_argument("--missed", required=True, help="the suite or test module that missed")
    p.add_argument("--found-by", required=True, help="what caught it: CI, a full suite, a lens")
    p.add_argument("--note")
    p.set_defaults(func=cmd_miss)
    p = sub.add_parser("summary", help="time run, time saved and misses")
    p.add_argument("run_dir")
    p.set_defaults(func=lambda a: print(summary_text(bdlib.run_path(a.run_dir))) or 0)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BurndownError as error:
        print(f"sized_suites: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
