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
from typing import Any

import bdlib
from bdlib import BurndownError

LANDINGS_PER_REVIEW = 3
MISSES_TO_DROP = 2


def issue_numbers(value: object) -> list[int]:
    """A group's issues as a list of numbers, from any form `group` has stored or been given.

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
    numbers = []
    for item in items:
        text = str(item).strip().lstrip("#")
        if isinstance(item, bool) or not text.isdigit():
            raise BurndownError(f"issues must be issue numbers such as 12,13; got {value!r}")
        numbers.append(int(text))
    return numbers


def _readable_issues(value: object) -> set[int]:
    try:
        return set(issue_numbers(value))
    except BurndownError:
        return set()


# Scope


def frozen(state: dict[str, Any]) -> bool:
    """Runs approved before scope was frozen by number keep their hand-entered counts."""
    return bool(state.get("scope", {}).get("planned"))


def in_scope(state: dict[str, Any]) -> set[int]:
    scope = state.get("scope", {})
    joined = {*scope.get("planned", []), *scope.get("filed_in", [])}
    return joined - set(scope.get("filed_out", []))


def closed_issues(state: dict[str, Any]) -> set[int]:
    """Issues whose every live group was reconciled, or that the last refetch read as closed."""
    done: set[int] = set()
    pending: set[int] = set()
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
        "filed_in": len(scope.get("filed_in", [])),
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
    if state.get("target", {}).get("tracker") != "github":
        return None
    checked = state.get("readiness")
    if checked is None:
        return "check_project.py has not checked the target; run it with --run-dir"
    gaps = int(checked.get("errors", 0))
    return (
        f"check_project.py found {gaps} gaps in the target; repair them and rerun it"
        if gaps
        else None
    )


def freeze(run_dir: Path, state: dict[str, Any]) -> None:
    """The first approval fixes the issue list and the estimate the overrun stop is held to."""
    if frozen(state):
        return
    issues: set[int] = set()
    for name, group in state.get("groups", {}).items():
        numbers = issue_numbers(group.get("issues"))
        if not numbers:
            raise BurndownError(f"{name} names no issues; scope is frozen by issue number")
        issues.update(numbers)
    # Points typed in while planning counted something else; the run's history starts here.
    state["scope"]["history"] = []
    state["scope"]["planned"] = sorted(issues)
    if float(state.get("estimate_hours") or 0) > 0:
        state["first_estimate_hours"] = float(state["estimate_hours"])
    count_scope(run_dir, state)


def refuse_outsiders(state: dict[str, Any], group: str, issues: list[int] | None) -> None:
    """After approval a group may hold only issues the owner approved."""
    if not frozen(state):
        return
    if issues is None:
        if group not in state["groups"]:
            raise BurndownError(f"{group} is new since approval; give it issues=<numbers>")
        return
    outside = sorted(set(issues) - in_scope(state))
    if outside:
        raise BurndownError(
            f"{', '.join(f'#{n}' for n in outside)} not in the approved scope. Leave it in the "
            "backlog, or ask the owner about it by number and run `run_state.py admit`"
        )


def _owner_words(owner: str) -> str:
    words = " ".join(owner.split())
    if not words:
        raise BurndownError("--owner needs the owner's own words about these issues")
    return words


def admit(run_dir: Path, issues: list[int], owner: str, hours: float = 0.0) -> dict[str, int]:
    """Add issues to an approved scope on the owner's words, with the hours they agreed to."""
    words = _owner_words(owner)
    if hours < 0:
        raise BurndownError("--hours cannot be negative")
    with bdlib.update_state(run_dir) as state:
        if not frozen(state):
            raise BurndownError("nothing is approved yet; put the issues in a group instead")
        scope = state["scope"]
        scope["filed_out"] = [n for n in scope.get("filed_out", []) if n not in issues]
        new = sorted(set(issues) - in_scope(state))
        scope["filed_in"] = [*scope.get("filed_in", []), *new]
        if hours:
            state["first_estimate_hours"] = float(state.get("first_estimate_hours") or 0) + hours
            state["estimate_hours"] = float(state.get("estimate_hours") or 0) + hours
        bdlib.append_event_unlocked(
            run_dir, "scope_admitted", issues=issues, owner=words[:300], hours=hours
        )
        count_scope(run_dir, state)
        return counts(state)


def drop(run_dir: Path, issues: list[int], owner: str) -> dict[str, int]:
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


def refetch(run_dir: Path, open_now: list[int], closed_now: list[int]) -> list[int]:
    """Record what the tracker says is on the target now; return open issues nobody approved."""
    with bdlib.update_state(run_dir) as state:
        if not frozen(state):
            raise BurndownError("nothing is approved yet")
        tracker = {"t": round(time.time(), 3), "open": open_now, "closed": closed_now}
        state["scope"]["tracker"] = tracker
        count_scope(run_dir, state)
        return strays(state)


def strays(state: dict[str, Any]) -> list[int]:
    scope = state.get("scope", {})
    on_target = set(scope.get("tracker", {}).get("open", []))
    return sorted(on_target - in_scope(state) - set(scope.get("filed_out", [])))


def held_first(state: dict[str, Any]) -> bool:
    return bool(state.get("first_estimate_hours"))


def held_estimate(state: dict[str, Any]) -> float:
    """The hours the overrun stop uses: the first approved ones, not a later, larger guess."""
    return float(state.get("first_estimate_hours") or state.get("estimate_hours") or 0)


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
    """Per reviewer model, the groups with a confirmed blocker it caught and missed."""
    lenses: dict[str, list[dict[str, Any]]] = {}
    confirmed: set[str] = set()
    for job in state.get("jobs", {}).values():
        group = str(job.get("group") or "")
        if not group or "verdict" not in job:
            continue
        if job.get("kind") == "arbiter" and job["verdict"] == "NO-GO":
            confirmed.add(group)
        if job.get("kind") == "lens":
            lenses.setdefault(group, []).append(job)
            if job["verdict"] == "NO-GO" and int(job.get("findings", {}).get("reproduced", 0)):
                confirmed.add(group)
    table: dict[str, dict[str, int]] = {}
    for group in confirmed:
        for job in lenses.get(group, []):
            row = table.setdefault(reviewer(job), {"caught": 0, "missed": 0})
            row["caught" if job["verdict"] == "NO-GO" else "missed"] += 1
    return table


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


def unfinished(run_dir: Path, state: dict[str, Any]) -> list[str]:
    """Everything between this run and "finished"; empty means it may say so."""
    if not frozen(state):
        return ["no approved scope"]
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
        still_open = sorted(in_scope(state) & set(tracker.get("open", [])))
        unseen = sorted(in_scope(state) - set(tracker["open"]) - set(tracker["closed"]))
        for label, numbers in (
            ("in scope and open", still_open),
            ("in scope and missing from the refetch", unseen),
            ("open on the target and never approved", strays(state)),
        ):
            if numbers:
                left.append(f"{label}: {', '.join(f'#{n}' for n in numbers)}")
    if not answered(state, "closeout", since=last):
        left.append("no answered closeout checkpoint since the last group was reconciled")
    pending = [k for k in unanswered(state) if k != "closeout"]
    review = landing_review(state)
    if review and not answered(state, review) and review not in pending:
        pending.append(review)
    if pending:
        left.append(f"checkpoints without an answer: {', '.join(pending)}")
    if len(in_scope(state)) > 1 and not state.get("docs_marker"):
        left.append(
            "no docs marker: `run_state.py set <run-dir> docs_marker <PR number, or why none>`"
        )
    trees = [i["id"] for i in bdlib.ledger_open_items(run_dir) if i.get("kind") == "worktree"]
    if trees:
        left.append(f"worktrees not removed: {', '.join(map(str, trees))}")
    return left


def finish(run_dir: Path) -> None:
    with bdlib.update_state(run_dir) as state:
        left = unfinished(run_dir, state)
        if left:
            raise BurndownError("not finished:\n  - " + "\n  - ".join(left))
        state["finished"] = round(time.time(), 3)
        bdlib.append_event_unlocked(run_dir, "finished", **counts(state))
