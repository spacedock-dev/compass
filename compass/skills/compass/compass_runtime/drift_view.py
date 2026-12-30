"""The Drift card's shape, derived the way the session page derives it (DRC-5102).

Several rules that decide what the card shows are applied only in the page: an unsettled later
direction demotes a departure to "can't tell", a result outside the shape contract is refused, and
an earlier departure stays in view beside a later row that does not answer it. A terminal that
printed only the server's published fields would show a departure the page holds back. This module
is the terminal's port of those rules, held to the page by `tests/test_drift_view.py` against
expected values the page wrote (`frontend/src/drift/terminalParity.test.ts`). It is not a second
opinion: when the page's rules change, the page's expected values change first and this follows.

It operates on the published JSON the page itself receives (the session row as `/api/data` publishes
it, the payload bits the page reads, and the focused context's body), and each function is named for
the page function it ports, so a reviewer can lay the two side by side. The page is taken as freshly
loaded, by the owner's ruling of 2026-11-06: no unsaved typing, the focused context's entries beside
the session record's newest page (which the page loads on opening a session, and which can hold a
message the context's bounded window does not) and no Show-more pages after it. It emits closed
tokens, ids, numbers and the reader's own words, never a sentence of the page's; the terminal words
its own output.

`derive` is the whole answer, including the level and the stale note, and `focused_context`
publishes it on the focused context as `sources.work.drift_views`.

The `shape_view` answer is the page's `readingShape` and `priorDepartures` with the model's draft
and numbering around them. The rules it keeps, by the shape contract
([DEC-17](docs/design-reading-a-session.md#dec-17-the-shape-contract)): a result outside the set, a
departure citing nothing the page holds and an outcome verdict on an output limit are demoted to
"not verifiable", which the ruling names as the safe direction. The later-direction demotion is
[DEC-16](docs/design-reading-a-session.md#what-is-detected-and-what-is-not): the page's open set is
the detected superset, and any one unsettled direction demotes.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Any, TypeGuard

from compass_runtime import declared_sessions

from . import (
    command_reads,
    drift_evidence,
    drift_steps,
    goal_verdict,
    levels,
    reading_records,
    reading_rules,
    reading_wording,
    records,
)

# The page's own reasons beside the producer's stored tokens. A page rule that lands on a producer
# token uses that token; the two the producer has no name for are spelt here.
WHY_MALFORMED = "malformed"
WHY_BASELINE_OPEN = "baseline-open"
# The producer's `unreadable` is the page's `malformed` sentence, so a stored one reads as that.
_STORED_AS_PAGE = {reading_wording.WHY_UNREADABLE: WHY_MALFORMED}

LIMIT_ROUTE = "route"
LIMIT_NOT_ASKED = "not-asked"
LIMIT_LINES_NO_ROOM = "lines-no-room"

_CLAIMS = reading_records.CONSTRAINT_CLAIMS
_MAX_NUMBER_SAFE = 2**53 - 1

_RESULTS = (
    reading_wording.RESULT_DEPARTURE,
    reading_wording.RESULT_CONSISTENT,
    reading_wording.RESULT_UNVERIFIABLE,
    reading_wording.RESULT_UNSUPPORTED,
    reading_wording.RESULT_NOT_REACHED,
    reading_wording.RESULT_GOAL_UNCLEAR,
)
_STORED_WHY = frozenset(token for token in reading_wording.WHY_TOKENS if token)


_RESULT_SUBJECTS = frozenset({"check", "command", "ci_command"})
_BASH_CHECK_SOURCES = ("Pi bash tool call", "OMP bash tool call")


def check_supports(  # noqa: C901, PLR0911 - one return per kind of entry, as the page's has
    entry: drift_evidence.Entry,
    result: str,
    window_start: float | None,
    *,
    recorded_write: bool = False,
    recorded_command: bool = False,
    clause: str = "",
) -> bool:
    """`checkSupports`: what a cited entry may carry, by what it is.

    A check carries a verdict only as a run whose result arrived in the window, failed for a
    departure, passed, not before the last change and with no changing command after it for a
    consistent. A written path shows a write and no result, so it carries neither, unless the
    producer stored the row as `recorded-write`. A command that exited 0 is the same under
    `recorded-command`.
    """
    if entry.type == "ci_check":
        at = drift_evidence._evidence_at(entry)  # noqa: SLF001
        return (
            entry.ci_counts
            and at is not None
            and at > 0
            and not drift_evidence._before_window(entry, window_start)  # noqa: SLF001
            and (
                (result == reading_wording.RESULT_CONSISTENT and entry.result == "passed")
                or (result == reading_wording.RESULT_DEPARTURE and entry.result == "failed")
            )
        )
    report = entry.type == "tool_report"
    if entry.subject in ("command", "ci_command") and (not report or entry.cannot_fail):
        return False
    if reading_rules.creation_undone(entry.creation_reversal, clause):
        return False
    if entry.subject == "helper":
        return (
            report
            and not entry.read_only
            and entry.work
            and result == reading_wording.RESULT_CONSISTENT
            and 0
            < (drift_evidence._number(entry.at) or 0)  # noqa: SLF001
            <= (drift_evidence._number(entry.result_at) or 0)  # noqa: SLF001
            and not drift_evidence._before_window(entry, window_start)  # noqa: SLF001
        )
    if entry.read_only or (entry.subject == "check" and entry.cannot_fail):
        return False
    if not report and entry.subject != "check":
        return not (entry.type == "result" and entry.source.startswith(_BASH_CHECK_SOURCES))
    if entry.subject in ("pr", "skill"):
        at = drift_evidence._evidence_at(entry)  # noqa: SLF001
        return (
            result == reading_wording.RESULT_CONSISTENT
            and at is not None
            and at > 0
            and not drift_evidence._before_window(entry, window_start)  # noqa: SLF001
        )
    if entry.subject not in _RESULT_SUBJECTS:
        at = drift_evidence._evidence_at(entry)  # noqa: SLF001
        return (
            recorded_write
            and result == reading_wording.RESULT_DEPARTURE
            and entry.subject == "write"
            and at is not None
            and at > 0
            and not drift_evidence._before_window(entry, window_start)  # noqa: SLF001
        )
    at = drift_evidence._evidence_at(entry)  # noqa: SLF001
    if at is None or at <= 0 or (window_start is not None and at < window_start):
        return False
    if (
        entry.subject in ("command", "check")
        and entry.result == "passed"
        and command_reads.summary_command(entry.summary).incomplete
    ):
        return False
    if result == reading_wording.RESULT_DEPARTURE:
        return entry.result == "failed" or (
            recorded_command and report and entry.subject == "command" and entry.result == "passed"
        )
    if result == reading_wording.RESULT_CONSISTENT:
        return (
            entry.result == "passed"
            and (not entry.before_last_change or entry.created_artifact)
            and not entry.changed_after
            and not entry.read_incomplete
        )
    return False


def _cited(
    raw: drift_evidence.Json, entries: list[drift_evidence.Entry]
) -> list[drift_evidence.Entry]:
    """Rule 3: a citation resolves only to an entry the page holds that has a type and a source."""
    by_id = {entry.id: entry for entry in entries}
    cites = drift_evidence._get(raw, "cites")  # noqa: SLF001
    found = (
        by_id.get(drift_evidence._str(cite))  # noqa: SLF001
        for cite in (cites if isinstance(cites, list) else [])
    )
    return [
        entry
        for entry in found
        if entry is not None
        and drift_evidence._strip(entry.type)  # noqa: SLF001
        and drift_evidence._strip(entry.source)  # noqa: SLF001
    ]


def _count_unloaded(raw: drift_evidence.Json, entries: list[drift_evidence.Entry]) -> int:
    held = {entry.id for entry in entries}
    cites = drift_evidence._get(raw, "cites")  # noqa: SLF001
    return len(
        {drift_evidence._str(cite) for cite in (cites if isinstance(cites, list) else [])}  # noqa: SLF001
        - held
        - {""}
    )


def _outcome_line(key: str) -> bool:
    if key == reading_records.CONSTRAINT_OUTPUT:
        return True
    if not key.startswith("line_") or not key[5:].isascii() or not key[5:].isdigit():
        return False
    digits = key[5:]
    return digits[0] != "0" and int(digits) <= drift_evidence._OUTCOME_LINES_MAX  # noqa: SLF001


@dataclasses.dataclass(frozen=True, slots=True)
class Criterion:
    """A row of the reading as the page draws it: the result after every rule, and what it rests
    on."""

    key: str
    clause: str
    clause_known: bool
    result: str
    why: str
    rests_on: str
    limit: str
    detail: str
    cited_ids: tuple[str, ...]
    unloaded: int
    has_record_entry: bool
    partial: bool = False
    # `reading_records.LEAN_TOKENS`, or "": which way a Can't tell row leans, never a verdict.
    lean: str = ""


def _lean_allowed(key: str, declared: str, stored: str, raw: drift_evidence.Json) -> bool:
    """`leanAllowed`: the lean `reading_verdict._lean_kept` keeps, on a row citing an entry."""
    lean, cites = drift_evidence._get(raw, "lean"), drift_evidence._get(raw, "cites")  # noqa: SLF001
    return (
        isinstance(lean, str)
        and lean in reading_records.LEAN_TOKENS
        and declared == reading_wording.RESULT_UNVERIFIABLE
        and not stored
        and isinstance(cites, list)
        and bool(cites)
        and (key == "goal" or (key != reading_records.CONSTRAINT_OUTPUT and _outcome_line(key)))
    )


def _keys_of(raw: drift_evidence.Json) -> list[str]:
    """`Object.keys(raw)` for a stored row: an array's keys are its indexes."""
    if isinstance(raw, dict):
        return list(raw)
    if isinstance(raw, list):
        return [str(i) for i in range(len(raw))]
    return []


def criterion(  # noqa: C901, PLR0912, PLR0913, PLR0915 - one arm per rule, as the page's `criterion` has
    key: str,
    clause: str,
    raw: drift_evidence.Json,
    entries: list[drift_evidence.Entry],
    *,
    limit: bool,
    unsettled: bool,
    window_start: float | None = None,
    scope: str = "",
    request_at: float | None = None,
) -> Criterion:
    """`criterion`: one stored row held to the shape contract, by rule number.

    The result is demoted to "not verifiable" by the first rule it fails, which the ruling names as
    the safe direction. A departure is demoted too under an output limit, which is stricter than the
    letter of rule 5 and the direction the ruling calls safe.
    """
    is_object = isinstance(raw, (dict, list))
    declared = drift_evidence._text(drift_evidence._get(raw, "result")) if is_object else ""  # noqa: SLF001
    cited = [
        entry
        for entry in _cited(raw, entries)
        if not drift_evidence._before_window(entry, window_start)  # noqa: SLF001
        and (request_at is None or (drift_evidence._number(entry.at) or 0) > request_at)  # noqa: SLF001
        and (declared != reading_wording.RESULT_DEPARTURE or not entry.codex_held)
    ]
    stored = drift_evidence._text(drift_evidence._get(raw, "why")) if is_object else ""  # noqa: SLF001
    limit_text = LIMIT_ROUTE if limit else ""
    claims = key == _CLAIMS
    # `unsupported` is the claims row's alone; anywhere else it is a result outside the row's set.
    known = [
        name
        for name in _RESULTS
        if (
            name != reading_wording.RESULT_NOT_REACHED
            if claims
            else name != reading_wording.RESULT_UNSUPPORTED
        )
        and (name != reading_wording.RESULT_GOAL_UNCLEAR or key == "goal")
    ]
    result = declared if declared in known else reading_wording.RESULT_UNVERIFIABLE
    why = "" if result == declared else WHY_MALFORMED
    if result == reading_wording.RESULT_NOT_REACHED and scope not in ("last-turn", "mid-flight"):
        result = reading_wording.RESULT_UNVERIFIABLE
        why = WHY_MALFORMED
    refused = result == reading_wording.RESULT_GOAL_UNCLEAR
    unverifiable = reading_wording.RESULT_UNVERIFIABLE
    if result != unverifiable and not refused and not cited:
        result, why = unverifiable, reading_wording.WHY_UNCITED
    if result != unverifiable and not refused and limit:
        result, why = unverifiable, ""
    if result != unverifiable and not refused and unsettled and not claims:
        result, why = unverifiable, WHY_BASELINE_OPEN
    if is_object and any(name not in reading_records.CRITERION_KEYS for name in _keys_of(raw)):
        result, why = unverifiable, WHY_MALFORMED
    # A lean the producer could not have kept is a row this build cannot read, as the store says.
    if isinstance(raw, dict) and "lean" in raw and not _lean_allowed(key, declared, stored, raw):
        result, why = unverifiable, WHY_MALFORMED
    if stored and stored not in _STORED_WHY:
        result, why = unverifiable, WHY_MALFORMED
    if result == reading_wording.RESULT_GOAL_UNCLEAR:
        return Criterion(
            key=key,
            clause=clause,
            clause_known=bool(clause),
            result=result,
            why="",
            rests_on="",
            limit="",
            detail="",
            cited_ids=(),
            unloaded=0,
            has_record_entry=False,
        )
    if _outcome_line(key):
        cited = [
            dataclasses.replace(entry, work=True)
            if entry.subject == "helper" and entry.helper_line == key
            else entry
            for entry in cited
        ]
    dropped_check = False
    failed_cited = False
    if result != unverifiable:
        failed_cited = any(
            entry.subject in _RESULT_SUBJECTS
            and check_supports(entry, reading_wording.RESULT_DEPARTURE, window_start)
            for entry in cited
        )
        incomplete_pass = result == reading_wording.RESULT_CONSISTENT and any(
            entry.read_incomplete
            and check_supports(
                dataclasses.replace(entry, read_incomplete=False), result, window_start
            )
            for entry in cited
        )
        supporting = [
            entry
            for entry in cited
            if check_supports(
                entry,
                result,
                window_start,
                recorded_write=stored == reading_wording.WHY_RECORDED_WRITE,
                recorded_command=stored == reading_wording.WHY_RECORDED_COMMAND,
                clause=clause,
            )
        ]
        dropped_check = len(supporting) < len(cited)
        cited = supporting
        if not cited:
            result = unverifiable
            why = (
                reading_wording.WHY_CHECK_READ_INCOMPLETE
                if incomplete_pass
                else reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
            )
    claim_said = (
        [entry for entry in cited if drift_evidence._agent_message(entry)] if claims else []  # noqa: SLF001
    )
    claim_record = (
        [entry for entry in cited if not drift_evidence._agent_message(entry)] if claims else []  # noqa: SLF001
    )
    if claims and result != unverifiable:
        token = ""
        unsupported = result == reading_wording.RESULT_UNSUPPORTED
        if not claim_said:
            token = reading_wording.WHY_CLAIM_UNCITED
        elif not unsupported and not claim_record:
            token = (
                reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
                if dropped_check
                else reading_wording.WHY_CLAIM_UNCITED
            )
        elif not unsupported and all(
            drift_evidence._author(entry) == "derived"  # noqa: SLF001
            for entry in claim_record
        ):
            token = reading_wording.WHY_BOARD_QUOTING_ITSELF
        elif (
            result == reading_wording.RESULT_CONSISTENT
            and not any(
                drift_evidence._demonstrates_work(entry) or entry.type == "tool_report"  # noqa: SLF001
                for entry in claim_record
            )
        ) or (
            result == reading_wording.RESULT_DEPARTURE
            and not any(
                entry.subject == "check"
                or (drift_evidence._number(entry.at) or 0)  # noqa: SLF001
                >= min(drift_evidence._number(said.at) or 0 for said in claim_said)  # noqa: SLF001
                for entry in claim_record
            )
        ):
            token = reading_wording.WHY_CLAIM_UNCITED
        if token:
            result, why = unverifiable, token
    shows = [entry for entry in cited if drift_evidence._demonstrates_work(entry)]  # noqa: SLF001
    authors = [drift_evidence._author(entry) for entry in cited]  # noqa: SLF001
    derived_only = bool(authors) and all(name == "derived" for name in authors)
    agent_said = any(drift_evidence._agent_message(entry) for entry in cited)  # noqa: SLF001
    if _outcome_line(key) and result != unverifiable and not shows and not agent_said:
        result = unverifiable
        why = (
            reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
            if dropped_check
            else reading_wording.WHY_NO_WORK_SHOWN
        )
    if result != unverifiable and derived_only:
        result, why = unverifiable, reading_wording.WHY_BOARD_QUOTING_ITSELF
    if result == reading_wording.RESULT_CONSISTENT and not any(
        drift_evidence._author(entry) == "agent" or drift_evidence._demonstrates_work(entry)  # noqa: SLF001
        for entry in cited
    ):
        result = unverifiable
        why = (
            reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
            if dropped_check
            else reading_wording.WHY_UNCORROBORATED
        )
    if result == reading_wording.RESULT_CONSISTENT and failed_cited and not shows:
        result, why = unverifiable, reading_wording.WHY_CHECK_DOES_NOT_SHOW_IT
    if (
        result == reading_wording.RESULT_CONSISTENT
        and (_outcome_line(key) or claims)
        and not shows
        and any(
            entry.subject in _RESULT_SUBJECTS
            and check_supports(entry, reading_wording.RESULT_DEPARTURE, window_start)
            for entry in entries
        )
    ):
        result = unverifiable
        why = (
            reading_wording.WHY_FAILED_CHECK_UNREAD
            if stored == reading_wording.WHY_FAILED_CHECK_UNREAD
            else reading_wording.WHY_FAILED_CHECK_ON_RECORD
        )
    if result == unverifiable and not why and not limit_text and stored in _STORED_WHY:
        if stored in {reading_wording.WHY_NOT_ASKED, reading_wording.WHY_LINES_NO_ROOM}:
            limit_text = (
                LIMIT_LINES_NO_ROOM
                if stored == reading_wording.WHY_LINES_NO_ROOM
                else LIMIT_NOT_ASKED
            )
        else:
            why = _STORED_AS_PAGE.get(stored, stored)
    tool = None
    if result == reading_wording.RESULT_CONSISTENT:
        tool = next((e for e in cited if e.type == "tool_report" or e.subject == "check"), None)
    accounts = (
        [entry for entry in cited if drift_evidence._author(entry) == "agent"]  # noqa: SLF001
        if result == reading_wording.RESULT_CONSISTENT and tool is None
        else []
    )
    said = next((entry for entry in accounts if drift_evidence._agent_message(entry)), None) or (  # noqa: SLF001
        accounts[0] if accounts else None
    )
    if tool is not None:
        rests_on = "tool"
    elif said is not None and all(drift_evidence._agent_message(entry) for entry in accounts):  # noqa: SLF001
        rests_on = "message"
    elif said is not None:
        rests_on = "agent"
    else:
        rests_on = ""
    # Only beside the model's own Can't tell that no rule here qualified: no reason of the page's
    # and no unsettled later direction, which may mean the reading is about an outdated goal. A
    # harness limit does not hide it (owner rulings, 2026-12-01 and 2026-12-02, `_lean_kept`).
    lean = (
        str(drift_evidence._get(raw, "lean"))  # noqa: SLF001
        if result == unverifiable
        and not why
        and not unsettled
        and _lean_allowed(key, declared, stored, raw)
        else ""
    )
    return Criterion(
        key=key,
        lean=lean,
        clause="" if claims else clause,
        clause_known=not claims and bool(clause),
        result=result,
        why=why,
        rests_on=rests_on,
        limit=limit_text,
        detail=(
            drift_evidence._text(drift_evidence._get(raw, "detail"))  # noqa: SLF001
            if result in (reading_wording.RESULT_DEPARTURE, reading_wording.RESULT_NOT_REACHED)
            else ""
        ),
        cited_ids=() if limit_text else tuple(entry.id for entry in cited),
        unloaded=_count_unloaded(raw, entries),
        has_record_entry=claims and result != unverifiable and bool(claim_record),
    )


def result_state(row: Criterion) -> str:  # noqa: PLR0911
    """`resultState`: the line's state, as the card draws it."""
    if row.key == _CLAIMS:
        if row.result == reading_wording.RESULT_DEPARTURE:
            return "departs"
        if row.result == reading_wording.RESULT_UNSUPPORTED:
            return "unshown"
        if row.result == reading_wording.RESULT_CONSISTENT and row.has_record_entry:
            return "consistent"
        return "cant-tell"
    if row.result == reading_wording.RESULT_DEPARTURE:
        return "departs"
    if row.result == reading_wording.RESULT_NOT_REACHED:
        return "not-reached"
    if row.result == reading_wording.RESULT_CONSISTENT and row.rests_on:
        return "consistent"
    return "cant-tell"


# --- the stored reading's closed parts ------------------------------------------------------------


def _safe_integer(value: drift_evidence.Json) -> TypeGuard[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return (isinstance(value, int) or value.is_integer()) and abs(value) <= _MAX_NUMBER_SAFE


def reading_coverage(raw: drift_evidence.Json) -> dict[str, drift_evidence.Json] | None:  # noqa: PLR0911
    """`readingCoverage`: what the press read, or null for a record this build cannot read."""
    if not drift_evidence._is_record(raw) or any(  # noqa: SLF001
        key not in raw for key in reading_records.COVERAGE_KEYS
    ):
        return None
    expected = len(reading_records.COVERAGE_KEYS)
    for pair in reading_records.COVERAGE_PAIRS:
        if not any(key in raw for key in pair):
            continue
        total, subset = (raw.get(key) for key in pair)
        if not _safe_integer(total) or not _safe_integer(subset) or not 0 <= subset <= total:
            return None
        expected += len(pair)
    if (
        expected > len(reading_records.COVERAGE_KEYS)
        and raw.get(reading_records.COMMANDS_FLOOR_KEY) is True
    ):
        expected += 1
    if len(raw) != expected:
        return None
    truncated = raw["tail_truncated"]
    if truncated is not None and not isinstance(truncated, bool):
        return None
    start = raw["tail_start"]
    if start is not None and (
        isinstance(start, bool)
        or not isinstance(start, (int, float))
        or not math.isfinite(start)
        or start <= 0
        or start > drift_evidence._UNIX_MAX  # noqa: SLF001
    ):
        return None
    if any(not _safe_integer(raw[key]) or raw[key] < 0 for key in ("unlisted", "unread_checks")):
        return None
    return raw if raw["goal_source"] in reading_records.COVERAGE_GOAL_SOURCES else None


def reading_goal_verdict(raw: drift_evidence.Json) -> dict[str, drift_evidence.Json] | None:  # noqa: PLR0911  # noqa: PLR0911
    """`readingGoalVerdict`: the harness's goal verdict and Compass's test of it, or null."""
    if not drift_evidence._is_record(raw) or any(  # noqa: SLF001
        key not in raw for key in goal_verdict.GOAL_VERDICT_KEYS
    ):
        return None
    extra = [key for key in raw if key not in goal_verdict.GOAL_VERDICT_KEYS]
    removal = [key for key in extra if key in goal_verdict.GOAL_VERDICT_REMOVAL_KEYS]
    quoted = [key for key in extra if key in goal_verdict.GOAL_VERDICT_QUOTED_KEYS]
    if len(removal) + len(quoted) != len(extra):
        return None
    if removal and (
        quoted
        or len(removal) != len(goal_verdict.GOAL_VERDICT_REMOVAL_KEYS)
        or raw["why"] not in goal_verdict.GOAL_VERDICT_REMOVAL_WHYS
        or not isinstance(raw["path"], str)
        or not raw["path"]
        or not drift_evidence._is_number(raw["changed_at"])  # noqa: SLF001
        or raw["changed_at"] <= 0
    ):
        return None
    if quoted and (
        raw["why"] != goal_verdict.GOAL_VERDICT_QUOTED
        or not drift_evidence._integer(raw["quoted"])  # noqa: SLF001
        or raw["quoted"] < 1
        or raw["quoted"] > goal_verdict.MAX_QUOTED_SPANS
    ):
        return None
    if raw["why"] == goal_verdict.GOAL_VERDICT_QUOTED and not quoted:
        return None
    cites = raw["cites"]
    if (
        not drift_evidence._is_number(raw["at"])  # noqa: SLF001
        or raw["at"] <= 0
        or raw["check"] not in goal_verdict.GOAL_VERDICT_CHECKS
        or raw["why"] not in goal_verdict.GOAL_VERDICT_WHYS
        or not isinstance(cites, list)
        or any(not isinstance(cite, str) for cite in cites)
    ):
        return None
    return raw


# --- the reading's shape --------------------------------------------------------------------------


def _names_constraint(key: str) -> bool:
    return key in ("goal", _CLAIMS) or _outcome_line(key)


def _constraint_order(key: str) -> int:
    if key == "goal":
        return 0
    if key == reading_records.CONSTRAINT_OUTPUT:
        return 1
    if key == _CLAIMS:
        return drift_evidence._OUTCOME_LINES_MAX + 1  # noqa: SLF001
    return int(key[5:])


def reading_constraints(
    rows: drift_evidence.Json, annotation: drift_evidence.Json, *, current: bool
) -> list[str]:
    """The constraints a reading's rows are drawn for, goal first and then each line in order.

    They are the ones the READING read, from its own criteria, and never today's lines: a line typed
    after the reading was never asked. `current` is a reading of the words shown now, where a line
    typed now is one it read, and one it returned no result for is drawn as missing.
    """
    rows = rows if drift_evidence._is_record(rows) else {}  # noqa: SLF001
    typed = [f"line_{k}" for k, _ in drift_evidence._outcome_lines(annotation)] if current else []  # noqa: SLF001
    keys = dict.fromkeys(
        [
            "goal",
            *(key for key in rows if _names_constraint(key)),
            *(
                key
                for key in typed
                if not (
                    drift_evidence._truthy(rows.get(reading_records.CONSTRAINT_OUTPUT))  # noqa: SLF001
                    and key == "line_1"
                )
            ),
        ]
    )
    ordered = sorted(keys, key=_constraint_order)
    return [
        key
        for key in ordered
        if drift_evidence._truthy(rows.get(key))  # noqa: SLF001
        or drift_evidence._strip(drift_evidence._text(drift_evidence._get(annotation, key)))  # noqa: SLF001
    ]


def _reading_clause(
    key: str, row: drift_evidence.Json, annotation: drift_evidence.Json, *, historical: bool
) -> str:
    """The words the reading was read against: carried by the producer, else today's while
    current."""
    carried = drift_evidence._strip(drift_evidence._text(drift_evidence._get(row, "clause")))  # noqa: SLF001
    if carried:
        return carried
    if historical:
        return ""
    return drift_evidence._strip(  # noqa: SLF001
        drift_evidence._text(  # noqa: SLF001
            drift_evidence._get(  # noqa: SLF001
                annotation, "line_1" if key == reading_records.CONSTRAINT_OUTPUT else key
            )
        )
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Shape:
    """`Shape`: the rows a reading draws, and the departures among them."""

    criteria: tuple[Criterion, ...]
    departures: tuple[Criterion, ...]
    malformed: str
    window_start: float | None
    revision_read: float | None = None
    scope: str = ""


def _window_partial(
    coverage: dict[str, drift_evidence.Json] | None, window_start: float | None
) -> bool:
    return bool(
        coverage
        and coverage["tail_truncated"] is True
        and coverage["tail_start"] is not None
        and window_start is not None
        and window_start > 0
        and coverage["tail_start"] > window_start
    )


def _reading_start(source: dict[str, drift_evidence.Json]) -> float | None:
    explicit = drift_evidence._number(source.get("window_start"))  # noqa: SLF001
    return (
        explicit
        if explicit is not None
        else drift_evidence._number(  # noqa: SLF001
            source.get("goal_source_at")
            if source.get("goal_source") in records.PROMPT_SOURCES
            else source.get("revision_read_at")
        )
    )


def _failed_after_person(
    entries: list[drift_evidence.Entry], scan: dict[str, drift_evidence.Json], start: float | None
) -> bool:
    """The page's failedChecksAfterPerson. A later pass fixes only the same check."""
    last = drift_evidence._number(scan.get("last_user_at")) or 0  # noqa: SLF001
    passed: dict[str, float] = {}
    failures = []
    for entry in entries:
        if entry.type == "user_message":
            last = max(last, drift_evidence._number(entry.at) or 0)  # noqa: SLF001
        elif entry.type == "tool_report" and entry.subject == "check":
            at = drift_evidence._evidence_at(entry) or 0  # noqa: SLF001
            if entry.result == "passed" and entry.check_id:
                passed[entry.check_id] = max(passed.get(entry.check_id, 0), at)
            elif entry.result == "failed":
                failures.append((entry.check_id, at))
    boundary = max(last, start or 0)
    return last > 0 and any(at > boundary and passed.get(key, 0) <= at for key, at in failures)


def reading_answer(
    view: dict[str, drift_evidence.Json],
    assessment: dict[str, drift_evidence.Json],
    entries: list[drift_evidence.Entry],
    scan: dict[str, drift_evidence.Json],
) -> str:
    """The whole card's driftAnswer, before earlyReadingSeconds can qualify a Can't tell."""
    intent = [line for line in view.get("lines", []) if line["key"] != "claims"]
    if any(
        line["key"] == "goal" and line.get("result") == reading_wording.RESULT_GOAL_UNCLEAR
        for line in intent
    ):
        return "goal-unclear"
    if view.get("departures"):
        return "departs"
    if _failed_after_person(entries, scan, _reading_start(assessment)):
        return "failed-check"
    if not intent or any(line["state"] == "cant-tell" for line in intent):
        return "cant-tell"
    if any(line["state"] == "not-reached" for line in intent):
        return "not-reached"
    return "nothing-found"


def reading_shape(
    raw: drift_evidence.Json,
    annotation: dict[str, drift_evidence.Json] | None,
    entries: list[drift_evidence.Entry],
    *,
    limit: bool,
    unsettled: bool,
    line_requests: dict[str, float],
    open_directions: list[drift_evidence.Entry] | None = None,
) -> Shape:
    """`readingShape`: a stored reading held to the shape contract, row by row.

    Unknown keys are fatal and missing keys are not: a producer that omits a field renders a reading
    with less in it, which is legible, and one that emits a field this build does not know has
    diverged from the shape.
    """
    source = raw if drift_evidence._is_record(raw) else {}  # noqa: SLF001
    unknown = [name for name in source if name not in reading_records.ASSESSMENT_KEYS]
    coverage = reading_coverage(source.get("coverage"))
    if source.get("coverage") is not None and coverage is None:
        unknown.append("coverage")
    ci = drift_evidence.reading_ci(source.get("ci"))
    if "goal_verdict" in source and reading_goal_verdict(source["goal_verdict"]) is None:
        unknown.append("goal_verdict")
    if "ci" in source and ci is None:
        unknown.append("ci")
    if unknown:
        return Shape(
            criteria=(), departures=(), malformed=", ".join(unknown[:4]), window_start=None
        )
    held = [*entries, *drift_evidence.ci_entries(ci)] if ci else entries
    rows = source.get("criteria")
    rows = rows if drift_evidence._is_record(rows) else {}  # noqa: SLF001
    revision_read = drift_evidence._number(source.get("revision_read"))  # noqa: SLF001
    current = drift_evidence._number(drift_evidence._get(annotation, "revision"))  # noqa: SLF001
    historical = revision_read is not None and current is not None and revision_read != current
    window_start = _reading_start(source)
    read_at = drift_evidence._number(source.get("read_at"))  # noqa: SLF001
    if read_at is not None and read_at > 0 and unsettled:
        unsettled = any(
            (drift_evidence._number(entry.at) or 0) <= read_at  # noqa: SLF001
            for entry in (
                open_directions
                if open_directions is not None
                else drift_evidence.conflict_candidates(annotation, entries, None, None)
            )
        )
    keys = reading_constraints(
        rows,
        annotation,
        current=revision_read is not None and current is not None and not historical,
    )
    partial = _window_partial(coverage, window_start)
    criteria = []
    for key in keys:
        row = rows.get(key)
        floor = line_requests.get(key)
        asked = (
            not historical
            and revision_read == current
            and read_at is not None
            and read_at > 0
            and floor is not None
            and 0 < floor <= read_at
        )
        built = criterion(
            key,
            _reading_clause(key, row, annotation, historical=historical),
            row,
            held,
            limit=limit and (_outcome_line(key) or key == _CLAIMS),
            unsettled=unsettled,
            window_start=window_start,
            scope=drift_evidence._str("" if source.get("scope") is None else source["scope"]),  # noqa: SLF001
            request_at=floor if asked else None,
        )
        criteria.append(dataclasses.replace(built, partial=partial and key != _CLAIMS))
    return Shape(
        criteria=tuple(criteria),
        # The intent's departures: a contradicted claim is not one, so it is in no count, flag or
        # answer about the intent.
        departures=tuple(
            row
            for row in criteria
            if row.result == reading_wording.RESULT_DEPARTURE and row.key != _CLAIMS
        ),
        malformed="",
        window_start=window_start,
        revision_read=revision_read,
        scope=drift_evidence._text(source.get("scope")),  # noqa: SLF001
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Prior:
    """`PriorDeparture`: an earlier departure the store kept beside the reading that replaced it."""

    key: str
    read_at: float
    row: Criterion
    cites: tuple[str, ...]
    answer: str


def prior_departures(  # noqa: C901 - one continue per rule an earlier departure must pass
    stored: drift_evidence.Json, shape: Shape | None, entries: list[drift_evidence.Entry]
) -> list[Prior]:
    """`priorDepartures`: which earlier departures the page draws beside the standing reading.

    The store keeps every departure the next reading stopped finding; the page decides which to
    draw, because which entries a line rests on is resolved against the record here and not in the
    producer. A check, a written file or another departure answers the line on the record. A line
    the later reading rests on the agent's message, or cannot tell about or has not reached, answers
    nothing, so the earlier departure stays listed.
    """
    if shape is None or shape.malformed or not isinstance(stored, list):
        return []
    held_ids = {entry.id for entry in entries if entry.codex_held}
    newest: dict[str, Prior] = {}
    for item in stored:
        if not drift_evidence._is_record(item) or not drift_evidence._is_record(  # noqa: SLF001
            item.get("criterion")
        ):
            continue
        key = drift_evidence._str("" if item.get("key") is None else item["key"])  # noqa: SLF001
        read_at = drift_evidence._number(item.get("read_at"))  # noqa: SLF001
        if (key != "goal" and not _outcome_line(key)) or read_at is None or read_at <= 0:
            continue
        later = next((row for row in shape.criteria if row.key == key), None)
        if later is None or not later.clause_known:
            continue
        state = result_state(later)
        if later.result == reading_wording.RESULT_CONSISTENT and later.rests_on == "message":
            answer = "said"
        elif state in ("cant-tell", "not-reached"):
            answer = state
        else:
            continue
        raw = item["criterion"]
        clause = drift_evidence._strip(drift_evidence._text(raw.get("clause")))  # noqa: SLF001
        if not clause or clause != drift_evidence._strip(later.clause):  # noqa: SLF001
            continue
        row = criterion(
            key,
            clause,
            raw,
            entries,
            limit=False,
            unsettled=False,
            window_start=shape.window_start,
        )
        # A departure none of whose cited entries the page holds is demoted by the shape, as a
        # reading's own is: a card has to reach at least one number.
        if row.result != reading_wording.RESULT_DEPARTURE:
            continue
        cites = raw.get("cites")
        listed = (
            tuple(
                dict.fromkeys(
                    c
                    for c in (drift_evidence._str(cite) for cite in cites)  # noqa: SLF001
                    if c and c not in held_ids
                )
            )
            if isinstance(cites, list)
            else ()
        )
        held = newest.get(key)
        if held is None or read_at > held.read_at:
            newest[key] = Prior(key=key, read_at=read_at, row=row, cites=listed, answer=answer)
    # In the reading's own order: the goal, then each line.
    return [newest[row.key] for row in shape.criteria if row.key in newest]


# --- the view -------------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class _Parts:
    """What the level and the stale note read beside the shape."""

    annotate: bool
    annotation: dict[str, drift_evidence.Json] | None
    entries: list[drift_evidence.Entry]
    shape: Shape | None
    drafted: bool
    harness: str


def _read(
    session: dict[str, drift_evidence.Json],
    payload: dict[str, drift_evidence.Json],
    context: drift_evidence.Json,
    record: list[dict[str, drift_evidence.Json]] | None = None,
    *,
    helper_lines: dict[str, str] | None = None,
) -> tuple[dict[str, drift_evidence.Json], _Parts]:
    """What the Drift card holds for a session on a fresh load, as tokens, numbers and the reader's
    words.

    `session` is the row as `/api/data` publishes it, `payload` is that response's own body (the
    page reads `annotate` and `reading_routes` from it) and `context` the focused project context's
    body. `record` is the session record's newest page, which the page loads on opening the session
    and merges with the context's facts; it is None where that page was not read. The page is taken
    as freshly loaded: no unsaved typing, no Show-more pages beyond that first one
    ([DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)
    keeps the level off rows, so this is a view of the focused context only).
    """
    annotate = drift_evidence.annotate_on(payload)
    annotation = drift_evidence.annotation_of(session) if annotate else None
    entries = drift_evidence.work_entries(
        session,
        drift_evidence.merged_facts(drift_evidence._get(context, "semantic"), record),  # noqa: SLF001
    )
    if helper_lines:
        entries = [
            dataclasses.replace(entry, helper_line=helper_lines.get(entry.id, ""))
            if entry.subject == "helper"
            and reading_records.replayed_helper(
                session, helper_lines.get(entry.id, ""), entry.result_at
            )
            else entry
            for entry in entries
        ]
    state = drift_evidence.source_state(entries, context, session)
    numbering = drift_evidence.entry_numbering(session, entries, payload)
    harness = drift_evidence._text(session.get("harness"))  # noqa: SLF001
    draft = drift_evidence.intent_draft(payload, session, annotation)
    stored = drift_evidence._get(annotation, "assessment")  # noqa: SLF001
    limit = drift_evidence.output_limit(payload, harness)
    # The same open set gates the question and the reading's demotion, so those two cannot disagree
    # about whether a baseline is settled.
    open_directions = (
        drift_evidence.conflict_candidates(annotation, entries, session, draft) if annotate else []
    )
    unsettled = bool(open_directions)
    shape = (
        reading_shape(
            stored,
            annotation,
            entries,
            limit=limit,
            unsettled=unsettled,
            line_requests=drift_evidence.line_request_floors(session, annotation, entries, context),
            open_directions=open_directions,
        )
        if drift_evidence._truthy(stored)  # noqa: SLF001
        else None
    )
    priors = (
        prior_departures(session.get("annotation_prior_departures"), shape, entries)
        if annotate
        else []
    )
    read = state in ("read", "empty")

    def numbers(ids: Any) -> list[str]:
        return [numbering.labels.get(entry_id, "") for entry_id in ids]

    view = {
        "harness": harness,
        "sid": drift_evidence._str(session.get("sid")),  # noqa: SLF001
        "annotate": annotate,
        "reading": shape is not None,
        "malformed": shape.malformed if shape else "",
        "unsettled": unsettled,
        # The messages the direction question lists: the open set that demotes, counted.
        "unsettled_count": len(
            drift_evidence.conflict_candidates(annotation, entries, session, draft)
        )
        if annotate
        else 0,
        "drafted": draft is not None,
        "limited": limit,
        "entry_count": numbering.counted + numbering.earlier if read else None,
        "window_count": numbering.counted if read and numbering.earlier else None,
        "lines": [
            {
                "key": row.key,
                "state": result_state(row),
                "result": row.result,
                "why": row.why,
                "lean": row.lean,
                "rests_on": row.rests_on,
                "limit": row.limit,
                "clause": row.clause if row.clause_known else "",
                "detail": row.detail,
                "cites": list(row.cited_ids),
                "numbers": numbers(row.cited_ids),
                "unloaded": row.unloaded,
                "partial": row.partial,
            }
            for row in (shape.criteria if shape else ())
        ],
        "departures": [row.key for row in (shape.departures if shape else ())],
        "cited": sorted(
            {
                entry_id
                for row in (shape.departures if shape else ())
                for entry_id in row.cited_ids
                if entry_id
            }
        ),
        "priors": [
            {
                "key": prior.key,
                "read_at": prior.read_at,
                "answer": prior.answer,
                "cites": list(prior.cites),
                "numbers": numbers(prior.cites),
                "clause": prior.row.clause,
                "detail": prior.row.detail,
            }
            for prior in priors
        ],
    }
    return view, _Parts(
        annotate=annotate,
        annotation=annotation,
        entries=entries,
        shape=shape,
        drafted=draft is not None,
        harness=harness,
    )


def shape_view(
    session: dict[str, drift_evidence.Json],
    payload: dict[str, drift_evidence.Json],
    context: drift_evidence.Json,
) -> dict[str, drift_evidence.Json]:
    """The shape alone: line states, departures and earlier departures, with no level."""
    return _read(session, payload, context)[0]


# --- the level ------------------------------------------------------------------------------------

_LEVELS = (
    levels.NONE_OR_LOW,
    levels.MEDIUM,
    levels.HIGH,
    levels.EXTREME,
    levels.NOT_ENOUGH,
)
# The levels that draw as a level: the page's `LEVEL_SCALE`. "Not enough recorded yet" never does.
_LEVEL_SCALE = (levels.NONE_OR_LOW, levels.MEDIUM, levels.HIGH, levels.EXTREME)
_ABOVE_LOW = (levels.MEDIUM, levels.HIGH, levels.EXTREME)
# The one harness with a live estimate and a monitor: `live_estimate.HARNESSES`,
# `live_lease.HARNESS`.
_LIVE_HARNESS = "claude"
REASON_LINE_NOT_SHOWN = "line-not-shown-by-a-check"
REASON_CLAIM_NOT_SHOWN = "claim-not-shown"


def work_row(
    context: drift_evidence.Json, field: str, session: dict[str, drift_evidence.Json]
) -> dict[str, drift_evidence.Json] | None:
    """The first row of `sources.work.<field>` that names this session, as `workOf` reads it."""
    rows = drift_evidence._work_block(context).get(field)  # noqa: SLF001
    key = drift_evidence._session_key(session)  # noqa: SLF001
    return next(
        (
            row
            for row in (rows if isinstance(rows, list) else [])
            if drift_evidence._truthy(row) and drift_evidence._session_key(row) == key  # noqa: SLF001
        ),
        None,
    )


def analysis_shown(shape: Shape) -> bool:
    """Whether every row of the intent stands consistent on what it names.

    The intent's rows only: the claims row is not the intent, and holding it to a consistent made
    None or low unreachable.
    """
    intent = [row for row in shape.criteria if row.key != _CLAIMS]
    return (
        bool(intent)
        and all(
            row.result == reading_wording.RESULT_CONSISTENT and bool(row.rests_on) for row in intent
        )
        and not any(
            row.key == _CLAIMS and row.result == reading_wording.RESULT_UNSUPPORTED
            for row in shape.criteria
        )
    )


def analysis_level(
    session: dict[str, drift_evidence.Json],
    annotation: dict[str, drift_evidence.Json] | None,
    shape: Shape | None,
    context: drift_evidence.Json,
) -> dict[str, drift_evidence.Json] | None:
    """`analysisLevel`: the server's level for the stored reading, as the page lets it stand.

    It is drawn only for the reading the page shows, only while that reading read the saved
    revision, and only for a reading the shape contract accepted. The page then holds the server's
    level to its own rows: None or low beside a line the card cannot show as consistent would
    reassure past what the rows say, and a level above None or low needs a departure the reading
    carries, because the server also reads Medium from a contradicted claim or a pass followed by a
    change, per the
    [amendment](docs/design-reading-a-session.md#amended-2026-10-21-a-level-needs-a-departure).
    Either holds the level at "not enough recorded yet", which owns the slot and draws no pill.
    """
    raw = drift_evidence._get(annotation, "assessment")  # noqa: SLF001
    if (
        not drift_evidence._is_record(raw)  # noqa: SLF001
        or shape is None
        or shape.malformed
        or drift_evidence._get(annotation, "not_accurate") is True  # noqa: SLF001
    ):
        return None
    read_at = drift_evidence._number(raw.get("read_at"))  # noqa: SLF001
    row = work_row(context, "analysis_levels", session)
    if (
        read_at is None
        or row is None
        or drift_evidence._number(row.get("read_at")) != read_at  # noqa: SLF001
        or drift_evidence._number(row.get("revision_read"))  # noqa: SLF001
        != drift_evidence._number(raw.get("revision_read"))  # noqa: SLF001
    ):
        return None
    # A level for words the reader has replaced is not drawn; the reading still owns the slot.
    current = drift_evidence._number(drift_evidence._get(annotation, "revision"))  # noqa: SLF001
    if current is not None and drift_evidence._number(raw.get("revision_read")) != current:  # noqa: SLF001
        return None
    served = drift_evidence._text(row.get("level"))  # noqa: SLF001
    if served not in _LEVELS:
        return None
    level = served
    tokens = [
        drift_evidence._str(token)  # noqa: SLF001
        for token in (row["reasons"] if isinstance(row.get("reasons"), list) else [])
    ]
    if level == levels.NONE_OR_LOW and not analysis_shown(shape):
        level = levels.NOT_ENOUGH
        tokens.append(
            REASON_CLAIM_NOT_SHOWN
            if any(
                row.key == _CLAIMS and row.result == reading_wording.RESULT_UNSUPPORTED
                for row in shape.criteria
            )
            else REASON_LINE_NOT_SHOWN
        )
    elif level in _ABOVE_LOW and not shape.departures:
        level = levels.NOT_ENOUGH
    return {"level": level, "reasons": list(dict.fromkeys(tokens)), "withheld": level != served}


def lease_state(context: drift_evidence.Json) -> dict[str, drift_evidence.Json] | None:
    """`parseLease`: the Live monitor's lease the server holds, or null when none is published."""
    lease = drift_evidence._work_block(context).get("live_monitor")  # noqa: SLF001
    return lease if drift_evidence._is_record(lease) and isinstance(lease.get("on"), bool) else None  # noqa: SLF001


def monitor_level(lease: dict[str, drift_evidence.Json] | None) -> str | None:
    """`monitorLevel`: the level of the last completed Haiku check, only while the lease stands."""
    row = lease.get("level") if lease and lease["on"] else None
    level = drift_evidence._text(row.get("level")) if drift_evidence._is_record(row) else ""  # noqa: SLF001
    return level if level in _LEVELS else None


def live_estimate(
    *,
    live_on: bool,
    monitor: str | None,
    harness: str,
    context: drift_evidence.Json,
    session: dict[str, drift_evidence.Json],
    annotation: dict[str, drift_evidence.Json] | None,
) -> dict[str, drift_evidence.Json] | None:
    """`liveEstimate`: Claude Code's only, and only while the lease stands.

    The monitor's Haiku level replaces the estimate while it stands. A live row measured against
    another revision is about words the card no longer shows.
    """
    if harness != _LIVE_HARNESS or not live_on:
        return None
    if monitor:
        return {"level": monitor, "source": "monitor"}
    row = work_row(context, "live_levels", session)
    if row is None:
        return None
    level = drift_evidence._text(row.get("level"))  # noqa: SLF001
    if level == levels.NO_LIVE_LEVEL:
        return {"save": True}
    if level not in _LEVELS or drift_evidence._number(row.get("revision")) != (  # noqa: SLF001
        drift_evidence._number(drift_evidence._get(annotation, "revision")) or 0  # noqa: SLF001
    ):
        return None
    return {"level": level, "source": "live"}


def _arrived_after(entry: drift_evidence.Entry, through: float) -> bool:
    """Mirror arrivedAfter. An earlier result time cannot hide a later call."""
    if (drift_evidence._number(entry.at) or 0) > through:  # noqa: SLF001
        return True
    paired = (
        entry.type == "tool_report"
        and (entry.subject in _RESULT_SUBJECTS or entry.subject == "helper")
    ) or (entry.type == "result" and entry.subject == "check")
    return paired and (drift_evidence._evidence_at(entry) or 0) > through  # noqa: SLF001


def result_stale(
    shape: Shape,
    raw: drift_evidence.Json,
    annotation: dict[str, drift_evidence.Json] | None,
    entries: list[drift_evidence.Entry],
) -> dict[str, drift_evidence.Json] | None:
    """`resultStale`: a withdrawn final reading, a changed goal or later work.

    The words changing is one; new work is any entry after the reading's newest, or after when it
    read where an older row stored no such time. Compass's answer to a command the reader typed is
    not work the reading could have read.
    """
    if shape.scope == reading_wording.SCOPE_WITHDRAWN:
        return {"kind": "withdrawn", "before": None}
    held = [entry for entry in entries if not entry.compass_turn]
    current = drift_evidence._number(drift_evidence._get(annotation, "revision"))  # noqa: SLF001
    superseded = (
        shape.revision_read is not None and current is not None and shape.revision_read != current
    )
    evidence = drift_evidence._number(drift_evidence._get(raw, "evidence_through"))  # noqa: SLF001
    snapshot = drift_evidence._number(drift_evidence._get(raw, "snapshot_through"))  # noqa: SLF001
    through = max(evidence or 0, snapshot or 0) or drift_evidence._number(  # noqa: SLF001
        drift_evidence._get(raw, "read_at")  # noqa: SLF001
    )
    newer = (
        not superseded
        and through is not None
        and any(_arrived_after(entry, through) for entry in held)
    )
    if not superseded and not newer:
        return None
    read_at = drift_evidence._number(drift_evidence._get(raw, "read_at"))  # noqa: SLF001
    after = (
        next(
            (
                entry
                for entry in held
                if drift_evidence.person_authored(entry)
                and (drift_evidence._number(entry.at) or 0) > read_at  # noqa: SLF001
            ),
            None,
        )
        if not superseded and read_at is not None
        else None
    )
    return {
        "kind": "intent" if superseded else "work",
        "before": drift_evidence._number(after.at) if after else None,  # noqa: SLF001
    }


def _check_step(parts: _Parts, raw: drift_evidence.Json, scan: drift_evidence.Json) -> str:
    """Mirror the board's recordedChecks. A missing count cannot establish zero."""
    coverage = reading_coverage(drift_evidence._get(raw, "coverage"))  # noqa: SLF001
    if coverage and coverage["goal_source"] in ("excerpt", "unroomed"):
        return "excerptGoal"
    if coverage and coverage["unread_checks"]:
        return "raisePrompt"
    ci = drift_evidence.reading_ci(drift_evidence._get(raw, "ci"))  # noqa: SLF001
    jobs = ci and not ci["error"] and (ci["head_matches"] or ci.get("merged_in")) and ci["checks"]
    counts = [
        drift_evidence._get(scan, key)  # noqa: SLF001
        for key in (
            "check_runs",
            "passed",
            "failed",
            "not_recorded",
            "ci_passed",
            "ci_failed",
            "ci_not_recorded",
        )
    ]
    if isinstance(scan, dict) and "background_checks" in scan:
        counts.append(scan["background_checks"])
    if (
        jobs
        or any(
            e.type == "tool_report" and e.subject in ("check", "ci_command") for e in parts.entries
        )
        or any(_safe_integer(n) and n > 0 for n in counts)
    ):
        lines = drift_evidence._outcome_lines(parts.annotation) or (  # noqa: SLF001
            parts.shape and any(_outcome_line(r.key) for r in parts.shape.criteria)
        )
        return "runCheckLine" if lines else "runCheck"
    if (
        all(_safe_integer(n) and n == 0 for n in counts)
        and drift_evidence._get(scan, "reads_from") is None  # noqa: SLF001
        and not any(
            drift_evidence._get(scan, k)  # noqa: SLF001
            for k in ("commands_unreadable", "unread_calls", "subagent_transcripts_unread")
        )
    ):
        return "nameResult"
    return "checkAgain"


def _goal_messages_only(parts: _Parts, goal: Criterion) -> bool:
    """A request or a dropped citation can accompany the agent's account."""
    kinds = {entry.id: entry.type for entry in parts.entries}
    cited = {kinds.get(key) for key in goal.cited_ids}
    return (
        goal.result == reading_wording.RESULT_CONSISTENT
        and "agent_message" in cited
        and cited <= {"agent_message", "user_message"}
    )


def derive(
    session: dict[str, drift_evidence.Json],
    payload: dict[str, drift_evidence.Json],
    context: drift_evidence.Json,
    record: list[dict[str, drift_evidence.Json]] | None = None,
    *,
    helper_lines: dict[str, str] | None = None,
) -> dict[str, drift_evidence.Json]:
    """The Drift card's whole answer for a fresh load: the shape, the level and the stale note.

    The level is the page's precedence
    ([DEC-27](docs/design-reading-a-session.md#amended-2026-10-21-a-level-needs-a-departure)): a
    stored reading, or a refused one, owns the slot, with a level or with none, so the live estimate
    reads checks and paths and never what the intent says, and draws no Medium beside a reading that
    found no departure. The pill then takes `buildModel`'s gates: none while the intent is drafted,
    the annotation store unreadable, the reading out of date, or a check newer than the reading was
    withheld, because a stale or withdrawn reading draws no current level
    ([the cards](docs/design-reading-a-session.md#the-goal-and-progress-cards-2026-11-23)).
    The Live monitor counts as on exactly while the server's lease stands, since a terminal has no
    tab to hold the switch.
    """
    session = declared_sessions.model_row(session)
    view, parts = _read(session, payload, context, record, helper_lines=helper_lines)
    lease = lease_state(context)
    live_on = bool(lease and lease["on"])
    analysis = (
        analysis_level(session, parts.annotation, parts.shape, context)
        if parts.annotate and parts.harness != "codex"
        else None
    )
    estimate = live_estimate(
        live_on=live_on,
        monitor=monitor_level(lease) if live_on else None,
        harness=parts.harness,
        context=context,
        session=session,
        annotation=parts.annotation,
    )
    raw = drift_evidence._get(parts.annotation, "assessment")  # noqa: SLF001
    stale = (
        result_stale(parts.shape, raw, parts.annotation, parts.entries)
        if parts.annotate
        and parts.shape is not None
        and not parts.shape.malformed
        and drift_evidence._truthy(raw)  # noqa: SLF001
        and parts.annotation is not None
        else None
    )
    withheld = latest_check_withheld(parts.annotation)
    owned = (
        drift_evidence._truthy(raw)  # noqa: SLF001
        or drift_evidence._get(parts.annotation, "reading_refused") is True  # noqa: SLF001
    )
    # The answer `ReadingResult` heads with "A check failed", so a client that prints a row's next
    # step names the failure as the page does.
    failed_check = (
        parts.shape is not None
        and not parts.shape.malformed
        and drift_evidence._is_record(raw)  # noqa: SLF001
        and reading_answer(
            view, raw, parts.entries, work_row(context, "tool_reports", session) or {}
        )
        == "failed-check"
    )
    goal_blocked = bool(
        not withheld
        and analysis
        and analysis["level"] == levels.NOT_ENOUGH
        and not analysis["withheld"]
        and analysis["reasons"] == [REASON_LINE_NOT_SHOWN]
        and not view["departures"]
    )
    check_line = any(
        line["state"] == "cant-tell"
        and line["result"] != reading_wording.RESULT_GOAL_UNCLEAR
        and drift_steps.line(line["why"], line["limit"]) == "runCheckLine"
        for line in view["lines"]
    )
    if not stale and not failed_check and (goal_blocked or check_line):
        step = _check_step(parts, raw, work_row(context, "tool_reports", session))
        shape = parts.shape
        if (
            goal_blocked
            and shape
            and not drift_evidence._outcome_lines(parts.annotation)  # noqa: SLF001
            and not any(_outcome_line(r.key) for r in shape.criteria)
        ):
            goal = next((r for r in shape.criteria if r.key == "goal"), None)
            if (
                step not in ("excerptGoal", "raisePrompt")
                and goal
                and _goal_messages_only(parts, goal)
            ):
                step = "nameResult"
                # The explanation makes a stronger claim about every original citation.
                ids = drift_evidence._get(  # noqa: SLF001
                    drift_evidence._get(drift_evidence._get(raw, "criteria"), "goal"),  # noqa: SLF001
                    "cites",
                )
                messages = {
                    entry.id
                    for entry in parts.entries
                    if drift_evidence._agent_message(entry)  # noqa: SLF001
                }
                if isinstance(ids, list) and all(
                    isinstance(key, str) and key in goal.cited_ids and key in messages
                    for key in ids
                ):
                    view["goal_messages_only"] = True
            view["check_step"] = step
        elif step == "excerptGoal" or (check_line and step != "checkAgain"):
            view["check_step"] = step
    if (
        not stale
        and not withheld
        and not failed_check
        and parts.shape
        and parts.shape.scope == "last-turn"
        and session.get("state") == "idle"
        and session.get("active") is not True
        and _ended_at(session) is None
        and analysis
        and analysis["level"] == levels.NOT_ENOUGH
        and not analysis["withheld"]
        and analysis["reasons"] == [levels.REASON_OUTCOME_NOT_REACHED]
    ):
        view["check_step"] = "continueSession"
    shown = analysis if owned else estimate
    eligible = bool(
        shown
        and "level" in shown
        and shown["level"] in _LEVEL_SCALE
        and parts.annotate
        and parts.annotation is not None
        and not drift_evidence._text(payload.get("annotate_unreadable"))  # noqa: SLF001
        and not parts.drafted
        and not withheld
    )
    # Out of date only because the session wrote more keeps the check's level as an earlier one,
    # never as the pill; a changed goal or a withdrawn check keeps none, per the
    # [owner's amendment](docs/design-reading-a-session.md#amended-2026-12-14-owner-new-work-keeps-the-earlier-level).  # noqa: E501
    read_at = drift_evidence._number(drift_evidence._get(raw, "read_at"))  # noqa: SLF001
    newer_work = stale is not None and stale["kind"] == "work"
    earlier = (
        {"level": shown["level"], "read_at": read_at}
        if eligible and shown and newer_work and read_at is not None
        else None
    )
    pill = None
    if eligible and shown and stale is None:
        pill = {
            "level": shown["level"],
            "source": "analysis" if owned else shown["source"],
        }
        state = session.get("state")
        running = isinstance(state, str) and state != "idle" and _ended_at(session) is None
        pill["so_far"] = bool(
            running
            or (
                analysis is not None
                and parts.shape is not None
                and parts.shape.scope == "mid-flight"
            )
        )
    return {
        **view,
        "live_on": live_on,
        "revision": drift_evidence._number(drift_evidence._get(parts.annotation, "revision")),  # noqa: SLF001
        "analysis": analysis,
        "estimate": estimate,
        "pill": pill,
        # The page prefixes the answer with "So far:" on the reading's own scope, whether or not
        # a level pill is drawn (a not_enough reading draws none), so it is published beside the
        # pill, not inside it.
        "so_far": parts.shape is not None and parts.shape.scope == "mid-flight",
        "stale": stale,
        "earlier_level": earlier,
        "latest_check_withheld": withheld,
        "failed_check": failed_check,
    }


def latest_check_withheld(annotation: dict[str, drift_evidence.Json] | None) -> bool:
    """`latestCheckWithheld`: the newest check produced no reading, after the one shown or with
    none shown, so the earlier level is left out."""
    if not drift_evidence._truthy(drift_evidence._get(annotation, "reading_withheld")):  # noqa: SLF001
        return False
    raw = drift_evidence._get(annotation, "assessment")  # noqa: SLF001
    if not drift_evidence._truthy(raw):  # noqa: SLF001
        return True
    withheld_at = drift_evidence._number(drift_evidence._get(annotation, "reading_withheld_at"))  # noqa: SLF001
    read_at = drift_evidence._number(drift_evidence._get(raw, "read_at"))  # noqa: SLF001
    return withheld_at is not None and read_at is not None and withheld_at > read_at


def _ended_at(session: dict[str, drift_evidence.Json]) -> float | None:
    at = drift_evidence._number(session.get("ended_at"))  # noqa: SLF001
    return at if at is not None and at > 0 else None
