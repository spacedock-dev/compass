"""The project's semantic graph: built from facts, merged with history, cut to a focus."""

from __future__ import annotations

import copy
import re
from typing import TYPE_CHECKING, Any

from . import (
    project_gates,
    record_text,
    records,
    semantic_facts,
    semantic_history,
    transcript_words,
)
from .redaction import rows as redaction_rows
from .semantic_facts import _SEMANTIC_FACT_TYPES

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .config import RuntimeConfig


SEMANTIC_CURRENT_HORIZON_SEC = 15 * 60
SEMANTIC_BURST_EPSILON_SEC = 2
MAX_PRIMARY_ACTIVITY_NODES = 5
MAX_PRIMARY_STEERING_NODES = 3


def _semantic_intent(fact: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    projection_id = record_text._semantic_id("intent", fact["fact_id"])  # noqa: SLF001
    projection = {
        "projection_id": projection_id,
        "at": fact["at"],
        "kind": "operator_intent",
        "summary": fact["summary"],
        "derived_from": fact["fact_id"],
        "confidence": "derived-deterministic",
    }
    relation = {
        "from": projection_id,
        "to": fact["fact_id"],
        "type": "derived_from",
        "confidence": "exact",
        "provenance": "bounded semantic-line extraction",
    }
    return projection, relation


def _append_semantic_intent(
    fact: dict[str, Any],
    intent_summaries: set[str],
    intent_projections: list[dict[str, Any]],
    relations: list[dict[str, Any]],
) -> None:
    projection, relation = _semantic_intent(fact)
    summary_key = str(projection["summary"]).casefold().strip()
    if summary_key in intent_summaries:
        return
    intent_summaries.add(summary_key)
    intent_projections.append(projection)
    relations.append(relation)


def _semantic_source_binding(
    source_event: dict[str, Any], work_item_kind: str, binding: str
) -> dict[str, str]:
    if binding:
        return {"source": "explicit task binding", "value": binding}
    if source_event.get("dispatch_artifact"):
        return {
            "source": "structured Spacedock dispatch artifact",
            "value": str(source_event["dispatch_artifact"]),
        }
    if work_item_kind != "workflow_item":
        label = "OMP" if source_event.get("harness") == "omp" else "Pi"
        return {
            "source": f"{label} subagent call",
            "value": str(source_event.get("lineage") or ""),
        }
    value = (
        str(source_event.get("workflow_binding") or "unbound-workflow")
        + ":"
        + str(source_event.get("entity") or "")
    )
    return {"source": "Spacedock entity slug", "value": value}


def _semantic_work_label(
    work_item: dict[str, Any],
    source_event: dict[str, Any],
    raw_kind: str,
    work_item_label: str,
    has_entity_title: bool,
) -> bool:
    if raw_kind == "gate" and source_event.get("entity_title"):
        work_item["label"] = work_item_label
        return True
    if (
        raw_kind in {"task_started", "task_result"}
        and source_event.get("dispatch_artifact")
        and not has_entity_title
    ):
        work_item["label"] = work_item_label
    return has_entity_title


def _semantic_work_item(
    work_items: dict[str, dict[str, Any]],
    titled_work_items: set[str],
    work_item_id: str,
    work_item_kind: str,
    work_item_label: str,
    source_event: dict[str, Any],
    raw_kind: str,
) -> dict[str, Any]:
    work_item = work_items.setdefault(
        work_item_id,
        {
            "work_item_id": work_item_id,
            "label": work_item_label,
            "kind": work_item_kind,
            "source_bindings": [],
            "contributor_refs": [],
        },
    )
    if _semantic_work_label(
        work_item,
        source_event,
        raw_kind,
        work_item_label,
        work_item_id in titled_work_items,
    ):
        titled_work_items.add(work_item_id)
    return work_item


def _semantic_work_relation(
    source_event: dict[str, Any], raw_kind: str, fact_id: str, work_item_id: str
) -> dict[str, Any] | None:
    relation_type = {
        "prepared_dispatch": "binds_to",
        "task_started": "binds_to",
        "task_result": "progresses",
        "gate": "decides",
    }.get(raw_kind)
    if relation_type is None:
        return None
    return {
        "from": fact_id,
        "to": work_item_id,
        "type": relation_type,
        "confidence": "structural" if raw_kind in {"prepared_dispatch", "gate"} else "exact",
        "provenance": source_event.get("source"),
    }


def _semantic_topology_relations(
    source_event: dict[str, Any], raw_kind: str, fact_id: str, work_item_id: str
) -> list[dict[str, Any]]:
    """Return graph topology only when the source records the endpoint relation."""
    harness = str(source_event.get("harness") or "")
    sid = str(source_event.get("sid") or "")
    if not harness or not sid:
        return []
    fo_id = f"fo:{harness}:{sid}"
    task_id = f"task:{work_item_id}"
    if raw_kind == "prepared_dispatch":
        relation_type, source_id, target_id = "dispatches_to", fo_id, task_id
    elif raw_kind == "task_result":
        relation_type, source_id, target_id = "returns_to", task_id, fo_id
    else:
        return []
    return [
        {
            "from": source_id,
            "to": target_id,
            "type": relation_type,
            "confidence": "structural" if raw_kind == "prepared_dispatch" else "exact",
            "provenance": source_event.get("source"),
            "evidence_ref": fact_id,
        }
    ]


# What an observer snapshot may claim about its own authorship. Read from the
# row's `goal_source` rather than assumed: the deterministic arm is the default
# and stamping every snapshot model-derived put a false claim in a durable store
# (DRC-4533). "unknown" is a sidecar written before the field existed, and it
# claims neither rather than defaulting to the one that is wrong more often.
_OBSERVER_ACTOR_CLAIMS = {
    "model": "model-derived observer snapshot",
    "deterministic": "deterministically derived observer snapshot",
}
_OBSERVER_ACTOR_CLAIM_UNKNOWN = "observer snapshot, derivation not recorded"


def _observer_actor_claim(goal_source: object) -> str:
    """What this snapshot may say about who derived it."""
    if isinstance(goal_source, str):
        return _OBSERVER_ACTOR_CLAIMS.get(goal_source, _OBSERVER_ACTOR_CLAIM_UNKNOWN)
    return _OBSERVER_ACTOR_CLAIM_UNKNOWN


def _semantic_observer_facts(observers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    for observer_row in observers:
        observed_at = observer_row.get("observed_at")
        goal = observer_row.get("goal")
        if not isinstance(observed_at, (int, float)) or not isinstance(goal, str):
            continue
        fact: dict[str, Any] = {
            "fact_id": record_text._semantic_id(  # noqa: SLF001
                "observer",
                observer_row.get("harness"),
                observer_row.get("sid"),
                observed_at,
                goal,
            ),
            "at": observed_at,
            "type": "observer_snapshot",
            "summary": goal,
            "scope": "session",
            "actor_claim": _observer_actor_claim(observer_row.get("goal_source")),
            "work_item_id": None,
            "evidence": {
                "source": observer_row.get("source"),
                "confidence": "derived",
                "snapshot_status": observer_row.get("snapshot_status"),
            },
        }
        harness = redaction_rows.safe_text(observer_row.get("harness"), 32)
        sid = redaction_rows.safe_text(observer_row.get("sid"), 128)
        if harness and sid:
            fact["source_session"] = {"harness": harness, "sid": sid}
        facts.append(fact)
    return facts


def _semantic_trail_heads(
    fact_by_work_item: dict[str, list[dict[str, Any]]], facts: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    heads: list[dict[str, Any]] = []
    for work_item_id, item_facts in fact_by_work_item.items():
        newest = max(item_facts, key=lambda fact: float(fact.get("at") or 0))
        state_facts = [
            fact
            for fact in item_facts
            if fact.get("type") in {"stage_transition", "prepared_dispatch"} and fact.get("stage")
        ]
        state_fact = (
            max(state_facts, key=lambda fact: float(fact.get("at") or 0)) if state_facts else None
        )
        dispatches = [
            fact
            for fact in item_facts
            if fact.get("type") == "prepared_dispatch"
            and fact.get("source_kind") == "prepared_dispatch"
        ]
        status = {
            "prepared_dispatch": "prepared",
            "work_birth": "requested",
            "work_result": "outcome",
            "result": "returned",
            "gate_decision": "decision",
        }.get(str(newest.get("type")), "latest")
        head = {
            "work_item_id": work_item_id,
            "status": status,
            "latest_meaningful_event": newest["fact_id"],
            "dispatch_count": len(dispatches),
        }
        if state_fact is not None:
            head["stage"] = state_fact["stage"]
            head["state_fact"] = state_fact["fact_id"]
            if state_fact.get("type") == "stage_transition" and float(
                state_fact.get("at") or 0
            ) >= float(newest.get("at") or 0):
                head["status"] = "current stage"
        heads.append(head)
    at_by_id = {fact["fact_id"]: float(fact.get("at") or 0) for fact in facts}
    return sorted(
        heads,
        key=lambda head: at_by_id.get(str(head["latest_meaningful_event"]), 0),
        reverse=True,
    )


def _semantic_assignments(
    fact_by_work_item: dict[str, list[dict[str, Any]]],
    work_items: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    assignments: list[dict[str, Any]] = []
    for work_item_id, item_facts in fact_by_work_item.items():
        births = [fact for fact in item_facts if fact.get("type") == "work_birth"]
        if not births:
            continue
        birth = max(births, key=lambda fact: float(fact.get("at") or 0))
        latest = max(item_facts, key=lambda fact: float(fact.get("at") or 0))
        completed = latest.get("type") == "work_result"
        work_item = work_items[work_item_id]
        assignments.append(
            {
                "projection_id": record_text._semantic_id(  # noqa: SLF001
                    "assignment", work_item_id, birth["fact_id"]
                ),
                "work_item_id": work_item_id,
                "assignment_fact": birth["fact_id"],
                "state_fact": latest["fact_id"],
                "at": latest.get("at"),
                "state": "completed" if completed else "awaiting_result",
                "worker_kind": birth.get("worker_kind") or "subagent",
                "assignment": birth.get("assignment") or work_item.get("label"),
                "contributor_refs": list(work_item.get("contributor_refs") or []),
            }
        )
    return sorted(assignments, key=lambda row: float(row.get("at") or 0), reverse=True)


def _activity_nodes(representatives: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clusters: list[list[dict[str, Any]]] = []
    for representative in sorted(representatives, key=lambda row: float(row.get("at") or 0)):
        if not clusters:
            clusters.append([representative])
            continue
        cluster = clusters[-1]
        first = cluster[0]
        same_batch = bool(representative.get("batch_id")) and representative.get(
            "batch_id"
        ) == first.get("batch_id")
        near = (
            float(representative.get("at") or 0) - float(first.get("at") or 0)
            <= SEMANTIC_BURST_EPSILON_SEC
        )
        if not (same_batch or near):
            cluster = []
            clusters.append(cluster)
        cluster.append(representative)

    nodes: list[dict[str, Any]] = []
    for cluster in clusters:
        cluster.sort(key=lambda row: float(row.get("at") or 0), reverse=True)
        work_item_ids = [
            work_item_id for member in cluster for work_item_id in member["work_item_ids"]
        ]
        if len(cluster) == 1:
            node = dict(cluster[0])
            node["kind"] = "work"
        else:
            node = {
                "kind": "burst",
                "at": cluster[0].get("at"),
                "count": len(cluster),
                "work_item_ids": work_item_ids,
                "latest_event": cluster[0].get("latest_event"),
                "retry_count": sum(int(member.get("retry_count") or 0) for member in cluster),
            }
        nodes.append(node)
    return sorted(nodes, key=lambda row: float(row.get("at") or 0), reverse=True)[
        :MAX_PRIMARY_ACTIVITY_NODES
    ]


def _semantic_activity_projection(
    work_items: dict[str, dict[str, Any]],
    trail_heads: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Bound the primary graph without turning old requests into current state."""
    if not facts:
        return {"nodes": [], "historical_unresolved": 0}
    fact_by_id = {str(fact["fact_id"]): fact for fact in facts}
    reference_at = (
        float(now)
        if isinstance(now, (int, float))
        else max((float(fact.get("at") or 0) for fact in facts), default=0)
    )
    current_after = reference_at - SEMANTIC_CURRENT_HORIZON_SEC

    def label_key(work_item_id: str) -> str:
        label = str(work_items.get(work_item_id, {}).get("label") or "")
        return re.sub(r"[^a-z0-9]+", " ", label.casefold()).strip()

    current: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for head in trail_heads:
        latest = fact_by_id.get(str(head.get("latest_meaningful_event")))
        if latest is None or float(latest.get("at") or 0) < current_after:
            continue
        if head.get("status") not in {"prepared", "requested", "outcome", "decision"}:
            continue
        current.append((head, latest))

    # An exact repeated assignment is one work lane with retry history, not a
    # new primary node each time the orchestrator redispatches it.
    grouped: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for head, latest in current:
        key = label_key(str(head["work_item_id"])) or str(head["work_item_id"])
        grouped.setdefault(key, []).append((head, latest))
    representatives: list[dict[str, Any]] = []
    for members in grouped.values():
        members.sort(key=lambda pair: float(pair[1].get("at") or 0), reverse=True)
        head, latest = members[0]
        representatives.append(
            {
                "at": latest.get("at"),
                "batch_id": latest.get("batch_id"),
                "status": head.get("status"),
                "work_item_ids": [str(pair[0]["work_item_id"]) for pair in members],
                "latest_event": latest["fact_id"],
                "retry_count": len(members) - 1,
            }
        )
    nodes = _activity_nodes(representatives)

    represented_keys = {
        label_key(work_item_id) for node in nodes for work_item_id in node.get("work_item_ids", [])
    }
    historical_keys = {
        label_key(str(head["work_item_id"]))
        for head in trail_heads
        if head.get("status") == "requested"
        and label_key(str(head["work_item_id"])) not in represented_keys
    }
    represented_ids = {
        work_item_id for node in nodes for work_item_id in node.get("work_item_ids", [])
    }
    historical_dispatches = sum(
        head.get("status") == "requested" and str(head["work_item_id"]) not in represented_ids
        for head in trail_heads
    )
    return {
        "nodes": nodes,
        "historical_unresolved": len(historical_keys),
        "historical_dispatches": historical_dispatches,
        "current_after": current_after,
    }


def _recent_steering_nodes(
    intents: list[dict[str, Any]], paired_intent_ids: set[str] | None = None
) -> list[dict[str, Any]]:
    low_signal = re.compile(
        r"^(?:how far are we\b|is this a raw subagent\b|oh\b.*\b(?:i see|got it)\b|"
        r"ok(?:ay)?\b|thanks?\b)",
        flags=re.IGNORECASE,
    )
    directive = re.compile(
        r"^(?:also\b|before\b|do not\b|don't\b|let's\b|no,?\s+that\b|redispatch\b|"
        r"use\b|we\b.*\b(?:orient|resume|continue)\b)|"
        r"\b(?:must|should|do|keep|make|redispatch|remove|replace|revise|show|update)\b",
        flags=re.IGNORECASE,
    )
    paired = paired_intent_ids or set()
    candidates = [
        intent
        for intent in intents
        if (
            str(intent.get("projection_id") or "") in paired
            or (
                not str(intent.get("summary") or "").strip().endswith("?")
                and not low_signal.match(str(intent.get("summary") or "").strip())
                and directive.search(str(intent.get("summary") or "").strip())
            )
        )
    ]
    selected: list[dict[str, Any]] = []
    selected_tokens: list[tuple[float, list[str]]] = []
    for candidate in sorted(candidates, key=lambda row: float(row.get("at") or 0), reverse=True):
        summary = str(candidate.get("summary") or "").casefold().strip()
        at = float(candidate.get("at") or 0)
        tokens = [
            token
            for token in re.findall(r"[a-z0-9]+", summary)
            if token
            not in {
                "a",
                "again",
                "an",
                "can",
                "could",
                "let",
                "please",
                "the",
                "this",
                "us",
                "would",
                "you",
            }
        ]
        duplicate = any(
            prior_at - at <= SEMANTIC_CURRENT_HORIZON_SEC
            and tokens
            and prior_tokens
            and tokens[0] == prior_tokens[0]
            and (
                len(set(tokens) & set(prior_tokens)) / min(len(set(tokens)), len(set(prior_tokens)))
            )
            >= 0.8
            for prior_at, prior_tokens in selected_tokens
        )
        if duplicate:
            continue
        selected_tokens.append((at, tokens))
        selected.append(candidate)
    return selected[:MAX_PRIMARY_STEERING_NODES]


def _structural_steering_episodes(
    intents: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    relations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    facts_by_id = {str(fact["fact_id"]): fact for fact in facts}
    reaction_types = {"work_birth", "work_result", "gate_decision", "result", "decision"}
    reactions = [fact for fact in facts if fact.get("type") in reaction_types]
    episodes: list[dict[str, Any]] = []
    for intent in intents:
        source_fact = facts_by_id.get(str(intent.get("derived_from") or ""))
        source_branch = source_fact.get("branch") if source_fact else None
        if not isinstance(source_branch, dict):
            continue
        source_record = source_branch.get("record_id")
        source_harness = source_branch.get("harness")
        source_sid = source_branch.get("sid")
        if not source_record or not source_harness or not source_sid:
            continue
        candidates = []
        for reaction in reactions:
            reaction_branch = reaction.get("branch")
            if not isinstance(reaction_branch, dict):
                continue
            if (
                reaction_branch.get("turn_id") == source_record
                and reaction_branch.get("harness") == source_harness
                and reaction_branch.get("sid") == source_sid
                and reaction_branch.get("branch_id")
            ):
                candidates.append(reaction)
        if not candidates:
            continue
        reaction = min(
            candidates,
            key=lambda fact: (float(fact.get("at") or 0), str(fact.get("fact_id") or "")),
        )
        episode_id = record_text._semantic_id(  # noqa: SLF001
            "episode", intent["projection_id"], reaction["fact_id"], "structural"
        )
        episodes.append(
            {
                "episode_id": episode_id,
                "intent_id": intent["projection_id"],
                "adaptation_fact": reaction["fact_id"],
                "confidence": "structural",
                "provenance": "assistant branch descends from the user turn",
            }
        )
        relations.append(
            {
                "from": intent["projection_id"],
                "to": reaction["fact_id"],
                "type": "elicits",
                "confidence": "structural",
                "provenance": "assistant branch descends from the user turn",
            }
        )
    return sorted(
        episodes,
        key=lambda episode: float(facts_by_id[str(episode["adaptation_fact"])].get("at") or 0),
        reverse=True,
    )


def _semantic_model(
    events: list[dict[str, Any]],
    observers: list[dict[str, Any]],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Immutable source facts, explicit relations, and replaceable projections."""
    ordered = sorted(
        project_gates._bind_dispatch_artifacts(events),  # noqa: SLF001
        key=lambda event: float(event.get("at") or 0),
    )
    facts: list[dict[str, Any]] = []
    work_items: dict[str, dict[str, Any]] = {}
    titled_work_items: set[str] = set()
    contributors: dict[str, dict[str, Any]] = {}
    relations: list[dict[str, Any]] = []
    intent_projections: list[dict[str, Any]] = []
    intent_summaries: set[str] = set()
    fact_by_work_item: dict[str, list[dict[str, Any]]] = {}
    for source_event in ordered:
        raw_kind = str(source_event.get("kind") or "")
        fact_type = _SEMANTIC_FACT_TYPES.get(raw_kind)
        if fact_type is None:
            continue
        work_item_id, work_item_kind, work_item_label, binding = (
            semantic_facts._semantic_work_identity(source_event, raw_kind)  # noqa: SLF001
        )
        fact = semantic_facts._semantic_fact_from_event(  # noqa: SLF001
            source_event, raw_kind, fact_type, work_item_id
        )
        fact_id = str(fact["fact_id"])
        facts.append(fact)
        if raw_kind == "steer" and fact.get("intent_promoted") is True:
            _append_semantic_intent(fact, intent_summaries, intent_projections, relations)
        if not work_item_id:
            continue
        work_item = _semantic_work_item(
            work_items,
            titled_work_items,
            work_item_id,
            work_item_kind,
            work_item_label,
            source_event,
            raw_kind,
        )
        source_binding = _semantic_source_binding(source_event, work_item_kind, binding)
        if source_binding not in work_item["source_bindings"]:
            work_item["source_bindings"].append(source_binding)
        fact_by_work_item.setdefault(work_item_id, []).append(fact)
        work_relation = _semantic_work_relation(source_event, raw_kind, fact_id, work_item_id)
        if work_relation is not None:
            relations.append(work_relation)
        relations.extend(
            _semantic_topology_relations(source_event, raw_kind, fact_id, work_item_id)
        )
        contributor_ref = str(source_event.get("contributor_ref") or "")
        if contributor_ref:
            contributor_id = record_text._semantic_id("contributor", contributor_ref)  # noqa: SLF001
            contributors.setdefault(
                contributor_id,
                {
                    "contributor_id": contributor_id,
                    "source_label": contributor_ref,
                    "identity_status": "unverified source label",
                },
            )
            if contributor_id not in work_item["contributor_refs"]:
                work_item["contributor_refs"].append(contributor_id)
            relations.append(
                {
                    "from": contributor_id,
                    "to": work_item_id,
                    "type": "contributes_to",
                    "confidence": "source-labeled",
                    "provenance": source_event.get("source"),
                }
            )

    facts.extend(_semantic_observer_facts(observers))
    facts.sort(key=lambda fact: float(fact.get("at") or 0), reverse=True)
    trail_heads = _semantic_trail_heads(fact_by_work_item, facts)
    assignments = _semantic_assignments(fact_by_work_item, work_items)
    steering_episodes = _structural_steering_episodes(intent_projections, facts, relations)
    paired_intent_ids = {str(episode["intent_id"]) for episode in steering_episodes}
    activity = _semantic_activity_projection(work_items, trail_heads, facts, now=now)
    activity["steering"] = _recent_steering_nodes(intent_projections, paired_intent_ids)
    return {
        "facts": facts,
        "work_items": list(work_items.values()),
        "contributors": list(contributors.values()),
        "relations": relations,
        "projections": {
            "operator_intents": intent_projections,
            "trail_heads": trail_heads,
            "assignments": assignments,
            "activity": activity,
            "steering_episodes": steering_episodes,
            "candidate_goal_shifts": [],
        },
    }


def _history_directions(
    config: RuntimeConfig,
    paths: Mapping[tuple[str, str], str],
    history: Mapping[str, Any],
    source: Iterable[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Replace old history buckets with source facts, never copy a review to a contender."""
    pending: dict[str, dict[str, float]] = {}
    for row in history.get("events", []):
        fact = records.as_dict(row.get("fact")) if isinstance(row, dict) else {}
        harness, sid = _fact_session_identity(fact, "source_session")
        if (
            harness == "claude"
            and (harness, sid) in paths
            and fact.get("type") == "user_message"
            and not records.as_dict(fact.get("branch")).get("record_id")
        ):
            pending.setdefault(sid, {})[str(fact.get("fact_id"))] = fact.get("at", 0)
    replacements: dict[str, list[dict[str, Any]]] = {}
    for sid, times in pending.items():
        resolved = transcript_words.legacy_directions(config, paths["claude", sid], sid, set(times))
        for key, verified in resolved.items():
            if verified and verified["at"] == times[key]:
                if verified["fact_id"] != key:
                    replacements[key] = [verified]
                del times[key]
    # When uniqueness is unproven, retire the overlapping history row as a group.
    # Only records independently admitted by the tail or backfill can take its place.
    for event in source:
        if event.get("kind") != "steer" or event.get("harness") != "claude" or event.get("turn_id"):
            continue
        stamps = pending.get(str(event.get("sid")))
        if (
            stamps
            and stamps.get(key := semantic_facts._fact_identity(event, "steer", None))  # noqa: SLF001
            == event["at"]
        ):
            replacements.setdefault(key, []).append(
                semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")  # noqa: SLF001
            )
    return replacements


def _history_sources(
    semantic: dict[str, Any], history: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    facts = list(semantic.get("facts") or [])
    work_items = list(semantic.get("work_items") or [])
    facts_by_id = {str(fact.get("fact_id")): fact for fact in facts}
    work_by_id = {
        str(item.get("work_item_id")): item for item in work_items if item.get("work_item_id")
    }
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        fact = event.get("fact")
        item = event.get("work_item")
        if isinstance(fact, dict) and fact.get("fact_id"):
            facts_by_id.setdefault(str(fact["fact_id"]), fact)
        if isinstance(item, dict) and item.get("work_item_id"):
            work_by_id.setdefault(str(item["work_item_id"]), item)
    return facts_by_id, work_by_id


def _history_intents(
    history: dict[str, Any],
    facts_by_id: dict[str, dict[str, Any]],
    projections: dict[str, Any],
    relations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    intents = list(projections.get("operator_intents") or [])
    intent_ids = {str(intent.get("derived_from")) for intent in intents}
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        fact = facts_by_id.get(str(event.get("source_ref") or ""))
        if (
            fact is None
            or fact.get("intent_promoted") is not True
            or str(fact.get("fact_id")) in intent_ids
        ):
            continue
        intent, relation = _semantic_intent(fact)
        intents.append(intent)
        relations.append(relation)
        intent_ids.add(str(fact["fact_id"]))
    return intents


def _history_activity_nodes(
    history: dict[str, Any], current_event_ids: set[str]
) -> list[dict[str, Any]]:
    consequential = {
        "assignment",
        "checkpoint",
        "gate_decision",
        "result",
        "final_output",
        "stage_transition",
    }
    nodes: list[dict[str, Any]] = []
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        if (
            event.get("event_type") not in consequential
            or not event.get("work_binding")
            or str(event.get("source_ref") or "") in current_event_ids
        ):
            continue
        nodes.append(
            {
                "kind": "work",
                "at": event.get("at"),
                "status": (
                    "prepared"
                    if event.get("event_type") == "assignment"
                    else "decision"
                    if event.get("event_type") == "gate_decision"
                    else "outcome"
                ),
                "work_item_ids": [event["work_binding"]],
                "latest_event": event.get("source_ref"),
                "history_event_type": event.get("event_type"),
            }
        )
    return nodes[:MAX_PRIMARY_ACTIVITY_NODES]


def _materialize_history_topology(
    facts: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    relation_keys: set[tuple[Any, ...]],
) -> None:
    for fact in facts:
        work_item_id = str(fact.get("work_item_id") or "")
        source_kind = str(fact.get("source_kind") or "")
        branch = fact.get("branch")
        if not work_item_id or not isinstance(branch, dict):
            continue
        evidence = fact.get("evidence")
        source_event = {
            "harness": branch.get("harness"),
            "sid": branch.get("sid"),
            "source": evidence.get("source") if isinstance(evidence, dict) else None,
        }
        topology = _semantic_topology_relations(
            source_event, source_kind, str(fact.get("fact_id") or ""), work_item_id
        )
        for relation in topology:
            key = _semantic_relation_key(relation)
            if key not in relation_keys:
                relations.append(relation)
                relation_keys.add(key)


def _semantic_relation_key(relation: Mapping[str, Any]) -> tuple[Any, ...]:
    key: tuple[Any, ...] = (
        relation.get("from"),
        relation.get("to"),
        relation.get("type"),
    )
    if relation.get("type") in {"dispatches_to", "returns_to"}:
        return (*key, relation.get("evidence_ref"))
    return key


def _merge_semantic_history(
    semantic: dict[str, Any], history: dict[str, Any], *, now: float
) -> dict[str, Any]:
    """Let persisted meaning outlive the bounded source tail without becoming authority."""
    facts_by_id, work_by_id = _history_sources(semantic, history)
    facts = sorted(facts_by_id.values(), key=lambda fact: float(fact.get("at") or 0), reverse=True)
    projections = semantic.get("projections")
    if not isinstance(projections, dict):
        projections = {}
        semantic["projections"] = projections
    relations = list(semantic.get("relations") or [])
    relation_keys = {_semantic_relation_key(row) for row in relations if isinstance(row, dict)}
    _materialize_history_topology(facts, relations, relation_keys)
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        for relation in event.get("relations", []):
            if not isinstance(relation, dict):
                continue
            key = _semantic_relation_key(relation)
            if key in relation_keys:
                continue
            relations.append(relation)
            relation_keys.add(key)
    intents = _history_intents(history, facts_by_id, projections, relations)
    fact_by_work_item: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        work_item_id = str(fact.get("work_item_id") or "")
        if work_item_id:
            fact_by_work_item.setdefault(work_item_id, []).append(fact)
    trails = _semantic_trail_heads(fact_by_work_item, facts)
    assignments = _semantic_assignments(fact_by_work_item, work_by_id)
    episodes = _structural_steering_episodes(intents, facts, relations)
    paired = {str(episode["intent_id"]) for episode in episodes}
    activity = _semantic_activity_projection(work_by_id, trails, facts, now=now)
    current_event_ids = {str(node.get("latest_event") or "") for node in activity.get("nodes", [])}
    activity["history_nodes"] = _history_activity_nodes(history, current_event_ids)
    activity["steering"] = _recent_steering_nodes(intents, paired)
    semantic["facts"] = facts
    semantic["work_items"] = list(work_by_id.values())
    semantic["relations"] = relations
    projections["operator_intents"] = sorted(
        intents, key=lambda intent: float(intent.get("at") or 0), reverse=True
    )
    projections["trail_heads"] = trails
    projections["assignments"] = assignments
    projections["activity"] = activity
    projections["steering_episodes"] = episodes
    semantic["history"] = {
        "event_count": len(history.get("events", [])),
        "window_sec": history.get("window_sec", semantic_history.HISTORY_WINDOW_SEC),
        "cursors": history.get("cursors", {}),
        "persisted": history.get("persisted") is True,
        # The bucket's lineage and generation after this request's own update, present only when
        # the write landed: what a stored check's record is compared against (`reading_evidence`).
        **({"mark": dict(history["mark"])} if isinstance(history.get("mark"), dict) else {}),
        "events": [
            {
                key: event.get(key)
                for key in (
                    "event_id",
                    "event_type",
                    "at",
                    "source_identity",
                    "source_ref",
                    "work_binding",
                    "summary",
                )
            }
            for event in history.get("events", [])
            if isinstance(event, dict)
        ],
    }
    return semantic


def _focused_semantic_history(
    history: dict[str, Any],
    focus: tuple[str, str],
    allowed_gate_work_items: set[str],
) -> dict[str, Any]:
    """Project facts cross session boundaries; transcript facts do not."""
    focused_events: list[dict[str, Any]] = []
    wanted = {"harness": focus[0], "sid": focus[1]}
    for event in history.get("events", []):
        if not isinstance(event, dict):
            continue
        fact = event.get("fact")
        if not isinstance(fact, dict):
            continue
        if (
            fact.get("type") == "gate_decision"
            and fact.get("work_item_id") not in allowed_gate_work_items
        ):
            continue
        if fact.get("scope") in {"project", "workflow"}:
            focused_events.append(event)
            continue
        if fact.get("source_session") == wanted or fact.get("parent_session") == wanted:
            focused_events.append(event)
    return {**history, "events": focused_events}


def _focused_graph_scope(
    focus: tuple[str, str], child_assignments: list[dict[str, Any]]
) -> tuple[set[tuple[str, str]], set[str]]:
    wanted = {"harness": focus[0], "sid": focus[1]}
    allowed_sessions = {(focus[0], focus[1])}
    allowed_work_items: set[str] = set()
    for assignment in child_assignments:
        if not isinstance(assignment, dict) or assignment.get("parent_session") != wanted:
            continue
        observer_sid = redaction_rows.safe_text(assignment.get("observer_sid"), 128)
        if observer_sid:
            allowed_sessions.add((focus[0], observer_sid))
        work_item_id = redaction_rows.safe_text(assignment.get("work_item_id"), 256)
        if work_item_id:
            allowed_work_items.add(work_item_id)
    return allowed_sessions, allowed_work_items


def _fact_session_identity(fact: Mapping[str, Any], key: str) -> tuple[str, str]:
    value = fact.get(key)
    if not isinstance(value, dict):
        return "", ""
    return str(value.get("harness") or ""), str(value.get("sid") or "")


def _focused_graph_facts(
    semantic: Mapping[str, Any],
    allowed_sessions: set[tuple[str, str]],
    allowed_work_items: set[str],
) -> list[dict[str, Any]]:
    session_facts: list[dict[str, Any]] = []
    for fact in semantic.get("facts", []):
        if not isinstance(fact, dict):
            continue
        if (
            _fact_session_identity(fact, "source_session") not in allowed_sessions
            and _fact_session_identity(fact, "parent_session") not in allowed_sessions
        ):
            continue
        session_facts.append(copy.deepcopy(fact))
        work_item_id = str(fact.get("work_item_id") or "")
        if work_item_id:
            allowed_work_items.add(work_item_id)
    project_facts = [
        copy.deepcopy(fact)
        for fact in semantic.get("facts", [])
        if isinstance(fact, dict)
        and fact.get("scope") in {"project", "workflow"}
        and str(fact.get("work_item_id") or "") in allowed_work_items
    ]
    facts_by_id = {
        str(fact["fact_id"]): fact
        for fact in [*session_facts, *project_facts]
        if fact.get("fact_id")
    }
    return sorted(facts_by_id.values(), key=lambda fact: float(fact.get("at") or 0), reverse=True)


def _focused_semantic_graph(
    semantic: dict[str, Any],
    focus: tuple[str, str],
    child_assignments: list[dict[str, Any]],
    *,
    now: float,
) -> dict[str, Any]:
    """Filter the project graph by exact provenance instead of rebuilding it."""
    allowed_sessions, allowed_work_items = _focused_graph_scope(focus, child_assignments)
    facts = _focused_graph_facts(semantic, allowed_sessions, allowed_work_items)
    facts_by_id = {str(fact["fact_id"]): fact for fact in facts}
    work_items = {
        str(item["work_item_id"]): copy.deepcopy(item)
        for item in semantic.get("work_items", [])
        if isinstance(item, dict) and str(item.get("work_item_id") or "") in allowed_work_items
    }
    contributor_ids = {
        str(contributor_id)
        for item in work_items.values()
        for contributor_id in item.get("contributor_refs", [])
        if contributor_id
    }
    contributors = [
        copy.deepcopy(contributor)
        for contributor in semantic.get("contributors", [])
        if isinstance(contributor, dict)
        and str(contributor.get("contributor_id") or "") in contributor_ids
    ]
    original_projections = semantic.get("projections")
    if not isinstance(original_projections, dict):
        original_projections = {}
    intents = [
        copy.deepcopy(intent)
        for intent in original_projections.get("operator_intents", [])
        if isinstance(intent, dict) and str(intent.get("derived_from") or "") in facts_by_id
    ]
    projection_ids = {
        str(intent.get("projection_id") or "") for intent in intents if intent.get("projection_id")
    }
    node_ids = set(facts_by_id) | set(work_items) | contributor_ids | projection_ids
    relations = [
        copy.deepcopy(relation)
        for relation in semantic.get("relations", [])
        if isinstance(relation, dict)
        and (
            str(relation.get("evidence_ref") or "") in facts_by_id
            or (
                str(relation.get("from") or "") in node_ids
                and str(relation.get("to") or "") in node_ids
            )
        )
    ]
    fact_by_work_item: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        work_item_id = str(fact.get("work_item_id") or "")
        if work_item_id and work_item_id in work_items:
            fact_by_work_item.setdefault(work_item_id, []).append(fact)
    trails = _semantic_trail_heads(fact_by_work_item, facts)
    assignments = _semantic_assignments(fact_by_work_item, work_items)
    episodes = _structural_steering_episodes(intents, facts, relations)
    paired = {str(episode["intent_id"]) for episode in episodes}
    activity = _semantic_activity_projection(work_items, trails, facts, now=now)
    activity["steering"] = _recent_steering_nodes(intents, paired)
    history = semantic.get("history")
    if not isinstance(history, dict):
        history = {}
    history_events = [
        copy.deepcopy(event)
        for event in history.get("events", [])
        if isinstance(event, dict) and str(event.get("source_ref") or "") in facts_by_id
    ]
    return {
        **copy.deepcopy(semantic),
        "facts": facts,
        "work_items": list(work_items.values()),
        "contributors": contributors,
        "relations": relations,
        "projections": {
            **copy.deepcopy(original_projections),
            "operator_intents": intents,
            "trail_heads": trails,
            "assignments": assignments,
            "activity": activity,
            "steering_episodes": episodes,
        },
        "history": {**copy.deepcopy(history), "events": history_events},
    }


def _semantic_for_focus(
    semantic: dict[str, Any],
    focus: tuple[str, str] | None,
    child_assignments: list[dict[str, Any]],
    *,
    now: float,
) -> dict[str, Any]:
    if focus is None:
        return semantic
    return _focused_semantic_graph(semantic, focus, child_assignments, now=now)
