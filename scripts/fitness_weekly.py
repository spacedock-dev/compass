#!/usr/bin/env python3
"""Keep one GitHub issue that says how the tests changed this week, worst news first.

    python3 scripts/fitness_weekly.py coverage --out DIR
    python3 scripts/fitness_weekly.py nightly --repo OWNER/NAME --out FILE
    python3 scripts/fitness_weekly.py publish --repo OWNER/NAME --data DIR --ref REF [--dry-run]

`.github/workflows/weekly-tests.yml` runs `test_fitness.py` and `seeded_faults.py` in legs with a
read-only token, and `publish` reads what they left. It holds the issue token, so it runs nothing
from those legs and treats every file as data: it takes names and numbers from them, never text,
and writes each name as inline code, where Markdown is not read and nobody is mentioned.

A figure is shown, and kept for the next comparison, only when the run that made it proves it was
complete (`unwhole`). Otherwise it reads "not measured".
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
    from collections.abc import Callable, Collection

    GitHub = Callable[..., str]

MARKER = "<!-- compass-weekly-test-report -->"
DATA = "<!-- compass-weekly-data"
AUTHOR = "github-actions[bot]"
TITLE = "Weekly test report"
# The legs `weekly-tests.yml` starts; `test_release_workflow.py` holds the two together.
LEGS = {"dashboard": 2, "scripts": 3, "vitest": 1, "storybook": 1}
FAULT_SHARDS = 4
NIGHTLY_HOURS = 36
GATE = "quality-gate"  # the one job of the nightly run that every other one reports to
BODY_LIMIT = 60_000  # GitHub refuses a body over 65,536 characters
SHOWN = 30
COUNTS = (
    ("python_tests", "Python tests", ("dashboard", "scripts")),
    ("vitest_tests", "Vitest tests", ("vitest",)),
    ("storybook_tests", "Storybook tests", ("storybook",)),
)
COVERAGE = (("python_coverage", "Python"), ("frontend_coverage", "Frontend"))
# What a malformed file from a leg raises: a number too big is arithmetic, deep JSON recursion.
BAD: tuple[type[Exception], ...] = (test_fitness.FitnessError, OSError, ValueError, KeyError)
BAD += (TypeError, AttributeError, ArithmeticError, RecursionError)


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
    return hashlib.sha256(test.encode(errors="replace")).hexdigest()[:12]


def names(found: list[str]) -> str:
    more = f" and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    return ", ".join(map(code, found[:SHOWN])) + more


# ---------------------------------------------------------------------------- what the legs left


def unwhole(planned: Collection[str], have: Collection[str], *, red: bool = False) -> str:
    """Why what came back is not the whole of what was planned, or "". Every figure asks this."""
    if red:
        return "it went red with no failed test to say why"
    lost = sum(name not in have for name in planned)
    return f"{lost} of {len(planned)} have no result" if lost else ""


def load_leg(root: Path, data: Path, suite: str, leg: int) -> dict[str, Any]:
    folder = data / f"times-{suite}-{leg}"
    (folder / f"{suite}.times.json").stat()  # `load_run` reads a missing one as no tests run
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
    about = read(folder / "meta.json")
    meta = {str(k): str(v) for k, v in about.items() if k != "failed"}
    return {"tests": tests, "times": times, "meta": meta, "red": suite in about.get("failed", [])}


def gather_times(root: Path, data: Path, found: dict[str, Any]) -> None:
    run: dict[str, Any] = {"tests": {}, "times": {}, "lines": {}, "outcomes": {}}
    for suite, legs in LEGS.items():
        parts = []
        for leg in range(1, legs + 1):
            try:
                parts.append(load_leg(root, data, suite, leg))
            except BAD:
                found["missing"].append(f"{suite} leg {leg} of {legs}: its tests and times")
        times: dict[str, dict[str, float]] = {}
        unexplained = False
        for part in parts:
            found["meta"] = found["meta"] or part["meta"]
            failed = [t for t, row in part["times"].items() if row["outcome"] == "failed"]
            # A test that failed while its suite passed did so once, and passed on the retry.
            found["failed" if part["red"] else "retried"].update(failed)
            unexplained = unexplained or (part["red"] and not failed)
            for test, row in part["times"].items():
                total = times.setdefault(test, {"s": 0.0, "cpu": 0.0})
                total["s"] += row["s"]
                total["cpu"] += row["cpu"]
        if len(parts) < legs:
            continue
        # Every leg discovers the whole suite and runs its share of it.
        listed = parts[0]["tests"]
        why = unwhole([test for test, _ in listed], times, red=unexplained)
        if not listed and suite not in test_fitness.PYTHON_SUITES:
            why = why or "its list of tests is empty"
        if why:
            found["missing"].append(f"{suite}: {why}")
            continue
        run["tests"][suite] = listed
        run["times"].update(times)
    found["run"] = run


def gather_areas(root: Path, found: dict[str, Any], over: float) -> None:
    """The figures of the suites measured whole; `found["run"]` holds no other."""
    run = found["run"]
    areas = test_fitness.load_areas(root)
    rows = test_fitness.figures(areas, run, over)
    orphans = test_fitness.by_area(areas, run)[1]
    if orphans:
        found["missing"].append(f"test modules with no area: {names(orphans)}")
    for area in areas:
        name, row = area["area"], rows.get(area["area"])
        if row is None:
            continue
        spent = "cpu_seconds" if area["suite"] in test_fitness.PYTHON_SUITES else "seconds"
        field = "cpu" if spent == "cpu_seconds" else "seconds"
        found["areas"][name] = {"tests": row["tests"], field: row[spent]}
    for field, _, suites in COUNTS:
        if all(suite in run["tests"] for suite in suites):
            found["totals"][field] = sum(len(run["tests"][suite]) for suite in suites)
    for suite, tests in run["tests"].items():
        # Half the limit, not the limit: see `new_slow`.
        near = {t for t, _ in tests if run["times"][t]["s"] > over / 2}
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
            if inside and value.get("failed"):
                rows = read(path.parent / "vitest.times.json")["tests"].values()
                if all(row["outcome"] != "failed" for row in rows):
                    raise ValueError(unwhole((), (), red=True))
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
    finished = {name for name, status in ran.items() if status != "timeout"}
    if why := unwhole(planted, finished):
        found["missing"].append(f"planted faults: {why}")
    how = {name: ran.get(name, "not run") for name in planted}
    apart = ("noted", "timeout", "not run")
    found["faults"] = {
        "planted": len(planted),
        "ran": sum(name in finished for name in planted),
        "not_caught": {n: status for n, status in how.items() if status not in ("caught", *apart)},
        **{status: [n for n in planted if how[n] == status] for status in apart},
    }


def gather(root: Path, data: Path) -> dict[str, Any]:
    totals = read(root / test_fitness.AREAS / test_fitness.TOTALS)
    found: dict[str, Any] = {
        "missing": [],
        "meta": {},
        "failed": set(),
        "retried": set(),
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
        }
    except BAD:
        found["nightly"] = None
    if found["nightly"] is None or found["nightly"]["state"] != "found":
        found["missing"].append("the nightly Quality Gate run on main")
    return found


# ---------------------------------------------------------------------------- the last run


def previous_run(body: str, areas: list[str]) -> dict[str, Any]:
    """The block this script put at the top of the issue.

    Anyone who can edit the issue can edit it, so only known fields of the right type are read;
    anything else is no history for that field.
    """
    match = re.match(rf"{re.escape(MARKER)}\s*{re.escape(DATA)}\s*(.*?)\s*-->", body, re.DOTALL)
    try:
        found = json.loads(match[1]) if match else {}
    except (ValueError, RecursionError):
        found = {}

    def table(value: object) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    def numbers(value: object, *fields: str) -> dict[str, Any]:
        row = table(value)
        return {
            f: row[f] for f in fields if type(row.get(f)) in (int, float) and 0 <= row[f] < 1e12
        }

    found = table(found)
    old_areas, slow = table(found.get("areas")), table(found.get("slow"))
    metric = ("statements", "branches", "lines", "functions")
    return {
        "totals": numbers(found.get("totals"), *(field for field, _, _ in COUNTS)),
        "areas": {name: numbers(old_areas.get(name), "tests", "cpu", "seconds") for name in areas},
        **{kind: numbers(found.get(kind), *metric) for kind, _ in COVERAGE},
        "slow": {
            suite: slow[suite]
            for suite in LEGS
            if isinstance(slow.get(suite), list)
            and all(re.fullmatch("[0-9a-f]{12}", str(k)) for k in slow[suite])
        },
    }


def remembered(found: dict[str, Any], before: dict[str, Any], date: str) -> dict[str, Any]:
    """This run's figures, with the last measured one kept wherever this run has none."""
    areas = dict(before["areas"])
    for name, row in found["areas"].items():
        areas[name] = {**areas.get(name, {}), **row}
    slow = {suite: sorted(map(key, tests)) for suite, tests in found["near_slow"].items()}
    return {
        "v": 1,
        "date": date,
        "totals": {**before["totals"], **found["totals"]},
        "areas": {name: row for name, row in areas.items() if row},
        **{kind: {**before[kind], **found.get(kind, {})} for kind, _ in COVERAGE},
        "slow": {**before["slow"], **slow},
    }


def new_slow(found: dict[str, Any], before: dict[str, Any]) -> list[str] | None:
    """Tests over the limit now that were under half of it last time, or None with no earlier run.

    Half, because wall times move by a fifth between runs: on 2027-01-01, 445 tests took over 2s
    and 103 more took 1.6s to 2s, so a plain "over now, not before" named dozens every run.
    """
    old = before["slow"]
    if not old.keys() & found["near_slow"].keys():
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
    if night["state"] == "missing":
        gone = f"no `{GATE}` job finished in the last {NIGHTLY_HOURS} hours."
        lines = [f"The latest nightly run is missing: {gone}"]
        lines += [f"The latest run: {url}"] if url else []
        return lines, f"The nightly Quality Gate run on main is missing. {url}".strip()
    done = night["state"] == "found"
    how = code(night["conclusion"]) if done else "has not finished"
    lines = [f"Run {url}: `{GATE}` {how}."]
    lines += [f"- Failed: {code(name)} ({code(result)})" for name, result in night["failed"]]
    if night["unrun"]:
        lines.append(f"- Did not run, no runner: {names(night['unrun'])}")
    slipped = []
    if not done or night["conclusion"] != "success":
        slipped.append(
            f"The nightly {GATE} job on main {'ended ' if done else ''}{how.rstrip('.')}."
        )
    elif night["unrun"] and not night["failed"]:
        lines.append(f"`{GATE}` passed, and nothing that ran failed.")
    if night["failed"]:
        slipped.append(f"Jobs failed or cancelled: {len(night['failed'])}.")
    return lines, f"{' '.join(slipped)} {url}".strip() if slipped else ""


def fault_lines(faults: dict[str, Any]) -> list[str]:
    caught = f"{len(faults['not_caught'])} no test caught."
    lines = [f"{faults['planted']} planted, {faults['ran']} run, {caught}"]
    lines += [f"- {code(name)}: {code(status)}" for name, status in faults["not_caught"].items()]
    for status, label in (
        ("noted", "Accepted, with a note"),
        ("timeout", "Timed out"),
        ("not run", "Not run"),
    ):
        if faults[status]:
            lines.append(f"{label} ({len(faults[status])}): {names(faults[status])}")
    return lines


def ceiling_lines(
    found: dict[str, Any], before: dict[str, Any], ceilings: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """The section, and what is newly over a ceiling or further over it than at the last run."""
    lines, news = [], []
    for field, label, _ in COUNTS:
        limit, now = ceilings[field], found["totals"].get(field)
        last = before["totals"].get(field)
        if now is None:
            lines.append(f"- {label}: not measured (ceiling {limit})")
        elif now > limit:
            still = last is not None and last > limit
            text = f"{label}: {now}, {'still ' if still else ''}over the ceiling of {limit}"
            lines.append(f"- {text}")
            if not still or now > last:
                news.append(text)
        else:
            lines.append(f"- {label}: {now}, within the ceiling of {limit}")
    points = ceilings["coverage_points_under_baseline"]
    for kind, label in COVERAGE:
        for metric in metrics(found, kind):
            base, now = found["baseline"][kind][metric], found.get(kind, {}).get(metric)
            last = before[kind].get(metric)
            if now is not None and base - now > points:
                still = last is not None and base - last > points
                text = (
                    f"{label} {metric} coverage: {now:.1f}%, {'still ' if still else ''}more than"
                    f" {points} points under the baseline of {base:.1f}%"
                )
                lines.append(f"- {text}")
                if not still or now < last:
                    news.append(text)
    return lines, news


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
        old = before[kind]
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
        last = before["areas"].get(name, {})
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
    # The areas' own figures, added up: one number to change when an area's figure does.
    areas = test_fitness.load_areas(root)
    for field, _, suites in COUNTS:
        mine = [area.get("baseline", {}) for area in areas if area["suite"] in suites]
        ceilings[field] = sum(baseline.get("tests", 0) for baseline in mine)
    fresh = new_slow(found, before)
    night, night_slipped = nightly_lines(found["nightly"])
    ceiling, over = ceiling_lines(found, before, ceilings)
    slipped = [f"Not measured: {line}" for line in found["missing"]]
    slipped += [night_slipped] if night_slipped else []
    faults = found["faults"]
    if faults["not_caught"]:
        slipped.append(f"Planted faults no test caught: {len(faults['not_caught'])}.")
    failed, retried = found["failed"], found["retried"] - found["failed"]
    if failed:
        slipped.append(f"Tests that failed while measuring: {len(failed)}.")
    if retried:
        slipped.append(f"Tests that passed only on retry: {len(retried)}.")
    slipped += over
    times = found["run"]["times"]
    slipped += [
        f"New slow test, {times[test]['s']:.1f}s: {code(test)}" for test in (fresh or [])[:10]
    ]
    for field, label, _ in COUNTS:
        now, last = found["totals"].get(field), before["totals"].get(field)
        if now is not None and last is not None and now > last:
            slipped.append(f"{label} grew by {now - last} since the last run, to {now}.")
    tried = [f"- {code(t)}" for t in sorted(failed)]
    tried += [f"- {code(t)}: passed only on retry" for t in sorted(retried)]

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
        ("Tests that failed", tried[:SHOWN] or ["None."]),
        ("Ceilings", ceiling),
        ("Slow tests", slow_lines(found, fresh)),
        ("Coverage", coverage_lines(found, before)),
        ("Areas", area_lines(root, found, before)),
    )
    text = "".join(f"\n## {title}\n\n" + "\n".join(lines) + "\n" for title, lines in sections)
    return fitted(remembered(found, before, date), about, text)


def fitted(block: dict[str, Any], about: str, text: str) -> str:
    """The body within GitHub's limit. What a reader sees wins over the memory of slow tests."""

    def head() -> str:
        data = json.dumps(block, separators=(",", ":"), sort_keys=True)
        return f"{MARKER}\n{DATA}\n{data}\n-->\n\n{about}\n"

    if len(head()) + len(text) > BODY_LIMIT:
        block["slow"] = {}
    top = head()
    if len(top) + len(text) > BODY_LIMIT:
        text = text[: BODY_LIMIT - len(top)].rsplit("\n", 1)[0] + "\n\nCut to fit an issue.\n"
    return top + text


# ---------------------------------------------------------------------------- GitHub


def own_issue(
    repo: str, gh: GitHub, marker: str = MARKER, state: str = "all"
) -> dict[str, Any] | None:
    """The issue a workflow wrote that starts with `marker`. Never by title."""
    query = f"repos/{repo}/issues?state={state}&creator=github-actions%5Bbot%5D&per_page=100"
    pages = json.loads(gh(["api", "--paginate", "--slurp", query]))
    mine = [
        found
        for page in pages
        for found in page
        if "pull_request" not in found
        and found["user"]["login"] == AUTHOR
        and (found["body"] or "").startswith(marker)
    ]
    return min(mine, key=lambda found: found["number"], default=None)


def publish(root: Path, args: argparse.Namespace, gh: GitHub) -> int:
    # Listed before anything is written: a listing that fails must not lead to a second issue.
    issue = own_issue(args.repo, gh)
    areas = [area["area"] for area in test_fitness.load_areas(root)]
    before = previous_run(issue["body"] if issue else "", areas)
    found = gather(root, Path(args.data).resolve())
    body = render(root, found, before, args.now[:10], args.run_url)
    # The workflow's own test of the branch ignores case; this one does not.
    if args.dry_run or args.ref != "refs/heads/main":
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


def ended_badly(jobs: list[dict[str, Any]]) -> tuple[list[list[str]], list[str]]:
    """The jobs that ran and did not pass, as [name, how], and the macOS jobs no runner took."""
    failed, unrun = [], []
    for job in jobs:
        how, waiting = job["conclusion"], job["status"] != "completed"
        if how in ("success", "skipped", "neutral"):
            continue
        # An optional macOS job that no runner has taken.
        optional = "macos" in job["name"].lower() and not job["runner_name"]
        if optional and (waiting or how == "cancelled"):
            unrun.append(job["name"])
        elif not waiting:
            failed.append([job["name"], how])
    return failed, unrun


def jobs_of(repo: str, run: int, gh: GitHub) -> list[dict[str, Any]]:
    path = f"repos/{repo}/actions/runs/{run}/jobs?filter=latest&per_page=100"
    return [
        job
        for page in json.loads(gh(["api", "--paginate", "--slurp", path]))
        for job in page["jobs"]
    ]


def nightly(args: argparse.Namespace, gh: GitHub) -> int:
    """The latest nightly run, judged by its `quality-gate` job."""
    gate_runs = f"repos/{args.repo}/actions/workflows/quality-gate.yml/runs"
    query = f"{gate_runs}?branch=main&event=schedule&per_page=1"
    runs = json.loads(gh(["api", query]))["workflow_runs"]
    run, jobs = (runs[0] if runs else None), []
    if run:
        jobs = jobs_of(args.repo, int(run["id"]), gh)
    gate = next((job for job in jobs if job["name"] == GATE), None)
    done = gate is not None and gate["status"] == "completed"
    state = "missing" if gate is None else "found" if done else "unfinished"
    if run and gate:
        since = dt.datetime.fromisoformat(gate["completed_at"] if done else run["created_at"])
        if dt.datetime.fromisoformat(args.now) - since > dt.timedelta(hours=NIGHTLY_HOURS):
            state = "missing"
    found: dict[str, Any] = {
        "state": state,
        "url": run["html_url"] if run else "",
        "conclusion": (gate["conclusion"] or "") if gate else "",
        "failed": [],
        "unrun": [],
    }
    if state != "missing":
        found["failed"], found["unrun"] = ended_badly([job for job in jobs if job is not gate])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    test_fitness.write_json(out, found)
    return 0


def combine(root: Path, out: Path) -> int:
    """One Python total from every coverage leg, each in the folder named for its artifact."""
    folder = out / "coverage"
    planned = [
        f"coverage-data-{suite}-{leg}"
        for suite in test_fitness.PYTHON_SUITES
        for leg in range(1, LEGS[suite] + 1)
    ]
    data = {name: list((folder / name).glob(".coverage.*")) for name in planned}
    if why := unwhole(planned, [name for name in planned if data[name]]):
        print(f"fitness_weekly: no coverage total: {why}", file=sys.stderr)
        return 1
    for path in [path for paths in data.values() for path in paths]:
        path.rename(folder / path.name)
    test_fitness.write_json(out / "coverage.json", test_fitness.python_coverage(root, out))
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
    one.add_argument("--ref", default="", help="writes only when exactly refs/heads/main")
    one.add_argument("--now", default=now)
    return top


def main(argv: list[str] | None = None, *, gh: GitHub = call_gh) -> int:
    args = parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "coverage":
            return combine(root, Path(args.out).resolve())
        if args.command == "nightly":
            return nightly(args, gh)
        return publish(root, args, gh)
    except GitHubError as error:
        print(f"fitness_weekly: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
