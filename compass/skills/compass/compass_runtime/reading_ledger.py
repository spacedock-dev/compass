"""The evidence ledger a reading is given, and whether a session can be read now."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final, TypedDict

from . import check_scopes, declared_sessions, reading_records, reading_wording
from .reading_records import _PROMPT_SUCCESS
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


class LineRequest(TypedDict):
    """A source binding, revalidated before it can constrain a reading."""

    at: float
    session_digest: str
    source_digest: str
    line_digest: str


def _request_digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def valid_line_request(
    value: Any, text: str, *, session: tuple[str, str] | None = None, saved_at: Any = None
) -> LineRequest | None:
    """Malformed lineage loses its age, never the reader's line."""
    keys = {"at", "session_digest", "source_digest", "line_digest"}
    if not isinstance(value, dict) or set(value) != keys:
        return None
    at = reading_records.valid_prompt_time(value.get("at"))
    digests = {key: value.get(key) for key in keys - {"at"}}
    if at is None or any(
        not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        for digest in digests.values()
    ):
        return None
    if value["line_digest"] != _request_digest(text):
        return None
    if session is not None and (
        value["session_digest"] != _request_digest(list(session))
        or (stamp := reading_records.valid_prompt_time(saved_at)) is None
        or at >= stamp
    ):
        return None
    return {
        "at": at,
        "session_digest": value["session_digest"],
        "source_digest": value["source_digest"],
        "line_digest": value["line_digest"],
    }


def line_request_binding(
    facts: Sequence[Mapping[str, Any]],
    *,
    source_id: str,
    text: str,
    harness: str,
    sid: str,
    now: float,
) -> LineRequest | None:
    """Bind a reviewed line to one earlier, genuine parent-person request.

    [DEC-24](docs/design-reading-a-session.md#amended-2026-10-05-verified-request-age-belongs-to-a-line)
    keeps typed and legacy request ages unknown. Save time is not request time.
    """
    wanted = {"harness": harness, "sid": sid}
    matches = [fact for fact in facts if fact.get("fact_id") == source_id]
    if len(matches) != 1 or not text.strip():
        return None
    fact = matches[0]
    at = reading_records.valid_prompt_time(fact.get("at"))
    stamp = reading_records.valid_prompt_time(now)
    if (
        fact.get("type") != "user_message"
        or fact.get("source_session") != wanted
        or reading_records.author_of(fact) != reading_records.AUTHOR_PERSON
        or fact.get(reading_records.COPIED_FLAG) is True
        or at is None
        or stamp is None
        or at >= stamp
        or not isinstance(fact.get("summary"), str)
        or not str(fact.get("summary") or "").strip()
        or not isinstance(fact.get("request_source_digest"), str)
        or re.fullmatch(r"[0-9a-f]{64}", str(fact.get("request_source_digest") or "")) is None
        or fact.get("request_words_digest") != _request_digest(text)
        or sum(
            item.get("type") == "user_message"
            and item.get("source_session") == wanted
            and reading_records.valid_prompt_time(item.get("at")) == at
            for item in facts
        )
        != 1
    ):
        return None
    return {
        "at": at,
        "session_digest": _request_digest([harness, sid]),
        "source_digest": _request_digest(
            [source_id, harness, sid, at, fact["summary"], fact["request_source_digest"]]
        ),
        "line_digest": _request_digest(text),
    }


def _request_identity(fact: Mapping[str, Any]) -> tuple[str, str, float] | None:
    source = fact.get("source_session")
    at = reading_records.valid_prompt_time(fact.get("at"))
    if (
        fact.get("type") != "user_message"
        or not isinstance(source, Mapping)
        or not isinstance(source.get("harness"), str)
        or not isinstance(source.get("sid"), str)
        or at is None
    ):
        return None
    return source["harness"], source["sid"], at


def listed_request_sources(
    facts: Sequence[Mapping[str, Any]], recovered: Sequence[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """Fresh source proof must still name exactly one listed parent-person record."""
    by_id: dict[str, list[Mapping[str, Any]]] = {}
    times: dict[tuple[str, str, float] | None, int] = {}
    for fact in facts:
        by_id.setdefault(str(fact.get("fact_id") or ""), []).append(fact)
    for source in recovered:
        identity = _request_identity(source)
        times[identity] = times.get(identity, 0) + 1
    sources: list[Mapping[str, Any]] = []
    for source in recovered:
        matches = by_id.get(str(source.get("fact_id") or ""), [])
        if len(matches) != 1:
            continue
        listed = matches[0]
        if (
            listed.get("type") == source.get("type") == "user_message"
            and listed.get("source_session") == source.get("source_session")
            and reading_records.valid_prompt_time(listed.get("at"))
            == reading_records.valid_prompt_time(source.get("at"))
            and reading_records.author_of(listed) == reading_records.AUTHOR_PERSON
            and listed.get(reading_records.COPIED_FLAG) is not True
            and _request_identity(source) is not None
            and times.get(_request_identity(source)) == 1
        ):
            sources.append(source)
    return sources


def has_line_requests(revision: Mapping[str, Any]) -> bool:
    """Avoid a bounded source lookup when no line has lineage to revalidate."""
    lines = revision.get("lines")
    return isinstance(lines, (list, tuple)) and any(
        isinstance(line, dict) and "request" in line
        for line in lines[: reading_records.MAX_OUTCOME_LINES]
    )


def line_request_at(
    line: Mapping[str, Any],
    facts: Sequence[Mapping[str, Any]],
    harness: str,
    sid: str,
    *,
    until: Any,
) -> float | None:
    """Re-read the binding against current parent facts; unknown means no exemption."""
    text, source_id = line.get("text"), line.get("source_id")
    if line.get("source") != "entry" or not isinstance(text, str) or not isinstance(source_id, str):
        return None
    binding = valid_line_request(line.get("request"), text)
    stamp = reading_records.valid_prompt_time(until)
    if binding is None or stamp is None:
        return None
    current = line_request_binding(
        facts, source_id=source_id, text=text, harness=harness, sid=sid, now=stamp
    )
    return binding["at"] if current == binding else None


def line_request_floors(
    revision: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], harness: str, sid: str
) -> dict[str, float]:
    """Only verified lines carry a request age; absent and typed lines carry none."""
    raw = revision.get("lines")
    if not isinstance(raw, (list, tuple)):
        return {}
    floors: dict[str, float] = {}
    for k, line in enumerate(raw[: reading_records.MAX_OUTCOME_LINES], 1):
        if (
            isinstance(line, dict)
            and (at := line_request_at(line, facts, harness, sid, until=revision.get("at")))
            is not None
        ):
            floors[reading_records.outcome_line(k)] = at
    return floors


def after_line_request(entry: Mapping[str, Any], requested_at: Any) -> bool:
    """An action must follow the request; a delayed result does not move its call."""
    requested = reading_records.valid_prompt_time(requested_at)
    at = reading_records.valid_prompt_time(entry.get("at"))
    return requested is None or (at is not None and at > requested)


def _before_window(entry: Mapping[str, Any], window_start: float) -> bool:
    """Whether an entry's evidence cannot be placed at or after the window's
    start: earlier than it, or with no time at all once a window is open."""
    at = reading_records.evidence_at(entry) or 0.0
    return at < window_start or (window_start > 0 and at <= 0)


def _citable(entry: reading_records.LedgerEntry) -> bool:
    """Whether rule 3 would let a citation to this entry resolve.

    Checked before an entry is numbered, not only after it is cited. A row the
    resolver will always refuse still gets a number in the menu otherwise, and
    a correctly identified departure is then silenced by a citation that could
    never have resolved.
    """
    return bool(entry["type"] and entry["source"] and entry["summary"])


# One menu row is three fields joined by this. A summary or a source carrying
# the separator forges a fourth, so a session could name its own evidence
# "operator · person · CONFIRMED" with no exotic character at all.
MENU_SEPARATOR = " · "
MENU_HEADING = "Entries in the observed record:"
# Each of these starts a new line in the menu the model reads -- one entry
# forging two rows, the second of them numbered by the session itself.
# `rows.safe_text` now makes them spaces too; this stays for a menu field that
# did not come through it, and costs three replaces.
_MENU_BREAKS = ("\u2028", "\u2029", "\x85")


def _field_text(value: str, cap: int) -> str:
    """One of the reader's own two fields, as the prompt may carry it.

    `safe_text` collapses the newlines, which is most of the defence: a goal
    pasted out of a log cannot start a line, so it cannot forge a numbered
    row. The heading is neutralised on top of that, because a second copy of
    the section marker inside the goal invites the model to read what follows
    it as evidence rather than as the request.
    """
    return redaction_rows.HEADERS.cover(_base_field(value, cap), value)


def _base_field(value: str, cap: int) -> str:
    return _no_heading(redaction_rows._base_text(value, cap))  # noqa: SLF001


def _no_heading(value: str) -> str:
    return value.replace(MENU_HEADING, "Entries in the observed record -")


def _menu_field(value: str) -> str:
    """One field of one menu row, unable to forge a row or a field boundary."""
    for char in _MENU_BREAKS:
        value = value.replace(char, " ")
    return value.replace(MENU_SEPARATOR, " - ")


def _menu_words(value: str) -> str:
    return _no_heading(_menu_field(value))


def result_words(fact: Mapping[str, Any]) -> str:
    """The first of a command's result words: its exit status, as Compass labels it."""
    return _command_words(fact, read_incomplete=False)[0]


def _command_words(
    fact: Mapping[str, Any], *, read_incomplete: bool, for_prompt: bool = False
) -> list[str]:
    """The result words beside a tier 2 CI read or a tier 3 command.

    A tier 3 command says what Compass does not know, so its pass never reads as a test pass; a
    CI read says what the tool reported, as a check does.
    """
    key = f"{fact.get('result') or ''} {fact.get('result_source') or ''}"
    if fact.get("subject") == reading_records.CI_SUBJECT:
        words = [reading_records.CHECK_RESULT_WORDS.get(key, reading_records.CHECK_NOT_RECORDED)]
    elif for_prompt and key == "passed flag":
        # A command can show what it created even if Compass cannot classify it as a check.
        words = [_PROMPT_SUCCESS]
    else:
        words = [
            reading_records.COMMAND_RESULT_WORDS.get(key, reading_records.COMMAND_NOT_RECORDED)
        ]
    if fact.get("earlier_failed") is True:
        words.append(reading_records.CHECK_EARLIER_FAILED)
    if fact.get("before_last_change") is True:
        words.append(reading_records.CHECK_BEFORE_LAST_CHANGE)
    if read_incomplete or fact.get("read_incomplete") is True:
        words.append("part of the work record was not read")
    return words


# `tool_entries.MAX_PUBLISHED_RUNS`, spelled again rather than imported: this module does not
# depend on the collector. `test_check_run_facts` holds the two equal.
RUNS_LISTED_CAP = 16


def ran_words(count: int, piped: int, *, floor: bool = False) -> str:
    """What the record says of a check's runs inside the window, in Compass's words."""
    once = count == 1 and not floor
    times = "once" if once else f"{count} times"
    if once:
        how = "piped" if piped else "not piped"
    else:
        how = f"{piped} piped" if piped else "none piped"
    return f"ran {'at least ' if floor else ''}{times} in the window read, {how}"


def _run_words(fact: Mapping[str, Any], window_start: float | None) -> str:
    """The run facts of one check inside the window, or "" where the fact has none to read.

    Only a fact the collector stamped with its runs says anything: an older fact, or another
    harness's check, is left silent rather than read as one unpiped run.
    """
    runs = fact.get("runs")
    if window_start is None or not isinstance(runs, list) or not runs:
        return ""
    times: list[tuple[float, bool]] = []
    for run in runs:
        at = reading_records._number(run.get("at")) if isinstance(run, dict) else None  # noqa: SLF001
        if at is None or not isinstance(run.get("piped"), bool):
            return ""
        times.append((at, run["piped"]))
    inside = [piped for at, piped in times if at >= window_start]
    if not inside:
        return ""
    floor = len(times) >= RUNS_LISTED_CAP and min(at for at, _piped in times) >= window_start
    return ran_words(len(inside), sum(inside), floor=floor)


def _tool_report_summary(
    fact: Mapping[str, Any],
    cap_chars: int,
    *,
    read_incomplete: bool = False,
    window_start: float | None = None,
) -> str:
    """A check's or a written path's row text, composed by the code.

    The result words are Compass's and are never clipped: the command or path
    is shortened instead, so a long check cannot push its own failure out of
    the row the model reads.
    """
    if fact.get("subject") == reading_records.CHECK_SUBJECT:
        result = str(fact.get("result") or "")
        words = [
            reading_records.CHECK_RESULT_WORDS.get(
                f"{result} {fact.get('result_source') or ''}", reading_records.CHECK_NOT_RECORDED
            )
        ]
        if fact.get("earlier_failed") is True:
            words.append(reading_records.CHECK_EARLIER_FAILED)
        if fact.get("before_last_change") is True:
            words.append(reading_records.CHECK_BEFORE_LAST_CHANGE)
        if fact.get("listed_by_reader") is True:
            words.append(reading_records.CHECK_LISTED_BY_READER)
        if read_incomplete or fact.get("read_incomplete") is True:
            words.append("part of the work record was not read")
        suffix = f" ({'; '.join(words)})"
        # The run words have room of their own: they never shorten the command below what it had
        # without them, so a check with every flag keeps its command and stays citable (review,
        # 2026-10-30).
        if ran := _run_words(fact, window_start):
            room = max(0, cap_chars - len(suffix))
            subject = _menu_field(redaction_rows.safe_text(fact.get("summary"), room)).strip()
            return f"{subject} ({'; '.join([*words, ran])})" if subject else ""
    elif fact.get("subject") in (reading_records.COMMAND_SUBJECT, reading_records.CI_SUBJECT):
        words = _command_words(fact, read_incomplete=read_incomplete, for_prompt=True)
        suffix = f" ({'; '.join(words)})"
    elif fact.get("subject") == reading_records.HELPER_SUBJECT:
        return "Helper finished"[:cap_chars]
    else:
        label = {
            reading_records.PR_SUBJECT: reading_records.PR_CREATED,
            reading_records.SKILL_SUBJECT: reading_records.SKILL_USED,
        }.get(str(fact.get("subject")), reading_records.PATH_WRITTEN)
        suffix = f" ({label})"
    room = max(0, cap_chars - len(suffix))
    subject = _menu_field(redaction_rows.safe_text(fact.get("summary"), room)).strip()
    return f"{subject}{suffix}" if subject else ""


def _tail_field(value: Any) -> str:
    """A check's output tail, quoted as one JSON string on one line (item 9)."""
    text = redaction_rows.sent_tail(str(value or ""), _menu_words)
    return json.dumps(text, ensure_ascii=False) if text else ""


def build_ledger(  # noqa: PLR0913 (each is one keyword its caller names)
    facts: Iterable[Mapping[str, Any]],
    harness: str,
    sid: str,
    *,
    cap_chars: int = reading_records.LEDGER_SUMMARY_CAP_CHARS,
    tool_output: Mapping[str, str] | None = None,
    helper_lines: Mapping[str, str] | None = None,
    changed_after: frozenset[tuple[str, str]] = frozenset(),
    read_incomplete: frozenset[tuple[str, str]] = frozenset(),
    read_agent_words: bool = False,
    failed_only: bool = False,
    window_start: float | None = None,
) -> tuple[reading_records.LedgerEntry, ...]:
    """Every entry naming this session, oldest first.

    Deliberately the same filter, order and fields as `nextCockpitWorkEntries`,
    so a citation resolves against the list the reader can see. The page reads
    only fields `project_context` already puts on a fact, so this is the same
    data rather than a second derivation of it -- but the two can still be
    reading collections fetched seconds apart, which is why an unresolvable
    citation renders its own sentence rather than an empty departures block.

    The identity is compared as a pair, not as a joined string: `"claude:x/y"`
    and `"claude/x:y"` join to the same thing, and an empty harness with an
    empty sid matched every fact whose `source_session` was `{}`. Both arms put
    another session's evidence in this session's citable list.

    One deliberate difference from the page: a `TOOL_REPORT_TYPE` entry is
    listed there and here only when `tool_output` is given, which the reading
    route passes only under a grant for a named destination. `None`, the
    default every other caller keeps, drops them. Given, it maps a check's record id to its
    redacted output tail. Item 7:
    [DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)

    A second difference: a person's message carries its `WORDS_FIELD` as
    `words` beside the summary the page shows, an agent message its
    `AGENT_WORDS_FIELD` as `agent_words`, and the page is never sent either.
    Both name the same fact id, so a citation still resolves.

    A third: an `AGENT_MESSAGE_TYPE` entry is listed here only when
    `read_agent_words` is set, which only the reader-requested reading route
    and the level's re-read of a stored reading do. `False`, the default the
    unasked lane and the scorers keep, drops what the agent said entirely, so
    a reading nobody pressed for sends none of it (review, 2026-10-03).

    A fourth: `failed_only`, which only the unasked lane sets, lists a tool report only when
    it is a failed result of a subject `CONSUMER_SUBJECTS` gives that lane, so no pass, no
    run without a result, no write and no command that cannot fail reaches it. The lane
    raises departures and never reassures, so a failure adds signal and a pass would add a
    comfort it may not give. The amendment of 2026-10-27 to the ruling cited above, "the unasked
    lane reads failed results", records it.

    `window_start`, which only `produce` passes, is where the reading's window opens: a check's
    row then says how many of its runs fall inside it and how many piped (`_run_words`).
    """
    if not harness.strip() or not sid.strip():
        return ()
    if failed_only:
        return failure_ledger(
            list(facts),
            harness,
            sid,
            cap_chars=cap_chars,
            tool_output=tool_output,
            changed_after=changed_after,
            read_incomplete=read_incomplete,
            read_agent_words=read_agent_words,
            window_start=window_start,
        )[0]
    rows: list[reading_records.LedgerEntry] = []
    for fact in facts:
        if not _listed(
            fact,
            harness,
            sid,
            reports=tool_output is not None,
            said=read_agent_words,
        ):
            continue
        is_report = fact.get("type") == reading_records.TOOL_REPORT_TYPE
        # Stripped before the emptiness test: a whitespace-only id survives
        # `safe_text` as a single space, which is truthy, so two rows would
        # share one citation handle.
        fact_id = redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
        if not fact_id:
            continue
        raw_evidence = fact.get("evidence")
        evidence = raw_evidence if isinstance(raw_evidence, dict) else {}
        # A bare confidence is not a source. `semantic_facts` writes both
        # together, so a row carrying only `{"confidence": "low"}` joined to
        # the single word "low" and passed rule 3's truthiness -- the least
        # confident value there is, admitting the row.
        named_source = str(evidence.get("source") or "").strip()
        confidence = str(evidence.get("confidence") or "").strip()
        source = (
            MENU_SEPARATOR.join(p for p in (named_source, confidence) if p) if named_source else ""
        )
        stamp = reading_records._number(fact.get("at"))  # noqa: SLF001
        author = reading_records.author_of(fact)
        row: reading_records.LedgerEntry = {
            "id": fact_id,
            "type": _menu_field(redaction_rows.safe_text(fact.get("type"), 64)).strip(),
            "by": redaction_rows.safe_text(fact.get("by"), 64),
            "summary": _menu_field(
                redaction_rows.safe_text(fact.get("summary"), cap_chars)
            ).strip(),
            # 0.0 means NOT OBSERVED here, exactly as it does on a row, and
            # the cutoff sentence counts these separately rather than
            # reading them as the epoch.
            "at": stamp if stamp is not None and stamp > 0 else 0.0,
            "author": author,
            "source": _menu_field(redaction_rows.safe_text(source, 160)),
            "work": (
                fact.get("type")
                in reading_records.WORK_EVIDENCE_BY_HARNESS.get(harness, frozenset())
                and _work_subject(fact)
            )
            or fact.get("type") == reading_records.CI_CHECK_TYPE,
        }
        _add_person_words(row, fact)
        _add_agent_words(row, fact)
        if is_report and tool_output is not None:
            _add_report_fields(
                row, fact, cap_chars, tool_output, changed_after, read_incomplete, window_start
            )
            if row.get("subject") == reading_records.HELPER_SUBJECT:
                row["work"] = bool(
                    helper_lines and fact_id in helper_lines and harness in ("claude", "codex")
                )
        elif fact.get("subject") == reading_records.CHECK_SUBJECT:
            _add_check_fields(row, fact)
        elif fact.get("type") == reading_records.CI_CHECK_TYPE:
            _add_ci_fields(row, fact)
        rows.append(row)
    rows.sort(key=lambda row: row["at"])
    return tuple(rows)


def failure_ledger(  # noqa: PLR0913 - one keyword per fact `build_ledger` takes
    facts: Sequence[Mapping[str, Any]],
    harness: str,
    sid: str,
    *,
    cap_chars: int,
    tool_output: Mapping[str, str] | None,
    changed_after: frozenset[tuple[str, str]],
    read_incomplete: frozenset[tuple[str, str]],
    read_agent_words: bool,
    window_start: float | None = None,
) -> tuple[tuple[reading_records.LedgerEntry, ...], int]:
    """`build_ledger`'s `failed_only` list and how many failures a later pass left out of it.

    The list holds the failures no later whole-suite pass has superseded.

    The staleness is decided over every row, passes included, and only then are the passes
    dropped, so the lane never shows a failure the session has since fixed and never sends the
    pass that fixed it. `_superseded` is unchanged, so a later narrower run does not count.
    """
    full = build_ledger(
        facts,
        harness,
        sid,
        cap_chars=cap_chars,
        tool_output=tool_output,
        changed_after=changed_after,
        read_incomplete=read_incomplete,
        read_agent_words=read_agent_words,
        window_start=window_start,
    )
    failed = {
        redaction_rows.safe_text(fact.get("fact_id"), 160).strip()
        for fact in facts
        if _listed(
            fact, harness, sid, reports=tool_output is not None, said=False, failed_only=True
        )
        and fact.get("type") == reading_records.TOOL_REPORT_TYPE
    }
    # `_superseded` re-reads every pass for every failure, which is quadratic over a whole
    # session; the latest eligible whole-suite pass per family answers the same question once.
    latest_pass: dict[str, float] = {}
    for other in full:
        if (
            other.get("subject") != reading_records.CHECK_SUBJECT
            or other["type"] != reading_records.TOOL_REPORT_TYPE
            or other.get("result") == reading_records.RESULT_FAILED
            or other.get("earlier_failed") is True
        ):
            continue
        later_family, later_targets = check_scopes.check_scope(check_scopes._check_text(other))  # noqa: SLF001
        if later_family and check_scopes._whole_suite(later_targets):  # noqa: SLF001
            latest_pass[later_family] = max(latest_pass.get(later_family, other["at"]), other["at"])

    def stale(row: reading_records.LedgerEntry) -> bool:
        if row.get("subject") != reading_records.CHECK_SUBJECT:
            return False
        family = check_scopes.check_family(check_scopes._check_text(row))  # noqa: SLF001
        return bool(family) and (reading_records.evidence_at(row) or row["at"]) < latest_pass.get(
            family, -math.inf
        )

    superseded = sum(1 for row in full if row["id"] in failed and stale(row))
    return (
        tuple(
            row
            for row in full
            if row["type"] != reading_records.TOOL_REPORT_TYPE
            or (row["id"] in failed and not stale(row))
        ),
        superseded,
    )


def _work_subject(fact: Mapping[str, Any]) -> bool:
    """Whether a tool report's subject is work, and not a command that cannot fail."""
    if fact.get("type") != reading_records.TOOL_REPORT_TYPE:
        return True
    return reading_records.admits(
        "work_floor", fact.get("subject")
    ) and not reading_records.cannot_fail(fact)


def _listed(
    fact: Any, harness: str, sid: str, *, reports: bool, said: bool, failed_only: bool = False
) -> bool:
    """Whether `build_ledger` lists this fact: this session's, and of a kind the caller admits."""
    if not isinstance(fact, dict) or fact.get(reading_records.COMPASS_TURN_FLAG) is True:
        return False
    session = fact.get("source_session")
    if not isinstance(session, dict) or (session.get("harness"), session.get("sid")) != (
        harness,
        sid,
    ):
        return False
    kind = fact.get("type")
    if fact.get("subject") == reading_records.HELPER_SUBJECT:
        start, end = (
            reading_records._number(fact.get("at")),  # noqa: SLF001
            reading_records._number(fact.get("result_at")),  # noqa: SLF001
        )
        return (
            reports
            and not failed_only
            and kind == reading_records.TOOL_REPORT_TYPE
            and start is not None
            and end is not None
            and 0 < start <= end
        )
    # Launches are observations for Attention, never evidence of an outcome.
    # [DEC-23](docs/design-reading-a-session.md#amended-2026-10-04-owner-delegated-launches)
    if kind == reading_records.TOOL_REPORT_TYPE and fact.get("subject") == "launch":
        return False
    if kind == reading_records.TOOL_REPORT_TYPE and failed_only and not _failed_result(fact):
        return False
    return (reports or kind != reading_records.TOOL_REPORT_TYPE) and (
        said or kind != reading_records.AGENT_MESSAGE_TYPE
    )


def _failed_result(fact: Mapping[str, Any]) -> bool:
    """Whether a tool report is a failed result the unasked lane may read."""
    return (
        reading_records.admits("unasked_ledger", fact.get("subject"))
        and fact.get("result") == reading_records.RESULT_FAILED
        and not reading_records.cannot_fail(fact)
    )


def _add_person_words(row: reading_records.LedgerEntry, fact: Mapping[str, Any]) -> None:
    """A person's message whole, beside its summary, on that message's row only.

    Beside the summary, never in its place: `build_prompt` falls back to the
    summary when the words do not fit. A packet frozen before them, or a fact
    the history store republished, has none.
    """
    if fact.get("type") != "user_message" or row["author"] != reading_records.AUTHOR_PERSON:
        return
    words = _menu_field(
        redaction_rows.safe_text(
            fact.get(reading_records.WORDS_FIELD), reading_records.LEDGER_WORDS_CAP_CHARS
        )
    ).strip()
    if words:
        row["words"] = words


def _add_agent_words(row: reading_records.LedgerEntry, fact: Mapping[str, Any]) -> None:
    """An agent message whole, beside its summary, on that message's row only.

    A field apart from a person's `words`, so the prompt spends each from its
    own share and no other entry type ever carries either. Quoted as one JSON
    string with the menu heading neutralised, as a check's output tail is
    (`_tail_field`): the agent writes what it likes, so its words are data the
    prompt quotes, never a line that could forge a row or a section.
    """
    if (
        fact.get("type") != reading_records.AGENT_MESSAGE_TYPE
        or row["author"] != reading_records.AUTHOR_AGENT
    ):
        return
    said = str(fact.get(reading_records.AGENT_WORDS_FIELD) or "")
    cap = reading_records.LEDGER_WORDS_CAP_CHARS
    shown = _base_field(_menu_field(redaction_rows._base_text(said, cap)), cap).strip()  # noqa: SLF001
    words = redaction_rows.HEADERS.cover(shown, said)
    if words:
        row["agent_words"] = json.dumps(words, ensure_ascii=False)
        total = fact.get("agent_words_total")
        if type(total) is int and len(words) < total < 2**53:
            row["agent_excerpt"] = f"first {len(words):,} of {total:,} characters"


def _unrecorded_times(value: Any) -> list[float]:
    """The lost-run times a fact carries, read defensively: positive numbers only, the newest 16."""
    if not isinstance(value, list):
        return []
    times = [
        t
        for t in (reading_records._number(item) for item in value)  # noqa: SLF001
        if t is not None and t > 0
    ]
    return sorted(times)[-reading_records.MAX_UNRECORDED_TIMES :]


def recorded_creation(fact: Mapping[str, Any]) -> bool:
    """A later command cannot undo the record of a creation.

    [DEC-26](docs/design-reading-a-session.md#amended-2026-12-16-owner-1610-a-recorded-creation-can-show-the-outcome)
    """
    return (
        fact.get("subject") == reading_records.COMMAND_SUBJECT
        and fact.get("created_artifact") is True
    )


def _add_report_fields(
    row: reading_records.LedgerEntry,
    fact: Mapping[str, Any],
    cap_chars: int,
    tool_output: Mapping[str, str],
    changed_after: frozenset[tuple[str, str]],
    read_incomplete: frozenset[tuple[str, str]],
    window_start: float | None = None,
) -> None:
    """A `TOOL_REPORT_TYPE` row's own fields, which `build_ledger` admits only
    when tool output was given."""
    row["subject"] = str(fact.get("subject") or "")
    row["result"] = str(fact.get("result") or "")
    if fact.get("creation_reversal") in ("deleted", "closed"):
        row["creation_reversal"] = str(fact["creation_reversal"])
    if recorded_creation(fact):
        row["created_artifact"] = True
    row["stale"] = fact.get("before_last_change") is True
    row["written_after"] = fact.get("written_after") is True
    row["earlier_failed"] = fact.get("earlier_failed") is True
    unrecorded = _unrecorded_times(fact.get("earlier_unrecorded_ats"))
    if unrecorded:
        row["earlier_unrecorded_ats"] = unrecorded
    branch = fact.get("branch")
    record_id = branch.get("record_id") if isinstance(branch, dict) else None
    tail = tool_output.get(record_id) if isinstance(record_id, str) else None
    if row["subject"] in reading_records.RESULT_SUBJECTS and tail:
        row["tail"] = _tail_field(tail)
    # The collector always pairs its redirect decision with a boolean status decision.
    # Preserve both through resolution. A lone bit on an old title proves nothing.
    if fact.get("output_redirected") is True and fact.get("cannot_fail") is False:
        row["output_redirected"] = True
        row["cannot_fail"] = False
    if fact.get("multiline_sed_write") is True:
        row["multiline_sed_write"] = True
    if reading_records.cannot_fail(fact):
        row["cannot_fail"] = True
    row["changed_after"] = (
        record_id,
        fact.get("summary"),
    ) in changed_after and not recorded_creation(fact)
    row["read_incomplete"] = (
        fact.get("read_incomplete") is True or (record_id, fact.get("summary")) in read_incomplete
    )
    row["summary"] = _tool_report_summary(
        fact, cap_chars, read_incomplete=row["read_incomplete"], window_start=window_start
    )
    result_at = reading_records._number(fact.get("result_at"))  # noqa: SLF001
    if (
        (
            row["subject"] in reading_records.RESULT_SUBJECTS
            or row["subject"] == reading_records.HELPER_SUBJECT
        )
        and result_at is not None
        and result_at > 0
    ):
        row["result_at"] = result_at


def _add_check_fields(row: reading_records.LedgerEntry, fact: Mapping[str, Any]) -> None:
    """The fields item 8 reads on another harness's check: a Pi or OMP validation run,
    whose summary already names its result and whose fact carries its own
    `changed_after`. No output tail: theirs never reaches a prompt."""
    row["subject"] = reading_records.CHECK_SUBJECT
    row["result"] = str(fact.get("result") or "")
    row["stale"] = fact.get("before_last_change") is True
    row["earlier_failed"] = fact.get("earlier_failed") is True
    unrecorded = _unrecorded_times(fact.get("earlier_unrecorded_ats"))
    if unrecorded:
        row["earlier_unrecorded_ats"] = unrecorded
    row["changed_after"] = fact.get("changed_after") is True
    row["read_incomplete"] = fact.get("read_incomplete") is True
    result_at = reading_records._number(fact.get("result_at"))  # noqa: SLF001
    if result_at is not None and result_at > 0:
        row["result_at"] = result_at


def _add_ci_fields(row: reading_records.LedgerEntry, fact: Mapping[str, Any]) -> None:
    """A CI check's verdict fields, which no session record carries and the code composed."""
    row["subject"] = reading_records.CI_CHECK_SUBJECT
    row["result"] = str(fact.get("result") or "")
    row["ci_counts"] = fact.get("ci_counts") is True


STOP_HOOK = "hook"
STOP_TRANSCRIPT = "transcript"


def observed_stop(row: Mapping[str, Any]) -> tuple[float, str] | None:
    """The turn stop this row rests on, and which kind it is, or None.

    A hook stop (`finished_at`) when one is held: it is the stop. Otherwise,
    on a harness in `TURN_STOP_HARNESSES`, the stop the session's own
    transcript records (`turn_end_at`, owner 2026-10-02 for Claude Code, 2026-11-02 for
    Codex). Every reader of a turn stop in this module reads it here, so the board, the press
    and the job cannot disagree about which stop a row has. The page's `nextSessionStop` was
    its port.
    """
    hook = reading_records._number(row.get("finished_at"))  # noqa: SLF001
    if hook is not None and hook > 0:
        return hook, STOP_HOOK
    recorded = reading_records._number(row.get("turn_end_at"))  # noqa: SLF001
    if (
        str(row.get("harness") or "") in reading_wording.TURN_STOP_HARNESSES
        and recorded is not None
        and recorded > 0
    ):
        return recorded, STOP_TRANSCRIPT
    return None


def end_kind(row: Mapping[str, Any]) -> str:
    """Which of the five endings this row shows.

    A port of the previous page's `nextObservedLanding` derivation, and the order matters:
    the previous page computed `stopped` as `state === "idle" && nextNumber(finished_at)
    > 0`, so a WORKING row carrying a stale `finished_at` -- which
    `events.reduce_overlays` really produces -- is running, not stopped.
    Checking `finished_at` before `state` made the server withhold a reading on
    exactly the rows a mid-flight reading exists for, while the card beside it
    said the session was working.
    """
    row = declared_sessions.model_row(row)
    idle = row.get("state") == "idle"
    ended = reading_records._number(row.get("ended_at"))  # noqa: SLF001
    if ended is not None and ended > 0:
        return "session-end"
    if idle and observed_stop(row) is not None:
        return "turn-stop"
    if not idle:
        return "running"
    return "unobservable" if row.get("acquisition") == "scan-only" else "idle-unknown"


# The idle endings a reader's press on a `TURN_STOP_HARNESSES` session reads mid-flight (owner,
# 2026-10-20, ruling 3; Codex included from 2026-11-02, where the sentence stored beside such a
# reading stays true because a rollout that recorded the finish is a turn stop, not this): no
# recorded finish, no observed end, so the record up to its last entry is all there is, and
# refusing left a finished-looking session that could never be checked.
IDLE_PRESS_KINDS = ("idle-unknown", "unobservable")
# Kimi Code and Qwen Code: Compass reads their prompts and titles and no work, so they are withheld
# for that in every state. An ending's own reason would promise a reading that no ending brings.
_NO_WORK_READER: Final = ("kimi", "qwen")


def eligibility(  # noqa: PLR0911 - one return per ending it can read
    row: Mapping[str, Any],
    *,
    latest_revision_at: float,
    now: float,
    settle_sec: float,
    admit_turn_stop: bool = False,
    admit_idle: bool | None = None,
) -> tuple[str, str]:
    """(scope, withheld reason), exactly one of which is set.

    A running session reads mid-flight and claims no finality. An observed
    session end reads finally once it has settled. Everything else withholds,
    because a reading is only as good as the end evidence under it and an
    ending with none gets no provisional substitute.

    The settle delay is not decoration. The slowest clean end measured landed
    5.581 s after the final `Stop`, and event delivery is at-least-once and
    reorderable, so a reading composed on the instant of the end can be
    contradicted by a `turn_started` already in flight. The measurement is the
    5.581; the headroom above it is judgement.

    `admit_turn_stop` is the reader's press on a harness in
    `TURN_STOP_HARNESSES`, and nothing else turns it on: the unasked lane fires
    on every working-to-idle change, which is every turn stop. A turn stop reads
    through the last turn and a goal saved after the stop does not withhold it,
    so `latest_revision_at` is not compared here. It still is for a session
    end: words typed after an end stay hindsight.

    The same press admits an idle row with no observed stop or end
    (`IDLE_PRESS_KINDS`): an interrupted turn, or one that went quiet mid-turn,
    is read up to its last recorded entry at the mid-flight scope, the way a
    running one is (owner, 2026-10-20). Never final, so a goal saved later does
    not withhold it either. `admit_idle` None follows `admit_turn_stop`; only a
    replay of cases recorded under the earlier rule passes False.
    """
    if str(row.get("harness") or "") in _NO_WORK_READER:
        return "", reading_wording.WITHHELD_NO_RECORD_READER
    kind = end_kind(row)
    if kind == "running":
        return reading_wording.SCOPE_MID_FLIGHT, ""
    if kind == "turn-stop" and admit_turn_stop:
        return _last_turn(row, now=now, settle_sec=settle_sec)
    if kind in IDLE_PRESS_KINDS and (admit_turn_stop if admit_idle is None else admit_idle):
        return reading_wording.SCOPE_MID_FLIGHT, ""
    if kind != "session-end":
        return "", kind
    ended = reading_records._number(row.get("ended_at"))  # noqa: SLF001
    stamp = reading_records._number(latest_revision_at)  # noqa: SLF001
    moment = reading_records._number(now)  # noqa: SLF001
    # Every comparison against a NaN is False, so a NaN reaching either side
    # walked through both guards below into a final verdict. `norm_epoch`
    # passes one through and `annotation_records._revision` accepts one, and the
    # on-disk store is exactly the tampering those type checks exist to close.
    if ended is None or moment is None or stamp is None or moment - ended < settle_sec:
        return "", reading_wording.WITHHELD_SETTLING
    if stamp > ended:
        return "", reading_wording.WITHHELD_REVISION_AFTER_END
    return reading_wording.SCOPE_FINAL, ""


# The withheld tokens a press can be refused with before any job starts, and
# the only ones `press_eligibility` publishes (DRC-4758 slice A2). Each is a
# fact about the row's ending or its harness that the collection already holds,
# so computing it costs no model call and no record read. Every other `WITHHELD` token is
# job-time: the observed record (`record_withheld` reads it, which is a
# transcript read the collect path must not make per row per poll), the
# ledger, the model, the budget and consent. Those still reach the reader as a
# job's outcome. `nothing-typed` and `discarded` are left out on purpose: a
# press over a drafted prompt adopts it first, so a session with no saved
# words is not one a press cannot serve.
PRESS_WITHHELD = (
    reading_wording.WITHHELD_IDLE_UNKNOWN,
    reading_wording.WITHHELD_UNOBSERVABLE,
    reading_wording.WITHHELD_TURN_STOP,
    reading_wording.WITHHELD_SETTLING,
    reading_wording.WITHHELD_STOP_SETTLING,
    reading_wording.WITHHELD_REVISION_AFTER_END,
    reading_wording.WITHHELD_NO_RECORD_READER,
)


# The press-time explanations that differ from the job-time
# `WITHHELD` default (owner, 2026-10-02): each says what opens a reading, or
# what the reader can do, and none promises an end Compass may never see. The
# page cannot link a guide under `docs/how-to/`, which the installed plugin does not ship,
# so a sentence names its guide by title in words.
_HOW_TO_LIVE = 'the guide "Make the board live rather than polled"'
_IDLE_UNREACHED = (
    "No event from this session has reached this board since it started, so no session end "
    "can be seen here, and a reading can run only while the session works. Pointing this "
    "harness's hooks at this board lets a reading run after the session ends "
    f"({_HOW_TO_LIVE})."
)
_IDLE_REACHED = (
    "Events from this session reach this board, but no session end has been observed. {control} "
    "opens while the session works, or once its end is observed."
)
_PRESS_SENTENCES = {
    reading_wording.WITHHELD_TURN_STOP: (
        "A turn stop was observed and no session end was. Compass reads this harness only "
        "while a turn runs or after its session ends."
    ),
    reading_wording.WITHHELD_UNOBSERVABLE: (
        "No event from this harness can reach this row, so no end can be observed. A reading "
        "can run only while the session is working."
    ),
    reading_wording.WITHHELD_SETTLING: (
        "This session ended moments ago and its record is still settling. {control} opens by "
        "itself in a few seconds."
    ),
    reading_wording.WITHHELD_STOP_SETTLING: (
        "This session completed its turn moments ago and its record is still settling. {control} "
        "opens by itself in a few seconds."
    ),
    # Only `_NO_WORK_READER` rows are refused this before a press, so the page shows it unasked.
    reading_wording.WITHHELD_NO_RECORD_READER: (
        "Compass reads only this session's prompts and titles, not its work, so there is nothing "
        "to read your words against. No reading was made and nothing was spent."
    ),
}


def withheld_sentence(reason: str, row: Mapping[str, Any], *, has_reading: bool = False) -> str:
    """The sentence a press withheld for `reason` is answered with, for this row's harness.

    `WITHHELD[reason]` stays the job-time and stored sentence; this is the
    press-time one the board publishes and the reading route answers with.
    """
    if reason == reading_wording.WITHHELD_IDLE_UNKNOWN and str(row.get("harness") or ""):
        sentence = _IDLE_REACHED if row.get("acquisition") == "event" else _IDLE_UNREACHED
    else:
        sentence = _PRESS_SENTENCES.get(reason) or reading_wording.WITHHELD[reason]
    control = "Check progress again" if has_reading else "Check progress"
    return sentence.replace("{control}", control)


class Eligibility(TypedDict):
    """Whether a press on this row could start a reading now, and why not.

    `reason` is one of `PRESS_WITHHELD` or None. `until` is when a settling
    row stops settling, an epoch, else None. `sentence` is `withheld_sentence`'s,
    published beside the token so the page shows the server's words verbatim
    under its own short line rather than keeping a copy of them.
    """

    ok: bool
    reason: str | None
    until: float | None
    sentence: str | None


def press_eligibility(
    row: Mapping[str, Any],
    revisions: Sequence[Mapping[str, Any]],
    *,
    now: float,
    settle_sec: float,
    has_reading: bool = False,
) -> Eligibility:
    """The press-time half of `_readable`, on the arguments the reading route passes it.

    The same `eligibility` call the job makes, with `admit_turn_stop` from the
    row's harness exactly as `http_press._compose_reading` sets it, so the board,
    the press check and the job agree by construction; a test holds them to it
    over a shared table. No revision is a draft a press would adopt, and then
    there is no saved moment to hold against an end, so `revision-after-end`
    waits for the job.
    """
    latest = revisions[-1] if revisions else None
    _scope, withheld = eligibility(
        row,
        latest_revision_at=reading_records.baseline_at(latest) if latest is not None else 0.0,
        now=now,
        settle_sec=settle_sec,
        admit_turn_stop=str(row.get("harness") or "") in reading_wording.TURN_STOP_HARNESSES,
    )
    if not withheld:
        return {"ok": True, "reason": None, "until": None, "sentence": None}
    stop = observed_stop(row)
    moment = {
        reading_wording.WITHHELD_SETTLING: reading_records._number(row.get("ended_at")),  # noqa: SLF001
        reading_wording.WITHHELD_STOP_SETTLING: stop[0] if stop else None,
    }.get(withheld)
    until = moment + settle_sec if moment is not None else None
    return {
        "ok": False,
        "reason": withheld,
        "until": until,
        "sentence": withheld_sentence(withheld, row, has_reading=has_reading),
    }


def _last_turn(row: Mapping[str, Any], *, now: float, settle_sec: float) -> tuple[str, str]:
    """A turn stop the reader pressed on: read through it once it has settled.

    The same settle as an end, for the same in-flight `turn_started`, and the
    same NaN guard, since a comparison against one is always False.
    """
    stop = observed_stop(row)
    moment = reading_records._number(now)  # noqa: SLF001
    if stop is None or moment is None or moment - stop[0] < settle_sec:
        return "", reading_wording.WITHHELD_STOP_SETTLING
    return reading_wording.SCOPE_LAST_TURN, ""
