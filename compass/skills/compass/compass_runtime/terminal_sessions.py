"""What `--sessions` and `--sessions waiting` print, derived from one published board payload.

Standard library only, and no runtime module, for the reason `terminal_client` gives: a short
command runs before the collectors load. The reasoning, and what was rejected, is in
[R-1](docs/design-runtime-architecture.md#r-1-one-responsibility-per-file-and-the-launcher-owns-none).

Every rule here is a port of one the board applies in TypeScript: the Sessions screen's two groups
(`observed/model.ts`, `sessions/rows.ts`), its row words (`observed/session.ts`) and the Attention
queue's "Needs you now" (`attention/model.ts`). The board is the oracle. A recorded payload and an
expected file are read by this module's tests and by `terminalParity.test.ts`, so a rule that moves
on one side fails the other. Nothing is composed here that the board does not say, and the drift
level and the word "unread" are never said: readership is not published, and
[DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)
keeps a level off a Sessions row.

A payload is untrusted. Collectors leave control characters in published text on purpose, so every
value that is printed passes through `printable` first.
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Final, NamedTuple, TypeGuard
from urllib.parse import quote

Row = Mapping[str, Any]

_LIST_FIELDS: Final = (
    "sessions",
    "harnesses",
    "generated",
    "window_hours",
    "show_all",
    "tripwires",
    "ends_observable",
    "ask",
    "asks",
    "annotate",
    "annotate_unreadable",
    "reading_routes",
    "checkout_files",
)
_SESSION_FIELDS: Final = (
    "declared_parent",
    "declared_parent_state",
    "waiting_on_child",
    "group",
    "group_source",
    "harness",
    "sid",
    "project",
    "project_key",
    "project_identity_source",
    "project_name",
    "spacedock",
    "subagents",
    "subagent_hierarchy",
    "subagent_events",
    "resume_id",
    "state",
    "state_detail",
    "acquisition",
    "stored_progress",
    "wait_unconfirmed",
    "blocked_since",
    "title",
    "title_prompt",
    "first_prompt_control",
    "last_activity",
    "tasks",
    "turn",
    "ended_at",
    "finished_at",
    "turn_end_at",
    "headless",
    "dirty",
    "changed",
    "git_reading",
    "source_gaps",
    "instruction",
    "first_prompt",
    "first_prompt_at",
    "first_prompt_sender",
    "prompt_states_work",
    "prompt_at",
    "session_goal",
    "copied_prompts",
    "codex_held_prompt_fields",
    "codex_prompt_sources",
    "annotation_goal",
    "annotation_goal_source",
    "annotation_goal_unreadable",
    "annotation_line_1",
    "annotation_line_2",
    "annotation_line_3",
    "annotation_line_4",
    "annotation_line_5",
    "annotation_line_6",
    "annotation_assessment",
    "annotation_reading_count",
    "annotation_reading_withheld",
    "annotation_reading_refused",
    "departure_checked",
    "departures",
    "loop",
    "delegated_launches",
    "delegated_unpaired",
    "delegated_quiet_since",
)
_HARNESS_FIELDS: Final = ("key", "label", "error", "reports_needs_input")
_ASK_FIELDS: Final = ("id", "harness", "session_id", "project", "question", "options", "age_sec")
_NESTED_FIELDS: Final = {
    "tasks": ("status", "subject"),
    "turn": ("long",),
    "loop": ("errors", "recovered"),
    "instruction": ("label", "text", "at"),
    "copied_prompts": ("quoted_as",),
    "session_goal": ("text", "offered", "cut", "at"),
    "departures": ("at",),
}


def _project(value: Any, fields: tuple[str, ...]) -> Any:
    if isinstance(value, list):
        return [_project(item, fields) for item in value]
    if isinstance(value, dict):
        return {key: value[key] for key in fields if key in value}
    return value


def list_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The terminal list's fields from one published snapshot, without its observation history."""
    result = {key: payload[key] for key in _LIST_FIELDS if key in payload}
    if "reading_routes" in result:
        # Only which harnesses have a route: the absence word asks that and nothing the route holds.
        routes = result["reading_routes"]
        result["reading_routes"] = (
            {key: {} for key, route in routes.items() if isinstance(route, dict)}
            if isinstance(routes, dict)
            else {}
        )
    if isinstance(result.get("tripwires"), dict):
        result["tripwires"] = _project(result["tripwires"], ("enabled",))
    for key, fields in (
        ("sessions", _SESSION_FIELDS),
        ("harnesses", _HARNESS_FIELDS),
        ("asks", _ASK_FIELDS),
    ):
        if key in result:
            result[key] = _project(result[key], fields)
    progress_available = payload.get("annotate") is True and not payload.get("annotate_unreadable")
    for row in _records(result.get("sessions")):
        if "stored_progress" in row:
            row["stored_progress"] = stored_progress(row) if progress_available else None
        # Unknown assessment keys invalidate a reading; trimming them would invent a departure.
        # Keep the assessment intact so the board's schema rejection remains the same.
        for key, nested_fields in _NESTED_FIELDS.items():
            if key in row:
                row[key] = _project(row[key], nested_fields)
    return result


GOAL_WIDTH: Final = 120
NOT_CHECKED_YET: Final = "Not checked yet"
UNAVAILABLE_GOAL: Final = "Saved goal unavailable"
# The glossary's plain word for the expected-outcome lines, pinned by terminal-wording.json.
DONE_LOOKS_LIKE: Final = 'What "done" looks like'

# Ruled progress words from the board glossary, pinned by terminal-wording.json.
STORED_DEPARTURE_LEVELS: Final = {
    "medium": "Slightly off course",
    "high": "Off course",
    "extreme": "Way off course",
}


STORED_PROGRESS_WORDS: Final = {
    "out-of-date": "Out of date",
    "goal-unclear": "Goal too vague to check",
}


def stored_progress(source: Row) -> str | None:
    """Read only the board's closed set of published progress tokens."""
    token = source.get("stored_progress")
    if (
        source.get("harness") != "codex"
        and source.get("annotation_goal_unreadable") is not True
        and isinstance(token, str)
        and (token in STORED_DEPARTURE_LEVELS or token in STORED_PROGRESS_WORDS)
    ):
        return token
    return None


def stored_departure(source: Row) -> str | None:
    """Read the departure tokens shared by the terminal list and status footer."""
    token = stored_progress(source)
    return token if token is not None and token in STORED_DEPARTURE_LEVELS else None


# Spelt as the page spells them (`sessions/intent.ts`) and checked against the vocabulary fixture,
# which the Python producers generate. A reading with a key outside the list is one this build
# cannot read, and a reading half-read is not shown.
READING_ASSESSMENT_KEYS: Final = (
    "goal_source",
    "goal_source_at",
    "revision_read",
    "revision_read_at",
    "window_start",
    "read_at",
    "stamp",
    "cutoff",
    "scope",
    "scope_text",
    "ended_at_read",
    "evidence_through",
    "snapshot_through",
    "coverage",
    "goal_verdict",
    "ci",
    "criteria",
)
READING_CLAIMS: Final = "claims"
_OUTCOME_LINE = re.compile(r"line_([1-9][0-9]*)")
_OUTCOME_LINES_MAX = 6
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
# Whose recorded turn end is shown as a finished turn. A list for display alone: what
# Check progress may read at a turn stop is `reading_wording.TURN_STOP_HARNESSES`.
_STOP_HARNESSES: Final = ("claude", "codex", "kimi")
_QUIET_LAUNCH_SEC: Final = 1800

_COMMANDS: Final = {"claude": "claude --resume {}", "codex": "codex resume {}"}
# The page's `resumeCommand` grammar, first character included: a `-`-leading token is a flag to
# either CLI, and both have a valueless flag that turns their permission checks off.
_RESUME_TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")
_UUID_CHARS: Final = frozenset("0123456789abcdefABCDEF-")
_CLAUDE_SID_LEN: Final = 8

# A string sequence (OSC, DCS, SOS, PM, APC) goes whole with its payload in both its 7-bit and
# 8-bit spelling: stripping only the starter byte left an OSC 52 clipboard payload as plain text.
# The payload excludes line breaks, which a real one never holds, so an unterminated sequence ends
# at its line instead of swallowing the rest of a multi-line report. Terminators: BEL, ESC \ or
# the 8-bit ST.
_ESCAPES = re.compile(
    "(?:\x1b\\]|\x9d)[^\x07\x1b\x9c\r\n]*(?:\x07|\x1b\\\\|\x9c)?"  # an OSC
    "|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c\r\n]*(?:\x1b\\\\|\x9c)?"  # DCS, SOS, PM, APC
    "|(?:\x1b\\[|\x9b)[0-?]*[ -/]*[@-~]?"  # a CSI
    "|\x1b[ -/]*[0-~]?"  # any other two-character escape
)
# Format characters can hide words without belonging to the control-character category.
_UNSAFE = re.compile(
    r"[\u00ad\u061c\u180e\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\ufff9-\ufffb]"
)
# Preserve subdivision flag syntax, not arbitrary invisible tag payloads.
# The terminal output policy lives in docs/design-runtime-architecture.md#terminal-output.
_FLAG_OR_TAG = re.compile(
    "(\U0001f3f4[\U000e0061-\U000e007a]{2}"
    "[\U000e0030-\U000e0039\U000e0061-\U000e007a]{1,3}\U000e007f)"
    "|[\U000e0000-\U000e007f]"
)
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_LINE_CONTROLS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f]")  # `_CONTROLS` less the tab
# What `printable_text` turns into a space inside a line. A tab is left alone, because it cannot
# steer a terminal and a log's indentation needs it. A lone `\r` stays a blank rather than a line
# break, so a value inside a report cannot start a line of its own; only CRLF ends a line.
_OTHER_BLANKS = re.compile(r"[\r\f\v\u2028\u2029]")
_CRLF = re.compile(r"\r\n")
_SPACES = re.compile(r"[ \t\r\n\f\v\u2028\u2029]+")

_ACTIVE_EMPTY: Final = "No exact session has active evidence right now."
_HISTORY_EMPTY: Final = "No recent-history rows in this payload."
_UNCONFIRMED: Final = (
    "Unconfirmed: no positive observation in 5 minutes; prompt may still be standing"
)


def printable(value: object) -> str:
    """`value` as one line of text a terminal cannot be steered by.

    Escape sequences are removed whole, so an OSC 52 clipboard write leaves no payload text behind.
    Bidirectional controls and every remaining control character go too, and every run of
    whitespace, line breaks included, becomes one space.
    """
    text = _ESCAPES.sub("", "" if value is None else str(value))
    text = _FLAG_OR_TAG.sub(r"\1", text)
    text = _SPACES.sub(" ", text)
    return _CONTROLS.sub("", _UNSAFE.sub("", text)).strip()


def printable_text(value: object) -> str:
    """`value` cleaned as `printable` does, but with its line breaks and spacing kept.

    For a multi-line report: each line is cleaned on its own, so the structure and indentation
    survive and nothing in a line can steer the terminal. CRLF ends a line, so a Windows log keeps
    its shape; a tab stays; a lone carriage return, form feed, vertical tab and the Unicode line
    separators become one space.
    """
    text = _CRLF.sub("\n", "" if value is None else str(value))
    text = _FLAG_OR_TAG.sub(r"\1", text)
    return "\n".join(
        _LINE_CONTROLS.sub("", _UNSAFE.sub("", _OTHER_BLANKS.sub(" ", _ESCAPES.sub("", line))))
        for line in text.split("\n")
    )


def _duration_parts(seconds: object) -> tuple[tuple[int, str], ...]:
    number = _num(seconds)
    if number is None or number < 0:
        return ()
    whole = math.floor(number)
    if whole < 60:
        return ((whole, "second"),)
    if whole < 3600:
        return ((whole // 60, "minute"),)
    if whole < 86400:
        hours, minutes = divmod(whole // 60, 60)
        return ((hours, "hour"), (minutes, "minute"))
    days, hours = divmod(whole // 3600, 24)
    return ((days, "day"), (hours, "hour"))


def pending_pause(kind: object) -> str:
    subject = {
        "search": "goal search",
        "check": "progress check",
        "summary": "summary",
        "sweep": "model call",
    }.get(str(kind))
    if not subject:
        return ""
    return (
        f"Compass cannot yet confirm that a {subject} has stopped. "
        "Wait for the warning on the board to clear before you resume. "
        "If the warning stays, leave AI use paused. On the computer running Compass, "
        "check whether the command is still running. If you can't tell, ask the person "
        "who runs Compass to check before you resume."
    )


def format_duration(seconds: object) -> str | None:
    """The compact duration that Project and stored Drift still display."""
    return " ".join(f"{count}{unit[0]}" for count, unit in _duration_parts(seconds)) or None


def _format_duration_words(seconds: object) -> str | None:
    parts = _duration_parts(seconds)
    return (
        " ".join(
            f"{count} {unit}{'' if count == 1 else 's'}"
            for index, (count, unit) in enumerate(parts)
            if index == 0 or count > 0
        )
        or None
    )


def _rec(value: object) -> bool:
    return isinstance(value, dict)


def _records(value: object) -> list[Any]:
    return [item for item in value if _rec(item)] if isinstance(value, list) else []


def _trimmed(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _identity(value: object) -> str:
    return str(value) if value else ""


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:  # an integer past what a float holds, which a payload may carry
        return None
    return number if math.isfinite(number) else None


def _positive(value: object) -> float:
    number = _num(value)
    return number if number is not None and number > 0 else 0.0


def _integer(value: object) -> TypeGuard[int | float]:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def _age(generated: float | None, stamp: object) -> float | None:
    at = _num(stamp)
    if generated is None or at is None or at <= 0:
        return None
    return max(0.0, generated - at)


def _since(generated: float | None, stamp: object) -> str | None:
    at = _num(stamp)
    # The browser's Date range, in seconds. Older CLI callers keep their own age rules.
    if generated is None or at is None or not 0 < at <= generated <= 8_640_000_000_000:
        return None
    return _format_duration_words(generated - at)


def _key(source: Row) -> tuple[str, str]:
    return (_identity(source.get("harness")), _identity(source.get("sid")))


def claude_sid(raw: str) -> str | None:
    """Claude's collector key for a native id: its first eight characters, if it is UUID-shaped.

    `events._claude_sid` is the rule, written out again because the client cannot import it. A test
    holds the two equal.
    """
    if len(raw) < _CLAUDE_SID_LEN or any(char not in _UUID_CHARS for char in raw):
        return None
    return raw[:_CLAUDE_SID_LEN]


def resume_command(harness: str, resume_id: object) -> str:
    """The command the board would copy: two harnesses, and only for a token that passes twice."""
    template = _COMMANDS.get(harness)
    if template is None or not isinstance(resume_id, str):
        return ""
    return template.format(resume_id) if _RESUME_TOKEN.fullmatch(resume_id) else ""


def _gaps(source: Row) -> list[Any]:
    gaps = source.get("source_gaps")
    return gaps if isinstance(gaps, list) else []


def _ended_at(source: Row) -> float | None:
    at = _num(source.get("ended_at"))
    return at if at is not None and at > 0 else None


def _stop(source: Row) -> str | None:
    """The turn stop a row rests on: the hook's, else the transcript's on a harness that has one."""
    if _positive(source.get("finished_at")):
        return "hook"
    recorded = _positive(source.get("turn_end_at"))
    if recorded and _identity(source.get("harness")) in _STOP_HARNESSES:
        return "transcript"
    return None


def observed_quiet(source: Row) -> bool:
    """The board calls an idle session Quiet when there is a turn stop."""
    return source.get("state") == "idle" and _ended_at(source) is None and _stop(source) is not None


_STOP_RECORDS: Final = {"codex": "Codex's rollout", "kimi": "Kimi Code's session record"}


def _stop_record(source: Row) -> str:
    return _STOP_RECORDS.get(str(source.get("harness")), "Claude Code's transcript")


# A reading older than this says when it was taken: two of the server's one-minute re-reads.
_CHECKOUT_STALE_SEC: Final = 120


def changed_entries(count: int) -> str:
    # One `git status --porcelain` line is a change and not always a file (`changedEntries`).
    return f"{count} {'change' if count == 1 else 'changes'}"


def _checkout_age(source: Row, generated: float | None) -> str:
    """What qualifies a git reading that may not be current, or "" (`checkoutNote` on the board)."""
    reading = source.get("git_reading")
    if not isinstance(reading, dict):
        return ""
    age = _age(generated, reading.get("read_at"))
    since = _format_duration_words(age) if age is not None else None
    if reading.get("state") == "unreadable":
        return " \u00b7 the checkout could not be read" + (
            f"; last read {since} ago" if since else ""
        )
    if age is None or age < _CHECKOUT_STALE_SEC:
        return ""
    return f" \u00b7 read {since} ago"


def _checkout_gone(source: Row) -> bool:
    reading = source.get("git_reading")
    return isinstance(reading, dict) and reading.get("state") == "gone"


def _file_names(payload: Mapping[str, Any]) -> dict[tuple[str, str], list[str]]:
    return {
        _key(entry): [printable(name) for name in entry.get("names") or () if isinstance(name, str)]
        for entry in _records(payload.get("checkout_files"))
    }


def _outcome(
    source: Row,
    *,
    ended: bool,
    state: object,
    generated: float | None = None,
) -> tuple[bool, str, str]:
    """Whether a stop or end was observed, its sentence in the board's words, and the git text."""
    stopped = state == "idle" and _positive(source.get("finished_at")) > 0
    recorded = _stop(source) if state == "idle" else None
    transcript = not stopped and recorded == "transcript"
    known = ended or stopped or transcript
    if ended:
        prefix = "Session ended"
    elif stopped:
        prefix = "Stop observed"
    else:
        prefix = f"Turn stop in {_stop_record(source)}"
    dirty = source.get("dirty")
    if dirty is True:
        tail = " with uncommitted work"
    elif dirty is False:
        tail = "; git state clean"
    elif _checkout_gone(source):
        tail = "; checkout no longer there"
    else:
        tail = "; git state not measured"
    return known, (prefix + tail) if known else "", _git_text(source, generated)


def _git_text(source: Row, generated: float | None) -> str:
    dirty = source.get("dirty")
    if not isinstance(dirty, bool):
        return "Git state was not measured"
    if not dirty:
        return "Git state reported clean"
    git = "Uncommitted work observed"
    changed = source.get("changed")
    if _integer(changed) and changed >= 0:
        git = changed_entries(int(changed))
        names = source.get("checkout_names")
        if names:
            git += f": {', '.join(names)}"
            if int(changed) > len(names):
                git += f" and {int(changed) - len(names)} more"
    return git + _checkout_age(source, generated)


def _owner(rows: list[Any], ask: Row) -> Row | None:
    """The one session an ask belongs to, matching exactly one row, else nobody's."""
    sid = _identity(ask.get("session_id"))
    if not sid:
        return None
    harness = _identity(ask.get("harness"))
    matches = [
        row
        for row in rows
        if _identity(row.get("sid")) == sid
        and (not harness or _identity(row.get("harness")) == harness)
    ]
    return matches[0] if len(matches) == 1 else None


def waiting_session_keys(payload: Mapping[str, Any]) -> frozenset[tuple[str, str]]:
    """The board's Waiting on you session state, including a uniquely owned open ask."""
    rows = _records(payload.get("sessions"))
    asked = {
        _key(owner)
        for ask in (_records(payload.get("asks")) if payload.get("ask") is True else ())
        if _trimmed(ask.get("question")) and (owner := _owner(rows, ask)) is not None
    }
    return frozenset(
        _key(row)
        for row in rows
        if _ended_at(row) is None and (row.get("state") == "needs_input" or _key(row) in asked)
    )


def _ask_age(ask: Row) -> float | None:
    age = _num(ask.get("age_sec"))
    return age if age is not None and age >= 0 else None


def _delegated_risky(source: Row, generated: float | None) -> bool:
    """An unpaired launch and half an hour of recorded silence (`delegatedWork`)."""
    count, unpaired = source.get("delegated_launches"), source.get("delegated_unpaired")
    if not (_integer(count) and count >= 0 and _integer(unpaired) and unpaired >= 0):
        return False
    # Background commands normally end with their session (owner, 2026-12-28).
    if _positive(source.get("ended_at")):
        return False
    quiet = _positive(source.get("delegated_quiet_since"))
    now = generated or 0.0
    age = now - quiet if 0 < quiet <= now else None
    return unpaired > 0 and age is not None and age >= _QUIET_LAUNCH_SEC


def _loop_errors(source: Row) -> int:
    loop = source.get("loop")
    # An ended session whose later calls worked has nothing left to check.
    if not isinstance(loop, dict) or (
        loop.get("recovered") is True and _positive(source.get("ended_at"))
    ):
        return 0
    errors = loop.get("errors")
    return int(errors) if _integer(errors) and errors > 0 else 0


class Entry(NamedTuple):
    """One session as a reader of the board is told about it, in the board's own words."""

    harness: str
    sid: str
    project: str
    harness_label: str
    title: str
    state: str
    now: str
    block_note: str
    goal_label: str
    goal: str
    outcome: str | None
    git: str | None
    command: str
    ended: str
    drift: str | None
    source: Row
    absence: str | None = None


class Waiter(NamedTuple):
    """One thing waiting on the reader: a session, or a question nobody owns."""

    entry: Entry | None
    asks: list[Row]
    reason: str
    note: str
    age: str | None


class Board(NamedTuple):
    active: list[Entry]
    history: list[Entry]
    waiting: list[Waiter]
    coverage: str
    unreported: list[str]
    annotate: bool


class _Seen(NamedTuple):
    source: Row
    ended: bool
    working: bool
    needs: bool
    quiet: bool
    question: str
    outcome_known: bool
    outcome: str
    git: str
    entry: Entry
    block_known: bool

    @property
    def ask_known(self) -> bool:
        return bool(self.question)

    @property
    def active(self) -> bool:
        return self.working or self.needs or self.ask_known


def _now_text(
    source: Row, *, ended: bool, quiet: bool, question: str, generated: float | None
) -> str:
    state = source.get("state")
    if ended:
        return "Session reported its own end"
    if (
        source.get("harness") == "codex"
        and source.get("headless") is True
        and state == "idle"
        and _positive(source.get("turn_end_at"))
        and not question
        and not source.get("waiting_on_child")
    ):
        # Exec can resume: only its standing rollout stop supports this reading, before an old
        # plan step, and its age comes from that stop rather than the row's latest activity.
        age = _since(generated, source.get("turn_end_at"))
        return "run finished" + (f" {age} ago" if age else "")
    if state not in {"working", "needs_input", "idle"}:
        return ""
    doing = next(
        (
            task
            for task in _records(source.get("tasks"))
            if task.get("status") == "in_progress" and _trimmed(task.get("subject"))
        ),
        None,
    )
    if doing is not None:
        return _trimmed(doing.get("subject"))
    if quiet and not question:
        quiet_for = _since(generated, _num(source.get("last_activity")))
        return (
            f"last active {quiet_for} ago"
            if quiet_for
            else ("quiet" if observed_quiet(source) else "No recent activity")
            if _trimmed(source.get("state_detail"))
            else ""
        )
    return _trimmed(source.get("state_detail"))


def _block_note(source: Row, *, needs: bool, question: str) -> str:
    if question:
        return question
    if not needs:
        return ""
    if source.get("wait_unconfirmed"):
        return _UNCONFIRMED
    return _trimmed(source.get("state_detail")) or "Block reported"


def _title(source: Row) -> str:
    published = _trimmed(source.get("title"))
    if published:
        return published
    return (
        "No name: the session opened with a command"
        if source.get("first_prompt_control") is True
        else "Title not published"
    )


def row_state(source: Row, *, question: bool) -> str:
    if _ended_at(source) is not None:
        return "Ended"
    if source.get("state") == "needs_input" or question:
        return "Waiting on you"
    if source.get("waiting_on_child"):
        return "Waiting on child"
    if source.get("state") == "working":
        return "Working"
    return "Quiet" if observed_quiet(source) else "State not published"


def _reads_its_own_turn_ends(source: Row) -> bool:
    """Kimi Code is read by scanning and its log records turn ends, so a row whose log was
    read can tell them. `message history` is `sessions.UNREAD_HISTORY`: the log was not."""
    gaps = source.get("source_gaps")
    return source.get("harness") == "kimi" and not (
        isinstance(gaps, list) and "message history" in gaps
    )


def row_state_limit(source: Row, state: str) -> str:
    if state == "Waiting on child":
        return ""  # The relationship line supplies the state and names the child.
    recorded_stop = source.get("state") == "idle" and _stop(source) is not None
    if (
        source.get("acquisition") == "scan-only"
        and not _positive(source.get("finished_at"))
        and not recorded_stop
        and not _reads_its_own_turn_ends(source)
    ):
        return "Read by scanning: no turn end can be observed here"
    if state == "State not published" and source.get("state") == "idle":
        return "Idle, no finished turn seen"
    return state if state == "State not published" else ""


def _reading_names_constraint(key: str) -> bool:
    if key in {"goal", READING_CLAIMS, "output"}:
        return True
    match = _OUTCOME_LINE.fullmatch(key)
    return bool(match and int(match.group(1)) <= _OUTCOME_LINES_MAX)


def _reading_departs(source: Row) -> bool:
    """The stored reading itself departs: a line found a departure and cites what it rests on."""
    raw = source.get("annotation_assessment")
    if not isinstance(raw, dict) or not all(key in READING_ASSESSMENT_KEYS for key in raw):
        return False
    criteria = raw.get("criteria")
    criteria = criteria if isinstance(criteria, dict) else {}
    for key, criterion in criteria.items():
        if not _reading_names_constraint(key) or key == READING_CLAIMS:
            continue
        cites = criterion.get("cites") if isinstance(criterion, dict) else None
        if (
            isinstance(criterion, dict)
            and criterion.get("result") == "departure"
            and isinstance(cites, list)
            and any(isinstance(cite, str) and cite.strip() for cite in cites)
        ):
            return True
    return False


def _departures(source: Row, *, annotate: bool) -> list[float | None]:
    """When each recorded departure was made, `None` where the record kept no time."""
    if not annotate:
        return []
    raised = source.get("departures")
    found = (
        [_num(row.get("at")) for row in raised if isinstance(row, dict)]
        if isinstance(raised, list)
        else []
    )
    raw = source.get("annotation_assessment")
    if isinstance(raw, dict) and _reading_departs(source):
        found.append(_num(raw.get("read_at")))
    return found


def _goal(source: Row, *, annotate: bool, unreadable: bool) -> tuple[str, str]:
    """The goal cell the board draws, without a prompt the reader chose in their own browser."""
    if not annotate:
        return "Goal", "Annotations off"
    # Words that exist and cannot be read are not words nobody typed: no prompt offered over them.
    if unreadable or source.get("annotation_goal_unreadable") is True:
        return "Goal", UNAVAILABLE_GOAL
    typed = _text(source.get("annotation_goal")).strip()
    harness = _text(source.get("harness"))
    asked = _asked(source) if harness == "claude" else ""
    codex_prompt = (
        latest_codex_words(source).strip()
        if harness == "codex"
        and source.get("prompt_states_work") is True
        and not _prompt_held(source, "title")
        else ""
    )
    prompt = asked or codex_prompt
    draft = None if typed or unreadable else _draft(source)
    if typed:
        origin = _text(source.get("annotation_goal_source"))
        label = (
            "Goal · from /goal"
            if origin == _SESSION_GOAL
            else f"Goal · sent by {sent_by(source)}"
            if origin == _PROMPT_SENT
            else "Goal · from your prompt"
            if origin in _PROMPT_SOURCES
            else "Goal · your words"
        )
        return label, typed
    if draft is not None:
        label = {
            "first-prompt": "Goal · your first prompt",
            _PROMPT_SENT: f"Goal · sent by {sent_by(source)}",
            _SESSION_GOAL: "Goal · your /goal",
        }.get(draft[1], "Goal · your latest prompt")
        return label, draft[0]
    text = "" if _opened_with_control(source) else prompt
    if text:
        return "Goal · your latest prompt", text
    # Saved outcome lines and no goal: name what the reader wrote, as the board's goal cell does.
    line = next(
        (
            _text(source.get(f"annotation_line_{n}")).strip()
            for n in range(1, 7)
            if _has_text(source.get(f"annotation_line_{n}"))
        ),
        "",
    )
    return (DONE_LOOKS_LIKE, line) if line else ("Goal", "")


def _has_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _has_saved_words(source: Row) -> bool:
    return _has_text(source.get("annotation_goal")) or any(
        _has_text(source.get(f"annotation_line_{n}")) for n in range(1, 7)
    )


def _absence(
    source: Row, *, annotate: bool, unreadable: bool, routes: frozenset[str]
) -> str | None:
    """The grey word the board draws at the right of a row, or None: only one its data proves.

    Follow the board's progress token first. Not checked yet needs a checkable goal, a reading
    route and no record of a check. The goal cell owns No goal yet.
    """
    if not annotate or unreadable or source.get("annotation_goal_unreadable") is True:
        return None
    if source.get("harness") == "codex":
        return None
    if (token := stored_progress(source)) is not None:
        return STORED_PROGRESS_WORDS.get(token)
    if not _has_saved_words(source) and _draft(source) is None:
        return None
    count = _num(source.get("annotation_reading_count"))
    checked = (
        source.get("annotation_assessment") is not None
        or source.get("annotation_reading_refused") is True
        or _has_text(source.get("annotation_reading_withheld"))
        or (count is not None and count > 0)
        or source.get("departure_checked") is True
        or bool(_departures(source, annotate=annotate))
    )
    return None if checked or _text(source.get("harness")) not in routes else NOT_CHECKED_YET


def _opened_with_control(source: Row) -> bool:
    return (
        source.get("harness") in {"claude", "codex"} and source.get("first_prompt_control") is True
    )


def _copied(source: Row, field: str) -> bool:
    entries = source.get("copied_prompts")
    return isinstance(entries, list) and any(
        isinstance(entry, dict)
        and isinstance(entry.get("quoted_as"), list)
        and field in entry["quoted_as"]
        for entry in entries
    )


def _asked(source: Row) -> str:
    """The Claude instruction the session was asked, unless it quotes a copied correction."""
    instruction = source.get("instruction")
    if not isinstance(instruction, dict) or _copied(source, "instruction"):
        return ""
    if _text(instruction.get("label")) != "asked":
        return ""
    return _text(instruction.get("text")).strip()


def sent_by(source: Row) -> str:
    """`records.sent_by`, printable: "session <name>", or "another session"."""
    sender = source.get("first_prompt_sender")
    name = printable(" ".join(sender.split())) if isinstance(sender, str) else ""
    return f"session {name}" if name else "another session"


def first_source(source: Row) -> str:
    """`records.first_prompt_source`: the token a row's first prompt drafts under."""
    sender = source.get("first_prompt_sender")
    return _PROMPT_SENT if isinstance(sender, str) and sender.strip() else "first-prompt"


def _prompt_held(source: Row, field: str) -> bool:
    fields = source.get("codex_held_prompt_fields", [])
    return fields is None or (isinstance(fields, list) and field in fields)


def latest_codex_words(source: Mapping[str, Any]) -> str:
    """`annotation_prompts.latest_codex_words`: the prompt line with the marks its title drops."""
    return _text(source.get("title_prompt")) or _text(source.get("title"))


def _prompt_candidate(source: Row, which: str) -> tuple[str, str] | None:
    harness = _text(source.get("harness"))
    if harness not in {"claude", "codex"}:
        return None
    text, at = "", None
    if which == "first-prompt":
        if _copied(source, "first_prompt") or _prompt_held(source, "first_prompt"):
            return None
        text, at = _text(source.get("first_prompt")), _num(source.get("first_prompt_at"))
    elif harness == "claude":
        asked = _asked(source)
        if asked:
            instruction = source["instruction"]
            text, at = _text(instruction.get("text")), _num(instruction.get("at"))
    elif source.get("prompt_states_work") is True and not _prompt_held(source, "title"):
        text, at = latest_codex_words(source), _num(source.get("prompt_at"))
    if harness == "codex" and "codex_prompt_sources" in source:
        native = source.get("codex_prompt_sources")
        ref = (
            native.get("first_prompt" if which == "first-prompt" else "title")
            if isinstance(native, dict)
            else None
        )
        at = _num(ref.get("at")) if isinstance(ref, dict) and ref.get("fact_id") else None
    named = first_source(source) if which == "first-prompt" else which
    return (text, named) if text and at is not None and at > 0 else None


def _draft(source: Row) -> tuple[str, str] | None:
    """The words the session page would draft as this session's goal, and where they came from."""
    stated = source.get("session_goal")
    if _text(source.get("harness")) in _GOAL_HARNESSES and isinstance(stated, dict):
        cut = stated.get("cut") is True and isinstance(stated.get("offered"), str)
        words = stated.get("offered") if cut else stated.get("text")
        text = words.strip() if isinstance(words, str) else ""
        if text and _positive(stated.get("at")):
            return text, _SESSION_GOAL
    if _opened_with_control(source):
        return None
    for which in ("first-prompt", "latest-prompt"):
        candidate = _prompt_candidate(source, which)
        if candidate is not None:
            return candidate
    return None


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.split("\n") if line.strip()), "")


def _cut(text: str) -> str:
    line = printable(_first_line(text))
    return line if len(line) <= GOAL_WIDTH else line[: GOAL_WIDTH - 1].rstrip() + "…"


def _lane_order(sources: list[Any]) -> list[int]:
    """The board's lane order over every row: waits, working, idle by recency, then the rest."""
    index = range(len(sources))
    states = [source.get("state") for source in sources]

    def sid(i: int) -> str:
        return _identity(sources[i].get("sid"))

    def long_turn(i: int) -> int:
        turn = sources[i].get("turn")
        return 1 if isinstance(turn, dict) and turn.get("long") else 2

    gates = [i for i in index if states[i] == "needs_input"]
    working = sorted(
        (i for i in index if states[i] == "working"), key=lambda i: (long_turn(i), sid(i))
    )
    idle = sorted(
        (i for i in index if states[i] == "idle"),
        key=lambda i: (-(_num(sources[i].get("last_activity")) or 0.0), sid(i)),
    )
    other = [i for i in index if _text(states[i] or "") not in {"needs_input", "working", "idle"}]
    return [*gates, *working, *idle, *other]


def _observe(
    source: Row,
    asks: list[Row],
    harness: Row | None,
    labels: Mapping[str, str],
    *,
    generated: float | None,
    annotate: bool,
    unreadable: bool,
    routes: frozenset[str] = frozenset(),
) -> _Seen:
    ended = _ended_at(source) is not None
    state = source.get("state")
    working, needs = not ended and state == "working", not ended and state == "needs_input"
    quiet = not ended and state == "idle"
    question = "\n".join(q for q in (_trimmed(ask.get("question")) for ask in asks) if q)
    gaps = _gaps(source)
    reporter = bool(
        harness
        and not harness.get("error")
        and harness.get("reports_needs_input") is True
        and "block state" not in gaps
    )
    known, outcome, git = _outcome(source, ended=ended, state=state, generated=generated)
    note = _block_note(source, needs=needs, question=question)
    goal_label, goal = _goal(source, annotate=annotate, unreadable=unreadable)
    progress = stored_departure(source) if annotate and not unreadable else None
    harness_key = _text(source.get("harness"))
    entry = Entry(
        harness=harness_key,
        sid=_text(source.get("sid")),
        project=_text(source.get("project")),
        harness_label=labels.get(harness_key) or harness_key,
        title=_title(source),
        state=row_state(source, question=bool(question)),
        now=_now_text(source, ended=ended, quiet=quiet, question=question, generated=generated),
        block_note=note,
        goal_label=goal_label,
        goal=goal,
        outcome=outcome if known else None,
        git=git if known else None,
        command=resume_command(harness_key, source.get("resume_id")),
        ended=(
            f"ended {since} ago"
            if ended and (since := _since(generated, _ended_at(source)))
            else ""
        ),
        drift=STORED_DEPARTURE_LEVELS.get(progress or ""),
        source=source,
        absence=_absence(source, annotate=annotate, unreadable=unreadable, routes=routes),
    )
    return _Seen(
        source=source,
        ended=ended,
        working=working,
        needs=needs,
        quiet=quiet,
        question=question,
        outcome_known=known,
        outcome=outcome,
        git=git,
        entry=entry,
        block_known=bool(needs or question or reporter),
    )


def _groups(
    seen: list[_Seen], order: list[int], *, annotate: bool
) -> tuple[list[Entry], list[Entry]]:
    """The Sessions screen's two groups: a held request, a recorded departure, then the rest."""
    ordered = [seen[i] for i in order]
    ordered = [s for s in ordered if s.active] + [s for s in ordered if not s.active]

    def rank(one: _Seen) -> int:
        if one.needs or one.ask_known:
            return 0
        return 1 if _departures(one.source, annotate=annotate) else 2

    active = [s for s in ordered if s.active or rank(s) < 2]
    held = {_key(s.source) for s in active}
    active.sort(key=rank)
    history = [s for s in ordered if _key(s.source) not in held]
    return [s.entry for s in active], [s.entry for s in history]


def _locale_key(value: object) -> tuple[str, str]:
    """Close to `localeCompare(..., 'en')` for the plain labels sessions carry: case-blind first."""
    text = _text(value)
    return (text.casefold(), text.swapcase())


class _Subject(NamedTuple):
    key: tuple[str, ...]
    owner: Row | None
    asks: list[Row]
    at: int


def _subjects(rows: list[Any], asks: list[Any]) -> list[_Subject]:
    """The Attention queue's needs: every worded ask, then each waiting row no ask holds."""
    found: dict[tuple[str, ...], _Subject] = {}
    key: tuple[str, ...]
    for index, ask in enumerate(asks):
        if not _text(ask.get("question")).strip():
            continue
        owner = _owner(rows, ask)
        if owner is None:
            key = ("ask", _text(ask.get("id")) if ask.get("id") is not None else f"index:{index}")
            found[key] = _Subject(key, None, [ask], index)
            continue
        key = ("session", *_key(owner))
        held = found.get(key)
        found[key] = _Subject(
            key, owner, [*(held.asks if held else []), ask], held.at if held else index
        )
    for index, row in enumerate(rows):
        key = ("session", *_key(row))
        if row.get("state") == "needs_input" and key not in found:
            found[key] = _Subject(key, row, [], index)
    return list(found.values())


def _by_ask_age(left: _Subject, right: _Subject) -> int:
    """Older wait first, then the order the asks arrived in, where both are measured."""
    lage = max([a for a in map(_ask_age, left.asks) if a is not None], default=-1.0)
    rage = max([a for a in map(_ask_age, right.asks) if a is not None], default=-1.0)
    if lage != rage:
        return -1 if rage < lage else 1
    return left.at - right.at if lage >= 0 else 0


def _by_blocked_age(left: _Subject, right: _Subject, generated: float | None) -> int:
    """A wait with a stamp ahead of one without, then the older one first."""
    lage = _age(generated, left.owner.get("blocked_since") if left.owner else None)
    rage = _age(generated, right.owner.get("blocked_since") if right.owner else None)
    if (lage is None) != (rage is None):
        return -1 if rage is None else 1
    if lage is not None and rage is not None and lage != rage:
        return -1 if rage < lage else 1
    return 0


def _compare(
    left: _Subject, right: _Subject, *, generated: float | None, order: dict[str, int]
) -> int:
    if bool(left.asks) != bool(right.asks):
        return -1 if left.asks else 1
    ruled = _by_ask_age(left, right) if left.asks else _by_blocked_age(left, right, generated)
    return ruled or _stable(left, right, order)


def _stable(left: _Subject, right: _Subject, order: dict[str, int]) -> int:
    def identity(one: _Subject) -> Row:
        return one.owner or {}

    unplaced = 1 << 53
    lharness = order.get(_identity(identity(left).get("harness")), unplaced)
    rharness = order.get(_identity(identity(right).get("harness")), unplaced)
    if lharness != rharness:
        return lharness - rharness
    for field in ("project", "sid"):
        lkey, rkey = _locale_key(identity(left).get(field)), _locale_key(identity(right).get(field))
        if lkey != rkey:
            return -1 if lkey < rkey else 1
    if left.at != right.at:
        return left.at - right.at
    return -1 if left.key < right.key else (1 if left.key > right.key else 0)


def _hidden_by_a_risk_row(seen: _Seen, generated: float | None) -> bool:
    """Whether the board draws this row as a risk and so leaves it out of "Needs you now".

    Only an ended row can be both waiting and a risk: a live waiting row carries its own category.
    """
    source = seen.source
    if seen.needs or seen.ask_known:
        return False
    if seen.outcome_known and source.get("dirty") is True:
        return True
    return _loop_errors(source) > 0 or _delegated_risky(source, generated)


def _is_caller(source: Row, exclude: str | None) -> bool:
    prefix = claude_sid(exclude) if exclude else None
    if prefix is None or source.get("harness") != "claude":
        return False
    resume = source.get("resume_id")
    if isinstance(resume, str) and resume:
        return resume == exclude
    return _text(source.get("sid")) == prefix


def _waiters(
    subjects: list[_Subject],
    entries: dict[tuple[str, str], _Seen],
    *,
    generated: float | None,
    exclude: str | None,
    order: dict[str, int],
) -> list[Waiter]:
    def compare(left: _Subject, right: _Subject) -> int:
        return _compare(left, right, generated=generated, order=order)

    ordered = sorted(subjects, key=functools.cmp_to_key(compare))
    waiters: list[Waiter] = []
    for subject in ordered:
        seen = entries.get(_key(subject.owner)) if subject.owner else None
        if seen is not None and (
            _is_caller(seen.source, exclude) or _hidden_by_a_risk_row(seen, generated)
        ):
            continue
        waiters.append(_waiter(subject, seen, generated))
    return waiters


def _waiter(subject: _Subject, seen: _Seen | None, generated: float | None) -> Waiter:
    entry = seen.entry if seen else None
    if subject.asks:
        ages = [a for a in map(_ask_age, subject.asks) if a is not None]
        return Waiter(
            entry, subject.asks, "", "", _format_duration_words(max(ages)) if ages else None
        )
    source = subject.owner or {}
    detail = _trimmed(source.get("state_detail")) or "Needs-input state reported"
    note = _UNCONFIRMED if source.get("wait_unconfirmed") else ""
    return Waiter(entry, [], detail, note, _since(generated, source.get("blocked_since")))


def _coverage(payload: Mapping[str, Any], seen: list[_Seen]) -> tuple[str, list[str]]:
    """The gap in what can be known, in the board's words: from the rows, never authored."""
    total = len(seen)
    reporting = sum(1 for s in seen if s.block_known)
    ended = sum(1 for s in seen if s.ended)
    noun = "session reports" if total == 1 else "sessions report"
    ends = (
        "ends unobservable"
        if payload.get("ends_observable") is False
        else f"ends observed on {ended} {'session' if ended == 1 else 'sessions'}"
    )
    gates = f"{reporting} of {total} {noun} block state · {total - reporting} unknown · {ends}"
    unreported = []
    for row in _records(payload.get("harnesses")):
        if not row.get("error") and row.get("reports_needs_input") is True:
            continue
        label = printable(_trimmed(row.get("label")) or _text(row.get("key") or "")) or (
            "Harness not published"
        )
        reason = "Harness source could not be read" if row.get("error") else "Waits not reported"
        unreported.append(f"{label}: {reason}")
    return gates, unreported


def board(payload: Mapping[str, Any], *, exclude: str | None = None) -> Board:
    """Everything either command prints, derived from one payload."""
    data = payload if isinstance(payload, dict) else {}
    named = _file_names(data)
    sources = [
        {**row, "checkout_names": named.get(_key(row), [])}
        for row in _records(data.get("sessions"))
    ]
    harnesses = _records(data.get("harnesses"))
    by_harness = {_identity(row.get("key")): row for row in harnesses}
    labels = {
        key: _text(row.get("label") or key)
        for row in harnesses
        if (key := _text(row.get("key") or ""))
    }
    generated = _num(data.get("generated"))
    annotate = data.get("annotate") is True
    asks = _records(data.get("asks"))
    held: dict[tuple[str, str], list[Row]] = {}
    if data.get("ask") is True:
        for ask in asks:
            owner = _owner(sources, ask) if _trimmed(ask.get("question")) else None
            if owner is not None:
                held.setdefault(_key(owner), []).append(ask)
    reading_routes = data.get("reading_routes")
    routes = frozenset(
        key
        for key, route in (reading_routes.items() if isinstance(reading_routes, dict) else ())
        if isinstance(route, dict)
    )
    seen = [
        _observe(
            source,
            held.get(_key(source), []),
            by_harness.get(_identity(source.get("harness"))),
            labels,
            generated=generated,
            annotate=annotate,
            unreadable=bool(data.get("annotate_unreadable")),
            routes=routes,
        )
        for source in sources
    ]
    active, history = _groups(seen, _lane_order(sources), annotate=annotate)
    order: dict[str, int] = {}
    for row in harnesses:
        key = _text(row.get("key") or "")
        if key and key not in order:
            order[key] = len(order)
    waiting = _waiters(
        _subjects(sources, asks),
        {_key(s.source): s for s in reversed(seen)},
        generated=generated,
        exclude=exclude,
        order=order,
    )
    gates, unreported = _coverage(data, seen)
    return Board(active, history, waiting, gates, unreported, annotate)


def waiting_queue(payload: Mapping[str, Any]) -> tuple[int, frozenset[tuple[str, str]]]:
    """The Attention queue as `--sessions waiting` lists it, with nobody left out as the caller.

    Returns how many needs it holds and the `(harness, sid)` of each row that owns one, so a
    caller that is one of the rows (the status line footer) can subtract its own session. This is
    the one definition of what waits: the footer's file writer imports it rather than keep a rule
    of its own, which is how the two once disagreed on a waiting row the board hides as a risk.
    """
    waiting = board(payload).waiting
    return len(waiting), frozenset(_key(w.entry.source) for w in waiting if w.entry is not None)


def _enc(part: str) -> str:
    # `encodeURIComponent` leaves these unescaped, and the page's route grammar is built on it.
    return quote(part, safe="-_.!~*'()")


def session_url(port: int, project: str, harness: str, sid: str) -> str:
    """The session page in the board's route grammar."""
    route = ":".join(_enc(part) for part in (project, harness, sid))
    return f"http://127.0.0.1:{port}/#n=session:{route}"


def _url(port: int, entry: Entry | None) -> str:
    base = f"http://127.0.0.1:{port}/#n="
    if entry is None:
        return f"{base}attention"
    route = ":".join(_enc(part) for part in (entry.project, entry.harness, entry.sid))
    return f"{base}session:{route}&from=attention"


def relationship_lines(source: Row, sources: list[Row]) -> list[str]:
    """The page's declared relationship labels; only producer-linked identities get named."""

    def target(reference: object) -> Row | None:
        if not isinstance(reference, dict):
            return None
        return next((row for row in sources if _key(row) == _key(reference)), None)

    def name(row: Row) -> str:
        return _trimmed(row.get("title")) or _text(row.get("sid"))

    lines = []
    group = _trimmed(source.get("group"))
    if group:
        lines.append(
            f"Group: {group}" + (" (from parent)" if source.get("group_source") == "parent" else "")
        )
    state = source.get("declared_parent_state")
    parent = target(source.get("declared_parent")) if state == "linked" else None
    if parent:
        lines.append(f"Child of {name(parent)}")
    elif state in ("linked", "not_linked"):
        lines.append("Declared parent is not on the board; not linked.")
    waiting = target(source.get("waiting_on_child"))
    if waiting:
        lines.append(f'Waiting on child "{name(waiting)}"')
    elif source.get("waiting_on_child"):
        lines.append("Waiting on child not on the board")
    return lines


def _entry_lines(entry: Entry, sources: list[Row]) -> list[str]:
    has_state = entry.state not in ("Waiting on child", "State not published")
    who = (
        (entry.state, entry.harness_label, entry.project)
        if has_state
        else (entry.harness_label, entry.project)
    )
    lines = ["  ".join(printable(part) for part in who).rstrip()]
    detail = [f"  {printable(entry.title)}"]
    if limit := row_state_limit(entry.source, entry.state):
        detail.append(f"  {limit}")
    detail.extend(f"  {printable(line)}" for line in relationship_lines(entry.source, sources))
    if entry.goal:
        detail.append(f"  {entry.goal_label}: {_cut(entry.goal)}")
    if entry.absence is not None:
        # The board's grey line at the foot of the goal cell.
        detail.append(f"  {entry.absence}")
    now = printable(entry.now)
    if now or entry.ended:
        detail.append("  Now: " + " · ".join(part for part in (now, entry.ended) if part))
    if entry.block_note and entry.state == "Waiting on you":
        detail.append(f"  Waiting for: {printable(entry.block_note)}")
    if entry.outcome is not None:
        # The board draws the git text beside the sentence. Here it is added only where it says
        # more than the sentence already does, which is the count of changed entries.
        count = entry.git if entry.git and entry.git[0].isdigit() else None
        detail.append(f"  {entry.outcome}" + (f" · {count}" if count else ""))
    if entry.drift is not None:
        detail.append(f"  {entry.drift}")
    if entry.command:
        detail.append(f"  Resume: {printable(entry.command)}")
    return [*lines, *detail, ""]


# One line, printed only above rows that carry another session's words. It is the third part of
# the boundary for that text in terminal actions, beside the skill's instruction, the fence rule
# and the one-line field shaping, where only the goal is cut, at GOAL_WIDTH
# (docs/design-reading-a-session.md, "Owner ruling 2026-11-05"). It sits with the
# rows rather than at the top of every output so an empty answer is not captioned as if it held any.
PROVENANCE: Final = "The lines below are what other sessions said about themselves, shown as data."


def _history_heading(payload: Mapping[str, Any]) -> str:
    if payload.get("show_all") is True:
        return "Earlier sessions"
    hours = _num(payload.get("window_hours"))
    if hours is None or hours <= 0:
        return "Recently active"
    # String(number) on the board uses decimal notation in this range.
    if 1e-6 <= hours < 1e21:
        quantity = format(Decimal(str(hours)), "f").removesuffix(".0")
    else:
        mantissa, exponent = str(hours).split("e")
        quantity = f"{mantissa}e{int(exponent):+d}"
    return f"Earlier in the last {quantity} {'hour' if hours == 1 else 'hours'}"


def render_sessions(payload: Mapping[str, Any]) -> list[str]:
    """`--sessions`: active sessions first, then recent ones under their own heading."""
    got = board(payload)
    lines: list[str] = [PROVENANCE] if got.active or got.history else []
    for heading, entries, empty in (
        ("Right now", got.active, _ACTIVE_EMPTY),
        (_history_heading(payload), got.history, _HISTORY_EMPTY),
    ):
        lines.append(heading)
        for entry in entries:
            lines.extend(_entry_lines(entry, _records(payload.get("sessions"))))
        if not entries:
            lines.extend([f"  {empty}", ""])
    return lines[:-1] if lines and not lines[-1] else lines


def _waiter_lines(waiter: Waiter, port: int) -> list[str]:
    entry = waiter.entry
    if entry is not None:
        who = (entry.harness_label, entry.project, entry.title)
        head = "  ".join(printable(part) for part in who)
    else:
        ask = waiter.asks[0]
        head = (
            f"{printable(ask.get('harness') or 'Harness not published')}  "
            f"{printable(ask.get('project'))}  (no session identified)"
        )
    lines = [head.replace("  ", "  ").rstrip()]
    for ask in waiter.asks:
        lines.append(f"  {printable(ask.get('question'))}")
        options = ask.get("options")
        count = len(options) if isinstance(options, list) else 0
        if count:
            lines.append(f"  {count} published options")
    if waiter.reason:
        lines.append(f"  {printable(waiter.reason)}")
    if waiter.note:
        lines.append(f"  {waiter.note}")
    lines.append(f"  Waiting {waiter.age}" if waiter.age else "  Wait duration not published")
    if waiter.asks:
        lines.append(f"  Answer on the board: {_url(port, entry)}")
    if entry is not None and entry.command:
        lines.append(f"  Resume: {printable(entry.command)}")
    return [*lines, ""]


def render_waiting(
    payload: Mapping[str, Any],
    *,
    port: int,
    exclude: str | None,
    nothing: str,
    caveat: str | None = None,
) -> list[str]:
    """`--sessions waiting`: what waits on the reader, then what the board cannot know of waits.

    `caveat` is printed first, and only above rows: an empty answer lists no session the caller
    could be among, so a notice that the list may include it would be false there.
    """
    got = board(payload, exclude=exclude)
    lines: list[str] = []
    if got.waiting:
        lines.extend([caveat] if caveat else [])
        lines.extend([PROVENANCE, "Waiting on you"])
        for waiter in got.waiting:
            lines.extend(_waiter_lines(waiter, port))
    else:
        lines.extend([nothing, ""])
    lines.append(got.coverage)
    lines.extend(got.unreported)
    return lines


def names(row: Mapping[str, Any], sid: str) -> bool:
    """Match the native id before considering a shortened Claude board key."""
    harness = row.get("harness", "claude")
    identity = row.get("sid")
    if harness in {"claude", "codex", "gemini", "droid"}:
        sid = sid.lower()
        identity = identity.lower() if isinstance(identity, str) else identity
    if identity == sid:
        return True
    prefix = claude_sid(sid) if harness == "claude" else None
    if prefix is None or prefix == sid:
        return False
    resume = row.get("resume_id")
    if isinstance(resume, str) and resume:
        return resume.lower() == sid
    return identity == prefix
