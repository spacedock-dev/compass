"""Workflow gate events, and the exact work item or dispatch each one belongs to."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from . import records, semantic_facts, spacedock, transcript_lookup
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .config import RuntimeConfig
    from .state import RuntimeState


def _in_context(session: Mapping[str, Any]) -> bool:
    """Whether a row is inside the window the project context reads.

    `active` is the collector's window reading, but a hook's idle overlay
    overwrites it with False to mean "no turn running" (`events.reduce_overlays`),
    and the page's pulse and notify logic depend on that. A row the hooks stopped
    is still in the window: it is exactly the row a reader opens to see what the
    turn did, and reading it as out of the window dropped every check and file
    about three seconds after the stop (DRC-4705).
    """
    return session.get("active") is True or (
        session.get("acquisition") == "event" and session.get("state") == "idle"
    )


def _gate_event(
    config: RuntimeConfig,
    current: dict[str, str],
    slug: str,
    entity_id: str,
    entity_title: str,
    workflow: str,
    workflow_binding: str,
    _harness: str,
    _sid: str,
) -> dict[str, Any] | None:
    said, cap = current.get("reason", ""), config.observer_block_cap_chars
    current = {key: redaction_rows.safe_text(value, cap) for key, value in current.items()}
    at = records.parse_ts(current.get("at", ""))
    decision = current.get("decision", "")
    if at is None or not decision:
        return None
    stage = current.get("stage", "unknown stage")
    application_state = current.get("application_state", "")
    phase = "gate decision" + (f" · application {application_state}" if application_state else "")
    reason = redaction_rows._base_text(said, cap)  # noqa: SLF001
    reason = redaction_rows.HEADERS.cover(redaction_rows._base_text(reason, cap), said)  # noqa: SLF001
    detail = workflow
    if reason:
        detail += f" · {reason}"
    workflow_entity = redaction_rows.safe_text(entity_id, 128)[:10] if entity_id else slug
    return {
        "at": at,
        "kind": "gate",
        "phase": phase,
        "title": f"{slug} · {stage} · {decision}",
        "detail": detail,
        "source": "Spacedock entity gate frontmatter",
        "scope": "project",
        "workflow": workflow,
        "workflow_binding": workflow_binding,
        "entity": workflow_entity,
        "entity_slug": slug,
        "entity_title": redaction_rows.safe_text(entity_title, config.observer_block_cap_chars),
        "stage": stage,
        "decision": decision,
        "by": current.get("by", ""),
        "application_state": application_state,
        "target_stage": current.get("target_stage", ""),
    }


def _gate_field(body: str, block: str, current: dict[str, str], gate_stage: str) -> str:
    if body.startswith("stage:") and block == "gate":
        gate_stage = body[len("stage:") :].strip().strip("\"'")
        current["stage"] = gate_stage
    elif block == "resolution":
        for key in ("at", "decision", "by", "reason"):
            if body.startswith(key + ":"):
                current[key] = body[len(key) + 1 :].strip().strip("\"'")
                break
    elif block == "application" and body.startswith("state:"):
        current["application_state"] = body[len("state:") :].strip().strip("\"'")
    elif block == "application" and body.startswith("target-stage:"):
        current["target_stage"] = body[len("target-stage:") :].strip().strip("\"'")
    return gate_stage


def gate_events(
    config: RuntimeConfig,
    lines: list[str],
    slug: str,
    workflow: str,
    harness: str,
    sid: str,
    *,
    workflow_binding: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """All timestamped gate decisions and the untimestamped briefing count."""
    events: list[dict[str, Any]] = []
    current: dict[str, str] = {}
    block = ""
    gate_stage = ""
    briefings = 0
    entity_id = next(
        (raw[len("id:") :].strip().strip("\"'") for raw in lines if raw.startswith("id:")),
        "",
    )
    entity_title = next(
        (raw[len("title:") :].strip().strip("\"'") for raw in lines if raw.startswith("title:")),
        "",
    )

    def flush() -> None:
        event = _gate_event(
            config,
            current,
            slug,
            entity_id,
            entity_title,
            workflow,
            workflow_binding or workflow,
            harness,
            sid,
        )
        if event is not None:
            events.append(event)

    for raw in lines:
        body = raw.strip()
        if body.startswith("- id: gate:"):
            flush()
            current = {}
            gate_stage = ""
            block = "gate"
        elif body.startswith("- id: gate-attempt:"):
            flush()
            current = {"stage": gate_stage} if gate_stage else {}
            block = "attempt"
        elif body == "briefing:":
            briefings += 1
            block = "briefing"
        elif body == "resolution:":
            block = "resolution"
        elif body == "application:":
            block = "application"
        else:
            gate_stage = _gate_field(body, block, current, gate_stage)
    flush()
    return events, briefings


def _gate_context(
    config: RuntimeConfig,
    state: RuntimeState,
    transcript_path: str,
    harness: str,
    sid: str,
) -> tuple[list[dict[str, Any]], int]:
    events: list[dict[str, Any]] = []
    briefings = 0
    boot = spacedock.transcript_boot(config, state, transcript_path)
    for workflow_dir in spacedock.workflow_dirs(config, boot):
        workflow = spacedock.read_workflow(config, state, workflow_dir)
        entity_dir = spacedock.boot_entity_dir(boot, workflow_dir)
        if workflow is None or not entity_dir:
            continue
        for slug, path, info in spacedock.entity_files(config, entity_dir):
            try:
                lines = spacedock.read_frontmatter(
                    config, path, config.spacedock_entity_bytes, info
                )
            except spacedock.SdMismatchError:
                continue
            found, prepared = gate_events(
                config,
                lines,
                slug,
                str(workflow["name"]),
                harness,
                sid,
                workflow_binding=str(workflow_dir),
            )
            events.extend(found)
            briefings += prepared
    return events, briefings


def _project_peer_gate_context(
    config: RuntimeConfig,
    state: RuntimeState,
    sessions: Sequence[Mapping[str, Any]],
    project: str,
    focus: tuple[str, str] | None,
) -> tuple[list[dict[str, Any]], int]:
    """Read only project state from peers; their transcript facts stay excluded."""
    if focus is None:
        return [], 0
    events: list[dict[str, Any]] = []
    briefings = 0
    for session in sessions:
        harness = str(session.get("harness") or "")
        sid = str(session.get("sid") or "")
        session_project = str(session.get("project_key") or session.get("project") or "")
        if not _in_context(session) or session_project != project or (harness, sid) == focus:
            continue
        transcript_path = transcript_lookup.resolve_transcript(config, state, harness, sid)
        if transcript_path is None:
            continue
        found, prepared = _gate_context(config, state, transcript_path, harness, sid)
        events.extend(found)
        briefings += prepared
    return events, briefings


def _prepared_dispatches(events: list[dict[str, Any]]) -> list[tuple[str, str, str, str, str]]:
    prepared: list[tuple[str, str, str, str, str]] = []
    for event in events:
        if event.get("kind") != "prepared_dispatch":
            continue
        artifact = str(event.get("dispatch_artifact") or "")
        prefix = str(event.get("dispatch_artifact_prefix") or "")
        workflow = str(event.get("workflow_binding") or "")
        entity = str(event.get("entity") or "")
        stage = str(event.get("stage") or "")
        if workflow and entity:
            artifacts = {artifact, *event.get("dispatch_artifacts", [])} - {""}
            prefixes = {prefix, *event.get("dispatch_artifact_prefixes", [])} - {""}
            prepared.extend((path, "", workflow, entity, stage) for path in artifacts)
            prepared.extend(("", path, workflow, entity, stage) for path in prefixes)
    return prepared


def _artifact_bindings(
    artifact: str, prepared: list[tuple[str, str, str, str, str]]
) -> set[tuple[str, str, str]]:
    bindings: set[tuple[str, str, str]] = set()
    for exact, prefix, workflow, entity, prepared_stage in prepared:
        if exact and artifact == exact:
            bindings.add((workflow, entity, prepared_stage))
            continue
        if not prefix or not artifact.startswith(prefix) or not artifact.endswith(".md"):
            continue
        stage = artifact[len(prefix) : -len(".md")].removesuffix("-advance")
        if stage and spacedock.SD_STAGE_RE.fullmatch(stage):
            bindings.add((workflow, entity, stage))
    return bindings


def _exact_gate_aliases(
    events: list[dict[str, Any]],
) -> tuple[dict[tuple[str, str], tuple[str, str]], dict[str, set[tuple[str, str]]]]:
    by_workflow: dict[tuple[str, str], tuple[str, str]] = {}
    by_entity: dict[str, set[tuple[str, str]]] = {}
    for event in events:
        if event.get("kind") != "gate":
            continue
        workflow = str(event.get("workflow_binding") or "")
        entity = str(event.get("entity") or "")
        if not workflow or not entity:
            continue
        canonical = (workflow, entity)
        for alias in {entity, str(event.get("entity_slug") or "")} - {""}:
            by_workflow[(workflow, alias)] = canonical
            by_entity.setdefault(alias, set()).add(canonical)
    return by_workflow, by_entity


def _bind_exact_gate_alias(
    event: dict[str, Any],
    by_workflow: dict[tuple[str, str], tuple[str, str]],
    by_entity: dict[str, set[tuple[str, str]]],
) -> None:
    if event.get("kind") == "gate":
        return
    workflow = str(event.get("workflow_binding") or "")
    entity = str(event.get("entity") or "")
    canonical = by_workflow.get((workflow, entity)) if workflow and entity else None
    if canonical is None and not workflow and entity:
        candidates = by_entity.get(entity, set())
        canonical = next(iter(candidates)) if len(candidates) == 1 else None
    if canonical is None:
        return
    event["workflow_binding"], event["entity"] = canonical
    event["source"] = str(event.get("source") or "") + " and exact gate entity alias"


def _bind_dispatch_artifacts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bind a consumed dispatch file only to its exact prepared artifact."""
    prepared = _prepared_dispatches(events)
    gate_aliases, gate_entities = _exact_gate_aliases(events)

    normalized: list[dict[str, Any]] = []
    for source_event in events:
        event = dict(source_event)
        artifact = str(event.get("dispatch_artifact") or "")
        identity = spacedock.dispatch_artifact_identity(artifact)
        if event.get("kind") in {"task_started", "task_result"} and identity is not None:
            entity, stage = identity
            event.update(
                {
                    "entity": entity,
                    "stage": stage,
                    "title": (
                        f"{entity} · {stage} result returned"
                        if event.get("kind") == "task_result"
                        else f"{entity} · {stage} dispatched"
                    ),
                    "source": str(event.get("source") or "")
                    + " and structured dispatch artifact path",
                }
            )
        bindings = _artifact_bindings(artifact, prepared)
        if event.get("kind") in {"task_started", "task_result"} and len(bindings) == 1:
            workflow, entity, stage = next(iter(bindings))
            event.update(
                {
                    "workflow_binding": workflow,
                    "entity": entity,
                    "stage": stage,
                    "title": (
                        f"{entity} · {stage} result returned"
                        if event.get("kind") == "task_result"
                        else f"{entity} · {stage} dispatched"
                    ),
                    "source": str(event.get("source") or "") + " and exact prepared-dispatch match",
                }
            )
        _bind_exact_gate_alias(event, gate_aliases, gate_entities)
        normalized.append(event)
    return normalized


def _focused_persisted_facts(
    history: Mapping[str, Any], focus: tuple[str, str]
) -> list[dict[str, Any]]:
    wanted = {"harness": focus[0], "sid": focus[1]}
    facts: list[dict[str, Any]] = []
    for row in history.get("events", []):
        if not isinstance(row, Mapping):
            continue
        fact = row.get("fact")
        if not isinstance(fact, dict):
            continue
        if fact.get("source_session") == wanted or fact.get("parent_session") == wanted:
            facts.append(fact)
    return facts


def _allow_exact_gate_evidence(
    allowed: set[str],
    evidence: Mapping[str, Any],
    gate_aliases: dict[tuple[str, str], tuple[str, str]],
    gate_entities: dict[str, set[tuple[str, str]]],
) -> None:
    work_item_id = str(evidence.get("work_item_id") or "")
    if work_item_id:
        allowed.add(work_item_id)
    workflow = str(evidence.get("workflow_binding") or "")
    entity = str(evidence.get("workflow_entity") or evidence.get("entity") or "")
    if not entity:
        return
    alias_event = {"kind": "task_started", "workflow_binding": workflow, "entity": entity}
    _bind_exact_gate_alias(alias_event, gate_aliases, gate_entities)
    canonical_work_item, _kind, _label, _binding = semantic_facts._semantic_work_identity(  # noqa: SLF001
        alias_event, "task_started"
    )
    if canonical_work_item:
        allowed.add(canonical_work_item)


def _focused_gate_events(
    evidence_events: list[dict[str, Any]],
    gate_events: list[dict[str, Any]],
    child_assignments: list[dict[str, Any]],
    persisted_history: Mapping[str, Any],
    focus: tuple[str, str],
) -> tuple[list[dict[str, Any]], set[str]]:
    normalized = _bind_dispatch_artifacts([*evidence_events, *gate_events])
    gate_aliases, gate_entities = _exact_gate_aliases(normalized)
    allowed = {
        work_item_id
        for event in normalized
        if event.get("kind") != "gate"
        for work_item_id, _kind, _label, _binding in [
            semantic_facts._semantic_work_identity(event, str(event.get("kind") or ""))  # noqa: SLF001
        ]
        if work_item_id
    }
    for evidence in child_assignments:
        _allow_exact_gate_evidence(allowed, evidence, gate_aliases, gate_entities)
    for evidence in _focused_persisted_facts(persisted_history, focus):
        _allow_exact_gate_evidence(allowed, evidence, gate_aliases, gate_entities)
    kept: list[dict[str, Any]] = []
    for event in normalized:
        if event.get("kind") != "gate":
            continue
        work_item_id, _kind, _label, _binding = semantic_facts._semantic_work_identity(  # noqa: SLF001
            event, "gate"
        )
        if work_item_id in allowed:
            kept.append(event)
    return kept, allowed


def _scope_gate_events(
    events: list[dict[str, Any]],
    history_events: list[dict[str, Any]],
    gate_events: list[dict[str, Any]],
    focus: tuple[str, str] | None,
    child_assignments: list[dict[str, Any]],
    persisted_history: Mapping[str, Any],
) -> set[str]:
    allowed: set[str] = set()
    if focus is not None:
        gate_events, allowed = _focused_gate_events(
            [*events, *history_events],
            gate_events,
            child_assignments,
            persisted_history,
            focus,
        )
    events.extend(gate_events)
    history_events.extend(gate_events)
    return allowed
