#!/usr/bin/env python3
"""Stop-rule status, checkpoint triggers, checkpoint prompts and proposed skill changes.

`status` prints the stop checklist against state.json. The supervisor calls `due` and
`scope_alarm` every tick and announces each once. `render` writes the prompt a fresh subagent
answers for a checkpoint. `propose` and `proposals` collect skill changes for closeout, each held
to the size budgets below.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import TYPE_CHECKING, Any

import bdlib
import guards
from bdlib import BurndownError

if TYPE_CHECKING:
    from pathlib import Path

# Loaded-file size budgets in bytes. The skill test holds the files to these.
BUDGETS = {
    "SKILL.md": 5000,
    "cards/": 5000,
    "adapters/": 10000,
    "profile/": 6500,
    "templates/": 5000,
}
CHECKPOINT_KINDS = ("plan-critic", "midpoint", "landings", "closeout", "event")
SCOPE_WINDOW = 3
# Longer than the watcher's default 1,700 s life, so a watcher re-armed when it exits never trips
# this; on 2026-12-05 a missed re-arm left two capped jobs unseen for 19 h.
WATCHER_STALE_S = 1800


def budget_for(relative: str) -> int | None:
    for prefix, limit in BUDGETS.items():
        if relative == prefix or (prefix.endswith("/") and relative.startswith(prefix)):
            return limit
    return None


def _counts(state: dict[str, Any]) -> dict[str, int]:
    history = state.get("scope", {}).get("history", [])
    return {k: int(v) for k, v in history[-1].items() if k != "t"} if history else {}


def due(state: dict[str, Any], now: float) -> list[str]:
    """Checkpoint keys that are due and not yet announced."""
    announced = set(state.get("checkpoints", {}).get("announced", []))
    keys: list[str] = []
    stage = state.get("stage")
    if stage not in ("PLAN", None):
        keys.append("plan-critic")
    counts = _counts(state)
    planned = counts.get("planned", 0) + counts.get("filed_in", 0)
    estimate_s = guards.held_estimate(state) * 3600
    work_s = bdlib.work_seconds(state, now)
    if (planned and counts.get("closed", 0) * 2 >= planned) or (
        estimate_s and work_s * 2 >= estimate_s
    ):
        keys.append("midpoint")
    landings = guards.landing_review(state)
    if landings:
        keys.append(landings)
    live = [g for g in state.get("groups", {}).values() if g.get("stage") != "STOPPED"]
    all_done = guards.frozen(state) and live and all(g.get("reconciled_at") for g in live)
    if stage == "CLOSEOUT" or all_done:
        keys.append("closeout")
    for name, group in sorted(state.get("groups", {}).items()):
        if int(group.get("fix_rounds", 0)) >= 2:
            keys.append(f"event:second-fix-round:{name}")
        for head, count in sorted(group.get("ci_red", {}).items()):
            if int(count) >= 2:
                keys.append(f"event:ci-red-twice:{name}:{head[:10]}")
    keys.extend(f"event:owner-correction:{c}" for c in state.get("owner_corrections", []))
    return [key for key in keys if key not in announced]


def pending(state: dict[str, Any], now: float | None) -> list[str]:
    """Checkpoints owed and not rendered; with `now`, those not yet announced too.

    Announced but not rendered stays due: a compaction can lose the event, never the duty.
    """
    checkpoints = state.get("checkpoints", {})
    rendered = rendered_keys(checkpoints)
    keys = [k for k in checkpoints.get("announced", []) if k not in rendered]
    if now is not None:
        keys += [k for k in due(state, now) if k not in keys and k not in rendered]
    return [k for k in keys if not guards.superseded(state, k)]


def unread_handbacks(state: dict[str, Any]) -> list[str]:
    """Ended jobs nobody has read: a review until its verdict is recorded, others until checked."""
    return [
        job_id
        for job_id, job in sorted(state.get("jobs", {}).items())
        if job.get("state") == "exited"
        and not job.get("handback_checked")
        and not job.get("verdict")
        and job.get("reason") != "stopped"
    ]


def scope_alarm(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Alarm once per scope point when filing into scope outpaces closing over the window."""
    history = state.get("scope", {}).get("history", [])
    announced = state.setdefault("checkpoints", {}).setdefault("scope_alarms", [])
    if len(history) < 2:
        return []
    first = history[max(0, len(history) - 1 - SCOPE_WINDOW)]
    last = history[-1]
    filed = int(last.get("filed_in", 0)) - int(first.get("filed_in", 0))
    closed = int(last.get("closed", 0)) - int(first.get("closed", 0))
    point = len(history) - 1
    if filed > closed and point not in announced:
        announced.append(point)
        return [{"filed_in": filed, "closed": closed, "points": point - history.index(first)}]
    return []


def stop_checklist(state: dict[str, Any], now: float) -> list[tuple[str, bool, str]]:
    """Each stop rule, whether it fires, and the evidence."""
    rows: list[tuple[str, bool, str]] = []
    reds = [
        f"{name} {head[:10]}"
        for name, group in state.get("groups", {}).items()
        for head, count in group.get("ci_red", {}).items()
        if int(count) >= 2
    ]
    rows.append(("CI red twice on one head", bool(reds), ", ".join(reds) or "none"))
    second = [
        name
        for name, group in state.get("groups", {}).items()
        if int(group.get("fix_rounds", 0)) >= 2 and not group.get("regression_named")
    ]
    rows.append(
        (
            "second fix round with no named user-visible regression",
            bool(second),
            ", ".join(second) or "none",
        )
    )
    lens = [n for n, g in state.get("groups", {}).items() if int(g.get("lens_rounds", 0)) > 1]
    rows.append(("more than one lens round on a PR", bool(lens), ", ".join(lens) or "none"))
    estimate = guards.held_estimate(state)
    work_h = bdlib.work_seconds(state, now) / 3600
    over = bool(estimate) and work_h > estimate * 1.5
    rows.append(("work past the estimate by half", over, f"{work_h:.1f} h of {estimate:g} h"))
    groups = state.get("groups", {})
    nogo = [
        j
        for j, job in state.get("jobs", {}).items()
        if job.get("kind") == "arbiter"
        and job.get("verdict") == "NO-GO"
        and groups.get(job.get("group") or "", {}).get("tier") in ("full", "full-adversarial")
    ]
    rows.append(("full-adversarial arbiter said NO-GO", bool(nogo), ", ".join(nogo) or "none"))
    history = state.get("scope", {}).get("history", [])
    if len(history) >= 2:
        first, last = history[max(0, len(history) - 1 - SCOPE_WINDOW)], history[-1]
        filed = int(last.get("filed_in", 0)) - int(first.get("filed_in", 0))
        closed = int(last.get("closed", 0)) - int(first.get("closed", 0))
        rows.append(
            ("scope filed faster than closed", filed > closed, f"+{filed} filed, {closed} closed")
        )
    return rows


def watcher_silence(run_dir: Path, now: float) -> float | None:
    """Seconds since any watcher last polled (its cursor's mtime), or None if none ever ran."""
    beats = [path.stat().st_mtime for path in run_dir.glob("watch-*.cursor")]
    return now - max(beats) if beats else None


def status_text(state: dict[str, Any], run_dir: Path, now: float) -> str:
    lines = []
    jobs = state.get("jobs", {})
    live = [j for j, job in jobs.items() if job.get("state") in bdlib.LIVE_JOB_STATES]
    silence = watcher_silence(run_dir, now)
    if live and (silence is None or silence > WATCHER_STALE_S):
        since = (
            "no watcher has run" if silence is None else f"no watcher for {silence / 60:.0f} min"
        )
        lines.append(
            f"WATCHER NOT ARMED: {since} while jobs are live; re-arm it now: "
            f"python3 $S/run_state.py watch {run_dir} --name {bdlib.WATCH_NAME}"
        )
    lines.append("Stop checklist:")
    for name, fires, evidence in stop_checklist(state, now):
        lines.append(f"  [{'STOP' if fires else ' ok '}] {name}: {evidence}")
    used = sum(float(jobs[j].get("weight", 0)) for j in live)
    lines.append(f"Heavy slots in use: {used:g} ({', '.join(live) or 'none'})")
    samples = bdlib.read_jsonl(run_dir / bdlib.SAMPLES)
    if samples:
        last = samples[-1]
        lines.append(
            f"Machine: free {last.get('free_pct')}%, swap {last.get('swap_used_mb')} MB, "
            f"load {last.get('load1')} on {last.get('cores')} cores"
        )
    waiting = unread_handbacks(state)
    lines.append(f"Waiting on the coordinator (unread hand-backs): {', '.join(waiting) or 'none'}")
    ready = [
        n
        for n, g in state.get("groups", {}).items()
        if g.get("stage") in ("APPROVED", "UNDERSTAND")
    ]
    lines.append(f"Groups that can start: {', '.join(ready) or 'none'}")
    in_review = [
        n for n, g in state.get("groups", {}).items() if g.get("stage") in ("REVIEW", "FIX")
    ]
    lines.append(
        f"Frozen for review (no rebase, restack or stack on top): {', '.join(in_review) or 'none'}"
    )
    lines.append(f"Checkpoints due: {', '.join(pending(state, now)) or 'none'}")
    lines.append(
        f"Checkpoints rendered, no answer: {', '.join(guards.unanswered(state)) or 'none'}"
    )
    dropped = guards.dropped_reviewers(state)
    lines.append(f"Reviewers dropped: {', '.join(sorted(dropped)) or 'none'}")
    wait = state.get("owner_wait_open")
    if wait:
        lines.append(f"Waiting on the owner: {wait.get('reason')}")
    tally: dict[str, int] = {}
    for event in bdlib.read_jsonl(run_dir / bdlib.EVENTS):
        etype = str(event.get("type"))
        if etype in (
            "stage",
            "reroute",
            "ci_red",
            "ejected",
            "refused",
            "hang",
            "overrun",
            "remote_changed",
        ):
            key = f"{etype}:{event.get('stage')}" if etype == "stage" else etype
            tally[key] = tally.get(key, 0) + 1
    lines.append(
        "Round-trip tally: " + (", ".join(f"{k} {v}" for k, v in sorted(tally.items())) or "none")
    )
    return "\n".join(lines)


def announced_key(kind: str, key: str | None) -> str:
    """The announced form of `key`: every event key carries the `event:` prefix in `due`.

    2026-12-05: `--key owner-correction:c1` was stored as given, never matched
    `event:owner-correction:c1`, and the checkpoint stayed due until it was rendered again.
    """
    if not key:
        return kind
    if kind == "event" and not key.startswith("event:"):
        return f"event:{key}"
    return key


def rendered_keys(checkpoints: dict[str, Any]) -> set[str]:
    # Through announced_key, so a record written before the prefix was added still clears its key.
    return {
        announced_key(str(r.get("kind")), r.get("key")) for r in checkpoints.get("rendered", [])
    }


def render(run_dir: Path, kind: str, reason: str, key: str | None = None) -> Path:
    """Write the checkpoint prompt; `key` is the announced key it answers (default the kind)."""
    if kind not in CHECKPOINT_KINDS:
        raise BurndownError(f"kind must be one of {CHECKPOINT_KINDS}")
    if kind == "landings" and not key:
        key = guards.landing_review(bdlib.read_state(run_dir))
        if key is None:
            raise BurndownError("no landing review is owed yet")
    key = announced_key(kind, key)
    template = run_dir / "templates" / "checkpoint.md"
    if not template.is_file():
        template = bdlib.SKILL_DIR / "templates" / "checkpoint.md"
    body = template.read_text(encoding="utf-8")
    with bdlib.update_state(run_dir) as state:
        done = state.setdefault("checkpoints", {}).setdefault("rendered", [])
        index = len(done) + 1
        path = run_dir / "checkpoints" / f"{index:02d}-{kind}.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(
            body.replace("{{KIND}}", kind)
            .replace("{{RUN_DIR}}", str(run_dir))
            .replace("{{REASON}}", reason or kind),
            encoding="utf-8",
        )
        done.append(
            {
                "kind": kind,
                "key": key,
                "path": str(path),
                "t": round(time.time(), 3),
                "reason": reason,
            }
        )
        bdlib.append_event_unlocked(run_dir, "checkpoint_rendered", kind=kind, path=str(path))
    return path


def propose(run_dir: Path, target: str, summary: str, delta: int) -> dict[str, Any]:
    skill_file = bdlib.SKILL_DIR / target
    if not skill_file.is_file():
        raise BurndownError(f"no skill file {target}")
    limit = budget_for(target)
    size = skill_file.stat().st_size
    record = {
        "t": round(time.time(), 3),
        "file": target,
        "summary": summary,
        "delta": delta,
        "size_after": size + delta,
        "budget": limit,
        "within_budget": limit is None or size + delta <= limit,
    }
    bdlib.append_jsonl(run_dir / "skill-changes.jsonl", record)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("status")
    p.add_argument("run_dir")
    p = sub.add_parser("render")
    p.add_argument("run_dir")
    p.add_argument("kind", choices=CHECKPOINT_KINDS)
    p.add_argument("--reason", default="")
    p.add_argument("--key", help="the announced key this answers, such as event:ci-red-twice:g2:…")
    p = sub.add_parser("propose")
    p.add_argument("run_dir")
    p.add_argument("--file", required=True, help="skill file relative to the skill directory")
    p.add_argument("--summary", required=True)
    p.add_argument("--delta", type=int, required=True, help="bytes added (negative to remove)")
    p = sub.add_parser("proposals")
    p.add_argument("run_dir")
    args = parser.parse_args(argv)
    try:
        run_dir = bdlib.run_path(args.run_dir)
        if args.command == "status":
            print(status_text(bdlib.read_state(run_dir), run_dir, time.time()))
        elif args.command == "render":
            print(render(run_dir, args.kind, args.reason, args.key))
        elif args.command == "propose":
            record = propose(run_dir, args.file, args.summary, args.delta)
            print(json.dumps(record, sort_keys=True))
            return 0 if record["within_budget"] else 1
        elif args.command == "proposals":
            rows = bdlib.read_jsonl(run_dir / "skill-changes.jsonl")
            for row in rows:
                flag = "ok" if row.get("within_budget") else "OVER BUDGET"
                print(f"[{flag}] {row['file']} {row['delta']:+d} B: {row['summary']}")
            if not rows:
                print("no proposed skill changes")
    except BurndownError as error:
        print(f"checkpoint: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
