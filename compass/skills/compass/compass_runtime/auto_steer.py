"""Whether Compass may speak into one session now, and the note when it may.

The board alone decides, because it holds the goal, the approval and the pause. A note takes
three steps. `offer` decides and answers with a random ID and no words. `claim` spends that ID once,
counts the note against every limit, saves it, and only then returns the words, so a hook that dies
costs a note and never repeats one. `confirm` records that the hook printed it, which does not show
the agent got it: only the note's own record in the session's transcript does (`_follow_up`).

The ID binds a note to one session, one set of approved words and a few seconds. It is no protection
from a program running as the same user, which can read the token and these files.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import (
    annotation_file,
    annotation_view,
    auto_steer_need,
    auto_steer_rule,
    drift_evidence,
    focused_context,
    reading_policy,
    terminal_sessions,
    transcript_lookup,
    typed_press,
)
from compass_runtime.auto_steer_store import SESSION, Store, count_release, released
from compass_runtime.redaction import rows

if TYPE_CHECKING:
    from collections.abc import Mapping

HARNESS: Final = "claude"
# The hook claims at once or never. The first look after a dashboard starts took 40 seconds on a
# long history, and an offer nobody was waiting for is simply not claimed.
OFFER_SEC: Final = 5.0
REPLY_CAP_CHARS: Final = 4_000
APPROVERS: Final = ("typed", "terminal", "page")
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


def _words(application: Any, sid: str) -> str:
    revision, goal, lines = _goal(application, sid)
    return auto_steer_rule.words_digest(goal, lines) if revision else ""


def _approved(record: Mapping[str, Any]) -> str:
    """The digest of the words the person approved, or ""."""
    approved = record.get("approved")
    words = approved.get("words") if isinstance(approved, dict) else None
    return words if isinstance(words, str) else ""


def headless_prompt(application: Any, sid: str) -> bool:
    """Whether the newest prompt came from `claude -p`, which an agent can run on this session."""
    path = transcript_lookup.resolve_transcript(application.config, application.state, HARNESS, sid)
    prompt = typed_press.latest_prompt((typed_press.tail_lines(path) if path else None) or [])
    return prompt is None or prompt.get("entrypoint") == "sdk-cli"


def published(application: Any, row: Mapping[str, Any], *, port: int) -> dict[str, Any]:
    """What the page and the terminal show for one session."""
    sid, session_id = str(row.get("sid") or ""), str(row.get("resume_id") or "")
    revision, goal, lines = _goal(application, sid)
    record = _follow_up(application, session_id) if SESSION.fullmatch(session_id) else {}
    draft = drift_evidence.intent_draft(
        {"annotate": True},
        dict(row),
        annotation_view.published(
            annotation_file.find(
                annotation_file.active(application.config, application.state), HARNESS, sid
            )
        ),
    )
    words = auto_steer_rule.words_digest(goal, lines) if revision else ""
    on = record.get("on") is True
    approved = record.get("approved") or {}
    return {
        "page_url": terminal_sessions.session_url(
            port, str(row.get("project") or ""), HARNESS, sid
        ),
        "on": on,
        "off_reason": record.get("off_reason"),
        "words_changed": on and _approved(record) != words,
        "approved_at": approved.get("at"),
        "approved_from": approved.get("from"),
        "goal_used": revision > 0
        and any(
            sent.get("key") == auto_steer_rule.goal_key(goal, lines)
            for sent in record.get("notes", [])
        ),
        "paused": _paused(application),
        "goal": {"text": goal, "lines": lines, "words": words} if revision else None,
        "draft": draft["text"] if draft and not revision else None,
        "notes": [_shown(sent) for sent in record.get("notes", [])],
        "limit": auto_steer_rule.MAX_NOTES,
        "quiet": record.get("quiet"),
        "need_check_built": auto_steer_need.BUILT,
    }


def _shown(sent: Mapping[str, Any]) -> dict[str, Any]:
    """One note as the page lists it. "received" needs the transcript; the hook's word is "sent"."""
    says = sent.get("says")
    asked = sent["asked"]
    return {
        "id": auto_steer_rule.short_id(sent["id"]),
        "at": sent["at"],
        "text": sent["text"],
        "state": "received" if sent.get("received") else "sent",
        "reply": sent.get("reply"),
        # The agent's claim, never a finding of Compass's.
        "agent_says": [
            {"text": text, "says": says[n] if says else "unsaid"} for n, text in enumerate(asked)
        ]
        if sent.get("reply") is not None
        else None,
    }


def switch(  # noqa: PLR0911 - one exit per refusal
    application: Any, row: Mapping[str, Any], *, on: bool, port: int, words: str, origin: str
) -> str:
    """Turn one session's notes on or off. Returns why not, or "" when it is saved.

    `words` is the digest of what the person was shown, so words changed since are not approved.
    """
    session_id = str(row.get("resume_id") or "")
    if row.get("harness") != HARNESS:
        return "claude-only"
    if not SESSION.fullmatch(session_id):
        return "unavailable"
    store, now = Store(application.config.state_home, session_id), application.clock()
    if not on:
        return "" if store.switch(on=False, now=now) else "not-saved"
    if row.get("ended_at"):
        return "ended"
    if _paused(application):
        return "paused"
    revision, goal, lines = _goal(application, str(row["sid"]))
    if not revision:
        return "goal-needed"
    if not hmac.compare_digest(auto_steer_rule.words_digest(goal, lines), words):
        return "words-changed"
    spent = over_limit(store.read(), auto_steer_rule.goal_key(goal, lines), now)
    if spent == "session-limit":
        return spent
    approved = {"words": words, "at": now, "from": origin}
    return "" if store.switch(on=True, port=port, now=now, approved=approved) else "not-saved"


def over_limit(record: Mapping[str, Any], key: str, now: float) -> str:
    """Which of this session's own limits one more note would pass, or ""."""
    notes = record.get("notes") or []
    if len(notes) >= auto_steer_rule.MAX_NOTES:
        return "session-limit"
    if any(sent.get("key") == key for sent in notes):
        return "goal-used"
    # A last note dated later than now is a clock set back, and still too soon.
    if notes and now - notes[-1]["at"] < auto_steer_rule.GAP_SEC:
        return "too-soon"
    return ""


def _refuse(store: Store, record: Mapping[str, Any], reason: str, now: float) -> tuple[str, str]:
    """Hand out nothing over a limit. Only the session's and the machine's turn the notes off.

    A goal already asked about, or a stop soon after a note, is ordinary work and not a sign of
    misuse, so those two only stay quiet.
    """
    changed: dict[str, Any] = {"offer": None}
    if reason in ("session-limit", "machine-limit"):
        changed.update(on=False, off_reason=reason, changed_at=now)
    store.write({**record, **changed})
    return "", reason


def _held_back(store: Store, key: str, now: float) -> str:
    """The limit a note would pass now, or "". Asked before the need check, which may cost."""
    try:
        with store.held() as record:
            if record.get("on") is not True:
                return "off"
            reason = over_limit(record, key, now)
            if not reason:
                sent = released(store.home, now=now, window=auto_steer_rule.MACHINE_WINDOW_SEC)
                if sent is None:
                    return "not-saved"
                reason = "machine-limit" if len(sent) >= auto_steer_rule.MACHINE_NOTES else ""
            return _refuse(store, record, reason, now)[1] if reason else ""
    except OSError:
        return "not-saved"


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


def offer(  # noqa: C901, PLR0911 - one exit per reason to stay quiet
    application: Any, session_id: str
) -> tuple[str, str]:
    """`(id, "")` when a note may be claimed now, else `("", why not)`. Releases no words."""
    if not SESSION.fullmatch(session_id):
        return "", "unavailable"
    store = Store(application.config.state_home, session_id)
    record = store.read()
    if record.get("on") is not True:
        return "", "off"
    if _paused(application):
        return "", "paused"
    sid = session_id[:8]
    revision, goal, lines = _goal(application, sid)
    if not revision:
        return "", "goal-needed"
    words = _approved(record)
    if auto_steer_rule.words_digest(goal, lines) != words:
        return "", "words-changed"
    transcript = transcript_lookup.resolve_transcript(
        application.config, application.state, HARNESS, sid
    )
    # Two live sessions can share eight characters; the full id must name this transcript.
    if not transcript or Path(transcript).stem != session_id:
        return "", "unavailable"
    since = _since_person(transcript)
    if since is None or not auto_steer_rule.worked(since):
        return "", "little-work"
    key = auto_steer_rule.goal_key(goal, lines)
    if held_back := _held_back(store, key, application.clock()):
        return "", held_back
    application.state.snapshot.clear()
    row = focused_context._published_row_of(application, HARNESS, sid)  # noqa: SLF001
    if row is None or row.get("ended_at"):
        return "", "unavailable"
    need = auto_steer_need.check(goal=goal, lines=lines, since_person=since)
    if need != auto_steer_need.NEEDED:
        _kept_quiet(store, need, application.clock())
        return "", need if need == auto_steer_need.NOT_NEEDED else auto_steer_need.CANT_TELL
    return _issue(application, store, words, key)


def _kept_quiet(store: Store, need: str, now: float) -> None:
    """Keep the latest check that ended in silence, for the page's one line about it."""
    with contextlib.suppress(OSError), store.held() as record:
        if record.get("on") is True:
            store.write({**record, "quiet": {"at": now, "need": need}})


def _issue(application: Any, store: Store, words: str, key: str) -> tuple[str, str]:
    now = application.clock()
    try:
        with store.held() as record:
            if record.get("on") is not True or _approved(record) != words:
                return "", "off"
            if reason := over_limit(record, key, now):
                return _refuse(store, record, reason, now)
            note_id = secrets.token_hex(16)
            made = {"id": note_id, "words": words, "until": now + OFFER_SEC}
            store.write({**record, "offer": made})
    except OSError:
        return "", "not-saved"
    return note_id, ""


def claim(  # noqa: C901, PLR0911 - one exit per refusal
    application: Any, session_id: str, note_id: str
) -> tuple[str, str]:
    """Spend one offered ID and return the note's words, else `("", why not)`.

    Everything that can change since the offer is asked again under the session's lock, and the
    note is counted and saved before its words are returned.
    """
    if not SESSION.fullmatch(session_id):
        return "", "unavailable"
    store = Store(application.config.state_home, session_id)
    if store.read().get("on") is not True:
        return "", "off"
    now = application.clock()
    try:
        with store.held() as held:
            made = held.get("offer")
            if held.get("on") is not True or _paused(application):
                return "", "off"
            if not isinstance(made, dict) or not hmac.compare_digest(
                str(made.get("id")).encode(), note_id.encode()
            ):
                return "", "unknown-id"
            record = {**held, "offer": None}
            _, goal, lines = _goal(application, session_id[:8])
            words, key = (
                auto_steer_rule.words_digest(goal, lines),
                auto_steer_rule.goal_key(goal, lines),
            )
            if not made["until"] - OFFER_SEC <= now <= made["until"]:
                store.write(record)
                return "", "expired"
            if not words == made["words"] == _approved(record):
                store.write(record)
                return "", "words-changed"
            if reason := over_limit(record, key, now):
                return _refuse(store, record, reason, now)
            # Spent before the machine's count, so no failure below can leave the ID usable.
            store.write(record)
            counted = count_release(
                store.home,
                now=now,
                limit=auto_steer_rule.MACHINE_NOTES,
                window=auto_steer_rule.MACHINE_WINDOW_SEC,
            )
            if counted is None:
                return "", "not-saved"
            if not counted:
                return _refuse(store, record, "machine-limit", now)
            text = auto_steer_rule.note(goal, lines, note_id)
            asked = auto_steer_rule.outcomes(goal, lines)
            sent = {"id": note_id, "at": now, "key": key, "text": text, "asked": asked}
            store.write({**record, "notes": [*record["notes"], sent]})
    except OSError:
        return "", "not-saved"
    return text, ""


def confirm(application: Any, session_id: str, note_id: str) -> bool:
    """The hook saying it printed the note. Kept for diagnosis; the page still says "sent"."""
    if not SESSION.fullmatch(session_id):
        return False
    store = Store(application.config.state_home, session_id)
    if not any(sent["id"] == note_id for sent in store.read().get("notes", [])):
        return False
    return _mark(store, {note_id: {"printed": True}})


def _mark(store: Store, changes: Mapping[str, Mapping[str, Any]]) -> bool:
    try:
        with store.held() as record:
            notes = [{**sent, **changes.get(sent["id"], {})} for sent in record["notes"]]
            store.write({**record, "notes": notes})
    except OSError:
        return False
    return True


def _follow_up(application: Any, session_id: str) -> dict[str, Any]:
    """The record, after looking in the transcript for notes received and what the agent answered.

    Saved once found, so a long session cannot push the answer out of the part Compass reads.
    """
    store = Store(application.config.state_home, session_id)
    record = store.read()
    waiting = [sent for sent in record.get("notes", []) if sent.get("reply") is None]
    path = waiting and transcript_lookup.resolve_transcript(
        application.config, application.state, HARNESS, session_id[:8]
    )
    if not path or Path(path).stem != session_id:
        return record
    lines = typed_press.tail_lines(path, TAIL_BYTES) or []
    changes: dict[str, dict[str, Any]] = {}
    for sent in waiting:
        received, reply = auto_steer_rule.answered(lines, sent["text"])
        if not received:
            continue
        changes[sent["id"]] = {"received": True}
        if reply is not None:
            changes[sent["id"]].update(
                reply=rows.safe_text(reply, REPLY_CAP_CHARS),
                says=auto_steer_rule.said(reply, sent["id"], len(sent["asked"])),
            )
    if changes and _mark(store, changes):
        return store.read()
    return record
