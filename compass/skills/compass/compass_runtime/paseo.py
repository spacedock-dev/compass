"""Read-only projections for one Paseo panel and a workspace badge poll."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

from . import (
    analyze_diagnostics,
    annotation_file,
    annotation_prompts,
    annotation_records,
    board_explanations,
    check_results,
    codex_checks,
    codex_holds,
    drift_evidence,
    drift_steps,
    drift_view,
    levels,
    message_events,
    message_records,
    press_checks,
    prompt_words,
    reading_evidence,
    reading_long_preview,
    reading_records,
    reading_wording,
    record_pages,
    record_text,
    records,
    row_progress,
    terminal_drift,
    transcript_lookup,
    transcript_words,
)
from . import annotations as annotation_store
from . import io as runtime_io
from .redaction import patterns

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .aggregate import Application
    from .state import CodexOwner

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
        if harness == "codex" and len(sid) >= annotation_records.KEY_CAP_CHARS:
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


def citations(row: Row, view: Row, entries: list[drift_evidence.Entry]) -> list[Row]:
    labels = {
        fact_id: number or None
        for section in ("lines", "priors")
        for line in view.get(section, [])
        for fact_id, number in zip(line["cites"], line["numbers"], strict=True)
    }
    assessment = row.get("annotation_assessment") or {}
    entries.extend(drift_evidence.ci_entries(drift_evidence.reading_ci(assessment.get("ci"))))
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


def _history(entry: annotation_records.Annotation | None, row: Row) -> list[Row] | None:
    if not row.get("annotation_revision"):
        return []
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


def _session_times(row: Row, board: Row, native_state: str | None) -> Row:
    start = reading_records.valid_prompt_time(row.get("started_at"))
    generated = reading_records.valid_prompt_time(board.get("generated"))
    # Idle can mean the session ended unseen, even if a linked child is still working.
    live = native_state == "working" or (
        native_state == "needs_input" and not row.get("wait_unconfirmed")
    )
    end = row.get("ended_at")
    quiet = native_state == "idle" and end is None
    through = reading_records.valid_prompt_time(row.get("own_activity") if quiet else end)
    if live and end is None:
        through = generated
    times: Row = {"running_for_seconds": None}
    if start is None or through is None or generated is None or not start <= through <= generated:
        return times
    if through - start < 2**53:
        field = "start_to_last_activity_seconds" if quiet else "running_for_seconds"
        times[field] = int(through - start)
    return times


def _files_changed(scan: Row) -> int | None:
    # The tally counts distinct workspace paths before it caps the list of reports.
    # The session's Git count can include an entire directory as one entry.
    count = scan.get("written_paths")
    if (
        type(count) is not int
        or not 0 <= count < 2**53
        or scan.get("reads_from") is not None
        or scan.get("parent_failed")
        or scan.get("subagent_transcripts_unread")
        or scan.get("unread_calls")
    ):
        return None
    return count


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


def codex_owner(
    app: Application,
    transcript: row_progress.Transcript | None,
    sid: str,
    proof: tuple[str, CodexOwner] | None,
) -> bool:
    if transcript is None:
        return not proof or not transcript_lookup.codex_path_present(proof[0])
    # Check the open transcript independently. A replacement can keep the thread
    # id while changing the root session id, even when there is no saved goal.
    try:
        with os.fdopen(runtime_io.open_harness(transcript.path), "rb") as source:
            opened = os.fstat(source.fileno())
            head = json.loads(
                source.readline(min(transcript.size, app.config.first_line_json_cap_bytes))
            )
        payload = records.as_dict(records.as_dict(head).get("payload"))
        root = payload.get("session_id") or payload.get("id")
        child = payload.get("thread_source") == "subagent"
        identity = (opened.st_dev, opened.st_ino, root, payload.get("id") or root, child)
        if (
            (
                proof is None
                or (
                    proof == (transcript.path, identity)
                    and identity[:2] == (transcript.device, transcript.inode)
                )
            )
            and records.as_dict(head).get("type") == "session_meta"
            and (payload.get("id") if child else root) == sid
        ):
            return True
    except (OSError, ValueError, RecursionError):
        pass
    with app.state.cache_lock:
        app.state.codex_heads.pop(transcript.path, None)
    # A second poll could otherwise reuse the first poll's draft without a matching path.
    app.snapshot.clear()
    return False


def _transcript_rows(
    app: Application, row: Row, transcript: row_progress.Transcript
) -> Iterator[tuple[int, int, bytes, Row]]:
    config = app.config
    deadline = time.monotonic() + config.session_source_page_max_seconds
    with os.fdopen(runtime_io.open_harness(transcript.path), "rb") as source:
        info = os.fstat(source.fileno())
        if (info.st_dev, info.st_ino) != (transcript.device, transcript.inode):
            raise ValueError
        line = 0
        while (offset := source.tell()) < transcript.size:
            raw = source.readline(
                min(config.session_source_line_max_bytes + 1, transcript.size - offset)
            )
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
            if row["harness"] == "codex":
                if line == 1:
                    continue
                if record.get("type") == "session_meta":
                    raise ValueError
            elif record.get("sessionId", row.get("resume_id")) != row.get("resume_id"):
                raise ValueError
            yield offset, line, raw, record
        if time.monotonic() > deadline:
            raise ValueError


def _boundary(
    row: Row, context: Row, page: Row, entry: annotation_records.Annotation | None
) -> int | None:
    evidence = reading_evidence.validate(entry.get("reading_evidence")) if entry else None
    checked = (row.get("annotation_assessment") or {}).get("read_at")
    scan = press_checks.scan_of(context, *row_progress.identity(row))
    if (
        not evidence
        or not entry
        or evidence["read_at"] != checked
        or not entry.get("assessment")
        or entry["assessment"].get("read_at") != checked
        or evidence["project"] != reading_evidence.project_digest(reading_evidence.project_key(row))
        or not page.get("reached_start")
        or page.get("bound")
        or drift_evidence.source_state([], context, row) == "partial"
        or scan.get("reads_from") is not None
        or scan.get("subagent_transcripts_unread")
    ):
        return None
    return evidence["transcript_bytes"]


def _quote_keys(
    row: Row, targets: dict[str, tuple[Row, bool]]
) -> tuple[dict[tuple[str, float], list[str]], set[float]]:
    calls: dict[tuple[str, float], list[str]] = {}
    owner = row_progress.identity(row)
    times: set[float] = set()
    for key, (fact, _) in targets.items():
        if fact["type"] in record_pages.KINDS:
            times.add(fact["at"])
        elif fact["type"] == "tool_report":
            branch = records.as_dict(fact.get("branch"))
            call = branch.get("record_id")
            if isinstance(call, str) and row_progress.identity(branch) == owner:
                calls.setdefault((call, fact["at"]), []).append(key)
    return calls, times


def _entries_since(  # noqa: C901, PLR0912 - one bounded pass proves both answers
    app: Application,
    row: Row,
    targets: dict[str, tuple[Row, bool]],
    quotes: list[Row],
    transcript: row_progress.Transcript | None,
    boundary: int | None,
) -> int | None:
    harness, sid = row_progress.identity(row)
    field = "uuid" if harness == "claude" else "line"
    for quote in quotes:
        quote[field] = None
    config = app.config
    if (
        (not quotes and boundary is None)
        or not transcript
        or transcript.size > config.session_source_page_max_bytes
    ):
        return None
    calls, times = _quote_keys(row, targets)
    found: dict[str, tuple[int, str | int | None] | None] = {}
    uuids: set[str] = set()
    repeated: set[str] = set()
    dated = False
    aligned = boundary == transcript.size
    messages_complete = True
    try:
        for offset, line, raw, record in _transcript_rows(app, row, transcript):
            aligned |= offset == boundary
            uuid = record.get("uuid")
            if isinstance(uuid, str) and _UUID.fullmatch(uuid):
                if uuid.lower() in uuids:
                    repeated.add(uuid.lower())
                uuids.add(uuid.lower())
            else:
                uuid = None
            at = record_text._record_timestamp(record)  # noqa: SLF001
            if at is not None:
                dated = True
            elif (
                "timestamp" in record
                or record.get("type") in ("user", "assistant", "response_item", "event_msg")
                or message_records.reader_record_candidate(record)
            ):
                boundary = None
            ids: set[str] = set()
            if calls and (harness == "claude" or record.get("type") == "event_msg"):
                events = (
                    codex_checks.codex_calls([record]).calls
                    if harness == "codex"
                    else check_results._claude_tool_uses([record])  # noqa: SLF001
                )
                for start, _, call_id, *_ in events:
                    ids.update(calls.get((call_id, start), ()))
            if at in times or (times and "attachment" in record):
                shape = {"message": record.get("payload")} if harness == "codex" else record
                chars = message_events._message_text_chars(shape)  # noqa: SLF001
                if chars > message_events.PRESS_TEXT_MAX_CHARS:
                    messages_complete = False
                else:
                    message = record_pages._fact(config, raw, harness, sid, title_only=True)  # noqa: SLF001
                    if message and message["fact_id"] in targets:
                        ids.add(message["fact_id"])
            for key in ids:
                identity = uuid if harness == "claude" else line
                found[key] = None if key in found else (offset, identity)
    except (OSError, TypeError, ValueError, RecursionError, OverflowError):
        return None
    for quote in quotes:
        if not messages_complete and quote["type"] in ("user_message", "agent_message"):
            continue
        match = found.get(quote["fact_id"])
        value = match[1] if match else None
        if not isinstance(value, str) or value.lower() not in repeated:
            quote[field] = value
    if boundary is None or not aligned or not dated or not messages_complete:
        return None
    # A quoted fact can be unnumbered. Only the board's labels contribute to the count.
    matches = [found.get(key) for key, (_, numbered) in targets.items() if numbered]
    return sum(m[0] >= boundary for m in matches if m) if all(matches) else None


def _timing_step(
    session: Row, view: Row, analysis: Row, answer: str, entries: list[drift_evidence.Entry]
) -> str | None:
    assessment = session.get("annotation_assessment") or {}
    scope = assessment.get("scope")
    if scope == reading_wording.SCOPE_FINAL:
        return None
    reasons = analysis.get("reasons") or []
    if (
        analysis.get("level") == levels.NOT_ENOUGH
        and (view.get("analysis") or {}).get("level") == levels.NOT_ENOUGH
        and levels.REASON_OUTCOME_NOT_REACHED in reasons
    ):
        if (
            scope == reading_wording.SCOPE_LAST_TURN
            and len(reasons) == 1
            and answer != "failed-check"
        ):
            if reading_records.valid_prompt_time(session.get("ended_at")) is not None:
                return "reviewResult"
            return {"needs_input": "answerSession", "idle": "continueSession"}.get(
                session.get("state", ""), drift_steps.ABSENCE["too-early"]
            )
        return drift_steps.ABSENCE["too-early"]
    coverage = drift_view.reading_coverage(assessment.get("coverage")) or {}
    if answer == "cant-tell" and _early(view, assessment, coverage, entries):
        return drift_steps.ABSENCE["too-early"]
    return None


def _reading_step(  # noqa: PLR0911 - DriftLevelView orders the reasons for a missing level
    view: Row,
    session: Row,
    has_lines: bool,
    entries: list[drift_evidence.Entry],
    answer: str,
    analysis: Row,
) -> str | None:
    reasons = analysis.get("reasons") or []
    if analysis.get("level") == levels.NOT_ENOUGH:
        if "record-changed" in reasons:
            return drift_steps.LEVEL["record-changed"]
        if "later-direction" in reasons:
            return (
                drift_steps.LEVEL["later-direction"]
                if view.get("unsettled")
                else "directionUnavailable"
            )
    if answer == "goal-unclear":
        return drift_steps.ABSENCE["goal-unclear"]
    if answer == "departs":
        return None
    if timing := _timing_step(session, view, analysis, answer, entries):
        return timing
    assessment = session.get("annotation_assessment") or {}
    coverage = drift_view.reading_coverage(assessment.get("coverage")) or {}
    if coverage.get("goal_source") in ("excerpt", "unroomed"):
        return drift_steps.ABSENCE["excerpt-goal"]
    # An established failure is the thing to fix first, with or without a done line.
    if not has_lines and answer == "failed-check":
        return "fixCheck"
    if coverage.get("unread_checks", 0) > 0:
        return drift_steps.ABSENCE["cut-short"]
    # The board asks for a done line here. The panel saves none, and with none the goal is the one
    # line (`levels.analysis_level`), so the reading's own reason chooses the step (#1492). A goal
    # the reading found no end state in was answered above as goal-unclear.
    return _goal_step(
        drift_steps.reason(reasons, failed_check=answer == "failed-check"), has_lines=has_lines
    )


def _goal_step(name: str, *, has_lines: bool) -> str:
    """With no saved line, the line a check must show done is the goal."""
    return "runCheck" if name == "runCheckLine" and not has_lines else name


def _early(view: Row, assessment: Row, coverage: Row, entries: list[drift_evidence.Entry]) -> bool:
    # Match earlyReadingSeconds on the board. Only a complete tail can establish a short window.
    through = reading_records.valid_prompt_time(assessment.get("evidence_through"))
    if through is None or coverage.get("tail_truncated") is not False:
        return False
    if not any(reading_records.is_outcome_line(line["key"]) for line in view["lines"]):
        return False
    times = (reading_records.valid_prompt_time(entry.at) for entry in entries)
    first = min((at for at in times if at is not None and at <= through), default=through)
    return 0 < through - first < 600


def _level_step(pill: Row, view: Row) -> str | None:
    if pill.get("level") not in (levels.MEDIUM, levels.HIGH, levels.EXTREME):
        return None
    source = "analysis" if pill.get("source") == levels.SOURCE_ANALYSIS else "estimate"
    reasons = (view.get(source) or {}).get("reasons") or []
    if reasons:
        return drift_steps.reason(reasons)
    return drift_steps.ABSENCE["not-checked"] if pill.get("source") == "monitor" else None


def _next_step(
    row: Row,
    view: Row,
    entries: list[drift_evidence.Entry],
    answer: str,
    published: Row,
    *,
    paused: bool,
) -> str | None:
    if row.get("annotation_not_accurate"):
        return None
    if pill := view.get("pill"):
        return _level_step(pill, view)
    if view.get("stale"):
        return drift_steps.ABSENCE["out-of-date"]
    if view.get("latest_check_withheld"):
        return drift_steps.withheld(
            row.get("annotation_reading_withheld_reason") or "",
            paused=paused,
        )
    if view.get("malformed"):
        return drift_steps.ABSENCE["unreadable-reading"]
    has_lines = _has_lines(row)
    return (
        _reading_step(
            view,
            row,
            has_lines,
            entries,
            answer,
            published,
        )
        if view.get("reading")
        else _unchecked_step(row, view, has_lines)
    )


def _has_lines(row: Row) -> bool:
    return any(
        str(row.get(f"annotation_line_{k}") or "").strip()
        for k in range(1, reading_records.MAX_OUTCOME_LINES + 1)
    )


def _unchecked_step(row: Row, view: Row, has_lines: bool) -> str:
    if not drift_evidence.annotation_of(row):
        return drift_steps.ABSENCE["goal-state-unknown"]
    if row.get("annotation_reading_refused"):
        return drift_steps.ABSENCE["check-unreadable"]
    if not (row.get("annotation_goal") or "").strip() and not has_lines and not view.get("drafted"):
        return drift_steps.ABSENCE["no-goal"]
    estimate = view.get("estimate") or {}
    # A goal that names no folder limits path comparisons but never blocks the live floor.
    reasons = estimate.get("reasons")
    needs_pass = (
        estimate.get("source") == levels.SOURCE_LIVE
        and isinstance(reasons, list)
        and levels.REASON_NO_PASSING_CHECK in reasons
        and all(
            token in (levels.REASON_NO_PASSING_CHECK, levels.REASON_NO_FOLDER) for token in reasons
        )
    )
    if estimate.get("level") == levels.NOT_ENOUGH and not needs_pass:
        return drift_steps.ABSENCE["too-early"]
    return drift_steps.ABSENCE["not-checked"]


def _check_step(board: Row, row: Row, now: float) -> Row:
    refusal = terminal_drift.press_refusal(board, row, now)
    if refusal == terminal_drift.ANNOTATIONS_OFF:
        return {
            "kind": "wait",
            "sentence": (
                "Annotations are off for this run. Start without --no-annotations to type "
                "a goal and an expected output here."
            ),
            "control": None,
        }
    route = board.get("reading_routes", {}).get(row["harness"])
    if route is None:
        return {"kind": "wait", "sentence": terminal_drift.ROUTE_UNREAD, "control": None}
    if not route.get("provider"):
        return dict(drift_steps.panel_step("noReader", press=False, paused=False))
    if refusal == terminal_drift.NO_WORDS:
        return {
            "sentence": "Choose Edit goal and save a goal to check progress.",
            "control": "goal-editor",
        }
    if not refusal:
        return {
            "kind": "check-progress",
            **drift_steps.panel_step("checkFirst", press=True, paused=False),
        }
    return _check_refusal(board, refusal, now)


def _check_refusal(board: Row, refusal: str, now: float) -> Row:
    # DriftLevelView points to Resume even when the press itself stops at a hold.
    policy = board.get("reading")
    policy_refusal = terminal_drift.policy_reason(policy, now)
    if policy_refusal == terminal_drift.READINGS_OFF:
        return {
            "kind": "resume-ai",
            "sentence": drift_steps.STEPS["resumeAi"]["sentence"],
            "control": None,
        }
    if refusal == terminal_drift.MODEL_OFF:
        return {"kind": "restart-model-calls", "sentence": refusal, "control": None}
    if refusal == policy_refusal and (policy or {}).get("reason") == "daily-cap":
        # The panel formats retry_at in the reader's time zone.
        refusal = "Daily check limit reached."
    elif refusal == terminal_drift.UNAUTHORIZED:
        refusal = (
            "Progress checks are unavailable in this build because the required accuracy "
            "check has not been recorded. It waits on a later release. Nothing in this "
            "panel lifts it."
        )
    # Match firstLayerRefusal without changing the terminal's wording.
    refusal = re.sub(r"^This harness sends no events, ", "This agent sends no events, ", refusal)
    return {"kind": "wait", "sentence": refusal, "control": None}


_STEP_KINDS = {
    "resumeAi": "resume-ai",
    "nameResult": "name-result",
    "excerptGoal": "edit-goal",
    "moreWork": "wait",
    "continueSession": "continue-session",
}


def _card_step(name: str, *, press: bool, paused: bool, levelled: bool) -> Row:
    if name == "answerSession":
        return {
            "kind": "answer-session",
            "control": None,
            "sentence": (
                "Review the pending input or approval request in the session and respond there."
            ),
        }
    if name == "reviewResult":
        return {
            "kind": "review-result",
            "control": None,
            "sentence": "Review the result in the ended session against your goal.",
        }
    step: Row = dict(
        drift_steps.panel_step(
            "askContinue" if name == "continueSession" else name,
            press=press,
            paused=paused,
            levels=levelled,
        )
    )
    if name in _STEP_KINDS:
        step["kind"] = _STEP_KINDS[name]
    if name == "nameResult" and levelled:
        step["sentence"] += (
            " Compass needs recorded evidence of the outcome before it gives a level."
        )
    return step


def first_prompt_choice(app: Application, row: Row) -> annotation_prompts.PromptChoice | None:
    """The first prompt's whole words up to the goal store's bound, with `cut` past it, or None.

    The row's `first_prompt` is a 140-character preview of the first line. A draft adopted
    from it stored the preview as the goal, so the panel drafts these words instead, and
    `first-prompt` adoption accepts them. A clipped excerpt is marked as such, item 2 of
    [DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy).

    The words must come from the record the row's preview came from: the same preview and
    time, and on Codex the same native message. A first prompt rewritten between the two
    reads gives None, never one record's words under the other's identity.
    """
    source = records.first_prompt_source(row)
    text, at = annotation_prompts.prompt_candidate(dict(row), source)
    if not text or at is None:
        return None
    harness, sid = row_progress.identity(row)
    config, state = app.config, app.state
    path = transcript_lookup.resolve_transcript(config, state, harness, sid)
    found = transcript_words.first_prompt_words(config, state, path, harness, sid) if path else None
    if found is None:
        return None
    published, words, cut = found
    if published.get("first_prompt") != row.get(
        "first_prompt"
    ) or reading_records.valid_prompt_time(
        published.get("first_prompt_at")
    ) != reading_records.valid_prompt_time(row.get("first_prompt_at")):
        return None
    fact_id = ""
    if harness == "codex":
        native = codex_holds.prompt_reference(row, "first-prompt")
        if (
            native is None
            or codex_holds.native_reference(published.get("native_first_prompt")) != native
        ):
            return None
        fact_id = native["fact_id"]
    return annotation_prompts.prompt_choice(
        fact_id, at, words, config.annotation_goal_cap_chars, cut=cut
    )


def _whole_draft(app: Application, session: Row, draft: Row) -> Row:
    """The draft as the panel offers it, with `cut` true unless its words are shown whole."""
    if draft["source"] == reading_records.SESSION_GOAL:
        # The session goal carries its own excerpt flag (`drift_evidence._session_goal`).
        return {**draft, "cut": draft.get("cut") is True}
    if draft["source"] != records.first_prompt_source(session):
        # A latest prompt is the row's own excerpt of it, which nothing here can show whole.
        return {**draft, "cut": True}
    whole = first_prompt_choice(app, session)
    if whole is None:
        # Words that cannot be read whole leave the preview, which may be part of the message
        # whatever its last character is.
        return {**draft, "cut": True}
    return {**draft, "text": whole["text"], "cut": whole["cut"]}


def _whole_direction(app: Application, record: Row, harness: str, size: int) -> str | None:
    # Masking can expand one character to a whole marker before extraction.
    # Two cuts in the same run of whitespace would strip to the same prefix.
    full_cap = size * len(patterns.SECRET_MARKER) + 1
    if message_records.parse_reader_record(
        record, cap=full_cap
    ) != message_records.parse_reader_record(record):
        return None
    words = transcript_words._direction_words(app.config, record, harness)  # noqa: SLF001
    text, clipped, _ = annotation_store.direction_review(
        words.text, app.config.annotation_line_cap_chars, cut=words.cut
    )
    return None if clipped else text


def _review_facts(
    app: Application,
    row: Row,
    transcript: row_progress.Transcript,
    hold_version: str | None,
) -> Iterator[tuple[Row, Row, int]]:
    harness, sid = row_progress.identity(row)
    windows = codex_holds.for_session(app.config, sid) if harness == "codex" else None
    if harness == "codex" and codex_holds.version(windows) != hold_version:
        raise ValueError
    copied = {item.get("fact_id") for item in row.get(reading_records.COPIED_PROMPTS) or ()}
    seen: set[str] = set()
    for _, _, raw, record in _transcript_rows(app, row, transcript):
        if not message_records.reader_record_candidate(record):
            continue
        fact = record_pages._fact(app.config, raw, harness, sid, title_only=True)  # noqa: SLF001
        if not fact:
            message = message_records.parse_reader_record(record, cap=len(raw))
            if message and (
                records.parse_ts(record.get("timestamp")) is None
                or not prompt_words.harness_control_prompt(app.config, message["text"])
            ):
                raise ValueError
            continue
        key = fact["fact_id"]
        if key in seen:
            raise ValueError
        seen.add(key)
        if harness == "claude" and key in copied:
            fact[reading_records.COPIED_FLAG] = True
        if harness == "codex" and codex_holds.held(windows, codex_holds.fact_reference(fact, sid)):
            continue
        yield fact, record, len(raw)


def _review_messages(
    app: Application,
    row: Row,
    transcript: row_progress.Transcript,
    pending: list[drift_evidence.Entry],
    floor: float,
    hold_version: str | None,
) -> list[Row] | None:
    # A page can merge two messages with one fact id. A timestamp would settle both,
    # so prove the entire open set against the native records, including ties.
    harness = row["harness"]
    wanted = {item.id: item.at for item in pending}
    reviewed: dict[str, Row] = {}
    try:
        for fact, record, size in _review_facts(app, row, transcript, hold_version):
            if not reading_records.unsettled_direction(
                fact, floor=floor, settled=reading_records.settlement(row)
            ):
                continue
            key = fact["fact_id"]
            if wanted.get(key) != fact["at"]:
                return None
            text = _whole_direction(app, record, harness, size)
            if not text:
                return None
            reviewed[key] = {"fact_id": key, "at": fact["at"], "text": text}
    except (OSError, TypeError, ValueError, RecursionError, OverflowError):
        return None
    if len(reviewed) != len(pending):
        return None
    return [reviewed[item.id] for item in pending]


def _keep_binding(
    entry: annotation_records.Annotation,
    transcript: row_progress.Transcript,
    messages: list[Row],
    hold_version: str | None,
) -> str:
    # The title in a fact id can stay the same when the rest of the text changes.
    proof = [
        entry["harness"],
        entry["sid"],
        entry.get("claude_id"),
        entry["revisions"][-1],
        entry.get("settled"),
        transcript,
        messages,
        hold_version,
    ]
    return hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()


def _keep_goal(
    app: Application,
    row: Row,
    entry: annotation_records.Annotation,
    transcript: row_progress.Transcript,
    page: Row,
    pending: list[drift_evidence.Entry],
) -> Row | None:
    harness, sid = row_progress.identity(row)
    floor = annotation_prompts.direction_floor(entry, row)
    hold_version = page.get("hold_version")
    if (
        not pending
        or not entry["revisions"][-1]["goal"].strip()
        or floor is None
        or not page.get("reached_start")
        or page.get("bound")
        or transcript.size > app.config.session_source_page_max_bytes
        or (harness == "claude" and entry.get("claude_id") != row.get("resume_id"))
        or (harness == "codex" and not hold_version)
        or any(item.type != "user_message" for item in pending)
        or pending[-1].at > app.clock()
    ):
        return None
    messages = _review_messages(app, row, transcript, pending, floor, hold_version)
    if (
        not messages
        or row_progress.current_transcript(app.state, (harness, sid), transcript.path) != transcript
    ):
        return None
    return {
        "sentence": drift_steps.PANEL_KEEP,
        "messages": messages,
        "request": {
            "harness": harness,
            "sid": sid,
            "expected_revision": row["annotation_revision"],
            "settle_through": pending[-1].at,
            "paseo_keep": _keep_binding(entry, transcript, messages, hold_version),
        },
    }


def keep_current(app: Application, entry: annotation_records.Annotation, target: Row) -> bool:
    """Recheck after waiting for the annotation writer. Never read the board under its lock."""
    harness, sid = entry["harness"], entry["sid"]
    version = None
    if harness == "codex":
        completion = annotation_file._hold_completion(entry)  # noqa: SLF001
        version = codex_holds.version(codex_holds.before_save(app.config, sid, completion))
    path = transcript_lookup.resolve_transcript(app.config, app.state, harness, sid)
    current = row_progress.current_transcript(app.state, (harness, sid), path) if path else None
    return (
        current is not None
        and _keep_binding(entry, current, target["messages"], version)
        == target["request"]["paseo_keep"]
    )


def _panel_view(context: Row, session: Row) -> Row:
    work = context["sources"]["work"]
    view: Row = work["drift_views"][0]
    estimate = view.get("estimate") or {}
    # derive already matched the live row to this revision. Never attach its reasons
    # to an independent monitor verdict or mutate a cached board view.
    if estimate.get("source") == levels.SOURCE_LIVE:
        live = drift_view.work_row(context, "live_levels", session) or {}
        estimate = dict(
            estimate, reasons=live.get("reasons", []), source_line=levels.LIVE_SOURCE_LINE
        )
    elif estimate.get("source") == "monitor":
        monitor = (work.get("live_monitor") or {}).get("level") or {}
        if not monitor.get("floor_applied"):
            return view
        estimate = dict(estimate, reasons=monitor.get("fallback_reasons") or [])
    else:
        return view
    return dict(view, estimate=estimate)


def _panel_steps(
    step: str | None,
    board: Row,
    row: Row,
    view: Row,
    entries: list[drift_evidence.Entry],
    scan: Row,
    answer: str,
    check: Row,
) -> tuple[Row | None, dict[str, drift_steps.Step]]:
    # Views outside the blocked goal and line cases can omit the step. Reuse the scan
    # selector there without treating a missing count as zero.
    def recorded(name: str) -> str:
        if name not in ("runCheck", "runCheckLine"):
            return name
        selected = view.get("check_step")
        if not selected:
            parts = drift_view._Parts(  # noqa: SLF001 - reuse the board scan selector
                True, drift_evidence.annotation_of(row), entries, None, False, row["harness"]
            )
            selected = drift_view._check_step(  # noqa: SLF001
                parts, row.get("annotation_assessment") or {}, scan
            )
        return name if selected in ("runCheck", "runCheckLine") else str(selected)

    policy = board.get("reading") or {}
    paused = policy.get("off") is True or policy.get("reason") == "model-calls-paused"
    press = check.get("kind") == "check-progress"

    def offered(step: str) -> str | None:
        return None if not press and step in ("checkAgain", "checkAgainNow", "tryAgain") else step

    next_step = None
    if step == "checkFirst":
        next_step = (
            check if board.get("reading_routes", {}).get(row["harness"]) is not None else None
        )
    elif step:
        step = "nameResult" if view.get("goal_messages_only") else recorded(step)
        next_step = (
            _card_step(step, press=press, paused=paused, levelled=row["harness"] != "codex")
            if offered(step)
            else check
        )
    if (view.get("stale") or {}).get("kind") == "intent":
        return next_step, {}
    line_names = {
        line["key"]: recorded(
            _goal_step(
                drift_steps.line(
                    line.get("why", ""),
                    line.get("limit", ""),
                    failed_check=answer == "failed-check",
                ),
                has_lines=line["key"] != "goal" or _has_lines(row),
            )
        )
        for line in view.get("lines", [])
        if answer != "goal-unclear"
        and line["state"] == "cant-tell"
        and not (
            line["key"] == "claims" and line.get("result") == reading_wording.RESULT_UNVERIFIABLE
        )
    }
    line_steps = {
        key: drift_steps.panel_step(name, press=False, paused=paused)
        for key, name in line_names.items()
        if offered(name)
        # With no saved line the goal row and a card about the goal are one step, though the card's
        # sentence can carry the level note the row never does. A saved line's row stays: it says
        # which line the card's "this line" means.
        if not (key == "goal" and name == step and not _has_lines(row))
    }
    for key, line_step in line_steps.items():
        if line_names[key] in ("nameResult", "excerptGoal"):
            line_step["control"] = None
    return next_step, line_steps


def panel(
    app: Application,
    board: Row,
    row: Row,
    context: Row,
    page: Row,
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
    checked_at = reading_records.valid_prompt_time(assessment.get("read_at"))
    policy = board.get("reading") or {}
    diagnostic = analyze_diagnostics.validate(row.get("annotation_reading_diagnostic"))
    capacity = diagnostic.get("capacity") if diagnostic else None
    session, inputs = row_progress.derive_inputs(row, board)
    entry = (
        annotation_file.find(annotation_file.active(app.config, app.state), harness, sid)
        if readable and row.get("annotation_revision")
        else None
    )
    view = _panel_view(context, session)
    merged = drift_evidence.merged_facts(context.get("semantic") or {}, page.get("entries"))
    entries = drift_evidence.work_entries(session, merged)
    numbers = drift_evidence.entry_numbering(session, entries, inputs)
    job = board.get("reading_jobs", {}).get(f"{harness}:{sid}")
    available = readable and view.get("state") != "unavailable"
    route = board.get("reading_routes", {}).get(harness)
    paused = policy.get("off") is True or policy.get("reason") == "model-calls-paused"
    scan = drift_view.work_row(context, "tool_reports", session) or {}
    published = drift_view.work_row(context, "analysis_levels", session) or {}
    answer = drift_view.reading_answer(view, assessment, entries, scan)
    # Both branches of drift_view.analysis_level can withhold a level with the same
    # reasons. Only the matched above-low row needed a departure to keep its level.
    no_departure_cited = (
        available
        and answer == "cant-tell"
        and not view.get("stale")
        and not view.get("latest_check_withheld")
        and (view.get("analysis") or {}).get("withheld")
        and published.get("level") in (levels.MEDIUM, levels.HIGH, levels.EXTREME)
        and not any(
            criterion.get("result") == reading_wording.RESULT_DEPARTURE and criterion.get("cites")
            for criterion in assessment.get("criteria", {}).values()
        )
    )
    step = (
        _next_step(session, view, entries, answer, published, paused=paused)
        if available and (assessment or not job)
        else None
    )
    quotes = citations(session, view, entries)
    boundary = (
        _boundary(row, context, page, entry)
        if view.get("entry_count") == len(numbers.labels)
        else None
    )
    wanted = set(numbers.labels) if boundary is not None else set()
    wanted.update(q["fact_id"] for q in quotes)
    targets = {
        f["fact_id"]: (f, f["fact_id"] in numbers.labels)
        for f in merged.get("facts", [])
        if f.get("fact_id") in wanted
        and f.get("source_session") == {"harness": harness, "sid": sid}
    }
    draft = (
        drift_evidence.intent_draft(inputs, session, drift_evidence.annotation_of(session))
        if readable
        else None
    )
    if draft and (
        annotation_prompts.prompt_candidate(session, draft["source"])
        != (draft["text"], draft["at"])
        or (board.get("generated") is not None and draft["at"] > board["generated"])
        or (
            harness == "codex"
            and draft["source"] != reading_records.SESSION_GOAL
            and not draft.get("fact_id")
        )
    ):
        draft = None
    if draft:
        draft = _whole_draft(app, session, draft)

    now = app.clock()
    check = _check_step(board, row, now)
    next_step, line_steps = (
        _panel_steps(step, board, row, view, entries, scan, answer, check)
        if available
        else (None, {})
    )
    panel_session = {field: row.get(field) for field in _SESSION_FIELDS}
    # A quiet monitor can allow a press and an Edit step can accompany a refusal.
    # Preserve the board's hold metadata only while that hold is live.
    if terminal_drift._withheld(row, now) is None:  # noqa: SLF001
        ok = check.get("kind") == "check-progress"
        panel_session["reading_eligibility"] = {
            "ok": ok,
            "reason": None,
            "until": None,
            "sentence": None if ok else check["sentence"],
        }
    history = _history(entry, row) if readable else None
    keep = None
    if available and entry and history is not None and transcript and view.get("unsettled"):
        pending = drift_evidence.conflict_candidates(
            drift_evidence.annotation_of(session), entries, session, draft
        )
        if len(pending) == view.get("unsettled_count"):
            keep = _keep_goal(app, row, entry, transcript, page, pending)
    return {
        "session": panel_session,
        **_session_times(row, board, session.get("state")),
        "files_changed": _files_changed(scan),
        "annotate": board.get("annotate", False),
        **({"goals_off": True} if board.get("annotate") is False else {}),
        "annotate_unreadable": board.get("annotate_unreadable", ""),
        "goal_history": history,
        **({"keep_goal": keep} if keep else {}),
        "draft": draft,
        "drift_view": view,
        **(
            {"goal_messages_only": True, "explanation": drift_steps.GOAL_MESSAGES_ONLY}
            if view.get("goal_messages_only")
            else {}
        ),
        **({"no_departure_cited": True} if no_departure_cited else {}),
        "next_step": next_step,
        # A row that would repeat the card's sentence says nothing: one question gets one answer
        # in the panel (#1477). A row step never carries a control, so comparing whole steps let
        # every card with a control repeat itself. Different advice stays on its row.
        "line_steps": {
            key: said
            for key, said in line_steps.items()
            if next_step is None or said.get("sentence") != next_step.get("sentence")
        },
        "citations": quotes,
        "checked_at": checked_at,
        "entries_since": _entries_since(app, row, targets, quotes, transcript, boundary),
        "revision_read": assessment.get("revision_read"),
        "prompt_size": {name: capacity[name] for name in ("prompt_bytes", "maximum_prompt_bytes")}
        if capacity
        else None,
        "reading_route": route,
        "reading_job": job,
        "checks_left": _checks_left(policy),
        "reading_reason": policy.get("reason"),
        **(
            {"retry_at": policy["retry_at"]}
            if policy.get("reason") == "daily-cap" and policy.get("retry_at") is not None
            else {}
        ),
        "live_monitor": work.get("live_monitor"),
    }


def _absence(row: Row, assessment: Row) -> str | None:
    if not assessment:
        return "not-checked"
    if row["harness"] == "codex":
        return "departure-only"
    if assessment.get("scope") == reading_wording.SCOPE_WITHDRAWN:
        return "withdrawn"
    revision = assessment.get("revision_read")
    if revision is not None and revision != row.get("annotation_revision"):
        return "intent"
    if row.get("stored_progress") == row_progress.OUT_OF_DATE:
        return "work"
    withheld = row.get("annotation_not_accurate") or drift_view.latest_check_withheld(
        drift_evidence.annotation_of(row)
    )
    return "withheld" if withheld else None


def _check(board: Row, row: Row, progress_by_sid: dict[str, str]) -> Row:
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
        level = progress_by_sid.get(row["sid"])
        if level == row_progress.OUT_OF_DATE:
            level, absence = None, "work"
        elif level is None:
            absence = "cant-tell"
    return {
        "status": "ok",
        "sid": row["sid"],
        "checked": bool(assessment),
        "checked_at": reading_records.valid_prompt_time(assessment.get("read_at")),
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
        for_badges=True,
    )
    board = board_explanations.expand(json.loads(snapshot[1])) if snapshot else None
    found = matches(app, board, pairs) if board else {}
    progress_by_sid, ambiguous = (
        row_progress.badge_progress(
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
            result = _check(board, row, progress_by_sid)
        answers.append({"session": ":".join(pair), **result})
    return {"checks": answers}
