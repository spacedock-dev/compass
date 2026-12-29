"""When Compass may speak into a session: the rule for "about to finish", and the note's words.

Standard library only, because the Stop hook imports it. The rule was replayed over six full
session logs (344 Stops) before anything was built on it: it chose 16, and one reader judged 13
of those a sensible moment. Every condition fails towards silence.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

# Fewer than this since the person last wrote is an answer or a small edit, where a check of the
# whole goal interrupts. Ten kept every long stretch in the replay; twenty lost five good moments.
MIN_CALLS: Final = 10
# Every limit, in one place. Nothing reads them from a setting, a flag or a request. One note for
# each approved goal is the fourth, and `auto_steer.over_limit` applies all of them.
MAX_NOTES: Final = 3
GAP_SEC: Final = 600.0
MACHINE_NOTES: Final = 6
MACHINE_WINDOW_SEC: Final = 3_600.0
# Claude Code turns hook text over 10,000 characters into a saved file and a preview
# (measured on 2.1.358), and a note the agent has to open is a note it may not read.
NOTE_CAP_CHARS: Final = 9_000

_QUESTION = re.compile("[?\uff1f]")
_EDIT_TOOLS: Final = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_DELIVERS = re.compile(r"\bgit\b.*\b(?:commit|push|merge)\b|\bgh pr (?:create|merge)")


def at_rest(event: Mapping[str, Any]) -> bool:
    """Whether one Stop event is the main agent handing back with nothing running or asked.

    An absent task list is not an empty one: Claude Code leaves both out when it cannot say what
    is running, and an older release never sends them.
    """
    if event.get("hook_event_name") != "Stop" or event.get("agent_id"):
        return False
    if event.get("stop_hook_active") is not False:
        return False  # A note never answers a turn that a hook continued.
    if event.get("background_tasks") != [] or event.get("session_crons") != []:
        return False
    said = event.get("last_assistant_message")
    return isinstance(said, str) and bool(said.strip()) and not _QUESTION.search(said)


def worked(records: Iterable[Mapping[str, Any]]) -> bool:
    """Whether these transcript records, all since the person last wrote, hold a stretch of work."""
    calls: set[str] = set()
    changed = False
    for record in records:
        if record.get("type") != "assistant" or record.get("isSidechain"):
            continue
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            calls.add(str(block.get("id")))
            given = block.get("input")
            command = given.get("command") if isinstance(given, dict) else None
            changed = (
                changed
                or block.get("name") in _EDIT_TOOLS
                or (isinstance(command, str) and _DELIVERS.search(command) is not None)
            )
    return changed and len(calls) >= MIN_CALLS


# The whole answer to a message the person sent after saving the goal: the note still goes out, and
# this sentence settles which words win. Silence instead would have stopped all 16 good moments in
# the replay, because in each the person had written again.
LATER_WORDS: Final = (
    "If anything they said later changed the plan, their later words win: say so for that line."
)


def words_digest(goal: str, lines: Sequence[str]) -> str:
    """The exact words a person approved. Any difference at all is a different digest."""
    return hashlib.sha256(json.dumps([goal, list(lines)]).encode()).hexdigest()


def goal_key(goal: str, lines: Sequence[str]) -> str:
    """The same goal through a trivial edit: case, spacing and punctuation do not earn a note."""
    plain = [" ".join(re.findall(r"\w+", text.casefold())) for text in (goal, *lines)]
    return hashlib.sha256(json.dumps(plain).encode()).hexdigest()


def short_id(note_id: str) -> str:
    """Six digits a person can match by eye between the session and the page. Not a secret."""
    return f"{int(note_id, 16) % 1_000_000:06d}"


def outcomes(goal: str, lines: Sequence[str]) -> list[str]:
    """What the note numbers: the "done" lines, or the goal itself when there are none."""
    return [line.strip() for line in lines if line.strip()] or [goal.strip()]


def note(goal: str, lines: Sequence[str], note_id: str) -> str:
    """The one thing Compass may say: fixed words around the person's own saved lines."""
    saved = [f"Goal: {goal.strip()}"] if goal.strip() and any(x.strip() for x in lines) else []
    saved += [f"{n}. {text}" for n, text in enumerate(outcomes(goal, lines), 1)]
    body = "\n".join(saved)
    short = short_id(note_id)
    head = (
        f"Note {short} is from Compass, an automated check, not from the person. The person "
        "turned these notes on for this session and approved the words quoted at the end. Their "
        f"own words in this conversation come first. {LATER_WORDS}\n\n"
        "Compass has not judged the work. First, check each numbered line at the end against "
        "what has been done. Next, if one is not done and you can finish it within what the "
        "person already asked for and allowed, go on and finish it. This note gives no new "
        "permission: leave alone anything the person refused, held back or was not asked about. "
        "Then stop, and end your reply with this list and nothing after it, one line for each "
        "number:\n\n"
        f"Goal check {short}\n"
        "1. Done - what shows it, such as a command's result, a file or a link\n"
        "2. Still open - what is missing and why\n"
        "3. Changed - what the person said later that changed it\n\n"
        'Write "Still open" for anything you did not finish or cannot show.\n\n'
        "What the person approved for this session:\n"
    )
    room = NOTE_CAP_CHARS - len(head)
    return head + (body if len(body) <= room else body[: room - 1] + "\u2026")


_SAYS = re.compile(
    r"[\s>*_-]*(\d{1,2})[.):]?[\s*_]*(done|still open|changed)\b[\s*_]*(?=$|[-:.,;(\u2013\u2014])",
    re.IGNORECASE,
)


def said(reply: str, note_id: str, count: int) -> list[str]:
    """What the agent said of each outcome: "done", "open", "changed" or "unsaid".

    Only the list the note asked for is read, under the heading that carries this note's own ID.
    Anything else, a number given twice included, is "unsaid": this never guesses at "done".
    """
    found: dict[int, str] = {}
    heading = re.compile(
        rf"[\s#>*_]*goal check {re.escape(short_id(note_id))}[\s*_:]*", re.IGNORECASE
    )
    text = reply.splitlines()
    starts = [n for n, line in enumerate(text) if heading.fullmatch(line)]
    for line in text[starts[-1] + 1 :] if starts else ():
        match = _SAYS.match(line)
        if match is None:
            continue
        number, word = int(match[1]), match[2].casefold().replace("still ", "")
        found[number] = word if number not in found else "unsaid"
    return [found.get(n, "unsaid") for n in range(1, count + 1)]


def _blocks(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content or () if isinstance(block, dict)]


def _holds(record: Mapping[str, Any], text: str) -> bool:
    """The record Claude Code writes for Stop hook text it gave the agent."""
    attachment = record.get("attachment")
    if record.get("type") != "attachment" or not isinstance(attachment, dict):
        return False
    content = attachment.get("content")
    return (
        attachment.get("type") == "hook_additional_context"
        and attachment.get("hookEvent") == "Stop"
        and isinstance(content, list)
        and text in content
    )


def _main_thread(lines: Iterable[bytes]) -> Iterator[dict[str, Any]]:
    for raw in lines:
        try:
            record = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and not record.get("isSidechain"):
            yield record


def answered(lines: Iterable[bytes], text: str) -> tuple[bool, str | None]:
    """Whether this transcript holds the note, and the agent's reply once that turn has stopped.

    Received means Claude Code's own record of the whole note, never a mention of its ID. The
    reply is the last text before the next stop, or before the person writes again.
    """
    after = _main_thread(lines)
    if not any(_holds(record, text) for record in after):
        return False, None
    reply: str | None = None
    for record in after:
        kind, blocks = record.get("type"), _blocks(record)
        if record.get("subtype") == "stop_hook_summary" and reply is not None:
            return True, reply  # An earlier one belongs to the stop the note itself answered.
        if kind == "user" and not record.get("isMeta"):
            if not any(block.get("type") == "tool_result" for block in blocks):
                return True, reply or ""
        elif kind == "assistant":
            words = [str(block["text"]) for block in blocks if block.get("type") == "text"]
            reply = "\n".join(words) if words else reply
    return True, None
