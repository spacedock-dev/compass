"""Oh My Pi sessions and the task transcripts stored beside their parents."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from compass_runtime import harness_prompts, sessions, store_coverage, transcripts, turns
from compass_runtime.collectors import pi
from compass_runtime.redaction import rows

if TYPE_CHECKING:
    from collections.abc import Iterator

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.sessions import Session
    from compass_runtime.state import RuntimeState


type Copy = tuple[float, str, dict[str, Any]]


def _files(config: RuntimeConfig, state: RuntimeState, directory: str) -> Iterator[Copy]:
    for path in store_coverage.glob_under(directory, "*.jsonl", tighten_permissions=False):
        mtime = store_coverage.mtime(path)
        if mtime is None:
            continue
        try:
            meta = transcripts.omp_meta(config, state, path)
        except OSError:
            store_coverage.mark_unread()
            continue
        if meta:
            yield mtime, path, meta


def _roots(config: RuntimeConfig, state: RuntimeState) -> Iterator[Copy]:
    for root in config.store_roots.get("omp.sessions", ()):
        for bucket in store_coverage.glob_under(root, "*", tighten_permissions=False):
            if store_coverage.is_store_dir(bucket) and not os.path.islink(bucket):
                yield from _files(config, state, bucket)


def discover(config: RuntimeConfig, state: RuntimeState) -> bool:
    first = next(_roots(config, state), None)
    if first is None:
        return False
    store_coverage.remember_discovered(first[1])
    return True


def session_copies(config: RuntimeConfig, state: RuntimeState) -> dict[str, Copy]:
    found: dict[str, Copy] = {}
    for copy in _roots(config, state):
        sid = copy[2]["session_id"]
        if sid not in found or copy[0] > found[sid][0]:
            found[sid] = copy
    return found


def _children(
    config: RuntimeConfig, state: RuntimeState, root: Copy
) -> Iterator[tuple[Copy, str | None, int]]:
    # A normal fork also names a parent. Walk only sibling directories belonging
    # to real transcripts, never a path supplied by parentSession itself.
    pending: list[tuple[Copy, str | None, int]] = [(root, None, 1)]
    seen = {root[2]["session_id"]}
    while pending:
        (_, path, parent), parent_name, depth = pending.pop()
        directory = path.removesuffix(".jsonl")
        if not store_coverage.is_store_dir(directory) or os.path.islink(directory):
            continue
        for child in _files(config, state, directory):
            _, child_path, meta = child
            if meta["fork_trigger"] not in (None, "task") or meta["session_id"] in seen:
                continue
            if meta["parent_session"] not in (path, parent["session_id"]):
                continue
            seen.add(meta["session_id"])
            yield child, parent_name, depth
            pending.append((child, _name(child_path), depth + 1))


def _name(path: str) -> str:
    return rows.redact_clip(os.path.basename(path).removesuffix(".jsonl"), 70)


def _scan(
    config: RuntimeConfig, state: RuntimeState, copy: Copy, now: float
) -> tuple[dict[str, Any], float]:
    mtime, path, meta = copy
    try:
        info = pi.scan_pi_session(config, state, path, omp_stamp=meta["stamp"]) or {}
    except (OSError, ValueError, RecursionError):
        store_coverage.mark_unread()
        info = {}
    # An automatic title or background model call can touch a parked session.
    activity = sessions.newest_plausible(config, now, (info.get("last_event_ts", 0),))
    return info, activity or sessions.newest_plausible(config, now, (meta["started_at"] or mtime,))


def collect(
    config: RuntimeConfig, state: RuntimeState, now: float, window_hours: float, show_all: bool
) -> list[Session]:
    out: list[Session] = []
    window = window_hours * 3600
    for sid, root in session_copies(config, state).items():
        mtime, _, meta = root
        children = list(_children(config, state, root))
        # A still-running worker can outlive the parent's last write. Check the
        # whole family's dates before paying for a cold branch reconstruction.
        newest = sessions.newest_plausible(config, now, (mtime, *(c[0] for c, _, _ in children)))
        if not show_all and not sessions.is_fresh(config, now, newest, window):
            store_coverage.note_age_omission("omp", sid, now, newest)
            continue
        info, activity = _scan(config, state, root, now)
        status, detail = (
            pi.activity_state(config, info, now, activity)
            if info.get("activity")
            else ("idle", "awaiting your message")
        )
        roster: list[dict[str, Any]] = []
        for child, parent_name, depth in children:
            child_info, stamp = _scan(config, state, child, now)
            activity = max(activity, stamp)
            live = (
                bool(child_info.get("activity"))
                and pi.activity_state(config, child_info, now, stamp)[0] == "working"
            )
            roster.append(
                {
                    "name": _name(child[1]),
                    "model": child_info.get("model"),
                    "started_at": child[2]["started_at"],
                    "active": live,
                    "parent": parent_name,
                    "parent_name": parent_name,
                    "depth": depth,
                }
            )
        active = sessions.is_fresh(config, now, activity, window)
        if not store_coverage.keep_row("omp", sid, now, activity, active=active, show_all=show_all):
            continue
        turn = turns.turn_progress(info.get("turn"), status, now, config)
        running = [agent for agent in roster if agent["active"]]
        if running:
            status, detail = "working", sessions.working_detail(info, running)
        cwd = meta["cwd"] or ""
        row = sessions.base_session("omp", sid, sessions.project_from_cwd(config, cwd) or "omp")
        sessions.apply_project_identity(config, row, cwd)
        row["subagents"], row["subagents_omitted"] = sessions.cap_subagents_roster(roster)
        row.update(
            title=meta["title"] or info.get("title"),
            last_prompt=rows.redact_clip(
                info.get("last_prompt") or "", harness_prompts.LAST_PROMPT_CAP_CHARS
            ),
            provider=info.get("provider"),
            model=info.get("model"),
            state=status,
            state_detail=detail,
            active=active,
            started_at=meta["started_at"],
            last_activity=activity,
            # A new reader instruction supersedes a lost resolution. A parallel
            # tool result or a helper write can arrive while a prompt is open.
            own_activity=sessions.newest_plausible(config, now, (info.get("last_prompt_ts", 0),)),
            rate_per_min=sessions.rate_from(info or None, now, config),
            turn=turn,
        )
        out.append(row)
    return out
