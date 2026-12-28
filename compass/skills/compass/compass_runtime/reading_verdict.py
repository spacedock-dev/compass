"""The model's reply, parsed and resolved into an assessment."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from . import (
    reading_ledger,
    reading_prompt,
    reading_records,
    reading_rules,
    reading_wording,
    recorded_departures,
    value_scrub,
    verdict_words,
)
from .redaction import patterns
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence


def parse_reply(
    raw: str, names: Sequence[str] = (reading_records.CONSTRAINT_GOAL,), *, salvage: bool = False
) -> dict[str, dict[str, Any]]:
    """One model reply, reduced to tokens and integers.

    Always returns every name asked. An unparseable, empty, non-JSON or
    wrong-shaped answer yields a constraint with no token and no citations,
    which becomes a criterion with no `result` key -- rule 2's fallback made
    structural, so there is no arm in which a bad reply becomes a verdict.
    `salvage` is the caller saying the reply reached the cap: only then, and
    only for a reply that opens as the object it was asked for, does it keep
    each answer that arrived whole (`_members`). Prose around an answer, or a
    draft before a final one, stays unreadable as it always was.

    Keys outside `{result, cites, detail, lean}` are dropped rather than carried:
    the four fields the model must not author are exactly the ones a reply
    could otherwise smuggle in. A `lean` is kept only as one of `LEAN_TOKENS`,
    and only as a key of its own, so a reply without one parses as it always did;
    `_resolve_one` decides whether it is published.
    """
    empty: dict[str, dict[str, Any]] = {
        name: {"token": "", "cites": (), "detail": ""} for name in names
    }
    text = raw.strip()
    if text.startswith("```"):
        # A fenced block is the common shape of an otherwise good reply, and
        # refusing it would demote a reading the model got right.
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        payload = (
            reading_prompt._members(text) if salvage and text.lstrip().startswith("{") else None  # noqa: SLF001
        )
    if not isinstance(payload, dict):
        return empty
    for name in names:
        row = payload.get(name)
        if not isinstance(row, dict):
            continue
        token = row.get("result")
        cites = row.get("cites")
        detail = row.get("detail")
        empty[name] = {
            # Case and surrounding space are forgiven here rather than at the
            # lookup, so a closed set stays a closed set: "Departure" losing
            # its verdict entirely is safe but silent, and silence reads as a
            # producer bug rather than as a suppressed departure.
            "token": token.strip().casefold() if isinstance(token, str) else "",
            "cites": _indices(cites),
            "detail": detail if isinstance(detail, str) else "",
        }
        lean = row.get("lean")
        lean = lean.strip().casefold() if isinstance(lean, str) else ""
        if lean in reading_records.LEAN_TOKENS:
            empty[name]["lean"] = lean
    return empty


def _indices(value: Any) -> tuple[int, ...]:
    """The citation indices in an untrusted reply: ints only, deduped, bounded.

    `isinstance(True, int)` is true, so a bool would resolve to entry 1 or 0
    rather than being refused. Duplicates are dropped in first-seen order
    because the page draws one row per citation, and three identical rows read
    as three corroborating observations.
    """
    if not isinstance(value, list):
        return ()
    seen: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item in seen:
            continue
        seen.append(item)
        if len(seen) >= reading_records.MAX_CITES:
            break
    return tuple(seen)


def _resolve_one(  # noqa: PLR0913 - each is one fact the evidence rules read
    row: Mapping[str, Any],
    by_index: Mapping[int, reading_records.LedgerEntry],
    *,
    name: str,
    clause: str,
    detail_cap_chars: int,
    window_start: float = 0.0,
    unread_failures: Sequence[reading_records.LedgerEntry] = (),
    failed_on_record: bool = False,
    line_text: str | None = None,
    latest_check_at: float = 0.0,
    checks_unread: bool = False,
    scope: str = reading_wording.SCOPE_LAST_TURN,
    requested_at: float | None = None,
    uncitable: frozenset[str] = frozenset(),
    recorded_write: bool = False,
    recorded_command: bool = False,
    settle_command: bool = False,
    masked_values: Collection[str] = (),
    scrub_partial: bool = False,
) -> reading_records.Criterion:
    """One constraint's criterion, with every server-side rule applied.

    `clause` is the constraint's text as the row publishes it, capped for
    display. `line_text` is the whole of it, which the rules read so nothing
    past the cap escapes them; it defaults to `clause`.

    Each demotion is one-way: a criterion only ever moves toward
    `not verifiable from available evidence`, never away from it, and never
    from nothing toward it.

    `recorded_command` re-reads a stored `WHY_RECORDED_COMMAND` row. `settle_command` is a fresh
    press: an outcome line's `departure` that cites a push the line forbids and that exited 0 is
    kept, on the matched pushes and the messages it cited, because item 8 would drop the pass
    ([DEC-17](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-forbidden-push-that-ran-carries-its-departure)).
    """
    result = reading_records._scoped_result(name, str(row.get("token") or ""), scope)  # noqa: SLF001
    # Only a model's own `unverifiable` may carry a lean: one a rule below demotes to it never does.
    own_unverifiable = result == reading_wording.RESULT_UNVERIFIABLE
    # Which rule took the verdict away, if one did. Set beside each demotion
    # below rather than inferred afterwards, because two of them leave the
    # criterion byte-identical to a model that said `unverifiable` itself.
    why = reading_wording.WHY_STANDS if result else reading_wording.WHY_UNREADABLE
    raw_cites = row.get("cites")
    # Deduped here as well as in `parse_reply`, because `resolve` is callable
    # with a hand-built dict and the page draws one row per citation: three
    # identical rows read as three corroborating observations.
    wanted: list[int] = []
    for value in raw_cites if isinstance(raw_cites, (tuple, list)) else ():
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if value in by_index and value not in wanted:
            wanted.append(value)
    # Rule 3: a departure or a consistent needs a citation that resolves. One
    # from before the window is refused the same way (DRC-4715): `produce`
    # never numbers one, so this holds only against a hand-built selection.
    cited = [
        by_index[value]
        for value in wanted[: reading_records.MAX_CITES]
        if reading_ledger._citable(by_index[value])  # noqa: SLF001
        and not reading_ledger._before_window(by_index[value], window_start)  # noqa: SLF001
        and reading_ledger.after_line_request(by_index[value], requested_at)
    ]
    cited = reading_rules._without_settled_words(result, cited, uncitable)  # noqa: SLF001
    if (
        result
        in (
            reading_wording.RESULT_DEPARTURE,
            reading_wording.RESULT_CONSISTENT,
            reading_wording.RESULT_UNSUPPORTED,
            reading_wording.RESULT_NOT_REACHED,
        )
        and not cited
    ):
        result = reading_wording.RESULT_UNVERIFIABLE
        why = reading_wording.WHY_UNCITED
    cited, pushes = recorded_departures._kept_for_a_forbidden_push(  # noqa: SLF001
        clause if line_text is None else line_text,
        cited,
        asked=settle_command
        and result == reading_wording.RESULT_DEPARTURE
        and reading_records.is_outcome_line(name),
    )
    recorded_command = recorded_command or bool(pushes)
    if result and result != reading_wording.RESULT_UNVERIFIABLE:
        cited, rests_on_nothing = reading_rules._evidence_rules(  # noqa: SLF001
            result,
            name,
            cited,
            window_start=window_start,
            unread_failures=unread_failures,
            failed_on_record=failed_on_record,
            line_text=clause if line_text is None else line_text,
            latest_check_at=latest_check_at,
            checks_unread=checks_unread,
            carried=tuple(by_index.values()),
            recorded_write=recorded_write,
            recorded_command=recorded_command,
        )
        if rests_on_nothing:
            result, why = reading_wording.RESULT_UNVERIFIABLE, rests_on_nothing
    why, raw_detail = recorded_departures._recorded_command_row(  # noqa: SLF001
        [push for push in pushes if any(push["id"] == kept["id"] for kept in cited)],
        standing=result == reading_wording.RESULT_DEPARTURE and why == reading_wording.WHY_STANDS,
        why=why,
        detail=row.get("detail"),
    )
    # Rule 4's backstop, on the untruncated prose, and only ever a demotion. It
    # never CREATES a result: a reply carrying no usable token keeps rule 2's
    # absence, and a verdict word in its prose must not turn that into a
    # finding.
    reported = [
        entry
        for entry in cited
        if reading_records.is_outcome_line(name)
        and result == reading_wording.RESULT_CONSISTENT
        and entry["type"] == reading_records.TOOL_REPORT_TYPE
        and reading_rules.check_supports(entry, reading_wording.RESULT_CONSISTENT, window_start)
    ]
    # A claims departure or `unsupported` quotes the agent's own success words
    # by its nature ("said the change works"), and neither says the work
    # landed, so the backstop reads only a claims `consistent` (review, PR C).
    recorded_done = (
        result == reading_wording.RESULT_CONSISTENT
        and bool(cited)
        and all(
            entry.get("subject") in (reading_records.PR_SUBJECT, reading_records.SKILL_SUBJECT)
            and reading_rules.check_supports(entry, reading_wording.RESULT_CONSISTENT, window_start)
            for entry in cited
        )
    )
    quoting = name == reading_records.CONSTRAINT_CLAIMS and result in (
        reading_wording.RESULT_DEPARTURE,
        reading_wording.RESULT_UNSUPPORTED,
    )
    if (
        result
        and result != reading_wording.RESULT_UNVERIFIABLE
        and raw_detail
        and not quoting
        and verdict_words._states_a_verdict(  # noqa: SLF001
            raw_detail,
            result,
            reported=bool(reported),
            earlier_failed=any(entry.get("earlier_failed") is True for entry in reported),
            recorded_done=recorded_done,
        )
    ):
        result, why = reading_wording.RESULT_UNVERIFIABLE, reading_wording.WHY_VERDICT_STATED
    # The values the calls masked come out before the shape filter runs, so a short
    # password the agent quoted is held as masked in the explanation as on its line.
    # Only the values that can be a credential: `true` from `CI=true` stays a word.
    values = value_scrub.explanation_values(masked_values)
    scrub = _with_small_words(
        raw_detail,
        value_scrub._base_scrub(raw_detail, values, prose=True),  # noqa: SLF001
        masked_values,
    )
    scrubbed = scrub.text
    shown = redaction_rows._base_text(scrubbed, detail_cap_chars)  # noqa: SLF001
    explained = value_scrub.finished(shown, raw_detail, values, prose=True)
    # A press that dropped masked values past its bound cannot say the explanation is clear of
    # them, and neither can a scrub that could not search them all (`value_scrub.scrub`), so the
    # prose is not stored: a fixed sentence saying so stands in, so the page shows why there is no
    # reason rather than an empty one, and a leaked value is never the cost.
    withheld = scrub_partial or not scrub.complete or not explained.complete
    detail = (SCRUB_WITHHELD_DETAIL if raw_detail else "") if withheld else explained.text
    if not withheld and detail and len(scrubbed) > len(shown):
        # A cut sentence loses its qualifier, and the qualifier is always last.
        # Say so rather than publishing half a claim as a whole one.
        detail = f"{detail}…"
    criterion: reading_records.Criterion = {
        "cites": tuple(entry["id"] for entry in cited),
        # Prose explains a cited departure or unfinished work; every other
        # explanation is the renderer's own constant.
        "detail": detail
        if result in (reading_wording.RESULT_DEPARTURE, reading_wording.RESULT_NOT_REACHED)
        else "",
        "clause": clause,
        "why": why,
    }
    if result:
        criterion["result"] = result
    return _lean_kept(_with_lean(criterion, row.get("lean") if own_unverifiable else None), name)


def _with_small_words(
    raw: str, scrub: value_scrub.Scrubbed, masked_values: Collection[str]
) -> value_scrub.Scrubbed:
    """`scrub` of an explanation, with a small word such as `with` out of a masked prompt shown.

    Kept only when the shape filter leaves the same text either way but for those words, each
    standing on its own. A passphrase typed without its spaces, or a cue such as `api_key=` before
    the word, would otherwise show text the full scrub hides:
    docs/design-redaction.md#small-words-in-an-explanation
    """
    small = value_scrub.explanation_small_words(masked_values)
    if not scrub.complete or not any(word in raw for word in small):
        return scrub
    shown = value_scrub._base_scrub(  # noqa: SLF001
        raw, value_scrub.explanation_values(masked_values), prose=True, skip=small
    )

    # Joined to the text before it, a word can be a password: `-pwith`, `MODE="with"`, `$with`.
    alone = re.compile(rf"(?<![^\s(])(?<!\S\()(['\"`]?)(?:{'|'.join(sorted(small))})\1")

    def without_small_words(text: str) -> str:
        # Uncut: each character can become a marker, and a cut would compare only the start.
        text = redaction_rows._base_text(  # noqa: SLF001
            text, len(text) * len(patterns.SECRET_MARKER)
        )
        return alone.sub(patterns.SECRET_MARKER, text)

    same = without_small_words(shown.text) == without_small_words(scrub.text)
    return shown if shown.complete and same else scrub


def _with_lean(criterion: reading_records.Criterion, lean: Any) -> reading_records.Criterion:
    """The criterion with the model's lean beside it, where the reply gave one of its two tokens."""
    if lean in reading_records.LEAN_TOKENS:
        criterion["lean"] = str(lean)
    return criterion


def _lean_kept(criterion: reading_records.Criterion, name: str) -> reading_records.Criterion:
    """The criterion with its lean only where the ruling allows one, and without it anywhere else.

    A lean stays beside a `not verifiable` result that stands as the model gave it (`WHY_STANDS`)
    on the goal or an outcome line, and that cites at least one entry. A row any rule demoted, a
    row citing nothing, a claims row, a `not reached` and a `goal_unclear` keep none: a lean is
    never a verdict and never names one (owner rulings, 2026-12-01 and 2026-12-02):
    docs/design-reading-a-session.md#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell
    `resolve` applies it again last, because a later guard may move a row off that result.
    """
    if "lean" not in criterion:
        return criterion
    if (
        criterion.get("lean") in reading_records.LEAN_TOKENS
        and criterion.get("result") == reading_wording.RESULT_UNVERIFIABLE
        and criterion.get("why") == reading_wording.WHY_STANDS
        and criterion.get("cites")
        and (name == reading_records.CONSTRAINT_GOAL or reading_records.is_outcome_line(name))
    ):
        return criterion
    kept = criterion.copy()
    del kept["lean"]
    return kept


def _numbered(selection: object) -> dict[int, reading_records.LedgerEntry]:
    """The menu numbering, from the one handle allowed to carry it.

    Typed on `object` so the check is reachable: `resolve` is documented as
    callable with hand-built replies, and a hand-built sequence where the
    selection belongs is exactly the caller that resolved citations against
    rows the model never saw. The annotation on `resolve` catches that caller
    under mypy; this catches the one that was not type-checked (decisions.md,
    DRC-4544 item 1).
    """
    if not isinstance(selection, reading_records.Selection):
        msg = "resolve needs the Selection build_prompt returned, not a bare sequence"
        raise TypeError(msg)
    return selection.by_index()


# What stands in for an explanation the scrub could not finish, or one the press dropped values for.
SCRUB_WITHHELD_DETAIL = (
    "The explanation is withheld because the values masked in this session could not all be "
    "scrubbed from it."
)


def resolve(  # noqa: PLR0913 - one keyword per fact the rules read, as `_resolve_one`
    parsed: Mapping[str, Mapping[str, Any]],
    selection: reading_records.Selection,
    *,
    goal: str,
    lines: Sequence[str] = (),
    detail_cap_chars: int,
    goal_cap_chars: int | None = None,
    line_cap_chars: int,
    window_start: float = 0.0,
    scope: str = reading_wording.SCOPE_LAST_TURN,
    line_requests: Mapping[str, float] | None = None,
    helper_lines: Mapping[str, str] | None = None,
    uncitable: frozenset[str] = frozenset(),
    recorded: recorded_departures.Recorded | None = None,
    open_call_at: float | None = None,
    masked_values: Collection[str] = (),
    scrub_partial: bool = False,
    lean: bool = True,
) -> dict[str, reading_records.Criterion]:
    """The model's tokens and indices, turned into what the page may render.

    The renderer applies the same rules again over the entries it actually
    holds, because the two can be looking at collections fetched seconds apart.

    Refuses anything but the `Selection` `build_prompt` returned; `_numbered`
    holds the check and says why it is a runtime one.

    One criterion per constraint: the goal, then each outcome line in order,
    each resolved on its own through the same rules (rule 6).

    `window_start` is where the evidence window opens: `window_start` of the
    revision read.

    `recorded` is what the record holds of writes and checks, whether or not the prompt
    carried them: it settles an outcome line a recorded write breaks and puts the check that
    covers a `consistent` line ahead of the agent's message (`_settled_by_record`).

    `lean` False publishes no lean at all: the unasked lane never asks for one, so one its reply
    volunteers is not kept either.
    """
    by_index = _numbered(selection)
    failed_on_record = selection.record_failed or any(
        reading_rules._failed_in_window(entry, window_start)  # noqa: SLF001
        for entry in (*selection.entries, *selection.unread_failures)
    )
    latest_check_at = max(
        (
            reading_records.evidence_at(entry) or 0.0
            for entry in (*selection.entries, *selection.unread_checks)
            if entry.get("subject") == reading_records.CHECK_SUBJECT
            and not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
        ),
        default=0.0,
    )
    by_id = {str(row["id"]): row for row in by_index.values()}
    # The recorded checks and writes the reading was shown, for the mid-flight guard.
    work = [
        entry
        for entry in (*selection.entries, *selection.unread_checks, *selection.unread_failures)
        if entry.get("type") == reading_records.TOOL_REPORT_TYPE
        and entry.get("subject") in (reading_records.CHECK_SUBJECT, reading_records.WRITE_SUBJECT)
    ]
    # What the record holds whether or not a grant sent it, for the not-reached guard: a write or
    # check shows the line's work under way though no prompt carried it, and nothing here is sent.
    held = [*work, *_recorded_work(recorded, window_start)] if recorded is not None else work
    texts = [line for line in lines if line.strip()]
    names = reading_records.constraints_for(texts, claims=selection.asked_claims)
    # The claims question has no words of the reader's to caption it; the
    # page names the row itself.
    clauses = dict(zip(names, (goal, *texts, ""), strict=False))
    out: dict[str, reading_records.Criterion] = {}

    def settled(name: str, criterion: reading_records.Criterion) -> reading_records.Criterion:
        requested = (
            (line_requests or {}).get(name) if reading_records.is_outcome_line(name) else None
        )
        return (
            reading_rules._settled_by_record(  # noqa: SLF001
                criterion,
                name,
                clauses[name],
                recorded,
                window_start=window_start,
                requested_at=requested,
                detail_cap_chars=detail_cap_chars,
            )
            if recorded is not None
            else criterion
        )

    # The refusal stands in place of every other answer: the model said it before the record,
    # so a line verdict beside it was given about words it had just found nothing to read against.
    # The other rows are published as not asked and never reach the record-settles-a-line guard, so
    # no departure survives a refused goal.
    refused = reading_records.asks_goal(goal) and (
        reading_records.result_for(
            reading_records.CONSTRAINT_GOAL,
            str((parsed.get(reading_records.CONSTRAINT_GOAL) or {}).get("token") or ""),
        )
        == reading_wording.RESULT_GOAL_UNCLEAR
    )
    for name in names:
        # Bounded and scrubbed like every other published string. It is the
        # reader's own text, but it arrives here as an argument and it was the
        # one published field that skipped `safe_text` -- unbounded, and
        # keeping a bidi override that sits immediately before the verdict and
        # reorders it.
        # The goal's clause keeps the goal's own cap (2026-10-27), so "What the analysis read"
        # quotes the goal it read rather than its first 240 characters.
        clause_cap = (
            goal_cap_chars
            if name == reading_records.CONSTRAINT_GOAL and goal_cap_chars is not None
            else line_cap_chars
            if reading_records.is_outcome_line(name)
            else detail_cap_chars
        )
        clause = redaction_rows.safe_text(clauses[name], clause_cap)
        if refused:
            # A line the prompt had no room for keeps saying so: "not asked" would hide that
            # the reader's words, not the refusal, kept it out.
            out[name] = {
                "cites": (),
                "detail": "",
                "clause": clause,
                "why": reading_wording.WHY_STANDS
                if name == reading_records.CONSTRAINT_GOAL
                else reading_wording.WHY_LINES_NO_ROOM
                if reading_records.is_outcome_line(name) and selection.lines_no_room
                else reading_wording.WHY_NOT_ASKED,
                "result": reading_wording.RESULT_GOAL_UNCLEAR
                if name == reading_records.CONSTRAINT_GOAL
                else reading_wording.RESULT_UNVERIFIABLE,
            }
            continue
        # Not asked is not answered. The constraint the prompt never posed has
        # no token to resolve, whatever the reply volunteered. The lines come
        # from the prompt, never re-derived: the header it used is the
        # question the model was asked.
        asked = (
            reading_records.asks_goal(goal)
            if name == reading_records.CONSTRAINT_GOAL
            else name == reading_records.CONSTRAINT_CLAIMS or selection.asked_output is True
        )
        if not asked:
            crowded = (
                reading_records.is_outcome_line(name)
                and bool(selection.unread_checks)
                and not any(reading_records.demonstrates_work(entry) for entry in selection.entries)
            )
            out[name] = settled(
                name,
                {
                    "result": reading_wording.RESULT_UNVERIFIABLE,
                    "cites": (),
                    "detail": "",
                    "clause": clause,
                    "why": (
                        reading_wording.WHY_LINES_NO_ROOM
                        if reading_records.is_outcome_line(name) and selection.lines_no_room
                        else reading_wording.WHY_CHECKS_NOT_READ
                        if crowded
                        else reading_wording.WHY_NOT_ASKED
                    ),
                },
            )
            continue
        running = reading_rules._while_running(  # noqa: SLF001
            _resolve_one(
                parsed.get(name) or {},
                {
                    i: e
                    for i, e in by_index.items()
                    if e.get("subject") != reading_records.HELPER_SUBJECT
                    or (
                        reading_records.is_outcome_line(name)
                        and (helper_lines or {}).get(e["id"]) == name
                    )
                },
                name=name,
                clause=clause,
                detail_cap_chars=detail_cap_chars,
                window_start=window_start,
                unread_failures=selection.unread_failures,
                failed_on_record=failed_on_record,
                line_text=clauses[name],
                latest_check_at=latest_check_at,
                checks_unread=selection.checks_unsent
                or bool(selection.unread_checks)
                or bool(selection.unlisted),
                scope=scope,
                requested_at=(line_requests or {}).get(name)
                if reading_records.is_outcome_line(name)
                else None,
                uncitable=uncitable,
                settle_command=True,
                masked_values=masked_values,
                scrub_partial=scrub_partial,
            ),
            name,
            by_id,
            scope=scope,
            work=work,
            open_call_at=open_call_at,
            line_text=clauses[name],
        )
        out[name] = settled(
            name,
            reading_rules._unfinished_shown(  # noqa: SLF001
                running,
                name,
                by_id,
                work=held,
                open_call_at=open_call_at,
                line_text=clauses[name],
            ),
        )
    # Last, over what the record settled: a covering pass it put ahead of the agent's message is
    # a citation the write guard reads, so the record's checks are looked up beside the menu's.
    known = {
        **{str(entry["id"]): entry for entry in (recorded.checks if recorded else ())},
        **by_id,
    }
    writes_at = [
        reading_records._number(entry.get("at")) or 0.0  # noqa: SLF001
        for entry in held
        if entry.get("subject") == reading_records.WRITE_SUBJECT
        and not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
    ]
    agent_messages = [
        entry
        for entry in selection.entries
        if entry["type"] == reading_records.AGENT_MESSAGE_TYPE
        and entry["author"] == reading_records.AUTHOR_AGENT
    ]
    newest_agent_id = (
        str(max(agent_messages, key=lambda entry: entry["at"])["id"]) if agent_messages else ""
    )
    for name, criterion in out.items():
        out[name] = reading_rules._consistent_on_words(  # noqa: SLF001
            reading_rules._departure_on_words(  # noqa: SLF001
                criterion,
                name,
                known,
                line_text=clauses[name],
                newest_agent_id=newest_agent_id,
                words_whole=selection.agent_words_whole,
            ),
            name,
            known,
            wrote=bool(writes_at),
            window_start=window_start,
            line_text=clauses[name],
            latest_write_at=max(writes_at, default=0.0),
        )
    reading_rules._goal_beside_lines(out, lines_asked=selection.asked_output is True)  # noqa: SLF001
    # Last, over every guard above: one that moved a row off the model's own `not verifiable`
    # takes its lean with it.
    for name, criterion in out.items():
        out[name] = _lean_kept(
            criterion if lean or "lean" not in criterion else {**criterion, "lean": ""}, name
        )
    return out


def _recorded_work(
    recorded: recorded_departures.Recorded, window_start: float
) -> list[reading_records.LedgerEntry]:
    """The record's writes and checks inside the window, in the shape `_bears_on` reads."""
    writes = [
        reading_records.LedgerEntry(
            id=write.id,
            type=reading_records.TOOL_REPORT_TYPE,
            by="agent",
            summary=write.path,
            at=write.at,
            author=reading_records.AUTHOR_AGENT,
            source="recorded write",
            subject=reading_records.WRITE_SUBJECT,
        )
        for write in recorded.writes
    ]
    return [
        entry
        for entry in (*writes, *recorded.checks)
        if not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
    ]
