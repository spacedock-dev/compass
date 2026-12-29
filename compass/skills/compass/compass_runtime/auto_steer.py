"""Whether Compass may speak into one session now, and the note when it may.

The board alone decides, because it holds the goal, the later messages and the pause. It counts
a note before handing over its words, so a hook that dies costs a note and never repeats one.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import (
    annotation_file,
    annotation_prompts,
    annotation_view,
    auto_steer_rule,
    correction,
    drift_evidence,
    focused_context,
    reading_policy,
    terminal_sessions,
    transcript_lookup,
    typed_press,
)
from compass_runtime.auto_steer_store import SESSION, Store

if TYPE_CHECKING:
    from collections.abc import Mapping

HARNESS: Final = "claude"
# The hook stops waiting after four seconds (`auto_steer_hook.ANSWER_SEC`). The first look after a
# dashboard starts took 40 on a long history, and a note nobody was waiting for must not be listed
# as sent or use up the goal's one note.
ANSWER_WITHIN_SEC: Final = 3.0
# A long unattended stretch is the case this exists for, so read further back than a typed
# press does. A stretch longer than this still counts the work inside it.
TAIL_BYTES: Final = 16 * 1024 * 1024


def _goal(application: Any, sid: str) -> tuple[int, str, list[str]]:
    """The saved revision's number, goal and outcome lines; revision 0 when nothing is saved."""
    fresh = annotation_file.fresh(application.config, application.state)
    entry = annotation_file.find(fresh.entries or (), HARNESS, sid)
    if entry is None or not annotation_view.has_typed_words(entry):
        return 0, "", []
    latest = entry["revisions"][-1]
    lines = [str(line.get("text") or "") for line in latest.get("lines") or ()]
    return latest["n"], str(latest.get("goal") or ""), [text for text in lines if text.strip()]


def _paused(application: Any) -> bool:
    """Whether AI use is paused, or cannot be read: an unreadable pause is honoured as one."""
    answer = reading_policy.status(application.config, now=application.clock())
    return bool(answer["off"] or answer["reason"] in ("store-unavailable", "run-disabled"))


def published(application: Any, row: Mapping[str, Any], *, port: int) -> dict[str, Any]:
    """What the page and the terminal show for one session."""
    sid, session_id = str(row.get("sid") or ""), str(row.get("resume_id") or "")
    revision, goal, lines = _goal(application, sid)
    record = Store(application.config.state_home, session_id).read() if session_id else {}
    draft = drift_evidence.intent_draft(
        {"annotate": True},
        dict(row),
        annotation_view.published(
            annotation_file.find(
                annotation_file.active(application.config, application.state), HARNESS, sid
            )
        ),
    )
    return {
        "page_url": terminal_sessions.session_url(
            port, str(row.get("project") or ""), HARNESS, sid
        ),
        "on": record.get("on") is True,
        "changed_at": record.get("changed_at"),
        "paused": _paused(application),
        "goal": {"revision": revision, "text": goal, "lines": lines} if revision else None,
        "draft": draft["text"] if draft and not revision else None,
        "notes": record.get("notes", []),
        "limit": auto_steer_rule.MAX_NOTES,
    }


def switch(application: Any, row: Mapping[str, Any], *, on: bool, port: int) -> str:
    """Turn one session's notes on or off. Returns why not, or "" when it is saved."""
    session_id = str(row.get("resume_id") or "")
    if row.get("harness") != HARNESS:
        return "claude-only"
    if not SESSION.fullmatch(session_id):
        return "unavailable"
    if on:
        if row.get("ended_at"):
            return "ended"
        if _paused(application):
            return "paused"
        if not _goal(application, str(row["sid"]))[0]:
            return "goal-needed"
    store = Store(application.config.state_home, session_id)
    return "" if store.switch(on=on, port=port, now=application.clock()) else "not-saved"


def _since_person(transcript: str) -> list[dict[str, Any]] | None:
    """The main-thread records after the person's newest message, or None when unreadable."""
    lines = typed_press.tail_lines(transcript, TAIL_BYTES)
    if lines is None:
        return None
    prompt = typed_press.latest_prompt(lines)
    found: list[dict[str, Any]] = []
    after = prompt is None
    for raw in lines:
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict):
            continue
        if after:
            found.append(record)
        elif prompt is not None and record.get("uuid") == prompt.get("uuid"):
            after = True
    return found


def speak(  # noqa: C901, PLR0911 - one exit per reason to stay quiet
    application: Any, session_id: str
) -> tuple[str, str]:
    """`(note, "")` once every condition holds and the note is counted, else `("", why not)`."""
    started = time.monotonic()
    if not SESSION.fullmatch(session_id):
        return "", "unavailable"
    store = Store(application.config.state_home, session_id)
    record = store.read()
    if record.get("on") is not True:
        return "", "off"
    if len(record["notes"]) >= auto_steer_rule.MAX_NOTES:
        return "", "limit"
    if _paused(application):
        return "", "paused"
    sid = session_id[:8]
    revision, goal, lines = _goal(application, sid)
    if not revision:
        return "", "goal-needed"
    if any(sent.get("revision") == revision for sent in record["notes"]):
        return "", "already-sent"
    transcript = transcript_lookup.resolve_transcript(
        application.config, application.state, HARNESS, sid
    )
    # Two live sessions can share eight characters; the full id must name this transcript.
    if not transcript or Path(transcript).stem != session_id:
        return "", "unavailable"
    since = _since_person(transcript)
    if since is None or not auto_steer_rule.worked(since):
        return "", "little-work"
    application.state.snapshot.clear()
    row = focused_context._published_row_of(application, HARNESS, sid)  # noqa: SLF001
    if row is None or row.get("ended_at"):
        return "", "unavailable"
    facts = focused_context._facts_of(  # noqa: SLF001
        focused_context._session_context(application, dict(row))  # noqa: SLF001
    )
    entry = annotation_file.find(
        annotation_file.active(application.config, application.state), HARNESS, sid
    )
    floor = annotation_prompts.direction_floor(entry, row)
    if floor is None or correction.unsettled_directions(row, facts, floor=floor):
        return "", "later-message"
    if time.monotonic() - started > ANSWER_WITHIN_SEC:
        return "", "too-late"
    return _send(application, store, revision, goal, lines)


def _send(
    application: Any, store: Store, revision: int, goal: str, lines: list[str]
) -> tuple[str, str]:
    """Count the note and return its words. Everything that can change is asked again here."""
    try:
        with store.held() as record:
            notes = record["notes"]
            if record.get("on") is not True or _paused(application):
                return "", "off"
            if len(notes) >= auto_steer_rule.MAX_NOTES or any(
                sent.get("revision") == revision for sent in notes
            ):
                return "", "already-sent"
            if _goal(application, store.session_id[:8]) != (revision, goal, lines):
                return "", "goal-changed"
            text = auto_steer_rule.note(goal, lines)
            sent = {"at": application.clock(), "revision": revision, "text": text}
            store.write({**record, "notes": [*notes, sent]})
    except OSError:
        return "", "not-saved"
    return text, ""
