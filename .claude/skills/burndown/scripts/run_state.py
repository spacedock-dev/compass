#!/usr/bin/env python3
"""Own a burndown run's state: init, group, approve, admit, drop, refetch, set, get, wait,
correction, ruling, event, ledger, scope, verdict, report, watch, finish.

One run directory holds every file: state.json (written only through this module or the other
burndown scripts), events.jsonl, ledger.jsonl, samples.jsonl, HANDOFF.md and status.html. The two
rendered files are views; a resumed or handed-over coordinator reads HANDOFF.md and the card for
each group's stage.
"""

from __future__ import annotations

import argparse
import contextlib
import html
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import bdlib
import checkpoint
import guards
from bdlib import BurndownError
from guards import issue_numbers

SCHEMA_VERSION = 1
WATCH_NAME = bdlib.WATCH_NAME
GROUP_COLUMNS: tuple[str, ...] = ("Group", "Issues", "Tier", "Stack", "Stage", "Branch")
GROUP_COLUMNS += ("Worktree", "Base", "Head", "PR", "Fix", "Next", "Blocked on")
GROUP_FIELDS: tuple[str, ...] = ("issues", "tier", "order", "surfaces", "stack", "estimate")
GROUP_FIELDS += ("branch", "base", "worktree", "pr", "head", "next", "blocked_on", "partial")
BUDGET_FIELDS = ("review_minutes", "fix_minutes")
GROUP_FIELDS += BUDGET_FIELDS
VERDICTS = {
    "GO": "GO",
    "GO-SF": "GO-SF",
    "GO WITH SHOULD-FIX": "GO-SF",
    "GO WITH FIXES": "GO-SF",
    "NO-GO": "NO-GO",
}


def new_state(target: str, tracker: str, repo: str, estimate_hours: float) -> dict[str, Any]:
    now = round(time.time(), 3)
    return {
        "version": SCHEMA_VERSION,
        "target": {"ref": target, "tracker": tracker, "repo": repo},
        "created": now,
        "stage": "PLAN",
        "estimate_hours": estimate_hours,
        "owner_wait_s": 0,
        "owner_wait_open": None,
        "owner_corrections": [],
        "scope": {"planned": [], "filed_in": [], "filed_out": [], "closed": [], "history": []},
        "groups": {},
        "jobs": {},
        "tracker_ids": {"status_comments": {}, "project_items": {}, "project": {}},
        "rulings": {},
        "blocked": {},
        "next": [],
        "checkpoints": {},
        "supervisor": {},
    }


def parse_value(raw: str) -> object:
    try:
        return json.loads(raw)
    except ValueError:
        return raw


SCRIPT_KEPT = ("scope", "first_estimate_hours", "admitted_hours", "finished", "readiness")


def set_value(run_dir: Path, path: str, raw: str, *, append: bool = False) -> str | None:
    """Set a value; return a warning when a group move breaks a run rule."""
    value = parse_value(raw)
    with bdlib.update_state(run_dir) as state:
        parts = path.split(".")
        if len(parts) == 3 and parts[0] == "groups" and parts[2] == "stage":
            return _move_group(run_dir, state, parts[1], str(value))
        if len(parts) == 3 and parts[0] == "groups" and parts[2] == "issues":
            raise BurndownError("set a group's issues with `run_state.py group`")
        if parts[0] in SCRIPT_KEPT:
            raise BurndownError(f"{parts[0]} is kept by the scripts; use admit, drop or finish")
        if parts[0] == "groups" and len(parts) < 3:
            raise BurndownError("write a group with `run_state.py group`, one field at a time")
        if path == "stage":
            if value not in bdlib.STAGES:
                raise BurndownError(f"unknown stage {value}")
            bdlib.append_event_unlocked(run_dir, "run_stage", stage=value, was=state.get("stage"))
        if append:
            try:
                current = bdlib.get_path(state, path)
            except BurndownError:
                current = []
            if not isinstance(current, list):
                raise BurndownError(f"{path} is not a list")
            current.append(value)
            value = current
        bdlib.set_path(state, path, value)
        if path == "estimate_hours" and guards.frozen(state) and not guards.held_first(state):
            state["first_estimate_hours"] = float(str(value))
    return None


def _move_group(run_dir: Path, state: dict[str, Any], group: str, stage: str) -> str | None:
    if stage not in bdlib.STAGES:
        raise BurndownError(f"unknown stage {stage}")
    if group not in state["groups"]:
        guards.refuse_outsiders(state, group, None)
    record = state["groups"].setdefault(group, {"stage": "PLAN", "fix_rounds": 0})
    was = record.get("stage", "PLAN")
    if stage != "STOPPED" and stage not in bdlib.TRANSITIONS.get(was, ()):
        allowed = ", ".join(bdlib.TRANSITIONS.get(was, ())) or "nothing"
        raise BurndownError(f"{group} cannot move from {was} to {stage}; allowed: {allowed}")
    record["stage"] = stage
    record["stage_since"] = round(time.time(), 3)
    fields: dict[str, Any] = {"group": group, "stage": stage, "was": was}
    if stage == "FIX":
        record["fix_rounds"] = int(record.get("fix_rounds", 0)) + 1
        fields["fix_round"] = record["fix_rounds"]
    if stage == "REVIEW":
        record["lens_rounds"] = int(record.get("lens_rounds", 0)) + 1
        if record["lens_rounds"] > 1:
            fields["warning"] = "second lens round; the rule is one lens round per PR"
    if stage == "LANDED":
        record.setdefault("landed_at", record["stage_since"])
    if stage in ("RECONCILED", "CLOSEOUT"):
        record.setdefault("reconciled_at", record["stage_since"])
    elif stage == "VERIFY" or stage in bdlib.IN_FLIGHT:
        record.pop("reconciled_at", None)
    bdlib.append_event_unlocked(run_dir, "stage", **fields)
    guards.count_scope(run_dir, state)
    warning = fields.get("warning")
    return str(warning) if warning else None


SCOPE_KEYS = ("planned", "filed_in", "filed_out", "closed", "open")


def record_scope(run_dir: Path, counts: dict[str, int | None]) -> dict[str, Any]:
    """Append a scope point; a count left out carries forward from the last point.

    Once approved, the counts come from the groups. On 2026-12-23 a run ended with 32 issues closed
    and a typed-in count of 0, so the scope alarm never had anything to compare.
    """
    with bdlib.update_state(run_dir) as state:
        if guards.frozen(state):
            if any(value is not None for value in counts.values()):
                raise BurndownError("scope is counted from the groups; use admit, drop or refetch")
            return guards.count_scope(run_dir, state) or {}
        history = state["scope"].setdefault("history", [])
        last = history[-1] if history else {}
        merged: dict[str, int] = {}
        for key in SCOPE_KEYS:
            value = counts.get(key)
            merged[key] = int(last.get(key, 0)) if value is None else value
        point: dict[str, Any] = {"t": round(time.time(), 3), **merged}
        history.append(point)
        bdlib.append_event_unlocked(run_dir, "scope", **merged)
        return point


def normal_verdict(raw: str) -> str:
    key = " ".join(raw.upper().replace("_", "-").split())
    if key not in VERDICTS:
        raise BurndownError("verdict must be GO, GO with should-fix (GO-SF) or NO-GO")
    return VERDICTS[key]


def record_lens(run_dir: Path, job_id: str, verdict: str, counts: dict[str, int]) -> None:
    """Record a lens or arbiter verdict; lenses feed precision, an arbiter's feeds the stop rule."""
    verdict = normal_verdict(verdict)
    with bdlib.update_state(run_dir) as state:
        job = state["jobs"].get(job_id)
        if job is None:
            raise BurndownError(f"no job {job_id}")
        if job.get("kind") not in ("lens", "arbiter"):
            raise BurndownError(f"{job_id} is a {job.get('kind')} job, not a lens or arbiter")
        job["verdict"] = verdict
        job["findings"] = counts
        etype = "arbiter_result" if job.get("kind") == "arbiter" else "lens_result"
        bdlib.append_event_unlocked(run_dir, etype, job=job_id, verdict=verdict, **counts)


def shown_issues(group: dict[str, Any]) -> str:
    """The report's issue cell; a stored value it cannot read is shown as it is, never fatal."""
    try:
        return " ".join(str(n) for n in issue_numbers(group.get("issues")))
    except BurndownError:
        return str(group.get("issues"))


def write_group(run_dir: Path, group: str, fields: dict[str, object]) -> dict[str, Any]:
    """Create or update a group's plan and resume fields; the stage moves only through `set`."""
    unknown = sorted(set(fields) - set(GROUP_FIELDS))
    if unknown:
        raise BurndownError(f"unknown group fields {unknown}; known: {', '.join(GROUP_FIELDS)}")
    if "issues" in fields:
        fields = {**fields, "issues": issue_numbers(fields["issues"])}
    if "partial" in fields:
        fields = {**fields, "partial": issue_numbers(fields["partial"])}
    with bdlib.update_state(run_dir) as state:
        if "issues" in fields or group not in state["groups"]:
            named = issue_numbers(fields.get("issues")) or None
            guards.refuse_outsiders(state, group, named)
        record = state["groups"].setdefault(group, {"stage": "PLAN", "fix_rounds": 0})
        record.update({k: v for k, v in fields.items() if v is not None or k in BUDGET_FIELDS})
        bdlib.append_event_unlocked(run_dir, "group", group=group, **fields)
        guards.count_scope(run_dir, state)
        return dict(record)


def approve(run_dir: Path, accept_gaps: str = "") -> list[str]:
    """The owner's yes: scope freezes, and the run and every group at PLAN move to APPROVED."""
    with bdlib.update_state(run_dir) as state:
        if not state["groups"]:
            raise BurndownError("write the groups with `run_state.py group` before approving")
        gap = guards.readiness_gap(state)
        if gap and not accept_gaps.strip() and not guards.frozen(state):
            raise BurndownError(f"{gap}, or pass --accept-gaps with the owner's words")
        if accept_gaps.strip():
            bdlib.append_event_unlocked(run_dir, "gaps_accepted", owner=accept_gaps[:300])
        guards.freeze(run_dir, state)
        moved = []
        for name, record in sorted(state["groups"].items()):
            if record.get("stage", "PLAN") == "PLAN":
                _move_group(run_dir, state, name, "APPROVED")
                moved.append(name)
        was = state.get("stage")
        if was in ("PLAN", "STOPPED"):
            bdlib.append_event_unlocked(run_dir, "run_stage", stage="APPROVED", was=was)
            state["stage"] = "APPROVED"
        return moved


def owner_wait(run_dir: Path, action: str, reason: str, now: float | None = None) -> float:
    """Open or close a wait on the owner; closed waits come out of the work time."""
    now = time.time() if now is None else now
    with bdlib.update_state(run_dir) as state:
        current = state.get("owner_wait_open")
        if action == "start":
            if current:
                raise BurndownError(f"a wait is already open: {current.get('reason')}")
            state["owner_wait_open"] = {"since": round(now, 3), "reason": reason}
            bdlib.append_event_unlocked(run_dir, "owner_wait", action="start", reason=reason)
            return 0.0
        if not current:
            raise BurndownError("no wait is open")
        waited = max(0.0, now - float(current["since"]))
        state["owner_wait_s"] = float(state.get("owner_wait_s", 0)) + waited
        state["owner_wait_open"] = None
        bdlib.append_event_unlocked(
            run_dir, "owner_wait", action="stop", reason=current.get("reason"), waited_s=waited
        )
        return waited


def owner_correction(run_dir: Path, text: str) -> str:
    """Record an owner correction; the supervisor then announces an event checkpoint."""
    with bdlib.update_state(run_dir) as state:
        corrections = state.setdefault("owner_corrections", [])
        key = f"c{len(corrections) + 1}"
        corrections.append(key)
        state.setdefault("correction_notes", {})[key] = text
        bdlib.append_event_unlocked(run_dir, "owner_correction", key=key, text=text[:300])
        return key


def owner_ruling(run_dir: Path, text: str, issue: str | None = None) -> str:
    """Record an owner decision. Unlike a correction, it raises no checkpoint."""
    with bdlib.update_state(run_dir) as state:
        rulings = state.get("rulings")
        if isinstance(rulings, list):
            # Older runs kept a plain list; keep it a list.
            rulings.append(f"{issue}: {text}" if issue else text)
            key = f"r{len(rulings)}"
        else:
            rulings = state["rulings"] = rulings if isinstance(rulings, dict) else {}
            # By issue when it rules on one, as `set rulings.<issue>` keeps them; a second ruling
            # on that issue is `<issue>-2`, never an overwrite.
            number, key = 1, str(issue) if issue else "r1"
            while key in rulings:
                number += 1
                key = f"{issue}-{number}" if issue else f"r{number}"
            rulings[key] = text
        bdlib.append_event_unlocked(run_dir, "owner_ruling", key=key, text=text[:300])
        return key


def owner_counts(state: dict[str, Any]) -> dict[str, int]:
    """Rulings and corrections, counted apart: a ruling is not the coordinator's error."""
    return {
        "rulings": len(keyed_lines(state.get("rulings"))),
        "corrections": len(state.get("owner_corrections") or []),
    }


def lens_precision(state: dict[str, Any]) -> list[dict[str, Any]]:
    """NO-GO rate and reproduction rate per lens model, from recorded lens verdicts."""
    table: dict[str, dict[str, Any]] = {}
    for job in state.get("jobs", {}).values():
        if job.get("kind") != "lens" or "verdict" not in job:
            continue
        model = f"{job.get('cli')}:{job.get('model')}"
        row = table.setdefault(
            model, {"model": model, "rounds": 0, "nogo": 0, "blocking": 0, "reproduced": 0}
        )
        row["rounds"] += 1
        row["nogo"] += job["verdict"] == "NO-GO"
        findings = job.get("findings", {})
        row["blocking"] += int(findings.get("blocking", 0))
        row["reproduced"] += int(findings.get("reproduced", 0))
    return sorted(table.values(), key=lambda row: row["model"])


def keyed_lines(value: object) -> list[str]:
    """Rulings and blockers are kept by issue; older runs kept a plain list."""
    if isinstance(value, dict):
        return [f"{key}: {text}" for key, text in value.items()]
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def elapsed_work_s(state: dict[str, Any], now: float) -> float:
    return bdlib.work_seconds(state, now)


def unread_handbacks(state: dict[str, Any]) -> list[str]:
    return [
        job_id
        for job_id, job in sorted(state.get("jobs", {}).items())
        if job.get("state") == "exited"
        and not job.get("handback_checked")
        and job.get("reason") != "stopped"
    ]


def due_unrendered(state: dict[str, Any]) -> list[str]:
    """Checkpoints announced and not yet rendered: they stay due across a compaction."""
    return checkpoint.pending(state, None)


def _scope_counts(state: dict[str, Any]) -> dict[str, int]:
    if guards.frozen(state):
        return guards.counts(state)
    history = state.get("scope", {}).get("history", [])
    if history:
        last = history[-1]
        return {k: int(v) for k, v in last.items() if k != "t" and isinstance(v, int | float)}
    scope = state.get("scope", {})
    return {k: len(scope.get(k, [])) for k in ("planned", "filed_in", "filed_out", "closed")}


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "/").replace("\n", " ")


def running_jobs(state: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (job_id, job)
        for job_id, job in sorted(state.get("jobs", {}).items())
        if job.get("state") in bdlib.LIVE_JOB_STATES
    ]


def render_handoff(state: dict[str, Any], run_dir: Path, events: list[dict[str, Any]]) -> str:
    now = time.time()
    target = state.get("target", {})
    lines = [
        f"# HANDOFF: {target.get('ref')}",
        "",
        "Generated by run_state.py report from state.json; do not edit by hand.",
        "",
        f"- Run dir: `{run_dir}`",
        f"- Tracker: {target.get('tracker')} {target.get('repo') or ''}".rstrip(),
        f"- Run stage: {state.get('stage')}",
        (
            f"- Work elapsed: {elapsed_work_s(state, now) / 3600:.1f} h of an estimated "
            f"{state.get('estimate_hours')} h (the overrun stop is held to "
            f"{guards.held_estimate(state):g} h)"
        ),
        f"- Finished: {'yes' if state.get('finished') else 'no, see `run_state.py finish`'}",
        (
            "- Resume: read SKILL.md, then the card for each group's stage below. Re-arm the "
            f"watcher with `python3 $S/run_state.py watch {run_dir} --name {WATCH_NAME}`."
        ),
        f"- Status page for the owner: `{run_dir / 'status.html'}`",
    ]
    wait = state.get("owner_wait_open")
    if wait:
        since = _clock(wait.get("since"))
        lines.append(f"- Waiting on the owner since {since}: {wait.get('reason')}")
    supervisor = state.get("supervisor", {})
    if supervisor.get("pid"):
        alive = bdlib.same_process(int(supervisor["pid"]), supervisor.get("start"))
        lines.append(
            f"- Supervisor: pid {supervisor['pid']} ({'alive' if alive else 'NOT RUNNING'})"
        )
    owner = owner_counts(state)
    lines.append(f"- Owner rulings: {owner['rulings']}. Owner corrections: {owner['corrections']}.")
    counts = _scope_counts(state)
    lines += ["", "## Scope", "", ", ".join(f"{k} {v}" for k, v in counts.items()) or "unset"]
    for label, key in (
        ("Rulings and owner decisions", "rulings"),
        ("Blocked", "blocked"),
        ("Owner corrections", "correction_notes"),
    ):
        lines += ["", f"## {label}", ""]
        lines += [f"- {item}" for item in keyed_lines(state.get(key))] or ["- none"]
    lines += [
        "",
        "## Groups",
        "",
        "| " + " | ".join(GROUP_COLUMNS) + " |",
        "|---" * 13 + "|",
    ]
    for name, group in sorted(state.get("groups", {}).items()):
        cells = [
            name,
            shown_issues(group),
            group.get("tier"),
            group.get("stack"),
            group.get("stage"),
            group.get("branch"),
            group.get("worktree"),
            group.get("base"),
            str(group.get("head") or "")[:10],
            group.get("pr"),
            group.get("fix_rounds", 0),
            group.get("next"),
            group.get("blocked_on"),
        ]
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    ids = state.get("tracker_ids", {})
    lines += ["", "## Tracker IDs", "", "```json", json.dumps(ids, indent=1, sort_keys=True), "```"]
    lines += ["", "## Running jobs", ""]
    jobs = running_jobs(state)
    for job_id, job in jobs:
        elapsed = now - float(job.get("started_at", now))
        lines.append(
            f"- {job_id}: {job.get('kind')} {job.get('cli')} {job.get('model') or ''} "
            f"{bdlib.fmt_minutes(elapsed)} of ~{job.get('typical_min')}m, pid {job.get('pid')}"
            + (" PAUSED" if job.get("state") == "paused" else "")
        )
    if not jobs:
        lines.append("- none")
    lines += ["", "## Hand-backs not yet checked", ""]
    lines += [f"- {job_id}" for job_id in unread_handbacks(state)] or ["- none"]
    lines += ["", "## Capped jobs", ""]
    lines += capped_jobs(state) or ["- none"]
    lines += ["", "## Checkpoints due", ""]
    due = [f"- {key}" for key in due_unrendered(state)]
    due += [f"- {key} (rendered, no answer)" for key in guards.unanswered(state)]
    lines += due or ["- none"]
    lines += ["", "## Next actions", ""]
    lines += [f"- {item}" for item in state.get("next") or []] or ["- none recorded"]
    lines += ["", "## Last events", ""]
    for event in events[-15:]:
        detail = {k: v for k, v in event.items() if k not in ("seq", "t", "type")}
        stamp = time.strftime("%m-%d %H:%M", time.localtime(float(event.get("t", 0))))
        lines.append(f"- {event.get('seq')} {stamp} {event.get('type')} {json.dumps(detail)}")
    return "\n".join(lines) + "\n"


def capped_jobs(state: dict[str, Any]) -> list[str]:
    """Each job stopped at its cap with the commits it left, to verify rather than redo."""
    lines = []
    for job_id, job in sorted(state.get("jobs", {}).items()):
        commits = job.get("commits")
        if commits is None:
            continue
        count = f"{len(commits)}{'+' if len(commits) >= bdlib.LEFT_COMMITS_LIMIT else ''}"
        lines.append(
            f"- {job_id}: {count} commit{'' if len(commits) == 1 else 's'} beyond "
            f"{job.get('commits_since')}, handback {job.get('handback')}, in {job.get('worktree')}"
        )
        lines += [f"  - {line}" for line in commits]
    return lines


def _clock(value: object) -> str:
    seconds = float(value) if isinstance(value, (int, float, str)) else 0.0
    return time.strftime("%m-%d %H:%M", time.localtime(seconds))


def _scope_svg(history: list[dict[str, Any]]) -> str:
    if len(history) < 2:
        return "<p>Not enough scope points yet.</p>"
    width, height = 640, 200
    t0, t1 = float(history[0]["t"]), float(history[-1]["t"])
    span = max(t1 - t0, 1.0)
    keys = [("open", "#b45309"), ("closed", "#15803d"), ("filed_in", "#1d4ed8")]
    peak = max(max(int(p.get(k, 0)) for p in history) for k, _ in keys) or 1
    lines = []
    for key, colour in keys:
        points = " ".join(
            f"{(float(p['t']) - t0) / span * width:.1f},"
            f"{height - int(p.get(key, 0)) / peak * (height - 10):.1f}"
            for p in history
        )
        lines.append(
            f'<polyline fill="none" stroke="{colour}" stroke-width="2" points="{points}"/>'
        )
    legend = " ".join(f'<span style="color:{c}">{k}</span>' for k, c in keys)
    return (
        f'<svg width="{width}" height="{height}" role="img" aria-label="scope over time">'
        + "".join(lines)
        + f"</svg><p>{legend}</p>"
    )


def _review_budget(group: dict[str, Any]) -> str:
    def minutes(value: object) -> int | float | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        return None

    total, fixes = minutes(group.get("review_minutes")), minutes(group.get("fix_minutes"))
    if total is None or fixes is None:
        return "unknown"
    if not 0 <= fixes <= total < float("inf"):
        return "unknown"
    return f"{total} min including {fixes} min for fixes"


def render_status(
    state: dict[str, Any], events: list[dict[str, Any]], sample: dict[str, Any]
) -> str:
    now = time.time()
    esc = html.escape
    rows = []
    for job_id, job in running_jobs(state):
        elapsed = now - float(job.get("started_at", now))
        rows.append(
            "<tr>"
            + "".join(
                f"<td>{esc(str(v))}</td>"
                for v in (
                    job_id,
                    job.get("kind"),
                    f"{job.get('cli')} {job.get('model') or ''}",
                    f"{bdlib.fmt_minutes(elapsed)} / ~{job.get('typical_min')}m",
                    f"{int(job.get('rss_kb', 0)) // 1024} MB",
                    job.get("state"),
                )
            )
            + "</tr>"
        )
    lens_rows = "".join(
        f"<tr><td>{esc(r['model'])}</td><td>{r['rounds']}</td>"
        f"<td>{r['nogo']} ({100 * r['nogo'] // max(r['rounds'], 1)}%)</td>"
        f"<td>{r['reproduced']} of {r['blocking']} blocking</td></tr>"
        for r in lens_precision(state)
    )
    blocked_items = keyed_lines(state.get("blocked")) + [
        f"{name}: {group['blocked_on']}"
        for name, group in sorted(state.get("groups", {}).items())
        if group.get("blocked_on")
    ]
    blocked = "".join(f"<li>{esc(b)}</li>" for b in blocked_items) or "<li>none</li>"
    group_rows = "".join(
        "<tr>"
        + "".join(
            f"<td>{esc(str(v or ''))}</td>"
            for v in (
                name,
                shown_issues(group),
                group.get("tier"),
                group.get("stage"),
                _review_budget(group),
                f"#{group['pr']}" if group.get("pr") else "",
                str(group.get("head") or "")[:10],
                group.get("next"),
            )
        )
        + "</tr>"
        for name, group in sorted(state.get("groups", {}).items(), key=_group_order)
    )
    wait = state.get("owner_wait_open")
    owner = [f"Open wait since {_clock(wait.get('since'))}: {wait.get('reason')}"] if wait else []
    owner += [f"Checkpoint due: {key}" for key in due_unrendered(state)]
    owner_items = "".join(f"<li>{esc(o)}</li>" for o in owner) or "<li>nothing</li>"
    recent = "".join(
        f"<li>{esc(str(e.get('seq')))} {esc(str(e.get('type')))} "
        f"{esc(json.dumps({k: v for k, v in e.items() if k not in ('seq', 't', 'type')}))}</li>"
        for e in reversed(events[-20:])
    )
    counts = _scope_counts(state)
    owner_count = owner_counts(state)
    system = ", ".join(f"{k} {v}" for k, v in sample.items() if k != "top_foreign") or "no sample"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="30">
<title>Burndown: {esc(str(state.get("target", {}).get("ref")))}</title>
<style>body{{font:14px system-ui;margin:2em;max-width:60em}}
td,th{{padding:2px 8px;text-align:left}}</style>
</head><body>
<h1>Burndown: {esc(str(state.get("target", {}).get("ref")))}</h1>
<p>Stage {esc(str(state.get("stage")))}. Work elapsed {elapsed_work_s(state, now) / 3600:.1f} h of
{esc(str(state.get("estimate_hours")))} h estimated. Updated {time.strftime("%H:%M:%S")}.</p>
<h2>Scope</h2><p>{esc(", ".join(f"{k} {v}" for k, v in counts.items()))}</p>
{_scope_svg(state.get("scope", {}).get("history", []))}
<h2>Groups</h2><table><tr><th>Group</th><th>Issues</th><th>Tier</th><th>Stage</th>
<th>Review budget</th><th>PR</th><th>Head</th><th>Next</th></tr>
{group_rows or "<tr><td>no groups yet</td></tr>"}</table>
<h2>Waiting on the owner</h2><ul>{owner_items}</ul>
<p>Owner rulings {owner_count["rulings"]}, corrections {owner_count["corrections"]}.</p>
<h2>Running</h2><table><tr><th>Job</th><th>Kind</th><th>Model</th><th>Elapsed</th><th>RSS</th>
<th>State</th></tr>{"".join(rows) or "<tr><td>none</td></tr>"}</table>
<h2>Blocked</h2><ul>{blocked}</ul>
<h2>Lens precision</h2><table>
<tr><th>Model</th><th>Rounds</th><th>NO-GO</th><th>Reproduced</th></tr>
{lens_rows or "<tr><td>no verdicts yet</td></tr>"}</table>
<h2>System</h2><p>{esc(system)}</p>
<h2>Recent events</h2><ul>{recent}</ul>
</body></html>
"""


def _group_order(item: tuple[str, dict[str, Any]]) -> tuple[int, str]:
    return int(item[1].get("order") or 0), item[0]


def report(run_dir: Path) -> tuple[Path, Path]:
    with bdlib.locked(run_dir):
        state = bdlib.read_state(run_dir)
        events = bdlib.read_jsonl(run_dir / bdlib.EVENTS)
    samples = bdlib.read_jsonl(run_dir / bdlib.SAMPLES)
    handoff = run_dir / "HANDOFF.md"
    status = run_dir / "status.html"
    handoff.write_text(render_handoff(state, run_dir, events), encoding="utf-8")
    status.write_text(
        render_status(state, events, samples[-1] if samples else {}), encoding="utf-8"
    )
    return handoff, status


def watch(run_dir: Path, name: str, max_seconds: float, poll: float) -> int:
    """Print events after this watcher's cursor, one line each, saving the cursor as it goes.

    The cursor is a byte offset into the append-only events file, saved atomically after each
    line, so a re-armed watcher resumes where the last one stopped. Nothing is skipped; a watcher
    killed between printing a line and saving its cursor prints that one line again, with the same
    sequence number.

    The cursor's mtime is also the watcher's heartbeat, touched every poll, so `checkpoint.py
    status` can tell a watcher nobody re-armed from a quiet run.
    """
    cursor_path = run_dir / f"watch-{name}.cursor"
    offset = 0
    if cursor_path.is_file():
        text = cursor_path.read_text().strip()
        if not text.isdigit():
            raise BurndownError(f"{cursor_path} is unreadable; fix or delete it deliberately")
        offset = int(text)
    _save_cursor(cursor_path, offset)
    events_path = run_dir / bdlib.EVENTS
    deadline = time.time() + max_seconds
    while True:
        os.utime(cursor_path)
        if events_path.is_file():
            with events_path.open("rb") as handle:
                handle.seek(offset)
                chunk = handle.read()
            complete = chunk[: chunk.rfind(b"\n") + 1]
            for raw in complete.splitlines(keepends=True):
                with contextlib.suppress(ValueError):
                    event = json.loads(raw)
                    detail = {k: v for k, v in event.items() if k not in ("seq", "t", "type")}
                    line = f"[{event.get('seq')}] {event.get('type')} {json.dumps(detail)}\n"
                    sys.stdout.write(line)
                    sys.stdout.flush()
                offset += len(raw)
                _save_cursor(cursor_path, offset)
        if time.time() >= deadline:
            # 2026-12-05: a watcher exited, nobody re-armed it, and two capped jobs went unseen
            # for 19 h. The exit is itself a line, so whatever streams this output sees it.
            sys.stdout.write(
                f"[watch] exited; re-arm now, before replying: python3 $S/run_state.py watch "
                f"{run_dir} --name {name}\n"
            )
            sys.stdout.flush()
            return 0
        time.sleep(poll)


def _save_cursor(path: Path, offset: int) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(str(offset))
    tmp.replace(path)


def init(run_dir: Path, args: argparse.Namespace) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    if (run_dir / bdlib.STATE).exists():
        raise BurndownError(f"{run_dir} already holds a run; resume it instead of starting another")
    for sub in ("logs", "out", "exit", "prompts", "checkpoints"):
        (run_dir / sub).mkdir(exist_ok=True)
    templates = run_dir / "templates"
    if not templates.exists():
        shutil.copytree(bdlib.SKILL_DIR / "templates", templates)
    bdlib.write_json_atomic(
        run_dir / bdlib.STATE, new_state(args.target, args.tracker, args.repo, args.estimate_hours)
    )
    bdlib.append_event(run_dir, "init", target=args.target, tracker=args.tracker)
    report(run_dir)


def _pairs(items: list[str]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise BurndownError(f"expected key=value, got {item}")
        fields[key] = parse_value(value)
    return fields


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init", help="create the run directory and state")
    p.add_argument("run_dir")
    p.add_argument("--target", required=True)
    p.add_argument("--tracker", choices=("github", "linear"), required=True)
    p.add_argument("--repo", default="")
    p.add_argument("--estimate-hours", type=float, default=0.0)
    p = sub.add_parser("get", help="print a value from state.json")
    p.add_argument("run_dir")
    p.add_argument("path", nargs="?", default="")
    p = sub.add_parser("set", help="set a value (JSON, or a plain string)")
    p.add_argument("run_dir")
    p.add_argument("path")
    p.add_argument("value")
    p.add_argument("--append", action="store_true", help="append to the list at path")
    p = sub.add_parser("event", help="append an event")
    p.add_argument("run_dir")
    p.add_argument("type")
    p.add_argument("fields", nargs="*", help="key=value")
    p = sub.add_parser("ledger", help="record a created, adopted or removed item")
    p.add_argument("run_dir")
    p.add_argument("action", choices=("created", "adopted", "removed"))
    p.add_argument("kind")
    p.add_argument("id")
    p.add_argument("fields", nargs="*", help="key=value")
    p = sub.add_parser("scope", help="record scope counts at a checkpoint")
    p.add_argument("run_dir")
    for name in ("planned", "filed-in", "filed-out", "closed", "open"):
        p.add_argument(f"--{name}", type=int)
    p = sub.add_parser("group", help="write a group's plan and resume fields")
    p.add_argument("run_dir")
    p.add_argument("group")
    p.add_argument("fields", nargs="+", help=f"key=value; keys: {', '.join(GROUP_FIELDS)}")
    p = sub.add_parser("approve", help="the owner's yes: run and PLAN groups to APPROVED")
    p.add_argument("run_dir")
    p.add_argument("--accept-gaps", default="", help="the owner's words accepting readiness gaps")
    for name, text in (
        ("admit", "add issues to the approved scope, on the owner's words"),
        ("drop", "take issues out of the approved scope, on the owner's words"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("run_dir")
        p.add_argument("--issues", required=True, help="issue numbers, such as 12,13")
        p.add_argument("--owner", required=True, help="what the owner said about these issues")
        if name == "admit":
            p.add_argument("--hours", type=float, default=0.0, help="hours the owner agreed to add")
    p = sub.add_parser("refetch", help="record the target's issues as the tracker shows them now")
    p.add_argument("run_dir")
    p.add_argument("--open", default="", help="every open issue number on the target")
    p.add_argument("--closed", default="", help="every closed issue number on the target")
    p = sub.add_parser("finish", help="mark the run finished, or list what is left")
    p.add_argument("run_dir")
    p = sub.add_parser("wait", help="open or close a wait on the owner")
    p.add_argument("run_dir")
    p.add_argument("action", choices=("start", "stop"))
    p.add_argument("reason", nargs="?", default="")
    p = sub.add_parser("correction", help="record an owner correction (an event checkpoint)")
    p.add_argument("run_dir")
    p.add_argument("text")
    p = sub.add_parser("ruling", help="record an owner decision (no checkpoint)")
    p.add_argument("run_dir")
    p.add_argument("text")
    p.add_argument("--issue", help="the issue it rules on; kept as rulings.<issue>")
    p = sub.add_parser("lens-result", help="record a lens or arbiter verdict")
    p.add_argument("run_dir")
    p.add_argument("job")
    p.add_argument("--verdict", required=True)
    for name in ("blocking", "reproduced", "refuted", "preexisting"):
        p.add_argument(f"--{name}", type=int, default=0)
    p = sub.add_parser("report", help="render HANDOFF.md and status.html")
    p.add_argument("run_dir")
    p = sub.add_parser("watch", help="stream new events from a saved cursor")
    p.add_argument("run_dir")
    p.add_argument("--name", default=WATCH_NAME)
    p.add_argument("--max-seconds", type=float, default=1700)
    p.add_argument("--poll", type=float, default=2.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            init(Path(args.run_dir).resolve(), args)
            return 0
        run_dir = bdlib.run_path(args.run_dir)
        if args.command == "get":
            state = bdlib.read_state(run_dir)
            print(json.dumps(bdlib.get_path(state, args.path), indent=1, sort_keys=True))
        elif args.command == "set":
            warning = set_value(run_dir, args.path, args.value, append=args.append)
            if warning:
                print(f"run_state: {args.path}: {warning}", file=sys.stderr)
        elif args.command == "group":
            print(json.dumps(write_group(run_dir, args.group, _pairs(args.fields)), sort_keys=True))
        elif args.command == "approve":
            print(
                "approved: " + (", ".join(approve(run_dir, args.accept_gaps)) or "no PLAN groups")
            )
        elif args.command == "admit":
            issues = issue_numbers(args.issues)
            print(json.dumps(guards.admit(run_dir, issues, args.owner, args.hours)))
        elif args.command == "drop":
            print(json.dumps(guards.drop(run_dir, issue_numbers(args.issues), args.owner)))
        elif args.command == "refetch":
            stray = guards.refetch(run_dir, issue_numbers(args.open), issue_numbers(args.closed))
            if stray:
                named = ", ".join(f"#{n}" for n in stray)
                print(f"open on the target and never approved: {named}", file=sys.stderr)
                return 1
        elif args.command == "finish":
            guards.finish(run_dir, checkpoint.pending)
            print("finished")
        elif args.command == "wait":
            waited = owner_wait(run_dir, args.action, args.reason)
            if args.action == "stop":
                print(f"owner wait closed after {waited / 60:.0f} min")
        elif args.command == "correction":
            print(owner_correction(run_dir, args.text))
        elif args.command == "ruling":
            print(owner_ruling(run_dir, args.text, args.issue))
        elif args.command == "event":
            print(json.dumps(bdlib.append_event(run_dir, args.type, **_pairs(args.fields))))
        elif args.command == "ledger":
            bdlib.ledger(run_dir, args.action, args.kind, args.id, **_pairs(args.fields))
        elif args.command == "scope":
            counts = {key: getattr(args, key) for key in SCOPE_KEYS}
            print(json.dumps(record_scope(run_dir, counts)))
        elif args.command == "lens-result":
            counts = {
                "blocking": args.blocking,
                "reproduced": args.reproduced,
                "refuted": args.refuted,
                "preexisting": args.preexisting,
            }
            record_lens(run_dir, args.job, args.verdict, counts)
        elif args.command == "report":
            for path in report(run_dir):
                print(path)
        elif args.command == "watch":
            return watch(run_dir, args.name, args.max_seconds, args.poll)
    except BurndownError as error:
        print(f"run_state: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
