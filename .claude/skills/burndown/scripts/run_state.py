#!/usr/bin/env python3
"""Own a burndown run's state: init, set, get, event, ledger, scope, lens-result, report, watch.

One run directory holds every file: state.json (written only through this module or the other
burndown scripts), events.jsonl, ledger.jsonl, samples.jsonl, HANDOFF.md and status.html. The two
rendered files are views; a resumed or handed-over coordinator reads HANDOFF.md and the card for
each group's stage.
"""

from __future__ import annotations

import argparse
import html
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import bdlib
from bdlib import BurndownError

SCHEMA_VERSION = 1


def new_state(target: str, tracker: str, repo: str, estimate_hours: float) -> dict[str, Any]:
    now = round(time.time(), 3)
    return {
        "version": SCHEMA_VERSION,
        "target": {"ref": target, "tracker": tracker, "repo": repo},
        "created": now,
        "stage": "PLAN",
        "estimate_hours": estimate_hours,
        "owner_wait_s": 0,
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


def set_value(run_dir: Path, path: str, raw: str, *, append: bool = False) -> str | None:
    """Set a value; return a warning when a group move breaks a run rule."""
    value = parse_value(raw)
    with bdlib.update_state(run_dir) as state:
        parts = path.split(".")
        if len(parts) == 3 and parts[0] == "groups" and parts[2] == "stage":
            return _move_group(run_dir, state, parts[1], str(value))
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
    return None


def _move_group(run_dir: Path, state: dict[str, Any], group: str, stage: str) -> str | None:
    if stage not in bdlib.STAGES:
        raise BurndownError(f"unknown stage {stage}")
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
    bdlib.append_event_unlocked(run_dir, "stage", **fields)
    warning = fields.get("warning")
    return str(warning) if warning else None


SCOPE_KEYS = ("planned", "filed_in", "filed_out", "closed", "open")


def record_scope(run_dir: Path, counts: dict[str, int | None]) -> dict[str, Any]:
    """Append a scope point; a count left out carries forward from the last point."""
    with bdlib.update_state(run_dir) as state:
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


def record_lens(run_dir: Path, job_id: str, verdict: str, counts: dict[str, int]) -> None:
    verdict = verdict.upper().replace("_", "-")
    if verdict not in ("GO", "GO-SF", "NO-GO"):
        raise BurndownError("verdict must be GO, GO-SF or NO-GO")
    with bdlib.update_state(run_dir) as state:
        job = state["jobs"].get(job_id)
        if job is None:
            raise BurndownError(f"no job {job_id}")
        job["verdict"] = verdict
        job["findings"] = counts
        bdlib.append_event_unlocked(run_dir, "lens_result", job=job_id, verdict=verdict, **counts)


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
    return max(0.0, now - float(state.get("created", now)) - float(state.get("owner_wait_s", 0)))


def _scope_counts(state: dict[str, Any]) -> dict[str, int]:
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
            f"{state.get('estimate_hours')} h"
        ),
        (
            "- Resume: read SKILL.md, then the card for each group's stage below. "
            "Watch events with `run_state.py watch`."
        ),
    ]
    supervisor = state.get("supervisor", {})
    if supervisor.get("pid"):
        alive = bdlib.same_process(int(supervisor["pid"]), supervisor.get("start"))
        lines.append(
            f"- Supervisor: pid {supervisor['pid']} ({'alive' if alive else 'NOT RUNNING'})"
        )
    counts = _scope_counts(state)
    lines += ["", "## Scope", "", ", ".join(f"{k} {v}" for k, v in counts.items()) or "unset"]
    for label, key in (("Rulings and owner decisions", "rulings"), ("Blocked", "blocked")):
        lines += ["", f"## {label}", ""]
        lines += [f"- {item}" for item in keyed_lines(state.get(key))] or ["- none"]
    lines += [
        "",
        "## Groups",
        "",
        "| Group | Issues | Tier | Surfaces | Stage | Branch | Worktree | Head | PR | Fix | Lens |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, group in sorted(state.get("groups", {}).items()):
        cells = [
            name,
            " ".join(str(i) for i in group.get("issues", [])),
            group.get("tier"),
            " ".join(group.get("surfaces", [])),
            group.get("stage"),
            group.get("branch"),
            group.get("worktree"),
            str(group.get("head") or "")[:10],
            group.get("pr"),
            group.get("fix_rounds", 0),
            group.get("lens_rounds", 0),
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
    lines += ["", "## Next actions", ""]
    lines += [f"- {item}" for item in state.get("next") or []] or ["- none recorded"]
    lines += ["", "## Last events", ""]
    for event in events[-15:]:
        detail = {k: v for k, v in event.items() if k not in ("seq", "t", "type")}
        stamp = time.strftime("%m-%d %H:%M", time.localtime(float(event.get("t", 0))))
        lines.append(f"- {event.get('seq')} {stamp} {event.get('type')} {json.dumps(detail)}")
    return "\n".join(lines) + "\n"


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
    blocked = (
        "".join(f"<li>{esc(b)}</li>" for b in keyed_lines(state.get("blocked"))) or "<li>none</li>"
    )
    recent = "".join(
        f"<li>{esc(str(e.get('seq')))} {esc(str(e.get('type')))} "
        f"{esc(json.dumps({k: v for k, v in e.items() if k not in ('seq', 't', 'type')}))}</li>"
        for e in reversed(events[-20:])
    )
    counts = _scope_counts(state)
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

    The cursor is a byte offset into the append-only events file, so a re-armed watcher resumes
    exactly where the last one stopped: nothing is skipped and nothing is printed twice.
    """
    cursor_path = run_dir / f"watch-{name}.cursor"
    offset = int(cursor_path.read_text().strip() or 0) if cursor_path.is_file() else 0
    events_path = run_dir / bdlib.EVENTS
    deadline = time.time() + max_seconds
    while True:
        if events_path.is_file():
            with events_path.open("rb") as handle:
                handle.seek(offset)
                chunk = handle.read()
            complete = chunk[: chunk.rfind(b"\n") + 1]
            for raw in complete.decode("utf-8", "replace").splitlines():
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                detail = {k: v for k, v in event.items() if k not in ("seq", "t", "type")}
                sys.stdout.write(f"[{event.get('seq')}] {event.get('type')} {json.dumps(detail)}\n")
                sys.stdout.flush()
            if complete:
                offset += len(complete)
                cursor_path.write_text(str(offset))
        if time.time() >= deadline:
            return 0
        time.sleep(poll)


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
    p = sub.add_parser("lens-result", help="record a lens verdict for precision tracking")
    p.add_argument("run_dir")
    p.add_argument("job")
    p.add_argument("--verdict", required=True)
    for name in ("blocking", "reproduced", "refuted", "preexisting"):
        p.add_argument(f"--{name}", type=int, default=0)
    p = sub.add_parser("report", help="render HANDOFF.md and status.html")
    p.add_argument("run_dir")
    p = sub.add_parser("watch", help="stream new events from a saved cursor")
    p.add_argument("run_dir")
    p.add_argument("--name", default="coordinator")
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
