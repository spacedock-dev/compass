"""Read-only projections for one Paseo panel and a workspace badge poll."""

from __future__ import annotations

import json
import os
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

from . import (
    analyze_diagnostics,
    board_explanations,
    drift_view,
    project_context,
    reading,
    reading_long_preview,
    records,
    row_progress,
)
from . import annotations as annotation_store
from . import io as runtime_io

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .aggregate import Application

CONTRACT_VERSION = 1
MAX_PAIRS = 50
type Pair = tuple[str, str]
type Row = dict[str, Any]

_SESSION_FIELDS = (
    "harness",
    "sid",
    "resume_id",
    "state",
    "state_detail",
    "ended_at",
    "annotation_binding_why",
    "annotation_goal",
    "annotation_goal_why",
    "annotation_goal_unreadable",
    "annotation_goal_source",
    "annotation_goal_source_at",
    "annotation_goal_saved_at",
    "annotation_at",
    "annotation_revision",
    "annotation_discarded_at",
    "annotation_reading_refused",
    "annotation_not_accurate",
    "annotation_reading_withheld",
    "annotation_reading_withheld_reason",
    "annotation_reading_withheld_at",
    "reading_eligibility",
)


def request(query: str, *, batch: bool) -> list[Pair]:
    try:
        fields = parse_qs(
            query, keep_blank_values=True, strict_parsing=True, max_num_fields=MAX_PAIRS
        )
    except ValueError:
        return []
    pairs: list[Pair] = []
    if batch and set(fields) == {"session"}:
        for value in fields["session"]:
            harness, _, sid = value.partition(":")
            pairs.append((harness, sid))
    elif (
        not batch
        and set(fields) == {"harness", "sid"}
        and all(len(v) == 1 for v in fields.values())
    ):
        pairs.append((fields["harness"][0], fields["sid"][0]))
    if any(
        h not in {"claude", "codex"} or not reading_long_preview.identity(h, s) for h, s in pairs
    ):
        return []
    return pairs


def matches(app: Application, board: Row, pairs: list[Pair]) -> dict[Pair, Row | None]:
    """Resolve all ids once. Even an exact native match needs a unique board key for presses."""
    wanted = {(h, s.lower()) for h, s in pairs}
    found: dict[Pair, Row | None] = {}
    duplicates: set[Pair] = set()
    seen: set[Pair] = set()
    owners = app.state.claude_transcript_owners
    for row in board["sessions"]:
        harness, sid = row_progress.identity(row)
        key = (harness, sid.lower())
        # A record exactly at the cap can itself be a clipped longer id.
        if harness == "codex" and len(sid) >= annotation_store.KEY_CAP_CHARS:
            duplicates.add(key)
        if key in seen or (harness == "claude" and sid in app.state.claude_transcript_collisions):
            duplicates.add(key)
        if harness == "claude" and owners is not None and row.get("resume_id"):
            path = owners.get(sid)
            if not path or os.path.basename(path) != row["resume_id"] + ".jsonl":
                duplicates.add(key)
        seen.add(key)
        # A row without a native id cannot prove that a longer id with this prefix is its own.
        keys = {key}
        if harness == "claude" and row.get("resume_id"):
            keys.add((harness, row["resume_id"].lower()))
        for name in keys & wanted:
            found[name] = None if name in found else row
    result = {}
    for pair in pairs:
        name = (pair[0], pair[1].lower())
        if name in found:
            row = found[name]
            result[pair] = row if row and (pair[0], row["sid"].lower()) not in duplicates else None
    return result


def citations(row: Row, view: Row, semantic: Any, record: list[Row] | None) -> list[Row]:
    labels = {
        fact_id: number or None
        for section in ("lines", "priors")
        for line in view.get(section, [])
        for fact_id, number in zip(line["cites"], line["numbers"], strict=True)
    }
    entries = drift_view.work_entries(row, drift_view.merged_facts(semantic, record))
    assessment = row.get("annotation_assessment") or {}
    entries.extend(drift_view.ci_entries(drift_view.reading_ci(assessment.get("ci"))))
    return [
        {
            "fact_id": fact.id,
            "type": fact.type,
            "summary": fact.summary,
            "number": labels[fact.id],
            "at": fact.at,
            "subject": fact.subject,
            "result": fact.result,
        }
        for fact in entries
        if fact.id in labels
    ]


def _history(app: Application, row: Row) -> list[Row] | None:
    if not row.get("annotation_revision"):
        return []
    entry = annotation_store.find(
        annotation_store.active(app.config, app.state), *row_progress.identity(row)
    )
    revisions = entry["revisions"] if entry else ()
    # Another save or discard can land between snapshot publication and this lookup.
    if not revisions or (revisions[-1]["n"], revisions[-1]["at"], revisions[-1]["goal"]) != (
        row["annotation_revision"],
        row.get("annotation_at"),
        row.get("annotation_goal"),
    ):
        return None
    history: list[Row] = []
    previous = ""
    for revision in revisions:
        goal = revision["goal"]
        if goal and goal != previous:
            history.append(
                {
                    "goal": goal,
                    "at": revision.get("goal_saved_at", revision["at"]),
                    "source": revision.get("goal_source", "typed"),
                    "source_at": revision.get("goal_source_at"),
                }
            )
        previous = goal
    if previous:
        history.pop()
    return history[::-1]


def _checks_left(policy: Row) -> int | None:
    # The policy can still carry the default limit when no ledger could be read.
    if policy.get("reason") in {"store-unavailable", "run-disabled"}:
        return None
    limit, used = policy.get("limit"), policy.get("used")
    if type(limit) is not int or type(used) is not int:
        return None
    if not 0 < limit < 2**53 or not 0 <= used < 2**53:
        return None
    return max(0, limit - used)


_UUID = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")


def _calls(record: Row, harness: str, at: float) -> list[tuple[str, float]]:
    if harness == "codex":
        payload = records.as_dict(record.get("payload"))
        item = records.as_dict(payload.get("item"))
        if (
            record.get("type") != "event_msg"
            or payload.get("type") != "item_completed"
            or not isinstance(item.get("id"), str)
        ):
            return []
        start = project_context._codex_ms(payload.get("started_at_ms"))  # noqa: SLF001
        end = project_context._codex_ms(payload.get("completed_at_ms"))  # noqa: SLF001
        return [(item["id"], start or end or at)]
    content = records.message_dict(record).get("content")
    if record.get("type") != "assistant" or not isinstance(content, list):
        return []
    return [
        (block["id"], at)
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "tool_use"
        and isinstance(block.get("id"), str)
    ]


def _tool_quotes(row: Row, context: Row, wanted: set[str]) -> dict[tuple[str, float], list[str]]:
    calls: dict[tuple[str, float], list[str]] = {}
    for fact in context.get("semantic", {}).get("facts", []):
        if fact.get("type") != "tool_report" or fact.get("fact_id") not in wanted:
            continue
        branch = records.as_dict(fact.get("branch"))
        call = branch.get("record_id")
        if isinstance(call, str) and row_progress.identity(branch) == row_progress.identity(row):
            calls.setdefault((call, fact["at"]), []).append(fact["fact_id"])
    return calls


def _transcript_rows(
    app: Application, row: Row, transcript: row_progress.Transcript
) -> Iterator[tuple[int, Row]]:
    harness, sid = row_progress.identity(row)
    config = app.config
    deadline = time.monotonic() + config.session_source_page_max_seconds
    with os.fdopen(runtime_io.open_harness(transcript.path), "rb") as source:
        info = os.fstat(source.fileno())
        if (info.st_dev, info.st_ino) != (transcript.device, transcript.inode):
            raise ValueError
        # Board numbers sort by time. A late write with an earlier date can move them.
        line = 0
        while source.tell() < transcript.size:
            raw = source.readline(config.session_source_line_max_bytes + 1)
            if (
                not raw
                or len(raw) > config.session_source_line_max_bytes
                or time.monotonic() > deadline
            ):
                raise ValueError
            line += 1
            record = json.loads(raw)
            if not isinstance(record, dict):
                raise TypeError
            if harness == "codex" and (line == 1 or record.get("type") == "session_meta"):
                payload = records.as_dict(record.get("payload"))
                if (
                    line != 1
                    or record.get("type") != "session_meta"
                    or (payload.get("id") or payload.get("session_id")) != sid
                ):
                    raise ValueError
                continue
            if harness == "claude" and record.get("sessionId", row.get("resume_id")) != row.get(
                "resume_id"
            ):
                raise ValueError
            yield line, record


def _entries_since(  # noqa: C901, PLR0912 - one bounded pass proves both answers
    app: Application,
    row: Row,
    context: Row,
    quotes: list[Row],
    transcript: row_progress.Transcript | None,
    checked_at: float | None,
) -> int | None:
    harness, sid = row_progress.identity(row)
    field = "uuid" if harness == "claude" else "ordinal"
    for quote in quotes:
        quote[field] = None
    config = app.config
    if (
        (not quotes and checked_at is None)
        or not transcript
        or transcript.size > config.session_source_page_max_bytes
    ):
        return None
    wanted = {q["fact_id"] for q in quotes}
    calls = _tool_quotes(row, context, wanted)
    times = {q["at"] for q in quotes if q["type"] in ("user_message", "agent_message")}
    found: dict[str, str | int | None] = {}
    uuids: set[str] = set()
    repeated: set[str] = set()
    count = 0
    dated = False
    messages_complete = True
    try:
        for line, record in _transcript_rows(app, row, transcript):
            uuid = record.get("uuid")
            if isinstance(uuid, str) and _UUID.fullmatch(uuid):
                if uuid.lower() in uuids:
                    repeated.add(uuid.lower())
                uuids.add(uuid.lower())
            else:
                uuid = None
            at = project_context._record_timestamp(record)  # noqa: SLF001
            if at is None:
                if "timestamp" in record or record.get("type") in (
                    "user",
                    "assistant",
                    "response_item",
                    "event_msg",
                ):
                    checked_at = None
                continue
            dated = True
            count += int(checked_at is not None and at > checked_at)
            ids = [key for call in _calls(record, harness, at) for key in calls.get(call, [])]
            if at in times or (times and "attachment" in record):
                shape = {"message": record.get("payload")} if harness == "codex" else record
                if (
                    project_context._message_text_chars(shape)  # noqa: SLF001
                    > project_context.PRESS_TEXT_MAX_CHARS
                ):
                    messages_complete = False
                    continue
                fact = project_context._ordinary_word_fact(config, record, harness, sid)  # noqa: SLF001
                if fact and fact["fact_id"] in wanted:
                    ids.append(fact["fact_id"])
            for key in ids:
                identity = uuid if harness == "claude" else line
                found[key] = None if key in found else identity
    except (OSError, TypeError, ValueError, RecursionError, OverflowError):
        return None
    for quote in quotes:
        if not messages_complete and quote["type"] in ("user_message", "agent_message"):
            continue
        value = found.get(quote["fact_id"])
        if not isinstance(value, str) or value.lower() not in repeated:
            quote[field] = value
    return count if checked_at is not None and dated else None


def panel(
    app: Application,
    board: Row,
    row: Row,
    context: Row,
    quotes: list[Row],
    transcript: row_progress.Transcript | None,
) -> Row:
    harness, sid = row_progress.identity(row)
    work = context["sources"]["work"]
    readable = (
        board.get("annotate")
        and not board.get("annotate_unreadable")
        and not row.get("annotation_goal_unreadable")
    )
    assessment = row.get("annotation_assessment") or {}
    checked_at = reading.valid_prompt_time(assessment.get("read_at"))
    policy = board.get("reading") or {}
    diagnostic = analyze_diagnostics.validate(row.get("annotation_reading_diagnostic"))
    capacity = diagnostic.get("capacity") if diagnostic else None
    session, inputs = row_progress.derive_inputs(row, board)
    draft = (
        drift_view.intent_draft(inputs, session, drift_view.annotation_of(session))
        if readable
        else None
    )
    if draft and (
        annotation_store.prompt_candidate(session, draft["source"]) != (draft["text"], draft["at"])
        or (board.get("generated") is not None and draft["at"] > board["generated"])
        or (
            harness == "codex"
            and draft["source"] != reading.SESSION_GOAL
            and not draft.get("fact_id")
        )
    ):
        draft = None
    return {
        "session": {field: row.get(field) for field in _SESSION_FIELDS},
        "annotate": board.get("annotate", False),
        "annotate_unreadable": board.get("annotate_unreadable", ""),
        "goal_history": _history(app, row) if readable else None,
        "draft": draft,
        "drift_view": work["drift_views"][0],
        "citations": quotes,
        "checked_at": checked_at,
        "entries_since": _entries_since(app, row, context, quotes, transcript, checked_at),
        "revision_read": assessment.get("revision_read"),
        "prompt_size": {name: capacity[name] for name in ("prompt_bytes", "maximum_prompt_bytes")}
        if capacity
        else None,
        "reading_route": board.get("reading_routes", {}).get(harness),
        "reading_job": board.get("reading_jobs", {}).get(f"{harness}:{sid}"),
        "checks_left": _checks_left(policy),
        "reading_reason": policy.get("reason"),
        "live_monitor": work.get("live_monitor"),
    }


def _absence(row: Row, assessment: Row) -> str | None:
    if not assessment:
        return "not-checked"
    if row["harness"] == "codex":
        return "departure-only"
    if assessment.get("scope") == reading.SCOPE_WITHDRAWN:
        return "withdrawn"
    revision = assessment.get("revision_read")
    if revision is not None and revision != row.get("annotation_revision"):
        return "intent"
    if row.get("stored_progress") == row_progress.OUT_OF_DATE:
        return "work"
    withheld = row.get("annotation_not_accurate") or drift_view.latest_check_withheld(
        drift_view.annotation_of(row)
    )
    return "withheld" if withheld else None


def _check(board: Row, row: Row, levels_by_sid: dict[str, str]) -> Row:
    if (
        not board.get("annotate")
        or board.get("annotate_unreadable")
        or row.get("annotation_goal_unreadable")
    ):
        return {"status": "unavailable"}
    assessment = row.get("annotation_assessment") or {}
    absence = _absence(row, assessment)
    level = None
    if absence is None:
        level = levels_by_sid.get(row["sid"])
        if level is None:
            absence = "cant-tell"
    return {
        "status": "ok",
        "sid": row["sid"],
        "checked": bool(assessment),
        "checked_at": reading.valid_prompt_time(assessment.get("read_at")),
        "level": level,
        "absence": absence,
        "out_of_date": absence in {"intent", "work", "withdrawn"},
    }


def checks(app: Application, pairs: list[Pair]) -> Row:
    # collect_json can start a transcript scan and a background focused pass on a cold board.
    snapshot = app.snapshot.fresh(
        (app.config.window_hours, False),
        now=app.clock(),
        monotonic_now=app.monotonic(),
        max_age=row_progress.MAX_AGE_SEC,
    )
    board = board_explanations.expand(json.loads(snapshot[1])) if snapshot else None
    found = matches(app, board, pairs) if board else {}
    levels_by_sid, ambiguous = (
        row_progress.badge_levels(
            app.config, app.state, board, [row for row in found.values() if row], app.clock()
        )
        if board
        else ({}, set())
    )
    answers = []
    for pair in pairs:
        row = found.get(pair)
        if board is None:
            result = {"status": "unavailable"}
        elif row is None:
            result = {"status": "ambiguous" if pair in found else "not-found"}
        elif pair[0] == "claude" and row["sid"] in ambiguous:
            result = {"status": "ambiguous"}
        else:
            result = _check(board, row, levels_by_sid)
        answers.append({"session": ":".join(pair), **result})
    return {"checks": answers}
