"""Codex short-check orchestration and the citation policy shared with long readings.

The qualified reading module keeps its original producer. Codex uses the same
prompt builder and resolver with a separate eligibility set for reader words.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from . import (
    analyze_diagnostics,
    codex_holds,
    declared_sessions,
    model_runners,
    reading,
    reading_goal_proof,
    reading_records,
    reading_rules,
    records,
)
from .reading import (
    _FINAL_NOTES,
    NO_OUTCOME_LINES_NOTE,
    _attach_verdict_check,
    _call_failed,
    _failed_on_record,
    _failures_left_out,
    _goal_note,
    _goal_source_candidates,
    _has_unsent_reports,
    _later_direction_floor,
    _ledger_and_superseded,
    _ledger_to_read,
    _left_out,
    _newest,
    _readable,
    _restored_person_words,
    _scope_text,
    _unsent_checks_note,
    _with_ci,
)
from .reading_ledger import end_kind, has_line_requests, line_request_floors, listed_request_sources
from .reading_prompt import _counted, build_prompt, cutoff_text
from .reading_records import (
    PROMPT_SOURCES,
    REPLY_CAP_BYTES,
    REPLY_CUT_SLACK_BYTES,
    SESSION_GOAL,
    TOOL_REPORT_TYPE,
    Assessment,
    LedgerEntry,
    ToolOutput,
    asks_goal,
    baseline_at,
    constraints_for,
    outcome_lines,
    window_start,
)
from .reading_slot import PHASE_CHECKING
from .reading_verdict import parse_reply, resolve
from .reading_wording import SCOPE_MID_FLIGHT, WITHHELD_LEDGER_EMPTY
from .recorded_departures import recorded_from

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from .config import RuntimeConfig
    from .reading_records import FinalLookup, MessageLookup


def uncitable_reader_words(
    facts: Sequence[Mapping[str, Any]],
    harness: str,
    sid: str,
    *,
    floor: float | None,
    settled_through: Any,
) -> frozenset[str]:
    return reading_rules.settled_reader_words(
        facts, harness, sid, floor=floor, settled_through=settled_through
    ) | codex_holds.held_ids(facts, harness, sid)


def produce(
    config: RuntimeConfig, row: Mapping[str, Any], *args: Any, **kwargs: Any
) -> tuple[reading_records.Assessment | None, str, bool]:
    producer = _produce_codex if row.get("harness") == "codex" else reading.produce
    return producer(config, row, *args, **kwargs)


def _produce_codex(  # noqa: C901, PLR0911, PLR0913, PLR0915 - ordered gates and measured call seams
    config: RuntimeConfig,
    row: Mapping[str, Any],
    revisions: Sequence[Mapping[str, Any]],
    facts: Iterable[Mapping[str, Any]],
    *,
    now: float,
    stamp_text: str,
    model: Callable[..., tuple[str, str]],
    discarded: bool = False,
    tool_output: ToolOutput | None = None,
    read_lines: bool = False,
    admit_turn_stop: bool = False,
    admit_idle: bool | None = None,
    on_phase: Callable[[str], None] | None = None,
    record_withheld: str = "",
    read_agent_words: bool = False,
    goal_source_lookup: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    person_source_lookup: (
        Callable[[Sequence[LedgerEntry]], Sequence[Mapping[str, Any]]] | None
    ) = None,
    record_coverage_lookup: Callable[[], Mapping[str, Any]] | None = None,
    command_counts_lookup: Callable[[], Mapping[str, Any]] | None = None,
    helper_lines: Mapping[str, str] | None = None,
    helper_counts_lookup: Callable[[], Mapping[str, Any]] | None = None,
    final_source_lookup: FinalLookup | None = None,
    message_source_lookup: MessageLookup | None = None,
    settled_through: Any = None,
    open_call_lookup: Callable[[], float | None] | None = None,
    failures_only: bool = False,
    ci: Mapping[str, Any] | Callable[[], Mapping[str, Any] | None] | None = None,
    max_prompt_bytes: int | None = None,
    on_diagnostic: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[Assessment | None, str, bool]:
    """Run the qualified short-check steps with the Codex citation policy."""
    facts = codex_holds.mark_facts(config, list(facts))
    row = declared_sessions.model_row(row)
    capture = analyze_diagnostics.Capture(on_diagnostic)
    goal, lines, scope, withheld = _readable(
        config,
        row,
        revisions,
        now=now,
        discarded=discarded,
        read_lines=read_lines,
        admit_turn_stop=admit_turn_stop,
        admit_idle=admit_idle,
    )
    if withheld:
        return None, withheld, False
    if record_withheld:
        return None, record_withheld, False
    latest = revisions[-1]
    harness, sid = str(row.get("harness") or ""), str(row.get("sid") or "")
    tails = tool_output.tails if tool_output is not None and tool_output.destination else None
    admitted = tails is not None

    def ledger_of(found: list[Any]) -> tuple[tuple[LedgerEntry, ...], int]:
        return _ledger_and_superseded(
            found,
            harness,
            sid,
            tails,
            tool_output,
            read_agent_words,
            failures_only,
            window_start(latest),
            helper_lines=helper_lines,
        )

    ci_record, facts, early = _with_ci(
        ci, facts, harness, sid, ledger_of, (row, scope, window_start(latest))
    )
    if early:
        return None, early, False
    ledger, superseded = ledger_of(facts)
    uncut = ledger
    ledger, stopped, left_out, withheld = _ledger_to_read(
        ledger, row, scope, window_start(latest), facts=facts
    )
    if withheld:
        return None, withheld, False
    adopted = latest.get("goal_source") in PROMPT_SOURCES and asks_goal(goal)
    if person_source_lookup is not None:
        ledger = _restored_person_words(ledger, person_source_lookup(ledger), harness, sid)
    recovered_sources = (
        goal_source_lookup()
        if goal_source_lookup is not None and (adopted or has_line_requests(latest))
        else []
    )
    eligible = codex_holds.eligible_facts(facts)
    recovered_sources = codex_holds.eligible_facts(recovered_sources)
    source_facts = (
        _goal_source_candidates(row, eligible, recovered_sources) if adopted else eligible
    )
    request_sources = listed_request_sources(eligible, recovered_sources)
    source = (
        reading_goal_proof.adopted_prompt(
            latest, recovered_sources, harness, sid, observed=source_facts
        )
        if adopted
        else None
    )
    construction_started = capture.start()
    prompt, selected = build_prompt(
        ledger,
        goal=goal,
        lines=lines,
        # The press passes the reader's `settings.analyze_prompt_bytes`; the unasked lane keeps
        # the original bound.
        max_bytes=max_prompt_bytes or model_runners.OBSERVER_MODEL_MAX_PROMPT_BYTES,
        goal_words=source[1] if source else "",
        goal_fact=source[0] if source else "",
        scope=scope,
        final_lookup=final_source_lookup if read_agent_words else None,
        message_lookup=message_source_lookup,
        # The rule says the ledger lists failures only, which is true of a lane that admitted
        # tool reports; on a route that sent none (Codex) no failed entry exists to qualify.
        failures_only=failures_only and admitted,
        # The unasked lane asks for no lean (owner ruling, 2026-12-01): a lean is never a check.
        lean=not failures_only,
        measure=on_diagnostic is not None,
    )
    capture.prepared(prompt, selected.diagnostic, construction_started)
    if not selected.entries:
        return None, WITHHELD_LEDGER_EMPTY, False
    # The checks a grant would have sent are read from the facts; admitted, the
    # ledger carried them and `resolve` reads them there.
    unsent = () if admitted else facts
    selected = replace(
        selected,
        record_failed=_failed_on_record(unsent, harness, sid, window_start(latest)),
        checks_unsent=_has_unsent_reports(facts, harness, sid, ledger, admitted, failures_only),
        unlisted=_left_out(
            tool_output, facts, selected.entries, window_start(latest), until=stopped
        )
        if admitted and tool_output is not None
        else (),
    )
    measured = record_coverage_lookup() if record_coverage_lookup is not None else {}
    # A /goal has no prompt behind it to find, so a missing source is not a cut: only the
    # excerpt's own ellipsis says the stated condition was longer than the Goal field held.
    coverage = {
        "tail_truncated": measured.get("tail_truncated"),
        "tail_start": measured.get("tail_start"),
        "unlisted": len(selected.unlisted),
        "unread_checks": len(selected.unread_checks),
        "goal_source": (
            "typed"
            if not adopted
            else ("excerpt" if goal.endswith("\u2026") else "whole")
            if latest.get("goal_source") == SESSION_GOAL
            else "excerpt"
            if source is None
            else "whole"
            if selected.goal_whole or source[1] == goal
            else "unroomed"
        ),
    }
    coverage.update(_counted(command_counts_lookup))
    try:
        raw, status = model(prompt, output_cap_bytes=REPLY_CAP_BYTES)
    finally:
        capture.called(model)
    # A reply that reached the cap is the one a cut can explain. The exec layer
    # decodes with "replace" and strips, so a cut reply can come back a little
    # under the cap: the slack is a run of indentation, not a second budget.
    cut = len(raw.encode("utf-8", "replace")) >= REPLY_CAP_BYTES - REPLY_CUT_SLACK_BYTES
    failed = _call_failed(model, status)
    if failed is not None:
        return None, *failed
    if on_phase is not None:
        on_phase(PHASE_CHECKING)
    criteria = resolve(
        parse_reply(
            raw, constraints_for(selected.lines, claims=selected.asked_claims), salvage=cut
        ),
        selected,
        goal=goal,
        lines=selected.lines,
        detail_cap_chars=config.annotation_text_cap_chars,
        goal_cap_chars=config.annotation_goal_cap_chars,
        line_cap_chars=config.annotation_line_cap_chars,
        window_start=window_start(latest),
        scope=scope,
        line_requests=line_request_floors(latest, request_sources, harness, sid),
        helper_lines=helper_lines,
        recorded=recorded_from(facts, harness, sid, tool_output=tool_output),
        masked_values=tool_output.masked_values if tool_output is not None else (),
        scrub_partial=tool_output.masked_values_partial if tool_output is not None else False,
        open_call_at=(
            open_call_lookup()
            if open_call_lookup is not None
            and scope == SCOPE_MID_FLIGHT
            and end_kind(row) == "running"
            else None
        ),
        uncitable=uncitable_reader_words(
            facts,
            harness,
            sid,
            floor=_later_direction_floor(latest),
            settled_through=reading_records.settlement(row, settled_through),
        ),
        lean=not failures_only,
    )
    cutoff = cutoff_text(
        selected.entries,
        len(ledger),
        now,
        **left_out,
        coverage=coverage,
        window_start=window_start(latest),
        helpers=helper_counts_lookup() if helper_counts_lookup is not None else None,
    )
    # A `/goal` is stated in the session, with no prompt of the reader's behind it to go missing
    # (owner feedback, 2026-10-22): the note would name a prompt that never existed.
    cutoff += _goal_note(
        adopted=adopted and latest.get("goal_source") != SESSION_GOAL,
        source=source,
        goal=goal,
        whole=selected.goal_whole,
    )
    cutoff += "" if outcome_lines(latest) else NO_OUTCOME_LINES_NOTE
    cutoff += _FINAL_NOTES.get(selected.newest_final or "", "")
    cutoff += _unsent_checks_note(
        tool_output,
        facts,
        harness,
        sid,
        admitted,
        failures_only,
        sent_failure=any(row["type"] == TOOL_REPORT_TYPE for row in ledger),
        superseded=superseded,
        outside_window=_failures_left_out(uncut, ledger),
    )
    revision = latest.get("n")
    assessment: Assessment = {
        "revision_read": revision if isinstance(revision, int) and revision > 0 else 1,
        "read_at": now,
        "stamp": stamp_text,
        "cutoff": cutoff,
        "scope": scope,
        "scope_text": _scope_text(scope, row),
        "ended_at_read": records.norm_epoch(row.get("ended_at")) or None,
        "revision_read_at": records.norm_epoch(latest.get("at")) or None,
        "window_start": window_start(latest) or None,
        "evidence_through": _newest(facts, harness, sid, until=stopped),
        "criteria": criteria,
        "coverage": coverage,
    }
    if ci_record is not None:
        assessment["ci"] = dict(ci_record)
    if latest.get("goal_source") in PROMPT_SOURCES:
        assessment["goal_source"] = str(latest["goal_source"])
        assessment["goal_source_at"] = baseline_at(latest)
    _attach_verdict_check(assessment, row, facts, tool_output)
    return assessment, "", True
