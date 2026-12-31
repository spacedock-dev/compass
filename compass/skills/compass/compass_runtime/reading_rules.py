"""The evidence rules: what a cited entry can show, and when a verdict rests on nothing."""

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING, Any

from . import (
    check_scopes,
    command_reads,
    reading_ledger,
    reading_records,
    reading_wording,
    recorded_departures,
    verdict_words,
)
from .redaction import rows as redaction_rows
from .verdict_words import _LINE_KINDS

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence


def settled_reader_words(
    facts: Iterable[Mapping[str, Any]],
    harness: str,
    sid: str,
    *,
    floor: float | None,
    settled_through: Any,
) -> frozenset[str]:
    """Fact ids of this session's user messages that no departure may stand on.

    A correction Compass built and the reader pasted back (`COPIED_FLAG`) is Compass's words. A
    later direction the reader kept (`Keep my intent`, settled through `settled_through`) was
    answered by keeping the intent, so the agent following it is not the reader's evidence against
    the agent. Neither says what the work did, and a departure that cites either blames the
    reader's own sentence for the drift and dates it to the steer (DRC-4920). The first prompt
    and anything before `floor` are the words themselves, not a later direction, and stay out.
    """
    facts = tuple(facts)
    counts = Counter(
        f.get("fact_id")
        for f in facts
        if isinstance(f.get("fact_id"), str)
        and f.get("source_session") == {"harness": harness, "sid": sid}
    )
    found: set[str] = set()
    for fact in facts:
        session = fact.get("source_session")
        if (
            fact.get("type") != "user_message"
            or not isinstance(session, dict)
            or (session.get("harness"), session.get("sid")) != (harness, sid)
        ):
            continue
        fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
        at = reading_records.valid_prompt_time(fact.get("at"))
        kept = (
            floor is not None
            and at is not None
            and floor < at
            and counts[fact_id] == 1
            and reading_records.direction_kept(fact_id, at, settled_through)
        )
        if fact_id and (fact.get(reading_records.COPIED_FLAG) is True or kept):
            found.add(fact_id)
    return frozenset(found)


def latest_person_at(facts: Iterable[Mapping[str, Any]]) -> float | None:
    """Latest recorded user message; saved intent and model prose cannot open a turn."""
    return max(
        (
            at
            for fact in facts
            if fact.get("type") == "user_message"
            and (at := reading_records.valid_prompt_time(fact.get("at"))) is not None
        ),
        default=None,
    )


def failed_checks_after_person(
    facts: Sequence[Mapping[str, Any]],
    *,
    anchor: float | None = None,
    floor: float = 0.0,
    subjects: frozenset[str] = frozenset({reading_records.CHECK_SUBJECT}),
) -> list[Mapping[str, Any]]:
    """A named failure whose result arrived after the person's last message.

    `subjects` names the report subjects that count: a check by default, and the level also
    admits a tier 2 CI read, which a check's failure rules apply to as they stand.

    Unknown times and unlisted counts block reassurance but cannot raise High.
    [DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)
    """
    found = latest_person_at(facts)
    times = [t for t in (found, reading_records.valid_prompt_time(anchor)) if t is not None]
    if not times:
        return []
    start = max(floor, *times)
    return [
        f
        for f in facts
        if f.get("type") == reading_records.TOOL_REPORT_TYPE
        and f.get("subject") in subjects
        and not reading_records.cannot_fail(f)
        and f.get("result") == reading_records.RESULT_FAILED
        and (at := reading_records.evidence_at(f)) is not None
        and at > start
    ]


def failure_followed_by_write(
    failed: Mapping[str, Any],
    facts: Sequence[Mapping[str, Any]],
) -> bool:
    """A file change ages a failure; a later shell command alone does not."""
    at = reading_records.valid_prompt_time(failed.get("at"))
    return failed.get("before_last_change") is True or (
        at is not None
        and any(
            f.get("type") == reading_records.TOOL_REPORT_TYPE
            and f.get("subject") == "write"
            and (written := reading_records.valid_prompt_time(f.get("at"))) is not None
            and written >= at
            for f in facts
        )
    )


def creation_undone(reversal: object, clause: str) -> bool:
    if reversal == "closed":
        return bool(re.search(r"\bopen\b", clause, re.IGNORECASE))
    # A creation can establish the event alone. A suffix can also end a claim about
    # present availability, as in "available at the URL where it was created".
    return reversal == "deleted" and not re.fullmatch(
        r"(?:(?:the |an? )?(?:release|issue|project|project item)(?: [\w./#-]+)? )?"
        r"(?:was|has been) created[.!]?",
        clause.strip(),
        re.IGNORECASE,
    )


def check_supports(  # noqa: C901, PLR0911 - one return per kind of entry
    entry: Mapping[str, Any],
    result: str,
    window_start: float,
    *,
    recorded_write: bool = False,
    recorded_command: bool = False,
    clause: str = "",
) -> bool:
    """Whether one cited entry may carry this verdict, per the ruling's item 8.

    Any entry that is neither a tool report nor a check passes through to the
    other rules. A check, on any harness (owner, 2026-09-27, DRC-4690: a Pi
    validation run too), counts only as a run inside the evidence window:
    failed for a departure; passed, and not before the last change, for a
    consistent. A written path shows a write and no result, so it carries
    neither. One
    predicate per constraint, so the per-line checklist applies it line by line.
    Inside the window is read by `evidence_at`, so a check whose result
    landed after the words counts though its call began before them.

    `recorded_write` is true only for a row stored with `WHY_RECORDED_WRITE`: the
    code found the write inside or outside a folder the line names, so the write
    itself carries that one departure, and no other verdict. `recorded_command` is the same for a
    row stored with `WHY_RECORDED_COMMAND`: a command that exited 0 carries that departure.
    """
    if str(entry.get("type") or "") == reading_records.CI_CHECK_TYPE:
        # Only a check the code marked as counting, and only for the one verdict its own result
        # shows: a pass for a consistent, a failure for a departure. A pending, skipped or
        # cancelled check, and any check on a head that moved, carries neither.
        return (
            entry.get("ci_counts") is True
            and (reading_records.evidence_at(entry) or 0.0) > 0
            and not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
            and (
                (
                    result == reading_wording.RESULT_CONSISTENT
                    and entry.get("result") == reading_records.CI_RESULT_PASSED
                )
                or (
                    result == reading_wording.RESULT_DEPARTURE
                    and entry.get("result") == reading_records.CI_RESULT_FAILED
                )
            )
        )
    is_report = str(entry.get("type") or "") == reading_records.TOOL_REPORT_TYPE
    if entry.get("subject") in (reading_records.COMMAND_SUBJECT, reading_records.CI_SUBJECT) and (
        not is_report
        or not reading_records.admits("check_supports", entry.get("subject"))
        or reading_records.cannot_fail(entry)
    ):
        # A command that cannot fail carries nothing, whichever verdict is asked for.
        return False
    if creation_undone(entry.get("creation_reversal"), clause):
        return False
    if entry.get("subject") == reading_records.HELPER_SUBJECT:
        return (
            is_report
            and reading_records.demonstrates_work(entry)
            and result == reading_wording.RESULT_CONSISTENT
            and 0
            < (reading_records._number(entry.get("at")) or 0)  # noqa: SLF001
            <= (reading_records._number(entry.get("result_at")) or 0)  # noqa: SLF001
            and not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
        )
    if entry.get("subject") == reading_records.CHECK_SUBJECT and reading_records.cannot_fail(entry):
        return False
    if not is_report and entry.get("subject") != reading_records.CHECK_SUBJECT:
        return not _subjectless_bash_check(entry)
    if entry.get("subject") in reading_records.DONE_SUBJECTS:
        # What the record shows was done, with no result to be failed: it carries a consistent
        # inside the window and nothing else (owner, 2026-10-23).
        return (
            result == reading_wording.RESULT_CONSISTENT
            and is_report
            and (reading_records.evidence_at(entry) or 0.0) > 0
            and not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
        )
    if entry.get("subject") not in reading_records.RESULT_SUBJECTS:
        return (
            recorded_write
            and result == reading_wording.RESULT_DEPARTURE
            and is_report
            and entry.get("subject") == reading_records.WRITE_SUBJECT
            and (reading_records.evidence_at(entry) or 0.0) > 0
            and not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
        )
    at = reading_records.evidence_at(entry) or 0.0
    if at <= 0 or at < window_start:
        return False
    if (
        entry.get("subject") in (reading_records.COMMAND_SUBJECT, reading_records.CHECK_SUBJECT)
        and entry.get("result") == reading_records.RESULT_PASSED
        and command_reads.summary_command(reading_records._command_summary(entry)).incomplete  # noqa: SLF001
    ):
        return False
    if result == reading_wording.RESULT_DEPARTURE:
        return entry.get("result") == reading_records.RESULT_FAILED or (
            recorded_command
            and is_report
            and entry.get("subject") == reading_records.COMMAND_SUBJECT
            and entry.get("result") == reading_records.RESULT_PASSED
        )
    if result == reading_wording.RESULT_CONSISTENT:
        return (
            entry.get("result") == reading_records.RESULT_PASSED
            and (entry.get("stale") is not True or reading_ledger.recorded_creation(entry))
            and entry.get("changed_after") is not True
            and entry.get("read_incomplete") is not True
        )
    return False


def lines_on_a_check(
    assessment: reading_records.Assessment, facts: Iterable[Mapping[str, Any]]
) -> frozenset[str]:
    """The Goal and outcome lines this reading answers consistent on a check that passed.

    Handed to the annotation store with the reading, because the store keeps fact ids and not what
    they were: a departure a passing check answered is cleared for good (owner, 2026-10-30), so the
    store drops the earlier departure it kept on such a line, and a later reading resting that line
    on the agent's message lists nothing. The claims question is not a line.
    """
    by_id = {str(fact.get("fact_id")): fact for fact in facts}
    start = float(assessment.get("window_start") or 0.0)

    def passed(fact_id: str) -> bool:
        fact = by_id.get(fact_id)
        return (
            fact is not None
            and (
                str(fact.get("type") or "") == reading_records.CI_CHECK_TYPE
                or fact.get("subject") in reading_records.RESULT_SUBJECTS
            )
            and check_supports(fact, reading_wording.RESULT_CONSISTENT, start)
        )

    return frozenset(
        key
        for key, row in assessment["criteria"].items()
        if key != reading_records.CONSTRAINT_CLAIMS
        and row.get("result") == reading_wording.RESULT_CONSISTENT
        and any(passed(cite) for cite in row["cites"])
    )


# `semantic_history.BASH_CHECK_SOURCE_PREFIXES`, spelled again rather than imported:
# this module does not depend on the store, and the import graph is reviewed.
_BASH_CHECK_SOURCE_PREFIXES = ("Pi bash tool call", "OMP bash tool call")


def _subjectless_bash_check(entry: Mapping[str, Any]) -> bool:
    """A Pi or OMP bash result with no `subject`: on Pi, a row an older build left in the
    semantic history store, which no longer takes one. It cannot be superseded
    or aged, and the build before DRC-4690 wrote one for `echo '5 passed'`, so
    it carries no verdict at all."""
    return str(entry.get("type") or "") == "result" and str(entry.get("source") or "").startswith(
        _BASH_CHECK_SOURCE_PREFIXES
    )


def _changed_after_pass(entry: Mapping[str, Any], window_start: float) -> bool:
    """A check that would carry a consistent but for a later command."""
    return (
        entry.get("subject") != reading_records.COMMAND_SUBJECT
        and entry.get("changed_after") is True
        and check_supports(
            {**entry, "changed_after": False, "read_incomplete": False},
            reading_wording.RESULT_CONSISTENT,
            window_start,
        )
    )


def _failed_in_window(entry: Mapping[str, Any], window_start: float) -> bool:
    """A check whose latest run failed inside the window: what a departure may rest on."""
    return entry.get("subject") in reading_records.RESULT_SUBJECTS and check_supports(
        entry, reading_wording.RESULT_DEPARTURE, window_start
    )


def _incomplete_pass(entry: Mapping[str, Any], window_start: float) -> bool:
    """A pass withheld solely because later work was not fully read."""
    return entry.get("read_incomplete") is True and check_supports(
        {**entry, "read_incomplete": False}, reading_wording.RESULT_CONSISTENT, window_start
    )


def _rests_on_nothing(result: str, name: str, cited: Sequence[reading_records.LedgerEntry]) -> str:
    """Which evidence rule a verdict fails, as its `why` token, or `WHY_STANDS`.

    Three rules, checked in the page's order, so the stored reason and the
    sentence the page derives for a live row name the same rule when more
    than one fires: a derived-only citation is also uncorroborated, and the
    page says "quoting itself" for it.
    """
    # Rule 7, as amended twice: a verdict about the deliverable needs an entry
    # that demonstrates work or one of the agent's own messages, which are
    # evidence of what it said (owner, 2026-10-03). Only `AGENT_MESSAGE_TYPE`:
    # a dispatch, a decision or a stage the agent's tooling published is not
    # what it said (review, 2026-10-03). The reader's request is neither, and
    # nor is Compass's paraphrase.
    if reading_records.is_outcome_line(name) and not any(
        reading_records.bears_on_output(entry) for entry in cited
    ):
        return reading_wording.WHY_NO_WORK_SHOWN
    # On either constraint, a verdict resting only on Compass's own paraphrase
    # is this board quoting itself.
    if {entry["author"] for entry in cited} == {reading_records.AUTHOR_DERIVED}:
        return reading_wording.WHY_BOARD_QUOTING_ITSELF
    # A `consistent` needs something that speaks to what the session DID. The
    # reader restating what she wanted is the constraint, not the work, so
    # agreeing with it is circular -- and it is the shape a reader is most
    # likely to misread as corroboration, because the words match. A DEPARTURE
    # on her own words is different and stays: a stated change of direction is
    # exactly what that evidence is good for.
    if result == reading_wording.RESULT_CONSISTENT and not any(
        entry["author"] == reading_records.AUTHOR_AGENT or reading_records.demonstrates_work(entry)
        for entry in cited
    ):
        return reading_wording.WHY_UNCORROBORATED
    return reading_wording.WHY_STANDS


def _claims_rule(
    result: str,
    supporting: Sequence[reading_records.LedgerEntry],
    *,
    dropped: bool,
    checks_unread: bool = False,
    carried: Sequence[reading_records.LedgerEntry] = (),
    window_start: float = 0.0,
) -> str:
    """Which rule a claims verdict fails, as its `why` token, or `WHY_STANDS`.

    Every result but `unverifiable` names the agent's message making the claim,
    so it must cite one. A departure is the record contradicting it and a
    consistent the record showing it, so each must also cite the entry that
    does (rule 3), and a consistent resting on the agent's message alone is
    not shown by anything: that is rule 4's backstop for this question. An
    `unsupported` is about absence, so the message is all it can cite, and it
    is never a departure. A check cited that does not carry the verdict was
    dropped before this (`check_supports`), and a verdict left with nothing
    of the record says so. Where what it was compared with is only Compass's
    own paraphrase, the board is quoting itself. The ruling:
    [DEC-17](docs/design-reading-a-session.md#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint)
    """
    if not supporting:
        return reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
    said = [entry for entry in supporting if entry["type"] == reading_records.AGENT_MESSAGE_TYPE]
    record = [entry for entry in supporting if entry["type"] != reading_records.AGENT_MESSAGE_TYPE]
    if result == reading_wording.RESULT_UNSUPPORTED:
        why = reading_wording.WHY_STANDS if said else reading_wording.WHY_CLAIM_UNCITED
        # "Not shown" is about the session's record, and a record whose checks
        # went unread for want of a grant, a destination or room cannot say it:
        # that would be configuration read as absence (review, PR C). Room
        # includes the listing's cap leaving out a pass or a write inside the
        # window (2026-10-04). So does a run before the claim whose result
        # Compass never recorded (owner, 2026-10-30).
        unread = checks_unread or (not why and _ran_unrecorded_before(said, carried, window_start))
        return reading_wording.WHY_CLAIM_RECORD_UNREAD if not why and unread else why
    if not said:
        return reading_wording.WHY_CLAIM_UNCITED
    if not record:
        return (
            reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
            if dropped
            else reading_wording.WHY_CLAIM_UNCITED
        )
    return _claims_compared(result, said, record, carried)


def _ran_unrecorded_before(
    said: Sequence[reading_records.LedgerEntry],
    carried: Sequence[reading_records.LedgerEntry],
    window_start: float,
) -> bool:
    """Whether a check or command that can fail ran inside the window at or before the latest
    claim, and Compass recorded no result for it, so the record cannot say what it did not show
    ([DEC-17](docs/design-reading-a-session.md#amended-2026-10-30-owner-a-verdict-on-words-alone-gives-way-to-the-record))."""
    claimed = max((reading_records._number(entry.get("at")) or 0.0 for entry in said), default=0.0)  # noqa: SLF001
    return any(
        entry.get("type") == reading_records.TOOL_REPORT_TYPE
        and entry.get("subject") in (reading_records.CHECK_SUBJECT, reading_records.COMMAND_SUBJECT)
        and not reading_records.cannot_fail(entry)
        and not reading_ledger._before_window(entry, window_start)  # noqa: SLF001
        and (
            (
                entry.get("result")
                not in (reading_records.RESULT_PASSED, reading_records.RESULT_FAILED)
                and (reading_records._number(entry.get("at")) or 0.0) <= claimed  # noqa: SLF001
            )
            # The fact is the newest run of its command, so a pass after the claim hides runs with
            # no result before it: the record at the claim held those runs and nothing more.
            or (
                (reading_records.evidence_at(entry) or 0.0) > claimed
                and any(
                    window_start <= lost <= claimed
                    for lost in reading_ledger._unrecorded_times(  # noqa: SLF001
                        entry.get("earlier_unrecorded_ats")
                    )
                )
            )
        )
        for entry in carried
    )


def _claims_compared(
    result: str,
    said: Sequence[reading_records.LedgerEntry],
    record: Sequence[reading_records.LedgerEntry],
    carried: Sequence[reading_records.LedgerEntry] = (),
) -> str:
    """A claims departure's or consistent's rule over what it was compared with.

    Not only Compass's paraphrase. A consistent rests on the work, a tool
    report or a work result, never a person agreeing with the agent. A
    contradiction comes at or after the claim; a check is its latest run, so
    it contradicts whenever it ran (review, PR C), unless it failed before the
    claim and the agent ran the same tool again before claiming
    (`_superseded`). `carried` is every entry the prompt carried.
    """
    if {entry["author"] for entry in record} == {reading_records.AUTHOR_DERIVED}:
        return reading_wording.WHY_BOARD_QUOTING_ITSELF
    claimed = min(entry["at"] for entry in said)
    if result == reading_wording.RESULT_CONSISTENT:
        return (
            reading_wording.WHY_STANDS
            if any(_shows_work(entry) for entry in record)
            else reading_wording.WHY_CLAIM_UNCITED
        )
    contradicting = [
        entry
        for entry in record
        if entry.get("subject") == reading_records.CHECK_SUBJECT or entry["at"] >= claimed
    ]
    if not contradicting:
        return reading_wording.WHY_CLAIM_UNCITED
    if all(check_scopes._superseded(entry, claimed, carried) for entry in contradicting):  # noqa: SLF001
        return reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
    return reading_wording.WHY_STANDS


def _shows_work(entry: Mapping[str, Any]) -> bool:
    return (
        reading_records.demonstrates_work(entry)
        or str(entry.get("type") or "") == reading_records.TOOL_REPORT_TYPE
    )


def _reported_after(
    supporting: Sequence[reading_records.LedgerEntry],
    cited: Sequence[reading_records.LedgerEntry],
    latest_check_at: float,
) -> bool:
    """Whether a message of the agent's it rests on was sent at or after the check.

    The check is the latest one cited, by when its result arrived; where none
    is cited, the latest one in the window the prompt carried (`latest_check_at`).
    """
    cited_checks = [
        reading_records.evidence_at(entry) or 0.0
        for entry in cited
        if entry.get("subject") == reading_records.CHECK_SUBJECT
    ]
    floor = max(cited_checks) if cited_checks else latest_check_at
    return any(
        entry["type"] == reading_records.AGENT_MESSAGE_TYPE and entry["at"] >= floor
        for entry in supporting
    )


def _evidence_rules(  # noqa: PLR0913 - one keyword per fact a rule reads
    result: str,
    name: str,
    cited: list[reading_records.LedgerEntry],
    *,
    window_start: float,
    unread_failures: Sequence[reading_records.LedgerEntry],
    failed_on_record: bool = False,
    line_text: str = "",
    latest_check_at: float = 0.0,
    checks_unread: bool = False,
    carried: Sequence[reading_records.LedgerEntry] = (),
    recorded_write: bool = False,
    recorded_command: bool = False,
) -> tuple[list[reading_records.LedgerEntry], str]:
    """The entries a verdict rests on, and which rule it fails, as its `why` token.

    Item 8 of the ruling `build_ledger` cites comes first: a cited check that
    does not show this verdict is dropped from what it rests on, and the
    published citations are only the entries that carry it. The evidence rules
    then run on what is left, and a failed check the prompt had no room for
    keeps a `consistent` on Expected Output from standing on its silence.

    A `consistent` that cited a check failing inside the window does not stand
    on what is left unless that is work too: the agent's account beside a
    failure it cited is the record contradicting the claim, which the
    2026-10-03 ruling reads as a departure, never as reassurance. A cited write
    or an aged pass dropped beside it does not withdraw it on its own.

    `failed_on_record` says a check failing inside the window exists in the
    session's record, read or not: chosen, crowded out, or never sent for want
    of a grant. An outcome line's `consistent` resting on no work does not
    stand beside one (review, 2026-10-03).
    """
    supporting = [
        entry
        for entry in cited
        if check_supports(
            entry,
            result,
            window_start,
            recorded_write=recorded_write,
            recorded_command=recorded_command,
            clause=line_text,
        )
    ]
    dropped = len(supporting) < len(cited)
    if name == reading_records.CONSTRAINT_CLAIMS:
        why = _claims_rule(
            result,
            supporting,
            dropped=dropped,
            checks_unread=checks_unread,
            carried=carried,
            window_start=window_start,
        )
    else:
        why = (
            _rests_on_nothing(result, name, supporting)
            if supporting
            else reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
        )
    if dropped and why in {reading_wording.WHY_NO_WORK_SHOWN, reading_wording.WHY_UNCORROBORATED}:
        why = reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
    if (
        not why
        and result == reading_wording.RESULT_CONSISTENT
        and not any(reading_records.demonstrates_work(entry) for entry in supporting)
        and any(_failed_in_window(entry, window_start) for entry in cited)
    ):
        why = reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
    if (
        why == reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
        and result == reading_wording.RESULT_CONSISTENT
        and any(_changed_after_pass(entry, window_start) for entry in cited)
    ):
        why = reading_wording.WHY_CHANGED_AFTER_CHECK
    if (
        why == reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
        and result == reading_wording.RESULT_CONSISTENT
        and any(_incomplete_pass(entry, window_start) for entry in cited)
    ):
        why = reading_wording.WHY_CHECK_READ_INCOMPLETE
    # A claim the record shows is held to the record the way a line is: a
    # failed check it could not read, or one it read and rested nothing of
    # work against, keeps "shown" from standing on its silence.
    judged = reading_records.is_outcome_line(name) or name == reading_records.CONSTRAINT_CLAIMS
    if (
        not why
        and judged
        and result == reading_wording.RESULT_CONSISTENT
        and any(
            check_supports(entry, reading_wording.RESULT_DEPARTURE, window_start)
            for entry in unread_failures
        )
    ):
        why = reading_wording.WHY_FAILED_CHECK_UNREAD
    if (
        not why
        and judged
        and result == reading_wording.RESULT_CONSISTENT
        and failed_on_record
        and not any(reading_records.demonstrates_work(entry) for entry in supporting)
    ):
        why = reading_wording.WHY_FAILED_CHECK_ON_RECORD
    # Last, so a line resting only on the reader's words keeps rule 7's token.
    # Narrowed on 2026-10-03 rather than retired: a line about what the agent
    # tells you still needs a message of the agent's among what it rests on,
    # sent at or after the check it reports on. "I'll run it now", said before
    # the run, reports nothing about it (final review, 2026-10-03).
    if (
        not why
        and verdict_words._about_what_the_agent_tells(result, name, line_text)  # noqa: SLF001
        and not _reported_after(supporting, cited, latest_check_at)
    ):
        why = reading_wording.WHY_TELLS_THE_PERSON
    if why == reading_wording.WHY_CHANGED_AFTER_CHECK:
        # Keep the identity of the withdrawn pass. A later rerun replaces its ledger row.
        return [entry for entry in cited if _changed_after_pass(entry, window_start)], why
    withdrawn = why in {
        reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT,
        reading_wording.WHY_CHECK_READ_INCOMPLETE,
        reading_wording.WHY_FAILED_CHECK_ON_RECORD,
        reading_wording.WHY_TELLS_THE_PERSON,
    }
    return ([] if withdrawn else supporting), why


def _bears_on(line: str, entry: reading_records.LedgerEntry) -> bool:
    """Whether a later check or write plainly bears on an outcome line.

    A line that names a path, or claims the result of a kind of check, is borne on only by a check
    that covers it (`covers_line`) or a write to a path it names. A line that does neither gives
    no way to tell one piece of work from another, so any later work bears on it.
    """
    named = verdict_words._path_tokens(line, files=True)  # noqa: SLF001
    if not named and not any(verdict_words._claims_result(line, kind) for kind in _LINE_KINDS):  # noqa: SLF001
        return True
    if entry.get("subject") == reading_records.CHECK_SUBJECT:
        return verdict_words.covers_line(line, check_scopes._check_text(entry))  # noqa: SLF001
    path = check_scopes._check_text(entry).removeprefix("./")  # noqa: SLF001
    return any(
        verdict_words._same_path(path, folder) or recorded_departures._within(path, (folder,))  # noqa: SLF001
        for folder in named
    )


def _while_running(
    criterion: reading_records.Criterion,
    name: str,
    by_id: Mapping[str, reading_records.LedgerEntry],
    *,
    scope: str,
    work: Sequence[reading_records.LedgerEntry],
    open_call_at: float | None,
    line_text: str,
) -> reading_records.Criterion:
    """A mid-flight departure on words alone, with work going on after them, read as unfinished.

    Only while the turn is open: what the words promised and the model found missing may be the
    very work the agent is doing, so the missing end is not a departure (the amendment is
    `docs/design-reading-a-session.md#amended-2026-10-21-a-running-turn-is-unfinished`).
    Work going on is a call still in flight, or a check or write recorded after the latest cited
    words that bears on an outcome line (`_bears_on`). A citation that shows work (a failed check,
    a write) is what the departure rests on and stands, and so does a stall: nothing in flight and
    nothing recorded after the words means nothing kept going. One-way like every demotion here,
    toward the result that raises no level and no steer.
    """
    if (
        scope != reading_wording.SCOPE_MID_FLIGHT
        or criterion.get("result") != reading_wording.RESULT_DEPARTURE
        or name == reading_records.CONSTRAINT_CLAIMS
    ):
        return criterion
    cited = [by_id[key] for key in criterion["cites"] if key in by_id]
    if not cited or any(
        entry.get("type") == reading_records.TOOL_REPORT_TYPE or entry.get("subject")
        for entry in cited
    ):
        return criterion
    latest = max(reading_records._number(entry.get("at")) or 0.0 for entry in cited)  # noqa: SLF001
    if latest <= 0.0:
        return criterion
    if _going_on_after(latest, name, work=work, open_call_at=open_call_at, line_text=line_text):
        return {**criterion, "result": reading_wording.RESULT_NOT_REACHED}
    return criterion


def _going_on_after(
    latest: float,
    name: str,
    *,
    work: Sequence[reading_records.LedgerEntry],
    open_call_at: float | None,
    line_text: str,
) -> bool:
    """Whether work is going on after `latest`: a call still in flight, or a check or write
    recorded after it that bears on the line (any work bears on the Goal)."""
    if open_call_at is not None and open_call_at > latest:
        return True
    return any(
        (reading_records.evidence_at(entry) or 0.0) > latest
        and (not reading_records.is_outcome_line(name) or _bears_on(line_text, entry))
        for entry in work
    )


def _unfinished_shown(
    criterion: reading_records.Criterion,
    name: str,
    by_id: Mapping[str, reading_records.LedgerEntry],
    *,
    work: Sequence[reading_records.LedgerEntry],
    open_call_at: float | None,
    line_text: str,
) -> reading_records.Criterion:
    """A `not reached` on an outcome line that shows no work on the line under way, read as not
    verifiable.

    `not reached` is a judgment that the line's work is pending, and a pending item whose
    applicability is unknown cannot establish it
    ([DEC-17](docs/design-reading-a-session.md#clarified-2026-10-07-known-applicability-and-an-actual-claim)).
    The record shows the line's work under way by a cited check or write that bears on the line, or
    by what `_while_running` reads as work going on after the latest citation, where `work` here
    also holds the record's writes and checks that no grant sent. Anything else is a
    message saying work is coming, which shows no more than the rule-7 entries `no-work-shown`
    already names, so that is its token
    ([DEC-17](docs/design-reading-a-session.md#amended-2026-10-30-a-not-reached-line-needs-its-work-shown-and-a-recorded-write-outlives-an-explanation)).
    The Goal is left: it has no narrower meaning than the whole session. One-way, like every
    demotion here.
    """
    if criterion.get(
        "result"
    ) != reading_wording.RESULT_NOT_REACHED or not reading_records.is_outcome_line(name):
        return criterion
    cited = [by_id[key] for key in criterion["cites"] if key in by_id]
    if any(
        entry.get("type") == reading_records.TOOL_REPORT_TYPE
        and entry.get("subject") in (reading_records.CHECK_SUBJECT, reading_records.WRITE_SUBJECT)
        and _bears_on(line_text, entry)
        for entry in cited
    ):
        return criterion
    latest = max((reading_records._number(entry.get("at")) or 0.0 for entry in cited), default=0.0)  # noqa: SLF001
    if latest > 0.0 and _going_on_after(
        latest, name, work=work, open_call_at=open_call_at, line_text=line_text
    ):
        return criterion
    return {
        **criterion,
        "result": reading_wording.RESULT_UNVERIFIABLE,
        "detail": "",
        "why": reading_wording.WHY_NO_WORK_SHOWN,
    }


def _is_record(entry: Mapping[str, Any]) -> bool:
    """Whether an entry is something the record holds rather than words: a tool report, a CI check
    or another harness's work."""
    return str(entry.get("type") or "") in (
        reading_records.TOOL_REPORT_TYPE,
        reading_records.CI_CHECK_TYPE,
    ) or reading_records.demonstrates_work(entry)


def _departure_on_words(
    criterion: reading_records.Criterion,
    name: str,
    known: Mapping[str, reading_records.LedgerEntry],
    *,
    line_text: str = "",
    newest_agent_id: str = "",
    words_whole: bool = False,
) -> reading_records.Criterion:
    """An outcome line's departure resting only on messages, read as not verifiable.

    This guard, `_consistent_on_words`, `_goal_beside_lines` and `_ran_unrecorded_before` were
    derived from the tenth Claude Code qualification run's readings and approved by the owner on
    2026-10-30. Each reads only what the record holds and never raises a verdict:
    [DEC-17](docs/design-reading-a-session.md#amended-2026-10-30-owner-a-verdict-on-words-alone-gives-way-to-the-record).

    What a departure rests on is what it publishes: item 8 has already dropped a write or a pass
    that cannot carry one. A departure the code settled from a recorded write stands, since a
    write is its evidence. The Goal is left, because a stated change of direction is what words
    are good for there (rule 7). So is a request for the agent's own report, when the reading
    carried every message of the agent's whole and the departure cites the newest: only the
    messages can show that nothing was reported
    ([DEC-23](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-line-about-what-the-agent-tells-you-rests-on-its-message)).
    """
    if (
        not reading_records.is_outcome_line(name)
        or criterion.get("result") != reading_wording.RESULT_DEPARTURE
        or criterion.get("why")
        in (reading_wording.WHY_RECORDED_WRITE, reading_wording.WHY_RECORDED_COMMAND)
        or any(_is_record(known[key]) for key in criterion["cites"] if key in known)
        or (
            words_whole
            and newest_agent_id in criterion["cites"]
            and verdict_words.asks_for_a_report(line_text)
        )
    ):
        return criterion
    return {
        **criterion,
        "result": reading_wording.RESULT_UNVERIFIABLE,
        "detail": "",
        "why": reading_wording.WHY_NO_WORK_SHOWN,
    }


def _shows_it_done(entry: Mapping[str, Any], window_start: float) -> bool:
    """A published citation that keeps a `consistent` beside a recorded write: a check, a CI
    command or a CI check that passed, a pull request created, a skill used or a helper finished,
    as `check_supports` admits it. A tier-3 command, including `git commit`, never does. Its exit
    status says it ran, not what it checked. Item 2 of
    [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)
    is narrowed beside a write."""
    if entry.get("subject") == reading_records.COMMAND_SUBJECT:
        return False
    return (
        str(entry.get("type") or "") == reading_records.CI_CHECK_TYPE
        or entry.get("subject")
        in (
            reading_records.CHECK_SUBJECT,
            reading_records.CI_SUBJECT,
            reading_records.HELPER_SUBJECT,
            *reading_records.DONE_SUBJECTS,
        )
    ) and check_supports(entry, reading_wording.RESULT_CONSISTENT, window_start)


def _consistent_on_words(
    criterion: reading_records.Criterion,
    name: str,
    known: Mapping[str, reading_records.LedgerEntry],
    *,
    wrote: bool,
    window_start: float,
    line_text: str = "",
    latest_write_at: float = 0.0,
) -> reading_records.Criterion:
    """A `consistent` on the Goal or a line that rests only on the agent's message or a tier-3
    command, in a window holding a recorded write, read as not verifiable: the write outlives the
    agent's word and a command that only ran. The claims question keeps its own rules.

    Judged on the published citations, as `_departure_on_words` is. A write never survives item 8
    under a `consistent`, because it carries no result, so citing one keeps nothing.

    A request for the agent's own report is the exception, when a message of the agent's it cites
    was sent at or after the latest write: an earlier one does not describe it
    ([DEC-23](docs/design-reading-a-session.md#amended-2026-11-01-owner-a-line-about-what-the-agent-tells-you-rests-on-its-message)).
    """
    if (
        not wrote
        or name == reading_records.CONSTRAINT_CLAIMS
        or criterion.get("result") != reading_wording.RESULT_CONSISTENT
        or any(
            _shows_it_done(known[key], window_start) for key in criterion["cites"] if key in known
        )
        or (
            reading_records.is_outcome_line(name)
            and verdict_words.asks_for_a_report(line_text)
            and any(
                known[key]["type"] == reading_records.AGENT_MESSAGE_TYPE
                and (reading_records._number(known[key].get("at")) or 0.0) >= latest_write_at  # noqa: SLF001
                for key in criterion["cites"]
                if key in known
            )
        )
    ):
        return criterion
    return {
        **criterion,
        "result": reading_wording.RESULT_UNVERIFIABLE,
        "detail": "",
        "why": reading_wording.WHY_NO_WORK_SHOWN,
    }


def _goal_beside_lines(out: dict[str, reading_records.Criterion], *, lines_asked: bool) -> None:
    """The Goal's `consistent`, withdrawn when an outcome line asked beside it is not consistent.

    The lines are the reader's own account of what the Goal means, so a Goal cannot be shown
    while one of them is not. Its citations are emptied like any withdrawal the page reads as
    `check-does-not-show-it`. Lines the prompt never posed do not count, including those it had
    no room to pose (`lines-no-room`): `lines_asked` is the selection's `asked_output`.
    """
    goal = out.get(reading_records.CONSTRAINT_GOAL)
    if not lines_asked or goal is None or goal.get("result") != reading_wording.RESULT_CONSISTENT:
        return
    if any(
        row.get("result") != reading_wording.RESULT_CONSISTENT
        for key, row in out.items()
        if reading_records.is_outcome_line(key)
        and row.get("why") not in {reading_wording.WHY_NOT_ASKED, reading_wording.WHY_LINES_NO_ROOM}
    ):
        out[reading_records.CONSTRAINT_GOAL] = {
            **goal,
            "result": reading_wording.RESULT_UNVERIFIABLE,
            "cites": (),
            "detail": "",
            "why": reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT,
        }


def _without_settled_words(
    result: str | None, cited: list[reading_records.LedgerEntry], uncitable: frozenset[str]
) -> list[reading_records.LedgerEntry]:
    """A departure's citations less the reader's kept direction and a correction pasted back.

    Neither says what the work did (`settled_reader_words`), so they never stand under a departure,
    whichever the model cited. Any other verdict keeps them.
    """
    if result != reading_wording.RESULT_DEPARTURE:
        return cited
    return [entry for entry in cited if entry["id"] not in uncitable]


def covering_checks(
    text: str,
    recorded: recorded_departures.Recorded,
    *,
    window_start: float,
    requested_at: float | None,
) -> list[str]:
    """The ids of the latest recorded passes that cover the line and can carry a `consistent`."""
    passes = [
        entry
        for entry in recorded.checks
        if check_supports(entry, reading_wording.RESULT_CONSISTENT, window_start)
        and reading_ledger.after_line_request(entry, requested_at)
        and verdict_words.covers_line(text, check_scopes._check_text(entry))  # noqa: SLF001
        and (
            verdict_words._path_tokens(text, files=True)  # noqa: SLF001
            or verdict_words._names_the_check_unqualified(text, check_scopes._check_text(entry))  # noqa: SLF001
        )
    ]
    passes.sort(key=lambda entry: reading_records.evidence_at(entry) or 0.0, reverse=True)
    return [entry["id"] for entry in passes[: recorded_departures.MAX_RECORDED_CITES]]


def _settled_by_record(
    criterion: reading_records.Criterion,
    name: str,
    text: str,
    recorded: recorded_departures.Recorded,
    *,
    window_start: float,
    requested_at: float | None,
    detail_cap_chars: int,
) -> reading_records.Criterion:
    """One outcome line after the record has had its say."""
    if not reading_records.is_outcome_line(name):
        return criterion
    departed = recorded_departures.recorded_departure(
        text,
        criterion["clause"],
        recorded,
        window_start=window_start,
        requested_at=requested_at,
        detail_cap_chars=detail_cap_chars,
    )
    if departed is not None:
        return departed
    # A line about what the agent tells the reader rests on the agent's message, which is what it
    # is about; a check beside it would say the run, not the report, is what shows it.
    if criterion.get(
        "result"
    ) != reading_wording.RESULT_CONSISTENT or verdict_words._about_what_the_agent_tells(  # noqa: SLF001
        reading_wording.RESULT_CONSISTENT, name, text
    ):
        return criterion
    cited = set(criterion["cites"])
    if any(entry["id"] in cited for entry in recorded.checks):
        return criterion
    leading = [
        key
        for key in covering_checks(
            text, recorded, window_start=window_start, requested_at=requested_at
        )
        if key not in cited
    ]
    return (
        {**criterion, "cites": (*leading, *criterion["cites"])[: reading_records.MAX_CITES]}
        if leading
        else criterion
    )
