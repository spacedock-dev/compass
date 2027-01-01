#!/usr/bin/env python3
"""Keep one GitHub issue that says how the tests changed this week, worst news first.

    python3 scripts/fitness_weekly.py coverage --out DIR
    python3 scripts/fitness_weekly.py nightly --repo OWNER/NAME --out FILE
    python3 scripts/fitness_weekly.py publish --repo OWNER/NAME --data DIR [--dry-run]

`.github/workflows/weekly-tests.yml` runs `test_fitness.py` and `seeded_faults.py` in legs with a
read-only token, and `publish` reads what they left. It holds the issue token, so it runs nothing
from those legs and treats every file as data: it takes names and numbers from them, never text,
and writes each name as inline code, where Markdown is not read and nobody is mentioned. A leg that
left nothing readable is listed as not measured, never counted as zero.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_fitness

if TYPE_CHECKING:
    from collections.abc import Callable

    GitHub = Callable[..., str]

MARKER = "<!-- compass-weekly-test-report -->"
DATA = "<!-- compass-weekly-data"
AUTHOR = "github-actions[bot]"
TITLE = "Weekly test report"
# The legs `weekly-tests.yml` starts; `test_release_workflow.py` holds the two together.
LEGS = {"dashboard": 2, "scripts": 3, "vitest": 1, "storybook": 1}
FAULT_SHARDS = 4
NIGHTLY_HOURS = 36
BODY_LIMIT = 60_000  # GitHub refuses a body over 65,536 characters
SHOWN = 30
COUNTS = (
    ("python_tests", "Python tests", ("dashboard", "scripts")),
    ("vitest_tests", "Vitest tests", ("vitest",)),
    ("storybook_tests", "Storybook tests", ("storybook",)),
)
COVERAGE = (("python_coverage", "Python"), ("frontend_coverage", "Frontend"))
# What a malformed file from a leg raises.
BAD = (test_fitness.FitnessError, OSError, ValueError, KeyError, TypeError, AttributeError)


class GitHubError(Exception):
    """A call to GitHub that did not answer."""


def call_gh(args: list[str], body: str | None = None) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - our own arguments
            ["gh", *args],  # noqa: S607 - the runner's gh
            input=body,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        message = f"gh did not run: {type(error).__name__}"
        raise GitHubError(message) from error
    if done.returncode:
        message = done.stderr.strip()[:300]
        raise GitHubError(message)
    return done.stdout


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def number(value: object) -> float:
    found = float(value)  # type: ignore[arg-type]
    if not math.isfinite(found):
        message = "not a finite number"
        raise ValueError(message)
    return found


def code(name: object) -> str:
    """A name as inline code, on one line: nothing in it is Markdown or a mention there."""
    text = "".join(
        " " if c.isspace() else c
        for c in str(name)
        if c.isspace() or not unicodedata.category(c).startswith("C")
    )
    text = " ".join(text.replace("`", "'").split())
    return f"`{text[:200] or '?'}`"


def key(test: str) -> str:
    return hashlib.sha256(test.encode()).hexdigest()[:12]


def names(found: list[str]) -> str:
    more = f" and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    return ", ".join(map(code, found[:SHOWN])) + more


# ---------------------------------------------------------------------------- what the legs left


def load_leg(root: Path, data: Path, suite: str, leg: int) -> dict[str, Any]:
    folder = data / f"times-{suite}-{leg}"
    run = test_fitness.load_run(root, str(folder), with_lines=False)
    tests = [[str(test), str(module)] for test, module in run["tests"][suite]]
    times = {
        str(test): {
            "s": number(row["s"]),
            "cpu": number(row["cpu"]),
            "outcome": str(row["outcome"]),
        }
        for test, row in run["times"].items()
    }
    meta = {str(k): str(v) for k, v in read(folder / "meta.json").items() if k != "failed"}
    return {"tests": tests, "times": times, "meta": meta}


def gather_times(root: Path, data: Path, found: dict[str, Any]) -> None:
    run: dict[str, Any] = {"tests": {}, "times": {}, "lines": {}, "outcomes": {}}
    for suite, legs in LEGS.items():
        for leg in range(1, legs + 1):
            try:
                part = load_leg(root, data, suite, leg)
            except BAD:
                found["missing"].append(f"{suite} leg {leg} of {legs}: its tests and times")
                continue
            found["meta"] = found["meta"] or part["meta"]
            # Every leg discovers the whole suite and runs its share of it.
            run["tests"][suite] = part["tests"]
            found["legs"][suite] = found["legs"].get(suite, 0) + 1
            for test, row in part["times"].items():
                total = run["times"].setdefault(test, {"s": 0.0, "cpu": 0.0})
                total["s"] += row["s"]
                total["cpu"] += row["cpu"]
                run["outcomes"][test] = row["outcome"]
    found["run"] = run
    found["whole"] = {suite for suite, legs in LEGS.items() if found["legs"].get(suite) == legs}
    found["failed"] = sorted(t for t, outcome in run["outcomes"].items() if outcome == "failed")


def gather_areas(root: Path, found: dict[str, Any], over: float) -> None:
    run = found["run"]
    areas = test_fitness.load_areas(root)
    rows = test_fitness.figures(areas, run, over)
    orphans = test_fitness.by_area(areas, run)[1]
    if orphans:
        found["missing"].append(f"test modules with no area: {names(orphans)}")
    for area in areas:
        name, suite = area["area"], area["suite"]
        row = rows.get(name)
        if row is None:
            continue
        spent = "cpu_seconds" if suite in test_fitness.PYTHON_SUITES else "seconds"
        measured = {"tests": row["tests"]}
        if suite in found["whole"]:
            measured["cpu" if spent == "cpu_seconds" else "seconds"] = row[spent]
            if row["unrecorded"]:
                found["missing"].append(
                    f"the time of {row['unrecorded']} tests in {code(name)}, not in its total"
                )
        found["areas"][name] = measured
    for field, _, suites in COUNTS:
        if all(suite in run["tests"] for suite in suites):
            found["totals"][field] = sum(len(run["tests"][suite]) for suite in suites)
    for suite, tests in run["tests"].items():
        # Half the limit, not the limit: see `new_slow`.
        near = {t for t, _ in tests if run["times"].get(t, {}).get("s", 0.0) > over / 2}
        found["near_slow"][suite] = sorted(near)


def metrics(found: dict[str, Any], kind: str) -> list[str]:
    return [metric for metric in found["baseline"].get(kind, {}) if metric != "suites"]


def gather_coverage(data: Path, found: dict[str, Any]) -> None:
    sources = {
        "python_coverage": (data / "coverage-python/coverage.json", None),
        "frontend_coverage": (data / "coverage-frontend/meta.json", "frontend_coverage"),
    }
    for kind, label in COVERAGE:
        path, inside = sources[kind]
        try:
            value = read(path)
            value = value[inside] if inside else value
            # Only the metrics the baseline names: the file's own keys are its text.
            found[kind] = {metric: number(value[metric]) for metric in metrics(found, kind)}
        except BAD:
            found["missing"].append(f"{label} coverage")


def gather_faults(root: Path, data: Path, found: dict[str, Any]) -> None:
    planted = [
        str(entry["id"])
        for path in sorted((root / "scripts/faults").glob("*.json"))
        for entry in read(path)
    ]
    ran: dict[str, str] = {}
    for leg in range(1, FAULT_SHARDS + 1):
        try:
            rows = read(data / f"faults-{leg}/faults.json")
            ran.update({str(row["id"]): str(row["status"]) for row in rows})
        except BAD:
            found["missing"].append(f"faults leg {leg} of {FAULT_SHARDS}")
    found["faults"] = {
        "planted": len(planted),
        "ran": len([name for name in planted if name in ran]),
        "not_caught": {name: ran[name] for name in planted if ran.get(name, "caught") != "caught"},
        "not_run": [name for name in planted if name not in ran],
    }


def gather(root: Path, data: Path) -> dict[str, Any]:
    totals = read(root / test_fitness.AREAS / test_fitness.TOTALS)
    found: dict[str, Any] = {
        "missing": [],
        "meta": {},
        "legs": {},
        "areas": {},
        "totals": {},
        "near_slow": {},
        "limit": number(totals.get("cpu_limit_seconds", 2.0)),
        "baseline": totals,
    }
    gather_times(root, data, found)
    gather_areas(root, found, found["limit"])
    gather_coverage(data, found)
    gather_faults(root, data, found)
    try:
        night = read(data / "nightly/nightly.json")
        found["nightly"] = {
            "state": str(night["state"]),
            "url": str(night["url"]),
            "conclusion": str(night["conclusion"]),
            "failed": [(str(name), str(how)) for name, how in night["failed"]],
            "unrun": [str(name) for name in night["unrun"]],
            "running": bool(night["running"]),
        }
    except BAD:
        found["missing"].append("the nightly Quality Gate run on main")
        found["nightly"] = None
    return found


# ---------------------------------------------------------------------------- the last run


def previous_run(body: str) -> dict[str, Any]:
    """The block this script put at the top of the issue, or nothing."""
    match = re.match(rf"{re.escape(MARKER)}\s*{re.escape(DATA)}\s*(.*?)\s*-->", body, re.DOTALL)
    try:
        found = json.loads(match[1]) if match else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def remembered(found: dict[str, Any], before: dict[str, Any], date: str) -> dict[str, Any]:
    """This run's figures, with the last measured one kept wherever this run has none."""

    def kept(field: str) -> dict[str, Any]:
        old = before.get(field)
        return dict(old) if isinstance(old, dict) else {}

    block: dict[str, Any] = {"v": 1, "date": date, "totals": {**kept("totals"), **found["totals"]}}
    areas = kept("areas")
    for name, row in found["areas"].items():
        areas[name] = {**areas.get(name, {}), **row}
    block["areas"] = areas
    for kind, _ in COVERAGE:
        block[kind] = {**kept(kind), **found.get(kind, {})}
    slow = kept("slow")
    for suite, tests in found["near_slow"].items():
        keys = {key(test) for test in tests}
        if suite not in found["whole"]:
            keys |= set(slow.get(suite, []))
        slow[suite] = sorted(keys)
    block["slow"] = slow
    return block


def new_slow(found: dict[str, Any], before: dict[str, Any]) -> list[str] | None:
    """Tests over the limit now that were under half of it last time, or None with no earlier run.

    Half, because wall times move by a fifth between runs: on 2027-01-01, 445 tests took over 2s
    and 103 more took 1.6s to 2s, so a plain "over now, not before" named dozens every run.
    """
    old = before.get("slow")
    if not isinstance(old, dict):
        return None
    return sorted(
        (t for suite, tests in found["near_slow"].items() if suite in old for t in tests
         if found["run"]["times"][t]["s"] > found["limit"] and key(t) not in old[suite]),
        key=lambda test: (-found["run"]["times"][test]["s"], test),
    )  # fmt: skip


# ---------------------------------------------------------------------------- the words


def against(now: float | None, base: Any, last: Any, unit: str = "", digits: int = 0) -> str:
    """`(baseline B, +d; last run L, +d)`, saying which is missing rather than reading zero."""
    parts = []
    for label, other in (("baseline", base), ("last run", last)):
        if other is None:
            parts.append("no earlier run" if label == "last run" else "no baseline")
            continue
        change = "" if now is None else f", {number(now) - number(other):+.{digits}f}{unit}"
        parts.append(f"{label} {number(other):.{digits}f}{unit}{change}")
    return f"({'; '.join(parts)})"


def nightly_lines(night: dict[str, Any] | None) -> tuple[list[str], str]:
    """The section, and the line for "What slipped" when there is something to say."""
    if night is None:
        return ["Not measured."], ""
    url = night["url"] if re.fullmatch(r"https://github\.com/[\w./-]+", night["url"]) else ""
    lines = ["A newer run is still going."] if night["running"] else []
    if night["state"] == "missing":
        lines.append(
            f"The latest nightly run is missing: none finished in the last {NIGHTLY_HOURS} hours."
        )
        if url:
            lines.append(f"The last one that did: {url}")
        return lines, "The nightly Quality Gate run on main is missing."
    lines.append(f"Run {url}: {code(night['conclusion'])}.")
    lines += [f"- Failed: {code(name)} ({code(how)})" for name, how in night["failed"]]
    if night["unrun"]:
        lines.append(f"- Did not run, no runner: {names(night['unrun'])}")
    slipped = ""
    if night["failed"]:
        slipped = f"Nightly Quality Gate jobs failed or cancelled on main: {len(night['failed'])}."
    elif night["conclusion"] != "success":
        if night["unrun"]:
            lines.append("The run is not green, but nothing that ran failed.")
        else:
            slipped = f"The nightly Quality Gate on main ended {code(night['conclusion'])}."
            lines.append("No job is named as failed; open the run.")
    return lines, f"{slipped} {url}".strip() if slipped else ""


def fault_lines(faults: dict[str, Any]) -> list[str]:
    caught = f"{len(faults['not_caught'])} no test caught."
    lines = [f"{faults['planted']} planted, {faults['ran']} run, {caught}"]
    lines += [f"- {code(name)}: {code(status)}" for name, status in faults["not_caught"].items()]
    if faults["not_run"]:
        lines.append(f"Not run ({len(faults['not_run'])}): {names(faults['not_run'])}")
    return lines


def ceiling_lines(found: dict[str, Any], ceilings: dict[str, Any]) -> tuple[list[str], list[str]]:
    lines, over = [], []
    for field, label, _ in COUNTS:
        limit, now = ceilings[field], found["totals"].get(field)
        if now is None:
            lines.append(f"- {label}: not measured (ceiling {limit})")
        elif now > limit:
            over.append(f"{label}: {now}, over the ceiling of {limit}")
            lines.append(f"- {over[-1]}")
        else:
            lines.append(f"- {label}: {now}, within the ceiling of {limit}")
    points = ceilings["coverage_points_under_baseline"]
    for kind, label in COVERAGE:
        for metric in metrics(found, kind):
            base, now = found["baseline"][kind][metric], found.get(kind, {}).get(metric)
            if now is not None and base - now > points:
                over.append(
                    f"{label} {metric} coverage: {now:.1f}%, more than {points} points under the"
                    f" baseline of {base:.1f}%"
                )
                lines.append(f"- {over[-1]}")
    return lines, over


def slow_lines(found: dict[str, Any], fresh: list[str] | None) -> list[str]:
    times = found["run"]["times"]

    def row(test: str) -> str:
        spent = times[test]
        cpu = f" ({spent['cpu']:.1f}s CPU)" if spent["cpu"] else ""
        return f"- {spent['s']:.1f}s{cpu} {code(test)}"

    slowest = sorted(times, key=lambda test: (-times[test]["s"], test))[:10]
    lines = ["Ten slowest, by wall time:", *(map(row, slowest) if slowest else ["Not measured."])]
    limit = found["limit"]
    lines += ["", f"New over {limit:g}s (under {limit / 2:g}s or absent at the last run):"]
    if fresh is None:
        lines.append("No earlier run to compare with.")
    else:
        lines += [*map(row, fresh[:SHOWN])] or ["None."]
        if len(fresh) > SHOWN:
            lines.append(f"- and {len(fresh) - SHOWN} more")
    return lines


def coverage_lines(found: dict[str, Any], before: dict[str, Any]) -> list[str]:
    lines = []
    for kind, label in COVERAGE:
        old = before.get(kind, {})
        for metric in metrics(found, kind):
            base, now = found["baseline"][kind][metric], found.get(kind, {}).get(metric)
            shown = "not measured" if now is None else f"{now:.1f}%"
            lines.append(
                f"- {label} {metric}: {shown} {against(now, base, old.get(metric), digits=1)}"
            )
    return lines


def area_lines(root: Path, found: dict[str, Any], before: dict[str, Any]) -> list[str]:
    rows = []
    for area in test_fitness.load_areas(root):
        name, suite = area["area"], area["suite"]
        base, now = area.get("baseline", {}), found["areas"].get(name, {})
        last = before.get("areas", {}).get(name, {})
        python = suite in test_fitness.PYTHON_SUITES
        field, in_base, label = (
            ("cpu", "cpu_seconds", "CPU") if python else ("seconds", "seconds", "wall time")
        )
        tests = now.get("tests")
        spent = now.get(field)
        text = (
            f"- {code(name)}: tests {'not measured' if tests is None else tests}"
            f" {against(tests, base.get('tests'), last.get('tests'))};"
            f" {label} {'not measured' if spent is None else f'{spent:.1f}s'}"
            f" {against(spent, base.get(in_base), last.get(field), 's', 1)}"
        )
        grown = (tests or 0) - base.get("tests", 0) if tests is not None else 0
        rows.append((-grown, -((spent or 0) - base.get(in_base, 0)), name, text))
    return [row[-1] for row in sorted(rows)]


def unmeasured_lines(root: Path, found: dict[str, Any]) -> list[str]:
    """What this run lost, then what no run measures, which is not something that slipped."""
    lines = [f"- {line}" for line in found["missing"]]
    node = test_fitness.not_run_by_unittest(root)
    if node:
        lines.append(f"- Never measured: {node} *.test.mjs files, which `test_fitness.py` skips.")
    return lines or ["Nothing."]


def render(
    root: Path, found: dict[str, Any], before: dict[str, Any], date: str, run_url: str
) -> str:
    ceilings = read(root / test_fitness.AREAS / "ceilings.json")
    fresh = new_slow(found, before)
    night, night_slipped = nightly_lines(found["nightly"])
    ceiling, over = ceiling_lines(found, ceilings)
    slipped = []
    if found["missing"]:
        slipped.append(f"Not measured this run: {len(found['missing'])}. See Not measured.")
    slipped += [night_slipped] if night_slipped else []
    faults = found["faults"]
    if faults["not_caught"]:
        slipped.append(f"Planted faults no test caught: {len(faults['not_caught'])}.")
    if found["failed"]:
        slipped.append(f"Tests that failed while measuring: {len(found['failed'])}.")
    slipped += over
    times = found["run"]["times"]
    slipped += [
        f"New slow test, {times[test]['s']:.1f}s: {code(test)}" for test in (fresh or [])[:10]
    ]
    for field, label, _ in COUNTS:
        now, last = found["totals"].get(field), before.get("totals", {}).get(field)
        if now is not None and last is not None and now > last:
            slipped.append(f"{label} grew by {now - last} since the last run, to {now}.")

    meta = found["meta"]
    run = f" [The run]({run_url})." if run_url else ""
    about = (
        f"Measured {date} at {code(meta.get('commit', 'unknown'))} on"
        f" {code(meta.get('platform', 'unknown'))}. The committed times are from"
        f" {code(found['baseline'].get('platform', 'unknown'))}, so compare them loosely.{run}"
    )
    sections = (
        ("What slipped", [f"- {line}" for line in slipped] or ["Nothing."]),
        ("Nightly gate on main", night),
        ("Not measured", unmeasured_lines(root, found)),
        ("Seeded faults", fault_lines(faults)),
        ("Tests that failed", [f"- {code(t)}" for t in found["failed"][:SHOWN]] or ["None."]),
        ("Ceilings", ceiling),
        ("Slow tests", slow_lines(found, fresh)),
        ("Coverage", coverage_lines(found, before)),
        ("Areas", area_lines(root, found, before)),
    )
    block = json.dumps(remembered(found, before, date), separators=(",", ":"), sort_keys=True)
    head = f"{MARKER}\n{DATA}\n{block}\n-->\n\n{about}\n"
    text = "".join(f"\n## {title}\n\n" + "\n".join(lines) + "\n" for title, lines in sections)
    if len(head) + len(text) > BODY_LIMIT:
        text = text[: BODY_LIMIT - len(head)].rsplit("\n", 1)[0] + "\n\nCut to fit an issue.\n"
    return head + text


# ---------------------------------------------------------------------------- GitHub


def own_issue(repo: str, gh: GitHub) -> dict[str, Any] | None:
    """The report's issue: written by the workflow and starting with the marker. Never by title."""
    query = f"repos/{repo}/issues?state=all&creator=github-actions%5Bbot%5D&per_page=100"
    pages = json.loads(gh(["api", "--paginate", "--slurp", query]))
    mine = [
        found
        for page in pages
        for found in page
        if "pull_request" not in found
        and found["user"]["login"] == AUTHOR
        and (found["body"] or "").startswith(MARKER)
    ]
    return min(mine, key=lambda found: found["number"], default=None)


def publish(root: Path, args: argparse.Namespace, gh: GitHub) -> int:
    # Listed before anything is written: a listing that fails must not lead to a second issue.
    issue = own_issue(args.repo, gh)
    before = previous_run(issue["body"]) if issue else {}
    found = gather(root, Path(args.data).resolve())
    body = render(root, found, before, args.now[:10], args.run_url)
    if args.dry_run:
        print(body)
        return 0
    if issue:
        path, method = f"repos/{args.repo}/issues/{int(issue['number'])}", "PATCH"
        sent = {"body": body, "state": "open"}
    else:
        path, method = f"repos/{args.repo}/issues", "POST"
        sent = {"title": TITLE, "body": body}
    gh(["api", "--method", method, path, "--input", "-"], json.dumps(sent))
    print(body)
    return 0


def nightly(args: argparse.Namespace, gh: GitHub) -> int:
    gate = f"repos/{args.repo}/actions/workflows/quality-gate.yml/runs"
    runs = json.loads(gh(["api", f"{gate}?branch=main&event=schedule&per_page=5"]))["workflow_runs"]
    done = next((run for run in runs if run["status"] == "completed"), None)
    now = dt.datetime.fromisoformat(args.now)
    recent = done is not None and now - dt.datetime.fromisoformat(
        done["created_at"]
    ) <= dt.timedelta(hours=NIGHTLY_HOURS)
    found: dict[str, Any] = {
        "state": "found" if recent else "missing",
        "url": done["html_url"] if done else "",
        "conclusion": (done or {}).get("conclusion") or "",
        "failed": [],
        "unrun": [],
        "running": bool(runs) and runs[0]["status"] != "completed",
    }
    if recent and done:
        path = f"repos/{args.repo}/actions/runs/{int(done['id'])}/jobs?filter=latest&per_page=100"
        for page in json.loads(gh(["api", "--paginate", "--slurp", path])):
            for job in page["jobs"]:
                how = job["conclusion"]
                if how in ("success", "skipped", "neutral"):
                    continue
                # An optional macOS job that GitHub cancelled before any runner took it.
                if how == "cancelled" and "macos" in job["name"].lower() and not job["runner_name"]:
                    found["unrun"].append(job["name"])
                else:
                    found["failed"].append([job["name"], how or "unfinished"])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    test_fitness.write_json(out, found)
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    top.add_argument("--root", type=Path, default=test_fitness.ROOT)
    commands = top.add_subparsers(dest="command", required=True)
    now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    one = commands.add_parser("coverage", help="combine the Python coverage of every leg")
    one.add_argument("--out", required=True, help="a folder holding the data files in coverage/")
    one = commands.add_parser("nightly", help="record the latest nightly Quality Gate run on main")
    one.add_argument("--repo", required=True)
    one.add_argument("--out", required=True)
    one.add_argument("--now", default=now)
    one = commands.add_parser("publish", help="update the report issue")
    one.add_argument("--repo", required=True)
    one.add_argument("--data", required=True)
    one.add_argument("--dry-run", action="store_true", help="print the report and write nothing")
    one.add_argument("--run-url", default="")
    one.add_argument("--now", default=now)
    return top


def main(argv: list[str] | None = None, *, gh: GitHub = call_gh) -> int:
    args = parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "coverage":
            out = Path(args.out).resolve()
            found = test_fitness.python_coverage(root, out)
            test_fitness.write_json(out / "coverage.json", found)
            return 0
        if args.command == "nightly":
            return nightly(args, gh)
        return publish(root, args, gh)
    except GitHubError as error:
        print(f"fitness_weekly: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
