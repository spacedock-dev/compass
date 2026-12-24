"""A project's events in time order, from history, dispatches and session evidence."""

from __future__ import annotations

import functools
import json
import os
import shlex
from typing import TYPE_CHECKING, Any

from . import (
    claude_checks,
    codex_checks,
    frozen_facts,
    message_events,
    record_text,
    records,
    semantic_history,
    spacedock,
    tool_entries,
    transcript_words,
    work_evidence,
)
from . import io as runtime_io
from . import state as runtime_state
from .work_evidence import _CODEX_ENSIGN_TASK_RE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from . import git_status
    from .config import RuntimeConfig
    from .state import RuntimeState


SEMANTIC_HISTORY_HORIZON_SEC = 24 * 60 * 60


def _session_work_evidence(  # noqa: PLR0913 - each is one keyword its caller names
    config: RuntimeConfig,
    transcript_path: str,
    session: Mapping[str, Any],
    events: list[dict[str, Any]],
    tool_report_scans: list[dict[str, Any]],
    index_provider: Callable[[], Any] | None = None,
    remotes: git_status.StampCache | None = None,
    listed_cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
    *,
    child_paths: Sequence[str] | None = None,
    codex_cache: runtime_state.ExpiringCache | None = None,
) -> dict[str, int]:
    """Pi's demonstrated results and Claude Code's and Codex's checks, appended for `collect`.
    `child_paths` are a Codex session's child rollouts (`transcript_lookup.codex_child_rollouts`).

    Not for the history source: `_semantic_history_source_events` calls
    `_work_evidence` alone, which is what keeps the checks out of the store.
    """
    harness, sid = str(session.get("harness") or ""), str(session.get("sid") or "")
    identity = {"harness": harness, "sid": sid}
    rows, support = work_evidence._work_evidence(config, transcript_path, harness, sid)  # noqa: SLF001
    events.extend(rows)
    readers: dict[str, Callable[..., tuple[list[dict[str, Any]], dict[str, Any]]]] = {
        "claude": claude_checks.claude_tool_reports,
        "codex": functools.partial(
            codex_checks.codex_tool_reports, child_paths=child_paths, cache=codex_cache
        ),
    }
    reader = readers.get(harness)
    if reader is not None:
        report_rows, scan = reader(
            config,
            transcript_path,
            sid,
            window_start=frozen_facts._assessment_window_start(session),  # noqa: SLF001
            index_provider=index_provider,
            goal_texts=frozen_facts.goal_texts_of(session),
            remotes=remotes,
            listed_cap=listed_cap,
        )
        events.extend(report_rows)
        tool_report_scans.append({**identity, **scan})
    return support


def _codex_dispatch_artifact(task_name: str) -> tuple[str, str, str, str] | None:
    match = _CODEX_ENSIGN_TASK_RE.fullmatch(task_name)
    if match is None:
        return None
    artifact = next(
        (
            candidate
            for candidate in spacedock.dispatch_candidates(task_name)
            if work_evidence._read_dispatch_artifact(candidate)  # noqa: SLF001
        ),
        "",
    )
    identity = spacedock.dispatch_artifact_identity(artifact)
    if identity is None or not os.path.isfile(artifact):
        return None
    entity, stage = identity
    assignment = work_evidence._dispatch_file_assignment(artifact)  # noqa: SLF001
    workflow = ""
    for raw in work_evidence._read_dispatch_artifact(artifact).splitlines()[:80]:  # noqa: SLF001
        if "--workflow-dir" not in raw:
            continue
        try:
            parts = shlex.split(raw.strip())
        except ValueError:
            continue
        if "--workflow-dir" in parts:
            index = parts.index("--workflow-dir") + 1
            if index < len(parts):
                workflow = parts[index]
                break
    if not assignment or not workflow:
        return None
    return artifact, workflow, entity, stage


def codex_dispatch_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    since: float,
    max_bytes: int = transcript_words.SEMANTIC_BACKFILL_MAX_BYTES,
) -> list[dict[str, Any]]:
    """Exact Codex spawn calls bound to readable Spacedock dispatch artifacts."""
    if harness != "codex":
        return []
    events: list[dict[str, Any]] = []
    bounded = list(runtime_io.reverse_lines(config, transcript_path, max_bytes=max_bytes))
    for raw_bytes in reversed(bounded):
        try:
            record = records.as_dict(json.loads(raw_bytes.decode("utf-8", "replace")))
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        at = record_text._record_timestamp(record)  # noqa: SLF001
        payload = records.as_dict(record.get("payload"))
        if (
            at is None
            or at < since
            or record.get("type") != "response_item"
            or payload.get("type") != "function_call"
            or payload.get("name") != "spawn_agent"
        ):
            continue
        arguments = payload.get("arguments")
        try:
            args = records.as_dict(json.loads(arguments)) if isinstance(arguments, str) else {}
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        task_name = args.get("task_name")
        metadata = _codex_dispatch_artifact(task_name) if isinstance(task_name, str) else None
        if metadata is None:
            continue
        artifact, workflow, entity, stage = metadata
        event = {
            "at": at,
            "kind": "prepared_dispatch",
            "phase": "Spacedock dispatch",
            "title": work_evidence._dispatch_file_assignment(artifact),  # noqa: SLF001
            "source": "Codex spawn_agent call and structured Spacedock dispatch artifact",
            "harness": harness,
            "sid": sid,
            "entity": entity,
            "workflow_binding": workflow,
            "stage": stage,
            "dispatch_artifact": artifact,
        }
        call_id = payload.get("call_id") or payload.get("id")
        if isinstance(call_id, str) and call_id:
            event["record_id"] = call_id
        metadata_passthrough = records.as_dict(
            payload.get("internal_chat_message_metadata_passthrough")
        )
        turn_id = metadata_passthrough.get("turn_id")
        if isinstance(turn_id, str) and turn_id:
            event["turn_id"] = turn_id
            event["branch_id"] = turn_id
        events.append(event)
    return events


def _semantic_history_source_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    since: float,
    max_bytes: int,
) -> list[dict[str, Any]]:
    events = message_events.instruction_events(
        config,
        transcript_path,
        harness,
        sid,
        max_bytes=max_bytes,
        since=since,
    )
    work_rows, _support = work_evidence._work_evidence(  # noqa: SLF001
        config,
        transcript_path,
        harness,
        sid,
        max_bytes=max_bytes,
        since=since,
    )
    events.extend(work_rows)
    events.extend(
        codex_dispatch_events(
            config,
            transcript_path,
            harness,
            sid,
            since=since,
            max_bytes=max_bytes,
        )
    )
    return events


def _incremental_history_events(
    config: RuntimeConfig,
    state: RuntimeState,
    project: str,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    now: float,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    signature = message_events._transcript_signature(transcript_path)  # noqa: SLF001
    if signature is None:
        return [], None
    source_identity = f"{harness}:{sid}"
    scan_bytes, prior_coverage = semantic_history.backfill_plan(
        config,
        state,
        project,
        source_identity,
        signature,
        full_max_bytes=transcript_words.SEMANTIC_BACKFILL_MAX_BYTES,
    )
    if not scan_bytes:
        return [], None
    source_events = _semantic_history_source_events(
        config,
        transcript_path,
        harness,
        sid,
        since=now - SEMANTIC_HISTORY_HORIZON_SEC,
        max_bytes=scan_bytes,
    )
    # An empty forgiving reader is not proof that a scan ran. Keep the prior
    # marker, if any, rather than minting empty coverage after a failed read.
    if not source_events or message_events._transcript_signature(transcript_path) != signature:  # noqa: SLF001
        return source_events, None
    return source_events, {**signature, "prior_coverage": prior_coverage}


def _dedupe_project_events(
    events: list[dict[str, Any]], *, limit: int | None = None
) -> list[dict[str, Any]]:
    deduped: dict[tuple[object, ...], dict[str, Any]] = {}
    for event in events:
        key = (
            event.get("kind"),
            event.get("at"),
            event.get("title"),
            event.get("workflow_binding") or event.get("workflow"),
            event.get("entity"),
            event.get("lineage"),
            event.get("work_item_binding"),
            event.get("record_id"),
        )
        deduped.setdefault(key, event)
    ordered = sorted(deduped.values(), key=lambda event: float(event["at"]), reverse=True)
    return ordered[:limit] if limit is not None else ordered


def _project_timeline(
    events: list[dict[str, Any]],
    focus: tuple[str, str] | None,
    anchored: frozenset[tuple[object, ...]] = frozenset(),
    cap: int = message_events.MAX_PROJECT_EVENTS,
) -> list[dict[str, Any]]:
    # The agent's messages are reserved last in each scope. A long session says far more than
    # its reader types or its checks record, and a cap filled newest first would let that
    # evict the checks and the reader's messages a reading rests on.
    said = [event for event in events if event.get("kind") == record_text._AGENT_SAY]  # noqa: SLF001
    rest = [event for event in events if event.get("kind") != record_text._AGENT_SAY]  # noqa: SLF001
    own_anchor: list[dict[str, Any]] = []
    if focus is None:
        groups: tuple[list[dict[str, Any]], ...] = (rest, said)
    else:
        own_checks: list[dict[str, Any]] = []
        own_other: list[dict[str, Any]] = []
        surrounding: list[dict[str, Any]] = []
        for event in rest:
            if (event.get("harness"), event.get("sid")) != focus:
                surrounding.append(event)
            elif event.get("subject") == "check":
                own_checks.append(event)
            else:
                own_other.append(event)
        own_said = [event for event in said if (event.get("harness"), event.get("sid")) == focus]
        their_said = [event for event in said if (event.get("harness"), event.get("sid")) != focus]
        # A press's turn-closing messages come after the reader's own and before the rest of the
        # agent's, oldest first: they are what the newest-first cap would drop for a long session.
        own_anchor = sorted(
            (event for event in own_said if record_text._message_key(event) in anchored),  # noqa: SLF001
            key=lambda event: float(event["at"]),
        )
        held = {id(event) for event in own_anchor}
        own_said = [event for event in own_said if id(event) not in held]
        # A later semantic focus filter cannot restore a check removed by the
        # project cap. Reserve its own evidence before the busy neighbours' rows.
        groups = (own_checks, own_other, own_anchor, own_said, surrounding, their_said)
    selected: list[dict[str, Any]] = []
    for group in groups:
        room = cap - len(selected)
        if group is own_anchor:
            group = group[:room]  # noqa: PLW2901 - the earliest turns are the ones short of evidence
        selected.extend(_dedupe_project_events(group, limit=room))
        if len(selected) == cap:
            break
    return sorted(selected, key=lambda event: float(event["at"]), reverse=True)


def _merge_support_counts(target: dict[str, int], incoming: Mapping[str, int]) -> None:
    for key in target:
        target[key] += incoming[key]


def _timeline_counts(timeline: list[dict[str, Any]]) -> tuple[int, int, int]:
    return (
        sum(1 for event in timeline if event["kind"] == "gate"),
        sum(1 for event in timeline if event["kind"] == "steer"),
        sum(
            1
            for event in timeline
            if event["kind"]
            in {
                "prepared_dispatch",
                "task_started",
                "task_result",
                "outcome",
                *tool_entries._TOOL_REPORT_KINDS,  # noqa: SLF001
            }
        ),
    )
