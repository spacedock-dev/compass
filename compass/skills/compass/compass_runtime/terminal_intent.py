"""The goal a session's reading is held to, and where it came from, as the page says it."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any, Final, NamedTuple, TypeGuard

from compass_runtime import terminal_sessions

if TYPE_CHECKING:
    from collections.abc import Mapping


_SESSION_GOAL: Final = "session-goal"
_PROMPT_SENT: Final = "sent-prompt"
_PROMPT_SOURCES: Final = (
    "latest-prompt",
    "first-prompt",
    "chosen-prompt",
    _SESSION_GOAL,
    _PROMPT_SENT,
)
_GOAL_HARNESSES: Final = ("claude", "codex", "antigravity")
_PROMPT_HARNESSES: Final = ("claude", "codex")
_EXCERPT_READ_WHOLE: Final = " · Shortened here; Analyze reads the whole prompt"
_HELD_CAP_DEFAULT: Final = 800


class Draft(NamedTuple):
    text: str
    at: float | None
    source: str
    cut: bool = False


# ---------------------------------------------------------------------------------------------
# Small readers, each the page's own.


def _number(value: object) -> float | None:
    """The page's `nextNumber`: a finite number, never a bool."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _rec(value: object) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def clock_text(at: float) -> str:
    """The page's `clock`: wall-clock hours and minutes in the reader's own zone."""
    return time.strftime("%H:%M", time.localtime(at))


def dated_clock_text(at: float, now: float) -> str:
    """The page's `datedClock`: the date in front where `at` is not `now`'s day, so an old
    reading never reads as today's."""
    then, today = time.localtime(at), time.localtime(now)
    if (then.tm_year, then.tm_yday) == (today.tm_year, today.tm_yday):
        return clock_text(at)
    return time.strftime("%Y-%m-%d %H:%M", then)


# ---------------------------------------------------------------------------------------------
# The goal a goal-less session arrives with, from the row alone (`sessions/intent.ts` and
# `intent/derive.ts`). No reader state is held here: no unsaved box, no chosen prompt, no found
# goal, which is the page as freshly loaded.


def _copied(row: Mapping[str, Any], field: str) -> bool:
    entries = row.get("copied_prompts")
    return isinstance(entries, list) and any(
        _rec(e) and isinstance(e.get("quoted_as"), list) and field in e["quoted_as"]
        for e in entries
    )


def _opened_with_control(row: Mapping[str, Any]) -> bool:
    return row.get("harness") in _PROMPT_HARNESSES and row.get("first_prompt_control") is True


def _instruction(row: Mapping[str, Any], label: str) -> Mapping[str, Any] | None:
    found = row.get("instruction")
    if not _rec(found) or _copied(row, "instruction") or _text(found.get("label")) != label:
        return None
    text = found.get("text")
    return found if str("" if text is None else text).strip() else None


def prompt_candidate(row: Mapping[str, Any], source: str) -> Draft | None:
    if row.get("harness") not in _PROMPT_HARNESSES:
        return None
    held_fields = row.get("codex_held_prompt_fields", [])
    if held_fields is None:
        return None
    held_fields = held_fields if isinstance(held_fields, list) else []
    text, at = "", None
    if source == "first-prompt":
        if "first_prompt" in held_fields or _copied(row, "first_prompt"):
            return None
        text, at = _text(row.get("first_prompt")), _number(row.get("first_prompt_at"))
    elif row.get("harness") == "claude":
        asked = _instruction(row, "asked")
        if asked is not None:
            text, at = _text(asked.get("text")), _number(asked.get("at"))
    elif row.get("prompt_states_work") is True and "title" not in held_fields:
        text, at = terminal_sessions.latest_codex_words(row), _number(row.get("prompt_at"))
    if row.get("harness") == "codex" and "codex_prompt_sources" in row:
        at = _native_prompt_at(row, source)
        if at is None:
            text = ""
    named = terminal_sessions.first_source(row) if source == "first-prompt" else source
    return Draft(text, at if at is not None and at > 0 else None, named) if text else None


def _native_prompt_at(row: Mapping[str, Any], source: str) -> float | None:
    native = row.get("codex_prompt_sources")
    if not _rec(native):
        return None
    ref = native.get("first_prompt" if source == "first-prompt" else "title")
    return _number(ref.get("at")) if _rec(ref) and ref.get("fact_id") else None


def session_goal_candidate(row: Mapping[str, Any]) -> Draft | None:
    stated = row.get("session_goal")
    if row.get("harness") not in _GOAL_HARNESSES or not _rec(stated):
        return None
    cut = stated.get("cut") is True and isinstance(stated.get("offered"), str)
    words = stated.get("offered") if cut else stated.get("text")
    text = words.strip() if isinstance(words, str) else ""
    at = _number(stated.get("at"))
    return Draft(text, at, _SESSION_GOAL, cut) if text and at is not None and at > 0 else None


def _annotate_on(payload: Mapping[str, Any]) -> bool:
    return payload.get("annotate") is True


def _discarded(row: Mapping[str, Any]) -> bool:
    return _number(row.get("annotation_discarded_at")) is not None


def draft(row: Mapping[str, Any], payload: Mapping[str, Any]) -> Draft | None:
    """`intentDraft` with nothing held: the /goal, else the first prompt, else the latest."""
    if not _annotate_on(payload) or _text(payload.get("annotate_unreadable")):
        return None
    if (
        row.get("annotation_goal_unreadable")
        or _discarded(row)
        or _text(row.get("annotation_goal")).strip()
    ):
        return None
    stated = session_goal_candidate(row)
    if stated is not None:
        return stated
    if _opened_with_control(row):
        return None
    for source in ("first-prompt", "latest-prompt"):
        candidate = prompt_candidate(row, source)
        if candidate is not None and candidate.at is not None:
            return candidate
    return _focused_latest_prompt(row, payload.get("latest_prompt"))


def _focused_latest_prompt(row: Mapping[str, Any], latest: Any) -> Draft | None:
    if (
        row.get("harness") == "codex"
        and row.get("prompt_states_work") is True
        and _rec(latest)
        and isinstance(version := row.get("codex_hold_version"), str)
        and latest.get("hold_version") == version
        and latest.get("displayed_at") == row.get("prompt_at")
        and (text := _text(latest.get("text"))) == terminal_sessions.latest_codex_words(row)
        and text
        and (at := _number(latest.get("at"))) is not None
        and at > 0
    ):
        return Draft(text, at, "latest-prompt")
    return None


def _prompt_name(source: str, row: Mapping[str, Any]) -> str:
    if source == _PROMPT_SENT:
        return f"the message {terminal_sessions.sent_by(row)} sent"
    return {
        "first-prompt": "your first prompt",
        "latest-prompt": "your latest prompt",
        _SESSION_GOAL: "your /goal",
    }.get(source, "the prompt you chose")


def _goal_cut(payload: Mapping[str, Any]) -> str:
    cap = _number(payload.get("annotate_goal_cap"))
    if cap is None or cap <= 0:
        cap = _number(payload.get("annotate_cap"))
    whole = round(cap) if cap is not None and cap > 0 else _HELD_CAP_DEFAULT
    return f" · Shortened to fit {whole:,} characters; Analyze reads this shortened goal"


def goal_text(row: Mapping[str, Any], payload: Mapping[str, Any]) -> str:
    """The goal box as the page draws it with nothing held: the draft, else the stored goal."""
    drafted = draft(row, payload)
    return drafted.text if drafted is not None else _text(row.get("annotation_goal"))


def goal_source_line(  # noqa: PLR0911 - one return per provenance the page names
    row: Mapping[str, Any], payload: Mapping[str, Any]
) -> str:
    """`goalSourceLine` with nothing held: where the goal came from, and whether it is saved."""
    if _text(payload.get("annotate_unreadable")):
        return ""
    drafted = draft(row, payload)
    discarded = _discarded(row)
    stored = "" if discarded else _text(row.get("annotation_goal"))
    text = drafted.text if drafted is not None else _text(row.get("annotation_goal"))
    if not text.strip():
        return ""
    if drafted is not None:
        if drafted.source == _SESSION_GOAL:
            when = f" at {clock_text(drafted.at)}" if drafted.at else ""
            return f"From your /goal{when} · not saved{_goal_cut(payload) if drafted.cut else ''}"
        clipped = drafted.cut or drafted.text.endswith("…")
        name = _prompt_name(drafted.source, row)
        return f"Drafted from {name} · not saved{_EXCERPT_READ_WHOLE if clipped else ''}"
    if not stored.strip():
        return ""
    source = _text(row.get("annotation_goal_source"))
    if source in _PROMPT_SOURCES:
        at = _number(row.get("annotation_goal_source_at"))
        if source == _SESSION_GOAL:
            stated = session_goal_candidate(row)
            still_cut = stated is not None and stated.cut and stated.text == stored
            still_cut = still_cut and stated is not None and stated.at == at
            when = f" at {clock_text(at)}" if at is not None and at > 0 else ""
            return f"From your /goal{when} · saved{_goal_cut(payload) if still_cut else ''}"
        excerpt = _EXCERPT_READ_WHOLE if stored.endswith("…") else ""
        return f"From {_prompt_name(source, row)} · saved{excerpt}"
    saved_at = _number(row.get("annotation_goal_saved_at"))
    if saved_at is None:
        saved_at = _number(row.get("annotation_at"))
    if saved_at is not None and saved_at > 0:
        return f"You typed this · saved at {clock_text(saved_at)}"
    return "You typed this · saved"
