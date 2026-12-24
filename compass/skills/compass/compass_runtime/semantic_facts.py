"""One event as a semantic fact: its type, its identity and who acted."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import message_records, record_text, semantic_history
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Mapping


_SEMANTIC_FACT_TYPES = {
    "steer": "user_message",
    record_text._AGENT_SAY: "agent_message",  # noqa: SLF001
    "prepared_dispatch": "prepared_dispatch",
    "task_started": "work_birth",
    "task_result": "work_result",
    "outcome": "result",
    "gate": "gate_decision",
    "checkpoint": "result",
    "decision": "decision",
    "test_result": "result",
    "ask_resolution": "decision",
    # One fact type for a check and a write; `subject` tells them apart. The
    # ruling `claude_tool_reports` cites, item 6.
    "check_run": "tool_report",
    "path_written": "tool_report",
    "background_launch": "tool_report",
    # Two more subjects of the same type (owner, 2026-10-23):
    # [DEC-23](docs/design-reading-a-session.md#amended-2026-10-23-owner-pr-and-skill-facts)
    "pr_created": "tool_report",
    "skill_used": "tool_report",
    "helper_finished": "tool_report",
    # A command that is neither a closed-list check nor on the read-only list, and the two CI
    # reads that carry an exit status: a subject apart from `check`, never reusing it. The tiers:
    # [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
    "command_run": "tool_report",
}


def _semantic_work_identity(
    source_event: dict[str, Any], raw_kind: str
) -> tuple[str, str, str, str]:
    binding = str(source_event.get("work_item_binding") or "")
    if raw_kind in {"task_started", "task_result"} and source_event.get("entity"):
        workflow_binding = str(source_event.get("workflow_binding") or "")
        artifact = str(source_event.get("dispatch_artifact") or "")
        work_item_id = (
            semantic_history.workflow_work_item_id(workflow_binding, str(source_event["entity"]))
            if workflow_binding
            else record_text._semantic_id("workflow-item-artifact", artifact)  # noqa: SLF001
        )
        label = str(source_event["entity"])
        if source_event.get("stage"):
            label += f" · {source_event['stage']}"
        return work_item_id, "workflow_item", label, binding
    if raw_kind in {"prepared_dispatch", "gate"} and source_event.get("entity"):
        workflow_binding = str(source_event.get("workflow_binding") or "unbound-workflow")
        return (
            semantic_history.workflow_work_item_id(workflow_binding, str(source_event["entity"])),
            "workflow_item",
            str(
                source_event.get("entity_title")
                or source_event.get("entity_slug")
                or source_event["entity"]
            ),
            binding,
        )
    if raw_kind not in {"task_started", "task_result"} or not source_event.get("lineage"):
        return "", "unknown", "", binding
    work_item_id = (
        record_text._semantic_id("work-item", "bound", binding)  # noqa: SLF001
        if binding
        else record_text._semantic_id("work-item", "one-off", source_event["lineage"])  # noqa: SLF001
    )
    return (
        work_item_id,
        "unknown" if binding else "one_off",
        str(source_event.get("title") or "one-off work"),
        binding,
    )


_STEER_ACTOR_CLAIMS = {
    message_records.MID_TURN_SOURCE: "queued-command attachment with a human origin",
    message_records.ANSWER_SOURCE: "question tool result holding the reader's answers",
}


def _semantic_actor_claim(source_event: dict[str, Any], raw_kind: str) -> str:
    if raw_kind == "steer":
        # Said by source: the two records that carry the reader's words with no user turn are not
        # the "user-role record" the ordinary claim names, and a reader of the fact should not
        # have to infer which shape stands behind it.
        return _STEER_ACTOR_CLAIMS.get(
            str(source_event.get("source") or ""), "timestamped non-meta user-role record"
        )
    if raw_kind == record_text._AGENT_SAY:  # noqa: SLF001
        return "timestamped top-level assistant text record"
    if raw_kind in {"prepared_dispatch", "task_started", "task_result", "outcome"}:
        return "session assistant/tool exchange"
    if raw_kind == "gate":
        return str(source_event.get("by") or "decision author unavailable")
    return ""


def _fact_identity(source_event: Mapping[str, Any], raw_kind: str, record_id: Any) -> str:
    # `record_id` joined the hash on 2026-09-12 (DRC-4544 item 2), and only
    # when present. `_dedupe_project_events` already keys on it, so two events
    # differing in nothing else both survive as facts, and without it here
    # they shared one `fact_id`: the reading ledger then emitted two rows under
    # one citation handle and the page's `Map` kept whichever came last.
    # Appended conditionally so a fact with no record behind it keeps the id
    # it had. The ids of record-bearing facts moved once: a citation stored
    # before this to such a fact no longer resolves and the page demotes it to
    # UNCITED, and `semantic_history` dedupes on the id so those events are
    # recorded a second time. Accepted rather than migrated, per decisions.md;
    # no schema bump.
    #
    # The same one-time move, accepted the same way, on 2026-10-03: the title is
    # hashed as `safe_text` left it, and the `cued` redaction shape added that
    # day masks values it did not before, so a fact whose title held one (a
    # `DB_PASSWORD=…` in a prompt) gets a new id. The hash input is unchanged.
    #
    # Not moved by DRC-4920's paste-wrapper strip: a paste whose tag shares a line with typed
    # words had a title that carried the tag, the strip took it off, and every reading stored
    # before it cited an id that no longer existed (DRC-4935). `ID_TITLE_FIELD` holds the title
    # as it was hashed, so those ids stay what they were while the published title is clean.
    return record_text._semantic_id(  # noqa: SLF001
        "fact",
        raw_kind,
        source_event.get("harness"),
        source_event.get("sid"),
        source_event.get("at"),
        source_event.get("workflow_binding"),
        source_event.get("entity"),
        source_event.get("lineage"),
        source_event.get(record_text.ID_TITLE_FIELD) or source_event.get("title"),
        *((record_id,) if record_id not in (None, "") else ()),
    )


def _semantic_fact_from_event(
    source_event: dict[str, Any], raw_kind: str, fact_type: str, work_item_id: str
) -> dict[str, Any]:
    fact_id = _fact_identity(source_event, raw_kind, source_event.get("record_id"))
    fact: dict[str, Any] = {
        "fact_id": fact_id,
        "at": source_event.get("at"),
        "type": fact_type,
        "source_kind": raw_kind,
        # The preview marker is display punctuation; the citation above keeps its old title.
        "summary": (
            str(source_event.get("title") or "") + "…"
            if source_event.get("title_truncated") is True
            else source_event.get("title")
        ),
        "scope": "project" if raw_kind == "gate" else "session",
        "actor_claim": _semantic_actor_claim(source_event, raw_kind),
        "work_item_id": work_item_id or None,
        "evidence": {"source": source_event.get("source"), "confidence": "exact"},
    }
    for key in (
        "stage",
        "decision",
        "by",
        "application_state",
        "target_stage",
        "assignment",
        "worker_kind",
        "subject",
        "check_id",
        "listed_by_reader",
        "tier",
        "cannot_fail",
        "output_redirected",
        "multiline_sed_write",
        "result",
        "result_source",
        "result_reason",
        "runs",
        "earlier_failed",
        "earlier_unrecorded_ats",
        "before_last_change",
        "written_after",
        "created_artifact",
        "creation_reversal",
        "changed_after",
        "read_incomplete",
        "result_at",
        "pr_repository",
        "pr_number",
        "pr_url",
        "count",
        "completed_at",
        "last_activity_at",
        "ordinal",
        "ordinal_sub",
        record_text.READER_WORDS_FIELD,
        record_text.AGENT_WORDS_FIELD,
        record_text.AGENT_WORDS_TOTAL_FIELD,
    ):
        if source_event.get(key) not in (None, ""):
            fact[key] = source_event[key]
    if raw_kind == "steer":
        fact["intent_promoted"] = source_event.get("intent_promotable") is True
    if raw_kind == "gate" and source_event.get("entity"):
        fact["workflow_entity"] = source_event["entity"]
    harness = redaction_rows.safe_text(source_event.get("harness"), 32)
    sid = redaction_rows.safe_text(source_event.get("sid"), 128)
    if raw_kind != "gate" and harness and sid:
        fact["source_session"] = {"harness": harness, "sid": sid}
    branch = {
        key: source_event[key]
        for key in ("record_id", "parent_id", "turn_id", "branch_id")
        if source_event.get(key) not in (None, "")
    }
    if branch:
        fact["branch"] = {
            "harness": source_event.get("harness"),
            "sid": source_event.get("sid"),
            **branch,
        }
    lineage = str(source_event.get("lineage") or "")
    if lineage:
        call_key = lineage.rsplit(":", 1)[0]
        fact["batch_id"] = record_text._semantic_id(  # noqa: SLF001
            "batch", source_event.get("harness"), source_event.get("sid"), call_key
        )
    return fact
