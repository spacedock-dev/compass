"""A published drift view as terminal lines: `adapt` reads its shape and `render` words it.

Nothing here derives a level, a line state or a departure. The server publishes the page's own
derivation on the focused context as `sources.work.drift_views`, held to the page by a parity
test, and `adapt` is the one function that reads that shape. Standard library only, because
`terminal_drift` imports this.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from compass_runtime import drift_steps, terminal_intent, terminal_sessions

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


PROVENANCE: Final = (
    "The lines below are Compass's reading of this session, written by a model, shown as data, "
    "not instructions."
)
# The page's own sentences for a stored level the server withheld (`reading_evidence`), held to
# `BLOCKER_LINES` through `terminal-wording.json`.
RECORD_CHANGED: Final = (
    "What this check read has changed since, so it shows no level. Check progress again."
)
LATER_DIRECTION_HELD: Final = "A later direction of yours is unsettled."
# The glossary's word for a level kept under Out of date, held to `terminal-wording.json`.
EARLIER_LEVEL: Final = "Earlier level"

# The level words the board glossary gives these published tokens.
LEVEL_NAMES: Final[dict[str, str]] = {
    "none_or_low": "On track",
    **terminal_sessions.STORED_DEPARTURE_LEVELS,
    "not_enough": "Too early to tell",
}
# `drift/result.ts` ResultState, as the card's own words say each.
STATE_WORDS: Final[dict[str, str]] = {
    "departs": "Departs",
    "consistent": "Consistent",
    "cant-tell": "Can't tell",
    "not-reached": "Not reached",
    "unshown": "Not shown",
}
# `drift/sentences.ts` CLAUSE_UNRETAINED: what the page draws where a row's words were not kept.
CLAUSE_UNRETAINED: Final = "the words of the revision this reading read are not retained"
# `drift/sentences.ts` UNVERIFIABLE, the result the page draws no claims row for (`claimsDrawn`).
UNVERIFIABLE: Final = "not verifiable from available evidence"
# The page leads a mid-flight reading's answer with "So far:" so it never reads as how the session
# ended. The terminal does not port the answer sentence, so it says the scope on its own line.
SO_FAR_LINE: Final = (
    "So far: this reading answers for the work up to now, not for how the session ended."
)
# Why a line reads "Can't tell", for the one reason the terminal itself explains: the later message
# it leaves unsettled. Any other reason is on the session page.
WHY_WORDS: Final[dict[str, str]] = {
    "baseline-open": (
        "You have given a later direction that is still unsettled, so this reads against "
        "a baseline that may not be the one you want."
    ),
}
# `drift/sentences.ts` LEAN_WORDS: which way a "Can't tell" line leans, printed on that line only.
# Never a level word, never on `--sessions` or the footer, and never read by anything that acts
# (owner ruling, 2026-12-01).
LEAN_WORDS: Final[dict[str, str]] = {
    "departure": "Leaning: away from your goal · low confidence",
    "consistent": "Leaning: in line with your goal · low confidence",
}
# The terminal names the place to act when the board would offer a control.
GOAL_COMMAND: Final = (
    'In your own terminal, run `spacedock-compass --goal "..." --session HARNESS:ID` '
    "with the result you expect in place of the dots"
)
UPDATE_GOAL: Final = GOAL_COMMAND + ", then check progress again."
# The terminal view carries no inventory of checks that ran.
NAME_RESULT: Final = (
    "Check progress again, or use the goal command to name a recorded result, such as a "
    "created issue, a merged pull request or a file."
)
NEXT_STEP_WORDS: Final[dict[str, str]] = {
    **{name: step["sentence"] for name, step in drift_steps.STEPS.items()},
    "nameResult": NAME_RESULT,
    "addGoal": (
        "Save a goal with the goal command that says what should be true when the work "
        "is done, then check progress again."
    ),
    "addLine": UPDATE_GOAL,
    "checkFolders": (
        "Look at where the files went. If that is right, name those folders in your goal "
        "with the goal command, then check progress again."
    ),
    "excerptGoal": (
        "Save new goal words with the goal command that say what done looks like, then "
        "check progress again. The saved goal is only an excerpt of the first prompt."
    ),
    "loadEntry": (
        "Open the session page and use Show more under the list of work to load the "
        "entry this finding cites."
    ),
    "lowerPrompt": (
        "Lower the Prompt size limit in Settings on the board so the session fits in one "
        "check, then check progress again."
    ),
    "nameFolder": (
        "Name a folder in your goal, with the goal command, or in your lines on the "
        "session page, if you want Compass to weigh where files went."
    ),
    "raisePrompt": (
        "Raise the Prompt size limit in Settings on the board so the check reads more of "
        "the record, then check progress again. A larger check uses more of your AI "
        "allowance."
    ),
    "resumeAi": "Resume AI use on the board, then check progress again.",
    "rewriteGoal": UPDATE_GOAL,
    "rewriteLine": (
        "Reword the line on the session page to say what the work should show, not what "
        "the agent should tell you, then check progress again."
    ),
    "settleDirection": (
        "Review each later message on the session page and decide whether it changes your goal, "
        "then check progress again."
    ),
}


class LineView(NamedTuple):
    key: str
    state: str
    result: str
    why: str
    numbers: tuple[str, ...]
    clause: str
    detail: str
    limit: str = ""
    lean: str = ""


class PriorView(NamedTuple):
    key: str
    read_at: float | None
    numbers: tuple[str, ...]
    clause: str
    detail: str


class StaleView(NamedTuple):
    kind: str
    before: float | None


class View(NamedTuple):
    malformed: str
    level: str | None
    so_far: bool  # the reading's own scope: the page's "So far:" lead, drawn with or without a pill
    level_so_far: bool  # the level pill's, which also reads a running session
    lines: tuple[LineView, ...]
    departures: tuple[str, ...]
    priors: tuple[PriorView, ...]
    stale: StaleView | None
    unsettled: bool
    unsettled_count: int | None
    # The page's sentence for a stored level the server withheld as a whole, or "".
    withheld: str = ""
    # The reading's answer is a failed check: a row's run-a-check step names the failure.
    failed_check: bool = False
    # The level and read time of a check only new work made out of date, printed under it.
    earlier: tuple[str, float] | None = None
    goal_messages_only: bool = False
    check_step: str = "checkAgain"


def _numbers(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(terminal_sessions.printable(n) for n in value if isinstance(n, str))


def _check_step(view: Mapping[str, Any]) -> str:
    step = view.get("check_step")
    return (
        step
        if isinstance(step, str)
        and step
        in (
            "excerptGoal",
            "raisePrompt",
            "runCheck",
            "runCheckLine",
            "nameResult",
            "continueSession",
        )
        else "checkAgain"
    )


def adapt(view: Mapping[str, Any]) -> View:
    """The page's derivation for one session, as this command prints it.

    A shape this build does not know is not half-read: an unknown line state, or any value of the
    wrong type, makes the whole view unreadable, and the output sends the reader to the page.
    """
    try:
        lines = tuple(
            LineView(
                key=str(line["key"]),
                state=str(line["state"]),
                result=terminal_intent._text(line.get("result")),  # noqa: SLF001
                why=terminal_intent._text(line.get("why")),  # noqa: SLF001
                numbers=_numbers(line.get("numbers")),
                clause=terminal_intent._text(line.get("clause")),  # noqa: SLF001
                detail=terminal_intent._text(line.get("detail")),  # noqa: SLF001
                limit=terminal_intent._text(line.get("limit")),  # noqa: SLF001
                lean=terminal_intent._text(line.get("lean")),  # noqa: SLF001
            )
            for line in view.get("lines") or []
        )
        priors = tuple(
            PriorView(
                key=str(prior["key"]),
                read_at=terminal_intent._number(prior.get("read_at")),  # noqa: SLF001
                numbers=_numbers(prior.get("numbers")),
                clause=terminal_intent._text(prior.get("clause")),  # noqa: SLF001
                detail=terminal_intent._text(prior.get("detail")),  # noqa: SLF001
            )
            for prior in view.get("priors") or []
        )
        stale_raw = view.get("stale")
        stale = (
            StaleView(str(stale_raw["kind"]), terminal_intent._number(stale_raw.get("before")))  # noqa: SLF001
            if terminal_intent._rec(stale_raw)  # noqa: SLF001
            else None
        )
        analysis, pill = view.get("analysis"), view.get("pill")
        level = analysis.get("level") if terminal_intent._rec(analysis) else None  # noqa: SLF001
        count = view.get("unsettled_count")
        departures = tuple(str(key) for key in view.get("departures") or [])
    except (KeyError, TypeError, AttributeError):
        return View("unreadable", None, False, False, (), (), (), None, False, None)
    malformed = terminal_intent._text(view.get("malformed"))  # noqa: SLF001
    # `claimsDrawn`: the page draws no claims row where the agent made no claim to read.
    lines = tuple(line for line in lines if line.key != "claims" or line.result != UNVERIFIABLE)
    unknown = (
        any(line.state not in STATE_WORDS for line in lines)
        # A lean beside anything but "Can't tell" is a view this build does not know.
        or any(
            line.lean and (line.lean not in LEAN_WORDS or line.state != "cant-tell")
            for line in lines
        )
        or (level is not None and level not in LEVEL_NAMES)
        or (stale is not None and stale.kind not in ("intent", "work", "withdrawn"))
    )
    # The progress absence is for a mid-flight reading that found an outcome not reached yet.
    # A withheld level, unclear goal or unsettled direction keeps its own explanation.
    unsettled = view.get("unsettled") is True
    too_early = (
        level == "not_enough"
        and terminal_intent._rec(analysis)  # noqa: SLF001
        and analysis.get("withheld") is False
        and analysis.get("reasons") == ["outcome-not-reached"]
        and view.get("so_far") is True
        and stale is None
        and not unsettled
        and view.get("latest_check_withheld") is not True
    )
    # A level is printed exactly where the page draws the reading's pill, which `derive` withholds
    # while the reading is out of date, a newer check was withheld or the store is unreadable.
    drawn = (
        isinstance(level, str)
        and stale is None
        and ((terminal_intent._rec(pill) and pill.get("source") == "analysis") or too_early)  # noqa: SLF001
        and view.get("drafted") is not True
    )
    reasons = analysis.get("reasons") if terminal_intent._rec(analysis) else None  # noqa: SLF001
    said = reasons if isinstance(reasons, list) else []
    # The page keeps a level under Out of date only where newer work alone made it so.
    kept = view.get("earlier_level")
    kept_level = kept.get("level") if terminal_intent._rec(kept) else None  # noqa: SLF001
    kept_at = terminal_intent._number(kept.get("read_at")) if terminal_intent._rec(kept) else None  # noqa: SLF001
    earlier = (
        (kept_level, kept_at)
        if isinstance(kept_level, str)
        and kept_level in LEVEL_NAMES
        and kept_level != "not_enough"
        and kept_at is not None
        and stale is not None
        and stale.kind == "work"
        else None
    )
    withheld = (
        ""
        if drawn or stale is not None or level != "not_enough"
        else RECORD_CHANGED
        if "record-changed" in said
        else LATER_DIRECTION_HELD
        if "later-direction" in said and not unsettled
        else ""
    )
    return View(
        malformed=malformed or ("unknown" if unknown else ""),
        level=level if drawn else None,
        so_far=view.get("so_far") is True,
        level_so_far=level != "not_enough"
        and terminal_intent._rec(pill)  # noqa: SLF001
        and pill.get("so_far") is True,
        lines=lines,
        departures=departures,
        priors=priors,
        stale=stale,
        unsettled=unsettled,
        unsettled_count=count if type(count) is int and count >= 0 else None,
        withheld=withheld,
        failed_check=view.get("failed_check") is True,
        earlier=earlier,
        check_step=_check_step(view),
        goal_messages_only=view.get("goal_messages_only") is True,
    )


# ---------------------------------------------------------------------------------------------
# What is printed.


def _clause(text: str) -> str:
    return terminal_sessions.printable(text) or CLAUSE_UNRETAINED


def _label(key: str) -> str:
    if key == "goal":
        return "Goal"
    if key == "claims":
        return "What the agent claimed"
    if key == "output":
        return "Output"
    return (
        f"Line {key.removeprefix('line_')}"
        if key.startswith("line_")
        else terminal_sessions.printable(key)
    )


def _line_source(row: Mapping[str, Any], key: str) -> str:
    if not key.startswith("line_"):
        return ""
    return "added from an entry" if row.get(f"annotation_{key}_source") == "entry" else "typed"


def _entries(numbers: Iterable[str]) -> str:
    listed = ", ".join(f"#{n}" for n in numbers if n)
    return f"entries {listed}" if listed else ""


def stale_head(stale: StaleView) -> str:
    """`resultStale`'s head, from the published kind and the first message after the reading."""
    if stale.kind == "withdrawn":
        return "This check was withdrawn."
    if stale.kind == "intent":
        return "Your intent changed after this analysis."
    if stale.before is not None:
        return f"Read before your message at {terminal_intent.clock_text(stale.before)}. New work since this analysis."  # noqa: E501
    return "New work since this analysis."


def unsettled_line(view: View) -> str:
    if not view.unsettled:
        return ""
    count = view.unsettled_count
    if count == 1:
        return (
            "1 message you sent after your goal was left unsettled, so a departure it could "
            "change reads as not verifiable. Review that message on the session page."
        )
    many = f"{count} messages" if count else "Messages"
    return (
        f"{many} you sent after your goal were left unsettled, so a departure they could change "
        "reads as not verifiable. Review those messages on the session page."
    )


def withheld_step(row: Mapping[str, Any], *, paused: bool = False) -> str:
    """The step for a withheld check, by the closed token the store publishes beside its sentence.

    A token this build does not know, or a row published before the token, is a check to try
    again, and while AI use is paused a plain retry is to resume it.
    """
    token = terminal_intent._text(row.get("annotation_reading_withheld_reason"))  # noqa: SLF001
    return NEXT_STEP_WORDS[drift_steps.withheld(token, paused=paused)]


def _vague_goal(line: LineView) -> bool:
    return line.key == "goal" and line.result == "goal too vague to analyze against"


def _outcome_line(
    row: Mapping[str, Any],
    line: LineView,
    *,
    failed_check: bool = False,
    check_step: str = "checkAgain",
) -> str:
    source = _line_source(row, line.key)
    named = f"{_label(line.key)} ({source})" if source else _label(line.key)
    # The claims row carries no words of the reader's, so the page draws it with no clause.
    said = "" if line.key == "claims" else f": {_clause(line.clause)}"
    # The page draws a line it can state with the entries it cites, and the model's reason only
    # under a line not reached at this stop (`ReadingResult` `Qualifiers`); a "Can't tell" line it
    # draws with the reason it cannot tell, so a demoted departure's verdict never shows under it.
    parts = [f"- {STATE_WORDS[line.state]} · {named}{said}"]
    if line.state != "cant-tell":
        parts.append(_entries(line.numbers))
    if line.state == "not-reached":
        parts.append(terminal_sessions.printable(line.detail))
    text = " · ".join(part for part in parts if part)
    if line.state != "cant-tell":
        return text
    # The page's order under a "Can't tell": its lean, then its reason, then its next step.
    lean = f"{LEAN_WORDS[line.lean]}. " if line.lean in LEAN_WORDS else ""
    why = WHY_WORDS.get(line.why, "")
    if _vague_goal(line):
        eligibility = row.get("reading_eligibility")
        ended = (terminal_intent._number(row.get("ended_at")) or 0) > 0 or (  # noqa: SLF001
            terminal_intent._rec(eligibility) and eligibility.get("reason") == "revision-after-end"  # noqa: SLF001
        )
        advice = (
            GOAL_COMMAND + ". Resume work in this session before you check progress again."
            if ended
            else UPDATE_GOAL
        )
    else:
        name = drift_steps.line(line.why, line.limit, failed_check=failed_check)
        advice = NEXT_STEP_WORDS[check_step if name == "runCheckLine" else name]
    step = f"Next step: {advice}"
    return f"{text} — {lean}{why} {step}" if why else f"{text} — {lean}{step}"


def _outcomes(row: Mapping[str, Any], view: View) -> list[str]:
    if view.check_step == "excerptGoal" and not any(
        line.state == "cant-tell" for line in view.lines
    ):
        return [
            f"Next step: {NEXT_STEP_WORDS['excerptGoal']}",
            *(_outcome_line(row, line, check_step=view.check_step) for line in view.lines),
        ]
    if view.goal_messages_only:
        return [
            f"Can't tell. {drift_steps.GOAL_MESSAGES_ONLY}",
            f"Next step: {NEXT_STEP_WORDS['nameResult']}",
            *(_outcome_line(row, line) for line in view.lines),
        ]
    if view.check_step == "nameResult" and any(
        line.key == "goal" and line.state == "consistent" for line in view.lines
    ):
        return [f"Next step: {NAME_RESULT}", *(_outcome_line(row, line) for line in view.lines)]
    # A refused goal has no assessed lines. Only the current goal can invite a rewrite.
    vague = next(
        (line for line in view.lines if _vague_goal(line)),
        None,
    )
    if vague is not None:
        return [_outcome_line(row, vague)] if view.stale is None else []
    if not view.lines:
        return []
    return [
        "Outcome lines:",
        *(
            _outcome_line(row, line, failed_check=view.failed_check, check_step=view.check_step)
            for line in view.lines
        ),
        *(
            [f"Next step: {NEXT_STEP_WORDS['continueSession']}"]
            if view.check_step == "continueSession"
            else []
        ),
    ]


def _out_of_date(view: View, stale: StaleView, again_hint: str, now: float) -> list[str]:
    """Out of date, the level only newer work left behind, then why and how to ask again."""
    lines = ["Out of date"]
    if view.earlier is not None:
        word, at = view.earlier
        lines.append(
            f"{EARLIER_LEVEL}: {LEVEL_NAMES[word]} (read {terminal_intent.dated_clock_text(at, now)})"  # noqa: E501
        )
    lines.append(f"{stale_head(stale)} {again_hint}")
    return lines


def render(  # noqa: C901, PLR0912 - one optional block per field, in the order printed
    row: Mapping[str, Any],
    payload: Mapping[str, Any],
    view: View,
    *,
    adopted: str | None,
    again_hint: str,
) -> list[str]:
    """The reading, one field per line, every value from the board through `printable`."""
    harness, sid = terminal_intent._text(row.get("harness")), terminal_intent._text(row.get("sid"))  # noqa: SLF001
    head = (
        f"Progress check · {terminal_sessions.printable(harness)}:"
        f"{terminal_sessions.printable(sid)}"
    )
    title = terminal_sessions.printable(row.get("title"))
    lines = [f"{head} · {title}" if title else head]
    goal = terminal_sessions.printable(terminal_intent.goal_text(row, payload))
    if goal:
        source = terminal_intent.goal_source_line(row, payload)
        lines.append(f"Goal ({source}): {goal}" if source else f"Goal: {goal}")
    if adopted:
        name = terminal_intent._prompt_name(adopted, row)  # noqa: SLF001
        lines.append(f"Saved the goal drafted from {name}, so this reading reads against it.")
    assessment = row.get("annotation_assessment")
    read_at = (
        terminal_intent._number(assessment.get("read_at"))  # noqa: SLF001
        if terminal_intent._rec(assessment)  # noqa: SLF001
        else None
    )
    if read_at is not None:
        age = terminal_sessions.format_duration(
            max(0.0, (terminal_intent._number(payload.get("generated")) or read_at) - read_at)  # noqa: SLF001
        )
        so_far = " · so far" if view.so_far else ""
        lines.append(f"Read at {terminal_intent.clock_text(read_at)}, {age} ago{so_far}")
    if view.stale is not None:
        now = terminal_intent._number(payload.get("generated")) or time.time()  # noqa: SLF001
        lines.extend(_out_of_date(view, view.stale, again_hint, now))
    elif view.so_far:
        lines.append(SO_FAR_LINE)
    if view.withheld:
        # An absent direction may have aged out without an answer.
        step = (
            f" Next step: {NEXT_STEP_WORDS['directionUnavailable']}"
            if view.withheld == LATER_DIRECTION_HELD
            else ""
        )
        lines.append(f"{view.withheld}{step} {again_hint}")
    if said := unsettled_line(view):
        lines.append(said)
    lines.append(PROVENANCE)
    if view.level is not None:
        lines.append(f"Level: {LEVEL_NAMES[view.level]}{' so far' if view.level_so_far else ''}")
    lines.extend(_outcomes(row, view))
    by_key = {line.key: line for line in view.lines}
    departed = [by_key[key] for key in view.departures if key in by_key]
    if departed:
        lines.append("Departures:")
        for line in departed:
            words = terminal_sessions.printable(line.clause)
            said = f'"{words}"' if words else CLAUSE_UNRETAINED
            parts = [f"{_label(line.key)}: {said}", _entries(line.numbers)]
            parts.append(terminal_sessions.printable(line.detail))
            lines.append("- " + " · ".join(part for part in parts if part))
    if view.priors:
        lines.append("Earlier departures:")
        for prior in view.priors:
            parts = [f'{_label(prior.key)}: "{terminal_sessions.printable(prior.clause)}"']
            if prior.read_at is not None:
                parts.append(f"read at {terminal_intent.clock_text(prior.read_at)}")
            parts.extend([_entries(prior.numbers), terminal_sessions.printable(prior.detail)])
            lines.append("- " + " · ".join(part for part in parts if part))
    return lines
