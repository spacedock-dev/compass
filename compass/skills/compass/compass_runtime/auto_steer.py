"""One session's goal checks: whether one may go in now, and its words when it may.

The board alone decides, because it holds the goal, the approval and the pause. A check goes in
because its setting says so or because the person pressed for one, and never because Compass thinks
the agent went wrong: it does not judge the work. A note takes
three steps. `offer` decides and answers with a random ID and no words. `claim` spends that ID once,
counts the note against every limit, saves it, and only then returns the words, so a hook that dies
costs a note and never repeats one. `confirm` records that the hook printed it, which does not show
the agent got it: only the note's own record in the session's transcript does (`_follow_up`).

The ID binds a note to one session, one set of approved words and a few seconds. It is no protection
from a program running as the same user, which can read the token and these files.
"""

from __future__ import annotations

import hmac
import json
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import (
    annotation_file,
    annotation_view,
    auto_steer_rule,
    drift_evidence,
    reading_policy,
    terminal_sessions,
    transcript_lookup,
    typed_press,
)
from compass_runtime.auto_steer_store import ASKING, SESSION, WORDS, Store, count_release, released
from compass_runtime.redaction import rows

if TYPE_CHECKING:
    from collections.abc import Mapping

HARNESS: Final = "claude"
# The hook claims at once or never. The first look after a dashboard starts took 40 seconds on a
# long history, and an offer nobody was waiting for is simply not claimed.
OFFER_SEC: Final = 5.0
REPLY_CAP_CHARS: Final = 4_000
# Longer than the hook may run, so a pause it has said nothing about by then got no hook at all.
HOOK_SEC: Final = 10.0
NO_HOOK: Final = "no-hook"
NO_EVENTS: Final = "no-events"
# The quiet pauses a person can do something with. Any other says nothing on the card.
QUIET: Final = ("running", "question", "helpers", "no-change", "little-work", "no-answer")
APPROVERS: Final = ("typed", "terminal", "page")
# Notes kept word for word. Older ones keep only what the limits count, so that a long session
# cannot outgrow the record and lock itself out.
WHOLE_NOTES: Final = 20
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
    return (latest["n"], *_saved_words(latest))


def _saved_words(revision: Mapping[str, Any]) -> tuple[str, list[str]]:
    lines = [str(line.get("text") or "") for line in revision.get("lines") or ()]
    return str(revision.get("goal") or ""), [text for text in lines if text.strip()]


def _paused(application: Any) -> str:
    """Why nothing may be sent, or "". An unreadable pause is honoured as one.

    `run-disabled` is a Compass started with `--no-observer-model`. It wins over a person's own
    pause, because resuming would not help there.
    """
    answer = reading_policy.status(application.config, now=application.clock())
    if answer["reason"] == "run-disabled":
        return "run-disabled"
    return "paused" if answer["off"] or answer["reason"] == "store-unavailable" else ""


def _words(application: Any, sid: str) -> str:
    revision, goal, lines = _goal(application, sid)
    return auto_steer_rule.words_digest(goal, lines) if revision else ""


def _approved(record: Mapping[str, Any]) -> str:
    """The digest of the words the person approved, or ""."""
    approved = record.get("approved")
    words = approved.get("words") if isinstance(approved, dict) else None
    return words if isinstance(words, str) else ""


def headless_prompt(application: Any, sid: str) -> bool:
    """Whether a program sent the newest prompt: `claude -p` or the Agent SDK, which an agent can
    run on this session."""
    path = transcript_lookup.resolve_transcript(application.config, application.state, HARNESS, sid)
    prompt = typed_press.latest_prompt((typed_press.tail_lines(path) if path else None) or [])
    # Measured on 2.1.358: the Agent SDK writes sdk-py or sdk-ts, and all three this turnOrigin.
    return (
        prompt is None
        or str(prompt.get("entrypoint")).startswith("sdk")
        or prompt.get("turnOrigin") == "sdk"
    )


def _next_free(released_at: list[float], now: float) -> float | None:
    """When the whole computer has room for another check; None when it has room now."""
    over = len(released_at) - auto_steer_rule.MACHINE_CHECKS
    if over < 0:
        return None
    return max(now, sorted(released_at)[over] + auto_steer_rule.MACHINE_WINDOW_SEC)


def _machine(application: Any) -> list[float] | None:
    return released(
        str(application.config.state_home),
        now=application.clock(),
        window=auto_steer_rule.MACHINE_WINDOW_SEC,
    )


def stopped(row: Mapping[str, Any]) -> bool:
    """Whether the board saw this session finish its turn, so no hook runs until it is written to.

    The session's own record of the finish decides, and a new prompt withdraws it. The row's state
    does not: measured, it still says working for up to four seconds after a stop. A row with no
    recorded finish may be a long command, and is not called stopped.
    """
    return row.get("turn_end_at") is not None


def _last_pause(
    application: Any, session_id: str, record: Mapping[str, Any], row: Mapping[str, Any]
) -> dict[str, Any] | None:
    """The session's last marked pause.

    A session whose hook never marked one is looked at here instead. A turn it finished since the
    approval, with the hook's time long over, is saved as a pause no hook saw.
    """
    store = Store(application.config.state_home, session_id)
    pause = store.last_pause()
    if pause and pause["why"] == ASKING and application.clock() - pause["at"] >= HOOK_SEC:
        return {**pause, "why": "no-answer"}
    if pause or record.get("on") is not True or record.get("notes"):
        return pause
    path = transcript_lookup.resolve_transcript(
        application.config, application.state, HARNESS, session_id[:8]
    )
    if not path or Path(path).stem != session_id:
        return None
    since = (record.get("approved") or {}).get("at", record.get("changed_at", 0.0))
    recorded = auto_steer_rule.finished_after(typed_press.tail_lines(path) or [], since)
    done = max(recorded or 0.0, row.get("turn_end_at") or 0.0)
    if done <= since or application.clock() - done < HOOK_SEC:
        return None
    store.mark_pause(done, NO_HOOK)
    return {"at": done, "why": NO_HOOK}


def _unreachable(pause: Mapping[str, Any] | None, *, events: bool) -> str:
    """Why no check can reach this session, however long it waits, or ""."""
    if not events:
        return NO_EVENTS
    return NO_HOOK if pause and pause["why"] == NO_HOOK else ""


def _missed(application: Any, session_id: str, press: Mapping[str, Any]) -> bool:
    return Store(application.config.state_home, session_id).miss(press["at"])


def _press_shown(
    press: Mapping[str, Any], pause: Mapping[str, Any] | None, now: float
) -> dict[str, Any]:
    return {
        "at": press["at"],
        "until": press["until"],
        "expired": not press["at"] <= now <= press["until"],
        # The agent has paused since, so "it did not pause" would be false.
        "passed": bool(pause and pause["at"] >= press["at"] and pause["why"] != ASKING),
    }


def published(
    application: Any, row: Mapping[str, Any], *, port: int, events: bool = True
) -> dict[str, Any]:
    """What the page and the terminal show for one session."""
    sid, session_id = str(row.get("sid") or ""), str(row.get("resume_id") or "")
    revision, goal, lines = _goal(application, sid)
    known = SESSION.fullmatch(session_id) is not None
    record = _follow_up(application, session_id) if known else {}
    draft = drift_evidence.intent_draft(
        {"annotate": True},
        dict(row),
        annotation_view.published(
            annotation_file.find(
                annotation_file.active(application.config, application.state), HARNESS, sid
            )
        ),
    )
    now = application.clock()
    words = auto_steer_rule.words_digest(goal, lines) if revision else ""
    setting, on = _setting(record), record.get("on") is True
    approved = record.get("approved") or {}
    limit = over_limit(record, auto_steer_rule.goal_key(goal, lines), now) if on else ""
    press = record.get("press")
    notes = record.get("notes", [])
    pause = _last_pause(application, session_id, record, row) if on else None
    shown_press = (
        _press_shown(press, pause, now)
        if press and not row.get("ended_at") and _same_words(application, sid, press)
        else None
    )
    # A stop this recent may still have the hook at work on the press.
    deciding = (
        shown_press
        and not shown_press["passed"]
        and 0 <= now - (row.get("turn_end_at") or 0.0) < HOOK_SEC
    )
    unreachable = _unreachable(pause, events=events) if on else ""
    paused_by = _paused(application)
    out_of_time = stopped(row) and not deciding
    if press and shown_press:
        if not (out_of_time or unreachable):
            shown_press = None if press.get("missed") else shown_press
        # The card is about to give the message to copy instead, so the press must not arrive too.
        elif not press.get("missed") and not _missed(application, session_id, press):
            out_of_time = False
    return {
        "page_url": terminal_sessions.session_url(
            port, str(row.get("project") or ""), HARNESS, sid
        ),
        "on": on,
        "setting": setting,
        "settings": auto_steer_rule.SETTINGS,
        "words_changed": on and _approved(record) != words,
        "approved_at": approved.get("at"),
        "approved_from": approved.get("from"),
        "paused": bool(paused_by),
        # Only a restart ends `run-disabled`, so the page must not say to resume.
        "paused_by": paused_by,
        # Why no automatic check can go in now, for as long as that lasts.
        "limit": limit,
        "machine_full_until": _next_free(_machine(application) or [], now),
        "automatic": len(_automatic(record)) - record.get("forgiven", 0),
        "automatic_limit": auto_steer_rule.SESSION_CHECKS[setting],
        "goal_limit": auto_steer_rule.GOAL_CHECKS[setting],
        "stepped_from": record.get("stepped_from"),
        "press": shown_press,
        "stopped": out_of_time,
        "unreachable": unreachable,
        "quiet": _quiet(record, pause) if on else "",
        "goal": {"text": goal, "lines": lines, "words": words} if revision else None,
        "message": auto_steer_rule.message(goal, lines) if revision else None,
        "draft": draft["text"] if draft and not revision else None,
        "notes": [_shown(sent) for sent in notes if "text" in sent],
    }


def _quiet(record: Mapping[str, Any], pause: Mapping[str, Any] | None) -> str:
    """Why the last pause got no automatic check, when that is something a person can use."""
    if pause is None or _setting(record) == auto_steer_rule.ASK:
        return ""
    why = "no-answer" if pause["why"] == "no-board" else pause["why"]
    return why if why in QUIET else ""


def _shown(sent: Mapping[str, Any]) -> dict[str, Any]:
    """One note as the page lists it. "received" needs the transcript; "sent" is the hook's word,
    and a note it never said it printed is "unsure"."""
    says = sent.get("says")
    asked = sent["asked"]
    return {
        "id": auto_steer_rule.short_id(sent["id"]),
        "at": sent["at"],
        "text": sent["text"],
        "pressed": sent.get("pressed") is True,
        "not_useful": sent.get("not_useful") is True,
        "state": "received"
        if sent.get("received")
        else "sent"
        if sent.get("printed") is True
        else "unsure",
        "reply": sent.get("reply"),
        # The agent's claim, never a finding of Compass's.
        "agent_says": [
            {"text": text, "says": says[n] if says else "unsaid"} for n, text in enumerate(asked)
        ]
        if sent.get("reply")  # "" is a check the person moved on from before any answer.
        else None,
    }


def _setting(record: Mapping[str, Any]) -> str:
    """The saved setting. Anything unknown counts as the lowest, which sends nothing by itself."""
    setting = record.get("setting")
    return setting if setting in auto_steer_rule.SETTINGS else auto_steer_rule.ASK


def lowers(record: Mapping[str, Any], setting: str) -> bool:
    """Whether this only turns a session that is on down, which never needs an approval."""
    order = auto_steer_rule.ORDER
    return record.get("on") is True and order.index(setting) < order.index(_setting(record))


def saved_record(application: Any, row: Mapping[str, Any]) -> dict[str, Any]:
    """The session's saved record; empty when nothing was ever allowed."""
    session_id = str(row.get("resume_id") or "")
    if not SESSION.fullmatch(session_id):
        return {}
    return Store(application.config.state_home, session_id).read()


def default(saved: Mapping[str, Any]) -> str:
    """What turning it on means when no setting is named: the one in force, else the middle one."""
    return _setting(saved) if saved.get("on") is True else auto_steer_rule.FINISH


def switch(  # noqa: PLR0911 - one exit per refusal
    application: Any,
    row: Mapping[str, Any],
    *,
    setting: str | None,
    port: int,
    words: str,
    origin: str,
) -> str:
    """Choose one session's setting, or None for off. Returns why not, or "" when it is saved.

    `words` is the digest of what the person was shown, so words changed since are not approved.
    Choosing the same setting again approves the words again and starts a used-up session count
    afresh. That is the way to continue after the session limit.
    """
    session_id = str(row.get("resume_id") or "")
    if row.get("harness") != HARNESS:
        return "claude-only"
    if not SESSION.fullmatch(session_id):
        return "unavailable"
    store, now = Store(application.config.state_home, session_id), application.clock()
    if setting is None:
        return "" if store.switch(on=False, now=now, port=port) else "not-saved"
    saved = store.read()
    if lowers(saved, setting):
        # Asked again under the lock: turning down must not undo an off that landed meanwhile.
        lowered = store.switch(
            on=True,
            now=now,
            still=lambda record: lowers(record, setting),
            setting=setting,
            port=port,
        )
        return "" if lowered else "not-saved"
    if row.get("ended_at"):
        return "ended"
    if barred := _paused(application):
        return barred
    revision, goal, lines = _goal(application, str(row["sid"]))
    if not revision:
        return "goal-needed"
    if words != auto_steer_rule.words_digest(goal, lines):
        return "words-changed"
    changed: dict[str, Any] = {
        "setting": setting,
        "port": port,
        "approved": {"words": words, "at": now, "from": origin},
    }
    used = len(_automatic(saved))
    if used - saved.get("forgiven", 0) >= auto_steer_rule.SESSION_CHECKS[setting]:
        changed["forgiven"] = used
    return "" if store.switch(on=True, now=now, **changed) else "not-saved"


def press(  # noqa: C901, PLR0911, PLR0912 - one exit per refusal
    application: Any, row: Mapping[str, Any], *, port: int, events: bool = True
) -> str:
    """Queue one check for the agent's next pause because the person asked, or say why not.

    The hook calls the port saved here, so the board that took the press is the one it asks.
    """
    session_id = str(row.get("resume_id") or "")
    if row.get("harness") != HARNESS:
        return "claude-only"
    if not SESSION.fullmatch(session_id):
        return "unavailable"
    if row.get("ended_at"):
        return "ended"
    if barred := _paused(application):
        return barred
    store, now = Store(application.config.state_home, session_id), application.clock()
    if store.read().get("on") is not True:
        return "off"
    sid = session_id[:8]
    revision, goal, lines = _goal(application, sid)
    words = auto_steer_rule.words_digest(goal, lines)
    if not revision or words != _approved(store.read()):
        return "words-changed"
    if barred := _unreachable(
        _last_pause(application, session_id, store.read(), row), events=events
    ):
        return barred
    if stopped(row):
        return "stopped"
    machine = _machine(application)
    if machine is None:
        return "not-saved"
    if _next_free(machine, now) is not None:
        return "machine-limit"
    try:
        with store.held() as record:
            if record.get("on") is not True:
                return "off"
            if _waiting(application, sid, record, now):
                store.write({**record, "port": port})
                return ""
            last = record.get("pressed_at")
            if last is not None and abs(now - last) < auto_steer_rule.PRESS_GAP_SEC:
                return "press-too-soon"
            until = now + auto_steer_rule.PRESS_SEC
            asked = {"at": now, "until": until, "revision": revision, "words": words}
            store.write({**record, "press": asked, "pressed_at": now, "port": port})
    except OSError:
        return "not-saved"
    return ""


def cancel(application: Any, row: Mapping[str, Any]) -> str:
    """Drop the waiting press. "not-waiting" tells the person it may already have gone in."""
    session_id = str(row.get("resume_id") or "")
    if not SESSION.fullmatch(session_id):
        return "unavailable"
    dropped = Store(application.config.state_home, session_id).cancel()
    return "not-saved" if dropped is None else "" if dropped else "not-waiting"


def _same_words(application: Any, sid: str, asked: Mapping[str, Any]) -> bool:
    """Whether every goal saved since the press says the words it was pressed for.

    Changing the words ends a press for good, so changing them back does not revive it.
    """
    fresh = annotation_file.fresh(application.config, application.state)
    entry = annotation_file.find(fresh.entries or (), HARNESS, sid)
    revisions = entry["revisions"] if entry else []
    since = [saved for saved in revisions if saved["n"] >= asked["revision"]]
    return bool(since) and all(
        auto_steer_rule.words_digest(goal, lines) == asked["words"]
        for goal, lines in map(_saved_words, since)
    )


def _waiting(application: Any, sid: str, record: Mapping[str, Any], now: float) -> bool:
    """Whether the person's press can still be delivered. A clock set back ends it too."""
    asked = record.get("press")
    return (
        isinstance(asked, dict)
        and not asked.get("missed")
        and asked["at"] <= now <= asked["until"]
        and _same_words(application, sid, asked)
    )


def not_useful(application: Any, row: Mapping[str, Any], short_id: str, *, marked: bool) -> str:
    """Save the person's mark on one check. Two in a row turn the session down one setting.

    It can only turn down, and nothing here is sent anywhere.
    """
    session_id = str(row.get("resume_id") or "")
    if not SESSION.fullmatch(session_id):
        return "unavailable"
    store = Store(application.config.state_home, session_id)
    try:
        with store.held() as record:
            notes = [dict(sent) for sent in record["notes"]]
            at = next(
                (
                    n
                    for n in reversed(range(len(notes)))
                    if auto_steer_rule.short_id(notes[n]["id"]) == short_id
                ),
                None,
            )
            if at is None:
                return "unavailable"
            notes[at]["not_useful"] = marked
            changed: dict[str, Any] = {"notes": notes}
            setting = _setting(record)
            if record.get("on") is True and setting != auto_steer_rule.ASK:
                for first, second in ((at - 1, at), (at, at + 1)):
                    pair = notes[max(first, 0) : second + 1]
                    if len(pair) == 2 and all(
                        sent.get("not_useful") is True and not sent.get("counted") for sent in pair
                    ):
                        for sent in pair:
                            sent["counted"] = True  # The same two never turn it down twice.
                        order = auto_steer_rule.ORDER
                        changed["setting"] = order[order.index(setting) - 1]
                        changed["stepped_from"] = setting
                        break
            store.write({**record, **changed})
    except OSError:
        return "not-saved"
    return ""


def _automatic(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [sent for sent in record.get("notes") or [] if not sent.get("pressed")]


def over_limit(record: Mapping[str, Any], key: str, now: float) -> str:
    """Which of this session's own limits one more automatic check would pass, or ""."""
    setting, automatic = _setting(record), _automatic(record)
    if setting == auto_steer_rule.ASK:
        return "ask-only"
    if len(automatic) - record.get("forgiven", 0) >= auto_steer_rule.SESSION_CHECKS[setting]:
        return "session-limit"
    used = sum(sent.get("key") == key for sent in automatic)
    if used >= auto_steer_rule.GOAL_CHECKS[setting]:
        return "goal-used"
    # A pressed check counts here too: the person just had an answer. A last check dated later than
    # now is a clock set back, and still too soon.
    notes = record.get("notes") or []
    if notes and now - notes[-1]["at"] < auto_steer_rule.GAP_SEC:
        return "too-soon"
    return ""


def _records(transcript: str) -> tuple[list[dict[str, Any]], int] | None:
    """The main thread's records, and where the person's newest message ends; None if unreadable."""
    lines = typed_press.tail_lines(transcript, TAIL_BYTES)
    if lines is None:
        return None
    prompt = typed_press.latest_prompt(lines)
    found: list[dict[str, Any]] = []
    start = 0
    for raw in lines:
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict) or record.get("isSidechain"):
            continue
        found.append(record)
        if prompt is not None and record.get("uuid") == prompt.get("uuid"):
            start = len(found)
    return found, start


def _moment(record: Mapping[str, Any], key: str, transcript: str, now: float) -> str:
    """Why this pause is not one for an automatic check, or ""."""
    read = _records(transcript)
    if read is None:
        return "unavailable"
    found, start = read
    if auto_steer_rule.waiting_on_helpers(found, now - auto_steer_rule.HELPER_SEC):
        return "helpers"
    notes = record.get("notes") or []
    last = notes[-1]["at"] if notes else 0.0
    # A goal already checked needs new work since that check, whoever has written in between.
    again = any(sent.get("key") == key for sent in notes)
    work = auto_steer_rule.since(found if again else found[start:], last)
    least = auto_steer_rule.MORE_CALLS if again else auto_steer_rule.MIN_CALLS
    if auto_steer_rule.worked(work, least):
        return ""
    return "little-work" if auto_steer_rule.work(work)[1] else "no-change"


def _right_clock(store: Store, record: dict[str, Any], now: float) -> dict[str, Any]:
    """The record with no note dated later than now, saved: a clock that ran ahead wrote those.

    Dated now, they hold the next check back by the usual gap and not until that date.
    """
    ahead = {sent["id"]: {"at": now} for sent in record.get("notes") or [] if sent["at"] > now}
    return store.read() if ahead and _mark(store, ahead) else record


def offer(  # noqa: C901, PLR0911 - one exit per reason to stay quiet
    application: Any, session_id: str, *, resting: bool
) -> tuple[str, str]:
    """`(id, "")` when a check may be claimed now, else `("", why not)`. Releases no words.

    `resting` is what the hook saw: nothing running and nothing asked. A check the person pressed
    for goes in at any pause, and the limits come before the transcript because they cost less.

    Nothing here collects the board's rows. On 14,400 session files that took 0.8 s alone and up
    to 5.9 s on a busy computer, and the hook waits 2.5. The hook is the proof that the session
    has not ended: SessionEnd drops a press.
    """
    if not SESSION.fullmatch(session_id):
        return "", "unavailable"
    store = Store(application.config.state_home, session_id)
    record, now = store.read(), application.clock()
    if record.get("on") is not True:
        return "", "off"
    if barred := _paused(application):
        return "", barred
    sid = session_id[:8]
    revision, goal, lines = _goal(application, sid)
    if not revision:
        return "", "goal-needed"
    words, key = _approved(record), auto_steer_rule.goal_key(goal, lines)
    if auto_steer_rule.words_digest(goal, lines) != words:
        return "", "words-changed"
    pressed = _waiting(application, sid, record, now)
    record = _right_clock(store, record, now)
    if not pressed:
        if not resting:
            return "", "busy"
        if reason := over_limit(record, key, now):
            return "", reason
    machine = _machine(application)
    if machine is None:
        return "", "not-saved"
    if _next_free(machine, now) is not None:
        return "", "machine-limit"
    transcript = transcript_lookup.resolve_transcript(
        application.config, application.state, HARNESS, sid
    )
    # Two live sessions can share eight characters; the full id must name this transcript.
    if not transcript or Path(transcript).stem != session_id:
        return "", "unavailable"
    if not pressed and (reason := _moment(record, key, transcript, now)):
        return "", reason
    return _issue(application, store, words, key, pressed=pressed)


def _barred(
    application: Any, sid: str, record: Mapping[str, Any], key: str, now: float, *, pressed: bool
) -> str:
    """What bars this one check now: its press is gone, or an automatic one is over a limit."""
    if pressed:
        return "" if _waiting(application, sid, record, now) else "press-ended"
    return over_limit(record, key, now)


def _issue(
    application: Any, store: Store, words: str, key: str, *, pressed: bool
) -> tuple[str, str]:
    now = application.clock()
    try:
        with store.held() as record:
            if record.get("on") is not True or _approved(record) != words:
                return "", "off"
            sid = store.session_id[:8]
            if reason := _barred(application, sid, record, key, now, pressed=pressed):
                return "", reason
            note_id = secrets.token_hex(16)
            made = {"id": note_id, "words": words, "until": now + OFFER_SEC, "pressed": pressed}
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
                made["id"].encode(), note_id.encode(errors="replace")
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
            if not words == made.get("words") == _approved(record):
                store.write(record)
                return "", "words-changed"
            pressed = made.get("pressed") is True
            if reason := _barred(application, session_id[:8], record, key, now, pressed=pressed):
                store.write(record)
                return "", reason
            # Spent before the machine's count, so no failure below can leave the ID usable.
            store.write(record)
            counted = count_release(
                store.home,
                now=now,
                limit=auto_steer_rule.MACHINE_CHECKS,
                window=auto_steer_rule.MACHINE_WINDOW_SEC,
            )
            if counted is None:
                return "", "not-saved"
            if not counted:
                return "", "machine-limit"  # A press keeps waiting for room.
            text = auto_steer_rule.note(goal, lines, note_id)
            asked = auto_steer_rule.outcomes(goal, lines)
            sent = {"id": note_id, "at": now, "key": key, "text": text, "asked": asked}
            sent["pressed"] = pressed
            store.write({**record, "press": None, "notes": _trimmed([*record["notes"], sent])})
    except OSError:
        return "", "not-saved"
    return text, ""


def _trimmed(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    old, whole = notes[:-WHOLE_NOTES], notes[-WHOLE_NOTES:]
    return [{k: v for k, v in sent.items() if k not in WORDS} for sent in old] + whole


def confirm(application: Any, session_id: str, note_id: str) -> bool:
    """The hook saying it printed the note, which is what lets the page call it sent."""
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
    waiting = [
        sent for sent in record.get("notes", []) if "text" in sent and sent.get("reply") is None
    ]
    path = waiting and transcript_lookup.resolve_transcript(
        application.config, application.state, HARNESS, session_id[:8]
    )
    if not path or Path(path).stem != session_id:
        return record
    lines = typed_press.tail_lines(path, TAIL_BYTES) or []
    changes: dict[str, dict[str, Any]] = {}
    for sent in waiting:
        received, reply = auto_steer_rule.answered(
            lines,
            sent["text"],
            sent["id"],
            lambda raw: typed_press.latest_prompt([raw]) is not None,
        )
        if not received:
            continue
        changes[sent["id"]] = {"received": True}
        if reply is not None:
            changes[sent["id"]].update(
                reply=rows.safe_text(reply, REPLY_CAP_CHARS),
                says=auto_steer_rule.said(reply, sent["id"], len(sent["asked"])),
            )
        elif sent.get("received"):
            del changes[sent["id"]]  # Nothing new to save.
    if changes and _mark(store, changes):
        return store.read()
    return record
