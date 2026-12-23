"""Pure native preparation and Assessment formatting; no source I/O or model calls."""

from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from . import (
    ci_read,
    codex_holds,
    copied_corrections,
    reading,
    reading_final_call,
    reading_map_call,
    reading_preparation,
    reading_prompt,
    reading_reconcile_packet,
    reading_records,
    reading_route,
    records,
)
from . import reading_passes as passes
from .reading_map_series import FinalSlot
from .reading_source_collect import PhysicalOrigin, RecordPosition

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from .config import RuntimeConfig
    from .reading_ci_acquire import Result as CiResult
    from .reading_map_series import Series
    from .reading_pass_context import Frozen
    from .reading_source_collect import AncillaryInfo, Collection, Usage
    from .tool_entries import PressChecks


@dataclass(frozen=True)
class Prepared:
    inputs: reading_final_call.Inputs
    originals: tuple[passes.Original, ...]
    floor: reading_records.Selection
    context: Frozen
    final: Mapping[str, Any] | None
    scope: str
    stopped: float | None
    left_out: Mapping[str, int]
    uncut: tuple[reading_records.LedgerEntry, ...]
    superseded: int
    usage: Usage
    ancillary: AncillaryInfo
    ci_read: str
    work_counts: tuple[int, int] | None
    ci_record: Mapping[str, Any] | None = None
    ci_unbound: bool = False


@dataclass(frozen=True)
class Preparation:
    prepared: Prepared | None
    reason: str
    elapsed_ms: float


@dataclass(frozen=True)
class CallPreparation:
    prepared: Prepared | None
    budget: reading_preparation.Budget | None
    final_floor: reading_reconcile_packet.Reconciliation | None
    reason: str


def ci_not_applicable(collection: Collection, result: CiResult | None) -> bool:
    """An owner-checked absent binding is different from missing CI context.

    Keep the setting on and retain the unavailable/no-record result. This proves
    only that the frozen current inputs selected no PR, not that any CI was read.
    """
    inputs = collection.current_ci
    return bool(
        inputs is not None
        and result is not None
        and result.inputs is inputs
        and inputs.state == "unbound"
        and inputs.binding is None
        and result.state == "unavailable"
        and result.reason == "input-unavailable"
        and result.record_json is None
        and (result.ci_calls, result.git_calls, result.spawned) == (0, 0, 0)
    )


def prepare_calls(  # noqa: PLR0913 - same frozen preparation inputs plus the existing job plan
    config: RuntimeConfig,
    row: Mapping[str, Any],
    revisions: Sequence[Mapping[str, Any]],
    collection: Collection,
    route: Mapping[str, Any],
    *,
    plan: dict[str, Any],
    now: float,
    discarded: bool = False,
    settled_through: float | None = None,
    open_call_at: float | None = None,
    recovered_sources: Sequence[Mapping[str, Any]] | None = None,
    ci_result: CiResult | None = None,
) -> CallPreparation:
    """Meter preparation and prove the mandatory final byte floor before any map call.

    This performs no map planning or invocation. The runner next wraps its single map
    planning interval in budget.stage(), accepting its exact on_plan through that stage.
    Candidate-driven final growth, fresh source verification and live gates remain later.
    """
    if collection.snapshot is None:
        return CallPreparation(None, None, None, "source-incomplete")
    try:
        budget = reading_preparation.Budget(collection.snapshot, plan)
    except ValueError:
        return CallPreparation(None, None, None, "invalid-plan")
    except reading_preparation.LimitError as error:
        return CallPreparation(None, None, None, error.reason)
    floor = None
    try:
        with budget.stage() as stage:
            prepared = prepare(
                config,
                row,
                revisions,
                collection,
                route,
                now=now,
                prompt_bytes=plan["limits"]["prompt_bytes"],
                discarded=discarded,
                settled_through=settled_through,
                open_call_at=open_call_at,
                recovered_sources=recovered_sources,
                ci_result=ci_result,
            )
            stage.keep(prepared)
        if prepared.prepared is None:
            return CallPreparation(None, budget, None, prepared.reason)
        native = prepared.prepared
        limits = budget.plan["limits"]
        with budget.stage() as stage:
            floor = reading_reconcile_packet.preflight(
                native.originals,
                goal=str(native.inputs.revision.get("goal") or ""),
                lines=reading_records.outcome_lines(native.inputs.revision),
                scope=native.scope,
                scope_floor=native.floor,
                final=native.final,
                frozen_context=native.context,
                slot=FinalSlot(
                    budget.plan["max_calls"], limits["prompt_bytes"], limits["reply_bytes"]
                ),
            )
            stage.keep(floor)
        return CallPreparation(
            native if floor.packet is not None else None,
            budget,
            floor,
            "" if floor.packet is not None else floor.reason,
        )
    except reading_preparation.LimitError as error:
        return CallPreparation(None, budget, floor, error.reason)


def _output(press: PressChecks, route: Mapping[str, Any]) -> reading_records.ToolOutput:
    destination = route["destination"]
    return reading_records.ToolOutput(
        destination=destination,
        label=route["label"],
        tails=reading_route.tails_for(
            route["provider"], route["harness"], press.tails, press.tier3_calls
        )
        if destination
        else {},
        changed_after=press.changed_after if destination else frozenset(),
        read_incomplete=press.read_incomplete if destination else frozenset(),
        passes_and_writes=press.passes_and_writes if destination else (),
        removals=press.removals,
        masked_values=press.masked_values,
        masked_values_partial=press.masked_values_partial,
        quotable=press.quotable,
    )


def _origin_order(
    facts: Sequence[Mapping[str, Any]],
    scoped: set[tuple[str, float]],
    origins: tuple[PhysicalOrigin, ...] | None,
) -> list[tuple[str, float]]:
    if origins is None or len(origins) != len(facts):
        raise ValueError("original-order-unavailable")
    positioned = []
    for index, fact in enumerate(facts):
        key = (fact["fact_id"], fact["at"])
        if key not in scoped:
            continue  # Unknown placement outside this eligible scope is irrelevant.
        origin = origins[index]
        if (
            type(origin) is not PhysicalOrigin
            or type(origin.canonical_index) is not int
            or origin.canonical_index != index
            or origin.fact_id != key[0]
            or origin.reason
            or type(origin.position) is not RecordPosition
        ):
            raise ValueError("original-order-unavailable")
        position = origin.position
        if (
            any(type(v) is not int or v < 0 for v in vars(position).values())
            or position.end_offset <= position.start_offset
        ):
            raise ValueError("original-order-unavailable")
        positioned.append(((position.stream, position.start_offset, index), key))
    return [key for _, key in sorted(positioned)]


def _ordered(
    inputs: reading_final_call.Inputs,
    floor: reading_records.Selection,
    origins: tuple[PhysicalOrigin, ...] | None,
    final: Mapping[str, Any] | None,
) -> tuple[passes.Original, ...]:
    rows = {(row["id"], row["at"]): row for row in floor.entries}
    order = _origin_order(inputs.facts, set(rows), origins)
    words = {}
    for admitted in inputs.message_words:
        key = (admitted.fact_id, admitted.at)
        if key in words:
            raise ValueError("message-words-unavailable")
        words[key] = admitted
    originals = []
    for key in order:
        row = rows.get(key)
        if row is None:
            continue
        message = row["type"] in {"user_message", reading_records.AGENT_MESSAGE_TYPE}
        word = words.get(key)
        if message and (
            word is None
            or word.state != "whole"
            or not word.words
            or word.total != len(word.words)
            or word.type != row["type"]
            or (word.harness, word.sid) != (inputs.row["harness"], inputs.row["sid"])
        ):
            raise ValueError("message-words-unavailable")
        state = None
        if final is not None and row["id"] == final.get("fact_id"):
            state = "whole" if final.get("outcome") == "whole" else "unfit"
        originals.append(passes.Original(row, word.words if message and word else None, state))
    if len(originals) != len(rows):
        raise ValueError("original-order-unavailable")
    return tuple(originals)


def prepare(  # noqa: C901, PLR0911, PLR0912, PLR0913 - ordered preparation refusals before any calls
    config: RuntimeConfig,
    row: Mapping[str, Any],
    revisions: Sequence[Mapping[str, Any]],
    collection: Collection,
    route: Mapping[str, Any],
    *,
    now: float,
    prompt_bytes: int,
    discarded: bool = False,
    settled_through: float | None = None,
    open_call_at: float | None = None,
    recovered_sources: Sequence[Mapping[str, Any]] | None = None,
    ci_result: CiResult | None = None,
    set_aside: bool = False,
) -> Preparation:
    """Prepare retained source data only; the caller owns grants and source revalidation.

    `prompt_bytes` is one packet's cap from the job's plan. Saved lines a packet has no room
    to pose are set aside whole before anything is frozen, so every packet, the final call and
    the publication guard read the same intent, and the reading says so per line. The lines are
    measured first without the frozen context and again with it, as a packet carries it; when
    only the second fails, preparation runs once more with `set_aside`.

    No route resolution, source acquisition, CI read, reservation or transport occurs.
    Physical order comes only from the collection's exact indexed origins. Unknown
    placement on an eligible original refuses; out-of-window origins are not required.
    elapsed_ms measures this preparation separately from the collection's metered usage.
    recovered_sources defaults to the collection's metered owner-proved request lineage.
    An explicit empty sequence tests unavailable proof; no hidden reread reconstructs it.
    Physical verification alone is not semantic or model completeness. In particular an
    enabled CI read with an unknown/available binding remains an explicit context gap.
    """
    started = time.perf_counter()

    def finish(reason: str, prepared: Prepared | None = None) -> Preparation:
        return Preparation(prepared, reason, (time.perf_counter() - started) * 1000)

    goal, _lines, scope, withheld = reading._readable(  # noqa: SLF001 - existing policy owner
        config,
        row,
        revisions,
        now=now,
        discarded=discarded,
        read_lines=True,
        admit_turn_stop=True,
        admit_idle=True,
    )
    if withheld:
        return finish(withheld)
    if (
        collection.evidence is None
        or collection.reason
        or not collection.source_verified
        or collection.gaps
        or collection.inventory_gaps
        or collection.unavailable_streams
        or collection.words is None
    ):
        return finish("source-incomplete")
    if (
        route.get("harness") != row.get("harness")
        or route.get("provider") not in {"claude", "codex"}
        or any(not isinstance(route.get(key), str) for key in ("destination", "label"))
        or route.get("ci_read") not in {"on", "off", "flag-off"}
    ):
        return finish("invalid-route")
    if collection.final is None or collection.final.get("outcome") not in {
        "whole",
        "none",
        "not-final",
        "too-long",
    }:
        return finish("final-unavailable")
    if collection.final.get("outcome") == "too-long":
        return finish("final-unfit")
    frozen_row, revision = deepcopy((dict(row), dict(revisions[-1])))
    unposed: tuple[str, ...] = ()
    unposed_rows: tuple[Any, ...] = ()
    saved_lines = reading_records.outcome_lines(revision)
    if saved_lines and (
        set_aside
        or not reading_map_call.lines_fit(
            str(revision.get("goal") or ""), saved_lines, prompt_bytes
        )
    ):
        raw = revision.get("lines")
        unposed_rows = tuple(raw) if isinstance(raw, (list, tuple)) else ()
        unposed, revision = saved_lines, {**revision, "lines": []}
    facts: list[Mapping[str, Any]] = deepcopy(list(collection.evidence.facts))
    facts = copied_corrections.mark({"semantic": {"facts": facts}}, [frozen_row])["semantic"][
        "facts"
    ]
    facts = codex_holds.mark_facts(config, facts)
    native_facts = tuple(facts)
    ci_record = ci_result.value() if ci_result is not None else None
    ci_unbound = ci_not_applicable(collection, ci_result)
    if ci_result is not None and (
        route["ci_read"] != "on"
        or ci_result.inputs is not collection.current_ci
        or (
            not ci_unbound
            and (
                ci_result.state != "complete"
                or ci_result.reason
                or ci_read.validate(ci_record) is None
                or (ci_record or {}).get("error")
            )
        )
    ):
        return finish("ci-context-unavailable")
    ci_facts = ci_read.facts(ci_record, str(row["harness"]), str(row["sid"]))
    if {fact["fact_id"] for fact in ci_facts} & {fact["fact_id"] for fact in facts}:
        return finish("invalid-context")
    facts.extend(ci_facts)
    output = deepcopy(_output(collection.evidence.press, route))
    inputs = reading_final_call.Inputs(
        frozen_row,
        revision,
        tuple(facts),
        output,
        recovered_sources=tuple(
            deepcopy(
                collection.recovered_sources or ()
                if recovered_sources is None
                else recovered_sources
            )
        ),
        settled_through=settled_through,
        open_call_at=open_call_at,
        message_words=deepcopy(collection.words),
        unposed_lines=unposed,
        unposed_rows=unposed_rows,
    )
    uncut, superseded = reading._ledger_and_superseded(  # noqa: SLF001
        facts,
        str(row["harness"]),
        str(row["sid"]),
        output.tails if output.destination else None,
        output,
        True,
        False,
        reading_records.window_start(revision),
    )
    _, stopped, left_out, withheld = reading._ledger_to_read(  # noqa: SLF001
        uncut, row, scope, reading_records.window_start(revision), facts=facts
    )
    if withheld:
        return finish(withheld)
    try:
        floor = reading_final_call.scope_floor(inputs, scope=scope)
        ci_ids = {fact["fact_id"] for fact in ci_facts}
        native_floor = replace(
            floor, entries=tuple(r for r in floor.entries if r["id"] not in ci_ids)
        )
        originals = _ordered(
            replace(inputs, facts=native_facts), native_floor, collection.origins, collection.final
        )
        # Fresh remote observations follow the native physical corpus in acquisition
        # order. Their owner read_at remains intact; they have no native file position.
        ci_rows = {row["id"]: row for row in floor.entries if row["id"] in ci_ids}
        originals += tuple(
            passes.Original(ci_rows[fact["fact_id"]])
            for fact in ci_facts
            if fact["fact_id"] in ci_rows
        )
        passes._strict_final(originals, collection.final)  # noqa: SLF001 - same proof binding as maps
        gaps = (
            ("context",)
            if route["ci_read"] == "on"
            and ci_record is None
            and not ci_unbound
            and collection.ancillary_info.ci_binding in {"available", "unknown", "disabled"}
            else ()
        )
        context = reading_final_call.freeze_context(
            inputs, floor, scope=scope, source_complete=True, gaps=gaps
        )
    except (ValueError, TypeError, KeyError) as error:
        reason = str(error)
        return finish(
            reason
            if reason in {"original-order-unavailable", "message-words-unavailable"}
            else "invalid-context"
        )
    if revision.get("goal_source", "typed") != "typed" and context.goal_proof is None:
        return finish(
            "stated-goal-limited"
            if revision.get("goal_source") == reading_records.SESSION_GOAL
            else "adopted-goal-unavailable"
        )
    if goal != str(revision.get("goal") or ""):
        return finish("invalid-context")
    posed = reading_records.outcome_lines(revision)
    if posed and not reading_map_call.lines_fit(goal, posed, prompt_bytes, context):
        again = prepare(
            config,
            row,
            revisions,
            collection,
            route,
            now=now,
            prompt_bytes=prompt_bytes,
            discarded=discarded,
            settled_through=settled_through,
            open_call_at=open_call_at,
            recovered_sources=recovered_sources,
            ci_result=ci_result,
            set_aside=True,
        )
        return finish(again.reason, again.prepared)
    return finish(
        "",
        Prepared(
            inputs,
            originals,
            floor,
            context,
            deepcopy(collection.final),
            scope,
            stopped,
            left_out,
            uncut,
            superseded,
            collection.usage,
            collection.ancillary_info,
            route["ci_read"],
            reading_records._command_counts(  # noqa: SLF001
                collection.evidence.scan, reading_records.COVERAGE_WORK_KEYS
            ),
            ci_record,
            ci_unbound,
        ),
    )


def assessment(
    prepared: Prepared,
    series: Series,
    result: reading_final_call.Result,
    *,
    now: float,
    stamp_text: str,
) -> reading_records.Assessment | None:
    """Format the actual resolved fresh-menu result; never replay or publish a reading."""
    packet, criteria = result.packet, result.criteria
    resolved = result.state == "resolved" and result.reason == "ok" and not result.unresolved
    partial = (
        result.state == "partial"
        and result.reason == "final-context-partial"
        and set(result.unresolved) == {"agent-words-partial"}
    )
    if (
        packet is None
        or criteria is None
        or not (resolved or partial)
        or packet.frozen_context != prepared.context
        or series.frozen_context != prepared.context
        or series.failed_primary
        or series.unassigned_primary
        or series.index.overflow
        or series.index.unresolved_ordinals
        or (
            partial
            and reading_final_call._qualified_partial(criteria, packet.selection) != criteria  # noqa: SLF001
        )
    ):
        return None
    inputs, selected = prepared.inputs, packet.selection
    revision, row, facts, output = inputs.revision, inputs.row, inputs.facts, inputs.tool_output
    if output is None:
        return None
    harness, sid = str(row["harness"]), str(row["sid"])
    if any(
        cite not in {entry["id"] for entry in selected.entries}
        for criterion in criteria.values()
        for cite in criterion["cites"]
    ):
        return None
    coverage = {
        "tail_truncated": False,
        "tail_start": None,
        "unlisted": len(selected.unlisted),
        "unread_checks": len(selected.unread_checks),
        "goal_source": prepared.context.value()["provenance"]["goal_status"],
    }
    if prepared.work_counts is not None:
        coverage.update(zip(reading_records.COVERAGE_WORK_KEYS, prepared.work_counts, strict=True))
    cutoff = (
        f"Native source: {prepared.usage.source_bytes} bytes read from verified streams. "
        f"Evidence prompts: {sum(p.state == 'mapped' for p in series.passes)} usable "
        f"of {len(series.plan.packets)} planned packets. "
        "Final original packet: "
        + reading_prompt.cutoff_text(
            selected.entries,
            len(prepared.floor.entries),
            now,
            **prepared.left_out,
            coverage=coverage,
            window_start=reading_records.window_start(revision),
            helpers=None,
        )
    )
    if partial:
        cutoff += (
            " Some already-mapped agent text did not fit this final packet; "
            "only original-supported local departures are retained."
        )
    cutoff += (
        ""
        if reading_records.outcome_lines(revision) or inputs.unposed_lines
        else reading.NO_OUTCOME_LINES_NOTE
    )
    cutoff += reading._FINAL_NOTES.get(selected.newest_final or "", "")  # noqa: SLF001
    cutoff += reading._unsent_checks_note(  # noqa: SLF001
        output,
        facts,
        harness,
        sid,
        bool(output.destination),
        False,
        sent_failure=any(
            r["type"] == reading_records.TOOL_REPORT_TYPE for r in prepared.floor.entries
        ),
        superseded=prepared.superseded,
        outside_window=reading._failures_left_out(prepared.uncut, prepared.floor.entries),  # noqa: SLF001
    )
    if prepared.ci_record is None:
        cutoff += (
            " Pull-request CI was not read (disabled)."
            if prepared.ci_read != "on"
            else " Pull-request CI was not read; no applicable pull-request binding was found."
            if prepared.ci_unbound
            else " Pull-request CI was not read; no independent CI result is included."
        )
    value: reading_records.Assessment = {
        "revision_read": revision["n"],
        "revision_read_at": records.norm_epoch(revision.get("at")) or None,
        "window_start": reading_records.window_start(revision) or None,
        "read_at": now,
        "stamp": stamp_text,
        "cutoff": cutoff,
        "scope": prepared.scope,
        "scope_text": reading._scope_text(prepared.scope, row),  # noqa: SLF001
        "ended_at_read": records.norm_epoch(row.get("ended_at")) or None,
        "evidence_through": reading._newest(facts, harness, sid, until=prepared.stopped),  # noqa: SLF001
        "criteria": deepcopy(criteria),
        "coverage": coverage,
    }
    if revision.get("goal_source") in reading_records.PROMPT_SOURCES:
        value["goal_source"] = str(revision["goal_source"])
        value["goal_source_at"] = reading_records.baseline_at(revision)
    if prepared.ci_record is not None:
        value["ci"] = deepcopy(dict(prepared.ci_record))
    reading._attach_verdict_check(value, row, facts, output)  # noqa: SLF001
    return value
