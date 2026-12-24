"""One reader-requested reading of a session against the words they typed.

Over `config`, `records` and `model_runners`. Nothing here reaches a store, a
route or a collection: the caller hands in a published row, an annotation and
the observed facts, and gets back an assessment or a reason there is none.
This module runs one reading and calls the model. Its parts are beside it: the
fixed sentences, the record types, the job slot, the evidence ledger, the
prompt, the evidence rules and the reply's resolution in the `reading_*`
files, with `check_scopes`, `verdict_words`, `recorded_departures` and
`goal_verdict`.

The shape of a reading is the ruling it implements. The shape contract gives
a reading seven rules instead of a measured rubric, and the contract only holds
if the rules are structural rather than checked afterwards -- so **the model
here is a selector, not an author**. It is shown a numbered menu the code
built, and it returns tokens and integers. Every string that reaches the page
is one of three things: a constant the code owns, text the reader typed and
the code copied verbatim, or a sentence composed from counts and timestamps
the code measured. Exactly one field survives as model prose, `detail`, and it
renders only under a departure or unfinished work with a resolved citation.

That is why rules 3 and 7 cannot be violated rather than rarely violated. A
departure citing nothing is unrenderable because a citation is an index into a
list the code holds, so an invented one resolves to nothing and demotes. A
deliverable claim resting on nothing that demonstrates work and no account of
the agent's is unrenderable because the constraint is either never put to the
model, or demoted before it is published.

The numbering is bound the same way. `reading_prompt.build_prompt` returns a
`reading_records.Selection`, the handle for exactly the rows the model was shown, and
`reading_verdict.resolve` accepts nothing else: a caller handing it the whole ledger where the
selected slice belongs used to type-check, because both were sequences of the same entry, and every
citation then resolved against a row the model never saw.

Rule 4 is weaker and the docstring used to overstate it. **One model field
does reach the page**: `detail`. No model string is ever printed
as a *verdict* -- the verdict is a token the code maps to a sentence it owns
-- but prose can still state one, and a word list is a backstop rather than a
proof. `verdict_words.SUCCESS_WORDS` demotes a criterion that claims the work landed; it
cannot catch every phrasing, and saying otherwise would be the same overstated
claim the code exists to stop the model making.

See
[DEC-17](docs/design-reading-a-session.md#dec-17-the-shape-contract).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from . import (
    analyze_diagnostics,
    ci_read,
    claude_settings,
    declared_sessions,
    goal_verdict,
    model_runners,
    reading_ledger,
    reading_prompt,
    reading_records,
    reading_rules,
    reading_slot,
    reading_verdict,
    reading_wording,
    recorded_departures,
    records,
    rooted_path,
    supervise,
    transcript_lookup,
)
from .config import validate_claude_reading_model
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from .config import RuntimeConfig


def _readable(
    config: RuntimeConfig,
    row: Mapping[str, Any],
    revisions: Sequence[Mapping[str, Any]],
    *,
    now: float,
    discarded: bool = False,
    read_lines: bool = False,
    admit_turn_stop: bool = False,
    admit_idle: bool | None = None,
) -> tuple[str, tuple[str, ...], str, str]:
    """(goal, lines, scope, withheld). A withheld reason means stop here.

    Every check in this function is cheaper than the subprocess and comes
    before it, which is the whole point: a gate that answers after spending
    the reader's capacity has not held.

    `discarded` comes from the caller because this function is handed
    revisions rather than the entry that holds them, and a discard record has
    none of either. Checked first, so the reader is told which of the two
    empty states they are in rather than the wider one that happens also to
    be true (DRC-4565).

    `read_lines` False reads the goal alone, so a caller that never asked for
    the lines never sees one: item 12 of the ruling `MAX_OUTCOME_LINES`
    cites, held here rather
    than by every caller remembering to leave them out.
    """
    if discarded:
        return "", (), "", reading_wording.WITHHELD_DISCARDED
    if not revisions:
        return "", (), "", reading_wording.WITHHELD_NOTHING_TYPED
    latest = revisions[-1]
    goal = str(latest.get("goal") or "")
    lines = reading_records.outcome_lines(latest) if read_lines else ()
    if not goal.strip() and not lines:
        return "", (), "", reading_wording.WITHHELD_NOTHING_TYPED
    scope, withheld = reading_ledger.eligibility(
        row,
        latest_revision_at=reading_records.baseline_at(latest),
        now=now,
        settle_sec=config.reading_settle_sec,
        admit_turn_stop=admit_turn_stop,
        admit_idle=admit_idle,
    )
    return goal, lines, scope, withheld


# One argument per thing a press decides, each keyword-only and each asserted
# by a test; bundling them would hide which one a caller left at its default.
def record_withheld(context: Mapping[str, Any], harness: str, sid: str) -> str:
    """Why this session's observed record cannot be read against, or "".

    From `project_context.collect`'s `sources.work.unavailable`: a harness
    with no observed-record reader, or a reader whose transcript was not found. The
    first is `WITHHELD_NO_RECORD_READER`, the second `WITHHELD_RECORD_UNREAD`;
    neither is `WITHHELD_LEDGER_EMPTY`, which says the record was read.
    """
    sources = context.get("sources") if isinstance(context, dict) else None
    work = sources.get("work") if isinstance(sources, dict) else None
    unavailable = work.get("unavailable") if isinstance(work, dict) else None
    for row in unavailable if isinstance(unavailable, list) else ():
        if not isinstance(row, dict) or (row.get("harness"), row.get("sid")) != (harness, sid):
            continue
        if row.get("reason") == transcript_lookup.READER_UNAVAILABLE:
            return reading_wording.WITHHELD_NO_RECORD_READER
        return reading_wording.WITHHELD_RECORD_UNREAD
    return ""


def produce(  # noqa: C901, PLR0911, PLR0913, PLR0915 - ordered gates and measured call seams
    config: RuntimeConfig,
    row: Mapping[str, Any],
    revisions: Sequence[Mapping[str, Any]],
    facts: Iterable[Mapping[str, Any]],
    *,
    now: float,
    stamp_text: str,
    model: Callable[..., tuple[str, str]],
    discarded: bool = False,
    tool_output: reading_records.ToolOutput | None = None,
    read_lines: bool = False,
    admit_turn_stop: bool = False,
    admit_idle: bool | None = None,
    on_phase: Callable[[str], None] | None = None,
    record_withheld: str = "",
    read_agent_words: bool = False,
    goal_source_lookup: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    person_source_lookup: (
        Callable[[Sequence[reading_records.LedgerEntry]], Sequence[Mapping[str, Any]]] | None
    ) = None,
    record_coverage_lookup: Callable[[], Mapping[str, Any]] | None = None,
    command_counts_lookup: Callable[[], Mapping[str, Any]] | None = None,
    helper_lines: Mapping[str, str] | None = None,
    helper_counts_lookup: Callable[[], Mapping[str, Any]] | None = None,
    final_source_lookup: reading_records.FinalLookup | None = None,
    message_source_lookup: reading_records.MessageLookup | None = None,
    settled_through: Any = None,
    open_call_lookup: Callable[[], float | None] | None = None,
    failures_only: bool = False,
    ci: Mapping[str, Any] | Callable[[], Mapping[str, Any] | None] | None = None,
    max_prompt_bytes: int | None = None,
    on_diagnostic: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[reading_records.Assessment | None, str, bool]:
    """One reading, or the reason there is none. Returns (assessment, why, spent).

    Exactly one of the first two is set. `spent` says whether the reader's own
    capacity went, which is not the same question as whether a reading came
    back: a missing Codex CLI costs nothing, and a call that started and then
    failed has already cost them.

    Every refusal here happens BEFORE the subprocess. A gate that answers after
    spending the reader's capacity has not held.

    `tool_output` is the reading route's to give, and the unasked lane's under
    `failures_only`; every other caller leaves it `None`, which keeps checks off
    the prompt (item 10 of the ruling `build_ledger` cites). One with an empty
    destination keeps them off too, and the cutoff sentence then says they
    were not sent and why.

    `failures_only` is the unasked lane's alone: the ledger then lists a failed result and
    never a pass (`build_ledger`), and the cutoff says so.

    `read_lines` is the reading route's to give as well: every other caller,
    the unasked lane among them, reads the goal alone (item 12 of the ruling
    `MAX_OUTCOME_LINES` cites), so no outcome line reaches a reading nobody pressed for.

    `read_agent_words` is the reading route's alone in the same way: every other
    caller, the unasked lane among them, sends nothing the agent said
    (`build_ledger`).

    `admit_turn_stop` is the reading route's too, for `eligibility`'s reason.

    `final_source_lookup` is the reading route's, and honoured only with `read_agent_words`:
    it reads the newest recorded final reply from the exact source the press read, for the
    rows the prompt selected (`build_prompt`'s `final_lookup`). The unasked lane never
    sends agent messages, so it never reaches it.

    `settled_through` is the reading route's, read from the entry the press just settled: the row it
    holds can predate a Keep the same press made, and a direction kept a moment ago must not stand
    under a departure (`settled_reader_words`). Absent, the row's own is read.

    `open_call_lookup` is the reading route's, for the running-turn guard: when the newest call
    the transcript has no result for was made. Asked only of a running session. The idle press
    also reads mid-flight, but nothing is running there, so an unanswered call is an
    interruption and no call in flight excuses a departure; only work recorded after the words can.

    `ci` is the reading route's: the press's read of the bound pull request (`ci_read.read`), or a
    callable that makes it, which runs only here, after every refusal above it, so a press that is
    withheld launches nothing. Its checks join the facts as `ci_check` entries, listed whatever the
    tool-output grant says because GitHub said them and no session did, and the record is stored on
    the assessment.

    `on_phase` is a reading job's, told `PHASE_CHECKING` once a reply arrived
    and never otherwise, so a published phase is one that really happened.

    `record_withheld` is `record_withheld(...)`'s answer for this session: a
    record that was never read withholds before the ledger, since an empty
    ledger would say it was read and held nothing.
    """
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

    def ledger_of(found: list[Any]) -> tuple[tuple[reading_records.LedgerEntry, ...], int]:
        return _ledger_and_superseded(
            found,
            harness,
            sid,
            tails,
            tool_output,
            read_agent_words,
            failures_only,
            reading_records.window_start(latest),
            helper_lines=helper_lines,
        )

    ci_record, facts, early = _with_ci(
        ci, facts, harness, sid, ledger_of, (row, scope, reading_records.window_start(latest))
    )
    if early:
        return None, early, False
    ledger, superseded = ledger_of(facts)
    uncut = ledger
    ledger, stopped, left_out, withheld = _ledger_to_read(
        ledger, row, scope, reading_records.window_start(latest), facts=facts
    )
    if withheld:
        return None, withheld, False
    adopted = latest.get(
        "goal_source"
    ) in reading_records.PROMPT_SOURCES and reading_records.asks_goal(goal)
    if person_source_lookup is not None:
        ledger = _restored_person_words(ledger, person_source_lookup(ledger), harness, sid)
    recovered_sources = (
        goal_source_lookup()
        if goal_source_lookup is not None and (adopted or reading_ledger.has_line_requests(latest))
        else []
    )
    source_facts = _goal_source_candidates(row, facts, recovered_sources) if adopted else facts
    request_sources = reading_ledger.listed_request_sources(facts, recovered_sources)
    source = adopted_prompt(latest, source_facts, harness, sid) if adopted else None
    construction_started = capture.start()
    prompt, selected = reading_prompt.build_prompt(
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
        return None, reading_wording.WITHHELD_LEDGER_EMPTY, False
    # The checks a grant would have sent are read from the facts; admitted, the
    # ledger carried them and `resolve` reads them there.
    unsent = () if admitted else facts
    selected = replace(
        selected,
        record_failed=_failed_on_record(unsent, harness, sid, reading_records.window_start(latest)),
        checks_unsent=_has_unsent_reports(facts, harness, sid, ledger, admitted, failures_only),
        unlisted=_left_out(
            tool_output,
            facts,
            selected.entries,
            reading_records.window_start(latest),
            until=stopped,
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
            if latest.get("goal_source") == reading_records.SESSION_GOAL
            else "excerpt"
            if source is None
            else "whole"
            if selected.goal_whole or source[1] == goal
            else "unroomed"
        ),
    }
    coverage.update(reading_prompt._counted(command_counts_lookup))  # noqa: SLF001
    try:
        raw, status = model(prompt, output_cap_bytes=reading_records.REPLY_CAP_BYTES)
    finally:
        capture.called(model)
    # A reply that reached the cap is the one a cut can explain. The exec layer
    # decodes with "replace" and strips, so a cut reply can come back a little
    # under the cap: the slack is a run of indentation, not a second budget.
    cut = (
        len(raw.encode("utf-8", "replace"))
        >= reading_records.REPLY_CAP_BYTES - reading_records.REPLY_CUT_SLACK_BYTES
    )
    failed = _call_failed(model, status)
    if failed is not None:
        return None, *failed
    if on_phase is not None:
        on_phase(reading_slot.PHASE_CHECKING)
    criteria = reading_verdict.resolve(
        reading_verdict.parse_reply(
            raw,
            reading_records.constraints_for(selected.lines, claims=selected.asked_claims),
            salvage=cut,
        ),
        selected,
        goal=goal,
        lines=selected.lines,
        detail_cap_chars=config.annotation_text_cap_chars,
        goal_cap_chars=config.annotation_goal_cap_chars,
        line_cap_chars=config.annotation_line_cap_chars,
        window_start=reading_records.window_start(latest),
        scope=scope,
        line_requests=reading_ledger.line_request_floors(latest, request_sources, harness, sid),
        helper_lines=helper_lines,
        recorded=recorded_departures.recorded_from(facts, harness, sid, tool_output=tool_output),
        masked_values=tool_output.masked_values if tool_output is not None else (),
        scrub_partial=tool_output.masked_values_partial if tool_output is not None else False,
        open_call_at=(
            open_call_lookup()
            if open_call_lookup is not None
            and scope == reading_wording.SCOPE_MID_FLIGHT
            and reading_ledger.end_kind(row) == "running"
            else None
        ),
        uncitable=reading_rules.settled_reader_words(
            facts,
            harness,
            sid,
            floor=_later_direction_floor(latest),
            settled_through=reading_records.settlement(row, settled_through),
        ),
        lean=not failures_only,
    )
    cutoff = reading_prompt.cutoff_text(
        selected.entries,
        len(ledger),
        now,
        **left_out,
        coverage=coverage,
        window_start=reading_records.window_start(latest),
        helpers=helper_counts_lookup() if helper_counts_lookup is not None else None,
    )
    # A `/goal` is stated in the session, with no prompt of the reader's behind it to go missing
    # (owner feedback, 2026-10-22): the note would name a prompt that never existed.
    cutoff += _goal_note(
        adopted=adopted and latest.get("goal_source") != reading_records.SESSION_GOAL,
        source=source,
        goal=goal,
        whole=selected.goal_whole,
    )
    cutoff += "" if reading_records.outcome_lines(latest) else NO_OUTCOME_LINES_NOTE
    cutoff += _FINAL_NOTES.get(selected.newest_final or "", "")
    cutoff += _unsent_checks_note(
        tool_output,
        facts,
        harness,
        sid,
        admitted,
        failures_only,
        sent_failure=any(row["type"] == reading_records.TOOL_REPORT_TYPE for row in ledger),
        superseded=superseded,
        outside_window=_failures_left_out(uncut, ledger),
    )
    revision = latest.get("n")
    assessment: reading_records.Assessment = {
        "revision_read": revision if isinstance(revision, int) and revision > 0 else 1,
        "read_at": now,
        "stamp": stamp_text,
        "cutoff": cutoff,
        "scope": scope,
        "scope_text": _scope_text(scope, row),
        "ended_at_read": records.norm_epoch(row.get("ended_at")) or None,
        "revision_read_at": records.norm_epoch(latest.get("at")) or None,
        "window_start": reading_records.window_start(latest) or None,
        "evidence_through": _newest(facts, harness, sid, until=stopped),
        "criteria": criteria,
        "coverage": coverage,
    }
    if ci_record is not None:
        assessment["ci"] = dict(ci_record)
    if latest.get("goal_source") in reading_records.PROMPT_SOURCES:
        assessment["goal_source"] = str(latest["goal_source"])
        assessment["goal_source_at"] = reading_records.baseline_at(latest)
    _attach_verdict_check(assessment, row, facts, tool_output)
    return assessment, "", True


def _attach_verdict_check(
    assessment: reading_records.Assessment,
    row: Mapping[str, Any],
    facts: Sequence[Mapping[str, Any]],
    tool_output: reading_records.ToolOutput | None,
) -> None:
    """Add the test of the row's harness verdict, only where the row holds one."""
    goal = row.get("session_goal")
    if not isinstance(goal, dict) or "verdict" not in goal:
        return
    harness, sid = str(row.get("harness") or ""), str(row.get("sid") or "")
    checked = goal_verdict.check_goal_verdict(
        goal, recorded_departures.recorded_from(facts, harness, sid, tool_output=tool_output)
    )
    if checked is not None:
        assessment["goal_verdict"] = checked


def _left_out(
    tool_output: reading_records.ToolOutput,
    facts: Sequence[Mapping[str, Any]],
    carried: Sequence[reading_records.LedgerEntry],
    since: float,
    *,
    until: float | None = None,
) -> tuple[float, ...]:
    """When each pass or write the press read, and the prompt did not carry, arrived.

    Matched on (record id, title) against the facts the prompt carried, since
    one call can hold several checks and writes under one record id: a pass
    that arrived after the facts were published, or one the listing's cap or
    the byte bound left out, counts, and one the prompt carried never does.
    Inside the window only; one with no time (0) is counted, because it cannot
    be shown to be outside it.
    """
    ids = {entry["id"] for entry in carried}
    shown: set[tuple[str, str]] = set()
    for fact in facts:
        branch = fact.get("branch")
        fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
        if fact_id in ids and isinstance(branch, dict):
            shown.add((str(branch.get("record_id") or ""), str(fact.get("summary") or "")))
    return tuple(
        at
        for record_id, title, at in tool_output.passes_and_writes
        if (record_id, title) not in shown
        and (at <= 0 or (at >= since and (until is None or at <= until)))
    )


# The stop causes a long reading names in its own words, by the raw reason the stop carries.
# Spend-neutral sentences only: the stop may follow charged passes.
LONG_STOP_WITHHELD = {
    "context-changed": reading_wording.WITHHELD_LONG_CONTEXT_CHANGED,
    "intent-changed": reading_wording.WITHHELD_LONG_INTENT_CHANGED,
    "permission-changed": reading_wording.WITHHELD_LONG_PERMISSION_CHANGED,
    "model-calls-paused": reading_wording.WITHHELD_LONG_PERMISSION_CHANGED,
    "run-disabled": reading_wording.WITHHELD_LONG_PERMISSION_CHANGED,
    **dict.fromkeys(
        (
            "probe-failed",
            "header-unavailable",
            "identity-mismatch",
            "slot-unavailable",
            "marker-incomplete",
        ),
        reading_wording.WITHHELD_LONG_FAULT,
    ),
}

# The exec statuses that name their own cause, and whether each spent.
_STATUS_FAILURES = {
    "context-limit": (reading_wording.WITHHELD_CONTEXT_LIMIT, True),
    "context-small-window": (reading_wording.WITHHELD_CONTEXT_SMALL_WINDOW, False),
    "context-admission": (reading_wording.WITHHELD_CONTEXT_ADMISSION, False),
    "context-config": (reading_wording.WITHHELD_CONTEXT_CONFIG, False),
    "context-no-room": (reading_wording.WITHHELD_CONTEXT_NO_ROOM, False),
    "context-dynamic": (reading_wording.WITHHELD_CONTEXT_DYNAMIC, False),
    "context-compaction": (reading_wording.WITHHELD_CONTEXT_COMPACTION, False),
    "context-fallback": (reading_wording.WITHHELD_CONTEXT_FALLBACK, False),
    "context-config-after-reserve": (reading_wording.WITHHELD_CONTEXT_CHANGED, True),
    "settings-refused": (reading_wording.WITHHELD_SETTINGS_REFUSED, False),
    "unstopped": (reading_wording.WITHHELD_UNSTOPPED, True),
    "oversized": (reading_wording.WITHHELD_OVERSIZED, True),
    "closed": (reading_wording.WITHHELD_STOPPING, False),
    "cancelled": (reading_wording.WITHHELD_CANCELLED_UNSENT, False),
}


def _scope_text(scope: str, row: Mapping[str, Any]) -> str:
    """The scope sentence for a reading produced now, naming which stop it rested on."""
    stop = reading_ledger.observed_stop(row) if scope == reading_wording.SCOPE_LAST_TURN else None
    if stop is not None and stop[1] == reading_ledger.STOP_TRANSCRIPT:
        if str(row.get("harness") or "") == "codex":
            return reading_wording.SCOPE_TEXT_LAST_TURN_TRANSCRIPT_CODEX
        return reading_wording.SCOPE_TEXT_LAST_TURN_TRANSCRIPT
    if (
        scope == reading_wording.SCOPE_MID_FLIGHT
        and reading_ledger.end_kind(row) in reading_ledger.IDLE_PRESS_KINDS
    ):
        return reading_wording.SCOPE_TEXT_MID_FLIGHT_IDLE
    return reading_wording.SCOPE_TEXT[scope]


def _with_ci(
    ci: Any,
    facts: Iterable[Any],
    harness: str,
    sid: str,
    ledger_of: Callable[[list[Any]], tuple[tuple[reading_records.LedgerEntry, ...], int]],
    window: tuple[Mapping[str, Any], str, float],
) -> tuple[Any, list[Any], str]:
    """The CI record, the facts with its checks added, or why the press is withheld.

    A CI check is exempt from the window and the stop, so it cannot change whether the press is
    withheld for them; a lazy read is therefore not run until the other facts have passed those
    tests, and a press that is withheld launches nothing. `ledger_of` builds the ledger as the
    press does, so that early test reads the same entries the press will.
    """
    facts = list(facts)
    if callable(ci):
        _, _, _, early = _ledger_to_read(ledger_of(facts)[0], *window, facts=facts)
        if early:
            return None, facts, early
        ci = ci()
    return ci, [*facts, *ci_read.facts(ci, harness, sid)], ""


def _contradicts_end(
    row: Mapping[str, Any],
    end: float,
    ledger: tuple[reading_records.LedgerEntry, ...],
    facts: Iterable[Any] | None,
) -> bool:
    # An unsent command can still affect the local verdict. Check its result
    # time even when there is no grant to put it in the ledger.
    evidence: Iterable[Mapping[str, Any]] = ledger
    if facts is not None:
        harness, sid = str(row.get("harness")), str(row.get("sid"))
        evidence = (
            fact
            for fact in facts
            if reading_ledger._listed(fact, harness, sid, reports=True, said=True)  # noqa: SLF001
        )
    return any(
        entry.get("type") in {"user_message", reading_records.TOOL_REPORT_TYPE}
        and (reading_records.evidence_at(entry) or 0) > end
        for entry in evidence
    )


def _ledger_to_read(
    ledger: tuple[reading_records.LedgerEntry, ...],
    row: Mapping[str, Any],
    scope: str,
    opened: float,
    *,
    facts: Iterable[Any] | None = None,
) -> tuple[tuple[reading_records.LedgerEntry, ...], float | None, dict[str, int], str]:
    """The entries a press may number, the stop it read through, how many it
    left out and why, and why there are none when there are none."""
    left_out = {"earlier": 0, "untimed": 0, "after_stop": 0}
    # A resumed turn or a result still outstanding at the end contradicts a final
    # reading. Decline before any producer can reuse uncut facts for its verdict.
    end = (
        reading_records._number(row.get("ended_at"))  # noqa: SLF001
        if scope == reading_wording.SCOPE_FINAL
        else None
    )
    if end is not None and _contradicts_end(row, end, ledger, facts):
        return (), None, left_out, reading_wording.WITHHELD_MODEL_FAILED
    if not ledger:
        return ledger, None, left_out, reading_wording.WITHHELD_LEDGER_EMPTY
    # Owner, 2026-09-27 (DRC-4715): nothing from before the words, and nothing
    # with no time to place after them, is numbered, so nothing can cite it.
    # Here rather than in `build_ledger`, which is the page-parity contract.
    # Decided over the whole ledger, before the stop cut: that sentence says
    # nothing is after the words, which a turn the cut removed contradicts
    # (review F1).
    # A CI check is read at the press and is never in the window for want of anything to read, so
    # it does not stand in for a session that did nothing since the words.
    if all(
        reading_ledger._before_window(entry, opened)  # noqa: SLF001
        for entry in ledger
        if entry["type"] != reading_records.CI_CHECK_TYPE
    ):
        return (), None, left_out, reading_wording.WITHHELD_WINDOW_EMPTY
    # Through the last turn means through the observed stop. A resumed turn
    # whose state update lags leaves the row idle at the old stop while the
    # record moves on, and a later fact would then be read, and cited, as part
    # of a turn it was not in.
    stop = reading_ledger.observed_stop(row) if scope == reading_wording.SCOPE_LAST_TURN else None
    stopped = (stop[0] if stop else 0.0) if scope == reading_wording.SCOPE_LAST_TURN else None
    kept: list[reading_records.LedgerEntry] = []
    for entry in ledger:
        if reading_ledger._before_window(entry, opened):  # noqa: SLF001
            left_out[
                "untimed" if (reading_records.evidence_at(entry) or 0.0) <= 0 else "earlier"
            ] += 1
        elif (
            stopped is not None
            and (reading_records.evidence_at(entry) or 0) > stopped
            and entry["type"] != reading_records.CI_CHECK_TYPE
        ):
            # A CI check is the pull request's state at the press, never an event of the turn, so
            # the stop does not cut it; its commit tie (the head test) is what places it.
            left_out["after_stop"] += 1
        else:
            kept.append(entry)
    # Both ordinary and multi-prompt readings start here. Account for
    # arrivals after the stop before withholding unbound helper citations.
    if any(entry.get("subject") == reading_records.HELPER_SUBJECT for entry in kept):
        kept = [
            entry
            for entry in kept
            if entry.get("subject") != reading_records.HELPER_SUBJECT
            or reading_records.demonstrates_work(entry)
        ]
        if not any(entry["type"] != reading_records.CI_CHECK_TYPE for entry in kept):
            # The check could not produce a result, but the helper does name this session.
            return (), stopped, left_out, reading_wording.WITHHELD_MODEL_FAILED
    return (
        tuple(kept),
        stopped,
        left_out,
        ""
        if any(entry["type"] != reading_records.CI_CHECK_TYPE for entry in kept)
        else reading_wording.WITHHELD_AFTER_STOP,
    )


def _call_failed(model: Callable[..., tuple[str, str]], status: str) -> tuple[str, bool] | None:
    """Why the model call produced nothing, and whether it spent, or None for a reply."""
    if status == "unavailable":
        # Named for the CLI the page promised, never the other one: each model
        # says which sentence its own absence gets.
        return getattr(
            model, "unavailable_reason", None
        ) or reading_wording.WITHHELD_MODEL_UNAVAILABLE, False
    if status == "context-limit":
        # Claude Code's own account picks between the two context-limit sentences, and nothing
        # else: a model cannot borrow the smaller-next-press promise for any other failure.
        failure = getattr(model, "failure_reason", None)
        sized = callable(failure) and failure() == reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED
        return (
            reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED
            if sized
            else reading_wording.WITHHELD_CONTEXT_LIMIT
        ), True
    if status in _STATUS_FAILURES:
        return _STATUS_FAILURES[status]
    if status != "ok":
        failure = getattr(model, "failure_reason", None)
        reason = failure() if callable(failure) else ""
        kept = (
            reason in reading_wording.WITHHELD
            and reason != reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED
        )
        return (reason if kept else reading_wording.WITHHELD_MODEL_FAILED), True
    return None


def _newest(
    facts: Sequence[Any], harness: str, sid: str, *, until: float | None = None
) -> float | None:
    """The newest time on any fact naming this session, whatever the prompt carried.

    From the facts rather than the ledger, because the ledger leaves out a
    check the press had no grant to send, and that check was in the record
    when the reading ran: counting it later as new work would be false.

    `until` is a last-turn reading's stop. What came after it was not read as
    that turn, so it is new work since the reading rather than work it covered.
    """
    stamps = [
        at
        for fact in facts
        if isinstance(fact, dict)
        and fact.get("type") != reading_records.CI_CHECK_TYPE
        and isinstance(fact.get("source_session"), dict)
        and (fact["source_session"].get("harness"), fact["source_session"].get("sid"))
        == (harness, sid)
        and (at := reading_records.evidence_at(fact)) is not None
        and at > 0
        and (until is None or at <= until)
    ]
    return max(stamps, default=None)


def _failed_on_record(facts: Sequence[Any], harness: str, sid: str, window_start: float) -> bool:
    """Whether this session's facts hold a check whose latest run failed inside the
    window, sent or not: the record speaking against a `consistent` on no work."""
    return any(
        isinstance(fact, dict)
        and fact.get("type") == reading_records.TOOL_REPORT_TYPE
        and fact.get("source_session") == {"harness": harness, "sid": sid}
        and reading_rules._failed_in_window(fact, window_start)  # noqa: SLF001
        for fact in facts
    )


def _ledger_and_superseded(  # noqa: PLR0913 - the evidence admitted at this press
    facts: list[Mapping[str, Any]],
    harness: str,
    sid: str,
    tails: Mapping[str, str] | None,
    tool_output: reading_records.ToolOutput | None,
    read_agent_words: bool,
    failures_only: bool,
    window: float | None = None,
    *,
    helper_lines: Mapping[str, str] | None = None,
) -> tuple[tuple[reading_records.LedgerEntry, ...], int]:
    """`produce`'s ledger, and under `failures_only` how many failures a later pass left out."""
    args: dict[str, Any] = {
        "window_start": window,
        "tool_output": tails,
        "changed_after": tool_output.changed_after if tool_output is not None else frozenset(),
        "read_incomplete": tool_output.read_incomplete if tool_output is not None else frozenset(),
        "read_agent_words": read_agent_words,
    }
    if failures_only:
        return reading_ledger.failure_ledger(
            facts, harness, sid, cap_chars=reading_records.LEDGER_SUMMARY_CAP_CHARS, **args
        )
    ledger = reading_ledger.build_ledger(facts, harness, sid, helper_lines=helper_lines, **args)
    if tails is None:
        # With no destination only the helper's timing belongs in the window gate.
        ledger += tuple(
            reading_records.LedgerEntry(
                id="",
                type=reading_records.TOOL_REPORT_TYPE,
                subject=reading_records.HELPER_SUBJECT,
                at=float(fact["at"]),
                result_at=float(fact["result_at"]),
                by="",
                author="",
                summary="",
                source="",
                work=False,
            )
            for fact in facts
            if isinstance(fact, dict)
            and fact.get("subject") == reading_records.HELPER_SUBJECT
            and reading_ledger._listed(fact, harness, sid, reports=True, said=False)  # noqa: SLF001
            and redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
        )
    return ledger, 0


def _failures_left_out(
    uncut: Sequence[reading_records.LedgerEntry], kept: Sequence[reading_records.LedgerEntry]
) -> int:
    """How many failed checks the window or the stop cut from what the press read.

    Counted over the ledger as `_ledger_and_superseded` made it, before `_ledger_to_read` cut it,
    so a cutoff never says no failure was recorded about a failure the window merely did not
    reach.
    """
    sent = {row["id"] for row in kept}
    return sum(
        1
        for row in uncut
        if row["type"] == reading_records.TOOL_REPORT_TYPE and row["id"] not in sent
    )


def _unsent_checks_note(  # noqa: PLR0913, PLR0917 - each argument is one fact of the sentence
    tool_output: reading_records.ToolOutput | None,
    facts: Sequence[Any],
    harness: str,
    sid: str,
    admitted: bool,
    failures_only: bool,
    sent_failure: bool = True,
    superseded: int = 0,
    outside_window: int = 0,
) -> str:
    """The cutoff's sentence about the checks a reading was not shown, or none."""
    if admitted and failures_only:
        left_out = (
            ""
            if not superseded
            else (
                " A failed check was recorded and a later passing run superseded it."
                if superseded == 1
                else f" {superseded} failed checks were recorded and later passing runs"
                " superseded them."
            )
        )
        if outside_window:
            left_out += (
                " A failed check was recorded outside the window this check read."
                if outside_window == 1
                else f" {outside_window} failed checks were recorded outside the window this"
                " check read."
            )
        if not sent_failure:
            if superseded or outside_window:
                return left_out + " A check that passed is never sent."
            return (
                " No failed check or command was recorded, and a check that passed is never sent."
            )
        return (
            " Only the failed checks and commands this session recorded were sent, so a check"
            " that passed is not shown." + left_out
        )
    if tool_output is None or admitted or not _has_reports(facts, harness, sid):
        return ""
    if not tool_output.allowed:
        return (
            " The checks this session recorded were not sent, because tool output was not "
            "allowed when the reading ran."
        )
    return (
        " The checks this session recorded were not sent, because Compass cannot "
        f"name where {tool_output.label or 'the reading model'} would send them."
    )


def _has_unsent_reports(
    facts: Sequence[Any],
    harness: str,
    sid: str,
    ledger: Sequence[reading_records.LedgerEntry],
    admitted: bool,
    failures_only: bool,
) -> bool:
    """Whether a tool report the session recorded did not go to the model.

    Without a grant that is every report. Under `failures_only` it is each report the failed
    filter left out, which a claim of "no check found" must still read as unread rather than as
    absent.
    """
    if not admitted:
        return _has_reports(facts, harness, sid)
    if not failures_only:
        return False
    sent = {row["id"] for row in ledger}
    return any(
        isinstance(fact, dict)
        and fact.get("type") == reading_records.TOOL_REPORT_TYPE
        and fact.get("subject") != "launch"
        and isinstance(fact.get("source_session"), dict)
        and (fact["source_session"].get("harness"), fact["source_session"].get("sid"))
        == (harness, sid)
        and redaction_rows.safe_text(fact.get("fact_id"), 160).strip() not in sent
        for fact in facts
    )


def _has_reports(facts: Sequence[Any], harness: str, sid: str) -> bool:
    return any(
        isinstance(fact, dict)
        and fact.get("type") == reading_records.TOOL_REPORT_TYPE
        and isinstance(fact.get("source_session"), dict)
        and (fact["source_session"].get("harness"), fact["source_session"].get("sid"))
        == (harness, sid)
        for fact in facts
    )


class CodexReadingModel:
    """One bounded Codex call for a reading, over the shared sandboxed exec.

    Deliberately thin. Everything that makes the subprocess safe lives in
    `model_runners.codex_exec`, so a second lane cannot drift from the first one's
    sandboxing, and `CodexExecArgvTest` pins it for both.
    """

    unavailable_reason = reading_wording.WITHHELD_MODEL_UNAVAILABLE

    def failure_reason(self) -> str:
        """A failed Codex call: its stderr is discarded, so no cause is known."""
        return reading_wording.WITHHELD_CODEX_FAILED

    def __init__(
        self,
        config: RuntimeConfig,
        *,
        runner: Any = supervise.run,
        binary_resolver: Any = model_runners.codex_binary,
        on_spawn: Callable[[supervise.Group], None] | None = None,
    ) -> None:
        self.config = config
        self.runner = runner
        self.binary_resolver = binary_resolver
        # A reading job's seam: told the moment the CLI exists, which is when
        # it starts waiting on the provider and what DRC-4693 cancels.
        self.on_spawn = on_spawn

    def __call__(self, prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        """The model's reply and a status of `ok`, `unavailable` or `failed`."""
        return model_runners.codex_exec(
            self.config,
            prompt,
            output_cap_bytes=output_cap_bytes,
            runner=self.runner,
            binary_resolver=self.binary_resolver,
            on_spawn=self.on_spawn,
        )

    def available(self) -> bool:
        """A missing executable is known before reserving a reading attempt."""
        binary = self.binary_resolver("codex")
        return bool(binary and model_runners.rooted(binary))

    def settings_refusal(self) -> str:
        """`model_runners.SETTINGS_REFUSED` when this machine's set-up stops the call, or "".

        An unverified `CODEX_HOME`, or no owner-only folder to run in: asked before the charge,
        and said as its own reason, because Codex is installed and "not found" would be false.
        """
        return (
            model_runners.SETTINGS_REFUSED
            if model_runners.codex_refusal(self.config.state_dir)[0]
            else ""
        )


class ClaudeReadingModel:
    """One bounded Claude Code call for a reading (DRC-4650).

    As thin as `CodexReadingModel`, for its reason: everything that restricts
    the subprocess lives in `model_runners.claude_exec`, where `ClaudeExecTest`
    pins it. Whether this model may be offered at all is not its question;
    `reading_route` answers that from the gate before one is built.
    """

    unavailable_reason = reading_wording.WITHHELD_CLAUDE_UNAVAILABLE

    def __init__(
        self,
        config: RuntimeConfig,
        *,
        runner: Any = supervise.run,
        binary_resolver: Any = rooted_path.which,
        on_spawn: Callable[[supervise.Group], None] | None = None,
        analyze: bool = False,
    ) -> None:
        self.config = config
        self.analyze = analyze
        self.runner = runner
        self.binary_resolver = binary_resolver
        # A reading job's seam: told the moment the CLI exists, which is when
        # it starts waiting on the provider and what DRC-4693 cancels.
        self.on_spawn = on_spawn
        # The last call's diagnostic: closed labels and counts, never the CLI's words.
        self.diagnostic: dict[str, Any] | None = None
        self._prompt_bytes = 0

    def __call__(self, prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        """The reply/status, including an Analyze-only failed-CLI context hint."""
        self.diagnostic = None
        self._prompt_bytes = len(prompt.encode("utf-8", "replace"))
        raw, status = model_runners.claude_exec(
            self.config,
            prompt,
            output_cap_bytes=output_cap_bytes,
            runner=self.runner,
            binary_resolver=self.binary_resolver,
            on_spawn=self.on_spawn,
            on_diagnostic=self._diagnosed,
            analyze=self.analyze,
        )
        if self.analyze and status == "failed" and self._reported_context_limit():
            return "", "context-limit"
        return raw, status

    def settings_refusal(self) -> str:
        """`model_runners.SETTINGS_REFUSED` when the shared settings check refuses this lane, or "".

        Asked by `GuardedModel` before its charge, for goal find and the unasked lane. Analyze
        normally answers "" here: its admission names its own reason. Managed MCP refuses
        here too, because the CLI cannot start with strict MCP configuration.
        """
        if self.analyze and not claude_settings.managed_mcp_present():
            return ""
        refused = model_runners.claude_lane_refusal(self.config.claude_reading_model)
        return model_runners.SETTINGS_REFUSED if refused else ""

    def _reported_context_limit(self) -> bool:
        diagnostic = self.diagnostic or {}
        code = diagnostic.get("returncode")
        return (
            diagnostic.get("status") == "failed"
            and type(code) is int
            and code != 0
            and diagnostic.get("reason") == "context-limit"
        )

    def provenance(self) -> dict[str, Any]:
        """Describe this invocation's requested envelope, not a remote receipt."""
        return model_runners.claude_reading_provenance(self.config, analyze=self.analyze)

    def _diagnosed(self, diagnostic: dict[str, Any]) -> None:
        self.diagnostic = diagnostic

    @property
    def cli_failure(self) -> dict[str, Any] | None:
        """The closed copy of the last call's nonzero exit, or None (`analyze_diagnostics`)."""
        diagnostic = self.diagnostic or {}
        return analyze_diagnostics.cli_failure(
            {
                "reason": diagnostic.get("reason"),
                "source": diagnostic.get("reason_source"),
                "returncode": diagnostic.get("returncode"),
                "api_status": diagnostic.get("api_status"),
                "reported_tokens": diagnostic.get("reported_tokens"),
                "reported_limit": diagnostic.get("reported_limit"),
            }
            if diagnostic.get("status") == "failed"
            else None
        )

    def failure_reason(self) -> str:
        """Why the last call failed, as a withheld token (`claude_failure`)."""
        if self._reported_context_limit():
            failure = self.cli_failure or {}
            sized = failure.get("reported_limit") is not None and (
                analyze_diagnostics.sized_prompt_bytes(
                    self._prompt_bytes, failure["reported_tokens"], failure["reported_limit"]
                )
                is not None
            )
            return (
                reading_wording.WITHHELD_CONTEXT_LIMIT_SIZED
                if sized
                else reading_wording.WITHHELD_CONTEXT_LIMIT
            )
        return reading_wording.claude_failure(self.diagnostic)

    def available(self) -> bool:
        """A missing executable is known before reserving a reading attempt."""
        try:
            validate_claude_reading_model(self.config.claude_reading_model)
        except ValueError:
            return False
        binary = self.binary_resolver("claude")
        return bool(binary and model_runners.rooted(binary))


def prompt_copied(row: Mapping[str, Any], field: str) -> bool:
    """Whether the row's `field` ("instruction" or "first_prompt") quotes a copied correction.

    Adoption, the board's assignment and every other surface that presents that field as the
    reader's words read this one answer (DRC-4678); `nextPromptCopied` was the same rule.
    """
    entries = row.get(reading_records.COPIED_PROMPTS)
    return any(
        isinstance(entry, dict) and field in (entry.get(reading_records.QUOTED_AS) or ())
        for entry in (entries if isinstance(entries, list) else ())
    )


def _later_direction_floor(revision: Mapping[str, Any]) -> float | None:
    """When a message must be after to be a later direction of this revision's words.

    `annotation_prompts.direction_floor`'s rule for a saved goal, which is all a reading is read
    from: adopted words by their source time, typed words by when they were saved.
    """
    for name in ("goal_source_at", "goal_saved_at", "at"):
        stamp = reading_records.valid_prompt_time(revision.get(name))
        if stamp is not None:
            return stamp
    return None


# Said in the cutoff when an adopted goal could not be read whole (owner,
# 2026-10-04): the stored goal is the goal box's clip, and the model read only
# that. Composed by the code, never model prose.
GOAL_SOURCE_GONE = (
    " The prompt your goal came from could not be found in the record read, so only the goal "
    "box's words were read as the goal."
)
GOAL_SOURCE_UNROOMED = (
    " Your goal's whole prompt had no room in the reading, so only the goal box's words were "
    "read as the goal."
)
# Said in the cutoff when the revision read holds no outcome line, so a reader can tell a level
# resting on the goal's own end state from one resting on lines (owner, 2026-10-22). Keyed on the
# revision, not on what the press sent: a press that read the goal alone while lines were saved
# did not read "no lines". It names the goal and not the absent line, since noting an optional
# field that was not filled in tells a reader nothing (owner, 2026-10-23).
NO_OUTCOME_LINES_NOTE = " Read against your goal."
# Said in the cutoff when the newest final reply was not read whole (owner, 2026-10-05):
# the agent's newest message that the transcript records as ending its turn goes whole where
# its row fits, and otherwise its excerpt stands. Keyed by `Selection.newest_final`, and
# composed by the code, so the reply's words are never in it.
_FINAL_NOTES = {
    "unfit": " The agent's newest final reply was too long to read whole.",
    "unavailable": " The agent's newest final reply could not be read whole.",
}
# How far a fact's time may sit from the adopted source time and still be that
# prompt: the two are read from the same transcript record, so this only
# forgives a float's rounding, never a neighbouring message.
_SOURCE_AT_SLACK_SEC = 0.001


def _collapsed(text: str) -> str:
    return " ".join(text.split())


def _goal_note(*, adopted: bool, source: tuple[str, str] | None, goal: str, whole: bool) -> str:
    """The cutoff's sentence about an adopted goal the reading could not read whole, or ""."""
    if adopted and source is None:
        return GOAL_SOURCE_GONE
    if source is not None and not whole and _collapsed(source[1]) != _collapsed(goal):
        return GOAL_SOURCE_UNROOMED
    return ""


def _restored_person_words(
    ledger: Sequence[reading_records.LedgerEntry],
    sources: Sequence[Mapping[str, Any]],
    harness: str,
    sid: str,
) -> tuple[reading_records.LedgerEntry, ...]:
    """Words on existing person rows only; an unverifiable source keeps its title."""
    verified = reading_ledger.build_ledger(sources, harness, sid)
    matches: dict[tuple[str, float], set[str]] = {}
    for source in verified:
        if source["type"] == "user_message" and source["author"] == reading_records.AUTHOR_PERSON:
            matches.setdefault((source["id"], source["at"]), set()).add(source.get("words", ""))
    restored: list[reading_records.LedgerEntry] = []
    for original in ledger:
        row = original.copy()
        if row["type"] == "user_message" and row["author"] == reading_records.AUTHOR_PERSON:
            row.pop("words", None)
            candidates = matches.get((row["id"], row["at"]), set())
            if len(candidates) == 1 and (words := next(iter(candidates))):
                row["words"] = words
        restored.append(row)
    return tuple(restored)


def _goal_source_candidates(
    row: Mapping[str, Any],
    facts: Sequence[Mapping[str, Any]],
    looked_up: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    # The prefix may stop before a source already in the tail; distinct same-time
    # words must survive the merge so adopted_prompt can refuse ambiguity.
    copied = {
        str(item.get("fact_id"))
        for item in row.get(reading_records.COPIED_PROMPTS) or ()
        if isinstance(item, dict)
    }
    copied.update(
        str(fact.get("fact_id"))
        for fact in (*facts, *looked_up)
        if fact.get(reading_records.COPIED_FLAG) is True
    )
    candidates: dict[tuple[str, str], dict[str, Any]] = {}
    for fact in (*looked_up, *facts):
        fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160)
        words = redaction_rows.safe_text(
            fact.get(reading_records.WORDS_FIELD), reading_records.LEDGER_WORDS_CAP_CHARS
        )
        candidates[(fact_id, words)] = {
            **fact,
            **({reading_records.COPIED_FLAG: True} if fact_id in copied else {}),
        }
    return list(candidates.values())


def adopted_prompt(
    revision: Mapping[str, Any], facts: Iterable[Mapping[str, Any]], harness: str, sid: str
) -> tuple[str, str] | None:
    """The adopted goal's source prompt as (fact id, whole words), or None.

    The goal box keeps 1,000 characters of an adopted prompt, and on Claude Code
    the latest prompt only its first line, which measured dropping the
    instruction that mattered and keeping a plan file's preamble (the first
    drift replay run). A reading reads the prompt whole instead: the person's
    own `user_message` at the revision's source time, its `WORDS_FIELD` as the
    record carries it, up to `LEDGER_WORDS_CAP_CHARS`. Two at the same moment
    are told apart by which one the goal's words open; neither is guessed at.
    A copied correction is never the source (`author_of`). None when it
    cannot be found in the record read, and the reading then reads the clip.
    The ruling:
    [DEC-22](docs/design-reading-a-session.md#amended-2026-10-04-owner-an-adopted-goal-is-read-whole)
    """
    # A message another session sent is no message of the reader's, so none is looked for: one the
    # reader typed near the same moment must never stand in for it (#1354).
    if revision.get("goal_source") not in reading_records.PROMPT_SOURCES or revision.get(
        "goal_source"
    ) == (records.PROMPT_SENT):
        return None
    at = reading_records.valid_prompt_time(revision.get("goal_source_at"))
    if at is None:
        return None
    found: list[tuple[str, str]] = []
    for fact in facts:
        if not isinstance(fact, dict) or fact.get("type") != "user_message":
            continue
        if reading_records.author_of(fact) != reading_records.AUTHOR_PERSON:
            continue
        session = fact.get("source_session")
        if not isinstance(session, dict) or (session.get("harness"), session.get("sid")) != (
            harness,
            sid,
        ):
            continue
        stamp = reading_records.valid_prompt_time(fact.get("at"))
        if stamp is None or abs(stamp - at) > _SOURCE_AT_SLACK_SEC:
            continue
        fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
        words = redaction_rows.safe_text(
            fact.get(reading_records.WORDS_FIELD), reading_records.LEDGER_WORDS_CAP_CHARS
        ).strip()
        if fact_id and words:
            found.append((fact_id, words))
    if len(found) > 1:
        opening = _collapsed(str(revision.get("goal") or "")).rstrip("…").strip()[:40]
        found = [pair for pair in found if _collapsed(pair[1]).startswith(opening)]
    return found[0] if len(found) == 1 else None
