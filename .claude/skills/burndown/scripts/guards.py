"""What a run may not do on the coordinator's word alone.

Scope is counted from the groups, never typed in. An issue joins or leaves an approved scope only
with the owner's words. A review is owed after every third landing, a reviewer that keeps missing
confirmed blockers is dropped, the overrun stop stays on the first approved estimate, and a run is
finished only when nothing is left to do.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import bdlib
from bdlib import BurndownError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

LANDINGS_PER_REVIEW = 3
MISSES_TO_DROP = 2


# A number in the run's own repository, or `owner/repo#12` or `DRC-12` when that is not enough.
Issue = int | str
NAMED_ISSUE = re.compile(r"[\w.-]+/[\w.-]+#\d+|[A-Z][A-Z0-9]*-\d+")


def shown(issues: Iterable[Issue]) -> str:
    return ", ".join(f"#{n}" if isinstance(n, int) else n for n in ordered(issues))


def ordered(issues: Iterable[Issue]) -> list[Issue]:
    return sorted(
        issues, key=lambda n: (isinstance(n, str), n if isinstance(n, int) else 0, str(n))
    )


def issue_numbers(value: object) -> list[Issue]:
    """A group's issues as a list, from any form `group` has stored or been given.

    `issues=1882,1884` used to be stored as the string and `issues=1886` as the number, and the
    report then split the string into characters and crashed on the number (2026-12-23).
    """
    if value is None:
        return []
    items: list[object]
    if isinstance(value, list):
        items = list(value)
    elif isinstance(value, str):
        items = [part for part in re.split(r"[\s,]+", value.strip()) if part]
    else:
        items = [value]
    numbers: list[Issue] = []
    for item in items:
        text = str(item).strip().lstrip("#")
        if NAMED_ISSUE.fullmatch(text):
            numbers.append(text)
            continue
        if isinstance(item, bool) or not text.isdigit():
            raise BurndownError(
                f"issues must be numbers (12,13), owner/repo#12 or DRC-12; got {value!r}"
            )
        numbers.append(int(text))
    return numbers


def _readable_issues(value: object) -> set[Issue]:
    try:
        return set(issue_numbers(value))
    except BurndownError:
        return set()


# Scope


def frozen(state: dict[str, Any]) -> bool:
    """Runs approved before scope was frozen by number keep their hand-entered counts."""
    return bool(state.get("scope", {}).get("planned"))


def in_scope(state: dict[str, Any]) -> set[Issue]:
    scope = state.get("scope", {})
    joined = {*scope.get("planned", []), *scope.get("filed_in", [])}
    return joined - set(scope.get("filed_out", []))


def closed_issues(state: dict[str, Any]) -> set[Issue]:
    """Issues whose every live group was reconciled, or that the last refetch read as closed."""
    done: set[Issue] = set()
    pending: set[Issue] = set()
    for group in state.get("groups", {}).values():
        if group.get("stage") == "STOPPED":
            continue
        issues = _readable_issues(group.get("issues"))
        partial = _readable_issues(group.get("partial"))
        if group.get("reconciled_at"):
            done |= issues - partial
            pending |= issues & partial
        else:
            pending |= issues
    tracker = state.get("scope", {}).get("tracker", {})
    return ((done - pending) | set(tracker.get("closed", []))) & in_scope(state)


def counts(state: dict[str, Any]) -> dict[str, int]:
    scope = state["scope"]
    closed = len(closed_issues(state))
    return {
        "planned": len(scope.get("planned", [])),
        "filed_in": len(set(scope.get("filed_in", [])) & in_scope(state)),
        "filed_out": len(scope.get("filed_out", [])),
        "closed": closed,
        "open": len(in_scope(state)) - closed,
    }


def count_scope(run_dir: Path, state: dict[str, Any]) -> dict[str, Any] | None:
    """Append a counted scope point when the counts moved; the caller holds the lock."""
    if not frozen(state):
        return None
    now = counts(state)
    history = state["scope"].setdefault("history", [])
    if history and {k: v for k, v in history[-1].items() if k != "t"} == now:
        return dict(history[-1])
    point: dict[str, Any] = {"t": round(time.time(), 3), **now}
    history.append(point)
    bdlib.append_event_unlocked(run_dir, "scope", **now)
    return point


def readiness_gap(state: dict[str, Any]) -> str | None:
    """Why the target is not ready to burn down, or None. Only GitHub targets have a checker."""
    if state.get("target", {}).get("tracker") != "github" or state.get("stage") != "PLAN":
        return None
    checked = state.get("readiness")
    if checked is None:
        return "check_project.py has not checked the target; run it with --run-dir"
    gaps = int(checked.get("errors", 0))
    if gaps:
        return f"check_project.py found {gaps} gaps in the target; repair them and rerun it"
    planned = {n for g in state["groups"].values() for n in _readable_issues(g.get("issues"))}
    unread = planned - set(checked.get("issues", []))
    return (
        f"check_project.py did not read {shown(unread)}; run it on this target" if unread else None
    )


def freeze(run_dir: Path, state: dict[str, Any]) -> None:
    """The first approval fixes the issue list and the estimate the overrun stop is held to."""
    if frozen(state):
        return
    issues: set[Issue] = set()
    for name, group in state.get("groups", {}).items():
        if group.get("stage") == "STOPPED":
            continue
        if group.get("stage") in ("RECONCILED", "CLOSEOUT"):  # a run approved before this rule
            group.setdefault("reconciled_at", group.get("stage_since") or time.time())
        numbers = issue_numbers(group.get("issues"))
        if not numbers:
            raise BurndownError(f"{name} names no issues; scope is frozen by issue number")
        issues.update(numbers)
    # Points typed in while planning counted something else; the run's history starts here.
    state["scope"]["history"] = []
    state["scope"]["planned"] = ordered(issues)
    if float(state.get("estimate_hours") or 0) > 0:
        state["first_estimate_hours"] = float(state["estimate_hours"])
    count_scope(run_dir, state)


def refuse_outsiders(state: dict[str, Any], group: str, issues: list[Issue] | None) -> None:
    """After approval a group may hold only issues the owner approved."""
    if not frozen(state):
        return
    if issues is None:
        if group not in state["groups"]:
            raise BurndownError(f"{group} is new since approval; give it issues=<numbers>")
        return
    outside = set(issues) - in_scope(state)
    if outside:
        raise BurndownError(
            f"{shown(outside)} not in the approved scope. Leave it in the "
            "backlog, or ask the owner about it by number and run `run_state.py admit`"
        )


def _owner_words(owner: str) -> str:
    words = " ".join(owner.split())
    if not words:
        raise BurndownError("--owner needs the owner's own words about these issues")
    return words


def admit(run_dir: Path, issues: list[Issue], owner: str, hours: float = 0.0) -> dict[str, int]:
    """Add issues to an approved scope on the owner's words, with the hours they agreed to."""
    words = _owner_words(owner)
    if hours < 0:
        raise BurndownError("--hours cannot be negative")
    with bdlib.update_state(run_dir) as state:
        if not frozen(state):
            raise BurndownError("nothing is approved yet; put the issues in a group instead")
        scope = state["scope"]
        scope["filed_out"] = [n for n in scope.get("filed_out", []) if n not in issues]
        new = ordered(set(issues) - in_scope(state))
        scope["filed_in"] = [*scope.get("filed_in", []), *new]
        if hours:
            state["admitted_hours"] = float(state.get("admitted_hours") or 0) + hours
            state["estimate_hours"] = float(state.get("estimate_hours") or 0) + hours
        bdlib.append_event_unlocked(
            run_dir, "scope_admitted", issues=issues, owner=words[:300], hours=hours
        )
        count_scope(run_dir, state)
        return counts(state)


def drop(run_dir: Path, issues: list[Issue], owner: str) -> dict[str, int]:
    """Take issues out of scope, or leave a stray one on the board, on the owner's words."""
    words = _owner_words(owner)
    with bdlib.update_state(run_dir) as state:
        if not frozen(state):
            raise BurndownError("nothing is approved yet; leave the issues out of the groups")
        out = state["scope"].setdefault("filed_out", [])
        out.extend(n for n in issues if n not in out)
        bdlib.append_event_unlocked(run_dir, "scope_dropped", issues=issues, owner=words[:300])
        count_scope(run_dir, state)
        return counts(state)


def refetch(run_dir: Path, open_now: list[Issue], closed_now: list[Issue]) -> list[Issue]:
    """Record what the tracker says is on the target now; return open issues nobody approved."""
    with bdlib.update_state(run_dir) as state:
        if not frozen(state):
            raise BurndownError("nothing is approved yet")
        tracker = {"t": round(time.time(), 3), "open": open_now, "closed": closed_now}
        state["scope"]["tracker"] = tracker
        count_scope(run_dir, state)
        return strays(state)


def strays(state: dict[str, Any]) -> list[Issue]:
    scope = state.get("scope", {})
    on_target = set(scope.get("tracker", {}).get("open", []))
    return ordered(on_target - in_scope(state) - set(scope.get("filed_out", [])))


def held_first(state: dict[str, Any]) -> bool:
    return bool(state.get("first_estimate_hours"))


def held_estimate(state: dict[str, Any]) -> float:
    """The hours the overrun stop uses: the first approved ones plus those admitted since."""
    if held_first(state):
        return float(state["first_estimate_hours"]) + float(state.get("admitted_hours") or 0)
    return 0.0 if frozen(state) else float(state.get("estimate_hours") or 0)


# Landing reviews


def landing_review(state: dict[str, Any]) -> str | None:
    """The key of the review the landings so far call for, or None before the third."""
    landed = sum(1 for g in state.get("groups", {}).values() if g.get("landed_at"))
    owed = landed // LANDINGS_PER_REVIEW * LANDINGS_PER_REVIEW
    return f"landings:{owed}" if owed else None


def answer_path(prompt: str | Path) -> Path:
    path = Path(prompt)
    return path.with_name(f"{path.stem}-answer{path.suffix}")


def answered(state: dict[str, Any], key: str, since: float = 0) -> bool:
    return any(
        record.get("key") == key
        and float(record.get("t", 0)) >= since
        and answer_path(record["path"]).is_file()
        for record in state.get("checkpoints", {}).get("rendered", [])
    )


def unanswered(state: dict[str, Any]) -> list[str]:
    keys = [r.get("key") or r["kind"] for r in state.get("checkpoints", {}).get("rendered", [])]
    return sorted({key for key in keys if not answered(state, key)})


def superseded(state: dict[str, Any], key: str) -> bool:
    """A landings review that a later one covers."""
    return key.startswith("landings:") and key != landing_review(state)


def group_refusal(state: dict[str, Any], kind: str, group: str | None) -> str | None:
    """A review counts only for a group, and a build after approval is for an approved one."""
    if kind in ("lens", "arbiter") and not group:
        return f"a {kind} job needs --group, or its verdict counts for nothing"
    if kind in ("build", "fix") and frozen(state) and group not in state.get("groups", {}):
        return f"--group {group} is not an approved group; its issues need `run_state.py admit`"
    return None


def build_refusal(state: dict[str, Any]) -> str | None:
    key = landing_review(state)
    if key is None or answered(state, key):
        return None
    return (
        f"the {key} review has no answer; `checkpoint.py render <run-dir> landings`, give the file "
        "to a fresh subagent and apply its answer before the next build"
    )


# Reviewers


def reviewer_records(state: dict[str, Any]) -> dict[str, dict[str, int]]:
    """Per reviewer model, the groups with a confirmed blocker it caught and missed.

    The arbiter settles a group it judged. Without one, a lens's own reproduced blocker does. A
    lens whose blockers were refuted neither caught nor missed.
    """
    lenses: dict[str, list[dict[str, Any]]] = {}
    reproduced: set[str] = set()
    arbiters: dict[str, bool] = {}
    for job in state.get("jobs", {}).values():
        group = str(job.get("group") or "")
        if not group or "verdict" not in job:
            continue
        if job.get("kind") == "arbiter":
            arbiters[group] = arbiters.get(group, False) or job["verdict"] == "NO-GO"
        if job.get("kind") == "lens":
            lenses.setdefault(group, []).append(job)
            if job["verdict"] == "NO-GO" and _reproduced(job):
                reproduced.add(group)
    confirmed = {g for g, found in arbiters.items() if found} | (reproduced - arbiters.keys())
    table: dict[str, dict[str, int]] = {}
    for group in confirmed:
        for job in lenses.get(group, []):
            row = table.setdefault(reviewer(job), {"caught": 0, "missed": 0})
            if job["verdict"] != "NO-GO":
                row["missed"] += 1
            elif _reproduced(job) or not int(job.get("findings", {}).get("refuted", 0)):
                row["caught"] += 1
    return table


def _reproduced(job: dict[str, Any]) -> bool:
    return int(job.get("findings", {}).get("reproduced", 0)) > 0


def reviewer(job: dict[str, Any]) -> str:
    return f"{job.get('cli')}:{job.get('model')}"


def dropped_reviewers(state: dict[str, Any]) -> dict[str, dict[str, int]]:
    """Two confirmed misses drop a reviewer, unless it has caught at least as many."""
    return {
        name: row
        for name, row in reviewer_records(state).items()
        if row["missed"] >= MISSES_TO_DROP and row["missed"] > row["caught"]
    }


def lens_refusal(state: dict[str, Any], cli: str, model: str | None) -> str | None:
    row = dropped_reviewers(state).get(f"{cli}:{model}")
    if row is None:
        return None
    return (
        f"{cli}:{model} missed {row['missed']} confirmed blockers and caught {row['caught']}; "
        "review with another model"
    )


# Finishing


# The closeout review covers what these two would have asked, and their moment has passed.
PAST_AT_CLOSEOUT = ("plan-critic", "midpoint", "closeout")


def unfinished(run_dir: Path, state: dict[str, Any], due: Iterable[str]) -> list[str]:
    """Everything between this run and "finished"; empty means it may say so."""
    if not frozen(state):
        return ["no approved scope; `run_state.py approve` freezes it, on an older run too"]
    left = []
    groups = state.get("groups", {})
    live = {n: g for n, g in groups.items() if g.get("stage") != "STOPPED"}
    waiting = sorted(n for n, g in live.items() if not g.get("reconciled_at"))
    if waiting:
        left.append(f"groups not reconciled: {', '.join(waiting)}")
    jobs = state.get("jobs", {})
    running = sorted(j for j, job in jobs.items() if job.get("state") in bdlib.LIVE_JOB_STATES)
    if running:
        left.append(f"jobs still running: {', '.join(running)}")
    last = max((float(g.get("reconciled_at") or 0) for g in live.values()), default=0.0)
    tracker = state["scope"].get("tracker", {})
    if float(tracker.get("t", 0)) <= last:
        left.append("no tracker refetch since the last group was reconciled")
    else:
        still_open = ordered(in_scope(state) & set(tracker["open"]))
        unseen = ordered(in_scope(state) - set(tracker["open"]) - set(tracker["closed"]))
        for label, numbers in (
            ("in scope and open", still_open),
            ("in scope and missing from the refetch", unseen),
            ("open on the target and never approved", strays(state)),
        ):
            if numbers:
                left.append(f"{label}: {shown(numbers)}")
    if not answered(state, "closeout", since=last):
        left.append("no answered closeout checkpoint since the last group was reconciled")
    pending = {k for k in unanswered(state) if k != "closeout" and not superseded(state, k)}
    pending |= {k for k in due if k not in PAST_AT_CLOSEOUT}
    if pending:
        left.append(f"checkpoints without an answer: {', '.join(sorted(pending))}")
    if len(in_scope(state)) > 1 and not state.get("docs_marker"):
        left.append(
            "no docs marker: `run_state.py set <run-dir> docs_marker <PR number, or why none>`"
        )
    trees = [i["id"] for i in bdlib.ledger_open_items(run_dir) if i.get("kind") == "worktree"]
    if trees:
        left.append(
            f"worktrees not removed: {', '.join(map(str, trees))}; for one the owner keeps, "
            "`run_state.py ledger <run-dir> removed worktree <path>`"
        )
    return left


def finish(run_dir: Path, pending: Callable[[dict[str, Any], float], list[str]]) -> None:
    with bdlib.update_state(run_dir) as state:
        left = unfinished(run_dir, state, pending(state, time.time()))
        if left:
            raise BurndownError("not finished:\n  - " + "\n  - ".join(left))
        state["finished"] = round(time.time(), 3)
        bdlib.append_event_unlocked(run_dir, "finished", **counts(state))
