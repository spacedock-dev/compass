"""Factory Droid transcript collection."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from compass_runtime import harness_prompts, sessions, store_coverage, transcripts, turns
from compass_runtime.redaction import rows

if TYPE_CHECKING:
    from compass_runtime.config import RuntimeConfig
    from compass_runtime.sessions import Session
    from compass_runtime.state import RuntimeState

_TRANSCRIPT_GLOB = ("*", "*.jsonl")


def discover(config: RuntimeConfig, _state: RuntimeState) -> bool:
    """Whether any Droid project holds a transcript."""
    return store_coverage.any_glob_stores(config, "droid.projects", *_TRANSCRIPT_GLOB)


def collect(
    config: RuntimeConfig,
    state: RuntimeState,
    now: float,
    window_hours: float,
    show_all: bool,
) -> list[Session]:
    out: list[Session] = []
    for fp in store_coverage.glob_stores(config, "droid.projects", *_TRANSCRIPT_GLOB):
        mtime = store_coverage.mtime(fp)
        if mtime is None:
            continue
        active = sessions.is_fresh(config, now, mtime, window_hours * 3600)
        if not (active or show_all or store_coverage.needs_age_evidence(now, mtime)):
            continue
        try:
            meta = transcripts.droid_meta(config, state, fp)
            sid = str(meta.get("session_id") or os.path.basename(fp)[: -len(".jsonl")])
        except RecursionError:
            if active or show_all:
                raise
            store_coverage.mark_unread()
            continue
        if not (active or show_all):
            store_coverage.note_age_omission("droid", sid, now, mtime)
            continue
        info = transcripts.analyze_droid_transcript(config, fp) if active else None
        last_event_sources = (info["last_event_ts"] if info else 0, mtime)
        session_state, state_detail = "idle", "awaiting your message"
        if sessions.is_fresh(
            config,
            now,
            sessions.newest_plausible(config, now, last_event_sources),
            config.working_threshold_sec,
        ):
            session_state = "working"
            state_detail = sessions.working_detail(info, [])

        cwd = str(meta.get("cwd") or "")
        project = sessions.project_from_cwd(config, cwd) or sessions.bounded_project_label(
            config, os.path.basename(os.path.dirname(fp))
        )
        s = sessions.base_session("droid", sid, project)
        sessions.apply_project_identity(config, s, cwd)
        scan = turns.scan_turns(config, state, fp, "droid") if info else None
        s.update(
            {
                "title": rows.redact_clip(
                    (meta.get("title") or "").strip(), harness_prompts.PROMPT_TITLE_CAP_CHARS
                )
                or (info or {}).get("title"),
                "last_prompt": rows.redact_clip(
                    (info or {}).get("last_prompt") or "", harness_prompts.LAST_PROMPT_CAP_CHARS
                ),
                "state": session_state,
                "state_detail": state_detail,
                "active": active,
                "last_activity": mtime,
                "started_at": turns.started_at(scan),
                "session_output_tokens": (scan.get("session_output_tokens") if scan else None),
                "turn_output_tokens": scan.get("turn_output_tokens") if scan else None,
                "turn": turns.turn_progress(
                    scan,
                    session_state,
                    now,
                    config,
                ),
            }
        )
        out.append(s)
    return out
