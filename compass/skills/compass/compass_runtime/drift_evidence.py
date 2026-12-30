"""The entries a drift view reads, numbered and ordered, and the published facts behind them."""

from __future__ import annotations

import dataclasses
import functools
import math
from collections import Counter
from typing import Any, TypeGuard

from . import ci_read, codex_holds, reading_ledger, reading_records, records

# The fields a row publishes under `annotation_`, in the order the page reads them
# (`ANNOTATION_FIELDS` in `frontend/src/intent/annotation.ts`). A field missing here is one the page
# would notice arriving and this would not, which the generated parity cases are there to catch.
_ANNOTATION_FIELDS = (
    "goal",
    "goal_why",
    "lines_why",
    *(
        name
        for k in range(1, reading_records.MAX_OUTCOME_LINES + 1)
        for name in (f"line_{k}", f"line_{k}_source", f"line_{k}_source_id")
    ),
    "revision",
    "revision_count",
    "at",
    "goal_source",
    "goal_source_at",
    "goal_saved_at",
    "window_start",
    "binding_why",
    "settled_at",
    "settled_through",
    "settled_revision",
    "settled_before",
    "settled_facts",
    "assessment",
    "reading_count",
    "reading_withheld",
    "reading_withheld_at",
    "reading_refused",
    "not_accurate",
    "prior_departures",
    "discarded_at",
    "discarded_why",
)
_UNIX_MAX = 253402300799
_OUTCOME_LINES_MAX = reading_records.MAX_OUTCOME_LINES

Json = Any


# --- JavaScript's reading of a value, which the page's rules are written in -----------------------


def _truthy(value: Json) -> bool:
    """`Boolean(value)`."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0 and not (isinstance(value, float) and math.isnan(value))
    if isinstance(value, str):
        return value != ""
    return True


def _or(value: Json, default: Json) -> Json:
    """`value || default`."""
    return value if _truthy(value) else default


def _str(value: Json) -> str:
    """`String(value)`."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e21:
            return str(int(value))
        return repr(value)
    if isinstance(value, (list, dict)):
        return "[object Object]" if isinstance(value, dict) else ",".join(_str(v) for v in value)
    return str(value)


def _text(value: Json) -> str:
    """`String(value || '')`."""
    return _str(_or(value, ""))


def _number(value: Json) -> float | None:
    """`nextNumber`: a finite number, and nothing that merely coerces to one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _coerce(value: Json) -> float:
    """`Number(value)`, for the one place the page sorts by a coerced time."""
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip()) if value.strip() else 0.0
        except ValueError:
            return math.nan
    return math.nan


def _get(row: Json, key: str) -> Json:
    """`row?.[key]` over a published value: a record has fields and nothing else does."""
    return row.get(key) if isinstance(row, dict) else None


def _is_record(value: Json) -> TypeGuard[dict[str, Json]]:
    return isinstance(value, dict)


def _strip(value: str) -> str:
    return value.strip()


# --- entries: what the page holds of the session's observed record --------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class Entry:
    """A `WorkEntry`: the fields of a published fact the shape rules read."""

    id: str
    type: str
    by: str
    at: Json
    result_at: Json
    subject: str
    copied: bool
    work: bool
    result: str
    earlier_failed: bool
    before_last_change: bool
    changed_after: bool
    read_incomplete: bool
    cannot_fail: bool
    ordinal: int | None
    ordinal_sub: int | None
    source: str
    summary: str = ""
    read_only: bool = False
    created_artifact: bool = False
    creation_reversal: str = ""
    ci_counts: bool = False
    compass_turn: bool = False
    codex_held: bool = False
    check_id: str = ""
    # `answer` on the page's WorkEntry: the reader's answer to the agent's question, which
    # `reading_records.answers_agent_question` reads from the fact and no later direction counts.
    answer: bool = False
    helper_line: str = ""


def _position(value: Json) -> int | None:
    """A published position: a whole number, 0 or more, or nothing."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value) if value >= 0 else None


def _fact_session_key(fact: Json) -> str:
    source = _get(fact, "source_session")
    source = source if _is_record(source) else {}
    harness = _text(source.get("harness"))
    sid = _text(source.get("sid"))
    return f"{harness}:{sid}" if harness and sid else ""


def _session_key(row: Json) -> str:
    """`compatSessKey`."""
    sid = _str(_or(_get(row, "sid"), _or(_get(row, "session"), "")))
    return f"{_text(_get(row, 'harness'))}:{sid}"


def _order(left: dict[str, Json], right: dict[str, Json]) -> int:
    """Time, then fact id, so two checks with one call time number the same in any payload order."""
    by_time = _coerce(_or(left.get("at"), 0)) - _coerce(_or(right.get("at"), 0))
    if by_time and not math.isnan(by_time):
        return -1 if by_time < 0 else 1
    a, b = _text(left.get("fact_id")), _text(right.get("fact_id"))
    return -1 if a < b else 1 if a > b else 0


def _work_on(harness: Json, kind: Json) -> bool:
    types = reading_records.WORK_EVIDENCE_BY_HARNESS.get(_text(harness))
    return types is not None and _text(kind) in types


def _evidence_source(fact: dict[str, Json]) -> str:
    evidence = fact.get("evidence")
    evidence = evidence if _is_record(evidence) else {}
    parts = (
        _strip(_str("" if value is None else value))
        for value in (evidence.get("source"), evidence.get("confidence"))
    )
    return " · ".join(part for part in parts if part)


def merged_facts(semantic: Json, record: list[dict[str, Json]] | None) -> Json:
    """`workSource`'s merge of the focused context's facts with the session record's newest page.

    The context carries a bounded window of the session's facts, so a message the reading cites can
    sit outside it and be found only in the record page the page loads when the session opens. The
    record wins a conflict, but a page read while the server's message index was still building
    carries no number, and the context's fixed one is not replaced by none. With no record the
    context's own facts stand, as the page reads them before the record lands.
    """
    if record is None:
        return semantic
    facts = semantic.get("facts") if _is_record(semantic) else None
    # A repeat within either source makes a direction ambiguous. Only
    # coalesce the overlap between the two sources.
    extras: dict[str, list[Json]] = {}
    for source in (facts if isinstance(facts, list) else [], record):
        previous: dict[str, Json] = {}
        repeats: dict[str, list[Json]] = {}
        for item in source:
            if _is_record(item) and item.get("type") == "user_message":
                key = _text(item.get("fact_id"))
                if key in previous:
                    repeats.setdefault(key, []).append(previous[key])
                previous[key] = item
        extras.update(repeats)
    merged: dict[str, Json] = {
        _text(fact.get("fact_id")): fact
        for fact in (facts if isinstance(facts, list) else [])
        if _is_record(fact)
    }
    for fact in record:
        held = merged.get(_text(fact.get("fact_id")))
        kept = held.get("ordinal") if held is not None else None
        numbered = (
            fact.get("ordinal") is None
            and isinstance(kept, (int, float))
            and not isinstance(kept, bool)
        )
        merged[_text(fact.get("fact_id"))] = {
            **fact,
            **({"ordinal": kept} if numbered else {}),
            **(
                {codex_holds.HELD_FLAG: True}
                if held is not None and held.get(codex_holds.HELD_FLAG) is True
                else {}
            ),
        }
    return {"facts": [*merged.values(), *(item for group in extras.values() for item in group)]}


def work_entries(session: dict[str, Json], semantic: Json) -> list[Entry]:
    """`workEntries`: the session's own facts, in the order they happened."""
    key = _session_key(session)
    facts = semantic.get("facts") if _is_record(semantic) else None
    facts = facts if isinstance(facts, list) else []
    mine = [fact for fact in facts if _is_record(fact) and _fact_session_key(fact) == key]
    mine.sort(key=functools.cmp_to_key(_order))
    return [
        Entry(
            id=_text(fact.get("fact_id")),
            type=_text(fact.get("type")),
            by=_text(fact.get("by")),
            at=fact.get("at"),
            result_at=fact.get("result_at"),
            check_id=_text(fact.get("check_id")),
            subject=_text(fact.get("subject")),
            summary=_text(fact.get("summary"))[: reading_records.LEDGER_SUMMARY_CAP_CHARS],
            copied=fact.get("copied") is True,
            codex_held=fact.get(codex_holds.HELD_FLAG) is True
            or (
                fact.get("type") == "user_message"
                and session.get(codex_holds.PROMPT_FIELDS, []) is None
            ),
            read_only=(read_only := reading_records.read_only_report(fact)),
            work=not read_only
            and not (fact.get("subject") == "check" and fact.get("cannot_fail") is True)
            and fact.get("subject") != "helper"
            and _work_on(session.get("harness"), fact.get("type")),
            result=_text(fact.get("result")),
            earlier_failed=fact.get("earlier_failed") is True,
            created_artifact=reading_ledger.recorded_creation(fact),
            creation_reversal=_text(fact.get("creation_reversal")),
            before_last_change=fact.get("before_last_change") is True,
            changed_after=fact.get("changed_after") is True
            and not reading_ledger.recorded_creation(fact),
            read_incomplete=fact.get("read_incomplete") is True,
            cannot_fail=fact.get("cannot_fail") is True,
            ordinal=_position(fact.get("ordinal")),
            ordinal_sub=_position(fact.get("ordinal_sub")),
            source=_evidence_source(fact),
            compass_turn=fact.get("compass_turn") is True,
            answer=reading_records.answers_agent_question(fact),
        )
        for fact in mine
    ]


def _work_block(context: Json) -> dict[str, Json]:
    sources = _get(context, "sources")
    work = _get(sources, "work")
    return work if _is_record(work) else {}


def source_state(entries: list[Entry], context: Json, session: dict[str, Json]) -> str:
    """`workSource`'s state for a focused context that loaded: read, empty, or a scan that left it
    out."""
    if entries:
        return "read"
    omitted = _work_block(context).get("omitted")
    key = _session_key(session)
    if isinstance(omitted, list) and any(
        _truthy(row) and _session_key(row) == key for row in omitted
    ):
        return "partial"
    return "empty"


# --- the annotation and the draft -----------------------------------------------------------------


def annotation_of(session: dict[str, Json]) -> dict[str, Json] | None:
    """`annotationOf`: null only for a row that published none of the annotation's fields."""
    known = any(
        (value := session.get(f"annotation_{name}")) is not None
        and value != ""
        and not (isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0)
        for name in _ANNOTATION_FIELDS
    )
    if not known:
        return None
    return {name: session.get(f"annotation_{name}") for name in _ANNOTATION_FIELDS}


def annotate_on(payload: Json) -> bool:
    return _is_record(payload) and payload.get("annotate") is True


def _outcome_lines(annotation: Json) -> list[tuple[int, str]]:
    """`annotationLines`: the typed lines in order, a blank slot being no line."""
    lines = []
    for k in range(1, _OUTCOME_LINES_MAX + 1):
        text = _text(_get(annotation, f"line_{k}"))
        if _strip(text):
            lines.append((k, text))
    return lines


def _prompt_copied(session: Json, field: str) -> bool:
    entries = _get(session, "copied_prompts")
    entries = entries if isinstance(entries, list) else []
    return any(
        _is_record(entry)
        and isinstance(entry.get("quoted_as"), list)
        and field in entry["quoted_as"]
        for entry in entries
    )


def _session_instruction(session: Json, label: str) -> dict[str, Json] | None:
    instruction = _get(session, "instruction")
    if not _is_record(instruction) or _prompt_copied(session, "instruction"):
        return None
    if _text(instruction.get("label")) != label:
        return None
    text = instruction.get("text")
    return instruction if _strip(_str("" if text is None else text)) else None


def _prompt_candidate(session: dict[str, Json], source: str) -> dict[str, Json] | None:
    harness = _text(session.get("harness"))
    if harness not in ("claude", "codex") or codex_holds.prompt_held(session, source):
        return None
    text = ""
    at: float | None = None
    if source == "first-prompt":
        if _prompt_copied(session, "first_prompt"):
            return None
        text = _text(session.get("first_prompt"))
        at = _number(session.get("first_prompt_at"))
    elif harness == "claude":
        asked = _session_instruction(session, "asked")
        if asked:
            text = _text(asked.get("text"))
            at = _number(asked.get("at"))
    elif session.get("prompt_states_work") is True:
        text = _text(session.get("title_prompt")) or _text(session.get("title"))
        at = _number(session.get("prompt_at"))
    native = None
    if harness == "codex" and codex_holds.NATIVE_FIELDS in session:
        native = codex_holds.prompt_reference(session, source)
        at = native["at"] if native is not None else None
    if not text:
        return None
    # The preview is the first line, bounded: the server says when it leaves words out (#1474).
    cut = source == "first-prompt" and session.get("first_prompt_cut") is True
    return {
        "text": text,
        "at": at if at is not None and at > 0 else None,
        "source": records.first_prompt_source(session) if source == "first-prompt" else source,
        **({"fact_id": native["fact_id"]} if native else {}),
        **({"cut": True} if cut else {}),
    }


def _session_goal(session: dict[str, Json]) -> dict[str, Json] | None:
    if _text(session.get("harness")) not in records.SESSION_GOAL_HARNESSES:
        return None
    stated = session.get("session_goal")
    if not _is_record(stated):
        return None
    cut = stated.get("cut") is True and isinstance(stated.get("offered"), str)
    words = stated.get("offered") if cut else stated.get("text")
    text = _strip(words) if isinstance(words, str) else ""
    at = _number(stated.get("at"))
    return (
        {"text": text, "at": at, "source": reading_records.SESSION_GOAL, "cut": cut}
        if text and at is not None and at > 0
        else None
    )


def _opened_with_control(session: dict[str, Json]) -> bool:
    return (
        _text(session.get("harness")) in ("claude", "codex")
        and session.get("first_prompt_control") is True
    )


def intent_draft(  # noqa: PLR0911 - one early return per way a goal-less session drafts nothing
    payload: dict[str, Json], session: dict[str, Json], annotation: dict[str, Json] | None
) -> dict[str, Json] | None:
    """`intentDraft` with nothing held: the draft a goal-less session arrives with, or null."""
    if not annotate_on(payload) or _text(payload.get("annotate_unreadable")):
        return None
    if session.get("annotation_goal_unreadable"):
        return None
    if _is_record(annotation) and _number(annotation.get("discarded_at")) is not None:
        return None
    saved = annotation.get("goal") if annotation is not None else session.get("annotation_goal")
    if _strip(_text(saved)):
        return None
    stated = _session_goal(session)
    if stated:
        return stated
    if _opened_with_control(session):
        return None
    for source in ("first-prompt", "latest-prompt"):
        candidate = _prompt_candidate(session, source)
        if candidate and candidate["at"] is not None:
            return candidate
    return None


# --- later directions -----------------------------------------------------------------------------


def _direction_fact(entry: Entry) -> dict[str, Json]:
    return {
        "fact_id": entry.id,
        "type": entry.type,
        "by": entry.by,
        "copied": entry.copied,
        "at": entry.at,
        codex_holds.HELD_FLAG: entry.codex_held,
    }


def person_authored(entry: Entry) -> bool:
    """The shared evidence authorship rule, including copied Compass corrections."""
    return reading_records.author_of(_direction_fact(entry)) == reading_records.AUTHOR_PERSON


def baseline_at(
    annotation: dict[str, Json] | None,
    session: dict[str, Json] | None,
    draft: dict[str, Json] | None,
) -> float | None:
    """`baselineAt`: where "later" starts, `annotation_prompts.direction_floor`'s own floor."""
    if annotation is not None and _get(annotation, "goal_source") in records.PROMPT_SOURCES:
        return _number(annotation.get("goal_source_at"))
    if _strip(_text(_get(annotation, "goal"))):
        saved = _number(_get(annotation, "goal_saved_at"))
        return saved if saved is not None else _number(_get(annotation, "at"))
    if session is None:
        return _number(_get(annotation, "at"))
    return draft["at"] if draft else None


def later_directions(
    annotation: dict[str, Json] | None,
    entries: list[Entry],
    session: dict[str, Json] | None,
    draft: dict[str, Json] | None,
) -> list[Entry]:
    floor = baseline_at(annotation, session, draft)
    return [
        entry
        for entry in entries
        if not entry.codex_held
        and not entry.answer
        and reading_records.unsettled_direction(_direction_fact(entry), floor=floor)
    ]


def conflict_candidates(
    annotation: dict[str, Json] | None,
    entries: list[Entry],
    session: dict[str, Json] | None,
    draft: dict[str, Json] | None,
    *,
    until: Json = None,
) -> list[Entry]:
    """The shared open set, using the existing draft-aware baseline."""
    counts = Counter(entry.id for entry in entries)
    receipt = reading_records.settlement(annotation or {}, prefix="")
    floor = baseline_at(annotation, session, draft)
    return [
        entry
        for entry in entries
        if not entry.codex_held
        and not entry.answer
        and reading_records.unsettled_direction(
            _direction_fact(entry),
            floor=floor,
            settled=receipt if counts[entry.id] == 1 else None,
            until=until,
        )
    ]


# --- numbering ------------------------------------------------------------------------------------


def _entry_label(entry: Entry) -> str | None:
    if entry.ordinal is None:
        return None
    return (
        str(entry.ordinal) if entry.ordinal_sub is None else f"{entry.ordinal}.{entry.ordinal_sub}"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Numbering:
    """`entryNumbering`, reduced to what a terminal reads: each entry's number by id."""

    labels: dict[str, str]
    counted: int
    earlier: int


def entry_numbering(
    session: dict[str, Json], entries: list[Entry], payload: dict[str, Json]
) -> Numbering:
    """The numbers the activity list and a reading's citations share.

    Where the session's own context published fixed numbers each entry is labelled with its own;
    everywhere else it is the entry's place among those held, counted from the oldest. An entry from
    before the intent's window keeps its fixed number as a label and is never counted.
    """
    opened = None
    if payload.get("annotate") is True:
        start = _number(session.get("annotation_window_start"))
        opened = start if start is not None and start > 0 else None
    entries = [entry for entry in entries if not entry.read_only]
    ordinals = any(entry.ordinal is not None for entry in entries)
    numbered: list[tuple[Entry, str]] = []
    earlier: list[Entry] = []
    for entry in entries:
        at = _number(entry.at)
        if at is None or at <= 0:
            continue
        if opened is not None and at < opened:
            earlier.append(entry)
        elif not ordinals:
            numbered.append((entry, str(len(numbered) + 1)))
        elif (label := _entry_label(entry)) is not None:
            numbered.append((entry, label))
    labels = {entry.id: label for entry, label in numbered}
    for entry in earlier:
        label = _entry_label(entry) if ordinals else None
        if label is not None:
            labels[entry.id] = label
    return Numbering(labels=labels, counted=len({e.id for e, _ in numbered}), earlier=len(earlier))


# --- the reading's limits, requests and shape -----------------------------------------------------


def output_limit(payload: dict[str, Json], harness: str) -> bool:
    """`outputLimit`: whether the reading's route withholds a verdict on an expected output.

    On Claude Code the limit is lifted wherever a reading can be made, because the agent's own
    messages go with the words. Codex's agent messages are not sent, so only a check can carry a
    line's verdict, and only where a reading can carry the checks.
    """
    if harness in ("pi", "omp"):
        return False
    routes = payload.get("reading_routes")
    route = routes.get(harness) if _is_record(routes) else None
    route = route if _is_record(route) else None
    if harness == "codex":
        return not (route and _truthy(route.get("provider")) and _truthy(route.get("destination")))
    if harness != "claude":
        return True
    return not (route and _truthy(route.get("provider")))


def line_request_floors(
    session: dict[str, Json],
    annotation: dict[str, Json] | None,
    entries: list[Entry],
    context: Json,
) -> dict[str, float]:
    """`lineRequestFloors`: the page joins the server's private source binding to the current
    revision."""
    requests = _work_block(context).get("line_requests")
    rows = [
        row
        for row in (requests if isinstance(requests, list) else [])
        if _is_record(row)
        and row.get("harness") == session.get("harness")
        and row.get("sid") == session.get("sid")
    ]
    bound = rows[0] if len(rows) == 1 else None
    if (
        bound is None
        or annotation is None
        or _number(bound.get("revision")) != _number(annotation.get("revision"))
    ):
        return {}
    floors: dict[str, float] = {}
    lines = bound.get("lines")
    lines = lines if _is_record(lines) else {}
    for i in range(1, _OUTCOME_LINES_MAX + 1):
        key = f"line_{i}"
        request = lines.get(key)
        request = request if _is_record(request) else None
        at = _number(_get(request, "at"))
        source_id = _text(_get(request, "source_id"))
        if (
            not (at is not None and at > 0)
            or at > _UNIX_MAX
            or not source_id
            or annotation.get(f"{key}_source") != "entry"
            or annotation.get(f"{key}_source_id") != source_id
        ):
            continue
        parents = [entry for entry in entries if entry.id == source_id]
        if (
            len(parents) == 1
            and parents[0].type == "user_message"
            and not parents[0].copied
            and _number(parents[0].at) == at
        ):
            floors[key] = at
    return floors


def _evidence_at(entry: Entry) -> float | None:
    """`reading_records.evidence_at`: a check's result time where one was recorded, its call time
    otherwise."""
    result_at = _number(entry.result_at)
    return result_at if result_at is not None and result_at > 0 else _number(entry.at)


def _before_window(entry: Entry, window_start: float | None) -> bool:
    at = _evidence_at(entry) or 0
    start = 0 if window_start is None else window_start
    return at < start or (start > 0 and at <= 0)


def _author(entry: Entry) -> str:
    """Who wrote an evidence entry: a closed set on the person side, Compass's paraphrase a third
    author."""
    if entry.type == "user_message" and not entry.copied:
        return "person"
    if entry.type == "gate_decision" and entry.by.startswith("person:"):
        return "person"
    if entry.type == "user_message" and entry.copied:
        return "derived"
    return "derived" if entry.type == "observer_snapshot" else "agent"


def _agent_message(entry: Entry) -> bool:
    return entry.type == "agent_message"


def _demonstrates_work(entry: Entry) -> bool:
    return entry.work


def _integer(value: Json) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or (math.isfinite(value) and value.is_integer())


def _is_number(value: Json) -> bool:
    """`typeof value === 'number'` and finite."""
    return _number(value) is not None


_CI_KEYS = (
    "read_at",
    "error",
    "source",
    "repository",
    "number",
    "head",
    "session_head",
    "head_matches",
    "merged_in",
    "required_only",
    "not_counted",
    "counts",
    "caution",
    "checks",
)
# Keys a stored record may lack: `not_counted` and `merged_in` arrived after the first records.
_CI_OPTIONAL_KEYS = ("not_counted", "merged_in")


def _ci_head(value: Json) -> bool:
    return isinstance(value, str) and (
        value == "" or (len(value) == 40 and all(c in "0123456789abcdef" for c in value))
    )


def reading_ci(raw: Json) -> dict[str, Json] | None:  # noqa: C901, PLR0911
    """`readingCi`: what the press read of the pull request's CI checks, or null.

    Every key is closed: tokens and counts, never a sentence of the CLI's, so a record rewritten to
    say something else is a reading this build cannot read.
    """
    if not _is_record(raw):
        return None
    if any(key not in _CI_KEYS for key in raw):
        return None
    if any(key not in raw and key not in _CI_OPTIONAL_KEYS for key in _CI_KEYS):
        return None
    counts, checks = raw.get("counts"), raw.get("checks")
    if not _is_number(raw.get("read_at")) or raw["read_at"] <= 0:
        return None
    if raw.get("error") != "" and raw.get("error") not in ci_read.ERRORS:
        return None
    if (
        raw.get("source") not in ci_read.SOURCES
        or not isinstance(raw.get("repository"), str)
        or not _integer(raw.get("number"))
        or not _ci_head(raw.get("head"))
        or not _ci_head(raw.get("session_head"))
        or not isinstance(raw.get("head_matches"), bool)
        or not isinstance(raw.get("required_only"), bool)
        or not isinstance(raw.get("caution"), bool)
    ):
        return None
    if "merged_in" in raw and (
        not isinstance(raw["merged_in"], bool)
        or (raw["merged_in"] is True and (raw["head_matches"] is True or not raw["session_head"]))
    ):
        return None
    if "not_counted" in raw and (
        not _integer(raw["not_counted"])
        or raw["not_counted"] < 0
        or (raw["not_counted"] > 0 and raw["required_only"] is not True)
    ):
        return None
    if (
        not _is_record(counts)
        or len(counts) != len(ci_read.BUCKETS)
        or any(not _integer(counts.get(bucket)) or counts[bucket] < 0 for bucket in ci_read.BUCKETS)
    ):
        return None
    if not isinstance(checks, list) or any(
        not _is_record(check)
        or not isinstance(check.get("name"), str)
        or check.get("bucket") not in ci_read.BUCKETS
        or not (check.get("completed_at") is None or _is_number(check.get("completed_at")))
        for check in checks
    ):
        return None
    return raw


_CI_RESULT = {
    "pass": "passed",
    "fail": "failed",
    "pending": "pending",
    "skipping": "skipped",
    "cancel": "cancelled",
}


def ci_entries(ci: dict[str, Json] | None) -> list[Entry]:
    """`ciEntries`: the entries a stored CI read stands for, as the producer numbered them in the
    prompt.

    They join the citations a reading is read against and never the activity list: what GitHub said
    at the press is no event of the session.
    """
    if not ci or ci["error"] or not ci["checks"]:
        return []
    counts = ci["counts"]
    whole = (
        counts.get("pass", 0) > 0
        and not counts.get("fail", 0)
        and not counts.get("pending", 0)
        and not counts.get("cancel", 0)
    )
    gitlab = "." in ci["repository"].split("/")[0]
    settles = ci["head_matches"] or ci.get("merged_in") is True
    source = f"{ci_read.SOURCE_TEXT_GITLAB if gitlab else ci_read.SOURCE_TEXT} · recorded"
    return [
        Entry(
            id=f"ci:{_str(ci['number'])}:{index}",
            type="ci_check",
            by="gitlab" if gitlab else "github",
            at=ci["read_at"],
            result_at=None,
            subject="ci",
            summary=check["name"][: reading_records.LEDGER_SUMMARY_CAP_CHARS],
            copied=False,
            work=True,
            result=_CI_RESULT.get(check["bucket"], ""),
            earlier_failed=False,
            before_last_change=False,
            changed_after=False,
            read_incomplete=False,
            cannot_fail=False,
            ordinal=None,
            ordinal_sub=None,
            source=source,
            ci_counts=bool(
                settles and ((check["bucket"] == "pass" and whole) or check["bucket"] == "fail")
            ),
        )
        for index, check in enumerate(ci["checks"])
    ]
